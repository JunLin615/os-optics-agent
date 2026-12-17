"""agent-live on the ordinary path (#31): an ``os-optics project run`` names no Live case, so the check reads the case
the host's publication gave it from the Live page's own state (``published_cases``), never from a tool-output
document."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import oso_gui_check  # noqa: E402


def _state(atts, sessions=None, case=None):
    return {"atts": atts, "sessions": sessions if sessions is not None else {k: None for k in atts}, "caseKey": case}


def test_published_cases_reads_the_new_case_of_this_conversation():
    before = _state({"home/1": "home"}, {"home/1": None})
    after = _state({"home/1": "home", "proj-1a2b3c/1": "proj-1a2b3c", "other-9/1": "other-9"},
                   {"home/1": None, "proj-1a2b3c/1": "conv-a", "other-9/1": "conv-b"})
    assert oso_gui_check.published_cases(before, after, "conv-a") == ["proj-1a2b3c"]
    assert oso_gui_check.published_cases(before, after, "conv-b") == ["other-9"]
    # nothing new for a conversation that published nothing
    assert oso_gui_check.published_cases(before, after, "conv-c") == []
    # no change at all
    assert oso_gui_check.published_cases(before, before, "conv-a") == []


def test_published_cases_counts_each_case_once_and_keeps_the_pages_order():
    before = _state({})
    after = _state({"b/1": "b", "a/1": "a", "b/2": "b"}, {"b/1": "s", "a/1": "s", "b/2": "s"})
    assert oso_gui_check.published_cases(before, after, "s") == ["b", "a"]


def test_published_cases_without_publishers_on_the_page_takes_every_new_case():
    """A Live page that keeps no publishing conversation per attempt: every new case is a candidate (the step then
    requires exactly one, and the scope and ``live case list`` checks attribute it)."""
    before = _state({"a/1": "a"})
    after = _state({"a/1": "a", "n/1": "n"})
    assert oso_gui_check.published_cases(before, after, "conv-a") == ["n"]
    # an older page's attempt list (no case map) counts by the key's case prefix
    assert oso_gui_check.published_cases({"atts": ["a/1"]}, {"atts": ["a/1", "n/1", "n/2"]}) == ["n"]
    # a state without attempts (not the Live page) publishes nothing
    assert oso_gui_check.published_cases({}, {}, "conv-a") == []


def test_the_published_case_then_moves_the_stage_by_the_existing_rule():
    before = {"atts": {"a/1": "a"}, "sessions": {"a/1": "s"}, "caseKey": "a", "owner": "a", "snapshot": "s1",
              "stage": {"owner": "a", "snapshot": "s1", "featured": True, "inScene": True, "frames": 3}}
    after = {"atts": {"a/1": "a", "p-0f0f0f/1": "p-0f0f0f"}, "sessions": {"a/1": "s", "p-0f0f0f/1": "s"},
             "caseKey": "p-0f0f0f", "owner": "p-0f0f0f", "snapshot": "s2",
             "stage": {"owner": "p-0f0f0f", "snapshot": "s2", "featured": True, "inScene": True, "frames": 9}}
    (key,) = oso_gui_check.published_cases(before, after, "s")
    assert oso_gui_check.stage_changed(before, after, key) == []
