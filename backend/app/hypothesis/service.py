"""Hypothes.is config persistence, W3C OA RDF sync, auto-linking, and promotion service."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from rdflib import URIRef
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.auth.models import UserSetting
from app.auth.tokens import _get_secret_key
from app.browser.research import (
    ALLOWED_CONFIDENCE_LEVELS,
    ALLOWED_EVIDENCE_TYPES,
    ALLOWED_STRENGTH_LEVELS,
    DCTERMS_CREATED,
    RES_CLAIM,
    RES_CONFIDENCE,
    RES_DESCRIPTION,
    RES_DOI,
    RES_EVIDENCE,
    RES_EVIDENCE_TYPE,
    RES_EXTRACTED_FROM,
    RES_FROM_PAPER,
    RES_PAPER,
    RES_RATIONALE,
    RES_REFUTES,
    RES_SOURCE,
    RES_STATEMENT,
    RES_STRENGTH,
    RES_SUPPORTS,
    normalize_arxiv_id,
    normalize_doi,
)
from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    ObjectCreateCommand,
    ObjectCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
    ObjectUpsertCommand,
    ObjectUpsertParams,
)
from app.config import settings
from app.events.store import EventStore, Operation
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.builder import safe_iri, sparql_escape_string
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

from .client import (
    HypothesisClient,
    parse_hypothesis_search_response,
    validate_hypothesis_base_url,
)
from .doc_feedback import (
    SEMPKM_DOC_SLUG,
    SEMPKM_DOC_URI,
    SEMPKM_DOCS_COMMIT,
    get_docs_commit_sha,
    load_legacy_chapter_map,
    normalize_doc_uri,
)
from .schemas import (
    DEFAULT_HYPOTHESIS_API_BASE,
    HypothesisAnnotationItem,
    HypothesisConfigResponse,
    HypothesisConfigUpdate,
    HypothesisSyncRequest,
    HypothesisSyncResponse,
    PromoteAnnotationRequest,
    PromoteAnnotationResponse,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# RDF Vocabulary Constants (W3C Web Annotation + Research + SemPKM)
# ---------------------------------------------------------------------------

OA_NS = "http://www.w3.org/ns/oa#"
OA_ANNOTATION = f"{OA_NS}Annotation"
OA_SPECIFIC_RESOURCE = f"{OA_NS}SpecificResource"
OA_TEXT_QUOTE_SELECTOR = f"{OA_NS}TextQuoteSelector"
OA_TEXT_POSITION_SELECTOR = f"{OA_NS}TextPositionSelector"
OA_HAS_TARGET = f"{OA_NS}hasTarget"
OA_HAS_SOURCE = f"{OA_NS}hasSource"
OA_HAS_SELECTOR = f"{OA_NS}hasSelector"
OA_EXACT = f"{OA_NS}exact"
OA_PREFIX = f"{OA_NS}prefix"
OA_SUFFIX = f"{OA_NS}suffix"
OA_START = f"{OA_NS}start"
OA_END = f"{OA_NS}end"
OA_BODY_VALUE = f"{OA_NS}bodyValue"
OA_MOTIVATED_BY = f"{OA_NS}motivatedBy"
OA_HIGHLIGHTING = f"{OA_NS}highlighting"
OA_COMMENTING = f"{OA_NS}commenting"

DCTERMS_TITLE = "http://purl.org/dc/terms/title"
DCTERMS_CREATOR = "http://purl.org/dc/terms/creator"
DCTERMS_MODIFIED = "http://purl.org/dc/terms/modified"
DCTERMS_IDENTIFIER = "http://purl.org/dc/terms/identifier"

SEMPKM_HYPOTHESIS_ID = "urn:sempkm:hypothesisId"
SEMPKM_HYPOTHESIS_UPDATED = "urn:sempkm:hypothesisUpdated"

RES_NS = "urn:sempkm:model:research:"
RES_TARGET_URI = f"{RES_NS}targetUri"
RES_HYPOTHESIS_GROUP = f"{RES_NS}hypothesisGroup"
RES_ANNOTATED_RESOURCE = f"{RES_NS}annotatedResource"
RES_PROMOTED_CLAIM = f"{RES_NS}promotedClaim"
RES_PROMOTED_EVIDENCE = f"{RES_NS}promotedEvidence"

BPKM_TAGS = "urn:sempkm:model:basic-pkm:tags"
ZK_SOURCE = "urn:sempkm:model:zettelkasten:Source"
SCHEMA_ARTICLE = "https://schema.org/Article"
RSS_ARTICLE = "urn:sempkm:model:rss-feeds:Article"
SCHEMA_URL = "https://schema.org/url"
RSS_LINK = "urn:sempkm:model:rss-feeds:link"

# UserSetting keys
_KEY_TOKEN = "hypothesis.api_token_enc"
_KEY_USERNAME = "hypothesis.username"
_KEY_GROUP = "hypothesis.group"
_KEY_BASE_URL = "hypothesis.api_base_url"
_KEY_LAST_SYNCED = "hypothesis.last_synced_at"
_KEY_LAST_COUNT = "hypothesis.last_sync_count"

_HYP_KDF_SALT = b"sempkm-hypothesis-config-v1"
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


# ---------------------------------------------------------------------------
# Encryption & Per-User Config Persistence (UserSetting)
# ---------------------------------------------------------------------------


def _get_fernet() -> Fernet:
    secret_key = _get_secret_key()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HYP_KDF_SALT,
        iterations=100_000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(secret_key.encode("utf-8")))
    return Fernet(key)


def encrypt_hypothesis_token(token: str) -> str:
    """Encrypt a Hypothes.is API token at rest."""
    return _get_fernet().encrypt(token.encode("utf-8")).decode("utf-8")


def decrypt_hypothesis_token(ciphertext: str) -> str | None:
    """Decrypt a Hypothes.is API token; return None if invalid."""
    if not ciphertext:
        return None
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, Exception):
        return None


async def _upsert_user_setting(
    db: AsyncSession,
    user_id: uuid.UUID,
    key: str,
    value: str,
) -> None:
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "sqlite"
    insert_fn = pg_insert if dialect_name == "postgresql" else sqlite_insert
    stmt = (
        insert_fn(UserSetting)
        .values(id=uuid.uuid4(), user_id=user_id, key=key, value=value)
        .on_conflict_do_update(
            index_elements=["user_id", "key"],
            set_={"value": value, "updated_at": func.now()},
        )
    )
    await db.execute(stmt)


async def _delete_user_setting(
    db: AsyncSession,
    user_id: uuid.UUID,
    key: str,
) -> None:
    await db.execute(
        delete(UserSetting).where(
            UserSetting.user_id == user_id,
            UserSetting.key == key,
        )
    )


async def get_hypothesis_config(
    user_id: uuid.UUID,
    db: AsyncSession,
) -> HypothesisConfigResponse:
    """Load masked Hypothes.is configuration for ``user_id``."""
    keys = [_KEY_TOKEN, _KEY_USERNAME, _KEY_GROUP, _KEY_BASE_URL, _KEY_LAST_SYNCED, _KEY_LAST_COUNT]
    result = await db.execute(
        select(UserSetting).where(
            UserSetting.user_id == user_id,
            UserSetting.key.in_(keys),
        )
    )
    rows = {row.key: row.value for row in result.scalars()}
    try:
        last_count = int(rows.get(_KEY_LAST_COUNT) or 0)
    except ValueError:
        last_count = 0
    return HypothesisConfigResponse(
        username=rows.get(_KEY_USERNAME, ""),
        group=rows.get(_KEY_GROUP, ""),
        api_base_url=rows.get(_KEY_BASE_URL) or DEFAULT_HYPOTHESIS_API_BASE,
        token_set=bool(rows.get(_KEY_TOKEN)),
        last_synced_at=rows.get(_KEY_LAST_SYNCED) or None,
        last_sync_count=last_count,
    )


async def get_decrypted_hypothesis_token(
    user_id: uuid.UUID,
    db: AsyncSession,
) -> str | None:
    """Return decrypted Hypothes.is API token for ``user_id``, or None."""
    result = await db.execute(
        select(UserSetting).where(
            UserSetting.user_id == user_id,
            UserSetting.key == _KEY_TOKEN,
        )
    )
    row = result.scalar_one_or_none()
    if not row:
        return None
    return decrypt_hypothesis_token(row.value)


async def save_hypothesis_config(
    user_id: uuid.UUID,
    update: HypothesisConfigUpdate,
    db: AsyncSession,
) -> HypothesisConfigResponse:
    """Validate (including SSRF guard) and persist per-user Hypothes.is config."""
    validated_base = validate_hypothesis_base_url(update.api_base_url)

    await _upsert_user_setting(db, user_id, _KEY_USERNAME, update.username.strip())
    await _upsert_user_setting(db, user_id, _KEY_GROUP, update.group.strip())
    await _upsert_user_setting(db, user_id, _KEY_BASE_URL, validated_base)

    if update.clear_token:
        await _delete_user_setting(db, user_id, _KEY_TOKEN)
    elif update.api_token is not None and update.api_token.strip():
        enc = encrypt_hypothesis_token(update.api_token.strip())
        await _upsert_user_setting(db, user_id, _KEY_TOKEN, enc)

    await db.commit()
    return await get_hypothesis_config(user_id, db)


async def update_sync_metadata(
    user_id: uuid.UUID,
    last_synced_at: str,
    last_sync_count: int,
    db: AsyncSession,
) -> None:
    """Record last sync timestamp and item count for incremental sync."""
    await _upsert_user_setting(db, user_id, _KEY_LAST_SYNCED, last_synced_at)
    await _upsert_user_setting(db, user_id, _KEY_LAST_COUNT, str(last_sync_count))
    await db.commit()


# ---------------------------------------------------------------------------
# URL / DOI Normalization & Auto-Linking
# ---------------------------------------------------------------------------


def normalize_match_keys(raw: str | None) -> set[str]:
    """Compute canonical lookup keys for matching URLs, DOIs, arXiv IDs, and PDF URLs."""
    text = str(raw or "").strip()
    if not text:
        return set()

    keys: set[str] = set()
    parsed = urlparse(text)

    # Check SemPKM paper PDF viewer URLs: .../browser/research/paper/pdf?iri=...
    if parsed.query:
        qs = parse_qs(parsed.query)
        for iri_val in qs.get("iri", []):
            decoded = unquote(iri_val).strip()
            if decoded:
                keys.add(f"iri:{decoded}")

    if parsed.scheme in ("http", "https"):
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
        canonical_url = f"{parsed.scheme.lower()}://{netloc}{path}"
        if parsed.query and "iri=" not in parsed.query:
            canonical_url = f"{canonical_url}?{parsed.query}"
        keys.add(f"url:{canonical_url}")
        # Scheme-agnostic host+path key so http:// vs https:// still match
        keys.add(f"hp:{netloc}{path}")
    else:
        keys.add(f"raw:{text.lower()}")

    doi = normalize_doi(text)
    if doi:
        doi_low = doi.lower()
        keys.add(f"doi:{doi_low}")
        keys.add(f"url:https://doi.org/{doi_low}")
        keys.add(f"hp:doi.org/{doi_low}")

    arxiv_id = normalize_arxiv_id(text)
    if arxiv_id:
        aid_low = arxiv_id.lower()
        base_aid = re.sub(r"v\d+$", "", aid_low)
        keys.add(f"arxiv:{aid_low}")
        keys.add(f"arxiv:{base_aid}")
        keys.add(f"hp:arxiv.org/abs/{base_aid}")
        keys.add(f"hp:arxiv.org/pdf/{base_aid}.pdf")

    return keys


async def find_matching_resources_index(client: TriplestoreClient) -> dict[str, list[str]]:
    """Build an index mapping normalized URL/DOI keys -> matching SemPKM resource IRIs."""
    sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX schema: <https://schema.org/>

SELECT DISTINCT ?s ?val WHERE {{
  GRAPH ?g {{
    ?s a ?type .
    VALUES ?type {{
      <{RES_PAPER}>
      <{ZK_SOURCE}>
      <{SCHEMA_ARTICLE}>
      <{RSS_ARTICLE}>
    }}
    {{
      ?s <{RES_DOI}> ?val .
    }} UNION {{
      ?s <{SCHEMA_URL}> ?val .
    }} UNION {{
      ?s <{RSS_LINK}> ?val .
    }} UNION {{
      ?s <{DCTERMS_IDENTIFIER}> ?val .
    }}
  }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
}}"""

    index: dict[str, list[str]] = {}
    try:
        res = await client.query(sparql)
        bindings = res.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("Failed to query matching resources for Hypothesis auto-link", exc_info=True)
        return index

    for b in bindings:
        subj = b.get("s", {}).get("value", "")
        val = b.get("val", {}).get("value", "")
        if not subj:
            continue
        index.setdefault(f"iri:{subj}", [])
        if subj not in index[f"iri:{subj}"]:
            index[f"iri:{subj}"].append(subj)
        for key in normalize_match_keys(val):
            bucket = index.setdefault(key, [])
            if subj not in bucket:
                bucket.append(subj)
    return index


def match_annotation_to_resources(
    ann: HypothesisAnnotationItem,
    resource_index: dict[str, list[str]],
    *,
    explicit_paper_iri: str | None = None,
) -> list[str]:
    """Return sorted deduplicated IRIs of SemPKM objects matching ``ann``."""
    candidates = [ann.uri, ann.source_url, *ann.document_links]
    matched: list[str] = []
    for raw in candidates:
        for key in normalize_match_keys(raw):
            for iri in resource_index.get(key, []):
                if iri not in matched:
                    matched.append(iri)

    if explicit_paper_iri and not matched:
        # If explicitly synced from a paper whose URL/DOI wasn't indexed yet, still allow
        # explicit paper linking only when URLs match OR if the paper has no DOI/URL.
        pass
    return matched


# ---------------------------------------------------------------------------
# Helpers for Deterministic IRIs & RDF Mapping
# ---------------------------------------------------------------------------


def _safe_hypothesis_slug(hyp_id: str) -> str:
    cleaned = _SAFE_SLUG_RE.sub("_", str(hyp_id or "").strip()).strip("_")
    if cleaned and len(cleaned) <= 80:
        return cleaned
    digest = hashlib.sha256(str(hyp_id).encode("utf-8")).hexdigest()[:24]
    return f"id_{digest}"


def _to_iso_datetime(raw: str | None) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return None


def _build_annotation_title(ann: HypothesisAnnotationItem) -> str:
    if ann.text:
        snippet = re.sub(r"\s+", " ", ann.text).strip()
        return snippet[:77] + "..." if len(snippet) > 80 else snippet
    if ann.exact:
        snippet = re.sub(r"\s+", " ", ann.exact).strip()
        return f'"{snippet[:74]}..."' if len(snippet) > 77 else f'"{snippet}"'
    if ann.document_title:
        return ann.document_title[:80]
    return f"Annotation {ann.id}"


async def _fetch_existing_hypothesis_map(
    client: TriplestoreClient,
) -> dict[str, dict[str, Any]]:
    """Map ``hypothesisId -> {iri, updated, linked}`` from ``urn:sempkm:current``."""
    sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX oa: <{OA_NS}>
PREFIX res: <{RES_NS}>
PREFIX sempkm: <urn:sempkm:>

SELECT ?ann ?hid ?hypUpdated ?linked WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?ann a oa:Annotation ;
         sempkm:hypothesisId ?hid .
    OPTIONAL {{ ?ann <{SEMPKM_HYPOTHESIS_UPDATED}> ?hypUpdated . }}
    OPTIONAL {{ ?ann res:annotatedResource ?linked . }}
  }}
}}"""
    existing: dict[str, dict[str, Any]] = {}
    try:
        res = await client.query(sparql)
        bindings = res.get("results", {}).get("bindings", [])
    except Exception:
        logger.debug("Could not query existing Hypothesis annotations", exc_info=True)
        return existing

    for b in bindings:
        hid = b.get("hid", {}).get("value", "")
        ann_iri = b.get("ann", {}).get("value", "")
        if not hid or not ann_iri:
            continue
        entry = existing.setdefault(
            hid,
            {"iri": ann_iri, "updated": "", "linked": []},
        )
        upd = b.get("hypUpdated", {}).get("value", "")
        if upd and not entry["updated"]:
            entry["updated"] = upd
        lnk = b.get("linked", {}).get("value", "")
        if lnk and lnk not in entry["linked"]:
            entry["linked"].append(lnk)
    return existing


# ---------------------------------------------------------------------------
# Sync, Query & Promote Service
# ---------------------------------------------------------------------------


class HypothesisSyncService:
    """Orchestrates Hypothes.is fetching, W3C OA RDF mapping, auto-linking, and promotion."""

    def __init__(
        self,
        *,
        client: TriplestoreClient,
        label_service: LabelService,
        shapes_service: ShapesService,
        validation_queue: AsyncValidationQueue,
    ) -> None:
        self._client = client
        self._label_service = label_service
        self._shapes_service = shapes_service
        self._validation_queue = validation_queue

    async def sync_annotations(
        self,
        *,
        user_id: uuid.UUID,
        user_role: str,
        db: AsyncSession,
        req: HypothesisSyncRequest,
        http_client: httpx.AsyncClient | None = None,
    ) -> HypothesisSyncResponse:
        """Fetch annotations (live API or offline fixture) and upsert as W3C OA RDF."""
        cfg = await get_hypothesis_config(user_id, db)
        token = await get_decrypted_hypothesis_token(user_id, db)

        pages_fetched = 1
        raw_docs_commits: dict[str, str] = {}
        if req.fixture_annotations is not None:
            for row in req.fixture_annotations:
                if isinstance(row, dict) and row.get("id"):
                    dc = str(row.get("docs_commit") or row.get("sempkm_docs_commit") or "").strip()
                    if dc:
                        raw_docs_commits[str(row["id"]).strip()] = dc
            items, _ = parse_hypothesis_search_response({"rows": req.fixture_annotations})
        elif req.fixture_payload is not None:
            payload_obj = req.fixture_payload
            if isinstance(payload_obj, str) and payload_obj.strip():
                import json as _json
                try:
                    payload_obj = _json.loads(payload_obj)
                except ValueError:
                    payload_obj = req.fixture_payload
            rows_raw = (
                payload_obj.get("rows")
                if isinstance(payload_obj, dict)
                else (payload_obj if isinstance(payload_obj, list) else [])
            )
            if isinstance(rows_raw, list):
                for row in rows_raw:
                    if isinstance(row, dict) and row.get("id"):
                        dc = str(row.get("docs_commit") or row.get("sempkm_docs_commit") or "").strip()
                        if dc:
                            raw_docs_commits[str(row["id"]).strip()] = dc
            items, _ = parse_hypothesis_search_response(req.fixture_payload)
        else:
            hyp_client = HypothesisClient(
                api_base_url=cfg.api_base_url,
                api_token=token,
                http_client=http_client,
                validate_url=(http_client is None),
            )
            items, pages_fetched = await hyp_client.search_annotations(
                user=cfg.username or None,
                group=cfg.group or None,
                uri=req.uri,
                since=cfg.last_synced_at if req.incremental else None,
                page_size=req.page_size,
                max_pages=req.max_pages,
                incremental=req.incremental,
            )

        existing_map = await _fetch_existing_hypothesis_map(self._client)
        resource_index = await find_matching_resources_index(self._client)
        legacy_map = load_legacy_chapter_map()
        default_docs_commit = (req.docs_commit or "").strip() or get_docs_commit_sha()

        ns = settings.base_namespace.rstrip("/") + "/"
        operations: list[Operation] = []
        created_count = 0
        updated_count = 0
        skipped_count = 0
        linked_count = 0
        annotation_iris: list[str] = []

        for ann in items:
            slug = _safe_hypothesis_slug(ann.id)
            prev = existing_map.get(ann.id)
            ann_iri = prev["iri"] if prev else f"{ns}Annotation/hyp-{slug}"
            spec_iri = f"{ns}SpecificResource/hyp-{slug}"
            quote_sel_iri = f"{ns}TextQuoteSelector/hyp-{slug}"
            pos_sel_iri = f"{ns}TextPositionSelector/hyp-{slug}"

            matched_iris = match_annotation_to_resources(
                ann,
                resource_index,
                explicit_paper_iri=req.paper_iri,
            )
            if matched_iris:
                linked_count += 1

            # Idempotent skip if unchanged and all linked resources are already recorded
            if prev and not req.force:
                prev_upd = prev.get("updated", "")
                prev_linked = set(prev.get("linked") or [])
                if prev_upd == (ann.updated or ann.created) and set(matched_iris).issubset(prev_linked):
                    skipped_count += 1
                    annotation_iris.append(ann_iri)
                    continue

            if prev:
                updated_count += 1
            else:
                created_count += 1

            selector_iris: list[str] = []
            if ann.exact or ann.prefix or ann.suffix:
                q_props: dict[str, Any] = {}
                if ann.exact:
                    q_props[OA_EXACT] = ann.exact
                if ann.prefix:
                    q_props[OA_PREFIX] = ann.prefix
                if ann.suffix:
                    q_props[OA_SUFFIX] = ann.suffix
                q_cmd = ObjectUpsertCommand(
                    command="object.upsert",
                    params=ObjectUpsertParams(
                        iri=quote_sel_iri,
                        type=OA_TEXT_QUOTE_SELECTOR,
                        properties=q_props,
                    ),
                )
                operations.append(
                    await dispatch(
                        q_cmd,
                        settings.base_namespace,
                        client=self._client,
                        shapes_service=self._shapes_service,
                    )
                )
                selector_iris.append(quote_sel_iri)

            if ann.start is not None and ann.end is not None:
                p_cmd = ObjectUpsertCommand(
                    command="object.upsert",
                    params=ObjectUpsertParams(
                        iri=pos_sel_iri,
                        type=OA_TEXT_POSITION_SELECTOR,
                        properties={
                            OA_START: ann.start,
                            OA_END: ann.end,
                        },
                    ),
                )
                operations.append(
                    await dispatch(
                        p_cmd,
                        settings.base_namespace,
                        client=self._client,
                        shapes_service=self._shapes_service,
                    )
                )
                selector_iris.append(pos_sel_iri)

            target_source = ann.source_url or ann.uri
            doc_urn: str | None = None
            doc_slug: str | None = None
            for cand in [ann.source_url, ann.uri, *ann.document_links]:
                doc_urn, doc_slug = normalize_doc_uri(cand, legacy_map=legacy_map)
                if doc_urn:
                    break

            spec_props: dict[str, Any] = {}
            if doc_urn:
                spec_props[OA_HAS_SOURCE] = doc_urn
            elif target_source:
                spec_props[OA_HAS_SOURCE] = target_source
            if selector_iris:
                spec_props[OA_HAS_SELECTOR] = selector_iris
            spec_cmd = ObjectUpsertCommand(
                command="object.upsert",
                params=ObjectUpsertParams(
                    iri=spec_iri,
                    type=OA_SPECIFIC_RESOURCE,
                    properties=spec_props,
                ),
            )
            operations.append(
                await dispatch(
                    spec_cmd,
                    settings.base_namespace,
                    client=self._client,
                    shapes_service=self._shapes_service,
                )
            )

            ann_props: dict[str, Any] = {
                DCTERMS_TITLE: _build_annotation_title(ann),
                SEMPKM_HYPOTHESIS_ID: ann.id,
                SEMPKM_HYPOTHESIS_UPDATED: ann.updated or ann.created or "",
                OA_MOTIVATED_BY: OA_COMMENTING if ann.text else OA_HIGHLIGHTING,
                OA_HAS_TARGET: spec_iri,
            }
            if ann.text:
                ann_props[OA_BODY_VALUE] = ann.text
            if target_source:
                ann_props[RES_TARGET_URI] = target_source
            if doc_urn and doc_slug:
                ann_props[SEMPKM_DOC_URI] = doc_urn
                ann_props[SEMPKM_DOC_SLUG] = doc_slug
                ann_props[SEMPKM_DOCS_COMMIT] = raw_docs_commits.get(ann.id) or default_docs_commit
            if ann.user:
                ann_props[DCTERMS_CREATOR] = ann.user
            if ann.group:
                ann_props[RES_HYPOTHESIS_GROUP] = ann.group
            if ann.tags:
                ann_props[BPKM_TAGS] = ann.tags
            created_iso = _to_iso_datetime(ann.created)
            if created_iso:
                ann_props[DCTERMS_CREATED] = created_iso
            updated_iso = _to_iso_datetime(ann.updated)
            if updated_iso:
                ann_props[DCTERMS_MODIFIED] = updated_iso
            if matched_iris:
                ann_props[RES_ANNOTATED_RESOURCE] = matched_iris

            ann_cmd = ObjectUpsertCommand(
                command="object.upsert",
                params=ObjectUpsertParams(
                    iri=ann_iri,
                    type=OA_ANNOTATION,
                    properties=ann_props,
                ),
            )
            operations.append(
                await dispatch(
                    ann_cmd,
                    settings.base_namespace,
                    client=self._client,
                    shapes_service=self._shapes_service,
                )
            )
            annotation_iris.append(ann_iri)

        event_iri: str | None = None
        if operations:
            event_store = EventStore(self._client)
            user_iri = URIRef(f"urn:sempkm:user:{user_id}")
            event_result = await event_store.commit(
                operations,
                performed_by=user_iri,
                performed_by_role=user_role,
            )
            event_iri = str(event_result.event_iri)
            self._label_service.invalidate(event_result.affected_iris)
            await self._validation_queue.enqueue(
                event_iri=event_iri,
                timestamp=event_result.timestamp,
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        await update_sync_metadata(user_id, now_iso, len(items), db)

        return HypothesisSyncResponse(
            ok=True,
            fetched=len(items),
            created=created_count,
            updated=updated_count,
            skipped=skipped_count,
            linked=linked_count,
            pages_fetched=pages_fetched,
            event_iri=event_iri,
            annotation_iris=annotation_iris,
            last_synced_at=now_iso,
        )

    async def list_annotations(
        self,
        *,
        resource_iri: str | None = None,
        target_uri: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query synced ``oa:Annotation`` objects from ``urn:sempkm:current``."""
        sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX oa: <{OA_NS}>
PREFIX res: <{RES_NS}>
PREFIX sempkm: <urn:sempkm:>
PREFIX bpkm: <urn:sempkm:model:basic-pkm:>

SELECT ?ann ?hid ?title ?bodyValue ?targetUri ?docUri ?docSlug ?docsCommit ?creator ?created ?modified ?group
       ?exact ?prefix ?suffix ?start ?end ?tag ?resource ?promotedClaim ?promotedEvidence
WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?ann a oa:Annotation .
    OPTIONAL {{ ?ann sempkm:hypothesisId ?hid . }}
    OPTIONAL {{ ?ann dcterms:title ?title . }}
    OPTIONAL {{ ?ann oa:bodyValue ?bodyValue . }}
    OPTIONAL {{ ?ann res:targetUri ?targetUri . }}
    OPTIONAL {{ ?ann <{SEMPKM_DOC_URI}> ?docUri . }}
    OPTIONAL {{ ?ann <{SEMPKM_DOC_SLUG}> ?docSlug . }}
    OPTIONAL {{ ?ann <{SEMPKM_DOCS_COMMIT}> ?docsCommit . }}
    OPTIONAL {{ ?ann dcterms:creator ?creator . }}
    OPTIONAL {{ ?ann dcterms:created ?created . }}
    OPTIONAL {{ ?ann dcterms:modified ?modified . }}
    OPTIONAL {{ ?ann res:hypothesisGroup ?group . }}
    OPTIONAL {{ ?ann bpkm:tags ?tag . }}
    OPTIONAL {{ ?ann res:annotatedResource ?resource . }}
    OPTIONAL {{ ?ann res:promotedClaim ?promotedClaim . }}
    OPTIONAL {{ ?ann res:promotedEvidence ?promotedEvidence . }}
    OPTIONAL {{
      ?ann oa:hasTarget ?targetRes .
      OPTIONAL {{
        ?targetRes oa:hasSelector ?qSel .
        ?qSel a oa:TextQuoteSelector ;
              oa:exact ?exact .
        OPTIONAL {{ ?qSel oa:prefix ?prefix . }}
        OPTIONAL {{ ?qSel oa:suffix ?suffix . }}
      }}
      OPTIONAL {{
        ?targetRes oa:hasSelector ?pSel .
        ?pSel a oa:TextPositionSelector .
        OPTIONAL {{ ?pSel oa:start ?start . }}
        OPTIONAL {{ ?pSel oa:end ?end . }}
      }}
    }}
  }}
}}
ORDER BY DESC(?created) ?ann"""

        res = await self._client.query(sparql)
        bindings = res.get("results", {}).get("bindings", [])

        by_iri: dict[str, dict[str, Any]] = {}
        for b in bindings:
            ann_iri = b.get("ann", {}).get("value", "")
            if not ann_iri:
                continue
            item = by_iri.get(ann_iri)
            if item is None:
                start_raw = b.get("start", {}).get("value")
                end_raw = b.get("end", {}).get("value")
                item = {
                    "iri": ann_iri,
                    "hypothesis_id": b.get("hid", {}).get("value", ""),
                    "title": b.get("title", {}).get("value", "") or ann_iri,
                    "comment": b.get("bodyValue", {}).get("value", ""),
                    "target_uri": b.get("targetUri", {}).get("value", ""),
                    "doc_uri": b.get("docUri", {}).get("value", ""),
                    "doc_slug": b.get("docSlug", {}).get("value", ""),
                    "docs_commit": b.get("docsCommit", {}).get("value", ""),
                    "creator": b.get("creator", {}).get("value", ""),
                    "created": b.get("created", {}).get("value", ""),
                    "modified": b.get("modified", {}).get("value", ""),
                    "group": b.get("group", {}).get("value", ""),
                    "exact": b.get("exact", {}).get("value", ""),
                    "prefix": b.get("prefix", {}).get("value", ""),
                    "suffix": b.get("suffix", {}).get("value", ""),
                    "start": int(start_raw) if start_raw is not None and str(start_raw).isdigit() else None,
                    "end": int(end_raw) if end_raw is not None and str(end_raw).isdigit() else None,
                    "tags": [],
                    "linked_resources": [],
                    "promoted_claims": [],
                    "promoted_evidence": [],
                }
                by_iri[ann_iri] = item

            tag = b.get("tag", {}).get("value", "")
            if tag and tag not in item["tags"]:
                item["tags"].append(tag)
            res_lnk = b.get("resource", {}).get("value", "")
            if res_lnk and res_lnk not in item["linked_resources"]:
                item["linked_resources"].append(res_lnk)
            pc = b.get("promotedClaim", {}).get("value", "")
            if pc and pc not in item["promoted_claims"]:
                item["promoted_claims"].append(pc)
            pe = b.get("promotedEvidence", {}).get("value", "")
            if pe and pe not in item["promoted_evidence"]:
                item["promoted_evidence"].append(pe)

        items = list(by_iri.values())

        # Optional filtering by resource_iri (explicit link OR matching URL/DOI) or target_uri
        if resource_iri or target_uri:
            match_keys: set[str] = set()
            if target_uri:
                match_keys.update(normalize_match_keys(target_uri))
            if resource_iri:
                match_keys.add(f"iri:{resource_iri}")
                # Also look up DOI/URL triples on resource_iri so newly imported papers match
                res_ref = safe_iri(resource_iri)
                url_q = f"""SELECT ?val WHERE {{
                  GRAPH <{CURRENT_GRAPH}> {{
                    {{ {res_ref} <{RES_DOI}> ?val . }}
                    UNION {{ {res_ref} <{SCHEMA_URL}> ?val . }}
                    UNION {{ {res_ref} <{RSS_LINK}> ?val . }}
                    UNION {{ {res_ref} <{DCTERMS_IDENTIFIER}> ?val . }}
                  }}
                }}"""
                try:
                    url_res = await self._client.query(url_q)
                    for ub in url_res.get("results", {}).get("bindings", []):
                        match_keys.update(normalize_match_keys(ub.get("val", {}).get("value", "")))
                except Exception:
                    pass

            filtered: list[dict[str, Any]] = []
            for item in items:
                if resource_iri and resource_iri in item["linked_resources"]:
                    filtered.append(item)
                    continue
                item_keys = normalize_match_keys(item["target_uri"])
                if match_keys & item_keys:
                    filtered.append(item)
            items = filtered

        return items

    async def promote_annotation(
        self,
        *,
        user_id: uuid.UUID,
        user_role: str,
        req: PromoteAnnotationRequest,
    ) -> PromoteAnnotationResponse:
        """Promote an ``oa:Annotation`` into a ``res:Claim`` or ``res:Evidence``."""
        safe_iri(req.annotation_iri)
        all_anns = await self.list_annotations()
        ann = next((a for a in all_anns if a["iri"] == req.annotation_iri), None)
        if ann is None:
            raise ValueError(f"Annotation not found: {req.annotation_iri}")

        paper_iri = (req.paper_iri or "").strip() or None
        if not paper_iri and ann["linked_resources"]:
            paper_iri = ann["linked_resources"][0]
        if paper_iri:
            safe_iri(paper_iri)

        today_iso = datetime.now(timezone.utc).date().isoformat()
        operations: list[Operation] = []
        claim_iri: str | None = None
        evidence_iri: str | None = None

        exact_quote = ann.get("exact", "").strip()
        comment = ann.get("comment", "").strip()
        target_uri = ann.get("target_uri", "").strip()

        if req.target_type == "claim":
            statement = (req.statement or comment or exact_quote or ann["title"]).strip()
            confidence = req.confidence.strip().lower()
            if confidence not in ALLOWED_CONFIDENCE_LEVELS:
                confidence = "supported"
            rationale = (
                (req.rationale or "").strip()
                or (f"Promoted from Hypothes.is annotation ({target_uri})" if target_uri else "Promoted from Hypothes.is annotation")
            )
            claim_props: dict[str, Any] = {
                RES_STATEMENT: statement,
                RES_CONFIDENCE: confidence,
                RES_RATIONALE: rationale,
                DCTERMS_CREATED: today_iso,
            }
            if paper_iri:
                claim_props[RES_EXTRACTED_FROM] = paper_iri

            claim_cmd = ObjectCreateCommand(
                command="object.create",
                params=ObjectCreateParams(type=RES_CLAIM, properties=claim_props),
            )
            claim_op = await dispatch(
                claim_cmd,
                settings.base_namespace,
                client=self._client,
                shapes_service=self._shapes_service,
            )
            claim_iri = claim_op.affected_iris[0]
            operations.append(claim_op)

            # If annotation has an exact quote distinct from the claim statement, also attach Evidence
            if exact_quote and exact_quote != statement:
                strength = req.strength.strip().lower()
                if strength not in ALLOWED_STRENGTH_LEVELS:
                    strength = "moderate"
                ev_props: dict[str, Any] = {
                    RES_DESCRIPTION: f'Highlighted excerpt: "{exact_quote[:200]}"',
                    RES_EVIDENCE_TYPE: "quote",
                    RES_STRENGTH: strength,
                    RES_SOURCE: exact_quote,
                    RES_SUPPORTS: claim_iri,
                    DCTERMS_CREATED: today_iso,
                }
                if paper_iri:
                    ev_props[RES_FROM_PAPER] = paper_iri
                ev_cmd = ObjectCreateCommand(
                    command="object.create",
                    params=ObjectCreateParams(type=RES_EVIDENCE, properties=ev_props),
                )
                ev_op = await dispatch(
                    ev_cmd,
                    settings.base_namespace,
                    client=self._client,
                    shapes_service=self._shapes_service,
                )
                evidence_iri = ev_op.affected_iris[0]
                operations.append(ev_op)

        else:
            description = (
                (req.description or "").strip()
                or comment
                or (f'Highlighted excerpt: "{exact_quote}"' if exact_quote else ann["title"])
            )
            ev_type = req.evidence_type.strip().lower()
            if ev_type not in ALLOWED_EVIDENCE_TYPES:
                ev_type = "quote"
            strength = req.strength.strip().lower()
            if strength not in ALLOWED_STRENGTH_LEVELS:
                strength = "moderate"

            ev_props = {
                RES_DESCRIPTION: description,
                RES_EVIDENCE_TYPE: ev_type,
                RES_STRENGTH: strength,
                DCTERMS_CREATED: today_iso,
            }
            if exact_quote or target_uri:
                ev_props[RES_SOURCE] = exact_quote or target_uri
            if paper_iri:
                ev_props[RES_FROM_PAPER] = paper_iri
            if req.claim_iri and req.claim_iri.strip():
                safe_iri(req.claim_iri.strip())
                link_pred = RES_SUPPORTS if req.polarity == "supports" else RES_REFUTES
                ev_props[link_pred] = req.claim_iri.strip()
                claim_iri = req.claim_iri.strip()

            ev_cmd = ObjectCreateCommand(
                command="object.create",
                params=ObjectCreateParams(type=RES_EVIDENCE, properties=ev_props),
            )
            ev_op = await dispatch(
                ev_cmd,
                settings.base_namespace,
                client=self._client,
                shapes_service=self._shapes_service,
            )
            evidence_iri = ev_op.affected_iris[0]
            operations.append(ev_op)

        # Patch the annotation with promotedClaim / promotedEvidence links
        patch_props: dict[str, Any] = {}
        if req.target_type == "claim" and claim_iri:
            promoted_claims = list(ann.get("promoted_claims") or [])
            if claim_iri not in promoted_claims:
                promoted_claims.append(claim_iri)
            patch_props[RES_PROMOTED_CLAIM] = promoted_claims
        if evidence_iri:
            promoted_ev = list(ann.get("promoted_evidence") or [])
            if evidence_iri not in promoted_ev:
                promoted_ev.append(evidence_iri)
            patch_props[RES_PROMOTED_EVIDENCE] = promoted_ev
        if paper_iri and paper_iri not in (ann.get("linked_resources") or []):
            linked = list(ann.get("linked_resources") or [])
            linked.append(paper_iri)
            patch_props[RES_ANNOTATED_RESOURCE] = linked

        if patch_props:
            patch_cmd = ObjectPatchCommand(
                command="object.patch",
                params=ObjectPatchParams(iri=req.annotation_iri, properties=patch_props),
            )
            patch_op = await dispatch(
                patch_cmd,
                settings.base_namespace,
                client=self._client,
                shapes_service=self._shapes_service,
            )
            operations.append(patch_op)

        event_store = EventStore(self._client)
        user_iri = URIRef(f"urn:sempkm:user:{user_id}")
        event_result = await event_store.commit(
            operations,
            performed_by=user_iri,
            performed_by_role=user_role,
        )
        event_iri = str(event_result.event_iri)
        self._label_service.invalidate(event_result.affected_iris)
        await self._validation_queue.enqueue(
            event_iri=event_iri,
            timestamp=event_result.timestamp,
        )

        return PromoteAnnotationResponse(
            ok=True,
            target_type=req.target_type,
            annotation_iri=req.annotation_iri,
            claim_iri=claim_iri,
            evidence_iri=evidence_iri,
            paper_iri=paper_iri,
            event_iri=event_iri,
        )
