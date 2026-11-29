"""Regression tests for Wave 3 workspace-shell fixes (GH #79 wt-lint-sse & GH #80 polish-shell)."""

from __future__ import annotations

from pathlib import Path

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
