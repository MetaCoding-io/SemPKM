"""Recorded schema-constrained LLMActivity layer (GH #116).

Implements ``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §2.5 & §9.9 Step 6
and ``SEMANTIC-AGENTS-EPIC.md`` §7.6 / §12.0 / AGT-40:

- Persistent SQLite ``llm_activities`` ledger uniquely keyed by
  ``(run_id, activity_key)`` for deterministic replay on resume without
  re-calling the LLM.
- Zero-dependency JSON Schema validation over LLM outputs with a bounded
  validation-error repair loop and structured refusal on exhaustion.
- Sensitive token/key redaction before persisting ``redacted_prompt_json``.
- Token & latency metering plus dual-linked ``prov:Activity`` metadata
  recorded in ``urn:sempkm:ops-log`` via ``OperationsLogService``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.config import TIMEOUT_LLM_SHORT
from app.db.base import Base
from app.services.llm import LLMConfigService

logger = logging.getLogger(__name__)

CompletionFn = Callable[
    [str, list[dict[str, str]], float],
    Awaitable[dict[str, Any]],
]

_MAX_REPAIR_ROUNDS_CAP = 5

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]+=*", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\bspkm_agent_[A-Za-z0-9_-]{8,}\b"), "[REDACTED_AGENT_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[REDACTED_API_KEY]"),
    (
        re.compile(r"(?i)\b(api_key|apikey|secret_key|password|token)\s*([:=])\s*([^\s,\"']+)"),
        r"\1\2[REDACTED]",
    ),
]


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt.replace(tzinfo=UTC).isoformat()


def canonical_sha256(value: Any) -> str:
    """Compute canonical SHA-256 hex digest of a string or JSON-serializable object."""
    if isinstance(value, str):
        raw = value
    else:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def redact_sensitive_text(text: str, extra_terms: list[str] | None = None) -> str:
    """Scrub secrets, Bearer tokens, and caller-specified sensitive terms."""
    out = text
    for pattern, replacement in _REDACTION_PATTERNS:
        out = pattern.sub(replacement, out)
    for term in extra_terms or []:
        if term and len(term) >= 4:
            out = out.replace(term, "[REDACTED]")
    return out


def redact_messages(
    system_prompt: str,
    messages: list[dict[str, str]],
    extra_terms: list[str] | None = None,
) -> dict[str, Any]:
    """Return a secret-redacted representation of system prompt and chat messages."""
    return {
        "system": redact_sensitive_text(system_prompt, extra_terms=extra_terms),
        "messages": [
            {
                "role": str(m.get("role", "user")),
                "content": redact_sensitive_text(
                    str(m.get("content", "")), extra_terms=extra_terms
                ),
            }
            for m in messages
        ],
    }


# ---------------------------------------------------------------------------
# SQLAlchemy ORM Model (must match migration 029_agent_approvals_and_llm_activities.py)
# ---------------------------------------------------------------------------


class LLMActivity(Base):
    """Persisted record of a schema-constrained LLM invocation for deterministic replay."""

    __tablename__ = "llm_activities"
    __table_args__ = (
        UniqueConstraint("run_id", "activity_key", name="uq_llm_activities_run_key"),
        Index("ix_llm_activities_run_id", "run_id"),
        Index("ix_llm_activities_activity_key", "activity_key"),
        Index("ix_llm_activities_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_iri: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    activity_key: Mapped[str] = mapped_column(String(255), nullable=False)
    run_id: Mapped[str] = mapped_column(String(255), nullable=False)
    model_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    system_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    redacted_prompt_json: Mapped[str] = mapped_column(Text(), default="{}", nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer(), default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer(), default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer(), default=0, nullable=False)
    repair_rounds: Mapped[int] = mapped_column(Integer(), default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    output_json: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    prov_activity_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    requesting_principal: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def output(self) -> Any:
        if self.output_json is None:
            return None
        try:
            return json.loads(self.output_json)
        except Exception:
            return self.output_json

    @property
    def redacted_prompt(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.redacted_prompt_json or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}


# ---------------------------------------------------------------------------
# JSON extraction & zero-dependency JSON Schema validator
# ---------------------------------------------------------------------------


def extract_json_payload(content: str) -> tuple[Any, str | None]:
    """Parse JSON from raw LLM text, markdown fences, or outermost delimiters."""
    if not isinstance(content, str) or not content.strip():
        return None, "Empty LLM response"

    stripped = content.strip()
    try:
        return json.loads(stripped), None
    except (json.JSONDecodeError, TypeError):
        pass

    fence_match = re.search(
        r"```(?:json)?\s*\n?(.*?)\n?\s*```", stripped, re.DOTALL | re.IGNORECASE
    )
    if fence_match:
        try:
            return json.loads(fence_match.group(1).strip()), None
        except (json.JSONDecodeError, TypeError):
            pass

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        first = stripped.find(open_ch)
        last = stripped.rfind(close_ch)
        if first != -1 and last > first:
            try:
                return json.loads(stripped[first : last + 1]), None
            except (json.JSONDecodeError, TypeError):
                pass

    return None, "Response is not valid JSON"


def _matches_json_type(value: Any, expected_type: str) -> bool:
    if expected_type == "null":
        return value is None
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def _resolve_ref(ref: str, root_schema: dict[str, Any]) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    parts = ref[2:].split("/")
    cur: Any = root_schema
    for part in parts:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur if isinstance(cur, dict) else None


def validate_json_schema(
    instance: Any,
    schema: dict[str, Any],
    *,
    root_schema: dict[str, Any] | None = None,
    path: str = "$",
    _seen_refs: frozenset[tuple[str, int]] = frozenset(),
) -> list[str]:
    """Validate ``instance`` against JSON Schema ``schema``, returning error messages."""
    if not isinstance(schema, dict):
        return []
    root = root_schema if root_schema is not None else schema
    errors: list[str] = []

    ref = schema.get("$ref")
    ref_key = (ref, id(instance)) if isinstance(ref, str) else None
    if isinstance(ref, str) and ref_key is not None and ref_key not in _seen_refs:
        target = _resolve_ref(ref, root)
        if target is None:
            return [f"{path}: unresolvable $ref {ref!r}"]
        errors.extend(
            validate_json_schema(
                instance,
                target,
                root_schema=root,
                path=path,
                _seen_refs=_seen_refs | {ref_key},
            )
        )
        # Continue validating sibling keywords (JSON Schema 2020-12)

    if "const" in schema:
        expected = schema["const"]
        if instance != expected or type(instance) is not type(expected):
            # Allow int/float numeric equality except bool vs int
            if not (
                isinstance(instance, (int, float))
                and isinstance(expected, (int, float))
                and not isinstance(instance, bool)
                and not isinstance(expected, bool)
                and instance == expected
            ):
                errors.append(f"{path}: expected const {expected!r}, got {instance!r}")

    if "enum" in schema and isinstance(schema["enum"], list):
        matched = False
        for candidate in schema["enum"]:
            if isinstance(candidate, bool) or isinstance(instance, bool):
                if type(candidate) is type(instance) and candidate == instance:
                    matched = True
                    break
            elif instance == candidate:
                matched = True
                break
        if not matched:
            errors.append(
                f"{path}: value {instance!r} is not one of enum {schema['enum']!r}"
            )

    if "type" in schema:
        expected_types = (
            schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        )
        if not any(_matches_json_type(instance, str(t)) for t in expected_types):
            errors.append(
                f"{path}: expected type {schema['type']!r}, got {type(instance).__name__}"
            )
            return errors

    if "allOf" in schema and isinstance(schema["allOf"], list):
        for sub in schema["allOf"]:
            errors.extend(
                validate_json_schema(
                    instance,
                    sub,
                    root_schema=root,
                    path=path,
                    _seen_refs=_seen_refs,
                )
            )

    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        if not any(
            not validate_json_schema(
                instance,
                sub,
                root_schema=root,
                path=path,
                _seen_refs=_seen_refs,
            )
            for sub in schema["anyOf"]
        ):
            errors.append(f"{path}: value does not match any schema in anyOf")

    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        matches = sum(
            1
            for sub in schema["oneOf"]
            if not validate_json_schema(
                instance,
                sub,
                root_schema=root,
                path=path,
                _seen_refs=_seen_refs,
            )
        )
        if matches != 1:
            errors.append(
                f"{path}: value must match exactly 1 schema in oneOf (matched {matches})"
            )

    if "not" in schema and isinstance(schema["not"], dict):
        if not validate_json_schema(
            instance,
            schema["not"],
            root_schema=root,
            path=path,
            _seen_refs=_seen_refs,
        ):
            errors.append(f"{path}: value must not match negated schema")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < int(schema["minLength"]):
            errors.append(
                f"{path}: string length {len(instance)} < minLength {schema['minLength']}"
            )
        if "maxLength" in schema and len(instance) > int(schema["maxLength"]):
            errors.append(
                f"{path}: string length {len(instance)} > maxLength {schema['maxLength']}"
            )
        if "pattern" in schema and isinstance(schema["pattern"], str):
            if re.search(schema["pattern"], instance) is None:
                errors.append(
                    f"{path}: string {instance!r} does not match pattern {schema['pattern']!r}"
                )

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} > maximum {schema['maximum']}")
        excl_min = schema.get("exclusiveMinimum")
        if isinstance(excl_min, bool):
            if excl_min and "minimum" in schema and instance <= schema["minimum"]:
                errors.append(f"{path}: {instance} <= exclusive minimum {schema['minimum']}")
        elif isinstance(excl_min, (int, float)) and instance <= excl_min:
            errors.append(f"{path}: {instance} <= exclusiveMinimum {excl_min}")
        excl_max = schema.get("exclusiveMaximum")
        if isinstance(excl_max, bool):
            if excl_max and "maximum" in schema and instance >= schema["maximum"]:
                errors.append(f"{path}: {instance} >= exclusive maximum {schema['maximum']}")
        elif isinstance(excl_max, (int, float)) and instance >= excl_max:
            errors.append(f"{path}: {instance} >= exclusiveMaximum {excl_max}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < int(schema["minItems"]):
            errors.append(
                f"{path}: array length {len(instance)} < minItems {schema['minItems']}"
            )
        if "maxItems" in schema and len(instance) > int(schema["maxItems"]):
            errors.append(
                f"{path}: array length {len(instance)} > maxItems {schema['maxItems']}"
            )
        if schema.get("uniqueItems"):
            seen_items = [
                json.dumps(item, sort_keys=True, separators=(",", ":"))
                for item in instance
            ]
            if len(seen_items) != len(set(seen_items)):
                errors.append(f"{path}: array items must be unique")
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for idx, item in enumerate(instance):
                errors.extend(
                    validate_json_schema(
                        item,
                        items_schema,
                        root_schema=root,
                        path=f"{path}[{idx}]",
                        _seen_refs=_seen_refs,
                    )
                )
        elif isinstance(items_schema, list):
            for idx, sub in enumerate(items_schema):
                if idx < len(instance):
                    errors.extend(
                        validate_json_schema(
                            instance[idx],
                            sub,
                            root_schema=root,
                            path=f"{path}[{idx}]",
                            _seen_refs=_seen_refs,
                        )
                    )

    if isinstance(instance, dict):
        required = schema.get("required") or []
        for req_key in required:
            if req_key not in instance:
                errors.append(f"{path}: missing required property {req_key!r}")

        if "minProperties" in schema and len(instance) < int(schema["minProperties"]):
            errors.append(
                f"{path}: property count {len(instance)} < minProperties {schema['minProperties']}"
            )
        if "maxProperties" in schema and len(instance) > int(schema["maxProperties"]):
            errors.append(
                f"{path}: property count {len(instance)} > maxProperties {schema['maxProperties']}"
            )

        props = schema.get("properties") or {}
        addl = schema.get("additionalProperties", True)
        for key, val in instance.items():
            prop_path = f"{path}.{key}"
            if isinstance(props, dict) and key in props:
                errors.extend(
                    validate_json_schema(
                        val,
                        props[key],
                        root_schema=root,
                        path=prop_path,
                        _seen_refs=_seen_refs,
                    )
                )
            elif addl is False:
                errors.append(f"{path}: unexpected additional property {key!r}")
            elif isinstance(addl, dict):
                errors.extend(
                    validate_json_schema(
                        val,
                        addl,
                        root_schema=root,
                        path=prop_path,
                        _seen_refs=_seen_refs,
                    )
                )

    return errors


# ---------------------------------------------------------------------------
# Service & Exceptions
# ---------------------------------------------------------------------------


class LLMNotConfiguredError(Exception):
    """Raised when no LLM provider is configured and no test double is supplied."""


class ReplayConflictError(Exception):
    """Raised in strict replay mode when prompt/system/schema hashes diverge."""

    def __init__(self, message: str, details: dict[str, Any]) -> None:
        self.message = message
        self.details = details
        super().__init__(message)


class ActivityDuplicateError(Exception):
    """Raised when ``replay_if_recorded=False`` collides with an existing ``(run_id, activity_key)``."""

    def __init__(self, message: str, details: dict[str, Any]) -> None:
        self.message = message
        self.details = details
        super().__init__(message)


def serialize_llm_activity(
    row: LLMActivity,
    *,
    replayed: bool = False,
    delegator_user_iri: str | None = None,
    behavior_iri: str | None = None,
) -> dict[str, Any]:
    """Serialize an ``LLMActivity`` ORM record into API response JSON."""
    prov_meta: dict[str, Any] = {
        "activity_iri": row.prov_activity_iri,
        "rdf_type": "prov:Activity",
        "was_associated_with": row.requesting_principal,
        "used": [row.activity_iri],
        "generated": row.activity_iri,
    }
    if delegator_user_iri:
        prov_meta["acted_on_behalf_of"] = delegator_user_iri
    if behavior_iri:
        prov_meta["had_plan"] = behavior_iri

    return {
        "id": str(row.id),
        "activity_iri": row.activity_iri,
        "activity_key": row.activity_key,
        "run_id": row.run_id,
        "model_id": row.model_id,
        "provider_url": row.provider_url,
        "prompt_hash": row.prompt_hash,
        "system_hash": row.system_hash,
        "schema_hash": row.schema_hash,
        "redacted_prompt": row.redacted_prompt,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "latency_ms": row.latency_ms,
        "repair_rounds": row.repair_rounds,
        "status": row.status,
        "output": row.output,
        "output_json": row.output_json,
        "error_message": row.error_message,
        "prov_activity_iri": row.prov_activity_iri,
        "prov_activity": prov_meta,
        "requesting_principal": row.requesting_principal,
        "replayed": replayed,
        "created_at": _format_dt(row.created_at),
        "updated_at": _format_dt(row.updated_at),
    }


class LLMActivityService:
    """Executes, validates, repairs, records, and replays schema-constrained LLM steps."""

    def __init__(self, completion_fn: CompletionFn | None = None) -> None:
        self._completion_fn = completion_fn

    async def get_by_run_and_key(
        self, db: AsyncSession, run_id: str, activity_key: str
    ) -> LLMActivity | None:
        res = await db.execute(
            select(LLMActivity).where(
                LLMActivity.run_id == run_id,
                LLMActivity.activity_key == activity_key,
            )
        )
        return res.scalar_one_or_none()

    async def get_by_id_or_iri(
        self, db: AsyncSession, activity_id: str
    ) -> LLMActivity | None:
        raw = activity_id.strip()
        if raw.startswith("urn:sempkm:llm-activity:"):
            res = await db.execute(
                select(LLMActivity).where(LLMActivity.activity_iri == raw)
            )
            return res.scalar_one_or_none()
        try:
            aid = uuid.UUID(raw)
        except ValueError:
            return None
        res = await db.execute(select(LLMActivity).where(LLMActivity.id == aid))
        return res.scalar_one_or_none()

    async def list_activities(
        self,
        db: AsyncSession,
        *,
        run_id: str | None = None,
        activity_key: str | None = None,
        status_filter: str | None = None,
        model_id: str | None = None,
        allowed_principals: set[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[LLMActivity]:
        stmt = select(LLMActivity).order_by(LLMActivity.created_at.desc())
        if allowed_principals is not None:
            if not allowed_principals:
                return []
            stmt = stmt.where(LLMActivity.requesting_principal.in_(sorted(allowed_principals)))
        if run_id:
            stmt = stmt.where(LLMActivity.run_id == run_id)
        if activity_key:
            stmt = stmt.where(LLMActivity.activity_key == activity_key)
        if status_filter:
            stmt = stmt.where(LLMActivity.status == status_filter)
        if model_id:
            stmt = stmt.where(LLMActivity.model_id == model_id)
        stmt = stmt.offset(offset).limit(limit)
        return list((await db.execute(stmt)).scalars().all())

    async def execute(
        self,
        db: AsyncSession,
        *,
        run_id: str,
        activity_key: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
        model: str | None = None,
        temperature: float = 0.1,
        max_repair_rounds: int = 2,
        replay_if_recorded: bool = True,
        strict_replay: bool = False,
        requesting_principal: str | None = None,
        delegator_user_iri: str | None = None,
        behavior_iri: str | None = None,
        ops_log_service: Any = None,
        redact_terms: list[str] | None = None,
    ) -> tuple[LLMActivity, bool]:
        """Execute a schema-constrained LLM step or deterministically replay a recorded one."""
        system_hash = canonical_sha256(system_prompt)
        prompt_hash = canonical_sha256(messages)
        schema_hash = canonical_sha256(response_schema)

        existing = await self.get_by_run_and_key(db, run_id, activity_key)
        if existing is not None:
            if not replay_if_recorded:
                raise ActivityDuplicateError(
                    f"Activity already recorded for run_id={run_id!r}, activity_key={activity_key!r}",
                    {
                        "run_id": run_id,
                        "activity_key": activity_key,
                        "activity_id": str(existing.id),
                        "activity_iri": existing.activity_iri,
                    },
                )
            if strict_replay and (
                existing.schema_hash != schema_hash
                or existing.prompt_hash != prompt_hash
                or existing.system_hash != system_hash
            ):
                raise ReplayConflictError(
                    "Recorded activity hashes differ from replay request",
                    {
                        "run_id": run_id,
                        "activity_key": activity_key,
                        "recorded_schema_hash": existing.schema_hash,
                        "requested_schema_hash": schema_hash,
                        "recorded_prompt_hash": existing.prompt_hash,
                        "requested_prompt_hash": prompt_hash,
                        "recorded_system_hash": existing.system_hash,
                        "requested_system_hash": system_hash,
                    },
                )
            return existing, True

        # Resolve provider configuration if not using an injected completion_fn
        provider_url: str | None = None
        api_key: str | None = None
        configured_model = ""
        if self._completion_fn is None:
            cfg_svc = LLMConfigService()
            cfg = await cfg_svc.get_config(db)
            base_url = (cfg.get("api_base_url") or "").strip().rstrip("/")
            if not base_url:
                raise LLMNotConfiguredError("LLM not configured")
            provider_url = base_url
            configured_model = (cfg.get("default_model") or "").strip()
            api_key = await cfg_svc.get_decrypted_api_key(db)
        else:
            provider_url = "test://completion-fn"

        effective_model = (model or configured_model or "gpt-4o").strip()
        bounded_repairs = max(0, min(int(max_repair_rounds), _MAX_REPAIR_ROUNDS_CAP))

        schema_instruction = (
            "Return ONLY valid JSON matching this JSON Schema (no prose or markdown):\n"
            + json.dumps(response_schema, sort_keys=True, separators=(",", ":"))
        )
        effective_system = (
            f"{system_prompt.strip()}\n\n{schema_instruction}"
            if system_prompt.strip()
            else schema_instruction
        )
        conversation: list[dict[str, str]] = [
            {"role": "system", "content": effective_system},
            *[
                {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
                for m in messages
            ],
        ]

        total_input_tokens = 0
        total_output_tokens = 0
        repair_rounds_used = 0
        status_val = "refused"
        output_obj: Any = None
        error_message: str | None = None
        last_errors: list[str] = []

        t0 = time.monotonic()

        for attempt in range(bounded_repairs + 1):
            try:
                raw_resp = await self._call_provider(
                    base_url=provider_url or "",
                    api_key=api_key,
                    model=effective_model,
                    messages=conversation,
                    temperature=temperature,
                )
            except Exception as exc:
                logger.warning(
                    "LLMActivity provider call failed (run_id=%s key=%s): %s",
                    run_id,
                    activity_key,
                    exc,
                    exc_info=True,
                )
                status_val = "failed"
                error_message = f"LLM provider call failed: {str(exc)[:400]}"
                output_obj = {
                    "refused": True,
                    "reason": "LLM provider error",
                    "error": error_message,
                    "repair_rounds": attempt,
                }
                repair_rounds_used = attempt
                break

            usage = raw_resp.get("usage") if isinstance(raw_resp, dict) else None
            if isinstance(usage, dict):
                total_input_tokens += int(usage.get("prompt_tokens") or 0)
                total_output_tokens += int(usage.get("completion_tokens") or 0)

            assistant_text = ""
            try:
                assistant_text = str(
                    raw_resp["choices"][0]["message"]["content"] or ""
                )
            except (KeyError, IndexError, TypeError):
                assistant_text = ""

            parsed, parse_err = extract_json_payload(assistant_text)
            if parse_err is not None:
                last_errors = [parse_err]
            else:
                last_errors = validate_json_schema(parsed, response_schema)

            if not last_errors:
                status_val = "completed"
                output_obj = parsed
                repair_rounds_used = attempt
                error_message = None
                break

            repair_rounds_used = attempt
            if attempt < bounded_repairs:
                conversation.append({"role": "assistant", "content": assistant_text})
                conversation.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous output failed JSON Schema validation with errors:\n- "
                            + "\n- ".join(last_errors[:10])
                            + "\nReturn ONLY corrected valid JSON conforming to the schema."
                        ),
                    }
                )
            else:
                status_val = "refused"
                error_message = "; ".join(last_errors[:5])
                output_obj = {
                    "refused": True,
                    "reason": "Output failed schema validation after bounded repair rounds",
                    "validation_errors": last_errors,
                    "repair_rounds": repair_rounds_used,
                }

        latency_ms = max(0, int((time.monotonic() - t0) * 1000))
        activity_id = uuid.uuid4()
        activity_iri = f"urn:sempkm:llm-activity:{activity_id}"

        # Dual-link prov:Activity in urn:sempkm:ops-log when available
        prov_activity_iri: str | None = None
        if ops_log_service is not None:
            try:
                prov_activity_iri = await ops_log_service.log_activity(
                    activity_type="llm.activity",
                    label=f"LLM activity {activity_key} ({status_val}, model={effective_model})",
                    actor=requesting_principal,
                    acted_on_behalf_of=delegator_user_iri,
                    had_plan=behavior_iri,
                    used_iris=[activity_iri],
                    status="success" if status_val == "completed" else "failed",
                    error_message=error_message,
                )
            except Exception:
                logger.warning("Failed to log LLMActivity to ops log", exc_info=True)

        if not prov_activity_iri:
            prov_activity_iri = f"urn:sempkm:ops-log:{activity_id}"

        extra_redactions = list(redact_terms or [])
        if api_key:
            extra_redactions.append(api_key)
        redacted_payload = redact_messages(
            system_prompt, messages, extra_terms=extra_redactions
        )

        row = LLMActivity(
            id=activity_id,
            activity_iri=activity_iri,
            activity_key=activity_key,
            run_id=run_id,
            model_id=effective_model,
            provider_url=provider_url,
            prompt_hash=prompt_hash,
            system_hash=system_hash,
            schema_hash=schema_hash,
            redacted_prompt_json=json.dumps(
                redacted_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ),
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            latency_ms=latency_ms,
            repair_rounds=repair_rounds_used,
            status=status_val,
            output_json=json.dumps(
                output_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ),
            error_message=error_message,
            prov_activity_iri=prov_activity_iri,
            requesting_principal=requesting_principal,
        )
        db.add(row)
        try:
            await db.commit()
            await db.refresh(row)
        except IntegrityError:
            await db.rollback()
            existing = await self.get_by_run_and_key(db, run_id, activity_key)
            if existing is not None:
                if replay_if_recorded:
                    return existing, True
                raise ActivityDuplicateError(
                    f"Activity already recorded for run_id={run_id!r}, activity_key={activity_key!r}",
                    {
                        "run_id": run_id,
                        "activity_key": activity_key,
                        "activity_id": str(existing.id),
                        "activity_iri": existing.activity_iri,
                    },
                )
            raise

        return row, False

    async def _call_provider(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
    ) -> dict[str, Any]:
        if self._completion_fn is not None:
            return await self._completion_fn(model, messages, temperature)

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
        }
        async with httpx.AsyncClient(timeout=TIMEOUT_LLM_SHORT) as http:
            resp = await http.post(
                f"{base_url}/v1/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()
