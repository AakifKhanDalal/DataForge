from concurrent.futures import ProcessPoolExecutor
import math
import re
from typing import Any, Dict, List, Tuple
import pandas as pd

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_REGEX = re.compile(r"^\+?[1-9]\d{6,14}$")


def _validate_partition(
    records: List[Dict[str, Any]],
    offset: int,
    rules: List[Dict[str, Any]],
) -> Tuple[List[int], List[Dict[str, Any]]]:
    """Pure top-level function for ProcessPoolExecutor compatibility."""
    invalid_indices: set[int] = set()
    errors: List[Dict[str, Any]] = []

    compiled_regex: Dict[int, re.Pattern] = {}
    for idx, r in enumerate(rules):
        if r["rule_type"] == "regex":
            compiled_regex[idx] = re.compile(r["rule_params"].get("pattern", ".*"))

    for local_idx, row in enumerate(records):
        global_idx = offset + local_idx
        for r_idx, rule in enumerate(rules):
            col = rule["column_name"]
            rtype = rule["rule_type"]
            params = rule.get("rule_params") or {}
            severity = rule.get("severity", "error")
            val = row.get(col)

            is_null = val is None or (isinstance(val, float) and math.isnan(val)) or str(val).strip() == ""
            failed = False
            reason = ""

            if col not in row:
                failed = True
                reason = f"Required column '{col}' is missing from record."
            elif rtype == "required":
                if is_null:
                    failed = True
                    reason = f"Field '{col}' is required and cannot be empty."
            elif not is_null:
                str_val = str(val).strip()
                if rtype == "email":
                    if not EMAIL_REGEX.match(str_val):
                        failed = True
                        reason = f"Invalid email format: '{str_val}'."
                elif rtype == "phone":
                    normalized_phone = re.sub(r"[\s\-\(\)]", "", str_val)
                    if not PHONE_REGEX.match(normalized_phone):
                        failed = True
                        reason = f"Invalid phone number format: '{str_val}'."
                elif rtype == "numeric_range":
                    try:
                        num = float(val)
                        min_v = params.get("min")
                        max_v = params.get("max")
                        if min_v is not None and num < float(min_v):
                            failed = True
                            reason = f"Value {num} is below minimum {min_v}."
                        elif max_v is not None and num > float(max_v):
                            failed = True
                            reason = f"Value {num} exceeds maximum {max_v}."
                    except (ValueError, TypeError):
                        failed = True
                        reason = f"Value '{str_val}' is not numeric."
                elif rtype == "date":
                    fmt = params.get("format")
                    parsed = pd.to_datetime(str_val, format=fmt, errors="coerce")
                    if pd.isna(parsed):
                        failed = True
                        reason = f"Invalid date value '{str_val}'."
                elif rtype == "regex":
                    pattern = compiled_regex[r_idx]
                    if not pattern.match(str_val):
                        failed = True
                        reason = f"Value '{str_val}' failed regex pattern '{pattern.pattern}'."
                elif rtype == "custom_expr":
                    allowed = params.get("allowed_values")
                    if allowed is not None and str_val not in [str(x) for x in allowed]:
                        failed = True
                        reason = f"Value '{str_val}' not in allowed set {allowed}."

            if failed:
                if severity == "error":
                    invalid_indices.add(global_idx)
                errors.append(
                    {
                        "row_index": global_idx,
                        "column_name": col,
                        "rule_name": rule["name"],
                        "invalid_value": None if is_null else str(val),
                        "reason": reason,
                        "raw_record": {k: (None if pd.isna(v) else v) for k, v in row.items()},
                    }
                )

    return sorted(invalid_indices), errors


class DataValidator:
    """Validates DataFrames against configured rules, using multiprocessing for large datasets."""

    MULTIPROCESS_THRESHOLD = 15000

    @classmethod
    def validate(
        cls, df: pd.DataFrame, rules: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        if not rules:
            return {
                "valid_df": df.copy(),
                "invalid_df": df.iloc[0:0].copy(),
                "errors": [],
                "valid_count": len(df),
                "invalid_count": 0,
            }

        unique_rules = [r for r in rules if r["rule_type"] == "unique"]
        row_rules = [r for r in rules if r["rule_type"] != "unique"]

        invalid_indices: set[int] = set()
        all_errors: List[Dict[str, Any]] = []

        for urule in unique_rules:
            col = urule["column_name"]
            if col in df.columns:
                dup_mask = df.duplicated(subset=[col], keep="first") & df[col].notna()
                for idx in df[dup_mask].index.tolist():
                    if urule.get("severity", "error") == "error":
                        invalid_indices.add(int(idx))
                    row_dict = df.loc[idx].to_dict()
                    all_errors.append(
                        {
                            "row_index": int(idx),
                            "column_name": col,
                            "rule_name": urule["name"],
                            "invalid_value": str(df.loc[idx, col]),
                            "reason": f"Duplicate value '{df.loc[idx, col]}' violates uniqueness on '{col}'.",
                            "raw_record": {k: (None if pd.isna(v) else v) for k, v in row_dict.items()},
                        }
                    )

        records = df.to_dict(orient="records")
        total_rows = len(records)

        if row_rules and total_rows > 0:
            if total_rows >= cls.MULTIPROCESS_THRESHOLD:
                chunk_size = math.ceil(total_rows / 4)
                partitions = [
                    (records[i : i + chunk_size], i, row_rules)
                    for i in range(0, total_rows, chunk_size)
                ]
                with ProcessPoolExecutor(max_workers=4) as pool:
                    futures = [pool.submit(_validate_partition, recs, off, rls) for recs, off, rls in partitions]
                    for fut in futures:
                        part_invalid, part_errors = fut.result()
                        invalid_indices.update(part_invalid)
                        all_errors.extend(part_errors)
            else:
                part_invalid, part_errors = _validate_partition(records, 0, row_rules)
                invalid_indices.update(part_invalid)
                all_errors.extend(part_errors)

        invalid_list = sorted(invalid_indices)
        valid_mask = ~df.index.isin(invalid_list)
        valid_df = df[valid_mask].reset_index(drop=True)
        invalid_df = df.iloc[invalid_list].reset_index(drop=True) if invalid_list else df.iloc[0:0].copy()

        return {
            "valid_df": valid_df,
            "invalid_df": invalid_df,
            "errors": all_errors,
            "valid_count": len(valid_df),
            "invalid_count": len(invalid_df),
        }