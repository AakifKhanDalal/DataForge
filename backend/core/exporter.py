from datetime import datetime, timezone
import json
from pathlib import Path
from typing import List, Optional
import xml.etree.ElementTree as ET
import pandas as pd

from backend.config import settings
from backend.models import Dataset, ProcessingJob, ValidationError


class DataExporter:
    """Exports cleaned datasets, invalid records, and summary reports to CSV, JSON, or XML."""

    @staticmethod
    def export_dataframe(df: pd.DataFrame, fmt: str, prefix: str) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_path = settings.export_dir / f"{prefix}_{timestamp}.{fmt}"

        if fmt == "csv":
            df.to_csv(out_path, index=False)
        elif fmt == "json":
            df.to_json(out_path, orient="records", indent=2, date_format="iso")
        elif fmt == "xml":
            root = ET.Element("records")
            for record in df.to_dict(orient="records"):
                rec_el = ET.SubElement(root, "record")
                for k, v in record.items():
                    safe_tag = "".join(c if c.isalnum() or c == "_" else "_" for c in str(k))
                    child = ET.SubElement(rec_el, safe_tag or "field")
                    child.text = "" if pd.isna(v) else str(v)
            tree = ET.ElementTree(root)
            ET.indent(tree, space="  ")
            tree.write(out_path, encoding="utf-8", xml_declaration=True)
        else:
            raise ValueError(f"Unsupported export format: {fmt}")

        return out_path

    @classmethod
    def export_invalid_records(
        cls, errors: List[ValidationError], fmt: str, dataset_id: int
    ) -> Path:
        rows = [
            {
                "row_index": e.row_index,
                "column_name": e.column_name,
                "rule_name": e.rule_name,
                "invalid_value": e.invalid_value,
                "reason": e.reason,
                "raw_record": json.dumps(e.raw_record),
            }
            for e in errors
        ]
        df = pd.DataFrame(rows) if rows else pd.DataFrame(
            columns=["row_index", "column_name", "rule_name", "invalid_value", "reason", "raw_record"]
        )
        return cls.export_dataframe(df, fmt, f"invalid_records_ds_{dataset_id}")

    @classmethod
    def export_summary_report(
        cls, dataset: Dataset, job: Optional[ProcessingJob], fmt: str
    ) -> Path:
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dataset": {
                "id": dataset.id,
                "name": dataset.name,
                "status": dataset.status,
                "row_count": dataset.row_count,
                "column_count": dataset.column_count,
                "target_table_name": dataset.target_table_name,
            },
            "job": {
                "id": job.id,
                "job_name": job.job_name,
                "status": job.status,
                "records_extracted": job.records_extracted,
                "records_valid": job.records_valid,
                "records_invalid": job.records_invalid,
                "records_loaded": job.records_loaded,
            }
            if job
            else None,
            "profile_summary": dataset.profile_summary,
        }
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_path = settings.export_dir / f"summary_report_ds_{dataset.id}_{timestamp}.{fmt}"

        if fmt == "json":
            out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        elif fmt == "csv":
            flat = pd.json_normalize(report)
            flat.to_csv(out_path, index=False)
        elif fmt == "xml":
            root = ET.Element("summary_report")
            for k, v in pd.json_normalize(report).to_dict(orient="records")[0].items():
                safe_tag = "".join(c if c.isalnum() or c == "_" else "_" for c in str(k))
                el = ET.SubElement(root, safe_tag)
                el.text = str(v)
            tree = ET.ElementTree(root)
            tree.write(out_path, encoding="utf-8", xml_declaration=True)
        return out_path