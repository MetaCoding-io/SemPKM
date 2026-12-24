"""A model folder is public and copied into release images, so it holds only shipped seed data."""

from pathlib import Path

import pytest

MODELS = Path(__file__).resolve().parents[2] / "models"


@pytest.mark.parametrize("model", sorted(p.parent.name for p in MODELS.glob("*/manifest.yaml")))
def test_every_seed_file_is_named_in_the_manifest(model):
    manifest = (MODELS / model / "manifest.yaml").read_text()
    extra = [p.name for p in (MODELS / model / "seed").glob("*") if f"seed/{p.name}" not in manifest]
    assert not extra, f"not part of the model, keep personal data outside the repository: {extra}"
