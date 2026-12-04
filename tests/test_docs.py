import re
from pathlib import Path

import pytest

from racpolicy.loader import load_environment, load_policies
from racpolicy.models import DesiredPolicy, Enforcement, Status
from racpolicy.yamlio import POLICY_MAX_BYTES, read_mapping

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
PLACEHOLDER = re.compile(r"\b(TBD|TODO|FIXME|XXX)\b")


def test_the_template_is_a_valid_policy_that_is_inactive_and_monitor_only():
    data = read_mapping(ROOT / "templates" / "policy.yaml", POLICY_MAX_BYTES)
    policy = DesiredPolicy.model_validate(data)
    assert policy.status is Status.INACTIVE
    assert policy.enforcement is Enforcement.MONITOR


def test_the_samples_load_and_are_all_inactive_and_monitor_only():
    policies = load_policies(ROOT)
    assert len(policies) >= 2
    for key, policy in policies.items():
        assert policy.status is Status.INACTIVE, key
        assert policy.enforcement is Enforcement.MONITOR, key


def test_the_example_environment_holds_no_secret_values():
    # No check on the hostname: the README tells operators to put their real tenant here.
    config = load_environment(ROOT, "dev")
    assert config.client_id_env.isupper() and config.client_secret_env.isupper()


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_docs_have_no_placeholders(path):
    assert not PLACEHOLDER.search(path.read_text()), f"{path.name} has a placeholder marker"


def test_docs_do_not_contain_credentials():
    pattern = re.compile(r"client\|[0-9a-f-]{16,}|client_secret\s*[:=]\s*['\"]?[A-Za-z0-9]{20,}")
    for path in DOCS:
        assert not pattern.search(path.read_text()), f"{path.name} looks like it holds a credential"


def test_the_readme_covers_the_four_commands_and_both_safety_flags():
    text = (ROOT / "README.md").read_text()
    for needle in ("capture", "plan", "apply", "check", "--allow-delete", "--overwrite-drift"):
        assert needle in text


def test_the_readme_is_complete_and_its_code_fences_are_balanced():
    text = (ROOT / "README.md").read_text()
    assert text.count("```") % 2 == 0, "an unclosed code fence usually means a truncated file"
    assert "## Quickstart" in text and "## Maintenance" in text
    assert text.rstrip().endswith("(https://developer.rubrik.com/Rubrik-Security-Cloud-API/API-Reference/).")


def test_the_docs_say_the_sample_is_dev_only_and_import_is_not_built():
    text = (ROOT / "README.md").read_text() + (ROOT / "docs" / "walkthrough.md").read_text()
    assert "dev tenant" in text.lower() or "non-production" in text.lower()
    adopting = (ROOT / "docs" / "adopting-existing-policies.md").read_text()
    assert "import" in adopting.lower() and "not built" in adopting.lower()
