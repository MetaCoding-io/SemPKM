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
from collections.abc import Iterable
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
    follows_from: list[str] = field(default_factory=list)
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
            follows_from=list(note.follows_from),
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


def increment_alpha(run: str) -> str:
    """Increment a lowercase Folgezettel letter run (``a -> b``, ``z -> aa``, ``az -> ba``)."""
    chars = list((run or "").strip().lower())
    if not chars or not all("a" <= c <= "z" for c in chars):
        return "a"
    i = len(chars) - 1
    while i >= 0:
        if chars[i] != "z":
            chars[i] = chr(ord(chars[i]) + 1)
            return "".join(chars)
        chars[i] = "a"
        i -= 1
    return "a" + "".join(chars)


def _alpha_sort_key(run: str) -> tuple[int, str]:
    low = run.lower()
    return (len(low), low)


def next_child_sequence_id(parent_seq_id: str, existing_seq_ids: Iterable[str]) -> str:
    """Compute the next free child Folgezettel sequence ID under ``parent_seq_id``."""
    parent_clean = (parent_seq_id or "").strip()
    if not parent_clean:
        return ""

    runs = parse_sequence_runs(parent_clean)
    if not runs:
        return ""

    existing_clean = [s.strip() for s in existing_seq_ids if s and s.strip()]
    existing_lower = {s.lower() for s in existing_clean}
    parent_lower = parent_clean.lower()

    is_section_root = len(runs) == 1 and runs[0].isdigit() and "." not in parent_clean
    expect_digit = is_section_root or (not runs[-1].isdigit())
    sep = "." if is_section_root else ""

    child_runs: list[str] = []
    for s in existing_clean:
        dp = derive_parent_id(s)
        if dp and dp.lower() == parent_lower:
            s_runs = parse_sequence_runs(s)
            if s_runs:
                last = s_runs[-1]
                if expect_digit and last.isdigit():
                    child_runs.append(last)
                elif not expect_digit and not last.isdigit():
                    child_runs.append(last)

    if expect_digit:
        next_num = (max((int(r) for r in child_runs), default=0)) + 1
        candidate = f"{parent_clean}{sep}{next_num}"
        while candidate.lower() in existing_lower:
            next_num += 1
            candidate = f"{parent_clean}{sep}{next_num}"
        return candidate

    if child_runs:
        max_alpha = max(child_runs, key=_alpha_sort_key)
        next_alpha = increment_alpha(max_alpha)
    else:
        next_alpha = "a"

    candidate = f"{parent_clean}{sep}{next_alpha}"
    while candidate.lower() in existing_lower:
        next_alpha = increment_alpha(next_alpha)
        candidate = f"{parent_clean}{sep}{next_alpha}"
    return candidate


def next_sibling_sequence_id(seq_id: str, existing_seq_ids: Iterable[str]) -> str:
    """Compute the next free sibling Folgezettel sequence ID after ``seq_id``."""
    clean = (seq_id or "").strip()
    if not clean:
        return ""

    runs = parse_sequence_runs(clean)
    if not runs:
        return ""

    existing_clean = [s.strip() for s in existing_seq_ids if s and s.strip()]
    existing_lower = {s.lower() for s in existing_clean}

    parent_id = derive_parent_id(clean)
    last_is_digit = runs[-1].isdigit()

    if parent_id is None:
        root_nums = [int(runs[0])] if last_is_digit else []
        for s in existing_clean:
            if derive_parent_id(s) is None:
                s_runs = parse_sequence_runs(s)
                if len(s_runs) == 1 and s_runs[0].isdigit():
                    root_nums.append(int(s_runs[0]))
        next_num = (max(root_nums, default=0)) + 1
        candidate = str(next_num)
        while candidate.lower() in existing_lower:
            next_num += 1
            candidate = str(next_num)
        return candidate

    matches = list(_RUN_RE.finditer(clean))
    sep = clean[matches[-2].end() : matches[-1].start()] if len(matches) >= 2 else ""
    parent_lower = parent_id.lower()

    sibling_runs: list[str] = [runs[-1]]
    for s in existing_clean:
        dp = derive_parent_id(s)
        if dp and dp.lower() == parent_lower:
            s_runs = parse_sequence_runs(s)
            if s_runs:
                last = s_runs[-1]
                if last_is_digit and last.isdigit():
                    sibling_runs.append(last)
                elif not last_is_digit and not last.isdigit():
                    sibling_runs.append(last)

    if last_is_digit:
        next_num = max(int(r) for r in sibling_runs) + 1
        candidate = f"{parent_id}{sep}{next_num}"
        while candidate.lower() in existing_lower:
            next_num += 1
            candidate = f"{parent_id}{sep}{next_num}"
        return candidate

    max_alpha = max(sibling_runs, key=_alpha_sort_key)
    next_alpha = increment_alpha(max_alpha)
    candidate = f"{parent_id}{sep}{next_alpha}"
    while candidate.lower() in existing_lower:
        next_alpha = increment_alpha(next_alpha)
        candidate = f"{parent_id}{sep}{next_alpha}"
    return candidate


def compute_reparent_plan(
    notes: list[ZettelNoteInput],
    dragged_uri: str,
    target_uri: str,
) -> dict:
    """Compute forward and reverse ``object.patch`` plans for ZT-13 reparenting.

    Moves ``dragged_uri`` to become the last child of ``target_uri``, re-numbering
    the dragged node and any sequenced descendants in-order while updating
    ``zk:followsFrom`` only on ``dragged_uri``.
    """
    if not dragged_uri or not target_uri or dragged_uri == target_uri:
        raise ValueError("Invalid dragged or target URI")

    forest = build_zettel_forest(notes, collapse_depth=0)
    by_uri: dict[str, ZettelTreeNode] = {}
    note_by_uri: dict[str, ZettelNoteInput] = {n.uri: n for n in notes if n.uri}

    def _index(node: ZettelTreeNode) -> None:
        if not node.is_synthetic:
            by_uri[node.uri] = node
        for ch in node.children:
            _index(ch)

    for sec in forest.sections:
        for root in sec.roots:
            _index(root)

    dragged_node = by_uri.get(dragged_uri)
    target_node = by_uri.get(target_uri)
    if dragged_node is None or target_node is None:
        raise ValueError("Dragged or target note not found in tree")
    if not target_node.sequence_id:
        raise ValueError("Target note must have a sequenceId")

    def _is_descendant(ancestor: ZettelTreeNode, candidate_uri: str) -> bool:
        for ch in ancestor.children:
            if ch.uri == candidate_uri or _is_descendant(ch, candidate_uri):
                return True
        return False

    if _is_descendant(dragged_node, target_uri):
        raise ValueError("Cannot reparent a note under its own descendant")

    # Collect subtree nodes (pre-order) that belong to the dragged subtree
    subtree_uris: set[str] = set()

    def _collect_subtree(node: ZettelTreeNode) -> None:
        if not node.is_synthetic:
            subtree_uris.add(node.uri)
        for ch in node.children:
            _collect_subtree(ch)

    _collect_subtree(dragged_node)

    # All sequence IDs outside the dragged subtree (plus newly assigned ones)
    used_seq_ids: set[str] = {
        n.sequence_id.strip()
        for u, n in note_by_uri.items()
        if u not in subtree_uris and n.sequence_id and n.sequence_id.strip()
    }

    new_root_seq = next_child_sequence_id(target_node.sequence_id, used_seq_ids)
    used_seq_ids.add(new_root_seq)

    forward_patches: list[dict] = []
    reverse_patches: list[dict] = []

    old_root_follows = list(dragged_node.follows_from)
    forward_patches.append({
        "uri": dragged_node.uri,
        "new_sequence_id": new_root_seq,
        "old_sequence_id": dragged_node.sequence_id,
        "new_follows_from": target_uri,
        "old_follows_from": old_root_follows,
    })
    reverse_patches.append({
        "uri": dragged_node.uri,
        "sequence_id": dragged_node.sequence_id,
        "follows_from": old_root_follows,
    })

    def _assign_children(parent_node: ZettelTreeNode, new_parent_seq: str) -> None:
        for child in parent_node.children:
            if child.is_synthetic:
                continue
            if not child.sequence_id:
                # Attached via followsFrom without sequenceId — keep untouched
                _assign_children(child, new_parent_seq)
                continue

            # Check if child parity matches parent_node -> new_parent_seq
            old_p_runs = parse_sequence_runs(parent_node.sequence_id)
            new_p_runs = parse_sequence_runs(new_parent_seq)
            old_c_runs = parse_sequence_runs(child.sequence_id)

            same_parity = (
                bool(old_p_runs)
                and bool(new_p_runs)
                and (old_p_runs[-1].isdigit() == new_p_runs[-1].isdigit())
                and not (len(old_p_runs) == 1 and "." not in parent_node.sequence_id)
                and not (len(new_p_runs) == 1 and "." not in new_parent_seq)
            )

            if same_parity and old_c_runs and child.sequence_id.startswith(parent_node.sequence_id):
                suffix = child.sequence_id[len(parent_node.sequence_id) :]
                cand = f"{new_parent_seq}{suffix}"
                if cand.lower() not in {s.lower() for s in used_seq_ids}:
                    new_child_seq = cand
                else:
                    new_child_seq = next_child_sequence_id(new_parent_seq, used_seq_ids)
            else:
                new_child_seq = next_child_sequence_id(new_parent_seq, used_seq_ids)

            used_seq_ids.add(new_child_seq)
            forward_patches.append({
                "uri": child.uri,
                "new_sequence_id": new_child_seq,
                "old_sequence_id": child.sequence_id,
            })
            reverse_patches.append({
                "uri": child.uri,
                "sequence_id": child.sequence_id,
            })
            _assign_children(child, new_child_seq)

    if dragged_node.sequence_id:
        _assign_children(dragged_node, new_root_seq)

    return {
        "new_root_seq": new_root_seq,
        "forward_patches": forward_patches,
        "reverse_patches": reverse_patches,
    }
