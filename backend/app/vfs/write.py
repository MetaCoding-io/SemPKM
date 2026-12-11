"""WebDAV write path: body parsing and event store bridge.

Public functions:

  parse_dav_put_body(raw_bytes) -> str
      Strip YAML frontmatter from the PUT body and return the Markdown content.

  write_body_via_event_store(object_iri, body, event_store, user_iri, user_role)
      Bridge the sync wsgidav WSGI thread to the async EventStore.commit()
      for body.set operations.

  write_properties_via_event_store(object_iri, properties, event_store, ...)
      Bridge sync context to async object.patch commit for property changes.

  _frontmatter_to_rdf_properties(new_fm, old_fm, shapes)
      Diff frontmatter dicts and map changed values back to predicate IRIs.

Called from ResourceFile.write_data() and MountedResourceFile.end_write().
"""

from __future__ import annotations

import asyncio
import io
import json
import re
from typing import Any

BPKM_EXTRA_FRONTMATTER = "urn:sempkm:model:basic-pkm:extraFrontmatter"
DCTERMS_TITLE = "http://purl.org/dc/terms/title"


class FrontmatterDriftError(ValueError):
    """Raised when unknown frontmatter keys violate strict frontmatter_mode."""


def to_camel_case(key: str) -> str:
    """Convert snake_case, kebab-case, or Title Case frontmatter key to camelCase."""
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", str(key).strip()) if p]
    if not parts:
        return "customField"
    first = parts[0]
    first_norm = first[:1].lower() + first[1:]
    rest = [p[:1].upper() + p[1:] for p in parts[1:]]
    return first_norm + "".join(rest)


class DavWriteBuffer(io.BytesIO):
    """BytesIO buffer whose ``close()`` preserves bytes for ``end_write()``.

    wsgidav's ``RequestServer.do_PUT`` calls ``fileobj.close()`` after
    streaming the request body and *before* calling ``res.end_write()``.
    Standard ``io.BytesIO.getvalue()`` raises ``ValueError: I/O operation on
    closed file`` once closed, so this buffer defers closing until
    ``release()`` (or garbage collection).
    """

    def close(self) -> None:  # noqa: D401
        self.flush()

    def release(self) -> bytes:
        data = self.getvalue()
        super().close()
        return data


def parse_dav_put_body(raw_bytes: bytes) -> str:
    """Strip YAML frontmatter from PUT body bytes and return Markdown body.

    Logic:
    1. Decode bytes as UTF-8
    2. If content starts with '---' (with LF or CRLF), scan for closing '---'
    3. Everything after the closing delimiter (one leading newline stripped)
       is the body
    4. If no frontmatter delimiters found: return the entire content unchanged

    Args:
        raw_bytes: Raw bytes from the WebDAV PUT request body.

    Returns:
        Markdown body as a string (frontmatter stripped if present).
    """
    text = raw_bytes.decode("utf-8")

    # Check for frontmatter opening delimiter (--- on its own line)
    if not (text.startswith("---\n") or text.startswith("---\r\n")):
        return text

    # Find the closing '---' delimiter on its own line
    # Start searching after the opening delimiter
    search_start = text.index("\n") + 1  # skip past opening '---\n'
    closing_idx = -1

    for delimiter in ("---\r\n", "---\n"):
        idx = text.find("\n" + delimiter, search_start - 1)
        if idx != -1:
            # Position of the '\n' before '---'
            end_of_delimiter = idx + 1 + len(delimiter)
            if closing_idx == -1 or end_of_delimiter < closing_idx:
                closing_idx = end_of_delimiter

    if closing_idx == -1:
        # No closing delimiter found — treat entire content as body
        return text

    # Extract everything after the closing delimiter
    body = text[closing_idx:]

    # Strip exactly one leading newline that YAML frontmatter blocks
    # typically have between '---' and the first body line
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]

    return body


async def _commit_with_event_store(
    event_store,
    operations: list,
    user_iri,
    user_role: str,
    *,
    loop_local: bool = False,
) -> None:
    """Commit operations, using a loop-local TriplestoreClient inside worker threads.

    wsgidav runs in a WSGI worker thread where ``asyncio.run()`` creates a fresh
    event loop. Reusing ``app.state.event_store._client`` (whose ``httpx.AsyncClient``
    is bound to the main ASGI loop) raises ``RuntimeError: Event loop is closed``.
    When ``loop_local=True`` and ``event_store`` is a real ``EventStore`` backed by a
    real ``TriplestoreClient``, construct a short-lived ``TriplestoreClient`` +
    ``EventStore`` on the current loop and close it cleanly before returning.
    """
    if loop_local:
        from app.events.store import EventStore
        from app.triplestore.client import TriplestoreClient

        client = getattr(event_store, "_client", None)
        if (
            isinstance(event_store, EventStore)
            and isinstance(client, TriplestoreClient)
            and isinstance(getattr(client, "base_url", None), str)
            and isinstance(getattr(client, "repository_id", None), str)
        ):
            temp_client = TriplestoreClient(client.base_url, client.repository_id)
            try:
                temp_store = EventStore(temp_client)
                await temp_store.commit(
                    operations, performed_by=user_iri, performed_by_role=user_role
                )
            finally:
                await temp_client.close()
            return

    await event_store.commit(
        operations, performed_by=user_iri, performed_by_role=user_role
    )


async def _commit_body_set(
    object_iri: str,
    body: str,
    event_store,
    user_iri_str: str | None,
    user_role: str,
    *,
    body_predicate: str | None = None,
    loop_local: bool = False,
) -> None:
    """Async inner: build body.set operation and commit via event store.

    Args:
        object_iri: Full IRI string of the RDF object being updated.
        body: Markdown body content (frontmatter already stripped).
        event_store: AsyncEventStore instance from app.state.
        user_iri_str: Optional URN string for the user (e.g. urn:sempkm:user:uuid).
        user_role: Role string ("owner", "member", or "guest").
        body_predicate: Optional model-specific predicate IRI for the body.
    """
    from rdflib import URIRef

    from app.commands.handlers.body_set import handle_body_set
    from app.commands.schemas import BodySetParams
    from app.config import settings

    params = BodySetParams(iri=object_iri, body=body, predicate=body_predicate)
    operation = await handle_body_set(params, settings.base_namespace)
    user_iri = URIRef(user_iri_str) if user_iri_str else None
    await _commit_with_event_store(
        event_store, [operation], user_iri, user_role, loop_local=loop_local
    )


def write_body_via_event_store(
    object_iri: str,
    body: str,
    event_store,
    user_iri: str | None = None,
    user_role: str = "member",
    *,
    body_predicate: str | None = None,
) -> None:
    """Bridge sync wsgidav context to async EventStore.commit().

    Creates a new event loop in the current thread via asyncio.run() — safe in
    wsgidav WSGI thread pool where no event loop is running. Do NOT use
    asyncio.get_event_loop().run_until_complete() as that raises RuntimeError
    if a loop is already running in the main thread.

    Args:
        object_iri: Full IRI string of the RDF object being updated.
        body: Markdown body content (frontmatter already stripped).
        event_store: AsyncEventStore instance from app.state.
        user_iri: Optional user URN for event provenance (e.g. urn:sempkm:user:uuid).
        user_role: Role string for event provenance ("owner", "member", "guest").
        body_predicate: Optional model-specific predicate IRI for the body.
    """
    asyncio.run(
        _commit_body_set(
            object_iri,
            body,
            event_store,
            user_iri,
            user_role,
            body_predicate=body_predicate,
            loop_local=True,
        )
    )


# ── Property write-back (mount frontmatter edits) ────────────────────


async def _commit_property_patch(
    object_iri: str,
    properties: dict[str, Any],
    event_store,
    user_iri_str: str | None,
    user_role: str,
    *,
    loop_local: bool = False,
) -> None:
    """Async inner: build object.patch operation and commit via event store."""
    from rdflib import URIRef

    from app.commands.handlers.object_patch import handle_object_patch
    from app.commands.schemas import ObjectPatchParams
    from app.config import settings

    params = ObjectPatchParams(iri=object_iri, properties=properties)
    operation = await handle_object_patch(params, settings.base_namespace)
    user_iri = URIRef(user_iri_str) if user_iri_str else None
    await _commit_with_event_store(
        event_store, [operation], user_iri, user_role, loop_local=loop_local
    )


def write_properties_via_event_store(
    object_iri: str,
    properties: dict[str, Any],
    event_store,
    user_iri: str | None = None,
    user_role: str = "member",
) -> None:
    """Bridge sync wsgidav context to async object.patch commit.

    Args:
        object_iri: Full IRI string of the RDF object being updated.
        properties: Dict mapping predicate IRI -> new value.
        event_store: AsyncEventStore instance from app.state.
        user_iri: Optional user URN for event provenance.
        user_role: Role string for event provenance.
    """
    asyncio.run(
        _commit_property_patch(
            object_iri, properties, event_store, user_iri, user_role, loop_local=True
        )
    )


def _frontmatter_to_rdf_properties(
    new_fm: dict,
    old_fm: dict,
    shapes: list,
) -> dict[str, Any]:
    """Diff new vs old frontmatter and map changed values back to predicate IRIs.

    For each SHACL shape, compares the frontmatter value under its sh:name key.
    Only includes predicates whose values actually changed. Skips system keys
    (object_iri, type_iri) and body predicates.

    Object references ({label, iri} dicts) are converted back to IRI strings.

    Args:
        new_fm: New frontmatter dict from PUT body.
        old_fm: Current frontmatter dict from rendered state.
        shapes: List of PropertyShape instances for the object's type.

    Returns:
        Dict mapping predicate IRI -> new value suitable for ObjectPatchParams.
    """
    from app.vfs.mount_resource import _SYSTEM_KEYS, _BODY_LOCAL_NAMES, _safe_fm_key

    changed: dict[str, Any] = {}

    for shape in shapes:
        pred_local = (
            shape.path.rsplit("/", 1)[-1]
            .rsplit("#", 1)[-1]
            .rsplit(":", 1)[-1]
        )
        if pred_local in _BODY_LOCAL_NAMES:
            continue

        key = _safe_fm_key(shape.name)

        old_val = old_fm.get(key)
        new_val = new_fm.get(key)

        # Normalize None / missing to comparable form
        if old_val is None and new_val is None:
            continue
        if old_val == new_val:
            continue

        # Convert value for ObjectPatchParams
        converted = _convert_fm_value(new_val, shape)
        changed[shape.path] = converted

    return changed


def _convert_fm_value(value: Any, shape) -> Any:
    """Convert a frontmatter value to a form suitable for object.patch.

    - {label, iri} dicts -> IRI string
    - Lists of dicts -> lists of IRI strings
    - None -> empty string (clears the property)
    - Other values -> pass through as-is
    """
    if value is None:
        return ""

    if isinstance(value, dict):
        # Object reference: extract IRI
        if "iri" in value:
            return value["iri"]
        return str(value)

    if isinstance(value, list):
        return [_convert_fm_value(v, shape) for v in value]

    return value


def diff_frontmatter_with_drift(
    new_fm: dict,
    old_fm: dict,
    shapes: list,
    *,
    frontmatter_mode: str = "passthrough",
    old_extra_json: str | None = None,
    promoted_pred_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Diff frontmatter dicts respecting ``strict`` | ``passthrough`` | ``promote`` modes.

    Raises ``FrontmatterDriftError`` in ``strict`` mode when unknown keys appear.
    """
    from app.vfs.blobs import BPKM_NS
    from app.vfs.mount_resource import _BODY_LOCAL_NAMES, _SYSTEM_KEYS, _safe_fm_key

    changed = _frontmatter_to_rdf_properties(new_fm, old_fm, shapes)

    # Known SHACL keys (case-sensitive + lower-case aliases)
    known_keys: set[str] = set(_SYSTEM_KEYS) | {"type", "Type", "label", "extra_frontmatter"}
    has_title_shape = False
    for shape in shapes:
        pred_local = (
            shape.path.rsplit("/", 1)[-1]
            .rsplit("#", 1)[-1]
            .rsplit(":", 1)[-1]
        )
        if pred_local in _BODY_LOCAL_NAMES:
            continue
        if shape.path == DCTERMS_TITLE:
            has_title_shape = True
        known_keys.add(_safe_fm_key(shape.name))
        known_keys.add(shape.name)

    # Allow title/Title convenience key even when no SHACL shape was found
    if not has_title_shape:
        for tkey in ("title", "Title"):
            if tkey in new_fm and new_fm.get(tkey) != old_fm.get(tkey):
                changed[DCTERMS_TITLE] = _convert_fm_value(new_fm.get(tkey), None)
        known_keys.update({"title", "Title"})
    else:
        # Also allow lowercase 'title' if SHACL shape uses 'Title'
        if "title" in new_fm and "Title" not in new_fm and new_fm.get("title") != old_fm.get("Title"):
            changed[DCTERMS_TITLE] = _convert_fm_value(new_fm.get("title"), None)
            known_keys.add("title")

    unknown_items = {
        k: v for k, v in new_fm.items()
        if k not in known_keys
    }
    old_unknown_items = {
        k: v for k, v in old_fm.items()
        if k not in known_keys
    }

    if frontmatter_mode == "strict":
        if unknown_items:
            keys_str = ", ".join(sorted(unknown_items.keys()))
            raise FrontmatterDriftError(
                f"Unknown frontmatter key(s) rejected in strict mode: {keys_str}"
            )
    elif frontmatter_mode == "promote":
        existing_promoted = promoted_pred_map or {}
        for k, v in unknown_items.items():
            if old_fm.get(k) != v:
                pred_iri = existing_promoted.get(k) or f"{BPKM_NS}{to_camel_case(k)}"
                changed[pred_iri] = _convert_fm_value(v, None)
        # Clear removed promoted keys
        for k in old_unknown_items:
            if k not in unknown_items and k in existing_promoted:
                changed[existing_promoted[k]] = ""
    else:
        # passthrough (default): store unknown keys as single JSON literal
        old_extra: dict[str, Any] = {}
        if old_extra_json:
            try:
                parsed = json.loads(old_extra_json)
                if isinstance(parsed, dict):
                    old_extra = parsed
            except Exception:
                old_extra = {}
        if unknown_items != old_extra:
            if unknown_items:
                changed[BPKM_EXTRA_FRONTMATTER] = json.dumps(
                    unknown_items, sort_keys=True, ensure_ascii=False
                )
            elif old_extra:
                changed[BPKM_EXTRA_FRONTMATTER] = ""

    return changed


# ── Create & Delete bridges for WebDAV write-through ─────────────────


async def _commit_object_create(
    *,
    type_iri: str,
    properties: dict[str, Any],
    body: str,
    slug: str | None,
    event_store: Any,
    user_iri_str: str | None,
    user_role: str,
    body_predicate: str | None = None,
    loop_local: bool = False,
) -> str:
    """Create a new object (+ optional body) atomically and return its minted IRI."""
    from rdflib import URIRef

    from app.commands.handlers.body_set import handle_body_set
    from app.commands.handlers.object_create import handle_object_create
    from app.commands.schemas import BodySetParams, ObjectCreateParams
    from app.config import settings

    create_params = ObjectCreateParams(type=type_iri, slug=slug, properties=properties)
    create_op = await handle_object_create(create_params, settings.base_namespace)
    object_iri = create_op.affected_iris[0]
    operations = [create_op]

    if body:
        body_params = BodySetParams(iri=object_iri, body=body, predicate=body_predicate)
        body_op = await handle_body_set(body_params, settings.base_namespace)
        operations.append(body_op)

    user_iri = URIRef(user_iri_str) if user_iri_str else None
    await _commit_with_event_store(
        event_store, operations, user_iri, user_role, loop_local=loop_local
    )
    return object_iri


def create_object_via_event_store(
    *,
    type_iri: str,
    properties: dict[str, Any],
    body: str = "",
    slug: str | None = None,
    event_store: Any,
    user_iri: str | None = None,
    user_role: str = "member",
    body_predicate: str | None = None,
) -> str:
    """Sync bridge to create an object (+ optional body) from a WSGI WebDAV thread."""
    return asyncio.run(
        _commit_object_create(
            type_iri=type_iri,
            properties=properties,
            body=body,
            slug=slug,
            event_store=event_store,
            user_iri_str=user_iri,
            user_role=user_role,
            body_predicate=body_predicate,
            loop_local=True,
        )
    )


async def _commit_object_delete(
    *,
    object_iri: str,
    event_store: Any,
    user_iri_str: str | None,
    user_role: str,
    loop_local: bool = False,
) -> None:
    """Delete an object globally via ``object.delete``."""
    from rdflib import URIRef

    from app.commands.handlers.object_delete import handle_object_delete
    from app.commands.schemas import ObjectDeleteParams
    from app.config import settings
    from app.events.store import EventStore
    from app.triplestore.client import TriplestoreClient

    client = getattr(event_store, "_client", None)
    temp_client = None
    active_store = event_store
    query_client = client
    if (
        loop_local
        and isinstance(event_store, EventStore)
        and isinstance(client, TriplestoreClient)
        and isinstance(getattr(client, "base_url", None), str)
        and isinstance(getattr(client, "repository_id", None), str)
    ):
        temp_client = TriplestoreClient(client.base_url, client.repository_id)
        active_store = EventStore(temp_client)
        query_client = temp_client

    try:
        params = ObjectDeleteParams(iri=object_iri)
        op = await handle_object_delete(
            params, settings.base_namespace, client=query_client
        )
        user_iri = URIRef(user_iri_str) if user_iri_str else None
        await active_store.commit(
            [op], performed_by=user_iri, performed_by_role=user_role
        )
    finally:
        if temp_client is not None:
            await temp_client.close()


def delete_object_via_event_store(
    *,
    object_iri: str,
    event_store: Any,
    user_iri: str | None = None,
    user_role: str = "member",
) -> None:
    """Sync bridge to delete an object globally from a WSGI WebDAV thread."""
    asyncio.run(
        _commit_object_delete(
            object_iri=object_iri,
            event_store=event_store,
            user_iri_str=user_iri,
            user_role=user_role,
            loop_local=True,
        )
    )
