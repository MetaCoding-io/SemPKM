"""Archive validation for Mental Model archives.

Validates IRI namespacing (all subject IRIs must use the model's
namespace prefix) and cross-file reference integrity (shapes
reference ontology classes, views reference valid types, seed data
uses defined types).
"""

import re
from dataclasses import dataclass, field

from rdflib import Graph, URIRef, BNode
from rdflib.namespace import RDF, RDFS

from app.models.loader import ModelArchive
from app.models.manifest import CUSTOM_ELEMENT_TAG_RE, validate_component_subpath
from app.rdf.namespaces import SEMPKM_VOCAB

# OWL and SHACL namespace URIs
OWL_CLASS = URIRef("http://www.w3.org/2002/07/owl#Class")
SH_NODE_SHAPE = URIRef("http://www.w3.org/ns/shacl#NodeShape")
SH_TARGET_CLASS = URIRef("http://www.w3.org/ns/shacl#targetClass")
# Canonical ViewSpec targetClass predicate is urn:sempkm:vocab:targetClass
SEMPKM_TARGET_CLASS = SEMPKM_VOCAB.targetClass
# Legacy/misaligned predicate IRI sometimes mistakenly written without vocab:
LEGACY_SEMPKM_TARGET_CLASS = URIRef("urn:sempkm:targetClass")

# External namespaces that are allowed in model IRIs
ALLOWED_EXTERNAL_NAMESPACES: set[str] = {
    "http://www.w3.org/",
    "http://purl.org/dc/",
    "https://schema.org/",
    "http://xmlns.com/foaf/",
}


@dataclass
class ValidationIssue:
    """A single validation issue found during archive validation."""

    file: str
    subject: str
    rule: str
    message: str
    severity: str = "error"  # "error" or "warning"


@dataclass
class ArchiveValidationReport:
    """Aggregated validation results for a model archive."""

    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Archive is valid if there are no errors (warnings are OK)."""
        return len(self.errors) == 0


def validate_iri_namespacing(
    graph: Graph, model_namespace: str, file_name: str
) -> list[ValidationIssue]:
    """Check that all subject IRIs use the model's namespace.

    Iterates all unique subjects in the graph, skips BNodes, and checks
    that each subject IRI either starts with model_namespace or one of
    the ALLOWED_EXTERNAL_NAMESPACES.

    Args:
        graph: The rdflib Graph to validate.
        model_namespace: The model's namespace prefix (e.g., "urn:sempkm:model:basic-pkm:").
        file_name: Name of the source file for error reporting.

    Returns:
        List of ValidationIssue for any violations.
    """
    issues: list[ValidationIssue] = []

    for s in set(graph.subjects()):
        if isinstance(s, BNode):
            continue
        s_str = str(s)
        if s_str.startswith(model_namespace):
            continue
        if any(s_str.startswith(ns) for ns in ALLOWED_EXTERNAL_NAMESPACES):
            continue
        issues.append(
            ValidationIssue(
                file=file_name,
                subject=s_str,
                rule="iri-namespace",
                message=(
                    f"Subject IRI '{s_str}' does not use model namespace "
                    f"'{model_namespace}'"
                ),
                severity="error",
            )
        )

    return issues


def validate_reference_integrity(
    ontology: Graph,
    shapes: Graph,
    views: Graph,
    seed: Graph | None,
    model_namespace: str,
) -> list[ValidationIssue]:
    """Verify cross-file references between model artifacts.

    Checks that:
    1. SHACL shapes reference classes defined in the ontology
    2. Seed data uses types defined in the ontology
    3. View specs reference classes defined in the ontology

    Args:
        ontology: The ontology graph with OWL class definitions.
        shapes: The SHACL shapes graph.
        views: The view specifications graph.
        seed: The seed data graph (may be None).
        model_namespace: The model's namespace prefix.

    Returns:
        List of ValidationIssue for any integrity violations.
    """
    issues: list[ValidationIssue] = []

    # 1. Collect all OWL classes defined in ontology within model namespace
    ontology_classes: set[str] = set()
    for cls in ontology.subjects(RDF.type, OWL_CLASS):
        cls_str = str(cls)
        if cls_str.startswith(model_namespace):
            ontology_classes.add(cls_str)

    # 2. Check shapes: sh:targetClass must reference ontology classes
    for shape in shapes.subjects(RDF.type, SH_NODE_SHAPE):
        for target_class in shapes.objects(shape, SH_TARGET_CLASS):
            tc_str = str(target_class)
            if tc_str.startswith(model_namespace):
                if tc_str not in ontology_classes:
                    issues.append(
                        ValidationIssue(
                            file="shapes",
                            subject=str(shape),
                            rule="ref-integrity-shape-class",
                            message=(
                                f"Shape targets class '{tc_str}' "
                                "not defined in ontology"
                            ),
                        )
                    )

    # 3. Check seed data: rdf:type must reference ontology classes
    if seed is not None:
        for s, _, o in seed.triples((None, RDF.type, None)):
            o_str = str(o)
            if o_str.startswith(model_namespace):
                if o_str not in ontology_classes:
                    issues.append(
                        ValidationIssue(
                            file="seed",
                            subject=str(s),
                            rule="ref-integrity-seed-type",
                            message=(
                                f"Seed data uses type '{o_str}' "
                                "not defined in ontology"
                            ),
                        )
                    )

    # 4. Check views: sempkm:targetClass (urn:sempkm:vocab:targetClass) must reference ontology classes
    for s, _, o in views.triples((None, SEMPKM_TARGET_CLASS, None)):
        o_str = str(o)
        if o_str.startswith(model_namespace):
            if o_str not in ontology_classes:
                issues.append(
                    ValidationIssue(
                        file="views",
                        subject=str(s),
                        rule="ref-integrity-view-class",
                        message=(
                            f"View targets class '{o_str}' "
                            "not defined in ontology"
                        ),
                    )
                )

    # 4b. Flag misaligned urn:sempkm:targetClass predicate (missing 'vocab:')
    for s, _, o in views.triples((None, LEGACY_SEMPKM_TARGET_CLASS, None)):
        issues.append(
            ValidationIssue(
                file="views",
                subject=str(s),
                rule="legacy-target-class-predicate",
                message=(
                    "View uses 'urn:sempkm:targetClass' instead of canonical "
                    "'urn:sempkm:vocab:targetClass'"
                ),
            )
        )
        o_str = str(o)
        if o_str.startswith(model_namespace) and o_str not in ontology_classes:
            issues.append(
                ValidationIssue(
                    file="views",
                    subject=str(s),
                    rule="ref-integrity-view-class",
                    message=(
                        f"View targets class '{o_str}' "
                        "not defined in ontology"
                    ),
                )
            )

    return issues


# Disallowed JS constructs for model-contributed Custom Elements (strict CSP + light-DOM htmx)
_JS_SECURITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("eval(", re.compile(r"\beval\s*\(")),
    ("new Function(", re.compile(r"\bnew\s+Function\s*\(")),
    ("document.cookie", re.compile(r"\bdocument\s*\.\s*cookie\b")),
    ("attachShadow(", re.compile(r"\battachShadow\s*\(")),
)


def scan_component_js_security(
    source: str,
    file_path: str,
    model_id: str,
) -> list[ValidationIssue]:
    """Static security scan rejecting unsafe or Shadow DOM JS constructs."""
    issues: list[ValidationIssue] = []
    for label, pattern in _JS_SECURITY_PATTERNS:
        if pattern.search(source):
            issues.append(
                ValidationIssue(
                    file=file_path,
                    subject=model_id,
                    rule="component-security-scan",
                    message=(
                        f"Disallowed construct '{label}' found in component "
                        f"module '{file_path}' (light-DOM + strict-CSP policy)"
                    ),
                    severity="error",
                )
            )
    return issues


def validate_components(archive: ModelArchive) -> list[ValidationIssue]:
    """Validate manifest component declarations, trust policy, and JS source."""
    comps = getattr(archive.manifest, "components", None)
    if comps is None:
        return []

    issues: list[ValidationIssue] = []
    model_id = archive.manifest.modelId

    # Untrusted models cannot ship client-side JS modules (server-side Jinja templates allowed)
    if comps.modules and archive.trust_level != "trusted":
        issues.append(
            ValidationIssue(
                file="components",
                subject=model_id,
                rule="untrusted-js-modules",
                message=(
                    f"Model '{model_id}' has trust_level='{archive.trust_level}' "
                    "and cannot declare JS modules; only trusted/approved models "
                    "may ship JS modules (server-side Jinja templates remain allowed)."
                ),
                severity="error",
            )
        )

    # Validate module paths, element tags, and run static security scan
    for mod in comps.modules:
        try:
            validate_component_subpath(
                mod.path, expected_exts=(".js",), require_components_dir=True
            )
        except ValueError as exc:
            issues.append(
                ValidationIssue(
                    file=mod.path,
                    subject=model_id,
                    rule="component-path",
                    message=str(exc),
                    severity="error",
                )
            )
        for el in mod.elements:
            if not CUSTOM_ELEMENT_TAG_RE.match(el.tag):
                issues.append(
                    ValidationIssue(
                        file=mod.path,
                        subject=el.tag,
                        rule="component-tag-prefix",
                        message=(
                            f"Custom element tag '{el.tag}' must start with "
                            "'sempkm-' and contain only lowercase [a-z0-9-]"
                        ),
                        severity="error",
                    )
                )

    for style_path in comps.styles:
        try:
            validate_component_subpath(
                style_path, expected_exts=(".css",), require_components_dir=True
            )
        except ValueError as exc:
            issues.append(
                ValidationIssue(
                    file=style_path,
                    subject=model_id,
                    rule="component-path",
                    message=str(exc),
                    severity="error",
                )
            )

    for rend in comps.renderers:
        if rend.element and not CUSTOM_ELEMENT_TAG_RE.match(rend.element):
            issues.append(
                ValidationIssue(
                    file="components",
                    subject=rend.element,
                    rule="component-tag-prefix",
                    message=(
                        f"Renderer element tag '{rend.element}' must start with "
                        "'sempkm-' and contain only lowercase [a-z0-9-]"
                    ),
                    severity="error",
                )
            )

    # Scan loaded JS sources
    for rel_path, source in archive.component_js.items():
        issues.extend(scan_component_js_security(source, rel_path, model_id))

    return issues


def validate_archive(archive: ModelArchive) -> ArchiveValidationReport:
    """Run all validation checks on a loaded model archive.

    Performs IRI namespace validation on all graphs and cross-file
    reference integrity checks. Separates issues into errors and
    warnings.

    Args:
        archive: A loaded ModelArchive with all graphs.

    Returns:
        An ArchiveValidationReport with errors and warnings.
    """
    all_issues: list[ValidationIssue] = []
    model_ns = archive.manifest.namespace

    # IRI namespace validation on each graph
    all_issues.extend(
        validate_iri_namespacing(archive.ontology, model_ns, "ontology")
    )
    all_issues.extend(
        validate_iri_namespacing(archive.shapes, model_ns, "shapes")
    )
    all_issues.extend(
        validate_iri_namespacing(archive.views, model_ns, "views")
    )
    if archive.seed is not None:
        all_issues.extend(
            validate_iri_namespacing(archive.seed, model_ns, "seed")
        )

    # Cross-file reference integrity
    all_issues.extend(
        validate_reference_integrity(
            archive.ontology,
            archive.shapes,
            archive.views,
            archive.seed,
            model_ns,
        )
    )

    # Web Components & custom renderer validation (trust policy, paths, static JS scan)
    all_issues.extend(validate_components(archive))

    # Warning: ontology classes missing rdfs:label
    for cls in archive.ontology.subjects(RDF.type, OWL_CLASS):
        cls_str = str(cls)
        if cls_str.startswith(model_ns):
            labels = list(archive.ontology.objects(cls, RDFS.label))
            if not labels:
                all_issues.append(
                    ValidationIssue(
                        file="ontology",
                        subject=cls_str,
                        rule="missing-label",
                        message=(
                            f"OWL class '{cls_str}' has no rdfs:label"
                        ),
                        severity="warning",
                    )
                )

    # Warning: archive ships no human-readable documentation
    if archive.docs is None or not archive.docs.strip():
        all_issues.append(
            ValidationIssue(
                file="manifest",
                subject=archive.manifest.modelId,
                rule="missing-docs",
                message=(
                    "Model ships no documentation. Add a README.md at the "
                    "archive root or declare entrypoints.docs in manifest.yaml."
                ),
                severity="warning",
            )
        )

    # Separate into errors and warnings
    errors = [i for i in all_issues if i.severity == "error"]
    warnings = [i for i in all_issues if i.severity == "warning"]

    return ArchiveValidationReport(errors=errors, warnings=warnings)
