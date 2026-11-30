"""StateClient — app-scoped key-value state stored in the RDF graph."""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)


class StateClient:
    """Key-value state scoped to an app's named graph.

    State is stored as RDF triples in a per-app named graph via the
    platform's dedicated app state API (``/api/apps/{app_id}/state``).

    Args:
        client: Shared httpx.AsyncClient with platform base_url and auth.
        app_id: App identifier used to construct the state graph IRI.
    """

    STATE_GRAPH_TEMPLATE = "urn:sempkm:app:{app_id}:state"

    def __init__(self, client: httpx.AsyncClient, app_id: str) -> None:
        self._client = client
        self.app_id = app_id
        self.graph_iri = self.STATE_GRAPH_TEMPLATE.format(app_id=app_id)

    async def get(self, key: str) -> str | None:
        """Retrieve a value by key from the app state graph.

        Args:
            key: State key to look up.

        Returns:
            The value string, or None if the key doesn't exist.
        """
        logger.debug("state get key=%s from %s", key, self.graph_iri)
        resp = await self._client.get(
            f"/api/apps/{self.app_id}/state",
            params={"key": key},
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
        return data.get("value")

    async def set(self, key: str, value: str) -> None:
        """Set a key-value pair in the app state graph.

        Args:
            key: State key to set.
            value: Value string to store.
        """
        logger.debug("state set key=%s in %s", key, self.graph_iri)
        resp = await self._client.put(
            f"/api/apps/{self.app_id}/state",
            json={"key": key, "value": value},
        )
        resp.raise_for_status()
