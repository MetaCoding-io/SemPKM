"""Tests for Obsidian /browser/import revisit with warnings (GH #86 / obs-import-revisit)."""

import json
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jinja2_fragments.fastapi import Jinja2Blocks

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.obsidian import router as obsidian_router_module
from app.obsidian.models import ScanWarning, VaultScanResult
from app.template_helpers import init_template_helpers

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "app" / "templates"


def _make_test_app(user: User) -> FastAPI:
    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    app.state.templates = templates
    init_template_helpers(app)
    app.include_router(obsidian_router_module.router)
    app.dependency_overrides[get_current_user] = lambda: user
    return app


def test_import_page_revisit_with_warnings_renders_without_error(tmp_path: Path, monkeypatch):
    """GET /browser/import reloads scan_result.json with warnings and populates warning_categories."""
    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "owner@example.com"
    user.role = "owner"
    user.display_name = "Owner"

    import_ts = "1700000000"
    import_id = f"{user.id}_{import_ts}"
    user_dir = tmp_path / str(user.id) / import_ts
    user_dir.mkdir(parents=True)

    scan_result = VaultScanResult(
        vault_name="Test Vault",
        import_id=import_id,
        extract_path=str(user_dir / "vault"),
        total_files=2,
        markdown_files=2,
        attachment_files=0,
        other_files=0,
        folders=1,
        warnings=[
            ScanWarning(
                severity="warning",
                category="empty_note",
                message="Note is empty",
                file_path="empty.md",
            ),
            ScanWarning(
                severity="warning",
                category="broken_link",
                message="Target [[Missing]] not found",
                file_path="note.md",
            ),
        ],
        scan_duration_seconds=0.1,
    )
    (user_dir / "scan_result.json").write_text(json.dumps(scan_result.to_dict()))

    monkeypatch.setattr(obsidian_router_module, "IMPORTS_DIR", tmp_path)

    app = _make_test_app(user)
    client = TestClient(app)

    # Full page revisit
    resp = client.get("/browser/import")
    assert resp.status_code == 200
    assert "Warnings (2)" in resp.text
    assert "Empty Note (1)" in resp.text
    assert "Broken Link (1)" in resp.text
    assert "empty.md" in resp.text
    assert "note.md" in resp.text

    # HTMX partial revisit
    htmx_resp = client.get("/browser/import", headers={"HX-Request": "true"})
    assert htmx_resp.status_code == 200
    assert "Warnings (2)" in htmx_resp.text
    assert "Empty Note (1)" in htmx_resp.text
