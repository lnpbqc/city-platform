from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class OemTask(Base):
    __tablename__ = 'oem_tasks'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    group_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class OemBatch(Base):
    __tablename__ = 'oem_batches'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('oem_tasks.id', ondelete='CASCADE'), index=True)
    input_asset_id: Mapped[str] = mapped_column(ForeignKey('assets.id'))
    result_asset_id: Mapped[str | None] = mapped_column(ForeignKey('assets.id'))
    original_asset_id: Mapped[str | None] = mapped_column(ForeignKey('assets.id'))
    current_result_id: Mapped[str | None] = mapped_column(String(36))
    pending_result_id: Mapped[str | None] = mapped_column(String(36))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default='prepared')
    stage: Mapped[str] = mapped_column(String(100), default='影像已准备')
    progress: Mapped[float] = mapped_column(default=0.)
    error: Mapped[str] = mapped_column(Text, default='')
    document: Mapped[dict] = mapped_column(JSON)
    remote_id: Mapped[str | None] = mapped_column(String(36))
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class OemResult(Base):
    __tablename__ = 'oem_results'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey('oem_batches.id', ondelete='CASCADE'), index=True)
    input_asset_id: Mapped[str] = mapped_column(ForeignKey('assets.id'))
    result_asset_id: Mapped[str | None] = mapped_column(ForeignKey('assets.id'))
    model_id: Mapped[str] = mapped_column(String(32))
    model_version: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default='queued')
    stage: Mapped[str] = mapped_column(String(100), default='等待推理服务')
    progress: Mapped[float] = mapped_column(default=0.)
    error: Mapped[str] = mapped_column(Text, default='')
    remote_id: Mapped[str | None] = mapped_column(String(36))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    submission_key: Mapped[str] = mapped_column(String(200))
    request_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    document: Mapped[dict] = mapped_column(JSON, default=dict)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class ThematicGroup(Base):
    __tablename__ = 'thematic_groups'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    task_id: Mapped[str] = mapped_column(ForeignKey('oem_tasks.id'), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=0)
    document: Mapped[dict] = mapped_column(JSON, default=dict)


class OemPublication(Base):
    __tablename__ = 'oem_publications'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    group_id: Mapped[str] = mapped_column(ForeignKey('thematic_groups.id', ondelete='CASCADE'), index=True)
    batch_id: Mapped[str | None] = mapped_column(ForeignKey('oem_batches.id'))
    version: Mapped[int] = mapped_column(Integer)
    key: Mapped[str | None] = mapped_column(String(200), unique=True)
    request: Mapped[dict] = mapped_column(JSON)
    document: Mapped[dict] = mapped_column(JSON)


class OemOperation(Base):
    __tablename__ = 'oem_operations'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), index=True)
    target_id: Mapped[str] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), default='queued')
    stage: Mapped[str] = mapped_column(String(100), default='等待处理')
    error: Mapped[str] = mapped_column(Text, default='')
    key: Mapped[str | None] = mapped_column(String(200), unique=True)
    document: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
