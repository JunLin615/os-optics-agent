"""The packaged-GUI check's own parts that need no browser and no bundle: the scripted model, the record, the profile
preseed and the redaction of the launcher's sign-in link."""
from __future__ import annotations

import http.client
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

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


def test_context_the_runtime_adds_after_a_tool_result_ends_the_turn(mock):
    """After a conversation's first design write the runtime sends the workspace instructions again (user-role
    context, for the design's working folder) between the tool result and the turn's next request (Packaged GUI run
    50165533827: roles ...atu). That request is the turn's final one: the scripted call is made once, not again."""
    args = {"description": "Run it", "command": "os-optics project run \"/w/p.json\" --out-dir results/runs/k"}
    mock.script_tool("bound", ("bash",), args)
    brief = {"role": "user", "content": "Run the second design. [os-optics-mock-tag:bound]"}
    call = {"role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]}
    context = {"role": "user", "content": "# AGENTS.md instructions for the workspace\n\nWork in the design folder."}
    _, frames = chat_with_tools(mock.port, [brief], ["bash"])
    assert tool_call_of(frames) == ("bash", args)
    _, frames = chat_with_tools(mock.port, [brief, call, {"role": "tool", "content": "done"}, context], ["bash"])
    assert text_of(frames).endswith("[task bound]")
    assert not any(c["delta"].get("tool_calls") for f in frames for c in f["choices"])
    first, final = mock.requests(tag="bound")
    assert (first["classification"], final["classification"]) == ("tool-call", "final")
    assert (final["last_role"], final["context_after_tool"], final["tool_result"]) == ("user", 1, "done")
    assert "context_after_tool" not in first
    assert len(mock.requests(tag="bound", classification="tool-call")) == 1
    # a later turn of the same conversation still gets its own tool call
    later = {"role": "user", "content": "Again. [os-optics-mock-tag:later]"}
    history = [brief, call, {"role": "tool", "content": "done"}, context, {"role": "assistant", "content": "ok"}]
    c = oso_mock_model.classify({"messages": [*history, later]})
    assert (c["classification"], c["tag"]) == ("tool-call", "later") and "context_after_tool" not in c
    # a turn whose brief has no answer yet (a dropped connection, then the user's Continue) still calls its tool
    flaky = {"role": "user", "content": "Re-check. [oso-gui-fail-once] [os-optics-mock-tag:flaky]"}
    c = oso_mock_model.classify({"messages": [*history, flaky, {"role": "user", "content": "Continue"}]})
    assert (c["classification"], c["tag"]) == ("tool-call", "flaky")


@pytest.mark.parametrize("line", [
    'Requirement: d-5923d428358a ("Run it"), solution s1; statement: {}',
    '1. d-5923d428358a "Run it": {} [idle; last activity 2026-12-24 21:16 UTC]',
])
def test_a_requirement_that_quotes_the_brief_is_no_new_brief(line):
    """The runtime names the requirement it made of the first message after the first command: no step is repeated."""
    brief = {"role": "user", "content": "Run it. [os-optics-mock-tag:bound]"}
    context = {"role": "user", "content": "OS Optics context\n" + line.format(brief["content"]) + "\nWork there."}
    history = [brief, {"role": "assistant", "content": None}, {"role": "tool", "content": "done"}, context]
    c = oso_mock_model.classify({"messages": history}, steps=lambda tag: 2)
    assert (c["classification"], c["tag"], c["step"], c["user_tags"]) == ("tool-call", "bound", 1, ["bound"])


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
    assert doc["summary"] == {"PASS": 1, "FAIL": 1, "SKIP": 1, "KNOWN": 0}
    markdown = (tmp_path / "gui-check.md").read_text(encoding="utf-8")
    assert "secret" not in markdown and "secret" not in json.dumps(doc)
    assert "| two: Second | FAIL |" in markdown and "a note" in markdown


def test_a_passing_step_keeps_its_browser_console_errors(tmp_path):
    class Context:
        def __init__(self):
            self.on = lambda event, handler: self.__dict__.setdefault(event, handler)

    record, context = oso_gui_check.Record(tmp_path, log_screenshots=False), Context()
    record.watch(context)

    def say(kind, text):
        context.console(SimpleNamespace(type=kind, text=text))

    combined = "http://127.0.0.1:1/plugins/??@deepseek-ai/a/client.js," + "@deepseek-ai/b/client.js," * 60
    stack = f"[client-store] subscriber failed: Error\n    at f ({combined}&rev=1:38:1189)\n    at last (x.js:1:2)"

    def body(step):
        for _ in range(3):
            say("error", stack)
        say("warning", "not an error")
        context.weberror(SimpleNamespace(error="Error: at http://127.0.0.1:1/?token=secret"))

    say("error", "between steps")
    record.run("one", "First", "it works", body)
    record.run("two", "Second", "it works", lambda step: None)
    record.write()
    one, two = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))["steps"]
    assert one["status"] == "PASS" and "console_errors" not in two
    (first, count), (second, _) = one["console_errors"].items()
    assert count == 3 and first.endswith("at f (http://127.0.0.1:1/plugins/??...:38:1189)\n    at last (x.js:1:2)")
    assert second.startswith("pageerror: Error") and "secret" not in second
    assert "browser console errors: 4" in (tmp_path / "gui-check.md").read_text(encoding="utf-8")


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


# ------------------------------------------------------------------------------------------- the scripted tool call

def chat_with_tools(port: int, messages: list, tools: list[str]) -> tuple[int, list]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    body = {"model": "m", "stream": True, "messages": messages,
            "tools": [{"type": "function", "function": {"name": n, "parameters": {}}} for n in tools]}
    conn.request("POST", "/v1/chat/completions", json.dumps(body), {"content-type": "application/json"})
    res = conn.getresponse()
    text = res.read().decode("utf-8")
    conn.close()
    return res.status, [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {")]


def tool_call_of(frames: list) -> tuple[str, dict]:
    calls = [c["delta"]["tool_calls"][0] for f in frames for c in f["choices"] if c["delta"].get("tool_calls")]
    name = next(c["function"]["name"] for c in calls if c["function"].get("name"))
    return name, json.loads("".join(c["function"].get("arguments") or "" for c in calls))


def test_a_scripted_turn_calls_the_first_offered_tool_and_logs_its_result(mock):
    args = {"description": "Run it", "command": "tool --flag value", "workdir": "/w"}
    mock.script_tool("shell", ("first-choice", "second-choice"), args)
    brief = {"role": "user", "content": "Go. [os-optics-mock-tag:shell]"}
    _, frames = chat_with_tools(mock.port, [brief], ["other", "second-choice"])
    assert tool_call_of(frames) == ("second-choice", args)
    result = "line\n" + "x" * (oso_mock_model.TOOL_RESULT_MAX + 50) + "\n{\"live\": {\"case\": \"c\"}}"
    _, frames = chat_with_tools(mock.port, [brief, {"role": "assistant", "content": None},
                                            {"role": "tool", "content": result}], ["second-choice"])
    assert text_of(frames).endswith("[task shell]")
    call, final = mock.requests(tag="shell")
    assert call["scripted_tool"] == "second-choice"
    assert final["tool_result"] == result[-oso_mock_model.TOOL_RESULT_MAX:]
    # another tag keeps the harmless todo call, and logs no tool result
    other = {"role": "user", "content": "Plain. [os-optics-mock-tag:plain]"}
    _, frames = chat_with_tools(mock.port, [other], ["first-choice"])
    assert tool_call_of(frames)[0] == oso_mock_model.TOOL["name"]
    chat_with_tools(mock.port, [other, {"role": "tool", "content": "ok"}], ["first-choice"])
    assert all("tool_result" not in r and "scripted_tool" not in r for r in mock.requests(tag="plain"))


def test_a_scripted_turn_calls_its_tool_once_and_the_run_folder_comes_from_the_binding(mock, tmp_path):
    """A first design write: the scripted turn calls its tool once, with no workdir (the runtime binds the
    conversation and runs the call in the design's working folder); whatever comes back, a denial included, is the
    turn's result and nothing is called again. The check finds the run folder in the runtime's binding of the
    conversation, never in a tool result."""
    args = {"description": "Run it", "command": "os-optics project run \"/w/p.json\" --out-dir results/runs/k"}
    mock.script_tool("scoped", ("bash",), args)
    brief = {"role": "user", "content": "Go. [os-optics-mock-tag:scoped]"}
    _, frames = chat_with_tools(mock.port, [brief], ["bash"])
    assert tool_call_of(frames) == ("bash", args) and "workdir" not in tool_call_of(frames)[1]
    ran = [brief, {"role": "assistant", "content": None}]
    _, frames = chat_with_tools(mock.port, ran + [{"role": "tool", "content": "done"}], ["bash"])
    assert text_of(frames).endswith("[task scoped]")
    call, final = mock.requests(tag="scoped")
    assert (call["classification"], final["classification"], final["tool_result"]) == ("tool-call", "final", "done")
    # a result that reads like the earlier scope denial is answered, not retried
    denial = ('Its working folder is /w/designs/d/main. Run every shell command with workdir "/w/designs/d/main" '
              "(or a folder below it)")
    _, frames = chat_with_tools(mock.port, ran + [{"role": "tool", "content": denial}], ["bash"])
    assert text_of(frames).endswith("[task scoped]") and not any(
        c["delta"].get("tool_calls") for f in frames for c in f["choices"])
    assert len(mock.requests(tag="scoped", classification="tool-call")) == 1
    assert mock.requests(tag="scoped")[-1]["tool_result"] == denial
    assert not any(k.startswith("scope_") for r in mock.requests(tag="scoped") for k in r)

    # the run folder: the binding the runtime recorded for the conversation (<data>/oso/designs/bindings.json)
    data, ws = tmp_path / "data", tmp_path / "gui workspace"
    folder = ws / "designs" / "second-design" / "main"
    folder.mkdir(parents=True)
    (ws / "designs" / "second-design" / "variants" / "wide").mkdir(parents=True)
    record = ws / ".os-optics" / "designs" / "d-a1b2c3d4e5f6" / "design.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"schema": "os-optics.design", "v": 1, "id": "d-a1b2c3d4e5f6",
                                  "workdir": "designs/second-design"}), encoding="utf-8")
    bindings = data.joinpath(*oso_gui_check.BINDINGS_FILE)
    bindings.parent.mkdir(parents=True)

    def bound(**sessions):
        bindings.write_text(json.dumps({"schema": "os-optics.design-bindings", "v": 1, "sessions": {
            sid: {"workspace": str(ws), "design": "d-a1b2c3d4e5f6", "origin": "auto",
                  "bound_at": "2026-12-17T00:00:00Z", **b} for sid, b in sessions.items()}}), encoding="utf-8")

    assert oso_gui_check.bound_working_folder(data, "s-a", ws) is None  # no bindings file: unbound
    bound(**{"s-a": {"dir": str(folder)}})
    assert oso_gui_check.bound_working_folder(data, "s-a", ws) == folder
    assert oso_gui_check.bound_working_folder(data, "s-b", ws) is None  # another conversation: not bound
    bound(**{"s-a": {}, "s-v": {"variant": "wide"}})  # a binding written before working folders: the registration's
    assert oso_gui_check.bound_working_folder(data, "s-a", ws) == folder
    assert oso_gui_check.bound_working_folder(data, "s-v", ws) == folder.parent / "variants" / "wide"
    bound(**{"s-a": {"dir": str(tmp_path / "elsewhere")}, "s-m": {"dir": str(ws / "designs" / "missing" / "main")}})
    (tmp_path / "elsewhere").mkdir()
    assert oso_gui_check.bound_working_folder(data, "s-a", ws) is None  # outside the workspace
    assert oso_gui_check.bound_working_folder(data, "s-m", ws) is None  # no such folder


def test_a_scripted_turn_with_none_of_its_tools_offered_says_so(mock):
    mock.script_tool("shell", ("wanted",), {"command": "x"})
    _, frames = chat_with_tools(mock.port, [{"role": "user", "content": "Go. [os-optics-mock-tag:shell]"}],
                                ["unrelated"])
    assert text_of(frames).startswith("MOCK-NO-TOOL") and not any(
        c["delta"].get("tool_calls") for f in frames for c in f["choices"])
    entry = mock.requests(tag="shell")[0]
    assert entry["scripted_tool"] is None and entry["offered_tools"] == ["unrelated"]


def test_a_scripted_turn_chooses_its_requirement_then_writes(mock):
    """The requirement-choice gate: in a workspace that already has requirements an unbound conversation runs
    read-only until its lead chooses, so a scripted turn that writes first calls the runtime's ``requirement`` tool
    (its earlier name ``design`` when that is the one offered) and then its shell call, each once, each after the
    previous result came back. User-role context the runtime adds after the choice (the workspace instructions for the
    new working folder, the switch notice) does not count as a step; the request after the shell result is the final
    one, and its log keeps every step's result."""
    choose = {"action": "continue", "requirement": "d-0123456789ab"}
    shell = {"description": "Run it", "command": "os-optics project run \"/w/p.json\" --out-dir results/runs/k"}
    mock.script_tools("chosen", [(oso_gui_check.REQUIREMENT_TOOLS, choose), (("bash",), shell)])
    assert mock.steps_of("chosen") == 2 and mock.steps_of("other") == 1
    tools = ["design", "bash"]
    brief = {"role": "user", "content": "Run the second design. [os-optics-mock-tag:chosen]"}
    answer = json.dumps({"ok": True, "action": "continue", "binding": {"requirement": "d-0123456789ab",
                                                                       "solution": "main"}})
    step = [brief, {"role": "assistant", "content": None}, {"role": "tool", "content": answer}]
    context = {"role": "user", "content": "# AGENTS.md instructions for the working folder"}
    _, frames = chat_with_tools(mock.port, [brief], tools)
    assert tool_call_of(frames) == ("design", choose)
    _, frames = chat_with_tools(mock.port, [*step, context], tools)
    assert tool_call_of(frames) == ("bash", shell)
    _, frames = chat_with_tools(mock.port, [*step, context, {"role": "assistant", "content": None},
                                            {"role": "tool", "content": "done"}, context], tools)
    assert text_of(frames).endswith("[task chosen]")
    assert not any(c["delta"].get("tool_calls") for f in frames for c in f["choices"])
    first, second, final = mock.requests(tag="chosen")
    assert [(r["classification"], r.get("step"), r.get("scripted_tool")) for r in (first, second, final)] == [
        ("tool-call", 0, "design"), ("tool-call", 1, "bash"), ("final", None, None)]
    assert (final["tool_result"], final["step_results"], final["context_after_tool"]) == ("done", [answer, "done"], 1)
    assert oso_gui_check.requirement_answer(final["step_results"][0])["binding"]["requirement"] == "d-0123456789ab"
    # the same history with one step scripted is answered after the first result (no second call)
    c = oso_mock_model.classify({"messages": [*step, context]})
    assert (c["classification"], c["context_after_tool"]) == ("final", 1)
    with pytest.raises(ValueError):
        mock.script_tools("empty", [])


def test_requirement_answer_and_session_binding(tmp_path):
    """The requirement tool's answer is its JSON document (a shell-like prefix allowed); the binding the runtime
    recorded for a conversation is read from <data>/oso/designs/bindings.json."""
    doc = {"ok": False, "action": "continue", "error": {"code": "REQUIREMENT_NOT_FOUND", "message": "no such"}}
    assert oso_gui_check.requirement_answer("note {not json} " + json.dumps(doc)) == doc
    assert oso_gui_check.requirement_answer('{"live": {"case": "c"}}') is None
    assert oso_gui_check.requirement_answer("") is None
    data = tmp_path / "data"
    assert oso_gui_check.session_binding(data, "s-a") is None
    bindings = data.joinpath(*oso_gui_check.BINDINGS_FILE)
    bindings.parent.mkdir(parents=True)
    bindings.write_text(json.dumps({"sessions": {"s-a": {"design": "d-0123456789ab", "solution": "main"},
                                                 "s-x": {"solution": "main"}}}), encoding="utf-8")
    assert oso_gui_check.session_binding(data, "s-a") == {"design": "d-0123456789ab", "solution": "main"}
    assert oso_gui_check.session_binding(data, "s-x") is None  # no requirement named: not a binding
    assert oso_gui_check.session_binding(data, None) is None


def test_tool_output_documents_finds_the_kit_lines_behind_a_prefix():
    text = ('{"summary": 1}\n[stderr]\nprefix: {"warning": {"code": "W_ONE", "message": "m"}} trailing\n'
            '{"live": {"case": "a", "attempt": 2}}\n{"live": {"case": "later"}}\n')
    docs = oso_gui_check.tool_output_documents(text)
    assert docs == {"live": {"case": "a", "attempt": 2}, "warning": {"code": "W_ONE", "message": "m"}, "error": None}
    assert oso_gui_check.tool_output_documents("no json here") == {"live": None, "warning": None, "error": None}


def test_the_check_sets_no_live_channel_for_the_app(tmp_path, monkeypatch):
    monkeypatch.setenv("OS_OPTICS_KIT_LIVE_CHANNEL", str(tmp_path / "callers-channel"))
    root = tmp_path / "OSO-x"
    root.mkdir()
    (root / "build-info.json").write_text("{}", encoding="utf-8")
    (tmp_path / "scratch").mkdir()
    app = oso_gui_check.App(root, tmp_path / "scratch")
    assert "OS_OPTICS_KIT_LIVE_CHANNEL" not in app.base_env()


# ------------------------------------------------------------------------------------------- the runtime's own brand

def fake_runtime(root: Path, package: str, files: dict) -> None:
    for rel, text in files.items():
        path = root.joinpath(*oso_gui_check.RUNTIME_SCOPE, package, *rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_runtime_strings_reads_every_language_of_a_key(tmp_path):
    fake_runtime(tmp_path, "pkg-a", {
        "src/client/locales.ts": "export const en = {\n  title: 'Share it \\'now\\'',\n  'other.title': 'Not this',\n}\n"
                                 "export const zh = {\n  'title': \"分享\",\n}\n",
        "lib/client.js": "x={title:`Built only`}"})
    assert oso_gui_check.runtime_strings(tmp_path, "pkg-a", "title") == ["Share it 'now'", "分享"]
    # no locale module: the built client code's dictionary (template literals)
    fake_runtime(tmp_path, "pkg-b", {"lib/client.js": 'a={"brand.name":`Name A`,"brand.nameX":`no`};'
                                                      'b={"brand.name":`名字`}'})
    assert oso_gui_check.runtime_strings(tmp_path, "pkg-b", "brand.name") == ["Name A", "名字"]
    with pytest.raises(oso_gui_check.CheckFailed, match="re-read"):
        oso_gui_check.runtime_strings(tmp_path, "pkg-b", "brand.missing")
    with pytest.raises(oso_gui_check.CheckFailed, match="no package"):
        oso_gui_check.runtime_strings(tmp_path, "pkg-none", "title")


def test_runtime_fish_reads_the_logo_from_source_or_built_code(tmp_path, monkeypatch):
    package, box_name, path_name = "pkg-logo", "LOGO_BOX", "LOGO_PATH"
    monkeypatch.setattr(oso_gui_check, "FISH_SOURCE", (package, box_name, path_name))
    fake_runtime(tmp_path, package, {"lib/client.js": "const LOGO_BOX={width:12.5,height:7};"
                                                      "const LOGO_PATH=`M1 2L3  4Z`;"})
    assert oso_gui_check.runtime_fish(tmp_path) == {"viewbox": [0.0, 0.0, 12.5, 7.0], "path": "M1 2L3 4Z"}
    with pytest.raises(oso_gui_check.CheckFailed):
        oso_gui_check.runtime_fish(tmp_path / "elsewhere")


def test_brand_findings_name_strings_badges_and_the_logo():
    strings = {"page": {"p k": ["Fallback Name", "备用名"]}, "badge": {"p b": ["Beta"]},
               "settings": {"s t": ["Share logs"]}}
    fish = {"viewbox": [0.0, 0.0, 12.5, 7.0], "path": "M1 2L3 4Z"}
    clean = oso_gui_check.brand_findings("Our Product\nBeta testers wanted", ["Our Product", "Beta testers wanted"],
                                         [{"viewBox": "0 0 36 36", "paths": ["M0 0L1 1Z"]}], strings, fish)
    assert clean == []
    found = oso_gui_check.brand_findings("x  备用名 \n y", ["Beta"],
                                         [{"viewBox": "0 0 12.50 7", "paths": []},
                                          {"viewBox": None, "paths": ["M1 2L3\n 4Z"]}], strings, fish)
    assert len(found) == 4 and "备用名" in found[0] and "Beta" in found[1]
    assert "viewBox" in found[2] and "path" in found[3]
    assert oso_gui_check.settings_findings("Data\nShare  logs\n", strings) == ["s t 'Share logs' in Settings -> General"]
    assert oso_gui_check.settings_findings("Data\nShare\n", strings) == []


# ------------------------------------------------------------------------------------------- Settings -> Agent presets

#: The runtime's own copy (@deepseek-ai/dsh-client-ui-agent-preset 0.3.0-rc.2 src/client/locales.ts) and the OS Optics
#: copy of os-optics-harness#154 (preset-copy.ts), in English and Chinese.
UPSTREAM_CHAT = {"en": "A conversation close to DeepSeek Chat on the web. It searches the web and reads links as "
                       "needed, and does not read or change files or run commands.",
                 "zh": "接近 DeepSeek 网页端的对话体验：按需联网搜索、阅读链接后作答。不读写文件，也不运行命令。"}
UPSTREAM_CREATOR = {"en": "Customize DSH through conversation. Let the agent write plugins that add features or UI.",
                    "zh": "用对话定制 DSH：让 Agent 编写插件，添加新功能或界面。"}
OS_OPTICS_CHAT = {"en": "A conversation that searches the web and reads links as needed. It does not read or change "
                        "files or run commands.",
                  "zh": "日常对话：按需联网搜索、阅读链接后作答。不读写文件，也不运行命令。"}
OS_OPTICS_CREATOR = {"en": "Customize OS Optics through conversation. Let the agent write plugins that add features.",
                     "zh": "用对话定制 OS Optics：让 Agent 编写插件，添加新功能或界面。"}


def test_preset_findings_name_the_runtime_and_its_vendors_web_chat_in_both_languages():
    runtime = {"dsh-client-ui-agent-preset presetChatDescription": list(UPSTREAM_CHAT.values())}
    for lang in ("en", "zh"):
        section = f"Agent presets\nChat\n{UPSTREAM_CHAT[lang]}\nCreator\n{UPSTREAM_CREATOR[lang]}"
        found = oso_gui_check.preset_findings(section, runtime, lang)
        assert any("the runtime's name DSH" in f for f in found), found
        assert any("DeepSeek Chat on the web" in f for f in found), found
        assert any("presetChatDescription" in f for f in found), found
        assert oso_gui_check.preset_wording_problems(section, UPSTREAM_CREATOR[lang], lang) == [
            f"{lang} does not name OS Optics", f"{lang}: Creator mode's card does not name OS Optics"]
        fixed = f"Agent presets\nChat\n{OS_OPTICS_CHAT[lang]}\nCreator\n{OS_OPTICS_CREATOR[lang]}"
        assert oso_gui_check.preset_findings(fixed, runtime, lang) == []
        assert oso_gui_check.preset_wording_problems(fixed, OS_OPTICS_CREATOR[lang], lang) == []
    # the skill dsh-doc is no product name; DeepSeek Harness is, however it is spaced; a roster without Creator mode
    # needs the name in the section only
    assert oso_gui_check.preset_findings("the dsh-doc skill of OS Optics", runtime, "x") == []
    assert oso_gui_check.preset_findings("Built on DeepSeek  Harness", runtime, "x") == [
        "x shows the runtime's name DeepSeek Harness ('DeepSeek Harness')"]
    assert oso_gui_check.preset_findings("Ein DSH-Plugin", runtime, "x")[0].startswith("x shows the runtime's name DSH")
    assert oso_gui_check.preset_wording_problems("OS Optics presets", None, "x") == []


def fake_plugin(root: Path, client: str | None) -> Path:
    import io
    import tarfile
    (root / "plugins").mkdir(parents=True, exist_ok=True)
    tarball = root / "plugins" / "dsh-plugin-os-optics-0.4.0.tgz"
    with tarfile.open(tarball, "w:gz") as archive:
        files = {"package/package.json": "{}"} | ({} if client is None else {"package/lib/client.js": client})
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return tarball


def test_plugin_preset_copy_reads_the_bundled_plugin(tmp_path):
    fake_plugin(tmp_path / "old", "function registerBrand() {}")
    assert oso_gui_check.plugin_preset_copy(tmp_path / "old") == {
        "plugin": "dsh-plugin-os-optics-0.4.0.tgz", "preset_copy": False, "markers": []}
    fake_plugin(tmp_path / "new", "function installPresetCopy(slots) { effect(() => {}, `os-optics: agent-preset "
                                  "copy (${slot.name})`) }")
    assert oso_gui_check.plugin_preset_copy(tmp_path / "new")["preset_copy"] is True
    fake_plugin(tmp_path / "broken", None)
    with pytest.raises(oso_gui_check.CheckFailed, match="lib/client.js"):
        oso_gui_check.plugin_preset_copy(tmp_path / "broken")
    with pytest.raises(oso_gui_check.CheckFailed, match="not one"):
        oso_gui_check.plugin_preset_copy(tmp_path / "none")


def test_a_known_failure_is_labelled_and_not_counted(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    record = oso_gui_check.Record(tmp_path, log_screenshots=False)
    record.meta = {"bundle": "OSO-x", "build": {"version": "0.1.0"}}
    record.run("agent-presets", "Presets", "OS Optics wording",
               lambda s: (s.known_failure("en shows DSH", "harness#8"), s.known_failure("en shows DSH", "harness#8")))
    record.run("later", "Later", "it works", lambda s: None, requires=("agent-presets",))
    record.run("both", "Both", "a real failure wins",
               lambda s: (s.known_failure("zh shows DSH", "harness#8"), s.check(False, "it broke")))
    record.write()
    doc = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))
    assert [s["status"] for s in doc["steps"]] == ["KNOWN", "SKIP", "FAIL"]
    assert doc["summary"] == {"PASS": 0, "FAIL": 1, "SKIP": 1, "KNOWN": 1}
    assert doc["steps"][0]["observed"]["known_failure"] == {"issue": "harness#8", "findings": ["en shows DSH"]}
    markdown = (tmp_path / "gui-check.md").read_text(encoding="utf-8")
    assert "## Known failures" in markdown and "- agent-presets: harness#8: en shows DSH" in markdown
    out = capsys.readouterr().out
    # the title's comma is escaped, else GitHub ends the title there (os-optics-agent#118)
    assert "::warning title=Packaged-GUI check agent-presets (known failure%2C not counted)::harness#8" in out
    step = oso_gui_check._Step(record, {"observed": {}, "screenshots": []})
    step.known_failure("a", "issue-1")
    with pytest.raises(ValueError):
        step.known_failure("b", "issue-2")


def test_an_annotation_escapes_its_title_and_message():
    line = oso_gui_check.annotation("warning", "a, b: c 100%", "x\ny, 5%: z")
    assert line == "::warning title=a%2C b%3A c 100%25::x%0Ay, 5%25: z"


def test_stale_preset_copy_markers_are_warned_about():
    """os-optics-agent#118: a plugin without the markers whose page already shows the fixed wording means the markers
    are stale; a plugin with them, or a page that still shows the runtime's naming, gets no such warning."""
    old = {"plugin": "dsh-plugin-os-optics-0.5.0.tgz", "preset_copy": False, "markers": []}
    warning = oso_gui_check.stale_marker_warning(old, 0)
    assert warning and "dsh-plugin-os-optics-0.5.0.tgz" in warning and "PRESET_COPY_MARKERS" in warning
    assert "JunLin615/os-optics-harness#8" in warning
    assert oso_gui_check.stale_marker_warning(old, 2) is None
    assert oso_gui_check.stale_marker_warning(old | {"preset_copy": True, "markers": ["installPresetCopy"]}, 0) is None


def test_agent_presets_labels_are_the_runtimes_nav_label():
    assert oso_gui_check.LABELS["en"]["agent_presets"] == "Agent presets"
    assert oso_gui_check.LABELS["zh"]["agent_presets"] == "Agent 预设"


# ------------------------------------------------------------------------------------------- looks and the stage

def test_look_problems_follow_the_appearance_both_ways():
    light, dark = "rgb(250, 250, 250)", "rgb(20, 20, 24)"
    assert oso_gui_check.look_problems("light", light, 240, host_dark=False) == []
    assert oso_gui_check.look_problems("dark", dark, 30, host_dark=True) == []
    # a dark surface in Light, light pixels in Dark, a host document that did not switch, no colour
    assert len(oso_gui_check.look_problems("light", dark, 240, host_dark=False)) == 1
    assert len(oso_gui_check.look_problems("dark", dark, 240, host_dark=True)) == 1
    assert len(oso_gui_check.look_problems("dark", dark, 30, host_dark=False)) == 1
    assert len(oso_gui_check.look_problems("light", None, None, host_dark=False)) == 2
    assert oso_gui_check.luminance("rgb(255, 255, 255)") == pytest.approx(1)
    assert oso_gui_check.luminance("rgba(0, 0, 0, 0.5)") == 0 and oso_gui_check.luminance("red") is None


def test_far_quarter_is_the_part_a_half_drawn_frame_leaves_blank():
    box = {"x": 700, "y": 50, "width": 600, "height": 800}
    assert oso_gui_check.far_quarter(box) == {"x": 1000, "y": 450, "width": 300, "height": 400}


def _live_state(case, snapshot, atts):
    """A LIVE_STATE_JS state whose renderer draws the featured bench of ``case`` (invented keys)."""
    return {"atts": atts, "caseKey": case, "owner": case, "snapshot": snapshot,
            "stage": {"owner": case, "snapshot": snapshot, "featured": True, "inScene": True, "curtainHeld": False,
                      "noGL": False, "frames": 10}}


def test_stage_changed_rests_on_page_and_renderer_state_of_the_agents_case():
    before = _live_state("a", "s1", {"a/1": "a"})
    after = _live_state("b", "s2", {"a/1": "a", "b/1": "b"})
    assert oso_gui_check.agent_runs(before, after, "b") == ["b/1"]
    assert oso_gui_check.stage_changed(before, after, "b") == []
    assert oso_gui_check.stage_changed(before, after, "b", frames_later=11) == []
    # nothing happened: no run, the same case on stage (pixels play no part: the stage animates)
    assert len(oso_gui_check.stage_changed(before, before, "b")) == 3
    # an unrelated case switch, or a new run of another case, does not count for the agent's case
    other = _live_state("c", "s3", {"a/1": "a", "c/1": "c"})
    assert len(oso_gui_check.stage_changed(before, other, "b")) == 3
    # the agent's run known and featured, but the renderer still draws the old bench / is curtained / has no WebGL
    assert any("draws 'a'" in p for p in oso_gui_check.stage_changed(before, after | {
        "stage": after["stage"] | {"owner": "a", "featured": False}}, "b"))
    assert oso_gui_check.stage_changed(before, after | {"stage": after["stage"] | {"inScene": False}}, "b") == [
        "the featured bench is not in the 3D scene"]
    assert oso_gui_check.stage_changed(before, after | {"stage": after["stage"] | {"curtainHeld": True}}, "b") == [
        "the stage is still curtained"]
    assert len(oso_gui_check.stage_changed(before, after | {"stage": after["stage"] | {"noGL": True}}, "b")) == 1
    assert len(oso_gui_check.stage_changed(before, after, "b", frames_later=10)) == 1   # no frame drawn since
    # the same snapshot as before is not the agent's bench; a state without the stage fields (a renamed page) fails
    assert len(oso_gui_check.stage_changed(before, after | {"snapshot": "s1"}, "b")) == 1
    assert len(oso_gui_check.stage_changed(before, {k: v for k, v in after.items() if k != "stage"}, "b")) == 1
    # an attempt list (no case map) counts by the case's key prefix
    assert oso_gui_check.agent_runs({"atts": ["a/1"]}, {"atts": ["a/1", "b/1", "bb/1"]}, "b") == ["b/1"]


# ------------------------------------------------------------------------------------------- the activity chart

def _parts(layout, expanded, chart_w, status_w=None, button_w=60):
    """A VIEWER_PARTS_JS state (invented sizes)."""
    box = lambda w: {"w": w, "h": 40 if w else 0, "hidden": False}  # noqa: E731
    return {"layout": layout, "diagExpanded": expanded, "activityChart": box(chart_w),
            "status": box(chart_w if status_w is None else status_w),
            "diagButton": None if button_w is None else box(button_w)}


def test_activity_chart_follows_the_live_pages_layout():
    problems = oso_gui_check.activity_chart_problems
    # presentation (or a Kit without layouts): the deck is always shown, no user action involved
    assert problems(_parts("presentation", None, 300, button_w=None), None) == []
    assert problems(_parts(None, None, 300, button_w=None), None) == []
    assert len(problems(_parts("presentation", None, 0, button_w=None), None)) == 1
    # workspace: collapsed as the page comes, and the user's control opens the drawer with the chart
    closed, opened = _parts("workspace", "false", 0), _parts("workspace", "true", 300)
    assert problems(closed, opened) == []
    # a chart already shown (the drawer open by default), no control, never opened, or opened without a chart
    assert len(problems(_parts("workspace", "true", 300), opened)) == 1
    assert len(problems(_parts("workspace", "false", 0, status_w=500), opened)) == 1
    assert len(problems(_parts("workspace", "false", 0, button_w=None), opened)) == 1
    assert len(problems(closed, None)) == 1
    assert len(problems(closed, _parts("workspace", "true", 0))) == 1
    assert len(problems(closed, _parts("workspace", "false", 300))) == 1
    # the presentation rule does not pass a workspace page whose drawer was left open
    assert problems(_parts("workspace", "true", 300), None) != []


# ------------------------------------------------------------------------------------------- the round's contracts

def test_a_progress_turn_writes_its_update_in_the_same_reply_as_its_tool_call(mock):
    section = {"role": "system", "content": f"Persona.\n\n{oso_mock_model.PROGRESS_SECTION_START} so they can follow."}
    brief = {"role": "user", "content": "Go. [oso-gui-progress] [os-optics-mock-tag:prog]"}
    _, frames = chat_with_tools(mock.port, [section, brief], ["bash", "team_task_list", "team_task_create"])
    assert text_of(frames) == oso_mock_model.progress_text("prog")
    assert tool_call_of(frames)[0] == oso_mock_model.TOOL["name"]
    assert frames[-2]["choices"][0]["finish_reason"] == "tool_calls"
    # the update comes before the tool call
    kinds = [("text" if c["delta"].get("content") else "call") for f in frames for c in f["choices"]
             if c["delta"].get("content") or c["delta"].get("tool_calls")]
    assert kinds[0] == "text" and "call" in kinds
    entry = mock.requests(tag="prog")[0]
    assert entry["progress"] is True and entry["progress_section"] is True
    assert entry["team_tools"] == ["team_task_create", "team_task_list"]
    # a scripted shell turn can carry the update too; a plain turn has none, and no team tools when none are offered
    mock.script_tool("progshell", ("bash",), {"command": "true"})
    _, frames = chat_with_tools(mock.port, [{"role": "user", "content": "[oso-gui-progress] "
                                             "[os-optics-mock-tag:progshell]"}], ["bash"])
    assert text_of(frames) == oso_mock_model.progress_text("progshell") and tool_call_of(frames)[0] == "bash"
    _, frames = chat_with_tools(mock.port, [{"role": "user", "content": "[os-optics-mock-tag:plain]"}], ["bash"])
    assert text_of(frames) == ""
    plain = mock.requests(tag="plain")[0]
    assert plain["progress"] is False and plain["progress_section"] is False and plain["team_tools"] == []


def _scoped(state, session="session-a", own=(), featured=None, met="\u2014"):
    return {"scope": {"session": session, "lineage": [], "own": list(own), "state": state}, "caseKey": featured,
            "met": met, "cases": ["project", "agent-live"]}


def test_scope_problems_read_the_live_pages_per_conversation_scope():
    problems = oso_gui_check.scope_problems
    assert problems(_scoped("waiting"), "session-a", "waiting") == []
    assert problems(_scoped("own", own=["agent-live"], featured="agent-live", met="3/3"), "session-a", "own",
                    "agent-live") == []
    # a new conversation that already shows another conversation's case or count, or is scoped to someone else
    assert len(problems(_scoped("waiting", featured="agent-live"), "session-a", "waiting")) == 1
    assert len(problems(_scoped("waiting", met="3/3"), "session-a", "waiting")) == 1
    assert len(problems(_scoped("waiting", own=["x"]), "session-a", "waiting")) == 1
    assert len(problems(_scoped("waiting", session="session-b"), "session-a", "waiting")) == 1
    assert len(problems(_scoped("own", own=["x"], featured="x", met="1/1"), "session-a", "waiting")) == 4
    # its own case: listed, featured, counted; another conversation's case is never featured as its own
    assert len(problems(_scoped("own", own=["b"], featured="a", met="3/3"), "session-a", "own", "b",
                        others=("a",))) == 2
    assert len(problems(_scoped("own", own=["a"], featured="a", met="\u2014"), "session-a", "own", "a")) == 1
    assert len(problems(_scoped("reference", own=["a"], featured="a", met="1/2"), "session-a", "own", "a")) == 1
    # a Kit without scope, or no Live page, never passes
    assert problems({"caseKey": None, "met": "\u2014"}, "session-a", "waiting")[0].startswith("the Live page has no")
    assert problems(None, "session-a", "waiting") == ["no Live page state"]


def test_case_sessions_reads_live_case_list():
    doc = {"cases": [{"case_key": "a", "sessions": ["session-1"]}, {"case_key": "b"}, "junk"]}
    assert oso_gui_check.case_sessions(doc, "a") == ["session-1"]
    assert oso_gui_check.case_sessions(doc, "b") is None
    assert oso_gui_check.case_sessions(doc, "c") is None
    assert oso_gui_check.case_sessions({"error": "exit 2"}, "a") is None


DUMP = """# == @deepseek-ai/dsh-base
- id: session
  name: '@deepseek-ai/dsh-session-store'
# == @deepseek-ai/dsh-base, patched by @os-optics/dsh-plugin-os-optics
- id: subagent
  name: '@deepseek-ai/dsh-subagent'
  config:
    maxDepth: 3
# == @deepseek-ai/dsh-base
- id: agent-team
  name: '@deepseek-ai/dsh-agent-team'
  config:
    maxTasks: 256
# == @deepseek-ai/dsh-base, patched by @deepseek-ai/dsh-web-app, @os-optics/dsh-plugin-os-optics
- id: agent-loop
  name: '@deepseek-ai/dsh-agent-loop'
  config:
    maxParallelToolCalls: 16
"""
TUNING = {("subagent", "maxDepth"): 3, ("agent-loop", "maxParallelToolCalls"): 16}
PLUGIN = "@os-optics/dsh-plugin-os-optics"


def test_policy_problems_want_the_product_defaults_from_the_plugin_bundle_layer():
    rows = oso_gui_check.dump_rows(DUMP)
    assert rows["subagent"]["layers"] == "@deepseek-ai/dsh-base, patched by @os-optics/dsh-plugin-os-optics"
    assert rows["agent-team"]["body"][-1] == "    maxTasks: 256"
    assert oso_gui_check.policy_problems(DUMP, TUNING, PLUGIN) == []
    # the runtime's own default (no plugin row), another value, an overlay or the profile on top, a missing row
    unpatched = DUMP.replace("dsh-base, patched by @os-optics/dsh-plugin-os-optics\n- id: subagent",
                             "dsh-base\n- id: subagent").replace("    maxDepth: 3\n", "")
    assert len(oso_gui_check.policy_problems(unpatched, TUNING, PLUGIN)) == 2
    assert len(oso_gui_check.policy_problems(DUMP.replace("maxDepth: 3", "maxDepth: 1"), TUNING, PLUGIN)) == 1
    overlaid = DUMP.replace("@deepseek-ai/dsh-web-app, @os-optics/dsh-plugin-os-optics",
                            "@deepseek-ai/dsh-web-app, @os-optics/dsh-plugin-os-optics, /app/composition/team.patch.yml")
    assert any("team.patch.yml" in p for p in oso_gui_check.policy_problems(overlaid, TUNING, PLUGIN))
    windows = DUMP.replace("patched by @os-optics/dsh-plugin-os-optics\n- id: subagent",
                           "patched by @os-optics/dsh-plugin-os-optics, C:\\data\\cordis.patch.yml\n- id: subagent")
    assert len(oso_gui_check.policy_problems(windows, TUNING, PLUGIN)) == 1
    assert oso_gui_check.policy_problems("# == x\n- id: other\n", TUNING, PLUGIN) == [
        "the composed runtime has no 'subagent' row", "the composed runtime has no 'agent-loop' row"]


def test_progress_problems_want_the_update_above_the_final_answer():
    update, final = "MOCK-PROGRESS [update p]: next.", "[task p]"
    assert oso_gui_check.progress_problems(f"brief\n{update}\nCompleted\nanswer {final}", update, final) == []
    assert oso_gui_check.progress_problems(f"brief\nanswer {final}", update, final) == [
        "the progress update is not shown"]
    assert oso_gui_check.progress_problems(f"answer {final}\n{update}", update, final) == [
        "the progress update is not above the final answer"]
    assert len(oso_gui_check.progress_problems("", update, final)) == 2


class _Gone:
    """A locator of an element the page does not have; clicking anything is a test failure."""

    def __init__(self, clicks: list) -> None:
        self.clicks = clicks
        self.first = self

    def count(self) -> int:
        return 0

    def is_visible(self) -> bool:
        return False

    def click(self, *a, **k) -> None:
        self.clicks.append("click")


class _ConversationPage:
    """A page that shows the runtime's own conversation, never the workbench."""

    def __init__(self) -> None:
        self.clicks: list = []

    def locator(self, selector: str):
        return _Gone(self.clicks)

    def get_by_role(self, *a, **k):
        return _Gone(self.clicks)


def test_the_workbench_is_expected_strictly_never_reached_through_a_sidebar_entry(monkeypatch):
    monkeypatch.setattr(oso_gui_check, "TIME_SCALE", 1.0)
    page = _ConversationPage()
    w = oso_gui_check.Workbench(page, "http://127.0.0.1:1")
    with pytest.raises(oso_gui_check.CheckFailed, match="landed on the runtime's own conversation page"):
        w.expect_workbench(0.3)
    with pytest.raises(oso_gui_check.CheckFailed, match="landed on the runtime's own conversation page"):
        w.expect_session("session-x", 0.3, "after a click")
    assert page.clicks == []
    assert not hasattr(oso_gui_check.Workbench, "show_workbench")


def test_in_language_tells_chinese_from_english_ui_text():
    """The bounded waits for a re-render after a language switch (the Start view, the model menu's Agent teamwork
    row) wait for text in the page's language: Chinese has CJK ideographs, English none."""
    assert oso_gui_check.in_language("智能体团队协作\n开启", "zh")
    assert not oso_gui_check.in_language("智能体团队协作\n开启", "en")
    assert oso_gui_check.in_language("Agent teamwork\nOn", "en")
    assert not oso_gui_check.in_language("Welcome to OS Optics", "zh")


# ------------------------------------------------------------------------------------- step timings (#121)

def test_a_step_records_its_waits_pace_and_time(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(oso_gui_check, "WAIT_KEPT_S", 0.0)
    record = oso_gui_check.Record(tmp_path, log_screenshots=False)
    record.meta = {"bundle": "OSO-x", "build": {"version": "0.1.0"}}

    def body(step):
        oso_gui_check.wait_until(lambda: True, "a quick condition", 1)
        oso_gui_check.wait_until(lambda: False, "a condition that never holds", 0.05, interval=0.01)

    record.run("slow", "Slow", "it works", body)
    record.write()
    (entry,) = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))["steps"]
    assert entry["status"] == "FAIL" and entry["seconds"] >= 0.05
    failed = [w for w in entry["waits"] if not w["ok"]]
    assert [w["what"] for w in failed] == ["a condition that never holds"]
    assert any(w["ok"] and w["what"] == "a quick condition" for w in entry["waits"])
    assert entry["pace"]["start"]["cpu_ms"] > 0 and entry["pace"]["end"]["cpu_ms"] > 0
    doc = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))
    assert doc["pace_baseline"] == entry["pace"]["start"]
    out = capsys.readouterr().out
    assert "[gui] timing slow: " in out and "a condition that never holds" in out and "(timed out)" in out
    assert "[gui] FAIL slow (" in out
    markdown = (tmp_path / "gui-check.md").read_text(encoding="utf-8")
    assert "| Step | Status | Seconds |" in markdown and "## Time of the failed steps" in markdown
    assert not oso_gui_check._STEP_WAITS  # no wait outside a step is recorded


def test_waits_kept_are_the_failed_and_the_longest(monkeypatch):
    waits: list = []
    monkeypatch.setattr(oso_gui_check, "_STEP_WAITS", [waits])
    monkeypatch.setattr(oso_gui_check, "WAITS_KEPT", 3)
    oso_gui_check._note_wait("short", 0.2, 30, True)  # under WAIT_KEPT_S: not kept
    for i, s in enumerate((5.0, 2.0, 9.0)):
        oso_gui_check._note_wait(f"w{i}", s, 30, True)
    oso_gui_check._note_wait("timed out", 30.0, 30, False)
    assert sorted(w["what"] for w in waits) == ["timed out", "w0", "w2"]


def test_a_wait_whose_condition_itself_took_long_says_so():
    def slow():
        time.sleep(1.2)
        return False
    with pytest.raises(oso_gui_check.CheckFailed) as caught:
        oso_gui_check.wait_until(slow, "a slow lookup", 0.01, interval=0.01)
    assert "timed out after 0 s (it took 1 s) waiting for a slow lookup" in str(caught.value)


def test_pace_ratio_compares_with_the_first_sample():
    assert oso_gui_check.pace_ratio({"cpu_ms": 30}, {"cpu_ms": 10}) == 3.0
    assert oso_gui_check.pace_ratio(None, {"cpu_ms": 10}) is None
    pace = oso_gui_check.runner_pace()
    assert pace["cpu_ms"] > 0 and "frame_ms" not in pace


def test_a_viewer_reload_within_a_step_is_recorded(tmp_path, capsys):
    record = oso_gui_check.Record(tmp_path, log_screenshots=False)
    keys = iter([1, 2, 2, 2, None, 1, 1, None])
    record.frame_key = lambda: next(keys)
    for sid in ("one", "two", "opens", "closes"):
        record.run(sid, sid, "it works", lambda step: None)
    record.write()
    one, *others = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))["steps"]
    assert one["viewer_frame_key"] == {"start": 1, "end": 2}
    assert not any("viewer_frame_key" in s for s in others)  # no page to ask is no reload
    assert "the Viewer iframe was recreated during one (frameKey 1 -> 2)" in capsys.readouterr().out
    assert "the Viewer iframe was recreated (frameKey 1 -> 2)" in (tmp_path / "gui-check.md").read_text(encoding="utf-8")


def test_console_errors_are_listed_in_the_report_with_their_frames(tmp_path, capsys):
    class Context:
        def __init__(self):
            self.on = lambda event, handler: self.__dict__.setdefault(event, handler)

    record, context = oso_gui_check.Record(tmp_path, log_screenshots=False), Context()
    record.watch(context)
    stack = ("[client-store] subscriber failed: Error: Minified React error #185\n"
             "    at getRootForUpdatedFiber (http://127.0.0.1:1/plugins/x/client.react-dom-client.js?rev=a6533ea91c00:29:48340)\n"
             "    at forceStoreRerender (http://127.0.0.1:1/plugins/x/client.react-dom-client.js?rev=a6533ea91c00:29:108610)")
    record.run("one", "First", "it works", lambda step: context.console(SimpleNamespace(type="error", text=stack)))
    record.write()
    (entry,) = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))["steps"]
    (line,) = entry["console_errors"]
    assert "?rev=" not in line and "client.react-dom-client.js:29:48340" in line
    assert "1 x error: [client-store] subscriber failed: Error: Minified React error #185" in capsys.readouterr().out
    markdown = (tmp_path / "gui-check.md").read_text(encoding="utf-8")
    assert "## Browser console errors (passed steps too)" in markdown
    assert "- one: 1 x `error: [client-store] subscriber failed" in markdown and "getRootForUpdatedFiber" in markdown


def test_a_long_stack_is_kept_whole():
    frames = "".join(f"\n    at f{i} (http://127.0.0.1:1/assets/index-x.js:88:{i})" for i in range(60))
    line = oso_gui_check.console_line("error", "Error: deep" + frames)
    assert line.endswith("at f59 (http://127.0.0.1:1/assets/index-x.js:88:59)")


def test_a_deeper_page_stack_is_opt_in(monkeypatch):
    scripts: list = []
    browser = SimpleNamespace(new_context=lambda **kw: SimpleNamespace(
        set_default_timeout=lambda ms: None, add_init_script=scripts.append, on=lambda *a: None))
    record = oso_gui_check.Record(Path("."), log_screenshots=False)
    monkeypatch.setattr(oso_gui_check, "STACK_TRACE_LIMIT", 0)
    oso_gui_check.new_context(browser, record)
    assert scripts == []
    monkeypatch.setattr(oso_gui_check, "STACK_TRACE_LIMIT", 60)
    oso_gui_check.new_context(browser, record)
    assert scripts == ["Error.stackTraceLimit = 60"]


def test_the_classic_page_lookup_never_waits_for_the_viewer_frame_inside_its_own_wait():
    w = oso_gui_check.Workbench.__new__(oso_gui_check.Workbench)
    asked: list = []
    w.viewer_frame = lambda wait=True: asked.append(wait)  # returns None: no Viewer document now
    with pytest.raises(oso_gui_check.CheckFailed):
        w.classic_document(0.05)
    assert asked and not any(asked)


def test_screenshots_at_a_browser_scale_get_time_for_their_pixels():
    src = (Path(oso_gui_check.__file__)).read_text(encoding="utf-8")
    step = src[src.index("def _step_9("):src.index('record.run("scale"')]
    assert "ACTION_TIMEOUT_S * 1000 * TIME_SCALE * dsf * dsf" in step
    assert "p.screenshot(timeout=shot_ms)" in step and "timeout_ms=shot_ms" in step


def test_the_timing_of_a_failed_step_tells_a_slow_runner_from_a_hang():
    base = {"cpu_ms": 10}
    timed_out = [{"what": "the roster", "s": 50.0, "limit": 50, "ok": False}]
    slow = {"seconds": 80, "pace": {"start": {"cpu_ms": 100}, "end": {"cpu_ms": 118}}, "waits": timed_out}
    hang = {"seconds": 52, "pace": {"start": {"cpu_ms": 11}, "end": {"cpu_ms": 12}}, "waits": timed_out}
    unclear = {"seconds": 52, "pace": {"start": {"cpu_ms": 22}, "end": {"cpu_ms": 25}}, "waits": timed_out}
    assert oso_gui_check.timing_verdict(slow, base) == "a slow runner (pace up to x11.8)"
    assert "the roster ran to its limit on a runner at its usual speed" in oso_gui_check.timing_verdict(hang, base)
    assert oso_gui_check.timing_verdict(unclear, base) is None
    assert oso_gui_check.timing_summary(slow, base).endswith("; looks like a slow runner (pace up to x11.8)")
