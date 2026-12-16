"""The design mode across an import is one decision (prd15 wave 3, EVMIG3 NEW-1).

The workbench keeps the design mode in two places: its profile entry (``os-optics-workbench``, ``config.designMode``)
and the Kit user settings file (``<data>/oso/settings.json``, ``design_mode``). On each start the plugin's first sync
lets a readable settings file decide (no ``design_mode`` there: the default, autonomous) and rewrites the profile
entry to match, moving the default preset on a switch (Harness packages/dsh-plugin-os-optics/src/design-mode.ts,
DesignModeSync.step, the ``this.mode === undefined`` branch). So whatever the import reports about the design mode
must be what that first sync finds afterwards:

- this folder has its own design mode (the plugin's entry in its settings layer, or a design_mode in its settings
  file): it stays, and the older file's design_mode is not taken; the older file's other keys are added where this
  folder lacks them, never overwriting this folder's;
- this folder never had one (an import into a folder never started): the older folder's mode comes with its file;
- the report says which (``design_mode``), and Undo takes the file back.

The older folder is the OS Optics 1.0 layout (data/dsh/profiles/web/cordis.patch.yml and data/oso/settings.json, as
the real v1.0.0 folder has them). Set OSO_TEST_OLDER_V1 to a real unpacked v1.0.0 portable folder
(OSO-1.0.0-linux-x64, only read: it is checked to stay byte- and mtime-identical) to run the same matrix on it; set
OSO_TEST_HARNESS_PLUGIN to the Harness plugin package (packages/dsh-plugin-os-optics) to run the plugin's own first
sync (design-mode.ts, loaded by Node.js with type stripping) on the imported folder as well. Without them those
tests skip, saying so. No model is contacted."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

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


# ------------------------------------------------------------------------------------------------- the plugin's sync

ALIASES = {"autonomous": "autonomous", "自主设计": "autonomous", "user-directed": "user-directed",
           "user_directed": "user-directed", "userdirected": "user-directed", "用户主导": "user-directed"}


def mode_name(value) -> str | None:
    """design-mode.ts normalizeMode."""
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


def first_sync(data: Path) -> dict:
    """What the plugin's first sync after a start does in ``data`` (design-mode.ts DesignModeSync.step with
    ``mode === undefined``, then presetChange): the mode in force, whether it rewrites the profile's saved mode, and
    the default-preset change it makes ({"set"}, {"unset"} or None)."""
    saved = mode_name(entry_config(data, "os-optics-workbench").get("designMode"))
    path = data / SETTINGS
    try:
        text = path.read_bytes().decode("utf-8")
        doc = json.loads(text.lstrip("\ufeff")) if text.strip() else {}
        state = "ok" if isinstance(doc, dict) else "unreadable"
    except FileNotFoundError:
        state, doc = "missing", None
    except (OSError, ValueError):
        state, doc = "unreadable", None
    from_file = mode_name(doc.get("design_mode")) if state == "ok" else None
    mode = (saved or "autonomous") if state == "unreadable" else (from_file or "autonomous")
    switched = saved is not None and saved != mode
    selected = entry_config(data, "agent-preset-registry").get("selectedDefault")
    change = None
    if mode == "autonomous":
        if selected is None or (switched and selected == "standard"):
            change = {"set": "os-optics-lead"}
    elif switched and selected == "os-optics-lead":
        change = {"unset": True}
    return {"mode": mode, "rewrites_profile": saved != mode, "preset": change}


SYNC_DRIVER = r"""
const [plugin, settingsPath, saved, selected] = process.argv.slice(2)
const m = await import(plugin + '/src/design-mode.ts')
const writes = []
const presets = []
const ports = {
  readVolatile: () => saved === '' ? undefined : saved,
  writeVolatile: async (mode) => { writes.push(mode) },
  readFile: () => m.readSettings(settingsPath),
  writeFile: async (mode) => { writes.push('file:' + mode); return true },
  selectedDefault: () => selected === '' ? undefined : selected,
  setDefault: async (change) => { presets.push(change) },
  leadAvailable: async () => true,
  warn: () => {},
}
const sync = new m.DesignModeSync(ports)
await sync.sync()
process.stdout.write(JSON.stringify({ mode: sync.current, writes, presets }))
"""


def plugin_first_sync(data: Path, tmp_path: Path) -> dict | None:
    """The plugin's own first sync (its design-mode.ts) on ``data``, when OSO_TEST_HARNESS_PLUGIN and a Node.js that
    strips types are there; None otherwise."""
    tools = payload_tools()
    node = shutil.which("node") if tools is None else str(tools[0] / "bin" / "node")
    if not HARNESS_PLUGIN or node is None:
        return None
    driver = tmp_path / "first-sync.mjs"
    driver.write_text(SYNC_DRIVER, encoding="utf-8")
    saved = mode_name(entry_config(data, "os-optics-workbench").get("designMode")) or ""
    selected = entry_config(data, "agent-preset-registry").get("selectedDefault") or ""
    done = subprocess.run([node, str(driver), str(Path(HARNESS_PLUGIN).resolve()), str(data / SETTINGS), saved,
                           selected], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return json.loads(done.stdout)


def check_after_start(data: Path, tmp_path: Path, expected: str) -> None:
    """The next start runs ``expected`` and the plugin does not switch the mode the profile saved (so it neither
    rewrites the profile's mode nor moves the default preset); a profile without a saved mode (never started) only
    gets the plugin's usual first-start writes."""
    saved = mode_name(entry_config(data, "os-optics-workbench").get("designMode"))
    sync = first_sync(data)
    assert sync["mode"] == expected and not (saved is not None and sync["rewrites_profile"]), sync
    if saved is not None:
        assert sync["preset"] is None, sync
    real = plugin_first_sync(data, tmp_path)
    if real is not None:
        assert real["mode"] == expected, real
        if saved is not None:
            assert real["writes"] == [] and real["presets"] == [], real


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
    """The desktop app after its first start: the plugin saved ``profile_mode`` in its entry (None: never started,
    no entry and no preset choice) beside the lead preset; ``own_file`` is its settings file (None: never saved one,
    as when the mode was never switched)."""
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
    mode_before = first_sync(new.data)["mode"]
    request(new.data, action="import", source=str(source))
    done = desktop_start(new)["import"]
    assert done["state"] == "done", done
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    check_after_start(new.data, tmp_path, expected)
    reported = report["design_mode"]
    assert reported["after"] == expected and reported["result"] == result, reported
    assert reported["before"] == mode_before
    if result == "kept":  # the settings layer's entry is reported kept too, or was never there to take
        assert "os-optics-workbench" not in ((report.get("settings") or {}).get("added") or [])
    request(new.data, action="rollback", import_id=done["import_id"])
    assert desktop_start(new)["import"]["state"] == "rolled-back"
    status = status_of(new.data, done["import_id"])
    assert not [item for item in status["kept_changed"] if item["path"] in (SETTINGS, PROFILE)], status
    assert snapshot(new.data, RUNTIME) == before
    check_after_start(new.data, tmp_path, mode_before)
    return report


# ------------------------------------------------------------------------------------------------- the matrix

@pytest.mark.parametrize("own", [None, "autonomous"], ids=["this-without-settings", "this-with-settings"])
@pytest.mark.parametrize("older_file", [True, False], ids=["older-with-settings", "older-without-settings"])
@pytest.mark.parametrize("helper", [True, False], ids=["yaml-helper", "entry-fallback"])
def test_a_folder_with_its_own_design_mode_keeps_it_after_the_import_and_the_next_start(tmp_path, no_viewer, own,
                                                                                       older_file, helper):
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed") if older_file else None)
    new = desktop_folder(tmp_path, kit_settings(own) if own else None, helper=helper)
    older_before = full_snapshot(older)
    report = import_and_undo(new, older, tmp_path, "autonomous", "kept" if older_file else "identical")
    if older_file:  # the older value is kept aside, never dropped
        assert (Path(report["conflicts_folder"]) / SETTINGS).is_file()
    assert full_snapshot(older) == older_before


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
    check_after_start(new.data, tmp_path, "autonomous")
    request(new.data, action="rollback", import_id=done["import_id"])
    desktop_start(new)
    assert (new.data / SETTINGS).read_text(encoding="utf-8") == kit_settings("autonomous", units="inch")


def test_a_folder_without_a_settings_file_gets_only_the_older_files_other_settings(tmp_path, no_viewer):
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed", grid="fine"))
    new = desktop_folder(tmp_path, None)
    request(new.data, action="import", source=str(older))
    report = json.loads(Path(desktop_start(new)["import"]["report"]).read_text(encoding="utf-8"))
    doc = json.loads((new.data / SETTINGS).read_text(encoding="utf-8"))
    assert doc.get("grid") == "fine" and "design_mode" not in doc
    assert report["design_mode"]["result"] == "kept"
    check_after_start(new.data, tmp_path, "autonomous")


@pytest.mark.parametrize("helper", [True, False], ids=["yaml-helper", "entry-fallback"])
def test_a_folder_that_never_chose_a_design_mode_takes_the_older_folders(tmp_path, no_viewer, helper):
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed"))
    new = desktop_folder(tmp_path, None, profile_mode=None, helper=helper)
    report = import_and_undo(new, older, tmp_path, "user-directed", "older")
    assert report["design_mode"]["older"] == "user-directed"


def test_this_folders_own_settings_file_decides_even_when_its_profile_has_no_entry_yet(tmp_path, no_viewer):
    """`os-optics-kit mode set` in a folder whose app never started: the file is its own choice."""
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed"))
    new = desktop_folder(tmp_path, kit_settings("autonomous"), profile_mode=None)
    request(new.data, action="import", source=str(older))
    report = json.loads(Path(desktop_start(new)["import"]["report"]).read_text(encoding="utf-8"))
    assert report["design_mode"]["result"] == "kept" and report["design_mode"]["after"] == "autonomous"
    assert first_sync(new.data)["mode"] == "autonomous"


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
def test_the_desktop_summary_never_says_the_design_mode_was_copied_when_it_was_kept(tmp_path, no_viewer, monkeypatch,
                                                                                    capsys, lang):
    monkeypatch.setenv("OSO_LANG", lang)
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", None)
    older = older_folder(tmp_path / "旧版 OS Optics", kit_settings("user-directed"))
    new = desktop_folder(tmp_path, None)
    request(new.data, action="import", source=str(older))
    capsys.readouterr()
    assert desktop_start(new)["import"]["state"] == "done"
    lines = capsys.readouterr().err.splitlines()
    kept, older_name = (("Autonomous", "User-directed") if lang == "en" else ("自主设计", "用户主导"))
    [mode_line] = [line for line in lines if kept in line]
    assert older_name in mode_line and mode_line.index(kept) < mode_line.index(older_name)
    design_word = "design mode" if lang == "en" else "设计模式"
    assert [line for line in lines if design_word in line.lower()] == [mode_line]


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


@pytest.mark.parametrize("own", [None, "autonomous"], ids=["this-without-settings", "this-with-settings"])
@pytest.mark.parametrize("with_settings", [True, False], ids=["older-with-settings", "older-without-settings"])
def test_the_real_v1_folder_leaves_this_folders_design_mode_and_lead_preset_in_place(tmp_path, no_viewer, own,
                                                                                    with_settings):
    if payload_tools() is None:
        pytest.skip(NO_HELPER)
    older, older_data = real_older(tmp_path, with_settings)
    older_before = full_snapshot(older_data)
    new = desktop_folder(tmp_path, kit_settings(own) if own else None, helper=True)
    report = import_and_undo(new, older, tmp_path, "autonomous", "kept" if with_settings else "identical")
    assert report["design_mode"]["older"] == ("user-directed" if with_settings else "autonomous")
    assert full_snapshot(older_data) == older_before
