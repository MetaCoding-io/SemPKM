"""Async httpx client and response parsers for the Hypothes.is API."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from app.config import TIMEOUT_FEDERATION, settings
from app.security.ssrf import validate_outbound_url

from .schemas import (
    DEFAULT_HYPOTHESIS_API_BASE,
    HypothesisAnnotationItem,
    HypothesisTestResponse,
)

logger = logging.getLogger(__name__)


def validate_hypothesis_base_url(raw_url: str | None) -> str:
    """Normalize and SSRF-validate a Hypothes.is API base URL."""
    cleaned = str(raw_url or "").strip().rstrip("/")
    if not cleaned:
        cleaned = DEFAULT_HYPOTHESIS_API_BASE
    validate_outbound_url(cleaned)
    return cleaned


def normalize_hypothesis_user(username: str | None) -> str:
    """Normalize a bare Hypothes.is username into ``acct:user@hypothes.is``."""
    raw = str(username or "").strip()
    if not raw:
        return ""
    if raw.startswith("acct:") or "@" in raw:
        return raw if raw.startswith("acct:") else f"acct:{raw}"
    return f"acct:{raw}@hypothes.is"


def parse_hypothesis_annotation(raw: dict[str, Any]) -> HypothesisAnnotationItem:
    """Parse a raw Hypothes.is API annotation JSON object."""
    ann_id = str(raw.get("id") or "").strip()
    if not ann_id:
        raise ValueError("Hypothesis annotation missing required 'id' field")

    uri = str(raw.get("uri") or "").strip()
    text = str(raw.get("text") or "").strip()
    raw_tags = raw.get("tags") or []
    tags: list[str] = []
    if isinstance(raw_tags, list):
        for tag in raw_tags:
            t = str(tag or "").strip()
            if t and t not in tags:
                tags.append(t)

    doc = raw.get("document") if isinstance(raw.get("document"), dict) else {}
    raw_titles = doc.get("title")
    document_title = ""
    if isinstance(raw_titles, list) and raw_titles:
        document_title = str(raw_titles[0] or "").strip()
    elif isinstance(raw_titles, str):
        document_title = raw_titles.strip()

    document_links: list[str] = []
    for link_entry in doc.get("link") or []:
        if isinstance(link_entry, dict):
            href = str(link_entry.get("href") or "").strip()
            if href and href not in document_links:
                document_links.append(href)
        elif isinstance(link_entry, str) and link_entry.strip():
            document_links.append(link_entry.strip())

    exact = ""
    prefix = ""
    suffix = ""
    start: int | None = None
    end: int | None = None
    source_url = uri

    targets = raw.get("target") or []
    if isinstance(targets, list) and targets:
        first_target = targets[0] if isinstance(targets[0], dict) else {}
        if first_target.get("source"):
            source_url = str(first_target.get("source") or "").strip() or uri
        selectors = first_target.get("selector") or []
        if isinstance(selectors, list):
            for sel in selectors:
                if not isinstance(sel, dict):
                    continue
                sel_type = str(sel.get("type") or "").strip()
                if sel_type == "TextQuoteSelector":
                    exact = str(sel.get("exact") or "")
                    prefix = str(sel.get("prefix") or "")
                    suffix = str(sel.get("suffix") or "")
                elif sel_type == "TextPositionSelector":
                    try:
                        if sel.get("start") is not None:
                            start = int(sel["start"])
                        if sel.get("end") is not None:
                            end = int(sel["end"])
                    except (TypeError, ValueError):
                        pass

    return HypothesisAnnotationItem(
        id=ann_id,
        uri=uri or source_url,
        text=text,
        tags=tags,
        user=str(raw.get("user") or "").strip(),
        group=str(raw.get("group") or "__world__").strip() or "__world__",
        created=str(raw.get("created") or "").strip(),
        updated=str(raw.get("updated") or raw.get("created") or "").strip(),
        document_title=document_title,
        document_links=document_links,
        exact=exact,
        prefix=prefix,
        suffix=suffix,
        start=start,
        end=end,
        source_url=source_url or uri,
    )


def parse_hypothesis_search_response(payload: Any) -> tuple[list[HypothesisAnnotationItem], int | None]:
    """Parse either a Hypothesis ``/api/search`` payload or a raw list of annotations."""
    if isinstance(payload, str):
        stripped = payload.strip()
        if not stripped:
            return ([], 0)
        payload = json.loads(stripped)

    total: int | None = None
    if isinstance(payload, dict):
        rows = payload.get("rows")
        if rows is None and "id" in payload:
            rows = [payload]
        if not isinstance(rows, list):
            raise ValueError("Hypothesis search payload must contain a 'rows' list")
        if payload.get("total") is not None:
            try:
                total = int(payload["total"])
            except (TypeError, ValueError):
                total = None
    elif isinstance(payload, list):
        rows = payload
        total = len(rows)
    else:
        raise ValueError("Unsupported Hypothesis payload format")

    items: list[HypothesisAnnotationItem] = []
    for row in rows:
        if isinstance(row, dict):
            items.append(parse_hypothesis_annotation(row))
    return (items, total)


class HypothesisClient:
    """Async httpx client for the Hypothes.is REST API."""

    def __init__(
        self,
        *,
        api_base_url: str = DEFAULT_HYPOTHESIS_API_BASE,
        api_token: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        validate_url: bool = True,
    ) -> None:
        raw_base = str(api_base_url or "").strip().rstrip("/") or DEFAULT_HYPOTHESIS_API_BASE
        if validate_url:
            self.api_base_url = validate_hypothesis_base_url(raw_base)
        else:
            self.api_base_url = raw_base
        self.api_token = (api_token or "").strip() or None
        self._http_client = http_client
        self._validate_url = validate_url

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": f"SemPKM/{settings.app_version}",
        }
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    async def test_connection(self) -> HypothesisTestResponse:
        """Verify credentials and connectivity against ``/profile`` (or ``/search``)."""
        if self._validate_url:
            validate_hypothesis_base_url(self.api_base_url)

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(
            timeout=TIMEOUT_FEDERATION, follow_redirects=False
        )
        try:
            resp = await client.get(
                f"{self.api_base_url}/profile",
                headers=self._headers(),
            )
            if resp.status_code == 404:
                resp = await client.get(
                    f"{self.api_base_url}/search",
                    params={"limit": 1},
                    headers=self._headers(),
                )
            if resp.status_code in (401, 403):
                return HypothesisTestResponse(
                    ok=False,
                    message=f"Authentication failed (HTTP {resp.status_code}). Check your Hypothes.is API token.",
                )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            userid = data.get("userid") if isinstance(data, dict) else None
            user_info = data.get("user_info") if isinstance(data, dict) else None
            display_name = (
                user_info.get("display_name")
                if isinstance(user_info, dict)
                else None
            )
            msg = (
                f"Connected as {userid}"
                if userid
                else "Connected to Hypothes.is API"
            )
            return HypothesisTestResponse(
                ok=True,
                message=msg,
                userid=userid,
                display_name=display_name,
            )
        except Exception as exc:
            return HypothesisTestResponse(
                ok=False,
                message=f"Connection error: {exc}",
            )
        finally:
            if owns_client:
                await client.aclose()

    async def search_annotations(
        self,
        *,
        user: str | None = None,
        group: str | None = None,
        uri: str | None = None,
        since: str | None = None,
        page_size: int = 200,
        max_pages: int = 10,
        incremental: bool = True,
    ) -> tuple[list[HypothesisAnnotationItem], int]:
        """Paginate ``GET /search?sort=updated&order=desc`` incrementally."""
        if self._validate_url:
            validate_hypothesis_base_url(self.api_base_url)

        norm_user = normalize_hypothesis_user(user)
        clean_group = str(group or "").strip()
        clean_uri = str(uri or "").strip()

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(
            timeout=TIMEOUT_FEDERATION, follow_redirects=False
        )

        collected: list[HypothesisAnnotationItem] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        offset = 0
        limit = max(1, min(int(page_size), 200))

        try:
            for _ in range(max(1, int(max_pages))):
                params: dict[str, Any] = {
                    "sort": "updated",
                    "order": "desc",
                    "limit": limit,
                    "offset": offset,
                }
                if norm_user:
                    params["user"] = norm_user
                if clean_group and clean_group.lower() != "all":
                    params["group"] = clean_group
                if clean_uri:
                    params["uri"] = clean_uri

                resp = await client.get(
                    f"{self.api_base_url}/search",
                    params=params,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                page_items, total = parse_hypothesis_search_response(resp.json())
                pages_fetched += 1

                if not page_items:
                    break

                reached_cutoff = False
                for item in page_items:
                    if incremental and since and item.updated and item.updated < since:
                        reached_cutoff = True
                        break
                    if item.id not in seen_ids:
                        seen_ids.add(item.id)
                        collected.append(item)

                if reached_cutoff:
                    break

                offset += len(page_items)
                if total is not None and offset >= total:
                    break
                if len(page_items) < limit:
                    break

            return (collected, pages_fetched)
        finally:
            if owns_client:
                await client.aclose()
