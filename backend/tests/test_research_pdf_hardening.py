"""Hardening tests for research.py PDF upload, zlib decompression cap, and index locking (GH #104)."""

from __future__ import annotations

import json
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.browser import research as research_mod
from app.browser.research import (
    bind_pdf_to_paper,
    extract_pdf_metadata_and_text,
    get_pdf_path_for_paper,
    stage_pdf_bytes,
)
from tests.test_research_workflow import _build_test_app, build_minimal_pdf


class TestMultipartMagicBytes:
    @pytest.mark.asyncio
    async def test_import_rejects_non_pdf_multipart_upload(self, tmp_path: Path, monkeypatch):
        app, committed_triples, _ = _build_test_app(tmp_path, monkeypatch)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/browser/research/import",
                data={"title": "Not A Real PDF"},
                files={"pdf_file": ("fake.pdf", b"<html><script>alert(1)</script></html>", "application/pdf")},
            )
            assert resp.status_code == 400
            assert "%PDF-" in resp.json()["detail"]
            assert committed_triples == []

    def test_stage_pdf_bytes_rejects_non_pdf_magic(self, tmp_path: Path):
        with pytest.raises(ValueError, match="%PDF-"):
            stage_pdf_bytes(b"PK\x03\x04not-a-pdf", pdf_dir=tmp_path)

    @pytest.mark.asyncio
    async def test_import_accepts_valid_multipart_pdf(self, tmp_path: Path, monkeypatch):
        app, _, _ = _build_test_app(tmp_path, monkeypatch)
        pdf_bytes = build_minimal_pdf(title="Direct Multipart Paper")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/browser/research/import",
                data={"title": "Direct Multipart Paper"},
                files={"pdf_file": ("paper.pdf", pdf_bytes, "application/pdf")},
            )
            assert resp.status_code == 201
            payload = resp.json()
            assert payload["hasPdf"] is True
            assert get_pdf_path_for_paper(payload["iri"], pdf_dir=tmp_path / "pdfs") is not None


class TestZlibDecompressionCap:
    def test_multi_stream_cap_never_passes_zero_unlimited_to_zlib(self, monkeypatch):
        # Set tight cap (200 bytes) across two compressed streams
        monkeypatch.setattr(research_mod, "MAX_PDF_STREAM_DECOMPRESSED", 200)

        stream1_raw = b"BT /F1 12 Tf 72 720 Td (" + (b"A" * 190) + b") Tj ET"
        stream2_raw = b"BT /F1 12 Tf 72 700 Td (SECOND_STREAM_SHOULD_NOT_UNCAP) Tj ET"
        assert len(stream1_raw) > 200  # forces stream1 to hit 200-byte cap

        z1 = zlib.compress(stream1_raw)
        z2 = zlib.compress(stream2_raw)
        pdf_bytes = (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Length " + str(len(z1)).encode("ascii") + b" /Filter /FlateDecode >>\nstream\n"
            + z1 + b"\nendstream\nendobj\n"
            b"2 0 obj\n<< /Length " + str(len(z2)).encode("ascii") + b" /Filter /FlateDecode >>\nstream\n"
            + z2 + b"\nendstream\nendobj\n%%EOF\n"
        )

        # Spy on zlib.decompressobj to ensure max_length is never 0
        observed_max_lengths: list[int] = []
        real_decompressobj = zlib.decompressobj

        class _SpyDecomp:
            def __init__(self):
                self._inner = real_decompressobj()

            def decompress(self, data: bytes, max_length: int = 0) -> bytes:
                observed_max_lengths.append(max_length)
                assert max_length > 0, "zlib.decompress must never be called with max_length=0 (unlimited)"
                return self._inner.decompress(data, max_length)

            def flush(self) -> bytes:
                return self._inner.flush()

            @property
            def unconsumed_tail(self) -> bytes:
                return self._inner.unconsumed_tail

        monkeypatch.setattr(research_mod.zlib, "decompressobj", _SpyDecomp)

        meta = extract_pdf_metadata_and_text(pdf_bytes, filename="capped.pdf")
        assert observed_max_lengths == [200]
        assert "SECOND_STREAM_SHOULD_NOT_UNCAP" not in meta["body"]

    def test_exact_cap_on_first_stream_stops_before_second_stream(self, monkeypatch):
        stream1_raw = b"BT (FIRST_STREAM_EXACT) Tj ET"
        stream2_raw = b"BT (SECOND_STREAM_LEAKED) Tj ET"
        monkeypatch.setattr(research_mod, "MAX_PDF_STREAM_DECOMPRESSED", len(stream1_raw))

        z1 = zlib.compress(stream1_raw)
        z2 = zlib.compress(stream2_raw)
        pdf_bytes = (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Length " + str(len(z1)).encode("ascii") + b" /Filter /FlateDecode >>\nstream\n"
            + z1 + b"\nendstream\nendobj\n"
            b"2 0 obj\n<< /Length " + str(len(z2)).encode("ascii") + b" /Filter /FlateDecode >>\nstream\n"
            + z2 + b"\nendstream\nendobj\n%%EOF\n"
        )

        meta = extract_pdf_metadata_and_text(pdf_bytes, filename="exact.pdf")
        assert "FIRST_STREAM_EXACT" in meta["body"]
        assert "SECOND_STREAM_LEAKED" not in meta["body"]


class TestPdfIndexConcurrency:
    def test_concurrent_bind_pdf_to_paper_preserves_all_entries(self, tmp_path: Path):
        pdf_bytes = build_minimal_pdf()
        token = stage_pdf_bytes(pdf_bytes, pdf_dir=tmp_path)

        total_papers = 40
        iris = [f"https://example.org/data/Paper/{i}" for i in range(total_papers)]

        def _bind(iri: str) -> bool:
            return bind_pdf_to_paper(iri, token, pdf_dir=tmp_path)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_bind, iris))

        assert all(results)
        index_data = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
        assert len(index_data) == total_papers
        for iri in iris:
            assert index_data[iri] == token
        # No leftover temp files
        leftover_tmps = list(tmp_path.glob(".index.json.*.tmp"))
        assert leftover_tmps == []
