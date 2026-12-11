"""PersonaService — CRUD + activation + state management for workspace personas.

Provides async methods for creating, listing, updating, deleting, activating,
and saving state for workspace personas stored in SQLite. Enforces the
single-active-persona-per-user constraint.
"""

import json
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.persona.models import Persona

logger = logging.getLogger(__name__)

_UNSET = object()


def _parse_layout_dict(layout_json: str | None) -> dict:
    """Safely parse Persona.layout_json into a dict."""
    if not layout_json:
        return {}
    try:
        parsed = json.loads(layout_json)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def extract_layout_metadata(layout_json: str | None) -> tuple[str | None, str | None]:
    """Extract (home_dashboard_id, source_model) metadata stored inside layout_json."""
    data = _parse_layout_dict(layout_json)
    home_id = data.get("home_dashboard_id")
    source_model = data.get("source_model")
    return (
        home_id.strip() if isinstance(home_id, str) and home_id.strip() else None,
        source_model.strip() if isinstance(source_model, str) and source_model.strip() else None,
    )


def merge_layout_metadata(
    layout_json: str | None,
    *,
    home_dashboard_id=_UNSET,
    source_model=_UNSET,
) -> str:
    """Merge home_dashboard_id/source_model metadata into layout_json.

    Preserves exact ``layout_json`` formatting (including ``"{}"``) when no
    metadata updates are requested and no metadata keys exist.
    """
    if home_dashboard_id is _UNSET and source_model is _UNSET:
        return layout_json or "{}"

    existing_home, existing_model = extract_layout_metadata(layout_json)
    target_home = existing_home if home_dashboard_id is _UNSET else (
        home_dashboard_id.strip()
        if isinstance(home_dashboard_id, str) and home_dashboard_id.strip()
        else None
    )
    target_model = existing_model if source_model is _UNSET else (
        source_model.strip()
        if isinstance(source_model, str) and source_model.strip()
        else None
    )

    if target_home is None and target_model is None and not existing_home and not existing_model:
        return layout_json or "{}"

    data = _parse_layout_dict(layout_json)
    if target_home is not None:
        data["home_dashboard_id"] = target_home
    else:
        data.pop("home_dashboard_id", None)
    if target_model is not None:
        data["source_model"] = target_model
    else:
        data.pop("source_model", None)

    return json.dumps(data) if data else "{}"


@dataclass
class PersonaData:
    """Lightweight read model for a persona."""

    id: str
    user_id: str
    name: str
    layout_json: str
    sidebar_positions_json: str
    explorer_mode: str
    is_active: bool
    created_at: str
    updated_at: str
    home_dashboard_id: str | None = None
    source_model: str | None = None


class PersonaService:
    """Service for persona CRUD operations and workspace state management."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    async def create(
        self,
        user_id: uuid.UUID,
        name: str,
        layout_json: str = "",
        sidebar_positions_json: str = "",
        explorer_mode: str = "by-type",
        home_dashboard_id: str | None = None,
        source_model: str | None = None,
    ) -> PersonaData:
        """Create a new persona.

        Args:
            user_id: Owner's UUID.
            name: Display name for the persona.
            layout_json: Serialized dockview layout.
            sidebar_positions_json: Serialized sidebar positions.
            explorer_mode: Explorer grouping mode.
            home_dashboard_id: Optional dashboard UUID to open when activated.
            source_model: Optional Mental Model ID when bundled by a model.

        Returns:
            Created persona data.
        """
        effective_layout = layout_json or "{}"
        if home_dashboard_id is not None or source_model is not None:
            effective_layout = merge_layout_metadata(
                effective_layout,
                home_dashboard_id=home_dashboard_id,
                source_model=source_model,
            )

        persona = Persona(
            id=uuid.uuid4(),
            user_id=user_id,
            name=name,
            layout_json=effective_layout,
            sidebar_positions_json=sidebar_positions_json or "{}",
            explorer_mode=explorer_mode,
            is_active=False,
        )

        async with self._session_factory() as session:
            session.add(persona)
            await session.commit()
            await session.refresh(persona)
            logger.info("Persona created: %s (user=%s)", persona.name, user_id)
            return self._to_data(persona)

    async def list_for_user(self, user_id: uuid.UUID) -> list[PersonaData]:
        """List all personas for a user, ordered by name."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(Persona)
                .where(Persona.user_id == user_id)
                .order_by(Persona.name)
            )
            personas = result.scalars().all()
            return [self._to_data(p) for p in personas]

    async def get(self, persona_id: uuid.UUID) -> PersonaData | None:
        """Get a persona by ID. Returns None if not found."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(Persona).where(Persona.id == persona_id)
            )
            persona = result.scalar_one_or_none()
            return self._to_data(persona) if persona else None

    async def update(
        self,
        persona_id: uuid.UUID,
        user_id: uuid.UUID,
        **updates,
    ) -> PersonaData | None:
        """Update a persona's name. Returns None if not found or wrong user.

        Args:
            persona_id: Persona UUID.
            user_id: Must match owner for authorization.
            **updates: Fields to update (only 'name' is accepted).

        Returns:
            Updated persona data, or None if not found/unauthorized.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(Persona).where(
                    Persona.id == persona_id,
                    Persona.user_id == user_id,
                )
            )
            persona = result.scalar_one_or_none()
            if not persona:
                logger.warning(
                    "Persona update failed: not found or wrong user (id=%s, user=%s)",
                    persona_id,
                    user_id,
                )
                return None

            if "name" in updates:
                persona.name = updates["name"]
            if "home_dashboard_id" in updates:
                persona.layout_json = merge_layout_metadata(
                    persona.layout_json,
                    home_dashboard_id=updates["home_dashboard_id"],
                )

            await session.commit()
            await session.refresh(persona)
            return self._to_data(persona)

    async def delete(self, persona_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Delete a persona. If it was active, activates first remaining persona.

        Returns:
            True if deleted, False if not found or wrong user.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(Persona).where(
                    Persona.id == persona_id,
                    Persona.user_id == user_id,
                )
            )
            persona = result.scalar_one_or_none()
            if not persona:
                return False

            was_active = persona.is_active
            await session.delete(persona)
            await session.flush()

            # If the deleted persona was active, activate the first remaining one
            if was_active:
                remaining = await session.execute(
                    select(Persona)
                    .where(Persona.user_id == user_id)
                    .order_by(Persona.name)
                    .limit(1)
                )
                next_persona = remaining.scalar_one_or_none()
                if next_persona:
                    next_persona.is_active = True
                    logger.info(
                        "Persona auto-activated after delete: %s", next_persona.name
                    )

            await session.commit()
            logger.info("Persona deleted: id=%s (user=%s)", persona_id, user_id)
            return True

    async def activate(
        self, persona_id: uuid.UUID, user_id: uuid.UUID
    ) -> PersonaData | None:
        """Activate a persona, deactivating all others for the user.

        Enforces the single-active-persona constraint: deactivate all,
        then activate the requested one.

        Returns:
            Activated persona data, or None if not found/wrong user.
        """
        async with self._session_factory() as session:
            # Verify the target persona exists and belongs to user
            result = await session.execute(
                select(Persona).where(
                    Persona.id == persona_id,
                    Persona.user_id == user_id,
                )
            )
            persona = result.scalar_one_or_none()
            if not persona:
                logger.warning(
                    "Persona activate failed: not found or wrong user (id=%s, user=%s)",
                    persona_id,
                    user_id,
                )
                return None

            # Deactivate all user's personas
            await session.execute(
                update(Persona)
                .where(Persona.user_id == user_id)
                .values(is_active=False)
            )

            # Activate the target
            persona.is_active = True
            await session.commit()
            await session.refresh(persona)
            logger.info("Persona activated: %s (user=%s)", persona.name, user_id)
            return self._to_data(persona)

    async def get_active(self, user_id: uuid.UUID) -> PersonaData | None:
        """Get the user's active persona. Returns None if no persona is active."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(Persona).where(
                    Persona.user_id == user_id,
                    Persona.is_active == True,  # noqa: E712
                )
            )
            persona = result.scalar_one_or_none()
            return self._to_data(persona) if persona else None

    async def save_state(
        self,
        persona_id: uuid.UUID,
        user_id: uuid.UUID,
        layout_json: str | None = None,
        sidebar_positions_json: str | None = None,
        explorer_mode: str | None = None,
        home_dashboard_id=_UNSET,
        source_model=_UNSET,
    ) -> PersonaData | None:
        """Save workspace state to a persona. Only updates provided fields.

        Preserves existing ``home_dashboard_id`` and ``source_model`` metadata
        when ``layout_json`` is updated without explicit overrides.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(Persona).where(
                    Persona.id == persona_id,
                    Persona.user_id == user_id,
                )
            )
            persona = result.scalar_one_or_none()
            if not persona:
                logger.warning(
                    "Persona save_state failed: not found or wrong user (id=%s, user=%s)",
                    persona_id,
                    user_id,
                )
                return None

            existing_home, existing_model = extract_layout_metadata(persona.layout_json)

            if layout_json is not None:
                incoming_home, incoming_model = extract_layout_metadata(layout_json)
                target_home = (
                    (incoming_home if incoming_home is not None else existing_home)
                    if home_dashboard_id is _UNSET
                    else home_dashboard_id
                )
                target_model = (
                    (incoming_model if incoming_model is not None else existing_model)
                    if source_model is _UNSET
                    else source_model
                )
                if target_home is not None or target_model is not None:
                    persona.layout_json = merge_layout_metadata(
                        layout_json,
                        home_dashboard_id=target_home,
                        source_model=target_model,
                    )
                else:
                    persona.layout_json = layout_json
            elif home_dashboard_id is not _UNSET or source_model is not _UNSET:
                persona.layout_json = merge_layout_metadata(
                    persona.layout_json,
                    home_dashboard_id=home_dashboard_id,
                    source_model=source_model,
                )

            if sidebar_positions_json is not None:
                persona.sidebar_positions_json = sidebar_positions_json
            if explorer_mode is not None:
                persona.explorer_mode = explorer_mode

            await session.commit()
            await session.refresh(persona)
            return self._to_data(persona)

    async def upsert_model_persona(
        self,
        model_id: str,
        name: str,
        explorer_mode: str = "by-type",
        home_dashboard_id: str | None = None,
        layout_json: str = "",
        sidebar_positions_json: str = "",
        user_id: uuid.UUID | None = None,
    ) -> int:
        """Idempotently create or update a model-bundled persona for target user(s).

        Returns the number of newly created Persona rows.
        """
        created_count = 0
        async with self._session_factory() as session:
            if user_id is not None:
                target_user_ids = [user_id]
            else:
                res = await session.execute(select(User.id))
                target_user_ids = list(res.scalars().all())

            for uid in target_user_ids:
                res = await session.execute(
                    select(Persona).where(Persona.user_id == uid)
                )
                existing = None
                for p in res.scalars().all():
                    _, p_model = extract_layout_metadata(p.layout_json)
                    if p_model == model_id and p.name == name:
                        existing = p
                        break

                if existing is not None:
                    base_layout = layout_json if layout_json else existing.layout_json
                    existing.layout_json = merge_layout_metadata(
                        base_layout,
                        home_dashboard_id=home_dashboard_id,
                        source_model=model_id,
                    )
                    existing.explorer_mode = explorer_mode or existing.explorer_mode
                    if sidebar_positions_json:
                        existing.sidebar_positions_json = sidebar_positions_json
                else:
                    merged_layout = merge_layout_metadata(
                        layout_json or "{}",
                        home_dashboard_id=home_dashboard_id,
                        source_model=model_id,
                    )
                    session.add(
                        Persona(
                            id=uuid.uuid4(),
                            user_id=uid,
                            name=name,
                            layout_json=merged_layout,
                            sidebar_positions_json=sidebar_positions_json or "{}",
                            explorer_mode=explorer_mode or "by-type",
                            is_active=False,
                        )
                    )
                    created_count += 1

            await session.commit()
        return created_count

    async def delete_by_model(self, model_id: str) -> int:
        """Delete all personas tagged with ``source_model == model_id``.

        If a user's active persona is deleted, auto-activates the first remaining
        persona for that user. Returns the count of deleted rows.
        """
        deleted_count = 0
        affected_users_needing_active: set[uuid.UUID] = set()
        async with self._session_factory() as session:
            res = await session.execute(select(Persona))
            for persona in res.scalars().all():
                _, p_model = extract_layout_metadata(persona.layout_json)
                if p_model == model_id:
                    if persona.is_active:
                        affected_users_needing_active.add(persona.user_id)
                    await session.delete(persona)
                    deleted_count += 1

            if deleted_count:
                await session.flush()
                for uid in affected_users_needing_active:
                    rem = await session.execute(
                        select(Persona)
                        .where(Persona.user_id == uid)
                        .order_by(Persona.name)
                        .limit(1)
                    )
                    next_p = rem.scalar_one_or_none()
                    if next_p is not None:
                        next_p.is_active = True
                await session.commit()

        return deleted_count

    @staticmethod
    def _to_data(persona: Persona) -> PersonaData:
        """Convert a Persona ORM instance to a PersonaData read model."""
        layout_str = persona.layout_json or "{}"
        home_dashboard_id, source_model = extract_layout_metadata(layout_str)
        return PersonaData(
            id=str(persona.id),
            user_id=str(persona.user_id),
            name=persona.name,
            layout_json=layout_str,
            sidebar_positions_json=persona.sidebar_positions_json or "{}",
            explorer_mode=persona.explorer_mode or "by-type",
            is_active=persona.is_active,
            created_at=persona.created_at.isoformat() if persona.created_at else "",
            updated_at=persona.updated_at.isoformat() if persona.updated_at else "",
            home_dashboard_id=home_dashboard_id,
            source_model=source_model,
        )
