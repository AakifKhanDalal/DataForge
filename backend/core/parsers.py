from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple
import xml.etree.ElementTree as ET

import httpx
import pandas as pd

from backend.config import settings
from backend.core.exceptions import (
    EmptyDatasetError,
    FileParsingError,
    FileSizeExceededError,
    UnsupportedFileFormatError,
)
from backend.core.logger import get_logger

logger = get_logger("dataforge.parsers")


class BaseParser(ABC):
    """Abstract Object-Oriented Parser contract for all DataForge sources."""

    ENCODINGS = ("utf-8", "utf-8-sig", "latin-1", "cp1252")

    def __init__(self, source_path: Path):
        self.source_path = Path(source_path)

    def validate_file(self) -> None:
        if not self.source_path.exists():
            raise FileParsingError(f"File not found: {self.source_path}")
        size_mb = self.source_path.stat().st_size / (1024 * 1024)
        if size_mb > settings.MAX_UPLOAD_SIZE_MB:
            raise FileSizeExceededError(
                f"File size ({size_mb:.2f} MB) exceeds limit ({settings.MAX_UPLOAD_SIZE_MB} MB)."
            )
        if self.source_path.stat().st_size == 0:
            raise EmptyDatasetError("Uploaded file is completely empty (0 bytes).")

    def detect_encoding(self) -> str:
        raw_sample = self.source_path.read_bytes()[:65536]
        for enc in self.ENCODINGS:
            try:
                raw_sample.decode(enc)
                return enc
            except UnicodeDecodeError:
                continue
        raise FileParsingError(f"Unable to decode file {self.source_path.name} with supported encodings.")

    @abstractmethod
    def parse(self) -> pd.DataFrame:
        """Parse entire source into a normalized Pandas DataFrame."""

    @abstractmethod
    def iter_chunks(self, chunk_size: int = 5000) -> Generator[pd.DataFrame, None, None]:
        """Yield DataFrames lazily via a Python generator for memory-safe processing."""


class CSVParser(BaseParser):
    """Dedicated CSV parser supporting encoding auto-detection and chunked generators."""

    def parse(self) -> pd.DataFrame:
        self.validate_file()
        encoding = self.detect_encoding()
        try:
            with open(self.source_path, "r", encoding=encoding, newline="") as fh:
                sample = fh.read(4096)
                fh.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                    sep = dialect.delimiter
                except csv.Error:
                    sep = ","

            df = pd.read_csv(self.source_path, encoding=encoding, sep=sep)
        except pd.errors.EmptyDataError as exc:
            raise EmptyDatasetError("CSV file contains no parseable data.") from exc
        except Exception as exc:
            raise FileParsingError(f"Failed to parse CSV '{self.source_path.name}': {exc}") from exc

        if df.empty or len(df.columns) == 0:
            raise EmptyDatasetError("CSV dataset has 0 rows or 0 columns.")
        return df

    def iter_chunks(self, chunk_size: int = 5000) -> Generator[pd.DataFrame, None, None]:
        self.validate_file()
        encoding = self.detect_encoding()
        for chunk in pd.read_csv(self.source_path, encoding=encoding, chunksize=chunk_size):
            yield chunk


class JSONParser(BaseParser):
    """Dedicated JSON parser handling arrays of objects, wrapped payloads, and NDJSON."""

    def parse(self) -> pd.DataFrame:
        self.validate_file()
        encoding = self.detect_encoding()
        try:
            raw_text = self.source_path.read_text(encoding=encoding).strip()
            if not raw_text:
                raise EmptyDatasetError("JSON file is empty.")

            try:
                payload = json.loads(raw_text)
            except json.JSONDecodeError:
                # Fallback to NDJSON (newline-delimited JSON)
                lines = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
                payload = lines

            records = self._extract_records(payload)
            df = pd.json_normalize(records, sep="_")
        except EmptyDatasetError:
            raise
        except json.JSONDecodeError as exc:
            raise FileParsingError(f"Malformed JSON in '{self.source_path.name}': {exc}") from exc
        except Exception as exc:
            raise FileParsingError(f"Failed to parse JSON '{self.source_path.name}': {exc}") from exc

        if df.empty or len(df.columns) == 0:
            raise EmptyDatasetError("JSON dataset contains no records.")
        return df

    @staticmethod
    def _extract_records(payload: Any) -> List[Dict[str, Any]]:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in ("data", "records", "items", "results", "rows"):
                if key in payload and isinstance(payload[key], list):
                    return payload[key]
            return [payload]
        raise FileParsingError("JSON root must be an object or a list of objects.")

    def iter_chunks(self, chunk_size: int = 5000) -> Generator[pd.DataFrame, None, None]:
        df = self.parse()
        for start in range(0, len(df), chunk_size):
            yield df.iloc[start : start + chunk_size]


class XMLParser(BaseParser):
    """Dedicated XML parser converting repeating child elements into tabular records."""

    def parse(self) -> pd.DataFrame:
        self.validate_file()
        encoding = self.detect_encoding()
        try:
            xml_text = self.source_path.read_text(encoding=encoding)
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise FileParsingError(f"Invalid XML structure in '{self.source_path.name}': {exc}") from exc
        except Exception as exc:
            raise FileParsingError(f"Failed to read XML '{self.source_path.name}': {exc}") from exc

        children = list(root)
        if not children:
            raise EmptyDatasetError("XML root element contains no record nodes.")

        records: List[Dict[str, Any]] = []
        for elem in children:
            row: Dict[str, Any] = {}
            for attr_k, attr_v in elem.attrib.items():
                row[f"@{attr_k}"] = attr_v
            self._flatten_element(elem, "", row)
            records.append(row)

        df = pd.DataFrame(records)
        if df.empty or len(df.columns) == 0:
            raise EmptyDatasetError("XML parsed to an empty table.")
        return df

    def _flatten_element(self, element: ET.Element, prefix: str, target: Dict[str, Any]) -> None:
        children = list(element)
        if not children:
            key = prefix.rstrip("_") or element.tag
            target[key] = element.text.strip() if element.text else None
            return
        for child in children:
            next_prefix = f"{prefix}{child.tag}_"
            self._flatten_element(child, next_prefix, target)

    def iter_chunks(self, chunk_size: int = 5000) -> Generator[pd.DataFrame, None, None]:
        df = self.parse()
        for start in range(0, len(df), chunk_size):
            yield df.iloc[start : start + chunk_size]


class RestAPIIngestor:
    """Fetches JSON payloads from external REST APIs and normalizes them to DataFrames."""

    def __init__(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        records_path: Optional[str] = None,
    ):
        self.url = url
        self.method = method.upper()
        self.headers = headers or {}
        self.params = params or {}
        self.records_path = records_path

    def fetch(self) -> pd.DataFrame:
        try:
            with httpx.Client(timeout=30.0) as client:
                response = client.request(
                    self.method,
                    self.url,
                    headers=self.headers,
                    params=self.params,
                )
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:
            raise FileParsingError(f"REST API ingestion failed for {self.url}: {exc}") from exc

        if self.records_path:
            for part in self.records_path.split("."):
                if isinstance(payload, dict) and part in payload:
                    payload = payload[part]
                else:
                    raise FileParsingError(f"records_path '{self.records_path}' not found in API response.")

        records = JSONParser._extract_records(payload)
        df = pd.json_normalize(records, sep="_")
        if df.empty:
            raise EmptyDatasetError("REST API returned 0 records.")
        return df


class ParserFactory:
    """Factory returning the appropriate parser instance based on file format."""

    _REGISTRY = {
        "csv": CSVParser,
        "json": JSONParser,
        "xml": XMLParser,
    }

    @classmethod
    def get_parser(cls, file_path: Path) -> BaseParser:
        ext = file_path.suffix.lower().lstrip(".")
        parser_cls = cls._REGISTRY.get(ext)
        if not parser_cls:
            raise UnsupportedFileFormatError(
                f"Unsupported file format '.{ext}'. Allowed formats: {', '.join(cls._REGISTRY.keys())}."
            )
        return parser_cls(file_path)

    @classmethod
    def parse_multiple_concurrently(
        cls, file_paths: List[Path], max_workers: int = 4
    ) -> List[Tuple[Path, Optional[pd.DataFrame], Optional[str]]]:
        """Use ThreadPoolExecutor for concurrent I/O-bound parsing of multiple uploaded files."""
        results: List[Tuple[Path, Optional[pd.DataFrame], Optional[str]]] = []

        def _worker(path: Path) -> Tuple[Path, Optional[pd.DataFrame], Optional[str]]:
            try:
                parser = cls.get_parser(path)
                df = parser.parse()
                return (path, df, None)
            except Exception as exc:
                logger.error("Error parsing %s: %s", path.name, exc)
                return (path, None, str(exc))

        workers = min(max_workers, max(1, len(file_paths)))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(_worker, fp): fp for fp in file_paths}
            for future in as_completed(futures):
                results.append(future.result())
        return results