"""Shell router serving dashboard pages via Jinja2 templates.

Serves the top-level navigation pages: dashboard, admin, health.
Each endpoint checks for the HX-Request header to decide between full page
rendering and htmx partial block rendering.

Note: /browser/ is now served by app.browser.router (plan 04-04).
"""

import json
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app._version import get_build_info
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.config import settings
from app.hypothesis.doc_feedback import (
    GUIDE_DIR,
    canonical_doc_url,
    canonical_doc_urn,
    extract_guide_slug,
    get_docs_commit_sha,
    resolve_guide_filename,
)

router = APIRouter(tags=["shell"])

# ---------------------------------------------------------------------------
# Guide page data
# ---------------------------------------------------------------------------
# Single source of truth for the Docs & Tutorials page chapter list.
# NOTE: docs/guide/README.md and docs/guide/index.html have their own
# manually-maintained chapter lists. When adding a chapter, update all three.
# See KNOWLEDGE.md "User guide has THREE files that must stay in sync".
# The "Mental Model Reference" pages (model-*.md) are generated from
# models/*/README.md by scripts/sync-model-docs.py -- add a bundled model
# there and list it in all three chapter lists.
#
# Section types:
#   "tours"    — Interactive tutorial cards (onclick navigation)
#   "chapters" — User Guide htmx-loaded markdown chapters
#   "links"    — External reference links (open in new tab)

GUIDE_SECTIONS: list[dict] = [
    {
        "title": "Interactive Tutorials",
        "type": "tours",
        "items": [
            {
                "title": "Welcome to SemPKM",
                "icon": "play-circle",
                "url": "/browser/?tour=welcome",
                "desc": "A quick tour of the workspace \u2014 sidebar, explorer, reading objects, the command palette, and saving your work.",
            },
            {
                "title": "Creating Your First Object",
                "icon": "plus-circle",
                "url": "/browser/?tour=create-object",
                "desc": "Step-by-step guide to choosing a type, filling out the form, and saving your first knowledge object.",
            },
        ],
    },
    {
        "title": "User Guide",
        "type": "chapters",
        "items": [
            {"filename": "01-what-is-sempkm.md", "title": "1. What is SemPKM?", "icon": "info"},
            {"filename": "02-core-concepts.md", "title": "2. Core Concepts", "icon": "layers"},
            {"filename": "03-installation-and-setup.md", "title": "3. Installation and Setup", "icon": "download"},
            {"filename": "04-workspace-interface.md", "title": "4. The Workspace Interface", "icon": "layout-dashboard"},
            {"filename": "05-working-with-objects.md", "title": "5. Working with Objects", "icon": "box"},
            {"filename": "06-edges-and-relationships.md", "title": "6. Edges and Relationships", "icon": "git-branch"},
            {"filename": "07-browsing-and-visualizing.md", "title": "7. Browsing and Visualizing Data", "icon": "eye"},
            {"filename": "08-keyboard-shortcuts.md", "title": "8. Keyboard Shortcuts and Command Palette", "icon": "keyboard"},
            {"filename": "09-understanding-mental-models.md", "title": "9. Understanding Mental Models", "icon": "brain"},
            {"filename": "10-managing-mental-models.md", "title": "10. Managing Mental Models", "icon": "package"},
            {"filename": "11-mental-model-catalog.md", "title": "11. Mental Model Catalog", "icon": "library"},
            {"filename": "12-user-management.md", "title": "12. User Management", "icon": "users"},
            {"filename": "13-webhooks.md", "title": "13. Webhooks", "icon": "webhook"},
            {"filename": "14-settings.md", "title": "14. Settings", "icon": "settings"},
            {"filename": "15-system-health-and-debugging.md", "title": "15. System Health and Debugging", "icon": "activity"},
            {"filename": "16-event-log.md", "title": "16. Understanding the Event Log", "icon": "clock"},
            {"filename": "17-data-model.md", "title": "17. The Data Model", "icon": "database"},
            {"filename": "18-command-api.md", "title": "18. The Command API", "icon": "terminal"},
            {"filename": "19-sparql-endpoint.md", "title": "19. The SPARQL Endpoint", "icon": "search-code"},
            {"filename": "20-creating-mental-models.md", "title": "20. Creating Mental Models", "icon": "plus-square"},
            {"filename": "21-production-deployment.md", "title": "21. Production Deployment", "icon": "server"},
            {"filename": "22-hosted-demo.md", "title": "22. Hosted Demo Instance", "icon": "globe"},
            {"filename": "23-sparql-console.md", "title": "23. SPARQL Console", "icon": "terminal-square"},
            {"filename": "24-keyword-search.md", "title": "24. Keyword Search", "icon": "search"},
            {"filename": "25-vfs.md", "title": "25. Virtual Filesystem (WebDAV)", "icon": "hard-drive"},
            {"filename": "26-obsidian-onboarding.md", "title": "26. Obsidian Import", "icon": "gem"},
            {"filename": "27-notion-import.md", "title": "27. Notion Import", "icon": "file-input"},
            {"filename": "28-spatial-canvas.md", "title": "28. Spatial Canvas", "icon": "move"},
            {"filename": "29-dashboards-and-workflows.md", "title": "29. Dashboards and Workflows", "icon": "gauge"},
            {"filename": "30-app-platform.md", "title": "30. App Platform", "icon": "blocks"},
            {"filename": "31-rss-reader.md", "title": "31. RSS Reader", "icon": "rss"},
            {"filename": "32-personas.md", "title": "32. Workspace Personas", "icon": "user-cog"},
            {"filename": "33-api-surface.md", "title": "33. API Surface", "icon": "plug"},
            {"filename": "34-browser-extension.md", "title": "34. Browser Extension", "icon": "puzzle"},
            {"filename": "35-context-overlay.md", "title": "35. Context Overlay", "icon": "layers"},
            {"filename": "36-ai-features.md", "title": "36. AI Features", "icon": "sparkles"},
            {"filename": "37-linear-sync.md", "title": "37. Linear Sync", "icon": "refresh-cw"},
            {"filename": "38-github-sync.md", "title": "38. GitHub Sync", "icon": "github"},
            {"filename": "39-jira-sync.md", "title": "39. Jira Sync", "icon": "ticket"},
            {"filename": "40-monday-sync.md", "title": "40. Monday.com Sync", "icon": "columns-3"},
            {"filename": "41-google-calendar-sync.md", "title": "41. Google Calendar Sync", "icon": "calendar"},
            {"filename": "42-todoist-sync.md", "title": "42. Todoist Sync", "icon": "check-square"},
            {"filename": "43-outlook-calendar-sync.md", "title": "43. Outlook Calendar Sync", "icon": "mail"},
            {"filename": "44-caldav-calendar-sync.md", "title": "44. CalDAV Calendar Sync", "icon": "calendar-clock"},
            {"filename": "45-asana-sync.md", "title": "45. Asana Sync", "icon": "list-checks"},
            {"filename": "46-mobile-app-context.md", "title": "46. Mobile App & Context", "icon": "smartphone"},
            {"filename": "47-media-scheduler.md", "title": "47. Media Scheduler", "icon": "radio"},
            {"filename": "48-webid-profiles.md", "title": "48. WebID Profiles", "icon": "user-check"},
            {"filename": "49-indieauth.md", "title": "49. IndieAuth", "icon": "shield-check"},
            {"filename": "50-federation.md", "title": "50. Federation and Shared Graphs", "icon": "share-2"},
            {"filename": "51-mcp-server.md", "title": "51. MCP Server", "icon": "cpu"},
            # Appendices
            {"filename": "appendix-a-environment-variables.md", "title": "Appendix A: Environment Variables", "icon": "file-text", "appendix": True},
            {"filename": "appendix-b-keyboard-shortcuts.md", "title": "Appendix B: Keyboard Shortcuts", "icon": "file-text", "appendix": True},
            {"filename": "appendix-c-command-api-reference.md", "title": "Appendix C: Command API Reference", "icon": "file-text", "appendix": True},
            {"filename": "appendix-d-glossary.md", "title": "Appendix D: Glossary", "icon": "book", "appendix": True},
            {"filename": "appendix-e-troubleshooting.md", "title": "Appendix E: Troubleshooting", "icon": "alert-triangle", "appendix": True},
            {"filename": "appendix-f-faq.md", "title": "Appendix F: FAQ", "icon": "help-circle", "appendix": True},
        ],
    },
    {
        # Generated from models/*/README.md by scripts/sync-model-docs.py.
        # Keep in step with docs/guide/index.html and docs/guide/README.md.
        "title": "Mental Model Reference",
        "type": "chapters",
        "items": [
            {"filename": "model-basic-pkm.md", "title": "Basic PKM", "icon": "file-text"},
            {"filename": "model-crm.md", "title": "Personal CRM", "icon": "contact"},
            {"filename": "model-zettelkasten.md", "title": "Zettelkasten+", "icon": "notebook-pen"},
            {"filename": "model-research.md", "title": "Research Workflow", "icon": "flask-conical"},
            {"filename": "model-business-planning.md", "title": "Business Planning", "icon": "briefcase"},
            {"filename": "model-ppv.md", "title": "Pillars, Pipelines & Vaults", "icon": "compass"},
            {"filename": "model-rss-feeds.md", "title": "RSS Feeds", "icon": "rss"},
            {"filename": "model-media-scheduler.md", "title": "Media Scheduler", "icon": "radio"},
            {"filename": "model-agents.md", "title": "Semantic Agents", "icon": "bot"},
            {"filename": "model-personal-finance.md", "title": "Personal Finance", "icon": "landmark"},
            {"filename": "model-notebook-sync.md", "title": "Notebook Sync", "icon": "book-open"},
        ],
    },
    {
        "title": "External References",
        "type": "links",
        "items": [
            {"title": "API Reference (ReDoc)", "icon": "file-text", "url": "/redoc"},
            {"title": "API Reference (Swagger)", "icon": "file-code", "url": "/docs"},
            {"title": "Health Check", "icon": "activity", "url": "/health"},
        ],
    },
]


def _is_htmx_request(request: Request) -> bool:
    """Check if the request is an htmx partial request."""
    return request.headers.get("HX-Request") == "true"


@router.get("/")
async def dashboard(request: Request, user: User = Depends(get_current_user)):
    """Render the dashboard home page."""
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request, "dashboard.html", {"active_page": "home", "user": user}
    )


@router.get("/shortcuts")
async def shortcuts_page(request: Request, user: User = Depends(get_current_user)):
    """Render the keyboard shortcuts reference page."""
    templates = request.app.state.templates
    context = {"active_page": "shortcuts", "user": user}
    if _is_htmx_request(request):
        return templates.TemplateResponse(
            request, "shortcuts.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "shortcuts.html", context)


@router.get("/guide")
async def guide_page(request: Request, user: User = Depends(get_current_user)):
    """Render the Docs & Tutorials hub as a standalone page."""
    templates = request.app.state.templates
    context = {"active_page": "guide", "user": user, "guide_sections": GUIDE_SECTIONS}
    if _is_htmx_request(request):
        return templates.TemplateResponse(request, "guide.html", context, block_name="content")
    return templates.TemplateResponse(request, "guide.html", context)


# Old chapter filenames (before the guide was renumbered to match reading
# order) -> current filenames. Source of truth: docs/guide/legacy-chapter-map.json,
# shared with the public guide viewer.
_LEGACY_MAP_PATH = GUIDE_DIR / "legacy-chapter-map.json"
try:
    LEGACY_GUIDE_FILES: dict[str, str] = json.loads(_LEGACY_MAP_PATH.read_text(encoding="utf-8"))
except (OSError, ValueError):
    LEGACY_GUIDE_FILES = {}


def _all_guide_filenames() -> list[str]:
    return [
        item["filename"]
        for section in GUIDE_SECTIONS
        if section.get("type") == "chapters"
        for item in section.get("items", [])
        if item.get("filename")
    ]


@router.get("/guide/{filename:path}")
async def guide_article(
    filename: str, request: Request, user: User = Depends(get_current_user)
):
    """Render a single user guide article as a standalone page.

    Supports both ``NN-<slug>.md`` filenames and numberless canonical slugs
    (e.g. ``/guide/spatial-canvas`` -> ``28-spatial-canvas.md``), as well as
    301 redirects for legacy renumbered chapters.
    """
    decoded_filename = unquote(str(filename or "")).strip()
    if (
        not decoded_filename
        or "\x00" in filename
        or "\x00" in decoded_filename
        or "\\" in filename
        or "\\" in decoded_filename
        or decoded_filename.startswith("/")
        or Path(decoded_filename).is_absolute()
        or ".." in filename
        or ".." in decoded_filename
        or ".." in Path(decoded_filename).parts
    ):
        raise HTTPException(status_code=404, detail="Guide article not found")

    resolved, is_legacy = resolve_guide_filename(
        filename,
        _all_guide_filenames(),
        legacy_map=LEGACY_GUIDE_FILES,
    )
    if not resolved:
        raise HTTPException(status_code=404, detail="Guide article not found")

    guide_root = GUIDE_DIR.resolve()
    try:
        resolved_path = (guide_root / resolved).resolve()
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Guide article not found") from exc
    if resolved_path == guide_root or not resolved_path.is_relative_to(guide_root):
        raise HTTPException(status_code=404, detail="Guide article not found")

    if is_legacy:
        return RedirectResponse(url=f"/guide/{resolved}", status_code=301)

    effective_filename = resolved
    doc_slug = extract_guide_slug(effective_filename)
    canonical_url = canonical_doc_url(doc_slug)
    doc_uri = canonical_doc_urn(doc_slug)
    docs_commit = get_docs_commit_sha()

    templates = request.app.state.templates
    context = {
        "active_page": "guide",
        "user": user,
        "filename": effective_filename,
        "doc_slug": doc_slug,
        "canonical_url": canonical_url,
        "doc_uri": doc_uri,
        "docs_commit": docs_commit,
    }
    if _is_htmx_request(request):
        return templates.TemplateResponse(
            request, "guide_article.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "guide_article.html", context)


@router.get("/health/")
async def health_page(request: Request, user: User = Depends(get_current_user)):
    """Render the health check page.

    Full page for direct navigation, content block only for htmx partial swap.
    """
    templates = request.app.state.templates
    smtp_configured = bool(settings.smtp_host)
    # Parse database type and path from URL
    db_url = settings.database_url
    if "://" in db_url:
        db_scheme, db_path = db_url.split("://", 1)
    else:
        db_scheme, db_path = db_url, ""
    # Friendly engine name
    if "sqlite" in db_scheme:
        db_engine = "SQLite"
    elif "postgres" in db_scheme:
        db_engine = "PostgreSQL"
    else:
        db_engine = db_scheme
    context = {
        "active_page": "health",
        "app_version": settings.app_version,
        "build_info": get_build_info(settings.app_version),
        "smtp": {
            "configured": smtp_configured,
            "host": settings.smtp_host or "Not configured",
            "port": settings.smtp_port,
            "user": settings.smtp_user or "Not configured",
            "from_email": settings.smtp_from_email or "Not configured",
        },
        "db": {
            "engine": db_engine,
            "path": db_path,
            "url": db_url,
        },
        "triplestore": {
            "url": settings.triplestore_url,
            "repository": settings.repository_id,
            "base_namespace": settings.base_namespace,
        },
        "session_duration_days": settings.session_duration_days,
        "user": user,
    }
    if _is_htmx_request(request):
        return templates.TemplateResponse(
            request, "health.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "health.html", context)
