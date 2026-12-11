"""Executable form of the spec's workflow rules (section 12). If a workflow edit breaks
one of these, the change weakens the pipeline's security and should be a deliberate act."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
NAMES = {path.name for path in WORKFLOWS}
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.M)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
WRITE_ENVIRONMENTS = {"dev-apply", "dev-force"}


def load(path):
    data = yaml.safe_load(path.read_text())
    data["triggers"] = data.pop(True, data.pop("on", None))  # YAML reads a bare `on` as True
    return data


def workflow(name):
    return load(ROOT / ".github" / "workflows" / name)


def jobs(path):
    return load(path)["jobs"].items()


def steps(path):
    return [step for _, job in jobs(path) for step in job["steps"]]


def commands(name):
    """Every shell command a workflow runs, with comments and YAML structure left out."""
    return "\n".join(step.get("run", "") for step in steps(ROOT / ".github" / "workflows" / name))


def test_the_four_workflows_exist():
    assert {"plan.yml", "apply.yml", "apply-force.yml", "check.yml"} == NAMES


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_full_commit_sha(path):
    refs = USES.findall(path.read_text())
    assert refs, "a workflow with no actions is suspicious"
    for ref in refs:
        assert PINNED.match(ref), f"{path.name}: {ref} is not pinned to a commit SHA"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_script_interpolates_event_data(path):
    for step in steps(path):
        script = step.get("run", "")
        assert "${{" not in script, f"{path.name}: expression inside a run step: {script!r}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_permissions_default_to_read_only_and_never_widen_beyond_contents(path):
    data = load(path)
    assert data["permissions"] == {"contents": "read"}, "top-level permissions must be read-only"
    for name, job in data["jobs"].items():
        extra = set(job.get("permissions", {})) - {"contents"}
        assert not extra, f"{path.name}:{name} requests {extra}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_checkout_does_not_persist_credentials_unless_the_job_pushes(path):
    data = load(path)
    for name, job in data["jobs"].items():
        pushes = job.get("permissions", {}).get("contents") == "write"
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout"):
                persisted = step.get("with", {}).get("persist-credentials")
                assert persisted is pushes, f"{path.name}:{name} checkout persist-credentials"


def test_triggers_are_exactly_the_documented_ones():
    triggers = {path.name: set(load(path)["triggers"]) for path in WORKFLOWS}
    assert triggers == {
        "plan.yml": {"pull_request"},
        "apply.yml": {"push"},
        "apply-force.yml": {"workflow_dispatch"},
        "check.yml": {"schedule", "workflow_dispatch"},
    }


def test_no_workflow_uses_pull_request_target():
    assert "pull_request_target" not in "".join(p.read_text() for p in WORKFLOWS)


def test_only_the_apply_workflows_can_write_and_each_uses_its_own_environment():
    seen = {}
    for path in WORKFLOWS:
        for name, job in jobs(path):
            seen[(path.name, name)] = (job.get("environment"), job.get("permissions", {}))
    for (name, _), (environment, permissions) in seen.items():
        writes = name in ("apply.yml", "apply-force.yml")
        assert (environment in WRITE_ENVIRONMENTS) is writes, f"{name}: environment {environment}"
        assert (permissions.get("contents") == "write") is writes, f"{name}: permissions"
    assert {env for env, _ in seen.values()} == WRITE_ENVIRONMENTS | {"dev-read"}


def test_apply_runs_only_from_main_and_both_writers_share_one_concurrency_group():
    assert workflow("apply.yml")["triggers"]["push"]["branches"] == ["main"]
    writers = [workflow(name)["concurrency"] for name in ("apply.yml", "apply-force.yml")]
    assert len({item["group"] for item in writers}) == 1
    assert all(item["cancel-in-progress"] is False for item in writers)


def test_apply_force_inputs_are_booleans_only():
    inputs = workflow("apply-force.yml")["triggers"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"allow_delete", "overwrite_drift"}
    assert all(item["type"] == "boolean" for item in inputs.values())
    assert all(item["default"] is False for item in inputs.values())


def test_the_merge_triggered_apply_never_passes_the_force_flags():
    script = commands("apply.yml")
    assert "racpolicy apply" in script and "--yes" in script
    assert "--allow-delete" not in script and "--overwrite-drift" not in script


def test_apply_force_builds_its_flags_only_from_the_two_booleans():
    script = commands("apply-force.yml")
    assert script.count("--allow-delete") == 1 and script.count("--overwrite-drift") == 1
    assert '"$ALLOW_DELETE" = "true"' in script and '"$OVERWRITE_DRIFT" = "true"' in script


def test_read_only_workflows_only_run_read_only_commands():
    for name in ("plan.yml", "check.yml"):
        script = commands(name)
        assert "racpolicy apply" not in script and "racpolicy capture" not in script
        assert "git push" not in script and "git commit" not in script


def test_dependencies_install_from_the_hash_locked_file_only():
    for path in WORKFLOWS:
        text = path.read_text()
        assert "--require-hashes" in text and "requirements.lock" in text
        assert not re.search(r"pip install (?!.*--require-hashes)", text)


def test_the_snapshot_commit_runs_even_when_apply_fails_and_adds_only_state():
    for name in ("apply.yml", "apply-force.yml"):
        for _, job in jobs(ROOT / ".github/workflows" / name):
            commit = [s for s in job["steps"] if "git push" in s.get("run", "")]
            assert len(commit) == 1
            assert commit[0]["if"] == "always()"
            script = commit[0]["run"]
            assert "git add state/" in script
            assert "git add ." not in script and "git add -A" not in script
            assert "[skip ci]" in script
            assert "pull --rebase" in script


def test_the_exit_code_of_apply_is_what_makes_the_job_red():
    for name in ("apply.yml", "apply-force.yml"):
        for _, job in jobs(ROOT / ".github/workflows" / name):
            order = [s.get("id") or s.get("name") for s in job["steps"]]
            apply_step = next(s for s in job["steps"] if "racpolicy apply" in s.get("run", ""))
            assert apply_step.get("id") == "apply"
            assert "continue-on-error" not in apply_step
            final = job["steps"][-1]
            assert "steps.apply.outcome" in final.get("if", "") or final.get("if") == "always()"
            assert order.index("apply") < len(order) - 1


def test_the_snapshot_commit_stages_only_state_and_never_everything():
    for name in ("apply.yml", "apply-force.yml"):
        for _, job in jobs(ROOT / ".github/workflows" / name):
            commit = [s for s in job["steps"] if "git push" in s.get("run", "")]
            script = commit[0]["run"]
            lines = [line.strip() for line in script.splitlines()]
            adds = [line for line in lines if line.startswith("git add")]
            assert adds == ["git add state/"], f"{name}: {adds}"
            for banned in ("commit -a", "commit --all", "add --all", "add -A", "add ."):
                assert banned not in script, f"{name}: {banned}"
            assert not re.search(r"git commit.* (-a|--all)\b", script), f"{name}: commit -a"
            assert "git stage" not in script and "git -C" not in script, name


def test_apply_push_trigger_has_only_a_branch_filter():
    assert set(workflow("apply.yml")["triggers"]["push"]) == {"branches"}


def test_plan_skips_pull_requests_from_forks():
    job = workflow("plan.yml")["jobs"]["plan"]
    assert job["if"] == "github.event.pull_request.head.repo.full_name == github.repository"


def test_plan_summary_indents_the_plan_instead_of_fencing_it():
    script = next(s["run"] for s in steps(ROOT / ".github/workflows/plan.yml")
                  if "GITHUB_STEP_SUMMARY" in s.get("run", ""))
    assert r"s/\r/\\r/g" in script and "s/^/    /" in script
    block = script[script.index("{"):script.index("GITHUB_STEP_SUMMARY")]
    writers = [line.strip() for line in block.splitlines() if "plan.txt" in line]
    assert len(writers) == 1 and writers[0].startswith("sed -e "), writers
    fences = [line for line in script.splitlines() if re.search(r"`{3,}", line)]
    assert not fences, f"plan text can close a fence: {fences}"


def test_codeowners_covers_the_security_relevant_paths():
    owners = (ROOT / ".github" / "CODEOWNERS").read_text()
    for path in ("/policies/", "/state/", "/environments/", "/src/", "/.github/"):
        assert re.search(rf"^{re.escape(path)}\s+@\S+", owners, re.M), f"no owner for {path}"


def test_dependabot_covers_actions_and_pip():
    data = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text())
    assert {u["package-ecosystem"] for u in data["updates"]} == {"github-actions", "pip"}


def _checkouts(name):
    return [s for s in steps(ROOT / ".github/workflows" / name)
            if s.get("uses", "").startswith("actions/checkout")]


@pytest.mark.parametrize("name", ["apply.yml", "apply-force.yml"])
def test_writers_check_out_main_so_a_queued_run_sees_the_previous_snapshot(name):
    # The writers share one concurrency group, so the next run starts after the
    # previous run pushed its snapshot. Checking out the triggering commit instead
    # would plan from a stale snapshot and conflict on state/ during the rebase.
    checkouts = _checkouts(name)
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["ref"] == "main"
    group = workflow(name)["concurrency"]
    assert group == {"group": "policy-writes-dev", "cancel-in-progress": False}


@pytest.mark.parametrize("name", ["plan.yml", "check.yml"])
def test_read_only_workflows_keep_the_default_checkout_ref(name):
    checkouts = _checkouts(name)
    assert len(checkouts) == 1
    assert "ref" not in checkouts[0].get("with", {})
    assert "concurrency" not in workflow(name)


def test_every_cli_step_gets_the_tenant_from_the_environment_secret():
    for path in WORKFLOWS:
        racpolicy_steps = [s for s in steps(path) if "python -m racpolicy" in s.get("run", "")]
        assert racpolicy_steps, path.name
        for step in racpolicy_steps:
            env = step.get("env", {})
            assert env.get("RAC_DEV_TENANT") == "${{ secrets.TENANT }}", path.name
            # Only through env:, never spliced into the script text.
            assert "TENANT" not in step["run"].replace("RAC_DEV_TENANT", ""), path.name
