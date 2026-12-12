from typing import Any, Dict, List
import pandas as pd

from backend.core.exceptions import TransformationError
from backend.schemas import CleaningOperation


class DataCleaner:
    """Applies previewable or persistent data cleaning operations on DataFrames."""

    @classmethod
    def apply_operations(
        cls, df: pd.DataFrame, operations: List[CleaningOperation]
    ) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
        working_df = df.copy()
        audit_log: List[Dict[str, Any]] = []

        for op in operations:
            rows_before = len(working_df)
            name = op.operation
            p = op.params

            try:
                if name == "drop_duplicates":
                    subset = p.get("subset") or None
                    keep = p.get("keep", "first")
                    working_df = working_df.drop_duplicates(subset=subset, keep=keep)

                elif name == "fill_missing":
                    col = p.get("column")
                    strategy = p.get("strategy", "constant")
                    value = p.get("value", "")
                    cols = [col] if col and col in working_df.columns else list(working_df.columns)

                    for c in cols:
                        if strategy == "constant":
                            working_df[c] = working_df[c].fillna(value)
                        elif strategy == "mean" and pd.api.types.is_numeric_dtype(working_df[c]):
                            working_df[c] = working_df[c].fillna(working_df[c].mean())
                        elif strategy == "median" and pd.api.types.is_numeric_dtype(working_df[c]):
                            working_df[c] = working_df[c].fillna(working_df[c].median())
                        elif strategy == "mode" and not working_df[c].mode().empty:
                            working_df[c] = working_df[c].fillna(working_df[c].mode().iloc[0])
                        elif strategy == "ffill":
                            working_df[c] = working_df[c].ffill()

                elif name == "drop_missing":
                    subset = p.get("subset") or None
                    how = p.get("how", "any")
                    working_df = working_df.dropna(subset=subset, how=how)

                elif name == "trim_whitespace":
                    cols = p.get("columns") or list(working_df.select_dtypes(include=["object", "string"]).columns)
                    for c in cols:
                        if c in working_df.columns:
                            working_df[c] = working_df[c].apply(
                                lambda x: x.strip() if isinstance(x, str) else x
                            )

                elif name == "normalize_case":
                    cols = p.get("columns") or list(working_df.select_dtypes(include=["object", "string"]).columns)
                    case_mode = p.get("case", "lower")
                    for c in cols:
                        if c in working_df.columns:
                            if case_mode == "lower":
                                working_df[c] = working_df[c].apply(lambda x: x.lower() if isinstance(x, str) else x)
                            elif case_mode == "upper":
                                working_df[c] = working_df[c].apply(lambda x: x.upper() if isinstance(x, str) else x)
                            elif case_mode == "title":
                                working_df[c] = working_df[c].apply(lambda x: x.title() if isinstance(x, str) else x)

                elif name == "standardize_date":
                    col = p["column"]
                    target_fmt = p.get("format", "%Y-%m-%d")
                    parsed = pd.to_datetime(working_df[col], errors="coerce")
                    working_df[col] = parsed.dt.strftime(target_fmt)

                elif name == "cast_type":
                    col = p["column"]
                    target_type = p["dtype"]
                    if target_type in ("int", "int64"):
                        working_df[col] = pd.to_numeric(working_df[col], errors="coerce").fillna(0).astype("int64")
                    elif target_type in ("float", "float64"):
                        working_df[col] = pd.to_numeric(working_df[col], errors="coerce").astype("float64")
                    elif target_type in ("str", "string"):
                        working_df[col] = working_df[col].astype(str)
                    elif target_type == "bool":
                        working_df[col] = working_df[col].astype(bool)

                elif name == "rename_columns":
                    mapping = p.get("mapping", {})
                    working_df = working_df.rename(columns=mapping)

                elif name == "regex_filter":
                    col = p["column"]
                    pattern = p["pattern"]
                    mask = working_df[col].astype(str).str.contains(pattern, regex=True, na=False)
                    working_df = working_df[mask]

                else:
                    raise TransformationError(f"Unsupported cleaning operation: {name}")

            except Exception as exc:
                raise TransformationError(f"Cleaning step '{name}' failed: {exc}") from exc

            audit_log.append(
                {
                    "operation": name,
                    "params": p,
                    "rows_before": rows_before,
                    "rows_after": len(working_df),
                }
            )

        return working_df.reset_index(drop=True), audit_log