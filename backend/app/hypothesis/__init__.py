"""Hypothes.is Web & PDF Annotation integration package (GH #121)."""

from .router import api_router as hypothesis_api_router
from .router import browser_router as hypothesis_browser_router

__all__ = ["hypothesis_api_router", "hypothesis_browser_router"]
