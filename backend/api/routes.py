from pathlib import Path
import shutil
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
import numpy as np
import pandas as pd
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.config import settings
from backend.core.cleaner import DataCleaner
from backend.core.exceptions import DataForgeException
from backend.core.exporter import DataExporter
from backend.core.etl_pipeline import ETLPipelineOrchestrator
from backend.core.parsers import ParserFactory, RestAPIIngestor
from backend.core.profiler import DataProfiler
from backend.core.transformer import DataTransformer
from backend.database import get_db
from backend.models import (
    DataSource,
    Dataset,
    ExportedFile,
    ProcessingJob,
    TransformationHistory,
    ValidationError,
    ValidationRule,
)
from backend.schemas import (
    CleaningRequest,
    ETLRunRequest,
    ExportRequest,
    RestIngestRequest,
    TransformationRequest,
    ValidationRuleCreate,
    ValidationRuleResponse,
)

router = APIRouter(prefix="/api/v1", tags=["DataForge ETL"])


def _load_dataset_df(dataset: Dataset, use_processed: bool = True) -> pd.DataFrame:
    path = Path(dataset.processed_file_path) if (use_processed and dataset.processed_file_path) else Path(dataset.raw_file_path)
    return ParserFactory.get_parser(path).parse()


@router.get("/dashboard/stats")
def get_dashboard_stats(db: Session = Depends(get_db)):
    total_datasets = db.query(func.count(Dataset.id)).scalar() or 0
    total_jobs = db.query(func.count(ProcessingJob.id)).scalar() or 0
    total_rows_processed = db.query(func.coalesce(func.sum(ProcessingJob.records_loaded), 0)).scalar() or 0
    total_validation_errors = db.query(func.count(ValidationError.id)).scalar() or 0

    job_status_counts = dict(
        db.query(ProcessingJob.status, func.count(ProcessingJob.id))
        .group_by(ProcessingJob.status)
        .all()
    )
    format_counts = dict(
        db.query(Dataset.file_format, func.count(Dataset.id))
        .group_by(Dataset.file_format)
        .all()
    )

    recent_jobs = (
        db.query(ProcessingJob)
        .order_by(ProcessingJob.created_at.desc())
        .limit(8)
        .all()
    )

    return {
        "kpis": {
            "total_datasets": total_datasets,
            "total_jobs": total_jobs,
            "total_rows_loaded": int(total_rows_processed),
            "total_validation_errors": total_validation_errors,
        },
        "job_status_distribution": job_status_counts,
        "dataset_format_distribution": format_counts,
        "recent_jobs": [
            {
                "id": j.id,
                "job_name": j.job_name,
                "dataset_id": j.dataset_id,
                "status": j.status,
                "records_extracted": j.records_extracted,
                "records_valid": j.records_valid,
                "records_invalid": j.records_invalid,
                "records_loaded": j.records_loaded,
                "created_at": j.created_at,
            }
            for j in recent_jobs
        ],
    }


@router.post("/datasets/upload")
async def upload_datasets(files: List[UploadFile] = File(...), db: Session = Depends(get_db)):
    saved_paths: List[Path] = []
    original_names: dict[Path, str] = {}

    for upload in files:
        ext = Path(upload.filename or "").suffix.lower()
        unique_name = f"{uuid.uuid4().hex}{ext}"
        dest = settings.upload_dir / unique_name
        with open(dest, "wb") as buffer:
            shutil.copyfileobj(upload.file, buffer)
        saved_paths.append(dest)
        original_names[dest] = upload.filename or unique_name

    # Parse multiple files concurrently using ThreadPoolExecutor
    parsed_results = ParserFactory.parse_multiple_concurrently(saved_paths)

    created = []
    errors = []
    for path, df, err in parsed_results:
        orig_name = original_names[path]
        if err or df is None:
            path.unlink(missing_ok=True)
            errors.append({"file": orig_name, "error": err})
            continue

        fmt = path.suffix.lower().lstrip(".")
        source = DataSource(name=orig_name, source_type=fmt, connection_config={"filename": orig_name})
        db.add(source)
        db.flush()

        profile = DataProfiler.profile(df)
        dataset = Dataset(
            name=orig_name,
            source_id=source.id,
            file_format=fmt,
            raw_file_path=str(path),
            row_count=profile["row_count"],
            column_count=profile["column_count"],
            memory_usage_bytes=profile["memory_usage_bytes"],
            profile_summary=profile,
            status="uploaded",
        )
        db.add(dataset)
        db.commit()
        db.refresh(dataset)
        created.append(
            {
                "id": dataset.id,
                "name": dataset.name,
                "file_format": dataset.file_format,
                "row_count": dataset.row_count,
                "column_count": dataset.column_count,
                "status": dataset.status,
            }
        )

    if not created and errors:
        raise HTTPException(status_code=400, detail={"message": "All uploaded files failed validation.", "errors": errors})

    return {"uploaded": created, "errors": errors}


@router.post("/datasets/ingest-api")
def ingest_from_rest_api(payload: RestIngestRequest, db: Session = Depends(get_db)):
    try:
        ingestor = RestAPIIngestor(
            url=payload.url,
            method=payload.method,
            headers=payload.headers,
            params=payload.params,
            records_path=payload.records_path,
        )
        df = ingestor.fetch()
    except DataForgeException as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    dest = settings.upload_dir / f"api_{uuid.uuid4().hex}.json"
    df.to_json(dest, orient="records", indent=2)

    source = DataSource(
        name=payload.name,
        source_type="rest_api",
        connection_config={"url": payload.url, "method": payload.method},
    )
    db.add(source)
    db.flush()

    profile = DataProfiler.profile(df)
    dataset = Dataset(
        name=payload.name,
        source_id=source.id,
        file_format="json",
        raw_file_path=str(dest),
        row_count=profile["row_count"],
        column_count=profile["column_count"],
        memory_usage_bytes=profile["memory_usage_bytes"],
        profile_summary=profile,
        status="uploaded",
    )
    db.add(dataset)
    db.commit()
    db.refresh(dataset)
    return {"id": dataset.id, "name": dataset.name, "row_count": dataset.row_count, "column_count": dataset.column_count}


@router.get("/datasets")
def list_datasets(db: Session = Depends(get_db)):
    datasets = db.query(Dataset).order_by(Dataset.created_at.desc()).all()
    return [
        {
            "id": d.id,
            "name": d.name,
            "file_format": d.file_format,
            "row_count": d.row_count,
            "column_count": d.column_count,
            "memory_usage_bytes": d.memory_usage_bytes,
            "target_table_name": d.target_table_name,
            "status": d.status,
            "created_at": d.created_at,
        }
        for d in datasets
    ]


@router.get("/datasets/{dataset_id}/profile")
def get_dataset_profile(dataset_id: int, refresh: bool = False, db: Session = Depends(get_db)):
    dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if refresh or not dataset.profile_summary:
        df = _load_dataset_df(dataset)
        dataset.profile_summary = DataProfiler.profile(df)
        db.commit()
    return {
        "dataset_id": dataset.id,
        "name": dataset.name,
        "status": dataset.status,
        "profile": dataset.profile_summary,
    }


@router.get("/datasets/{dataset_id}/preview")
def preview_dataset(
    dataset_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    search: Optional[str] = None,
    sort_by: Optional[str] = None,
    sort_dir: str = "asc",
    use_processed: bool = True,
    db: Session = Depends(get_db),
):
    dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    df = _load_dataset_df(dataset, use_processed=use_processed)

    if search:
        mask = df.apply(lambda col: col.astype(str).str.contains(search, case=False, na=False)).any(axis=1)
        df = df[mask]

    if sort_by and sort_by in df.columns:
        df = df.sort_values(by=sort_by, ascending=(sort_dir.lower() != "desc"))

    total_filtered = len(df)
    start = (page - 1) * page_size
    end = start + page_size
    page_df = df.iloc[start:end].replace({np.nan: None})

    return {
        "dataset_id": dataset.id,
        "columns": list(df.columns),
        "total_rows": total_filtered,
        "page": page,
        "page_size": page_size,
        "rows": page_df.to_dict(orient="records"),
    }


@router.post("/datasets/{dataset_id}/clean")
def clean_dataset(dataset_id: int, payload: CleaningRequest, db: Session = Depends(get_db)):
    dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    df = _load_dataset_df(dataset)
    try:
        cleaned_df, audit = DataCleaner.apply_operations(df, payload.operations)
    except DataForgeException as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not payload.preview_only:
        out_path = settings.upload_dir / f"cleaned_ds_{dataset.id}_{uuid.uuid4().hex[:8]}.csv"
        cleaned_df.to_csv(out_path, index=False)
        dataset.processed_file_path = str(out_path)
        dataset.row_count = len(cleaned_df)
        dataset.column_count = len(cleaned_df.columns)
        dataset.profile_summary = DataProfiler.profile(cleaned_df)
        dataset.status = "cleaned"
        for entry in audit:
            db.add(
                TransformationHistory(
                    dataset_id=dataset.id,
                    operation_type=f"clean:{entry['operation']}",
                    parameters=entry["params"],
                    rows_before=entry["rows_before"],
                    rows_after=entry["rows_after"],
                )
            )
        db.commit()

    preview_rows = cleaned_df.head(50).replace({np.nan: None}).to_dict(orient="records")
    return {
        "preview_only": payload.preview_only,
        "rows_before": len(df),
        "rows_after": len(cleaned_df),
        "audit": audit,
        "columns": list(cleaned_df.columns),
        "preview_rows": preview_rows,
    }


@router.post("/datasets/{dataset_id}/transform")
def transform_dataset(dataset_id: int, payload: TransformationRequest, db: Session = Depends(get_db)):
    dataset = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    def _loader(other_id: int) -> pd.DataFrame:
        other = db.query(Dataset).filter(Dataset.id == other_id).first()
        if not other:
            raise ValueError(f"Dataset {other_id} not found.")
        return _load_dataset_df(other)

    df = _load_dataset_df(dataset)
    try:
        transformed_df, audit = DataTransformer.apply_operations(df, payload.operations, dataset_loader=_loader)
    except DataForgeException as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not payload.preview_only:
        out_path = settings.upload_dir / f"transformed_ds_{dataset.id}_{uuid.uuid4().hex[:8]}.csv"
        transformed_df.to_csv(out_path, index=False)
        dataset.processed_file_path = str(out_path)
        dataset.row_count = len(transformed_df)
        dataset.column_count = len(transformed_df.columns)
        dataset.profile_summary = DataProfiler.profile(transformed_df)
        dataset.status = "transformed"
        for entry in audit:
            db.add(
                TransformationHistory(
                    dataset_id=dataset.id,
                    operation_type=f"transform:{entry['operation']}",
                    parameters=entry["params"],
                    rows_before=entry["rows_before"],
                    rows_after=entry["rows_after"],
                )
            )
        db.commit()

    preview_rows = transformed_df.head(50).replace({np.nan: None}).to_dict(orient="records")
    return {
        "preview_only": payload.preview_only,
        "rows_before": len(df),
        "rows_after": len(transformed_df),
        "audit": audit,
        "columns": list(transformed_df.columns),
        "preview_rows": preview_rows,
    }


@router.get("/validation-rules", response_model=List[ValidationRuleResponse])
def list_validation_rules(dataset_id: Optional[int] = None, db: Session = Depends(get_db)):
    q = db.query(ValidationRule)
    if dataset_id is not None:
        q = q.filter((ValidationRule.dataset_id == dataset_id) | (ValidationRule.dataset_id.is_(None)))
    return q.order_by(ValidationRule.created_at.desc()).all()


@router.post("/validation-rules", response_model=ValidationRuleResponse)
def create_validation_rule(rule: ValidationRuleCreate, db: Session = Depends(get_db)):
    db_rule = ValidationRule(**rule.model_dump())
    db.add(db_rule)
    db.commit()
    db.refresh(db_rule)
    return db_rule


@router.delete("/validation-rules/{rule_id}")
def delete_validation_rule(rule_id: int, db: Session = Depends(get_db)):
    rule = db.query(ValidationRule).filter(ValidationRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found.")
    db.delete(rule)
    db.commit()
    return {"deleted": True, "id": rule_id}


@router.post("/etl/run")
def run_etl_pipeline(payload: ETLRunRequest, db: Session = Depends(get_db)):
    orchestrator = ETLPipelineOrchestrator(db)
    try:
        job = orchestrator.execute(payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    return {
        "id": job.id,
        "job_name": job.job_name,
        "dataset_id": job.dataset_id,
        "status": job.status,
        "records_extracted": job.records_extracted,
        "records_valid": job.records_valid,
        "records_invalid": job.records_invalid,
        "records_loaded": job.records_loaded,
        "error_message": job.error_message,
        "steps": [
            {
                "step_name": s.step_name,
                "step_order": s.step_order,
                "status": s.status,
                "duration_ms": s.duration_ms,
                "details": s.details,
            }
            for s in sorted(job.steps, key=lambda x: x.step_order)
        ],
    }


@router.post("/etl/jobs/{job_id}/rerun")
def rerun_etl_job(job_id: int, db: Session = Depends(get_db)):
    old_job = db.query(ProcessingJob).filter(ProcessingJob.id == job_id).first()
    if not old_job:
        raise HTTPException(status_code=404, detail="Job not found.")
    req = ETLRunRequest(**old_job.pipeline_config)
    req.job_name = f"{req.job_name} (Re-run #{job_id})"
    return run_etl_pipeline(req, db)


@router.get("/etl/jobs")
def list_etl_jobs(db: Session = Depends(get_db)):
    jobs = db.query(ProcessingJob).order_by(ProcessingJob.created_at.desc()).all()
    return [
        {
            "id": j.id,
            "job_name": j.job_name,
            "dataset_id": j.dataset_id,
            "status": j.status,
            "records_extracted": j.records_extracted,
            "records_valid": j.records_valid,
            "records_invalid": j.records_invalid,
            "records_loaded": j.records_loaded,
            "error_message": j.error_message,
            "started_at": j.started_at,
            "completed_at": j.completed_at,
            "created_at": j.created_at,
        }
        for j in jobs
    ]


@router.get("/etl/jobs/{job_id}")
def get_job_details(job_id: int, db: Session = Depends(get_db)):
    job = db.query(ProcessingJob).filter(ProcessingJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {
        "id": job.id,
        "job_name": job.job_name,
        "dataset_id": job.dataset_id,
        "status": job.status,
        "records_extracted": job.records_extracted,
        "records_valid": job.records_valid,
        "records_invalid": job.records_invalid,
        "records_loaded": job.records_loaded,
        "error_message": job.error_message,
        "steps": [
            {
                "step_name": s.step_name,
                "step_order": s.step_order,
                "status": s.status,
                "duration_ms": s.duration_ms,
                "details": s.details,
            }
            for s in sorted(job.steps, key=lambda x: x.step_order)
        ],
        "validation_errors": [
            {
                "row_index": e.row_index,
                "column_name": e.column_name,
                "rule_name": e.rule_name,
                "invalid_value": e.invalid_value,
                "reason": e.reason,
                "raw_record": e.raw_record,
            }
            for e in job.validation_errors[:200]
        ],
    }


@router.post("/export")
def export_data(payload: ExportRequest, db: Session = Depends(get_db)):
    dataset = db.query(Dataset).filter(Dataset.id == payload.dataset_id).first()
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    job = db.query(ProcessingJob).filter(ProcessingJob.id == payload.job_id).first() if payload.job_id else None

    if payload.export_type == "cleaned_data":
        df = _load_dataset_df(dataset, use_processed=True)
        out_path = DataExporter.export_dataframe(df, payload.export_format, f"cleaned_ds_{dataset.id}")
    elif payload.export_type == "invalid_records":
        q = db.query(ValidationError).filter(ValidationError.dataset_id == dataset.id)
        if payload.job_id:
            q = q.filter(ValidationError.job_id == payload.job_id)
        out_path = DataExporter.export_invalid_records(q.all(), payload.export_format, dataset.id)
    else:
        out_path = DataExporter.export_summary_report(dataset, job, payload.export_format)

    export_record = ExportedFile(
        dataset_id=dataset.id,
        job_id=payload.job_id,
        export_format=payload.export_format,
        export_type=payload.export_type,
        file_path=str(out_path),
        file_size_bytes=out_path.stat().st_size,
    )
    db.add(export_record)
    db.commit()
    db.refresh(export_record)

    return {
        "export_id": export_record.id,
        "download_url": f"/api/v1/export/{export_record.id}/download",
        "filename": out_path.name,
        "file_size_bytes": export_record.file_size_bytes,
    }


@router.get("/export/{export_id}/download")
def download_export(export_id: int, db: Session = Depends(get_db)):
    rec = db.query(ExportedFile).filter(ExportedFile.id == export_id).first()
    if not rec or not Path(rec.file_path).exists():
        raise HTTPException(status_code=404, detail="Exported file not found.")
    return FileResponse(path=rec.file_path, filename=Path(rec.file_path).name)