"""The packaged-GUI check's own parts that need no browser and no bundle: the scripted model, the record, the profile
preseed and the redaction of the launcher's sign-in link."""
from __future__ import annotations

import http.client
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import oso_gui_check  # noqa: E402
import oso_mock_model  # noqa: E402


def chat(port: int, messages: list, timeout: float = 10) -> tuple[int, list]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("POST", "/v1/chat/completions", json.dumps({"model": "m", "stream": True, "messages": messages}),
                 {"content-type": "application/json", "authorization": "Bearer placeholder"})
    res = conn.getresponse()
    body = res.read().decode("utf-8")
    conn.close()
    frames = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: {")]
    return res.status, frames


def text_of(frames: list) -> str:
    return "".join((c.get("delta") or {}).get("content") or "" for f in frames for c in f.get("choices", []))


@pytest.fixture
def mock(tmp_path):
    m = oso_mock_model.MockModel(log_file=tmp_path / "log.jsonl")
    yield m
    m.close()


def test_title_tool_call_then_final_with_tag(mock):
    status, frames = chat(mock.port, [{"role": "system", "content": "Write a concise title."},
                                      {"role": "user", "content": "x"}])
    assert status == 200 and text_of(frames) == oso_mock_model.TITLE_TEXT
    brief = {"role": "user", "content": "Design it. [os-optics-mock-tag:alpha]"}
    _, frames = chat(mock.port, [{"role": "system", "content": "agent"}, brief])
    calls = [c["delta"]["tool_calls"] for f in frames for c in f["choices"] if c["delta"].get("tool_calls")]
    assert calls[0][0]["function"]["name"] == "todo_write"
    assert frames[-2]["choices"][0]["finish_reason"] == "tool_calls"
    _, frames = chat(mock.port, [brief, {"role": "assistant", "content": None}, {"role": "tool", "content": "ok"}])
    assert text_of(frames).endswith("[task alpha]")
    kinds = [(r["classification"], r["tag"]) for r in mock.requests()]
    assert kinds == [("title", None), ("tool-call", "alpha"), ("final", "alpha")]
    assert all(r["authorization"] == "<redacted len 18>" for r in mock.requests())
    assert "placeholder" not in (Path(mock._log_file).read_text(encoding="utf-8"))


def test_a_later_turn_is_answered_by_its_own_markers():
    """A follow-up in the same Session: the history carries the first turn's tag, the newest user message decides."""
    history = [{"role": "user", "content": "First. [os-optics-mock-tag:alpha]"},
               {"role": "assistant", "content": "done"},
               {"role": "user", "content": "Again. [oso-gui-hold] [os-optics-mock-tag:held]"}]
    c = oso_mock_model.classify({"messages": history})
    assert (c["classification"], c["tag"], c["hold"]) == ("tool-call", "held", True)
    c = oso_mock_model.classify({"messages": [*history, {"role": "tool", "content": "ok"}]})
    assert (c["classification"], c["tag"], c["hold"]) == ("final", "held", True)


def test_hold_waits_for_release(mock):
    brief = {"role": "user", "content": "Survey. [oso-gui-hold] [os-optics-mock-tag:held]"}
    result = {}
    worker = threading.Thread(target=lambda: result.update(
        frames=chat(mock.port, [brief, {"role": "tool", "content": "ok"}], timeout=30)[1]))
    worker.start()
    deadline = time.monotonic() + 10
    while not mock.requests(classification="final", tag="held") and time.monotonic() < deadline:
        time.sleep(0.05)
    worker.join(0.5)
    assert worker.is_alive(), "the held final answer came before release"
    assert not mock.requests(classification="hold-ended")
    mock.release("held")
    worker.join(10)
    assert text_of(result["frames"]).endswith("[task held]")
    assert mock.requests(classification="hold-ended", tag="held")[0]["released"] is True


def test_fail_once_drops_one_connection(mock):
    brief = {"role": "user", "content": "Again. [oso-gui-fail-once] [os-optics-mock-tag:flaky]"}
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        chat(mock.port, [brief])
    status, frames = chat(mock.port, [brief])
    assert status == 200 and frames[-2]["choices"][0]["finish_reason"] == "tool_calls"
    answers = [r.get("answer") for r in mock.requests(tag="flaky")]
    assert answers == ["connection-dropped", None]


def test_models_route(mock):
    conn = http.client.HTTPConnection("127.0.0.1", mock.port, timeout=5)
    conn.request("GET", "/v1/models")
    doc = json.loads(conn.getresponse().read())
    assert doc["data"][0]["id"] == oso_mock_model.MODEL_ID


def test_redact_sign_in_link():
    text = "open http://127.0.0.1:5000/?token=abc.DEF-123&x=1 now"
    assert oso_gui_check.redact(text) == "open http://127.0.0.1:5000/?token=<redacted>&x=1 now"


def test_preseed_appends_to_the_web_profile(tmp_path):
    root = tmp_path / "OSO-x"
    profile = root / "data" / "dsh" / "profiles" / "web"
    profile.mkdir(parents=True)
    (root / "build-info.json").write_text("{}", encoding="utf-8")
    (profile / "cordis.patch.yml").write_text("# plugin rows\n- id: something\n  disabled: true\n", encoding="utf-8")
    app = oso_gui_check.App(root, tmp_path / "scratch")
    (tmp_path / "scratch").mkdir()
    before = app.preseed_model("http://127.0.0.1:1/v1")
    assert before["profile_patch_before"].startswith("# plugin rows")
    text = (profile / "cordis.patch.yml").read_text(encoding="utf-8")
    assert text.startswith("# plugin rows\n- id: something") and "baseURL: http://127.0.0.1:1/v1" in text
    assert text.count("- id: llm-pi-ai") == 1
    assert (root / "data" / "dsh" / ".env").read_text(encoding="utf-8") == f"{oso_gui_check.MOCK_KEY_ENV}=" \
        f"{oso_gui_check.MOCK_KEY}\n"
    with pytest.raises(oso_gui_check.CheckFailed):
        app.preseed_model("http://127.0.0.1:2/v1")  # a provider is already configured: never overwritten


def test_record_files(tmp_path):
    record = oso_gui_check.Record(tmp_path, log_screenshots=False)
    record.meta = {"bundle": "OSO-x", "build": {"version": "0.1.0"}, "notes": ["a note"]}

    def ok(step):
        step.observe("value", "seen at http://127.0.0.1:1/?token=secret")

    def bad(step):
        step.check(False, "it differed")

    record.run("one", "First", "it works", ok)
    record.run("two", "Second", "it works", bad)
    record.run("three", "Third", "it works", ok, requires=("two",))
    record.write()
    doc = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))
    assert [s["status"] for s in doc["steps"]] == ["PASS", "FAIL", "SKIP"]
    assert doc["summary"] == {"PASS": 1, "FAIL": 1, "SKIP": 1}
    markdown = (tmp_path / "gui-check.md").read_text(encoding="utf-8")
    assert "secret" not in markdown and "secret" not in json.dumps(doc)
    assert "| two: Second | FAIL |" in markdown and "a note" in markdown


def test_top_processes_names_a_few_processes_without_command_lines():
    rows = oso_gui_check.top_processes(3)
    assert isinstance(rows, list) and rows, rows
    assert len(rows) <= 4  # a header line on POSIX, at most n processes
    assert not any("--" in str(r) for r in rows)  # names only, never arguments (they may carry a token)


def test_prefs_steps_wait_for_the_viewer_to_reconnect_before_using_it():
    src = (Path(oso_gui_check.__file__)).read_text(encoding="utf-8")
    step = src[src.index("def _step_5("):src.index('frame.locator("#treebtn").click()')]
    assert "the Viewer connected and authenticated again" in step
    # the reconnect comes before the Viewer frame is read for the new look
    assert step.index("the Viewer connected and authenticated again") < step.index("wb.expect_viewer_prefs(")
    assert "force=True" not in src
