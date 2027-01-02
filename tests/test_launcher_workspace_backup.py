"""Going back from the 0.4 runtime to OS Optics 1.2.0 on the same data folder (os-optics-agent#147): the runtime's
first 0.4 start rewrites the workspace list (dsh/storages/workspace.json) to version 3, which dsh 0.3 refuses
(``version-mismatch``) and then starts no workspace service. Every start keeps a copy of a version 2 list in
oso/backup/workspace-v2.json just before it starts the runtime (after an in-app import, which may bring the list),
replacing an older copy with a newer version 2 list (the newest state 1.2.0 can read) and never touching the list
itself; --import-data starts no runtime and makes none. The
copy is not imported and is harmless when absent. Folder names hold Chinese characters and spaces."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from test_launcher_import_request import desktop_bundle, desktop_start, no_viewer, older, request
from test_launcher_import_workspaces import (load, make_bundle, oso_launcher, record, save, started,
                                             workspace_list, workspace_list_v3, workspace_of)

__all__ = ["no_viewer", "older"]  # fixtures

BACKUP = "oso/backup/workspace-v2.json"


@pytest.fixture
def bundle(tmp_path) -> oso_launcher.Bundle:
    return started(make_bundle(tmp_path / "我的 OS Optics (1.3.0)", "1.3.0"))


def list_bytes(bundle) -> bytes:
    return (bundle.data / oso_launcher.WORKSPACE_STORAGE).read_bytes()


def test_the_backup_path_is_a_product_backup_that_is_never_imported():
    assert oso_launcher.WORKSPACE_STORAGE_V2_BACKUP == BACKUP
    row = next(r for r in oso_launcher.USER_SPACE if r["asset"] == "backups")
    assert any(BACKUP.startswith(p) for p in row["paths"]) and row["imported"] is False
    assert not any(BACKUP == root or BACKUP.startswith(f"{root}/") for root in oso_launcher.IMPORT_ROOTS)
    assert not any(BACKUP.startswith(p.rstrip("/")) for p in oso_launcher.MANAGED_PATHS)


def test_a_version_2_list_is_copied_before_the_first_start_and_left_as_it_is(bundle, capsys):
    save(bundle.data, workspace_list({"w-1": record(workspace_of(bundle), ["s1"], title="我的 光学 项目")},
                                     default="w-1"))
    before = list_bytes(bundle)
    bundle.prepare_data()
    assert not (bundle.data / BACKUP).exists()  # only a start that runs the runtime makes it
    made = oso_launcher.keep_workspace_list_before_the_runtime(bundle)
    assert made == str(bundle.data / BACKUP)
    assert (bundle.data / BACKUP).read_bytes() == before and list_bytes(bundle) == before  # the list is untouched
    assert not (bundle.data / (BACKUP + oso_launcher.STAGED_SUFFIX)).exists()
    said = capsys.readouterr().out
    assert BACKUP.split("/")[-1] in said and "workspace.json" in said
    # the 0.4 runtime rewrites the list at its start; the next start keeps the copy as it was and says nothing
    save(bundle.data, workspace_list_v3({"w-1": record(workspace_of(bundle), ["s1"])}, default="w-1"))
    assert oso_launcher.keep_workspace_list_before_the_runtime(bundle) is None
    assert (bundle.data / BACKUP).read_bytes() == before
    assert "workspace-v2" not in capsys.readouterr().out


def test_a_newer_version_2_list_replaces_an_older_copy(bundle):
    (bundle.data / BACKUP).parent.mkdir(parents=True, exist_ok=True)
    (bundle.data / BACKUP).write_bytes(b'{"older": true}')
    save(bundle.data, workspace_list({"w-2": record(workspace_of(bundle), ["s2"])}))
    before = list_bytes(bundle)
    assert oso_launcher.keep_workspace_list_backup(bundle.data) == str(bundle.data / BACKUP)
    assert (bundle.data / BACKUP).read_bytes() == before and list_bytes(bundle) == before


def test_going_back_twice_keeps_workspaces_added_in_between(bundle):
    """Upgrade, go back, add a workspace in 1.2.0, upgrade again, go back again: the second copy holds that workspace."""
    save(bundle.data, workspace_list({"w-1": record(workspace_of(bundle), ["s1"])}))
    assert oso_launcher.keep_workspace_list_backup(bundle.data)
    save(bundle.data, workspace_list_v3({"w-1": record(workspace_of(bundle), ["s1"])}))  # the runtime migrated it
    assert oso_launcher.keep_workspace_list_backup(bundle.data) is None
    (bundle.data / oso_launcher.WORKSPACE_STORAGE).write_bytes((bundle.data / BACKUP).read_bytes())  # went back
    save(bundle.data, workspace_list({"w-1": record(workspace_of(bundle), ["s1"]),
                                      "w-2": record(workspace_of(bundle), ["s2"])}))  # 1.2.0 added w-2
    second = list_bytes(bundle)
    assert oso_launcher.keep_workspace_list_backup(bundle.data) == str(bundle.data / BACKUP)
    assert (bundle.data / BACKUP).read_bytes() == second and b"w-2" in second


def test_a_version_3_list_never_touches_an_existing_copy(bundle):
    (bundle.data / BACKUP).parent.mkdir(parents=True, exist_ok=True)
    (bundle.data / BACKUP).write_bytes(b'{"kept": true}')
    save(bundle.data, workspace_list_v3({"w-2": record(workspace_of(bundle), ["s2"])}))
    assert oso_launcher.keep_workspace_list_before_the_runtime(bundle) is None
    assert (bundle.data / BACKUP).read_bytes() == b'{"kept": true}'


@pytest.mark.parametrize("content", [None, "", "{not json", json.dumps({"unit": {"name": "workspace", "version": 4}}),
                                     json.dumps({"unit": {"name": "other", "version": 2}}), "[]"])
def test_no_copy_without_a_version_2_list(bundle, content):
    storage = bundle.data / oso_launcher.WORKSPACE_STORAGE
    if content is not None:
        storage.parent.mkdir(parents=True, exist_ok=True)
        storage.write_text(content, encoding="utf-8")
    assert oso_launcher.keep_workspace_list_backup(bundle.data) is None
    assert not (bundle.data / BACKUP).exists() and not (bundle.data / "oso" / "backup" / "1").exists()
    if content is not None:
        assert storage.read_text(encoding="utf-8") == content


def test_a_version_3_list_gets_no_copy(bundle):
    save(bundle.data, workspace_list_v3({"w-1": record(workspace_of(bundle), ["s1"])}))
    assert oso_launcher.keep_workspace_list_before_the_runtime(bundle) is None and not (bundle.data / BACKUP).exists()


def test_a_copy_that_cannot_be_written_does_not_stop_the_start(bundle, monkeypatch):
    save(bundle.data, workspace_list({"w-1": record(workspace_of(bundle), ["s1"])}))
    before = list_bytes(bundle)

    def refuse(*_args, **_kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(oso_launcher.os, "replace", refuse)
    assert oso_launcher.keep_workspace_list_backup(bundle.data) is None
    assert not (bundle.data / BACKUP).exists() and list_bytes(bundle) == before
    assert not (bundle.data / (BACKUP + oso_launcher.STAGED_SUFFIX)).exists()


def test_a_numbered_backup_folder_is_still_numbered_beside_the_copy(bundle):
    save(bundle.data, workspace_list({"w-1": record(workspace_of(bundle), ["s1"])}))
    oso_launcher.keep_workspace_list_before_the_runtime(bundle)
    assert (bundle.data / BACKUP).is_file()
    assert oso_launcher.new_numbered_folder(bundle.data / oso_launcher.BACKUP_DIR).name == "1"


def test_the_copy_stays_in_the_older_folder_on_an_import(tmp_path):
    """--import-data never carries an older folder's oso/backup/ (the copy is that folder's own way back) and makes
    no copy itself, so a repeated import changes nothing (tools/oso_upgrade.py import-again)."""
    old = started(make_bundle(tmp_path / "旧版 OS Optics", "1.3.0"))
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}, default="w-old"))
    oso_launcher.keep_workspace_list_before_the_runtime(old)
    assert (old.data / BACKUP).is_file()
    new = oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics", "1.3.0"))
    for _ in range(2):
        code = oso_launcher.import_data(new, old.root)
        assert code == 0 and not (new.data / BACKUP).exists()
    report = json.loads(sorted((new.data / oso_launcher.IMPORTS_DIR).glob("*/report.json"))[0].read_text("utf-8"))
    assert not any(rel.startswith("oso/backup") for rel in report.get("copied", []))
    # the import left a version 2 list here: the first start of this folder keeps its own copy of it
    assert load(new.data)["unit"]["version"] == 2
    assert oso_launcher.keep_workspace_list_before_the_runtime(new) == str(new.data / BACKUP)
    assert json.loads((new.data / BACKUP).read_text(encoding="utf-8"))["unit"]["version"] == 2
    assert os.path.realpath(old.data / BACKUP) != os.path.realpath(new.data / BACKUP)
    assert Path(old.data / BACKUP).is_file()



def test_the_desktop_apps_start_keeps_the_copy_after_an_in_app_import_brought_the_list(tmp_path, older, no_viewer,
                                                                                       capsys):
    """The supervisor keeps the copy just before the app starts the runtime: after the in-app import that brought a
    version 2 list into a data folder without one, so the copy holds the imported records."""
    new = desktop_bundle(tmp_path, helper=False)
    (new.data / BACKUP).unlink()  # the fixture's first start made it; this data folder starts without a list
    (new.data / oso_launcher.WORKSPACE_STORAGE).unlink()
    request(new.data, action="import", source=str(older.root), lang="en")
    ready = desktop_start(new)
    assert ready["import"]["state"] == "done", ready["import"]
    imported = list_bytes(new)
    assert json.loads(imported)["unit"]["version"] == 2
    assert (new.data / BACKUP).read_bytes() == imported
    assert "workspace-v2.json" in capsys.readouterr().err
    desktop_start(new)  # a later start keeps that copy
    assert (new.data / BACKUP).read_bytes() == imported


@pytest.mark.parametrize("entry", ["folder", "backup", "staging"])
def test_workspace_backup_does_not_follow_links(bundle, tmp_path, entry):
    save(bundle.data, workspace_list({"w-1": record(workspace_of(bundle), ["s1"])}))
    backup = bundle.data / BACKUP
    staged = backup.with_name(backup.name + oso_launcher.STAGED_SUFFIX)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / backup.name
    target.write_bytes(b"untouched")
    link = {"folder": backup.parent, "backup": backup, "staging": staged}[entry]
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(outside if entry == "folder" else target, target_is_directory=entry == "folder")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows symlink privilege unavailable")
        raise
    made = oso_launcher.keep_workspace_list_before_the_runtime(bundle)
    assert target.read_bytes() == b"untouched" and list(outside.iterdir()) == [target]
    if entry == "staging":
        assert made == str(backup) and not backup.is_symlink() and not os.path.lexists(staged)
        assert backup.read_bytes() == list_bytes(bundle)
    else:
        assert made is None and link.is_symlink()
