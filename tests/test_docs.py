import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from racpolicy.cli import app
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


def test_the_example_environment_holds_no_secret_values(monkeypatch):
    # The example names the variable that holds the tenant and carries no host of its own,
    # so no real host name has to be committed. The test supplies a fake one.
    monkeypatch.setenv("RAC_DEV_TENANT", "fake.my.rubrik.com")
    config = load_environment(ROOT, "dev")
    assert config.tenant == "fake.my.rubrik.com"
    assert config.client_id_env.isupper() and config.client_secret_env.isupper()


def test_the_example_environment_has_no_host_of_its_own():
    data = read_mapping(ROOT / "environments" / "dev.yaml", POLICY_MAX_BYTES)
    assert "tenant" not in data and data["tenant_env"] == "RAC_DEV_TENANT"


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


COMMANDS = {"capture", "plan", "apply", "check"}
FLAGS = {"--env", "--root", "--yes", "--allow-delete", "--overwrite-drift"}
INVOCATION = re.compile(r"python -m racpolicy\s+(\S+)(.*)")


def command_lines():
    for path in (ROOT / "README.md", ROOT / "docs" / "walkthrough.md"):
        for line in path.read_text().splitlines():
            if "python -m racpolicy" in line:
                yield path.name, line.strip().removeprefix("$ ").replace("`", "")


def test_the_quickstart_sets_pythonpath_before_the_first_command():
    text = (ROOT / "README.md").read_text()
    block = re.search(r"```bash\n(.*?)```", text, re.DOTALL)
    assert block, "the README has no bash block"
    assert "export PYTHONPATH=src" in block.group(1).splitlines()
    lines = text.splitlines()
    export_at = lines.index("export PYTHONPATH=src")
    first_command = next(i for i, line in enumerate(lines) if "python -m racpolicy" in line)
    assert export_at < first_command


def test_documented_commands_and_flags_exist():
    found = list(command_lines())
    assert found
    for name, line in found:
        match = INVOCATION.search(line)
        assert match, f"{name}: cannot parse {line!r}"
        assert match.group(1) in COMMANDS, f"{name}: unknown command in {line!r}"
        for flag in re.findall(r"--[a-z][a-z-]*", match.group(2)):
            assert flag in FLAGS, f"{name}: unknown flag {flag} in {line!r}"


def test_every_documented_command_is_in_the_cli_help():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in COMMANDS:
        assert command in result.output


def _security_guide():
    return " ".join((ROOT / "docs" / "security-setup.md").read_text().split())


def test_the_security_guide_does_not_promise_recovery_before_the_app_token_exists():
    text = _security_guide()
    assert "recovers on the next successful run" not in text
    assert "every push" in text and "rejected" in text
    assert "do not rely on the apply workflows" in text


def test_the_security_guide_names_the_settings_the_spec_controls_depend_on():
    text = _security_guide()
    assert "Prevent self-review" in text
    assert "Send secrets to workflows from fork pull requests" in text
    assert "GITHUB_TOKEN" in text and "bypass" in text
    assert "not verified" in text or "unverified" in text


def test_the_security_guide_covers_switching_plan_and_minting_the_app_token():
    text = _security_guide()
    assert "test_plan_skips_pull_requests_from_forks" in text
    assert "commit step" in text and "persist-credentials" in text
    assert "manage the App" in text


def test_the_template_shows_every_rule_section_and_both_example_classes():
    data = read_mapping(ROOT / "templates" / "policy.yaml", POLICY_MAX_BYTES)
    policy = DesiredPolicy.model_validate(data)
    rule = policy.rule
    assert rule.definitions and rule.safe and rule.violates
    assert {example.classification.value for example in rule.examples} == {"SAFE", "VIOLATES"}
    assert len(rule.examples) <= 20


def test_the_template_warns_about_ui_generated_text_left_in_place():
    text = (ROOT / "templates" / "policy.yaml").read_text()
    assert "[USER: Confirm scope" in text and "before you deploy" in text


def test_no_sample_or_template_ships_unresolved_ui_markers():
    # The UI's generated text can contain "[USER: ...]" questions. A policy file that
    # still carries one applies an unreviewed guess to the tenant.
    marker = re.compile(r"\[USER:[^\]]*\]")
    samples = sorted((ROOT / "policies").glob("*/policy.yaml"))
    for path in [ROOT / "templates" / "policy.yaml", *samples]:
        rule = read_mapping(path, POLICY_MAX_BYTES)["rule"]
        assert not marker.search(repr(rule)), f"{path.parent.name} has an unresolved [USER: ...]"


def test_user_facing_text_does_not_call_a_setting_change_a_weakening():
    # The flag compares settings (status, enforcement, scope and so on) and never judges the
    # rule text, so it is called PROTECTION REDUCED. The design record in docs/ keeps its own
    # wording, so only the code and the pages a user reads are checked.
    word = re.compile(r"weak", re.IGNORECASE)
    pages = [ROOT / "README.md", ROOT / "docs" / "walkthrough.md"]
    paths = [*pages, ROOT / "templates" / "policy.yaml"]
    paths += sorted((ROOT / "src" / "racpolicy").glob("*.py"))
    for path in paths:
        assert not word.search(path.read_text()), f"{path.relative_to(ROOT)} still says 'weak...'"


GUIDE = ROOT / "docs" / "writing-policy-rules.md"


def test_the_rule_guide_names_every_rule_section():
    guide = GUIDE.read_text()
    for section in ("instructions", "definitions", "violates", "safe", "examples"):
        assert f"### {section.capitalize()}" in guide, section
        assert f"`{section}`" in guide, section


def test_the_rule_guide_states_the_limits_the_loader_enforces():
    guide = GUIDE.read_text()
    assert "16,000 characters per text section" in guide
    assert "at most 20 examples" in guide
    assert "1 to 2,000 characters per example" in guide
    # The numbers in the guide must be the numbers in the model.
    rule = DesiredPolicy.model_json_schema()["$defs"]["Rule"]["properties"]
    assert rule["instructions"]["maxLength"] == 16000
    assert rule["examples"]["maxItems"] == 20
    example = DesiredPolicy.model_json_schema()["$defs"]["Example"]["properties"]["content"]
    assert (example["minLength"], example["maxLength"]) == (1, 2000)


def test_the_rule_guide_example_loads_through_the_real_model():
    import yaml

    blocks = re.findall(r"```yaml\n(.*?)```", GUIDE.read_text(), re.S)
    assert blocks, "the guide has no yaml example"
    rule = yaml.safe_load(blocks[0])["rule"]
    data = read_mapping(ROOT / "templates" / "policy.yaml", POLICY_MAX_BYTES)
    data["rule"] = rule
    policy = DesiredPolicy.model_validate(data)
    assert policy.rule.definitions and policy.rule.violates and policy.rule.safe
    assert {e.classification.value for e in policy.rule.examples} == {"SAFE", "VIOLATES"}


def test_the_rule_guide_uses_the_short_classification_values():
    guide = GUIDE.read_text()
    assert "classification: VIOLATES" in guide and "classification: SAFE" in guide
    # The long proto-style names are mentioned once, as an explanation, never as a value to write.
    assert "classification: NL_POLICY" not in guide


def test_the_rule_guide_warns_about_leftover_ui_questions():
    guide = GUIDE.read_text()
    assert "[USER: confirm scope]" in guide and "before you deploy" in guide


def test_the_readme_and_template_point_at_the_rule_guide():
    assert "docs/writing-policy-rules.md" in (ROOT / "README.md").read_text()
    assert "docs/writing-policy-rules.md" in (ROOT / "templates" / "policy.yaml").read_text()


def test_every_relative_link_in_the_docs_resolves():
    link = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
    for page in DOCS:
        for target in link.findall(page.read_text()):
            if "://" in target or target.startswith("mailto:"):
                continue
            assert (page.parent / target).exists(), f"{page.name} links to missing {target}"


def test_the_docs_say_how_to_set_the_tenant():
    readme = (ROOT / "README.md").read_text()
    assert "export RAC_DEV_TENANT=" in readme
    # The quickstart must not send people to commit a host name.
    assert "Put your tenant hostname in" not in readme
    guide = (ROOT / "docs" / "security-setup.md").read_text()
    assert guide.count("`TENANT`, `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET`") >= 2
    assert "the same three names" in guide


def test_the_readme_warns_that_the_snapshot_is_not_safe_to_publish():
    readme = (ROOT / "README.md").read_text()
    assert "The snapshot is not safe to publish" in readme
    assert "fresh history" in readme and "advisory C" in readme
    # The layout line must describe the variable-based tenant, not a committed host.
    assert "tenant hostname and the names" not in readme
