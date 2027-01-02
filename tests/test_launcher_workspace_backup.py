"""Going back from the 0.4 runtime to OS Optics 1.2.0 on the same data folder (os-optics-agent#147): the runtime's
first 0.4 start rewrites the workspace list (dsh/storages/workspace.json) to version 3, which dsh 0.3 refuses
(``version-mismatch``) and then starts no workspace service. Every start first keeps a copy of a version 2 list in
oso/backup/workspace-v2.json, never over an earlier copy and never touching the list itself; the copy is not
imported and is harmless when absent. Folder names hold Chinese characters and spaces."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from test_launcher_import_workspaces import (load, make_bundle, oso_launcher, record, run_import, save, started,
                                             workspace_list, workspace_list_v3, workspace_of)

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
    report = bundle.prepare_data()
    assert report["workspace_backup"] == str(bundle.data / BACKUP)
    assert (bundle.data / BACKUP).read_bytes() == before and list_bytes(bundle) == before  # the list is untouched
    assert not (bundle.data / (BACKUP + oso_launcher.STAGED_SUFFIX)).exists()
    oso_launcher.announce_data(bundle, report)
    said = capsys.readouterr().out
    assert BACKUP.split("/")[-1] in said and "workspace.json" in said
    # the 0.4 runtime rewrites the list at its start; the next start keeps the copy as it was and says nothing
    save(bundle.data, workspace_list_v3({"w-1": record(workspace_of(bundle), ["s1"])}, default="w-1"))
    again = bundle.prepare_data()
    assert again["workspace_backup"] is None and (bundle.data / BACKUP).read_bytes() == before
    oso_launcher.announce_data(bundle, again)
    assert "workspace-v2" not in capsys.readouterr().out


def test_an_earlier_copy_is_never_replaced(bundle):
    (bundle.data / BACKUP).parent.mkdir(parents=True, exist_ok=True)
    (bundle.data / BACKUP).write_bytes(b'{"kept": true}')
    save(bundle.data, workspace_list({"w-2": record(workspace_of(bundle), ["s2"])}))
    assert bundle.prepare_data()["workspace_backup"] is None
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
    assert bundle.prepare_data()["workspace_backup"] is None and not (bundle.data / BACKUP).exists()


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
    bundle.prepare_data()
    assert oso_launcher.new_numbered_folder(bundle.data / oso_launcher.BACKUP_DIR).name == "1"


def test_the_copy_stays_in_the_older_folder_on_an_import(tmp_path):
    """--import-data never carries an older folder's oso/backup/ (the copy is that folder's own way back)."""
    old = started(make_bundle(tmp_path / "旧版 OS Optics", "1.3.0"))
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}, default="w-old"))
    old.prepare_data()
    assert (old.data / BACKUP).is_file()
    new = oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics", "1.3.0"))
    report = run_import(new, old.root)
    assert not (new.data / BACKUP).exists()
    assert not any(rel.startswith("oso/backup") for rel in report.get("copied", []))
    # the import left a version 2 list here: the next start of this folder keeps its own copy of it
    assert load(new.data)["unit"]["version"] == 2
    assert new.prepare_data()["workspace_backup"] == str(new.data / BACKUP)
    assert json.loads((new.data / BACKUP).read_text(encoding="utf-8"))["unit"]["version"] == 2
    assert os.path.realpath(old.data / BACKUP) != os.path.realpath(new.data / BACKUP)
    assert Path(old.data / BACKUP).is_file()
