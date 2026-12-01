"""Regression tests for Wave 3 workspace-shell fixes (GH #79 wt-lint-sse & GH #80 polish-shell)."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.models import User, UserSetting
from app.db.base import Base
from app.services.settings import SettingsService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"
CSS_DIR = REPO_ROOT / "frontend" / "static" / "css"


class TestLintPanelSSEWiring:
    def test_lint_panel_template_has_no_inline_sse_script_or_legacy_stream(self) -> None:
        html = (TEMPLATES_DIR / "browser" / "lint_panel.html").read_text(encoding="utf-8")
        assert "<script" not in html
        assert "data-lint-sse" not in html
        assert "/api/lint/stream" not in html

    def test_workspace_js_subscribes_lint_content_to_event_bus(self) -> None:
        js = (JS_DIR / "workspace.js").read_text(encoding="utf-8")
        assert "function refreshLintAfterSave" not in js
        assert "_resolveActiveLintTargetIri" in js
        assert "refreshRightPaneSection(activeObjectIri, 'lint')" in js
        assert "window.SemPKM.eventBus.subscribe('lint:complete', _handleLintValidationEvent)" in js
        # Guards against swapping raw JSON errors into right-pane sections
        assert "if (!resp || !resp.ok)" in js


class TestShellDensityAndSettings:
    def test_system_settings_include_admin_and_developer_toggles(self) -> None:
        sys_settings = SettingsService.SYSTEM_SETTINGS
        assert "core.developerMode" in sys_settings
        assert sys_settings["core.developerMode"].input_type == "toggle"
        assert sys_settings["core.developerMode"].default == "false"

        assert "core.showAdminInSidebar" in sys_settings
        assert sys_settings["core.showAdminInSidebar"].input_type == "toggle"
        assert sys_settings["core.showAdminInSidebar"].default == "false"

    def test_sidebar_hides_admin_and_debug_by_default_and_consolidates_imports(self) -> None:
        sidebar = (TEMPLATES_DIR / "components" / "_sidebar.html").read_text(encoding="utf-8")
        assert 'class="sidebar-group sidebar-admin-group" data-group="admin" hidden' in sidebar
        assert 'class="sidebar-group sidebar-debug-group" data-group="debug" hidden' in sidebar
        assert 'id="sidebar-import-submenu" hidden' in sidebar
        assert 'href="/browser/import"' in sidebar
        assert 'href="/browser/notion/import"' in sidebar
        assert 'href="/browser/rdf-import"' in sidebar
        assert 'data-action="toggle-developer-mode"' in sidebar
        assert 'data-action="toggle-admin-nav"' in sidebar
        assert "coming soon" not in sidebar.lower()
        assert "Requires owner role" not in sidebar

    def test_inbox_collapsed_by_default_and_explorer_primary_plus_marked(self) -> None:
        inbox = (TEMPLATES_DIR / "browser" / "partials" / "inbox_panel.html").read_text(encoding="utf-8")
        assert '<details class="right-section" data-panel-name="inbox">' in inbox

        workspace = (TEMPLATES_DIR / "browser" / "workspace.html").read_text(encoding="utf-8")
        assert workspace.count("explorer-action-btn--primary") == 4

    def test_reduced_motion_and_focus_visible_css_guards(self) -> None:
        workspace_css = (CSS_DIR / "workspace.css").read_text(encoding="utf-8")
        assert ".object-flip-inner" in workspace_css
        assert ".object-face" in workspace_css
        assert "@media (prefers-reduced-motion: reduce)" in workspace_css

        views_css = (CSS_DIR / "views.css").read_text(encoding="utf-8")
        assert "@media (prefers-reduced-motion: reduce)" in views_css
        assert ".flip-card-inner" in views_css

        canvas_css = (CSS_DIR / "canvas.css").read_text(encoding="utf-8")
        assert ".spatial-canvas-viewport:focus-visible" in canvas_css


class TestSettingsServiceConcurrency:
    @pytest.mark.asyncio
    async def test_set_override_concurrent_rapid_calls_no_integrity_error(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "settings_concurrency.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            user_id = uuid.uuid4()
            async with session_factory() as setup_db:
                setup_db.add(
                    User(id=user_id, email="concurrency@example.com", role="owner")
                )
                await setup_db.commit()

            svc = SettingsService()

            async def _write(val: str) -> None:
                async with session_factory() as db:
                    await svc.set_override(
                        user_id, "core.showAdminInSidebar", val, db
                    )

            # Fire 12 concurrent upserts on the same (user_id, key) before any row exists
            await asyncio.gather(
                *[_write("true" if i % 2 == 0 else "false") for i in range(12)]
            )

            async with session_factory() as verify_db:
                rows = (
                    await verify_db.execute(
                        select(UserSetting).where(
                            UserSetting.user_id == user_id,
                            UserSetting.key == "core.showAdminInSidebar",
                        )
                    )
                ).scalars().all()
                assert len(rows) == 1
                assert rows[0].value in {"true", "false"}

                # Sequential rapid toggles converge cleanly on final value
                await svc.set_override(
                    user_id, "core.showAdminInSidebar", "true", verify_db
                )
                await svc.set_override(
                    user_id, "core.showAdminInSidebar", "false", verify_db
                )
                overrides = await svc.get_user_overrides(user_id, verify_db)
                assert overrides["core.showAdminInSidebar"] == "false"

                await svc.reset_override(
                    user_id, "core.showAdminInSidebar", verify_db
                )
                assert await svc.get_user_overrides(user_id, verify_db) == {}
        finally:
            await engine.dispose()


class TestSplitPaneAndSidebarErrorHandling:
    def test_resolve_active_lint_target_iri_handles_split_panes_and_non_object_tabs(
        self,
    ) -> None:
        workspace_js = (JS_DIR / "workspace.js").read_text(encoding="utf-8")
        layout_js = (JS_DIR / "workspace-layout.js").read_text(encoding="utf-8")
        assert "(params && params.iri) || id" in workspace_js
        assert "(params && params.iri) || panel.id" in layout_js

        if not shutil.which("node"):
            pytest.skip("node not installed")

        match = re.search(
            r"function _resolveActiveLintTargetIri\(\)\s*\{.*?\n  \}",
            workspace_js,
            re.DOTALL,
        )
        assert match is not None
        fn_src = match.group(0)

        script = f"""
const vm = require('vm');
const sandbox = {{
  window: {{ SemPKM: {{ _dockview: {{ activePanel: null }} }} }},
  document: {{ querySelector: () => null }},
}};
vm.runInNewContext({json.dumps(fn_src)} + '; this._resolveActiveLintTargetIri = _resolveActiveLintTargetIri;', sandbox);
const resolve = sandbox._resolveActiveLintTargetIri;

sandbox.window.SemPKM._dockview.activePanel = {{
  id: 'urn:sempkm:note:1',
  params: {{ iri: 'urn:sempkm:note:1', isView: false, isSpecial: false }},
}};
const primary = resolve();

sandbox.window.SemPKM._dockview.activePanel = {{
  id: 'urn:sempkm:note:1-split-1732915000000',
  params: {{ iri: 'urn:sempkm:note:1', isView: false, isSpecial: false }},
}};
const splitObj = resolve();

sandbox.window.SemPKM._dockview.activePanel = {{
  id: 'view:table-split-1732915000000',
  params: {{ isView: true, isSpecial: false }},
}};
const splitView = resolve();

sandbox.window.SemPKM._dockview.activePanel = {{
  id: 'special:home-split-1732915000000',
  params: {{ isView: false, isSpecial: true }},
}};
const splitSpecial = resolve();

sandbox.window.SemPKM._dockview.activePanel = {{
  id: '__new-object-1732915000000',
  params: {{ isView: false, isSpecial: false }},
}};
const newObj = resolve();

console.log(JSON.stringify({{ primary, splitObj, splitView, splitSpecial, newObj }}));
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["primary"] == "urn:sempkm:note:1"
        assert out["splitObj"] == "urn:sempkm:note:1"
        assert out["splitView"] is None
        assert out["splitSpecial"] is None
        assert out["newObj"] is None

    def test_sidebar_js_reverts_and_logs_on_setting_save_failure(self) -> None:
        if not shutil.which("node"):
            pytest.skip("node not installed")

        sidebar_path = JS_DIR / "sidebar.js"
        script = f"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync({json.dumps(str(sidebar_path))}, 'utf8');

const storage = new Map();
const errors = [];
const toasts = [];
const callOrder = [];

function makeEl(id) {{
  return {{
    id,
    disabled: false,
    textContent: '',
    attrs: {{}},
    classList: {{ contains: () => false, add: () => {{}}, remove: () => {{}}, toggle: () => false }},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    removeAttribute(k) {{ delete this.attrs[k]; }},
    addEventListener() {{}},
  }};
}}

const els = {{
  'toggle-admin-nav-btn': makeEl('toggle-admin-nav-btn'),
  'admin-nav-badge': makeEl('admin-nav-badge'),
  'toggle-dev-mode-btn': makeEl('toggle-dev-mode-btn'),
  'dev-mode-badge': makeEl('dev-mode-badge'),
}};

let mode = 'reject';
let releaseFirst = null;
const sandbox = {{
  console: {{ error: (...args) => errors.push(args.join(' ')), log: () => {{}}, warn: () => {{}} }},
  localStorage: {{
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  }},
  document: {{
    readyState: 'complete',
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => els[id] || null,
    addEventListener: () => {{}},
  }},
  window: {{
    location: {{ pathname: '/browser/' }},
    SemPKM: {{ showToast: (msg) => toasts.push(msg) }},
    SemPKMSettings: {{
      set: (key, val) => {{
        callOrder.push([key, val]);
        if (mode === 'reject') {{
          return Promise.reject(new Error('HTTP 500'));
        }}
        if (mode === 'deferFirst' && callOrder.length === 1) {{
          return new Promise((resolve) => {{ releaseFirst = resolve; }});
        }}
        return Promise.resolve({{ ok: true }});
      }},
      fetch: () => Promise.resolve({{}}),
    }},
    addEventListener: () => {{}},
  }},
  setTimeout,
  Promise,
}};

vm.runInNewContext(src, sandbox);

(async () => {{
  const ok1 = await sandbox.window.SemPKM.toggleAdminNav();
  const afterReject = {{
    ok1,
    ls: storage.get('sempkm_show_admin'),
    badge: els['admin-nav-badge'].textContent,
    ariaPressed: els['toggle-admin-nav-btn'].attrs['aria-pressed'],
    disabled: els['toggle-admin-nav-btn'].disabled,
    errorsCount: errors.length,
    toastsCount: toasts.length,
  }};

  // Now test serialization: trigger two toggles while first is deferred
  callOrder.length = 0;
  mode = 'deferFirst';
  const p1 = sandbox.window.SemPKM.toggleDeveloperMode();
  const p2 = sandbox.window.SemPKM.toggleDeveloperMode();
  await Promise.resolve();
  await Promise.resolve();
  const callsWhileFirstPending = callOrder.slice();
  releaseFirst({{ ok: true }});
  await Promise.all([p1, p2]);

  console.log(JSON.stringify({{
    afterReject,
    callsWhileFirstPending,
    callsAfterBothDone: callOrder,
    finalDevLs: storage.get('sempkm_dev_mode'),
    finalDevDisabled: els['toggle-dev-mode-btn'].disabled,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["afterReject"]["ok1"] is False
        assert out["afterReject"]["ls"] == "false"
        assert out["afterReject"]["badge"] == "Off"
        assert out["afterReject"]["ariaPressed"] == "false"
        assert out["afterReject"]["disabled"] is False
        assert out["afterReject"]["errorsCount"] >= 1
        assert out["afterReject"]["toastsCount"] == 1

        # Second call did NOT start until first settled
        assert out["callsWhileFirstPending"] == [["core.developerMode", "true"]]
        assert out["callsAfterBothDone"] == [
            ["core.developerMode", "true"],
            ["core.developerMode", "false"],
        ]
        assert out["finalDevLs"] == "false"
        assert out["finalDevDisabled"] is False
