"""VFS file-browser router.

Serves the VFS file-browser page and API endpoints for the tree and
file content.  Uses the async TriplestoreClient (not the sync WebDAV one)
so everything runs on the main event loop.

Endpoints:
  GET /browser/vfs           -> full page (or htmx content block)
  GET /api/vfs/tree          -> JSON tree [{model, types: [{type, files: [...]}]}]
  GET /api/vfs/file          -> JSON {content, path} for a single .md file
  PUT /api/vfs/file          -> save file content back via event store
"""

import hashlib
import logging
import re
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

import frontmatter

from app.auth.dependencies import get_current_user, require_role, scope_required
from app.auth.models import User
from app.dependencies import get_event_store, get_triplestore_client
from app.events.store import EventStore
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient
from app.rdf.namespaces import CURRENT_GRAPH
from app.vfs.cache import clear_mount_cache

logger = logging.getLogger(__name__)

router = APIRouter(tags=["vfs-browser"])

# ── helpers ──────────────────────────────────────────────────────────

_PREDICATE_LABELS: dict[str, str] = {
    "http://purl.org/dc/terms/title": "title",
    "http://www.w3.org/2000/01/rdf-schema#label": "rdfs_label",
    "http://www.w3.org/2004/02/skos/core#prefLabel": "pref_label",
    "http://xmlns.com/foaf/0.1/name": "name",
    "http://purl.org/dc/terms/description": "description",
    "https://schema.org/description": "schema_description",
    "http://purl.org/dc/terms/created": "created",
    "http://purl.org/dc/terms/modified": "modified",
    "https://schema.org/jobTitle": "job_title",
    "https://schema.org/worksFor": "works_for",
    "http://xmlns.com/foaf/0.1/mbox": "email",
}

_SKIP_PREDICATES = {
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
}


def _slugify(text: str) -> str:
    slug = text.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug)
    slug = slug.strip("-")
    return slug or "untitled"


# ── page route ───────────────────────────────────────────────────────

@router.get("/browser/vfs")
async def vfs_page(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render the VFS file-browser page."""
    templates = request.app.state.templates
    context = {
        "request": request,
        "user": user,
        "active_page": "vfs",
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/vfs_browser.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "browser/vfs_browser.html", context)


# ── tree API ─────────────────────────────────────────────────────────

@router.get("/api/vfs/tree")
async def vfs_tree(
    request: Request,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Return the full VFS tree as JSON.

    Structure: [{id, label, children: [{id, label, children: [{id, label, path}]}]}]
    """
    # 1. Get models
    models_result = await client.query("""
        SELECT DISTINCT ?modelId FROM <urn:sempkm:models>
        WHERE {
          ?model a <urn:sempkm:MentalModel> ;
                 <urn:sempkm:modelId> ?modelId .
        }
    """)
    models = [b["modelId"]["value"] for b in models_result["results"]["bindings"]]

    tree = []
    for model_id in sorted(models):
        # 2. Get types for this model
        types_result = await client.query(f"""
            PREFIX sh: <http://www.w3.org/ns/shacl#>
            SELECT DISTINCT ?typeLabel ?class
            FROM <urn:sempkm:model:{model_id}:shapes>
            WHERE {{
              ?shape sh:targetClass ?class .
              BIND(REPLACE(STR(?class), ".*[/:#]", "") AS ?typeLabel)
            }}
        """)
        type_entries = []
        for tb in types_result["results"]["bindings"]:
            type_label = tb["typeLabel"]["value"]
            type_iri = tb["class"]["value"]

            # 3. Get objects for this type
            objs_result = await client.query(f"""
                PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
                PREFIX dcterms: <http://purl.org/dc/terms/>
                PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
                PREFIX foaf: <http://xmlns.com/foaf/0.1/>
                SELECT ?iri ?label FROM <{CURRENT_GRAPH}>
                WHERE {{
                  ?iri a <{type_iri}> .
                  OPTIONAL {{ ?iri dcterms:title ?t }}
                  OPTIONAL {{ ?iri rdfs:label ?r }}
                  OPTIONAL {{ ?iri skos:prefLabel ?s }}
                  OPTIONAL {{ ?iri foaf:name ?f }}
                  BIND(COALESCE(?t, ?r, ?s, ?f, REPLACE(STR(?iri), ".*[/:#]", "")) AS ?label)
                }}
                ORDER BY ?label
            """)

            # Build file list with slugified names
            entries = []
            slug_counts: dict[str, int] = {}
            for ob in objs_result["results"]["bindings"]:
                iri = ob["iri"]["value"]
                label = ob["label"]["value"]
                slug = _slugify(label)
                slug_counts[slug] = slug_counts.get(slug, 0) + 1
                entries.append({"iri": iri, "label": label, "slug": slug})

            files = []
            for entry in entries:
                slug = entry["slug"]
                if slug_counts[slug] > 1:
                    iri_hash = hashlib.sha256(entry["iri"].encode()).hexdigest()[:6]
                    filename = f"{slug}--{iri_hash}.md"
                else:
                    filename = f"{slug}.md"
                files.append({
                    "id": f"{model_id}/{type_label}/{filename}",
                    "label": entry["label"],
                    "filename": filename,
                    "iri": entry["iri"],
                })

            type_entries.append({
                "id": f"{model_id}/{type_label}",
                "label": type_label,
                "children": files,
            })

        type_entries.sort(key=lambda t: t["label"])
        tree.append({
            "id": model_id,
            "label": model_id,
            "children": type_entries,
        })

    return JSONResponse(tree)


# ── file content API ─────────────────────────────────────────────────

@router.get("/api/vfs/file")
async def vfs_file_content(
    request: Request,
    path: str = Query(..., description="VFS path like model-id/TypeLabel/slug.md"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Return rendered file content (markdown+frontmatter) as JSON."""
    from app.vfs.template_strategy import validate_request_path_segments

    parts = [p for p in path.strip("/").split("/") if p]
    if not validate_request_path_segments(parts):
        raise HTTPException(400, "Invalid path")
    if len(parts) != 3 or not parts[2].endswith(".md"):
        raise HTTPException(400, "Invalid path — expected model/type/file.md")

    model_id, type_label, filename = parts

    # Resolve type IRI
    type_result = await client.query(f"""
        PREFIX sh: <http://www.w3.org/ns/shacl#>
        SELECT ?class FROM <urn:sempkm:model:{model_id}:shapes>
        WHERE {{
          ?shape sh:targetClass ?class .
          FILTER(REPLACE(STR(?class), ".*[/:#]", "") = "{type_label}")
        }}
        LIMIT 1
    """)
    type_bindings = type_result["results"]["bindings"]
    if not type_bindings:
        raise HTTPException(404, f"Type {type_label} not found in model {model_id}")
    type_iri = type_bindings[0]["class"]["value"]

    # Get objects for type, build file map to resolve filename -> IRI
    objs_result = await client.query(f"""
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX dcterms: <http://purl.org/dc/terms/>
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
        PREFIX foaf: <http://xmlns.com/foaf/0.1/>
        SELECT ?iri ?label FROM <{CURRENT_GRAPH}>
        WHERE {{
          ?iri a <{type_iri}> .
          OPTIONAL {{ ?iri dcterms:title ?t }}
          OPTIONAL {{ ?iri rdfs:label ?r }}
          OPTIONAL {{ ?iri skos:prefLabel ?s }}
          OPTIONAL {{ ?iri foaf:name ?f }}
          BIND(COALESCE(?t, ?r, ?s, ?f, REPLACE(STR(?iri), ".*[/:#]", "")) AS ?label)
        }}
        ORDER BY ?label
    """)

    entries = []
    slug_counts: dict[str, int] = {}
    for ob in objs_result["results"]["bindings"]:
        iri = ob["iri"]["value"]
        label = ob["label"]["value"]
        slug = _slugify(label)
        slug_counts[slug] = slug_counts.get(slug, 0) + 1
        entries.append({"iri": iri, "label": label, "slug": slug})

    object_iri = None
    object_label = None
    for entry in entries:
        slug = entry["slug"]
        if slug_counts[slug] > 1:
            iri_hash = hashlib.sha256(entry["iri"].encode()).hexdigest()[:6]
            fn = f"{slug}--{iri_hash}.md"
        else:
            fn = f"{slug}.md"
        if fn == filename:
            object_iri = entry["iri"]
            object_label = entry["label"]
            break

    if object_iri is None:
        raise HTTPException(404, f"File {filename} not found")

    # Fetch all properties
    props_result = await client.query(f"""
        SELECT ?predicate ?object FROM <{CURRENT_GRAPH}>
        WHERE {{ <{object_iri}> ?predicate ?object . }}
    """)

    fm: dict = {
        "type_iri": type_iri,
        "object_iri": object_iri,
        "label": object_label,
    }
    body_text = ""

    for b in props_result["results"]["bindings"]:
        pred = b["predicate"]["value"]
        obj_val = b["object"]["value"]
        if pred in _SKIP_PREDICATES:
            continue
        pred_local = pred.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
        if pred_local == "body":
            body_text = obj_val
            continue
        if pred in _PREDICATE_LABELS:
            fm[_PREDICATE_LABELS[pred]] = obj_val

    post = frontmatter.Post(content=body_text, **fm)
    content = frontmatter.dumps(post)

    return JSONResponse({
        "content": content,
        "path": path,
        "iri": object_iri,
        "label": object_label,
    })


# ── file save API ────────────────────────────────────────────────────

@router.put("/api/vfs/file")
async def vfs_file_save(
    request: Request,
    path: str = Query(..., description="VFS path like model-id/TypeLabel/slug.md"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
):
    """Save file content back. Strips frontmatter and commits body.set."""
    from app.vfs.template_strategy import validate_request_path_segments

    if user.role not in ("owner", "member"):
        raise HTTPException(403, f"Write access denied for role '{user.role}'")

    parts = [p for p in path.strip("/").split("/") if p]
    if not validate_request_path_segments(parts):
        raise HTTPException(400, "Invalid path")
    if len(parts) != 3 or not parts[2].endswith(".md"):
        raise HTTPException(400, "Invalid path")

    body_json = await request.json()
    raw_content = body_json.get("content", "")

    # Parse frontmatter to extract just the body
    try:
        post = frontmatter.loads(raw_content)
        body = post.content
        object_iri = post.metadata.get("object_iri")
    except Exception:
        body = raw_content
        object_iri = None

    if not object_iri:
        raise HTTPException(400, "Missing object_iri in frontmatter")

    user_iri = f"urn:sempkm:user:{user.id}" if user else None
    user_role = user.role

    from app.vfs.write import _commit_body_set
    await _commit_body_set(
        object_iri=object_iri,
        body=body,
        event_store=event_store,
        user_iri_str=user_iri,
        user_role=user_role,
    )

    return JSONResponse({"ok": True, "iri": object_iri})


# ── vault ZIP export API ─────────────────────────────────────────────

@router.get("/api/vfs/export")
async def vfs_export_vault(
    strategy: str = Query("by-type", description="Export strategy: by-type, by-model, flat, by-date, by-tag, by-property, template"),
    include_attachments: bool = Query(False, description="Include stored attachments/PDFs under attachments/"),
    group_by_property: str | None = Query(None, description="Grouping property IRI for by-tag or by-property"),
    date_property: str | None = Query(None, description="Date property IRI for by-date"),
    path_template: str | None = Query(None, description="Path template when strategy=template"),
    user: User = Depends(scope_required("sparql:read")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Export the full knowledge graph as a Markdown + YAML frontmatter ZIP archive."""
    from app.vfs.export import export_vault_zip

    zip_bytes, filename = await export_vault_zip(
        client,
        strategy=strategy,
        include_attachments=include_attachments,
        group_by_property=group_by_property,
        date_property=date_property,
        path_template=path_template,
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# ── VFS Inspector & Mount Config Live Preview ────────────────────────


async def _build_inspector_payload(
    object_iri: str,
    user: User,
    client: TriplestoreClient,
) -> dict:
    """Gather object types, properties, blob info, backlinks, and VFS paths across all mounts."""
    from app.vfs.blobs import (
        BPKM_BLOB_REF,
        BPKM_FILE,
        DCTERMS_FORMAT,
        NFO_FILE_NAME,
        NFO_FILE_SIZE,
        NFO_HAS_HASH,
    )
    from app.vfs.mount_collections import _compute_appears_at_from_data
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
        SUBTREES_JSON,
        TYPE_FILTER,
        VISIBILITY,
        WRITE_THROUGH,
        MountDefinition,
        parse_subtrees_json,
    )
    from app.vfs.wikilink_sync import BPKM_UNRESOLVED_REF, DCTERMS_REFERENCES

    safe_obj = safe_iri(object_iri)
    res = await client.query(
        f"""
        SELECT ?p ?o FROM <{CURRENT_GRAPH}>
        WHERE {{ {safe_obj} ?p ?o . }}
        """
    )
    bindings = res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []

    types: list[str] = []
    obj_preds: dict[str, list[str]] = {}
    for b in bindings:
        p = b.get("p", {}).get("value", "")
        o = b.get("o", {}).get("value", "")
        if not p or not o:
            continue
        if p == "http://www.w3.org/1999/02/22-rdf-syntax-ns#type":
            if o not in types:
                types.append(o)
        else:
            obj_preds.setdefault(p, []).append(o)

    label = (
        (obj_preds.get("http://purl.org/dc/terms/title") or [None])[0]
        or (obj_preds.get("http://www.w3.org/2000/01/rdf-schema#label") or [None])[0]
        or (obj_preds.get(NFO_FILE_NAME) or [None])[0]
        or object_iri.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    )
    created = (obj_preds.get("http://purl.org/dc/terms/created") or [""])[0]

    blob_ref = (obj_preds.get(BPKM_BLOB_REF) or [None])[0] or (obj_preds.get(NFO_HAS_HASH) or [None])[0]
    file_name = (obj_preds.get(NFO_FILE_NAME) or [""])[0]
    mime_type = (obj_preds.get(DCTERMS_FORMAT) or [""])[0]
    file_size_raw = (obj_preds.get(NFO_FILE_SIZE) or ["0"])[0]
    try:
        file_size = int(file_size_raw)
    except (ValueError, TypeError):
        file_size = 0

    is_blob = (BPKM_FILE in types) or bool(blob_ref)
    promoted_types = [t for t in types if t != BPKM_FILE] if is_blob else []

    bl_res = await client.query(
        f"""
        SELECT (COUNT(DISTINCT ?s) AS ?cnt) FROM <{CURRENT_GRAPH}>
        WHERE {{ ?s <{DCTERMS_REFERENCES}> {safe_obj} . }}
        """
    )
    bl_bindings = bl_res.get("results", {}).get("bindings", []) if isinstance(bl_res, dict) else []
    backlink_count = int(bl_bindings[0]["cnt"]["value"]) if bl_bindings else 0

    # Installed models + their target classes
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
    models_list: list[tuple[str, list[str]]] = []
    available_types: list[str] = []
    for mb in (models_res.get("results", {}).get("bindings", []) if isinstance(models_res, dict) else []):
        mid = mb["modelId"]["value"]
        tr = await client.query(
            f"""
            PREFIX sh: <http://www.w3.org/ns/shacl#>
            SELECT DISTINCT ?cls FROM <urn:sempkm:model:{mid}:shapes>
            WHERE {{ ?shape sh:targetClass ?cls . }}
            """
        )
        m_types = [
            tb["cls"]["value"]
            for tb in (tr.get("results", {}).get("bindings", []) if isinstance(tr, dict) else [])
            if tb.get("cls", {}).get("value")
        ]
        models_list.append((mid, m_types))
        for t in m_types:
            if t not in available_types:
                available_types.append(t)

    # Custom mounts visible to user
    user_iri = f"urn:sempkm:user:{user.id}"
    mounts_res = await client.query(
        f"""
        SELECT DISTINCT ?mount ?name ?path ?strategy ?groupByProp ?dateProp
               ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
               ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
        FROM <{GRAPH_MOUNTS}>
        WHERE {{
          ?mount a <{NS_SEMPKM}MountSpec> ;
                 <{MOUNT_NAME}> ?name ;
                 <{MOUNT_PATH}> ?path ;
                 <{DIRECTORY_STRATEGY}> ?strategy ;
                 <{CREATED_BY}> ?createdBy ;
                 <{VISIBILITY}> ?visibility .
          OPTIONAL {{ ?mount <{GROUP_BY_PROPERTY}> ?groupByProp }}
          OPTIONAL {{ ?mount <{DATE_PROPERTY}> ?dateProp }}
          OPTIONAL {{ ?mount <{SPARQL_SCOPE}> ?scope }}
          OPTIONAL {{ ?mount <{SCOPE_QUERY}> ?scopeQuery }}
          OPTIONAL {{ ?mount <{CREATED_AT}> ?createdAt }}
          OPTIONAL {{ ?mount <{FILENAME_TEMPLATE}> ?filenameTemplate }}
          OPTIONAL {{ ?mount <{PATH_TEMPLATE}> ?pathTemplate }}
          OPTIONAL {{ ?mount <{READ_ONLY}> ?readOnly }}
          OPTIONAL {{ ?mount <{SUBTREES_JSON}> ?subtreesJson }}
          OPTIONAL {{ ?mount <{WRITE_THROUGH}> ?writeThrough }}
          FILTER(?visibility = "shared" || ?createdBy = <{user_iri}>)
        }}
        ORDER BY ?name
        """
    )
    tf_res = await client.query(
        f"SELECT ?mount ?tf FROM <{GRAPH_MOUNTS}> WHERE {{ ?mount <{TYPE_FILTER}> ?tf }}"
    )
    tf_map: dict[str, list[str]] = {}
    for tb in (tf_res.get("results", {}).get("bindings", []) if isinstance(tf_res, dict) else []):
        tf_map.setdefault(tb["mount"]["value"], []).append(tb["tf"]["value"])

    custom_mounts: list[MountDefinition] = []
    for b in (mounts_res.get("results", {}).get("bindings", []) if isinstance(mounts_res, dict) else []):
        m_iri = b["mount"]["value"]
        mid = m_iri.replace(NS_MOUNT, "") if m_iri.startswith(NS_MOUNT) else m_iri
        subtrees = parse_subtrees_json(b.get("subtreesJson", {}).get("value"))
        custom_mounts.append(
            MountDefinition(
                id=mid,
                name=b["name"]["value"],
                path=b["path"]["value"],
                strategy=b["strategy"]["value"],
                group_by_property=b.get("groupByProp", {}).get("value"),
                date_property=b.get("dateProp", {}).get("value"),
                sparql_scope=b.get("scope", {}).get("value", "all"),
                scope_query=b.get("scopeQuery", {}).get("value"),
                type_filter=tf_map.get(m_iri) or None,
                filename_template=b.get("filenameTemplate", {}).get("value"),
                path_template=b.get("pathTemplate", {}).get("value"),
                read_only=(str(b.get("readOnly", {}).get("value", "")).lower() == "true"),
                created_by=b["createdBy"]["value"],
                visibility=b["visibility"]["value"],
                created_at=b.get("createdAt", {}).get("value", ""),
                subtrees=subtrees,
                write_through=(str(b.get("writeThrough", {}).get("value", "")).lower() == "true" or bool(subtrees)),
            )
        )

    appears_at = _compute_appears_at_from_data(
        object_iri=object_iri,
        label=label,
        types=types,
        created=created,
        obj_preds=obj_preds,
        mounts=custom_mounts,
        models=models_list,
        blobs_info={"blob_ref": blob_ref or "", "file_name": file_name},
    )

    return {
        "iri": object_iri,
        "exists": bool(bindings),
        "label": label,
        "types": types,
        "is_blob": is_blob,
        "blob_ref": blob_ref,
        "file_name": file_name,
        "mime_type": mime_type,
        "file_size": file_size,
        "download_url": f"/api/vfs/blobs/{quote(object_iri, safe='')}/download" if is_blob else None,
        "promoted_types": promoted_types,
        "backlink_count": backlink_count,
        "unresolved_refs": obj_preds.get(BPKM_UNRESOLVED_REF, []),
        "appears_at": appears_at,
        "available_types": available_types,
    }


@router.get("/api/vfs/inspector")
async def vfs_inspector_api(
    iri: str = Query(..., min_length=1, description="Object IRI to inspect across VFS mounts"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Return where an object appears across all VFS mounts and its blob/type metadata."""
    decoded = unquote(iri).strip()
    try:
        safe_iri(decoded)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid IRI: {exc}") from exc

    payload = await _build_inspector_payload(decoded, user, client)
    return JSONResponse(payload)


@router.get("/browser/vfs/inspector")
async def vfs_inspector_page(
    request: Request,
    iri: str = Query("", description="Object IRI to inspect"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Strict-CSP htmx view for the 'Where does this appear?' VFS Inspector."""
    templates = request.app.state.templates
    decoded = unquote(iri).strip() if iri else ""
    inspector = None
    error_msg = None
    if decoded:
        try:
            safe_iri(decoded)
            inspector = await _build_inspector_payload(decoded, user, client)
        except ValueError as exc:
            error_msg = str(exc)

    context = {
        "request": request,
        "user": user,
        "iri": decoded,
        "inspector": inspector,
        "error_msg": error_msg,
        "active_page": "vfs",
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/vfs_inspector.html", context, block_name="inspector_panel"
        )
    return templates.TemplateResponse(request, "browser/vfs_inspector.html", context)


@router.post("/browser/vfs/inspector/promote")
async def vfs_inspector_promote(
    request: Request,
    iri: str = Form(...),
    type_iri: str = Form(...),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
):
    """Strict-CSP htmx action to promote a blob object to an additional rdf:type."""
    from app.vfs.blobs import promote_blob_type_async

    if user.role not in ("owner", "member"):
        raise HTTPException(403, f"Role '{user.role}' cannot promote types.")

    templates = request.app.state.templates
    error_msg = None
    try:
        safe_iri(iri)
        await promote_blob_type_async(
            object_iri=iri,
            target_type=type_iri,
            client=client,
            event_store=event_store,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
        )
        clear_mount_cache()
    except Exception as exc:
        error_msg = str(exc)

    inspector = await _build_inspector_payload(iri, user, client)
    context = {
        "request": request,
        "user": user,
        "iri": iri,
        "inspector": inspector,
        "error_msg": error_msg,
        "active_page": "vfs",
    }
    return templates.TemplateResponse(
        request, "browser/vfs_inspector.html", context, block_name="inspector_panel"
    )


@router.post("/browser/vfs/inspector/demote")
async def vfs_inspector_demote(
    request: Request,
    iri: str = Form(...),
    type_iri: str = Form(...),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
):
    """Strict-CSP htmx action to demote a promoted blob type while keeping bpkm:File."""
    from app.vfs.blobs import demote_blob_type_async

    if user.role not in ("owner", "member"):
        raise HTTPException(403, f"Role '{user.role}' cannot demote types.")

    templates = request.app.state.templates
    error_msg = None
    try:
        safe_iri(iri)
        await demote_blob_type_async(
            object_iri=iri,
            target_type=type_iri,
            client=client,
            event_store=event_store,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
        )
        clear_mount_cache()
    except Exception as exc:
        error_msg = str(exc)

    inspector = await _build_inspector_payload(iri, user, client)
    context = {
        "request": request,
        "user": user,
        "iri": iri,
        "inspector": inspector,
        "error_msg": error_msg,
        "active_page": "vfs",
    }
    return templates.TemplateResponse(
        request, "browser/vfs_inspector.html", context, block_name="inspector_panel"
    )


@router.get("/browser/vfs/settings")
async def vfs_settings_page(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render standalone VFS settings page."""
    templates = request.app.state.templates
    auth_service = request.app.state.auth_service
    api_tokens = await auth_service.list_api_tokens(user.id)
    webdav_endpoint = str(request.base_url).rstrip("/") + "/dav/"
    context = {
        "request": request,
        "user": user,
        "api_tokens": api_tokens,
        "webdav_endpoint": webdav_endpoint,
        "active_page": "vfs",
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/vfs_settings.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "browser/vfs_settings.html", context)


@router.get("/browser/vfs/mount-config")
async def vfs_mount_config_page(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render strict-CSP multi-subtree Mount Config live preview builder."""
    templates = request.app.state.templates
    context = {
        "request": request,
        "user": user,
        "preview": None,
        "error_msg": None,
        "active_page": "vfs",
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/vfs_mount_config.html", context, block_name="mount_config_panel"
        )
    return templates.TemplateResponse(request, "browser/vfs_mount_config.html", context)


@router.post("/browser/vfs/mount-config/preview-subtree")
async def vfs_mount_config_preview_subtree(
    request: Request,
    name: str = Form("Subtree"),
    path_pattern: str = Form("/Tasks/"),
    filter_expr: str = Form("*"),
    default_type: str = Form(""),
    accepts: list[str] = Form(default=["markdown"]),
    frontmatter_mode: str = Form("passthrough"),
    allow_arbitrary_typing: str = Form(""),
    read_only: str = Form(""),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Strict-CSP htmx endpoint returning live subtree preview HTML fragment."""
    from app.vfs.mount_router import compute_subtree_preview
    from app.vfs.mount_service import SubtreeSpec

    templates = request.app.state.templates
    preview = None
    error_msg = None
    try:
        spec = SubtreeSpec(
            name=name or "Subtree",
            path_pattern=path_pattern or "/",
            filter=filter_expr or "*",
            default_type=default_type.strip() or None,
            accepts=accepts or ["markdown"],
            frontmatter_mode=frontmatter_mode or "passthrough",
            allow_arbitrary_typing=bool(allow_arbitrary_typing),
            read_only=bool(read_only),
        )
        preview = await compute_subtree_preview(spec, client)
    except ValueError as exc:
        error_msg = str(exc)

    context = {
        "request": request,
        "user": user,
        "preview": preview,
        "error_msg": error_msg,
    }
    return templates.TemplateResponse(
        request, "browser/vfs_mount_config.html", context, block_name="subtree_preview_result"
    )
