"""Tests for SHACL-aware command write path (GH #93 / tour-76).

Covers:
- ShapesService PropertyShape.node_kind extraction, get_property_shapes_for_type,
  and get_property_shapes_for_types (including multi-shape merging)
- _to_rdf_value() SHACL-aware coercion across all supported datatypes,
  sh:class / sh:nodeKind sh:IRI, sh:in without datatype, and untyped fallbacks
- Handler signatures (object_create, object_upsert, object_patch, edge_create,
  edge_patch) including list values in edge handlers and backward-compatible calls
- dispatcher.dispatch() batch_types tracking for @slot: object.patch and
  triplestore rdf:type lookup for pre-existing objects
- FastAPI /api/commands and /api/commands/bulk integration with and without
  app.state.shapes_service
- Real pyshacl.validate() conformance on dispatched triples
"""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest")

from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import secrets
from unittest.mock import AsyncMock, MagicMock, patch

import pyshacl
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, SH, XSD
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.commands.dispatcher import dispatch
from app.commands.exceptions import InvalidCommandError
from app.commands.handlers.edge_create import handle_edge_create
from app.commands.handlers.edge_patch import handle_edge_patch
from app.commands.handlers.object_create import _to_rdf_value, handle_object_create
from app.commands.handlers.object_patch import handle_object_patch
from app.commands.handlers.object_upsert import handle_object_upsert
from app.commands.router import router as commands_router
from app.commands.schemas import (
    EdgeCreateParams,
    EdgePatchParams,
    ObjectCreateCommand,
    ObjectCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
    ObjectUpsertCommand,
    ObjectUpsertParams,
)
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.rdf.namespaces import SEMPKM
from app.services.shapes import PropertyShape, ShapesService


BASE_NS = "https://example.org/data/"
EX_TYPE = "urn:example:Task"
EX_PERSON = "urn:example:Person"


COMPREHENSIVE_SHAPES_TURTLE = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix ex: <urn:example:> .
@prefix sempkm: <urn:sempkm:> .

ex:TaskShape
    a sh:NodeShape ;
    sh:targetClass ex:Task ;
    sh:name "Task" ;
    sh:property [
        sh:path ex:title ;
        sh:name "Title" ;
        sh:datatype xsd:string ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:done ;
        sh:name "Done" ;
        sh:datatype xsd:boolean ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:priority ;
        sh:name "Priority" ;
        sh:datatype xsd:integer ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:estimate ;
        sh:name "Estimate" ;
        sh:datatype xsd:decimal ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:score ;
        sh:name "Score" ;
        sh:datatype xsd:double ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:dueDate ;
        sh:name "Due Date" ;
        sh:datatype xsd:date ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:scheduledAt ;
        sh:name "Scheduled At" ;
        sh:datatype xsd:dateTime ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:homepage ;
        sh:name "Homepage" ;
        sh:datatype xsd:anyURI ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:code ;
        sh:name "Code" ;
        sh:datatype xsd:token ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:assignee ;
        sh:name "Assignee" ;
        sh:class ex:Person ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:seeAlso ;
        sh:name "See Also" ;
        sh:nodeKind sh:IRI ;
    ] , [
        sh:path ex:statusLabel ;
        sh:name "Status Label" ;
        sh:in ( "todo" "doing" "done" ) ;
    ] .

ex:TaskExtraShape
    a sh:NodeShape ;
    sh:targetClass ex:Task ;
    sh:name "Task Extra" ;
    sh:property [
        sh:path ex:retryCount ;
        sh:name "Retry Count" ;
        sh:datatype xsd:nonNegativeInteger ;
        sh:maxCount 1 ;
    ] .

ex:EdgeShape
    a sh:NodeShape ;
    sh:targetClass sempkm:Edge ;
    sh:name "Edge" ;
    sh:property [
        sh:path ex:weight ;
        sh:name "Weight" ;
        sh:datatype xsd:decimal ;
    ] , [
        sh:path ex:verified ;
        sh:name "Verified" ;
        sh:datatype xsd:boolean ;
    ] .
"""


def _make_shapes_service(turtle: str = COMPREHENSIVE_SHAPES_TURTLE) -> ShapesService:
    client = AsyncMock()
    client.query = AsyncMock(
        return_value={"results": {"bindings": [{"modelId": {"value": "test"}}]}}
    )
    client.construct = AsyncMock(return_value=turtle)
    return ShapesService(client, ttl=600)


# ---------------------------------------------------------------------------
# ShapesService tests
# ---------------------------------------------------------------------------


class TestShapesServicePropertyExtraction:
    @pytest.mark.asyncio
    async def test_extracts_node_kind_and_merges_multiple_node_shapes(self):
        svc = _make_shapes_service()
        props = await svc.get_property_shapes_for_type(EX_TYPE)

        assert props["urn:example:seeAlso"].node_kind == str(SH.IRI)
        assert props["urn:example:assignee"].target_class == EX_PERSON
        assert props["urn:example:done"].datatype == str(XSD.boolean)
        # Merged from TaskExtraShape targeting the same class
        assert "urn:example:retryCount" in props
        assert props["urn:example:retryCount"].datatype == str(XSD.nonNegativeInteger)

    @pytest.mark.asyncio
    async def test_get_property_shapes_for_types_combines_multiple_classes(self):
        svc = _make_shapes_service()
        props = await svc.get_property_shapes_for_types([EX_TYPE, str(SEMPKM.Edge)])

        assert "urn:example:priority" in props
        assert "urn:example:weight" in props
        assert props["urn:example:weight"].datatype == str(XSD.decimal)

    @pytest.mark.asyncio
    async def test_get_property_shapes_empty_and_unknown_types(self):
        svc = _make_shapes_service()
        assert await svc.get_property_shapes_for_types([]) == {}
        assert await svc.get_property_shapes_for_type("urn:example:DoesNotExist") == {}


# ---------------------------------------------------------------------------
# _to_rdf_value unit tests
# ---------------------------------------------------------------------------


class TestToRdfValueShaclCoercion:
    def test_object_ref_emits_uriref(self):
        term = _to_rdf_value("https://example.org/p/1", is_object_ref=True)
        assert isinstance(term, URIRef)
        assert str(term) == "https://example.org/p/1"

        urn_term = _to_rdf_value("  urn:sempkm:obj:123  ", is_object_ref=True)
        assert isinstance(urn_term, URIRef)
        assert str(urn_term) == "urn:sempkm:obj:123"

    @pytest.mark.parametrize("bad_iri", ["", "   ", "not an iri", "no-scheme"])
    def test_object_ref_rejects_invalid_iris(self, bad_iri: str):
        with pytest.raises(InvalidCommandError):
            _to_rdf_value(bad_iri, is_object_ref=True)

    @pytest.mark.parametrize(
        "raw,expected",
        [
            (True, True),
            (False, False),
            ("true", True),
            ("TRUE", True),
            ("1", True),
            ("false", False),
            ("False", False),
            ("0", False),
            (1, True),
            (0, False),
        ],
    )
    def test_boolean_coercion(self, raw, expected: bool):
        lit = _to_rdf_value(raw, expected_datatype=str(XSD.boolean))
        assert isinstance(lit, Literal)
        assert lit.datatype == XSD.boolean
        assert lit.toPython() is expected

    def test_boolean_rejects_invalid_string(self):
        with pytest.raises(InvalidCommandError):
            _to_rdf_value("maybe", expected_datatype=str(XSD.boolean))

    @pytest.mark.parametrize(
        "dt",
        [
            XSD.integer,
            XSD.int,
            XSD.long,
            XSD.nonNegativeInteger,
            XSD.positiveInteger,
        ],
    )
    def test_integer_and_subtypes_coercion(self, dt: URIRef):
        lit = _to_rdf_value("42", expected_datatype=str(dt))
        assert isinstance(lit, Literal)
        assert lit.datatype == dt
        assert lit.toPython() == 42

        lit_int = _to_rdf_value(7, expected_datatype=str(dt))
        assert lit_int.datatype == dt
        assert lit_int.toPython() == 7

    def test_integer_rejects_bool_and_non_integer(self):
        with pytest.raises(InvalidCommandError):
            _to_rdf_value(True, expected_datatype=str(XSD.integer))
        with pytest.raises(InvalidCommandError):
            _to_rdf_value("3.14", expected_datatype=str(XSD.integer))
        with pytest.raises(InvalidCommandError):
            _to_rdf_value("abc", expected_datatype=str(XSD.integer))

    @pytest.mark.parametrize(
        "raw,expected_lexical",
        [
            ("3.14", "3.14"),
            (3.14, "3.14"),
            (5, "5"),
            (Decimal("12.50"), "12.50"),
            ("1e-7", "0.0000001"),
        ],
    )
    def test_decimal_coercion_never_double(self, raw, expected_lexical: str):
        lit = _to_rdf_value(raw, expected_datatype=str(XSD.decimal))
        assert isinstance(lit, Literal)
        assert lit.datatype == XSD.decimal
        assert str(lit) == expected_lexical

    def test_decimal_rejects_bool_and_nan(self):
        with pytest.raises(InvalidCommandError):
            _to_rdf_value(False, expected_datatype=str(XSD.decimal))
        with pytest.raises(InvalidCommandError):
            _to_rdf_value("NaN", expected_datatype=str(XSD.decimal))

    @pytest.mark.parametrize("dt", [XSD.double, XSD.float])
    def test_double_and_float_coercion(self, dt: URIRef):
        lit = _to_rdf_value("2.5", expected_datatype=str(dt))
        assert isinstance(lit, Literal)
        assert lit.datatype == dt
        assert lit.toPython() == pytest.approx(2.5)

    def test_datetime_coercion_including_html_datetime_local(self):
        lit_local = _to_rdf_value("2026-11-30T10:30", expected_datatype=str(XSD.dateTime))
        assert isinstance(lit_local, Literal)
        assert lit_local.datatype == XSD.dateTime
        assert str(lit_local) == "2026-11-30T10:30:00"

        lit_z = _to_rdf_value("2026-11-30T10:30:00Z", expected_datatype=str(XSD.dateTime))
        assert lit_z.datatype == XSD.dateTime
        assert lit_z.toPython() == datetime(2026, 11, 30, 10, 30, tzinfo=timezone.utc)

        dt_obj = datetime(2026, 11, 30, 10, 30, tzinfo=timezone.utc)
        lit_obj = _to_rdf_value(dt_obj, expected_datatype=str(XSD.dateTime))
        assert lit_obj.datatype == XSD.dateTime
        assert lit_obj.toPython() == dt_obj

    def test_date_coercion(self):
        lit = _to_rdf_value("2026-11-30", expected_datatype=str(XSD.date))
        assert isinstance(lit, Literal)
        assert lit.datatype == XSD.date
        assert lit.toPython() == date(2026, 11, 30)

        lit_obj = _to_rdf_value(date(2026, 11, 30), expected_datatype=str(XSD.date))
        assert lit_obj.datatype == XSD.date

    def test_anyuri_emits_typed_literal_not_uriref(self):
        lit = _to_rdf_value("https://example.org/docs", expected_datatype=str(XSD.anyURI))
        assert isinstance(lit, Literal)
        assert not isinstance(lit, URIRef)
        assert lit.datatype == XSD.anyURI
        assert str(lit) == "https://example.org/docs"

    def test_string_datatypes_keep_url_text_as_literal(self):
        lit_str = _to_rdf_value("https://example.org/in-text", expected_datatype=str(XSD.string))
        assert isinstance(lit_str, Literal)
        assert not isinstance(lit_str, URIRef)
        assert lit_str.datatype is None

        lit_lang = _to_rdf_value(
            "https://example.org/lang",
            expected_datatype="http://www.w3.org/1999/02/22-rdf-syntax-ns#langString",
        )
        assert isinstance(lit_lang, Literal)
        assert not isinstance(lit_lang, URIRef)

        lit_tok = _to_rdf_value("https://example.org/tok", expected_datatype=str(XSD.token))
        assert isinstance(lit_tok, Literal)
        assert not isinstance(lit_tok, URIRef)
        assert lit_tok.datatype == XSD.token

    def test_other_explicit_datatype(self):
        lit = _to_rdf_value("2026", expected_datatype=str(XSD.gYear))
        assert isinstance(lit, Literal)
        assert lit.datatype == XSD.gYear
        assert str(lit) == "2026"

    def test_untyped_fallback_and_sh_in_without_datatype(self):
        # Single-argument backwards compatibility
        assert isinstance(_to_rdf_value("https://example.org"), URIRef)
        assert _to_rdf_value("todo").datatype is None
        assert _to_rdf_value("2026-11-30").datatype == XSD.date
        assert _to_rdf_value("true").datatype is None  # naive sniffing keeps string


# ---------------------------------------------------------------------------
# Dispatcher, handlers, and pyshacl validation conformance
# ---------------------------------------------------------------------------


class TestDispatcherAndHandlersShaclConformance:
    @pytest.mark.asyncio
    async def test_batch_create_slot_patch_upsert_and_pyshacl_conforms(self):
        shapes_svc = _make_shapes_service()
        batch_types: dict[str, list[str] | str] = {}

        create_cmd = ObjectCreateCommand(
            command="object.create",
            slot="task1",
            params=ObjectCreateParams(
                type=EX_TYPE,
                properties={
                    "urn:example:title": "https://example.org/literal-url-title",
                    "urn:example:done": "true",
                    "urn:example:priority": "3",
                    "urn:example:estimate": 2.5,
                    "urn:example:score": "9.75",
                    "urn:example:dueDate": "2026-12-01",
                    "urn:example:scheduledAt": "2026-12-01T09:15",
                    "urn:example:homepage": "https://example.org/task",
                    "urn:example:code": "TK-101",
                    "urn:example:assignee": "urn:example:alice",
                    "urn:example:seeAlso": "https://example.org/ref",
                    "urn:example:statusLabel": "doing",
                    "urn:example:retryCount": "1",
                },
            ),
        )

        op_create = await dispatch(
            create_cmd,
            BASE_NS,
            shapes_service=shapes_svc,
            batch_types=batch_types,
        )
        task_iri = op_create.affected_iris[0]
        assert batch_types[task_iri] == [EX_TYPE]

        # Patch the @slot-resolved object in the same batch without any triplestore query
        patch_cmd = ObjectPatchCommand(
            command="object.patch",
            params=ObjectPatchParams(
                iri=task_iri,
                properties={
                    "urn:example:done": "false",
                    "urn:example:priority": "1",
                    "urn:example:scheduledAt": "2026-12-02T14:00",
                },
            ),
        )
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(side_effect=AssertionError("Should use batch_types!"))
        op_patch = await dispatch(
            patch_cmd,
            BASE_NS,
            client=mock_client,
            shapes_service=shapes_svc,
            batch_types=batch_types,
        )

        # Upsert another Task with typed values
        upsert_iri = "https://example.org/data/Task/upserted-1"
        upsert_cmd = ObjectUpsertCommand(
            command="object.upsert",
            params=ObjectUpsertParams(
                iri=upsert_iri,
                type=EX_TYPE,
                properties={
                    "urn:example:title": "Upserted Task",
                    "urn:example:done": "1",
                    "urn:example:estimate": "4.25",
                },
            ),
        )
        op_upsert = await dispatch(
            upsert_cmd,
            BASE_NS,
            client=AsyncMock(query=AsyncMock(return_value={"boolean": False})),
            shapes_service=shapes_svc,
            batch_types=batch_types,
        )

        # Build data graph from materialized triples and validate with pyshacl
        data_graph = Graph()
        for t in op_create.materialize_inserts:
            data_graph.add(t)
        # Apply patch deletes/inserts
        for s, p, _ in op_patch.materialize_deletes:
            data_graph.remove((s, p, None))
        for t in op_patch.materialize_inserts:
            data_graph.add(t)
        for t in op_upsert.materialize_inserts:
            data_graph.add(t)
        # Satisfy sh:class ex:Person on assignee
        data_graph.add((URIRef("urn:example:alice"), RDF.type, URIRef(EX_PERSON)))

        shacl_graph = Graph()
        shacl_graph.parse(data=COMPREHENSIVE_SHAPES_TURTLE, format="turtle")

        conforms, _, report_text = pyshacl.validate(
            data_graph, shacl_graph=shacl_graph, advanced=True
        )
        assert conforms, f"pyshacl validation failed:\n{report_text}"

    @pytest.mark.asyncio
    async def test_object_patch_queries_triplestore_for_existing_object(self):
        shapes_svc = _make_shapes_service()
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [{"type": {"value": EX_TYPE}}]
                }
            }
        )
        patch_cmd = ObjectPatchCommand(
            command="object.patch",
            params=ObjectPatchParams(
                iri="https://example.org/data/Task/existing",
                properties={"urn:example:done": "true", "urn:example:priority": "5"},
            ),
        )
        op = await dispatch(
            patch_cmd,
            BASE_NS,
            client=mock_client,
            shapes_service=shapes_svc,
        )
        triples_by_pred = {str(p): o for _, p, o in op.data_triples}
        assert triples_by_pred["urn:example:done"] == Literal(True, datatype=XSD.boolean)
        assert triples_by_pred["urn:example:priority"] == Literal(5, datatype=XSD.integer)

    @pytest.mark.asyncio
    async def test_edge_create_and_patch_support_lists_and_shapes(self):
        shapes_svc = _make_shapes_service()
        edge_create_op = await handle_edge_create(
            EdgeCreateParams(
                source="urn:example:a",
                target="urn:example:b",
                predicate="urn:example:rel",
                properties={
                    "urn:example:weight": ["1.5", "2.5"],
                    "urn:example:verified": "true",
                },
            ),
            BASE_NS,
            shapes_service=shapes_svc,
        )
        weights = [
            o for _, p, o in edge_create_op.data_triples if str(p) == "urn:example:weight"
        ]
        assert weights == [
            Literal("1.5", datatype=XSD.decimal),
            Literal("2.5", datatype=XSD.decimal),
        ]
        verified = [
            o for _, p, o in edge_create_op.data_triples if str(p) == "urn:example:verified"
        ]
        assert verified == [Literal(True, datatype=XSD.boolean)]

        edge_patch_op = await handle_edge_patch(
            EdgePatchParams(
                iri=edge_create_op.affected_iris[0],
                properties={"urn:example:weight": ["3.0", "4.0"]},
            ),
            BASE_NS,
            shapes_service=shapes_svc,
        )
        patched_weights = [
            o for _, p, o in edge_patch_op.data_triples if str(p) == "urn:example:weight"
        ]
        assert patched_weights == [
            Literal("3.0", datatype=XSD.decimal),
            Literal("4.0", datatype=XSD.decimal),
        ]

    @pytest.mark.asyncio
    async def test_handlers_remain_backwards_compatible_with_two_args(self):
        op_create = await handle_object_create(
            ObjectCreateParams(type="Note", properties={"dcterms:title": "Hi"}),
            BASE_NS,
        )
        assert op_create.operation_type == "object.create"

        op_upsert = await handle_object_upsert(
            ObjectUpsertParams(iri="https://example.org/data/Note/1", type="Note", properties={"dcterms:title": "Hi"}),
            BASE_NS,
        )
        assert op_upsert.operation_type == "object.upsert"

        op_patch = await handle_object_patch(
            ObjectPatchParams(iri="https://example.org/data/Note/1", properties={"dcterms:title": "Hi2"}),
            BASE_NS,
        )
        assert op_patch.operation_type == "object.patch"


# ---------------------------------------------------------------------------
# FastAPI router integration (/api/commands and /api/commands/bulk)
# ---------------------------------------------------------------------------


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session_factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest.fixture
async def db_session(db_session_factory):
    async with db_session_factory() as session:
        yield session


@pytest.fixture
async def owner_api_token(db_session) -> str:
    user = User(id=uuid.uuid4(), email="shacl-owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(ApiToken(user_id=user.id, name="shacl-test", token_hash=token_hash))
    await db_session.commit()
    return plaintext


def _build_commands_app(
    db_session_factory, db_session, *, include_shapes_service: bool
) -> FastAPI:
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)

    mock_client = AsyncMock()
    mock_client.query = AsyncMock(return_value={"results": {"bindings": []}})
    mock_vq = AsyncMock()
    mock_vq.enqueue = AsyncMock()
    mock_wh = AsyncMock()
    mock_wh.dispatch = AsyncMock()

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_triplestore_client] = lambda: mock_client
    app.dependency_overrides[get_validation_queue] = lambda: mock_vq
    app.dependency_overrides[get_webhook_service] = lambda: mock_wh

    if include_shapes_service:
        app.state.shapes_service = _make_shapes_service()

    app.include_router(commands_router)
    return app


class TestCommandsRouterShapesIntegration:
    @pytest.mark.asyncio
    async def test_commands_endpoint_threads_shapes_and_slot_batch(
        self, db_session_factory, db_session, owner_api_token
    ):
        app = _build_commands_app(
            db_session_factory, db_session, include_shapes_service=True
        )
        committed_ops = []

        async def _commit(ops, **_kwargs):
            committed_ops.extend(ops)
            res = MagicMock()
            res.event_iri = URIRef("urn:sempkm:event:test-1")
            res.timestamp = "2026-11-30T00:00:00+00:00"
            return res

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=_commit)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/commands",
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                    json=[
                        {
                            "command": "object.create",
                            "slot": "t1",
                            "params": {
                                "type": EX_TYPE,
                                "properties": {
                                    "urn:example:title": "Slot Task",
                                    "urn:example:done": "false",
                                    "urn:example:priority": "2",
                                },
                            },
                        },
                        {
                            "command": "object.patch",
                            "params": {
                                "iri": "@slot:t1",
                                "properties": {
                                    "urn:example:done": "true",
                                    "urn:example:scheduledAt": "2026-11-30T10:30",
                                },
                            },
                        },
                    ],
                )

        assert resp.status_code == 200, resp.text
        assert len(committed_ops) == 2

        create_triples = {str(p): o for _, p, o in committed_ops[0].data_triples}
        assert create_triples["urn:example:done"] == Literal(False, datatype=XSD.boolean)
        assert create_triples["urn:example:priority"] == Literal(2, datatype=XSD.integer)

        patch_triples = {str(p): o for _, p, o in committed_ops[1].data_triples}
        assert patch_triples["urn:example:done"] == Literal(True, datatype=XSD.boolean)
        assert patch_triples["urn:example:scheduledAt"] == Literal(
            "2026-11-30T10:30:00", datatype=XSD.dateTime
        )

    @pytest.mark.asyncio
    async def test_commands_bulk_endpoint_threads_shapes_and_works_without_shapes(
        self, db_session_factory, db_session, owner_api_token
    ):
        # With shapes_service
        app = _build_commands_app(
            db_session_factory, db_session, include_shapes_service=True
        )
        committed_ops = []

        async def _commit_bulk(ops, **_kwargs):
            committed_ops.extend(ops)
            res = MagicMock()
            res.event_iri = URIRef("urn:sempkm:event:bulk-1")
            res.timestamp = "2026-11-30T00:00:00+00:00"
            return res

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit_bulk = AsyncMock(side_effect=_commit_bulk)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/commands/bulk",
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                    json={
                        "commands": [
                            {
                                "command": "object.create",
                                "params": {
                                    "type": EX_TYPE,
                                    "properties": {
                                        "urn:example:title": "Bulk Task",
                                        "urn:example:estimate": "7.5",
                                    },
                                },
                            }
                        ],
                        "summary": "bulk test",
                        "source": "pytest",
                    },
                )

        assert resp.status_code == 200, resp.text
        bulk_triples = {str(p): o for _, p, o in committed_ops[0].data_triples}
        assert bulk_triples["urn:example:estimate"] == Literal("7.5", datatype=XSD.decimal)

        # Without app.state.shapes_service (backwards-compat)
        app_no_shapes = _build_commands_app(
            db_session_factory, db_session, include_shapes_service=False
        )
        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=_commit_bulk)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=app_no_shapes)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/commands",
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                    json={
                        "command": "object.create",
                        "params": {
                            "type": "Note",
                            "properties": {"dcterms:title": "No Shapes"},
                        },
                    },
                )
        assert resp.status_code == 200, resp.text
