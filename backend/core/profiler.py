from typing import Any, Dict
import numpy as np
import pandas as pd


class DataProfiler:
    """Generates statistical and structural dataset profiles using Pandas and NumPy."""

    @staticmethod
    def profile(df: pd.DataFrame) -> Dict[str, Any]:
        row_count = int(len(df))
        col_count = int(len(df.columns))
        duplicate_count = int(df.duplicated().sum())
        memory_bytes = int(df.memory_usage(deep=True).sum())

        columns_info = []
        missing_values_map: Dict[str, int] = {}
        dtype_distribution: Dict[str, int] = {}

        for col in df.columns:
            series = df[col]
            dtype_str = str(series.dtype)
            dtype_distribution[dtype_str] = dtype_distribution.get(dtype_str, 0) + 1

            null_count = int(series.isna().sum())
            missing_values_map[str(col)] = null_count
            unique_count = int(series.nunique(dropna=True))

            col_meta: Dict[str, Any] = {
                "name": str(col),
                "dtype": dtype_str,
                "missing_count": null_count,
                "missing_pct": round((null_count / row_count * 100), 2) if row_count > 0 else 0.0,
                "unique_count": unique_count,
            }

            if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
                clean_num = series.dropna().to_numpy(dtype=float)
                if clean_num.size > 0:
                    col_meta["numeric_stats"] = {
                        "mean": round(float(np.mean(clean_num)), 4),
                        "std": round(float(np.std(clean_num)), 4),
                        "min": round(float(np.min(clean_num)), 4),
                        "p25": round(float(np.percentile(clean_num, 25)), 4),
                        "median": round(float(np.median(clean_num)), 4),
                        "p75": round(float(np.percentile(clean_num, 75)), 4),
                        "max": round(float(np.max(clean_num)), 4),
                    }
                else:
                    col_meta["numeric_stats"] = None
            else:
                top_counts = series.dropna().astype(str).value_counts().head(8)
                col_meta["categorical_distribution"] = {
                    str(k): int(v) for k, v in top_counts.items()
                }

            columns_info.append(col_meta)

        return {
            "row_count": row_count,
            "column_count": col_count,
            "duplicate_count": duplicate_count,
            "memory_usage_bytes": memory_bytes,
            "memory_usage_kb": round(memory_bytes / 1024, 2),
            "missing_values_by_column": missing_values_map,
            "dtype_distribution": dtype_distribution,
            "columns": columns_info,
        }