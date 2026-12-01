"""Typed SHACL widget library for block-based dashboard forms.

Defines the 12 built-in form widgets (``text``, ``textarea``, ``markdown``,
``number-stepper``, ``slider``, ``toggle-switch``, ``segmented-pills``,
``rating-stars``, ``color-swatch``, ``date-picker``,
``reference-autocomplete``, ``tag-chips``), validates compatibility against
SHACL ``PropertyShape`` metadata (``sh:datatype``, ``sh:class``, ``sh:in``),
and selects sensible defaults when no explicit widget override is configured.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services.shapes import PropertyShape

# ---------------------------------------------------------------------------
# XSD / SHACL URI constants
# ---------------------------------------------------------------------------

XSD_NS = "http://www.w3.org/2001/XMLSchema#"
XSD_STRING = f"{XSD_NS}string"
XSD_INTEGER = f"{XSD_NS}integer"
XSD_DECIMAL = f"{XSD_NS}decimal"
XSD_FLOAT = f"{XSD_NS}float"
XSD_DOUBLE = f"{XSD_NS}double"
XSD_BOOLEAN = f"{XSD_NS}boolean"
XSD_DATE = f"{XSD_NS}date"
XSD_DATETIME = f"{XSD_NS}dateTime"
XSD_ANY_URI = f"{XSD_NS}anyURI"

SH_IRI = "http://www.w3.org/ns/shacl#IRI"
SH_BLANK_NODE_OR_IRI = "http://www.w3.org/ns/shacl#BlankNodeOrIRI"

NUMERIC_DATATYPES = frozenset({XSD_INTEGER, XSD_DECIMAL, XSD_FLOAT, XSD_DOUBLE})
DATE_DATATYPES = frozenset({XSD_DATE, XSD_DATETIME})
TEXT_DATATYPES = frozenset({XSD_STRING, XSD_ANY_URI})

DEFAULT_COLOR_SWATCHES: tuple[str, ...] = (
    "#0f766e",
    "#2563eb",
    "#7c3aed",
    "#db2777",
    "#dc2626",
    "#ea580c",
    "#ca8a04",
    "#16a34a",
    "#475569",
)


@dataclass(frozen=True)
class WidgetSpec:
    """Metadata and compatibility rules for a SHACL form widget."""

    name: str
    label: str
    description: str
    partial_template: str
    compatible_datatypes: tuple[str, ...] = ()
    requires_in_values: bool = False
    requires_target_class: bool = False
    supports_multi: bool = False
    default_options: dict[str, Any] = field(default_factory=dict)


def _build_widget_catalog() -> dict[str, WidgetSpec]:
    specs = [
        WidgetSpec(
            name="text",
            label="Text Input",
            description="Single-line text or URI input.",
            partial_template="browser/partials/block_widget_text.html",
            compatible_datatypes=(XSD_STRING, XSD_ANY_URI),
            supports_multi=True,
        ),
        WidgetSpec(
            name="textarea",
            label="Textarea",
            description="Multi-line plain text editor.",
            partial_template="browser/partials/block_widget_textarea.html",
            compatible_datatypes=(XSD_STRING,),
            default_options={"rows": 4},
        ),
        WidgetSpec(
            name="markdown",
            label="Markdown Editor",
            description="Rich Markdown textarea with live Write/Preview toggle.",
            partial_template="browser/partials/block_widget_markdown.html",
            compatible_datatypes=(XSD_STRING,),
            default_options={"rows": 5},
        ),
        WidgetSpec(
            name="number-stepper",
            label="Number Stepper",
            description="Numeric input with minus/plus stepper buttons.",
            partial_template="browser/partials/block_widget_number_stepper.html",
            compatible_datatypes=tuple(sorted(NUMERIC_DATATYPES)),
            default_options={"step": 1},
        ),
        WidgetSpec(
            name="slider",
            label="Range Slider",
            description="Interactive range slider with live numeric readout.",
            partial_template="browser/partials/block_widget_slider.html",
            compatible_datatypes=tuple(sorted(NUMERIC_DATATYPES)),
            default_options={"min": 0, "max": 100, "step": 1},
        ),
        WidgetSpec(
            name="toggle-switch",
            label="Toggle Switch",
            description="Accessible boolean on/off switch.",
            partial_template="browser/partials/block_widget_toggle_switch.html",
            compatible_datatypes=(XSD_BOOLEAN,),
        ),
        WidgetSpec(
            name="segmented-pills",
            label="Segmented Pills",
            description="Horizontal pill selector for sh:in enum choices.",
            partial_template="browser/partials/block_widget_segmented_pills.html",
            compatible_datatypes=(XSD_STRING, XSD_INTEGER),
            requires_in_values=True,
        ),
        WidgetSpec(
            name="rating-stars",
            label="Rating Stars",
            description="Clickable 1-N star rating selector.",
            partial_template="browser/partials/block_widget_rating_stars.html",
            compatible_datatypes=tuple(sorted(NUMERIC_DATATYPES)),
            default_options={"max_stars": 5},
        ),
        WidgetSpec(
            name="color-swatch",
            label="Color Swatch",
            description="Palette swatch picker with custom hex color input.",
            partial_template="browser/partials/block_widget_color_swatch.html",
            compatible_datatypes=(XSD_STRING,),
            default_options={"swatches": list(DEFAULT_COLOR_SWATCHES)},
        ),
        WidgetSpec(
            name="date-picker",
            label="Date Picker",
            description="Date or datetime picker with Today shortcut.",
            partial_template="browser/partials/block_widget_date_picker.html",
            compatible_datatypes=tuple(sorted(DATE_DATATYPES)),
        ),
        WidgetSpec(
            name="reference-autocomplete",
            label="Reference Autocomplete",
            description="Search-as-you-type IRI selector for sh:class object links.",
            partial_template="browser/partials/block_widget_reference_autocomplete.html",
            requires_target_class=True,
            supports_multi=True,
        ),
        WidgetSpec(
            name="tag-chips",
            label="Tag Chips",
            description="Interactive chip list with tag autocomplete suggestions.",
            partial_template="browser/partials/block_widget_tag_chips.html",
            compatible_datatypes=(XSD_STRING,),
            supports_multi=True,
        ),
    ]
    return {spec.name: spec for spec in specs}


WIDGET_CATALOG: dict[str, WidgetSpec] = _build_widget_catalog()


def widget_names() -> list[str]:
    """Return sorted list of all registered widget names."""
    return sorted(WIDGET_CATALOG.keys())


def list_widgets() -> list[WidgetSpec]:
    """Return all widget specs sorted by name."""
    return [WIDGET_CATALOG[name] for name in widget_names()]


def get_widget(name: str) -> WidgetSpec:
    """Return the WidgetSpec for *name*, raising KeyError if unknown."""
    if name not in WIDGET_CATALOG:
        raise KeyError(
            f"Unknown widget '{name}'. Valid widgets: {widget_names()}"
        )
    return WIDGET_CATALOG[name]


def _all_numeric_strings(values: list[str]) -> bool:
    if not values:
        return False
    for val in values:
        try:
            float(val)
        except (TypeError, ValueError):
            return False
    return True


def validate_widget_compatibility(
    widget_name: str,
    prop: PropertyShape,
    widget_options: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Validate whether *widget_name* is compatible with SHACL *prop*.

    Checks ``sh:class`` / ``sh:nodeKind``, ``sh:datatype``, and ``sh:in``.
    Returns ``(True, "")`` when compatible or ``(False, reason)`` otherwise.
    """
    if widget_name not in WIDGET_CATALOG:
        return (
            False,
            f"Unknown widget '{widget_name}'. Must be one of {widget_names()}",
        )

    opts = widget_options or {}
    dt = prop.datatype
    is_ref = bool(prop.target_class) or prop.node_kind in (
        SH_IRI,
        SH_BLANK_NODE_OR_IRI,
    )

    if widget_name == "reference-autocomplete":
        if is_ref:
            return (True, "")
        return (
            False,
            f"Widget 'reference-autocomplete' requires sh:class or IRI nodeKind on '{prop.path}'",
        )

    # All non-reference widgets operate on literal values, not sh:class links
    if prop.target_class:
        return (
            False,
            f"Widget '{widget_name}' cannot be used for sh:class reference '{prop.path}' "
            f"(use 'reference-autocomplete')",
        )

    if widget_name in ("text", "textarea", "markdown", "tag-chips"):
        if dt is None or dt in TEXT_DATATYPES:
            return (True, "")
        return (
            False,
            f"Widget '{widget_name}' requires string/untyped literal on '{prop.path}', got '{dt}'",
        )

    if widget_name == "color-swatch":
        if dt is None or dt in TEXT_DATATYPES or bool(prop.in_values):
            return (True, "")
        return (
            False,
            f"Widget 'color-swatch' requires string datatype or sh:in on '{prop.path}', got '{dt}'",
        )

    if widget_name in ("number-stepper", "slider"):
        if dt in NUMERIC_DATATYPES:
            return (True, "")
        return (
            False,
            f"Widget '{widget_name}' requires numeric sh:datatype (integer/decimal/float/double) "
            f"on '{prop.path}', got '{dt}'",
        )

    if widget_name == "rating-stars":
        if dt in NUMERIC_DATATYPES or _all_numeric_strings(prop.in_values):
            return (True, "")
        return (
            False,
            f"Widget 'rating-stars' requires numeric sh:datatype or numeric sh:in on '{prop.path}', "
            f"got '{dt}'",
        )

    if widget_name == "toggle-switch":
        if dt == XSD_BOOLEAN:
            return (True, "")
        if prop.in_values and len(prop.in_values) == 2:
            return (True, "")
        return (
            False,
            f"Widget 'toggle-switch' requires xsd:boolean or 2-value sh:in on '{prop.path}', "
            f"got '{dt}'",
        )

    if widget_name == "segmented-pills":
        explicit_opts = opts.get("options") if isinstance(opts, dict) else None
        if prop.in_values or (isinstance(explicit_opts, list) and len(explicit_opts) > 0):
            return (True, "")
        return (
            False,
            f"Widget 'segmented-pills' requires sh:in choices or explicit widget options on '{prop.path}'",
        )

    if widget_name == "date-picker":
        if dt in DATE_DATATYPES:
            return (True, "")
        return (
            False,
            f"Widget 'date-picker' requires xsd:date or xsd:dateTime on '{prop.path}', got '{dt}'",
        )

    return (False, f"Unhandled widget '{widget_name}'")


def assert_widget_compatible(
    widget_name: str,
    prop: PropertyShape,
    widget_options: dict[str, Any] | None = None,
) -> None:
    """Raise ``ValueError`` if *widget_name* is incompatible with *prop*."""
    ok, reason = validate_widget_compatibility(widget_name, prop, widget_options)
    if not ok:
        raise ValueError(reason)


def list_compatible_widgets(prop: PropertyShape) -> list[WidgetSpec]:
    """Return all widgets compatible with *prop*."""
    compatible: list[WidgetSpec] = []
    for spec in list_widgets():
        ok, _ = validate_widget_compatibility(spec.name, prop)
        if ok:
            compatible.append(spec)
    return compatible


def resolve_default_widget(prop: PropertyShape) -> str:
    """Pick the most appropriate default widget for a SHACL PropertyShape."""
    if prop.target_class or prop.node_kind in (SH_IRI, SH_BLANK_NODE_OR_IRI):
        return "reference-autocomplete"
    if prop.in_values:
        return "segmented-pills"
    if prop.datatype == XSD_BOOLEAN:
        return "toggle-switch"
    if prop.datatype in DATE_DATATYPES:
        return "date-picker"
    if prop.datatype in NUMERIC_DATATYPES:
        return "number-stepper"

    lowered_path = (prop.path or "").lower()
    lowered_name = (prop.name or "").lower()
    if "tags" in lowered_path or "keywords" in lowered_path:
        return "tag-chips"
    if (
        lowered_name == "body"
        or lowered_path == "urn:sempkm:body"
        or lowered_path.endswith((":body", "/body", "#body"))
    ):
        return "markdown"
    if "description" in lowered_path or "comment" in lowered_path or lowered_name == "description":
        return "textarea"
    return "text"


def validate_slot_config(
    slot: dict[str, Any],
    prop_map: dict[str, PropertyShape] | None = None,
) -> list[str]:
    """Validate structural and SHACL widget constraints on a single form-group slot.

    Returns a list of error strings (empty if valid).
    """
    errors: list[str] = []
    if not isinstance(slot, dict):
        return ["Each form-group slot must be a dict"]

    name = slot.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("Form-group slot must have a non-empty string 'name'")

    col_span = slot.get("col_span")
    if col_span is not None:
        if isinstance(col_span, bool) or col_span not in (1, 2):
            errors.append(
                f"Slot '{name or '?'}' col_span must be 1 or 2, got {col_span!r}"
            )

    repeatable = slot.get("repeatable")
    if repeatable is not None and not isinstance(repeatable, bool):
        errors.append(
            f"Slot '{name or '?'}' repeatable must be bool, got {type(repeatable).__name__}"
        )

    for bound_key in ("min_rows", "max_rows"):
        bound_val = slot.get(bound_key)
        if bound_val is not None:
            if isinstance(bound_val, bool) or not isinstance(bound_val, int) or bound_val < 0:
                errors.append(
                    f"Slot '{name or '?'}' {bound_key} must be a non-negative integer"
                )

    fields = slot.get("fields")
    if fields is not None:
        if not isinstance(fields, list) or not all(isinstance(f, str) and f.strip() for f in fields):
            errors.append(
                f"Slot '{name or '?'}' fields must be a list of non-empty property path strings"
            )

    defaults = slot.get("defaults")
    if defaults is not None and not isinstance(defaults, dict):
        errors.append(f"Slot '{name or '?'}' defaults must be a dict")

    widget_options = slot.get("widget_options")
    if widget_options is not None and not isinstance(widget_options, dict):
        errors.append(f"Slot '{name or '?'}' widget_options must be a dict")

    widgets = slot.get("widgets")
    if widgets is not None:
        if not isinstance(widgets, dict):
            errors.append(f"Slot '{name or '?'}' widgets must be a dict")
        else:
            opts_map = widget_options if isinstance(widget_options, dict) else {}
            for prop_path, widget_name in widgets.items():
                if not isinstance(prop_path, str) or not isinstance(widget_name, str):
                    errors.append(
                        f"Slot '{name or '?'}' widgets entries must map string path to string widget name"
                    )
                    continue
                if widget_name not in WIDGET_CATALOG:
                    errors.append(
                        f"Slot '{name or '?'}' unknown widget '{widget_name}' for '{prop_path}'"
                    )
                    continue
                if prop_map and prop_path in prop_map:
                    ok, reason = validate_widget_compatibility(
                        widget_name,
                        prop_map[prop_path],
                        opts_map.get(prop_path) if isinstance(opts_map.get(prop_path), dict) else None,
                    )
                    if not ok:
                        errors.append(f"Slot '{name or '?'}': {reason}")

    return errors
