import pandas as pd
from backend.core.cleaner import DataCleaner
from backend.core.profiler import DataProfiler
from backend.core.transformer import DataTransformer
from backend.core.validator import DataValidator
from backend.schemas import CleaningOperation, TransformationOperation


def test_profiler_stats():
    df = pd.DataFrame({"a": [10, 20, 30, 30], "b": ["x", None, "y", "y"]})
    profile = DataProfiler.profile(df)
    assert profile["row_count"] == 4
    assert profile["duplicate_count"] == 1
    assert profile["missing_values_by_column"]["b"] == 1


def test_cleaner_and_transformer():
    df = pd.DataFrame({
        "name": ["  alice ", "  alice ", "bob"],
        "price": [10.0, 10.0, 25.0],
        "qty": [2, 2, 4],
    })
    cleaned, _ = DataCleaner.apply_operations(
        df,
        [
            CleaningOperation(operation="trim_whitespace", params={"columns": ["name"]}),
            CleaningOperation(operation="drop_duplicates", params={}),
        ],
    )
    assert len(cleaned) == 2
    assert cleaned.loc[0, "name"] == "alice"

    transformed, _ = DataTransformer.apply_operations(
        cleaned,
        [
            TransformationOperation(operation="derived_column", params={"new_column": "total", "expression": "price * qty"}),
            TransformationOperation(operation="filter_rows", params={"column": "total", "operator": "gt", "value": 50}),
        ],
    )
    assert len(transformed) == 1
    assert transformed.loc[0, "total"] == 100.0


def test_validator_regex_email_and_ranges():
    df = pd.DataFrame({
        "id": [1, 1, 2],
        "email": ["good@test.com", "bad-email", "ok@site.org"],
        "age": [25, 150, 30],
    })
    rules = [
        {"name": "Unique ID", "column_name": "id", "rule_type": "unique", "rule_params": {}},
        {"name": "Valid Email", "column_name": "email", "rule_type": "email", "rule_params": {}},
        {"name": "Age Range", "column_name": "age", "rule_type": "numeric_range", "rule_params": {"min": 18, "max": 120}},
    ]
    res = DataValidator.validate(df, rules)
    assert res["valid_count"] == 2
    assert res["invalid_count"] == 1
    assert len(res["errors"]) == 3