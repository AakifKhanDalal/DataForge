from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class RestIngestRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    url: str
    method: Literal["GET", "POST"] = "GET"
    headers: Dict[str, str] = Field(default_factory=dict)
    params: Dict[str, Any] = Field(default_factory=dict)
    records_path: Optional[str] = None


class CleaningOperation(BaseModel):
    operation: Literal[
        "drop_duplicates",
        "fill_missing",
        "drop_missing",
        "trim_whitespace",
        "normalize_case",
        "standardize_date",
        "cast_type",
        "rename_columns",
        "regex_filter",
    ]
    params: Dict[str, Any] = Field(default_factory=dict)


class CleaningRequest(BaseModel):
    operations: List[CleaningOperation]
    preview_only: bool = True


class TransformationOperation(BaseModel):
    operation: Literal[
        "select_columns",
        "filter_rows",
        "sort_rows",
        "group_aggregate",
        "derived_column",
        "cast_type",
        "normalize_numeric",
        "merge_dataset",
    ]
    params: Dict[str, Any] = Field(default_factory=dict)


class TransformationRequest(BaseModel):
    operations: List[TransformationOperation]
    preview_only: bool = False


class ValidationRuleCreate(BaseModel):
    dataset_id: Optional[int] = None
    name: str
    column_name: str
    rule_type: Literal[
        "required",
        "email",
        "phone",
        "numeric_range",
        "date",
        "unique",
        "regex",
        "custom_expr",
    ]
    rule_params: Dict[str, Any] = Field(default_factory=dict)
    severity: Literal["error", "warning"] = "error"


class ValidationRuleResponse(ValidationRuleCreate):
    id: int
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True


class ETLRunRequest(BaseModel):
    job_name: str = "Standard ETL Pipeline"
    dataset_id: int
    cleaning_operations: List[CleaningOperation] = Field(default_factory=list)
    transformation_operations: List[TransformationOperation] = Field(default_factory=list)
    rule_ids: Optional[List[int]] = None
    target_table_name: Optional[str] = None
    drop_invalid_records: bool = True


class ExportRequest(BaseModel):
    dataset_id: int
    job_id: Optional[int] = None
    export_format: Literal["csv", "json", "xml"] = "csv"
    export_type: Literal["cleaned_data", "invalid_records", "summary_report"] = "cleaned_data"