"""Unit tests for Obsidian date/dateTime sanitization and _to_rdf_value() typing (kbe-dt / GH #78).

Covers all malformed date-prefixed note title examples from KNOWN-BACKEND-ERRORS.md,
strict ISO-8601 validation in object_create._to_rdf_value(), and Obsidian ImportExecutor
frontmatter sanitization when mapping to date, dateTime, and non-date properties.
"""

import logging
import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest")

from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from rdflib import Literal
from rdflib.namespace import XSD

from app.commands.handlers.object_create import _to_rdf_value
from app.obsidian.executor import ImportExecutor, sanitize_obsidian_property_value
from app.obsidian.models import (
    MappingConfig,
    PropertyMapping,
    TypeMapping,
    VaultScanResult,
)
from app.services.shapes import NodeShapeForm, PropertyShape


# All 10 malformed examples documented in .gsd/design/KNOWN-BACKEND-ERRORS.md
MALFORMED_DATETIME_EXAMPLES = [
    ("2020-04-17 Event on Dataview w Tres Brenan", "2020-04-17"),
    ("2015-02-20 Habit Concepts and Theory", "2015-02-20"),
    ("2025-04-10 Emily's event for the LYT Community", "2025-04-10"),
    (
        "2025-04-10 Showcase the enhanced mobile experience with the LYT Wayfinders",
        "2025-04-10",
    ),
    ("2023-11-28 LYT Team", "2023-11-28"),
    ("2023-11-29 LYT Team", "2023-11-29"),
    ("2024-07-12 LYT Team", "2024-07-12"),
    ("2025-04-07 Team Mtg", "2025-04-07"),
    ("2025-04-14 Mtg w Team", "2025-04-14"),
    ("2025-11-23 Mtg w LYT Team on IDV Pro 2.5 Launch", "2025-11-23"),
]


class TestToRdfValueDateHandling:
    """Tests for strict ISO-8601 detection in object_create._to_rdf_value()."""

    @pytest.mark.parametrize("raw_value,_expected_date", MALFORMED_DATETIME_EXAMPLES)
    def test_malformed_date_titled_strings_stay_plain_literals(
        self, raw_value: str, _expected_date: str, caplog: pytest.LogCaptureFixture
    ):
        """Strings starting with YYYY-MM-DD and containing 'T' later in a note title
        must NOT be typed as xsd:dateTime and must emit zero rdflib warnings."""
        with caplog.at_level(logging.WARNING, logger="rdflib.term"):
            lit = _to_rdf_value(raw_value)

        assert isinstance(lit, Literal)
        assert lit.datatype is None
        assert str(lit) == raw_value
        assert lit.toPython() == raw_value
        assert "Invalid isoformat string" not in caplog.text

    @pytest.mark.parametrize(
        "bad_value",
        [
            "2020-04-17TEvent on Dataview",
            "2025-01-15T10:30:00 Trailing Text",
            "2025-13-45T00:00:00Z",
            "2025-13-45",
            "2025-ab-cd",
            "2025-01-15 10:30:00",
        ],
    )
    def test_invalid_iso_variants_stay_plain_literals(
        self, bad_value: str, caplog: pytest.LogCaptureFixture
    ):
        """Invalid date/datetime strings stay plain string literals without warnings."""
        with caplog.at_level(logging.WARNING, logger="rdflib.term"):
            lit = _to_rdf_value(bad_value)

        assert isinstance(lit, Literal)
        assert lit.datatype is None
        assert str(lit) == bad_value
        assert "Invalid isoformat string" not in caplog.text

    @pytest.mark.parametrize(
        "valid_dt",
        [
            "2025-01-15T10:30:00Z",
            "2025-01-15T10:30:00+00:00",
            "2025-01-15T10:30:00",
            "2025-01-15T10:30:00.123456-05:00",
        ],
    )
    def test_valid_iso_datetimes_become_xsd_datetime(
        self, valid_dt: str, caplog: pytest.LogCaptureFixture
    ):
        """Valid ISO 8601 datetimes become xsd:dateTime literals and cast cleanly."""
        with caplog.at_level(logging.WARNING, logger="rdflib.term"):
            lit = _to_rdf_value(valid_dt)

        assert isinstance(lit, Literal)
        assert lit.datatype == XSD.dateTime
        assert isinstance(lit.toPython(), datetime)
        assert not caplog.records

    def test_valid_iso_date_becomes_xsd_date(self, caplog: pytest.LogCaptureFixture):
        """Valid YYYY-MM-DD strings become xsd:date literals."""
        with caplog.at_level(logging.WARNING, logger="rdflib.term"):
            lit = _to_rdf_value("2025-01-15")

        assert isinstance(lit, Literal)
        assert lit.datatype == XSD.date
        assert lit.toPython() == date(2025, 1, 15)
        assert not caplog.records

    def test_python_date_and_datetime_objects(self):
        """Python datetime/date values map to xsd:dateTime / xsd:date Literals."""
        dt = datetime(2025, 1, 15, 10, 30, tzinfo=timezone.utc)
        dt_lit = _to_rdf_value(dt)
        assert dt_lit.datatype == XSD.dateTime
        assert dt_lit.toPython() == dt

        d = date(2025, 1, 15)
        d_lit = _to_rdf_value(d)
        assert d_lit.datatype == XSD.date
        assert d_lit.toPython() == d


class TestObsidianDateSanitization:
    """Tests for sanitize_obsidian_property_value() and ImportExecutor."""

    @pytest.mark.parametrize("raw_value,expected_date", MALFORMED_DATETIME_EXAMPLES)
    def test_sanitize_extracts_iso_datetime_for_datetime_property(
        self, raw_value: str, expected_date: str
    ):
        """When mapped to an xsd:dateTime property (e.g. dcterms:created), leading YYYY-MM-DD
        is extracted into a valid xsd:dateTime string with no trailing title text."""
        cleaned = sanitize_obsidian_property_value(
            raw_value, "dcterms:created", expected_datatype=str(XSD.dateTime)
        )
        assert cleaned == f"{expected_date}T00:00:00+00:00"
        lit = _to_rdf_value(cleaned)
        assert lit.datatype == XSD.dateTime
        assert isinstance(lit.toPython(), datetime)

    @pytest.mark.parametrize("raw_value,expected_date", MALFORMED_DATETIME_EXAMPLES)
    def test_sanitize_extracts_iso_date_for_date_property(
        self, raw_value: str, expected_date: str
    ):
        """When mapped to an xsd:date property (e.g. bpkm:dueDate), leading YYYY-MM-DD is extracted."""
        cleaned = sanitize_obsidian_property_value(
            raw_value,
            "urn:sempkm:model:basic-pkm:dueDate",
            expected_datatype=str(XSD.date),
        )
        assert cleaned == expected_date
        lit = _to_rdf_value(cleaned)
        assert lit.datatype == XSD.date

    @pytest.mark.parametrize("raw_value,_expected_date", MALFORMED_DATETIME_EXAMPLES)
    def test_sanitize_preserves_full_text_for_non_date_property(
        self, raw_value: str, _expected_date: str
    ):
        """When mapped to a non-date property (e.g. dcterms:source), full text is kept and
        _to_rdf_value stores it as a plain string literal."""
        cleaned = sanitize_obsidian_property_value(raw_value, "dcterms:source")
        assert cleaned == raw_value
        lit = _to_rdf_value(cleaned)
        assert lit.datatype is None
        assert str(lit) == raw_value

    def test_sanitize_wikilink_date_title_and_space_separated_datetime(self):
        """Wiki-linked dates and YAML space-separated datetimes normalize cleanly."""
        assert (
            sanitize_obsidian_property_value(
                "[[2023-11-28 LYT Team]]", "dcterms:created"
            )
            == "2023-11-28T00:00:00+00:00"
        )
        assert (
            sanitize_obsidian_property_value(
                "[[2023-11-28 LYT Team|Nov 28 Team]]",
                "urn:sempkm:model:basic-pkm:dueDate",
            )
            == "2023-11-28"
        )
        assert (
            sanitize_obsidian_property_value(
                "2023-11-28 14:30:00", "dcterms:created"
            )
            == "2023-11-28T14:30:00"
        )

    def test_sanitize_python_yaml_dates_and_empty_values(self):
        """PyYAML-parsed date/datetime objects, None, and unparseable strings behave safely."""
        assert (
            sanitize_obsidian_property_value(date(2024, 7, 12), "dcterms:created")
            == "2024-07-12T00:00:00+00:00"
        )
        assert (
            sanitize_obsidian_property_value(
                datetime(2024, 7, 12, 9, 15, 0),
                "urn:sempkm:model:basic-pkm:dueDate",
            )
            == "2024-07-12"
        )
        assert sanitize_obsidian_property_value(None, "dcterms:created") is None
        assert sanitize_obsidian_property_value("", "dcterms:created") is None
        assert sanitize_obsidian_property_value("TBD", "dcterms:created") is None

    @pytest.mark.asyncio
    async def test_import_executor_end_to_end_sanitizes_dates_without_warnings(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """ImportExecutor produces valid xsd:dateTime/xsd:date and plain literals with zero rdflib warnings."""
        extract_path = tmp_path / "extract"
        vault_dir = extract_path / "TestVault"
        (vault_dir / ".obsidian").mkdir(parents=True)
        (vault_dir / "Notes").mkdir(parents=True)

        (vault_dir / "Notes" / "2020-04-17 Event on Dataview w Tres Brenan.md").write_text(
            "---\n"
            "created: '2020-04-17 Event on Dataview w Tres Brenan'\n"
            "due: '2023-11-28 LYT Team'\n"
            "meeting: '2025-11-23 Mtg w LYT Team on IDV Pro 2.5 Launch'\n"
            "empty_field:\n"
            "---\n"
            "Body text here.\n",
            encoding="utf-8",
        )

        import_dir = tmp_path / "import"
        import_dir.mkdir()

        note_type = "urn:sempkm:model:basic-pkm:Note"
        mapping = MappingConfig(
            type_mappings={
                "Notes|folder:Notes": TypeMapping(
                    target_type_iri=note_type, target_type_label="Note"
                )
            },
            property_mappings={
                note_type: {
                    "created": PropertyMapping(
                        target_property_iri="http://purl.org/dc/terms/created",
                        target_property_label="Created",
                        source="shacl",
                    ),
                    "due": PropertyMapping(
                        target_property_iri="urn:sempkm:model:basic-pkm:customDue",
                        target_property_label="Due",
                        source="shacl",
                    ),
                    "meeting": PropertyMapping(
                        target_property_iri="http://purl.org/dc/terms/source",
                        target_property_label="Source",
                        source="shacl",
                    ),
                    "empty_field": PropertyMapping(
                        target_property_iri="http://purl.org/dc/terms/description",
                        target_property_label="Description",
                        source="shacl",
                    ),
                }
            },
        )

        shapes_service = MagicMock()
        shapes_service.get_form_for_type = AsyncMock(
            return_value=NodeShapeForm(
                shape_iri="urn:sempkm:shape:Note",
                target_class=note_type,
                label="Note",
                properties=[
                    PropertyShape(
                        path="http://purl.org/dc/terms/created",
                        name="Created",
                        datatype=str(XSD.dateTime),
                    ),
                    PropertyShape(
                        path="urn:sempkm:model:basic-pkm:customDue",
                        name="Due",
                        datatype=str(XSD.date),
                    ),
                ],
            )
        )

        committed_ops = []

        async def capture_commit(operations, **_kwargs):
            committed_ops.extend(operations)

        event_store = MagicMock()
        event_store.commit = AsyncMock(side_effect=capture_commit)

        triplestore_client = MagicMock()
        triplestore_client.query = AsyncMock(
            return_value={"results": {"bindings": []}}
        )

        user = MagicMock()
        user.id = "00000000-0000-0000-0000-000000000001"
        user.role = "owner"

        broadcast = MagicMock()
        broadcast.publish = MagicMock()

        scan_result = VaultScanResult(
            vault_name="TestVault",
            import_id="test_1",
            extract_path=str(extract_path),
            total_files=1,
            markdown_files=1,
            attachment_files=0,
            other_files=0,
            folders=1,
        )

        executor = ImportExecutor(
            scan_result=scan_result,
            mapping_config=mapping,
            extract_path=extract_path,
            event_store=event_store,
            triplestore_client=triplestore_client,
            user=user,
            broadcast=broadcast,
            import_dir=import_dir,
            shapes_service=shapes_service,
        )

        with caplog.at_level(logging.WARNING, logger="rdflib.term"):
            res = await executor.execute()

        assert res.created == 1
        assert res.skipped_errors == 0
        assert "Invalid isoformat string" not in caplog.text

        create_op = next(op for op in committed_ops if op.operation_type == "object.create")
        triples_by_pred = {str(p): o for _, p, o in create_op.data_triples}

        created_lit = triples_by_pred["http://purl.org/dc/terms/created"]
        assert created_lit.datatype == XSD.dateTime
        assert str(created_lit) == "2020-04-17T00:00:00+00:00"

        due_lit = triples_by_pred["urn:sempkm:model:basic-pkm:customDue"]
        assert due_lit.datatype == XSD.date
        assert str(due_lit) == "2023-11-28"

        source_lit = triples_by_pred["http://purl.org/dc/terms/source"]
        assert source_lit.datatype is None
        assert str(source_lit) == "2025-11-23 Mtg w LYT Team on IDV Pro 2.5 Launch"

        assert "http://purl.org/dc/terms/description" not in triples_by_pred
