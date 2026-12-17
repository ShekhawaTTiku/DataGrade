from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Generator

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from backend.config import get_settings


class Base(DeclarativeBase):
    """SQLAlchemy 2.0 declarative base."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Dataset(Base):
    """Uploaded dataset metadata and automated profile snapshot."""

    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sheet_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    selected_sheet: Mapped[str | None] = mapped_column(String(255), nullable=True)
    available_sheets_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    col_count: Mapped[int] = mapped_column(Integer, nullable=False)
    profile_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


class Blueprint(Base):
    """AI-generated (or fallback) scoring blueprint and user questionnaire context."""

    __tablename__ = "blueprints"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    dataset_id: Mapped[str] = mapped_column(String(36), ForeignKey("datasets.id"), nullable=False, index=True)
    provider_used: Mapped[str] = mapped_column(String(32), nullable=False)
    source_sheet: Mapped[str | None] = mapped_column(String(255), nullable=True)
    model_used: Mapped[str] = mapped_column(String(128), nullable=False)
    fallback_triggered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fallback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    questionnaire_json: Mapped[str] = mapped_column(Text, nullable=False)
    weights_json: Mapped[str] = mapped_column(Text, nullable=False)
    rules_json: Mapped[str] = mapped_column(Text, nullable=False)
    rationale_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


class QualityRun(Base):
    """Deterministic quality evaluation run linked to a dataset and blueprint."""

    __tablename__ = "quality_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    dataset_id: Mapped[str] = mapped_column(String(36), ForeignKey("datasets.id"), nullable=False, index=True)
    blueprint_id: Mapped[str] = mapped_column(String(36), ForeignKey("blueprints.id"), nullable=False, index=True)
    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    dimension_scores_json: Mapped[str] = mapped_column(Text, nullable=False)
    column_diagnostics_json: Mapped[str] = mapped_column(Text, nullable=False)
    approved_config_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


_settings = get_settings()
_db_url = _settings.get_database_url()
_connect_args = {"check_same_thread": False} if _db_url.startswith("sqlite") else {}

engine = create_engine(_db_url, connect_args=_connect_args, future=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)


def init_db() -> None:
    """Create database tables and run idempotent SQLite column migrations."""
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as conn:
            # Only these static identifiers can enter the migration SQL.
            additions = {
                "datasets": {"selected_sheet": "VARCHAR(255)", "available_sheets_json": "TEXT",
                             "file_sha256": "VARCHAR(64)"},
                "blueprints": {"source_sheet": "VARCHAR(255)"},
                "quality_runs": {"approved_config_json": "TEXT"},
            }
            for table, columns in additions.items():
                existing = {r[1] for r in conn.execute(text(f"PRAGMA table_info({table})"))}
                for column, sql_type in columns.items():
                    if column not in existing:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
            conn.execute(
                text(
                    "UPDATE datasets SET selected_sheet = sheet_name "
                    "WHERE selected_sheet IS NULL AND sheet_name IS NOT NULL"
                )
            )


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session for FastAPI dependency injection."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
