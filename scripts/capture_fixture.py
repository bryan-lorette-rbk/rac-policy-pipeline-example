"""Capture raw policies from the dev tenant and write a scrubbed fixture.

The raw capture holds real tenant data and goes to .local/ (git-ignored). Only the
scrubbed copy is committed. Review the scrubbed file by hand before committing it:
the replacements you pass are the only names it knows about.

usage: python scripts/capture_fixture.py --env dev [--replace "Real Name=Fake Name" ...]
"""

import argparse
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from racpolicy.cli import open_client  # noqa: E402
from racpolicy.loader import load_environment  # noqa: E402

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def scrub_value(value: Any, replacements: dict[str, str]) -> Any:
    """Replace listed strings (longest first) and every UUID with a stable fake one."""
    ordered = sorted(replacements.items(), key=lambda item: len(item[0]), reverse=True)
    fakes: dict[str, str] = {}

    def fake_uuid(match: re.Match[str]) -> str:
        real = match.group(0).lower()
        if real not in fakes:
            fakes[real] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fixture/{len(fakes)}"))
        return fakes[real]

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            for real, fake in ordered:
                item = item.replace(real, fake)
            return UUID_RE.sub(fake_uuid, item)
        if isinstance(item, list):
            return [walk(i) for i in item]
        if isinstance(item, dict):
            return {k: walk(v) for k, v in item.items()}
        return item

    return walk(value)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", required=True)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--replace", action="append", default=[], metavar="REAL=FAKE")
    args = parser.parse_args(argv)
    replacements = dict(pair.split("=", 1) for pair in args.replace)

    config = load_environment(args.root, args.env)
    replacements.setdefault(config.tenant, "example.my.rubrik.com")
    with open_client(config) as client:
        nodes = client.list_policies()
        agents = client.execute(
            "query { agentCloudAgents(first: 100) { nodes { id name status } } }"
        )["agentCloudAgents"]["nodes"]
        tools = client.execute(
            "query { agentCloudTools(first: 100) { nodes { id name status } } }"
        )["agentCloudTools"]["nodes"]
        categories = client.list_categories()
    raw = {"policies": nodes, "agents": agents, "tools": tools, "categories": categories}

    local = args.root / ".local"
    local.mkdir(exist_ok=True)
    (local / "raw-capture.json").write_text(json.dumps(raw, indent=2, sort_keys=True))
    fixtures = args.root / "tests" / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    scrubbed = scrub_value(raw, replacements)
    (fixtures / "policies.json").write_text(json.dumps(scrubbed, indent=2, sort_keys=True) + "\n")
    print(f"raw capture: {local / 'raw-capture.json'} (not committed)")
    print(f"scrubbed fixture: {fixtures / 'policies.json'} (review it, then commit)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
