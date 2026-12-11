"""WorkflowService — CRUD operations for WorkflowSpec.

Mirrors DashboardService pattern for consistency.
"""

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.workflow.models import (
    WorkflowRun,
    WorkflowSpec,
    VALID_RUN_STATUSES,
    VALID_STEP_TYPES,
)

logger = logging.getLogger(__name__)


@dataclass
class WorkflowData:
    """Lightweight read model for a workflow."""

    id: str
    user_id: str
    name: str
    description: str
    steps: list[dict] = field(default_factory=list)
    source_model: str | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass
class WorkflowRunData:
    """Lightweight read model for a persisted WorkflowRun."""

    id: str
    workflow_id: str
    user_id: str
    case_id: str
    session_id: str | None = None
    status: str = "running"
    current_step: int = 0
    step_events: list[dict] = field(default_factory=list)
    started_at: str = ""
    completed_at: str | None = None


class WorkflowService:
    """Service for workflow CRUD operations."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    async def create(
        self,
        user_id: uuid.UUID,
        name: str,
        steps: list[dict] | None = None,
        description: str = "",
        source_model: str | None = None,
    ) -> WorkflowData:
        """Create a new workflow.

        Args:
            user_id: Owner's UUID.
            name: Display name.
            steps: List of step configurations.
            description: Optional description.

        Returns:
            Created workflow data.

        Raises:
            ValueError: If step types are invalid.
        """
        steps = steps or []
        for step in steps:
            if step.get("type") not in VALID_STEP_TYPES:
                raise ValueError(f"Invalid step type: {step.get('type')}. Must be one of {VALID_STEP_TYPES}")

        workflow_id = uuid.uuid4()
        spec = WorkflowSpec(
            id=workflow_id,
            user_id=user_id,
            name=name,
            description=description,
            steps_json=json.dumps(steps),
            source_model=source_model,
        )

        async with self._session_factory() as session:
            session.add(spec)
            await session.commit()
            await session.refresh(spec)
            return self._to_data(spec)

    async def get(self, workflow_id: uuid.UUID) -> WorkflowData | None:
        """Get a workflow by ID."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(WorkflowSpec).where(WorkflowSpec.id == workflow_id)
            )
            spec = result.scalar_one_or_none()
            return self._to_data(spec) if spec else None

    async def get_for_user(
        self, workflow_id: uuid.UUID, user_id: uuid.UUID
    ) -> WorkflowData | None:
        """Get a workflow by ID only if owned by *user_id*."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(WorkflowSpec).where(
                    WorkflowSpec.id == workflow_id,
                    WorkflowSpec.user_id == user_id,
                )
            )
            spec = result.scalar_one_or_none()
            return self._to_data(spec) if spec else None

    async def list_for_user(self, user_id: uuid.UUID) -> list[WorkflowData]:
        """List all workflows owned by a user."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(WorkflowSpec)
                .where(WorkflowSpec.user_id == user_id)
                .order_by(WorkflowSpec.name)
            )
            specs = result.scalars().all()
            return [self._to_data(s) for s in specs]

    async def update(
        self,
        workflow_id: uuid.UUID,
        user_id: uuid.UUID,
        **updates,
    ) -> WorkflowData | None:
        """Update a workflow. Only updates provided fields."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(WorkflowSpec).where(
                    WorkflowSpec.id == workflow_id,
                    WorkflowSpec.user_id == user_id,
                )
            )
            spec = result.scalar_one_or_none()
            if not spec:
                return None

            if "name" in updates:
                spec.name = updates["name"]
            if "description" in updates:
                spec.description = updates["description"]
            if "steps" in updates:
                steps = updates["steps"]
                for step in steps:
                    if step.get("type") not in VALID_STEP_TYPES:
                        raise ValueError(f"Invalid step type: {step.get('type')}")
                spec.steps_json = json.dumps(steps)

            await session.commit()
            await session.refresh(spec)
            return self._to_data(spec)

    async def delete(self, workflow_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Delete a workflow. Returns True if deleted."""
        async with self._session_factory() as session:
            result = await session.execute(
                delete(WorkflowSpec).where(
                    WorkflowSpec.id == workflow_id,
                    WorkflowSpec.user_id == user_id,
                )
            )
            await session.commit()
            return result.rowcount > 0

    async def delete_by_model(self, model_id: str) -> int:
        """Delete all workflows sourced from a specific model.

        Args:
            model_id: The model identifier (e.g. 'basic-pkm').

        Returns:
            Number of workflows deleted.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                delete(WorkflowSpec).where(
                    WorkflowSpec.source_model == model_id
                )
            )
            await session.commit()
            return result.rowcount

    async def list_by_model(self, model_id: str) -> list[WorkflowData]:
        """List all workflows sourced from a specific model.

        Args:
            model_id: The model identifier (e.g. 'basic-pkm').

        Returns:
            List of workflow data for the given model.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(WorkflowSpec)
                .where(WorkflowSpec.source_model == model_id)
                .order_by(WorkflowSpec.name)
            )
            specs = result.scalars().all()
            return [self._to_data(s) for s in specs]

    @staticmethod
    def _to_data(spec: WorkflowSpec) -> WorkflowData:
        """Convert ORM instance to read model."""
        try:
            steps = json.loads(spec.steps_json) if spec.steps_json else []
        except (json.JSONDecodeError, TypeError):
            steps = []

        return WorkflowData(
            id=str(spec.id),
            user_id=str(spec.user_id),
            name=spec.name,
            description=spec.description or "",
            steps=steps,
            source_model=spec.source_model,
            created_at=spec.created_at.isoformat() if spec.created_at else "",
            updated_at=spec.updated_at.isoformat() if spec.updated_at else "",
        )

    # ── Durable WorkflowRun persistence ──────────────────────────────────

    async def start_run(
        self,
        workflow_id: uuid.UUID,
        user_id: uuid.UUID,
        case_id: str | None = None,
        session_id: str | None = None,
    ) -> WorkflowRunData | None:
        """Create and persist a new WorkflowRun for *workflow_id*.

        Returns None if the workflow does not exist.
        """
        async with self._session_factory() as session:
            wf_res = await session.execute(
                select(WorkflowSpec).where(WorkflowSpec.id == workflow_id)
            )
            spec = wf_res.scalar_one_or_none()
            if spec is None:
                return None

            now_iso = datetime.now(timezone.utc).isoformat()
            resolved_case = (case_id or "").strip() or f"case-{uuid.uuid4()}"
            initial_events = [
                {
                    "step": 0,
                    "event": "started",
                    "timestamp": now_iso,
                }
            ]
            run = WorkflowRun(
                id=uuid.uuid4(),
                workflow_id=workflow_id,
                user_id=user_id,
                case_id=resolved_case,
                session_id=session_id,
                status="running",
                current_step=0,
                step_events_json=json.dumps(initial_events),
                started_at=datetime.now(timezone.utc),
            )
            session.add(run)
            await session.commit()
            await session.refresh(run)
            return self._run_to_data(run)

    async def get_run(
        self, run_id: uuid.UUID, user_id: uuid.UUID | None = None
    ) -> WorkflowRunData | None:
        """Fetch a persisted WorkflowRun by ID (optionally scoped to user_id)."""
        async with self._session_factory() as session:
            stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
            if user_id is not None:
                stmt = stmt.where(WorkflowRun.user_id == user_id)
            result = await session.execute(stmt)
            run = result.scalar_one_or_none()
            return self._run_to_data(run) if run else None

    async def list_runs(
        self,
        user_id: uuid.UUID,
        workflow_id: uuid.UUID | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[WorkflowRunData]:
        """List persisted WorkflowRuns for *user_id*, newest first."""
        async with self._session_factory() as session:
            stmt = select(WorkflowRun).where(WorkflowRun.user_id == user_id)
            if workflow_id is not None:
                stmt = stmt.where(WorkflowRun.workflow_id == workflow_id)
            if status is not None:
                stmt = stmt.where(WorkflowRun.status == status)
            stmt = stmt.order_by(WorkflowRun.started_at.desc()).limit(max(1, min(limit, 500)))
            result = await session.execute(stmt)
            return [self._run_to_data(r) for r in result.scalars().all()]

    async def advance_run(
        self,
        run_id: uuid.UUID,
        user_id: uuid.UUID,
        step_index: int,
        event: str = "step_visited",
        metadata: dict | None = None,
    ) -> WorkflowRunData | None:
        """Advance a persisted run's current_step and append a step event."""
        if step_index < 0:
            raise ValueError("step_index must be >= 0")

        async with self._session_factory() as session:
            res = await session.execute(
                select(WorkflowRun).where(
                    WorkflowRun.id == run_id,
                    WorkflowRun.user_id == user_id,
                )
            )
            run = res.scalar_one_or_none()
            if run is None:
                return None

            try:
                events = json.loads(run.step_events_json) if run.step_events_json else []
            except (json.JSONDecodeError, TypeError):
                events = []

            entry: dict = {
                "step": step_index,
                "event": event,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            if metadata:
                entry["metadata"] = metadata
            events.append(entry)

            run.current_step = step_index
            run.step_events_json = json.dumps(events)
            await session.commit()
            await session.refresh(run)
            return self._run_to_data(run)

    async def complete_run(
        self,
        run_id: uuid.UUID,
        user_id: uuid.UUID,
        status: str = "completed",
    ) -> WorkflowRunData | None:
        """Mark a workflow run as completed, abandoned, or failed."""
        if status not in VALID_RUN_STATUSES or status == "running":
            raise ValueError(
                f"Invalid completion status: {status!r}. Must be one of ['abandoned', 'completed', 'failed']"
            )

        async with self._session_factory() as session:
            res = await session.execute(
                select(WorkflowRun).where(
                    WorkflowRun.id == run_id,
                    WorkflowRun.user_id == user_id,
                )
            )
            run = res.scalar_one_or_none()
            if run is None:
                return None

            try:
                events = json.loads(run.step_events_json) if run.step_events_json else []
            except (json.JSONDecodeError, TypeError):
                events = []

            now = datetime.now(timezone.utc)
            events.append(
                {
                    "step": run.current_step,
                    "event": status,
                    "timestamp": now.isoformat(),
                }
            )
            run.status = status
            run.completed_at = now
            run.step_events_json = json.dumps(events)
            await session.commit()
            await session.refresh(run)
            return self._run_to_data(run)

    @staticmethod
    def _run_to_data(run: WorkflowRun) -> WorkflowRunData:
        """Convert WorkflowRun ORM instance to WorkflowRunData."""
        try:
            events = json.loads(run.step_events_json) if run.step_events_json else []
        except (json.JSONDecodeError, TypeError):
            events = []

        return WorkflowRunData(
            id=str(run.id),
            workflow_id=str(run.workflow_id),
            user_id=str(run.user_id),
            case_id=run.case_id,
            session_id=run.session_id,
            status=run.status,
            current_step=run.current_step,
            step_events=events,
            started_at=run.started_at.isoformat() if run.started_at else "",
            completed_at=run.completed_at.isoformat() if run.completed_at else None,
        )
