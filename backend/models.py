from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from backend.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, nullable=False)
    email = Column(String(255), unique=True, nullable=False)
    role = Column(String(50), nullable=False, default="engineer")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    data_sources = relationship("DataSource", back_populates="creator")


class DataSource(Base):
    __tablename__ = "data_sources"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    source_type = Column(String(50), nullable=False)  # csv, json, xml, rest_api
    connection_config = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    creator = relationship("User", back_populates="data_sources")
    datasets = relationship("Dataset", back_populates="source")


class Dataset(Base):
    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True)
    file_format = Column(String(20), nullable=False)
    raw_file_path = Column(Text, nullable=False)
    processed_file_path = Column(Text, nullable=True)
    target_table_name = Column(String(150), nullable=True)
    row_count = Column(Integer, nullable=False, default=0)
    column_count = Column(Integer, nullable=False, default=0)
    memory_usage_bytes = Column(BigInteger, nullable=False, default=0)
    profile_summary = Column(JSON, nullable=False, default=dict)
    status = Column(String(50), nullable=False, default="uploaded", index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    source = relationship("DataSource", back_populates="datasets")
    validation_rules = relationship("ValidationRule", back_populates="dataset", cascade="all, delete-orphan")
    jobs = relationship("ProcessingJob", back_populates="dataset", cascade="all, delete-orphan")
    transformations = relationship("TransformationHistory", back_populates="dataset", cascade="all, delete-orphan")
    exports = relationship("ExportedFile", back_populates="dataset", cascade="all, delete-orphan")


class ValidationRule(Base):
    __tablename__ = "validation_rules"

    id = Column(Integer, primary_key=True, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String(150), nullable=False)
    column_name = Column(String(150), nullable=False)
    rule_type = Column(String(50), nullable=False)
    rule_params = Column(JSON, nullable=False, default=dict)
    severity = Column(String(20), nullable=False, default="error")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset = relationship("Dataset", back_populates="validation_rules")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id = Column(Integer, primary_key=True, index=True)
    job_name = Column(String(200), nullable=False)
    dataset_id = Column(Integer, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    pipeline_config = Column(JSON, nullable=False, default=dict)
    status = Column(String(40), nullable=False, default="pending", index=True)
    records_extracted = Column(Integer, nullable=False, default=0)
    records_valid = Column(Integer, nullable=False, default=0)
    records_invalid = Column(Integer, nullable=False, default=0)
    records_loaded = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset = relationship("Dataset", back_populates="jobs")
    steps = relationship("ProcessingStep", back_populates="job", cascade="all, delete-orphan")
    validation_errors = relationship("ValidationError", back_populates="job", cascade="all, delete-orphan")


class ProcessingStep(Base):
    __tablename__ = "processing_steps"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    step_name = Column(String(100), nullable=False)
    step_order = Column(Integer, nullable=False)
    status = Column(String(40), nullable=False, default="pending")
    duration_ms = Column(Float, nullable=False, default=0.0)
    details = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    job = relationship("ProcessingJob", back_populates="steps")


class ValidationError(Base):
    __tablename__ = "validation_errors"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    row_index = Column(Integer, nullable=False)
    column_name = Column(String(150), nullable=True)
    rule_name = Column(String(150), nullable=False)
    invalid_value = Column(Text, nullable=True)
    reason = Column(Text, nullable=False)
    raw_record = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    job = relationship("ProcessingJob", back_populates="validation_errors")


class TransformationHistory(Base):
    __tablename__ = "transformation_history"

    id = Column(Integer, primary_key=True, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("processing_jobs.id", ondelete="SET NULL"), nullable=True)
    operation_type = Column(String(100), nullable=False)
    parameters = Column(JSON, nullable=False, default=dict)
    rows_before = Column(Integer, nullable=False)
    rows_after = Column(Integer, nullable=False)
    applied_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset = relationship("Dataset", back_populates="transformations")


class ExportedFile(Base):
    __tablename__ = "exported_files"

    id = Column(Integer, primary_key=True, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("processing_jobs.id", ondelete="SET NULL"), nullable=True)
    export_format = Column(String(30), nullable=False)
    export_type = Column(String(50), nullable=False)
    file_path = Column(Text, nullable=False)
    file_size_bytes = Column(BigInteger, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset = relationship("Dataset", back_populates="exports")