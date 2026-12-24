"""Inference that reworks only what a change touches. Runs in the RDF worker process.

An :class:`Engine` holds the data and everything derived from it. After a change it
gives the same results as :func:`app.inference.compute.infer` on the new data:

* The OWL statements models use here (inverse, symmetric, sub-property, sub-class,
  union, domain, range) each derive from one triple, so a changed triple changes only its own
  results.
* For a model's ``sh:rule``, the query says which links connect a changed triple to the
  object the rule is about. Following those links backwards gives the objects whose
  results may differ, so models do not have to declare anything.

Anything it cannot follow raises :class:`Unsupported`; use the full run instead.
"""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass

from rdflib import BNode, Graph, Literal, URIRef, Variable
from rdflib.namespace import OWL, RDF, RDFS, SH
from rdflib.plugins.sparql.parserutils import CompValue

from app.inference.compute import Typed, Triple
from app.inference.entailments import classify_entailment
from app.rdf.sparql_cache import prepare
from app.rdf.worker import TurtleDocs, parse_turtle

THIS = Variable("this")
_OWL_OK = {
    OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty, OWL.AnnotationProperty, OWL.Ontology,
    OWL.SymmetricProperty, OWL.NamedIndividual, OWL.Thing, OWL.inverseOf, OWL.versionInfo,
    OWL.versionIRI, OWL.imports, OWL.unionOf,
}
MAX_EVALUATIONS_PER_OBJECT = 20


class Unsupported(Exception):
    """The models or the data need the full run."""


def _patterns(node, found: list) -> list:
    """All triple patterns in a query's algebra, including those in filters."""
    if isinstance(node, CompValue):
        if node.name in ("SERVICE", "ServiceGraphPattern", "Graph"):
            raise Unsupported(node.name)
        for key, value in node.items():
            if key != "triples":
                _patterns(value, found)
                continue
            # A BGP, or a TriplesBlock inside EXISTS. rdflib may keep the latter flat.
            for item in value:
                if len(item) % 3:
                    raise Unsupported("unexpected triple pattern")
                found.extend(tuple(item[i:i + 3]) for i in range(0, len(item), 3))
    elif isinstance(node, (list, tuple, set)):
        for item in node:
            _patterns(item, found)
    return found


@dataclass(eq=False)
class Rule:
    """One sh:rule, with for each triple pattern the links that lead back to $this."""

    order: float
    target: URIRef
    query: object
    patterns: list[tuple[Triple, list[tuple]]]


def _read_rules(graph: Graph) -> list[Rule]:
    rules = []
    for shape, node in graph.subject_objects(SH.rule):
        targets = list(graph.objects(shape, SH.targetClass))
        texts = list(graph.objects(node, SH.construct))
        other = [p for p in (SH.target, SH.targetNode, SH.targetSubjectsOf, SH.targetObjectsOf)
                 if (shape, p, None) in graph]
        if other or not targets or len(texts) != 1 or (node, SH.condition, None) in graph:
            raise Unsupported(f"rule on {shape}")
        if any(str(v).lower() == "true" for n in (shape, node) for v in graph.objects(n, SH.deactivated)):
            continue
        declared = [d for source in graph.objects(node, SH.prefixes) for d in graph.objects(source, SH.declare)]
        prefixes = {str(graph.value(d, SH.prefix)): URIRef(str(graph.value(d, SH.namespace))) for d in declared}
        query = prepare(str(texts[0]), None, frozenset(prefixes.items()))
        found = _patterns(query.algebra.p, [])
        for s, p, o in found:
            if not isinstance(p, URIRef):
                raise Unsupported(f"variable or path predicate in the rule on {shape}")
        # A rule without an order runs first, as in pyshacl.
        order = float(graph.value(node, SH.order) or 0)
        patterns = [(t, _steps_to_this(t, found)) for t in found]
        rules += [Rule(order, target, query, patterns) for target in targets]
    return sorted(rules, key=lambda r: r.order)


def _steps_to_this(pattern: Triple, found: list[Triple]) -> list[tuple]:
    """Shortest list of links (from, predicate, forward?, to) from a pattern to $this."""
    queue = deque((v, []) for v in (pattern[0], pattern[2]) if isinstance(v, (Variable, BNode)))
    seen = {v for v, _ in queue}
    while queue:
        var, steps = queue.popleft()
        if var == THIS:
            return steps or [(THIS, None, True, THIS)]
        for s, p, o in found:
            for here, there, forward in ((s, o, True), (o, s, False)):
                if here == var and isinstance(there, (Variable, BNode)) and there not in seen:
                    seen.add(there)
                    queue.append((there, [*steps, (var, p, forward, there)]))
    raise Unsupported("a rule pattern is not connected to $this")


class Engine:
    def __init__(self, data: Graph, ontology: Graph, rules: Graph, enabled_types: set[str]) -> None:
        self.enabled = set(enabled_types)
        self.ontology = ontology
        self._read_ontology()
        self.rules = _read_rules(rules) if "sh:rule" in self.enabled else []
        self.data: set[Triple] = set()
        self.graph = Graph()                                   # data, ontology and all results
        self.owl: Counter[Triple] = Counter()                  # OWL result -> triples giving it
        self.by_rule: dict[Triple, set] = defaultdict(set)     # rule result -> (rule, object)
        self.outputs: dict[tuple, set[Triple]] = {}            # (rule, object) -> its results
        self.result: dict[Triple, str] = {}
        self._dirty: set[tuple] = set()
        self._touched: set[Triple] = set()
        for triple in ontology:
            self._add_base(triple)
        self.change(set(), set(data))

    # -- OWL -----------------------------------------------------------------

    def _read_ontology(self) -> None:
        onto = self.ontology
        for s, p, o in onto:
            for term in (p, o):
                if isinstance(term, URIRef) and term in OWL and term not in _OWL_OK:
                    raise Unsupported(str(term))
        parents = Graph()
        for c, parent in onto.subject_objects(RDFS.subClassOf):
            parents.add((c, RDFS.subClassOf, parent))
        for union, members in onto.subject_objects(OWL.unionOf):
            for member in onto.items(members):
                parents.add((member, RDFS.subClassOf, union))
        self.supers = {c: set(parents.transitive_objects(c, RDFS.subClassOf)) - {c}
                       for c in set(parents.subjects())}
        inverse = defaultdict(set)
        for a, b in onto.subject_objects(OWL.inverseOf):
            inverse[a].add(b)
            inverse[b].add(a)
        for p in onto.subjects(RDF.type, OWL.SymmetricProperty):
            inverse[p].add(p)
        # predicate -> every (predicate, swapped?) that follows from it
        self.implied: dict = {}
        for start in set(onto.subjects(RDFS.subPropertyOf)) | set(inverse):
            seen, todo = {(start, False)}, [(start, False)]
            while todo:
                p, swapped = todo.pop()
                for item in [(q, swapped) for q in onto.objects(p, RDFS.subPropertyOf)] + [
                    (q, not swapped) for q in inverse[p]
                ]:
                    if item not in seen:
                        seen.add(item)
                        todo.append(item)
            self.implied[start] = seen
        self.domains, self.ranges = defaultdict(set), defaultdict(set)
        for p, c in onto.subject_objects(RDFS.domain):
            self.domains[p].add(c)
        for p, c in onto.subject_objects(RDFS.range):
            self.ranges[p].add(c)

    def _owl_results(self, triple: Triple) -> set[Triple]:
        s, p, o = triple
        found: set[Triple] = set()
        types: set[tuple] = {(s, o)} if p == RDF.type else set()
        for q, swapped in self.implied.get(p, {(p, False)}):
            a, b = (o, s) if swapped else (s, o)
            found.add((a, q, b))
            types |= {(a, c) for c in self.domains.get(q, ())} | {(b, c) for c in self.ranges.get(q, ())}
        for node, cls in types:
            found |= {(node, RDF.type, c) for c in (cls, *self.supers.get(cls, ()))}
        found.discard(triple)
        return {t for t in found if not any(isinstance(x, (BNode, Literal)) for x in (t[0], t[2]))}

    # -- keeping the graph in step -------------------------------------------

    def _settle(self, triple: Triple) -> None:
        """Add or remove a triple depending on whether anything still supports it."""
        self._touched.add(triple)
        wanted = (triple in self.data or triple in self.ontology
                  or self.owl[triple] > 0 or bool(self.by_rule.get(triple)))
        if wanted == (triple in self.graph):
            return
        if wanted:
            self.graph.add(triple)
            self._mark(triple)
        else:
            self._mark(triple)  # while the links around it are still there
            self.graph.remove(triple)

    def _mark(self, triple: Triple) -> None:
        """Mark each (rule, object) whose result may depend on the triple."""
        s, p, o = triple
        for rule in self.rules:
            if p == RDF.type and o == rule.target:
                self._dirty.add((rule, s))
            for (ps, pp, po), steps in rule.patterns:
                if pp != p or any(not isinstance(x, (Variable, BNode)) and x != y for x, y in ((ps, s), (po, o))):
                    continue
                start = steps[0][0]
                nodes = {y for x, y in ((ps, s), (po, o)) if x == start}
                for _, link, forward, _ in steps:
                    if link is not None:
                        nodes = {n for node in nodes for n in (
                            self.graph.objects(node, link) if forward else self.graph.subjects(link, node))}
                self._dirty |= {(rule, node) for node in nodes}

    def _add_base(self, triple: Triple) -> None:
        for derived in self._owl_results(triple):
            self.owl[derived] += 1
            self._settle(derived)
        self._settle(triple)

    def change(self, removed: set[Triple], added: set[Triple]) -> tuple[Typed, list[Triple]]:
        """Apply a change to the data. Returns the results that are new and those gone."""
        if any(p in OWL and p not in _OWL_OK for _, p, _ in added):
            raise Unsupported("OWL statement in the data")
        self._touched = set()
        for triple in removed & self.data:
            self.data.discard(triple)
            for derived in self._owl_results(triple):
                self.owl[derived] -= 1
                self._settle(derived)
            self._settle(triple)
        for triple in added - self.data:
            self.data.add(triple)
            self._add_base(triple)
        self._run_rules()
        return self._publish()

    def _set_outputs(self, key: tuple, new: set[Triple]) -> None:
        old = self.outputs.pop(key, set())
        was_dirty = key in self._dirty
        if new:
            self.outputs[key] = new
        for triple in old - new:
            self.by_rule[triple].discard(key)
            if not self.by_rule[triple]:
                del self.by_rule[triple]
            self._settle(triple)
        for triple in new - old:
            self.by_rule[triple].add(key)
            self._settle(triple)
        # "Unless it already has one" would otherwise make a result undo itself.
        if not was_dirty:
            self._dirty.discard(key)

    def _run_rules(self) -> None:
        times: Counter[tuple] = Counter()
        while self._dirty:
            # Withdraw first, including whatever builds on it, so that no result can
            # keep itself alive or block its own rule.
            withdrawn: set[tuple] = set()
            while todo := self._dirty - withdrawn:
                for key in todo:
                    withdrawn.add(key)
                    self._set_outputs(key, set())
            self._dirty = set()
            first = min(rule.order for rule, _ in withdrawn)
            for key in withdrawn:
                rule, node = key
                if rule.order > first:
                    self._dirty.add(key)
                    continue
                times[key] += 1
                if times[key] > MAX_EVALUATIONS_PER_OBJECT:
                    raise Unsupported("the rules do not settle")
                if (node, RDF.type, rule.target) in self.graph:
                    found = self.graph.query(rule.query, initBindings={"this": node}).graph
                    self._set_outputs(key, {
                        t for t in found
                        if not isinstance(t[0], (BNode, Literal)) and not isinstance(t[2], BNode)
                    })

    def _publish(self) -> tuple[Typed, list[Triple]]:
        added, gone = [], []
        for triple in self._touched:
            etype = None
            if triple not in self.data and triple not in self.ontology:
                if self.owl[triple] > 0:
                    etype = classify_entailment(*triple, self.ontology)
                elif self.by_rule.get(triple):
                    etype = "sh:rule"
            if etype not in self.enabled:
                etype = None
            if self.result.get(triple) == etype:
                continue
            if etype is None:
                del self.result[triple]
                gone.append(triple)
            else:
                self.result[triple] = etype
                added.append((triple, etype))
        return added, gone


# -- Entry points for the worker process, which keeps one engine ----------------

_engine: Engine | None = None
_token: str | None = None


def load(token: str, data: TurtleDocs, ontology: TurtleDocs, rules: TurtleDocs,
         enabled_types: set[str]) -> Typed | None:
    """Start from all data and return every result, or None if unsupported."""
    global _engine, _token
    _engine = _token = None
    try:
        engine = Engine(parse_turtle(data), parse_turtle(ontology), parse_turtle(rules), enabled_types)
    except Unsupported:
        return None
    _engine, _token = engine, token
    return list(engine.result.items())


def update(token: str, new_token: str, subjects: set[str], data: TurtleDocs,
           enabled_types: set[str]) -> tuple[Typed, list[Triple]] | None:
    """Replace everything stated about *subjects* with *data*.

    Returns the new and removed results, or None if a full load is needed: this
    process holds another state than *token*, or the change is unsupported.
    """
    global _engine, _token
    if _engine is None or _token != token or _engine.enabled != enabled_types:
        return None
    engine, _engine, _token = _engine, None, None
    new = set(parse_turtle(data))
    old = {t for s in subjects for t in engine.graph.triples((URIRef(s), None, None)) if t in engine.data}
    try:
        changed = engine.change(old - new, new - old)
    except Unsupported:
        return None
    _engine, _token = engine, new_token
    return changed
