"""Unit tests for Heading Outline/TOC & Editor Word Count (GH #109)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import jinja2

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _build_jinja_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
    )
    env.filters["asset_url"] = lambda name: f"/static/{name}"
    env.filters["compact_iri"] = lambda v: v
    env.filters["format_date"] = lambda v: str(v)
    return env


def test_object_read_renders_toc_container_and_word_count_status():
    env = _build_jinja_env()
    tmpl = env.get_template("browser/object_read.html")
    html = tmpl.render(
        object_iri="urn:sempkm:test:note-1",
        safe_id="urn_3Asempkm_3Atest_3Anote-1",
        body_text="# Heading One\n\nSome text.\n\n## Heading Two\n\nMore words.",
        body_predicate="urn:sempkm:body",
        mode="read",
        bp_inline=None,
        has_values=False,
        any_prop=False,
        form=None,
        read_values={},
        ref_labels={},
        ref_tooltips={},
    )
    assert 'data-testid="object-toc"' in html
    assert 'id="md-toc-urn_3Asempkm_3Atest_3Anote-1"' in html
    assert 'SemPKM.buildObjectToc' in html
    assert 'data-testid="editor-word-count"' in html
    assert '0 words' in html


def test_editor_js_syntax_and_word_character_count_logic():
    proc = subprocess.run(
        ["node", "--check", str(JS_DIR / "editor.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    script = (
        "globalThis.window = { SemPKM: {} };\n"
        f"import({json.dumps(str(JS_DIR / 'editor.js'))}).then(m => {{"
        "  const empty = m.computeWordAndCharCount('');"
        "  const ws = m.computeWordAndCharCount('   \\n  ');"
        "  const single = m.computeWordAndCharCount('Hello');"
        "  const multi = m.computeWordAndCharCount('# Title\\n\\nOne two three.');"
        "  console.log(JSON.stringify({"
        "    empty, ws, single, multi,"
        "    emptyFmt: m.formatWordAndCharCount(''),"
        "    singleFmt: m.formatWordAndCharCount('Hello'),"
        "    multiFmt: m.formatWordAndCharCount('# Title\\n\\nOne two three.')"
        "  }));"
        "});"
    )
    eval_proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert eval_proc.returncode == 0, eval_proc.stderr
    data = json.loads(eval_proc.stdout.strip())
    assert data["empty"] == {"words": 0, "chars": 0}
    assert data["ws"] == {"words": 0, "chars": 6}
    assert data["single"] == {"words": 1, "chars": 5}
    assert data["multi"] == {"words": 5, "chars": 23}
    assert data["emptyFmt"] == "0 words · 0 chars"
    assert data["singleFmt"] == "1 word · 5 chars"
    assert data["multiFmt"] == "5 words · 23 chars"


def test_workspace_js_syntax_and_toc_builder_behavior():
    proc = subprocess.run(
        ["node", "--check", str(JS_DIR / "workspace.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    ws_text = (JS_DIR / "workspace.js").read_text(encoding="utf-8")
    assert "function buildObjectToc(" in ws_text
    assert "h1, h2, h3, h4" in ws_text
    assert "headings.length < 2" in ws_text
    assert "data-toc-target" in ws_text
    assert "scrollIntoView" in ws_text
