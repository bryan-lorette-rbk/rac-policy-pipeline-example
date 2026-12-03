import os
import shutil
import uuid

import pytest
import yaml
from typer.testing import CliRunner

from racpolicy.cli import app, open_client
from racpolicy.loader import load_environment, snapshot_path
from racpolicy.snapshot import load_snapshot
from tests.helpers import write_policy
from tests.integration_gate import enabled

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not enabled(os.environ),
        reason=(
            "set RAC_INTEGRATION=1 (exactly) and "
            "RAC_DEV_TENANT, RAC_DEV_CLIENT_ID, RAC_DEV_CLIENT_SECRET"
        ),
    ),
]


def test_create_drift_restore_delete(tmp_path):
    runner = CliRunner()
    name = f"racpolicy-it-{uuid.uuid4().hex[:8]}"
    environment = tmp_path / "environments" / "dev.yaml"
    environment.parent.mkdir(parents=True)
    environment.write_text(
        yaml.safe_dump(
            {
                "tenant": os.environ["RAC_DEV_TENANT"],
                "client_id_env": "RAC_DEV_CLIENT_ID",
                "client_secret_env": "RAC_DEV_CLIENT_SECRET",
            }
        )
    )
    write_policy(tmp_path, "it-policy", name=name)

    def cli(*args):
        return runner.invoke(app, [*args, "--env", "dev", "--root", str(tmp_path)])

    config = load_environment(tmp_path, "dev")
    with open_client(config) as client:
        if client.list_policies(names=[name]):
            pytest.fail(f"a policy named {name!r} already exists in the tenant; refusing to run")

    try:
        created = cli("apply", "--yes")
        assert created.exit_code == 0, created.output
        clean = cli("check")
        assert clean.exit_code == 0, clean.output

        config = load_environment(tmp_path, "dev")
        record = load_snapshot(snapshot_path(tmp_path, "dev"), config.tenant).managed()["it-policy"]
        with open_client(config) as client:
            client.update_policies([{"policyId": record.id, "severity": "LOW"}])

        drifted = cli("check")
        assert drifted.exit_code == 1, drifted.output
        assert "tenant drift" in drifted.output

        skipped = cli("apply", "--yes")
        assert skipped.exit_code == 1, skipped.output
        assert "--overwrite-drift" in skipped.output

        restored = cli("apply", "--yes", "--overwrite-drift")
        assert restored.exit_code == 0, restored.output
        settled = cli("check")
        assert settled.exit_code == 0, settled.output
    finally:
        shutil.rmtree(tmp_path / "policies" / "it-policy", ignore_errors=True)
        cleanup = cli("apply", "--yes", "--allow-delete")
        problems = []
        if cleanup.exit_code != 0:
            problems.append(f"cleanup apply exited {cleanup.exit_code}")
        try:
            with open_client(config) as client:
                leftovers = client.list_policies(names=[name], sources=["CUSTOM"])
            if leftovers:
                problems.append(f"{len(leftovers)} policy still listed after cleanup")
        except Exception as error:
            problems.append(f"the leftover lookup itself failed with {type(error).__name__}")
        if problems:
            pytest.fail(
                f"the throwaway policy {name!r} may still be live: {'; '.join(problems)}; "
                f"archive it by hand in the Rubrik UI.\ncleanup output:\n{cleanup.output}"
            )
