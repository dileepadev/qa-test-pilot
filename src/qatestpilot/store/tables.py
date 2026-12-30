"""The tables behind the run store.

Columns exist for what is searched or sorted on. The rest of each record is one
JSON column, checked by the Pydantic models on the way in and out.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base for the tables."""


class RunRow(Base):
    """One run."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    info: Mapped[dict[str, Any]] = mapped_column(JSON)
    index: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class _Item:
    """What the three kinds of record under a run have in common."""

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class ScenarioRow(_Item, Base):
    """One planned scenario."""

    __tablename__ = "scenarios"


class ResultRow(_Item, Base):
    """What happened when one scenario ran."""

    __tablename__ = "results"


class FindingRow(_Item, Base):
    """One explained failure."""

    __tablename__ = "findings"
