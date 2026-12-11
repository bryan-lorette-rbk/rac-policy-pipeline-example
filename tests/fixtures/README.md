# Fixtures

`policies.json` is a scrubbed capture from the dev tenant: policies, agents, tools, and
categories exactly as the Graph API returned them, with names and IDs replaced.

Regenerate it with `python scripts/capture_fixture.py --env dev --replace "Real Name=Fake Name"`.
Review the result by hand before committing: only the names you pass are replaced.
The raw capture goes to `.local/raw-capture.json`, which is git-ignored.
