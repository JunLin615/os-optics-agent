"""--import-data moves the absolute workspace paths with the data: the runtime's workspace list
(dsh/storages/workspace.json) and the launcher's record of created design trees (oso/tree-stores.json) name this
folder's workspace afterwards, with duplicate records merged, instead of the older folder's (a deleted or moved folder
left every earlier Session under a workspace that no longer exists). Folder names hold Chinese characters and spaces."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_import_workspaces", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

STORAGE = "dsh/storages/workspace.json"


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def make_bundle(root: Path, version: str) -> Path:
    write_tree(root, {"app/skills/optical-design/SKILL.md": "# optical-design\n",
                      "data/dsh/.env": "# defaults\n", "data/dsh/profiles/web/cordis.patch.yml": "[]\n",
                      "data/dsh/profiles/web/package.json": "{}", "data/oso/lan-model-hosts.txt": "# LAN hosts\n",
                      "workspace/AGENTS.md": f"instructions {version}\n"})
    (root / "versions.lock.json").write_text(json.dumps({"product": {"version": version}}), encoding="utf-8")
    lines = [f"{digest}  {rel}\n" for rel, digest in oso_bundle.tree_listing(root) if rel != "SHA256SUMS"]
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    return root


def record(path, sessions=(), title=None, created="2026-12-01T00:00:00.000Z", updated=None) -> dict:
    """One workspace record as the runtime writes it (observed on @deepseek-ai/dsh 0.2.2-rc.5)."""
    path = str(path)
    return {"path": path, "title": title or os.path.basename(path), "sessionIds": list(sessions),
            "createdAt": created, "updatedAt": updated or created}


def workspace_list(records: dict, default=None, **state) -> dict:
    doc = {"unit": {"name": "workspace", "version": 2},
           "global": {"initialized": True, "workspaceIds": list(records), "archivedSessionIds": [],
                      "pinnedSessionIds": []} | state,
           "tables": {"workspaces": records}}
    if default:
        doc["global"]["defaultWorkspaceId"] = default
    return doc


def save(data: Path, doc: dict) -> None:
    (data / STORAGE).parent.mkdir(parents=True, exist_ok=True)
    (data / STORAGE).write_text(json.dumps(doc, indent=2), encoding="utf-8")


def load(data: Path) -> dict:
    return json.loads((data / STORAGE).read_text(encoding="utf-8"))


def started(bundle_root: Path, data: Path | None = None) -> oso_launcher.Bundle:
    """A bundle after its first start: the data folder and the starter workspace exist."""
    bundle = oso_launcher.Bundle(bundle_root, data)
    bundle.prepare_data()
    bundle.default_workspace()
    return bundle


def workspace_of(bundle: oso_launcher.Bundle) -> str:
    return os.path.realpath(bundle.data / "workspace")


def run_import(bundle: oso_launcher.Bundle, source: Path) -> dict:
    return oso_launcher.import_user_data(bundle, oso_launcher.import_source_data(source).resolve())


@pytest.fixture
def old(tmp_path) -> oso_launcher.Bundle:
    return started(make_bundle(tmp_path / "旧版 OS Optics (1.0.0)", "1.0.0"))


@pytest.fixture
def new(tmp_path) -> oso_launcher.Bundle:
    return oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics (1.1.0)", "1.1.0"))


def paths(doc: dict) -> list[str]:
    return [doc["tables"]["workspaces"][wid]["path"] for wid in doc["global"]["workspaceIds"]]


def test_an_upgrade_names_this_folders_workspace_and_keeps_every_session(old, new):
    """The usual upgrade: the new folder was started once (its list names its own workspace), then the older one is
    imported. One record remains, this folder's, with the Sessions of both; the older folder is only read."""
    elsewhere = str(Path(old.root).parent / "其他 项目")
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1", "s2"], title="我的 光学 项目"),
                                   "w-else": record(elsewhere, ["s3"])}, default="w-old", pinnedSessionIds=["s2"]))
    old_list = (old.data / STORAGE).read_bytes()
    started(new.root)
    save(new.data, workspace_list({"w-new": record(workspace_of(new), ["s9"], created="2026-12-10T00:00:00.000Z")},
                                  default="w-new"))
    report = run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(new), elsewhere]  # a workspace outside the data folder stays as it is
    merged = doc["tables"]["workspaces"]["w-new"]
    assert merged["sessionIds"] == ["s9", "s1", "s2"]
    assert merged["title"] == "我的 光学 项目" and merged["createdAt"] == "2026-12-01T00:00:00.000Z"
    assert doc["global"]["defaultWorkspaceId"] == "w-new" and doc["global"]["pinnedSessionIds"] == ["s2"]
    assert doc["tables"]["workspaces"]["w-else"]["sessionIds"] == ["s3"]
    listed = report["workspace_list"]
    assert listed["status"] == "merged" and listed["moved_sessions"] == 2 and len(listed["merged"]) == 1
    assert STORAGE not in report["conflicts"]
    assert (old.data / STORAGE).read_bytes() == old_list  # the older folder still works as it did


def test_an_import_before_the_first_start_rewrites_the_copied_list(old, new):
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}, default="w-old"))
    report = run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(new)] and doc["tables"]["workspaces"]["w-old"]["sessionIds"] == ["s1"]
    assert report["workspace_list"]["status"] == "copied" and STORAGE in report["copied"]


def test_the_reproduced_stale_records_of_a_moved_and_upgraded_folder_become_one(old, new, tmp_path):
    """desktop-product review of 2026-12-15 (observed on OS Optics 1.0.0): the older folder was started, moved
    (started again at its new place: a second record) and imported; the list kept both older places beside the new
    one. A 1.0 data folder records no earlier places, so a record of a folder that no longer exists and ends in the
    same <data folder>/workspace is recognised as an earlier place too."""
    moved_away = str(tmp_path / "gone" / old.root.name / "data" / "workspace")  # where it was before the move
    unrelated = str(tmp_path / "gone" / "某个 项目")  # a missing folder that is no OS Optics workspace
    save(old.data, workspace_list({"a": record(workspace_of(old), ["s2"]), "b": record(moved_away, ["s1"]),
                                   "c": record(unrelated, ["s3"])}, default="b"))
    report = run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(new), unrelated]
    assert doc["tables"]["workspaces"]["a"]["sessionIds"] == ["s2", "s1"]
    assert doc["global"]["defaultWorkspaceId"] == "a"
    assert report["workspace_list"]["missing_places"] == [moved_away]


def test_a_moved_data_folder_is_recognised_by_its_recorded_places(tmp_path, new):
    """A separate data folder (OSO_DATA_DIR) renamed after its last start: its workspace's earlier place has another
    folder name, and the launcher's record of places (oso/workspace-locations.json) names it."""
    first = tmp_path / "旧 数据"
    old = started(make_bundle(tmp_path / "旧版", "1.0.0"), first)
    save(first, workspace_list({"w": record(workspace_of(old), ["s1"])}))
    recorded = oso_launcher.workspace_locations(first)
    assert recorded == [workspace_of(old)]
    moved = tmp_path / "旧 数据 (moved)"
    first.rename(moved)
    report = run_import(new, moved)
    assert paths(load(new.data)) == [workspace_of(new)]
    assert report["workspace_list"]["missing_places"] == []  # found through the record, not guessed
    assert [m[0] for m in report["workspace_list"]["moves"]][:2] == [os.path.realpath(moved / "workspace"),
                                                                     *recorded]


def test_this_folders_own_earlier_place_is_merged_too(old, new, tmp_path):
    """The new folder was started, moved, and only then the older one imported: its own list names its earlier
    place, which its record of places knows."""
    before = tmp_path / "before the move"
    shutil.copytree(new.root, before)
    earlier = started(before)
    save(earlier.data, workspace_list({"w-new": record(workspace_of(earlier), ["s9"])}))
    shutil.rmtree(new.root)
    before.rename(new.root)  # the moved folder: same data, other place
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}))
    run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(new)]
    assert doc["tables"]["workspaces"]["w-new"]["sessionIds"] == ["s9", "s1"]


def test_a_session_belongs_to_one_workspace_and_ids_never_clash(old, new):
    save(old.data, workspace_list({"same": record(workspace_of(old), ["s1", "s2"]),
                                   "x": record("/projects/x", ["s2", "s3"])}))
    started(new.root)
    save(new.data, workspace_list({"same": record("/projects/y", ["s4"])}))
    run_import(new, old.root)
    doc = load(new.data)
    workspaces = doc["tables"]["workspaces"]
    assert len(workspaces) == 3 and len(set(doc["global"]["workspaceIds"])) == 3
    owners = [sid for record_ in workspaces.values() for sid in record_["sessionIds"]]
    assert sorted(owners) == ["s1", "s2", "s3", "s4"]  # each Session listed once
    assert {r["path"] for r in workspaces.values()} == {"/projects/y", workspace_of(new), "/projects/x"}


def test_importing_again_changes_nothing(old, new):
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}))
    run_import(new, old.root)
    first = (new.data / STORAGE).read_bytes()
    report = run_import(new, old.root)
    assert (new.data / STORAGE).read_bytes() == first
    assert report["workspace_list"]["status"] == "unchanged" and STORAGE not in report["copied"]


@pytest.mark.parametrize("doc", [{"unit": {"name": "workspace", "version": 3}, "global": {}, "tables": {}},
                                 {"unit": {"name": "workspace", "version": 2}, "global": {},
                                  "tables": {"workspaces": {"w": {"title": "no path"}}}}],
                         ids=["future-version", "no-path"])
def test_an_unknown_format_is_imported_as_a_plain_file_and_said(old, new, doc, monkeypatch, capsys):
    save(old.data, doc)
    monkeypatch.setenv("OSO_ROOT", str(new.root))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old.root)]) == 0
    assert "Choose workspace" in capsys.readouterr().out
    assert load(new.data) == doc
    [report] = (new.data / "oso" / "i").glob("*/report.json")
    assert json.loads(report.read_text(encoding="utf-8"))["workspace_list"]["status"] == "unknown_format"


def test_the_summary_says_where_the_conversations_went(old, new, monkeypatch, capsys):
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1", "s2"])}))
    monkeypatch.setenv("OSO_ROOT", str(new.root))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old.root)]) == 0
    out = capsys.readouterr().out
    assert workspace_of(new) in out and workspace_of(old) in out
    assert "2 conversations were started in the older folder" in out and "start a new conversation" in out


def test_the_design_tree_record_follows_the_workspace(old, new):
    """oso/tree-stores.json is keyed by the absolute workspace path: the older folder's key moves with its design
    tree, so a fresh tree imported later is still recognised as fresh."""
    write_tree(old.data / "workspace" / ".os-optics", {"VERSION": "1\n", "nodes/n1.json": "{}"})
    old_key = oso_launcher.workspace_key(old.data / "workspace")
    record_file = old.data / oso_launcher.TREE_STORES_RECORD
    record_file.write_text(json.dumps({"schema": "os-optics-agent.tree-stores", "schema_version": 1,
                                       "stores": {old_key: "d" * 64, "/projects/x": "e" * 64}}), encoding="utf-8")
    report = run_import(new, old.root)
    assert report["tree"] == "imported"
    stores = new.created_tree_stores()
    assert stores == {oso_launcher.workspace_key(new.data / "workspace"): "d" * 64, "/projects/x": "e" * 64}


def test_relocation_is_by_whole_folder_names():
    moves = [("/a/data/workspace", "/b/data/workspace")]
    assert oso_launcher.relocate_path("/a/data/workspace", moves) == "/b/data/workspace"
    assert oso_launcher.relocate_path("/a/data/workspace/sub", moves) == os.path.join("/b/data/workspace", "sub")
    assert oso_launcher.relocate_path("/a/data/workspace2", moves) is None
    assert oso_launcher.relocate_path("/elsewhere", moves) is None


def test_an_import_whose_paths_pass_the_windows_limit_stops_before_copying(old, new):
    """The runtime stores each conversation in dsh/sessions/--<the workspace's full path, encoded>--/session-<id>/
    (observed on @deepseek-ai/dsh-session-persistence-jsonl 0.2.2-rc.5), so a deep folder counts twice. Without
    Windows long paths Python stops at MAX_PATH: the import measures every path first and stops with a plain message
    instead of failing half-way."""
    key = "--" + workspace_of(old).replace(os.sep, "-").replace(" ", "~0020").strip("-") + "--"
    session = f"dsh/sessions/{key}/session-e11ba06b-e459-4dd8-83f4-5991711351cb/session.v4.jsonl.zstd"
    write_tree(old.data, {session: "zstd"})
    new.prepare_data()
    source = old.data.resolve()
    rels = oso_launcher._incoming_files(source, new.official_skills(), new.known_official_digests())[0]
    folder = new.data / oso_launcher.IMPORTS_DIR / "1"
    longest, path = oso_launcher.longest_import_path(source, new.data, folder, rels)
    assert session.replace("/", os.sep) in path
    with pytest.raises(oso_launcher.LaunchError) as caught:
        oso_launcher.import_user_data(new, source, max_path=longest - 1)
    assert caught.value.code == "IMPORT_PATH_TOO_LONG"
    assert caught.value.values == {"length": longest, "limit": longest - 1, "path": path}
    assert not (new.data / session).exists() and not (new.data / "dsh" / "sessions").exists()
    report = oso_launcher.import_user_data(new, source, max_path=longest)  # within the limit: imported
    assert (new.data / session).read_text(encoding="utf-8") == "zstd" and session in report["copied"]
