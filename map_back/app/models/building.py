from datetime import datetime, timezone

from sqlalchemy import DateTime, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class BuildingJob(Base):
    __tablename__ = 'building_jobs'

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    input_sha256: Mapped[str] = mapped_column(String(64))
    remote_id: Mapped[str | None] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(16), default='prepared')
    error: Mapped[str] = mapped_column(Text, default='')
    bounds: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
