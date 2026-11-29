"""Static guard enforcing zero inline event handlers for strict CSP.

With `'unsafe-inline'` removed from `script-src`, any inline HTML event
attribute (`onclick=`, `onchange=`, `onload=`, `oninput=`, `onsubmit=`,
`ondragstart=`, `onkeydown=`, etc.) or `hx-on::*` attribute will be silently
blocked by the browser with a CSP violation.

Static HTML pages served directly by nginx (`frontend/static/*.html`) must
also contain zero inline `<script>` tags because nginx does not attach
per-request nonces to static files.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
STATIC_DIR = REPO_ROOT / "frontend" / "static"
JS_DIR = STATIC_DIR / "js"
BACKEND_APP_DIR = REPO_ROOT / "backend" / "app"

_EVENT_ATTR_RE = re.compile(
    r"<[a-zA-Z][^>]*?\b"
    r"(on(?:click|change|input|submit|keydown|keyup|keypress|mousedown|mouseup|"
    r"mouseover|mouseout|mouseenter|mouseleave|focus|blur|load|error|dragstart|"
    r"dragover|drop|dragleave|dblclick|contextmenu|wheel|scroll)|"
    r"hx-on:[a-zA-Z0-9:_-]+)\s*=",
    re.IGNORECASE,
)

_INLINE_SCRIPT_TAG_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)


def test_zero_inline_event_attributes_in_templates_and_static_html():
    violations: list[str] = []
    for root in (TEMPLATES_DIR, STATIC_DIR):
        for path in sorted(root.rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            for m in _EVENT_ATTR_RE.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}:{line}: {m.group(1)}=")
    assert not violations, (
        f"Found {len(violations)} inline event attribute(s) incompatible with strict CSP:\n"
        + "\n".join(violations[:40])
    )


def test_zero_inline_scripts_in_static_html():
    violations: list[str] = []
    for path in sorted(STATIC_DIR.glob("*.html")):
        text = path.read_text(encoding="utf-8")
        for m in _INLINE_SCRIPT_TAG_RE.finditer(text):
            if "application/json" in m.group(0).lower():
                continue
            line = text.count("\n", 0, m.start()) + 1
            violations.append(f"{path.relative_to(REPO_ROOT)}:{line}: {m.group(0)}")
    assert not violations, (
        "Static HTML pages served by nginx must not contain inline <script> tags:\n"
        + "\n".join(violations)
    )


def test_zero_inline_event_attributes_in_js_and_python_html_strings():
    violations: list[str] = []
    for root, ext in ((JS_DIR, "*.js"), (BACKEND_APP_DIR, "*.py")):
        for path in sorted(root.rglob(ext)):
            text = path.read_text(encoding="utf-8")
            for m in _EVENT_ATTR_RE.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}:{line}: {m.group(1)}=")
    assert not violations, (
        f"Found {len(violations)} inline event attribute(s) inside JS/Python HTML strings:\n"
        + "\n".join(violations[:40])
    )
