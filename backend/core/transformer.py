from typing import Any, Callable, Dict, List, Optional
import numpy as np
import pandas as pd

from backend.core.exceptions import TransformationError
from backend.schemas import TransformationOperation


class DataTransformer:
    """Executes structured transformations: filtering, grouping, derived columns, scaling, joins."""

    @classmethod
    def apply_operations(
        cls,
        df: pd.DataFrame,
        operations: List[TransformationOperation],
        dataset_loader: Optional[Callable[[int], pd.DataFrame]] = None,
    ) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
        working_df = df.copy()
        audit_log: List[Dict[str, Any]] = []

        for op in operations:
            rows_before = len(working_df)
            name = op.operation
            p = op.params

            try:
                if name == "select_columns":
                    cols = [c for c in p.get("columns", []) if c in working_df.columns]
                    if not cols:
                        raise TransformationError("No valid columns specified for select_columns.")
                    working_df = working_df[cols]

                elif name == "filter_rows":
                    col = p["column"]
                    operator = p["operator"]
                    val = p["value"]
                    series = working_df[col]
                    if operator == "eq":
                        working_df = working_df[series == val]
                    elif operator == "neq":
                        working_df = working_df[series != val]
                    elif operator == "gt":
                        working_df = working_df[pd.to_numeric(series, errors="coerce") > float(val)]
                    elif operator == "gte":
                        working_df = working_df[pd.to_numeric(series, errors="coerce") >= float(val)]
                    elif operator == "lt":
                        working_df = working_df[pd.to_numeric(series, errors="coerce") < float(val)]
                    elif operator == "lte":
                        working_df = working_df[pd.to_numeric(series, errors="coerce") <= float(val)]
                    elif operator == "contains":
                        working_df = working_df[series.astype(str).str.contains(str(val), case=False, na=False)]
                    else:
                        raise TransformationError(f"Unknown filter operator: {operator}")

                elif name == "sort_rows":
                    by = p["by"]
                    ascending = bool(p.get("ascending", True))
                    working_df = working_df.sort_values(by=by, ascending=ascending)

                elif name == "group_aggregate":
                    group_by = p["group_by"]
                    aggregations = p["aggregations"]  # e.g., {"amount": "sum", "id": "count"}
                    working_df = working_df.groupby(group_by, as_index=False).agg(aggregations)

                elif name == "derived_column":
                    new_col = p["new_column"]
                    expression = p["expression"]  # Pandas eval expression e.g. "price * quantity"
                    working_df[new_col] = working_df.eval(expression)

                elif name == "cast_type":
                    col = p["column"]
                    dtype = p["dtype"]
                    working_df[col] = working_df[col].astype(dtype)

                elif name == "normalize_numeric":
                    col = p["column"]
                    method = p.get("method", "minmax")
                    arr = pd.to_numeric(working_df[col], errors="coerce").to_numpy(dtype=float)
                    if method == "minmax":
                        min_v, max_v = np.nanmin(arr), np.nanmax(arr)
                        working_df[col] = (arr - min_v) / (max_v - min_v) if max_v != min_v else 0.0
                    elif method == "zscore":
                        mean_v, std_v = np.nanmean(arr), np.nanstd(arr)
                        working_df[col] = (arr - mean_v) / std_v if std_v != 0 else 0.0

                elif name == "merge_dataset":
                    if not dataset_loader:
                        raise TransformationError("Dataset loader required for merge_dataset.")
                    right_id = int(p["right_dataset_id"])
                    left_on = p["left_on"]
                    right_on = p.get("right_on", left_on)
                    how = p.get("how", "inner")
                    right_df = dataset_loader(right_id)
                    working_df = pd.merge(
                        working_df,
                        right_df,
                        left_on=left_on,
                        right_on=right_on,
                        how=how,
                        suffixes=("", "_right"),
                    )

                else:
                    raise TransformationError(f"Unsupported transformation: {name}")

            except Exception as exc:
                raise TransformationError(f"Transformation '{name}' failed: {exc}") from exc

            audit_log.append(
                {
                    "operation": name,
                    "params": p,
                    "rows_before": rows_before,
                    "rows_after": len(working_df),
                }
            )

        return working_df.reset_index(drop=True), audit_log