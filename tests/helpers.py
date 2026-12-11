"""Small builders shared by the tests."""

from pathlib import Path
from typing import Any

import yaml


def policy_data(**overrides: Any) -> dict[str, Any]:
    """A valid policy.yaml as a plain dict. Keyword arguments replace top-level fields."""
    data: dict[str, Any] = {
        "name": "No PII in prompts",
        "status": "INACTIVE",
        "enforcement": "MONITOR",
        "severity": "HIGH",
        "monitored_surfaces": ["PROMPT"],
        "enforced_surfaces": ["PROMPT"],
        "rule": {"instructions": "Flag prompts that contain personal data."},
    }
    data.update(overrides)
    return data


def write_policy(root: Path, key: str, **overrides: Any) -> Path:
    path = root / "policies" / key / "policy.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(policy_data(**overrides), sort_keys=False))
    return path


def write_env(root: Path, name: str = "dev", tenant: str = "example.my.rubrik.com") -> Path:
    path = root / "environments" / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "tenant": tenant,
        "client_id_env": "RAC_DEV_CLIENT_ID",
        "client_secret_env": "RAC_DEV_CLIENT_SECRET",
    }
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def api_node(**overrides: Any) -> dict[str, Any]:
    """A custom policy as the Graph API returns it. Matches policy_data() by default."""
    node: dict[str, Any] = {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "No PII in prompts",
        "description": None,
        "status": "INACTIVE",
        "enforcementType": "MONITOR",
        "severity": "HIGH",
        "source": "CUSTOM",
        "enforcedSurfaces": ["PROMPT"],
        "monitoredSurfaces": ["PROMPT"],
        "categories": [],
        "isAddedToAccount": True,
        "lastUpdatedAt": "2026-11-30T12:00:00Z",
        "enforcementTypeAvailability": [],
        "naturalLanguageRule": {
            "instructions": "Flag prompts that contain personal data.",
            "definitions": None,
            "safe": None,
            "violates": None,
            "examples": [],
        },
        "scope": {"agents": None, "tools": None},
    }
    node.update(overrides)
    return node
