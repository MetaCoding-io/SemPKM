"""Platform app settings service — reads/writes AppSettingDef values in the
app's state graph and fires the ``settings-changed`` lifecycle/webhook hooks.
"""

from __future__ import annotations

import logging
import math
from typing import Any

from app.apps.manifest import AppSettingDef
from app.apps.proxy import AppNotReachableError
from app.sparql.builder import safe_iri, safe_literal

logger = logging.getLogger(__name__)

_SETTINGS_KEY_PREFIX = "settings:"
_STATE_VALUE_PRED = "urn:sempkm:state:value"


def normalize_setting_default(default: Any) -> str:
    """Convert a manifest ``AppSettingDef.default`` into its canonical string form."""
    if isinstance(default, bool):
        return "true" if default else "false"
    if default is None:
        return ""
    return str(default)


def _state_graph_iri(app_id: str) -> str:
    return f"urn:sempkm:app:{app_id}:state"


def _setting_subject_iri(key: str) -> str:
    return f"urn:sempkm:state:{_SETTINGS_KEY_PREFIX}{key}"


async def get_stored_app_settings(triplestore: Any, app_id: str) -> dict[str, str]:
    """Read all persisted ``settings:*`` values from ``urn:sempkm:app:{app_id}:state``."""
    graph_ref = safe_iri(_state_graph_iri(app_id))
    prefix = f"urn:sempkm:state:{_SETTINGS_KEY_PREFIX}"
    sparql = (
        f"SELECT ?subj ?value WHERE {{ "
        f"GRAPH {graph_ref} {{ "
        f"?subj <{_STATE_VALUE_PRED}> ?value . "
        f'FILTER(STRSTARTS(STR(?subj), "{prefix}")) '
        f"}} }}"
    )
    result = await triplestore.query(sparql)
    bindings = (
        result.get("results", {}).get("bindings", [])
        if isinstance(result, dict)
        else []
    )
    stored: dict[str, str] = {}
    for row in bindings:
        if not isinstance(row, dict):
            continue
        subj_val = row.get("subj", {}).get("value", "")
        if not subj_val.startswith(prefix):
            continue
        key = subj_val[len(prefix):]
        val = row.get("value", {}).get("value", "")
        if key:
            stored[key] = str(val)
    return stored


async def resolve_app_settings(
    triplestore: Any,
    app_id: str,
    setting_defs: list[AppSettingDef],
) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(effective_values, stored_values)`` for all declared settings."""
    stored = await get_stored_app_settings(triplestore, app_id) if setting_defs else {}
    effective: dict[str, str] = {}
    for s in setting_defs:
        if s.key in stored:
            effective[s.key] = stored[s.key]
        else:
            effective[s.key] = normalize_setting_default(s.default)
    return effective, stored


def _coerce_toggle(raw: Any, label: str) -> str:
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if raw is None:
        return "false"
    val = str(raw).strip().lower()
    if val in ("true", "on", "1", "yes"):
        return "true"
    if val in ("false", "off", "0", "no", ""):
        return "false"
    raise ValueError(f"Invalid boolean value for {label}: {raw!r}")


def coerce_and_validate_settings(
    setting_defs: list[AppSettingDef],
    submitted: dict[str, Any],
    *,
    partial: bool = False,
) -> dict[str, str]:
    """Validate and normalize submitted values against ``AppSettingDef`` declarations.

    When ``partial`` is False (HTML form POST), all declared settings are coerced
    and absent ``toggle`` fields default to ``"false"``.
    When ``partial`` is True (JSON PUT/PATCH), only keys present in ``submitted``
    are validated/updated, and unknown keys raise ``ValueError``.
    """
    defs_by_key = {s.key: s for s in setting_defs}

    if partial:
        unknown = [k for k in submitted if k not in defs_by_key]
        if unknown:
            raise ValueError(f"Unknown setting key(s): {', '.join(sorted(unknown))}")
        target_defs = [defs_by_key[k] for k in submitted]
    else:
        target_defs = list(setting_defs)

    updates: dict[str, str] = {}
    for s in target_defs:
        present = s.key in submitted
        raw = submitted.get(s.key)

        if s.inputType == "toggle":
            updates[s.key] = _coerce_toggle(raw if present else False, s.label)
            continue

        if not present:
            continue

        val_str = "" if raw is None else str(raw)
        if s.inputType == "select":
            allowed_opts = s.options or []
            if val_str not in allowed_opts:
                raise ValueError(
                    f"Invalid option {val_str!r} for {s.label}; expected one of {allowed_opts}"
                )
            updates[s.key] = val_str
        elif s.inputType == "number":
            stripped = val_str.strip()
            if stripped == "":
                updates[s.key] = normalize_setting_default(s.default)
            else:
                try:
                    num = float(stripped)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid numeric value for {s.label}: {val_str!r}"
                    ) from exc
                if not math.isfinite(num):
                    raise ValueError(f"Invalid numeric value for {s.label}: {val_str!r}")
                updates[s.key] = stripped
        else:
            # text or password
            updates[s.key] = val_str

    return updates


async def save_app_settings(
    triplestore: Any,
    app_id: str,
    updates: dict[str, str],
) -> None:
    """Persist each ``key -> value`` pair into ``urn:sempkm:app:{app_id}:state``."""
    graph_ref = safe_iri(_state_graph_iri(app_id))
    for key, value in updates.items():
        subject_ref = safe_iri(_setting_subject_iri(key))
        value_lit = safe_literal(value)
        sparql = (
            f"DELETE {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} <{_STATE_VALUE_PRED}> ?old . }} }} "
            f"INSERT {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} <{_STATE_VALUE_PRED}> {value_lit} . }} }} "
            f"WHERE {{ OPTIONAL {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} <{_STATE_VALUE_PRED}> ?old . }} }} }}"
        )
        await triplestore.update(sparql)


async def reset_app_settings(
    triplestore: Any,
    app_id: str,
    setting_defs: list[AppSettingDef],
) -> dict[str, str]:
    """Delete stored setting overrides for ``app_id`` and return default values."""
    graph_ref = safe_iri(_state_graph_iri(app_id))
    defaults: dict[str, str] = {}
    for s in setting_defs:
        subject_ref = safe_iri(_setting_subject_iri(s.key))
        sparql = (
            f"DELETE WHERE {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} <{_STATE_VALUE_PRED}> ?old . }} }}"
        )
        await triplestore.update(sparql)
        defaults[s.key] = normalize_setting_default(s.default)
    return defaults


def redact_sensitive_settings(
    setting_defs: list[AppSettingDef],
    values: dict[str, str],
) -> dict[str, str]:
    """Mask ``password`` inputType values before emitting logs or webhook payloads."""
    secret_keys = {s.key for s in setting_defs if s.inputType == "password"}
    return {
        k: ("***" if k in secret_keys and v else v)
        for k, v in values.items()
    }


async def notify_settings_changed(
    app_id: str,
    setting_defs: list[AppSettingDef],
    changed: dict[str, str],
    all_values: dict[str, str],
    *,
    app_manager: Any = None,
    app_proxy: Any = None,
    webhook_service: Any = None,
) -> dict[str, Any]:
    """Invoke the app's ``settings-changed`` lifecycle hook and dispatch webhook."""
    hook_invoked = False
    hook_status: int | None = None

    if app_manager is not None and app_proxy is not None:
        is_running = False
        try:
            status = await app_manager.get_status(app_id)
            is_running = status.get("status") == "running"
        except Exception:
            is_running = False

        if is_running:
            payload = {"changed": changed, "settings": all_values}
            try:
                hook_status, _body = await app_proxy.invoke_lifecycle(
                    app_id, "settings-changed", payload
                )
                if 200 <= hook_status < 300:
                    hook_invoked = True
                elif hook_status == 404:
                    logger.debug(
                        "App %s has no settings-changed lifecycle handler (404)",
                        app_id,
                    )
                else:
                    logger.warning(
                        "App %s settings-changed hook returned HTTP %s",
                        app_id,
                        hook_status,
                    )
            except AppNotReachableError as exc:
                logger.warning(
                    "Could not reach app %s for settings-changed hook: %s",
                    app_id,
                    exc,
                )
            except Exception:
                logger.warning(
                    "Unexpected error invoking settings-changed hook for %s",
                    app_id,
                    exc_info=True,
                )

    if webhook_service is not None:
        try:
            redacted = redact_sensitive_settings(setting_defs, all_values)
            await webhook_service.dispatch(
                "app.settings.changed",
                {
                    "app_id": app_id,
                    "changed_keys": sorted(changed.keys()),
                    "settings": redacted,
                },
            )
        except Exception:
            logger.warning(
                "Webhook dispatch failed for app.settings.changed (%s)",
                app_id,
                exc_info=True,
            )

    return {"hook_invoked": hook_invoked, "hook_status": hook_status}
