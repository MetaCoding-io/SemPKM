"""ZIP export engine for VFS knowledge-graph and custom mount projections.

Projects RDF objects from ``urn:sempkm:current`` as Markdown files with
SHACL-aware YAML frontmatter inside a downloadable ``.zip`` archive.

Supports:
- Full vault export (``by-type``, ``by-model``, ``flat``, ``by-date``,
  ``by-tag``, ``by-property``, or ``template``) with optional attachment
  inclusion (``include_attachments=True``).
- Saved mount export (all strategies, chained strategies, ``template`` mounts,
  and ``model:<model_id>`` system mounts).
- Strict zip-slip path sanitization (no ``..``, no leading ``/``, no Windows
  drive prefixes, no backslashes or control characters).
- Deterministic collision deduplication (``--<iri_hash6>`` + numeric fallback).
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import frontmatter
from fastapi import HTTPException

from app.auth.models import User
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.services.shapes import PropertyShape
from app.sparql.builder import safe_iri, sparql_escape_string
from app.triplestore.client import TriplestoreClient
from app.vfs.mount_collections import _MONTH_NAMES, _build_file_map_from_bindings, _slugify
from app.vfs.mount_resource import _BODY_LOCAL_NAMES, _SYSTEM_KEYS, _safe_fm_key
from app.vfs.mount_service import (
    CREATED_AT,
    CREATED_BY,
    DATE_PROPERTY,
    DIRECTORY_STRATEGY,
    FILENAME_TEMPLATE,
    GRAPH_MOUNTS,
    GROUP_BY_PROPERTY,
    MOUNT_NAME,
    MOUNT_PATH,
    NS_MOUNT,
    NS_SEMPKM,
    PATH_TEMPLATE,
    READ_ONLY,
    SCOPE_QUERY,
    SPARQL_SCOPE,
    TYPE_FILTER,
    VISIBILITY,
    MountDefinition,
)
from app.vfs.resources import _PREDICATE_LABELS, _SKIP_PREDICATES
from app.vfs.strategies import (
    PRED_QUERY_TEXT,
    QUERIES_GRAPH,
    build_chain_narrowing_filter,
    build_scope_filter,
    query_date_month_folders,
    query_date_year_folders,
    query_flat_objects,
    query_has_uncategorized,
    query_objects_by_date,
    query_objects_by_property,
    query_objects_by_tag,
    query_objects_by_type,
    query_property_folders,
    query_tag_folders,
    query_type_folders,
    query_uncategorized_objects,
)
from app.vfs.template_strategy import (
    load_template_tree_async,
    sanitize_path_segment,
    validate_path_template,
)

logger = logging.getLogger(__name__)

VALID_VAULT_EXPORT_STRATEGIES = frozenset({
    "by-type",
    "by-model",
    "flat",
    "by-date",
    "by-tag",
    "by-property",
    "template",
})

_DEFAULT_DATE_PROPERTY = "http://purl.org/dc/terms/created"
_DEFAULT_TAG_PROPERTY = "urn:sempkm:model:basic-pkm:tags"

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_MOUNT_ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")

# Deterministic timestamp for ZIP entries (2026-01-01 00:00:00)
_FIXED_ZIP_DT = (2026, 1, 1, 0, 0, 0)


# ── Path & Filename Sanitization ─────────────────────────────────────


def validate_zip_entry_path(entry_path: str) -> str:
    """Strictly validate that *entry_path* cannot perform zip-slip traversal.

    Raises ``ValueError`` if *entry_path* is empty, absolute, contains ``..``
    traversal segments, backslashes, Windows drive letters, or control chars.
    """
    if not isinstance(entry_path, str) or not entry_path.strip():
        raise ValueError("ZIP entry path must be a non-empty string.")
    if _CONTROL_CHARS_RE.search(entry_path):
        raise ValueError("ZIP entry path contains control or null characters.")
    if "\\" in entry_path:
        raise ValueError("ZIP entry path must not contain backslashes.")
    if entry_path.startswith("/") or _WINDOWS_DRIVE_RE.match(entry_path):
        raise ValueError(f"ZIP entry path must be relative: {entry_path!r}")

    parts = entry_path.split("/")
    for seg in parts:
        if not seg or seg in (".", "..") or ".." in seg:
            raise ValueError(f"Unsafe ZIP entry path segment {seg!r} in {entry_path!r}")
    return entry_path


def _finalize_zip_stem(segment: str, fallback: str) -> str:
    """Ensure a sanitized leaf stem has no ``..`` or trailing dots/hyphens."""
    while ".." in segment:
        segment = segment.replace("..", "-")
    while segment and (segment[-1] in (".", "-") or segment[-1].isspace()):
        segment = segment[:-1]
    if not segment or segment in (".", "..") or ".." in segment:
        return fallback
    return segment


def sanitize_zip_entry_path(
    raw_path: str,
    *,
    allow_non_md: bool = False,
    fallback_stem: str = "untitled",
) -> str:
    """Sanitize an arbitrary virtual path into a zip-slip-safe relative path.

    Strips leading slashes, Windows drive prefixes, backslashes, control
    characters, and traversal segments (``.`` / ``..``), then sanitizes every
    remaining segment while preserving the ``.md`` (or non-md attachment)
    extension on the leaf filename.
    """
    if not raw_path:
        return f"{fallback_stem}.md" if not allow_non_md else fallback_stem

    cleaned = _CONTROL_CHARS_RE.sub("", str(raw_path)).replace("\\", "/")
    cleaned = _WINDOWS_DRIVE_RE.sub("", cleaned).lstrip("/")

    raw_parts = [p for p in cleaned.split("/") if p and p not in (".", "..")]
    if not raw_parts:
        return f"{fallback_stem}.md" if not allow_non_md else fallback_stem

    safe_parts: list[str] = []
    for idx, part in enumerate(raw_parts):
        is_last = idx == len(raw_parts) - 1
        if is_last:
            if not allow_non_md:
                stem = part[:-3] if part.lower().endswith(".md") else part
                dedup_match = re.match(r"^(.*?)(--[0-9a-f]{6})$", stem)
                if dedup_match:
                    base_stem, dedup_suffix = dedup_match.groups()
                    safe_base = _finalize_zip_stem(
                        sanitize_path_segment(base_stem, fallback=fallback_stem),
                        fallback_stem,
                    )
                    safe_parts.append(f"{safe_base}{dedup_suffix}.md")
                else:
                    safe_stem = _finalize_zip_stem(
                        sanitize_path_segment(stem, fallback=fallback_stem),
                        fallback_stem,
                    )
                    safe_parts.append(f"{safe_stem}.md")
            else:
                if "." in part and not part.startswith("."):
                    stem, ext = part.rsplit(".", 1)
                    safe_stem = _finalize_zip_stem(
                        sanitize_path_segment(stem, fallback=fallback_stem),
                        fallback_stem,
                    )
                    safe_ext = re.sub(r"[^A-Za-z0-9]+", "", ext)[:16]
                    safe_parts.append(f"{safe_stem}.{safe_ext}" if safe_ext else safe_stem)
                else:
                    safe_leaf = _finalize_zip_stem(
                        sanitize_path_segment(part, fallback=fallback_stem),
                        fallback_stem,
                    )
                    safe_parts.append(safe_leaf)
        else:
            safe_parts.append(sanitize_path_segment(part, fallback="_uncategorized"))

    candidate = "/".join(safe_parts)
    return validate_zip_entry_path(candidate)


def sanitize_download_filename(raw_name: str, default: str = "sempkm-vault.zip") -> str:
    """Return a safe ``Content-Disposition`` ``.zip`` filename."""
    cleaned = _CONTROL_CHARS_RE.sub("", str(raw_name or "")).strip()
    if cleaned.lower().endswith(".zip"):
        cleaned = cleaned[:-4]
    slug = _slugify(cleaned)
    if not slug or slug == "untitled":
        return default if default.endswith(".zip") else f"{default}.zip"
    return f"{slug[:80]}.zip"


def deduplicate_zip_path(
    candidate_path: str,
    identity_key: str,
    used_paths_lower: set[str],
) -> str:
    """Ensure *candidate_path* is unique (case-insensitively) within a ZIP.

    If *candidate_path* collides with an entry already in *used_paths_lower*,
    deterministically appends ``--<sha256(identity_key)[:6]>`` (plus a numeric
    counter if the hash suffix also collides) before the extension.
    """
    safe_candidate = validate_zip_entry_path(candidate_path)
    if safe_candidate.lower() not in used_paths_lower:
        used_paths_lower.add(safe_candidate.lower())
        return safe_candidate

    if "/" in safe_candidate:
        parent, filename = safe_candidate.rsplit("/", 1)
        prefix = f"{parent}/"
    else:
        filename = safe_candidate
        prefix = ""

    if "." in filename:
        stem_candidate, ext = filename.rsplit(".", 1)
        if stem_candidate and ext:
            stem = stem_candidate
            dot_ext = f".{ext}"
        else:
            stem = filename
            dot_ext = ""
    else:
        stem = filename
        dot_ext = ""

    iri_hash = hashlib.sha256(identity_key.encode("utf-8")).hexdigest()[:6]
    attempt = f"{prefix}{stem}--{iri_hash}{dot_ext}"
    if attempt.lower() not in used_paths_lower:
        used_paths_lower.add(attempt.lower())
        return attempt

    counter = 2
    while True:
        attempt = f"{prefix}{stem}--{iri_hash}-{counter}{dot_ext}"
        if attempt.lower() not in used_paths_lower:
            used_paths_lower.add(attempt.lower())
            return attempt
        counter += 1


# ── Batched Markdown + YAML Frontmatter Rendering ────────────────────


async def _fetch_shapes_for_types_async(
    type_iris: list[str],
    client: TriplestoreClient,
) -> dict[str, list[PropertyShape]]:
    """Batch-fetch SHACL property shapes for all *type_iris* across model graphs."""
    clean_types = sorted({t for t in type_iris if t})
    if not clean_types:
        return {}

    values = " ".join(safe_iri(t) for t in clean_types)
    sparql = f"""
PREFIX sh: <http://www.w3.org/ns/shacl#>
SELECT ?typeIri ?path ?name ?datatype ?targetClass ?order ?minCount ?maxCount
WHERE {{
  VALUES ?typeIri {{ {values} }}
  GRAPH ?g {{
    ?shape sh:targetClass ?typeIri ;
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
ORDER BY ?typeIri ?order
"""
    result = await client.query(sparql)
    shapes_by_type: dict[str, list[PropertyShape]] = {}
    seen_paths: dict[str, set[str]] = {}

    for b in result.get("results", {}).get("bindings", []):
        t_iri = b["typeIri"]["value"]
        path = b["path"]["value"]
        if path in seen_paths.setdefault(t_iri, set()):
            continue
        seen_paths[t_iri].add(path)

        raw_name = b.get("name", {}).get("value")
        name = raw_name or path.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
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

        shapes_by_type.setdefault(t_iri, []).append(
            PropertyShape(
                path=path,
                name=name,
                datatype=datatype,
                target_class=target_class,
                order=order,
                min_count=min_count,
                max_count=max_count,
            )
        )

    for s_list in shapes_by_type.values():
        s_list.sort(key=lambda s: s.order)

    return shapes_by_type


async def _resolve_labels_batch_async(
    iris: list[str],
    client: TriplestoreClient,
) -> dict[str, str]:
    """Batch-resolve display labels for referenced object IRIs."""
    unique_iris = sorted({i for i in iris if i})
    if not unique_iris:
        return {}

    labels: dict[str, str] = {}
    for start in range(0, len(unique_iris), 100):
        chunk = unique_iris[start : start + 100]
        values = " ".join(safe_iri(i) for i in chunk)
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
        res = await client.query(sparql)
        for b in res.get("results", {}).get("bindings", []):
            labels[b["iri"]["value"]] = b["label"]["value"]
    return labels


async def render_objects_markdown_batch(
    objects: list[dict[str, str]],
    client: TriplestoreClient,
) -> dict[str, bytes]:
    """Batch-render a collection of RDF objects as UTF-8 Markdown+frontmatter bytes.

    Args:
        objects: List of ``{"iri": ..., "label": ..., "type_iri": ...}`` dicts.
        client: Async ``TriplestoreClient``.

    Returns:
        Mapping of ``object_iri -> rendered_bytes``.
    """
    unique_objs: dict[str, dict[str, str]] = {}
    for obj in objects:
        iri = obj.get("iri", "")
        if iri and iri not in unique_objs:
            unique_objs[iri] = obj

    if not unique_objs:
        return {}

    iris = sorted(unique_objs.keys())
    type_iris = [obj.get("type_iri", "") for obj in unique_objs.values() if obj.get("type_iri")]

    shapes_by_type = await _fetch_shapes_for_types_async(type_iris, client)

    # Batch-fetch all predicates/objects for these IRIs
    pred_values_by_iri: dict[str, dict[str, list[dict]]] = {}
    for start in range(0, len(iris), 100):
        chunk = iris[start : start + 100]
        values = " ".join(safe_iri(i) for i in chunk)
        sparql = f"""
SELECT ?iri ?p ?o
FROM <{CURRENT_GRAPH}>
WHERE {{
  VALUES ?iri {{ {values} }}
  ?iri ?p ?o .
}}
"""
        res = await client.query(sparql)
        for b in res.get("results", {}).get("bindings", []):
            o_iri = b["iri"]["value"]
            pred = b["p"]["value"]
            obj_node = b["o"]
            pred_values_by_iri.setdefault(o_iri, {}).setdefault(pred, []).append(obj_node)

    # Collect referenced object IRIs needing label resolution
    ref_iris: list[str] = []
    for iri, obj_meta in unique_objs.items():
        t_iri = obj_meta.get("type_iri", "")
        shapes = shapes_by_type.get(t_iri, [])
        p_map = pred_values_by_iri.get(iri, {})
        for shape in shapes:
            if shape.target_class:
                for v in p_map.get(shape.path, []):
                    if v.get("type") == "uri":
                        ref_iris.append(v["value"])

    ref_labels = await _resolve_labels_batch_async(ref_iris, client)

    rendered: dict[str, bytes] = {}
    canonical_body_pred = str(SEMPKM.body)

    for iri in iris:
        obj_meta = unique_objs[iri]
        label = obj_meta.get("label") or iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
        t_iri = obj_meta.get("type_iri", "")
        p_map = pred_values_by_iri.get(iri, {})
        shapes = shapes_by_type.get(t_iri, [])

        # If type_iri wasn't passed in the binding, check rdf:type in p_map
        if not t_iri:
            rdf_types = [
                v["value"]
                for v in p_map.get("http://www.w3.org/1999/02/22-rdf-syntax-ns#type", [])
                if v.get("value") and v["value"] != "http://www.w3.org/2000/01/rdf-schema#Resource"
            ]
            if rdf_types:
                t_iri = rdf_types[0]
                if t_iri in shapes_by_type:
                    shapes = shapes_by_type[t_iri]

        fm: dict[str, Any] = {
            "object_iri": iri,
        }
        if t_iri:
            fm["type_iri"] = t_iri
        fm["label"] = label

        body_text = ""
        shaped_preds: set[str] = set()

        for shape in shapes:
            shaped_preds.add(shape.path)
            pred_local = shape.path.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]

            if pred_local in _BODY_LOCAL_NAMES:
                vals = p_map.get(shape.path, [])
                if vals:
                    body_text = vals[0].get("value", "")
                continue

            vals = p_map.get(shape.path, [])
            if not vals:
                continue

            key = _safe_fm_key(shape.name)
            if shape.target_class:
                ref_vals = []
                for v in vals:
                    v_val = v.get("value", "")
                    if v.get("type") == "uri":
                        ref_label = ref_labels.get(
                            v_val,
                            v_val.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1],
                        )
                        ref_vals.append({"label": ref_label, "iri": v_val})
                    else:
                        ref_vals.append(v_val)
                fm[key] = ref_vals[0] if (shape.max_count == 1 and len(ref_vals) == 1) else ref_vals
            else:
                str_vals = [v.get("value", "") for v in vals]
                fm[key] = str_vals[0] if (shape.max_count == 1 and len(str_vals) == 1) else str_vals

        # Fallback for canonical body & unshaped known predicates
        if not body_text and canonical_body_pred in p_map:
            body_vals = p_map[canonical_body_pred]
            if body_vals:
                body_text = body_vals[0].get("value", "")

        for pred, vals in p_map.items():
            if pred in _SKIP_PREDICATES or pred in shaped_preds:
                continue
            pred_local = pred.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
            if pred_local in _BODY_LOCAL_NAMES:
                if not body_text and vals:
                    body_text = vals[0].get("value", "")
                continue
            if pred in _PREDICATE_LABELS and vals:
                fm_key = _PREDICATE_LABELS[pred]
                if fm_key not in fm:
                    fm[fm_key] = vals[0].get("value", "") if len(vals) == 1 else [v.get("value", "") for v in vals]

        post = frontmatter.Post(body_text)
        post.metadata.update(fm)
        rendered[iri] = frontmatter.dumps(post).encode("utf-8")

    return rendered


# ── Attachment Collection ────────────────────────────────────────────


def _get_attachment_roots() -> list[tuple[str, Path]]:
    """Return configured (prefix, Path) pairs for attachment directories."""
    att_dir = Path(os.environ.get("SEMPKM_ATTACHMENTS_DIR", "./data/attachments"))
    pdf_dir = Path(os.environ.get("SEMPKM_RESEARCH_PDF_DIR", "./data/research_pdfs"))
    return [
        ("attachments", att_dir),
        ("attachments/papers", pdf_dir),
    ]


def collect_attachments() -> list[tuple[str, bytes]]:
    """Collect attachment files from disk safely without symlink/path escape.

    Returns list of ``(raw_zip_path, file_bytes)`` pairs.
    """
    collected: list[tuple[str, bytes]] = []
    skip_names = {"index.json", ".index.json.lock"}

    for zip_prefix, root_dir in _get_attachment_roots():
        if not root_dir.is_dir():
            continue
        root_real = root_dir.resolve()
        for file_path in sorted(root_dir.rglob("*")):
            if not file_path.is_file():
                continue
            try:
                rel_path = file_path.relative_to(root_dir)
                if any(part.startswith(".") for part in rel_path.parts) or file_path.name in skip_names:
                    continue
                resolved = file_path.resolve()
                if not resolved.is_relative_to(root_real):
                    logger.warning("Skipping attachment escaping root: %s", file_path)
                    continue
                rel = rel_path.as_posix()
                safe_rel = sanitize_zip_entry_path(f"{zip_prefix}/{rel}", allow_non_md=True)
                collected.append((safe_rel, resolved.read_bytes()))
            except Exception as exc:
                logger.warning("Failed reading attachment %s: %s", file_path, exc)

    return collected


# ── ZIP Builder ──────────────────────────────────────────────────────


def build_zip_archive(
    markdown_entries: list[tuple[str, dict[str, str]]],
    rendered_by_iri: dict[str, bytes],
    attachments: list[tuple[str, bytes]] | None = None,
) -> bytes:
    """Assemble a deterministic, zip-slip-safe ZIP archive in memory.

    Args:
        markdown_entries: List of ``(raw_zip_path, obj_info)`` pairs.
        rendered_by_iri: Mapping ``iri -> UTF-8 markdown bytes``.
        attachments: Optional list of ``(raw_zip_path, file_bytes)`` pairs.

    Returns:
        Raw bytes of the compressed ``.zip`` archive.
    """
    buf = io.BytesIO()
    used_paths_lower: set[str] = set()

    # Sort deterministically by sanitized path + IRI, skipping duplicate (path, iri) pairs
    planned: list[tuple[str, str, bytes]] = []
    seen_entry_keys: set[tuple[str, str]] = set()
    for raw_path, obj in markdown_entries:
        iri = obj.get("iri", "")
        safe_path = sanitize_zip_entry_path(raw_path, allow_non_md=False)
        entry_key = (safe_path.lower(), iri)
        if entry_key in seen_entry_keys:
            continue
        seen_entry_keys.add(entry_key)
        content = rendered_by_iri.get(iri, b"")
        planned.append((safe_path, iri, content))

    planned.sort(key=lambda item: (item[0].lower(), item[1]))

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for safe_path, iri, content in planned:
            final_path = deduplicate_zip_path(safe_path, iri, used_paths_lower)
            zi = zipfile.ZipInfo(filename=final_path, date_time=_FIXED_ZIP_DT)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, content)

        if attachments:
            for att_path, att_bytes in sorted(attachments, key=lambda x: x[0].lower()):
                safe_att = sanitize_zip_entry_path(att_path, allow_non_md=True)
                final_att = deduplicate_zip_path(
                    safe_att,
                    hashlib.sha256(att_bytes).hexdigest(),
                    used_paths_lower,
                )
                zi = zipfile.ZipInfo(filename=final_att, date_time=_FIXED_ZIP_DT)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o644 << 16
                zf.writestr(zi, att_bytes)

    return buf.getvalue()


# ── Strategy & Mount Planning ────────────────────────────────────────


async def _collect_strategy_entries_async(
    client: TriplestoreClient,
    mount: MountDefinition,
    strategy: str,
    scope_filter: str,
    prefix_parts: list[str],
    *,
    chain: list[str] | None = None,
    chain_depth: int = 0,
) -> list[tuple[str, dict[str, str]]]:
    """Recursively collect ``(raw_zip_path, obj_info)`` entries for a strategy or chain."""
    is_chain_mode = chain is not None
    is_terminal = (not is_chain_mode) or (chain_depth >= len(chain) - 1)

    if is_chain_mode and not is_terminal:
        cur_strat = chain[chain_depth]
        entries: list[tuple[str, dict[str, str]]] = []
        folders = await _query_folder_names_async(client, mount, cur_strat, scope_filter)
        effective_mount = replace(
            mount,
            date_property=mount.date_property or _DEFAULT_DATE_PROPERTY,
            group_by_property=mount.group_by_property
            or (_DEFAULT_TAG_PROPERTY if cur_strat == "by-tag" else None),
        )
        for folder_val in folders:
            narrowing = build_chain_narrowing_filter(cur_strat, folder_val, effective_mount)
            next_scope = f"{scope_filter}\n  {narrowing}" if (scope_filter and narrowing) else (narrowing or scope_filter)
            sub_entries = await _collect_strategy_entries_async(
                client,
                mount,
                chain[chain_depth + 1],
                next_scope,
                prefix_parts + [folder_val],
                chain=chain,
                chain_depth=chain_depth + 1,
            )
            entries.extend(sub_entries)
        return entries

    # Terminal depth (or single non-chain strategy)
    entries = []
    if strategy == "flat":
        res = await client.query(query_flat_objects(scope_filter))
        file_map = _build_file_map_from_bindings(
            res.get("results", {}).get("bindings", []),
            filename_template=mount.filename_template,
        )
        for fname, obj in file_map.items():
            entries.append(("/".join(prefix_parts + [fname]), obj))
        return entries

    if strategy == "by-type":
        t_res = await client.query(query_type_folders(scope_filter))
        for tb in t_res.get("results", {}).get("bindings", []):
            type_iri = tb["typeIri"]["value"]
            type_label = tb["typeLabel"]["value"]
            o_res = await client.query(query_objects_by_type(type_iri, scope_filter))
            bindings = o_res.get("results", {}).get("bindings", [])
            for b in bindings:
                b.setdefault("typeIri", {"value": type_iri})
            file_map = _build_file_map_from_bindings(
                bindings,
                filename_template=mount.filename_template,
            )
            for fname, obj in file_map.items():
                entries.append(("/".join(prefix_parts + [type_label, fname]), obj))
        return entries

    if strategy == "by-date":
        date_prop = mount.date_property or _DEFAULT_DATE_PROPERTY
        y_res = await client.query(query_date_year_folders(date_prop, scope_filter))
        for yb in y_res.get("results", {}).get("bindings", []):
            year = yb.get("year", {}).get("value", "")
            if not year:
                continue
            m_res = await client.query(query_date_month_folders(date_prop, year, scope_filter))
            for mb in m_res.get("results", {}).get("bindings", []):
                m_str = mb.get("monthNum", {}).get("value", "")
                try:
                    m_num = int(float(m_str))
                except (ValueError, TypeError):
                    continue
                month_folder = f"{m_num:02d}-{_MONTH_NAMES.get(m_num, 'Unknown')}"
                o_res = await client.query(query_objects_by_date(date_prop, year, m_num, scope_filter))
                file_map = _build_file_map_from_bindings(
                    o_res.get("results", {}).get("bindings", []),
                    filename_template=mount.filename_template,
                )
                for fname, obj in file_map.items():
                    entries.append(("/".join(prefix_parts + [year, month_folder, fname]), obj))
        return entries

    if strategy == "by-tag":
        tag_prop = mount.group_by_property or _DEFAULT_TAG_PROPERTY
        t_res = await client.query(query_tag_folders(tag_prop, scope_filter))
        seen_tags: set[str] = set()
        for tb in t_res.get("results", {}).get("bindings", []):
            tag_val = tb.get("tagValue", {}).get("value", "")
            if not tag_val or tag_val in seen_tags:
                continue
            seen_tags.add(tag_val)
            o_res = await client.query(query_objects_by_tag(tag_prop, tag_val, scope_filter))
            file_map = _build_file_map_from_bindings(
                o_res.get("results", {}).get("bindings", []),
                filename_template=mount.filename_template,
            )
            for fname, obj in file_map.items():
                entries.append(("/".join(prefix_parts + [tag_val, fname]), obj))
        uncat_res = await client.query(query_has_uncategorized(tag_prop, scope_filter))
        if uncat_res.get("boolean", False):
            u_res = await client.query(query_uncategorized_objects(tag_prop, scope_filter))
            file_map = _build_file_map_from_bindings(
                u_res.get("results", {}).get("bindings", []),
                filename_template=mount.filename_template,
            )
            for fname, obj in file_map.items():
                entries.append(("/".join(prefix_parts + ["_uncategorized", fname]), obj))
        return entries

    if strategy == "by-property":
        if not mount.group_by_property:
            raise HTTPException(400, "by-property strategy requires group_by_property.")
        p_res = await client.query(query_property_folders(mount.group_by_property, scope_filter))
        for pb in p_res.get("results", {}).get("bindings", []):
            group_val = pb.get("groupValue", {}).get("value", "")
            group_label = pb.get("groupLabel", {}).get("value", "") or group_val
            is_iri = pb.get("groupValue", {}).get("type") == "uri"
            o_res = await client.query(
                query_objects_by_property(mount.group_by_property, group_val, is_iri, scope_filter)
            )
            file_map = _build_file_map_from_bindings(
                o_res.get("results", {}).get("bindings", []),
                filename_template=mount.filename_template,
            )
            for fname, obj in file_map.items():
                entries.append(("/".join(prefix_parts + [group_label, fname]), obj))
        uncat_res = await client.query(query_has_uncategorized(mount.group_by_property, scope_filter))
        if uncat_res.get("boolean", False):
            u_res = await client.query(query_uncategorized_objects(mount.group_by_property, scope_filter))
            file_map = _build_file_map_from_bindings(
                u_res.get("results", {}).get("bindings", []),
                filename_template=mount.filename_template,
            )
            for fname, obj in file_map.items():
                entries.append(("/".join(prefix_parts + ["_uncategorized", fname]), obj))
        return entries

    raise HTTPException(400, f"Unsupported export strategy '{strategy}'.")


async def _query_folder_names_async(
    client: TriplestoreClient,
    mount: MountDefinition,
    strategy: str,
    scope_filter: str,
) -> list[str]:
    """Query top-level folder names for a chain level."""
    if strategy == "by-type":
        res = await client.query(query_type_folders(scope_filter))
        return list(
            dict.fromkeys(
                b["typeLabel"]["value"]
                for b in res.get("results", {}).get("bindings", [])
                if b.get("typeLabel", {}).get("value")
            )
        )
    if strategy == "by-date":
        date_prop = mount.date_property or _DEFAULT_DATE_PROPERTY
        res = await client.query(query_date_year_folders(date_prop, scope_filter))
        return list(
            dict.fromkeys(
                b["year"]["value"]
                for b in res.get("results", {}).get("bindings", [])
                if b.get("year", {}).get("value")
            )
        )
    if strategy == "by-tag":
        tag_prop = mount.group_by_property or _DEFAULT_TAG_PROPERTY
        res = await client.query(query_tag_folders(tag_prop, scope_filter))
        return list(
            dict.fromkeys(
                b["tagValue"]["value"]
                for b in res.get("results", {}).get("bindings", [])
                if b.get("tagValue", {}).get("value")
            )
        )
    if strategy == "by-property":
        if not mount.group_by_property:
            return []
        res = await client.query(query_property_folders(mount.group_by_property, scope_filter))
        return list(
            dict.fromkeys(
                b["groupLabel"]["value"]
                for b in res.get("results", {}).get("bindings", [])
                if b.get("groupLabel", {}).get("value")
            )
        )
    return []


async def _collect_by_model_entries_async(
    client: TriplestoreClient,
    *,
    only_model_id: str | None = None,
) -> list[tuple[str, dict[str, str]]]:
    """Collect ``{model_id}/{type_label}/{filename}`` (or ``{type_label}/{filename}`` for single model)."""
    models_res = await client.query(
        """
        SELECT DISTINCT ?modelId FROM <urn:sempkm:models>
        WHERE {
          ?model a <urn:sempkm:MentalModel> ;
                 <urn:sempkm:modelId> ?modelId .
        }
        ORDER BY ?modelId
        """
    )
    model_ids = [b["modelId"]["value"] for b in models_res.get("results", {}).get("bindings", [])]
    if only_model_id is not None:
        if only_model_id not in model_ids:
            raise HTTPException(404, f"Model mount 'model:{only_model_id}' not found.")
        target_models = [only_model_id]
    else:
        target_models = sorted(model_ids)

    entries: list[tuple[str, dict[str, str]]] = []
    for model_id in target_models:
        types_res = await client.query(
            f"""
            PREFIX sh: <http://www.w3.org/ns/shacl#>
            SELECT DISTINCT ?typeLabel ?class
            FROM <urn:sempkm:model:{model_id}:shapes>
            WHERE {{
              ?shape sh:targetClass ?class .
              BIND(REPLACE(STR(?class), ".*[/:#]", "") AS ?typeLabel)
            }}
            ORDER BY ?typeLabel
            """
        )
        for tb in types_res.get("results", {}).get("bindings", []):
            type_label = tb["typeLabel"]["value"]
            type_iri = tb["class"]["value"]
            o_res = await client.query(query_objects_by_type(type_iri, ""))
            bindings = o_res.get("results", {}).get("bindings", [])
            for b in bindings:
                b.setdefault("typeIri", {"value": type_iri})
            file_map = _build_file_map_from_bindings(bindings)
            for fname, obj in file_map.items():
                if only_model_id is not None:
                    entries.append((f"{type_label}/{fname}", obj))
                else:
                    entries.append((f"{model_id}/{type_label}/{fname}", obj))
    return entries


async def _get_mount_by_id_for_export(
    mount_id: str,
    client: TriplestoreClient,
) -> MountDefinition | None:
    """Fetch a custom MountDefinition by UUID safely."""
    if not mount_id or not _SAFE_MOUNT_ID_RE.match(mount_id):
        raise HTTPException(400, f"Invalid mount ID '{mount_id}'.")
    mount_iri = f"{NS_MOUNT}{mount_id}"
    safe_mount_ref = safe_iri(mount_iri)

    result = await client.query(
        f"""
        SELECT ?name ?path ?strategy ?groupByProp ?dateProp
               ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
               ?filenameTemplate ?pathTemplate ?readOnly
               (GROUP_CONCAT(DISTINCT ?tf; separator="|") AS ?typeFilters)
        FROM <{GRAPH_MOUNTS}>
        WHERE {{
          {safe_mount_ref} a <{NS_SEMPKM}MountSpec> ;
                        <{MOUNT_NAME}> ?name ;
                        <{MOUNT_PATH}> ?path ;
                        <{DIRECTORY_STRATEGY}> ?strategy ;
                        <{CREATED_BY}> ?createdBy ;
                        <{VISIBILITY}> ?visibility .
          OPTIONAL {{ {safe_mount_ref} <{GROUP_BY_PROPERTY}> ?groupByProp }}
          OPTIONAL {{ {safe_mount_ref} <{DATE_PROPERTY}> ?dateProp }}
          OPTIONAL {{ {safe_mount_ref} <{SPARQL_SCOPE}> ?scope }}
          OPTIONAL {{ {safe_mount_ref} <{SCOPE_QUERY}> ?scopeQuery }}
          OPTIONAL {{ {safe_mount_ref} <{CREATED_AT}> ?createdAt }}
          OPTIONAL {{ {safe_mount_ref} <{TYPE_FILTER}> ?tf }}
          OPTIONAL {{ {safe_mount_ref} <{FILENAME_TEMPLATE}> ?filenameTemplate }}
          OPTIONAL {{ {safe_mount_ref} <{PATH_TEMPLATE}> ?pathTemplate }}
          OPTIONAL {{ {safe_mount_ref} <{READ_ONLY}> ?readOnly }}
        }}
        GROUP BY ?name ?path ?strategy ?groupByProp ?dateProp
                 ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                 ?filenameTemplate ?pathTemplate ?readOnly
        LIMIT 1
        """
    )
    bindings = result.get("results", {}).get("bindings", [])
    if not bindings:
        return None

    b = bindings[0]
    tf_raw = b.get("typeFilters", {}).get("value", "")
    type_filter = [s for s in tf_raw.split("|") if s] or None
    read_only_raw = str(b.get("readOnly", {}).get("value", "")).lower()
    return MountDefinition(
        id=mount_id,
        name=b["name"]["value"],
        path=b["path"]["value"],
        strategy=b["strategy"]["value"],
        group_by_property=b.get("groupByProp", {}).get("value"),
        date_property=b.get("dateProp", {}).get("value"),
        sparql_scope=b.get("scope", {}).get("value", "all"),
        scope_query=b.get("scopeQuery", {}).get("value"),
        type_filter=type_filter,
        filename_template=b.get("filenameTemplate", {}).get("value"),
        path_template=b.get("pathTemplate", {}).get("value"),
        read_only=(read_only_raw == "true"),
        created_by=b["createdBy"]["value"],
        visibility=b["visibility"]["value"],
        created_at=b.get("createdAt", {}).get("value", ""),
    )


async def _resolve_mount_entries_async(
    mount: MountDefinition,
    client: TriplestoreClient,
) -> list[tuple[str, dict[str, str]]]:
    """Resolve all virtual ``(zip_path, obj_info)`` entries for *mount*."""
    resolved_query_text: str | None = None
    if mount.scope_query:
        safe_scope = safe_iri(mount.scope_query)
        q_res = await client.query(
            f"SELECT ?text FROM <{QUERIES_GRAPH}> WHERE {{ {safe_scope} <{PRED_QUERY_TEXT}> ?text }}"
        )
        qb = q_res.get("results", {}).get("bindings", [])
        if qb:
            resolved_query_text = str(qb[0]["text"]["value"])

    scope_filter = build_scope_filter(mount, resolved_query_text=resolved_query_text)

    if mount.is_template:
        tree = await load_template_tree_async(mount, client, scope_filter)
        return [
            ("/".join(rel_parts), obj_info)
            for rel_parts, obj_info in sorted(tree.file_by_relpath.items())
        ]

    if mount.is_chain:
        chain = mount.strategy_chain
        return await _collect_strategy_entries_async(
            client,
            mount,
            chain[0],
            scope_filter,
            [],
            chain=chain,
            chain_depth=0,
        )

    return await _collect_strategy_entries_async(
        client,
        mount,
        mount.strategy,
        scope_filter,
        [],
    )


# ── Public Export Orchestrators ──────────────────────────────────────


async def export_vault_zip(
    client: TriplestoreClient,
    *,
    strategy: str = "by-type",
    include_attachments: bool = False,
    group_by_property: str | None = None,
    date_property: str | None = None,
    path_template: str | None = None,
) -> tuple[bytes, str]:
    """Export the full knowledge graph as a Markdown+frontmatter ``.zip`` archive."""
    clean_strategy = (strategy or "by-type").strip()
    if clean_strategy not in VALID_VAULT_EXPORT_STRATEGIES:
        raise HTTPException(
            400,
            f"Invalid export strategy '{strategy}'. Must be one of: "
            + ", ".join(sorted(VALID_VAULT_EXPORT_STRATEGIES)),
        )

    if group_by_property:
        try:
            safe_iri(group_by_property)
        except ValueError as exc:
            raise HTTPException(400, f"Invalid group_by_property IRI: {exc}") from exc

    if date_property:
        try:
            safe_iri(date_property)
        except ValueError as exc:
            raise HTTPException(400, f"Invalid date_property IRI: {exc}") from exc

    if clean_strategy == "by-model":
        entries = await _collect_by_model_entries_async(client)
    elif clean_strategy == "template":
        if not path_template:
            raise HTTPException(400, "template export strategy requires path_template.")
        try:
            normalized_tpl = validate_path_template(path_template)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        temp_mount = MountDefinition(
            id="vault-export",
            name="Vault Export",
            path="vault-export",
            strategy="template",
            path_template=normalized_tpl,
            date_property=date_property or _DEFAULT_DATE_PROPERTY,
            group_by_property=group_by_property,
        )
        entries = await _resolve_mount_entries_async(temp_mount, client)
    else:
        if clean_strategy == "by-property" and not group_by_property:
            raise HTTPException(400, "by-property export strategy requires group_by_property.")
        temp_mount = MountDefinition(
            id="vault-export",
            name="Vault Export",
            path="vault-export",
            strategy=clean_strategy,
            group_by_property=group_by_property or (_DEFAULT_TAG_PROPERTY if clean_strategy == "by-tag" else None),
            date_property=date_property or (_DEFAULT_DATE_PROPERTY if clean_strategy == "by-date" else None),
        )
        entries = await _collect_strategy_entries_async(
            client, temp_mount, clean_strategy, "", []
        )

    rendered = await render_objects_markdown_batch([obj for _, obj in entries], client)
    attachments = collect_attachments() if include_attachments else []
    zip_bytes = build_zip_archive(entries, rendered, attachments=attachments)
    filename = sanitize_download_filename(f"sempkm-vault-{clean_strategy}", "sempkm-vault.zip")
    return zip_bytes, filename


async def export_mount_zip(
    mount_id: str,
    user: User,
    client: TriplestoreClient,
    *,
    include_attachments: bool = False,
) -> tuple[bytes, str]:
    """Export a saved custom mount (or ``model:<model_id>`` mount) as a ``.zip``."""
    if mount_id.startswith("model:"):
        model_id = mount_id[len("model:") :]
        if not model_id or not _SAFE_MOUNT_ID_RE.match(model_id):
            raise HTTPException(400, f"Invalid model mount ID '{mount_id}'.")
        entries = await _collect_by_model_entries_async(client, only_model_id=model_id)
        rendered = await render_objects_markdown_batch([obj for _, obj in entries], client)
        attachments = collect_attachments() if include_attachments else []
        zip_bytes = build_zip_archive(entries, rendered, attachments=attachments)
        filename = sanitize_download_filename(f"sempkm-{model_id}", "sempkm-model.zip")
        return zip_bytes, filename

    mount = await _get_mount_by_id_for_export(mount_id, client)
    if mount is None:
        raise HTTPException(404, f"Mount '{mount_id}' not found.")

    user_iri = f"urn:sempkm:user:{user.id}"
    if mount.visibility != "shared" and mount.created_by != user_iri:
        raise HTTPException(403, "Access denied to personal mount.")

    entries = await _resolve_mount_entries_async(mount, client)
    rendered = await render_objects_markdown_batch([obj for _, obj in entries], client)
    attachments = collect_attachments() if include_attachments else []
    zip_bytes = build_zip_archive(entries, rendered, attachments=attachments)
    filename = sanitize_download_filename(mount.path or mount.name, "sempkm-mount.zip")
    return zip_bytes, filename
