"""WebDAV resources for mounted objects (Markdown + SHACL frontmatter and Blobs).

MountedResourceFile renders objects as Markdown files with YAML frontmatter
derived from SHACL property shapes, plus frontmatter drift handling
(``strict``, ``passthrough``, ``promote``) and custom ``sempkm:*`` PROPFIND
properties.

NewMountedResourceFile handles ``PUT`` creation of new ``.md`` files in
satisfiable subtrees via ``object.create`` (+ ``body.set``) and wiki-link sync.

BlobResourceFile / NewBlobResourceFile handle non-markdown binary blobs stored
content-addressed on disk and represented as ``bpkm:File`` objects.

ETag & LOCK:
  ETag is derived from object IRI + current RDF state digest (not the VFS path),
  so all paths to the same object share the same ETag and concurrent edits
  from any path invalidate stale ETags / locks with HTTP 412.
  ``get_ref_url()`` returns a canonical IRI-keyed ref URL so WebDAV LOCK
  coordinates across all virtual paths pointing to the same object.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

from cachetools import TTLCache
from wsgidav.dav_provider import DAVNonCollection
from wsgidav.dav_error import (
    DAVError,
    HTTP_CONFLICT,
    HTTP_FORBIDDEN,
    HTTP_UNPROCESSABLE_ENTITY,
)

import frontmatter

from app.services.shapes import PropertyShape
from app.sparql.builder import safe_iri
from app.triplestore.sync_client import SyncTriplestoreClient
from app.rdf.namespaces import CURRENT_GRAPH
from app.vfs.blobs import (
    BPKM_BLOB_REF,
    BPKM_FILE,
    BPKM_NS,
    DCTERMS_FORMAT,
    DCTERMS_TITLE,
    NFO_FILE_NAME,
    NFO_FILE_SIZE,
    NFO_HAS_HASH,
    guess_mime_type,
    read_blob,
    resolve_type_iri,
    store_blob,
)

logger = logging.getLogger(__name__)

# ── SHACL shape cache ────────────────────────────────────────────────

_shape_cache: TTLCache = TTLCache(maxsize=32, ttl=300)
_shape_cache_lock = threading.Lock()

# System keys in frontmatter (not writable)
_SYSTEM_KEYS = {"object_iri", "type_iri"}

# Body predicate local names to extract as body text
_BODY_LOCAL_NAMES = {"body"}

# Internal bpkm predicates not rendered as user frontmatter in promote mode
_INTERNAL_BPKM_LOCALS = frozenset({
    "body",
    "extraFrontmatter",
    "unresolvedRef",
    "embeds",
    "blobRef",
})

# Custom sempkm:* WebDAV PROPFIND property names (Clark notation)
SEMPKM_DAV_NS = "urn:sempkm:"
SEMPKM_PROP_OBJECT_IRI = f"{{{SEMPKM_DAV_NS}}}objectIri"
SEMPKM_PROP_TYPE = f"{{{SEMPKM_DAV_NS}}}type"
SEMPKM_PROP_TAGS = f"{{{SEMPKM_DAV_NS}}}tags"
SEMPKM_PROP_APPEARS_AT = f"{{{SEMPKM_DAV_NS}}}appearsAt"
SEMPKM_PROP_BACKLINK_COUNT = f"{{{SEMPKM_DAV_NS}}}backlinkCount"
SEMPKM_PROP_IS_BLOB = f"{{{SEMPKM_DAV_NS}}}isBlob"
SEMPKM_PROP_PROMOTED_TYPES = f"{{{SEMPKM_DAV_NS}}}promotedTypes"

ALL_SEMPKM_PROPS = (
    SEMPKM_PROP_OBJECT_IRI,
    SEMPKM_PROP_TYPE,
    SEMPKM_PROP_TAGS,
    SEMPKM_PROP_APPEARS_AT,
    SEMPKM_PROP_BACKLINK_COUNT,
    SEMPKM_PROP_IS_BLOB,
    SEMPKM_PROP_PROMOTED_TYPES,
)

_TYPE_ICON_MAP = {
    "Task": "📋",
    "Note": "📝",
    "DailyNote": "📅",
    "Project": "📁",
    "Person": "👤",
    "Concept": "💡",
    "Milestone": "🏁",
    "File": "📎",
    "ResearchArticle": "📑",
}


def encode_obj_ref_url(object_iri: str) -> str:
    """Encode an object IRI into a canonical WebDAV ref URL for cross-path locking."""
    encoded = base64.urlsafe_b64encode(object_iri.encode("utf-8")).decode("ascii").rstrip("=")
    return f"/__obj__/{encoded}"


def decode_obj_ref_url(path: str) -> str | None:
    """Decode a canonical ``/__obj__/<b64>`` ref URL back to its object IRI."""
    clean = path.strip("/")
    if not clean.startswith("__obj__/"):
        return None
    token = clean[len("__obj__/"):]
    if not token or "/" in token:
        return None
    padded = token + "=" * (-len(token) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        safe_iri(decoded)
        return decoded
    except Exception:
        return None


def _type_icon_prefix(types: list[str], is_blob: bool) -> str:
    for t in types:
        local = t.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
        if local != "File" and local in _TYPE_ICON_MAP:
            return _TYPE_ICON_MAP[local]
    if is_blob:
        return "📎"
    return "📄"


def _stem_to_title(filename: str) -> str:
    """Convert a filename like ``my-new-task.md`` to a readable title ``My New Task``."""
    stem = Path(filename).stem
    stem = re.sub(r"--[0-9a-f]{6}$", "", stem)
    if "-" in stem and " " not in stem and stem == stem.lower():
        return " ".join(part.capitalize() for part in stem.split("-") if part) or "Untitled"
    return stem or "Untitled"


def _get_shapes_for_type(
    type_iri: str, client: SyncTriplestoreClient
) -> list[PropertyShape]:
    """Get SHACL property shapes for a type, with TTL cache."""
    if not type_iri:
        return []
    with _shape_cache_lock:
        if type_iri in _shape_cache:
            return _shape_cache[type_iri]

    sparql = f"""
PREFIX sh: <http://www.w3.org/ns/shacl#>
SELECT ?path ?name ?datatype ?targetClass ?order ?minCount ?maxCount
WHERE {{
  GRAPH ?g {{
    ?shape sh:targetClass <{type_iri}> ;
           sh:property ?propNode .
    ?propNode sh:path ?path .
    OPTIONAL {{ ?propNode sh:name ?name }}
    OPTIONAL {{ ?propNode sh:datatype ?datatype }}
    OPTIONAL {{ ?propNode sh:class ?targetClass }}
    OPTIONAL {{ ?propNode sh:order ?order }}
    OPTIONAL {{ ?propNode sh:minCount ?minCount }}
    OPTIONAL {{ ?propNode sh:maxCount ?maxCount }}
  }}
  FILTER(STRSTARTS(STR(?g), "urn:sempkm:model:") && STRENDS(STR(?g), ":shapes"))
}}
ORDER BY ?order
"""
    result = client.query(sparql)
    shapes: list[PropertyShape] = []
    for b in result.get("results", {}).get("bindings", []):
        path = b["path"]["value"]
        if "name" in b and b["name"].get("value"):
            name = b["name"]["value"]
        else:
            name = path.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]

        datatype = b.get("datatype", {}).get("value")
        target_class = b.get("targetClass", {}).get("value")

        try:
            order = float(b["order"]["value"]) if "order" in b else 0.0
        except (ValueError, TypeError):
            order = 0.0

        try:
            min_count = int(b["minCount"]["value"]) if "minCount" in b else 0
        except (ValueError, TypeError):
            min_count = 0

        try:
            max_count = int(b["maxCount"]["value"]) if "maxCount" in b else None
        except (ValueError, TypeError):
            max_count = None

        shapes.append(PropertyShape(
            path=path,
            name=name,
            datatype=datatype,
            target_class=target_class,
            order=order,
            min_count=min_count,
            max_count=max_count,
        ))

    shapes.sort(key=lambda s: s.order)

    with _shape_cache_lock:
        _shape_cache[type_iri] = shapes

    return shapes


def _safe_fm_key(name: str) -> str:
    """Ensure frontmatter key does not collide with system keys."""
    if name in _SYSTEM_KEYS:
        return f"_{name}"
    return name


def _resolve_labels_for_iris(
    iris: list[str], client: SyncTriplestoreClient
) -> dict[str, str]:
    """Batch-resolve labels for a list of IRIs."""
    if not iris:
        return {}
    values = " ".join(f"<{iri}>" for iri in iris)
    sparql = f"""
SELECT ?iri ?label
FROM <{CURRENT_GRAPH}>
WHERE {{
  VALUES ?iri {{ {values} }}
  OPTIONAL {{ ?iri <http://purl.org/dc/terms/title> ?t }}
  OPTIONAL {{ ?iri <http://www.w3.org/2000/01/rdf-schema#label> ?r }}
  OPTIONAL {{ ?iri <http://www.w3.org/2004/02/skos/core#prefLabel> ?s }}
  OPTIONAL {{ ?iri <http://xmlns.com/foaf/0.1/name> ?f }}
  BIND(COALESCE(?t, ?r, ?s, ?f, REPLACE(STR(?iri), ".*[/:#]", "")) AS ?label)
}}
"""
    result = client.query(sparql)
    labels: dict[str, str] = {}
    for b in result.get("results", {}).get("bindings", []):
        labels[b["iri"]["value"]] = b["label"]["value"]
    return labels


def _compute_state_etag(object_iri: str, client: SyncTriplestoreClient) -> str:
    """Compute a path-independent ETag from object_iri + current RDF state."""
    try:
        res = client.query(
            f"""
            SELECT ?p ?o FROM <{CURRENT_GRAPH}>
            WHERE {{ <{object_iri}> ?p ?o . }}
            """
        )
        bindings = res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []
        rows = sorted(
            (
                b.get("p", {}).get("value", ""),
                b.get("o", {}).get("type", ""),
                b.get("o", {}).get("value", ""),
            )
            for b in bindings
            if isinstance(b, dict)
        )
        payload = json.dumps([object_iri, rows], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except Exception:
        return hashlib.sha256(object_iri.encode("utf-8")).hexdigest()


def _query_sempkm_dav_props(
    object_iri: str,
    fallback_type_iri: str,
    client: SyncTriplestoreClient,
    environ: dict,
) -> dict[str, Any]:
    """Query semantic metadata for custom ``sempkm:*`` PROPFIND properties."""
    types: list[str] = []
    tags: list[str] = []
    backlink_count = 0
    try:
        res = client.query(
            f"""
            SELECT ?p ?o FROM <{CURRENT_GRAPH}>
            WHERE {{
              <{object_iri}> ?p ?o .
              VALUES ?p {{
                <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>
                <{BPKM_NS}tags>
                <https://schema.org/keywords>
              }}
            }}
            """
        )
        for b in (res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []):
            p = b.get("p", {}).get("value", "")
            o = b.get("o", {}).get("value", "")
            if not o:
                continue
            if p == "http://www.w3.org/1999/02/22-rdf-syntax-ns#type":
                if o not in types:
                    types.append(o)
            else:
                if o not in tags:
                    tags.append(o)
    except Exception:
        pass

    if not types and fallback_type_iri:
        types = [fallback_type_iri]

    try:
        bl_res = client.query(
            f"""
            SELECT (COUNT(DISTINCT ?s) AS ?cnt) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?s <http://purl.org/dc/terms/references> <{object_iri}> .
            }}
            """
        )
        bl_bindings = bl_res.get("results", {}).get("bindings", []) if isinstance(bl_res, dict) else []
        if bl_bindings:
            backlink_count = int(bl_bindings[0].get("cnt", {}).get("value", 0))
    except Exception:
        backlink_count = 0

    appears_at: list[str] = []
    try:
        from app.vfs.mount_collections import compute_object_appears_at_sync

        user_id = environ.get("sempkm.user_id", "")
        user_iri = f"urn:sempkm:user:{user_id}" if user_id and not str(user_id).startswith("urn:") else str(user_id)
        appears_at = compute_object_appears_at_sync(object_iri, client, user_iri=user_iri)
    except Exception:
        appears_at = []

    is_blob = BPKM_FILE in types
    promoted_types = [t for t in types if t != BPKM_FILE] if is_blob else []

    return {
        "objectIri": object_iri,
        "types": types,
        "tags": tags,
        "appearsAt": appears_at,
        "backlinkCount": backlink_count,
        "isBlob": is_blob,
        "promotedTypes": promoted_types,
    }


class _SemPKMDAVPropMixin:
    """Mixin implementing custom ``sempkm:*`` PROPFIND properties & cross-path LOCK."""

    _client: SyncTriplestoreClient
    _object_iri: str
    _object_label: str
    _type_iri: str
    _read_only: bool
    environ: dict

    def get_ref_url(self) -> str:
        """Canonical IRI-derived ref URL so LOCK coordinates across all paths."""
        if self._object_iri:
            return encode_obj_ref_url(self._object_iri)
        return super().get_ref_url()  # type: ignore[misc]

    def prevent_locking(self) -> bool:
        return bool(self._read_only)

    def get_property_names(self, *, is_allprop: bool):
        names = list(super().get_property_names(is_allprop=is_allprop))  # type: ignore[misc]
        for prop_name in ALL_SEMPKM_PROPS:
            if prop_name not in names:
                names.append(prop_name)
        return names

    def get_property_value(self, name: str):
        if name in ALL_SEMPKM_PROPS:
            meta = getattr(self, "_cached_dav_meta", None)
            if meta is None:
                meta = _query_sempkm_dav_props(
                    self._object_iri, self._type_iri, self._client, self.environ
                )
                self._cached_dav_meta = meta
            if name == SEMPKM_PROP_OBJECT_IRI:
                return meta["objectIri"]
            if name == SEMPKM_PROP_TYPE:
                return ", ".join(meta["types"])
            if name == SEMPKM_PROP_TAGS:
                return ", ".join(meta["tags"])
            if name == SEMPKM_PROP_APPEARS_AT:
                return ", ".join(meta["appearsAt"])
            if name == SEMPKM_PROP_BACKLINK_COUNT:
                return str(meta["backlinkCount"])
            if name == SEMPKM_PROP_IS_BLOB:
                return "true" if meta["isBlob"] else "false"
            if name == SEMPKM_PROP_PROMOTED_TYPES:
                return ", ".join(meta["promotedTypes"])
        return super().get_property_value(name)  # type: ignore[misc]

    def get_display_name(self) -> str:
        meta = getattr(self, "_cached_dav_meta", None)
        if meta is None and self._object_iri:
            try:
                meta = _query_sempkm_dav_props(
                    self._object_iri, self._type_iri, self._client, self.environ
                )
                self._cached_dav_meta = meta
            except Exception:
                meta = None
        types = meta["types"] if meta else ([self._type_iri] if self._type_iri else [])
        is_blob = meta["isBlob"] if meta else (self._type_iri == BPKM_FILE)
        prefix = _type_icon_prefix(types, is_blob)
        label = self._object_label or self.name  # type: ignore[attr-defined]
        return f"{prefix} {label}"


class MountedResourceFile(_SemPKMDAVPropMixin, DAVNonCollection):
    """Renders a mounted RDF object as Markdown with SHACL-aware frontmatter."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        object_iri: str,
        object_label: str,
        type_iri: str,
        event_store=None,
        *,
        read_only: bool = False,
        mount_id: str | None = None,
        mount=None,
        subtree=None,
        write_through: bool = False,
        frontmatter_mode: str = "passthrough",
        allow_arbitrary_typing: bool = False,
        blobs_base_dir: Path | str | None = None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._object_iri = object_iri
        self._object_label = object_label
        self._type_iri = type_iri
        self._event_store = event_store
        self._read_only = bool(read_only)
        self._mount_id = mount_id
        self._mount = mount
        self._subtree = subtree
        self._write_through = bool(
            write_through or (mount is not None and getattr(mount, "is_write_through", False))
        )
        self._frontmatter_mode = (
            getattr(subtree, "frontmatter_mode", None) or frontmatter_mode or "passthrough"
        )
        self._allow_arbitrary_typing = bool(
            getattr(subtree, "allow_arbitrary_typing", allow_arbitrary_typing)
        )
        self._blobs_base_dir = blobs_base_dir
        self._cached_content: bytes | None = None
        self._cached_etag: str | None = None
        self._cached_dav_meta: dict[str, Any] | None = None
        self._write_buffer = None

    def _fetch_pred_values(self) -> dict[str, list[dict]]:
        iri = self._object_iri
        result = self._client.query(
            f"""
            SELECT ?p ?o FROM <{CURRENT_GRAPH}>
            WHERE {{ <{iri}> ?p ?o . }}
            """
        )
        pred_values: dict[str, list[dict]] = {}
        for b in result.get("results", {}).get("bindings", []):
            pred = b["p"]["value"]
            obj = b["o"]
            pred_values.setdefault(pred, []).append(obj)
        return pred_values

    def _render_shacl_frontmatter(self) -> tuple[dict, str]:
        """Build frontmatter dict and body text from SHACL shapes + drift metadata."""
        from app.vfs.write import BPKM_EXTRA_FRONTMATTER

        iri = self._object_iri
        pred_values = self._fetch_pred_values()
        shapes = _get_shapes_for_type(self._type_iri, self._client)

        fm: dict[str, Any] = {
            "object_iri": iri,
            "type_iri": self._type_iri,
        }
        body_text = ""

        iris_needing_labels: list[str] = []
        for shape in shapes:
            if shape.target_class:
                for v in pred_values.get(shape.path, []):
                    if v.get("type") == "uri":
                        iris_needing_labels.append(v["value"])

        label_map = _resolve_labels_for_iris(iris_needing_labels, self._client)
        shape_paths = {s.path for s in shapes}

        for shape in shapes:
            pred_local = shape.path.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
            if pred_local in _BODY_LOCAL_NAMES:
                values = pred_values.get(shape.path, [])
                if values:
                    body_text = values[0]["value"]
                continue

            values = pred_values.get(shape.path, [])
            if not values:
                continue

            key = _safe_fm_key(shape.name)
            if shape.target_class:
                ref_values = []
                for v in values:
                    v_val = v["value"]
                    if v.get("type") == "uri":
                        label = label_map.get(v_val, v_val.rsplit("/", 1)[-1])
                        ref_values.append({"label": label, "iri": v_val})
                    else:
                        ref_values.append(v_val)
                if shape.max_count == 1 and len(ref_values) == 1:
                    fm[key] = ref_values[0]
                else:
                    fm[key] = ref_values
            else:
                str_values = [v["value"] for v in values]
                if shape.max_count == 1 and len(str_values) == 1:
                    fm[key] = str_values[0]
                else:
                    fm[key] = str_values

        # Fallback body lookup if SHACL shape didn't list a body predicate
        if not body_text:
            for pred, vals in pred_values.items():
                local = pred.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
                if local in _BODY_LOCAL_NAMES and vals:
                    body_text = vals[0]["value"]
                    break

        # Fallback title if SHACL shapes weren't loaded/available
        if DCTERMS_TITLE not in shape_paths and DCTERMS_TITLE in pred_values:
            title_vals = pred_values[DCTERMS_TITLE]
            if title_vals:
                fm.setdefault("Title", title_vals[0]["value"])

        # Round-trip bpkm:extraFrontmatter JSON literal in passthrough mode
        if self._frontmatter_mode == "passthrough" and BPKM_EXTRA_FRONTMATTER in pred_values:
            raw_json = pred_values[BPKM_EXTRA_FRONTMATTER][0].get("value", "")
            if raw_json:
                try:
                    extra_dict = json.loads(raw_json)
                    if isinstance(extra_dict, dict):
                        for ek, ev in extra_dict.items():
                            if ek not in fm and ek not in _SYSTEM_KEYS:
                                fm[ek] = ev
                except Exception:
                    pass

        # Round-trip promoted bpkm:* properties in promote mode
        if self._frontmatter_mode == "promote":
            for pred, vals in pred_values.items():
                if pred in shape_paths or pred == BPKM_EXTRA_FRONTMATTER or pred == DCTERMS_TITLE:
                    continue
                if pred.startswith(BPKM_NS):
                    local = pred[len(BPKM_NS):]
                    if local in _INTERNAL_BPKM_LOCALS:
                        continue
                    str_vals = [v["value"] for v in vals]
                    if local not in fm and local not in _SYSTEM_KEYS:
                        fm[local] = str_vals[0] if len(str_vals) == 1 else str_vals

        return fm, body_text

    def _render(self) -> bytes:
        if self._cached_content is not None:
            return self._cached_content

        fm, body_text = self._render_shacl_frontmatter()
        post = frontmatter.Post(content=body_text, **fm)
        self._cached_content = frontmatter.dumps(post).encode("utf-8")
        return self._cached_content

    def get_content_length(self) -> int:
        return len(self._render())

    def get_content_type(self) -> str:
        return "text/markdown; charset=utf-8"

    def get_content(self) -> io.BytesIO:
        return io.BytesIO(self._render())

    def get_etag(self) -> str:
        """Return ETag derived from object IRI + current RDF state digest."""
        if self._cached_etag is None:
            self._cached_etag = _compute_state_etag(self._object_iri, self._client)
        return self._cached_etag

    def support_etag(self) -> bool:
        return True

    def support_content_length(self) -> bool:
        return True

    # --- Write path ---

    def begin_write(self, *, content_type=None) -> io.BytesIO:
        from app.vfs.auth import check_webdav_write_permission
        from app.vfs.write import DavWriteBuffer

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )
        self._write_buffer = DavWriteBuffer()
        return self._write_buffer

    def end_write(self, *, with_errors: bool) -> None:
        if with_errors or self._write_buffer is None:
            if self._write_buffer is not None:
                self._write_buffer.release()
            self._write_buffer = None
            return

        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )

        raw_bytes = self._write_buffer.release()
        self._write_buffer = None

        try:
            new_post = frontmatter.loads(raw_bytes.decode("utf-8"))
        except Exception:
            logger.warning(
                "MountedResourceFile.end_write: failed to parse frontmatter for %s",
                self.path,
            )
            return

        new_fm = dict(new_post.metadata)
        new_body = new_post.content

        pred_values = self._fetch_pred_values()
        old_fm, old_body = self._render_shacl_frontmatter()
        shapes = _get_shapes_for_type(self._type_iri, self._client)

        user_id = self.environ.get("sempkm.user_id")
        user_role = self.environ.get("sempkm.user_role", "member")
        user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

        if self._event_store is None:
            logger.error(
                "MountedResourceFile.end_write: event_store not wired for %s",
                self.path,
            )
            return

        from app.vfs.write import (
            BPKM_EXTRA_FRONTMATTER,
            FrontmatterDriftError,
            diff_frontmatter_with_drift,
            write_body_via_event_store,
            write_properties_via_event_store,
        )

        old_extra_json = (
            pred_values[BPKM_EXTRA_FRONTMATTER][0].get("value")
            if BPKM_EXTRA_FRONTMATTER in pred_values and pred_values[BPKM_EXTRA_FRONTMATTER]
            else None
        )
        promoted_pred_map: dict[str, str] = {}
        shape_paths = {s.path for s in shapes}
        for pred in pred_values:
            if pred.startswith(BPKM_NS) and pred not in shape_paths:
                local = pred[len(BPKM_NS):]
                if local not in _INTERNAL_BPKM_LOCALS:
                    promoted_pred_map[local] = pred

        try:
            changed_props = diff_frontmatter_with_drift(
                new_fm,
                old_fm,
                shapes,
                frontmatter_mode=self._frontmatter_mode,
                old_extra_json=old_extra_json,
                promoted_pred_map=promoted_pred_map,
            )
        except FrontmatterDriftError as exc:
            raise DAVError(HTTP_UNPROCESSABLE_ENTITY, str(exc)) from exc

        # Detect title rename before patching
        old_title = (
            pred_values[DCTERMS_TITLE][0]["value"]
            if DCTERMS_TITLE in pred_values and pred_values[DCTERMS_TITLE]
            else self._object_label
        )
        new_title_val = changed_props.get(DCTERMS_TITLE)

        if changed_props:
            write_properties_via_event_store(
                object_iri=self._object_iri,
                properties=changed_props,
                event_store=self._event_store,
                user_iri=user_iri_str,
                user_role=user_role,
            )
            logger.info(
                "DAV PUT committed property patch for %s (props=%s, user=%s)",
                self._object_iri,
                list(changed_props.keys()),
                user_id,
            )
            from app.vfs.cache import clear_mount_cache
            clear_mount_cache()

            if isinstance(new_title_val, str) and new_title_val.strip() and new_title_val.strip() != old_title:
                try:
                    from app.vfs.wikilink_sync import propagate_title_rename_sync
                    propagate_title_rename_sync(
                        target_iri=self._object_iri,
                        old_title=old_title,
                        new_title=new_title_val.strip(),
                        client=self._client,
                        event_store=self._event_store,
                        user_iri=user_iri_str,
                        user_role=user_role,
                    )
                except Exception:
                    logger.warning("Title rename propagation failed for %s", self._object_iri, exc_info=True)

        if new_body != old_body:
            body_predicate = next(
                (
                    s.path
                    for s in shapes
                    if s.path.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
                    in _BODY_LOCAL_NAMES
                ),
                None,
            )
            write_body_via_event_store(
                object_iri=self._object_iri,
                body=new_body,
                event_store=self._event_store,
                user_iri=user_iri_str,
                user_role=user_role,
                body_predicate=body_predicate,
            )
            logger.info(
                "DAV PUT committed body.set for %s (user=%s)",
                self._object_iri,
                user_id,
            )
            try:
                from app.vfs.wikilink_sync import reconcile_body_links_sync
                reconcile_body_links_sync(
                    source_iri=self._object_iri,
                    body=new_body,
                    client=self._client,
                    event_store=self._event_store,
                    user_iri=user_iri_str,
                    user_role=user_role,
                )
            except Exception:
                logger.warning("Wiki-link sync failed for %s", self._object_iri, exc_info=True)

        self._cached_content = None
        self._cached_etag = None
        self._cached_dav_meta = None

    # --- Lifecycle operations (DELETE / MOVE / COPY) ---

    def handle_delete(self):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )
        if not self._write_through:
            raise DAVError(HTTP_FORBIDDEN, "Delete not supported via WebDAV")
        if self._event_store is None:
            raise DAVError(HTTP_FORBIDDEN, "EventStore unavailable for WebDAV DELETE")

        user_id = self.environ.get("sempkm.user_id")
        user_role = self.environ.get("sempkm.user_role", "member")
        user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

        from app.vfs.write import delete_object_via_event_store
        from app.vfs.cache import clear_mount_cache

        delete_object_via_event_store(
            object_iri=self._object_iri,
            event_store=self._event_store,
            user_iri=user_iri_str,
            user_role=user_role,
        )
        clear_mount_cache()
        return True

    def handle_move(self, dest_path: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )
        if not self._write_through:
            raise DAVError(HTTP_FORBIDDEN, "Move not supported via WebDAV")
        if self._event_store is None or self._mount is None or self._subtree is None:
            raise DAVError(HTTP_FORBIDDEN, "Move requires a writable multi-subtree mount")

        from app.vfs.mount_collections import perform_within_subtree_move

        return perform_within_subtree_move(
            src_resource=self,
            dest_path=dest_path,
            client=self._client,
            mount=self._mount,
            src_subtree=self._subtree,
            event_store=self._event_store,
            environ=self.environ,
        )

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(
            HTTP_FORBIDDEN,
            "COPY is not supported via WebDAV: copying objects is a semantic operation, not a filesystem operation",
        )


class NewMountedResourceFile(DAVNonCollection):
    """Handles WebDAV ``PUT`` creation of a new Markdown file in a satisfiable subtree."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        *,
        mount,
        subtree,
        filename: str,
        dir_context: dict[str, Any] | None = None,
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._subtree = subtree
        self._filename = filename
        self._dir_context = dir_context or {}
        self._event_store = event_store
        self._write_buffer = None
        self._object_iri: str | None = None

    def get_content_length(self) -> int:
        return 0

    def get_content_type(self) -> str:
        return "text/markdown; charset=utf-8"

    def get_content(self) -> io.BytesIO:
        return io.BytesIO(b"")

    def support_etag(self) -> bool:
        return bool(self._object_iri)

    def get_etag(self) -> str | None:
        if not self._object_iri:
            return None
        return _compute_state_etag(self._object_iri, self._client)

    def begin_write(self, *, content_type=None) -> io.BytesIO:
        from app.vfs.auth import check_webdav_write_permission
        from app.vfs.write import DavWriteBuffer

        check_webdav_write_permission(
            self.environ,
            read_only_mount=bool(self._mount.read_only or self._subtree.read_only),
        )
        self._write_buffer = DavWriteBuffer()
        return self._write_buffer

    def end_write(self, *, with_errors: bool) -> None:
        if with_errors or self._write_buffer is None:
            if self._write_buffer is not None:
                self._write_buffer.release()
            self._write_buffer = None
            return

        raw_bytes = self._write_buffer.release()
        self._write_buffer = None

        if self._event_store is None:
            raise DAVError(HTTP_FORBIDDEN, "EventStore unavailable for object creation")

        sat = self._subtree.check_satisfiability()
        if not sat.satisfiable:
            raise DAVError(
                HTTP_FORBIDDEN,
                f"Cannot create file in read-only subtree '{self._subtree.name}': {sat.reason}",
            )

        try:
            text = raw_bytes.decode("utf-8")
            post = frontmatter.loads(text)
            fm = dict(post.metadata)
            body = post.content or ""
        except Exception as exc:
            raise DAVError(HTTP_UNPROCESSABLE_ENTITY, f"Invalid UTF-8/YAML frontmatter: {exc}") from exc

        # Determine target rdf:type
        type_iri = sat.derived_type or (
            resolve_type_iri(self._subtree.default_type) if self._subtree.default_type else f"{BPKM_NS}Note"
        )
        if self._subtree.allow_arbitrary_typing:
            fm_type = fm.get("type_iri") or fm.get("type")
            if isinstance(fm_type, str) and fm_type.strip():
                type_iri = resolve_type_iri(fm_type.strip())

        shapes = _get_shapes_for_type(type_iri, self._client)

        from app.vfs.write import (
            FrontmatterDriftError,
            create_object_via_event_store,
            diff_frontmatter_with_drift,
        )

        try:
            fm_props = diff_frontmatter_with_drift(
                fm,
                {},
                shapes,
                frontmatter_mode=self._subtree.frontmatter_mode,
            )
        except FrontmatterDriftError as exc:
            raise DAVError(HTTP_UNPROCESSABLE_ENTITY, str(exc)) from exc

        title = (
            fm.get("title")
            or fm.get("Title")
            or fm.get("label")
            or fm_props.get(DCTERMS_TITLE)
            or _stem_to_title(self._filename)
        )
        if not isinstance(title, str) or not title.strip():
            title = _stem_to_title(self._filename)
        title = title.strip()

        properties: dict[str, Any] = {}
        # Filter-derived properties first
        for k, v in sat.derived_properties.items():
            properties[k] = list(v) if isinstance(v, list) else v

        # Path-derived properties (e.g. tag folder or date folder)
        if self._dir_context.get("tag"):
            tag_prop = self._subtree.effective_tag_property
            tag_val = str(self._dir_context["tag"])
            existing_tags = properties.get(tag_prop)
            if isinstance(existing_tags, list):
                if tag_val not in existing_tags:
                    existing_tags.append(tag_val)
            elif existing_tags:
                if existing_tags != tag_val:
                    properties[tag_prop] = [existing_tags, tag_val]
            else:
                properties[tag_prop] = [tag_val]

        if self._dir_context.get("year") and self._dir_context.get("month"):
            date_prop = self._subtree.effective_date_property
            if date_prop not in fm_props and date_prop not in properties:
                yr = str(self._dir_context["year"])
                mo = int(self._dir_context["month"])
                day = int(self._dir_context.get("day") or 1)
                properties[date_prop] = f"{yr}-{mo:02d}-{day:02d}T00:00:00+00:00"

        # Apply frontmatter properties (user overrides)
        properties.update(fm_props)
        properties[DCTERMS_TITLE] = title

        body_predicate = next(
            (
                s.path
                for s in shapes
                if s.path.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
                in _BODY_LOCAL_NAMES
            ),
            None,
        )

        user_id = self.environ.get("sempkm.user_id")
        user_role = self.environ.get("sempkm.user_role", "member")
        user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

        new_iri = create_object_via_event_store(
            type_iri=type_iri,
            properties=properties,
            body=body,
            slug=Path(self._filename).stem,
            event_store=self._event_store,
            user_iri=user_iri_str,
            user_role=user_role,
            body_predicate=body_predicate,
        )
        self._object_iri = new_iri

        from app.vfs.cache import clear_mount_cache
        clear_mount_cache()

        # Sync wiki-links & embeds on the new body + late reconciliation for new title
        if body:
            try:
                from app.vfs.wikilink_sync import reconcile_body_links_sync
                reconcile_body_links_sync(
                    source_iri=new_iri,
                    body=body,
                    client=self._client,
                    event_store=self._event_store,
                    user_iri=user_iri_str,
                    user_role=user_role,
                )
            except Exception:
                logger.warning("Wiki-link sync failed on PUT-create for %s", new_iri, exc_info=True)

        try:
            from app.vfs.wikilink_sync import reconcile_unresolved_refs_for_new_object_sync
            reconcile_unresolved_refs_for_new_object_sync(
                new_iri=new_iri,
                titles=[title],
                client=self._client,
                event_store=self._event_store,
                user_iri=user_iri_str,
                user_role=user_role,
            )
        except Exception:
            logger.warning("Late wiki-link reconciliation failed for %s", new_iri, exc_info=True)


class BlobResourceFile(_SemPKMDAVPropMixin, DAVNonCollection):
    """WebDAV resource serving and updating a content-addressed ``bpkm:File`` blob."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        object_iri: str,
        object_label: str,
        type_iri: str = BPKM_FILE,
        event_store=None,
        *,
        read_only: bool = False,
        mount_id: str | None = None,
        mount=None,
        subtree=None,
        write_through: bool = False,
        blobs_base_dir: Path | str | None = None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._object_iri = object_iri
        self._object_label = object_label
        self._type_iri = type_iri or BPKM_FILE
        self._event_store = event_store
        self._read_only = bool(read_only)
        self._mount_id = mount_id
        self._mount = mount
        self._subtree = subtree
        self._write_through = bool(
            write_through or (mount is not None and getattr(mount, "is_write_through", False))
        )
        self._blobs_base_dir = blobs_base_dir
        self._cached_meta: dict[str, Any] | None = None
        self._cached_dav_meta: dict[str, Any] | None = None
        self._cached_etag: str | None = None
        self._write_buffer = None

    def _get_blob_meta(self) -> dict[str, Any]:
        if self._cached_meta is not None:
            return self._cached_meta
        res = self._client.query(
            f"""
            SELECT ?p ?o FROM <{CURRENT_GRAPH}>
            WHERE {{
              <{self._object_iri}> ?p ?o .
              VALUES ?p {{
                <{BPKM_BLOB_REF}>
                <{NFO_HAS_HASH}>
                <{NFO_FILE_NAME}>
                <{NFO_FILE_SIZE}>
                <{DCTERMS_FORMAT}>
              }}
            }}
            """
        )
        meta: dict[str, Any] = {
            "blob_ref": "",
            "hash": "",
            "file_name": self._object_label or "blob",
            "file_size": 0,
            "mime_type": "application/octet-stream",
        }
        for b in (res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []):
            p = b.get("p", {}).get("value", "")
            v = b.get("o", {}).get("value", "")
            if p == BPKM_BLOB_REF:
                meta["blob_ref"] = v
            elif p == NFO_HAS_HASH:
                meta["hash"] = v
            elif p == NFO_FILE_NAME:
                meta["file_name"] = v
            elif p == NFO_FILE_SIZE:
                try:
                    meta["file_size"] = int(v)
                except ValueError:
                    pass
            elif p == DCTERMS_FORMAT:
                meta["mime_type"] = v
        self._cached_meta = meta
        return meta

    def _read_bytes(self) -> bytes:
        meta = self._get_blob_meta()
        ref = meta["blob_ref"] or meta["hash"]
        if not ref:
            return b""
        try:
            return read_blob(ref, base_dir=self._blobs_base_dir)
        except FileNotFoundError:
            return b""

    def get_content_length(self) -> int:
        meta = self._get_blob_meta()
        if meta["file_size"] > 0:
            return meta["file_size"]
        return len(self._read_bytes())

    def get_content_type(self) -> str:
        return self._get_blob_meta()["mime_type"]

    def get_content(self) -> io.BytesIO:
        return io.BytesIO(self._read_bytes())

    def get_etag(self) -> str:
        if self._cached_etag is None:
            self._cached_etag = _compute_state_etag(self._object_iri, self._client)
        return self._cached_etag

    def support_etag(self) -> bool:
        return True

    def support_content_length(self) -> bool:
        return True

    def begin_write(self, *, content_type=None) -> io.BytesIO:
        from app.vfs.auth import check_webdav_write_permission
        from app.vfs.write import DavWriteBuffer

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )
        self._write_buffer = DavWriteBuffer()
        self._incoming_content_type = content_type
        return self._write_buffer

    def end_write(self, *, with_errors: bool) -> None:
        if with_errors or self._write_buffer is None:
            if self._write_buffer is not None:
                self._write_buffer.release()
            self._write_buffer = None
            return

        raw_bytes = self._write_buffer.release()
        self._write_buffer = None

        if self._event_store is None:
            raise DAVError(HTTP_FORBIDDEN, "EventStore unavailable for blob update")

        digest, size, _ = store_blob(raw_bytes, base_dir=self._blobs_base_dir)
        meta = self._get_blob_meta()
        mime = guess_mime_type(
            meta["file_name"],
            getattr(self, "_incoming_content_type", None) or self.environ.get("CONTENT_TYPE"),
        )

        from app.vfs.write import write_properties_via_event_store
        from app.vfs.cache import clear_mount_cache

        user_id = self.environ.get("sempkm.user_id")
        user_role = self.environ.get("sempkm.user_role", "member")
        user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

        write_properties_via_event_store(
            object_iri=self._object_iri,
            properties={
                NFO_HAS_HASH: digest,
                BPKM_BLOB_REF: digest,
                NFO_FILE_SIZE: size,
                DCTERMS_FORMAT: mime,
            },
            event_store=self._event_store,
            user_iri=user_iri_str,
            user_role=user_role,
        )
        clear_mount_cache()
        self._cached_meta = None
        self._cached_etag = None
        self._cached_dav_meta = None

    def handle_delete(self):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )
        if not self._write_through:
            raise DAVError(HTTP_FORBIDDEN, "Delete not supported via WebDAV")
        if self._event_store is None:
            raise DAVError(HTTP_FORBIDDEN, "EventStore unavailable for WebDAV DELETE")

        user_id = self.environ.get("sempkm.user_id")
        user_role = self.environ.get("sempkm.user_role", "member")
        user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

        from app.vfs.write import delete_object_via_event_store
        from app.vfs.cache import clear_mount_cache

        delete_object_via_event_store(
            object_iri=self._object_iri,
            event_store=self._event_store,
            user_iri=user_iri_str,
            user_role=user_role,
        )
        clear_mount_cache()
        return True

    def handle_move(self, dest_path: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._read_only,
        )
        if not self._write_through or self._mount is None or self._subtree is None:
            raise DAVError(HTTP_FORBIDDEN, "Move not supported via WebDAV")
        from app.vfs.mount_collections import perform_within_subtree_move

        return perform_within_subtree_move(
            src_resource=self,
            dest_path=dest_path,
            client=self._client,
            mount=self._mount,
            src_subtree=self._subtree,
            event_store=self._event_store,
            environ=self.environ,
            is_blob=True,
        )

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(
            HTTP_FORBIDDEN,
            "COPY is not supported via WebDAV: copying objects is a semantic operation, not a filesystem operation",
        )


class NewBlobResourceFile(DAVNonCollection):
    """Handles WebDAV ``PUT`` creation of a non-markdown blob file as ``bpkm:File``."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        *,
        mount,
        subtree,
        filename: str,
        dir_context: dict[str, Any] | None = None,
        event_store=None,
        blobs_base_dir: Path | str | None = None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._subtree = subtree
        self._filename = filename
        self._dir_context = dir_context or {}
        self._event_store = event_store
        self._blobs_base_dir = blobs_base_dir
        self._write_buffer = None
        self._object_iri: str | None = None
        self._incoming_content_type: str | None = None

    def get_content_length(self) -> int:
        return 0

    def get_content_type(self) -> str:
        return guess_mime_type(self._filename)

    def get_content(self) -> io.BytesIO:
        return io.BytesIO(b"")

    def support_etag(self) -> bool:
        return bool(self._object_iri)

    def get_etag(self) -> str | None:
        if not self._object_iri:
            return None
        return _compute_state_etag(self._object_iri, self._client)

    def begin_write(self, *, content_type=None) -> io.BytesIO:
        from app.vfs.auth import check_webdav_write_permission
        from app.vfs.write import DavWriteBuffer

        check_webdav_write_permission(
            self.environ,
            read_only_mount=bool(self._mount.read_only or self._subtree.read_only),
        )
        self._incoming_content_type = content_type
        self._write_buffer = DavWriteBuffer()
        return self._write_buffer

    def end_write(self, *, with_errors: bool) -> None:
        if with_errors or self._write_buffer is None:
            if self._write_buffer is not None:
                self._write_buffer.release()
            self._write_buffer = None
            return

        raw_bytes = self._write_buffer.release()
        self._write_buffer = None

        if self._event_store is None:
            raise DAVError(HTTP_FORBIDDEN, "EventStore unavailable for blob creation")

        sat = self._subtree.check_satisfiability()
        if not sat.satisfiable:
            raise DAVError(
                HTTP_FORBIDDEN,
                f"Cannot create blob in read-only subtree '{self._subtree.name}': {sat.reason}",
            )

        digest, size, _ = store_blob(raw_bytes, base_dir=self._blobs_base_dir)
        mime = guess_mime_type(
            self._filename,
            self._incoming_content_type or self.environ.get("CONTENT_TYPE"),
        )

        # Always created as bpkm:File ONLY — never auto-promoted to subtree's default_type
        properties: dict[str, Any] = {
            DCTERMS_TITLE: self._filename,
            NFO_FILE_NAME: self._filename,
            DCTERMS_FORMAT: mime,
            NFO_FILE_SIZE: size,
            NFO_HAS_HASH: digest,
            BPKM_BLOB_REF: digest,
        }
        # Include non-type filter-derived properties if applicable (e.g. tag=urgent)
        for k, v in sat.derived_properties.items():
            properties.setdefault(k, list(v) if isinstance(v, list) else v)

        if self._dir_context.get("tag"):
            tag_prop = self._subtree.effective_tag_property
            properties.setdefault(tag_prop, [str(self._dir_context["tag"])])

        from app.vfs.write import create_object_via_event_store
        from app.vfs.cache import clear_mount_cache

        user_id = self.environ.get("sempkm.user_id")
        user_role = self.environ.get("sempkm.user_role", "member")
        user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

        new_iri = create_object_via_event_store(
            type_iri=BPKM_FILE,
            properties=properties,
            body="",
            slug=Path(self._filename).stem,
            event_store=self._event_store,
            user_iri=user_iri_str,
            user_role=user_role,
        )
        self._object_iri = new_iri
        clear_mount_cache()

        # Late reconciliation for ![[filename]] embeds parked before upload
        try:
            from app.vfs.wikilink_sync import reconcile_unresolved_refs_for_new_object_sync
            reconcile_unresolved_refs_for_new_object_sync(
                new_iri=new_iri,
                titles=[self._filename, Path(self._filename).stem],
                mime_type=mime,
                client=self._client,
                event_store=self._event_store,
                user_iri=user_iri_str,
                user_role=user_role,
            )
        except Exception:
            logger.warning("Late embed reconciliation failed for %s", new_iri, exc_info=True)
