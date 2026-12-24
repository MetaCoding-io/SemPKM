"""BlockRegistry — typed declarations for all dashboard block types.

Each block type is described by a ``BlockTypeSpec`` dataclass that captures
its display metadata (label, icon, category), expected config shape, and
default GridStack cell dimensions.  The singleton ``BLOCK_REGISTRY`` is the
single source of truth for which block types are valid and how they should
be validated.

Usage::

    from app.dashboard.registry import BLOCK_REGISTRY

    spec = BLOCK_REGISTRY.get("markdown")
    BLOCK_REGISTRY.validate_block({"type": "markdown", "config": {"content": "hi"}})
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BlockTypeSpec:
    """Specification for a single dashboard block type.

    Attributes:
        type_name: Machine-readable identifier (e.g. ``"markdown"``).
        label: Human-readable display name.
        icon: Lucide icon name for the palette / UI.
        category: Grouping key (``"content"``, ``"data"``, ``"layout"``).
        config_schema: Dict mapping config key names to expected Python types
            (used for lightweight validation, not JSON Schema).
        default_w: Default GridStack width in columns (1-12).
        default_h: Default GridStack height in rows (≥ 1).
    """

    type_name: str
    label: str
    icon: str
    category: str
    config_schema: dict[str, type] = field(default_factory=dict)
    default_w: int = 6
    default_h: int = 4


class BlockRegistry:
    """Registry of all known dashboard block types.

    Provides lookup, validation, and categorisation helpers that the
    service layer and UI templates consume.
    """

    def __init__(self) -> None:
        self._specs: dict[str, BlockTypeSpec] = {}

    # -- registration -------------------------------------------------------

    def register(self, spec: BlockTypeSpec) -> None:
        """Register a block type specification."""
        if spec.type_name in self._specs:
            raise ValueError(
                f"Duplicate block type registration: '{spec.type_name}'"
            )
        self._specs[spec.type_name] = spec

    # -- lookup -------------------------------------------------------------

    def get(self, type_name: str) -> BlockTypeSpec:
        """Return the spec for *type_name*, or raise ``KeyError``."""
        try:
            return self._specs[type_name]
        except KeyError:
            raise KeyError(
                f"Unknown block type: '{type_name}'. "
                f"Valid types: {sorted(self._specs)}"
            )

    def all_types(self) -> list[str]:
        """Return a sorted list of all registered type names."""
        return sorted(self._specs)

    def all_specs(self) -> list[BlockTypeSpec]:
        """Return all registered specs, sorted by type name."""
        return [self._specs[t] for t in sorted(self._specs)]

    def by_category(self) -> dict[str, list[BlockTypeSpec]]:
        """Return specs grouped by category."""
        groups: dict[str, list[BlockTypeSpec]] = defaultdict(list)
        for spec in self.all_specs():
            groups[spec.category].append(spec)
        return dict(groups)

    # -- validation ---------------------------------------------------------

    def validate_block(self, block: dict[str, Any]) -> None:
        """Validate a single block dict against the registry.

        Checks:
        1. ``type`` field exists and is a known block type.
        2. ``config`` field is a dict.
        3. Required config keys (those declared in the spec's
           ``config_schema``) are present and have the expected type.

        Raises:
            ValueError: With a descriptive message on validation failure.
        """
        block_type = block.get("type")
        if not block_type:
            raise ValueError("Block is missing required 'type' field")

        if block_type not in self._specs:
            raise ValueError(
                f"Invalid block type: '{block_type}'. "
                f"Must be one of {sorted(self._specs)}"
            )

        config = block.get("config")
        if config is None:
            config = {}
        if not isinstance(config, dict):
            raise ValueError(
                f"Block config must be a dict, got {type(config).__name__}"
            )

        spec = self._specs[block_type]
        for key, expected_type in spec.config_schema.items():
            if key in config:
                value = config[key]
                if expected_type is float:
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise ValueError(
                            f"Block '{block_type}' config key '{key}' must be "
                            f"number, got {type(value).__name__}"
                        )
                elif expected_type is int:
                    if isinstance(value, bool) or not isinstance(value, int):
                        raise ValueError(
                            f"Block '{block_type}' config key '{key}' must be "
                            f"int, got {type(value).__name__}"
                        )
                elif not isinstance(value, expected_type):
                    raise ValueError(
                        f"Block '{block_type}' config key '{key}' must be "
                        f"{expected_type.__name__}, got {type(value).__name__}"
                    )

        if block_type == "form-group":
            self._validate_form_group_config(config)
        elif block_type == "kpi-progress":
            self._validate_kpi_progress_config(config)
        elif block_type == "action-bar":
            self._validate_action_bar_config(config)
        elif block_type == "daily-checkin" and config:
            from app.dashboard.checkin import validate_checkin_config

            validate_checkin_config(config)
        elif block_type == "task-list" and config:
            from app.dashboard.tasklist import validate_tasklist_config

            validate_tasklist_config(config)
        elif block_type == "sections" and config:
            from app.dashboard.sections import validate_sections_config

            validate_sections_config(config)
        elif block_type == "quick-entry" and config:
            from app.dashboard.quickentry import validate_quickentry_config

            validate_quickentry_config(config)
        elif block_type == "periods" and config:
            from app.dashboard.periods import validate_periods_config

            validate_periods_config(config)

    @staticmethod
    def _validate_form_group_config(config: dict[str, Any]) -> None:
        from app.dashboard.widgets import validate_slot_config

        slots = config.get("slots", [])
        for slot in slots:
            errors = validate_slot_config(slot)
            if errors:
                raise ValueError(errors[0])

        edges = config.get("edges", [])
        for edge in edges:
            if not isinstance(edge, dict):
                raise ValueError("Each form-group edge must be a dict")

        if "submit_label" in config and not isinstance(config["submit_label"], str):
            raise ValueError("form-group config key 'submit_label' must be str")
        if "columns" in config:
            cols = config["columns"]
            if isinstance(cols, bool) or cols not in (1, 2):
                raise ValueError("form-group config key 'columns' must be 1 or 2")

    @staticmethod
    def _validate_kpi_progress_config(config: dict[str, Any]) -> None:
        if "target" in config and config["target"] <= 0:
            raise ValueError("Block 'kpi-progress' config key 'target' must be > 0")
        thresholds = config.get("thresholds")
        if thresholds is not None:
            for k, v in thresholds.items():
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise ValueError(
                        f"Block 'kpi-progress' threshold '{k}' must be numeric"
                    )

    @staticmethod
    def _validate_action_bar_config(config: dict[str, Any]) -> None:
        buttons = config.get("buttons", [])
        for idx, btn in enumerate(buttons):
            if not isinstance(btn, dict):
                raise ValueError(f"Block 'action-bar' button {idx} must be a dict")
            label = btn.get("label")
            action = btn.get("action")
            if not isinstance(label, str) or not label.strip():
                raise ValueError(
                    f"Block 'action-bar' button {idx} requires non-empty 'label'"
                )
            if not isinstance(action, str) or not action.strip():
                raise ValueError(
                    f"Block 'action-bar' button {idx} requires non-empty 'action'"
                )

    def validate_position(self, block: dict[str, Any]) -> None:
        """Validate GridStack position fields on a block dict.

        Checks ``x``, ``y``, ``w``, ``h`` are present, are ints, and
        fall within GridStack bounds (12-column grid).

        Raises:
            ValueError: If any position field is missing or out of bounds.
        """
        for field_name in ("x", "y", "w", "h"):
            val = block.get(field_name)
            if val is None:
                raise ValueError(
                    f"Block is missing required GridStack position field '{field_name}'"
                )
            if not isinstance(val, int):
                raise ValueError(
                    f"Block position field '{field_name}' must be int, "
                    f"got {type(val).__name__}"
                )

        x, y, w, h = block["x"], block["y"], block["w"], block["h"]
        if not (0 <= x <= 11):
            raise ValueError(f"Block 'x' must be 0-11, got {x}")
        if y < 0:
            raise ValueError(f"Block 'y' must be >= 0, got {y}")
        if not (1 <= w <= 12):
            raise ValueError(f"Block 'w' must be 1-12, got {w}")
        if h < 1:
            raise ValueError(f"Block 'h' must be >= 1, got {h}")
        if x + w > 12:
            raise ValueError(
                f"Block extends beyond grid: x={x} + w={w} = {x + w} > 12"
            )


def _build_default_registry() -> BlockRegistry:
    """Construct the default registry with all 17 built-in block types."""
    registry = BlockRegistry()

    registry.register(BlockTypeSpec(
        type_name="view-embed",
        label="View Embed",
        icon="table",
        category="data",
        config_schema={
            "spec_iri": str,
            "height": str,
            "renderer_type": str,
            "emits_context": bool,
            "listens_to_context": str,
        },
        default_w=6,
        default_h=4,
    ))

    registry.register(BlockTypeSpec(
        type_name="markdown",
        label="Markdown",
        icon="file-text",
        category="content",
        config_schema={"content": str},
        default_w=6,
        default_h=4,
    ))

    registry.register(BlockTypeSpec(
        type_name="object-embed",
        label="Object Embed",
        icon="box",
        category="data",
        config_schema={"object_iri": str, "mode": str},
        default_w=6,
        default_h=4,
    ))

    registry.register(BlockTypeSpec(
        type_name="create-form",
        label="Create Form",
        icon="plus-circle",
        category="data",
        config_schema={"target_class": str, "defaults": dict},
        default_w=6,
        default_h=6,
    ))

    registry.register(BlockTypeSpec(
        type_name="sparql-result",
        label="SPARQL Result",
        icon="database",
        category="data",
        config_schema={"query": str, "label": str},
        default_w=4,
        default_h=3,
    ))

    registry.register(BlockTypeSpec(
        type_name="divider",
        label="Divider",
        icon="minus",
        category="layout",
        config_schema={},
        default_w=12,
        default_h=1,
    ))

    registry.register(BlockTypeSpec(
        type_name="form-group",
        label="Form Group",
        icon="layers",
        category="data",
        config_schema={"slots": list, "edges": list},
        default_w=12,
        default_h=8,
    ))

    registry.register(BlockTypeSpec(
        type_name="stat-card",
        label="Stat Card",
        icon="hash",
        category="data",
        config_schema={"query": str, "label": str, "icon": str, "color": str},
        default_w=3,
        default_h=2,
    ))

    registry.register(BlockTypeSpec(
        type_name="chart",
        label="Chart",
        icon="bar-chart-3",
        category="data",
        config_schema={"query": str, "chart_type": str, "label": str},
        default_w=6,
        default_h=4,
    ))

    registry.register(BlockTypeSpec(
        type_name="heading",
        label="Heading",
        icon="heading",
        category="content",
        config_schema={"text": str, "level": str, "subtitle": str, "align": str},
        default_w=12,
        default_h=2,
    ))

    registry.register(BlockTypeSpec(
        type_name="kpi-progress",
        label="KPI Progress",
        icon="gauge",
        category="data",
        config_schema={
            "query": str,
            "label": str,
            "target": float,
            "unit": str,
            "icon": str,
            "color": str,
            "thresholds": dict,
        },
        default_w=4,
        default_h=2,
    ))

    registry.register(BlockTypeSpec(
        type_name="action-bar",
        label="Action Bar",
        icon="mouse-pointer-click",
        category="layout",
        config_schema={"buttons": list, "title": str, "align": str},
        default_w=12,
        default_h=1,
    ))

    registry.register(BlockTypeSpec(
        type_name="sections",
        label="Sections",
        icon="panel-top-open",
        category="data",
        config_schema={"sections": list, "orders": dict, "tones": dict, "labels": dict},
        default_w=12,
        default_h=8,
    ))

    registry.register(BlockTypeSpec(
        type_name="quick-entry",
        label="Quick Entry",
        icon="pencil-line",
        category="data",
        config_schema={"entries": list},
        default_w=12,
        default_h=2,
    ))

    registry.register(BlockTypeSpec(
        type_name="periods",
        label="Periods",
        icon="calendar-range",
        category="data",
        config_schema={"cycles": list},
        default_w=12,
        default_h=2,
    ))

    registry.register(BlockTypeSpec(
        type_name="task-list",
        label="Task List",
        icon="square-check-big",
        category="data",
        config_schema={
            "title": str,
            "item_class": str,
            "done_property": str,
            "date_property": str,
            "completed_property": str,
            "status_property": str,
            "active_status": str,
            "waiting_status": str,
            "priority_property": str,
            "priority_order": list,
            "parent_property": str,
        },
        default_w=12,
        default_h=6,
    ))

    registry.register(BlockTypeSpec(
        type_name="daily-checkin",
        label="Daily Check-in",
        icon="list-checks",
        category="data",
        config_schema={
            "title": str,
            "entry_title": str,
            "entry_class": str,
            "date_property": str,
            "item_class": str,
            "done_property": str,
            "item_flag_property": str,
            "item_order_property": str,
            "fields": list,
            "starter_items": list,
        },
        default_w=12,
        default_h=4,
    ))

    return registry


#: Module-level singleton — import this from other modules.
BLOCK_REGISTRY = _build_default_registry()
