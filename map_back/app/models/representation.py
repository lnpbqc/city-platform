from datetime import datetime, timezone

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class RepresentationModelPackage(Base):
    """An immutable, validated model package version."""

    __tablename__ = "representation_model_packages"
    __table_args__ = (
        UniqueConstraint("model_id", "version", name="uq_representation_model_packages_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0")
    package_format: Mapped[str] = mapped_column(String(40), default="representation-model/1.0")
    input_schema: Mapped[str] = mapped_column(String(80))
    runtime_type: Mapped[str] = mapped_column(String(40))
    runtime_adapter: Mapped[str | None] = mapped_column(String(80), nullable=True)
    archive_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    source_filename: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(String(255))
    manifest: Mapped[dict] = mapped_column(JSON)
    capabilities: Mapped[dict] = mapped_column(JSON)
    validation: Mapped[dict] = mapped_column(JSON)
    validated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RepresentationDataPackage(Base):
    """An immutable, validated dataset package version."""

    __tablename__ = "representation_data_packages"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_representation_data_packages_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0")
    package_format: Mapped[str] = mapped_column(String(40), default="representation-dataset/1.0")
    input_schema: Mapped[str] = mapped_column(String(80))
    archive_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    source_filename: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(String(255))
    manifest: Mapped[dict] = mapped_column(JSON)
    capabilities: Mapped[dict] = mapped_column(JSON)
    validation: Mapped[dict] = mapped_column(JSON)
    validated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RepresentationRun(Base):
    """Reserved for real inference/evaluation runs once the worker is attached."""

    __tablename__ = "representation_runs"
    __table_args__ = (
        CheckConstraint("mode IN ('infer', 'evaluate')", name="ck_representation_runs_mode"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_representation_runs_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    model_package_id: Mapped[str] = mapped_column(
        ForeignKey("representation_model_packages.id", ondelete="RESTRICT"), index=True
    )
    data_package_id: Mapped[str] = mapped_column(
        ForeignKey("representation_data_packages.id", ondelete="RESTRICT"), index=True
    )
    mode: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(120), default="")
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tasks: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    input_snapshot: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
