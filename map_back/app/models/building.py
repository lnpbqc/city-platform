from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class BuildingTask(Base):
    __tablename__ = 'building_tasks'

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    asset_id: Mapped[str | None] = mapped_column(ForeignKey('assets.id', ondelete='SET NULL'), unique=True)
    published_job_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class BuildingJob(Base):
    __tablename__ = 'building_jobs'

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey('building_tasks.id', name='fk_building_jobs_task'), index=True)
    task: Mapped[BuildingTask | None] = relationship()
    input_sha256: Mapped[str] = mapped_column(String(64))
    remote_id: Mapped[str | None] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(16), default='prepared')
    error: Mapped[str] = mapped_column(Text, default='')
    bounds: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
