"""SPARQL query scoping and prefix injection utilities.

Ensures user SPARQL queries are automatically scoped to the current state
graph (urn:sempkm:current) so event graph data does not leak into results.
Also injects common PREFIX declarations for convenience.

Per research Pitfall 3: without explicit FROM or GRAPH clauses, SPARQL
queries may return results from ALL named graphs including event graphs.
"""

import re

from fastapi import HTTPException

from app.rdf.namespaces import COMMON_PREFIXES, CURRENT_GRAPH_IRI, INFERRED_GRAPH_IRI, MIRRORED_GRAPH_IRI

CURRENT_GRAPH = str(CURRENT_GRAPH_IRI)
INFERRED_GRAPH = str(INFERRED_GRAPH_IRI)
MIRRORED_GRAPH = str(MIRRORED_GRAPH_IRI)

# Regex for SPARQL string literals and comments.
# Order matters: triple-quoted forms must be tried before single-quoted
# to avoid partial matches.  Escaped quotes inside strings are handled
# by the non-greedy interior combined with the escaped-quote alternative.
_SPARQL_STRINGS_RE = re.compile(
    r'"""(?:[^"\\]|\\.|"(?!""))*"""'   # """..."""
    r"|'''(?:[^'\\]|\\.|'(?!''))*'''"  # '''...'''
    r'|"(?:[^"\\\r\n]|\\.)*"'          # "..."
    r"|'(?:[^'\\\r\n]|\\.)*'"          # '...'
    r"|#[^\r\n]*",                     # # comment to EOL (CR or LF per SPARQL 1.1 §19.3)
    re.DOTALL,
)

# Regex for SPARQL string literals, IRIrefs (<...>), and comments.
# Blanked interiors keep delimiters (< >, " ", ' ') so adjacent keywords such
# as FROM<urn:...> or GRAPH<urn:...> are still detected while keywords or
# delimiters (?, {, <) inside IRIs (e.g. <urn:sempkm:graph:foo> or
# <https://example.org/service?a=1>) never trigger false positives.
_SPARQL_NON_CODE_RE = re.compile(
    r'"""(?:[^"\\]|\\.|"(?!""))*"""'   # """..."""
    r"|'''(?:[^'\\]|\\.|'(?!''))*'''"  # '''...'''
    r'|"(?:[^"\\\r\n]|\\.)*"'          # "..."
    r"|'(?:[^'\\\r\n]|\\.)*'"          # '...'
    r'|<[^<>\s"{}|\\^`]*>'             # <IRIref>
    r"|#[^\r\n]*",                     # # comment to EOL (CR or LF per SPARQL 1.1 §19.3)
    re.DOTALL,
)

# Match SPARQL FROM / GRAPH / SERVICE keywords followed by whitespace or an
# immediate token delimiter (<, {, ?, $), while avoiding false positives on
# prefixed local names (:graph, ex:my-graph) or variable names (?from, $service).
_FROM_CLAUSE_RE = re.compile(r"(?<![\w:?$-])FROM(?:\s|[<{?$])")
_GRAPH_CLAUSE_RE = re.compile(r"(?<![\w:?$-])GRAPH(?:\s|[<{?$])")
_SERVICE_CLAUSE_RE = re.compile(r"(?<![\w:?$-])SERVICE(?:\s|[<{?$])")

# Match SPARQL 1.1 §19.2 Unicode codepoint escapes (\uXXXX / \UXXXXXXXX)
# along with any immediately preceding backslashes so even-length runs
# (escaped backslashes like \\u0041) are not mis-decoded.
_SPARQL_UNICODE_ESCAPE_RE = re.compile(
    r"(\\+)(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8}))"
)


_QUERY_FORM_RE = re.compile(r"[A-Za-z]+")
_PROLOGUE_PREFIX_NS_RE = re.compile(r"[A-Za-z0-9_.\-]*:")
_SOLUTION_MODIFIER_RE = re.compile(
    r"(?<![\w:?$-])(?:ORDER\s+BY|GROUP\s+BY|HAVING|LIMIT|OFFSET|VALUES)(?![\w:-])",
    re.IGNORECASE,
)


def _decode_sparql_unicode_escapes(query: str) -> tuple[str, list[int]]:
    """Decode SPARQL 1.1 §19.2 codepoint escapes (\\uXXXX / \\UXXXXXXXX).

    SPARQL parsers decode \\uXXXX and \\UXXXXXXXX across the entire query
    string before tokenization (affecting keywords, IRIs, comments, and
    string literals). Even-length backslash prefixes (e.g. ``\\\\u0041``)
    represent escaped backslashes rather than codepoint escapes and are
    preserved untouched.

    Returns:
        A tuple ``(decoded, index_map)`` where ``decoded`` is the single-pass
        Unicode-decoded shadow string and ``index_map[i]`` maps character index
        ``i`` in ``decoded`` back to its starting index in the raw ``query``
        (with ``index_map[len(decoded)] == len(query)``).

    Raises:
        HTTPException: 400 if a decoded codepoint is a UTF-16 surrogate
            (0xD800-0xDFFF) or exceeds Unicode max (> 0x10FFFF).
    """
    if "\\" not in query:
        return query, list(range(len(query) + 1))

    out_chars: list[str] = []
    index_map: list[int] = []
    last_end = 0

    for match in _SPARQL_UNICODE_ESCAPE_RE.finditer(query):
        start, end = match.span()
        for idx in range(last_end, start):
            out_chars.append(query[idx])
            index_map.append(idx)

        backslashes = match.group(1)
        if len(backslashes) % 2 == 0:
            for idx in range(start, end):
                out_chars.append(query[idx])
                index_map.append(idx)
        else:
            hex_digits = match.group(2) or match.group(3)
            codepoint = int(hex_digits, 16)
            if 0xD800 <= codepoint <= 0xDFFF or codepoint > 0x10FFFF:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid SPARQL Unicode escape codepoint: U+{codepoint:04X}",
                )
            bs_keep_end = start + len(backslashes) - 1
            for idx in range(start, bs_keep_end):
                out_chars.append(query[idx])
                index_map.append(idx)
            out_chars.append(chr(codepoint))
            index_map.append(bs_keep_end)

        last_end = end

    for idx in range(last_end, len(query)):
        out_chars.append(query[idx])
        index_map.append(idx)

    index_map.append(len(query))
    return "".join(out_chars), index_map


def _blank_matches(pattern: re.Pattern[str], query: str) -> str:
    """Blank interiors of matched strings/IRIs and full # comments."""

    def _blank(m: re.Match) -> str:
        text = m.group()
        if text.startswith("#"):
            return " " * len(text)
        if text.startswith('"""') or text.startswith("'''"):
            dlen = 3
        else:
            dlen = 1
        interior_len = len(text) - 2 * dlen
        return text[:dlen] + " " * interior_len + text[-dlen:]

    return pattern.sub(_blank, query)


def _strip_sparql_strings(query: str) -> str:
    """Blank out SPARQL string literal contents and comments.

    Replaces the *interior* of string literals with spaces (preserving
    delimiters and overall length) and replaces ``#``-comments with
    spaces.  This allows keyword detection (FROM, GRAPH, …) to run on
    the result without false-positives on keywords that appear inside
    strings or comments.

    Handles all four SPARQL string forms (``"…"``, ``'…'``,
    ``\"\"\"…\"\"\"``, ``'''…'''``) plus hash-comments.
    """
    return _blank_matches(_SPARQL_STRINGS_RE, query)


def _strip_sparql_non_code(query: str) -> str:
    """Blank out SPARQL string literals, IRIref interiors, and comments."""
    return _blank_matches(_SPARQL_NON_CODE_RE, query)


def check_member_query_safety(query: str) -> None:
    """Validate that a SPARQL query is safe for member-role users.

    Members are restricted to the current graph only. Queries containing
    FROM, GRAPH, or SERVICE clauses are rejected because they could be
    used to access data outside the scoped current graph.

    Args:
        query: The raw SPARQL query string.

    Raises:
        HTTPException: 403 if FROM, GRAPH, or SERVICE clauses are detected;
            400 if an invalid SPARQL Unicode escape codepoint is present.
    """
    decoded, _ = _decode_sparql_unicode_escapes(query)
    upper = _strip_sparql_non_code(decoded).upper()
    if _FROM_CLAUSE_RE.search(upper):
        raise HTTPException(
            status_code=403,
            detail="FROM/GRAPH clauses not allowed for member role",
        )
    if _GRAPH_CLAUSE_RE.search(upper):
        raise HTTPException(
            status_code=403,
            detail="FROM/GRAPH clauses not allowed for member role",
        )
    if _SERVICE_CLAUSE_RE.search(upper):
        raise HTTPException(
            status_code=403,
            detail="SERVICE clauses not allowed for member role",
        )


def _find_outer_where_in_stripped(stripped: str) -> int | None:
    """Find the position of the depth-0 WHERE keyword in a stripped query."""
    depth = 0
    i = 0
    length = len(stripped)

    while i < length:
        ch = stripped[i]
        if ch == '{':
            depth += 1
            i += 1
        elif ch == '}':
            depth -= 1
            i += 1
        elif depth == 0 and ch in ('W', 'w'):
            # Potential WHERE keyword — check word boundary and full keyword
            # Ensure we're not inside an identifier, variable, or prefixed name
            if i == 0 or not (stripped[i - 1].isalnum() or stripped[i - 1] in "_:?$-"):
                candidate = stripped[i:i + 5]
                if candidate.upper() == 'WHERE':
                    # Check trailing word boundary
                    after = i + 5
                    if after >= length or not (stripped[after].isalnum() or stripped[after] in "_:-"):
                        return i
            i += 1
        else:
            i += 1

    return None


def _find_outer_where(query: str) -> int | None:
    """Find the position of the outer WHERE keyword in a SPARQL query.

    Uses brace-depth counting on the *original* query text, but checks
    keywords against a string-stripped version so that WHERE inside string
    literals or comments is ignored. Only the WHERE at brace depth 0 (the
    outer query's WHERE, not one inside SERVICE, OPTIONAL, or sub-select
    blocks) is returned.

    Args:
        query: The original SPARQL query string.

    Returns:
        The character index of the outer WHERE keyword in *query*, or None
        if no outer WHERE is found.
    """
    return _find_outer_where_in_stripped(_strip_sparql_non_code(query))


def _parse_query_form(stripped: str) -> tuple[str, int] | None:
    """Skip SPARQL 1.1 BASE/PREFIX prologue on a stripped query and return (form, end_pos)."""
    pos = 0
    length = len(stripped)

    while pos < length:
        while pos < length and stripped[pos].isspace():
            pos += 1
        if pos >= length:
            return None

        kw_match = _QUERY_FORM_RE.match(stripped, pos)
        if not kw_match:
            return None
        kw = kw_match.group(0).upper()
        kw_end = kw_match.end()
        if kw_end < length and (stripped[kw_end].isalnum() or stripped[kw_end] in "_:-"):
            return None

        if kw == "BASE":
            pos = kw_end
            while pos < length and stripped[pos].isspace():
                pos += 1
            if pos >= length or stripped[pos] != "<":
                return None
            close = stripped.find(">", pos + 1)
            if close == -1:
                return None
            pos = close + 1
            continue

        if kw == "PREFIX":
            pos = kw_end
            while pos < length and stripped[pos].isspace():
                pos += 1
            ns_match = _PROLOGUE_PREFIX_NS_RE.match(stripped, pos)
            if not ns_match:
                return None
            pos = ns_match.end()
            while pos < length and stripped[pos].isspace():
                pos += 1
            if pos >= length or stripped[pos] != "<":
                return None
            close = stripped.find(">", pos + 1)
            if close == -1:
                return None
            pos = close + 1
            continue

        if kw in ("SELECT", "CONSTRUCT", "DESCRIBE", "ASK"):
            return kw, kw_end

        return None

    return None


def _find_dataset_insertion_pos(stripped: str) -> int | None:
    """Find the SPARQL 1.1 DatasetClause* insertion offset in a stripped query.

    Handles both explicit depth-0 ``WHERE`` and omitted ``WHERE`` across all
    four SPARQL 1.1 query forms (SELECT, ASK, CONSTRUCT, DESCRIBE).

    Returns:
        The character offset in *stripped* where FROM clauses should be
        injected, or None if the query cannot be safely scoped.
    """
    parsed = _parse_query_form(stripped)
    if parsed is None:
        return None
    form, after_form = parsed

    outer_where_pos = _find_outer_where_in_stripped(stripped)
    if outer_where_pos is not None:
        return outer_where_pos

    length = len(stripped)

    if form == "ASK":
        pos = after_form
        while pos < length and stripped[pos].isspace():
            pos += 1
        if pos < length and stripped[pos] == "{":
            return pos
        return None

    if form == "SELECT":
        paren_depth = 0
        pos = after_form
        while pos < length:
            ch = stripped[pos]
            if ch == "(":
                paren_depth += 1
            elif ch == ")":
                if paren_depth > 0:
                    paren_depth -= 1
            elif ch == "{" and paren_depth == 0:
                return pos
            pos += 1
        return None

    if form == "CONSTRUCT":
        pos = after_form
        while pos < length and stripped[pos].isspace():
            pos += 1
        if pos >= length or stripped[pos] != "{":
            return None
        depth = 1
        pos += 1
        while pos < length and depth > 0:
            if stripped[pos] == "{":
                depth += 1
            elif stripped[pos] == "}":
                depth -= 1
            pos += 1
        if depth != 0:
            return None
        while pos < length and stripped[pos].isspace():
            pos += 1
        if pos < length and stripped[pos] == "{":
            return pos
        return None

    if form == "DESCRIBE":
        pos = after_form
        brace_pos = stripped.find("{", pos)
        mod_match = _SOLUTION_MODIFIER_RE.search(stripped, pos)
        mod_pos = mod_match.start() if mod_match else None

        if brace_pos != -1 and (mod_pos is None or brace_pos < mod_pos):
            candidate = brace_pos
        elif mod_pos is not None:
            candidate = mod_pos
        else:
            candidate = length

        if not stripped[pos:candidate].strip():
            return None
        return candidate

    return None


def scope_to_current_graph(
    query: str,
    all_graphs: bool = False,
    include_inferred: bool = True,
    include_mirrored: bool = True,
    shared_graphs: list[str] | None = None,
) -> str:
    """Inject FROM <urn:sempkm:current> into SPARQL queries.

    Scopes SELECT, CONSTRUCT, ASK, and DESCRIBE queries to the current state
    graph by inserting FROM clauses at the valid SPARQL 1.1 DatasetClause*
    position (before outer WHERE if present, or at the grammar-valid
    position when WHERE is omitted). Uses single-pass Unicode decoding on a
    shadow copy and maps the insertion offset back to the raw query so
    RDF4J never receives doubly-decoded Unicode escapes. Fails closed with
    HTTP 400 if no valid insertion point can be determined.

    When include_inferred is True, also injects FROM <urn:sempkm:inferred>
    so inferred triples are included. When include_mirrored is True, also
    injects FROM <urn:sempkm:mirrored> so mirrored (federated) triples
    are included. When shared_graphs is provided, adds FROM clauses for
    each shared graph.

    Leaves the query unchanged if:
    - all_graphs=True (explicit admin/debug bypass)
    - Query already contains a FROM clause
    - Query already contains a GRAPH clause referencing the current graph

    Args:
        query: The SPARQL query string.
        all_graphs: If True, skip scoping (for admin/debug use).
        include_inferred: If True, also include the inferred graph
            (default True). Set to False to query only user-created data.
        include_mirrored: If True, also include the mirrored graph
            (default True). Set to False to exclude federated cached data.
        shared_graphs: Optional list of shared graph IRIs to include
            in FROM clauses. Default None preserves backward compatibility.

    Returns:
        The raw query with FROM clause(s) injected, or unchanged if scoping
        is not needed.

    Raises:
        HTTPException: 400 if the query has invalid Unicode escapes or cannot
            be safely scoped to the current graph.
    """
    if all_graphs:
        return query

    decoded, index_map = _decode_sparql_unicode_escapes(query)

    # Check if query already has FROM or GRAPH clauses using the single-pass
    # decoded shadow copy. Strip string literals, IRI interiors, and comments
    # first to avoid false-positives.
    stripped = _strip_sparql_non_code(decoded)
    stripped_upper = stripped.upper()

    # Already has FROM clause -- user is explicitly controlling graph scope
    if _FROM_CLAUSE_RE.search(stripped_upper):
        return query

    # Already has GRAPH clause referencing current graph (ignore FILTERs mentioning the IRI)
    stripped_strings = _strip_sparql_strings(decoded)
    if re.search(rf'(?<![\w:?$-])GRAPH\s*<{re.escape(CURRENT_GRAPH)}>', stripped_strings, re.IGNORECASE):
        return query

    # Determine the DatasetClause* insertion position on the decoded shadow query,
    # then map it back to the original raw query offset.
    decoded_pos = _find_dataset_insertion_pos(stripped)
    if decoded_pos is None:
        raise HTTPException(
            status_code=400,
            detail="Unable to scope SPARQL query to current graph",
        )

    raw_pos = index_map[decoded_pos]

    # Inject FROM <current> (and optionally FROM <inferred>, <mirrored>, and shared graphs)
    from_clause = f"FROM <{CURRENT_GRAPH}>\n"
    if include_inferred:
        from_clause += f"FROM <{INFERRED_GRAPH}>\n"
    if include_mirrored:
        from_clause += f"FROM <{MIRRORED_GRAPH}>\n"
    if shared_graphs:
        for sg in shared_graphs:
            from_clause += f"FROM <{sg}>\n"

    if decoded_pos == len(decoded) and any(
        m.group().startswith("#") and m.end() == decoded_pos
        for m in _SPARQL_NON_CODE_RE.finditer(decoded)
    ):
        leading_ws = "\n"
    elif raw_pos > 0 and not query[raw_pos - 1].isspace():
        leading_ws = " "
    else:
        leading_ws = ""
    return query[:raw_pos] + leading_ws + from_clause + query[raw_pos:]


def inject_prefixes(
    query: str,
    extra_prefixes: dict[str, str] | None = None,
) -> str:
    """Prepend common and installed-model PREFIX declarations to the query.

    Adds PREFIX lines for COMMON_PREFIXES plus any ``extra_prefixes`` (such as
    installed Mental Model and user prefixes from PrefixRegistry) unless they
    are already declared in the query.

    Args:
        query: The SPARQL query string.
        extra_prefixes: Optional mapping of additional prefix -> namespace IRI.

    Returns:
        The query with missing PREFIX declarations prepended.
    """
    merged: dict[str, str] = dict(COMMON_PREFIXES)
    if extra_prefixes:
        for prefix, namespace in extra_prefixes.items():
            if (
                isinstance(prefix, str)
                and isinstance(namespace, str)
                and prefix
                and namespace
                and re.match(r"^[A-Za-z][A-Za-z0-9_.\-]*$", prefix)
            ):
                merged[prefix] = namespace

    prefix_lines = []
    upper = query.upper()

    for prefix, namespace in merged.items():
        # Check if this prefix is already declared (case-insensitive)
        pattern = rf'\bPREFIX\s+{re.escape(prefix)}:'
        if not re.search(pattern, upper, re.IGNORECASE):
            prefix_lines.append(f"PREFIX {prefix}: <{namespace}>")

    if prefix_lines:
        return "\n".join(prefix_lines) + "\n" + query

    return query
