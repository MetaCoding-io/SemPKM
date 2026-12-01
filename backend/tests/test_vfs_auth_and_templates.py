"""Unit & integration tests for VFS WebDAV write auth, read-only mounts,
system projection guards (#23), and pluggable/template mount strategies (#19).
"""

from __future__ import annotations

import hashlib
import io
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
import wsgidav.dav_provider  # noqa: F401 — avoid wsgidav circular import
from wsgidav.dav_error import DAVError, HTTP_FORBIDDEN
from wsgidav.wsgidav_app import WsgiDAVApp

from app.auth.models import User
from app.vfs.auth import check_webdav_write_permission
from app.vfs.collections import ModelCollection, RootCollection, TypeCollection
from app.vfs.mount_collections import (
    MountRootCollection,
    StrategyFolderCollection,
    TemplateFolderCollection,
)
from app.vfs.mount_resource import MountedResourceFile
from app.vfs.mount_router import (
    MountCreateRequest,
    MountPreviewRequest,
    MountUpdateRequest,
    create_mount,
    delete_mount,
    get_mount_tree,
    list_mounts,
    list_strategies,
    preview_mount,
    update_mount,
)
from app.vfs.mount_service import MountDefinition, SyncMountService
from app.vfs.provider import SemPKMDAVProvider
from app.vfs.resources import ResourceFile
from app.vfs.router import vfs_file_save
from app.vfs.template_strategy import (
    STRATEGY_REGISTRY,
    build_template_tree,
    expand_template_for_object,
    get_registered_strategy,
    list_registered_strategies,
    parse_strategy_and_template,
    register_strategy,
    sanitize_path_segment,
    validate_path_template,
    validate_request_path_segments,
)


# ── Helpers ──────────────────────────────────────────────────────────

def _make_user(role: str = "member", user_id: str | None = None) -> User:
    uid = uuid.UUID(user_id or "11111111-1111-1111-1111-111111111111")
    return User(id=uid, email=f"{role}@example.com", display_name=role.title(), role=role)


def _make_mount(**overrides) -> MountDefinition:
    defaults = dict(
        id="m-1111-2222",
        name="Test Mount",
        path="test-mount",
        strategy="flat",
        created_by="urn:sempkm:user:11111111-1111-1111-1111-111111111111",
        visibility="shared",
        created_at="2026-01-01T00:00:00Z",
    )
    defaults.update(overrides)
    return MountDefinition(**defaults)


def _make_sync_client_for_template(
    mount: MountDefinition,
    object_bindings: list[dict],
    prop_bindings: list[dict] | None = None,
    shape_bindings: list[dict] | None = None,
):
    client = MagicMock()

    def _query(sparql: str):
        if "urn:sempkm:mounts" in sparql and f'"{mount.path}"' in sparql:
            b = {
                "mount": {"value": f"urn:sempkm:mount:{mount.id}"},
                "name": {"value": mount.name},
                "strategy": {"value": mount.strategy},
                "createdBy": {"value": mount.created_by},
                "visibility": {"value": mount.visibility},
                "readOnly": {"value": "true" if mount.read_only else "false"},
            }
            if mount.path_template:
                b["pathTemplate"] = {"value": mount.path_template}
            if mount.date_property:
                b["dateProp"] = {"value": mount.date_property}
            if mount.group_by_property:
                b["groupByProp"] = {"value": mount.group_by_property}
            return {"results": {"bindings": [b]}}
        if "sh:property" in sparql and "propName" in sparql:
            return {"results": {"bindings": shape_bindings or []}}
        if "VALUES ?iri" in sparql and "?oLabel" in sparql:
            return {"results": {"bindings": prop_bindings or []}}
        if "SELECT DISTINCT ?iri ?label ?typeIri" in sparql:
            return {"results": {"bindings": object_bindings}}
        if "SELECT ?p ?o FROM" in sparql:
            return {
                "results": {
                    "bindings": [
                        {
                            "p": {"value": "http://purl.org/dc/terms/title"},
                            "o": {"type": "literal", "value": "My First Note"},
                        },
                        {
                            "p": {"value": "urn:sempkm:model:basic-pkm:body"},
                            "o": {"type": "literal", "value": "Hello world"},
                        },
                    ]
                }
            }
        if "SELECT ?path ?name ?datatype" in sparql:
            return {
                "results": {
                    "bindings": [
                        {
                            "path": {"value": "http://purl.org/dc/terms/title"},
                            "name": {"value": "Title"},
                            "maxCount": {"value": "1"},
                        },
                        {
                            "path": {"value": "urn:sempkm:model:basic-pkm:body"},
                            "name": {"value": "Body"},
                            "maxCount": {"value": "1"},
                        },
                    ]
                }
            }
        return {"results": {"bindings": []}}

    client.query.side_effect = _query
    return client


# ── GH #23: WebDAV Write Auth & Read-Only Guards ─────────────────────


class TestWebDAVWriteAuthorization:
    """Verify role + token scope + read_only guards in check_webdav_write_permission."""

    def test_guest_role_rejected_with_403(self):
        env = {"sempkm.user_role": "guest", "sempkm.token_scopes": {"*"}}
        with pytest.raises(DAVError) as exc:
            check_webdav_write_permission(env)
        assert exc.value.value == HTTP_FORBIDDEN

    def test_anonymous_missing_role_rejected_with_403(self):
        with pytest.raises(DAVError) as exc:
            check_webdav_write_permission({})
        assert exc.value.value == HTTP_FORBIDDEN

    def test_read_only_token_scope_rejected_with_403(self):
        for ro_scope in ({"objects:read"}, {"sparql:read"}, {"objects:read", "sparql:read"}, set()):
            env = {"sempkm.user_role": "member", "sempkm.token_scopes": ro_scope}
            with pytest.raises(DAVError) as exc:
                check_webdav_write_permission(env)
            assert exc.value.value == HTTP_FORBIDDEN

    def test_member_and_owner_with_write_scopes_allowed(self):
        for role in ("member", "owner"):
            for scope in ({"*"}, {"objects:write"}, {"commands:execute"}):
                env = {"sempkm.user_role": role, "sempkm.token_scopes": scope}
                check_webdav_write_permission(env)

    def test_read_only_mount_rejects_even_owner_with_403(self):
        env = {"sempkm.user_role": "owner", "sempkm.token_scopes": {"*"}}
        with pytest.raises(DAVError) as exc:
            check_webdav_write_permission(env, read_only_mount=True)
        assert exc.value.value == HTTP_FORBIDDEN

    def test_system_projection_rejects_even_owner_with_403(self):
        env = {"sempkm.user_role": "owner", "sempkm.token_scopes": {"*"}}
        with pytest.raises(DAVError) as exc:
            check_webdav_write_permission(env, projection_reason="Read-only system projection")
        assert exc.value.value == HTTP_FORBIDDEN


class TestResourceAndCollectionGuards:
    """Verify ResourceFile, MountedResourceFile, and collections enforce #23."""

    @staticmethod
    def _env(**extra) -> dict:
        env = {"wsgidav.provider": MagicMock()}
        env.update(extra)
        return env

    def test_resource_file_put_rejects_guest_and_readonly_token(self):
        client = MagicMock()
        for env in (
            self._env(**{"sempkm.user_id": "g1", "sempkm.user_role": "guest", "sempkm.token_scopes": {"*"}}),
            self._env(**{"sempkm.user_id": "m1", "sempkm.user_role": "member", "sempkm.token_scopes": {"objects:read"}}),
        ):
            rf = ResourceFile("/basic-pkm/Note/n.md", env, client, "basic-pkm", "Note", "n.md")
            with pytest.raises(DAVError) as exc:
                rf.begin_write()
            assert exc.value.value == HTTP_FORBIDDEN

    def test_resource_file_put_allows_member_and_owner(self):
        client = MagicMock()
        for role in ("member", "owner"):
            env = self._env(**{"sempkm.user_id": "u1", "sempkm.user_role": role, "sempkm.token_scopes": {"*"}})
            rf = ResourceFile("/basic-pkm/Note/n.md", env, client, "basic-pkm", "Note", "n.md")
            buf = rf.begin_write()
            assert isinstance(buf, io.BytesIO)

    def test_mounted_resource_file_readonly_mount_rejects_put(self):
        client = MagicMock()
        env = self._env(**{"sempkm.user_id": "u1", "sempkm.user_role": "owner", "sempkm.token_scopes": {"*"}})
        mrf = MountedResourceFile(
            "/ro-mount/n.md",
            env,
            client,
            object_iri="urn:test:1",
            object_label="N",
            type_iri="urn:test:Note",
            read_only=True,
        )
        with pytest.raises(DAVError) as exc:
            mrf.begin_write()
        assert exc.value.value == HTTP_FORBIDDEN

    def test_mounted_resource_file_writable_mount_rejects_guest_allows_member(self):
        client = MagicMock()
        guest_env = self._env(**{"sempkm.user_id": "g1", "sempkm.user_role": "guest", "sempkm.token_scopes": {"*"}})
        mrf_guest = MountedResourceFile(
            "/rw-mount/n.md", guest_env, client, "urn:test:1", "N", "urn:test:Note", read_only=False
        )
        with pytest.raises(DAVError) as exc:
            mrf_guest.begin_write()
        assert exc.value.value == HTTP_FORBIDDEN

        member_env = self._env(**{"sempkm.user_id": "m1", "sempkm.user_role": "member", "sempkm.token_scopes": {"objects:write"}})
        mrf_member = MountedResourceFile(
            "/rw-mount/n.md", member_env, client, "urn:test:1", "N", "urn:test:Note", read_only=False
        )
        assert isinstance(mrf_member.begin_write(), io.BytesIO)

    @pytest.mark.parametrize(
        "collection_factory",
        [
            lambda env, client: RootCollection("/", env, client),
            lambda env, client: ModelCollection("/basic-pkm", env, client, "basic-pkm"),
            lambda env, client: TypeCollection("/basic-pkm/Note", env, client, "basic-pkm", "Note"),
            lambda env, client: MountRootCollection("/m", env, client, _make_mount(read_only=True)),
            lambda env, client: StrategyFolderCollection("/m/Note", env, client, _make_mount(read_only=True), "Note"),
            lambda env, client: TemplateFolderCollection("/m/Note", env, client, _make_mount(strategy="template", path_template="{type}/{slug}.md", read_only=True), ("Note",)),
        ],
    )
    def test_collections_block_create_mkcol_delete_move_copy_with_403(self, collection_factory):
        env = self._env(**{"sempkm.user_id": "u1", "sempkm.user_role": "owner", "sempkm.token_scopes": {"*"}})
        col = collection_factory(env, MagicMock())
        for fn in (
            lambda: col.create_empty_resource("new.md"),
            lambda: col.create_collection("newdir"),
            lambda: col.handle_delete(),
            lambda: col.handle_move("/dest"),
            lambda: col.handle_copy("/dest"),
        ):
            with pytest.raises(DAVError) as exc:
                fn()
            assert exc.value.value == HTTP_FORBIDDEN

    def test_provider_rejects_traversal_paths(self):
        provider = SemPKMDAVProvider(MagicMock())
        env = {"sempkm.user_role": "owner"}
        for bad_path in ("/../etc/passwd", "/mount/../other", "/mount/sub\\file.md", "/mount/\x00bad"):
            with pytest.raises(DAVError) as exc:
                provider.get_resource_inst(bad_path, env)
            assert exc.value.value == HTTP_FORBIDDEN

    @pytest.mark.asyncio
    async def test_api_vfs_file_put_rejects_guest_with_403(self):
        guest = _make_user("guest")
        req = MagicMock()
        req.json = AsyncMock(return_value={"content": "---\nobject_iri: urn:test:1\n---\nhi"})
        with pytest.raises(HTTPException) as exc:
            await vfs_file_save(
                request=req,
                path="basic-pkm/Note/n.md",
                user=guest,
                client=MagicMock(),
                event_store=MagicMock(),
            )
        assert exc.value.status_code == 403


class TestWsgiDAVEndToEndDispatch:
    """Exercise full WsgiDAVApp HTTP PUT/DELETE/MKCOL/MOVE handling."""

    def _run_wsgi(self, app: WsgiDAVApp, method: str, path: str, body: bytes = b"", extra_headers: dict | None = None):
        status_holder: list[str] = []

        def start_response(status, headers, exc_info=None):
            status_holder.append(status)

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
        if extra_headers:
            environ.update(extra_headers)

        chunks = list(app(environ, start_response))
        code = int(status_holder[0].split(" ", 1)[0])
        return code, b"".join(chunks)

    def _build_dav_app(self, provider: SemPKMDAVProvider, role: str, token_scopes: set[str]):
        from wsgidav.dc.base_dc import BaseDomainController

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

        class _InjectEnvMiddleware:
            def __init__(self, inner):
                self.inner = inner

            def __call__(self, environ, start_response):
                environ["sempkm.user_id"] = "u-1"
                environ["sempkm.user_role"] = role
                environ["sempkm.token_scopes"] = token_scopes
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
        return _InjectEnvMiddleware(dav_app)

    def test_wsgidav_put_delete_mkcol_move_matrix(self):
        mount = _make_mount(
            id="tpl-1",
            path="notes-tpl",
            strategy="template",
            path_template="{type}/{year}/{slug}.md",
            read_only=False,
        )
        bindings = [
            {
                "iri": {"value": "urn:test:note-1"},
                "label": {"value": "My First Note"},
                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                "created": {"value": "2026-04-10T12:00:00Z"},
            }
        ]
        sync_client = _make_sync_client_for_template(mount, bindings)
        provider = SemPKMDAVProvider(sync_client=sync_client)
        event_store = MagicMock()
        provider.set_event_store(event_store)

        # 1. Guest PUT -> 403 Forbidden
        guest_app = self._build_dav_app(provider, "guest", {"*"})
        code, _ = self._run_wsgi(guest_app, "PUT", "/notes-tpl/Note/2026/my-first-note.md", b"updated")
        assert code == 403

        # 2. Read-only token PUT -> 403 Forbidden
        ro_token_app = self._build_dav_app(provider, "member", {"objects:read"})
        code, _ = self._run_wsgi(ro_token_app, "PUT", "/notes-tpl/Note/2026/my-first-note.md", b"updated")
        assert code == 403

        # 3. Member with write scope PUT -> 204 No Content & commits via write path
        member_app = self._build_dav_app(provider, "member", {"*"})
        with patch("app.vfs.write.write_body_via_event_store") as mock_write_body, \
             patch("app.vfs.write.write_properties_via_event_store") as mock_write_props:
            payload = b"---\nTitle: Updated Title\n---\nUpdated body text"
            code, resp_body = self._run_wsgi(member_app, "PUT", "/notes-tpl/Note/2026/my-first-note.md", payload)
            assert code == 204, resp_body.decode("utf-8", errors="replace")
            mock_write_props.assert_called_once()
            mock_write_body.assert_called_once()

        # 4. DELETE, MKCOL, MOVE on template mount -> 403 Forbidden even for owner
        owner_app = self._build_dav_app(provider, "owner", {"*"})
        del_code, _ = self._run_wsgi(owner_app, "DELETE", "/notes-tpl/Note/2026/my-first-note.md")
        assert del_code == 403
        mkcol_code, _ = self._run_wsgi(owner_app, "MKCOL", "/notes-tpl/Note/2026/new-folder")
        assert mkcol_code == 403
        move_code, _ = self._run_wsgi(
            owner_app,
            "MOVE",
            "/notes-tpl/Note/2026/my-first-note.md",
            extra_headers={"HTTP_DESTINATION": "http://localhost:4030/notes-tpl/Note/2026/renamed.md"},
        )
        assert move_code == 403

        # 5. Read-only mount PUT -> 403 Forbidden even for owner
        mount.read_only = True
        code, _ = self._run_wsgi(owner_app, "PUT", "/notes-tpl/Note/2026/my-first-note.md", b"blocked")
        assert code == 403


# ── GH #19: Pluggable & Template-Driven Mount Strategies ──────────────


class TestPluggableStrategyRegistry:
    """Verify pluggable registry preserves 5 enum strategies and allows new ones."""

    def test_builtin_strategies_registered(self):
        names = {s.name for s in list_registered_strategies()}
        assert {"flat", "by-type", "by-date", "by-tag", "by-property", "template"}.issubset(names)

    def test_register_custom_plugin_strategy(self):
        try:
            desc = register_strategy("custom-test-plugin", "Plugin test strategy", allow_in_chain=False)
            assert desc.name == "custom-test-plugin"
            assert get_registered_strategy("custom-test-plugin") is desc
            # Validation accepts the newly registered plugin strategy
            norm_s, _ = parse_strategy_and_template("custom-test-plugin")
            assert norm_s == "custom-test-plugin"
        finally:
            STRATEGY_REGISTRY.pop("custom-test-plugin", None)

    def test_backward_compatible_five_enum_strategies_and_chains(self):
        for s in ("flat", "by-type", "by-date", "by-tag", "by-property"):
            norm_s, norm_t = parse_strategy_and_template(s)
            assert norm_s == s
            assert norm_t is None
        norm_c, _ = parse_strategy_and_template("by-type|by-tag|by-date")
        assert norm_c == "by-type|by-tag|by-date"


class TestPathTemplateSanitization:
    """Verify template validation and runtime segment path-traversal sanitization."""

    @pytest.mark.parametrize(
        "bad_template",
        [
            "",
            "   ",
            "../etc/passwd.md",
            "{type}/../{slug}.md",
            "{type}/..",
            "/etc/passwd.md",
            "C:/windows/{slug}.md",
            "folder\\{slug}.md",
            "{type}/\x00{slug}.md",
            "{type}/%00{slug}.md",
            "{type}//{slug}.md",
            "{type}/",
            "{unknown_var}/{slug}.md",
            "{}/{slug}.md",
            "{unclosed/{slug}.md",
            "unopened}/{slug}.md",
            "{type}/{property:bad name}/{slug}.md",
            "{type}/.hidden/{slug}.md",
            "{type}/{slug}.txt",
            "{type}/bad*char.md",
        ],
    )
    def test_rejects_unsafe_or_invalid_templates(self, bad_template: str):
        with pytest.raises(ValueError):
            validate_path_template(bad_template)

    def test_accepts_valid_templates_and_normalizes_extension(self):
        assert validate_path_template("{type}/{year}/{slug}.md") == "{type}/{year}/{slug}.md"
        assert validate_path_template("{property:status}/{label}.md") == "{property:status}/{label}.md"
        assert validate_path_template("{type}/{slug}") == "{type}/{slug}.md"

    def test_runtime_segment_sanitization_neutralizes_traversal(self):
        assert sanitize_path_segment("../../etc/passwd") == "etc-passwd"
        assert sanitize_path_segment("..") == "_uncategorized"
        assert sanitize_path_segment(".") == "_uncategorized"
        assert sanitize_path_segment("foo\x00/bar\\baz") == "foo-bar-baz"
        assert sanitize_path_segment(".hidden-dot") == "hidden-dot"

    def test_request_path_segment_guard(self):
        assert validate_request_path_segments(["mount", "Note", "2026", "file.md"]) is True
        assert validate_request_path_segments(["mount", "..", "secret"]) is False
        assert validate_request_path_segments(["mount", "a\x00b"]) is False
        assert validate_request_path_segments(["mount", "a\\b"]) is False


class TestTemplateProjectionAndResolution:
    """Verify template expansion, collision dedup, and tree resolution."""

    def test_type_year_slug_expansion(self):
        bindings = [
            {
                "iri": {"value": "urn:test:n1"},
                "label": {"value": "Architecture Overview"},
                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                "created": {"value": "2026-03-15T09:30:00Z"},
            },
            {
                "iri": {"value": "urn:test:n2"},
                "label": {"value": "Undated Project"},
                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Project"},
            },
        ]
        tree = build_template_tree("{type}/{year}/{slug}.md", bindings)
        assert tree.get_member_names(()) == ["Note", "Project"]
        assert tree.get_member_names(("Note",)) == ["2026"]
        assert tree.get_member_names(("Note", "2026")) == ["architecture-overview.md"]
        assert tree.get_file(("Note", "2026", "architecture-overview.md"))["iri"] == "urn:test:n1"
        assert tree.get_file(("Project", "undated", "undated-project.md"))["iri"] == "urn:test:n2"

    def test_property_status_label_and_traversal_value_sanitized(self):
        bindings = [
            {
                "iri": {"value": "urn:test:t1"},
                "label": {"value": "Ship / Deploy"},
                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Task"},
            },
            {
                "iri": {"value": "urn:test:t2"},
                "label": {"value": "Evil Task"},
                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Task"},
            },
            {
                "iri": {"value": "urn:test:t3"},
                "label": {"value": "No Status Task"},
                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Task"},
            },
        ]
        obj_props = {
            "urn:test:t1": {"urn:sempkm:model:basic-pkm:status": ["in-progress"]},
            "urn:test:t2": {"urn:sempkm:model:basic-pkm:status": ["../../etc"]},
            "urn:test:t3": {},
        }
        tree = build_template_tree(
            "{property:status}/{label}.md",
            bindings,
            object_properties=obj_props,
        )
        assert tree.get_file(("in-progress", "Ship - Deploy.md"))["iri"] == "urn:test:t1"
        assert tree.get_file(("etc", "Evil Task.md"))["iri"] == "urn:test:t2"
        assert tree.get_file(("_uncategorized", "No Status Task.md"))["iri"] == "urn:test:t3"

    def test_collision_dedup_within_template_directory(self):
        bindings = [
            {"iri": {"value": "urn:test:a"}, "label": {"value": "Same"}, "typeIri": {"value": "urn:t:Note"}},
            {"iri": {"value": "urn:test:b"}, "label": {"value": "Same"}, "typeIri": {"value": "urn:t:Note"}},
        ]
        tree = build_template_tree("{type}/{slug}.md", bindings)
        h_a = hashlib.sha256(b"urn:test:a").hexdigest()[:6]
        h_b = hashlib.sha256(b"urn:test:b").hexdigest()[:6]
        assert set(tree.get_member_names(("Note",))) == {f"same--{h_a}.md", f"same--{h_b}.md"}


class TestMountRouterAPIContracts:
    """Verify FastAPI mount endpoints enforce #23 and #19 contracts."""

    def test_pydantic_requests_accept_template_and_reject_traversal(self):
        req = MountCreateRequest(
            name="Tpl Mount",
            path="tpl-mount",
            strategy="template",
            path_template="{type}/{year}/{slug}.md",
            read_only=True,
        )
        assert req.strategy == "template"
        assert req.path_template == "{type}/{year}/{slug}.md"
        assert req.read_only is True

        req_inline = MountCreateRequest(
            name="Inline Tpl",
            path="inline-tpl",
            strategy="template:{property:status}/{label}.md",
        )
        assert req_inline.strategy == "template"
        assert req_inline.path_template == "{property:status}/{label}.md"

        with pytest.raises(Exception):
            MountCreateRequest(name="Bad", path="bad", strategy="template", path_template="../etc/passwd")

        with pytest.raises(Exception):
            MountCreateRequest(name="Missing", path="missing", strategy="template")

    @pytest.mark.asyncio
    async def test_create_update_delete_mount_rejects_guest_and_system_mounts(self):
        guest = _make_user("guest")
        client = AsyncMock()
        client.query.return_value = {"results": {"bindings": []}}

        body = MountCreateRequest(name="M", path="m-test", strategy="flat")
        with pytest.raises(HTTPException) as exc:
            await create_mount(body=body, user=guest, client=client)
        assert exc.value.status_code == 403

        owner = _make_user("owner")
        with pytest.raises(HTTPException) as exc_upd:
            await update_mount("model:basic-pkm", MountUpdateRequest(name="Hack"), user=owner, client=client)
        assert exc_upd.value.status_code == 403

        with pytest.raises(HTTPException) as exc_del:
            await delete_mount("model:basic-pkm", user=owner, client=client)
        assert exc_del.value.status_code == 403

    @pytest.mark.asyncio
    async def test_list_mounts_exposes_read_only_on_model_and_custom_mounts(self):
        owner = _make_user("owner")
        client = AsyncMock()
        client.query.side_effect = [
            {"results": {"bindings": [{"modelId": {"value": "basic-pkm"}, "title": {"value": "Basic PKM"}}]}},
            {
                "results": {
                    "bindings": [
                        {
                            "mount": {"value": "urn:sempkm:mount:m-1"},
                            "name": {"value": "Read Only Tpl"},
                            "path": {"value": "ro-tpl"},
                            "strategy": {"value": "template"},
                            "pathTemplate": {"value": "{type}/{slug}.md"},
                            "readOnly": {"value": "true"},
                            "createdBy": {"value": f"urn:sempkm:user:{owner.id}"},
                            "visibility": {"value": "personal"},
                        }
                    ]
                }
            },
            {"results": {"bindings": []}},
        ]
        resp = await list_mounts(user=owner, client=client)
        import json
        data = json.loads(resp.body.decode())
        assert data[0]["source"] == "model"
        assert data[0]["read_only"] is True
        assert data[1]["source"] == "custom"
        assert data[1]["read_only"] is True
        assert data[1]["path_template"] == "{type}/{slug}.md"

    @pytest.mark.asyncio
    async def test_preview_and_tree_endpoints_for_template_mount(self):
        owner = _make_user("owner")
        client = AsyncMock()
        client.query.return_value = {
            "results": {
                "bindings": [
                    {
                        "iri": {"value": "urn:test:n1"},
                        "label": {"value": "Note One"},
                        "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                        "created": {"value": "2026-05-01T00:00:00Z"},
                    }
                ]
            }
        }
        prev_resp = await preview_mount(
            MountPreviewRequest(strategy="template", path_template="{type}/{year}/{slug}.md"),
            user=owner,
            client=client,
        )
        import json
        prev_data = json.loads(prev_resp.body.decode())
        assert prev_data["strategy"] == "template"
        assert prev_data["directories"][0]["name"] == "Note"
        assert prev_data["directories"][0]["children"][0]["name"] == "2026"

        # Test list_strategies endpoint
        strat_resp = await list_strategies(user=owner)
        strat_data = json.loads(strat_resp.body.decode())
        assert any(s["name"] == "template" for s in strat_data["strategies"])
