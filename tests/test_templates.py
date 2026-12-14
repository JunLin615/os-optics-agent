"""AGENTS.md / CLAUDE.md: generated from one source, within the size limits, host blocks in the right files."""
import json

from conftest import REPO, run


def test_rendered_files_match_the_source():
    code, payload, text = run([REPO / "tools" / "render_instructions.py", "--check"], REPO)
    assert code == 0, text
    assert payload["status"] == "OK"


def test_size_limits():
    limits = json.loads((REPO / "templates" / "hosts.json").read_text(encoding="utf-8"))
    for output in limits["outputs"]:
        data = (REPO / output["path"]).read_bytes()
        assert len(data) < 64 * 1024
        assert len(data) <= limits["max_bytes"]
        assert data.count(b"\n") <= limits["max_lines"]


def test_host_blocks():
    agents = (REPO / "workspace" / "AGENTS.md").read_text(encoding="utf-8")
    claude = (REPO / "workspace" / "CLAUDE.md").read_text(encoding="utf-8")
    assert "AskUserQuestion" in claude and "AskUserQuestion" not in agents
    assert ".dsh/skills" in agents and ".dsh/skills" not in claude
    assert ".claude/skills" in claude
    for text in (agents, claude):
        assert "<!-- host:" not in text
        assert "os-optics-kit node commit" in text
        assert "INFEASIBLE" in text and "BLOCKED" in text


def test_drift_is_detected(tmp_path):
    import shutil

    copy = tmp_path / "repo"
    for part in ("templates", "tools", "workspace"):
        shutil.copytree(REPO / part, copy / part)
    agents = copy / "workspace" / "AGENTS.md"
    agents.write_text(agents.read_text(encoding="utf-8") + "\nhand edit\n", encoding="utf-8")
    code, payload, _ = run([copy / "tools" / "render_instructions.py", "--check"], copy)
    assert code == 1 and payload["status"] == "FAIL"


def test_claude_settings_allow_the_work_and_nothing_broad():
    settings = json.loads((REPO / "workspace" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    allow = settings["permissions"]["allow"]
    assert {"Bash(os-optics:*)", "Bash(os-optics-kit:*)", "Bash(python:*)", "Read", "Write", "Edit"} <= set(allow)
    assert "Bash" not in allow and "Bash(*)" not in allow
    assert ".claude/settings.json" in (REPO / "workspace" / "CLAUDE.md").read_text(encoding="utf-8")


def test_the_agent_answers_in_the_users_language():
    for name in ("AGENTS.md", "CLAUDE.md"):
        text = (REPO / "workspace" / name).read_text(encoding="utf-8")
        assert "Simplified Chinese if the brief is written in Chinese" in text and "otherwise English" in text, name


def test_the_dsh_instructions_say_where_new_skills_go():
    """os-optics-agent#15: project-private skills in .os-optics/skills, reusable ones in $DSH_HOME/skills, and the
    official skills in app/skills are never edited."""
    agents = (REPO / "workspace" / "AGENTS.md").read_text(encoding="utf-8")
    claude = (REPO / "workspace" / "CLAUDE.md").read_text(encoding="utf-8")
    assert ".os-optics/skills/<name>/SKILL.md" in agents and "$DSH_HOME/skills" in agents
    assert "`app/skills`" in agents and "never edit them" in agents
    assert ".os-optics/skills" not in claude



GATE = REPO / "workspace" / ".claude" / "hooks" / "ask_gate.py"


def _ask_gate(tmp_path, mode, tool="AskUserQuestion", *, python_flags=(), path=None, settings=None, gate=GATE):
    """Run the workspace's Claude Code hook as Claude Code does: the tool call as JSON on stdin."""
    import os
    import subprocess
    import sys

    env = dict(os.environ, OS_OPTICS_USER_SETTINGS=str(settings or tmp_path / "settings.json"))
    env.pop("OS_OPTICS_DESIGN_MODE", None)
    if mode is not None:
        env["OS_OPTICS_DESIGN_MODE"] = mode
    if path is not None:
        env["PATH"] = path
    return subprocess.run([sys.executable, *python_flags, str(gate)],
                          input=json.dumps({"tool_name": tool, "tool_input": {"questions": []}}),
                          capture_output=True, text=True, encoding="utf-8", env=env, cwd=tmp_path)


def test_claude_code_refuses_a_question_in_autonomous_mode(tmp_path):
    import pytest

    pytest.importorskip("os_optics_kit.design_mode")
    for mode in ("autonomous", "自主设计"):
        denied = _ask_gate(tmp_path, mode)
        assert denied.returncode == 2, denied.stderr
        assert "nobody is waiting to answer" in denied.stderr and "continue the design" in denied.stderr
    allowed = _ask_gate(tmp_path, "user-directed")
    assert allowed.returncode == 0 and allowed.stderr == ""
    assert _ask_gate(tmp_path, "autonomous", tool="Bash").returncode == 0


def test_the_question_gate_reads_the_mode_without_the_kit(tmp_path):
    # -S: no site-packages, so no Kit; an empty PATH: no os-optics-kit command; no .venv beside the workspace
    bare = {"python_flags": ("-S",), "path": ""}
    assert _ask_gate(tmp_path, "user-directed", **bare).returncode == 0
    assert _ask_gate(tmp_path, "用户主导", **bare).returncode == 0
    assert _ask_gate(tmp_path, "autonomous", **bare).returncode == 2
    assert _ask_gate(tmp_path, None, **bare).returncode == 2  # nothing set: the Kit's default
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"schema": "os-optics-kit.settings", "schema_version": 1,
                                    "design_mode": "user-directed"}), encoding="utf-8")
    assert _ask_gate(tmp_path, None, settings=settings, **bare).returncode == 0
    assert _ask_gate(tmp_path, "autonomous", settings=settings, **bare).returncode == 2
    # a settings path written with ~, as Claude Code's env block or Windows `set` pass it; a blank one means the default
    import os
    home = tmp_path / "home"
    (home / "x").mkdir(parents=True)
    (home / "x" / "s.json").write_text(json.dumps({"design_mode": "user-directed"}), encoding="utf-8")
    env_home = {"HOME": str(home), "USERPROFILE": str(home)}
    saved = dict(os.environ)
    try:
        os.environ.update(env_home)
        assert _ask_gate(tmp_path, None, settings="~/x/s.json", **bare).returncode == 0
        (home / ".os-optics").mkdir()
        (home / ".os-optics" / "settings.json").write_text('{"design_mode": "user-directed"}', encoding="utf-8")
        assert _ask_gate(tmp_path, None, settings="  ", **bare).returncode == 0
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_the_question_gate_asks_the_workspace_kit_then_the_command(tmp_path):
    import os
    import shutil
    import stat
    import sys

    import pytest

    if sys.platform == "win32":
        pytest.skip("stub executables are shell scripts")
    workspace = tmp_path / "ws"
    hooks = workspace / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    gate = shutil.copy(GATE, hooks / "ask_gate.py")

    def stub(path, output):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\necho '{output}'\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    bare = {"python_flags": ("-S",), "gate": gate}
    venv = workspace / ".venv" / "bin" / "python"
    stub(venv, "user-directed")
    assert _ask_gate(tmp_path, None, path="", **bare).returncode == 0  # the workspace's Kit says user-directed
    stub(venv, "not a mode")  # an answer that is not a mode: the next source decides
    cli = tmp_path / "bin" / "os-optics-kit"
    stub(cli, json.dumps({"mode": "用户主导"}))
    assert _ask_gate(tmp_path, None, path=str(cli.parent), **bare).returncode == 0
    stub(cli, "{}")
    assert _ask_gate(tmp_path, None, path=str(cli.parent), **bare).returncode == 2  # nothing answers: autonomous


def test_the_registered_question_gate_command_works_from_any_folder(tmp_path):
    import os
    import shutil
    import subprocess
    import sys

    import pytest

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("no bash")
    settings = json.loads((REPO / "workspace" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    commands = [hook["command"] for entry in settings["hooks"]["PreToolUse"] if entry["matcher"] == "AskUserQuestion"
                for hook in entry["hooks"]]
    assert len(commands) == 1 and ".claude/hooks/ask_gate.py" in commands[0]
    only_python3 = tmp_path / "bin"
    only_python3.mkdir()
    from pathlib import Path

    def wrapper(path):  # a shell script, not a symlink: Git Bash on Windows runs it too
        path.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)

    wrapper(only_python3 / "python3")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def gate(mode, project=REPO / "workspace"):
        env = {"PATH": str(only_python3), "HOME": str(tmp_path), "OS_OPTICS_DESIGN_MODE": mode,
               "OS_OPTICS_USER_SETTINGS": str(tmp_path / "settings.json"), "CLAUDE_PROJECT_DIR": str(project),
               "PYTHONIOENCODING": "utf-8", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
        return subprocess.run([bash, "-c", commands[0]], input=json.dumps({"tool_name": "AskUserQuestion"}),
                              capture_output=True, text=True, encoding="utf-8", env=env, cwd=elsewhere)

    assert gate("autonomous").returncode == 2  # only python3 on PATH, run from another folder
    assert gate("user-directed").returncode == 0
    assert gate("autonomous", project=tmp_path / "missing").returncode == 0  # no gate there: never blocks by mistake
    # a python3 that is not Python (the Windows Store alias stub exits 9009) is skipped for the next interpreter
    broken = only_python3 / "python3"
    broken.unlink()
    broken.write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 49\n", encoding="utf-8")
    broken.chmod(0o755)
    wrapper(only_python3 / "python")
    assert gate("autonomous").returncode == 2
    assert gate("user-directed").returncode == 0
