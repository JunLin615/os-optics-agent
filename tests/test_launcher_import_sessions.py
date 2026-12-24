"""Conversations an import cannot bring as they are. The runtime lists its session store as a whole: one log it
refuses (an uncompressed one, one stored under another id...) leaves the workbench without any conversation or
workspace, so the import leaves such logs out, keeps a copy and names them (os-optics-agent#29). Conversations started
outside the older workspace are named too, and continued here only when the user names their folder (#24).

With OSO_TEST_PAYLOAD (an unpacked bundle) the runtime's own store reads the same folders before and after."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import stored_sessions
from conftest import REPO
from test_launcher_import_request import (NO_HELPER, PAYLOAD, RUNTIME, desktop_bundle, desktop_start, full_snapshot,
                                          make_bundle, no_viewer, oso_launcher, payload_tools, request, session_files,
                                          snapshot, workspace_list, workspace_record, write_tree)

__all__ = ["no_viewer"]
GOOD, BAD = "session-00000000-0000-4000-8000-00000000000a", "session-00000000-0000-4000-8000-00000000000b"
MODULES = Path(PAYLOAD or ".") / "app" / "node_modules"


def runtime_sessions(data: Path) -> dict:
    """What the bundle's own runtime makes of ``data``'s session store."""
    if payload_tools() is None or not (MODULES / "@deepseek-ai" / "dsh-session-persistence-jsonl").is_dir():
        pytest.skip(NO_HELPER)
    node = payload_tools()[0] / ("node.exe" if os.name == "nt" else "bin/node")
    done = subprocess.run([str(node), str(REPO / "tests" / "fixtures" / "runtime_sessions.mjs"), str(MODULES),
                           str(data / oso_launcher.SESSIONS_REL)], capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return json.loads(done.stdout)


def older_folder(tmp_path: Path, listed: bool = True) -> oso_launcher.Bundle:
    """An older portable folder with one sound conversation (GOOD); ``listed``: it has a workspace list."""
    bundle = oso_launcher.Bundle(make_bundle(tmp_path / "旧版 OS Optics", "1.0.0"))
    bundle.prepare_data()
    bundle.default_workspace()
    ws = os.path.realpath(bundle.data / "workspace")
    write_tree(bundle.data, session_files(bundle.data, GOOD, ws, "healthy", 2))
    if listed:
        write_tree(bundle.data, {oso_launcher.WORKSPACE_STORAGE: workspace_list(
            {"w-old": workspace_record(ws, [GOOD, BAD], "workspace")}, "w-old")})
    return bundle


def run_import(new: oso_launcher.Bundle, source: Path) -> tuple[dict, str]:
    """An in-app import at the next start: (its report, its id)."""
    request(new.data, action="import", source=str(source), lang="en")
    imported = desktop_start(new)["import"]
    assert imported["state"] == "done", imported
    return json.loads(Path(imported["report"]).read_text(encoding="utf-8")), imported["import_id"]


def bad_logs(ws: str) -> dict[str, tuple[str, str, bytes]]:
    """{case: (the reason the report gives, the log's path below dsh/sessions, its bytes)}."""
    key, log = oso_launcher.project_key(ws), stored_sessions.LOG
    header, events = stored_sessions.header(BAD, ws), stored_sessions.event_lines(1)
    row = stored_sessions.lines({"type": "permission/preset", "preset": "default"})  # no event envelope (#29)
    packed = stored_sessions.session_log
    return {
        "uncompressed-short-row": ("encoding", f"{key}/{BAD}/session.v4.jsonl", stored_sessions.lines(header) + row),
        "uncompressed-sound": ("encoding", f"{key}/{BAD}/session.v4.jsonl", stored_sessions.lines(header) + events),
        "flat": ("layout", f"{key}/{BAD}.jsonl.zstd", packed(BAD, ws)),
        "log-is-a-folder": ("layout", f"{key}/{BAD}/{log}/x", b"x"),
        "duplicate": ("duplicate", f"{oso_launcher.project_key('/elsewhere')}/{GOOD}/{log}", packed(GOOD, "/elsewhere")),
        "other-id": ("identity", f"{key}/{BAD}/{log}", packed("session-other", ws)),
        "other-folder": ("identity", f"{key}/{BAD}/{log}", packed(BAD, "/elsewhere")),
        "other-version": ("version", f"{key}/{BAD}/{log}", packed(BAD, ws, version=3)),
        "retired-field": ("header", f"{key}/{BAD}/{log}", packed(BAD, ws, sandboxMode="off")),
        "not-zstd": ("header", f"{key}/{BAD}/{log}", b"not a log"),
        "torn-header": ("header", f"{key}/{BAD}/{log}", packed(BAD, ws)[:40]),
        "one-frame": ("header", f"{key}/{BAD}/{log}",
                      stored_sessions.zstd_frame(stored_sessions.lines(header) + events)),
    }


#: The cases whose log only the bundle's Node.js can read; the others need no helper.
NEED_HELPER = {"other-id", "other-folder", "other-version", "retired-field", "not-zstd", "torn-header", "one-frame"}
#: Damaged logs the runtime passes over by itself; every other case stops its listing.
PASSED_OVER = {"not-zstd", "torn-header", "one-frame"}


@pytest.mark.parametrize("case", sorted(bad_logs("/w")))
def test_a_log_the_runtime_cannot_load_is_left_out_and_the_sound_conversation_arrives(tmp_path, no_viewer, case):
    new = desktop_bundle(tmp_path, helper=case in NEED_HELPER)
    desktop_start(new)
    before = snapshot(new.data, RUNTIME)
    older = older_folder(tmp_path)
    reason, rel, content = bad_logs(os.path.realpath(older.data / "workspace"))[case]
    write_tree(older.data, {f"{oso_launcher.SESSIONS_REL}/{rel}": content})
    older_before = full_snapshot(older.root)

    report, import_id = run_import(new, older.root)
    assert [s["id"] for s in report["sessions"]] == [GOOD] and report["sessions"][0]["title"] == "healthy"
    [left] = report["sessions_left_out"]
    assert left["reason"] == reason and left["id"] == (GOOD if case == "duplicate" else BAD)
    folder = new.data / "oso" / "i" / import_id
    saved = folder / left["saved"]
    assert saved.exists() and (folder / "c" / oso_launcher.SESSIONS_REL / rel).read_bytes() == content
    assert not (new.data / oso_launcher.SESSIONS_REL / rel).exists()
    listed = json.loads((new.data / oso_launcher.WORKSPACE_STORAGE).read_text(encoding="utf-8"))
    ids = listed["tables"]["workspaces"]["w-old"]["sessionIds"]
    assert ids == ([GOOD, BAD] if case == "duplicate" else [GOOD])  # no entry for a conversation that is not here
    assert full_snapshot(older.root) == older_before

    request(new.data, action="rollback", import_id=import_id)
    assert desktop_start(new)["import"]["state"] == "rolled-back"
    assert snapshot(new.data, RUNTIME) == before


@pytest.mark.parametrize("case", sorted(bad_logs("/w")))
def test_the_runtime_lists_the_imported_store_where_the_older_one_stops_it(tmp_path, no_viewer, case):
    older = older_folder(tmp_path)
    ws = os.path.realpath(older.data / "workspace")
    sound = {GOOD: ["permission/preset"] + ["turn/start", "turn/end"] * 2}
    assert runtime_sessions(older.data) == {"sessions": sound}  # the happy path's fixture is a real log
    _reason, rel, content = bad_logs(ws)[case]
    write_tree(older.data, {f"{oso_launcher.SESSIONS_REL}/{rel}": content})
    assert (runtime_sessions(older.data) == {"sessions": sound}) == (case in PASSED_OVER)
    new = desktop_bundle(tmp_path, helper=True)
    run_import(new, older.root)
    after = runtime_sessions(new.data)["sessions"]
    assert after[GOOD] == sound[GOOD] and BAD not in after and len(after) == 2  # and this folder's own conversation


def test_a_damaged_body_stays_a_conversation_of_its_own(tmp_path, no_viewer):
    """The runtime lists it and reports the damage when it is opened; the others are not affected."""
    older = older_folder(tmp_path)
    ws = os.path.realpath(older.data / "workspace")
    log = stored_sessions.session_log(BAD, ws)
    write_tree(older.data, session_files(older.data, BAD, ws, "damaged", 1))
    rel = f"{oso_launcher.SESSIONS_REL}/{oso_launcher.project_key(ws)}/{BAD}/{stored_sessions.LOG}"
    (older.data / rel).write_bytes(log + b"damage")
    new = desktop_bundle(tmp_path, helper=True)
    report, _ = run_import(new, older.root)
    assert sorted(s["id"] for s in report["sessions"]) == [GOOD, BAD] and report["sessions_left_out"] == []
    after = runtime_sessions(new.data)["sessions"]
    assert isinstance(after[GOOD], list) and "corrupt" in after[BAD]


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs POSIX file modes")
@pytest.mark.parametrize("what", ["log", "folder", "project"])
def test_a_conversation_the_system_refuses_to_read_does_not_stop_the_import(tmp_path, no_viewer, what, capsys):
    older = older_folder(tmp_path)
    write_tree(older.data, session_files(older.data, BAD, "/elsewhere", "locked", 1))
    folder = older.data / oso_launcher.SESSIONS_REL / oso_launcher.project_key("/elsewhere") / BAD
    locked = {"log": folder / stored_sessions.LOG, "folder": folder, "project": folder.parent}[what]
    locked.chmod(0)
    try:
        report, _ = run_import(desktop_bundle(tmp_path, helper=False), older.root)
    finally:
        locked.chmod(0o700)
    assert [s["id"] for s in report["sessions"]] == [GOOD]
    [left] = report["sessions_left_out"]
    assert (left["reason"], left["saved"]) == ("unreadable", None)
    assert "could not be read from the disk" in capsys.readouterr().err


def import_from_the_command_line(new: oso_launcher.Bundle, older: Path, monkeypatch, *args: str) -> dict:
    monkeypatch.setenv("OSO_ROOT", str(new.root))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(older), *args]) == 0
    return json.loads(max((new.data / "oso" / "i").glob("*/report.json")).read_text(encoding="utf-8"))


def test_conversations_outside_the_older_workspace_are_named_and_continue_only_when_chosen(tmp_path, monkeypatch,
                                                                                            capsys):
    """An older folder without a workspace list, with a conversation started in the OS Optics folder around data/ and
    one elsewhere (#24)."""
    older = older_folder(tmp_path, listed=False)
    around, elsewhere = os.path.realpath(older.root), str(tmp_path / "其他 项目")
    write_tree(older.data, session_files(older.data, BAD, around, "around data", 1)
               | session_files(older.data, "session-c", elsewhere, "elsewhere", 1))
    before = full_snapshot(older.root)
    new = oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics", "1.1.0"))

    report = import_from_the_command_line(new, older.root, monkeypatch)
    assert [s["id"] for s in report["sessions"]] == [GOOD]
    assert {(s["id"], s["cwd"], s["listed"]) for s in report["sessions_elsewhere"]} == {
        (BAD, around, False), ("session-c", elsewhere, False)}
    out = capsys.readouterr().out
    # this folder has no workspace list yet: the runtime makes one that lists them under their own folders
    assert "2 conversations were started outside the older workspace" in out and around in out and elsewhere in out
    assert "no workspace lists" not in out
    assert "--import-conversations-from" in out and "None" not in out

    report = import_from_the_command_line(new, older.root, monkeypatch, "--import-conversations-from", around)
    assert {(s["id"], s.get("chosen", False)) for s in report["sessions"]} == {(GOOD, False), (BAD, True)}
    assert [s["id"] for s in report["sessions_elsewhere"]] == ["session-c"]
    assert "1 conversations started in the folders you named" in capsys.readouterr().out
    assert not (new.data / oso_launcher.WORKSPACE_STORAGE).exists()  # the import adds no workspace for them
    assert full_snapshot(older.root) == before


def test_conversations_outside_the_older_workspace_stay_unlisted_in_an_app_with_a_workspace_list(tmp_path, no_viewer,
                                                                                                  capsys):
    older = older_folder(tmp_path, listed=False)
    around = os.path.realpath(older.root)
    write_tree(older.data, session_files(older.data, BAD, around, "around data", 1))
    new = desktop_bundle(tmp_path, helper=False)
    run_import(new, older.root)
    assert "1 conversations were copied but no workspace lists them here" in capsys.readouterr().err
    records = json.loads((new.data / oso_launcher.WORKSPACE_STORAGE).read_text(encoding="utf-8"))["tables"]["workspaces"]
    assert [r["path"] for r in records.values()] == [os.path.realpath(new.data / "workspace")]


@pytest.mark.parametrize("folder", ["workspace", "elsewhere"])
def test_a_subagent_conversation_is_not_offered_for_continuing(tmp_path, monkeypatch, folder):
    """It is part of the conversation that started it; the plugin refuses it, so the report must not promise it."""
    older = older_folder(tmp_path)
    cwd = os.path.realpath(older.data / "workspace") if folder == "workspace" else "/elsewhere"
    log = f"{oso_launcher.SESSIONS_REL}/{oso_launcher.project_key(cwd)}/{BAD}/{stored_sessions.LOG}"
    write_tree(older.data, session_files(older.data, BAD, cwd, "subagent", 1)
               | {log: stored_sessions.session_log(BAD, cwd, origin="subagent")})
    if payload_tools() is None:
        pytest.skip(NO_HELPER)
    new = oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics", "1.1.0", helper=True))
    report = import_from_the_command_line(new, older.root, monkeypatch, "--import-conversations-from", "/elsewhere")
    assert [s["id"] for s in report["sessions"]] == [GOOD] and report["sessions_elsewhere"] == []
    assert (new.data / log).is_file()


def test_a_conversation_of_a_listed_workspace_is_not_announced_as_missing(tmp_path, monkeypatch, capsys):
    older = older_folder(tmp_path)
    ws, elsewhere = os.path.realpath(older.data / "workspace"), "/projects/other"
    write_tree(older.data, session_files(older.data, BAD, elsewhere, "elsewhere", 1) | {
        oso_launcher.WORKSPACE_STORAGE: workspace_list({"w-old": workspace_record(ws, [GOOD], "workspace"),
                                                        "w-else": workspace_record(elsewhere, [BAD], "other")}, "w-old")})
    new = oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics", "1.1.0"))
    report = import_from_the_command_line(new, older.root, monkeypatch)
    assert [(s["id"], s["listed"]) for s in report["sessions_elsewhere"]] == [(BAD, True)]
    assert "no workspace lists them here" not in capsys.readouterr().out


def test_naming_conversation_folders_needs_an_import(capsys):
    with pytest.raises(SystemExit):
        oso_launcher.main(["--import-conversations-from", "/somewhere"])
    assert "needs --import-data" in capsys.readouterr().err
