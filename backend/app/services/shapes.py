"""SHACL shape extraction service for form metadata generation.

Queries installed model shapes graphs from the triplestore via SPARQL CONSTRUCT,
parses the resulting rdflib Graph to extract sh:NodeShape and sh:PropertyShape
metadata, and returns structured Python dataclasses suitable for Jinja2 form
template rendering.

Uses rdflib Python API for graph traversal (not complex SPARQL) per Research
Pitfall 2: sh:in RDF lists are traversed via rdflib.Collection, not SPARQL
property paths.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from cachetools import TTLCache
from rdflib import Graph, URIRef, Literal
from rdflib.collection import Collection
from rdflib.namespace import RDF, RDFS, SH, SKOS, XSD

from app.models.registry import MODELS_GRAPH, SEMPKM_NS
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.labels import LabelService, humanize_iri, strip_shape_suffix
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

SEMPKM_EDIT_HELPTEXT = URIRef("urn:sempkm:editHelpText")
SEMPKM_BODY_TEMPLATE = URIRef(f"{SEMPKM_NS}bodyTemplate")

_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def _is_body_property(prop: "PropertyShape") -> bool:
    """Return True if a PropertyShape represents an object's Markdown body."""
    if prop.name and prop.name.lower() == "body":
        return True
    lowered_path = (prop.path or "").lower()
    return (
        lowered_path == "urn:sempkm:body"
        or lowered_path.endswith(":body")
        or lowered_path.endswith("/body")
        or lowered_path.endswith("#body")
    )


@dataclass
class PropertyShape:
    """Metadata for a single SHACL property shape (form field)."""

    path: str
    name: str
    datatype: str | None = None
    target_class: str | None = None
    order: float = 0.0
    group: str | None = None
    min_count: int = 0
    max_count: int | None = None
    in_values: list[str] = field(default_factory=list)
    default_value: str | None = None
    description: str | None = None
    helptext: str | None = None
    node_kind: str | None = None
    body_template: str | None = None


@dataclass
class PropertyGroup:
    """Metadata for a SHACL property group (form section)."""

    iri: str
    label: str
    order: float = 0.0


@dataclass
class NodeShapeForm:
    """Complete form metadata for a SHACL NodeShape (one object type)."""

    shape_iri: str
    target_class: str
    label: str
    groups: list[PropertyGroup] = field(default_factory=list)
    properties: list[PropertyShape] = field(default_factory=list)
    helptext: str | None = None
    body_template: str | None = None
    target_class_label: str | None = None


class ShapesService:
    """Extract SHACL shape metadata from installed model shapes graphs.

    Uses SPARQL CONSTRUCT to fetch the complete shapes graph into an rdflib
    Graph, then traverses with the Python API to extract NodeShape forms
    with all property shape attributes needed for form generation.
    """

    def __init__(
        self,
        client: TriplestoreClient,
        ttl: int = 600,
        label_service: LabelService | None = None,
    ) -> None:
        self._client = client
        self._label_service = label_service
        self._shapes_graph_cache: TTLCache[str, Graph] = TTLCache(
            maxsize=1, ttl=ttl
        )
        self._form_cache: TTLCache[str, NodeShapeForm | None] = TTLCache(
            maxsize=64, ttl=ttl
        )
        self._class_label_cache: TTLCache[str, str] = TTLCache(
            maxsize=128, ttl=ttl
        )

    def clear_cache(self) -> None:
        """Clear both the shapes graph and per-type form caches.

        Call after model install/uninstall to force a fresh fetch on
        the next request.  In normal operation the TTL (default 600s)
        handles staleness automatically.
        """
        self._shapes_graph_cache.clear()
        self._form_cache.clear()
        self._class_label_cache.clear()
        logger.debug("shapes caches cleared")

    async def _fetch_shapes_graph(self) -> Graph:
        """Fetch the combined shapes graph from all installed models.

        Uses a TTL cache (default 600s) to avoid repeated SPARQL
        round-trips.  Shapes only change when a Mental Model is
        installed/uninstalled — well within the TTL window.

        Queries the model registry for installed model IDs, then builds
        a SPARQL CONSTRUCT with FROM clauses for each model's shapes
        named graph. Returns the merged rdflib Graph.
        """
        _CACHE_KEY = "shapes"

        cached = self._shapes_graph_cache.get(_CACHE_KEY)
        if cached is not None:
            logger.debug("shapes graph cache HIT")
            return cached

        logger.debug("shapes graph cache MISS — fetching from triplestore")

        # 1. List installed model IDs
        sparql = f"""SELECT ?modelId WHERE {{
  GRAPH <{MODELS_GRAPH}> {{
    ?model a <{SEMPKM_NS}MentalModel> ;
           <{SEMPKM_NS}modelId> ?modelId .
  }}
}}"""
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])

        if not bindings:
            logger.info("No installed models found for shapes extraction")
            graph = Graph()
            self._shapes_graph_cache[_CACHE_KEY] = graph
            return graph

        # 2. Build CONSTRUCT with FROM clauses for each model's shapes graph
        #    + user-types graph for user-created class shapes
        from_clauses = []
        for b in bindings:
            model_id = b["modelId"]["value"]
            shapes_iri = f"urn:sempkm:model:{model_id}:shapes"
            from_clauses.append(f"FROM <{shapes_iri}>")
        from_clauses.append("FROM <urn:sempkm:user-types>")

        from_str = "\n".join(from_clauses)
        construct_sparql = f"""CONSTRUCT {{ ?s ?p ?o }}
{from_str}
WHERE {{ ?s ?p ?o }}"""

        turtle_bytes = await self._client.construct(construct_sparql)
        shapes_graph = Graph()
        if turtle_bytes.strip():
            shapes_graph.parse(data=turtle_bytes, format="turtle")

        logger.info(
            "Fetched %d shapes triples from %d model(s)",
            len(shapes_graph),
            len(bindings),
        )
        self._shapes_graph_cache[_CACHE_KEY] = shapes_graph
        return shapes_graph

    def _extract_node_shape(
        self, graph: Graph, shape_node: URIRef
    ) -> NodeShapeForm | None:
        """Extract a single NodeShapeForm from the shapes graph.

        Traverses the graph to find the targetClass, label, property shapes,
        and property groups for the given sh:NodeShape node.
        """
        # Get target class
        target_classes = list(graph.objects(shape_node, SH.targetClass))
        if not target_classes:
            return None
        target_class = str(target_classes[0])

        # Get label: sh:name first, then rdfs:label, then local name
        label = self._resolve_label(graph, shape_node)
        target_class_uri = target_classes[0]
        target_class_label: str | None = None
        if isinstance(target_class_uri, URIRef):
            for pred in (SKOS.prefLabel, RDFS.label):
                vals = list(graph.objects(target_class_uri, pred))
                if vals:
                    preferred = next(
                        (
                            str(v)
                            for v in vals
                            if getattr(v, "language", None) in (None, "", "en")
                        ),
                        str(vals[0]),
                    )
                    target_class_label = strip_shape_suffix(preferred)
                    break

        # Extract property groups referenced by this shape's properties
        groups_map: dict[str, PropertyGroup] = {}

        # Extract property shapes
        properties: list[PropertyShape] = []
        for prop_node in graph.objects(shape_node, SH.property):
            prop_shape = self._extract_property_shape(graph, prop_node)
            if prop_shape is not None:
                properties.append(prop_shape)

                # Resolve property group if referenced
                if prop_shape.group and prop_shape.group not in groups_map:
                    group = self._extract_property_group(
                        graph, URIRef(prop_shape.group)
                    )
                    if group is not None:
                        groups_map[group.iri] = group

        # Sort properties: by order ascending, required (minCount > 0) before optional
        properties.sort(key=lambda p: (p.order, -p.min_count))

        # Sort groups by order
        groups = sorted(groups_map.values(), key=lambda g: g.order)

        # sempkm:editHelpText (form-level)
        helptexts = list(graph.objects(shape_node, SEMPKM_EDIT_HELPTEXT))
        helptext = str(helptexts[0]) if helptexts else None

        # sempkm:bodyTemplate precedence:
        # 1. NodeShape sempkm:bodyTemplate
        # 2. Body PropertyShape sempkm:bodyTemplate
        # 3. Body PropertyShape sh:defaultValue
        shape_templates = list(graph.objects(shape_node, SEMPKM_BODY_TEMPLATE))
        body_template: str | None = str(shape_templates[0]) if shape_templates else None
        if body_template is None:
            for prop in properties:
                if _is_body_property(prop):
                    if prop.body_template:
                        body_template = prop.body_template
                        break
                    if prop.default_value:
                        body_template = prop.default_value
                        break

        return NodeShapeForm(
            shape_iri=str(shape_node),
            target_class=target_class,
            label=label,
            groups=groups,
            properties=properties,
            helptext=helptext,
            body_template=body_template,
            target_class_label=target_class_label,
        )

    def _extract_property_shape(
        self, graph: Graph, prop_node
    ) -> PropertyShape | None:
        """Extract a PropertyShape from a property shape node."""
        # sh:path is required
        paths = list(graph.objects(prop_node, SH.path))
        if not paths:
            return None
        path = str(paths[0])

        # sh:name for human-readable label
        name = self._resolve_property_name(graph, prop_node, paths[0])

        # sh:datatype
        datatypes = list(graph.objects(prop_node, SH.datatype))
        datatype = str(datatypes[0]) if datatypes else None

        # sh:class (target class for object references)
        classes = list(graph.objects(prop_node, SH["class"]))
        target_class = str(classes[0]) if classes else None

        # sh:nodeKind (e.g. sh:IRI, sh:Literal, sh:BlankNodeOrIRI)
        node_kinds = list(graph.objects(prop_node, SH.nodeKind))
        node_kind = str(node_kinds[0]) if node_kinds else None

        # sh:order
        orders = list(graph.objects(prop_node, SH.order))
        order = float(orders[0]) if orders else 0.0

        # sh:group
        groups = list(graph.objects(prop_node, SH.group))
        group = str(groups[0]) if groups else None

        # sh:minCount
        min_counts = list(graph.objects(prop_node, SH.minCount))
        min_count = int(min_counts[0]) if min_counts else 0

        # sh:maxCount
        max_counts = list(graph.objects(prop_node, SH.maxCount))
        max_count = int(max_counts[0]) if max_counts else None

        # sh:in (RDF list) -- use rdflib Collection to traverse
        in_values = self._extract_in_values(graph, prop_node)

        # sh:defaultValue
        defaults = list(graph.objects(prop_node, SH.defaultValue))
        default_value = str(defaults[0]) if defaults else None

        # sh:description
        descriptions = list(graph.objects(prop_node, SH.description))
        description = str(descriptions[0]) if descriptions else None

        # sempkm:editHelpText
        helptexts = list(graph.objects(prop_node, SEMPKM_EDIT_HELPTEXT))
        helptext = str(helptexts[0]) if helptexts else None

        # sempkm:bodyTemplate (property-level, e.g. on body PropertyShape)
        prop_templates = list(graph.objects(prop_node, SEMPKM_BODY_TEMPLATE))
        body_template = str(prop_templates[0]) if prop_templates else None

        return PropertyShape(
            path=path,
            name=name,
            datatype=datatype,
            target_class=target_class,
            order=order,
            group=group,
            min_count=min_count,
            max_count=max_count,
            in_values=in_values,
            default_value=default_value,
            description=description,
            helptext=helptext,
            node_kind=node_kind,
            body_template=body_template,
        )

    def _extract_in_values(self, graph: Graph, prop_node) -> list[str]:
        """Extract sh:in list values using rdflib Collection.

        sh:in uses an RDF list (rdf:first/rdf:rest chain). rdflib's
        Collection class handles traversal correctly per Research Pitfall 2.
        """
        in_list_heads = list(graph.objects(prop_node, SH["in"]))
        if not in_list_heads:
            return []
        try:
            collection = Collection(graph, in_list_heads[0])
            return [str(item) for item in collection]
        except Exception:
            logger.warning(
                "Failed to extract sh:in values for %s", prop_node, exc_info=True
            )
            return []

    def _extract_property_group(
        self, graph: Graph, group_node: URIRef
    ) -> PropertyGroup | None:
        """Extract a PropertyGroup from a group node."""
        label = self._resolve_label(graph, group_node)
        orders = list(graph.objects(group_node, SH.order))
        order = float(orders[0]) if orders else 0.0
        return PropertyGroup(iri=str(group_node), label=label, order=order)

    def _resolve_label(self, graph: Graph, node) -> str:
        """Resolve a human-readable label for a node.

        Precedence: sh:name > rdfs:label > local name from IRI.
        """
        # sh:name
        names = list(graph.objects(node, SH.name))
        if names:
            return str(names[0])

        # rdfs:label
        labels = list(graph.objects(node, RDFS.label))
        if labels:
            return str(labels[0])

        # Fall back to local name extraction from IRI
        return self._local_name(str(node))

    def _resolve_property_name(self, graph: Graph, prop_node, path_node) -> str:
        """Resolve a human-readable name for a property shape.

        Precedence: sh:name on the property shape > rdfs:label on the
        sh:path target > local name from the path IRI.
        """
        # sh:name on the property shape
        names = list(graph.objects(prop_node, SH.name))
        if names:
            return str(names[0])

        # rdfs:label on the sh:path target
        labels = list(graph.objects(path_node, RDFS.label))
        if labels:
            return str(labels[0])

        # Fall back to local name from the path IRI
        return self._local_name(str(path_node))

    @staticmethod
    def _local_name(iri: str) -> str:
        """Extract the local name from an IRI.

        Splits on '#' then '/' and returns the last segment.
        """
        if "#" in iri:
            return iri.rsplit("#", 1)[-1]
        if "/" in iri:
            return iri.rsplit("/", 1)[-1]
        return iri

    async def _resolve_target_class_labels(
        self,
        forms: list[NodeShapeForm],
        label_service: LabelService | None = None,
    ) -> None:
        """Populate ``target_class_label`` on each form from ontology/LabelService.

        Resolves ``skos:prefLabel`` / ``rdfs:label`` on ``form.target_class``
        across installed model ontology graphs, user-types, and ``LabelService``,
        falling back cleanly to ``strip_shape_suffix(form.label)``.
        """
        if not forms:
            return

        unresolved: list[NodeShapeForm] = []
        for form in forms:
            if form.target_class_label:
                self._class_label_cache[form.target_class] = form.target_class_label
                continue
            cached = self._class_label_cache.get(form.target_class)
            if cached:
                form.target_class_label = cached
            else:
                unresolved.append(form)

        if not unresolved:
            return

        resolved: dict[str, str] = {}
        class_iris = list({form.target_class for form in unresolved if form.target_class})

        # 1. Query installed model ontology graphs, user-types, and current graph
        if class_iris:
            try:
                model_sparql = f"""SELECT ?modelId WHERE {{
  GRAPH <{MODELS_GRAPH}> {{
    ?model a <{SEMPKM_NS}MentalModel> ;
           <{SEMPKM_NS}modelId> ?modelId .
  }}
}}"""
                model_res = await self._client.query(model_sparql)
                bindings = model_res.get("results", {}).get("bindings", [])
                from_graphs = [
                    f"FROM <urn:sempkm:model:{b['modelId']['value']}:ontology>"
                    for b in bindings
                    if b.get("modelId", {}).get("value")
                ]
                from_graphs.append("FROM <urn:sempkm:user-types>")
                from_graphs.append(f"FROM <{CURRENT_GRAPH}>")
                values_clause = " ".join(f"(<{iri}>)" for iri in class_iris)
                label_sparql = (
                    "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
                    "PREFIX skos: <http://www.w3.org/2004/02/skos/core#>\n"
                    "SELECT ?cls (COALESCE(?pref, ?rdfs) AS ?label)\n"
                    + "\n".join(from_graphs)
                    + "\nWHERE {\n"
                    f"  VALUES (?cls) {{ {values_clause} }}\n"
                    '  OPTIONAL { ?cls skos:prefLabel ?pref . FILTER(!ISLITERAL(?pref) || LANG(?pref) = "" || LANGMATCHES(LANG(?pref), "en")) }\n'
                    '  OPTIONAL { ?cls rdfs:label ?rdfs . FILTER(!ISLITERAL(?rdfs) || LANG(?rdfs) = "" || LANGMATCHES(LANG(?rdfs), "en")) }\n'
                    "}"
                )
                label_res = await self._client.query(label_sparql)
                for b in label_res.get("results", {}).get("bindings", []):
                    cls_iri = b.get("cls", {}).get("value", "")
                    lbl = b.get("label", {}).get("value", "").strip()
                    if cls_iri and lbl and cls_iri not in resolved:
                        resolved[cls_iri] = strip_shape_suffix(lbl)
            except Exception:
                logger.debug(
                    "Ontology target_class label lookup failed; falling back",
                    exc_info=True,
                )

        # 2. Query LabelService for any remaining class IRIs
        svc = label_service or self._label_service
        remaining_iris = [iri for iri in class_iris if iri not in resolved]
        if svc is not None and remaining_iris:
            try:
                svc_labels = await svc.resolve_batch(remaining_iris)
                for iri, lbl in svc_labels.items():
                    clean = lbl.strip() if isinstance(lbl, str) else ""
                    if clean and clean != iri and clean != humanize_iri(iri):
                        resolved[iri] = strip_shape_suffix(clean)
            except Exception:
                logger.debug(
                    "LabelService target_class label lookup failed; falling back",
                    exc_info=True,
                )

        # 3. Assign resolved labels or strip_shape_suffix(form.label) fallback
        for form in unresolved:
            fallback = strip_shape_suffix(form.label) or humanize_iri(form.target_class)
            label_val = resolved.get(form.target_class) or fallback
            form.target_class_label = label_val
            if form.target_class and label_val:
                self._class_label_cache[form.target_class] = label_val

    async def get_node_shapes(
        self, label_service: LabelService | None = None
    ) -> list[NodeShapeForm]:
        """Query all NodeShapes from installed model shapes graphs.

        Fetches the complete shapes graph via SPARQL CONSTRUCT, then
        traverses it with rdflib to extract NodeShapeForm metadata
        for each sh:NodeShape with sh:targetClass.

        Returns:
            List of NodeShapeForm dataclasses, one per shape.
        """
        graph = await self._fetch_shapes_graph()
        if len(graph) == 0:
            return []

        forms: list[NodeShapeForm] = []
        for shape_node in graph.subjects(RDF.type, SH.NodeShape):
            if not isinstance(shape_node, URIRef):
                continue
            form = self._extract_node_shape(graph, shape_node)
            if form is not None:
                forms.append(form)

        await self._resolve_target_class_labels(forms, label_service=label_service)
        logger.info("Extracted %d node shape forms", len(forms))
        return forms

    async def get_form_for_type(
        self,
        type_iri: str,
        label_service: LabelService | None = None,
    ) -> NodeShapeForm | None:
        """Get form metadata for a specific target class.

        Results are cached per type_iri with the same TTL as the shapes
        graph cache.  Cache misses fetch all shapes and find the one
        whose sh:targetClass matches the given type IRI.

        If the shape has no properties (e.g. a custom class with a bare
        SHACL shape), injects default Title and Description fields so
        the create form is always usable.

        Args:
            type_iri: The target class IRI to find a form for.

        Returns:
            NodeShapeForm for the type, or None if not found.
        """
        cached = self._form_cache.get(type_iri)
        if cached is not None:
            logger.debug("form cache HIT for %s", type_iri)
            return cached

        logger.debug("form cache MISS for %s", type_iri)

        forms = await self.get_node_shapes(label_service=label_service)
        for form in forms:
            if form.target_class == type_iri:
                if not form.properties:
                    form.properties = self._default_properties()
                self._form_cache[type_iri] = form
                return form

        # Cache the miss too so we don't re-query for unknown types
        # Use a sentinel: store None is not possible with TTLCache get(),
        # so we don't cache misses — they'll re-query each time.
        return None

    async def get_property_shapes_for_type(
        self, type_iri: str
    ) -> dict[str, PropertyShape]:
        """Return ``{path_iri: PropertyShape}`` for all NodeShapes targeting *type_iri*.

        Merges properties if multiple NodeShapes target the same class.
        """
        return await self.get_property_shapes_for_types([type_iri])

    async def get_property_shapes_for_types(
        self, type_iris: list[str]
    ) -> dict[str, PropertyShape]:
        """Return merged ``{path_iri: PropertyShape}`` across *type_iris*.

        Iterates all NodeShapes whose ``sh:targetClass`` is in *type_iris*
        and combines their property constraints by ``sh:path``. When multiple
        NodeShapes declare the same path, non-empty constraint fields
        (``datatype``, ``target_class``, ``node_kind``) are merged so no
        typing constraint is dropped.
        """
        if not type_iris:
            return {}

        target_set = set(type_iris)
        forms = await self.get_node_shapes()
        merged: dict[str, PropertyShape] = {}

        for form in forms:
            if form.target_class not in target_set:
                continue
            for prop in form.properties:
                existing = merged.get(prop.path)
                if existing is None:
                    merged[prop.path] = prop
                elif (
                    (existing.datatype is None and prop.datatype is not None)
                    or (existing.target_class is None and prop.target_class is not None)
                    or (existing.node_kind is None and prop.node_kind is not None)
                ):
                    merged[prop.path] = PropertyShape(
                        path=existing.path,
                        name=existing.name,
                        datatype=existing.datatype or prop.datatype,
                        target_class=existing.target_class or prop.target_class,
                        order=existing.order,
                        group=existing.group,
                        min_count=existing.min_count,
                        max_count=existing.max_count,
                        in_values=existing.in_values or prop.in_values,
                        default_value=existing.default_value,
                        description=existing.description,
                        helptext=existing.helptext,
                        node_kind=existing.node_kind or prop.node_kind,
                        body_template=existing.body_template or prop.body_template,
                    )

        return merged

    @staticmethod
    def _default_properties() -> list[PropertyShape]:
        """Return minimal Title + Description fields for bare shapes."""
        return [
            PropertyShape(
                path="http://purl.org/dc/terms/title",
                name="Title",
                description="The display name for this object.",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                order=1.0,
                min_count=1,
                max_count=1,
            ),
            PropertyShape(
                path="http://www.w3.org/2000/01/rdf-schema#comment",
                name="Description",
                description="A short description of what this object is about.",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                order=2.0,
                min_count=0,
                max_count=1,
            ),
        ]

    async def get_labels_for_predicates(
        self, predicate_iris: list[str]
    ) -> dict[str, str]:
        """Resolve human-readable labels for predicate IRIs via SHACL shapes.

        Iterates all ``sh:PropertyShape`` nodes in the shapes graph. For each
        whose ``sh:path`` matches a requested IRI, extracts ``sh:name`` first,
        then ``rdfs:label`` on the path node, then falls back to the IRI local
        name.

        This is the correct resolution path for **vocabulary terms** like
        ``dcterms:title`` — they live in shapes/ontology graphs, not in
        ``urn:sempkm:current``, so ``LabelService.resolve_batch()`` will not
        find them.

        Returns:
            ``{predicate_iri: human_label}`` for every requested IRI that
            could be resolved to something other than the raw IRI.
        """
        if not predicate_iris:
            return {}
        try:
            graph = await self._fetch_shapes_graph()
            if len(graph) == 0:
                return {}

            wanted = set(predicate_iris)
            labels: dict[str, str] = {}

            # Collect all property shape nodes: explicitly typed AND inline
            # via sh:property (blank nodes may lack rdf:type sh:PropertyShape)
            prop_nodes: set = set(graph.subjects(RDF.type, SH.PropertyShape))
            for obj in graph.objects(predicate=SH.property):
                prop_nodes.add(obj)

            for prop_node in prop_nodes:
                paths = list(graph.objects(prop_node, SH.path))
                if not paths:
                    continue
                path_iri = str(paths[0])
                if path_iri not in wanted or path_iri in labels:
                    continue

                label = self._resolve_property_name(graph, prop_node, paths[0])
                # Only include if we resolved something beyond the raw IRI
                if label and label != path_iri:
                    labels[path_iri] = label

            return labels
        except Exception:
            logger.warning(
                "Failed to resolve predicate labels from shapes graph",
                exc_info=True,
            )
            return {}

    async def get_helptext_for_predicates(
        self, predicate_iris: list[str]
    ) -> dict[str, str]:
        """Extract helptext for predicate IRIs from SHACL property shapes.

        For each ``sh:PropertyShape`` whose ``sh:path`` matches a requested
        IRI, returns ``sempkm:editHelpText`` (preferred) or ``sh:description``
        as the helptext string.

        Returns:
            ``{predicate_iri: helptext}`` — only includes predicates that
            have helptext in the shapes graph.
        """
        if not predicate_iris:
            return {}
        try:
            graph = await self._fetch_shapes_graph()
            if len(graph) == 0:
                return {}

            wanted = set(predicate_iris)
            helptext_map: dict[str, str] = {}

            # Collect all property shape nodes: explicitly typed AND inline
            # via sh:property (blank nodes may lack rdf:type sh:PropertyShape)
            prop_nodes: set = set(graph.subjects(RDF.type, SH.PropertyShape))
            for obj in graph.objects(predicate=SH.property):
                prop_nodes.add(obj)

            for prop_node in prop_nodes:
                paths = list(graph.objects(prop_node, SH.path))
                if not paths:
                    continue
                path_iri = str(paths[0])
                if path_iri not in wanted or path_iri in helptext_map:
                    continue

                # Prefer sempkm:editHelpText, fall back to sh:description
                helptexts = list(
                    graph.objects(prop_node, SEMPKM_EDIT_HELPTEXT)
                )
                if helptexts:
                    helptext_map[path_iri] = str(helptexts[0])
                    continue
                descriptions = list(
                    graph.objects(prop_node, SH.description)
                )
                if descriptions:
                    helptext_map[path_iri] = str(descriptions[0])

            return helptext_map
        except Exception:
            logger.warning(
                "Failed to resolve predicate helptext from shapes graph",
                exc_info=True,
            )
            return {}

    async def get_types(
        self,
        exclude_iris: set[str] | None = None,
        label_service: LabelService | None = None,
    ) -> list[dict]:
        """Return list of available types for the type picker.

        Each entry contains the targetClass IRI and a human-readable label.

        Args:
            exclude_iris: Optional set of type IRIs to omit from results
                (used to hide internal/bookkeeping types from the browser).
            label_service: Optional LabelService override for target class
                label resolution.

        Returns:
            List of dicts with 'iri' and 'label' keys.
        """
        forms = await self.get_node_shapes(label_service=label_service)
        types = [
            {
                "iri": form.target_class,
                "label": form.target_class_label or strip_shape_suffix(form.label),
            }
            for form in forms
        ]
        if exclude_iris:
            types = [t for t in types if t["iri"] not in exclude_iris]
        return types

    @staticmethod
    def render_body_template(
        template: str,
        *,
        title: str = "",
        type_label: str = "",
        now: datetime | None = None,
        keep_missing_title: bool = False,
    ) -> str:
        """Safely expand supported placeholders in a starter Markdown body template.

        Supported placeholders:
          - ``{{date}}`` -> ``YYYY-MM-DD`` (UTC)
          - ``{{datetime}}`` -> ``YYYY-MM-DD HH:MM`` (UTC)
          - ``{{iso_datetime}}`` -> ISO-8601 timestamp (seconds precision)
          - ``{{title}}`` -> object title (kept as ``{{title}}`` when
            ``keep_missing_title=True`` and ``title`` is empty)
          - ``{{type}}`` -> human-readable type label

        Unknown placeholders and arbitrary Python syntax are left untouched.
        """
        if not isinstance(template, str) or not template:
            return ""
        dt = now or datetime.now(timezone.utc)
        clean_title = title.strip() if isinstance(title, str) else ""
        clean_type = type_label.strip() if isinstance(type_label, str) else ""

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key == "date":
                return dt.date().isoformat()
            if key == "datetime":
                return dt.strftime("%Y-%m-%d %H:%M")
            if key == "iso_datetime":
                return dt.isoformat(timespec="seconds")
            if key == "title":
                if clean_title:
                    return clean_title
                return match.group(0) if keep_missing_title else ""
            if key == "type":
                return clean_type if clean_type else match.group(0)
            return match.group(0)

        return _TEMPLATE_VAR_RE.sub(_replace, template)
