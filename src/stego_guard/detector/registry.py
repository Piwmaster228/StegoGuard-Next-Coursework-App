"""The repository-controlled registry and its autonomous branch mappings."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ARTIFACTS = ROOT / "artifacts" / "detectors"
REGISTRY_PATH = Path(__file__).with_name("model_registry.json")
SCHEMA_VERSION = 1


def read_registry():
    registry = json.loads(REGISTRY_PATH.read_bytes())
    if registry["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Invalid trusted model registry version")
    return registry
