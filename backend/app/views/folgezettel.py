"""Folgezettel sequence ID parser, natural sibling sorter, and forest builder.

Implements the Luhmann-style sequence ID algorithm for the Zettel Tree Viewer:
- Parent derivation by stripping the last alphanumeric run
  (``4.1b1a1 -> 4.1b1a -> 4.1b1 -> 4.1b -> 4.1 -> 4``, multi-digit & multi-letter runs,
  and IDs without dots such as ``1a2b -> 1a2 -> 1a -> 1``).
- Natural Folgezettel sibling sorting (``4.1b2 < 4.1b10``, ``4.1z < 4.1aa``).
- Synthetic "Unattached" roots per section for orphan IDs whose derived parent
  does not exist in the note set.
- Cycle-safe ``zk:followsFrom`` fallback for notes without a ``sequenceId``.
- Integer prefix section grouping and ``zk:StructureNote`` (``zk:includes``) scoping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_RUN_RE = re.compile(r"\d+|[a-zA-Z]+")
_LEADING_INT_RE = re.compile(r"^\s*(\d+)")


def parse_sequence_runs(seq_id: str) -> list[str]:
    """Split a Folgezettel sequence ID into alternating digit/letter runs."""
    if not seq_id:
        return []
    return _RUN_RE.findall(seq_id.strip())


def derive_parent_id(seq_id: str) -> str | None:
    """Derive the parent sequence ID by stripping the last alphanumeric run.

    Examples:
        ``"4.1b1a1"`` -> ``"4.1b1a"``
        ``"4.1b1a"``  -> ``"4.1b1"``
        ``"4.1b1"``   -> ``"4.1b"``
        ``"4.1b"``    -> ``"4.1"``
        ``"4.1"``     -> ``"4"``
        ``"4"``       -> ``None``
        ``"4.12b"``   -> ``"4.12"``
        ``"4.1aa"``   -> ``"4.1"``
        ``"1a2b"``    -> ``"1a2"``
    """
    cleaned = (seq_id or "").strip()
    if not cleaned:
        return None
    matches = list(_RUN_RE.finditer(cleaned))
    if len(matches) <= 1:
        return None
    return cleaned[: matches[-2].end()]


def extract_section(seq_id: str) -> str | None:
    """Extract the leading integer section prefix from a sequence ID."""
    if not seq_id:
        return None
    m = _LEADING_INT_RE.match(seq_id)
    if not m:
        return None
    return str(int(m.group(1)))


def folgezettel_sort_key(seq_id: str) -> tuple:
    """Return a natural Folgezettel sort key tuple.

    Numeric runs compare as integers (``2 < 10``). Alphabetic runs compare by
    token length first, then lowercase lexicographically so multi-letter runs
    sort after single-letter runs (``z < aa < ab``). Notes without a sequence ID
    sort after numbered notes.
    """
    runs = parse_sequence_runs(seq_id)
    if not runs:
        return ((2, 0, ""),)
    key_parts: list[tuple[int, int, str]] = []
    for run in runs:
        if run.isdigit():
            key_parts.append((0, int(run), ""))
        else:
            key_parts.append((1, len(run), run.lower()))
    return tuple(key_parts)


@dataclass
class ZettelNoteInput:
    """Flat note record fed into :func:`build_zettel_forest`."""

    uri: str
    label: str
    sequence_id: str = ""
    follows_from: list[str] = field(default_factory=list)
    type_iri: str = ""
    color: str = ""
    excerpt: str = ""


@dataclass
class ZettelTreeNode:
    """Tree node rendered by ``browser/tree_view.html``."""

    uri: str
    label: str
    sequence_id: str = ""
    type_iri: str = ""
    color: str = ""
    excerpt: str = ""
    depth: int = 1
    is_synthetic: bool = False
    is_unattached: bool = False
    collapsed_by_default: bool = False
    descendant_count: int = 0
    ancestors: list[dict[str, str]] = field(default_factory=list)
    children: list["ZettelTreeNode"] = field(default_factory=list)


@dataclass
class ZettelSection:
    """One top-level section in the rendered forest."""

    section_id: str
    label: str
    has_heading_note: bool = False
    heading_note_uri: str = ""
    note_count: int = 0
    roots: list[ZettelTreeNode] = field(default_factory=list)


@dataclass
class ZettelForestResult:
    """Complete forest + available section metadata for the tree renderer."""

    sections: list[ZettelSection]
    available_sections: list[dict]
    available_structures: list[dict]
    total_notes: int
    has_sequence_or_chain: bool
    node_ancestors: dict[str, list[dict[str, str]]] = field(default_factory=dict)


def _section_sort_key(sec_id: str) -> tuple[int, int, str]:
    if sec_id.isdigit():
        return (0, int(sec_id), "")
    return (1, 0, sec_id)


def build_zettel_forest(
    notes: list[ZettelNoteInput],
    *,
    section_filter: str = "",
    structure_notes: list[dict] | None = None,
    collapse_depth: int = 2,
) -> ZettelForestResult:
    """Build a multi-section Folgezettel forest from flat note records."""
    # 1. Deduplicate by URI while preserving order and merging follows_from
    deduped_map: dict[str, ZettelNoteInput] = {}
    for note in notes:
        if not note.uri:
            continue
        if note.uri not in deduped_map:
            deduped_map[note.uri] = ZettelNoteInput(
                uri=note.uri,
                label=note.label or note.uri,
                sequence_id=(note.sequence_id or "").strip(),
                follows_from=list(dict.fromkeys(f for f in note.follows_from if f)),
                type_iri=note.type_iri,
                color=note.color,
                excerpt=note.excerpt,
            )
        else:
            existing = deduped_map[note.uri]
            for f in note.follows_from:
                if f and f not in existing.follows_from:
                    existing.follows_from.append(f)
            if not existing.sequence_id and note.sequence_id:
                existing.sequence_id = note.sequence_id.strip()
            if not existing.excerpt and note.excerpt:
                existing.excerpt = note.excerpt

    all_notes = list(deduped_map.values())
    has_sequence_or_chain = any(
        bool(n.sequence_id or n.follows_from) for n in all_notes
    )

    # 2. Compute available integer sections across the full dataset
    all_sec_ids: set[str] = set()
    heading_notes_by_sec: dict[str, ZettelNoteInput] = {}
    for n in sorted(all_notes, key=lambda x: (folgezettel_sort_key(x.sequence_id), x.label.lower(), x.uri)):
        sec = extract_section(n.sequence_id)
        if sec is not None:
            all_sec_ids.add(sec)
            if n.sequence_id == sec and sec not in heading_notes_by_sec:
                heading_notes_by_sec[sec] = n

    available_sections: list[dict] = []
    for sec in sorted(all_sec_ids, key=_section_sort_key):
        hn = heading_notes_by_sec.get(sec)
        available_sections.append({
            "id": sec,
            "label": f"Section {sec}" + (f" — {hn.label}" if hn else ""),
            "has_heading_note": hn is not None,
            "heading_note_uri": hn.uri if hn else "",
        })

    available_structures: list[dict] = []
    struct_by_uri: dict[str, dict] = {}
    for sn in sorted(structure_notes or [], key=lambda s: (s.get("label", "").lower(), s.get("uri", ""))):
        uri = sn.get("uri", "")
        if not uri:
            continue
        includes = list(dict.fromkeys(sn.get("includes") or []))
        entry = {
            "id": f"structure:{uri}",
            "uri": uri,
            "label": sn.get("label") or uri,
            "includes": includes,
            "count": len(includes),
        }
        available_structures.append(entry)
        struct_by_uri[uri] = entry

    # 3. Apply section_filter (StructureNote or integer prefix)
    clean_filter = (section_filter or "").strip()
    if clean_filter.startswith("structure:"):
        target_struct_uri = clean_filter[len("structure:") :]
        struct_entry = struct_by_uri.get(target_struct_uri)
        if struct_entry is not None:
            allowed_uris = set(struct_entry["includes"])
            active_notes = [n for n in all_notes if n.uri in allowed_uris]
        else:
            active_notes = []
    elif clean_filter:
        # Include notes with matching integer section OR chain descendants without sequenceId
        active_notes = _filter_notes_by_section(all_notes, clean_filter)
    else:
        active_notes = all_notes

    if not active_notes:
        return ZettelForestResult(
            sections=[],
            available_sections=available_sections,
            available_structures=available_structures,
            total_notes=0,
            has_sequence_or_chain=has_sequence_or_chain,
            node_ancestors={},
        )

    # 4. Resolve parent links (sequenceId derivation + cycle-safe followsFrom fallback)
    sorted_active = sorted(
        active_notes,
        key=lambda x: (folgezettel_sort_key(x.sequence_id), x.label.lower(), x.uri),
    )
    by_uri: dict[str, ZettelNoteInput] = {n.uri: n for n in sorted_active}

    by_seq: dict[str, ZettelNoteInput] = {}
    by_seq_lower: dict[str, ZettelNoteInput] = {}
    for n in sorted_active:
        if n.sequence_id:
            by_seq.setdefault(n.sequence_id, n)
            by_seq_lower.setdefault(n.sequence_id.lower(), n)

    parent_of: dict[str, str | None] = {}
    unattached_uris: set[str] = set()

    def _would_create_cycle(child_uri: str, candidate_parent_uri: str) -> bool:
        curr: str | None = candidate_parent_uri
        seen: set[str] = set()
        while curr is not None:
            if curr == child_uri or curr in seen:
                return True
            seen.add(curr)
            curr = parent_of.get(curr)
        return False

    # Pass A: notes with sequenceId
    for n in sorted_active:
        if not n.sequence_id:
            continue
        p_id = derive_parent_id(n.sequence_id)
        if p_id is None:
            parent_of[n.uri] = None
        else:
            parent_note = by_seq.get(p_id) or by_seq_lower.get(p_id.lower())
            if (
                parent_note is not None
                and parent_note.uri != n.uri
                and not _would_create_cycle(n.uri, parent_note.uri)
            ):
                parent_of[n.uri] = parent_note.uri
            else:
                parent_of[n.uri] = None
                unattached_uris.add(n.uri)

    # Pass B: notes without sequenceId fall back to zk:followsFrom (cycle-safe)
    for n in sorted_active:
        if n.sequence_id:
            continue
        assigned_parent: str | None = None
        for target_uri in n.follows_from:
            if (
                target_uri in by_uri
                and target_uri != n.uri
                and not _would_create_cycle(n.uri, target_uri)
            ):
                assigned_parent = target_uri
                break
        if assigned_parent is not None:
            parent_of[n.uri] = assigned_parent
        else:
            parent_of[n.uri] = None
            unattached_uris.add(n.uri)

    # Build children adjacency map
    children_map: dict[str, list[str]] = {uri: [] for uri in by_uri}
    for child_uri, p_uri in parent_of.items():
        if p_uri is not None and p_uri in children_map:
            children_map[p_uri].append(child_uri)

    for uri in children_map:
        children_map[uri].sort(
            key=lambda u: (
                folgezettel_sort_key(by_uri[u].sequence_id),
                by_uri[u].label.lower(),
                u,
            )
        )

    # Determine effective section per root note
    def _effective_section(uri: str) -> str:
        curr: str | None = uri
        seen: set[str] = set()
        root_uri = uri
        while curr is not None and curr not in seen:
            seen.add(curr)
            root_uri = curr
            curr = parent_of.get(curr)
        for cand_uri in (uri, root_uri):
            sec = extract_section(by_uri[cand_uri].sequence_id)
            if sec is not None:
                return sec
        return "unlinked"

    # Group root URIs by section
    roots_by_sec: dict[str, list[str]] = {}
    orphans_by_sec: dict[str, list[str]] = {}
    for n in sorted_active:
        if parent_of.get(n.uri) is None:
            sec = _effective_section(n.uri)
            if n.uri in unattached_uris:
                orphans_by_sec.setdefault(sec, []).append(n.uri)
            else:
                roots_by_sec.setdefault(sec, []).append(n.uri)

    all_active_secs = sorted(
        set(roots_by_sec.keys()) | set(orphans_by_sec.keys()),
        key=_section_sort_key,
    )

    node_ancestors: dict[str, list[dict[str, str]]] = {}

    def _build_node(
        uri: str,
        depth: int,
        ancestor_trail: list[dict[str, str]],
        visited: set[str],
    ) -> ZettelTreeNode:
        note = by_uri[uri]
        visited.add(uri)

        # Nearest ancestor first for Chain section
        nearest_first = list(reversed(ancestor_trail))
        node_ancestors[uri] = nearest_first

        child_trail = ancestor_trail + [
            {
                "uri": note.uri,
                "label": note.label,
                "sequence_id": note.sequence_id,
            }
        ]
        child_nodes: list[ZettelTreeNode] = []
        for c_uri in children_map.get(uri, []):
            if c_uri in visited:
                continue
            child_nodes.append(_build_node(c_uri, depth + 1, child_trail, visited))

        desc_count = sum(1 + c.descendant_count for c in child_nodes)
        collapsed = (
            not clean_filter
            and collapse_depth > 0
            and depth >= collapse_depth
            and bool(child_nodes)
        )
        return ZettelTreeNode(
            uri=note.uri,
            label=note.label,
            sequence_id=note.sequence_id,
            type_iri=note.type_iri,
            color=note.color,
            excerpt=note.excerpt,
            depth=depth,
            is_synthetic=False,
            is_unattached=uri in unattached_uris,
            collapsed_by_default=collapsed,
            descendant_count=desc_count,
            ancestors=nearest_first,
            children=child_nodes,
        )

    sections: list[ZettelSection] = []
    global_visited: set[str] = set()

    for sec_id in all_active_secs:
        sec_roots: list[ZettelTreeNode] = []
        for root_uri in roots_by_sec.get(sec_id, []):
            if root_uri in global_visited:
                continue
            sec_roots.append(_build_node(root_uri, 1, [], global_visited))

        orphan_uris = [u for u in orphans_by_sec.get(sec_id, []) if u not in global_visited]
        if orphan_uris:
            orphan_children = [
                _build_node(o_uri, 2, [], global_visited)
                for o_uri in orphan_uris
            ]
            orphan_desc_count = sum(1 + c.descendant_count for c in orphan_children)
            sec_roots.append(
                ZettelTreeNode(
                    uri=f"__unattached__:{sec_id}",
                    label="Unattached",
                    sequence_id="",
                    depth=1,
                    is_synthetic=True,
                    is_unattached=True,
                    collapsed_by_default=False,
                    descendant_count=orphan_desc_count,
                    ancestors=[],
                    children=orphan_children,
                )
            )

        hn = heading_notes_by_sec.get(sec_id)
        if sec_id == "unlinked":
            sec_label = "Unlinked Notes"
        elif hn is not None:
            sec_label = f"Section {sec_id} — {hn.label}"
        else:
            sec_label = f"Section {sec_id}"

        note_count = sum(
            (0 if r.is_synthetic else 1) + r.descendant_count
            for r in sec_roots
        )
        sections.append(
            ZettelSection(
                section_id=sec_id,
                label=sec_label,
                has_heading_note=hn is not None,
                heading_note_uri=hn.uri if hn else "",
                note_count=note_count,
                roots=sec_roots,
            )
        )

    return ZettelForestResult(
        sections=sections,
        available_sections=available_sections,
        available_structures=available_structures,
        total_notes=len(global_visited),
        has_sequence_or_chain=has_sequence_or_chain,
        node_ancestors=node_ancestors,
    )


def _filter_notes_by_section(
    all_notes: list[ZettelNoteInput],
    section_id: str,
) -> list[ZettelNoteInput]:
    """Filter notes to those in ``section_id`` (including followsFrom descendants)."""
    by_uri = {n.uri: n for n in all_notes}
    included: set[str] = {
        n.uri for n in all_notes if extract_section(n.sequence_id) == section_id
    }
    # Propagate to notes without sequenceId whose followsFrom reaches the section
    changed = True
    while changed:
        changed = False
        for n in all_notes:
            if n.uri in included or n.sequence_id:
                continue
            if any(t in included and t in by_uri for t in n.follows_from):
                included.add(n.uri)
                changed = True
    return [n for n in all_notes if n.uri in included]
