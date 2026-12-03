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

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (os.environ.get("RAC_INTEGRATION") and os.environ.get("RAC_DEV_TENANT")),
        reason="set RAC_INTEGRATION=1, RAC_DEV_TENANT, RAC_DEV_CLIENT_ID, RAC_DEV_CLIENT_SECRET",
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

    try:
        created = cli("apply", "--yes")
        assert created.exit_code == 0, created.output
        assert cli("check").exit_code == 0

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
        assert cli("check").exit_code == 0
    finally:
        shutil.rmtree(tmp_path / "policies" / "it-policy", ignore_errors=True)
        cli("apply", "--yes", "--allow-delete")
