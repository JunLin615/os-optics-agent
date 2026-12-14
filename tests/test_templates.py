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


def _ask_gate(tmp_path, mode, tool="AskUserQuestion"):
    """Run the workspace's Claude Code hook as Claude Code does: the tool call as JSON on stdin."""
    import os
    import subprocess
    import sys

    env = dict(os.environ, OS_OPTICS_DESIGN_MODE=mode, OS_OPTICS_USER_SETTINGS=str(tmp_path / "settings.json"))
    return subprocess.run([sys.executable, str(REPO / "workspace" / ".claude" / "hooks" / "ask_gate.py")],
                          input=json.dumps({"tool_name": tool, "tool_input": {"questions": []}}),
                          capture_output=True, text=True, encoding="utf-8", env=env, cwd=REPO / "workspace")


def test_claude_code_refuses_a_question_in_autonomous_mode(tmp_path):
    import pytest

    pytest.importorskip("os_optics_kit.design_mode")
    settings = json.loads((REPO / "workspace" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    gates = [hook for entry in settings["hooks"]["PreToolUse"] if entry["matcher"] == "AskUserQuestion"
             for hook in entry["hooks"]]
    assert gates and all(".claude/hooks/ask_gate.py" in hook["command"] for hook in gates)
    for mode in ("autonomous", "自主设计"):
        denied = _ask_gate(tmp_path, mode)
        assert denied.returncode == 2, denied.stderr
        assert "nobody is waiting to answer" in denied.stderr and "continue the design" in denied.stderr
    allowed = _ask_gate(tmp_path, "user-directed")
    assert allowed.returncode == 0 and allowed.stderr == ""
    assert _ask_gate(tmp_path, "autonomous", tool="Bash").returncode == 0
