"""Tests for ManifestSchema.entailment_defaults and consolidated readers (GH #88 / tour-77)."""

import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.admin.router import _load_entailment_defaults
from app.inference.service import InferenceService
from app.models.manifest import ManifestSchema, parse_manifest

MODELS_ROOT = Path(__file__).resolve().parents[2] / "models"


class TestManifestEntailmentDefaultsSchema:
    """ManifestSchema declares and validates entailment_defaults."""

    def test_defaults_to_empty_dict_when_omitted(self):
        schema = ManifestSchema(
            modelId="test-model",
            version="1.0.0",
            name="Test Model",
            namespace="urn:sempkm:model:test-model:",
        )
        assert schema.entailment_defaults == {}

    def test_parses_valid_entailment_defaults(self):
        schema = ManifestSchema(
            modelId="test-model",
            version="1.0.0",
            name="Test Model",
            namespace="urn:sempkm:model:test-model:",
            entailment_defaults={
                "owl_inverseOf": True,
                "rdfs_subClassOf": False,
                "shacl_rules": True,
            },
        )
        assert schema.entailment_defaults == {
            "owl_inverseOf": True,
            "rdfs_subClassOf": False,
            "shacl_rules": True,
        }

    def test_invalid_boolean_value_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ManifestSchema(
                modelId="test-model",
                version="1.0.0",
                name="Test Model",
                namespace="urn:sempkm:model:test-model:",
                entailment_defaults={"owl_inverseOf": "notabool"},  # type: ignore[dict-item]
            )

    def test_unknown_entailment_key_logs_warning_without_failing(self, caplog):
        with caplog.at_level(logging.WARNING, logger="app.models.manifest"):
            schema = ManifestSchema(
                modelId="test-model",
                version="1.0.0",
                name="Test Model",
                namespace="urn:sempkm:model:test-model:",
                entailment_defaults={"future_entailment_type": True},
            )
        assert schema.entailment_defaults == {"future_entailment_type": True}
        assert any("future_entailment_type" in rec.message for rec in caplog.records)

    @pytest.mark.parametrize(
        "model_id,expected_inverse",
        [
            ("basic-pkm", True),
            ("crm", True),
            ("ppv", True),
            ("research", True),
            ("zettelkasten", True),
        ],
    )
    def test_bundled_models_with_entailment_defaults_parse(self, model_id: str, expected_inverse: bool):
        manifest = parse_manifest(MODELS_ROOT / model_id)
        assert manifest.entailment_defaults.get("owl_inverseOf") is expected_inverse
        assert manifest.entailment_defaults.get("shacl_rules") is True

    @pytest.mark.parametrize("model_id", ["business-planning", "media-scheduler", "rss-feeds"])
    def test_bundled_models_without_entailment_defaults_parse_empty(self, model_id: str):
        manifest = parse_manifest(MODELS_ROOT / model_id)
        assert manifest.entailment_defaults == {}


class TestConsolidatedEntailmentReaders:
    """Both InferenceService.get_entailment_config and admin._load_entailment_defaults use parse_manifest."""

    def test_admin_load_entailment_defaults_reads_via_resolve_model_dir(self, tmp_path: Path):
        model_dir = tmp_path / "custom-model"
        model_dir.mkdir()
        (model_dir / "manifest.yaml").write_text(
            'modelId: custom-model\n'
            'version: 1.0.0\n'
            'name: Custom\n'
            'namespace: "urn:sempkm:model:custom-model:"\n'
            'entailment_defaults:\n'
            '  owl_inverseOf: true\n'
            '  rdfs_subClassOf: true\n'
            '  shacl_rules: false\n'
        )

        with patch("app.models.paths.resolve_model_dir", return_value=model_dir):
            defaults = _load_entailment_defaults("custom-model")

        assert defaults["owl_inverseOf"] is True
        assert defaults["rdfs_subClassOf"] is True
        assert defaults["shacl_rules"] is False
        assert defaults["owl_TransitiveProperty"] is False

    def test_admin_load_entailment_defaults_falls_back_when_missing(self):
        with patch("app.models.paths.resolve_model_dir", return_value=None):
            defaults = _load_entailment_defaults("missing-model")

        assert all(v is False for v in defaults.values())
        assert "owl_inverseOf" in defaults

    def test_admin_load_entailment_defaults_falls_back_on_invalid_manifest(self, tmp_path: Path):
        model_dir = tmp_path / "broken-model"
        model_dir.mkdir()
        (model_dir / "manifest.yaml").write_text(
            'modelId: broken-model\n'
            'version: 1.0.0\n'
            'name: Broken\n'
            'namespace: "urn:sempkm:model:broken-model:"\n'
            'entailment_defaults:\n'
            '  owl_inverseOf: notabool\n'
        )

        with patch("app.models.paths.resolve_model_dir", return_value=model_dir):
            defaults = _load_entailment_defaults("broken-model")

        assert all(v is False for v in defaults.values())

    @pytest.mark.asyncio
    async def test_inference_service_get_entailment_config_uses_resolve_model_dir(self, tmp_path: Path):
        model_dir = tmp_path / "custom-model"
        model_dir.mkdir()
        (model_dir / "manifest.yaml").write_text(
            'modelId: custom-model\n'
            'version: 1.0.0\n'
            'name: Custom\n'
            'namespace: "urn:sempkm:model:custom-model:"\n'
            'entailment_defaults:\n'
            '  owl_inverseOf: false\n'
            '  rdfs_subClassOf: true\n'
            '  shacl_rules: true\n'
        )

        client = AsyncMock()
        client.query.return_value = {
            "results": {"bindings": [{"modelId": {"value": "custom-model"}}]}
        }
        event_store = AsyncMock()
        db = AsyncMock()

        service = InferenceService(client=client, db_session=db, event_store=event_store)

        with patch("app.models.paths.resolve_model_dir", return_value=model_dir):
            config = await service.get_entailment_config(user_id=None)

        assert config["owl:inverseOf"] is False
        assert config["rdfs:subClassOf"] is True
        assert config["sh:rule"] is True
        assert config["owl:TransitiveProperty"] is False
