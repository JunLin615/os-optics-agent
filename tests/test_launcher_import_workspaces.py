"""--import-data and the runtime's workspace list (dsh/storages/workspace.json, C3): the older folder's workspace keeps
its own record, marked as the older folder's, so the conversations started there stay listed (the runtime lists a
Session under a record only while the record's folder is the Session's own folder or that folder is missing, and drops
the others at its next change, durably); places that no longer exist (a moved folder's earlier place) are joined with
the folder they became; records of other folders stay exactly as they are. The launcher's record of created design
trees (oso/tree-stores.json) follows the design tree. Folder names hold Chinese characters and spaces."""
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
import stored_sessions  # noqa: E402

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


def runtime_listing(doc: dict, headers: dict[str, str]) -> dict[str, list[str]]:
    """{record path: the Sessions the runtime keeps listed under it}: a model of @deepseek-ai/dsh-workspace
    (dsh-v0.3.0-rc.2 entity.ts:110-112, index.ts:275 candidateMatches): a listed Session stays only while the realpath
    of its header cwd is the record's path, or its header cwd no longer exists. ``headers``: {session id: header cwd}."""
    kept = {}
    for wid in doc["global"]["workspaceIds"]:
        record_ = doc["tables"]["workspaces"][wid]
        kept[record_["path"]] = [sid for sid in record_["sessionIds"] if sid in headers and (
            not os.path.exists(headers[sid]) or os.path.realpath(headers[sid]) == record_["path"])]
    return kept


def test_an_upgrade_keeps_the_older_folders_record_so_its_sessions_stay_listed(old, new):
    """The usual upgrade: the new folder was started once (its list names its own workspace), then the older one is
    imported. The older folder's workspace keeps its record (its folder, its Sessions, a title that says it is the
    older folder's); this folder's record and an unrelated one are unchanged; the older folder is only read."""
    elsewhere = str(Path(old.root).parent / "其他 项目")
    older_records = {"w-old": record(workspace_of(old), ["s1", "s2"], title="我的 光学 项目"),
                     "w-else": record(elsewhere, ["s3"])}
    save(old.data, workspace_list(older_records, default="w-old", pinnedSessionIds=["s2"]))
    old_list = (old.data / STORAGE).read_bytes()
    started(new.root)
    mine = record(workspace_of(new), ["s9"], created="2026-12-10T00:00:00.000Z")
    save(new.data, workspace_list({"w-new": mine}, default="w-new"))
    report = run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(new), workspace_of(old), elsewhere]
    workspaces = doc["tables"]["workspaces"]
    assert workspaces["w-new"] == mine  # this folder's own record is untouched
    assert workspaces["w-else"] == older_records["w-else"]  # a workspace outside the older folder: copied unchanged
    kept = workspaces["w-old"]
    assert kept["path"] == workspace_of(old) and kept["sessionIds"] == ["s1", "s2"]
    assert "我的 光学 项目" in kept["title"] and kept["title"] != "我的 光学 项目"  # marked as the older folder's
    assert doc["global"]["defaultWorkspaceId"] == "w-new" and doc["global"]["pinnedSessionIds"] == ["s2"]
    listed = report["workspace_list"]
    assert listed["status"] == "merged" and listed["merged"] == [] and listed["rewritten"] == []
    assert listed["older_records"] == [{"id": "w-old", "path": workspace_of(old), "title": kept["title"],
                                        "sessions": 2, "read_only_intent": True}] and listed["older_sessions"] == 2
    assert STORAGE not in report["conflicts"]
    assert (old.data / STORAGE).read_bytes() == old_list  # the older folder still works as it did


def test_the_runtime_keeps_every_imported_session_listed_before_and_after_the_older_folder_goes(old, new, tmp_path):
    """Against the runtime's own rule (runtime_listing): with the older folder present, and after it was deleted,
    every Session of both folders stays listed under some record; the record moved onto this workspace (the round-one
    behaviour) would have lost the older Sessions at the runtime's next change."""
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1", "s2"])}, default="w-old"))
    started(new.root)
    save(new.data, workspace_list({"w-new": record(workspace_of(new), ["s9"])}, default="w-new"))
    run_import(new, old.root)
    headers = {"s1": workspace_of(old), "s2": workspace_of(old), "s9": workspace_of(new)}
    listed = runtime_listing(load(new.data), headers)
    assert sorted(sid for sessions in listed.values() for sid in sessions) == ["s1", "s2", "s9"]
    shutil.rmtree(old.root)  # the user deletes the older folder later
    listed = runtime_listing(load(new.data), headers)
    assert sorted(sid for sessions in listed.values() for sid in sessions) == ["s1", "s2", "s9"]


def test_an_import_before_the_first_start_copies_the_list_without_opening_the_older_workspace(old, new):
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}, default="w-old"))
    report = run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(old)] and doc["tables"]["workspaces"]["w-old"]["sessionIds"] == ["s1"]
    assert "defaultWorkspaceId" not in doc["global"]  # the app opens its own workspace, never the older folder's
    assert report["workspace_list"]["status"] == "copied" and STORAGE in report["copied"]


def test_the_stale_records_of_a_moved_older_folder_join_its_record(old, new, tmp_path):
    """desktop-product review of 2026-12-15 (observed on OS Optics 1.0.0): the older folder was started, moved
    (started again at its new place: a second record) and imported. A 1.0 data folder records no earlier places, so a
    record of a folder that no longer exists and ends in the same <data folder>/workspace is recognised as an earlier
    place: it joins the older folder's record (its Sessions' folder is missing, so the runtime keeps them listed)."""
    moved_away = str(tmp_path / "gone" / old.root.name / "data" / "workspace")  # where it was before the move
    unrelated = str(tmp_path / "gone" / "某个 项目")  # a missing folder that is no OS Optics workspace
    save(old.data, workspace_list({"a": record(workspace_of(old), ["s2"]), "b": record(moved_away, ["s1"]),
                                   "c": record(unrelated, ["s3"])}, default="b"))
    report = run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(old), unrelated]
    assert doc["tables"]["workspaces"]["a"]["sessionIds"] == ["s2", "s1"]
    assert doc["tables"]["workspaces"]["c"] == record(unrelated, ["s3"])
    assert report["workspace_list"]["missing_places"] == [moved_away]
    assert report["workspace_list"]["rewritten"] == [{"from": moved_away, "to": workspace_of(old), "sessions": 1}]
    headers = {"s1": moved_away, "s2": workspace_of(old), "s3": unrelated}
    assert sorted(s for v in runtime_listing(doc, headers).values() for s in v) == ["s1", "s2", "s3"]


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
    assert paths(load(new.data)) == [os.path.realpath(moved / "workspace")]
    assert report["workspace_list"]["missing_places"] == []  # found through the record, not guessed
    assert [m[0] for m in report["workspace_list"]["moves"]][:1] == recorded


def test_this_folders_own_earlier_place_joins_this_workspace(old, new, tmp_path):
    """The new folder was started, moved, and only then the older one imported: its own list names its earlier
    place, which its record of places knows; that record follows this folder, the older one keeps its own."""
    before = tmp_path / "before the move"
    shutil.copytree(new.root, before)
    earlier = started(before)
    save(earlier.data, workspace_list({"w-new": record(workspace_of(earlier), ["s9"])}))
    shutil.rmtree(new.root)
    before.rename(new.root)  # the moved folder: same data, other place
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["s1"])}))
    run_import(new, old.root)
    doc = load(new.data)
    assert paths(doc) == [workspace_of(new), workspace_of(old)]
    assert doc["tables"]["workspaces"]["w-new"]["sessionIds"] == ["s9"]
    assert doc["tables"]["workspaces"]["w-old"]["sessionIds"] == ["s1"]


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
    assert {r["path"] for r in workspaces.values()} == {"/projects/y", workspace_of(old), "/projects/x"}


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


def session_log(data: Path, sid: str, cwd: str) -> None:
    """A stored conversation as the runtime keeps it: its log and its projection cache row."""
    log = data / "dsh" / "sessions" / oso_launcher.project_key(cwd) / sid / stored_sessions.LOG
    log.parent.mkdir(parents=True)
    log.write_bytes(stored_sessions.session_log(sid, cwd))
    write_tree(data, {f"{oso_launcher.SESSION_CACHE}/{sid}.json": stored_sessions.cache_row(cwd, sid, 1)})


@pytest.mark.parametrize("logs", [True, False], ids=["logs-found", "no-logs"])
def test_the_summary_says_where_the_conversations_are_and_how_they_continue(old, new, monkeypatch, capsys, logs):
    """The notice promises a continuation only for the conversations the report lists (their logs were found and
    their folder is the older one); records naming Sessions without a log are said to be listed only."""
    save(old.data, workspace_list({"w-old": record(workspace_of(old), ["session-s1", "session-s2"])}))
    if logs:
        for sid in ("session-s1", "session-s2"):
            session_log(old.data, sid, workspace_of(old))
    monkeypatch.setenv("OSO_ROOT", str(new.root))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    monkeypatch.setenv("OSO_LANG", "en")
    assert oso_launcher.main(["--import-data", str(old.root)]) == 0
    out = capsys.readouterr().out
    title = load(new.data)["tables"]["workspaces"]["w-old"]["title"]
    [report] = (new.data / "oso" / "i").glob("*/report.json")
    listed = json.loads(report.read_text(encoding="utf-8"))["sessions"]
    assert len(listed) == (2 if logs else 0) and title in out
    continued = "each one is continued in this workspace"
    assert (f"{len(listed)} conversations were started in the older folder" in out and continued in out) == logs
    assert ("not continued in this workspace" in out) == (not logs)
    assert "would write into the older folder" in out  # the older folder's entry is not a place to work on
    assert "can be read but not continued" not in out  # the round-one notice, which was not true
    [status] = (new.data / "oso" / "i").glob("*/status.json")  # the app continues them at its next start
    assert json.loads(status.read_text(encoding="utf-8"))["state"] == "done"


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
    key = oso_launcher.project_key(workspace_of(old))  # the runtime's own folder name: never a ':' (Windows)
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


#: @deepseek-ai/dsh-session-persistence-jsonl projectKey test vectors (dsh-v0.3.0-rc.2 tests/jsonl.spec.ts:525-531).
PROJECT_KEY_VECTORS = [("/Users/qyj/work/deepseek-harness", "--Users-qyj-work-deepseek-harness--"),
                       ("C:\\work\\agent", "--C-work-agent--"), ("/开发/~agent", "--~5F00~53D1-~007Eagent--"),
                       ("/", "--root--")]


@pytest.mark.parametrize("cwd, key", PROJECT_KEY_VECTORS)
def test_the_project_key_port_matches_the_runtimes_vectors(cwd, key):
    assert oso_launcher.project_key(cwd) == key


def test_the_project_key_port_keeps_the_runtimes_other_rules():
    key = oso_launcher.project_key
    assert key("/a/b-c") == key("/a-b/c")  # lossy by design: the header, not the folder, is the identity
    assert len(key("/" + "x" * 1000)) == 255
    with pytest.raises(ValueError, match="empty project path"):
        key("")
    for cwd in ("C:\\Users\\张三\\OS Optics (1)\\data\\workspace", "\\\\server\\share\\项目", "/tmp/😀 x"):
        found = key(cwd)
        assert ":" not in found and "\\" not in found and "/" not in found  # one valid file name on every system
        assert found.startswith("--") and found.endswith("--") and len(found) <= 255


# ---- version 3 (@deepseek-ai/dsh 0.4.0): a record names its default environment, whose first resource is its folder

def workspace_list_v3(records: dict, default=None, **state) -> dict:
    """A version 3 list made from version 2 records as the runtime rewrites them at its first 0.4.0 start
    (dsh-v0.4.0-rc.2 packages/workspace/workspace/src/spec.ts): the folder moves into an environment."""
    doc = workspace_list({}, default, **state)
    doc["unit"]["version"] = 3
    doc["global"]["workspaceIds"] = list(records)
    doc["tables"] = {"workspaces": {}, "environments": {}}
    for wid, rec in records.items():
        env = f"env-{wid}"
        doc["tables"]["environments"][env] = {"resources": [{"kind": "dir", "path": rec["path"]}],
                                              "createdAt": rec["createdAt"], "updatedAt": rec["createdAt"]}
        doc["tables"]["workspaces"][wid] = {"title": rec["title"], "defaultEnvironmentId": env,
                                            "sessionIds": rec["sessionIds"], "createdAt": rec["createdAt"],
                                            "updatedAt": rec["updatedAt"]}
    return doc


def folder_of(doc: dict, wid: str) -> str:
    """A record's folder in either stored form."""
    rec = doc["tables"]["workspaces"][wid]
    if "path" in rec:
        return rec["path"]
    return doc["tables"]["environments"][rec["defaultEnvironmentId"]]["resources"][0]["path"]


def test_a_version_3_list_is_read_with_each_records_folder(tmp_path):
    doc = workspace_list_v3({"w-1": record(tmp_path / "一 项目", ["s1"]), "w-2": record(tmp_path / "two")})
    records, order = oso_launcher._workspace_records(doc)
    assert order == ["w-1", "w-2"] and records["w-1"]["path"] == str(tmp_path / "一 项目")
    broken = workspace_list_v3({"w-1": record(tmp_path / "x")})
    broken["tables"]["environments"] = {}
    with pytest.raises(oso_launcher.UnknownStorageFormat):
        oso_launcher._workspace_records(broken)
    doc["unit"]["version"] = 4
    with pytest.raises(oso_launcher.UnknownStorageFormat):
        oso_launcher._workspace_records(doc)


def test_an_upgrade_onto_a_version_3_list_keeps_its_environments_and_adds_the_older_records_by_folder(old, new):
    """This folder was started on the 0.4.0 runtime (its list is version 3), the older one on 0.3.0 (version 2): the
    merged list stays version 3, this folder's record keeps its environment, and the older folder's records are stored
    by their folder, which the runtime gives an environment of its own at its next start. A second import changes
    nothing."""
    elsewhere = str(Path(old.root).parent / "其他 项目")
    older_records = {"w-old": record(workspace_of(old), ["s1", "s2"], title="我的 光学 项目"),
                     "w-else": record(elsewhere, ["s3"])}
    save(old.data, workspace_list(older_records, default="w-old"))
    started(new.root)
    mine = workspace_list_v3({"w-new": record(workspace_of(new), ["s9"], created="2026-12-10T00:00:00.000Z")},
                             default="w-new")
    save(new.data, mine)
    report = run_import(new, old.root)
    doc = load(new.data)
    assert doc["unit"]["version"] == 3
    assert doc["global"]["workspaceIds"] == ["w-new", "w-old", "w-else"]
    assert doc["tables"]["workspaces"]["w-new"] == mine["tables"]["workspaces"]["w-new"]  # untouched, environment kept
    assert doc["tables"]["environments"] == mine["tables"]["environments"]
    for wid in ("w-old", "w-else"):
        assert "defaultEnvironmentId" not in doc["tables"]["workspaces"][wid]
    assert [folder_of(doc, wid) for wid in doc["global"]["workspaceIds"]] == [workspace_of(new), workspace_of(old), elsewhere]
    assert doc["tables"]["workspaces"]["w-old"]["sessionIds"] == ["s1", "s2"]
    assert report["workspace_list"]["status"] == "merged" and doc["global"]["defaultWorkspaceId"] == "w-new"
    again = run_import(new, old.root)
    assert load(new.data) == doc
    assert again["workspace_list"]["status"] == "unchanged"


def test_a_version_3_older_folder_is_imported_with_its_environments(old, new):
    """Both folders on the 0.4.0 runtime: the older folder's records come in with their environments (their
    conversations follow them by id), this folder's keep theirs."""
    older = workspace_list_v3({"w-old": record(workspace_of(old), ["s1"])}, default="w-old")
    save(old.data, older)
    started(new.root)
    mine = workspace_list_v3({"w-new": record(workspace_of(new), ["s9"])}, default="w-new")
    save(new.data, mine)
    run_import(new, old.root)
    doc = load(new.data)
    assert doc["unit"]["version"] == 3
    assert doc["tables"]["workspaces"]["w-new"] == mine["tables"]["workspaces"]["w-new"]
    assert doc["tables"]["environments"]["env-w-new"] == mine["tables"]["environments"]["env-w-new"]
    assert doc["tables"]["workspaces"]["w-old"]["defaultEnvironmentId"] == "env-w-old"
    assert "path" not in doc["tables"]["workspaces"]["w-old"] and folder_of(doc, "w-old") == workspace_of(old)
    assert doc["tables"]["environments"]["env-w-old"]["createdAt"] == older["tables"]["environments"]["env-w-old"]["createdAt"]


def test_version_3_workspaces_of_one_list_that_share_a_folder_stay_apart(tmp_path):
    """Since 0.4.0 several workspaces may have the same main folder: merging this folder's list keeps both, each
    with its own environment and conversations (folding one into the other would orphan its environment)."""
    x, y = str(tmp_path / "x"), str(tmp_path / "y")
    target = workspace_list_v3({"w-1": record(x, ["s1"]), "w-2": record(x, ["s2"])})
    target["tables"]["environments"]["env-w-2"]["resources"].append({"kind": "dir", "path": y})
    older = workspace_list_v3({"w-9": record(str(tmp_path / "older"), ["s9"])})
    merged, info = oso_launcher.merge_workspace_lists(target, older, [])
    workspaces = merged["tables"]["workspaces"]
    assert [workspaces["w-1"]["sessionIds"], workspaces["w-2"]["sessionIds"]] == [["s1"], ["s2"]]
    assert merged["tables"]["environments"]["env-w-2"]["resources"] == [{"kind": "dir", "path": x},
                                                                        {"kind": "dir", "path": y}]
    assert info["merged"] == []


def test_an_incoming_environment_with_other_folders_is_never_folded_into_another(tmp_path):
    """Across the two lists, records of one folder are merged as before, unless the incoming one's environment has
    other folders: it then stays a workspace of its own, environment and all (those folders move with a move)."""
    gone, here, extra = tmp_path / "gone", tmp_path / "here", tmp_path / "gone" / "shared"
    target = workspace_list_v3({"w-1": record(here / "ws", ["s1"])})
    plain = workspace_list_v3({"w-2": record(gone / "ws", ["s2"])})
    merged, info = oso_launcher.merge_workspace_lists(target, plain, [(str(gone), str(here))])
    assert list(merged["tables"]["workspaces"]) == ["w-1"] and merged["tables"]["workspaces"]["w-1"]["sessionIds"] == ["s1", "s2"]
    rich = workspace_list_v3({"w-2": record(gone / "ws", ["s2"])})
    rich["tables"]["environments"]["env-w-2"]["resources"].append({"kind": "dir", "path": str(extra)})
    merged, info = oso_launcher.merge_workspace_lists(target, rich, [(str(gone), str(here))])
    assert list(merged["tables"]["workspaces"]) == ["w-1", "w-2"] and info["merged"] == []
    assert merged["tables"]["workspaces"]["w-2"]["defaultEnvironmentId"] == "env-w-2"
    assert merged["tables"]["environments"]["env-w-2"]["resources"] == [
        {"kind": "dir", "path": str(here / "ws")}, {"kind": "dir", "path": str(here / "shared")}]


def test_a_version_2_list_takes_a_version_3_records_environment(tmp_path):
    """This folder's list is still version 2 and the older one's version 3: the result is version 3, this folder's
    records by their folder (the runtime rewrites them), the older ones with their environments."""
    target = workspace_list({"w-1": record(tmp_path / "a", ["s1"])})
    older = workspace_list_v3({"w-2": record(tmp_path / "b", ["s2"])})
    merged, _ = oso_launcher.merge_workspace_lists(target, older, [])
    assert merged["unit"]["version"] == 3
    assert merged["tables"]["workspaces"]["w-1"]["path"] == str(tmp_path / "a")
    assert merged["tables"]["workspaces"]["w-2"]["defaultEnvironmentId"] == "env-w-2"
    assert folder_of(merged, "w-2") == str(tmp_path / "b")
    same = workspace_list_v3({"w-1": record(tmp_path / "a", ["s1"])})  # a copied folder: the same environment id
    copied = workspace_list_v3({"w-3": record(tmp_path / "c", ["s3"])})
    copied["tables"]["environments"] = {"env-w-1": copied["tables"]["environments"].pop("env-w-3")}
    copied["tables"]["workspaces"]["w-3"]["defaultEnvironmentId"] = "env-w-1"
    merged, _ = oso_launcher.merge_workspace_lists(same, copied, [])
    assert folder_of(merged, "w-1") == str(tmp_path / "a") and folder_of(merged, "w-3") == str(tmp_path / "c")
    assert merged["tables"]["workspaces"]["w-3"]["defaultEnvironmentId"] != "env-w-1"


def test_a_version_3_list_alone_is_copied_with_its_environments(old, new):
    """An import before this folder's first start: the older folder's version 3 list is copied, environments and all."""
    older = workspace_list_v3({"w-old": record(workspace_of(old), ["s1"])}, default="w-old")
    save(old.data, older)
    run_import(new, old.root)
    doc = load(new.data)
    assert doc["unit"]["version"] == 3 and doc["tables"]["environments"] == older["tables"]["environments"]
    assert doc["tables"]["workspaces"]["w-old"]["defaultEnvironmentId"] == "env-w-old"
    assert "path" not in doc["tables"]["workspaces"]["w-old"] and folder_of(doc, "w-old") == workspace_of(old)


def test_a_moved_place_of_a_version_3_record_moves_its_environment(tmp_path):
    """merge_workspace_lists on a version 3 list: a record whose folder moved keeps its environment, which names the
    new folder."""
    gone, here = str(tmp_path / "gone" / "workspace"), str(tmp_path / "here" / "workspace")
    target = workspace_list_v3({"w-1": record(gone, ["s1"])})
    merged, info = oso_launcher.merge_workspace_lists(target, None, [(gone, here)])
    assert merged["tables"]["workspaces"]["w-1"]["defaultEnvironmentId"] == "env-w-1"
    assert "path" not in merged["tables"]["workspaces"]["w-1"]
    assert merged["tables"]["environments"]["env-w-1"]["resources"][0]["path"] == here
    assert info["rewritten"] == [{"from": gone, "to": here, "sessions": 1}]
    assert target["tables"]["environments"]["env-w-1"]["resources"][0]["path"] == gone  # the input is not changed


def test_a_version_3_list_names_its_sessions_and_its_folders(new, tmp_path):
    """The launcher's other readers of the list (listed_session_ids, named_workspace's check for a folder that is gone)
    read a version 3 list too."""
    started(new.root)
    gone = tmp_path / "gone" / "project"
    save(new.data, workspace_list_v3({"w-new": record(workspace_of(new), ["s9"]), "w-gone": record(gone, ["s1"])}))
    assert oso_launcher.listed_session_ids(new.data) == {"s9", "s1"}
    with pytest.raises(oso_launcher.LaunchError) as raised:
        oso_launcher.named_workspace(new, gone)
    assert raised.value.code == "WORKSPACE_MISSING"


def test_importing_a_multi_folder_environment_again_changes_nothing(tmp_path):
    """The same older workspace imported a second time (its environment has other folders) is folded into the copy
    the first import brought, so a repeat leaves the list as it was."""
    target = workspace_list_v3({"w-1": record(tmp_path / "a", ["s1"])})
    older = workspace_list_v3({"w-2": record(tmp_path / "b", ["s2"])})
    older["tables"]["environments"]["env-w-2"]["resources"].append({"kind": "dir", "path": str(tmp_path / "extra")})
    first, _ = oso_launcher.merge_workspace_lists(target, older, [])
    again, info = oso_launcher.merge_workspace_lists(first, older, [])
    assert again == first and [m["into"] for m in info["merged"]] == ["w-2"]


def test_a_record_with_a_folder_and_a_broken_environment_is_stored_by_its_folder(tmp_path):
    """A version 3 record that keeps its folder and names an environment without folders: stored by its folder."""
    target = workspace_list_v3({"w-1": record(tmp_path / "a", ["s1"])})
    older = workspace_list_v3({"w-2": record(tmp_path / "b", ["s2"])})
    older["tables"]["workspaces"]["w-2"]["path"] = str(tmp_path / "b")
    older["tables"]["environments"]["env-w-2"] = {"createdAt": "x", "updatedAt": "x"}
    merged, _ = oso_launcher.merge_workspace_lists(target, older, [])
    assert merged["tables"]["workspaces"]["w-2"]["path"] == str(tmp_path / "b")
    assert "defaultEnvironmentId" not in merged["tables"]["workspaces"]["w-2"]


def test_a_renamed_multi_folder_environment_is_folded_on_a_repeat_import(tmp_path):
    """A copied folder's list reuses this folder's environment id: the first import renames it, and importing the
    same list again folds into that renamed copy instead of adding another."""
    target = workspace_list_v3({"w-1": record(tmp_path / "a", ["s1"])})
    older = workspace_list_v3({"w-2": record(tmp_path / "b", ["s2"])})
    env = older["tables"]["environments"].pop("env-w-2")
    env["resources"].append({"kind": "dir", "path": str(tmp_path / "extra")})
    older["tables"]["environments"]["env-w-1"] = env
    older["tables"]["workspaces"]["w-2"]["defaultEnvironmentId"] = "env-w-1"
    first, _ = oso_launcher.merge_workspace_lists(target, older, [])
    assert first["tables"]["workspaces"]["w-2"]["defaultEnvironmentId"] == "env-w-1-1"
    again, _ = oso_launcher.merge_workspace_lists(first, older, [])
    assert again == first


# ---- os-optics-agent#147: a renamed copy's conversations, and a folder an environment would list twice

def test_a_move_that_makes_another_folder_the_main_one_lists_it_once(tmp_path):
    """An environment whose other folder becomes its main folder through a move (the older place of the main folder
    moved onto it) lists that folder once: dsh 0.4 refuses an environment that names one directory twice
    (environments.ts resourceTuple). Another spelling of the same folder counts as the same folder; the other folders
    keep their order."""
    gone, here, other = tmp_path / "旧 位置" / "ws", tmp_path / "新 位置" / "ws", tmp_path / "其他"
    target = workspace_list_v3({"w-1": record(here / "a", ["s0"])})
    older = workspace_list_v3({"w-2": record(gone, ["s1"])})
    older["tables"]["environments"]["env-w-2"]["resources"] += [
        {"kind": "dir", "path": str(other)}, {"kind": "dir", "path": os.path.join(str(here), ".", "")},
        {"kind": "dir", "path": str(here)}]
    merged, info = oso_launcher.merge_workspace_lists(target, older, [(str(gone), str(here))])
    assert merged["tables"]["environments"]["env-w-2"]["resources"] == [{"kind": "dir", "path": str(here)},
                                                                        {"kind": "dir", "path": str(other)}]
    assert merged["tables"]["workspaces"]["w-2"]["defaultEnvironmentId"] == "env-w-2"
    assert info["rewritten"] == [{"from": str(gone), "to": str(here), "sessions": 1}]
    again, _ = oso_launcher.merge_workspace_lists(merged, older, [(str(gone), str(here))])
    assert again == merged  # a repeat import folds into it and lists the folder once too
    # this folder's own list: a moved place that lands on another folder of its environment
    mine = workspace_list_v3({"w-1": record(gone, ["s1"])})
    mine["tables"]["environments"]["env-w-1"]["resources"].append({"kind": "dir", "path": str(here)})
    merged, _ = oso_launcher.merge_workspace_lists(mine, None, [(str(gone), str(here))])
    assert merged["tables"]["environments"]["env-w-1"]["resources"] == [{"kind": "dir", "path": str(here)}]


def test_a_renamed_environment_is_reported_with_the_conversations_of_its_workspace(tmp_path):
    """A copied folder's list reuses this folder's environment id for another folder: the copy's environment gets a
    new id, and merge_workspace_lists says which, with the Sessions of the renamed workspace, so that the import
    points their logs to it."""
    target = workspace_list_v3({"w-1": record(tmp_path / "a", ["s1"])})
    older = workspace_list_v3({"w-3": record(tmp_path / "c", ["s3", "s1"])})
    older["tables"]["environments"] = {"env-w-1": older["tables"]["environments"].pop("env-w-3")}
    older["tables"]["workspaces"]["w-3"]["defaultEnvironmentId"] = "env-w-1"
    merged, info = oso_launcher.merge_workspace_lists(target, older, [])
    assert merged["tables"]["workspaces"]["w-3"]["defaultEnvironmentId"] == "env-w-1-1"
    assert info["renamed_environments"] == [{"workspace": "w-3", "from": "env-w-1", "to": "env-w-1-1",
                                             "incoming": True, "sessions": ["s3"]}]  # s1 stays w-1's
    again, info = oso_launcher.merge_workspace_lists(merged, older, [])
    assert again == merged and info["renamed_environments"] == []


def node_with_zstd() -> str | None:
    """A Node.js with zlib's zstd (22.15 and later; the bundle ships 24): OSO_TEST_PAYLOAD's, else the one on PATH,
    or None."""
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    payload = os.environ.get("OSO_TEST_PAYLOAD")
    bundled = Path(payload, "runtime", "node", "node.exe" if os.name == "nt" else "bin/node") if payload else None
    node = str(bundled) if bundled is not None and bundled.is_file() else shutil.which("node")
    if node is None:
        return None
    done = subprocess.run([node, "-e", "process.exit(typeof require('zlib').zstdCompressSync === 'function' ? 0 : 1)"],
                          capture_output=True, timeout=60)
    return node if done.returncode == 0 else None


NO_ZSTD_NODE = "needs a Node.js with zlib zstd support (22.15 or later) on PATH"


def helper_tools(tmp_path) -> tuple[Path, Path, Path]:
    node = node_with_zstd()
    if node is None:
        pytest.skip(NO_ZSTD_NODE)
    return Path(node), LAUNCHER_DIR / "oso_import_helper.cjs", tmp_path / "no-yaml"


def follow_log(sid: str, cwd: str, environment: str | None, **header) -> bytes:
    """A stored 0.4 log: a header frame, then a frame of events that ends with ``environment/change``."""
    rows = [{"seq": 0, "time": 10, "type": "permission/preset", "data": {"preset": "default"}},
            {"seq": 1, "time": 11, "type": "turn/start", "data": {"turn": 1}}]
    if environment is not None:
        rows.append({"seq": 2, "time": 12, "type": "environment/change", "data": {"id": environment}})
    rows.append({"seq": 3, "time": 13, "type": "turn/end", "data": {"turn": 1}})
    return stored_sessions.zstd_frame(stored_sessions.lines(stored_sessions.header(sid, cwd, **header))) + \
        stored_sessions.zstd_frame(stored_sessions.lines(*rows))


def decoded_frame(node: Path, frame: bytes, tmp_path: Path) -> list[dict]:
    import subprocess  # noqa: PLC0415
    path = tmp_path / "frame.zst"
    path.write_bytes(frame)
    done = subprocess.run([str(node), "-e", "process.stdout.write(require('zlib').zstdDecompressSync("
                           "require('fs').readFileSync(process.argv[1])))", str(path)], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]


def test_the_helper_composes_the_event_that_follows_the_renamed_environment(tmp_path):
    tools = helper_tools(tmp_path)
    logs = {"follows": follow_log("s1", "/w", "env-a"), "other": follow_log("s2", "/w", "env-b"),
            "none": follow_log("s3", "/w", None)}
    logs["torn"] = logs["follows"][:-3]
    paths = {}
    for name, content in logs.items():
        paths[name] = tmp_path / "日志 一" / name / "session.v4.jsonl.zstd"
        paths[name].parent.mkdir(parents=True)
        paths[name].write_bytes(content)
    plain = tmp_path / "plain" / "session.v4.jsonl"
    plain.parent.mkdir()
    plain.write_bytes(b"{}\n")
    answer = oso_launcher.run_import_helper(tools, {"op": "follow-environment", "time": 5, "logs": [
        {"path": str(p), "from": "env-a", "to": "env-a-1"} for p in [*paths.values(), plain]]})
    found = answer[str(paths["follows"])]
    assert found["size"] == len(logs["follows"])
    rows = decoded_frame(tools[0], oso_launcher.base64.b64decode(found["frame"]), tmp_path)
    assert rows == [{"seq": 4, "time": 13, "type": "environment/change", "data": {"id": "env-a-1"}}]
    for name in ("other", "none", "torn"):
        assert answer[str(paths[name])] is None, name
    assert answer[str(plain)] is None
    assert [p.read_bytes() for p in paths.values()] == list(logs.values())  # the helper only reads


def copied_folder_lists(old, new, subagent: str) -> None:
    """Both folders on the 0.4 runtime, the older one a copy of this one: its workspace (another folder) reuses this
    folder's environment id. Its conversations: s1 (listed, follows that id), its subagent's Session (follows it too,
    listed nowhere), s2 (listed, follows another environment)."""
    mine = workspace_list_v3({"w-new": record(workspace_of(new), ["s9"])}, default="w-new")
    mine["tables"]["environments"] = {"env-shared": mine["tables"]["environments"].pop("env-w-new")}
    mine["tables"]["workspaces"]["w-new"]["defaultEnvironmentId"] = "env-shared"
    save(new.data, mine)
    older = workspace_list_v3({"w-old": record(workspace_of(old), ["s1", "s2"])}, default="w-old")
    older["tables"]["environments"] = {"env-shared": older["tables"]["environments"].pop("env-w-old")}
    older["tables"]["workspaces"]["w-old"]["defaultEnvironmentId"] = "env-shared"
    save(old.data, older)
    ws = workspace_of(old)
    for sid, environment, header in (("s1", "env-shared", {}), ("s2", "env-else", {}),
                                     (subagent, "env-shared", {"origin": "subagent", "parentSession": "s1"})):
        log = old.data / session_log_rel(old, sid)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(follow_log(sid, ws, environment, **header))


def session_log_rel(bundle, sid: str) -> str:
    folder = oso_launcher.session_folder_name(sid)  # a subagent's id holds characters a folder name encodes
    key = oso_launcher.project_key(workspace_of(bundle))
    return f"{oso_launcher.SESSIONS_REL}/{key}/{folder}/{stored_sessions.LOG}"


def test_the_renamed_copys_conversations_follow_its_new_environment_id(old, new, tmp_path, monkeypatch):
    tools = helper_tools(tmp_path)
    started(new.root)
    sub = "s1-子代理"
    copied_folder_lists(old, new, sub)
    monkeypatch.setattr(oso_launcher, "import_tools", lambda bundle: tools)
    before = {sid: (old.data / session_log_rel(old, sid)).read_bytes() for sid in ("s1", "s2", sub)}
    report = run_import(new, old.root)
    doc = load(new.data)
    assert doc["tables"]["workspaces"]["w-new"]["defaultEnvironmentId"] == "env-shared"
    assert doc["tables"]["workspaces"]["w-old"]["defaultEnvironmentId"] == "env-shared-1"
    listing = report["workspace_list"]
    assert sorted(e["session"] for e in listing["environments_followed"]) == sorted(["s1", sub])
    assert {(e["from"], e["to"]) for e in listing["environments_followed"]} == {("env-shared", "env-shared-1")}
    assert listing["environments_not_followed"] == [{"session": "s2", "from": "env-shared", "to": "env-shared-1",
                                                     "reason": "not-named"}]
    for sid in ("s1", sub):
        here = (new.data / session_log_rel(old, sid)).read_bytes()
        assert here.startswith(before[sid]) and len(here) > len(before[sid])
        assert decoded_frame(tools[0], here[len(before[sid]):], tmp_path)[0]["data"] == {"id": "env-shared-1"}
    assert (new.data / session_log_rel(old, "s2")).read_bytes() == before["s2"]
    assert {sid: (old.data / session_log_rel(old, sid)).read_bytes() for sid in before} == before  # never changed
    # a repeat import: the copy is folded into its renamed workspace, and the logs carried on here are no conflict
    placed = {sid: (new.data / session_log_rel(old, sid)).read_bytes() for sid in before}
    again = run_import(new, old.root)
    assert load(new.data) == doc and again["workspace_list"]["status"] == "unchanged"
    assert again["workspace_list"]["environments_followed"] == []
    assert not [rel for rel in again["conflicts"] if rel.startswith(oso_launcher.SESSIONS_REL)]
    assert {sid: (new.data / session_log_rel(old, sid)).read_bytes() for sid in before} == placed


def test_without_the_helper_the_renamed_copys_logs_come_as_they_are_and_the_report_says_so(old, new):
    started(new.root)
    copied_folder_lists(old, new, "s1-sub")
    report = run_import(new, old.root)
    assert load(new.data)["tables"]["workspaces"]["w-old"]["defaultEnvironmentId"] == "env-shared-1"
    listing = report["workspace_list"]
    assert listing["environments_followed"] == []
    assert {e["reason"] for e in listing["environments_not_followed"]} == {"helper-missing"}
    # s2's header is not read without the helper either: every conversation of the renamed workspace is named
    assert {e["session"] for e in listing["environments_not_followed"]} >= {"s1", "s2"}
    for sid in ("s1", "s2"):
        rel = session_log_rel(old, sid)
        assert (new.data / rel).read_bytes() == (old.data / rel).read_bytes()


def test_a_renamed_environments_existing_log_is_reported_and_preserved(old, new):
    started(new.root)
    copied_folder_lists(old, new, "s1-sub")
    rel = session_log_rel(old, "s1")
    here = new.data / rel
    here.parent.mkdir(parents=True, exist_ok=True)
    before = (old.data / rel).read_bytes()
    here.write_bytes(before)
    listing = run_import(new, old.root)["workspace_list"]
    assert {"session": "s1", "from": "env-shared", "to": "env-shared-1",
            "reason": "log-exists"} in listing["environments_not_followed"]
    assert here.read_bytes() == before == (old.data / rel).read_bytes()
