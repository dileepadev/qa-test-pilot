"""The run store. Nothing outside this package knows that it is SQLite."""

from collections.abc import Sequence
from datetime import UTC
from pathlib import Path
from typing import Any, Protocol, Self

from pydantic import BaseModel
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from qatestpilot.models import (
    Finding,
    Run,
    RunInfo,
    RunOwner,
    RunStatus,
    Scenario,
    ScenarioResult,
)
from qatestpilot.openapi.index import EndpointIndex
from qatestpilot.store.tables import Base, FindingRow, ResultRow, RunRow, ScenarioRow


class RunNotFoundError(Exception):
    """No run has this id."""


class RunStore(Protocol):
    """What the rest of QATestPilot needs from storage."""

    def save_info(self, info: RunInfo) -> None:
        """Create a run, or update its status and details."""

    def save_index(self, run_id: str, index: EndpointIndex) -> None:
        """Keep the endpoints a run was planned from."""

    def save_scenarios(self, run_id: str, scenarios: Sequence[Scenario]) -> None:
        """Replace a run's scenarios."""

    def save_results(self, run_id: str, results: Sequence[ScenarioResult]) -> None:
        """Replace a run's results."""

    def save_findings(self, run_id: str, findings: Sequence[Finding]) -> None:
        """Replace a run's findings."""

    def get(self, run_id: str) -> Run:
        """Load a run, or raise ``RunNotFoundError``."""

    def recent(self, limit: int = 20) -> list[RunInfo]:
        """List runs, newest first."""

    def interrupt_unfinished(self, owner: RunOwner) -> int:
        """Mark an owner's unfinished runs as interrupted, and count them."""


class SqlRunStore:
    """Keeps runs in a SQLite file, or in memory when there is no path."""

    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            self._engine = create_engine(
                "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
            )
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._engine = create_engine(f"sqlite:///{path}")
        event.listen(self._engine, "connect", _enforce_foreign_keys)
        Base.metadata.create_all(self._engine)

    def __enter__(self) -> Self:
        """Use the store in a ``with`` block to have it closed."""
        return self

    def __exit__(self, *_: object) -> None:
        """Close the database."""
        self.close()

    def close(self) -> None:
        """Close the database."""
        self._engine.dispose()

    def save_info(self, info: RunInfo) -> None:
        """Create a run, or update its status and details."""
        with Session(self._engine) as session, session.begin():
            row = session.get(RunRow, info.id)
            if row is None:
                row = RunRow(id=info.id, index=None)
                session.add(row)
            row.owner = info.owner.value
            row.status = info.status.value
            row.created_at = info.created_at.astimezone(UTC).replace(tzinfo=None)
            row.info = info.model_dump(mode="json")

    def save_index(self, run_id: str, index: EndpointIndex) -> None:
        """Keep the endpoints a run was planned from."""
        with Session(self._engine) as session, session.begin():
            self._row(session, run_id).index = index.model_dump(mode="json")

    def save_scenarios(self, run_id: str, scenarios: Sequence[Scenario]) -> None:
        """Replace a run's scenarios."""
        self._replace(ScenarioRow, run_id, scenarios)

    def save_results(self, run_id: str, results: Sequence[ScenarioResult]) -> None:
        """Replace a run's results."""
        self._replace(ResultRow, run_id, results)

    def save_findings(self, run_id: str, findings: Sequence[Finding]) -> None:
        """Replace a run's findings."""
        self._replace(FindingRow, run_id, findings)

    def get(self, run_id: str) -> Run:
        """Load a run, or raise ``RunNotFoundError``."""
        with Session(self._engine) as session:
            row = self._row(session, run_id)
            return Run.model_validate(
                {
                    "info": row.info,
                    "index": row.index,
                    "scenarios": self._items(session, ScenarioRow, run_id),
                    "results": self._items(session, ResultRow, run_id),
                    "findings": self._items(session, FindingRow, run_id),
                }
            )

    def recent(self, limit: int = 20) -> list[RunInfo]:
        """List runs, newest first."""
        with Session(self._engine) as session:
            query = select(RunRow.info).order_by(RunRow.created_at.desc()).limit(limit)
            return [RunInfo.model_validate(info) for info in session.scalars(query)]

    def interrupt_unfinished(self, owner: RunOwner) -> int:
        """Mark an owner's unfinished runs as interrupted, and count them."""
        with Session(self._engine) as session:
            query = select(RunRow.info).where(
                RunRow.owner == owner.value,
                RunRow.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value]),
            )
            unfinished = [RunInfo.model_validate(info) for info in session.scalars(query)]
        for info in unfinished:
            info.status = RunStatus.INTERRUPTED
            info.error = "The service stopped before this run finished"
            self.save_info(info)
        return len(unfinished)

    @staticmethod
    def _row(session: Session, run_id: str) -> RunRow:
        row = session.get(RunRow, run_id)
        if row is None:
            raise RunNotFoundError(f"There is no run {run_id!r}")
        return row

    @staticmethod
    def _items(
        session: Session, table: type[ScenarioRow | ResultRow | FindingRow], run_id: str
    ) -> list[dict[str, Any]]:
        query = select(table.data).where(table.run_id == run_id).order_by(table.position)
        return list(session.scalars(query))

    def _replace(
        self,
        table: type[ScenarioRow | ResultRow | FindingRow],
        run_id: str,
        records: Sequence[BaseModel],
    ) -> None:
        with Session(self._engine) as session, session.begin():
            self._row(session, run_id)
            session.execute(delete(table).where(table.run_id == run_id))
            session.add_all(
                table(run_id=run_id, position=position, data=record.model_dump(mode="json"))
                for position, record in enumerate(records)
            )


def _enforce_foreign_keys(connection: Any, _: Any) -> None:
    connection.execute("PRAGMA foreign_keys = ON")
