"""Recorded LLMActivity API router mounted under ``/api/ai/activities`` (GH #116)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.activity import (
    ActivityDuplicateError,
    LLMActivity,
    LLMActivityService,
    LLMNotConfiguredError,
    ReplayConflictError,
    canonical_sha256,
    serialize_llm_activity,
)
from app.auth.dependencies import require_role_or_api
from app.auth.models import AgentPrincipal, User
from app.db.session import get_db_session

router = APIRouter(prefix="/ai/activities", tags=["ai-activities"])


def _get_activity_service(request: Request) -> LLMActivityService:
    svc = getattr(request.app.state, "llm_activity_service", None)
    if isinstance(svc, LLMActivityService):
        return svc
    return LLMActivityService()


class LLMActivityExecuteRequest(BaseModel):
    """Request to execute or deterministically replay a schema-constrained LLM step."""

    activity_key: str = Field(min_length=1, max_length=255)
    run_id: str = Field(min_length=1, max_length=255)
    system_prompt: str = ""
    messages: list[dict[str, str]] = Field(default_factory=list)
    prompt: str | None = None
    response_schema: dict[str, Any]
    model: str | None = None
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_repair_rounds: int = Field(default=2, ge=0, le=5)
    replay_if_recorded: bool = True
    strict_replay: bool = False
    behavior_iri: str | None = Field(default=None, max_length=512)
    redact_terms: list[str] = Field(default_factory=list)


class LLMActivityReplayRequest(BaseModel):
    """Request to replay a recorded LLM activity without calling the LLM."""

    run_id: str | None = None
    activity_key: str | None = None
    activity_id: str | None = None
    expected_schema_hash: str | None = None
    expected_prompt_hash: str | None = None
    expected_system_hash: str | None = None
    response_schema: dict[str, Any] | None = None


def _resolve_principal(request: Request, user: User) -> tuple[str, str | None]:
    is_service = bool(getattr(request.state, "is_service_principal", False))
    principal = (
        getattr(request.state, "agent_iri", None)
        if is_service
        else f"urn:sempkm:user:{user.id}"
    ) or f"urn:sempkm:user:{user.id}"
    delegator = (
        getattr(request.state, "delegator_user_iri", None)
        if is_service
        else f"urn:sempkm:user:{user.id}"
    )
    return principal, delegator


async def _allowed_principals_for_caller(
    request: Request, user: User, db: AsyncSession
) -> set[str] | None:
    """Return ``None`` for human owners (unrestricted), or allowed principal IRIs."""
    is_service = bool(getattr(request.state, "is_service_principal", False))
    if is_service:
        agent_iri = getattr(request.state, "agent_iri", None) or f"urn:sempkm:user:{user.id}"
        return {agent_iri}
    if user.role == "owner":
        return None
    user_iri = f"urn:sempkm:user:{user.id}"
    allowed = {user_iri}
    res = await db.execute(
        select(AgentPrincipal.agent_iri).where(
            or_(
                AgentPrincipal.delegator_user_id == user.id,
                AgentPrincipal.delegator_user_iri == user_iri,
            )
        )
    )
    for (agent_iri,) in res.all():
        if agent_iri:
            allowed.add(agent_iri)
    return allowed


def _assert_can_access_activity(
    row: LLMActivity, allowed_principals: set[str] | None
) -> None:
    if allowed_principals is None:
        return
    if row.requesting_principal not in allowed_principals:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this LLM activity",
        )


async def _run_execute(
    body: LLMActivityExecuteRequest,
    request: Request,
    user: User,
    db: AsyncSession,
) -> Any:
    messages = list(body.messages)
    if not messages and body.prompt and body.prompt.strip():
        messages = [{"role": "user", "content": body.prompt}]
    if not messages:
        raise HTTPException(
            status_code=400,
            detail="Either messages or a non-empty prompt is required",
        )

    principal, delegator = _resolve_principal(request, user)
    allowed_principals = await _allowed_principals_for_caller(request, user, db)
    ops_log = getattr(request.app.state, "ops_log_service", None)
    svc = _get_activity_service(request)

    try:
        row, replayed = await svc.execute(
            db,
            run_id=body.run_id,
            activity_key=body.activity_key,
            system_prompt=body.system_prompt,
            messages=messages,
            response_schema=body.response_schema,
            model=body.model,
            temperature=body.temperature,
            max_repair_rounds=body.max_repair_rounds,
            replay_if_recorded=body.replay_if_recorded,
            strict_replay=body.strict_replay,
            requesting_principal=principal,
            delegator_user_iri=delegator,
            behavior_iri=body.behavior_iri,
            ops_log_service=ops_log,
            redact_terms=body.redact_terms,
        )
    except LLMNotConfiguredError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"error": "LLM not configured"},
        )
    except ActivityDuplicateError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": exc.message,
                "detail": exc.message,
                "code": "activity_already_recorded",
                **exc.details,
            },
        )
    except ReplayConflictError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": exc.message,
                "detail": exc.message,
                "code": "replay_hash_mismatch",
                **exc.details,
            },
        )

    _assert_can_access_activity(row, allowed_principals)

    return serialize_llm_activity(
        row,
        replayed=replayed,
        delegator_user_iri=delegator,
        behavior_iri=body.behavior_iri,
    )


@router.post("")
async def execute_activity_root(
    body: LLMActivityExecuteRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> Any:
    """Execute (or replay by ``(run_id, activity_key)``) a recorded LLM activity."""
    return await _run_execute(body, request, user, db)


@router.post("/execute")
async def execute_activity(
    body: LLMActivityExecuteRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> Any:
    """Execute (or replay by ``(run_id, activity_key)``) a recorded LLM activity."""
    return await _run_execute(body, request, user, db)


@router.post("/replay")
async def replay_activity(
    body: LLMActivityReplayRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> Any:
    """Deterministically replay a previously recorded LLM activity without calling the LLM."""
    svc = _get_activity_service(request)
    row = None
    if body.activity_id:
        row = await svc.get_by_id_or_iri(db, body.activity_id)
    elif body.run_id and body.activity_key:
        row = await svc.get_by_run_and_key(db, body.run_id, body.activity_key)
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either activity_id or both run_id and activity_key",
        )

    if row is None:
        raise HTTPException(status_code=404, detail="Recorded LLM activity not found")

    allowed_principals = await _allowed_principals_for_caller(request, user, db)
    _assert_can_access_activity(row, allowed_principals)

    expected_schema_hash = body.expected_schema_hash
    if expected_schema_hash is None and body.response_schema is not None:
        expected_schema_hash = canonical_sha256(body.response_schema)

    if expected_schema_hash and expected_schema_hash != row.schema_hash:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": "Recorded schema_hash does not match replay expectation",
                "code": "replay_hash_mismatch",
                "recorded_schema_hash": row.schema_hash,
                "expected_schema_hash": expected_schema_hash,
            },
        )
    if body.expected_prompt_hash and body.expected_prompt_hash != row.prompt_hash:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": "Recorded prompt_hash does not match replay expectation",
                "code": "replay_hash_mismatch",
                "recorded_prompt_hash": row.prompt_hash,
                "expected_prompt_hash": body.expected_prompt_hash,
            },
        )
    if body.expected_system_hash and body.expected_system_hash != row.system_hash:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": "Recorded system_hash does not match replay expectation",
                "code": "replay_hash_mismatch",
                "recorded_system_hash": row.system_hash,
                "expected_system_hash": body.expected_system_hash,
            },
        )

    return serialize_llm_activity(row, replayed=True)


@router.get("")
async def list_activities(
    run_id: str | None = Query(default=None),
    activity_key: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    model_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    request: Request = None,  # type: ignore[assignment]
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List recorded LLM activities scoped to the caller's principal/delegation."""
    allowed_principals = await _allowed_principals_for_caller(request, user, db)
    svc = _get_activity_service(request)
    rows = await svc.list_activities(
        db,
        run_id=run_id,
        activity_key=activity_key,
        status_filter=status_filter,
        model_id=model_id,
        allowed_principals=allowed_principals,
        limit=limit,
        offset=offset,
    )
    return [serialize_llm_activity(r, replayed=False) for r in rows]


@router.get("/{activity_id}")
async def inspect_activity(
    activity_id: str,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Inspect a single recorded LLM activity by UUID or IRI (scoped by principal)."""
    svc = _get_activity_service(request)
    row = await svc.get_by_id_or_iri(db, activity_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Recorded LLM activity not found")
    allowed_principals = await _allowed_principals_for_caller(request, user, db)
    _assert_can_access_activity(row, allowed_principals)
    return serialize_llm_activity(row, replayed=False)
