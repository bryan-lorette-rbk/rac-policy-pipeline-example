import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "capture_fixture", Path(__file__).parent.parent / "scripts" / "capture_fixture.py"
)
capture_fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture_fixture)


def test_scrub_value_replaces_strings_everywhere_but_keeps_shape():
    replacements = {"Finance Assistant": "Agent One", "acme": "example"}
    data = {
        "name": "Finance Assistant checks",
        "scope": {"agents": {"mode": "ONLY", "ids": ["a-1"]}},
        "list": ["acme corp", 3, None, True],
    }
    assert capture_fixture.scrub_value(data, replacements) == {
        "name": "Agent One checks",
        "scope": {"agents": {"mode": "ONLY", "ids": ["a-1"]}},
        "list": ["example corp", 3, None, True],
    }


def test_replacements_apply_longest_first():
    out = capture_fixture.scrub_value("acme corp acme", {"acme": "x", "acme corp": "y"})
    assert out == "y x"


def test_uuids_are_replaced_with_stable_fakes():
    uuid = "3f2c9e1a-1111-4222-8333-444455556666"
    data = {"id": uuid, "again": uuid, "other": "9b1d7e42-1111-4222-8333-444455556666"}
    out = capture_fixture.scrub_value(data, {})
    assert out["id"] == out["again"] != uuid
    assert out["other"] != out["id"]
    assert len(out["id"]) == 36
