"""Regression tests for CSS design-token hygiene and WCAG 2.1 AA contrast."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "check-css-tokens.py"
THEME_CSS = REPO_ROOT / "frontend" / "static" / "css" / "theme.css"


def _load_lint_module():
    spec = importlib.util.spec_from_file_location("check_css_tokens", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_theme_blocks() -> tuple[dict[str, str], dict[str, str]]:
    """Parse :root (light) and html[data-theme="dark"] custom properties."""
    text = THEME_CSS.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)

    root_match = re.search(r":root\s*\{([^}]*)\}", text)
    dark_match = re.search(r'html\[data-theme="dark"\]\s*\{([^}]*)\}', text)
    assert root_match is not None, ":root block not found in theme.css"
    assert dark_match is not None, 'html[data-theme="dark"] block not found in theme.css'

    def _extract(block: str) -> dict[str, str]:
        return {
            m.group(1): m.group(2).strip()
            for m in re.finditer(r"(--[a-zA-Z0-9_-]+)\s*:\s*([^;]+);", block)
        }

    light = _extract(root_match.group(1))
    dark = {**light, **_extract(dark_match.group(1))}

    def _resolve(tokens: dict[str, str]) -> dict[str, str]:
        resolved = dict(tokens)
        for _ in range(5):
            changed = False
            for k, v in list(resolved.items()):
                m = re.fullmatch(r"var\((--[a-zA-Z0-9_-]+)\)", v)
                if m and m.group(1) in resolved:
                    resolved[k] = resolved[m.group(1)]
                    changed = True
            if not changed:
                break
        return resolved

    return _resolve(light), _resolve(dark)


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def _resolve_color(value: str, backdrop_hex: str) -> tuple[float, float, float]:
    if value.startswith("#"):
        return _hex_to_rgb(value)
    m = re.fullmatch(
        r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([0-9.]+)\s*\)", value
    )
    assert m is not None, f"Unsupported color format in contrast check: {value}"
    r, g, b, a = int(m.group(1)) / 255.0, int(m.group(2)) / 255.0, int(m.group(3)) / 255.0, float(m.group(4))
    br, bg, bb = _hex_to_rgb(backdrop_hex)
    return (r * a + br * (1.0 - a), g * a + bg * (1.0 - a), b * a + bb * (1.0 - a))


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_lin(ch) for ch in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(fg: str, bg: str, backdrop: str = "#ffffff") -> float:
    bg_rgb = _resolve_color(bg, backdrop)
    fg_rgb = _resolve_color(fg, backdrop)
    l1 = _relative_luminance(fg_rgb)
    l2 = _relative_luminance(bg_rgb)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def test_zero_undefined_css_tokens() -> None:
    """All var(--*) references in frontend CSS and base_embed.html must be defined."""
    mod = _load_lint_module()
    files_scanned, total_refs, errors = mod.run_check(REPO_ROOT)
    assert files_scanned >= 18
    assert total_refs > 0
    assert errors == [], "Undefined CSS tokens:\n" + "\n".join(errors)


def test_wcag_aa_light_theme_contrast() -> None:
    """Light theme text, button, and semantic status tokens must meet WCAG 2.1 AA (>= 4.5:1)."""
    light, _ = _parse_theme_blocks()
    pairings = [
        ("--color-text", "--color-bg"),
        ("--color-text-muted", "--color-surface"),
        ("--color-text-muted", "--color-surface-recessed"),
        ("--color-text-faint", "--color-surface"),
        ("--color-text-faint", "--color-surface-recessed"),
        ("--color-accent", "--color-surface"),
        ("--color-on-accent", "--color-accent"),
        ("--color-on-accent", "--color-accent-hover"),
        ("--color-primary", "--color-surface"),
        ("--color-on-primary", "--color-primary"),
        ("--color-on-primary", "--color-primary-hover"),
        ("--color-warning", "--color-surface"),
        ("--color-warning", "--color-warning-bg"),
        ("--color-warning-text", "--color-warning-bg"),
        ("--color-success", "--color-surface"),
        ("--color-success-text", "--color-success-bg"),
        ("--color-danger", "--color-surface"),
        ("--color-on-accent", "--color-danger"),
        ("--color-error-text", "--color-error-bg"),
    ]
    for fg_tok, bg_tok in pairings:
        ratio = _contrast_ratio(light[fg_tok], light[bg_tok], backdrop=light["--color-surface"])
        assert ratio >= 4.5, (
            f"Light {fg_tok} ({light[fg_tok]}) on {bg_tok} ({light[bg_tok]}) = {ratio:.2f}:1 (< 4.5:1)"
        )


def test_wcag_aa_dark_theme_contrast() -> None:
    """Dark theme text, button, and semantic status tokens must meet WCAG 2.1 AA (>= 4.5:1)."""
    _, dark = _parse_theme_blocks()
    pairings = [
        ("--color-text", "--color-surface"),
        ("--color-text", "--color-surface-raised"),
        ("--color-text-muted", "--color-surface"),
        ("--color-text-muted", "--color-surface-raised"),
        ("--color-text-faint", "--color-surface"),
        ("--color-text-faint", "--color-surface-raised"),
        ("--color-accent", "--color-surface"),
        ("--color-on-accent", "--color-accent"),
        ("--color-on-accent", "--color-accent-hover"),
        ("--color-primary", "--color-surface"),
        ("--color-on-primary", "--color-primary"),
        ("--color-on-primary", "--color-primary-hover"),
        ("--color-danger", "--color-surface"),
        ("--color-danger", "--color-surface-raised"),
        ("--color-on-accent", "--color-danger"),
        ("--color-on-accent", "--color-danger-hover"),
        ("--color-success", "--color-surface"),
        ("--color-on-accent", "--color-success"),
        ("--color-warning", "--color-surface"),
        ("--color-on-accent", "--color-warning"),
        ("--color-success-text", "--color-success-bg"),
        ("--color-error-text", "--color-error-bg"),
        ("--color-warning-text", "--color-warning-bg"),
    ]
    for fg_tok, bg_tok in pairings:
        ratio = _contrast_ratio(dark[fg_tok], dark[bg_tok], backdrop=dark["--color-surface"])
        assert ratio >= 4.5, (
            f"Dark {fg_tok} ({dark[fg_tok]}) on {bg_tok} ({dark[bg_tok]}) = {ratio:.2f}:1 (< 4.5:1)"
        )


def test_unified_teal_accent_and_elevation_tokens() -> None:
    """Brand primary tokens must unify on SemPKM Teal and expose elevation/motion/z-index tokens."""
    light, dark = _parse_theme_blocks()
    assert light["--color-primary"] == light["--color-accent"]
    assert light["--color-primary-hover"] == light["--color-accent-hover"]
    assert light["--color-on-primary"] == light["--color-on-accent"]
    assert dark["--color-primary"] == dark["--color-accent"]
    assert dark["--color-primary-hover"] == dark["--color-accent-hover"]
    assert dark["--color-on-primary"] == dark["--color-on-accent"]

    required_tokens = (
        "--shadow-sm",
        "--shadow-lg",
        "--radius-pill",
        "--dur-fast",
        "--dur-normal",
        "--ease-out",
        "--z-base",
        "--z-sticky",
        "--z-dropdown",
        "--z-popover",
        "--z-modal",
        "--z-toast",
    )
    for tok in required_tokens:
        assert tok in light, f"Missing required design token in :root: {tok}"


def test_accessibility_guardrails_and_balanced_braces() -> None:
    """Global :focus-visible, prefers-reduced-motion, shared Stage 1 contracts, and balanced braces."""
    theme_text = THEME_CSS.read_text(encoding="utf-8")
    assert ":focus-visible" in theme_text, "Missing global :focus-visible rule in theme.css"
    assert "prefers-reduced-motion: reduce" in theme_text, (
        "Missing prefers-reduced-motion guardrail in theme.css"
    )

    css_dir = REPO_ROOT / "frontend" / "static" / "css"
    all_css = ""
    for css_file in sorted(css_dir.glob("*.css")):
        raw = css_file.read_text(encoding="utf-8")
        cleaned = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
        assert cleaned.count("{") == cleaned.count("}"), (
            f"Unbalanced CSS braces in {css_file.name}: "
            f"{{={cleaned.count('{')}, }}={cleaned.count('}')}"
        )
        all_css += "\n" + cleaned

    shared_selectors = (
        "#sempkm-toasts",
        ".sempkm-toast--success",
        ".sempkm-toast--error",
        ".sempkm-toast--info",
        ".sempkm-toast-undo",
        "dialog.sempkm-dialog",
        ".sempkm-dialog-header",
        ".sempkm-dialog-body",
        ".sempkm-dialog-actions",
        "[popover].sempkm-popover",
        ".cmdk-trigger",
        ".right-pane-empty",
        ".view-toolbar-unified",
        ".object-face[inert]",
        ".sempkm-skeleton",
    )
    for sel in shared_selectors:
        assert sel in all_css, f"Missing Stage 1 shared component selector: {sel}"
