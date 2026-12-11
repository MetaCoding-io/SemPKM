"""Comprehensive tests for SemPKM Wave 16 VFS v3 write-through (GH #146).

Covers:
1. Multi-subtree MountDefinition / SubtreeSpec + RDF serialization + backward compatibility
2. check_filter_satisfiability & SPARQL/in-memory filter compilation
3. Full WebDAV write surface (PUT-create, frontmatter drift modes, DELETE, MKCOL,
   within-subtree MOVE, cross-subtree MOVE 403, COPY 403, custom sempkm:* PROPFIND,
   LOCK/UNLOCK mapped to ETag optimistic concurrency)
4. Content-addressed disk blob storage, bpkm:File creation, 415 guard, promote/demote/download
5. Wiki-link & embed sync, unresolvedRef parking, late reconciliation, rename propagation
6. Live subtree preview & "Where does this appear?" VFS Inspector endpoints
"""

from __future__ import annotations

import hashlib
import io
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

from urllib.parse import quote

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF
import wsgidav.dav_provider  # noqa: F401
from wsgidav.dav_error import DAVError, HTTP_FORBIDDEN
from wsgidav.dc.base_dc import BaseDomainController
from wsgidav.wsgidav_app import WsgiDAVApp

from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User
from app.dependencies import get_event_store, get_triplestore_client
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
    blob_exists,
    demote_blob_type_async,
    get_blob_path,
    get_object_types_async,
    promote_blob_type_async,
    read_blob,
    store_blob,
)
from app.vfs.cache import clear_mount_cache, clear_virtual_date_dirs
from app.vfs.mount_collections import (
    MultiSubtreeRootCollection,
    SubtreeCollection,
    _compute_appears_at_from_data,
)
from app.vfs.mount_resource import (
    ALL_SEMPKM_PROPS,
    SEMPKM_PROP_APPEARS_AT,
    SEMPKM_PROP_BACKLINK_COUNT,
    SEMPKM_PROP_IS_BLOB,
    SEMPKM_PROP_OBJECT_IRI,
    SEMPKM_PROP_PROMOTED_TYPES,
    SEMPKM_PROP_TAGS,
    SEMPKM_PROP_TYPE,
    BlobResourceFile,
    MountedResourceFile,
    decode_obj_ref_url,
    encode_obj_ref_url,
)
from app.vfs.mount_router import (
    BlobPromoteRequest,
    MountCreateRequest,
    SubtreePreviewRequest,
    SubtreeSpecRequest,
    create_mount,
    demote_blob,
    download_blob,
    preview_subtree,
    promote_blob,
    router as mount_api_router,
)
from app.vfs.mount_service import (
    MountDefinition,
    SubtreeSpec,
    SyncMountService,
    check_filter_satisfiability,
    compile_filter_to_sparql,
    match_object_against_filter,
    parse_subtrees_json,
)
from app.vfs.provider import SemPKMDAVProvider
from app.vfs.router import router as vfs_browser_router, vfs_inspector_api
from app.vfs.wikilink_sync import (
    BPKM_EMBEDS,
    BPKM_UNRESOLVED_REF,
    DCTERMS_REFERENCES,
    FOAF_DEPICTION,
    extract_wikilinks_and_embeds,
    propagate_title_rename_async,
    reconcile_body_links_async,
    reconcile_unresolved_refs_for_new_object_async,
    rewrite_wikilinks_for_rename,
)
from app.vfs.write import (
    BPKM_EXTRA_FRONTMATTER,
    FrontmatterDriftError,
    diff_frontmatter_with_drift,
    to_camel_case,
)


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
        email=f"{role}@example.com",
        display_name=role.title(),
        role=role,
    )


def _vault_mount() -> MountDefinition:
    return MountDefinition(
        id="vault-1",
        name="My Vault",
        path="vault",
        strategy="multi-subtree",
        created_by="urn:sempkm:user:11111111-1111-1111-1111-111111111111",
        visibility="shared",
        write_through=True,
        subtrees=[
            SubtreeSpec(
                name="Tasks",
                path_pattern="/Tasks/",
                filter="type=Task",
                default_type="Task",
                accepts=["markdown"],
                frontmatter_mode="passthrough",
            ),
            SubtreeSpec(
                name="Daily",
                path_pattern="/Daily/{YYYY}/{MM}/",
                filter="type=DailyNote",
                default_type="DailyNote",
                accepts=["markdown"],
                frontmatter_mode="strict",
            ),
            SubtreeSpec(
                name="Notes",
                path_pattern="/Notes/{tag}/",
                filter="type=Note",
                default_type="Note",
                accepts=["markdown", "blob"],
                frontmatter_mode="promote",
            ),
            SubtreeSpec(
                name="Attachments",
                path_pattern="/Attachments/{ext}/",
                filter="type=File",
                default_type="File",
                accepts=["blob"],
                frontmatter_mode="passthrough",
            ),
            SubtreeSpec(
                name="Recent",
                path_pattern="/Views/Recent/",
                filter="modified within 7d",
                accepts=["markdown"],
            ),
            SubtreeSpec(
                name="AllTasks",
                path_pattern="/Views/AllTasks/",
                filter="type=Task",
                read_only=True,
            ),
        ],
    )


class _InMemoryGraphStore:
    """Tiny rdflib-backed mock supporting SPARQL SELECT/ASK + EventStore.commit()."""

    def __init__(self) -> None:
        self.g = Graph()
        self.commits: list[dict] = []
        self.sync_client = MagicMock()
        self.async_client = MagicMock()
        self.event_store = MagicMock()
        self.mounts: list[MountDefinition] = []

        self.sync_client.query.side_effect = self._query_sync
        self.async_client.query = AsyncMock(side_effect=self._query_sync)
        self.async_client.update = AsyncMock(return_value=None)
        self.event_store.commit = AsyncMock(side_effect=self._commit_async)
        self.event_store._client = self.async_client

    def add_object(self, iri: str, type_iris: list[str], props: dict[str, list[tuple[str, bool]]] | None = None):
        s = URIRef(iri)
        for t in type_iris:
            self.g.add((s, RDF.type, URIRef(t)))
        for p, vals in (props or {}).items():
            pred = URIRef(p)
            for val, is_uri in vals:
                obj = URIRef(val) if is_uri else Literal(val)
                self.g.add((s, pred, obj))

    def _query_sync(self, sparql: str) -> dict:
        if "urn:sempkm:mounts" in sparql and "MountSpec" in sparql:
            bindings = []
            for m in self.mounts:
                if f'"{m.path}"' in sparql or "FILTER(" in sparql or f"urn:sempkm:mount:{m.id}" in sparql:
                    row = {
                        "mount": {"value": f"urn:sempkm:mount:{m.id}"},
                        "name": {"value": m.name},
                        "path": {"value": m.path},
                        "strategy": {"value": m.strategy},
                        "createdBy": {"value": m.created_by},
                        "visibility": {"value": m.visibility},
                        "readOnly": {"value": "true" if m.read_only else "false"},
                        "writeThrough": {"value": "true" if m.is_write_through else "false"},
                    }
                    if m.subtrees:
                        row["subtreesJson"] = {"value": json.dumps([st.to_dict() for st in m.subtrees])}
                    bindings.append(row)
            return {"results": {"bindings": bindings}}

        if "urn:sempkm:models" in sparql:
            return {"results": {"bindings": []}}

        if "urn:sempkm:model:" in sparql and "sh:property" in sparql:
            return {
                "results": {
                    "bindings": [
                        {"path": {"value": DCTERMS_TITLE}, "name": {"value": "Title"}, "maxCount": {"value": "1"}},
                        {"path": {"value": f"{BPKM_NS}priority"}, "name": {"value": "Priority"}, "maxCount": {"value": "1"}},
                        {"path": {"value": f"{BPKM_NS}tags"}, "name": {"value": "Tags"}},
                        {"path": {"value": f"{BPKM_NS}body"}, "name": {"value": "Body"}, "maxCount": {"value": "1"}},
                    ]
                }
            }

        # Strip GRAPH <...> / FROM <...> wrappers so rdflib runs over self.g cleanly
        clean = sparql
        clean = clean.replace(f"FROM <{CURRENT_GRAPH}>", "")
        clean = clean.replace(f"GRAPH <{CURRENT_GRAPH}> {{", "{")
        qres = self.g.query(clean)
        if qres.type == "ASK":
            return {"boolean": bool(qres.askAnswer)}
        bindings = []
        vars_ = [str(v) for v in qres.vars]
        for row in qres:
            b = {}
            for idx, vname in enumerate(vars_):
                cell = row[idx]
                if cell is None:
                    continue
                if isinstance(cell, URIRef):
                    b[vname] = {"type": "uri", "value": str(cell)}
                else:
                    b[vname] = {"type": "literal", "value": str(cell)}
            bindings.append(b)
        return {"results": {"bindings": bindings}}

    async def _commit_async(self, operations, performed_by=None, performed_by_role=None, **kwargs):
        self.commits.append({
            "operations": operations,
            "performed_by": str(performed_by) if performed_by else None,
            "performed_by_role": performed_by_role,
            "descriptions": [op.description for op in operations],
        })
        for op in operations:
            for s, p, o in op.materialize_deletes:
                s_arg = None if s.__class__.__name__ == "Variable" else s
                p_arg = None if p.__class__.__name__ == "Variable" else p
                o_arg = None if o.__class__.__name__ == "Variable" else o
                for triple in list(self.g.triples((s_arg, p_arg, o_arg))):
                    self.g.remove(triple)
            for t in getattr(op, "materialize_delete_data", []) or []:
                self.g.remove(t)
            for t in op.materialize_inserts:
                self.g.add(t)
        res = MagicMock()
        res.event_iri = URIRef(f"urn:sempkm:event:{uuid.uuid4()}")
        res.timestamp = "2026-05-15T12:00:00Z"
        return res


def _build_dav_app(provider: SemPKMDAVProvider, role: str = "owner", scopes: set[str] | None = None):
    class _TestDC(BaseDomainController):
        def get_domain_realm(self, path_info, environ):
            return "SemPKM"

        def require_authentication(self, realm, environ):
            return False

        def is_share_anonymous(self, path_info):
            return True

        def supports_http_digest_auth(self):
            return False

        def basic_auth_user(self, realm, user_name, password, environ):
            return True

    class _InjectEnv:
        def __init__(self, inner):
            self.inner = inner

        def __call__(self, environ, start_response):
            environ["sempkm.user_id"] = "11111111-1111-1111-1111-111111111111"
            environ["sempkm.user_role"] = role
            environ["sempkm.token_scopes"] = scopes or {"*"}
            return self.inner(environ, start_response)

    dav_app = WsgiDAVApp({
        "provider_mapping": {"/": provider},
        "http_authenticator": {
            "domain_controller": _TestDC,
            "accept_basic": True,
            "accept_digest": False,
            "default_to_digest": False,
        },
        "verbose": 0,
        "logging": {"enable_loggers": []},
    })
    return _InjectEnv(dav_app)


def _run_wsgi(app, method: str, path: str, body: bytes = b"", headers: dict | None = None):
    status_holder: list[str] = []
    resp_headers: list[tuple[str, str]] = []

    def start_response(status, hdrs, exc_info=None):
        status_holder.append(status)
        resp_headers.extend(hdrs)

    environ = {
        "REQUEST_METHOD": method,
        "SCRIPT_NAME": "",
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "4030",
        "HTTP_HOST": "localhost:4030",
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(body),
        "wsgi.errors": io.StringIO(),
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
        "CONTENT_LENGTH": str(len(body)),
    }
    if headers:
        environ.update(headers)
    chunks = list(app(environ, start_response))
    code = int(status_holder[0].split(" ", 1)[0])
    hdr_dict = {k.lower(): v for k, v in resp_headers}
    return code, hdr_dict, b"".join(chunks)


# ── 1. SubtreeSpec, MountSpec Serialization & Filter Satisfiability ──


class TestMultiSubtreeAndSatisfiability:
    def setup_method(self):
        clear_mount_cache()
        clear_virtual_date_dirs()

    def test_subtree_spec_validation_and_mount_rdf_roundtrip(self):
        vault = _vault_mount()
        assert vault.has_subtrees is True
        assert vault.is_write_through is True

        raw_json = json.dumps([st.to_dict() for st in vault.subtrees])
        parsed = parse_subtrees_json(raw_json)
        assert len(parsed) == len(vault.subtrees)
        assert parsed[0].name == "Tasks"
        assert parsed[1].frontmatter_mode == "strict"
        assert parsed[2].accepts == ["markdown", "blob"]
        assert parsed[1].is_date_subtree is True
        assert parsed[0].is_date_subtree is False

        # Legacy single-strategy mount remains 100% backward compatible
        legacy = MountDefinition(id="m1", name="Legacy", path="legacy", strategy="flat")
        assert legacy.has_subtrees is False
        assert legacy.is_write_through is False
        assert len(legacy.effective_subtrees()) == 1

        # Reject path traversal and invalid accepts/frontmatter_mode
        with pytest.raises(ValueError):
            SubtreeSpec(name="Bad", path_pattern="/../etc/")
        with pytest.raises(ValueError):
            SubtreeSpec(name="Bad", path_pattern="/Tasks/", accepts=["invalid"])
        with pytest.raises(ValueError):
            SubtreeSpec(name="Bad", path_pattern="/Tasks/", frontmatter_mode="magic")

    def test_sync_mount_service_persists_subtrees_json(self):
        client = MagicMock()
        client.query.return_value = {"results": {"bindings": []}}
        svc = SyncMountService(client)
        vault = _vault_mount()
        created = svc.create_mount(vault)
        assert created.has_subtrees is True
        assert client.update.called
        inserted_sparql = client.update.call_args[0][0]
        assert "subtreesJson" in inserted_sparql
        assert "writeThrough" in inserted_sparql

    @pytest.mark.parametrize(
        "expr,expected_sat,expected_type",
        [
            ("*", True, None),
            ("type=Task", True, f"{BPKM_NS}Task"),
            ("type=Task AND priority=high", True, f"{BPKM_NS}Task"),
            ("type=Task,priority=high", True, f"{BPKM_NS}Task"),
            ("tag=urgent", True, None),
            ("modified within 7d", False, None),
            ("created within 24h", False, None),
            ("body matches ^TODO", False, None),
            ("title contains draft", False, None),
            ("type=Task OR type=Note", False, None),
            ("type!=Task", False, None),
            ("{ ?iri a <urn:test:Note> }", False, None),
        ],
    )
    def test_check_filter_satisfiability_matrix(self, expr, expected_sat, expected_type):
        res = check_filter_satisfiability(expr)
        assert res.satisfiable is expected_sat
        if expected_type:
            assert res.derived_type == expected_type

    def test_filter_derived_properties_and_sparql_compilation(self):
        res = check_filter_satisfiability("type=Task AND priority=high AND tag=urgent")
        assert res.satisfiable is True
        assert res.derived_type == f"{BPKM_NS}Task"
        assert res.derived_properties[f"{BPKM_NS}priority"] == "high"
        assert res.derived_properties[f"{BPKM_NS}tags"] == ["urgent"]

        sparql_frag = compile_filter_to_sparql("type=Task AND priority=high")
        assert "Task" in sparql_frag
        assert "priority" in sparql_frag

        obj = {
            "types": [f"{BPKM_NS}Task"],
            "properties": {f"{BPKM_NS}priority": ["high"]},
        }
        assert match_object_against_filter(obj, "type=Task AND priority=high") is True
        assert match_object_against_filter(obj, "type=Task AND priority=low") is False


# ── 2. WebDAV Write Surface, Drift Modes, PROPFIND & LOCK ────────────


class TestWebDAVWriteThroughSurface:
    def setup_method(self):
        clear_mount_cache()
        clear_virtual_date_dirs()

    def test_put_create_in_satisfiable_and_blocked_in_unsatisfiable(self, tmp_path):
        store = _InMemoryGraphStore()
        vault = _vault_mount()
        store.mounts = [vault]
        provider = SemPKMDAVProvider(sync_client=store.sync_client)
        provider.set_event_store(store.event_store)
        app = _build_dav_app(provider, role="owner")

        # 1. PUT new .md into satisfiable Tasks subtree -> 201 Created
        payload = b"---\nPriority: high\n---\nComplete the milestone."
        code, hdrs, _ = _run_wsgi(app, "PUT", "/vault/Tasks/ship-it.md", payload)
        assert code == 201
        assert "etag" in hdrs

        # Object should now appear in Tasks PROPFIND and GET
        g_code, g_hdrs, g_body = _run_wsgi(app, "GET", "/vault/Tasks/ship-it.md")
        assert g_code == 200
        assert b"Complete the milestone." in g_body
        assert b"type_iri: urn:sempkm:model:basic-pkm:Task" in g_body

        # 2. PUT new .md into non-satisfiable 'Recent' (modified within 7d) -> 403 Forbidden
        code_ro, _, err_body = _run_wsgi(app, "PUT", "/vault/Views/Recent/blocked.md", b"nope")
        assert code_ro == 403
        assert b"read-only" in err_body.lower() or b"temporal" in err_body.lower()

        # 3. PUT new .md into explicitly read-only 'AllTasks' -> 403 Forbidden
        code_explicit_ro, _, _ = _run_wsgi(app, "PUT", "/vault/Views/AllTasks/blocked.md", b"nope")
        assert code_explicit_ro == 403

    def test_frontmatter_drift_modes_strict_passthrough_promote(self):
        # Unit check on diff_frontmatter_with_drift
        with pytest.raises(FrontmatterDriftError):
            diff_frontmatter_with_drift(
                {"Title": "Daily", "unexpected_key": "abc"},
                {"Title": "Daily"},
                [],
                frontmatter_mode="strict",
            )

        # passthrough -> bpkm:extraFrontmatter JSON literal
        pt_changes = diff_frontmatter_with_drift(
            {"Title": "Task", "custom_meta": 42, "mood": "focused"},
            {"Title": "Task"},
            [],
            frontmatter_mode="passthrough",
        )
        assert BPKM_EXTRA_FRONTMATTER in pt_changes
        parsed_extra = json.loads(pt_changes[BPKM_EXTRA_FRONTMATTER])
        assert parsed_extra == {"custom_meta": 42, "mood": "focused"}

        # promote -> bpkm:<camelCaseKey>
        assert to_camel_case("reading_time") == "readingTime"
        assert to_camel_case("my-custom-key") == "myCustomKey"
        pr_changes = diff_frontmatter_with_drift(
            {"Title": "Note", "reading_time": "5m", "source-url": "https://x.test"},
            {"Title": "Note"},
            [],
            frontmatter_mode="promote",
        )
        assert pr_changes[f"{BPKM_NS}readingTime"] == "5m"
        assert pr_changes[f"{BPKM_NS}sourceUrl"] == "https://x.test"

        # End-to-end WebDAV strict mode returns 422 on unknown frontmatter key
        store = _InMemoryGraphStore()
        vault = _vault_mount()
        store.mounts = [vault]
        provider = SemPKMDAVProvider(sync_client=store.sync_client)
        provider.set_event_store(store.event_store)
        app = _build_dav_app(provider, role="owner")

        # Create date folders before PUT into date subtree
        c_yr, _, _ = _run_wsgi(app, "MKCOL", "/vault/Daily/2026/")
        assert c_yr == 201
        c_mo, _, _ = _run_wsgi(app, "MKCOL", "/vault/Daily/2026/05/")
        assert c_mo == 201

        strict_payload = b"---\nTitle: Daily Log\nunknown_field: bad\n---\nHello"
        code, _, _ = _run_wsgi(app, "PUT", "/vault/Daily/2026/05/daily-log.md", strict_payload)
        assert code == 422

    def test_mkcol_date_subtree_allowed_non_date_403_and_delete_move_copy(self):
        store = _InMemoryGraphStore()
        vault = _vault_mount()
        store.mounts = [vault]
        store.add_object(
            "urn:sempkm:obj:task-1",
            [f"{BPKM_NS}Task"],
            {
                DCTERMS_TITLE: [("Alpha Task", False)],
                f"{BPKM_NS}body": [("Task body", False)],
            },
        )
        store.add_object(
            "urn:sempkm:obj:daily-1",
            [f"{BPKM_NS}DailyNote"],
            {
                DCTERMS_TITLE: [("May Entry", False)],
                "http://purl.org/dc/terms/created": [("2026-05-10T08:00:00Z", False)],
                f"{BPKM_NS}body": [("Daily body", False)],
            },
        )
        provider = SemPKMDAVProvider(sync_client=store.sync_client)
        provider.set_event_store(store.event_store)
        app = _build_dav_app(provider, role="owner")

        # MKCOL on date subtree -> 201 Created
        c_yr, _, _ = _run_wsgi(app, "MKCOL", "/vault/Daily/2027/")
        assert c_yr == 201
        c_mo, _, _ = _run_wsgi(app, "MKCOL", "/vault/Daily/2027/06/")
        assert c_mo == 201

        # MKCOL on non-date subtree -> 403 Forbidden
        c_bad, _, _ = _run_wsgi(app, "MKCOL", "/vault/Tasks/sub/")
        assert c_bad == 403

        # COPY -> 403 Forbidden
        c_copy, _, _ = _run_wsgi(
            app,
            "COPY",
            "/vault/Tasks/alpha-task.md",
            headers={"HTTP_DESTINATION": "http://localhost:4030/vault/Tasks/copy.md"},
        )
        assert c_copy == 403

        # Cross-subtree MOVE -> 403 Forbidden
        c_xmove, _, xmove_body = _run_wsgi(
            app,
            "MOVE",
            "/vault/Tasks/alpha-task.md",
            headers={"HTTP_DESTINATION": "http://localhost:4030/vault/Notes/alpha-task.md"},
        )
        assert c_xmove == 403
        assert b"cross-subtree" in xmove_body.lower()

        # Within-subtree MOVE (slug/title rename) -> 204 No Content
        c_move, _, _ = _run_wsgi(
            app,
            "MOVE",
            "/vault/Tasks/alpha-task.md",
            headers={"HTTP_DESTINATION": "http://localhost:4030/vault/Tasks/beta-task.md"},
        )
        assert c_move in (201, 204)
        g_new, _, _ = _run_wsgi(app, "GET", "/vault/Tasks/beta-task.md")
        assert g_new == 200

        # Within-subtree MOVE (date reclassification in Daily) -> 204 No Content
        c_dmove, _, _ = _run_wsgi(
            app,
            "MOVE",
            "/vault/Daily/2026/05/may-entry.md",
            headers={"HTTP_DESTINATION": "http://localhost:4030/vault/Daily/2027/06/may-entry.md"},
        )
        assert c_dmove in (201, 204)
        g_dmoved, _, _ = _run_wsgi(app, "GET", "/vault/Daily/2027/06/may-entry.md")
        assert g_dmoved == 200

        # DELETE -> 204 No Content and removes object globally
        c_del, _, _ = _run_wsgi(app, "DELETE", "/vault/Tasks/beta-task.md")
        assert c_del == 204
        g_gone, _, _ = _run_wsgi(app, "GET", "/vault/Tasks/beta-task.md")
        assert g_gone == 404

    def test_custom_sempkm_propfind_and_cross_path_lock_etag_concurrency(self):
        store = _InMemoryGraphStore()
        vault = _vault_mount()
        store.mounts = [vault]
        store.add_object(
            "urn:sempkm:obj:task-lock",
            [f"{BPKM_NS}Task"],
            {
                DCTERMS_TITLE: [("Locked Task", False)],
                f"{BPKM_NS}tags": [("urgent", False)],
                f"{BPKM_NS}body": [("Initial", False)],
            },
        )
        store.add_object(
            "urn:sempkm:obj:linker",
            [f"{BPKM_NS}Note"],
            {
                DCTERMS_TITLE: [("Linker", False)],
                DCTERMS_REFERENCES: [("urn:sempkm:obj:task-lock", True)],
            },
        )
        provider = SemPKMDAVProvider(sync_client=store.sync_client)
        provider.set_event_store(store.event_store)
        app = _build_dav_app(provider, role="owner")

        # 1. PROPFIND returns custom sempkm:* properties and displayname icon prefix
        pf_xml = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<D:propfind xmlns:D="DAV:" xmlns:S="urn:sempkm:">'
            b'<D:prop>'
            b'<D:displayname/>'
            b'<S:objectIri/><S:type/><S:tags/><S:appearsAt/>'
            b'<S:backlinkCount/><S:isBlob/><S:promotedTypes/>'
            b'</D:prop></D:propfind>'
        )
        p_code, _, p_body = _run_wsgi(
            app,
            "PROPFIND",
            "/vault/Tasks/locked-task.md",
            pf_xml,
            {"HTTP_DEPTH": "0", "CONTENT_TYPE": "application/xml"},
        )
        assert p_code == 207
        xml_str = p_body.decode("utf-8")
        assert "urn:sempkm:obj:task-lock" in xml_str
        assert "/dav/vault/Tasks/locked-task.md" in xml_str
        assert "/dav/vault/Views/AllTasks/locked-task.md" in xml_str
        assert "urgent" in xml_str
        assert ">1<" in xml_str  # backlinkCount = 1
        assert ">false<" in xml_str  # isBlob = false

        # 2. LOCK on Tasks path -> locks AllTasks path too via canonical get_ref_url
        lock_xml = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<D:lockinfo xmlns:D="DAV:">'
            b'<D:lockscope><D:exclusive/></D:lockscope>'
            b'<D:locktype><D:write/></D:locktype>'
            b'<D:owner><D:href>owner</D:href></D:owner>'
            b'</D:lockinfo>'
        )
        l_code, l_hdrs, _ = _run_wsgi(
            app,
            "LOCK",
            "/vault/Tasks/locked-task.md",
            lock_xml,
            {"CONTENT_TYPE": "application/xml"},
        )
        assert l_code == 200
        lock_tok = l_hdrs["lock-token"].strip("<>")
        assert lock_tok.startswith("opaquelocktoken:")

        # PUT to sibling path without token -> 423 Locked
        blocked_code, _, _ = _run_wsgi(
            app,
            "PUT",
            "/vault/Views/AllTasks/locked-task.md",
            b"---\nTitle: Locked Task\n---\nBypass?",
        )
        assert blocked_code == 423

        # Simulate concurrent external mutation changing the underlying object's ETag
        store.g.add((URIRef("urn:sempkm:obj:task-lock"), URIRef("http://purl.org/dc/terms/modified"), Literal("2026-05-15T19:00:00Z")))

        # PUT with the lock token after ETag drifted -> 412 Precondition Failed!
        stale_code, _, _ = _run_wsgi(
            app,
            "PUT",
            "/vault/Tasks/locked-task.md",
            b"---\nTitle: Locked Task\n---\nStale write",
            {"HTTP_IF": f"(<{lock_tok}>)"},
        )
        assert stale_code == 412

        # UNLOCK releases cleanly
        u_code, _, _ = _run_wsgi(
            app,
            "UNLOCK",
            "/vault/Tasks/locked-task.md",
            headers={"HTTP_LOCK_TOKEN": f"<{lock_tok}>"},
        )
        assert u_code == 204


# ── 3. Content-Addressed Blobs & Multi-Type Promotion ────────────────


class TestBlobStorageAndPromotion:
    def setup_method(self):
        clear_mount_cache()
        clear_virtual_date_dirs()

    def test_content_addressed_storage_and_containment(self, tmp_path):
        data = b"%PDF-1.4\nhello world\n"
        digest, size, path = store_blob(data, base_dir=tmp_path)
        assert digest == hashlib.sha256(data).hexdigest()
        assert size == len(data)
        assert path == tmp_path.resolve() / digest[:2] / digest
        assert path.is_file()
        assert blob_exists(digest, base_dir=tmp_path) is True
        assert read_blob(digest, base_dir=tmp_path) == data

        # Deduplication on second identical write
        digest2, _, path2 = store_blob(data, base_dir=tmp_path)
        assert digest2 == digest
        assert path2 == path

        # Path containment guards
        for bad in ("../../etc/passwd", "not-hex", "a" * 63, "0" * 64 + "/../x"):
            with pytest.raises(ValueError):
                get_blob_path(bad, base_dir=tmp_path)

    def test_webdav_blob_put_415_guard_and_binary_get(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_BLOBS_DIR", str(tmp_path))
        store = _InMemoryGraphStore()
        vault = _vault_mount()
        store.mounts = [vault]
        provider = SemPKMDAVProvider(sync_client=store.sync_client)
        provider.set_event_store(store.event_store)
        app = _build_dav_app(provider, role="owner")

        pdf_bytes = b"%PDF-1.7\nMock PDF payload"
        c_yr, _, _ = _run_wsgi(app, "MKCOL", "/vault/Daily/2026/")
        assert c_yr == 201
        c_mo, _, _ = _run_wsgi(app, "MKCOL", "/vault/Daily/2026/05/")
        assert c_mo == 201

        # 1. Markdown-only subtree rejects PDF with 415 Unsupported Media Type
        c_415, _, _ = _run_wsgi(
            app,
            "PUT",
            "/vault/Daily/2026/05/paper.pdf",
            pdf_bytes,
            {"CONTENT_TYPE": "application/pdf"},
        )
        assert c_415 == 415

        # 2. Blob-only subtree rejects markdown with 415
        c_md_415, _, _ = _run_wsgi(
            app,
            "PUT",
            "/vault/Attachments/md/note.md",
            b"# hi",
            {"CONTENT_TYPE": "text/markdown"},
        )
        assert c_md_415 == 415

        # 3. Blob-accepting Attachments subtree accepts PDF -> 201, bpkm:File only
        c_201, _, _ = _run_wsgi(
            app,
            "PUT",
            "/vault/Attachments/pdf/paper.pdf",
            pdf_bytes,
            {"CONTENT_TYPE": "application/pdf"},
        )
        assert c_201 == 201

        # Verify RDF triples created ONLY as bpkm:File
        file_iris = [str(s) for s in store.g.subjects(RDF.type, URIRef(BPKM_FILE))]
        assert len(file_iris) == 1
        blob_iri = file_iris[0]
        assert list(store.g.objects(URIRef(blob_iri), RDF.type)) == [URIRef(BPKM_FILE)]
        assert str(next(store.g.objects(URIRef(blob_iri), URIRef(NFO_FILE_NAME)))) == "paper.pdf"
        assert str(next(store.g.objects(URIRef(blob_iri), URIRef(DCTERMS_FORMAT)))) == "application/pdf"
        expected_hash = hashlib.sha256(pdf_bytes).hexdigest()
        assert str(next(store.g.objects(URIRef(blob_iri), URIRef(NFO_HAS_HASH)))) == expected_hash
        assert str(next(store.g.objects(URIRef(blob_iri), URIRef(BPKM_BLOB_REF)))) == expected_hash

        # GET via WebDAV returns raw binary bytes
        g_code, g_hdrs, g_body = _run_wsgi(app, "GET", "/vault/Attachments/pdf/paper.pdf")
        assert g_code == 200
        assert g_body == pdf_bytes
        assert "application/pdf" in g_hdrs.get("content-type", "")

    @pytest.mark.asyncio
    async def test_blob_promote_demote_and_download_endpoints(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_BLOBS_DIR", str(tmp_path))
        store = _InMemoryGraphStore()
        raw = b"\x89PNG\r\n\x1a\nfake-png"
        digest, size, _ = store_blob(raw, base_dir=tmp_path)
        blob_iri = "urn:sempkm:obj:blob-1"
        store.add_object(
            blob_iri,
            [BPKM_FILE],
            {
                DCTERMS_TITLE: [("diagram.png", False)],
                NFO_FILE_NAME: [("diagram.png", False)],
                DCTERMS_FORMAT: [("image/png", False)],
                NFO_FILE_SIZE: [(str(size), False)],
                NFO_HAS_HASH: [(digest, False)],
                BPKM_BLOB_REF: [(digest, False)],
            },
        )
        owner = _make_user("owner")

        # Promote to ResearchArticle -> adds type, preserves bpkm:File
        promo_resp = await promote_blob(
            iri=blob_iri,
            body=BlobPromoteRequest(type_iri="ResearchArticle"),
            user=owner,
            client=store.async_client,
            event_store=store.event_store,
        )
        promo_data = json.loads(promo_resp.body.decode())
        assert BPKM_FILE in promo_data["types"]
        assert f"{BPKM_NS}ResearchArticle" in promo_data["types"]
        assert promo_data["promoted_types"] == [f"{BPKM_NS}ResearchArticle"]

        # Demoting bpkm:File itself is rejected with 400
        with pytest.raises(HTTPException) as exc:
            await demote_blob(
                iri=blob_iri,
                body=BlobPromoteRequest(type_iri=BPKM_FILE),
                user=owner,
                client=store.async_client,
                event_store=store.event_store,
            )
        assert exc.value.status_code == 400

        # Demoting ResearchArticle succeeds and keeps bpkm:File
        demo_resp = await demote_blob(
            iri=blob_iri,
            body=BlobPromoteRequest(type_iri="ResearchArticle"),
            user=owner,
            client=store.async_client,
            event_store=store.event_store,
        )
        demo_data = json.loads(demo_resp.body.decode())
        assert demo_data["types"] == [BPKM_FILE]
        assert demo_data["promoted_types"] == []

        # Download endpoint streams exact bytes
        dl_resp = await download_blob(iri=blob_iri, user=owner, client=store.async_client)
        assert dl_resp.body == raw
        assert dl_resp.media_type == "image/png"


# ── 4. Wiki-Link Sync, Late Reconciliation & Rename Propagation ──────


class TestWikilinkSyncAndRename:
    def test_extract_wikilinks_and_embeds_ignores_code_and_dedups(self):
        md = (
            "See [[Alpha]], [[Alpha|A]], [[Beta#Section]], and ![[chart.png]] plus ![[Summary]].\n"
            "```markdown\n"
            "Ignore [[CodeLink]] and ![[code.png]]\n"
            "```\n"
            "Again [[Alpha]]."
        )
        links, embeds = extract_wikilinks_and_embeds(md)
        assert links == ["Alpha", "Beta"]
        assert embeds == ["chart.png", "Summary"]

    @pytest.mark.asyncio
    async def test_reconcile_links_embeds_late_reconcile_and_rename_propagation(self):
        store = _InMemoryGraphStore()
        src_iri = "urn:sempkm:obj:note-src"
        alpha_iri = "urn:sempkm:obj:alpha"
        img_iri = "urn:sempkm:obj:img-1"
        sub_note_iri = "urn:sempkm:obj:sub-note"

        store.add_object(src_iri, [f"{BPKM_NS}Note"], {
            DCTERMS_TITLE: [("Source Note", False)],
            f"{BPKM_NS}body": [("Initial", False)],
        })
        store.add_object(alpha_iri, [f"{BPKM_NS}Note"], {
            DCTERMS_TITLE: [("Alpha", False)],
        })
        store.add_object(img_iri, [BPKM_FILE], {
            DCTERMS_TITLE: [("chart.png", False)],
            NFO_FILE_NAME: [("chart.png", False)],
            DCTERMS_FORMAT: [("image/png", False)],
        })
        store.add_object(sub_note_iri, [f"{BPKM_NS}Note"], {
            DCTERMS_TITLE: [("EmbeddedNote", False)],
        })

        body1 = "Link to [[Alpha]], [[FutureNote]], ![[chart.png]], ![[EmbeddedNote]]."
        store.g.set((URIRef(src_iri), URIRef(f"{BPKM_NS}body"), Literal(body1)))

        summary = await reconcile_body_links_async(
            source_iri=src_iri,
            body=body1,
            client=store.async_client,
            event_store=store.event_store,
        )
        assert summary["references_added"] == 1
        assert summary["embeds_added"] == 2
        assert summary["unresolved_refs"] == ["FutureNote"]

        assert (URIRef(src_iri), URIRef(DCTERMS_REFERENCES), URIRef(alpha_iri)) in store.g
        assert (URIRef(src_iri), URIRef(FOAF_DEPICTION), URIRef(img_iri)) in store.g
        assert (URIRef(src_iri), URIRef(BPKM_EMBEDS), URIRef(sub_note_iri)) in store.g
        assert (URIRef(src_iri), URIRef(BPKM_UNRESOLVED_REF), Literal("FutureNote")) in store.g

        # Late reconciliation when FutureNote is created
        future_iri = "urn:sempkm:obj:future"
        store.add_object(future_iri, [f"{BPKM_NS}Note"], {DCTERMS_TITLE: [("FutureNote", False)]})
        reconciled_count = await reconcile_unresolved_refs_for_new_object_async(
            new_iri=future_iri,
            titles=["FutureNote"],
            client=store.async_client,
            event_store=store.event_store,
        )
        assert reconciled_count == 1
        assert (URIRef(src_iri), URIRef(DCTERMS_REFERENCES), URIRef(future_iri)) in store.g
        assert (URIRef(src_iri), URIRef(BPKM_UNRESOLVED_REF), Literal("FutureNote")) not in store.g

        # Rename propagation: Alpha -> Alpha Prime
        body_with_alias = "See [[Alpha]] and [[Alpha|my alias]] and ```\n[[Alpha]]\n```."
        store.g.set((URIRef(src_iri), URIRef(f"{BPKM_NS}body"), Literal(body_with_alias)))

        updated_iris = await propagate_title_rename_async(
            target_iri=alpha_iri,
            old_title="Alpha",
            new_title="Alpha Prime",
            client=store.async_client,
            event_store=store.event_store,
        )
        assert updated_iris == [src_iri]
        new_body_stored = str(next(store.g.objects(URIRef(src_iri), URIRef(f"{BPKM_NS}body"))))
        assert "[[Alpha Prime]]" in new_body_stored
        assert "[[Alpha Prime|my alias]]" in new_body_stored
        assert "```\n[[Alpha]]\n```" in new_body_stored
        assert any("auto: title rename" in d for c in store.commits for d in c["descriptions"])


# ── 5. Live Preview & VFS Inspector Endpoints ────────────────────────


class TestPreviewAndInspector:
    @pytest.mark.asyncio
    async def test_preview_subtree_endpoint(self):
        store = _InMemoryGraphStore()
        store.add_object("urn:sempkm:obj:t1", [f"{BPKM_NS}Task"], {
            DCTERMS_TITLE: [("Same Name", False)],
            f"{BPKM_NS}priority": [("high", False)],
        })
        store.add_object("urn:sempkm:obj:t2", [f"{BPKM_NS}Task"], {
            DCTERMS_TITLE: [("Same Name", False)],
            f"{BPKM_NS}priority": [("low", False)],
        })
        owner = _make_user("owner")

        req = SubtreePreviewRequest(
            subtree=SubtreeSpecRequest(name="Tasks", path_pattern="/Tasks/", filter="type=Task", default_type="Task"),
            other_subtrees=[
                SubtreeSpecRequest(name="High", path_pattern="/High/", filter="type=Task AND priority=high"),
            ],
        )
        resp = await preview_subtree(body=req, user=owner, client=store.async_client)
        data = json.loads(resp.body.decode())
        assert data["satisfiable"] is True
        assert data["total_matches"] == 2
        assert len(data["sample_matches"]) == 2
        assert data["overlaps"] == [{"subtree_name": "High", "overlap_count": 1}]
        assert len(data["slug_collisions"]) == 1
        assert data["slug_collisions"][0]["count"] == 2

    @pytest.mark.asyncio
    async def test_vfs_inspector_api_and_multi_path_appears_at(self):
        store = _InMemoryGraphStore()
        vault = _vault_mount()
        store.mounts = [vault]
        task_iri = "urn:sempkm:obj:multi-task"
        store.add_object(task_iri, [f"{BPKM_NS}Task"], {
            DCTERMS_TITLE: [("Deploy v3", False)],
            f"{BPKM_NS}tags": [("release", False)],
        })
        owner = _make_user("owner")

        resp = await vfs_inspector_api(iri=task_iri, user=owner, client=store.async_client)
        data = json.loads(resp.body.decode())
        assert data["iri"] == task_iri
        assert data["label"] == "Deploy v3"
        paths = [entry["vfs_path"] for entry in data["appears_at"]]
        assert "/dav/vault/Tasks/deploy-v3.md" in paths
        assert "/dav/vault/Views/AllTasks/deploy-v3.md" in paths


# ── 6. Gate 2 Security & Edge-Case Regressions ───────────────────────


def _build_vfs_test_client(user: User, store: _InMemoryGraphStore) -> TestClient:
    app = FastAPI()
    app.include_router(mount_api_router)
    app.include_router(vfs_browser_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_user_or_api] = lambda: user
    app.dependency_overrides[get_triplestore_client] = lambda: store.async_client
    app.dependency_overrides[get_event_store] = lambda: store.event_store
    return TestClient(app)


class TestSecurityAndEdgeCaseRegressions:
    def test_sparql_injection_rejected_on_blob_endpoints(self):
        store = _InMemoryGraphStore()
        owner = _make_user("owner")
        tc = _build_vfs_test_client(owner, store)

        injection = "urn:sempkm:obj:x> ?p ?o . } UNION { ?s ?p ?o"
        encoded_iri = quote(injection, safe="")

        resp_dl = tc.get(f"/api/vfs/blobs/{encoded_iri}/download")
        assert resp_dl.status_code == 400
        assert store.async_client.query.call_count == 0

        resp_promote = tc.post(
            f"/api/vfs/blobs/{encoded_iri}/promote",
            json={"type_iri": "ResearchArticle"},
        )
        assert resp_promote.status_code == 400
        assert store.async_client.query.call_count == 0

        resp_demote = tc.post(
            f"/api/vfs/blobs/{encoded_iri}/demote",
            json={"type_iri": "ResearchArticle"},
        )
        assert resp_demote.status_code == 400
        assert store.async_client.query.call_count == 0

    @pytest.mark.asyncio
    async def test_get_object_types_async_rejects_unsafe_iri(self):
        store = _InMemoryGraphStore()
        with pytest.raises(ValueError):
            await get_object_types_async(
                store.async_client, "urn:sempkm:obj:bad> a ?t . } UNION { ?s"
            )
        assert store.async_client.query.call_count == 0

    def test_decode_obj_ref_url_rejects_injection_payload(self):
        valid_iri = "urn:sempkm:obj:note-1"
        assert decode_obj_ref_url(encode_obj_ref_url(valid_iri)) == valid_iri

        malicious_url = encode_obj_ref_url("urn:sempkm:obj:x> . } UNION { ?s ?p ?o")
        assert decode_obj_ref_url(malicious_url) is None

        bad_scheme_url = encode_obj_ref_url("javascript:alert(1)")
        assert decode_obj_ref_url(bad_scheme_url) is None

        store = _InMemoryGraphStore()
        provider = SemPKMDAVProvider(sync_client=store.sync_client)
        res = provider.get_resource_inst(malicious_url, {"wsgidav.provider": provider})
        assert not isinstance(res, MountedResourceFile)
        for call in store.sync_client.query.call_args_list:
            assert "UNION" not in call.args[0]
            assert "urn:sempkm:obj:x" not in call.args[0]

    def test_compile_filter_and_satisfiability_reject_sparql_injection(self):
        with pytest.raises(ValueError):
            compile_filter_to_sparql("type=Task> . } UNION { ...")

        with pytest.raises(ValueError):
            compile_filter_to_sparql("type=Task> .")

        with pytest.raises(ValueError):
            compile_filter_to_sparql("type=Task whitespace")

        with pytest.raises(ValueError):
            compile_filter_to_sparql("{ ?iri a <urn:test:Note> }")

        # Even when allow_raw_sparql=True, unbalanced braces or mutating keywords are rejected
        with pytest.raises(ValueError):
            compile_filter_to_sparql("} UNION { ?iri a <urn:test:Note>", allow_raw_sparql=True)

        with pytest.raises(ValueError):
            compile_filter_to_sparql(
                "{ ?iri a <urn:test:Note> } DROP GRAPH <urn:sempkm:current>",
                allow_raw_sparql=True,
            )

        with pytest.raises(ValueError):
            check_filter_satisfiability("type=Task> .")

        with pytest.raises(ValueError):
            check_filter_satisfiability("type=Task whitespace")

    def test_guest_rejected_with_403_on_preview_subtree_endpoints(self):
        store = _InMemoryGraphStore()
        guest = _make_user("guest")
        tc_guest = _build_vfs_test_client(guest, store)

        resp_api = tc_guest.post(
            "/api/vfs/mounts/preview-subtree",
            json={
                "subtree": {
                    "name": "Tasks",
                    "path_pattern": "/Tasks/",
                    "filter": "type=Task",
                }
            },
        )
        assert resp_api.status_code == 403

        resp_browser = tc_guest.post(
            "/browser/vfs/mount-config/preview-subtree",
            data={
                "name": "Tasks",
                "path_pattern": "/Tasks/",
                "filter_expr": "type=Task",
            },
        )
        assert resp_browser.status_code == 403

        # Member is permitted and invalid filter returns 400 instead of injecting SPARQL
        member = _make_user("member")
        tc_member = _build_vfs_test_client(member, store)
        resp_ok = tc_member.post(
            "/api/vfs/mounts/preview-subtree",
            json={
                "subtree": {
                    "name": "Tasks",
                    "path_pattern": "/Tasks/",
                    "filter": "type=Task",
                }
            },
        )
        assert resp_ok.status_code == 200

        resp_inj = tc_member.post(
            "/api/vfs/mounts/preview-subtree",
            json={
                "subtree": {
                    "name": "Inject",
                    "path_pattern": "/Inject/",
                    "filter": "type=Task> . } UNION { ...",
                }
            },
        )
        assert resp_inj.status_code == 400

    def test_wikilink_sync_ignores_escaped_and_inline_code_links(self):
        md = (
            "Real [[Alpha]] and ![[real.png]].\n"
            r"Escaped \[[EscapedLink]] and \![[escaped-embed.png]] and !\[[escaped-embed2.png]]."
            "\n"
            "Inline code `[[InlineLink]]` and `![[inline.png]]` and ``[[DoubleTick]]``.\n"
        )
        links, embeds = extract_wikilinks_and_embeds(md)
        assert links == ["Alpha"]
        assert embeds == ["real.png"]

        rewritten = rewrite_wikilinks_for_rename(
            "See [[Alpha]], [[Alpha|alias]], ![[Alpha]], "
            r"\[[Alpha]], \![[Alpha]], !\[[Alpha]], "
            "`[[Alpha]]`, `![[Alpha]]`, and ``[[Alpha]]``.",
            "Alpha",
            "Alpha Prime",
        )
        assert "See [[Alpha Prime]], [[Alpha Prime|alias]], ![[Alpha Prime]]," in rewritten
        assert r"\[[Alpha]]" in rewritten
        assert r"\![[Alpha]]" in rewritten
        assert r"!\[[Alpha]]" in rewritten
        assert "`[[Alpha]]`" in rewritten
        assert "`![[Alpha]]`" in rewritten
        assert "``[[Alpha]]``" in rewritten

    @pytest.mark.asyncio
    async def test_reconcile_unresolved_refs_returns_zero_when_no_query_client(self):
        store_without_query = MagicMock(spec=[])
        res = await reconcile_unresolved_refs_for_new_object_async(
            new_iri="urn:sempkm:obj:new",
            titles=["Alpha"],
            client=None,
            event_store=store_without_query,
        )
        assert res == 0
