from racpolicy.apply import ApplyResult, Outcome, Skipped
from racpolicy.plan import Action, PlanItem
from racpolicy.report import render_result
from racpolicy.snapshot import Snapshot

EMPTY = Snapshot(captured_at="t", tenant="x.example.com")


def result(outcomes=(), skipped=(), refreshed=0):
    return ApplyResult(EMPTY, tuple(outcomes), tuple(skipped), refreshed)


def test_nothing_applied():
    assert render_result(result()) == "Nothing was applied.\n"


def test_counts_what_was_done():
    outcomes = [
        Outcome("a", Action.CREATE, True, "created"),
        Outcome("b", Action.CREATE, True, "created"),
        Outcome("c", Action.UPDATE, True, "updated"),
    ]
    assert render_result(result(outcomes)).startswith("Applied: 2 created, 1 updated\n")


def test_failures_are_listed_with_their_message():
    outcomes = [Outcome("a", Action.UPDATE, False, "PERMISSION_DENIED: no")]
    text = render_result(result(outcomes))
    assert "FAILED a (UPDATE): PERMISSION_DENIED: no" in text
    assert "Applied" not in text


def test_skipped_items_name_the_flag_and_how_to_resolve():
    item = PlanItem("a", Action.DELETE, "p1")
    text = render_result(result(skipped=[Skipped(item, "needs --allow-delete")]))
    assert "SKIPPED a (DELETE): needs --allow-delete" in text
    assert "keep this run red" in text


def test_refreshed_baselines_are_mentioned():
    assert "Refreshed 2 snapshot baseline(s)" in render_result(result(refreshed=2))
