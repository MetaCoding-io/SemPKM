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
    r'|"(?:[^"\\]|\\.)*"'             # "..."
    r"|'(?:[^'\\]|\\.)*'"             # '...'
    r"|#[^\n]*",                       # # comment to EOL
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
    r'|"(?:[^"\\]|\\.)*"'             # "..."
    r"|'(?:[^'\\]|\\.)*'"             # '...'
    r'|<[^<>\s"{}|\\^`]*>'             # <IRIref>
    r"|#[^\n]*",                       # # comment to EOL
    re.DOTALL,
)

# Match SPARQL FROM / GRAPH / SERVICE keywords followed by whitespace or an
# immediate token delimiter (<, {, ?, $), while avoiding false positives on
# prefixed local names (:graph) or variable names (?from, $service).
_FROM_CLAUSE_RE = re.compile(r"(?<![\w:?$])FROM(?:\s|[<{?$])")
_GRAPH_CLAUSE_RE = re.compile(r"(?<![\w:?$])GRAPH(?:\s|[<{?$])")
_SERVICE_CLAUSE_RE = re.compile(r"(?<![\w:?$])SERVICE(?:\s|[<{?$])")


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
        HTTPException: 403 if FROM, GRAPH, or SERVICE clauses are detected.
    """
    upper = _strip_sparql_non_code(query).upper()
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
    stripped = _strip_sparql_non_code(query)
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
            # Ensure we're at a word boundary (start of string or non-alnum before)
            if i == 0 or not stripped[i - 1].isalnum():
                candidate = stripped[i:i + 5]
                if candidate.upper() == 'WHERE':
                    # Check trailing word boundary
                    after = i + 5
                    if after >= length or not stripped[after].isalnum():
                        return i
            i += 1
        else:
            i += 1

    return None


def scope_to_current_graph(
    query: str,
    all_graphs: bool = False,
    include_inferred: bool = True,
    include_mirrored: bool = True,
    shared_graphs: list[str] | None = None,
) -> str:
    """Inject FROM <urn:sempkm:current> into SPARQL queries.

    Scopes SELECT and CONSTRUCT queries to the current state graph by
    inserting a FROM clause before the outer WHERE keyword. Uses brace-depth
    counting to skip WHERE keywords that appear inside SERVICE, OPTIONAL,
    or sub-select blocks — only the depth-0 WHERE gets FROM clauses.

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
        The query with FROM clause(s) injected, or unchanged if scoping
        is not needed.
    """
    if all_graphs:
        return query

    # Check if query already has FROM or GRAPH clauses.
    # Strip string literals, IRI interiors, and comments first to avoid
    # false-positives on keywords that appear inside strings, IRIs, or comments.
    stripped_upper = _strip_sparql_non_code(query).upper()

    # Already has FROM clause -- user is explicitly controlling graph scope
    if _FROM_CLAUSE_RE.search(stripped_upper):
        return query

    # Already has GRAPH clause referencing current graph (ignore FILTERs mentioning the IRI)
    stripped = _strip_sparql_strings(query)
    if re.search(rf'(?<![\w:?$])GRAPH\s*<{re.escape(CURRENT_GRAPH)}>', stripped, re.IGNORECASE):
        return query

    # Inject FROM <current> (and optionally FROM <inferred>, <mirrored>, and shared graphs) before WHERE
    from_clause = f"FROM <{CURRENT_GRAPH}>\n"
    if include_inferred:
        from_clause += f"FROM <{INFERRED_GRAPH}>\n"
    if include_mirrored:
        from_clause += f"FROM <{MIRRORED_GRAPH}>\n"
    if shared_graphs:
        for sg in shared_graphs:
            from_clause += f"FROM <{sg}>\n"

    # Find the outer WHERE keyword (depth 0), skipping WHERE inside SERVICE etc.
    outer_where_pos = _find_outer_where(query)
    if outer_where_pos is not None:
        return query[:outer_where_pos] + from_clause + query[outer_where_pos:]

    # No outer WHERE clause found -- return as-is (unusual but possible for
    # queries like DESCRIBE or ASK without explicit WHERE)
    return query


def inject_prefixes(query: str) -> str:
    """Prepend common PREFIX declarations to the query.

    Adds PREFIX lines for rdf:, rdfs:, xsd:, sempkm:, schema:, dcterms:,
    and skos: unless they are already declared in the query. This enables
    users to write queries using prefixed names without declaring them.

    Args:
        query: The SPARQL query string.

    Returns:
        The query with missing PREFIX declarations prepended.
    """
    prefix_lines = []
    upper = query.upper()

    for prefix, namespace in COMMON_PREFIXES.items():
        # Check if this prefix is already declared (case-insensitive)
        pattern = rf'\bPREFIX\s+{re.escape(prefix)}:'
        if not re.search(pattern, upper, re.IGNORECASE):
            prefix_lines.append(f"PREFIX {prefix}: <{namespace}>")

    if prefix_lines:
        return "\n".join(prefix_lines) + "\n" + query

    return query
