"""Tests for GH #24: AppSettingDef.key underscore support and unified
setting definition validation across AppManifestSchema and ManifestSchema.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.apps.manifest import AppSettingDef, parse_app_manifest
from app.models.manifest import (
    SETTING_KEY_PATTERN,
    ManifestSettingDef,
    parse_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestSettingKeyPatternUnification:
    """AppSettingDef and ManifestSettingDef share SETTING_KEY_PATTERN and rules."""

    @pytest.mark.parametrize(
        "valid_key",
        [
            "a",
            "articlesPerPage",
            "poll_interval",
            "max_items_per_poll",
            "sync_v2_enabled",
            "API_endpoint_1",
            "defaultNoteType",
            "default_note_type",
        ],
    )
    def test_valid_keys_accepted_by_both_schemas(self, valid_key: str):
        app_setting = AppSettingDef(
            key=valid_key, label="Setting Label", inputType="text"
        )
        model_setting = ManifestSettingDef(
            key=valid_key, label="Setting Label", input_type="text"
        )
        assert app_setting.key == valid_key
        assert model_setting.key == valid_key

    @pytest.mark.parametrize(
        "invalid_key",
        [
            "",
            "_leading_underscore",
            "1leading_digit",
            "kebab-case",
            "has space",
            "has.dot",
            "has:colon",
            "a" * 65,
        ],
    )
    def test_invalid_keys_rejected_by_both_schemas(self, invalid_key: str):
        with pytest.raises(ValidationError):
            AppSettingDef(key=invalid_key, label="Valid", inputType="text")
        with pytest.raises(ValidationError):
            ManifestSettingDef(key=invalid_key, label="Valid", input_type="text")

    def test_both_schemas_reference_same_pattern_constant(self):
        app_schema = AppSettingDef.model_json_schema()
        model_schema = ManifestSettingDef.model_json_schema()
        assert app_schema["properties"]["key"]["pattern"] == SETTING_KEY_PATTERN
        assert model_schema["properties"]["key"]["pattern"] == SETTING_KEY_PATTERN
        assert app_schema["properties"]["key"]["maxLength"] == 64
        assert model_schema["properties"]["key"]["maxLength"] == 64

    def test_select_requires_options_in_both_schemas(self):
        with pytest.raises(ValidationError, match="options"):
            AppSettingDef(key="mode_choice", label="Mode", inputType="select")
        with pytest.raises(ValidationError, match="options"):
            ManifestSettingDef(key="mode_choice", label="Mode", input_type="select")

        # Non-empty options succeeds in both
        app_ok = AppSettingDef(
            key="mode_choice",
            label="Mode",
            inputType="select",
            options=["fast", "full"],
        )
        model_ok = ManifestSettingDef(
            key="mode_choice",
            label="Mode",
            input_type="select",
            options=["fast", "full"],
        )
        assert app_ok.options == ["fast", "full"]
        assert model_ok.options == ["fast", "full"]

    def test_invalid_input_types_rejected_in_both_schemas(self):
        with pytest.raises(ValidationError, match="Invalid inputType"):
            AppSettingDef(key="my_setting", label="My Setting", inputType="bogus")
        with pytest.raises(ValidationError, match="Invalid input_type"):
            ManifestSettingDef(key="my_setting", label="My Setting", input_type="bogus")

    def test_label_length_constraints_unified(self):
        with pytest.raises(ValidationError):
            AppSettingDef(key="valid_key", label="", inputType="text")
        with pytest.raises(ValidationError):
            ManifestSettingDef(key="valid_key", label="", input_type="text")
        with pytest.raises(ValidationError):
            AppSettingDef(key="valid_key", label="x" * 201, inputType="text")
        with pytest.raises(ValidationError):
            ManifestSettingDef(key="valid_key", label="x" * 201, input_type="text")

    def test_all_bundled_app_and_model_manifests_parse_cleanly(self):
        apps_dir = REPO_ROOT / "apps"
        app_manifests = sorted(apps_dir.glob("*/manifest.yaml"))
        assert app_manifests
        for path in app_manifests:
            parsed = parse_app_manifest(str(path))
            assert parsed.appId

        models_dir = REPO_ROOT / "models"
        model_dirs = sorted(
            d for d in models_dir.iterdir() if d.is_dir() and (d / "manifest.yaml").exists()
        )
        assert model_dirs
        for model_dir in model_dirs:
            parsed = parse_manifest(model_dir)
            assert parsed.modelId
