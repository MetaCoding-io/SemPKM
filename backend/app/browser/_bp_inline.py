"""Inline visual renderer helpers for Business Planning container objects.

Detects all 15 container types in the ``business-planning`` Mental Model,
executes container-scoped SPARQL queries for linked child items, and builds
template context dictionaries for inline rendering on ``object_read.html``
(including empty-state workflow guidance when a container has 0 items).
"""

from __future__ import annotations

import logging
from typing import Any

from app.rdf.namespaces import CURRENT_GRAPH
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient
from app.views.service import ViewSpecService, _local_name

logger = logging.getLogger(__name__)

BP_NS = "urn:sempkm:model:business-planning:"
DCTERMS_TITLE = "http://purl.org/dc/terms/title"
DCTERMS_DESCRIPTION = "http://purl.org/dc/terms/description"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"

BP_CONTAINER_SPECS: dict[str, dict[str, Any]] = {
    # 6 Quadrant frameworks
    f"{BP_NS}EisenhowerMatrix": {
        "kind": "quadrant",
        "framework_label": "Eisenhower Matrix",
        "item_type": f"{BP_NS}EisenhowerItem",
        "item_label": "Eisenhower Item",
        "link_pred": f"{BP_NS}belongsToMatrix",
        "link_label": "Matrix",
        "guide_hint": (
            "Create Eisenhower Item objects with Urgency and Importance values and link "
            "each item's Matrix field to this container to populate the 2×2 grid."
        ),
    },
    f"{BP_NS}SWOTAnalysis": {
        "kind": "quadrant",
        "framework_label": "SWOT Analysis",
        "item_type": f"{BP_NS}SWOTItem",
        "item_label": "SWOT Item",
        "link_pred": f"{BP_NS}belongsToSWOT",
        "link_label": "SWOT Analysis",
        "guide_hint": (
            "Create SWOT Item objects (Internal/External × Positive/Negative) and link "
            "each item's SWOT Analysis field to this container."
        ),
    },
    f"{BP_NS}BCGMatrix": {
        "kind": "quadrant",
        "framework_label": "BCG Matrix",
        "item_type": f"{BP_NS}BCGItem",
        "item_label": "BCG Item",
        "link_pred": f"{BP_NS}belongsToBCG",
        "link_label": "BCG Matrix",
        "guide_hint": (
            "Create BCG Item objects with Market Growth and Market Share ratings and link "
            "each item's BCG Matrix field to this container."
        ),
    },
    f"{BP_NS}AnsoffMatrix": {
        "kind": "quadrant",
        "framework_label": "Ansoff Matrix",
        "item_type": f"{BP_NS}AnsoffItem",
        "item_label": "Ansoff Item",
        "link_pred": f"{BP_NS}belongsToAnsoff",
        "link_label": "Ansoff Matrix",
        "guide_hint": (
            "Create Ansoff Item objects with Market Novelty and Product Novelty and link "
            "each item's Ansoff Matrix field to this container."
        ),
    },
    f"{BP_NS}StakeholderMap": {
        "kind": "quadrant",
        "framework_label": "Stakeholder Map",
        "item_type": f"{BP_NS}StakeholderItem",
        "item_label": "Stakeholder Item",
        "link_pred": f"{BP_NS}belongsToStakeholderMap",
        "link_label": "Stakeholder Map",
        "guide_hint": (
            "Create Stakeholder Item objects with Power and Interest levels and link "
            "each item's Stakeholder Map field to this container."
        ),
    },
    f"{BP_NS}RiskMatrix": {
        "kind": "quadrant",
        "framework_label": "Risk Matrix",
        "item_type": f"{BP_NS}RiskItem",
        "item_label": "Risk Item",
        "link_pred": f"{BP_NS}belongsToRiskMatrix",
        "link_label": "Risk Matrix",
        "guide_hint": (
            "Create Risk Item objects with Likelihood and Impact ratings and link "
            "each item's Risk Matrix field to this container."
        ),
    },
    # 2 9-box Canvas frameworks
    f"{BP_NS}BusinessModelCanvas": {
        "kind": "bmc",
        "framework_label": "Business Model Canvas",
        "item_type": f"{BP_NS}BMCSection",
        "item_label": "BMC Section",
        "link_pred": f"{BP_NS}belongsToCanvas",
        "link_label": "Canvas",
        "guide_hint": (
            "Create BMC Section objects for the 9 building blocks (Key Partners through "
            "Revenue Streams) and link each section's Canvas field to this container."
        ),
    },
    f"{BP_NS}LeanCanvas": {
        "kind": "bmc",
        "framework_label": "Lean Canvas",
        "item_type": f"{BP_NS}LeanCanvasSection",
        "item_label": "Lean Canvas Section",
        "link_pred": f"{BP_NS}belongsToLeanCanvas",
        "link_label": "Lean Canvas",
        "guide_hint": (
            "Create Lean Canvas Section objects (Problem, Solution, Key Metrics, UVP, etc.) "
            "and link each section's Lean Canvas field to this container."
        ),
    },
    # 1 OKR framework
    f"{BP_NS}Objective": {
        "kind": "okr",
        "framework_label": "Objective & Key Results",
        "item_type": f"{BP_NS}KeyResult",
        "item_label": "Key Result",
        "link_pred": f"{BP_NS}belongsToObjective",
        "link_label": "Objective",
        "guide_hint": (
            "Create Key Result objects with Current Value, Target Value, and Unit, and "
            "link each Key Result's Objective field to this container."
        ),
    },
    # 1 Decision Matrix framework
    f"{BP_NS}DecisionMatrix": {
        "kind": "decision-matrix",
        "framework_label": "Decision Matrix",
        "item_type": f"{BP_NS}Criterion",
        "item_label": "Criterion",
        "link_pred": f"{BP_NS}belongsToDecisionMatrix",
        "link_label": "Decision Matrix",
        "guide_hint": (
            "1. Create Criteria (with numeric weights) and Alternatives linked to this Decision Matrix. "
            "2. Create Score objects linking each Alternative and Criterion with a numeric value."
        ),
        "extra_create_buttons": [
            {"type": f"{BP_NS}Criterion", "label": "Criterion"},
            {"type": f"{BP_NS}Alternative", "label": "Alternative"},
            {"type": f"{BP_NS}Score", "label": "Score"},
        ],
    },
    # 5 Model-specific structured frameworks
    f"{BP_NS}PorterAnalysis": {
        "kind": "porter",
        "framework_label": "Porter's Five Forces",
        "item_type": f"{BP_NS}PorterForce",
        "item_label": "Porter Force",
        "link_pred": f"{BP_NS}belongsToPorter",
        "link_label": "Porter Analysis",
        "groups": [
            "Competitive Rivalry",
            "Supplier Power",
            "Buyer Power",
            "Threat of Substitution",
            "Threat of New Entry",
        ],
        "cat_pred": f"{BP_NS}forceType",
        "metric_pred": f"{BP_NS}forceIntensity",
        "guide_hint": (
            "Create Porter Force objects across the five competitive forces and link each "
            "force's Porter Analysis field to this container."
        ),
    },
    f"{BP_NS}PESTLEAnalysis": {
        "kind": "pestle",
        "framework_label": "PESTLE Analysis",
        "item_type": f"{BP_NS}PESTLEFactor",
        "item_label": "PESTLE Factor",
        "link_pred": f"{BP_NS}belongsToPESTLE",
        "link_label": "PESTLE Analysis",
        "groups": [
            "Political",
            "Economic",
            "Social",
            "Technological",
            "Legal",
            "Environmental",
        ],
        "cat_pred": f"{BP_NS}pestleCategory",
        "metric_pred": f"{BP_NS}factorImpact",
        "guide_hint": (
            "Create PESTLE Factor objects across Political, Economic, Social, Technological, "
            "Legal, and Environmental categories and link them to this container."
        ),
    },
    f"{BP_NS}BalancedScorecard": {
        "kind": "bsc",
        "framework_label": "Balanced Scorecard",
        "item_type": f"{BP_NS}BSCItem",
        "item_label": "BSC Item",
        "link_pred": f"{BP_NS}belongsToBSC",
        "link_label": "Balanced Scorecard",
        "groups": [
            "Financial",
            "Customer",
            "Internal Process",
            "Learning & Growth",
        ],
        "cat_pred": f"{BP_NS}bscPerspective",
        "measure_pred": f"{BP_NS}bscMeasure",
        "target_pred": f"{BP_NS}bscTarget",
        "guide_hint": (
            "Create BSC Item objects across Financial, Customer, Internal Process, and "
            "Learning & Growth perspectives and link them to this container."
        ),
    },
    f"{BP_NS}RACIMatrix": {
        "kind": "raci",
        "framework_label": "RACI Matrix",
        "item_type": f"{BP_NS}RACIEntry",
        "item_label": "RACI Entry",
        "link_pred": f"{BP_NS}belongsToRACI",
        "link_label": "RACI Matrix",
        "role_pred": f"{BP_NS}raciRole",
        "person_pred": f"{BP_NS}raciPerson",
        "activity_pred": f"{BP_NS}raciActivity",
        "guide_hint": (
            "Create RACI Entry objects assigning Responsible, Accountable, Consulted, or "
            "Informed roles per Person and Activity, and link them to this RACI Matrix."
        ),
    },
    f"{BP_NS}ValueChain": {
        "kind": "value-chain",
        "framework_label": "Value Chain",
        "item_type": f"{BP_NS}VCActivity",
        "item_label": "Value Chain Activity",
        "link_pred": f"{BP_NS}belongsToVC",
        "link_label": "Value Chain",
        "groups": ["Support", "Primary"],
        "cat_pred": f"{BP_NS}activityType",
        "subcat_pred": f"{BP_NS}activityCategory",
        "guide_hint": (
            "Create Value Chain Activity objects (Primary or Support) with an Activity "
            "Category and link them to this Value Chain."
        ),
    },
}


def detect_bp_container_type(type_iris: list[str]) -> str | None:
    """Return the first Business Planning container type IRI in ``type_iris``."""
    for t in type_iris:
        if t in BP_CONTAINER_SPECS:
            return t
    return None


def _link_pattern(subj_var: str, pred_safe: str, obj_expr: str, tag: str) -> str:
    """Return a SPARQL pattern matching either a direct triple or a sempkm:Edge."""
    return (
        f"{{ {subj_var} {pred_safe} {obj_expr} }} UNION "
        f"{{ ?_edge_{tag} a <urn:sempkm:Edge> ; "
        f"<urn:sempkm:source> {subj_var} ; "
        f"<urn:sempkm:predicate> {pred_safe} ; "
        f"<urn:sempkm:target> {obj_expr} }}"
    )


def _base_inline_context(
    spec: dict[str, Any],
    *,
    container_iri: str,
    container_type_iri: str,
    container_title: str,
    container_description: str,
) -> dict[str, Any]:
    return {
        "kind": spec["kind"],
        "framework_label": spec["framework_label"],
        "container_iri": container_iri,
        "container_type_iri": container_type_iri,
        "container_title": container_title,
        "container_description": container_description,
        "item_type_iri": spec["item_type"],
        "item_type_label": spec["item_label"],
        "link_label": spec["link_label"],
        "guide_hint": spec["guide_hint"],
        "extra_create_buttons": spec.get("extra_create_buttons", []),
    }


async def _load_decision_matrix_inline(
    container_iri: str,
    client: TriplestoreClient,
) -> dict[str, Any]:
    """Query Criteria, Alternatives, and Scores scoped to a DecisionMatrix container."""
    safe_container = safe_iri(container_iri)
    crit_type = safe_iri(f"{BP_NS}Criterion")
    alt_type = safe_iri(f"{BP_NS}Alternative")
    score_type = safe_iri(f"{BP_NS}Score")
    belongs_pred = safe_iri(f"{BP_NS}belongsToDecisionMatrix")
    weight_pred = safe_iri(f"{BP_NS}weight")
    val_pred = safe_iri(f"{BP_NS}value")
    score_alt_pred = safe_iri(f"{BP_NS}scoreAlternative")
    score_crit_pred = safe_iri(f"{BP_NS}scoreCriterion")

    crit_query = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?crit ?title ?weight
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?crit rdf:type {crit_type} .
  {_link_pattern("?crit", belongs_pred, safe_container, "crit")}
  OPTIONAL {{ ?crit rdfs:label|dcterms:title ?title }}
  OPTIONAL {{ ?crit {weight_pred} ?weight }}
}}"""

    alt_query = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?alt ?title
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?alt rdf:type {alt_type} .
  {_link_pattern("?alt", belongs_pred, safe_container, "alt")}
  OPTIONAL {{ ?alt rdfs:label|dcterms:title ?title }}
}}"""

    score_query = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?score ?alt ?crit ?scoreValue
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?score rdf:type {score_type} ;
         {val_pred} ?scoreValue .
  {_link_pattern("?score", score_alt_pred, "?alt", "salt")}
  {_link_pattern("?score", score_crit_pred, "?crit", "scrit")}
  {{ {_link_pattern("?alt", belongs_pred, safe_container, "sba")} }} UNION {{ {_link_pattern("?crit", belongs_pred, safe_container, "sbc")} }}
}}"""

    criteria_map: dict[str, dict[str, Any]] = {}
    alt_map: dict[str, dict[str, Any]] = {}
    total_scores = 0

    try:
        crit_res = await client.query(crit_query)
        for b in crit_res.get("results", {}).get("bindings", []):
            ciri = b.get("crit", {}).get("value", "")
            if not ciri or ciri in criteria_map:
                continue
            title = b.get("title", {}).get("value", "") or _local_name(ciri)
            try:
                weight = float(b.get("weight", {}).get("value", "1"))
            except (ValueError, TypeError):
                weight = 1.0
            criteria_map[ciri] = {"iri": ciri, "title": title, "weight": weight}
    except Exception:
        logger.warning("_load_decision_matrix_inline: criteria query failed", exc_info=True)

    try:
        alt_res = await client.query(alt_query)
        for b in alt_res.get("results", {}).get("bindings", []):
            airi = b.get("alt", {}).get("value", "")
            if not airi or airi in alt_map:
                continue
            title = b.get("title", {}).get("value", "") or _local_name(airi)
            alt_map[airi] = {"iri": airi, "title": title, "scores": {}}
    except Exception:
        logger.warning("_load_decision_matrix_inline: alternatives query failed", exc_info=True)

    try:
        score_res = await client.query(score_query)
        seen_scores: set[str] = set()
        for b in score_res.get("results", {}).get("bindings", []):
            siri = b.get("score", {}).get("value", "")
            airi = b.get("alt", {}).get("value", "")
            ciri = b.get("crit", {}).get("value", "")
            if not siri or siri in seen_scores or not airi or not ciri:
                continue
            seen_scores.add(siri)
            total_scores += 1
            try:
                val = float(b.get("scoreValue", {}).get("value", "0"))
            except (ValueError, TypeError):
                val = 0.0
            if airi not in alt_map:
                alt_map[airi] = {"iri": airi, "title": _local_name(airi), "scores": {}}
            if ciri not in criteria_map:
                criteria_map[ciri] = {"iri": ciri, "title": _local_name(ciri), "weight": 1.0}
            alt_map[airi]["scores"][ciri] = val
    except Exception:
        logger.warning("_load_decision_matrix_inline: scores query failed", exc_info=True)

    alternatives: list[dict[str, Any]] = []
    for alt_data in alt_map.values():
        weighted = 0.0
        for ciri, val in alt_data["scores"].items():
            w = criteria_map.get(ciri, {}).get("weight", 1.0)
            weighted += w * val
        alternatives.append({
            "iri": alt_data["iri"],
            "title": alt_data["title"],
            "weighted_score": round(weighted, 2),
            "scores": alt_data["scores"],
        })

    alternatives.sort(key=lambda a: (-a["weighted_score"], a["title"].lower()))
    rank = 1
    for i, alt in enumerate(alternatives):
        if i > 0 and alt["weighted_score"] < alternatives[i - 1]["weighted_score"]:
            rank = i + 1
        alt["rank"] = rank

    criteria = sorted(criteria_map.values(), key=lambda c: (-c["weight"], c["title"].lower()))

    return {
        "alternatives": alternatives,
        "criteria": criteria,
        "total_scores": total_scores,
        "total": len(alternatives) + len(criteria),
    }


async def _load_grouped_framework_inline(
    container_iri: str,
    spec: dict[str, Any],
    client: TriplestoreClient,
) -> dict[str, Any]:
    """Query linked items for Porter, PESTLE, Balanced Scorecard, or Value Chain."""
    safe_container = safe_iri(container_iri)
    item_type = safe_iri(spec["item_type"])
    link_pred = safe_iri(spec["link_pred"])
    cat_pred = safe_iri(spec["cat_pred"])

    extra_vars = ""
    extra_optionals = ""
    if "metric_pred" in spec:
        extra_vars += " ?metric"
        extra_optionals += f"\n  OPTIONAL {{ ?s {safe_iri(spec['metric_pred'])} ?metric }}"
    if "measure_pred" in spec:
        extra_vars += " ?measure"
        extra_optionals += f"\n  OPTIONAL {{ ?s {safe_iri(spec['measure_pred'])} ?measure }}"
    if "target_pred" in spec:
        extra_vars += " ?target"
        extra_optionals += f"\n  OPTIONAL {{ ?s {safe_iri(spec['target_pred'])} ?target }}"
    if "subcat_pred" in spec:
        extra_vars += " ?subcat"
        extra_optionals += f"\n  OPTIONAL {{ ?s {safe_iri(spec['subcat_pred'])} ?subcat }}"

    query = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?s ?title ?description ?category{extra_vars}
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?s rdf:type {item_type} .
  {_link_pattern("?s", link_pred, safe_container, "grp")}
  OPTIONAL {{ ?s rdfs:label|dcterms:title ?title }}
  OPTIONAL {{ ?s dcterms:description ?description }}
  OPTIONAL {{ ?s {cat_pred} ?category }}{extra_optionals}
}}"""

    group_names: list[str] = list(spec.get("groups", []))
    buckets: dict[str, list[dict[str, Any]]] = {name: [] for name in group_names}
    other_items: list[dict[str, Any]] = []
    seen: set[str] = set()

    try:
        res = await client.query(query)
        for b in res.get("results", {}).get("bindings", []):
            iri = b.get("s", {}).get("value", "")
            if not iri or iri in seen:
                continue
            seen.add(iri)
            cat = b.get("category", {}).get("value", "")
            item = {
                "iri": iri,
                "title": b.get("title", {}).get("value", "") or _local_name(iri),
                "description": b.get("description", {}).get("value", ""),
                "category": cat,
                "metric": b.get("metric", {}).get("value", ""),
                "measure": b.get("measure", {}).get("value", ""),
                "target": b.get("target", {}).get("value", ""),
                "subcat": b.get("subcat", {}).get("value", ""),
            }
            if cat in buckets:
                buckets[cat].append(item)
            else:
                other_items.append(item)
    except Exception:
        logger.warning("_load_grouped_framework_inline: query failed for %s", container_iri, exc_info=True)

    groups = [{"name": name, "items": buckets[name]} for name in group_names]
    if other_items:
        groups.append({"name": "Uncategorized", "items": other_items})

    return {
        "groups": groups,
        "total": len(seen),
    }


async def _load_raci_inline(
    container_iri: str,
    spec: dict[str, Any],
    client: TriplestoreClient,
) -> dict[str, Any]:
    """Query RACIEntry items and build an Activity × Person matrix + flat entry list."""
    safe_container = safe_iri(container_iri)
    item_type = safe_iri(spec["item_type"])
    link_pred = safe_iri(spec["link_pred"])
    role_pred = safe_iri(spec["role_pred"])
    person_pred = safe_iri(spec["person_pred"])
    activity_pred = safe_iri(spec["activity_pred"])

    query = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?s ?title ?role ?person ?activity
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?s rdf:type {item_type} .
  {_link_pattern("?s", link_pred, safe_container, "raci")}
  OPTIONAL {{ ?s rdfs:label|dcterms:title ?title }}
  OPTIONAL {{ ?s {role_pred} ?role }}
  OPTIONAL {{ ?s {person_pred} ?person }}
  OPTIONAL {{ ?s {activity_pred} ?activity }}
}}"""

    role_codes = {
        "Responsible": "R",
        "Accountable": "A",
        "Consulted": "C",
        "Informed": "I",
    }

    entries: list[dict[str, Any]] = []
    activities: list[str] = []
    people: list[str] = []
    grid: dict[str, dict[str, list[dict[str, Any]]]] = {}
    seen: set[str] = set()

    try:
        res = await client.query(query)
        for b in res.get("results", {}).get("bindings", []):
            iri = b.get("s", {}).get("value", "")
            if not iri or iri in seen:
                continue
            seen.add(iri)
            role = b.get("role", {}).get("value", "")
            person = b.get("person", {}).get("value", "")
            activity = b.get("activity", {}).get("value", "")
            title = b.get("title", {}).get("value", "") or _local_name(iri)
            code = role_codes.get(role, role[:1].upper() if role else "?")
            entry = {
                "iri": iri,
                "title": title,
                "role": role,
                "code": code,
                "person": person,
                "activity": activity,
            }
            entries.append(entry)
            if activity and person:
                if activity not in activities:
                    activities.append(activity)
                if person not in people:
                    people.append(person)
                grid.setdefault(activity, {}).setdefault(person, []).append(entry)
    except Exception:
        logger.warning("_load_raci_inline: query failed for %s", container_iri, exc_info=True)

    return {
        "raci_entries": entries,
        "raci_activities": activities,
        "raci_people": people,
        "raci_grid": grid,
        "total": len(seen),
    }


async def load_bp_inline_context(
    *,
    container_iri: str,
    container_type_iri: str,
    container_title: str,
    container_values: dict[str, list[str]],
    client: TriplestoreClient,
    label_service: LabelService,
    shapes_service: ShapesService,
    view_spec_service: ViewSpecService | None = None,
) -> dict[str, Any] | None:
    """Build inline Business Planning template context for a container object."""
    spec = BP_CONTAINER_SPECS.get(container_type_iri)
    if not spec:
        return None

    desc_vals = container_values.get(DCTERMS_DESCRIPTION, [])
    container_description = desc_vals[0] if desc_vals else ""

    ctx = _base_inline_context(
        spec,
        container_iri=container_iri,
        container_type_iri=container_type_iri,
        container_title=container_title,
        container_description=container_description,
    )

    svc = view_spec_service or ViewSpecService(
        client=client,
        label_service=label_service,
        shapes_service=shapes_service,
    )

    kind = spec["kind"]
    item_type = spec["item_type"]
    link_pred = spec["link_pred"]
    scope_filter = _link_pattern("?s", safe_iri(link_pred), safe_iri(container_iri), "inline")

    if kind == "quadrant":
        x_axis, y_axis, x_values, y_values = await svc._detect_quadrant_axes(item_type)
        if x_axis is not None and y_axis is not None:
            q_res = await svc.execute_quadrant_query(
                item_type, x_axis, y_axis, x_values, y_values,
                scope_filter=scope_filter,
            )
            axes = q_res["axes"]
            # Respect custom axis labels on EisenhowerMatrix when set
            custom_x = container_values.get(f"{BP_NS}xAxisLabel", [])
            custom_y = container_values.get(f"{BP_NS}yAxisLabel", [])
            if custom_x and custom_x[0].strip():
                axes["x"]["name"] = custom_x[0].strip()
            if custom_y and custom_y[0].strip():
                axes["y"]["name"] = custom_y[0].strip()
            ctx.update({
                "template": "browser/partials/bp_quadrant_inline.html",
                "quadrants": q_res["quadrants"],
                "axes": axes,
                "total": q_res["total"],
            })
        else:
            ctx.update({
                "template": "browser/partials/bp_quadrant_inline.html",
                "quadrants": [],
                "axes": None,
                "total": 0,
            })
        return ctx

    if kind == "bmc":
        section_prop, canvas_prop = await svc._detect_bmc_sections(item_type)
        if section_prop is not None:
            b_res = await svc.execute_bmc_query(
                item_type, section_prop, canvas_prop,
                scope_filter=scope_filter,
            )
            ctx.update({
                "template": "browser/partials/bp_bmc_inline.html",
                "sections": b_res["sections"],
                "section_types": b_res["section_types"],
                "content_predicate": b_res.get("content_predicate", f"{BP_NS}sectionContent"),
                "total": b_res["total"],
            })
        else:
            ctx.update({
                "template": "browser/partials/bp_bmc_inline.html",
                "sections": [],
                "section_types": {},
                "content_predicate": f"{BP_NS}sectionContent",
                "total": 0,
            })
        return ctx

    if kind == "okr":
        current_prop, target_prop, unit_prop, objective_prop = await svc._detect_okr_structure(item_type)
        if current_prop is not None and target_prop is not None:
            o_res = await svc.execute_okr_query(
                item_type, current_prop, target_prop, unit_prop, objective_prop,
                scope_filter=scope_filter,
            )
            matched_obj = next(
                (o for o in o_res["objectives"] if o["iri"] == container_iri),
                o_res["objectives"][0] if o_res["objectives"] else None,
            )
            key_results = list(matched_obj["key_results"]) if matched_obj else []
            key_results.extend(o_res.get("ungrouped", []))
            progress = (
                round(sum(kr["progress"] for kr in key_results) / len(key_results), 1)
                if key_results
                else 0.0
            )
            ctx.update({
                "template": "browser/partials/bp_okr_inline.html",
                "key_results": key_results,
                "progress": progress,
                "total": o_res["total"],
            })
        else:
            ctx.update({
                "template": "browser/partials/bp_okr_inline.html",
                "key_results": [],
                "progress": 0.0,
                "total": 0,
            })
        return ctx

    if kind == "decision-matrix":
        dm_data = await _load_decision_matrix_inline(container_iri, client)
        ctx.update({
            "template": "browser/partials/bp_decision_matrix_inline.html",
            **dm_data,
        })
        return ctx

    if kind == "raci":
        raci_data = await _load_raci_inline(container_iri, spec, client)
        ctx.update({
            "template": "browser/partials/bp_framework_inline.html",
            **raci_data,
        })
        return ctx

    # Porter, PESTLE, Balanced Scorecard, Value Chain
    grouped_data = await _load_grouped_framework_inline(container_iri, spec, client)
    ctx.update({
        "template": "browser/partials/bp_framework_inline.html",
        **grouped_data,
    })
    return ctx
