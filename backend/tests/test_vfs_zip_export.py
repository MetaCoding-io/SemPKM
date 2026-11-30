"""Unit & integration tests for VFS Markdown Vault ZIP export (GH #118).

Covers:
- Zip-slip path validation and sanitization (``..``, leading ``/``, Windows
  drive prefixes, backslashes, null/control bytes)
- Deterministic collision deduplication (``--<iri_hash6>``, case-insensitive,
  3+ way collisions)
- Full vault export (``GET /api/vfs/export``) across strategies (``by-type``,
  ``by-model``, ``flat``, ``by-date``, ``by-tag``, ``by-property``,
  ``template``) with SHACL-aware YAML frontmatter and Markdown bodies
- Optional ``include_attachments=true`` collecting files safely without symlink
  escape or internal metadata leakage
- Saved mount export (``GET /api/vfs/mounts/{mount_id}/export``) including
  Wave 8 custom ``template`` mounts, chained mounts, ``model:<id>`` mounts,
  and personal mount 403 isolation
- Dual auth enforcement: session cookie, Bearer token with ``sparql:read`` /
  ``*`` scope, 403 on insufficient scope, and 401 when unauthenticated
"""

from __future__ import annotations

import hashlib
import io
import os
import secrets
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import frontmatter
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.models import ApiToken, User, UserSession
from app.auth.service import AuthService
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import get_triplestore_client
from app.vfs.export import (
    collect_attachments,
    deduplicate_zip_path,
    sanitize_download_filename,
    sanitize_zip_entry_path,
    validate_zip_entry_path,
)
from app.vfs.mount_router import router as vfs_mount_router
from app.vfs.router import router as vfs_browser_router


# ── Helpers & Fixtures ───────────────────────────────────────────────


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session_factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest.fixture
async def db_session(db_session_factory):
    async with db_session_factory() as session:
        yield session


@pytest.fixture
async def owner_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def other_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="other@example.com", role="member")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_session(db_session: AsyncSession, owner_user: User) -> UserSession:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7)
    session = UserSession(token=token, user_id=owner_user.id, expires_at=expires_at)
    db_session.add(session)
    await db_session.commit()
    await db_session.refresh(session)
    return session


def _create_api_token_row(
    db_session: AsyncSession,
    user: User,
    scope: str,
    name: str = "test-token",
) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(
        ApiToken(user_id=user.id, name=name, token_hash=token_hash, scope=scope)
    )
    return plaintext


@pytest.fixture
async def sparql_read_token(db_session: AsyncSession, owner_user: User) -> str:
    tok = _create_api_token_row(db_session, owner_user, scope="sparql:read")
    await db_session.commit()
    return tok


@pytest.fixture
async def commands_only_token(db_session: AsyncSession, owner_user: User) -> str:
    tok = _create_api_token_row(db_session, owner_user, scope="commands:execute")
    await db_session.commit()
    return tok


@pytest.fixture
async def wildcard_token(db_session: AsyncSession, owner_user: User) -> str:
    tok = _create_api_token_row(db_session, owner_user, scope="*")
    await db_session.commit()
    return tok


def _make_mock_triplestore(
    *,
    mounts: dict[str, dict] | None = None,
    objects: list[dict] | None = None,
    triples_by_iri: dict[str, list[tuple[str, dict]]] | None = None,
    shapes_by_type: dict[str, list[dict]] | None = None,
    saved_queries: dict[str, str] | None = None,
) -> AsyncMock:
    """Create a realistic async TriplestoreClient mock answering VFS SPARQL queries."""
    mounts = mounts or {}
    objects = objects or []
    triples_by_iri = triples_by_iri or {}
    shapes_by_type = shapes_by_type or {}
    saved_queries = saved_queries or {}

    client = AsyncMock()

    async def _query(sparql: str) -> dict:
        # 1. Mount lookup by IRI
        if "urn:sempkm:mounts" in sparql and "MountSpec" in sparql:
            for mid, mdata in mounts.items():
                if f"<urn:sempkm:mount:{mid}>" in sparql:
                    return {"results": {"bindings": [mdata]}}
            return {"results": {"bindings": []}}

        # 2. Saved query lookup
        if "urn:sempkm:queries" in sparql and "queryText" in sparql:
            for q_iri, q_text in saved_queries.items():
                if q_iri in sparql:
                    return {"results": {"bindings": [{"text": {"value": q_text}}]}}
            return {"results": {"bindings": []}}

        # 3. Models list
        if "urn:sempkm:models" in sparql and "modelId" in sparql:
            return {"results": {"bindings": [{"modelId": {"value": "basic-pkm"}}]}}

        # 4. Model shapes type list (GET /api/vfs/export?strategy=by-model)
        if ":shapes>" in sparql and "sh:targetClass" in sparql:
            seen_types = sorted({o["typeIri"] for o in objects if o.get("typeIri")})
            return {
                "results": {
                    "bindings": [
                        {
                            "typeLabel": {"value": t.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]},
                            "class": {"value": t},
                        }
                        for t in seen_types
                    ]
                }
            }

        # 5. Batch SHACL shape metadata for rendering frontmatter
        if "VALUES ?typeIri" in sparql and "sh:property" in sparql:
            bindings = []
            for t_iri, prop_list in shapes_by_type.items():
                if f"<{t_iri}>" in sparql:
                    for p in prop_list:
                        b = {
                            "typeIri": {"value": t_iri},
                            "path": {"value": p["path"]},
                            "name": {"value": p["name"]},
                        }
                        if p.get("target_class"):
                            b["targetClass"] = {"value": p["target_class"]}
                        if p.get("max_count") is not None:
                            b["maxCount"] = {"value": str(p["max_count"])}
                        if p.get("order") is not None:
                            b["order"] = {"value": str(p["order"])}
                        bindings.append(b)
            return {"results": {"bindings": bindings}}

        # 6. Template sh:name -> sh:path mapping
        if "sh:property" in sparql and "propName" in sparql:
            bindings = []
            for prop_list in shapes_by_type.values():
                for p in prop_list:
                    bindings.append({
                        "propPath": {"value": p["path"]},
                        "propName": {"value": p["name"]},
                    })
            return {"results": {"bindings": bindings}}

        # 7. Batch predicates for rendering frontmatter (?iri ?p ?o)
        if "VALUES ?iri" in sparql and "?iri ?p ?o" in sparql:
            bindings = []
            for iri, plist in triples_by_iri.items():
                if f"<{iri}>" in sparql:
                    for pred, obj_node in plist:
                        bindings.append({
                            "iri": {"value": iri},
                            "p": {"value": pred},
                            "o": obj_node,
                        })
            return {"results": {"bindings": bindings}}

        # 8. Template property batch lookup (?iri ?p ?o ?oLabel)
        if "VALUES ?iri" in sparql and "?oLabel" in sparql:
            bindings = []
            for iri, plist in triples_by_iri.items():
                if f"<{iri}>" in sparql:
                    for pred, obj_node in plist:
                        b = {
                            "iri": {"value": iri},
                            "p": {"value": pred},
                            "o": obj_node,
                        }
                        if obj_node.get("type") == "uri":
                            target_obj = next((o for o in objects if o["iri"] == obj_node["value"]), None)
                            if target_obj:
                                b["oLabel"] = {"value": target_obj["label"]}
                        bindings.append(b)
            return {"results": {"bindings": bindings}}

        # 9. Batch label resolution for referenced IRIs
        if "VALUES ?iri" in sparql and "SELECT ?iri ?label" in sparql:
            bindings = []
            for o in objects:
                if f"<{o['iri']}>" in sparql:
                    bindings.append({
                        "iri": {"value": o["iri"]},
                        "label": {"value": o["label"]},
                    })
            return {"results": {"bindings": bindings}}

        # 10. ASK uncategorized
        if sparql.strip().startswith("ASK"):
            # Return True if any object lacks basic-pkm:tags
            has_uncat = False
            for o in objects:
                preds = {p for p, _ in triples_by_iri.get(o["iri"], [])}
                if "urn:sempkm:model:basic-pkm:tags" not in preds:
                    has_uncat = True
                    break
            return {"boolean": has_uncat}

        # 11. Type folders query (by-type)
        if "SELECT DISTINCT ?typeIri ?typeLabel" in sparql:
            seen = sorted({o["typeIri"] for o in objects if o.get("typeIri")})
            return {
                "results": {
                    "bindings": [
                        {
                            "typeIri": {"value": t},
                            "typeLabel": {"value": t.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]},
                        }
                        for t in seen
                    ]
                }
            }

        # 12. Tag folders query
        if "SELECT DISTINCT ?tagValue" in sparql:
            tags = set()
            for o in objects:
                for p, v in triples_by_iri.get(o["iri"], []):
                    if p == "urn:sempkm:model:basic-pkm:tags":
                        tags.add(v["value"])
            return {"results": {"bindings": [{"tagValue": {"value": t}} for t in sorted(tags)]}}

        # 13. Date year folders query
        if "SELECT DISTINCT ?year" in sparql:
            years = set()
            for o in objects:
                if o.get("created"):
                    years.add(o["created"][:4])
            return {"results": {"bindings": [{"year": {"value": y}} for y in sorted(years)]}}

        # 14. Date month folders query
        if "SELECT DISTINCT ?month ?monthNum" in sparql:
            months = set()
            for o in objects:
                created = o.get("created", "")
                if created and f'"{created[:4]}"' in sparql and len(created) >= 7:
                    months.add(int(created[5:7]))
            return {
                "results": {
                    "bindings": [
                        {"month": {"value": str(m)}, "monthNum": {"value": str(m)}}
                        for m in sorted(months)
                    ]
                }
            }

        # 15. Objects by type
        if "?iri a <" in sparql and "SELECT ?iri ?label ?created" in sparql:
            matched = []
            for o in objects:
                if f"<{o['typeIri']}>" in sparql:
                    b = {"iri": {"value": o["iri"]}, "label": {"value": o["label"]}}
                    if o.get("created"):
                        b["created"] = {"value": o["created"]}
                    matched.append(b)
            return {"results": {"bindings": matched}}

        # 16. Objects by tag
        if "FILTER(STR(?matchVal) =" in sparql:
            matched = []
            for o in objects:
                for p, v in triples_by_iri.get(o["iri"], []):
                    if p == "urn:sempkm:model:basic-pkm:tags" and f'"{v["value"]}"' in sparql:
                        b = {
                            "iri": {"value": o["iri"]},
                            "label": {"value": o["label"]},
                            "typeIri": {"value": o["typeIri"]},
                        }
                        if o.get("created"):
                            b["created"] = {"value": o["created"]}
                        matched.append(b)
            return {"results": {"bindings": matched}}

        # 17. Uncategorized objects
        if "FILTER NOT EXISTS" in sparql:
            matched = []
            for o in objects:
                preds = {p for p, _ in triples_by_iri.get(o["iri"], [])}
                if "urn:sempkm:model:basic-pkm:tags" not in preds:
                    b = {
                        "iri": {"value": o["iri"]},
                        "label": {"value": o["label"]},
                        "typeIri": {"value": o["typeIri"]},
                    }
                    if o.get("created"):
                        b["created"] = {"value": o["created"]}
                    matched.append(b)
            return {"results": {"bindings": matched}}

        # 18. Objects by date
        if "MONTH(?dateVal) =" in sparql:
            matched = []
            for o in objects:
                c = o.get("created", "")
                if len(c) >= 7:
                    yr = c[:4]
                    mo = int(c[5:7])
                    if f'"{yr}"' in sparql and f"MONTH(?dateVal) = {mo}" in sparql:
                        matched.append({
                            "iri": {"value": o["iri"]},
                            "label": {"value": o["label"]},
                            "typeIri": {"value": o["typeIri"]},
                            "created": {"value": c},
                        })
            return {"results": {"bindings": matched}}

        # 19. Template objects / Flat objects
        if "SELECT DISTINCT ?iri ?label ?typeIri" in sparql or "SELECT ?iri ?label ?typeIri" in sparql:
            # Respect simple type filter VALUES ?type { <...> } if present
            filtered = objects
            if "VALUES ?type {" in sparql:
                filtered = [o for o in objects if f"<{o['typeIri']}>" in sparql]
            bindings = []
            for o in filtered:
                b = {
                    "iri": {"value": o["iri"]},
                    "label": {"value": o["label"]},
                    "typeIri": {"value": o["typeIri"]},
                }
                if o.get("created"):
                    b["created"] = {"value": o["created"]}
                bindings.append(b)
            return {"results": {"bindings": bindings}}

        return {"results": {"bindings": []}}

    client.query = AsyncMock(side_effect=_query)
    return client


def _build_vfs_app(db_session_factory, db_session, triplestore_client) -> FastAPI:
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    app.include_router(vfs_browser_router)
    app.include_router(vfs_mount_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    return app


def _sample_graph_fixture(owner_user: User):
    note_type = "urn:sempkm:model:basic-pkm:Note"
    person_type = "urn:sempkm:model:basic-pkm:Person"
    alice_iri = "urn:sempkm:object:alice-1"
    note1_iri = "urn:sempkm:object:note-1"
    note2_iri = "urn:sempkm:object:note-2"
    note3_iri = "urn:sempkm:object:note-3"

    objects = [
        {"iri": note1_iri, "label": "Meeting Notes", "typeIri": note_type, "created": "2026-03-15T10:00:00Z"},
        {"iri": note2_iri, "label": "Meeting Notes", "typeIri": note_type, "created": "2026-03-20T12:00:00Z"},
        {"iri": note3_iri, "label": "../../Escape: Plan", "typeIri": note_type, "created": "2026-04-01T09:00:00Z"},
        {"iri": alice_iri, "label": "Alice Smith", "typeIri": person_type, "created": "2026-02-01T08:00:00Z"},
    ]

    triples_by_iri = {
        note1_iri: [
            ("http://purl.org/dc/terms/title", {"type": "literal", "value": "Meeting Notes"}),
            ("urn:sempkm:model:basic-pkm:tags", {"type": "literal", "value": "architecture"}),
            ("urn:sempkm:model:basic-pkm:status", {"type": "literal", "value": "active"}),
            ("urn:sempkm:model:basic-pkm:author", {"type": "uri", "value": alice_iri}),
            ("urn:sempkm:model:basic-pkm:body", {"type": "literal", "value": "# Architecture Review\n\nDiscussed ZIP export."}),
        ],
        note2_iri: [
            ("http://purl.org/dc/terms/title", {"type": "literal", "value": "Meeting Notes"}),
            ("urn:sempkm:model:basic-pkm:tags", {"type": "literal", "value": "architecture"}),
            ("urn:sempkm:model:basic-pkm:status", {"type": "literal", "value": "draft"}),
            ("urn:sempkm:body", {"type": "literal", "value": "Second meeting notes body."}),
        ],
        note3_iri: [
            ("http://purl.org/dc/terms/title", {"type": "literal", "value": "../../Escape: Plan"}),
            ("urn:sempkm:model:basic-pkm:status", {"type": "literal", "value": "../evil"}),
            ("urn:sempkm:model:basic-pkm:body", {"type": "literal", "value": "Sanitized path test."}),
        ],
        alice_iri: [
            ("http://xmlns.com/foaf/0.1/name", {"type": "literal", "value": "Alice Smith"}),
            ("urn:sempkm:model:basic-pkm:body", {"type": "literal", "value": "Staff Engineer."}),
        ],
    }

    shapes_by_type = {
        note_type: [
            {"path": "http://purl.org/dc/terms/title", "name": "Title", "max_count": 1, "order": 1},
            {"path": "urn:sempkm:model:basic-pkm:tags", "name": "Tags", "order": 2},
            {"path": "urn:sempkm:model:basic-pkm:status", "name": "Status", "max_count": 1, "order": 3},
            {
                "path": "urn:sempkm:model:basic-pkm:author",
                "name": "Author",
                "target_class": person_type,
                "max_count": 1,
                "order": 4,
            },
            {"path": "urn:sempkm:model:basic-pkm:body", "name": "Body", "max_count": 1, "order": 5},
        ],
        person_type: [
            {"path": "http://xmlns.com/foaf/0.1/name", "name": "Name", "max_count": 1, "order": 1},
        ],
    }

    tpl_mount_id = "11111111-1111-1111-1111-111111111111"
    personal_mount_id = "22222222-2222-2222-2222-222222222222"
    chain_mount_id = "33333333-3333-3333-3333-333333333333"

    mounts = {
        tpl_mount_id: {
            "name": {"value": "Notes by Status & Year"},
            "path": {"value": "notes-status-year"},
            "strategy": {"value": "template"},
            "pathTemplate": {"value": "{property:status}/{year}/{slug}.md"},
            "createdBy": {"value": f"urn:sempkm:user:{owner_user.id}"},
            "visibility": {"value": "shared"},
            "readOnly": {"value": "false"},
        },
        personal_mount_id: {
            "name": {"value": "Owner Secret Mount"},
            "path": {"value": "owner-secret"},
            "strategy": {"value": "flat"},
            "createdBy": {"value": f"urn:sempkm:user:{owner_user.id}"},
            "visibility": {"value": "personal"},
            "readOnly": {"value": "true"},
        },
        chain_mount_id: {
            "name": {"value": "Type by Tag"},
            "path": {"value": "type-by-tag"},
            "strategy": {"value": "by-type|by-tag"},
            "groupByProp": {"value": "urn:sempkm:model:basic-pkm:tags"},
            "createdBy": {"value": f"urn:sempkm:user:{owner_user.id}"},
            "visibility": {"value": "shared"},
            "readOnly": {"value": "false"},
        },
    }

    return objects, triples_by_iri, shapes_by_type, mounts


# ── Unit Tests: Zip-Slip & Deduplication ─────────────────────────────


class TestZipPathSafetyAndDedup:
    @pytest.mark.parametrize(
        "unsafe_path",
        [
            "",
            "   ",
            "../etc/passwd",
            "notes/../../etc/passwd",
            "/etc/passwd",
            "C:\\Windows\\system32\\cmd.exe",
            "C:secret.md",
            "folder\\file.md",
            "folder/./file.md",
            "folder/..hidden/file.md",
            "bad\x00file.md",
            "line\nbreak.md",
        ],
    )
    def test_validate_zip_entry_path_rejects_traversal(self, unsafe_path: str):
        with pytest.raises(ValueError):
            validate_zip_entry_path(unsafe_path)

    def test_sanitize_zip_entry_path_neutralizes_traversal(self):
        assert sanitize_zip_entry_path("../../../etc/passwd") == "etc/passwd.md"
        assert sanitize_zip_entry_path("/abs/dir/Note") == "abs/dir/Note.md"
        assert sanitize_zip_entry_path("C:\\Users\\Alice\\Note.md") == "Users/Alice/Note.md"
        assert sanitize_zip_entry_path("../../..") == "untitled.md"
        assert sanitize_zip_entry_path("attachments/../../img.png", allow_non_md=True) == "attachments/img.png"

    def test_sanitize_download_filename(self):
        assert sanitize_download_filename('evil"\r\n/../../name') == "evil-name.zip"
        assert sanitize_download_filename("my-vault.zip") == "my-vault.zip"
        assert sanitize_download_filename("...") == "sempkm-vault.zip"

    def test_deduplicate_zip_path_deterministic_and_case_insensitive(self):
        used: set[str] = set()
        p1 = deduplicate_zip_path("Note/Meeting.md", "urn:obj:1", used)
        p2 = deduplicate_zip_path("Note/meeting.md", "urn:obj:2", used)
        p3 = deduplicate_zip_path("Note/Meeting.md", "urn:obj:2", used)

        h2 = hashlib.sha256(b"urn:obj:2").hexdigest()[:6]
        assert p1 == "Note/Meeting.md"
        assert p2 == f"Note/meeting--{h2}.md"
        assert p3 == f"Note/Meeting--{h2}-2.md"


# ── Integration Tests: Vault & Mount ZIP Export Endpoints ────────────


class TestVaultZipExportEndpoint:
    async def test_export_vault_by_type_with_dedup_and_frontmatter(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test", cookies={"sempkm_session": owner_session.token}) as client:
            resp = await client.get(
                "/api/vfs/export",
                params={"strategy": "by-type"},
            )

        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"
        assert 'attachment; filename="sempkm-vault-by-type.zip"' in resp.headers["content-disposition"]

        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        names = zf.namelist()
        assert all(not n.startswith("/") and ".." not in n for n in names)

        h1 = hashlib.sha256(b"urn:sempkm:object:note-1").hexdigest()[:6]
        h2 = hashlib.sha256(b"urn:sempkm:object:note-2").hexdigest()[:6]
        assert f"Note/meeting-notes--{h1}.md" in names
        assert f"Note/meeting-notes--{h2}.md" in names
        assert "Person/alice-smith.md" in names
        # Sanitized title from "../../Escape: Plan"
        assert "Note/escape-plan.md" in names

        # Verify YAML frontmatter + Markdown body + SHACL object reference {label, iri}
        post = frontmatter.loads(zf.read(f"Note/meeting-notes--{h1}.md").decode("utf-8"))
        assert post.metadata["object_iri"] == "urn:sempkm:object:note-1"
        assert post.metadata["type_iri"] == "urn:sempkm:model:basic-pkm:Note"
        assert post.metadata["Title"] == "Meeting Notes"
        assert post.metadata["Author"] == {"label": "Alice Smith", "iri": "urn:sempkm:object:alice-1"}
        assert "Discussed ZIP export." in post.content

    @pytest.mark.parametrize(
        "strategy,expected_prefix",
        [
            ("by-model", "basic-pkm/Note/"),
            ("flat", "alice-smith.md"),
            ("by-date", "2026/03-March/"),
            ("by-tag", "architecture/"),
        ],
    )
    async def test_export_vault_strategies(
        self, db_session, db_session_factory, owner_user, owner_session,
        strategy: str, expected_prefix: str,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/export",
                params={"strategy": strategy},
                cookies={"sempkm_session": owner_session.token},
            )

        assert resp.status_code == 200
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        assert any(n.startswith(expected_prefix) or n == expected_prefix for n in names), names

    async def test_export_vault_invalid_strategy_returns_400(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        triplestore = _make_mock_triplestore()
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/export",
                params={"strategy": "../invalid"},
                cookies={"sempkm_session": owner_session.token},
            )
        assert resp.status_code == 400

    async def test_export_vault_empty_returns_valid_empty_zip(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        triplestore = _make_mock_triplestore(objects=[], triples_by_iri={})
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test", cookies={"sempkm_session": owner_session.token}) as client:
            resp = await client.get(
                "/api/vfs/export",
                params={"strategy": "by-type"},
            )
        assert resp.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        assert zf.namelist() == []

    async def test_export_vault_include_attachments_collects_safely(
        self, tmp_path, monkeypatch, db_session, db_session_factory, owner_user, owner_session,
    ):
        att_dir = tmp_path / "attachments"
        pdf_dir = tmp_path / "pdfs"
        (att_dir / "img1").mkdir(parents=True)
        pdf_dir.mkdir(parents=True)
        (att_dir / "img1" / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
        (pdf_dir / "paper.pdf").write_bytes(b"%PDF-1.4\nfake")
        # Metadata & dotfiles must be excluded
        (pdf_dir / "index.json").write_text("{}", encoding="utf-8")
        (pdf_dir / ".index.json.lock").write_text("", encoding="utf-8")
        # Escaping symlink must be skipped
        outside_file = tmp_path / "secret.txt"
        outside_file.write_text("secret", encoding="utf-8")
        try:
            os.symlink(outside_file, att_dir / "escape.txt")
        except OSError:
            pass

        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(att_dir))
        monkeypatch.setenv("SEMPKM_RESEARCH_PDF_DIR", str(pdf_dir))

        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/export",
                params={"strategy": "flat", "include_attachments": "true"},
                cookies={"sempkm_session": owner_session.token},
            )

        assert resp.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        names = zf.namelist()
        assert "attachments/img1/diagram.png" in names
        assert "attachments/papers/paper.pdf" in names
        assert not any("index.json" in n for n in names)
        assert not any("escape.txt" in n for n in names)
        assert zf.read("attachments/img1/diagram.png").startswith(b"\x89PNG")


class TestMountZipExportEndpoint:
    async def test_export_template_mount_preserves_template_hierarchy_and_sanitizes(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/mounts/11111111-1111-1111-1111-111111111111/export",
                cookies={"sempkm_session": owner_session.token},
            )

        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"
        assert 'attachment; filename="notes-status-year.zip"' in resp.headers["content-disposition"]

        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        names = zf.namelist()
        assert "active/2026/meeting-notes.md" in names
        assert "draft/2026/meeting-notes.md" in names
        # note-3 had status="../evil" — sanitized away from zip-slip!
        assert any(n.endswith("/2026/escape-plan.md") and ".." not in n for n in names), names
        assert "_uncategorized/2026/alice-smith.md" in names

    async def test_export_chained_mount(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/mounts/33333333-3333-3333-3333-333333333333/export",
                cookies={"sempkm_session": owner_session.token},
            )

        assert resp.status_code == 200
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        assert any(n.startswith("Note/architecture/") for n in names), names

    async def test_export_model_mount(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/mounts/model:basic-pkm/export",
                cookies={"sempkm_session": owner_session.token},
            )

        assert resp.status_code == 200
        assert 'attachment; filename="sempkm-basic-pkm.zip"' in resp.headers["content-disposition"]
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        assert "Person/alice-smith.md" in names

    async def test_export_personal_mount_rejects_other_user_with_403(
        self, db_session, db_session_factory, owner_user, other_user,
    ):
        other_token = secrets.token_urlsafe(32)
        db_session.add(
            UserSession(
                token=other_token,
                user_id=other_user.id,
                expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7),
            )
        )
        await db_session.commit()

        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/mounts/22222222-2222-2222-2222-222222222222/export",
                cookies={"sempkm_session": other_token},
            )
        assert resp.status_code == 403

    async def test_export_missing_mount_returns_404(
        self, db_session, db_session_factory, owner_user, owner_session,
    ):
        triplestore = _make_mock_triplestore(mounts={})
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/vfs/mounts/99999999-9999-9999-9999-999999999999/export",
                cookies={"sempkm_session": owner_session.token},
            )
        assert resp.status_code == 404


# ── Auth & Bearer Token Scope Tests ──────────────────────────────────


class TestZipExportAuthAndBearerScopes:
    async def test_unauthenticated_returns_401(
        self, db_session, db_session_factory, owner_user,
    ):
        triplestore = _make_mock_triplestore()
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.get("/api/vfs/export")
            r2 = await client.get("/api/vfs/mounts/11111111-1111-1111-1111-111111111111/export")
        assert r1.status_code == 401
        assert r2.status_code == 401

    async def test_bearer_sparql_read_and_wildcard_allowed(
        self, db_session, db_session_factory, owner_user, sparql_read_token, wildcard_token,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.get(
                "/api/vfs/export",
                headers={"Authorization": f"Bearer {sparql_read_token}"},
            )
            r2 = await client.get(
                "/api/vfs/mounts/11111111-1111-1111-1111-111111111111/export",
                headers={"Authorization": f"Bearer {wildcard_token}"},
            )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert zipfile.ZipFile(io.BytesIO(r1.content)).namelist()
        assert zipfile.ZipFile(io.BytesIO(r2.content)).namelist()

    async def test_bearer_without_sparql_read_returns_403(
        self, db_session, db_session_factory, owner_user, commands_only_token,
    ):
        objects, triples, shapes, mounts = _sample_graph_fixture(owner_user)
        triplestore = _make_mock_triplestore(
            mounts=mounts, objects=objects, triples_by_iri=triples, shapes_by_type=shapes,
        )
        app = _build_vfs_app(db_session_factory, db_session, triplestore)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.get(
                "/api/vfs/export",
                headers={"Authorization": f"Bearer {commands_only_token}"},
            )
            r2 = await client.get(
                "/api/vfs/mounts/11111111-1111-1111-1111-111111111111/export",
                headers={"Authorization": f"Bearer {commands_only_token}"},
            )
        assert r1.status_code == 403
        assert r2.status_code == 403
