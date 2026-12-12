from datetime import datetime, timezone
from pathlib import Path
import re
import time
from typing import List, Optional

import pandas as pd
from sqlalchemy.orm import Session

from backend.config import settings
from backend.core.cleaner import DataCleaner
from backend.core.logger import get_logger
from backend.core.parsers import ParserFactory
from backend.core.profiler import DataProfiler
from backend.core.transformer import DataTransformer
from backend.core.validator import DataValidator
from backend.database import engine
from backend.models import (
    Dataset,
    ProcessingJob,
    ProcessingStep,
    TransformationHistory,
    ValidationError,
    ValidationRule,
)
from backend.schemas import ETLRunRequest

logger = get_logger("dataforge.etl")


class ETLPipelineOrchestrator:
    """Executes Extract -> Validate -> Transform -> Load pipelines with step auditing."""

    def __init__(self, db: Session):
        self.db = db

    def execute(self, request: ETLRunRequest) -> ProcessingJob:
        dataset = self.db.query(Dataset).filter(Dataset.id == request.dataset_id).first()
        if not dataset:
            raise ValueError(f"Dataset ID {request.dataset_id} does not exist.")

        job = ProcessingJob(
            job_name=request.job_name,
            dataset_id=dataset.id,
            pipeline_config=request.model_dump(),
            status="running",
            started_at=datetime.now(timezone.utc),
        )
        self.db.add(job)
        self.db.commit()
        self.db.refresh(job)

        try:
            # 1. EXTRACT
            t0 = time.perf_counter()
            parser = ParserFactory.get_parser(Path(dataset.raw_file_path))
            df = parser.parse()
            job.records_extracted = len(df)
            self._record_step(job.id, "Extract", 1, "completed", (time.perf_counter() - t0) * 1000, {"rows": len(df)})

            # Optional Pre-Validation Cleaning
            if request.cleaning_operations:
                t_clean = time.perf_counter()
                df, clean_audit = DataCleaner.apply_operations(df, request.cleaning_operations)
                for entry in clean_audit:
                    self.db.add(
                        TransformationHistory(
                            dataset_id=dataset.id,
                            job_id=job.id,
                            operation_type=f"clean:{entry['operation']}",
                            parameters=entry["params"],
                            rows_before=entry["rows_before"],
                            rows_after=entry["rows_after"],
                        )
                    )
                self._record_step(
                    job.id,
                    "Clean",
                    2,
                    "completed",
                    (time.perf_counter() - t_clean) * 1000,
                    {"operations": len(clean_audit), "rows_after": len(df)},
                )

            # 2. VALIDATE
            t1 = time.perf_counter()
            rules_query = self.db.query(ValidationRule).filter(ValidationRule.is_active.is_(True))
            if request.rule_ids:
                rules_query = rules_query.filter(ValidationRule.id.in_(request.rule_ids))
            else:
                rules_query = rules_query.filter(
                    (ValidationRule.dataset_id == dataset.id) | (ValidationRule.dataset_id.is_(None))
                )
            rules = [
                {
                    "name": r.name,
                    "column_name": r.column_name,
                    "rule_type": r.rule_type,
                    "rule_params": r.rule_params,
                    "severity": r.severity,
                }
                for r in rules_query.all()
            ]

            val_result = DataValidator.validate(df, rules)
            job.records_valid = val_result["valid_count"]
            job.records_invalid = val_result["invalid_count"]

            for err in val_result["errors"]:
                self.db.add(
                    ValidationError(
                        job_id=job.id,
                        dataset_id=dataset.id,
                        row_index=err["row_index"],
                        column_name=err["column_name"],
                        rule_name=err["rule_name"],
                        invalid_value=err["invalid_value"],
                        reason=err["reason"],
                        raw_record=err["raw_record"],
                    )
                )

            working_df = val_result["valid_df"] if request.drop_invalid_records else df
            self._record_step(
                job.id,
                "Validate",
                3,
                "completed",
                (time.perf_counter() - t1) * 1000,
                {"valid": job.records_valid, "invalid": job.records_invalid, "rules_applied": len(rules)},
            )

            # 3. TRANSFORM
            t2 = time.perf_counter()
            if request.transformation_operations:
                working_df, trans_audit = DataTransformer.apply_operations(
                    working_df,
                    request.transformation_operations,
                    dataset_loader=self._load_other_dataset,
                )
                for entry in trans_audit:
                    self.db.add(
                        TransformationHistory(
                            dataset_id=dataset.id,
                            job_id=job.id,
                            operation_type=f"transform:{entry['operation']}",
                            parameters=entry["params"],
                            rows_before=entry["rows_before"],
                            rows_after=entry["rows_after"],
                        )
                    )
            self._record_step(
                job.id,
                "Transform",
                4,
                "completed",
                (time.perf_counter() - t2) * 1000,
                {"rows_after_transform": len(working_df)},
            )

            # 4. LOAD (Save processed parquet/csv artifact + Load to PostgreSQL table)
            t3 = time.perf_counter()
            processed_path = settings.upload_dir / f"processed_ds_{dataset.id}_job_{job.id}.csv"
            working_df.to_csv(processed_path, index=False)

            safe_table = self._sanitize_table_name(
                request.target_table_name or f"etl_dataset_{dataset.id}"
            )
            if not working_df.empty:
                working_df.to_sql(safe_table, con=engine, if_exists="replace", index=False)

            dataset.processed_file_path = str(processed_path)
            dataset.target_table_name = safe_table
            dataset.row_count = len(working_df)
            dataset.column_count = len(working_df.columns)
            dataset.profile_summary = DataProfiler.profile(working_df)
            dataset.status = "processed"

            job.records_loaded = len(working_df)
            job.status = "completed_with_errors" if job.records_invalid > 0 else "completed"
            job.completed_at = datetime.now(timezone.utc)

            self._record_step(
                job.id,
                "Load",
                5,
                "completed",
                (time.perf_counter() - t3) * 1000,
                {"target_table": safe_table, "records_loaded": job.records_loaded},
            )

            self.db.commit()
            self.db.refresh(job)
            return job

        except Exception as exc:
            logger.exception("ETL Pipeline failed for job %s", job.id)
            job.status = "failed"
            job.error_message = str(exc)
            job.completed_at = datetime.now(timezone.utc)
            self._record_step(job.id, "FailureHandler", 99, "failed", 0.0, {"error": str(exc)})
            self.db.commit()
            self.db.refresh(job)
            return job

    def _load_other_dataset(self, dataset_id: int) -> pd.DataFrame:
        ds = self.db.query(Dataset).filter(Dataset.id == dataset_id).first()
        if not ds:
            raise ValueError(f"Join dataset {dataset_id} not found.")
        path = Path(ds.processed_file_path or ds.raw_file_path)
        return ParserFactory.get_parser(path).parse()

    def _record_step(
        self, job_id: int, name: str, order: int, status: str, duration_ms: float, details: dict
    ) -> None:
        self.db.add(
            ProcessingStep(
                job_id=job_id,
                step_name=name,
                step_order=order,
                status=status,
                duration_ms=round(duration_ms, 2),
                details=details,
            )
        )

    @staticmethod
    def _sanitize_table_name(raw_name: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", raw_name.strip().lower())
        if not cleaned or cleaned[0].isdigit():
            cleaned = f"tbl_{cleaned}"
        return cleaned[:60]