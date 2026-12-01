"""Unit tests for Mental Model archive validator (GH #87 / tour-75).

Verifies:
- Shared SEMPKM_VOCAB / SEMPKM_TARGET_CLASS uses urn:sempkm:vocab:targetClass
- All 8 bundled Mental Models pass validate_archive() with 0 errors
- ViewSpec targeting a nonexistent class in the model namespace is caught
- ViewSpec targeting an external class outside the model namespace is allowed
"""

from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from app.models.loader import ModelArchive, load_archive
from app.models.manifest import ManifestSchema, parse_manifest
from app.models.validator import SEMPKM_TARGET_CLASS, validate_archive
from app.rdf.namespaces import SEMPKM_VOCAB

MODELS_ROOT = Path(__file__).resolve().parents[2] / "models"
BUNDLED_MODELS = [
    "basic-pkm",
    "business-planning",
    "crm",
    "media-scheduler",
    "ppv",
    "research",
    "rss-feeds",
    "zettelkasten",
]


def test_sempkm_target_class_uses_vocab_namespace():
    """SEMPKM_TARGET_CLASS must match urn:sempkm:vocab:targetClass."""
    assert str(SEMPKM_VOCAB) == "urn:sempkm:vocab:"
    assert SEMPKM_TARGET_CLASS == URIRef("urn:sempkm:vocab:targetClass")


@pytest.mark.parametrize("model_id", BUNDLED_MODELS)
def test_all_bundled_models_validate_cleanly(model_id: str):
    """Every bundled model archive must pass validate_archive with zero errors."""
    model_dir = MODELS_ROOT / model_id
    manifest = parse_manifest(model_dir)
    archive = load_archive(model_dir, manifest)
    report = validate_archive(archive)
    assert report.is_valid, (
        f"{model_id} failed validation: "
        + "; ".join(f"[{e.rule}] {e.message}" for e in report.errors)
    )
    assert report.errors == []


def _make_minimal_archive(views_graph: Graph, model_id: str = "test-model") -> ModelArchive:
    ns = f"urn:sempkm:model:{model_id}:"
    M = Namespace(ns)
    manifest = ManifestSchema(
        modelId=model_id,
        version="1.0.0",
        name="Test Model",
        namespace=ns,
    )
    ontology = Graph()
    ontology.add((M.ValidClass, RDF.type, OWL.Class))
    ontology.add((M.ValidClass, RDFS.label, Literal("Valid Class")))
    return ModelArchive(
        manifest=manifest,
        ontology=ontology,
        shapes=Graph(),
        views=views_graph,
        rules=None,
        seed=None,
        docs="Test documentation",
    )


def test_invalid_view_target_class_is_caught():
    """A ViewSpec with urn:sempkm:vocab:targetClass pointing to an undefined class fails."""
    ns = "urn:sempkm:model:test-model:"
    M = Namespace(ns)

    views = Graph()
    views.add((M["view-broken"], RDF.type, SEMPKM_VOCAB.ViewSpec))
    views.add((M["view-broken"], SEMPKM_VOCAB.targetClass, M.NonExistentClass))

    archive = _make_minimal_archive(views)
    report = validate_archive(archive)

    assert not report.is_valid
    assert len(report.errors) == 1
    err = report.errors[0]
    assert err.rule == "ref-integrity-view-class"
    assert err.file == "views"
    assert err.subject == str(M["view-broken"])
    assert "NonExistentClass" in err.message


def test_valid_and_external_view_target_classes_pass():
    """ViewSpecs targeting defined ontology classes or external classes pass validation."""
    ns = "urn:sempkm:model:test-model:"
    M = Namespace(ns)

    views = Graph()
    views.add((M["view-ok"], RDF.type, SEMPKM_VOCAB.ViewSpec))
    views.add((M["view-ok"], SEMPKM_VOCAB.targetClass, M.ValidClass))
    views.add((M["view-ext"], RDF.type, SEMPKM_VOCAB.ViewSpec))
    views.add((M["view-ext"], SEMPKM_VOCAB.targetClass, URIRef("https://schema.org/Thing")))

    archive = _make_minimal_archive(views)
    report = validate_archive(archive)

    assert report.is_valid
    assert report.errors == []
