"""The design mode across an import is one decision, stored in one place.

The Kit user settings file (``<data>/oso/settings.json``, ``design_mode``) is the only store of the design mode: the
workbench header, ``os-optics-kit mode`` and every agent read it with the Kit's precedence (``OS_OPTICS_DESIGN_MODE``
> the file > the default, autonomous; an unreadable file or a value that is not a mode gives the default). An older
workbench plugin also saved the mode in its profile entry (``os-optics-workbench``, ``config.designMode``); that
field counts once only: a start whose settings file has no ``design_mode`` (and may be written) moves an old
``user-directed`` there (the one-shot migration). So whatever an import reports about the design mode must be what
the next start runs:

- this folder chose a mode (a design_mode, an unreadable file or another schema's file in its settings file, or a
  migration it still owes): it stays, and the older file's design_mode is not taken; the older file's other keys are
  added where this folder lacks them, never overwriting this folder's;
- this folder never chose one (the default applied, even when it has started): the older folder's mode, as the
  older folder's own start would run it, comes into this folder's file;
- afterwards the file alone decides (no migration is left to run), the report says which mode (``design_mode``), and
  Undo takes the file back.

The older folder is the OS Optics 1.0 layout (data/dsh/profiles/web/cordis.patch.yml and data/oso/settings.json, as
the real v1.0.0 folder has them). Set OSO_TEST_OLDER_V1 to a real unpacked v1.0.0 portable folder
(OSO-1.0.0-linux-x64, only read: it is checked to stay byte- and mtime-identical) to run the same matrix on it; set
OSO_TEST_HARNESS_PLUGIN to the Harness plugin package (packages/dsh-plugin-os-optics) to have the plugin's own
resolver (src/policy.ts, loaded by Node.js with type stripping) read every imported file as well. Without them those
tests skip, saying so. With the Kit installed, its own resolver reads every imported file too. No model is
contacted."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from test_launcher_import_request import (  # noqa: F401 - no_viewer is a fixture
    NO_HELPER, default_model, design_mode, desktop_start, full_snapshot, layer, make_bundle,
    models_entry, no_viewer, oso_launcher, payload_tools, request, route, snapshot, status_of, write_tree)

OLDER_V1 = os.environ.get("OSO_TEST_OLDER_V1")
HARNESS_PLUGIN = os.environ.get("OSO_TEST_HARNESS_PLUGIN")
SETTINGS = "oso/settings.json"
PROFILE = "dsh/profiles/desktop/cordis.patch.yml"
#: What a start itself writes and the import's own records (left out of before/after comparisons).
RUNTIME = ("oso/run", "oso/logs", "oso/i")


def kit_settings(mode: str | None, **other) -> str:
    """The settings file as the plugin and `os-optics-kit mode` write it (JSON, indent 1)."""
    doc = ({"design_mode": mode} if mode else {}) | other | {"schema": "os-optics-kit.settings", "schema_version": 1}
    return json.dumps(doc, indent=1) + "\n"


def preset_registry(selected: str) -> dict:
    return {"id": "agent-preset-registry", "name": "@deepseek-ai/dsh-agent-preset-registry",
            "config": {"default": "standard", "selectedDefault": selected}}


# ------------------------------------------------------------------------------------------------- the next start

ALIASES = {"autonomous": "autonomous", "自主设计": "autonomous", "user-directed": "user-directed",
           "user_directed": "user-directed", "userdirected": "user-directed", "用户主导": "user-directed"}


def mode_name(value) -> str | None:
    """The Kit's normalize."""
    if not isinstance(value, str):
        return None
    word = value.strip()
    return ALIASES.get(word.lower().replace(" ", "-")) or ALIASES.get(word)


def entry_config(data: Path, entry: str) -> dict:
    """``config`` of the first entry ``entry`` of this folder's desktop settings layer (block style, as the runtime
    and the import write it), read without a YAML parser: {key: scalar}."""
    path = data / PROFILE
    if not path.is_file():
        return {}
    split = oso_launcher.split_patch_entries(path.read_text(encoding="utf-8"))
    assert split is not None, "the settings layer is not in block style"
    for entry_id, block in split[1]:
        if entry_id == entry:
            return {m.group(1): m.group(2).strip("'\"")
                    for m in re.finditer(r"^    ([A-Za-z]+)\s*:\s*(\S+)\s*$", block, re.MULTILINE)}
    return {}


def next_start(data: Path) -> dict:
    """What the next start runs in ``data`` (env aside): {"mode", "migrates": whether it still moves the profile
    entry's old mode into the file}. The Kit's reading of the file, then the one-shot migration of the Harness
    policy (an old ``designMode: user-directed`` and a file without design_mode that may be written)."""
    saved = mode_name(entry_config(data, "os-optics-workbench").get("designMode"))
    path = data / SETTINGS
    try:
        text = path.read_bytes().decode("utf-8")
        doc = json.loads(text.lstrip("﻿")) if text.strip() else {}
        state = "ok" if isinstance(doc, dict) else "unreadable"
    except FileNotFoundError:
        state, doc = "missing", None
    except (OSError, ValueError):
        state, doc = "unreadable", None
    writable = state == "ok" and doc.get("schema") in (None, "os-optics-kit.settings") and not (
        isinstance(doc.get("schema_version"), int) and doc["schema_version"] > 1)
    migrates = saved == "user-directed" and (state == "missing" or writable and "design_mode" not in doc)
    from_file = mode_name(doc.get("design_mode")) if state == "ok" else None
    return {"mode": "user-directed" if migrates else from_file or "autonomous", "migrates": migrates}


def kit_reads(data: Path) -> str | None:
    """The mode the Kit's own resolver reads from ``data``'s settings file, None without the Kit."""
    try:
        from os_optics_kit import design_mode as kit_mode
    except ImportError:
        return None
    env = {"OS_OPTICS_USER_SETTINGS": str(data / SETTINGS), "OS_OPTICS_DESIGN_MODE": ""}
    with mock.patch.dict(os.environ, env):
        return kit_mode.resolve()["mode"]


#: Reads a settings file with the plugin's policy module (Harness src/policy.ts: readSettings, resolveMode).
POLICY_DRIVER = r"""
const [plugin, settingsPath] = process.argv.slice(2)
const m = await import(plugin + '/src/policy.ts')
const file = typeof m.readSettings === 'function' ? await m.readSettings(settingsPath) : undefined
const resolved = await m.resolveMode({ env: undefined, file, path: settingsPath })  // no OS_OPTICS_DESIGN_MODE
process.stdout.write(JSON.stringify({ mode: typeof resolved === 'string' ? resolved : resolved.mode }))
"""


def plugin_policy() -> tuple[str, Path] | None:
    """(Node.js, the plugin package) when OSO_TEST_HARNESS_PLUGIN names a plugin with the policy module (src/policy.ts)
    and a Node.js is there; None otherwise."""
    tools = payload_tools()
    node = shutil.which("node") if tools is None else str(tools[0] / "bin" / "node")
    if not HARNESS_PLUGIN or node is None or not (Path(HARNESS_PLUGIN) / "src" / "policy.ts").is_file():
        return None
    return node, Path(HARNESS_PLUGIN).resolve()


def plugin_reads(data: Path, tmp_path: Path) -> str | None:
    """The mode the plugin's own resolver (policy.ts resolveMode, env aside) reads from ``data``'s settings file,
    None without the plugin (plugin_policy)."""
    found = plugin_policy()
    if found is None:
        return None
    driver = tmp_path / "policy-driver.mjs"
    driver.write_text(POLICY_DRIVER, encoding="utf-8")
    done = subprocess.run([found[0], str(driver), str(found[1]), str(data / SETTINGS)], capture_output=True,
                          timeout=60, env={k: v for k, v in os.environ.items() if k != "OS_OPTICS_DESIGN_MODE"})
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return json.loads(done.stdout)["mode"]


def check_after_import(data: Path, tmp_path: Path, expected: str) -> None:
    """The next start runs ``expected`` from the settings file alone (no migration left), and the Kit's and the
    plugin's resolvers (when there) read the same."""
    start = next_start(data)
    assert start == {"mode": expected, "migrates": False}, start
    for reader in (kit_reads(data), plugin_reads(data, tmp_path)):
        assert reader in (None, expected), reader


# ------------------------------------------------------------------------------------------------- folders

def older_folder(root: Path, mode_file: str | None, profile_mode: str = "user-directed") -> Path:
    """An OS Optics 1.0 portable folder (the v1 layout) whose workbench saved ``profile_mode`` and whose settings file
    holds ``mode_file`` (None: no settings file)."""
    make_bundle(root, "1.0.0")
    bundle = oso_launcher.Bundle(root)
    bundle.prepare_data()
    bundle.default_workspace()
    files = {"dsh/profiles/web/cordis.patch.yml": layer([
        design_mode(profile_mode),
        models_entry(**{"lab-gateway": route("lab-gateway", "LAB_GATEWAY_API_KEY", "lab", "lab-model")}),
        default_model("lab-gateway", "lab-model")])}
    if mode_file is not None:
        files[SETTINGS] = mode_file
    write_tree(bundle.data, files)
    if mode_file is None:
        (bundle.data / SETTINGS).unlink(missing_ok=True)
    return root


def desktop_folder(tmp_path: Path, own_file: str | None, profile_mode: str | None = "autonomous",
                   helper: bool = False) -> oso_launcher.Bundle:
    """The desktop app: an earlier plugin saved ``profile_mode`` in its entry beside the lead preset (None: never
    started, no entry and no preset choice); ``own_file`` is its settings file (None: none, the mode was never
    chosen)."""
    root = make_bundle(tmp_path / "Programs" / "OS Optics", "1.1.0", helper=helper)
    bundle = oso_launcher.Bundle(root, tmp_path / "用户 数据" / "OS Optics", shell="desktop")
    bundle.prepare_data()
    bundle.default_workspace()
    entries = [] if profile_mode is None else [design_mode(profile_mode), preset_registry("os-optics-lead")]
    write_tree(bundle.data, {PROFILE: layer(entries)} if entries else {})
    if own_file is not None:
        write_tree(bundle.data, {SETTINGS: own_file})
    return bundle


def import_and_undo(new: oso_launcher.Bundle, source: Path, tmp_path: Path, expected: str, result: str) -> dict:
    """Import ``source`` in-app, check the design mode the next start runs and what the report says, then undo and
    check this folder is as before. Returns the report."""
    before = snapshot(new.data, RUNTIME)
    start_before = next_start(new.data)
    request(new.data, action="import", source=str(source))
    done = desktop_start(new)["import"]
    assert done["state"] == "done", done
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    check_after_import(new.data, tmp_path, expected)
    reported = report["design_mode"]
    assert reported["after"] == expected and reported["result"] == result, reported
    assert reported["before"] == start_before["mode"]
    if result == "kept":  # the settings layer's entry is reported kept too, or was never there to take
        assert "os-optics-workbench" not in ((report.get("settings") or {}).get("added") or [])
    request(new.data, action="rollback", import_id=done["import_id"])
    assert desktop_start(new)["import"]["state"] == "rolled-back"
    status = status_of(new.data, done["import_id"])
    assert not [item for item in status["kept_changed"] if item["path"] in (SETTINGS, PROFILE)], status
    assert snapshot(new.data, RUNTIME) == before
    assert next_start(new.data) == start_before
    return report


def saved_mode(data: Path) -> str | None:
    return json.loads((data / SETTINGS).read_text(encoding="utf-8")).get("design_mode")


# ------------------------------------------------------------------------------------------------- the matrix

@pytest.mark.parametrize("older_file", [True, False], ids=["older-with-settings", "older-without-settings"])
@pytest.mark.parametrize("helper", [True, False], ids=["yaml-helper", "entry-fallback"])
def test_a_folder_that_chose_its_design_mode_keeps_it_after_the_import_and_the_next_start(tmp_path, no_viewer,
                                                                                         older_file, helper):
    # the older folder runs User-Directed from its file, or (no file) through the migration of its profile entry
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed") if older_file else None)
    new = desktop_folder(tmp_path, kit_settings("autonomous"), helper=helper)
    older_before = full_snapshot(older)
    report = import_and_undo(new, older, tmp_path, "autonomous", "kept")
    assert report["design_mode"]["older"] == "user-directed"
    if older_file:  # the older value is kept aside, never dropped
        assert (Path(report["conflicts_folder"]) / SETTINGS).is_file()
    assert full_snapshot(older) == older_before


@pytest.mark.parametrize("profile_mode", [None, "autonomous"], ids=["never-started", "started-on-the-default"])
@pytest.mark.parametrize("older_file", [True, False], ids=["older-with-settings", "older-without-settings"])
@pytest.mark.parametrize("helper", [True, False], ids=["yaml-helper", "entry-fallback"])
def test_a_folder_that_never_chose_a_design_mode_takes_the_older_folders(tmp_path, no_viewer, profile_mode,
                                                                         older_file, helper):
    """A start on the default is no choice: the older folder's User-Directed (from its file, or from its profile
    entry, which the older folder's own next start would migrate) comes into this folder's file."""
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed") if older_file else None)
    new = desktop_folder(tmp_path, None, profile_mode=profile_mode, helper=helper)
    report = import_and_undo(new, older, tmp_path, "user-directed", "older")
    assert report["design_mode"]["older"] == "user-directed" and report["design_mode"]["own"] is False


def test_other_settings_of_the_older_file_are_added_without_overwriting_this_folders(tmp_path, no_viewer):
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed", units="mm", grid="fine"))
    new = desktop_folder(tmp_path, kit_settings("autonomous", units="inch"))
    request(new.data, action="import", source=str(older))
    done = desktop_start(new)["import"]
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    doc = json.loads((new.data / SETTINGS).read_text(encoding="utf-8"))
    assert doc["design_mode"] == "autonomous" and doc["units"] == "inch" and doc["grid"] == "fine"
    file = report["design_mode"]["file"]
    assert file["added_keys"] == ["grid"] and file["kept_keys"] == ["units"]
    check_after_import(new.data, tmp_path, "autonomous")
    request(new.data, action="rollback", import_id=done["import_id"])
    desktop_start(new)
    assert (new.data / SETTINGS).read_text(encoding="utf-8") == kit_settings("autonomous", units="inch")


def test_a_folder_without_a_settings_file_gets_the_older_files_mode_and_other_settings(tmp_path, no_viewer):
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed", grid="fine"))
    new = desktop_folder(tmp_path, None)
    request(new.data, action="import", source=str(older))
    report = json.loads(Path(desktop_start(new)["import"]["report"]).read_text(encoding="utf-8"))
    doc = json.loads((new.data / SETTINGS).read_text(encoding="utf-8"))
    assert doc.get("grid") == "fine" and doc.get("design_mode") == "user-directed"
    assert report["design_mode"]["result"] == "older"
    check_after_import(new.data, tmp_path, "user-directed")


def test_this_folders_own_settings_file_decides_even_when_its_profile_has_no_entry_yet(tmp_path, no_viewer):
    """`os-optics-kit mode set` in a folder whose app never started: the file is its own choice."""
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed"))
    new = desktop_folder(tmp_path, kit_settings("autonomous"), profile_mode=None)
    request(new.data, action="import", source=str(older))
    report = json.loads(Path(desktop_start(new)["import"]["report"]).read_text(encoding="utf-8"))
    assert report["design_mode"]["result"] == "kept" and report["design_mode"]["after"] == "autonomous"
    check_after_import(new.data, tmp_path, "autonomous")


def test_an_unreadable_settings_file_runs_the_default_and_is_never_rewritten(tmp_path, no_viewer):
    """The Kit's precedence: an unreadable file gives the default, whatever an older plugin saved in the profile;
    the import leaves the file as it is and keeps the older one aside."""
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed", grid="fine"))
    new = desktop_folder(tmp_path, "{ not json", profile_mode="user-directed")
    assert next_start(new.data)["mode"] == "autonomous"
    report = import_and_undo(new, older, tmp_path, "autonomous", "kept")
    assert report["design_mode"]["own"] is True
    request(new.data, action="import", source=str(older))
    assert desktop_start(new)["import"]["state"] == "done"
    assert (new.data / SETTINGS).read_text(encoding="utf-8") == "{ not json"


def test_a_migration_this_folder_still_owes_is_its_own_choice_and_lands_in_the_file(tmp_path, no_viewer):
    """An older plugin saved User-Directed in this folder's profile and the file has none: that is this folder's
    choice (its next start migrates it), so it stays against the older folder's Autonomous, and the import writes it
    into the file so that the file alone decides; Undo takes the file away again."""
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("autonomous", grid="fine"), "autonomous")
    new = desktop_folder(tmp_path, None, profile_mode="user-directed")
    assert next_start(new.data) == {"mode": "user-directed", "migrates": True}
    report = import_and_undo(new, older, tmp_path, "user-directed", "kept")
    assert report["design_mode"]["own"] is True
    assert not (new.data / SETTINGS).exists()  # undone: the migration is still owed, as before the import


def test_an_older_profile_entry_never_overrides_the_older_folders_unreadable_file(tmp_path, no_viewer):
    """The older folder's own start runs the default (its file is unreadable), so that is what this folder gets,
    even though the older profile entry, merged into this folder's layer, says User-Directed."""
    older = older_folder(tmp_path / "旧版 OS Optics", "{ not json", profile_mode="user-directed")
    new = desktop_folder(tmp_path, None, profile_mode=None, helper=payload_tools() is not None)
    report = import_and_undo(new, older, tmp_path, "autonomous", "identical")
    assert report["design_mode"]["older"] == "autonomous"


def test_the_summary_says_which_design_mode_is_in_force(tmp_path, no_viewer):
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed"))
    report = {"design_mode": {"before": "autonomous", "older": "user-directed", "after": "autonomous",
                              "result": "kept"}}
    for lang, kept in (("en", "Autonomous"), ("zh-CN", "自主设计")):
        line = oso_launcher.design_mode_line(report, lang)
        assert kept in line and ("User-directed" if lang == "en" else "用户主导") in line
    report["design_mode"] |= {"result": "older", "after": "user-directed"}
    assert "User-directed" in oso_launcher.design_mode_line(report, "en")
    assert oso_launcher.design_mode_line({"design_mode": None}, "en") is None
    assert older.is_dir()


@pytest.mark.parametrize("lang", ["en", "zh-CN"])
@pytest.mark.parametrize("own", [True, False], ids=["kept", "older"])
def test_the_desktop_summary_names_the_design_mode_in_force(tmp_path, no_viewer, monkeypatch, capsys, lang, own):
    monkeypatch.setenv("OSO_LANG", lang)
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", None)
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed"))
    new = desktop_folder(tmp_path, kit_settings("autonomous") if own else None)
    request(new.data, action="import", source=str(older))
    capsys.readouterr()
    assert desktop_start(new)["import"]["state"] == "done"
    lines = capsys.readouterr().err.splitlines()
    autonomous, user_directed = (("Autonomous", "User-directed") if lang == "en" else ("自主设计", "用户主导"))
    design_word = "design mode" if lang == "en" else "设计模式"
    [mode_line] = [line for line in lines if design_word in line.lower()]
    if own:  # this folder's mode first, the older folder's named after it
        assert autonomous in mode_line and mode_line.index(autonomous) < mode_line.index(user_directed)
    else:  # the older folder's mode is the one in force; this folder had none to keep
        assert user_directed in mode_line and autonomous not in mode_line
    assert saved_mode(new.data) == ("autonomous" if own else "user-directed")


def test_the_plugins_policy_reads_an_imported_file_as_the_launcher_reports_it(tmp_path, no_viewer):
    if plugin_policy() is None:
        pytest.skip("OSO_TEST_HARNESS_PLUGIN names no Harness plugin package with src/policy.ts (and Node.js)")
    for own, expected in ((kit_settings("autonomous"), "autonomous"), (None, "user-directed")):
        case = tmp_path / ("own" if own else "none")
        older = older_folder(case / "旧版 OS Optics", kit_settings("user-directed"))
        new = desktop_folder(case, own)
        request(new.data, action="import", source=str(older))
        assert desktop_start(new)["import"]["state"] == "done"
        assert plugin_reads(new.data, case) == expected


# ------------------------------------------------------------------------------------------------- the real v1 folder

def real_older(tmp_path: Path, with_settings: bool) -> tuple[Path, Path]:
    """(the folder to import, its data folder): the real v1.0.0 folder (only read), or a copy of its data folder
    without its settings file."""
    if not OLDER_V1:
        pytest.skip("OSO_TEST_OLDER_V1 names no unpacked OS Optics 1.0.0 portable folder")
    root = Path(OLDER_V1)
    if with_settings:
        return root, root / "data"
    copy = tmp_path / root.name
    copy.mkdir()
    for name in ("versions.lock.json", "SHA256SUMS", "build-info.json"):
        if (root / name).is_file():
            shutil.copy2(root / name, copy / name)
    shutil.copytree(root / "data", copy / "data", symlinks=True,
                    ignore=shutil.ignore_patterns("pycache", "opensci", "__pycache__"))
    (copy / "data" / SETTINGS).unlink()
    return copy / "data", copy / "data"


def older_runs(older_data: Path) -> str:
    """The mode the older folder's own next start would run (its web profile's old entry and its settings file)."""
    saved = None
    profile = older_data / "dsh" / "profiles" / "web" / "cordis.patch.yml"
    split = oso_launcher.split_patch_entries(profile.read_text(encoding="utf-8")) if profile.is_file() else None
    for entry_id, block in split[1] if split else ():
        if entry_id == "os-optics-workbench":
            found = re.search(r"^\s+designMode\s*:\s*['\"]?([^'\"\n#]+?)['\"]?\s*$", block, re.MULTILINE)
            saved = mode_name(found.group(1)) if found else None
    try:
        text = (older_data / SETTINGS).read_bytes().decode("utf-8")
        doc = json.loads(text.lstrip("﻿")) if text.strip() else {}
        doc = doc if isinstance(doc, dict) else None
        missing = False
    except FileNotFoundError:
        doc, missing = None, True
    except (OSError, ValueError):
        doc, missing = None, False
    if saved == "user-directed" and (missing or doc is not None and "design_mode" not in doc):
        return "user-directed"
    return mode_name((doc or {}).get("design_mode")) or "autonomous"


@pytest.mark.parametrize("own", [None, "autonomous"], ids=["this-without-settings", "this-with-settings"])
@pytest.mark.parametrize("with_settings", [True, False], ids=["older-with-settings", "older-without-settings"])
def test_the_real_v1_folder_leaves_the_design_mode_its_report_names(tmp_path, no_viewer, own, with_settings):
    if payload_tools() is None:
        pytest.skip(NO_HELPER)
    older, older_data = real_older(tmp_path, with_settings)
    older_before = full_snapshot(older_data)
    older_mode = older_runs(older_data)
    new = desktop_folder(tmp_path, kit_settings(own) if own else None, helper=True)
    expected = "autonomous" if own else older_mode
    result = "identical" if older_mode == "autonomous" else "kept" if own else "older"
    report = import_and_undo(new, older, tmp_path, expected, result)
    assert report["design_mode"]["older"] == older_mode
    assert full_snapshot(older_data) == older_before
