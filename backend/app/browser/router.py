"""Browser router coordinator.

Thin assembler that mounts all browser sub-routers under the /browser
prefix.  Individual route handlers live in their own domain modules:
settings, pages, workspace, objects, events, search, ontology.
"""

from fastapi import APIRouter

from app.ontology.router import ontology_router

from .apps import apps_router
from .attachments import attachments_router
from .comments import comments_router
from .daily_notes import daily_notes_router
from .events import events_router
from .favorites import favorites_router
from .objects import objects_router
from .pages import pages_router
from .quickwins import quickwins_api_router, quickwins_router
from .research import research_router
from .search import search_router
from .settings import settings_router
from .sparql_result import sparql_result_router
from .workspace import workspace_router

_browser_router = APIRouter(prefix="/browser", tags=["browser"])

# Include order: settings, ontology, attachments, comments, sparql-result, apps,
# and quickwins before objects because objects_router has catch-all :path
# patterns that would consume their URLs.
_browser_router.include_router(settings_router)
_browser_router.include_router(ontology_router)
_browser_router.include_router(attachments_router)
_browser_router.include_router(comments_router)
_browser_router.include_router(sparql_result_router)
_browser_router.include_router(apps_router)
_browser_router.include_router(quickwins_router)
_browser_router.include_router(daily_notes_router)
_browser_router.include_router(research_router)
_browser_router.include_router(objects_router)
_browser_router.include_router(pages_router)
_browser_router.include_router(workspace_router)
_browser_router.include_router(events_router)
_browser_router.include_router(search_router)
_browser_router.include_router(favorites_router)

router = APIRouter(tags=["browser"])
router.include_router(_browser_router)
router.include_router(quickwins_api_router)
