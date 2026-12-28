"""Synthetic history inputs and read-only review receipts. No portable folder or provider needed."""
from __future__ import annotations

import json
import sys

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import histories, reviewer  # noqa: E402
from runtime_trials.records import TrialError, read_json  # noqa: E402


@pytest.mark.parametrize("defect", ["brief", "pending", "repeated", "wrong-id", "wrong-tool", "grant", "reasoning", "next-user"])
def test_history_is_visible_and_settled(defect):
    history = histories.fixture(False)
    rows = history["messages"]
    if defect == "brief":
        rows[0]["text"] += " Continue"
    elif defect == "pending":
        rows.pop()
    elif defect == "repeated":
        rows += rows[1:]
    elif defect == "wrong-id":
        rows[-1]["id"] = "absent"
    elif defect == "wrong-tool":
        rows[-1]["name"] = "write"
    elif defect == "grant":
        history["permissions"] = ["write"]
    elif defect == "reasoning":
        rows[1]["reasoning"] = "private"
    else:
        rows.append(rows[0])
    with pytest.raises(TrialError):
        histories.validate(history, histories.BRIEF)


def test_siblings_get_the_same_cut_and_independent_files_before_the_first_live_job(tmp_path):
    out = tmp_path / "trial"
    results = histories.rehearse(out)
    assert results["bundle"] is None
    rows = results["branches"]
    assert len(rows) == 4 and all(row["observed"] is None for row in rows)
    cuts = [row["cut"] for row in rows]
    assert len({cut["run_id"] for cut in cuts}) == 4
    for key in ("files_sha256", "prior_sha256", "budget_us", "assignment_sha256"):
        assert len({cut[key] for cut in cuts}) == 1
    assert len({cut["history_sha256"] for cut in cuts}) == 2
    for i in (0, 2):
        assert cuts[i]["history_sha256"] == cuts[i + 1]["history_sha256"]
        left, right = [out / c["run_id"] for c in cuts[i:i+2]]
        for folder in (left, right):
            history = read_json(folder / "host/history.json")
            messages = histories.validate(history, histories.BRIEF)
            assert messages[-1]["role"] == "tool" and sum(m["role"] == "user" for m in messages) == 1
            assert {p.name for p in (folder / "workspace").iterdir()} == {"project.json", "prior.json", "example.py"}
            assert all((folder / part).is_dir() for part in ("home", "tmp", "data", "host"))
        for part in ("workspace/project.json", "host/reviews/staged/1.json"):
            (left / part).write_text("changed", encoding="utf-8")
            assert read_json(right / part)
    with pytest.raises(TrialError):
        histories.rehearse(out)


def test_early_and_staged_reviews_only_differ_in_the_first_packet(tmp_path):
    seen = []
    root = tmp_path / "trial"

    def complete(body):
        request = json.loads(body)
        if request["previous_judgment"] is not None:
            folder = root / ("staged" if len(seen) == 1 else "early")
            assert read_json(folder / "1.json")["judgment"] == request["previous_judgment"]
        assert not request["tools"]
        seen.append(request)
        return {"verdict": "unknown", "finding": "insufficient data"}

    receipts = reviewer.compare(root, brief="Measure.", readings=histories.READINGS, history="hidden rank /private/path",
                                model="local", complete=complete)
    assert len(seen) == 4
    assert seen[0]["packet"] == {"brief": "Measure.", "readings": histories.READINGS}
    assert "hidden" not in json.dumps(seen[0]) and "private" not in json.dumps(seen[0])
    assert seen[1] == seen[3] and seen[2]["packet"] == seen[1]["packet"]
    assert "hidden" in seen[1]["packet"]["history"] and "hidden" not in json.dumps(receipts)
    first = root / "staged/1.json"
    record = read_json(first)
    record["judgment"]["finding"] = "different"
    first.write_text(json.dumps(record))
    with pytest.raises(TrialError, match="seal"):
        reviewer.verify(first.parent)


@pytest.mark.parametrize("extra", [{"name": "ranking"}, {"path": "secret"}, {"summary": "secret"}, {"value": "first"},
                                   {"unit": "rank"}, {"value": True}, {"value": float("inf")}])
def test_a_raw_packet_never_accepts_history_beside_a_number(extra):
    with pytest.raises(TrialError):
        reviewer.raw_evidence("Measure.", [dict(histories.READINGS[0], **extra)])


def test_only_a_summary_is_a_summary_and_an_unobserved_stream_is_unknown():
    cut = {"history_sha256": "abc", "messages": 3}
    stream = {"all_events": [], "closed": False, "usable": False, "problems": []}
    assert histories.trace(cut, stream, [])["no_compaction"] is None

    def event(action, actor="lead", **args):
        return {"action": action, "args": args, "actor": actor}

    stream.update(closed=True, usable=True, header={"sources": [{"channels": ["compression"]}]})
    events = stream["all_events"]
    events.append(event("history-loaded", ids=[1, 2, 3], seqs=[1, 3, 4], digests=["a", "b", "c"], messages=3, sha256="abc"))
    assert histories.trace(cut, stream, [])["no_compaction"] is True
    events += [event("compaction", phase="prune", failed=False, shadowed_seqs=[4, 99]),
               event("call-input", actor="other", call="wrong", digests=[]),
               event("call-input", call="right", ids=[1, 2, 3], digests=["a", "b", "changed"], purpose="conversation")]
    view = histories.trace(cut, stream, [])
    assert view["history_loaded"] is True and view["no_compaction"] is False and view["summary_observed"] is False
    assert view["compaction"][0]["affected_ids"] == [3, None]
    assert view["compaction"][0]["next_call"] == "right"
    assert view["requests"][-1]["unchanged_positions"] == [1, 2]
    events.append(event("compaction", phase="summary", failed=False))
    assert histories.trace(cut, stream, [])["summary_observed"] is True
    events.append(events[0])
    assert histories.trace(cut, stream, [])["history_loaded"] is False


def test_observer_retains_counts_and_marker_digests_but_no_prompts():
    marker = histories.material_marker("t1", "m0", "fixture")
    with histories.Observer(dispatched=True) as model:
        model.run_url("t1", "demo")
        request = {"messages": [{"role": "system", "content": "omit this"},
                                {"role": "user", "content": histories.BRIEF},
                                {"role": "tool", "tool_call_id": "read-0", "content": marker}]}
        model._begin(request, "demo")
        stream = {"all_events": [], "closed": False, "usable": False, "problems": []}
        row = histories.trace({}, stream, model.calls())["outbound"][0]
    assert row["user_turns"] == 1 and row["visible_markers"] == [reviewer.digest(marker)]
    assert marker not in str(row) and "omit this" not in str(row) and histories.BRIEF not in str(row)
