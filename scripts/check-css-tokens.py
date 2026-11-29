#!/usr/bin/env python3
"""CI lint check for CSS custom properties (design tokens).

Scans all stylesheets in ``frontend/static/css/*.css`` and the embed base
template ``backend/app/templates/base_embed.html`` for every ``var(--...)``
reference. Exits with code 1 if any referenced token is not defined in:

1. ``frontend/static/css/theme.css`` (global design-token source of truth),
2. the same CSS file where the reference appears (file-local token), or
3. the explicit allowlist of third-party library or runtime JS/template tokens.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CSS_DIR = REPO_ROOT / "frontend" / "static" / "css"
THEME_CSS = CSS_DIR / "theme.css"
EMBED_TEMPLATE = REPO_ROOT / "backend" / "app" / "templates" / "base_embed.html"

# Third-party library CSS variable prefixes (owned by external libraries).
ALLOWED_PREFIXES: tuple[str, ...] = (
    "--dv-",     # dockview-core
    "--fc-",     # FullCalendar
    "--cm-",     # CodeMirror 6
    "--gs-",     # GridStack
    "--ninja-",  # ninja-keys
)

# Genuine runtime custom properties set dynamically via JS setProperty() or
# inline Jinja style attributes rather than static CSS declarations.
ALLOWED_RUNTIME_VARS: frozenset[str] = frozenset({
    "--tab-accent-color",  # set by workspace-layout.js & object_tab_app.html
    "--type-color",        # set by object_tab_app.html / object_tab.html
})

DEF_RE = re.compile(r"(--[a-zA-Z0-9_-]+)\s*:")
VAR_RE = re.compile(r"var\(\s*(--[a-zA-Z0-9_-]+)")
VAR_FALLBACK_RE = re.compile(
    r"var\(\s*(--[a-zA-Z0-9_-]+)\s*,\s*((?:[^()]+|\([^()]*\))+)\s*\)"
)
HEX_RGBA_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\(")
CANVAS_SELECTOR_RE = re.compile(r"\.canvas[-_ .:{]|#canvas[-_ .:{]")


def strip_css_comments(text: str) -> str:
    """Replace CSS block comments with spaces/newlines preserving line numbers."""
    def _preserve_newlines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    return re.sub(r"/\*.*?\*/", _preserve_newlines, text, flags=re.DOTALL)


def extract_definitions(css_path: Path) -> set[str]:
    """Return all custom properties defined in ``css_path``."""
    cleaned = strip_css_comments(css_path.read_text(encoding="utf-8"))
    return set(DEF_RE.findall(cleaned))


def is_allowlisted(token: str) -> bool:
    """Return True if ``token`` is an allowlisted third-party or runtime var."""
    return token in ALLOWED_RUNTIME_VARS or token.startswith(ALLOWED_PREFIXES)


def scan_file(
    file_path: Path,
    global_defs: set[str],
    local_defs: set[str],
) -> list[tuple[int, str, str]]:
    """Return list of (line_number, token_name, raw_line) for undefined vars."""
    raw_lines = file_path.read_text(encoding="utf-8").splitlines()
    cleaned_text = strip_css_comments("\n".join(raw_lines))
    cleaned_lines = cleaned_text.splitlines()

    violations: list[tuple[int, str, str]] = []
    for lineno, (clean_line, raw_line) in enumerate(
        zip(cleaned_lines, raw_lines), start=1
    ):
        for match in VAR_RE.finditer(clean_line):
            token = match.group(1)
            if (
                token in global_defs
                or token in local_defs
                or is_allowlisted(token)
            ):
                continue
            violations.append((lineno, token, raw_line.strip()))
    return violations


def scan_hex_fallbacks(
    file_path: Path,
    global_defs: set[str],
    local_defs: set[str],
) -> list[tuple[int, str, str]]:
    """Return (line_number, token_name, raw_line) for hex/rgba fallbacks on defined tokens."""
    if file_path.name == "theme.css":
        return []
    raw_lines = file_path.read_text(encoding="utf-8").splitlines()
    cleaned_text = strip_css_comments("\n".join(raw_lines))
    cleaned_lines = cleaned_text.splitlines()
    known = global_defs | local_defs

    violations: list[tuple[int, str, str]] = []
    in_canvas = False
    brace_depth = 0
    for lineno, (clean_line, raw_line) in enumerate(
        zip(cleaned_lines, raw_lines), start=1
    ):
        if file_path.name == "workspace.css":
            if not in_canvas and CANVAS_SELECTOR_RE.search(clean_line):
                in_canvas = True
                brace_depth = clean_line.count("{") - clean_line.count("}")
                if brace_depth <= 0 and "{" in clean_line:
                    in_canvas = False
                continue
            elif in_canvas:
                brace_depth += clean_line.count("{") - clean_line.count("}")
                if brace_depth <= 0:
                    in_canvas = False
                continue

        for match in VAR_FALLBACK_RE.finditer(clean_line):
            token = match.group(1)
            fallback = match.group(2)
            if token in known and HEX_RGBA_RE.search(fallback):
                violations.append((lineno, token, raw_line.strip()))
    return violations


def run_check(repo_root: Path = REPO_ROOT) -> tuple[int, int, list[str]]:
    """Run token lint across all CSS files and ``base_embed.html``.

    Returns ``(files_scanned, total_var_refs, error_messages)``.
    """
    css_dir = repo_root / "frontend" / "static" / "css"
    theme_css = css_dir / "theme.css"
    embed_template = repo_root / "backend" / "app" / "templates" / "base_embed.html"

    if not theme_css.is_file():
        return (0, 0, [f"Missing theme token file: {theme_css}"])

    global_defs = extract_definitions(theme_css)
    css_files = sorted(css_dir.glob("*.css"))
    targets: list[tuple[Path, bool]] = [(p, True) for p in css_files]
    if embed_template.is_file():
        targets.append((embed_template, False))
    else:
        return (0, 0, [f"Missing embed template: {embed_template}"])

    errors: list[str] = []
    total_refs = 0

    for target_path, is_css in targets:
        local_defs = extract_definitions(target_path) if is_css else set()
        cleaned = strip_css_comments(target_path.read_text(encoding="utf-8"))
        total_refs += len(VAR_RE.findall(cleaned))

        violations = scan_file(target_path, global_defs, local_defs)
        rel = target_path.relative_to(repo_root)
        for lineno, token, raw_line in violations:
            errors.append(f"{rel}:{lineno}: undefined CSS token {token} -> {raw_line}")
        if is_css:
            fb_violations = scan_hex_fallbacks(target_path, global_defs, local_defs)
            for lineno, token, raw_line in fb_violations:
                errors.append(f"{rel}:{lineno}: hardcoded hex/rgba fallback on defined token {token} -> {raw_line}")

    return (len(targets), total_refs, errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify all var(--*) CSS tokens are defined in theme.css or locally."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    args = parser.parse_args(argv)

    files_scanned, total_refs, errors = run_check(args.repo_root)
    if errors:
        print(
            f"FAIL: {len(errors)} undefined CSS token reference(s) found "
            f"across {files_scanned} files ({total_refs} var() refs checked):",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  {err}", file=sys.stderr)
        return 1

    print(
        f"OK: 0 undefined CSS tokens across {files_scanned} files "
        f"({total_refs} var() references verified)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
