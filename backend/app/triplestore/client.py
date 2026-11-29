"""RDF4J triplestore client wrapper using httpx.AsyncClient.

Provides async methods for SPARQL query/update, health checks, and
transaction management against an RDF4J REST API endpoint.

Uses application/x-www-form-urlencoded for SPARQL operations per RDF4J
protocol requirements (not raw SPARQL body).
"""

import time

import httpx
from opentelemetry import trace

from app.config import TIMEOUT_DEFAULT
from app.middleware.timing import record_sparql_timing

tracer = trace.get_tracer("sempkm.triplestore")


class TriplestoreClient:
    """Async client for RDF4J triplestore operations."""

    def __init__(self, base_url: str, repository_id: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.repository_id = repository_id
        self._repo_url = f"{self.base_url}/repositories/{self.repository_id}"
        self._client = httpx.AsyncClient(timeout=TIMEOUT_DEFAULT)

    async def is_healthy(self) -> bool:
        """Check if the triplestore repository is reachable.

        GET {base_url}/repositories/{repo_id}/size returns 200 if the
        repository exists and is operational.
        """
        try:
            resp = await self._client.get(f"{self._repo_url}/size")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def query(self, sparql: str) -> dict:
        """Execute a SPARQL SELECT/ASK query and return parsed JSON results.

        POST to {base_url}/repositories/{repo_id} with form-encoded query.
        Raises httpx.TimeoutException if the query exceeds the 30s timeout.
        """
        with tracer.start_as_current_span("sparql.query") as span:
            span.set_attribute("sparql.type", "SELECT")
            span.set_attribute("sparql.text", sparql[:500])
            t0 = time.monotonic()
            resp = await self._client.post(
                self._repo_url,
                data={"query": sparql},
                headers={"Accept": "application/sparql-results+json"},
            )
            resp.raise_for_status()
            record_sparql_timing("sparql.query", (time.monotonic() - t0) * 1000.0)
            result = resp.json()
            span.set_attribute(
                "sparql.result_count",
                len(result.get("results", {}).get("bindings", [])),
            )
            return result

    async def update(self, sparql: str) -> None:
        """Execute a SPARQL UPDATE (INSERT/DELETE).

        POST to {base_url}/repositories/{repo_id}/statements with
        form-encoded update.
        Raises httpx.TimeoutException if the update exceeds the 30s timeout.
        """
        with tracer.start_as_current_span("sparql.update") as span:
            span.set_attribute("sparql.type", "UPDATE")
            span.set_attribute("sparql.text", sparql[:500])
            t0 = time.monotonic()
            resp = await self._client.post(
                f"{self._repo_url}/statements",
                data={"update": sparql},
            )
            resp.raise_for_status()
            record_sparql_timing("sparql.update", (time.monotonic() - t0) * 1000.0)

    async def begin_transaction(self) -> str:
        """Begin an RDF4J transaction.

        POST to {base_url}/repositories/{repo_id}/transactions.
        Returns the transaction URL from the Location header.
        """
        resp = await self._client.post(
            f"{self._repo_url}/transactions",
        )
        resp.raise_for_status()
        txn_url = resp.headers.get("Location") or str(resp.url)
        return txn_url

    async def commit_transaction(self, txn_url: str) -> None:
        """Commit an RDF4J transaction.

        PUT to the transaction URL with action=COMMIT.
        """
        resp = await self._client.put(
            txn_url,
            params={"action": "COMMIT"},
        )
        resp.raise_for_status()

    async def rollback_transaction(self, txn_url: str) -> None:
        """Rollback an RDF4J transaction.

        DELETE the transaction URL.
        """
        resp = await self._client.delete(txn_url)
        resp.raise_for_status()

    async def transaction_update(self, txn_url: str, sparql: str) -> None:
        """Execute a SPARQL UPDATE within a transaction.

        PUT to the transaction URL with raw SPARQL body and
        Content-Type: application/sparql-update. RDF4J transaction
        endpoints require raw SPARQL (not form-encoded) for updates.
        """
        resp = await self._client.put(
            txn_url,
            content=sparql,
            params={"action": "UPDATE"},
            headers={"Content-Type": "application/sparql-update"},
        )
        resp.raise_for_status()

    async def transaction_query(self, txn_url: str, sparql: str) -> dict:
        """Execute a SPARQL query within a transaction.

        POST to the transaction URL with form-encoded query and action=QUERY.
        """
        resp = await self._client.post(
            txn_url,
            data={"query": sparql},
            params={"action": "QUERY"},
            headers={"Accept": "application/sparql-results+json"},
        )
        resp.raise_for_status()
        return resp.json()

    async def construct(self, sparql: str) -> bytes:
        """Execute a SPARQL CONSTRUCT and return raw Turtle bytes.

        POST to {base_url}/repositories/{repo_id} with form-encoded query
        and Accept: text/turtle to get Turtle-serialized results.
        """
        with tracer.start_as_current_span("sparql.construct") as span:
            span.set_attribute("sparql.type", "CONSTRUCT")
            span.set_attribute("sparql.text", sparql[:500])
            t0 = time.monotonic()
            resp = await self._client.post(
                self._repo_url,
                data={"query": sparql},
                headers={"Accept": "text/turtle"},
            )
            resp.raise_for_status()
            record_sparql_timing("sparql.construct", (time.monotonic() - t0) * 1000.0)
            return resp.content

    async def insert_graph(self, turtle_data: str | bytes, graph_iri: str) -> None:
        """Insert Turtle data into a named graph via RDF4J Graph Store protocol.

        POST to {repo_url}/statements?context=<graph_iri> with Turtle body.
        This avoids SPARQL INSERT DATA parsing issues with blank nodes
        by sending the data directly as Turtle content.
        """
        raw_bytes = (
            turtle_data.encode("utf-8")
            if isinstance(turtle_data, str)
            else turtle_data
        )
        with tracer.start_as_current_span("sparql.insert_graph") as span:
            span.set_attribute("sparql.type", "INSERT_GRAPH")
            span.set_attribute("sparql.graph_iri", graph_iri)
            span.set_attribute("sparql.data_size", len(turtle_data))
            if not raw_bytes.strip():
                return
            t0 = time.monotonic()
            resp = await self._client.post(
                f"{self._repo_url}/statements",
                content=raw_bytes,
                params={"context": f"<{graph_iri}>"},
                headers={"Content-Type": "text/turtle; charset=utf-8"},
            )
            resp.raise_for_status()
            record_sparql_timing(
                "sparql.insert_graph", (time.monotonic() - t0) * 1000.0
            )

    async def close(self) -> None:
        """Close the underlying httpx client."""
        await self._client.aclose()
