"""Tests for Mental Model Web Components & Custom Renderers (GH #151).

Covers:
- Manifest components schema validation (tags, relative paths, extensions, trust_level)
- Symlink-escape and path-containment enforcement
- Static JS security scan (eval, new Function, document.cookie, attachShadow)
- Trust policy (trusted bundled/approved vs untrusted user archives)
- ModelService install/remove custom renderer registration lifecycle
- Discovery & asset serving API endpoints (/api/models/components, /api/models/{id}/components/...)
- ViewSpecService + views router custom renderer HTML & JSON endpoints under strict CSP
- Reference Zettelkasten <sempkm-zettel-card-deck> component & CSS token compliance
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import jinja2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from rdflib import Graph

from app.middleware.csp import CSPMiddleware
from app.models.loader import (
    ModelArchive,
    load_archive,
    resolve_component_asset_path,
    resolve_effective_trust_level,
)
from app.models.manifest import ManifestSchema, parse_manifest
from app.models.validator import scan_component_js_security, validate_archive
from app.services.models import ModelService
from app.views.registry import (
    RENDERER_REGISTRY,
    get_registered_renderers,
    get_renderer,
    register_renderer,
    sync_model_renderers,
    unregister_model_renderers,
    unregister_renderer,
)
from app.views.service import ViewSpec, ViewSpecService

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = REPO_ROOT / "models"
ZETTEL_DIR = MODELS_DIR / "zettelkasten"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"

MINIMAL_ONTOLOGY = """{
  "@context": {
    "owl": "http://www.w3.org/2002/07/owl#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "t": "urn:sempkm:model:test-wc:"
  },
  "@graph": [
    {"@id": "t:Note", "@type": "owl:Class", "rdfs:label": "Note"}
  ]
}"""
EMPTY_GRAPH = '{"@context": {}, "@graph": []}'


def _write_model_dir(
    model_dir: Path,
    *,
    model_id: str = "test-wc",
    components_yaml: str = "",
    files: dict[str, str] | None = None,
) -> Path:
    (model_dir / "ontology").mkdir(parents=True, exist_ok=True)
    (model_dir / "shapes").mkdir(exist_ok=True)
    (model_dir / "views").mkdir(exist_ok=True)
    ns = f"urn:sempkm:model:{model_id}:"
    (model_dir / "ontology" / f"{model_id}.jsonld").write_text(
        MINIMAL_ONTOLOGY.replace("test-wc", model_id), encoding="utf-8"
    )
    (model_dir / "shapes" / f"{model_id}.jsonld").write_text(EMPTY_GRAPH, encoding="utf-8")
    (model_dir / "views" / f"{model_id}.jsonld").write_text(EMPTY_GRAPH, encoding="utf-8")
    (model_dir / "README.md").write_text(f"# Test Model `{model_id}`\n", encoding="utf-8")
    (model_dir / "manifest.yaml").write_text(
        f"modelId: {model_id}\n"
        'version: "1.0.0"\n'
        'name: "Test WC"\n'
        f'namespace: "{ns}"\n'
        "entrypoints:\n"
        f'  ontology: "ontology/{model_id}.jsonld"\n'
        f'  shapes: "shapes/{model_id}.jsonld"\n'
        f'  views: "views/{model_id}.jsonld"\n'
        "  seed: null\n"
        '  docs: "README.md"\n'
        + components_yaml,
        encoding="utf-8",
    )
    for rel, content in (files or {}).items():
        p = model_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return model_dir


def _manifest_dict(components: dict | None = None) -> dict:
    data = {
        "modelId": "test-wc",
        "version": "1.0.0",
        "name": "Test WC",
        "namespace": "urn:sempkm:model:test-wc:",
        "entrypoints": {"seed": None},
    }
    if components is not None:
        data["components"] = components
    return data


# ---------------------------------------------------------------------------
# 1. Manifest schema validation
# ---------------------------------------------------------------------------


class TestManifestComponentsSchema:
    def test_valid_components_schema(self):
        m = ManifestSchema.model_validate(
            _manifest_dict(
                {
                    "trust_level": "trusted",
                    "modules": [
                        {
                            "path": "components/deck.js",
                            "elements": [
                                {"tag": "sempkm-deck-1", "description": "Deck"}
                            ],
                        }
                    ],
                    "styles": ["components/deck.css"],
                    "renderers": [
                        {"type": "deck-view", "element": "sempkm-deck-1"}
                    ],
                }
            )
        )
        assert m.components is not None
        assert m.components.trust_level == "trusted"
        assert m.components.modules[0].elements[0].tag == "sempkm-deck-1"

    def test_default_trust_level_is_untrusted(self):
        m = ManifestSchema.model_validate(
            _manifest_dict({"styles": ["components/only.css"]})
        )
        assert m.components is not None
        assert m.components.trust_level == "untrusted"

    @pytest.mark.parametrize(
        "bad_tag",
        ["my-deck", "sempkm_deck", "sempkm-Deck", "sempkm-", "sempkm-a.b", "deck"],
    )
    def test_invalid_element_tags_rejected(self, bad_tag: str):
        with pytest.raises(ValidationError, match="sempkm-"):
            ManifestSchema.model_validate(
                _manifest_dict(
                    {
                        "modules": [
                            {
                                "path": "components/a.js",
                                "elements": [{"tag": bad_tag}],
                            }
                        ]
                    }
                )
            )
        with pytest.raises(ValidationError, match="sempkm-"):
            ManifestSchema.model_validate(
                _manifest_dict(
                    {"renderers": [{"type": "custom-r", "element": bad_tag}]}
                )
            )

    @pytest.mark.parametrize(
        "bad_path",
        [
            "/components/a.js",
            "../outside/secret.js",
            "components/../../outside/secret.js",
            "scripts/a.js",
            "components/a.css",
            "components/a.mjs",
            "components\\a.js",
            "",
        ],
    )
    def test_invalid_module_paths_rejected(self, bad_path: str):
        with pytest.raises(ValidationError):
            ManifestSchema.model_validate(
                _manifest_dict({"modules": [{"path": bad_path}]})
            )

    @pytest.mark.parametrize(
        "bad_style",
        [
            "/components/a.css",
            "../outside/secret.css",
            "components/../outside.css",
            "styles/a.css",
            "components/a.js",
            "components/a.scss",
        ],
    )
    def test_invalid_style_paths_rejected(self, bad_style: str):
        with pytest.raises(ValidationError):
            ManifestSchema.model_validate(
                _manifest_dict({"styles": [bad_style]})
            )

    def test_renderer_requires_template_or_element(self):
        with pytest.raises(ValidationError, match="template.*element"):
            ManifestSchema.model_validate(
                _manifest_dict({"renderers": [{"type": "empty-r"}]})
            )


# ---------------------------------------------------------------------------
# 2. Loader, symlink containment & security scan
# ---------------------------------------------------------------------------


class TestComponentLoaderAndSecurityScan:
    def test_symlink_escape_rejected(self, tmp_path: Path):
        outside = tmp_path / "outside"
        outside.mkdir()
        secret = outside / "secret.js"
        secret.write_text("export const x = 1;", encoding="utf-8")

        model_dir = _write_model_dir(
            tmp_path / "sym-model",
            model_id="sym-model",
            components_yaml=(
                "components:\n"
                "  trust_level: trusted\n"
                "  modules:\n"
                '    - path: "components/evil.js"\n'
                "      elements:\n"
                '        - tag: "sempkm-evil"\n'
            ),
        )
        (model_dir / "components").mkdir()
        try:
            (model_dir / "components" / "evil.js").symlink_to(secret)
        except OSError:
            pytest.skip("symlinks not supported")

        with pytest.raises(ValueError, match="escapes"):
            resolve_component_asset_path(
                model_dir,
                "components/evil.js",
                expected_exts=(".js",),
                require_components_dir=True,
            )

    @pytest.mark.parametrize(
        "bad_js",
        [
            "const x = eval('1+1');",
            "const f = new Function('return 1');",
            "const c = document.cookie;",
            "class X extends HTMLElement { connectedCallback() { this.attachShadow({mode:'open'}); } }",
        ],
    )
    def test_static_security_scan_rejects_disallowed_constructs(
        self, tmp_path: Path, bad_js: str
    ):
        issues = scan_component_js_security(bad_js, "components/bad.js", "test-wc")
        assert issues
        assert issues[0].rule == "component-security-scan"

        model_dir = _write_model_dir(
            tmp_path / "bad-js",
            model_id="bad-js",
            components_yaml=(
                "components:\n"
                "  trust_level: trusted\n"
                "  modules:\n"
                '    - path: "components/bad.js"\n'
                "      elements:\n"
                '        - tag: "sempkm-bad-el"\n'
            ),
            files={"components/bad.js": bad_js},
        )
        manifest = parse_manifest(model_dir)
        archive = load_archive(model_dir, manifest)
        report = validate_archive(archive)
        assert not report.is_valid
        assert any(e.rule == "component-security-scan" for e in report.errors)

    def test_untrusted_model_rejects_js_modules_but_allows_jinja_templates(
        self, tmp_path: Path
    ):
        # Untrusted archive with JS module -> rejected
        bad_dir = _write_model_dir(
            tmp_path / "untrusted-js",
            model_id="untrusted-js",
            components_yaml=(
                "components:\n"
                "  trust_level: untrusted\n"
                "  modules:\n"
                '    - path: "components/widget.js"\n'
                "      elements:\n"
                '        - tag: "sempkm-untrusted-w"\n'
            ),
            files={"components/widget.js": "export class W extends HTMLElement {}"},
        )
        bad_archive = load_archive(bad_dir, parse_manifest(bad_dir), approved_models=set())
        bad_report = validate_archive(bad_archive)
        assert not bad_report.is_valid
        assert any(e.rule == "untrusted-js-modules" for e in bad_report.errors)

        # Forged trust_level: trusted in non-bundled archive -> still untrusted when approved_models is enforced
        forged_dir = _write_model_dir(
            tmp_path / "forged-trust",
            model_id="forged-trust",
            components_yaml=(
                "components:\n"
                "  trust_level: trusted\n"
                "  modules:\n"
                '    - path: "components/widget.js"\n'
                "      elements:\n"
                '        - tag: "sempkm-forged-w"\n'
            ),
            files={"components/widget.js": "export class W extends HTMLElement {}"},
        )
        forged_manifest = parse_manifest(forged_dir)
        assert (
            resolve_effective_trust_level(
                forged_dir, forged_manifest, approved_models=set()
            )
            == "untrusted"
        )
        forged_archive = load_archive(forged_dir, forged_manifest, approved_models=set())
        forged_report = validate_archive(forged_archive)
        assert not forged_report.is_valid
        assert any(e.rule == "untrusted-js-modules" for e in forged_report.errors)

        # Untrusted model with server-side Jinja template + CSS -> ALLOWED
        tpl_dir = _write_model_dir(
            tmp_path / "untrusted-tpl",
            model_id="untrusted-tpl",
            components_yaml=(
                "components:\n"
                "  trust_level: untrusted\n"
                "  styles:\n"
                '    - "components/view.css"\n'
                "  renderers:\n"
                '    - type: "safe-server"\n'
                '      template: "components/safe-view.html"\n'
            ),
            files={
                "components/view.css": ".safe-view { padding: var(--spacing-md); }",
                "components/safe-view.html": '<div class="safe-view">{{ spec.label }}</div>',
            },
        )
        tpl_archive = load_archive(tpl_dir, parse_manifest(tpl_dir), approved_models=set())
        tpl_report = validate_archive(tpl_archive)
        assert tpl_report.is_valid, tpl_report.errors


# ---------------------------------------------------------------------------
# 3. Reference bundled Zettelkasten component checks
# ---------------------------------------------------------------------------


class TestZettelkastenBundledComponent:
    def test_zettelkasten_manifest_and_archive_validate(self):
        manifest = parse_manifest(ZETTEL_DIR)
        assert manifest.components is not None
        assert manifest.components.trust_level == "trusted"
        assert any(
            el.tag == "sempkm-zettel-card-deck"
            for m in manifest.components.modules
            for el in m.elements
        )
        assert "components/zettel-card-deck.css" in manifest.components.styles
        assert any(
            r.type == "zettel-deck" and r.element == "sempkm-zettel-card-deck"
            for r in manifest.components.renderers
        )

        archive = load_archive(ZETTEL_DIR, manifest)
        assert archive.is_bundled is True
        assert archive.trust_level == "trusted"
        report = validate_archive(archive)
        assert report.is_valid, report.errors

    def test_zettelkasten_views_declares_zettel_deck_viewspec(self):
        views_json = json.loads(
            (ZETTEL_DIR / "views" / "zettelkasten.jsonld").read_text(encoding="utf-8")
        )
        specs = [
            item
            for item in views_json["@graph"]
            if item.get("@type") == "sempkm:ViewSpec"
            and item.get("sempkm:rendererType") == "zettel-deck"
        ]
        assert len(specs) == 1
        assert specs[0]["@id"] == "zk:view-zettel-card-deck"
        assert specs[0]["rdfs:label"] == "Zettelkasten Card Deck"

    def test_component_js_syntax_and_zero_inline_handlers(self):
        for js_file in (
            REPO_ROOT / "frontend" / "static" / "js" / "model-components.js",
            ZETTEL_DIR / "components" / "zettel-card-deck.js",
        ):
            proc = subprocess.run(
                ["node", "--check", str(js_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"{js_file}: {proc.stderr}"
            text = js_file.read_text(encoding="utf-8")
            assert not scan_component_js_security(text, str(js_file), "check")
            assert "onclick=" not in text.lower()
            assert "hx-on:" not in text.lower()

    def test_zettel_card_deck_css_uses_theme_tokens_only(self):
        import re

        css_path = ZETTEL_DIR / "components" / "zettel-card-deck.css"
        css_text = css_path.read_text(encoding="utf-8")
        theme_text = (
            REPO_ROOT / "frontend" / "static" / "css" / "theme.css"
        ).read_text(encoding="utf-8")
        theme_defs = set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", theme_text))
        used_vars = set(re.findall(r"var\(\s*(--[a-zA-Z0-9_-]+)", css_text))
        undefined = sorted(v for v in used_vars if v not in theme_defs)
        assert not undefined, f"Undefined theme tokens in zettel-card-deck.css: {undefined}"
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css_text)
        assert scripts_check.run_token_check() == 0


# Helper for CSS token check
class scripts_check:
    @staticmethod
    def run_token_check() -> int:
        import importlib.util

        script = REPO_ROOT / "scripts" / "check-css-tokens.py"
        spec = importlib.util.spec_from_file_location("check_css_tokens", script)
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)
        _, _, errors = mod.run_check(REPO_ROOT)
        assert not errors, errors
        return 0


# ---------------------------------------------------------------------------
# 4. Renderer registry & ModelService lifecycle
# ---------------------------------------------------------------------------


class TestCustomRendererRegistryLifecycle:
    def test_sync_and_unregister_model_renderers(self):
        try:
            sync_model_renderers(
                "demo-wc",
                [{"type": "demo-deck", "element": "sempkm-demo-deck"}],
            )
            entry = get_renderer("demo-deck")
            assert entry is not None
            assert entry["element"] == "sempkm-demo-deck"
            assert entry["model_id"] == "demo-wc"
            assert entry["template"] == "browser/custom_element_view.html"

            # Refuses to overwrite or delete built-in renderers
            sync_model_renderers("demo-wc", [{"type": "table", "element": "sempkm-hack"}])
            assert get_renderer("table")["template"] == "browser/table_view.html"
            assert unregister_renderer("table") is False

            # Model renderers were replaced/cleaned
            assert get_renderer("demo-deck") is None

            sync_model_renderers(
                "demo-wc",
                [{"type": "demo-deck", "element": "sempkm-demo-deck"}],
            )
            removed = unregister_model_renderers("demo-wc")
            assert removed == ["demo-deck"]
            assert get_renderer("demo-deck") is None
        finally:
            unregister_model_renderers("demo-wc")

    async def test_model_service_install_registers_and_remove_unregisters(
        self, tmp_path: Path
    ):
        model_dir = _write_model_dir(
            tmp_path / "approved-wc",
            model_id="approved-wc",
            components_yaml=(
                "components:\n"
                "  trust_level: trusted\n"
                "  modules:\n"
                '    - path: "components/widget.js"\n'
                "      elements:\n"
                '        - tag: "sempkm-approved-widget"\n'
                "  renderers:\n"
                '    - type: "approved-view"\n'
                '      element: "sempkm-approved-widget"\n'
            ),
            files={
                "components/widget.js": "export class W extends HTMLElement {}",
            },
        )
        mock_client = MagicMock()
        mock_client.query = AsyncMock(return_value={"results": {"bindings": []}})
        mock_client.begin_transaction = AsyncMock(return_value="txn://1")
        mock_client.transaction_update = AsyncMock(return_value=None)
        mock_client.commit_transaction = AsyncMock(return_value=None)
        mock_client.update = AsyncMock(return_value=None)
        mock_client.construct = AsyncMock(return_value="")

        svc = ModelService(
            triplestore_client=mock_client,
            event_store=MagicMock(),
            prefix_registry=MagicMock(),
            approved_component_models={"approved-wc"},
        )
        try:
            with patch("app.services.models.is_model_installed", AsyncMock(return_value=False)):
                res = await svc.install(model_dir, skip_seed=True)
            assert res.success, res.errors
            assert "approved-view" in get_registered_renderers()
            assert get_renderer("approved-view")["model_id"] == "approved-wc"

            with (
                patch("app.services.models.is_model_installed", AsyncMock(return_value=True)),
                patch("app.services.models.check_user_data_exists", AsyncMock(return_value=[])),
                patch("app.services.models.clear_model_graphs", AsyncMock()),
                patch("app.services.models.unregister_model", AsyncMock()),
                patch("app.services.models.get_applied_migrations", AsyncMock(return_value=set())),
            ):
                rem = await svc.remove("approved-wc")
            assert rem.success, rem.errors
            assert "approved-view" not in RENDERER_REGISTRY
        finally:
            unregister_model_renderers("approved-wc")


# ---------------------------------------------------------------------------
# 5. API discovery, asset serving & custom view rendering endpoints
# ---------------------------------------------------------------------------


class TestComponentEndpointsAndViewRouter:
    def _make_models_api_app(self, installed_ids: list[str], *, approved: set[str] | None = None):
        from app.auth.dependencies import get_current_user
        from app.dependencies import get_model_service
        from app.models.router import router as models_router

        mock_client = MagicMock()
        svc = ModelService(
            triplestore_client=mock_client,
            event_store=MagicMock(),
            prefix_registry=MagicMock(),
            approved_component_models=approved or set(),
        )
        svc.list_models = AsyncMock(
            return_value=[
                SimpleNamespace(
                    model_id=mid,
                    version="1.0.0",
                    name=mid,
                    description="",
                    installed_at="2026-01-01T00:00:00Z",
                )
                for mid in installed_ids
            ]
        )

        app = FastAPI()
        app.add_middleware(CSPMiddleware)
        app.include_router(models_router)
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1", role="owner")
        app.dependency_overrides[get_model_service] = lambda: svc
        return app, svc

    async def test_discovery_and_asset_serving_for_zettelkasten(self):
        app, svc = self._make_models_api_app(["zettelkasten"])
        try:
            with patch.object(svc, "_resolve_model_dir", return_value=ZETTEL_DIR):
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
                    disc = await client.get("/api/models/components")
                    assert disc.status_code == 200
                    body = disc.json()
                    assert body["count"] == 1
                    item = body["components"][0]
                    assert item["model_id"] == "zettelkasten"
                    assert item["trust_level"] == "trusted"
                    assert item["modules"][0]["url"] == "/api/models/zettelkasten/components/zettel-card-deck.js"
                    assert item["styles"][0]["url"] == "/api/models/zettelkasten/components/zettel-card-deck.css"
                    assert item["renderers"][0]["type"] == "zettel-deck"

                    js_resp = await client.get("/api/models/zettelkasten/components/zettel-card-deck.js")
                    assert js_resp.status_code == 200
                    assert js_resp.headers["content-type"].startswith("application/javascript")
                    assert js_resp.headers["x-content-type-options"] == "nosniff"
                    assert js_resp.headers["cache-control"] == "public, max-age=3600"
                    assert "sempkm-zettel-card-deck" in js_resp.text

                    css_resp = await client.get("/api/models/zettelkasten/components/zettel-card-deck.css")
                    assert css_resp.status_code == 200
                    assert css_resp.headers["content-type"].startswith("text/css")
                    assert css_resp.headers["x-content-type-options"] == "nosniff"
                    assert css_resp.headers["cache-control"] == "public, max-age=3600"

                    # Undeclared file rejected
                    missing = await client.get("/api/models/zettelkasten/components/nope.js")
                    assert missing.status_code == 404

                    # Traversal rejected (both via encoded %2e%2e over HTTP and direct service call)
                    trav = await client.get("/api/models/zettelkasten/components/%2e%2e/manifest.yaml")
                    assert trav.status_code == 400
                    with pytest.raises(ValueError):
                        await svc.get_component_asset("zettelkasten", "../manifest.yaml")
        finally:
            unregister_model_renderers("zettelkasten")

    async def test_untrusted_model_blocks_js_asset_serving(self, tmp_path: Path):
        untrusted_dir = _write_model_dir(
            tmp_path / "untrusted-m",
            model_id="untrusted-m",
            components_yaml=(
                "components:\n"
                "  trust_level: trusted\n"  # forged YAML claim
                "  modules:\n"
                '    - path: "components/hack.js"\n'
                "      elements:\n"
                '        - tag: "sempkm-hack-el"\n'
                "  styles:\n"
                '    - "components/safe.css"\n'
            ),
            files={
                "components/hack.js": "export class H extends HTMLElement {}",
                "components/safe.css": ".h { color: var(--color-text); }",
            },
        )
        app, svc = self._make_models_api_app(["untrusted-m"], approved=set())
        with patch.object(svc, "_resolve_model_dir", return_value=untrusted_dir):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
                disc = await client.get("/api/models/components")
                assert disc.status_code == 200
                item = disc.json()["components"][0]
                assert item["trust_level"] == "untrusted"
                assert item["modules"] == []
                assert len(item["styles"]) == 1

                js_resp = await client.get("/api/models/untrusted-m/components/hack.js")
                assert js_resp.status_code == 403

                css_resp = await client.get("/api/models/untrusted-m/components/safe.css")
                assert css_resp.status_code == 200

    def test_custom_renderer_view_and_data_routes(self):
        from app.auth.dependencies import get_current_user
        from app.dependencies import get_label_service, get_view_spec_service
        from app.views.router import router as views_router

        spec = ViewSpec(
            spec_iri="urn:sempkm:model:zettelkasten:view-zettel-card-deck",
            label="Zettelkasten Card Deck",
            target_class="urn:sempkm:model:zettelkasten:PermanentNote",
            renderer_type="zettel-deck",
            sparql_query="SELECT ?s ?title WHERE { ?s a <urn:sempkm:model:zettelkasten:PermanentNote> ; <http://purl.org/dc/terms/title> ?title }",
            source_model="zettelkasten",
        )

        mock_client = MagicMock()
        mock_client.query = AsyncMock(
            return_value={
                "head": {"vars": ["s", "title", "noteType"]},
                "results": {
                    "bindings": [
                        {
                            "s": {"type": "uri", "value": "urn:sempkm:model:zettelkasten:seed-perm-cognitive-load"},
                            "title": {"type": "literal", "value": "Externalized thinking reduces cognitive load"},
                            "noteType": {"type": "uri", "value": "urn:sempkm:model:zettelkasten:PermanentNote"},
                        }
                    ]
                },
            }
        )
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={"urn:sempkm:model:zettelkasten:PermanentNote": "Permanent Note"}
        )

        vss = ViewSpecService(client=mock_client, label_service=label_svc)
        vss.get_view_spec_by_iri = AsyncMock(return_value=spec)

        app = FastAPI()
        app.add_middleware(CSPMiddleware)
        app.include_router(views_router)
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/js/{name}"
        templates = MagicMock()
        templates.env = env

        def _template_response(request, template_name, context):
            from fastapi.responses import HTMLResponse

            return HTMLResponse(env.get_template(template_name).render(context))

        templates.TemplateResponse.side_effect = _template_response
        app.state.templates = templates
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1", role="owner")
        app.dependency_overrides[get_view_spec_service] = lambda: vss
        app.dependency_overrides[get_label_service] = lambda: label_svc

        try:
            register_renderer(
                "zettel-deck",
                {
                    "type": "zettel-deck",
                    "element": "sempkm-zettel-card-deck",
                    "model_id": "zettelkasten",
                    "custom": True,
                },
            )
            client = TestClient(app)
            html_resp = client.get(
                "/browser/views/zettel-deck/urn%3Asempkm%3Amodel%3Azettelkasten%3Aview-zettel-card-deck"
            )
            assert html_resp.status_code == 200
            assert "script-src 'self' 'nonce-" in html_resp.headers["content-security-policy"]
            assert "<sempkm-zettel-card-deck" in html_resp.text
            assert 'data-type-iri="urn:sempkm:model:zettelkasten:PermanentNote"' in html_resp.text
            assert 'data-view-spec="urn:sempkm:model:zettelkasten:view-zettel-card-deck"' in html_resp.text
            assert 'data-model-id="zettelkasten"' in html_resp.text
            assert "Externalized thinking reduces cognitive load" in html_resp.text
            assert "onclick=" not in html_resp.text.lower()
            assert "hx-on:" not in html_resp.text.lower()

            json_resp = client.get(
                "/browser/views/zettel-deck/urn%3Asempkm%3Amodel%3Azettelkasten%3Aview-zettel-card-deck/data"
            )
            assert json_resp.status_code == 200
            payload = json_resp.json()
            assert payload["total"] == 1
            assert payload["element"] == "sempkm-zettel-card-deck"
            assert payload["bindings"][0]["title"] == "Externalized thinking reduces cognitive load"
        finally:
            unregister_model_renderers("zettelkasten")

    def test_untrusted_model_jinja_template_renderer_works(self, tmp_path: Path):
        from app.auth.dependencies import get_current_user
        from app.dependencies import get_label_service, get_view_spec_service
        from app.views.router import router as views_router

        tpl_dir = _write_model_dir(
            tmp_path / "tpl-model",
            model_id="tpl-model",
            components_yaml=(
                "components:\n"
                "  trust_level: untrusted\n"
                "  renderers:\n"
                '    - type: "tpl-summary"\n'
                '      template: "components/summary.html"\n'
            ),
            files={
                "components/summary.html": '<div class="tpl-summary"><h2>{{ spec.label }}</h2><p>{{ bindings[0].title }}</p></div>',
            },
        )
        spec = ViewSpec(
            spec_iri="urn:sempkm:model:tpl-model:view-summary",
            label="Template Summary",
            target_class="urn:sempkm:model:tpl-model:Note",
            renderer_type="tpl-summary",
            sparql_query="SELECT ?s ?title WHERE { ?s a <urn:sempkm:model:tpl-model:Note> ; <http://purl.org/dc/terms/title> ?title }",
            source_model="tpl-model",
        )
        mock_client = MagicMock()
        mock_client.query = AsyncMock(
            return_value={
                "head": {"vars": ["s", "title"]},
                "results": {
                    "bindings": [
                        {
                            "s": {"type": "uri", "value": "urn:sempkm:model:tpl-model:n1"},
                            "title": {"type": "literal", "value": "Hello Jinja"},
                        }
                    ]
                },
            }
        )
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})
        vss = ViewSpecService(client=mock_client, label_service=label_svc)
        vss.get_view_spec_by_iri = AsyncMock(return_value=spec)

        app = FastAPI()
        app.add_middleware(CSPMiddleware)
        app.include_router(views_router)
        app.state.templates = MagicMock()
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1", role="owner")
        app.dependency_overrides[get_view_spec_service] = lambda: vss
        app.dependency_overrides[get_label_service] = lambda: label_svc

        try:
            register_renderer(
                "tpl-summary",
                {
                    "type": "tpl-summary",
                    "template": "components/summary.html",
                    "model_id": "tpl-model",
                    "custom": True,
                },
            )
            with patch("app.models.paths.resolve_model_dir", return_value=tpl_dir):
                client = TestClient(app)
                resp = client.get("/browser/views/tpl-summary/urn%3Asempkm%3Amodel%3Atpl-model%3Aview-summary")
                assert resp.status_code == 200
                assert "Template Summary" in resp.text
                assert "Hello Jinja" in resp.text
        finally:
            unregister_model_renderers("tpl-model")

    async def test_view_spec_service_syncs_renderers_on_startup_discovery(self):
        mock_client = MagicMock()
        mock_client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [{"modelId": {"value": "zettelkasten"}}]
                }
            }
        )
        vss = ViewSpecService(client=mock_client, label_service=MagicMock())
        try:
            unregister_model_renderers("zettelkasten")
            assert get_renderer("zettel-deck") is None
            with patch("app.models.paths.resolve_model_dir", return_value=ZETTEL_DIR):
                handler = await vss.ensure_renderer_registered("zettel-deck")
            assert handler is not None
            assert handler["element"] == "sempkm-zettel-card-deck"
            assert handler["model_id"] == "zettelkasten"
        finally:
            unregister_model_renderers("zettelkasten")
