"""Manifest schema validation for Mental Model archives.

Defines a Pydantic model for manifest.yaml files and a parser
that reads and validates manifest files from model directories.
"""

import logging
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from app.inference.entailments import MANIFEST_KEY_TO_TYPE

logger = logging.getLogger(__name__)

# Unified setting key pattern shared across Mental Model and App manifests.
# Allows camelCase (defaultNoteType) and snake_case (poll_interval) identifiers.
SETTING_KEY_PATTERN = r"^[a-zA-Z][a-zA-Z0-9_]*$"

MODEL_SETTING_INPUT_TYPES = frozenset({"toggle", "select", "text", "color"})

# Custom Element tag and component renderer constraints
CUSTOM_ELEMENT_TAG_RE = re.compile(r"^sempkm-[a-z0-9-]+$")
RENDERER_TYPE_RE = re.compile(r"^[a-z][a-z0-9-]*$")
VALID_COMPONENT_TRUST_LEVELS = frozenset({"trusted", "untrusted"})


def validate_component_subpath(
    raw: str,
    *,
    expected_exts: tuple[str, ...] | None = None,
    require_components_dir: bool = True,
) -> str:
    """Validate and normalize a relative component asset path.

    When ``require_components_dir=True`` (default for JS modules and CSS
    styles), the path must be a relative path contained inside ``components/``
    with no traversal segments, backslashes, or leading slashes.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Component path must not be empty")
    path = raw.strip()
    if "\\" in path:
        raise ValueError(f"Component path must use forward slashes, got '{raw}'")
    if path.startswith("/"):
        raise ValueError(f"Component path must be relative, got '{raw}'")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(
            f"Component path must not contain empty, '.' or '..' segments, got '{raw}'"
        )
    if require_components_dir and (len(parts) < 2 or parts[0] != "components"):
        raise ValueError(
            f"Component asset path must be inside 'components/', got '{raw}'"
        )
    if expected_exts and not any(path.endswith(ext) for ext in expected_exts):
        exts_str = ", ".join(expected_exts)
        raise ValueError(
            f"Component path '{raw}' must have extension {exts_str}"
        )
    return path


class ComponentElementDef(BaseModel):
    """Custom Element declaration inside a component JS module."""

    tag: str
    description: str = ""

    @field_validator("tag")
    @classmethod
    def validate_tag(cls, v: str) -> str:
        if not CUSTOM_ELEMENT_TAG_RE.match(v):
            raise ValueError(
                f"Custom element tag '{v}' must start with 'sempkm-' and contain "
                "only lowercase [a-z0-9-]"
            )
        return v


class ComponentModuleDef(BaseModel):
    """ES module declaration inside a Mental Model's components section."""

    path: str
    elements: list[ComponentElementDef] = Field(default_factory=list)

    @field_validator("path")
    @classmethod
    def validate_path(cls, v: str) -> str:
        return validate_component_subpath(
            v, expected_exts=(".js",), require_components_dir=True
        )


class ComponentRendererDef(BaseModel):
    """Custom renderer registration contributed by a Mental Model."""

    type: str
    template: str | None = None
    element: str | None = None

    @field_validator("type")
    @classmethod
    def validate_type(cls, v: str) -> str:
        if not RENDERER_TYPE_RE.match(v):
            raise ValueError(
                f"Renderer type '{v}' must match ^[a-z][a-z0-9-]*$"
            )
        return v

    @field_validator("element")
    @classmethod
    def validate_element(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not CUSTOM_ELEMENT_TAG_RE.match(v):
            raise ValueError(
                f"Renderer element '{v}' must start with 'sempkm-' and contain "
                "only lowercase [a-z0-9-]"
            )
        return v

    @field_validator("template")
    @classmethod
    def validate_template(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_component_subpath(
            v, expected_exts=(".html",), require_components_dir=False
        )

    @model_validator(mode="after")
    def validate_target_present(self) -> "ComponentRendererDef":
        if not self.template and not self.element:
            raise ValueError(
                "Component renderer must specify 'template' and/or 'element'"
            )
        return self


class ManifestComponents(BaseModel):
    """Optional components section in manifest.yaml for Web Components & custom renderers."""

    trust_level: Literal["trusted", "untrusted"] = "untrusted"
    modules: list[ComponentModuleDef] = Field(default_factory=list)
    styles: list[str] = Field(default_factory=list)
    renderers: list[ComponentRendererDef] = Field(default_factory=list)

    @field_validator("styles")
    @classmethod
    def validate_styles(cls, v: list[str]) -> list[str]:
        return [
            validate_component_subpath(
                s, expected_exts=(".css",), require_components_dir=True
            )
            for s in v
        ]


class ManifestSettingDef(BaseModel):
    """Setting definition contributed by a Mental Model manifest."""

    key: str = Field(
        pattern=SETTING_KEY_PATTERN, min_length=1, max_length=64
    )  # short key, e.g. "defaultNoteType" or "default_note_type" -- prefixed by modelId at service layer
    label: str = Field(min_length=1, max_length=200)
    description: str = ""
    input_type: str = "text"   # "toggle" | "select" | "text" | "color"
    options: list[str] | None = None
    default: str = ""

    @field_validator("input_type")
    @classmethod
    def validate_input_type(cls, v: str) -> str:
        if v not in MODEL_SETTING_INPUT_TYPES:
            raise ValueError(
                f"Invalid input_type: {v!r}. Must be one of {sorted(MODEL_SETTING_INPUT_TYPES)}"
            )
        return v

    @model_validator(mode="after")
    def validate_options(self) -> "ManifestSettingDef":
        if self.input_type == "select" and not self.options:
            raise ValueError("select input_type requires options list")
        return self


class ManifestIconContextDef(BaseModel):
    """Per-context icon/color/size override for a type."""

    icon: str
    color: str
    size: int | None = None


class ManifestIconDef(BaseModel):
    """Icon definition for a node type contributed by a Mental Model manifest."""

    type: str                                        # e.g. "bpkm:Note" -- expanded against manifest prefixes
    icon: str | None = None                          # fallback icon for all contexts
    color: str | None = None                         # fallback color for all contexts
    tree: ManifestIconContextDef | None = None
    graph: ManifestIconContextDef | None = None
    tab: ManifestIconContextDef | None = None
    browserVisible: bool = True                      # False hides type from browser nav/type picker


class DerivedRuleDef(BaseModel):
    """One rule of a derived property: the value to use when all conditions hold."""

    when: dict[str, str] = Field(min_length=1)   # property -> required value
    value: str


class DerivedPropertyDef(BaseModel):
    """A property the server keeps up to date from other properties of the object."""

    target_class: str
    property: str
    rules: list[DerivedRuleDef] = Field(default_factory=list)
    default: str | None = None


class ManifestEntrypoints(BaseModel):
    """Entrypoint file paths relative to model root.

    Paths support {modelId} placeholder which is resolved
    after the full manifest is parsed.
    """

    ontology: str = "ontology/{modelId}.jsonld"
    shapes: str = "shapes/{modelId}.jsonld"
    views: str = "views/{modelId}.jsonld"
    seed: str | None = "seed/{modelId}.jsonld"
    rules: str | None = None
    dashboards: str | None = None
    object_dashboards: str | None = None   # Pages shown when an object of a type is opened
    workflows: str | None = None
    templates: str | None = None
    personas: str | None = None
    docs: str | None = None   # Markdown documentation (e.g. "README.md")
    migrations: str | None = None   # Directory of versioned data migrations


class ManifestSchema(BaseModel):
    """manifest.yaml schema for Mental Model archives.

    Validates all required fields including modelId format,
    semver version, namespace pattern, and entrypoint paths.
    """

    manifest_version: str | None = Field(
        default=None,
        description="Manifest format version (e.g. '2.0'). None for v1 manifests.",
    )

    modelId: str = Field(
        ...,
        pattern=r"^[a-z][a-z0-9-]*$",
        min_length=2,
        max_length=64,
    )
    version: str = Field(
        ...,
        pattern=r"^\d+\.\d+\.\d+$",
    )
    name: str = Field(
        ...,
        min_length=1,
        max_length=200,
    )
    description: str = Field(
        default="",
        max_length=2000,
    )
    namespace: str = Field(...)
    prefixes: dict[str, str] = Field(default_factory=dict)
    entrypoints: ManifestEntrypoints = Field(default_factory=ManifestEntrypoints)
    settings: list[ManifestSettingDef] = Field(default_factory=list)
    icons: list[ManifestIconDef] = Field(default_factory=list)
    entailment_defaults: dict[str, bool] = Field(default_factory=dict)
    components: ManifestComponents | None = None
    derived_properties: list[DerivedPropertyDef] = Field(default_factory=list)

    @field_validator("entailment_defaults")
    @classmethod
    def warn_unknown_entailment_keys(cls, v: dict[str, bool]) -> dict[str, bool]:
        """Warn on unrecognized entailment_defaults keys without failing install."""
        unknown = [k for k in v if k not in MANIFEST_KEY_TO_TYPE]
        if unknown:
            logger.warning(
                "Manifest declares unrecognized entailment_defaults keys: %s",
                ", ".join(sorted(unknown)),
            )
        return v

    @field_validator("namespace")
    @classmethod
    def validate_namespace(cls, v: str, info) -> str:
        """Namespace must follow the urn:sempkm:model:{modelId}: pattern."""
        model_id = info.data.get("modelId", "")
        expected = f"urn:sempkm:model:{model_id}:"
        if v != expected:
            raise ValueError(f"namespace must be '{expected}', got '{v}'")
        return v

    @model_validator(mode="after")
    def resolve_entrypoint_placeholders(self) -> "ManifestSchema":
        """Replace {modelId} placeholders in entrypoint paths."""
        ep = self.entrypoints
        ep.ontology = ep.ontology.replace("{modelId}", self.modelId)
        ep.shapes = ep.shapes.replace("{modelId}", self.modelId)
        ep.views = ep.views.replace("{modelId}", self.modelId)
        if ep.seed is not None:
            ep.seed = ep.seed.replace("{modelId}", self.modelId)
        if ep.rules is not None:
            ep.rules = ep.rules.replace("{modelId}", self.modelId)
        if ep.dashboards is not None:
            ep.dashboards = ep.dashboards.replace("{modelId}", self.modelId)
        if ep.object_dashboards is not None:
            ep.object_dashboards = ep.object_dashboards.replace("{modelId}", self.modelId)
        if ep.workflows is not None:
            ep.workflows = ep.workflows.replace("{modelId}", self.modelId)
        if ep.templates is not None:
            ep.templates = ep.templates.replace("{modelId}", self.modelId)
        if ep.personas is not None:
            ep.personas = ep.personas.replace("{modelId}", self.modelId)
        if ep.docs is not None:
            ep.docs = ep.docs.replace("{modelId}", self.modelId)
        if ep.migrations is not None:
            ep.migrations = ep.migrations.replace("{modelId}", self.modelId)
        return self

    @field_validator("entrypoints")
    @classmethod
    def validate_templates_entrypoint(
        cls, ep: ManifestEntrypoints
    ) -> ManifestEntrypoints:
        """The templates entrypoint must be a relative path inside the archive."""
        if ep.templates is None:
            return ep
        tpl = ep.templates.strip()
        if not tpl:
            raise ValueError(
                "entrypoints.templates must not be empty when declared"
            )
        normalized = tpl.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/"):
            raise ValueError(
                "entrypoints.templates must be a relative path inside the "
                f"archive, got '{tpl}'"
            )
        ep.templates = normalized
        return ep

    @field_validator("entrypoints")
    @classmethod
    def validate_personas_entrypoint(
        cls, ep: ManifestEntrypoints
    ) -> ManifestEntrypoints:
        """The personas entrypoint must be a relative path inside the archive."""
        if ep.personas is None:
            return ep
        raw = ep.personas.strip()
        if not raw:
            raise ValueError(
                "entrypoints.personas must not be empty when declared"
            )
        normalized = raw.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/"):
            raise ValueError(
                "entrypoints.personas must be a relative path inside the "
                f"archive, got '{raw}'"
            )
        ep.personas = normalized
        return ep

    @field_validator("entrypoints")
    @classmethod
    def validate_migrations_entrypoint(
        cls, ep: ManifestEntrypoints
    ) -> ManifestEntrypoints:
        """The migrations entrypoint must be a relative directory in the archive."""
        if ep.migrations is None:
            return ep
        path = ep.migrations.strip()
        if not path:
            raise ValueError(
                "entrypoints.migrations must not be empty when declared"
            )
        normalized = path.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/"):
            raise ValueError(
                "entrypoints.migrations must be a relative path inside the "
                f"archive, got '{path}'"
            )
        ep.migrations = normalized.rstrip("/")
        return ep

    @field_validator("entrypoints")
    @classmethod
    def validate_docs_entrypoint(cls, ep: ManifestEntrypoints) -> ManifestEntrypoints:
        """The docs entrypoint must be a relative Markdown path inside the archive."""
        if ep.docs is not None:
            docs = ep.docs.strip()
            if not docs:
                raise ValueError("entrypoints.docs must not be empty when declared")
            if not docs.lower().endswith((".md", ".markdown")):
                raise ValueError(
                    f"entrypoints.docs must be a Markdown file (.md), got '{docs}'"
                )
            if docs.startswith(("/", "\\")) or ".." in docs.replace("\\", "/").split("/"):
                raise ValueError(
                    f"entrypoints.docs must be a relative path inside the archive, got '{docs}'"
                )
            ep.docs = docs
        return ep


def parse_manifest(model_dir: Path) -> ManifestSchema:
    """Parse and validate manifest.yaml from a model directory.

    Args:
        model_dir: Path to the model archive directory.

    Returns:
        Validated ManifestSchema instance.

    Raises:
        ValueError: If manifest.yaml is missing or fails validation.
    """
    manifest_path = model_dir / "manifest.yaml"
    if not manifest_path.exists():
        raise ValueError(
            f"manifest.yaml not found in model directory: {model_dir}"
        )
    try:
        with open(manifest_path) as f:
            raw = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ValueError(f"Failed to parse manifest.yaml: {e}") from e

    if raw is None:
        raise ValueError(f"manifest.yaml is empty: {manifest_path}")

    return ManifestSchema.model_validate(raw)
