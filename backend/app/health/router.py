"""Health check endpoint for SemPKM API.

Health endpoint is intentionally public (no auth required) -- used by
Docker healthchecks and load balancers that cannot provide credentials.
"""

from fastapi import APIRouter, Depends

from app._version import get_build_info
from app.config import settings
from app.dependencies import get_triplestore_client
from app.triplestore.client import TriplestoreClient

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
async def health_check(
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> dict:
    """Check API and triplestore health status.

    Returns:
        Health status with service details and API version.
    """
    triplestore_ok = await client.is_healthy()
    info = get_build_info(settings.app_version)
    return {
        "status": "healthy" if triplestore_ok else "degraded",
        "services": {
            "api": "up",
            "triplestore": "up" if triplestore_ok else "down",
        },
        "version": settings.app_version,
        "display_version": info["display_version"],
        "compact_version": info["compact_version"],
        "channel": info["channel"],
        "git_sha": info["git_sha"],
    }
