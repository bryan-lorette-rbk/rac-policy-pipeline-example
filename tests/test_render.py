from racpolicy.canon import CanonScope
from racpolicy.models import DesiredPolicy, Source
from racpolicy.normalize import canon_from_api, canon_from_desired, live_from_api
from racpolicy.plan import build_plan
from racpolicy.render import diff_lines, render_plan, summary_line
from racpolicy.snapshot import Snapshot, SnapshotPolicy
from tests.helpers import api_node, policy_data

ID1 = "00000000-0000-4000-8000-000000000001"


def want(**overrides):
    return canon_from_desired(DesiredPolicy.model_validate(policy_data(**overrides)), CanonScope())


def managed(**overrides):
    node = api_node(**overrides)
    policy = canon_from_api(node)
    record = SnapshotPolicy(
        id=ID1, key="no-pii", source=Source.CUSTOM, policy=policy, baseline=policy
    )
    return Snapshot(captured_at="t", tenant="x.example.com", policies=(record,))


def test_an_empty_plan_says_so():
    plan = build_plan({}, [], None)
    assert summary_line(plan) == "no changes"
    assert "No changes" in render_plan(plan)


def test_the_summary_counts_each_action():
    live = [live_from_api(api_node(id="00000000-0000-4000-8000-000000000009", name="Stranger"))]
    plan = build_plan({"a": want(name="A"), "b": want(name="B")}, live, None)
    assert summary_line(plan) == "2 to create, 1 unmanaged"


def test_reduced_protection_prints_before_everything_else():
    snap = managed(status="ACTIVE", enforcementType="BLOCK")
    change = want(status="INACTIVE", enforcement="MONITOR", rule={"instructions": "new"})
    live = [live_from_api(api_node(status="ACTIVE", enforcementType="BLOCK"))]
    text = render_plan(build_plan({"no-pii": change}, live, snap))
    assert text.index("PROTECTION REDUCED") < text.index("RULE CHANGED")
    assert text.index("PROTECTION REDUCED") < text.index("UPDATE no-pii")
    assert "no-pii" in text.split("UPDATE no-pii")[0]


def test_every_flag_names_its_policy_and_field():
    live = [live_from_api(api_node(enforcementType="BLOCK"))]
    snap = managed(enforcementType="BLOCK")
    text = render_plan(build_plan({"no-pii": want()}, live, snap))
    assert "PROTECTION REDUCED no-pii enforcement: enforcement lowered: BLOCK -> MONITOR" in text


def test_flags_are_not_printed_twice():
    live = [live_from_api(api_node(enforcementType="BLOCK"))]
    snap = managed(enforcementType="BLOCK")
    text = render_plan(build_plan({"no-pii": want()}, live, snap))
    assert text.count("enforcement lowered") == 1


def test_rule_changes_show_removed_and_added_text_in_full():
    snap = managed()
    live = [live_from_api(api_node())]
    change = want(rule={"instructions": "Flag nothing at all."})
    text = render_plan(build_plan({"no-pii": change}, live, snap))
    assert "no-pii rule.instructions" in text
    assert "      - Flag prompts that contain personal data." in text
    assert "      + Flag nothing at all." in text


def test_a_multi_line_rule_is_shown_line_by_line():
    snap = managed()
    live = [live_from_api(api_node())]
    change = want(rule={"instructions": "line one\nline two"})
    text = render_plan(build_plan({"no-pii": change}, live, snap))
    assert "      + line one\n      + line two" in text


def test_a_create_shows_only_the_added_rule_text():
    text = render_plan(build_plan({"no-pii": want()}, [], None))
    assert "CREATE no-pii" in text
    assert "      + Flag prompts that contain personal data." in text
    assert "      - " not in text


def test_tenant_drift_is_labelled_and_names_the_flag_that_clears_it():
    snap = managed()
    live = [live_from_api(api_node(enforcementType="BLOCK"))]
    text = render_plan(build_plan({"no-pii": want()}, live, snap))
    assert "tenant drift" in text
    assert "--overwrite-drift" in text


def test_a_delete_says_what_it_does_and_names_its_flag():
    snap = managed()
    live = [live_from_api(api_node())]
    text = render_plan(build_plan({}, live, snap))
    assert "DELETE no-pii" in text
    assert "archive" in text and "--allow-delete" in text


def test_a_delete_shows_tenant_side_changes_next_to_it():
    snap = managed()
    live = [live_from_api(api_node(status="ACTIVE"))]
    text = render_plan(build_plan({}, live, snap))
    assert "changed in the tenant" in text
    assert "    status: INACTIVE -> ACTIVE" in text


def test_unmanaged_policies_are_listed_with_a_note():
    live = [live_from_api(api_node(name="Created in the UI"))]
    text = render_plan(build_plan({}, live, None))
    assert "Unmanaged" in text and "Created in the UI" in text
    assert "never modified" in text


def test_scope_ids_are_shown_with_names_when_known():
    node = {"agents": {"mode": "ONLY", "ids": ["a-1"]}, "tools": None}
    before, after = canon_from_api(api_node()), canon_from_api(api_node(scope=node))
    named = "\n".join(diff_lines(before, after, {"a-1": "Finance Assistant"}, {}))
    assert "scope.agents: all -> ONLY [Finance Assistant (a-1)]" in named
    unnamed = "\n".join(diff_lines(before, after))
    assert "scope.agents: all -> ONLY [a-1]" in unnamed


def test_diff_lines_cover_changed_fields_only():
    lines = diff_lines(want(), want(severity="LOW", status="ACTIVE"))
    joined = "\n".join(lines)
    assert "severity: HIGH -> LOW" in joined
    assert "status: INACTIVE -> ACTIVE" in joined
    assert "name" not in joined
    assert diff_lines(want(), want()) == []


def test_diff_lines_for_a_create_list_the_settings():
    joined = "\n".join(diff_lines(None, want()))
    assert "status: INACTIVE" in joined and "enforcement: MONITOR" in joined


HEADER = "changed in the tenant since last applied:"


def _nl_rule(text):
    return {
        "instructions": text,
        "definitions": None,
        "safe": None,
        "violates": None,
        "examples": [],
    }


def _live_rule(text):
    return live_from_api(api_node(naturalLanguageRule=_nl_rule(text)))


def test_a_delete_shows_tenant_side_rule_edits_under_the_header():
    snap = managed()
    plan = build_plan({}, [_live_rule("Flag nothing.")], snap)
    text = render_plan(plan)
    block = text.split("DELETE no-pii")[1].split("\n\n")[0]
    assert HEADER in block
    assert not block.rstrip().endswith(HEADER)
    assert text.index(HEADER) < text.index("- Flag prompts that contain personal data.")
    assert text.index(HEADER) < text.index("+ Flag nothing.")


def test_a_drifted_update_shows_tenant_side_rule_edits_under_the_header():
    snap = managed()
    plan = build_plan({"no-pii": want(severity="LOW")}, [_live_rule("Flag nothing.")], snap)
    text = render_plan(plan)
    assert "[both changed]" in text
    assert text.index(HEADER) < text.index("- Flag prompts that contain personal data.")
    assert text.index(HEADER) < text.index("+ Flag nothing.")


def test_rule_text_with_an_after_line_is_not_split_in_the_wrong_place():
    snap = managed(naturalLanguageRule=_nl_rule("intro\nafter:\nsecret old tail"))
    live = [_live_rule("intro\nafter:\nsecret old tail")]
    text = render_plan(build_plan({"no-pii": want(rule={"instructions": "new"})}, live, snap))
    for line in ("      - intro", "      - after:", "      - secret old tail", "      + new"):
        assert line in text
    assert "      + secret old tail" not in text


def test_a_tenant_header_is_always_followed_by_a_deeper_line():
    snap = managed()
    plans = [
        build_plan({}, [_live_rule("Flag nothing.")], snap),
        build_plan({}, [live_from_api(api_node(status="ACTIVE"))], snap),
        build_plan({"no-pii": want(severity="LOW")}, [_live_rule("Flag nothing.")], snap),
        build_plan({"no-pii": want()}, [live_from_api(api_node(enforcementType="BLOCK"))], snap),
    ]
    for plan in plans:
        lines = render_plan(plan).split("\n")
        for i, line in enumerate(lines):
            if line.strip() == HEADER:
                indent = len(line) - len(line.lstrip())
                nxt = lines[i + 1]
                assert len(nxt) - len(nxt.lstrip()) > indent


def test_a_recreate_that_reduces_protection_prints_those_flags_first():
    snap = managed(status="ACTIVE", enforcementType="BLOCK", severity="CRITICAL")
    change = want(
        status="INACTIVE", enforcement="MONITOR", severity="LOW", rule={"instructions": "x"}
    )
    text = render_plan(build_plan({"no-pii": change}, [], snap))
    assert "PROTECTION REDUCED no-pii status: turned off: ACTIVE -> INACTIVE" in text
    assert "PROTECTION REDUCED no-pii enforcement: enforcement lowered: BLOCK -> MONITOR" in text
    assert "PROTECTION REDUCED no-pii severity: severity lowered: CRITICAL -> LOW" in text
    assert "      - Flag prompts that contain personal data." in text
    assert "      + x" in text
    reduced, rule, recreate = (
        text.index(part) for part in ("PROTECTION REDUCED", "RULE CHANGED", "RECREATE no-pii")
    )
    assert reduced < rule < recreate
    assert "needs --overwrite-drift" in text


def test_a_recreate_of_an_active_blocking_policy_prints_an_escalation():
    snap = managed(status="ACTIVE", enforcementType="ASK_FALLBACK_TO_MONITOR")
    change = want(status="ACTIVE", enforcement="ASK_FALLBACK_TO_MONITOR")
    text = render_plan(build_plan({"no-pii": change}, [], snap))
    assert "ESCALATION no-pii enforcement: created ACTIVE with ASK_FALLBACK_TO_MONITOR" in text
    assert "RECREATE no-pii" in text and "needs --overwrite-drift" in text
