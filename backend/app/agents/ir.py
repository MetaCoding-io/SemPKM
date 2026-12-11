"""BehaviorSpec IR compiler for SemPKM Sequential Behavior Trees (GH #145).

Implements ``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §3.4, §3.7 & §9.6:
- Validates skolemised node IRIs and rejects blank nodes (``_:...`` or ``BNode``)
  everywhere in behavior definitions so semantic diffs and durable cursors
  remain stable.
- Explicitly rejects ``Parallel`` nodes in v1.
- Supports sequential control nodes (``Sequence``, ``Selector`` / ``Fallback``,
  ``Guard``, ``Condition``, ``BudgetGuard``, ``Retry``, ``Timeout``) and
  recorded activity nodes (``SparqlSelect``, ``ConstructProposal``,
  ``LLMInterpret``, ``RequestApproval``, ``SemPKMCommand``, ``WriteHypothesis``).
- Emits deterministic canonical compiled IR JSON and its SHA-256 ``ir_hash``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from rdflib import BNode, Graph, URIRef
from rdflib.namespace import RDF

CONTROL_NODE_TYPES = frozenset({
    "Sequence",
    "Selector",
    "Fallback",  # normalized alias for Selector
    "Guard",
    "Condition",
    "BudgetGuard",
    "Retry",
    "Timeout",
})

DECORATOR_NODE_TYPES = frozenset({
    "Guard",
    "Condition",
    "BudgetGuard",
    "Retry",
    "Timeout",
})

COMPOSITE_NODE_TYPES = frozenset({
    "Sequence",
    "Selector",
    "Fallback",
})

ACTIVITY_NODE_TYPES = frozenset({
    "SparqlSelect",
    "ConstructProposal",
    "LLMInterpret",
    "RequestApproval",
    "SemPKMCommand",
    "WriteHypothesis",
})

ALLOWED_AUTONOMY_LEVELS = frozenset({
    "observe",
    "propose",
    "act-reversible",
    "act",
})

DEFAULT_HANDLER_VERSION = "1.0.0"
AVAILABLE_HANDLER_VERSIONS: set[str] = {"1.0.0"}

_AGENTS_NS = "urn:sempkm:model:agents:"


class BehaviorCompileError(ValueError):
    """Raised when a BehaviorSpec violates v1 compilation or skolemisation rules."""


def is_handler_version_available(handler_version: str) -> bool:
    """Return True if *handler_version* is registered in this runtime."""
    return handler_version in AVAILABLE_HANDLER_VERSIONS


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _validate_skolem_iri(raw_iri: Any, context_label: str) -> str:
    if not isinstance(raw_iri, str) or not raw_iri.strip():
        raise BehaviorCompileError(f"{context_label}: missing required skolemised node IRI")
    iri = raw_iri.strip()
    if iri.startswith("_:"):
        raise BehaviorCompileError(
            f"{context_label}: blank node {iri!r} is forbidden; use a skolemised IRI"
        )
    if not iri.startswith(("urn:", "http://", "https://")):
        raise BehaviorCompileError(
            f"{context_label}: node IRI {iri!r} must be a skolemised urn:/http(s):// IRI"
        )
    return iri


def _scan_for_blank_nodes(value: Any, path: str = "$") -> None:
    """Recursively reject any blank node identifiers (``_:...``) in JSON/dict payloads."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("_:"):
            raise BehaviorCompileError(
                f"Blank node {stripped!r} at {path} is forbidden; skolemised IRIs are required"
            )
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _scan_for_blank_nodes(item, f"{path}[{idx}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and k.strip().startswith("_:"):
                raise BehaviorCompileError(
                    f"Blank node key {k!r} at {path} is forbidden; skolemised IRIs are required"
                )
            _scan_for_blank_nodes(v, f"{path}.{k}")


def _validate_rdf_graph_no_bnodes(rdf_payload: Any) -> None:
    """If an RDF JSON-LD or Turtle graph is supplied, parse with rdflib and forbid BNodes."""
    if rdf_payload is None:
        return
    if isinstance(rdf_payload, dict) and not rdf_payload:
        return
    g = Graph()
    try:
        if isinstance(rdf_payload, str):
            stripped = rdf_payload.strip()
            if not stripped:
                return
            fmt = "json-ld" if stripped.startswith(("{", "[")) else "turtle"
            g.parse(data=stripped, format=fmt)
        elif isinstance(rdf_payload, (dict, list)):
            g.parse(data=json.dumps(rdf_payload), format="json-ld")
        else:
            return
    except Exception as exc:
        raise BehaviorCompileError(f"Invalid RDF source in BehaviorSpec: {exc}") from exc

    for s, p, o in g:
        if isinstance(s, BNode) or isinstance(p, BNode) or isinstance(o, BNode):
            raise BehaviorCompileError(
                "Blank nodes (rdflib BNode) are forbidden in BehaviorSpec RDF definitions; "
                "all nodes must have skolemised IRIs"
            )


@dataclass
class CompiledBehavior:
    """Validated compiled BehaviorSpec IR ready for deployment."""

    behavior_iri: str
    version: str
    agent_iri: str
    name: str
    handler_version: str
    autonomy_level: str
    compiled_ir: dict[str, Any]
    ir_hash: str
    node_count: int
    warnings: list[str] = field(default_factory=list)


class BehaviorIRCompiler:
    """Compiles skolemised sequential BehaviorSpec trees into deterministic IR."""

    def compile(
        self,
        *,
        behavior_iri: str,
        version: str,
        agent_iri: str,
        name: str,
        tree: dict[str, Any],
        handler_version: str = DEFAULT_HANDLER_VERSION,
        autonomy_level: str = "propose",
        source_rdf: Any = None,
    ) -> CompiledBehavior:
        """Validate and compile a behavior tree dict (and optional RDF source) into IR."""
        clean_behavior_iri = _validate_skolem_iri(behavior_iri, "behavior_iri")
        clean_agent_iri = _validate_skolem_iri(agent_iri, "agent_iri")
        clean_version = (version or "").strip()
        if not clean_version:
            raise BehaviorCompileError("version must not be empty")
        clean_name = (name or "").strip()
        if not clean_name:
            raise BehaviorCompileError("name must not be empty")

        clean_handler = (handler_version or DEFAULT_HANDLER_VERSION).strip()
        if not clean_handler:
            raise BehaviorCompileError("handler_version must not be empty")

        clean_autonomy = (autonomy_level or "propose").strip()
        if clean_autonomy not in ALLOWED_AUTONOMY_LEVELS:
            raise BehaviorCompileError(
                f"Unsupported autonomy_level {clean_autonomy!r}; expected one of {sorted(ALLOWED_AUTONOMY_LEVELS)}"
            )

        if not isinstance(tree, dict) or not tree:
            raise BehaviorCompileError("Behavior tree root must be a non-empty object")

        _scan_for_blank_nodes(tree, "tree")
        _validate_rdf_graph_no_bnodes(source_rdf)

        seen_node_iris: set[str] = set()
        root_ir = self._compile_node(tree, path="0", seen_iris=seen_node_iris)

        compiled_ir = {
            "schema_version": "agents-ir-v1",
            "behavior_iri": clean_behavior_iri,
            "version": clean_version,
            "agent_iri": clean_agent_iri,
            "name": clean_name,
            "handler_version": clean_handler,
            "autonomy_level": clean_autonomy,
            "root": root_ir,
        }
        ir_hash = _canonical_sha256(compiled_ir)
        return CompiledBehavior(
            behavior_iri=clean_behavior_iri,
            version=clean_version,
            agent_iri=clean_agent_iri,
            name=clean_name,
            handler_version=clean_handler,
            autonomy_level=clean_autonomy,
            compiled_ir=compiled_ir,
            ir_hash=ir_hash,
            node_count=len(seen_node_iris),
        )

    def _compile_node(
        self,
        raw: dict[str, Any],
        *,
        path: str,
        seen_iris: set[str],
    ) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise BehaviorCompileError(f"Node at path {path!r} must be an object")

        raw_iri = raw.get("node_iri") or raw.get("@id") or raw.get("iri")
        node_iri = _validate_skolem_iri(raw_iri, f"Node at path {path!r}")
        if node_iri in seen_iris:
            raise BehaviorCompileError(f"Duplicate node IRI {node_iri!r} at path {path!r}")
        seen_iris.add(node_iri)

        raw_type = str(raw.get("node_type") or raw.get("type") or "").strip()
        if raw_type.startswith(_AGENTS_NS):
            raw_type = raw_type[len(_AGENTS_NS) :]
        if raw_type == "Parallel":
            raise BehaviorCompileError(
                f"Node {node_iri!r} uses 'Parallel', which is explicitly rejected in v1 sequential runtime"
            )
        if raw_type not in CONTROL_NODE_TYPES and raw_type not in ACTIVITY_NODE_TYPES:
            raise BehaviorCompileError(
                f"Unsupported node_type {raw_type!r} on node {node_iri!r}"
            )

        canonical_type = "Selector" if raw_type == "Fallback" else raw_type
        is_activity = canonical_type in ACTIVITY_NODE_TYPES
        params = raw.get("params") if isinstance(raw.get("params"), dict) else {}

        compiled_children: list[dict[str, Any]] = []
        raw_children = raw.get("children")
        raw_child = raw.get("child")

        if canonical_type in COMPOSITE_NODE_TYPES:
            if not isinstance(raw_children, list) or not raw_children:
                raise BehaviorCompileError(
                    f"Composite node {node_iri!r} ({canonical_type}) requires a non-empty 'children' list"
                )
            for idx, child_raw in enumerate(raw_children):
                compiled_children.append(
                    self._compile_node(
                        child_raw,
                        path=f"{path}/{idx}",
                        seen_iris=seen_iris,
                    )
                )
        elif canonical_type in DECORATOR_NODE_TYPES:
            if raw_child is not None:
                children_list = [raw_child]
            elif isinstance(raw_children, list) and len(raw_children) == 1:
                children_list = raw_children
            else:
                raise BehaviorCompileError(
                    f"Decorator node {node_iri!r} ({canonical_type}) requires exactly one 'child' (or single-item 'children')"
                )
            compiled_children.append(
                self._compile_node(
                    children_list[0],
                    path=f"{path}/0",
                    seen_iris=seen_iris,
                )
            )
        else:
            # Activity leaf node
            if raw_children or raw_child is not None:
                raise BehaviorCompileError(
                    f"Activity leaf node {node_iri!r} ({canonical_type}) cannot have children"
                )

        # Validate node-specific minimum params
        if canonical_type == "Retry":
            max_attempts = int(params.get("max_attempts", 2))
            if max_attempts < 1 or max_attempts > 10:
                raise BehaviorCompileError(
                    f"Retry node {node_iri!r} max_attempts must be between 1 and 10"
                )
        if canonical_type == "Timeout":
            timeout_ms = int(params.get("timeout_ms", 5000))
            if timeout_ms <= 0:
                raise BehaviorCompileError(
                    f"Timeout node {node_iri!r} timeout_ms must be > 0"
                )

        return {
            "node_iri": node_iri,
            "node_type": canonical_type,
            "is_activity": is_activity,
            "path": path,
            "params": params,
            "children": compiled_children,
        }


def compile_rdf_behavior_graph(
    rdf_payload: str | dict[str, Any],
    *,
    behavior_iri: str,
    version: str = "1.0.0",
    agent_iri: str,
    name: str,
    handler_version: str = DEFAULT_HANDLER_VERSION,
    autonomy_level: str = "propose",
) -> CompiledBehavior:
    """Parse an RDF JSON-LD/Turtle BehaviorSpec graph (forbidding BNodes) and compile it."""
    _validate_rdf_graph_no_bnodes(rdf_payload)
    g = Graph()
    if isinstance(rdf_payload, str):
        fmt = "json-ld" if rdf_payload.strip().startswith(("{", "[")) else "turtle"
        g.parse(data=rdf_payload, format=fmt)
    else:
        g.parse(data=json.dumps(rdf_payload), format="json-ld")

    b_ref = URIRef(behavior_iri)
    root_pred = URIRef(f"{_AGENTS_NS}rootNode")
    child_pred = URIRef(f"{_AGENTS_NS}child")
    type_pred = URIRef(f"{_AGENTS_NS}nodeType")
    params_pred = URIRef(f"{_AGENTS_NS}paramsJson")

    roots = list(g.objects(b_ref, root_pred))
    if not roots:
        raise BehaviorCompileError(
            f"RDF BehaviorSpec {behavior_iri!r} is missing agents:rootNode"
        )

    def _extract_tree(node_ref: URIRef) -> dict[str, Any]:
        node_types = [str(o) for o in g.objects(node_ref, type_pred)]
        if not node_types:
            node_types = [
                str(o)
                for o in g.objects(node_ref, RDF.type)
                if str(o).startswith(_AGENTS_NS)
            ]
        if not node_types:
            raise BehaviorCompileError(f"RDF node {node_ref} missing agents:nodeType")
        params_objs = list(g.objects(node_ref, params_pred))
        params = json.loads(str(params_objs[0])) if params_objs else {}
        children = [_extract_tree(c) for c in g.objects(node_ref, child_pred) if isinstance(c, URIRef)]
        node_dict: dict[str, Any] = {
            "node_iri": str(node_ref),
            "node_type": node_types[0],
            "params": params,
        }
        if children:
            node_dict["children"] = children
        return node_dict

    tree = _extract_tree(roots[0])
    return BehaviorIRCompiler().compile(
        behavior_iri=behavior_iri,
        version=version,
        agent_iri=agent_iri,
        name=name,
        tree=tree,
        handler_version=handler_version,
        autonomy_level=autonomy_level,
        source_rdf=rdf_payload,
    )
