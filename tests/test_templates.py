"""AGENTS.md / CLAUDE.md: generated from one source, the same text, within the size limits."""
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


def test_both_files_are_the_same_bytes():
    """DSH loads AGENTS.md and CLAUDE.md of a folder, and drops the second only when it equals the first. Different files
    put the instructions into every request twice."""
    agents = (REPO / "workspace" / "AGENTS.md").read_bytes()
    assert agents == (REPO / "workspace" / "CLAUDE.md").read_bytes()
    text = agents.decode("utf-8")
    for line in (".dsh/skills", ".claude/skills", "AskUserQuestion", "os-optics-kit node commit", "INFEASIBLE", "BLOCKED"):
        assert line in text, line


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
    assert {"Bash(os-optics:*)", "Bash(os-optics-kit:*)", "Bash(os-optics-lens:*)", "Bash(python:*)", "Read", "Write",
            "Edit"} <= set(allow)
    assert "Bash" not in allow and "Bash(*)" not in allow
    assert ".claude/settings.json" in (REPO / "workspace" / "CLAUDE.md").read_text(encoding="utf-8")


def test_the_agent_answers_in_the_users_language():
    for name in ("AGENTS.md", "CLAUDE.md"):
        text = (REPO / "workspace" / name).read_text(encoding="utf-8")
        assert "Simplified Chinese if the brief is written in Chinese" in text and "otherwise English" in text, name


def test_the_instructions_say_where_new_skills_go():
    """os-optics-agent#15: project-private skills in .os-optics/skills, reusable ones in $DSH_HOME/skills, and the
    official skills in app/skills are never edited."""
    text = (REPO / "workspace" / "AGENTS.md").read_text(encoding="utf-8")
    assert ".os-optics/skills/<name>/SKILL.md" in text and "$DSH_HOME/skills" in text
    assert "`app/skills`" in text and "never edit them" in text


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


def test_question_gate_follows_explicit_farema_interaction(tmp_path, monkeypatch):
    import pytest

    pytest.importorskip("os_optics_kit.farema")
    monkeypatch.delenv("DSH_OSO_FAREMA", raising=False)
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"unattended":false}')
    assert _ask_gate(tmp_path, "autonomous").returncode == 0
    # No compatible Kit means the unverified request cannot relax the default.
    assert _ask_gate(tmp_path, "autonomous", python_flags=("-S",), path="").returncode == 2
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"unattended":true}')
    assert _ask_gate(tmp_path, "autonomous").returncode == 2
    assert _ask_gate(tmp_path, "user-directed").returncode == 0
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"unattended":0}')
    assert _ask_gate(tmp_path, "autonomous", path="").returncode == 2
    monkeypatch.delenv("OS_OPTICS_FAREMA")
    monkeypatch.setenv("DSH_OSO_FAREMA", '{"unattended":false}')
    assert _ask_gate(tmp_path, "autonomous").returncode == 0


def test_opt_in_question_observation_preserves_requests_without_prompting(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    for name in ("DSH_OSO_FAREMA", "OS_OPTICS_FAREMA"):
        monkeypatch.delenv(name, raising=False)
    records = tmp_path / "private"
    records.mkdir()
    monkeypatch.setenv("OS_OPTICS_ASK_RECORDS", str(records))
    monkeypatch.setenv("OS_OPTICS_DESIGN_MODE", "autonomous")
    monkeypatch.setenv("PATH", "")

    def hook(**kwargs):
        document = {"session_id": "s1", "transcript_path": "omitted", **kwargs}
        return subprocess.run([sys.executable, "-S", str(GATE)], env=os.environ, cwd=tmp_path,
                              input=json.dumps(document, ensure_ascii=False).encode(), capture_output=True)

    questions = [{"question": "改动哪一面？"}]
    for key in ("q1", "q1", "q2"):
        result = hook(tool_name="AskUserQuestion", tool_use_id=key, tool_input={"questions": questions, "extra": "omitted"})
        assert result.returncode == 2 and result.stderr.strip() == b"User unavailable."
    answer = "Would you like me to continue?"
    final = hook(hook_event_name="Stop", last_assistant_message=answer)
    assert final.returncode == 0 and not final.stdout and not final.stderr
    assert hook(tool_name="Bash").returncode == 0
    assert _ask_gate(tmp_path, "user-directed", python_flags=("-S",)).returncode == 0
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in records.glob("*.json")]
    assert len(rows) == len({r["transmission"] for r in rows}) == 4
    assert "omitted" not in str(rows)
    assert [r["text"] for r in rows if r["kind"] == "final"] == [answer]
    asks = [r for r in rows if r["kind"] == "request"]
    assert sorted(r["tool_call"] for r in asks) == ["q1", "q1", "q2"]
    assert all(r["questions"] == questions and r["reply"] == "User unavailable." for r in asks)
    monkeypatch.setenv("OS_OPTICS_ASK_RECORDS", str(tmp_path / "missing"))
    assert hook(tool_name="AskUserQuestion").stderr.strip() == b"User unavailable."
    assert hook(hook_event_name="Stop").returncode == 0


def test_farema_assignment_precedes_default_team_instructions():
    for name in OUTPUTS:
        text = _rendered(name)
        assert text.index("farema.effective") < text.index("os-optics-kit skills show design-team")
        assert all(word in text for word in ("team_arch: off", "conventional_ma", "full_history",
                                              "method_inheritance", "interaction: interactive"))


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


def _git_exec_path():
    """`git --exec-path`, or None when there is no working git."""
    import shutil
    import subprocess

    git = shutil.which("git")
    if git is None:
        return None
    try:
        done = subprocess.run([git, "--exec-path"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def _is_wsl_launcher(path, system_root):
    """The WSL `bash.exe` launcher: a bash in a Windows system folder (System32, Sysnative, SysWOW64, or anywhere
    under `%SYSTEMROOT%`) or an app execution alias under WindowsApps. It starts Linux bash in a WSL distro (or fails
    without one), not Git Bash."""
    from pathlib import PureWindowsPath

    parts = [part.lower() for part in PureWindowsPath(path).parts]
    if "windowsapps" in parts or {"system32", "sysnative", "syswow64"} & set(parts[:-1]):
        return True
    prefix = [part.lower() for part in PureWindowsPath(system_root).parts] if system_root else []
    return bool(prefix) and parts[:len(prefix)] == prefix


def _question_gate_bash(*, platform=None, which=None, git_exec_path=_git_exec_path, is_file=None, system_root=None):
    """The bash that runs the registered hook command as Claude Code runs it: `(path, None)` or `(None, reason)`.

    Linux and macOS: the bash on PATH. Windows: Claude Code runs hooks with Git for Windows' bash, so this picks that
    bash from `git --exec-path` (`<git>/mingw64/libexec/git-core` -> `<git>/bin/bash.exe`, else
    `<git>/usr/bin/bash.exe`). A bash found on PATH is used only when it is not the WSL launcher, which a plain
    Windows PATH lists first (`C:\\Windows\\System32\\bash.exe`): that one cannot run the gate on `C:\\...` paths.
    """
    import os
    import shutil
    import sys
    from pathlib import PureWindowsPath

    platform = sys.platform if platform is None else platform
    which = shutil.which if which is None else which
    is_file = os.path.isfile if is_file is None else is_file
    if platform != "win32":
        found = which("bash")
        return (found, None) if found else (None, "no bash on PATH")
    system_root = os.environ.get("SYSTEMROOT") if system_root is None else system_root
    exec_path = git_exec_path()
    if exec_path:
        parts = PureWindowsPath(exec_path).parents
        if len(parts) > 2:
            root = parts[2]
            for candidate in (root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"):
                if is_file(str(candidate)) and not _is_wsl_launcher(candidate, system_root):
                    return str(candidate), None
    found = which("bash")
    if found and not _is_wsl_launcher(found, system_root):
        return found, None
    reason = ("host has no Git for Windows bash beside " + exec_path if exec_path
              else "host has no Git for Windows bash (no git --exec-path)")
    if found:
        reason += f"; {found} is the WSL launcher, which cannot run this hook"
    return None, reason


def test_the_question_gate_test_picks_git_bash_and_never_the_wsl_launcher():
    """The bash choice of the next test, on fake Windows and POSIX hosts (no files touched)."""
    git_root = "C:\\Program Files\\Git"
    exec_path = "C:/Program Files/Git/mingw64/libexec/git-core"
    wsl = "C:\\Windows\\System32\\bash.exe"

    def pick(*, platform="win32", on_path=wsl, git=exec_path, files=(), system_root="C:\\WINDOWS"):
        present = {name.lower() for name in files}
        return _question_gate_bash(platform=platform, which=lambda name: on_path, git_exec_path=lambda: git,
                                   is_file=lambda path: path.lower() in present, system_root=system_root)

    git_bin, git_usr = git_root + "\\bin\\bash.exe", git_root + "\\usr\\bin\\bash.exe"
    # Git's bash wins over the WSL launcher that comes first on a plain Windows PATH
    assert pick(files=[git_bin, git_usr]) == (git_bin, None)
    assert pick(files=[git_usr]) == (git_usr, None)
    # the launcher is refused whatever the case of its path or where Windows lives
    for launcher, root in ((wsl, "C:\\WINDOWS"), ("c:\\windows\\system32\\BASH.EXE", "C:\\Windows"),
                           ("D:\\Win\\Sysnative\\bash.exe", "D:\\Win"), ("D:\\Win\\SysWOW64\\bash.exe", None),
                           ("C:\\Users\\u\\AppData\\Local\\Microsoft\\WindowsApps\\bash.exe", "C:\\Windows")):
        found, reason = pick(on_path=launcher, git=None, system_root=root or "")
        assert found is None and "WSL launcher" in reason and launcher in reason, (launcher, root)
    # no git and no bash at all: a host reason, not a failure
    found, reason = pick(on_path=None, git=None)
    assert found is None and "Git for Windows" in reason
    # a bash elsewhere under the Windows folder counts as the launcher too
    assert pick(on_path="C:\\WINDOWS\\bash.exe", git=None)[0] is None
    # a git whose bash is missing (MinGit) falls back to another bash on PATH, never to the launcher
    assert pick(git=exec_path, on_path=wsl)[0] is None
    assert pick(git=exec_path, on_path="C:\\msys64\\usr\\bin\\bash.exe") == ("C:\\msys64\\usr\\bin\\bash.exe", None)
    # Linux and macOS: the bash on PATH, git not consulted
    for platform in ("linux", "darwin"):
        assert _question_gate_bash(platform=platform, which=lambda name: "/usr/bin/bash",
                                   git_exec_path=lambda: 1 / 0) == ("/usr/bin/bash", None)
        assert _question_gate_bash(platform=platform, which=lambda name: None, git_exec_path=lambda: 1 / 0)[0] is None


def test_the_registered_question_gate_command_works_from_any_folder(tmp_path):
    """Claude Code runs the registered hook command with bash from any folder; the gate must refuse a question in
    `autonomous` and allow it otherwise.

    Classification of the Windows failure of Dec 16, 2026 (`C:\\Windows\\System32\\bash.exe` exited 0 instead of 2):
    an environment and fixture defect, not a product defect. A plain Windows PATH lists System32 before Git, so
    `shutil.which("bash")` found the WSL launcher, which runs Linux bash (or nothing without a distro) and cannot see
    the `C:\\...` workspace, so the hook command found no gate and allowed the question. Claude Code on Windows uses Git
    for Windows' bash as its shell, and the owner's controlled retest with Git Bash passed. The test now picks that bash
    (`_question_gate_bash`) and skips, naming the host gap, when the host has none; Linux and macOS are unchanged.
    """
    import os
    import subprocess
    import sys

    import pytest

    bash, reason = _question_gate_bash()
    if bash is None:
        pytest.skip(f"host: {reason}")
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


# --- instruction risk (D5, 2026-12-15): unattended rules only in autonomous, the user's decisions win, provenance -----

UNATTENDED_PHRASES = ("Never ask a question", "never wait for anyone", "nobody waits to answer", "AskUserQuestion")
OUTPUTS = ("AGENTS.md", "CLAUDE.md")


def _rendered(name):
    return (REPO / "workspace" / name).read_text(encoding="utf-8")


def _flat(text):
    return " ".join(text.split())


def _bullets(text):
    """Top-level bullets with their continuation lines, one flattened string each."""
    out, current = [], None
    for line in text.splitlines():
        if line.startswith("- "):
            current = [line]
            out.append(current)
        elif current is not None and line.startswith("  "):
            current.append(line)
        else:
            current = None
    return [_flat(" ".join(bullet)) for bullet in out]


def test_unattended_rules_are_scoped_to_autonomous_mode():
    """Every rule that removes the user from the loop names `autonomous` before it, in the same bullet; no heading
    applies it to both modes."""
    for name in OUTPUTS:
        text = _rendered(name)
        headings = [line for line in text.splitlines() if line.startswith("#")]
        assert not [h for h in headings if "without stopping" in h.lower() or "unattended" in h.lower()], name
        found = 0
        for bullet in _bullets(text):
            for phrase in UNATTENDED_PHRASES:
                if phrase in bullet:
                    found += 1
                    assert "`autonomous`" in bullet, (name, bullet)
                    assert bullet.index("`autonomous`") < bullet.index(phrase), (name, bullet)
        assert found >= 2, name  # the rules still exist; they are scoped, not dropped
        assert "one design brief" not in _flat(text), name  # the one-message run belongs to the benchmark protocol


def test_lens_guidance_applies_to_every_helper():
    for name in OUTPUTS:
        bullets = _bullets(_rendered(name))
        guidance, = [b for b in bullets if "lens_guidance" in b]
        assert all(term in guidance for term in (
            "every helper", "`on` (default)", "`off`", "never suggest, search or use", "explicitly asks",
            "one-time request leaves the preference unchanged", "workflows/design-from-scratch.md",
            "os-optics-kit materials"))
        assert all("os-optics-lens" not in b for b in bullets if b != guidance)


def test_explicit_user_decisions_win_in_both_modes():
    for name in OUTPUTS:
        flat = _flat(_rendered(name))
        assert "In both modes an explicit user decision" in flat and "never override it" in flat, name
        assert "to stop or change course" in flat, name
        assert "Decide the choices the user left open yourself" in flat, name
        assert "Decide ordinary engineering choices yourself" not in flat, name
        assert "Keep trying while a target is unmet, unless the user says to stop or changes course" in flat, name
        assert "`user-directed`: follow the user and ask when a choice is theirs" in flat, name


def test_handoffs_label_user_words_apart_from_agent_assumptions():
    for name in OUTPUTS:
        flat = _flat(_rendered(name))
        for kind in ("requirement", "threshold", "tolerance", "ranking", "shortlist"):
            assert kind in flat.split("Provenance:", 1)[1].split("`user`", 1)[0], (name, kind)
        for where in ("notes", "commit messages", "handoffs", "reports"):
            assert where in flat.split("Provenance:", 1)[1].split("mark each", 1)[0], (name, where)
        assert "`user` (the user's words)" in flat and "`assumed` (your or a helper's choice)" in flat, name
        assert "never becomes a requirement in a later session" in flat, name
        assert "`assumed` values" in flat, name  # the final message names them


def test_no_guide_or_default_outranks_an_explicit_user_decision():
    """Item 8 (2026-12-16): the skill guides never win over the user, a stage sequence is a default for a method the
    user left open, an explicit method or stage choice is one of the decisions that win, and that precedence leaves
    the evidence rule standing."""
    for name in OUTPUTS:
        text = _rendered(name)
        bullets = _bullets(text)
        decision = [b for b in bullets if "explicit user decision" in b and "is a requirement" in b]
        assert len(decision) == 1 and "stage" in decision[0].split("is a requirement", 1)[0], name
        wins = decision[0].split("is a requirement", 1)[1]
        assert "guide" in wins and "`MET`" in wins.split("guide", 1)[1], name  # evaluator truth still holds
        guides = [b for b in bullets if "guides/context-budget.md" in b]
        assert guides and not any("win over" in b or "wins over" in b for b in guides), name
        staged = [b for b in bullets if "coarse sweep" in b]
        assert len(staged) == 1, name
        assert staged[0].index("left the method open") < staged[0].index("coarse sweep"), name
        assert "user chose" in staged[0].split("coarse sweep", 1)[1], name


def test_autonomous_mode_names_the_switch_for_a_user_who_wants_to_be_consulted():
    """Item 8: in `autonomous` the hook refuses questions whatever the brief asks, so the instructions name the mode
    switch, and the command they name is one the Kit's `mode` tool accepts."""
    import re

    import pytest

    commands = set()
    for name in OUTPUTS:
        auto = [b for b in _bullets(_rendered(name)) if b.startswith("- `autonomous` (default)")]
        assert len(auto) == 1, name
        switch = re.findall(r"`os-optics-kit mode ([^`]+)`", auto[0])
        assert switch and "user-directed" in switch[0] and auto[0].index("Never ask") < auto[0].index(switch[0]), name
        commands.add(switch[0])
    mode_tool = pytest.importorskip("os_optics_kit.mode_tool")
    for command in commands:
        assert mode_tool.build_parser().parse_args(command.split()).action == "set", command


def test_agent_chosen_thresholds_stay_working_choices():
    """Item 8: a threshold the agent picked to steer a search never becomes a user target later: a target that only
    serves the search is marked `assumed_` and kept out of the delivered Project. (outcome.py's handling of such
    targets is tested with the script.)"""
    for name in OUTPUTS:
        bullets = _bullets(_rendered(name))
        working = [b for b in bullets if "working choice" in b]
        assert len(working) == 1, name
        assert "`assumed_`" in working[0] and "`deliverable/project.json`" in working[0], name


def test_reviews_come_from_fresh_staff_and_a_missing_one_is_reported():
    """os-optics-agent#12 principles 13 and 15 (December 17 run): independent reviews are commissioned from fresh
    staff, never written by the lead; a missing review is reported as unreviewed scope, apart from the physical
    results, and the work is never called reviewed. (outcome.py's review block is tested with the script.)"""
    for name in OUTPUTS:
        bullets = _bullets(_rendered(name))
        fresh = [b for b in bullets if "Independent optical and mission reviews" in b]
        assert len(fresh) == 1 and "fresh staff" in fresh[0] and "never from you" in fresh[0], name
        missing = [b for b in bullets if "unreviewed scope" in b]
        assert len(missing) == 1, name
        assert "apart from the physical results" in missing[0] and "never call the work reviewed" in missing[0], name


def test_safety_lines_survive():
    """Explicit requirements, evaluator truth, scientific limits, permission limits and private-skill isolation stay."""
    for name in OUTPUTS:
        flat = _flat(_rendered(name))
        assert "Never rewrite an explicit requirement of the brief" in flat, name
        assert "A target is met only when a current run assessed it `MET`" in flat, name
        assert "`INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and `PARTIAL` are not passes" in flat, name
        assert "Never write your own ray tracer or Gaussian propagator" in flat, name
        assert "Ordinary uncertainty, missing nonessential detail, difficulty or a failed optimization is never enough" \
            in flat, name
        assert "only the user may authorise (publishing, spending), left undone" in flat, name
    agents = _flat(_rendered("AGENTS.md"))
    assert "`app/skills` (replaced on upgrade): never edit them" in agents
    assert "under a name no shared, user or official skill uses" in agents
    settings = json.loads((REPO / "workspace" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["permissions"].get("deny"), "the Claude Code deny list (web, installs, push) is kept"


def test_the_byte_limit_is_the_gate_and_the_line_budget_a_looser_review_budget(tmp_path):
    """The host's limit is bytes (DSH agent-instructions maxBytes); lines are a review budget with a stated reason. Both
    are enforced from templates/hosts.json, whatever their values."""
    import shutil

    config = json.loads((REPO / "templates" / "hosts.json").read_text(encoding="utf-8"))
    assert config["max_bytes"] < 64 * 1024
    assert "host limit" in config["max_bytes_basis"] and "review budget" in config["max_lines_basis"]
    sizes = {o["path"]: (REPO / o["path"]).read_bytes() for o in config["outputs"]}
    assert all(data.count(b"\n") < config["max_lines"] for data in sizes.values()), "room left under the budget"

    copies = iter(range(10))

    def check(**limits):
        copy = tmp_path / f"repo-{next(copies)}"
        for part in ("templates", "tools", "workspace"):
            shutil.copytree(REPO / part, copy / part)
        (copy / "templates" / "hosts.json").write_text(json.dumps({**config, **limits}), encoding="utf-8")
        return run([copy / "tools" / "render_instructions.py", "--check"], copy)

    longest = max(data.count(b"\n") for data in sizes.values())
    largest = max(len(data) for data in sizes.values())
    code, payload, _ = check(max_lines=longest, max_bytes=largest)
    assert code == 0 and payload["status"] == "OK"
    code, payload, _ = check(max_lines=longest - 1)
    assert code == 1 and any("review budget" in p for o in payload["outputs"] for p in o.get("problems", []))
    code, payload, _ = check(max_bytes=largest - 1)
    assert code == 1 and any("instruction limit" in p for o in payload["outputs"] for p in o.get("problems", []))


def test_the_benchmark_protocol_pins_the_autonomous_mode(tmp_path):
    """An evaluation run is unattended by protocol: the pinned environment wins over a User-Directed mode saved on the
    machine that runs it (the Claude Code question gate reads that saved mode)."""
    protocol = json.loads((REPO / "benchmarks" / "protocols" / "unattended_workflow.v1.json").read_text(encoding="utf-8"))
    policy = protocol["interaction_policy"]
    assert policy["design_mode"] == "autonomous"
    assert policy["design_mode_environment"] == {"OS_OPTICS_DESIGN_MODE": policy["design_mode"]}
    assert "OS_OPTICS_DESIGN_MODE" in (REPO / "benchmarks" / "README.md").read_text(encoding="utf-8")
    saved = tmp_path / "settings.json"
    saved.write_text(json.dumps({"design_mode": "user-directed"}), encoding="utf-8")
    assert _ask_gate(tmp_path, None, settings=saved, python_flags=("-S",), path="").returncode == 0  # unpinned: asks
    pinned = policy["design_mode_environment"]["OS_OPTICS_DESIGN_MODE"]
    assert _ask_gate(tmp_path, pinned, settings=saved, python_flags=("-S",), path="").returncode == 2
