"""Every PPV class says what kind of thing it is in gist, so other models can relate to it."""

from pathlib import Path

from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS

ROOT = Path(__file__).resolve().parents[2]
GIST = Namespace("https://w3id.org/semanticarts/ns/ontology/gist/")
PPV = "urn:sempkm:model:ppv:"


def test_every_class_has_a_fitting_gist_parent():
    gist = Graph()
    for path in (ROOT / "backend" / "ontologies").rglob("*.ttl"):
        gist.parse(path)
    ppv = Graph().parse(ROOT / "models/ppv/ontology/ppv.jsonld", format="json-ld")
    classes = {c for c in ppv.subjects(RDF.type, OWL.Class) if str(c).startswith(PPV)}
    assert len(classes) >= 17
    for cls in classes:
        parents = {p for p in ppv.objects(cls, RDFS.subClassOf) if p in GIST}
        assert parents, f"{cls} has no gist parent"
        kinds = set()
        for parent in parents:
            assert (parent, RDF.type, OWL.Class) in gist, f"{parent} is not in gist"
            kinds |= {k for k in gist.transitive_objects(parent, RDFS.subClassOf) if isinstance(k, URIRef)}
        clashes = [(a, b) for a in kinds for b in kinds if (a, OWL.disjointWith, b) in gist]
        assert not clashes, f"{cls}: {clashes}"
        # The notes view and note pickers list everything that is FormattedContent.
        assert GIST.FormattedContent not in kinds, f"{cls} would be listed as a note"
