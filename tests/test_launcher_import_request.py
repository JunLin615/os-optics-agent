"""The in-app import and its undo (C3), launcher side: the plugin's Host writes oso/run/import-request.json; the
desktop supervisor notices it and asks the app to restart (one OSO_DESKTOP_RELAUNCH line); the next start honours it
inside its data lock, before READY and before the Host runs (the portable launcher likewise, before the workbench),
and records oso/i/<n>/{request,status,report}.json. The import merges the older folder's model routes route by route
(this folder's routes, keys and default model stay), checks each imported route's key by name, lists the older
folder's conversations for the plugin to continue, and records every file it placed so that it can be undone.

The older folder is realistic: conversations (the runtime's header shape and projection cache), attachments, private
skills, other model routes and another default model, credential references and records, sign-ins, a design tree
and Live history; the new folder has its own keys and settings. No real provider is used: every key is a fixture
string and every route points at 127.0.0.1:9 (discard), never contacted.

The YAML merge runs the shipped helper (packaging/launcher/oso_import_helper.cjs) with a bundle's Node.js and `yaml`
package: set OSO_TEST_PAYLOAD to an unpacked OS Optics bundle (runtime/node, app/node_modules/yaml) to run those
tests; without it they skip, saying so, and the import is tested with the entry-level fallback."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_import_request", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

PAYLOAD = os.environ.get("OSO_TEST_PAYLOAD")
HEAD = "# Your patch layer for this dsh profile\n"
WEB_APP_PATCH = "- insert:\n    - id: webserver\n      name: '@deepseek-ai/dsh-host-webserver'\n" \
                "    - id: web-runtime\n      name: '@deepseek-ai/dsh-web-app'\n"


def route(name: str, key: str | None, base: str, model: str) -> dict:
    """One model route as Models saves it (observed on dsh 0.3.0-rc.2); never contacted (127.0.0.1:9, discard)."""
    return {"displayName": f"{name} (fixture)", **({"apiKeyEnv": key} if key else {}), "api": "openai-completions",
            "baseURL": f"http://127.0.0.1:9/{base}", "models": [{"id": model, "name": model}]}


def models_entry(**routes: dict) -> dict:
    return {"id": "llm-pi-ai", "name": "@deepseek-ai/dsh-llm-pi-ai", "config": {"providers": routes}}


def default_model(provider: str, model: str) -> dict:
    return {"id": "agent-default-model", "name": "@deepseek-ai/dsh-agent-default-model",
            "config": {"provider": provider, "model": model}}


def design_mode(mode: str) -> dict:
    return {"id": "os-optics-workbench", "name": "@os-optics/dsh-plugin-os-optics", "config": {"designMode": mode}}


def _scalar(value) -> str:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:() -]*", value) and ": " not in value:
        return value
    return json.dumps(value, ensure_ascii=False)


def _block(value, indent: int) -> list[str]:
    pad, lines = " " * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{key}:")
                lines += _block(item, indent + 2)
            else:
                lines.append(f"{pad}{key}: {_scalar(item) if not isinstance(item, (dict, list)) else json.dumps(item)}")
    else:
        for item in value:
            sub = _block(item, indent + 2)
            sub[0] = f"{pad}- {sub[0].lstrip()}"
            lines += sub
    return lines


def layer(entries: list[dict]) -> str:
    """A settings layer (cordis.patch.yml) in the runtime's block style, with its header comment."""
    return HEAD + "\n".join(_block(entries, 0)) + "\n"


def parsed(entries: list[dict]) -> list[tuple[str | None, object]]:
    """A layer as the helper hands it to plan_profile_merge: [(entry id, value)]."""
    return [(entry.get("id"), entry) for entry in entries]


LOCAL = route("local", None, "local", "local-model")  # a keyless local model, the same in both folders
#: The older folder's settings (the portable web workbench of OS Optics 1.0): another default model, routes this
#: folder lacks (one keyed by a reference, one signed in through a saved record), one that differs, the web server.
OLDER_ENTRIES = [design_mode("autonomous"),
                 models_entry(**{"lab-gateway": route("lab-gateway", "LAB_GATEWAY_API_KEY", "lab", "lab-model"),
                                 "shared": route("shared", "SHARED_API_KEY", "older", "shared-model"),
                                 "local": LOCAL, "openai": route("openai", None, "openai", "gpt-fixture")}),
                 default_model("lab-gateway", "lab-model"), {"id": "webserver", "config": {"host": "0.0.0.0"}}]
#: This folder's own settings (the desktop app's profile).
OWN_ENTRIES = [design_mode("user-directed"),
               models_entry(**{"desk-gateway": route("desk-gateway", "DESK_GATEWAY_API_KEY", "desk", "desk-model"),
                               "shared": route("shared", "SHARED_API_KEY", "new", "shared-model"), "local": LOCAL}),
               default_model("desk-gateway", "desk-model")]
OLDER_PROFILE, OWN_PROFILE = layer(OLDER_ENTRIES), layer(OWN_ENTRIES)
OLDER_CREDENTIALS = """version: 1
records:
  host-authentication-token/browser-signing:
    kind: grant
    payload:
      version: 1
      secret: fixture-older-installation-secret
  llm-pi-ai/openai:
    kind: api-key
    key: fixture-older-openai-key
  mcp-oauth/github:
    kind: oauth
    token: fixture-older-github-sign-in
refs:
  LAB_GATEWAY_API_KEY: fixture-older-lab-key
  SHARED_API_KEY: fixture-older-shared-key
"""
OWN_CREDENTIALS = """version: 1
records:
  host-authentication-token/browser-signing:
    kind: grant
    payload:
      version: 1
      secret: fixture-new-installation-secret
refs:
  DESK_GATEWAY_API_KEY: fixture-new-desk-key
  SHARED_API_KEY: fixture-new-shared-key
"""


def write_tree(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            (root / rel).write_bytes(content)
        else:
            (root / rel).write_text(content, encoding="utf-8")


def payload_tools() -> tuple[Path, Path] | None:
    """(the bundle's Node.js folder, its `yaml` package) from OSO_TEST_PAYLOAD, None without them."""
    if not PAYLOAD:
        return None
    node, yaml = Path(PAYLOAD) / "runtime" / "node", Path(PAYLOAD) / "app" / "node_modules" / "yaml"
    exe = node / ("node.exe" if os.name == "nt" else "bin/node")
    return (node, yaml) if exe.is_file() and (yaml / "package.json").is_file() else None


NO_HELPER = "OSO_TEST_PAYLOAD names no unpacked OS Optics bundle with runtime/node and app/node_modules/yaml"


def make_bundle(root: Path, version: str, helper: bool = False) -> Path:
    write_tree(root, {"app/skills/optical-design/SKILL.md": "# optical-design\n",
                      "app/node_modules/@deepseek-ai/dsh-web-app/cordis.patch.yml": WEB_APP_PATCH,
                      "data/dsh/.env": "# defaults\n", "data/dsh/profiles/web/cordis.patch.yml": HEAD,
                      "data/dsh/profiles/web/package.json": "{}", "data/oso/lan-model-hosts.txt": "# LAN hosts\n",
                      "workspace/AGENTS.md": f"instructions {version}\n"})
    (root / "versions.lock.json").write_text(json.dumps({"product": {"version": version}}), encoding="utf-8")
    (root / "app" / "launcher").mkdir(parents=True, exist_ok=True)
    for name in ("oso_launcher.py", "oso_import_helper.cjs"):
        (root / "app" / "launcher" / name).write_bytes((LAUNCHER_DIR / name).read_bytes())
    lines = [f"{digest}  {rel}\n" for rel, digest in oso_bundle.tree_listing(root) if rel != "SHA256SUMS"]
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    if helper:
        tools = payload_tools()
        if tools is None:
            pytest.skip(NO_HELPER)
        (root / "runtime").mkdir(exist_ok=True)
        os.symlink(tools[0], root / "runtime" / "node", target_is_directory=True)
        os.symlink(tools[1], root / "app" / "node_modules" / "yaml", target_is_directory=True)
    return root


def zstd(data: bytes) -> bytes | None:
    """``data`` zstd-compressed by the payload's Node.js (as the runtime writes its logs); None without it."""
    tools = payload_tools()
    if tools is None:
        return None
    exe = tools[0] / ("node.exe" if os.name == "nt" else "bin/node")
    done = subprocess.run([str(exe), "-e", "process.stdout.write(require('zlib').zstdCompressSync("
                           "require('fs').readFileSync(0)))"], input=data, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


def session_files(data: Path, sid: str, cwd: str, title: str, turns: int, packed: bool) -> dict[str, str | bytes]:
    """One stored conversation as the runtime keeps it (observed on dsh 0.3.0-rc.2): its log under
    sessions/<projectKey(cwd)>/<id>/, the header its first line, and its projection cache row."""
    created = 1797368837204
    header = {"type": "session", "version": 4, "id": sid, "createdAt": created, "cwd": cwd, "isSeeded": False,
              "delegationDepth": 0, "agentPreset": "os-optics-lead"}
    log = (json.dumps(header) + "\n" + json.dumps({"type": "permission/preset", "preset": "default"}) + "\n").encode()
    folder = f"dsh/sessions/{oso_launcher.project_key(cwd)}/{sid}"
    compressed = zstd(log) if packed else None
    files: dict[str, str | bytes] = {}
    if packed:  # without the payload's Node.js: bytes the launcher cannot read, so it uses the projection cache
        files[f"{folder}/session.v4.jsonl.zstd"] = compressed if compressed is not None else b"\x28\xb5\x2f\xfd-"
    else:
        files[f"{folder}/session.v4.jsonl"] = log
    files[f"{oso_launcher.SESSION_CACHE}/{sid}.json"] = json.dumps({"version": 3, "record": {
        "identity": {"formatVersion": 4, "createdAt": created, "cwd": cwd, "isSeeded": False},
        "rows": {"title": {"val": title}, "turnOutline": {"val": {"turns": [{"n": i} for i in range(turns)]}}}}})
    return files


def workspace_record(path: str, sessions: list[str], title: str) -> dict:
    return {"path": path, "title": title, "sessionIds": sessions, "createdAt": "2026-12-01T00:00:00.000Z",
            "updatedAt": "2026-12-01T00:00:00.000Z"}


def workspace_list(records: dict, default: str) -> str:
    return json.dumps({"unit": {"name": "workspace", "version": 2},
                       "global": {"initialized": True, "workspaceIds": list(records), "archivedSessionIds": [],
                                  "pinnedSessionIds": [], "defaultWorkspaceId": default},
                       "tables": {"workspaces": records}}, indent=2)


ELSEWHERE = "/projects/其他 项目"
OLDER_IDS = ["session-1a285d8d-708e-4ded-856b-3d24fda9c262", "session-8640015e-d493-479f-aa21-edac9b842c95"]
OTHER_ID = "session-72b7d384-ba03-470d-ba38-9dab6e1d22a6"
OWN_ID = "session-328907fd-da70-4a8b-a2a7-08e332c0e7bc"


@pytest.fixture
def older(tmp_path) -> oso_launcher.Bundle:
    """The older OS Optics 1.0 portable folder the user imports from, after some work."""
    bundle = oso_launcher.Bundle(make_bundle(tmp_path / "旧版 OS Optics (1.0.0)", "1.0.0"))
    bundle.prepare_data()
    bundle.default_workspace()
    ws = os.path.realpath(bundle.data / "workspace")
    files: dict[str, str | bytes] = {
        "dsh/profiles/web/cordis.patch.yml": OLDER_PROFILE, "dsh/.credentials.yaml": OLDER_CREDENTIALS,
        oso_launcher.WORKSPACE_STORAGE: workspace_list(
            {"w-old": workspace_record(ws, OLDER_IDS, "我的 光学 项目"),
             "w-else": workspace_record(ELSEWHERE, [OTHER_ID], "其他 项目")}, "w-old"),
        "dsh/attachments/v1/objects/ab/abcdef0123": b"\x89PNG fixture",
        "dsh/skills/我的 技能/SKILL.md": "# my skill\n", "agents/skills/镜头 skill/SKILL.md": "# lens skill\n",
        "workspace/我的 项目/lens.json": "{\"surfaces\": 3}\n",
        "workspace/.os-optics/VERSION": "1\n", "workspace/.os-optics/nodes/n1.json": "{\"node\": 1}\n",
        "workspace/.os-optics/live/designs/设计 A/design.json": "{\"name\": \"设计 A\"}\n",
        "workspace/.os-optics/live/designs/设计 A/history.jsonl": "{\"event\": 1}\n"}
    files |= session_files(bundle.data, OLDER_IDS[0], ws, "望远镜 设计", 3, packed=False)
    files |= session_files(bundle.data, OLDER_IDS[1], ws, "Doublet José", 5, packed=True)
    files |= session_files(bundle.data, OTHER_ID, ELSEWHERE, "elsewhere", 1, packed=False)
    write_tree(bundle.data, files)
    return bundle


def desktop_bundle(tmp_path: Path, helper: bool) -> oso_launcher.Bundle:
    """The installed desktop app (1.1.0) after its first start, with its own keys, routes and default model."""
    root = make_bundle(tmp_path / "Programs" / "OS Optics", "1.1.0", helper=helper)
    bundle = oso_launcher.Bundle(root, tmp_path / "用户 数据" / "OS Optics", shell="desktop")
    bundle.prepare_data()
    bundle.default_workspace()
    ws = os.path.realpath(bundle.data / "workspace")
    write_tree(bundle.data, {oso_launcher.DESKTOP_PROFILE_PATCH: OWN_PROFILE, "dsh/.credentials.yaml": OWN_CREDENTIALS,
                             oso_launcher.WORKSPACE_STORAGE: workspace_list(
                                 {"w-new": workspace_record(ws, [OWN_ID], "workspace")}, "w-new")}
               | session_files(bundle.data, OWN_ID, ws, "new work", 2, packed=False))
    return bundle


def snapshot(root: Path, leave_out: tuple[str, ...] = ()) -> dict[str, str]:
    """{relative path: sha256 of a file, "dir" for a folder, "link" for a link} of everything below ``root``."""
    out = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(leave_out):
            continue
        out[rel] = "link" if path.is_symlink() else "dir" if path.is_dir() else \
            hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def full_snapshot(root: Path) -> dict[str, tuple]:
    """snapshot() plus each entry's mode and modification time (ns): the older folder must not be written at all."""
    out = {}
    for path in sorted([root, *root.rglob("*")]):
        info = path.lstat()
        rel = path.relative_to(root).as_posix()
        out[rel] = ("link" if path.is_symlink() else "dir" if path.is_dir() else
                    hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mode, info.st_mtime_ns)
    return out


#: What a start itself writes in a data folder (its run records and logs) and the import's own records.
RUNTIME = ("oso/run", "oso/logs", "oso/i")


def request(data: Path, **fields) -> dict:
    """The request as the plugin's Host writes it: a temporary file renamed into place."""
    doc = {"schema": "os-optics-agent.import-request", "v": 1, "carry_conversations": True, "lang": "zh-CN",
           "requested_at": "2026-12-16T00:00:00.000Z"} | fields
    target = data / oso_launcher.IMPORT_REQUEST
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    os.replace(tmp, target)
    return doc


class Viewer:
    def __init__(self) -> None:
        self.proc = types.SimpleNamespace(poll=lambda: None)

    def stop(self, grace=8.0):
        pass


@pytest.fixture
def no_viewer(monkeypatch):
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off",
                        lambda bundle, workspace, origin, env, warned=None, **k: (None, {"disabled": "VIEWER_FAILED"}))
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)


def desktop_start(bundle: oso_launcher.Bundle) -> dict:
    """One start of the desktop app's supervisor (stdin closed at once): its READY line."""
    out = io.BytesIO()
    stream = io.TextIOWrapper(out, encoding="utf-8")
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=io.BytesIO(b""), out=stream) == 0
    stream.flush()
    [line] = [line for line in out.getvalue().decode("ascii").splitlines() if line.startswith("OSO_DESKTOP_READY ")]
    return json.loads(line[len("OSO_DESKTOP_READY "):])


def status_of(data: Path, import_id: str) -> dict:
    return json.loads((data / "oso" / "i" / import_id / "status.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------- pure decisions

def test_the_profile_merge_plan_keeps_this_folders_settings_and_adds_the_older_routes():
    plan = oso_launcher.plan_profile_merge(parsed(OWN_ENTRIES), parsed(OLDER_ENTRIES), {"webserver"})
    routes = {r["id"]: r["result"] for r in plan["routes"]}
    assert routes == {"lab-gateway": "added", "shared": "conflict-kept-this-folder", "local": "identical",
                      "openai": "added"}
    assert set(plan["add_routes"]) == {"lab-gateway", "openai"} and plan["add_entries"] == []
    assert {r["id"]: r["api_key_env"] for r in plan["routes"]}["lab-gateway"] == "LAB_GATEWAY_API_KEY"
    assert plan["default_model"] == {"kept": {"provider": "desk-gateway", "model": "desk-model"},
                                     "older": {"provider": "lab-gateway", "model": "lab-model"},
                                     "older_usable": True, "before": {"provider": "desk-gateway",
                                                                      "model": "desk-model"}}
    added = {r["id"]: r.get("sha256") for r in plan["routes"] if r["result"] == "added"}
    assert added["lab-gateway"] == oso_launcher.value_digest(OLDER_ENTRIES[1]["config"]["providers"]["lab-gateway"])
    assert all(len(digest) == 64 for digest in added.values())  # what an undo compares, never the value itself
    settings = plan["settings"]
    assert "os-optics-workbench" in settings["conflicts"] and "webserver" in settings["skipped"]
    assert "llm-pi-ai" in settings["merged"]
    kept = [OLDER_ENTRIES[i]["id"] for i in plan["conflict_entries"]]
    assert "os-optics-workbench" in kept and "llm-pi-ai" in kept  # the differing route stays findable in c/


def test_without_its_own_default_model_this_folder_takes_the_older_one_only_when_a_route_serves_it():
    own = parsed([models_entry(**{"desk-gateway": route("desk-gateway", "DESK_GATEWAY_API_KEY", "desk",
                                                        "desk-model")})])
    usable = oso_launcher.plan_profile_merge(own, parsed(OLDER_ENTRIES), {"webserver"})
    assert usable["default_model"]["older_usable"]  # the default in effect afterwards is the older one
    assert usable["default_model"]["kept"] == usable["default_model"]["older"] == {"provider": "lab-gateway",
                                                                                   "model": "lab-model"}
    ids = [OLDER_ENTRIES[i]["id"] for i in usable["add_entries"]]
    assert "agent-default-model" in ids
    no_route = parsed([design_mode("autonomous"), default_model("gone", "gone-model")])
    unusable = oso_launcher.plan_profile_merge(own, no_route, set())
    assert not unusable["default_model"]["older_usable"] and unusable["default_model"]["kept"] is None
    assert "agent-default-model" not in [no_route[i][0] for i in unusable["add_entries"]]
    assert "agent-default-model" in [no_route[i][0] for i in unusable["conflict_entries"]]  # kept in c/, not lost


def test_each_imported_routes_key_is_checked_by_name_never_by_value(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# keys\nFROM_FILE=fixture-value\n", encoding="utf-8")
    routes = [{"id": "a", "result": "added", "api_key_env": "IN_REFS"},
              {"id": "openai", "result": "added", "api_key_env": None},
              {"id": "b", "result": "added", "api_key_env": "FROM_ENV"},
              {"id": "c", "result": "added", "api_key_env": "FROM_FILE"},
              {"id": "d", "result": "added", "api_key_env": "MISSING"},
              {"id": "local", "result": "identical", "api_key_env": None}]
    names = {"refs": {"IN_REFS"}, "records": {"llm-pi-ai/openai"}}
    found = oso_launcher.route_key_status(routes, names, [env_file, tmp_path / "absent.env"], {"FROM_ENV": "x"})
    assert {r["route"]: (r["resolves"], r["via"]) for r in found} == {
        "a": (True, "refs"), "openai": (True, "record"), "b": (True, "environment"), "c": (True, "env-file"),
        "d": (False, None), "local": (None, None)}
    assert "fixture-value" not in json.dumps(found)


# ------------------------------------------------------------------------------------------------- helper

def test_the_import_helper_edits_yaml_without_losing_what_it_does_not_touch(tmp_path):
    root = make_bundle(tmp_path / "OS Optics", "1.1.0", helper=True)
    tools = oso_launcher.import_tools(oso_launcher.Bundle(root))
    assert tools is not None
    own = OWN_PROFILE.replace("    designMode: user-directed\n",
                              "    designMode: user-directed  # mine\n    pick: !!js \"() => 1\"\n")
    assert own != OWN_PROFILE
    merged = oso_launcher.merge_profile_layers(tools, own, OLDER_PROFILE, {"webserver"})
    assert merged["text"].startswith(HEAD) and "# mine" in merged["text"] and "!!js" in merged["text"]
    answer = oso_launcher.run_import_helper(tools, {"op": "parse-profiles", "texts": {"m": merged["text"],
                                                                                      "c": merged["conflict_text"]}})
    entries = {e["id"]: e["value"] for e in answer["m"]["entries"]}
    providers = entries["llm-pi-ai"]["config"]["providers"]
    assert list(providers) == ["desk-gateway", "shared", "local", "lab-gateway", "openai"]
    assert providers["shared"]["baseURL"].endswith("/new")  # this folder's route stays
    assert entries["agent-default-model"]["config"] == {"provider": "desk-gateway", "model": "desk-model"}
    assert "webserver" not in entries
    kept = {e["id"]: e["value"] for e in answer["c"]["entries"]}
    assert kept["llm-pi-ai"]["config"]["providers"]["shared"]["baseURL"].endswith("/older")
    assert kept["os-optics-workbench"]["config"]["designMode"] == "autonomous"
    bad = oso_launcher.run_import_helper(tools, {"op": "parse-profiles", "texts": {"x": "a: [", "y": None}})
    assert bad["x"]["ok"] is False and bad["y"] is None
    with pytest.raises(oso_launcher.ImportHelperError):
        oso_launcher.run_import_helper(tools, {"op": "no-such-op"})


# ------------------------------------------------------------------------------------------------- desktop

@pytest.mark.parametrize("helper", [True, False], ids=["yaml-helper", "entry-fallback"])
def test_an_in_app_import_runs_at_the_next_start_and_its_undo_restores_this_folder(older, tmp_path, no_viewer,
                                                                                    helper):
    new = desktop_bundle(tmp_path, helper)
    ready = desktop_start(new)  # a start without a request
    assert ready["import"] is None
    older_before = full_snapshot(older.root)
    new_before = snapshot(new.data, RUNTIME)
    request(new.data, action="import", source=str(older.root))

    ready = desktop_start(new)
    imported = ready["import"]
    assert imported["action"] == "import" and imported["state"] == "done" and imported["error"] is None
    import_id = imported["import_id"]
    folder = new.data / "oso" / "i" / import_id
    assert not (new.data / oso_launcher.IMPORT_REQUEST).exists()
    assert json.loads((folder / "request.json").read_text(encoding="utf-8"))["source"] == str(older.root)
    status = status_of(new.data, import_id)
    assert status["schema"] == "os-optics-agent.import-status" and status["v"] == 1
    assert (status["action"], status["state"], status["import_id"], status["error"]) == \
        ("import", "done", import_id, None)
    report = json.loads(Path(imported["report"]).read_text(encoding="utf-8"))
    assert Path(imported["report"]) == folder / "report.json" and report["status"] == "complete"
    assert report["carry_conversations"] is True and report["lang"] == "zh-CN" and report["desktop"] is True

    # the older folder's conversations, for the plugin to continue here; not the one of another folder
    sessions = {s["id"]: s for s in report["sessions"]}
    assert sorted(sessions) == sorted(OLDER_IDS)
    assert sessions[OLDER_IDS[0]]["title"] == "望远镜 设计" and sessions[OLDER_IDS[0]]["messages"] == 3
    assert sessions[OLDER_IDS[1]]["title"] == "Doublet José" and sessions[OLDER_IDS[1]]["messages"] == 5
    for item in sessions.values():
        assert item["cwd"] == os.path.realpath(older.data / "workspace") and item["created_at"].endswith("Z")
        assert (new.data / item["log"]).is_file()
    # the older workspace keeps its record, marked, so its conversations stay listed; the other folder's is unchanged
    doc = json.loads((new.data / oso_launcher.WORKSPACE_STORAGE).read_text(encoding="utf-8"))
    records = doc["tables"]["workspaces"]
    assert records["w-old"]["path"] == os.path.realpath(older.data / "workspace")
    assert records["w-old"]["sessionIds"] == OLDER_IDS and "我的 光学 项目" in records["w-old"]["title"]
    assert records["w-else"]["path"] == ELSEWHERE and records["w-else"]["sessionIds"] == [OTHER_ID]
    assert records["w-new"]["sessionIds"] == [OWN_ID] and doc["global"]["defaultWorkspaceId"] == "w-new"

    # credentials: by name; this folder's values and installation records stay
    secrets = (new.data / "dsh" / ".credentials.yaml").read_text(encoding="utf-8")
    assert "fixture-new-shared-key" in secrets and "fixture-older-shared-key" not in secrets
    assert "fixture-new-installation-secret" in secrets and "fixture-older-installation-secret" not in secrets
    assert "fixture-older-lab-key" in secrets and "llm-pi-ai/openai" in secrets and "mcp-oauth/github" in secrets
    credentials = report["credentials"]
    assert credentials["added_refs"] == ["LAB_GATEWAY_API_KEY"] and credentials["kept_refs"] == ["SHARED_API_KEY"]
    assert set(credentials["added_records"]) == {"llm-pi-ai/openai", "mcp-oauth/github"}
    for text in (Path(imported["report"]).read_text(encoding="utf-8"), json.dumps(ready)):
        assert "fixture-" not in text  # names only, never a value

    # settings: this folder's routes, keys and default model stay; what differs is kept in c/
    profile = (new.data / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8")
    assert "desk-gateway" in profile and "/new" in profile and "designMode: user-directed" in profile
    assert "0.0.0.0" not in profile  # never the web workbench's server address
    saved = folder / "c" / oso_launcher.DESKTOP_PROFILE_PATCH
    assert "designMode: autonomous" in saved.read_text(encoding="utf-8")
    if helper:
        routes = {r["id"]: r["result"] for r in report["providers"]["routes"]}
        assert routes == {"lab-gateway": "added", "shared": "conflict-kept-this-folder", "local": "identical",
                          "openai": "added"}
        assert "lab-gateway" in profile and "gpt-fixture" in profile and profile.startswith(HEAD)
        assert report["default_model"] == {"kept": {"provider": "desk-gateway", "model": "desk-model"},
                                           "older": {"provider": "lab-gateway", "model": "lab-model"},
                                           "older_usable": True, "before": {"provider": "desk-gateway",
                                                                            "model": "desk-model"}}
        keys = {r["route"]: (r["resolves"], r["via"]) for r in credentials["routes"]}
        assert keys == {"lab-gateway": (True, "refs"), "shared": (True, "refs"), "local": (None, None),
                        "openai": (True, "record")}
    else:  # without Node.js and `yaml` (a source checkout): entry by entry, this folder's whole entries kept
        assert profile == OWN_PROFILE and report["providers"]["status"] == "entry-level"
        assert "lab-gateway" in saved.read_text(encoding="utf-8")

    # skills, attachments, the design tree and Live history
    for rel in ("dsh/skills/我的 技能/SKILL.md", "agents/skills/镜头 skill/SKILL.md",
                "dsh/attachments/v1/objects/ab/abcdef0123", "workspace/我的 项目/lens.json",
                "workspace/.os-optics/nodes/n1.json", "workspace/.os-optics/live/designs/设计 A/history.jsonl"):
        assert (new.data / rel).read_bytes() == (older.data / rel).read_bytes(), rel
    assert report["skills"]["added"] and report["attachments"]["added"] == 1
    placed = {f["path"]: f for f in report["files"]}
    for rel, item in placed.items():
        assert item["kind"] in ("added", "replaced") and len(item["sha256"]) == 64
        assert (item["aside"] is None) == (item["kind"] == "added")
        if item["aside"]:
            assert (folder / item["aside"]).is_file()
    assert oso_launcher.DESKTOP_PROFILE_PATCH in placed if helper else True
    assert placed["dsh/.credentials.yaml"]["kind"] == "replaced"
    assert full_snapshot(older.root) == older_before  # the older folder was only read

    # undo: a rollback request, honoured at the next start
    request(new.data, action="rollback", import_id=import_id)
    ready = desktop_start(new)
    undone = ready["import"]
    assert undone["action"] == "rollback" and undone["state"] == "rolled-back" and undone["import_id"] == import_id
    status = status_of(new.data, import_id)
    assert (status["action"], status["state"], status["kept_changed"]) == ("rollback", "rolled-back", [])
    assert (folder / "rollback-request.json").is_file() and (folder / "request.json").is_file()
    assert snapshot(new.data, RUNTIME) == new_before
    assert full_snapshot(older.root) == older_before


def test_a_file_changed_after_the_import_is_kept_by_the_undo(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.data))  # the data folder names the same source
    import_id = desktop_start(new)["import"]["import_id"]
    skill = new.data / "dsh" / "skills" / "我的 技能" / "SKILL.md"
    skill.write_text("# my skill, edited in the new folder\n", encoding="utf-8")
    request(new.data, action="rollback", import_id=import_id)
    assert desktop_start(new)["import"]["state"] == "rolled-back"
    status = status_of(new.data, import_id)
    assert status["kept_changed"] == [{"path": "dsh/skills/我的 技能/SKILL.md", "aside": None}]
    assert skill.read_text(encoding="utf-8") == "# my skill, edited in the new folder\n"
    assert not (new.data / "agents" / "skills" / "镜头 skill").exists()  # what was unchanged went away


def test_only_the_latest_import_can_be_undone(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.root))
    first = desktop_start(new)["import"]["import_id"]
    write_tree(older.data, {"dsh/skills/新 技能/SKILL.md": "# another\n"})
    request(new.data, action="import", source=str(older.root))
    second = desktop_start(new)["import"]["import_id"]
    before = snapshot(new.data, RUNTIME)
    request(new.data, action="rollback", import_id=first)
    refused = desktop_start(new)["import"]
    assert refused["state"] == "failed" and refused["error"]["code"] == "IMPORT_ROLLBACK_NOT_LATEST"
    assert refused["error"]["params"]["latest"] == second
    # the refusal changes nothing: the first import's own status still says how it ended; the refusal is apart
    assert status_of(new.data, first)["state"] == "done" and status_of(new.data, second)["state"] == "done"
    refusal = json.loads(Path(refused["status"]).read_text(encoding="utf-8"))
    assert Path(refused["status"]).parent.name == first and Path(refused["status"]).name != "status.json"
    assert (refusal["action"], refusal["state"], refusal["error"]["code"]) == \
        ("rollback", "failed", "IMPORT_ROLLBACK_NOT_LATEST")
    assert snapshot(new.data, RUNTIME) == before
    request(new.data, action="rollback", import_id="999")
    missing = desktop_start(new)["import"]
    assert missing["error"]["code"] == "IMPORT_ROLLBACK_UNAVAILABLE"
    assert snapshot(new.data, RUNTIME) == before


@pytest.mark.parametrize("doc", [
    "{not json", json.dumps({"schema": "other", "v": 1, "action": "import", "source": "/x"}),
    json.dumps({"schema": "os-optics-agent.import-request", "v": 1, "action": "import", "source": "relative/x"}),
    json.dumps({"schema": "os-optics-agent.import-request", "v": 1, "action": "rollback", "import_id": "../1"}),
    json.dumps({"schema": "os-optics-agent.import-request", "v": 1, "action": "delete"})])
def test_a_request_that_is_not_valid_is_set_aside_and_the_app_starts(tmp_path, no_viewer, doc):
    new = desktop_bundle(tmp_path, helper=False)
    before = snapshot(new.data, RUNTIME)
    (new.data / oso_launcher.IMPORT_REQUEST).write_text(doc, encoding="utf-8")
    ready = desktop_start(new)
    assert ready["import"]["state"] == "failed" and ready["import"]["error"]["code"] == "IMPORT_REQUEST_INVALID"
    assert (new.data / oso_launcher.IMPORT_REQUEST_REJECTED).read_text(encoding="utf-8") == doc
    assert not (new.data / oso_launcher.IMPORT_REQUEST).exists()
    assert desktop_start(new)["import"] is None  # never tried again
    assert snapshot(new.data, RUNTIME) == before


def test_an_import_that_cannot_run_leaves_this_folder_as_it_was_and_the_app_starts(tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    before = snapshot(new.data, RUNTIME)
    request(new.data, action="import", source=str(tmp_path / "没有 这个 文件夹"))
    ready = desktop_start(new)
    failed = ready["import"]
    assert failed["state"] == "failed" and failed["error"]["code"]
    status = status_of(new.data, failed["import_id"])
    assert status["state"] == "failed" and status["error"] == failed["error"]
    assert ready["env"]["DSH_HOME"] == str(new.data / "dsh")  # READY as always
    assert snapshot(new.data, RUNTIME) == before


# ------------------------------------------------------------------------------------------------- portable

def test_the_portable_launcher_honours_the_request_before_the_workbench_starts(older, tmp_path, monkeypatch, capsys):
    root = make_bundle(tmp_path / "新版 OS Optics (1.1.0)", "1.1.0")
    new = oso_launcher.Bundle(root)
    new.prepare_data()
    request(new.data, action="import", source=str(older.root), lang="en")
    seen: dict = {}

    def start_workbench(bundle, workspace, port, env, lan_only=False):
        [status] = (bundle.data / "oso" / "i").glob("*/status.json")  # the import is done before the Host runs
        seen.update(status=json.loads(status.read_text(encoding="utf-8")), env=env)
        proc = types.SimpleNamespace(pid=os.getpid(), poll=lambda: None, wait=lambda timeout=None: 0)
        return types.SimpleNamespace(proc=proc, stop=lambda grace=8.0: None), "http://127.0.0.1:1/"

    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off",
                        lambda bundle, workspace, origin, env, warned=None, **k: (None, {"disabled": "VIEWER_FAILED"}))
    monkeypatch.setattr(oso_launcher, "start_workbench", start_workbench)
    monkeypatch.setattr(oso_launcher, "register_workspace_or_warn", lambda url, workspace: None)
    monkeypatch.setattr(oso_launcher, "probe_workbench", lambda url: 200)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state_file: 1)
    args = types.SimpleNamespace(workspace=None, lan_only=False, exit_after_ready=True, no_browser=True)
    assert oso_launcher.launch(new, args) == 0
    out = capsys.readouterr().out
    [line] = [line for line in out.splitlines() if line.startswith("OSO_READY ")]
    ready = json.loads(line[len("OSO_READY "):])
    assert ready["import"]["state"] == "done" and seen["status"]["state"] == "done"
    assert seen["env"][oso_launcher.SHELL_ENV] == "portable" and seen["env"][oso_launcher.DATA_DIR_ENV] == \
        str(new.data)
    report = json.loads(Path(ready["import"]["report"]).read_text(encoding="utf-8"))
    assert report["desktop"] is False and sorted(s["id"] for s in report["sessions"]) == sorted(OLDER_IDS)
    assert "2 conversations were started in the older folder" in out


# ------------------------------------------------------------------------------------------------- the real order

def read_line(proc: subprocess.Popen, timeout: float) -> str:
    """The next stdout line of ``proc`` within ``timeout`` seconds (bounded: a reader thread, never a loop)."""
    import threading  # noqa: PLC0415
    box: list[bytes] = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    assert box, f"no line within {timeout} s"
    return box[0].decode("ascii")


def test_request_relaunch_then_the_next_start_imports_before_ready(older, tmp_path):
    """The real processes, in the app's order: a running supervisor notices the Host's request and prints one
    OSO_DESKTOP_RELAUNCH line; the app stops it (stdin closes) and starts it again; that start imports before its
    READY line, which names the import."""
    new = desktop_bundle(tmp_path, helper=False)
    launcher = new.root / "app" / "launcher" / "oso_launcher.py"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OSO_", "PYTHON"))} | {"OSO_LANG": "en"}

    def start() -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-I", "-B", str(launcher), "--desktop-supervisor", "--data-dir",
                                 str(new.data)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, cwd=tmp_path)

    first = start()
    try:
        assert read_line(first, 60).startswith("OSO_DESKTOP_READY ")
        request(new.data, action="import", source=str(older.root))
        line = read_line(first, 30)
        assert line.startswith("OSO_DESKTOP_RELAUNCH ") and json.loads(line.split(" ", 1)[1]) == {"reason": "import"}
        assert (new.data / oso_launcher.IMPORT_REQUEST).is_file()  # nothing is imported while the app runs
        assert not (new.data / "oso" / "i").exists() or not list((new.data / "oso" / "i").glob("*/status.json"))
        time.sleep(2.5)  # two more turns of the supervisor's 1 s loop: the same request is announced only once
        rest, _ = first.communicate(timeout=60)  # closes stdin: the app stops the supervisor
        assert b"OSO_DESKTOP_RELAUNCH" not in rest and first.returncode == 0
    finally:
        if first.poll() is None:
            first.kill()
            first.communicate()
    second = start()
    try:
        line = read_line(second, 120)
        progress = []
        while line.startswith("OSO_DESKTOP_IMPORTING "):  # the import announces itself before READY (the app's timer)
            progress.append(json.loads(line.split(" ", 1)[1]))
            line = read_line(second, 120)
        assert progress and progress[0]["action"] == "import"
        assert line.startswith("OSO_DESKTOP_READY ")
        ready = json.loads(line.split(" ", 1)[1])
        status = status_of(new.data, ready["import"]["import_id"])  # written before READY was printed
        assert ready["import"]["state"] == "done" and status["state"] == "done"
        assert sorted(s["id"] for s in json.loads(Path(ready["import"]["report"]).read_text(
            encoding="utf-8"))["sessions"]) == sorted(OLDER_IDS)
        rest, _ = second.communicate(timeout=60)  # closes stdin: the app stops the supervisor
        assert b"OSO_DESKTOP_RELAUNCH" not in rest and second.returncode == 0
    finally:
        if second.poll() is None:
            second.kill()
            second.communicate()


# ------------------------------------------------------------------------------------------------- notices

@pytest.mark.parametrize("lang", ["en", "zh-CN"])
def test_the_session_notice_says_the_conversations_continue_here(lang):
    text = oso_launcher.message("import.sessions_moved", lang, count=2, title="我的 光学 项目（旧）")
    assert "2" in text and "我的 光学 项目（旧）" in text
    old_promises = {"en": "can be read but not continued", "zh-CN": "不能继续"}
    assert old_promises[lang] not in text
    title = oso_launcher.message("import.older_workspace_title", lang, title="我的 光学 项目")
    assert title != "我的 光学 项目" and "我的 光学 项目" in title


# ------------------------------------------------------------------------------------------------- handover

#: Runs the bundle's launcher with a shorter handover wait (the module constant; the product waits HANDOVER_WAIT_S).
SHORT_HANDOVER = """import importlib.util, sys
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.HANDOVER_WAIT_S = float(sys.argv[2])
sys.exit(module.main(sys.argv[3:]))
"""


def supervisor(new: oso_launcher.Bundle, tmp_path: Path, handover: float | None = None) -> subprocess.Popen:
    """The desktop app's supervisor, as the app starts it (``-I``, stdin a pipe, every OSO_* variable removed)."""
    launcher = new.root / "app" / "launcher" / "oso_launcher.py"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OSO_", "PYTHON"))} | {"OSO_LANG": "en"}
    args = ["--desktop-supervisor", "--data-dir", str(new.data)]
    if handover is None:
        command = [sys.executable, "-I", "-B", str(launcher), *args]
    else:
        runner = tmp_path / "short_handover.py"
        runner.write_text(SHORT_HANDOVER, encoding="utf-8")
        command = [sys.executable, "-I", "-B", str(runner), str(launcher), str(handover), *args]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                            cwd=tmp_path)


def ready_of(proc: subprocess.Popen, timeout: float = 120) -> tuple[dict, list[dict]]:
    """(READY, the OSO_DESKTOP_IMPORTING lines before it) of a supervisor."""
    progress = []
    line = read_line(proc, timeout)
    while line.startswith("OSO_DESKTOP_IMPORTING "):
        progress.append(json.loads(line.split(" ", 1)[1]))
        line = read_line(proc, timeout)
    assert line.startswith("OSO_DESKTOP_READY "), line
    return json.loads(line.split(" ", 1)[1]), progress


def stop(proc: subprocess.Popen) -> bytes:
    """Stop a supervisor the app's way (stdin closes); its remaining stdout."""
    try:
        rest, _ = proc.communicate(timeout=60)
        assert proc.returncode == 0
        return rest
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def test_the_relaunched_start_waits_for_the_earlier_supervisor_that_is_still_stopping(older, tmp_path):
    """The app relaunches for the import while its earlier instance still stops (Electron does not wait for the
    supervisor's exit): the new start must not skip the import because the earlier supervisor's record is live."""
    new = desktop_bundle(tmp_path, helper=False)
    older_before = full_snapshot(older.root)
    first = supervisor(new, tmp_path)
    second = None
    try:
        ready_of(first)
        request(new.data, action="import", source=str(older.root))
        assert read_line(first, 30).startswith("OSO_DESKTOP_RELAUNCH ")
        second = supervisor(new, tmp_path)  # the relaunched app's supervisor, while the first still runs
        time.sleep(1.5)  # it sees the first one's live record and waits
        assert second.poll() is None
        assert (new.data / oso_launcher.IMPORT_REQUEST).is_file()  # nothing done while the first one runs
        stop(first)  # the earlier instance finishes stopping
        ready, progress = ready_of(second)
        assert ready["import"]["state"] == "done" and progress
        assert status_of(new.data, ready["import"]["import_id"])["state"] == "done"
        assert b"OSO_DESKTOP_RELAUNCH" not in stop(second)
    finally:
        for proc in (first, second):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.communicate()
    assert full_snapshot(older.root) == older_before


def test_a_start_that_cannot_have_the_folder_defers_and_relaunches_once_the_other_start_is_gone(older, tmp_path):
    """The earlier supervisor does not stop within the handover wait: READY says the import was deferred (the
    request stays pending), and once that supervisor has gone the app is asked to restart once; that start imports."""
    new = desktop_bundle(tmp_path, helper=False)
    first = supervisor(new, tmp_path)
    second = third = None
    try:
        ready_of(first)
        request(new.data, action="import", source=str(older.root))
        assert read_line(first, 30).startswith("OSO_DESKTOP_RELAUNCH ")
        second = supervisor(new, tmp_path, handover=1.0)
        ready, progress = ready_of(second)
        deferred = ready["import"]
        assert deferred["state"] == "deferred" and deferred["action"] == "import" and not progress
        assert deferred["error"]["code"] == "IMPORT_DEFERRED" and "desktop" in deferred["error"]["params"]["users"]
        assert (new.data / oso_launcher.IMPORT_REQUEST).is_file() and not (new.data / "oso" / "i").exists()
        stop(first)
        line = read_line(second, 30)  # the other start has gone: now a restart can honour the request
        assert line.startswith("OSO_DESKTOP_RELAUNCH ") and json.loads(line.split(" ", 1)[1]) == {"reason": "import"}
        assert b"OSO_DESKTOP_RELAUNCH" not in stop(second)  # once
        third = supervisor(new, tmp_path)
        ready, _ = ready_of(third)
        assert ready["import"]["state"] == "done"
        stop(third)
    finally:
        for proc in (first, second, third):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.communicate()


def test_only_a_stopping_desktop_supervisor_is_waited_for(tmp_path, monkeypatch):
    run = tmp_path / "oso" / "run"
    run.mkdir(parents=True)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (run / f"headless-{other.pid}.json").write_text(json.dumps({"pid": other.pid, "kind": "headless"}),
                                                       encoding="utf-8")
        began = time.monotonic()
        assert oso_launcher.handover_users(tmp_path, wait_s=5.0) == ["headless"]  # a headless run is not waited for
        assert time.monotonic() - began < 2.0
        (run / f"headless-{other.pid}.json").write_text(json.dumps({"pid": other.pid, "kind": "desktop"}),
                                                       encoding="utf-8")
        began = time.monotonic()
        assert oso_launcher.handover_users(tmp_path, wait_s=0.6, poll_s=0.1) == ["desktop"]  # waited, in vain
        assert time.monotonic() - began >= 0.6
    finally:
        other.kill()
        other.communicate()
    assert oso_launcher.handover_users(tmp_path, wait_s=5.0) == []  # its process is gone: the record is stale


# ------------------------------------------------------------------------------------------------- failures

def desktop_output(bundle: oso_launcher.Bundle) -> list[str]:
    """Every machine line of one desktop supervisor start (stdin closed at once)."""
    out = io.BytesIO()
    stream = io.TextIOWrapper(out, encoding="utf-8")
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=io.BytesIO(b""), out=stream) == 0
    stream.flush()
    return out.getvalue().decode("ascii").splitlines()


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions that bind the user (not root)")
def test_a_request_the_start_cannot_even_file_is_set_aside_and_the_app_starts(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    before = snapshot(new.data, RUNTIME)
    request(new.data, action="import", source=str(older.root))
    imports = new.data / "oso" / "i"
    imports.mkdir(parents=True, exist_ok=True)
    imports.chmod(0o555)  # no import folder can be made (an unwritable folder, a locked one on Windows)
    try:
        ready = desktop_start(new)
        assert ready["import"]["state"] == "failed" and ready["import"]["action"] == "import"
        assert ready["import"]["error"]["code"] == "IMPORT_FAILED"
        assert not (new.data / oso_launcher.IMPORT_REQUEST).exists()  # never tried again
        assert (new.data / oso_launcher.IMPORT_REQUEST_REJECTED).is_file()
        assert desktop_start(new)["import"] is None  # the next start is clean
    finally:
        imports.chmod(0o755)
    assert snapshot(new.data, RUNTIME) == before


def test_a_stop_signal_during_the_import_undoes_it_and_says_so(older, tmp_path, no_viewer, monkeypatch):
    new = desktop_bundle(tmp_path, helper=False)
    before = snapshot(new.data, RUNTIME)
    request(new.data, action="import", source=str(older.root))
    original, placed = os.replace, []

    def replace(src, dst, *args, **kwargs):
        if f"{os.sep}s{os.sep}" in str(src) and "oso" in Path(src).parts and len(placed) == 3:
            raise SystemExit(0)  # the stop signal's handler (install_stop_handlers) while files are being placed
        if f"{os.sep}s{os.sep}" in str(src):
            placed.append(dst)
        return original(src, dst, *args, **kwargs)

    monkeypatch.setattr(oso_launcher.os, "replace", replace)
    out = io.BytesIO()
    stream = io.TextIOWrapper(out, encoding="utf-8")
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(new, args, stdin=io.BytesIO(b""), out=stream) == 0
    monkeypatch.setattr(oso_launcher.os, "replace", original)
    stream.flush()
    assert len(placed) == 3 and b"OSO_DESKTOP_READY" not in out.getvalue()  # it stopped, as asked
    [folder] = (new.data / "oso" / "i").iterdir()
    status = status_of(new.data, folder.name)
    assert status["state"] == "failed" and status["error"]["code"] == "IMPORT_INTERRUPTED"
    assert snapshot(new.data, RUNTIME) == before  # what it had placed was taken out again
    assert desktop_start(new)["import"] is None  # nothing left to recover


#: Runs one in-app import or rollback in a process killed (os._exit, as by SIGKILL or Windows' TerminateProcess)
#: right before its K-th change to the data folder outside oso/i and oso/run; "done": right before status "done";
#: "term:K": the whole desktop supervisor (main), sent SIGTERM (the app's stop) right before the K-th change.
KILLER = """import importlib.util, os, signal, sys
from pathlib import Path
root, data, kill_at = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
spec = importlib.util.spec_from_file_location("oso_launcher", root / "app" / "launcher" / "oso_launcher.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
count = [0]

def user_data(path):
    try:
        rel = Path(path).resolve().relative_to(data.resolve()).as_posix()
    except ValueError:
        return False
    return rel.split("/")[:2] not in (["oso", "i"], ["oso", "run"], ["oso", "logs"])

def counted(function):
    def wrapper(*paths, **kwargs):
        if any(user_data(p) for p in paths[:2] if isinstance(p, (str, os.PathLike))):
            count[0] += 1
            if kill_at.isdigit() and count[0] == int(kill_at):
                os._exit(9)
            if kill_at == f"term:{count[0]}":
                os.kill(os.getpid(), signal.SIGTERM)
        return function(*paths, **kwargs)
    return wrapper

for name in ("replace", "rename", "unlink", "rmdir", "mkdir"):
    setattr(os, name, counted(getattr(os, name)))
status = module.write_import_status
def write_status(folder, action, state, *args, **kwargs):
    if kill_at == "done" and state == "done":
        os._exit(9)
    return status(folder, action, state, *args, **kwargs)
module.write_import_status = write_status
if kill_at.startswith("term:"):
    module.start_viewer_or_off = lambda *args, **kwargs: (None, {"disabled": "VIEWER_FAILED"})
    sys.exit(module.main(["--desktop-supervisor", "--data-dir", str(data)]))
bundle = module.Bundle(root, data, shell="desktop")
module.process_import_request(bundle, desktop=True, file=sys.stderr)
print(count[0])
"""


def killed(new: oso_launcher.Bundle, tmp_path: Path, kill_at: str) -> subprocess.CompletedProcess:
    script = tmp_path / "killer.py"
    script.write_text(KILLER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OSO_", "PYTHON"))} | {"OSO_LANG": "en"}
    return subprocess.run([sys.executable, "-I", "-B", str(script), str(new.root), str(new.data), kill_at],
                          capture_output=True, env=env, timeout=120)


def test_an_import_killed_at_any_change_is_undone_at_the_next_start(older, tmp_path, no_viewer):
    """Kill the import before each of its changes to this data folder in turn (each file put in place, each copy
    moved aside, each folder made, the design tree and Live history renamed in): the next start finds it stopped,
    undoes it from its journal and reports IMPORT_INTERRUPTED; this folder is as it was and the older folder was
    never written."""
    older_before = full_snapshot(older.root)
    dry = desktop_bundle(tmp_path / "dry", helper=False)
    request(dry.data, action="import", source=str(older.root))
    done = killed(dry, tmp_path, "never")
    assert done.returncode == 0, done.stderr
    changes = int(done.stdout.split()[-1])
    assert changes >= 10  # every file, folder and copy set aside is a change
    for point in range(1, changes + 1):  # before each change in turn
        new = desktop_bundle(tmp_path / f"kill-{point}", helper=False)
        before = snapshot(new.data, RUNTIME)
        request(new.data, action="import", source=str(older.root))
        stopped = killed(new, tmp_path, str(point))
        assert stopped.returncode == 9, (point, stopped.stderr)
        [folder] = (new.data / "oso" / "i").iterdir()
        assert json.loads((folder / "status.json").read_text(encoding="utf-8"))["state"] == "running"
        ready = desktop_start(new)
        assert ready["import"]["state"] == "failed", point
        assert ready["import"]["error"] == {"code": "IMPORT_INTERRUPTED", "params": {"import_id": folder.name}}
        assert status_of(new.data, folder.name)["error"]["code"] == "IMPORT_INTERRUPTED"
        assert snapshot(new.data, RUNTIME) == before, point
        assert not (folder / "s").exists()  # its staging copy is gone too
        assert desktop_start(new)["import"] is None  # recovered once
    assert full_snapshot(older.root) == older_before


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals (Windows ends the process outright: the kill test)")
def test_the_apps_stop_signal_during_an_import_undoes_it_at_once(older, tmp_path, no_viewer):
    """The real supervisor process gets SIGTERM (the app's stop when READY is late) while it places files: it undoes
    the import before it exits, prints no READY, and records IMPORT_INTERRUPTED; the next start has nothing to do."""
    new = desktop_bundle(tmp_path, helper=False)
    before = snapshot(new.data, RUNTIME)
    request(new.data, action="import", source=str(older.root))
    stopped = killed(new, tmp_path, "term:12")
    assert stopped.returncode == 0 and b"OSO_DESKTOP_READY" not in stopped.stdout, stopped.stderr
    assert b"OSO_DESKTOP_IMPORTING" in stopped.stdout
    [folder] = (new.data / "oso" / "i").iterdir()
    assert status_of(new.data, folder.name)["error"]["code"] == "IMPORT_INTERRUPTED"
    assert snapshot(new.data, RUNTIME) == before
    assert desktop_start(new)["import"] is None


def test_an_import_killed_after_it_completed_is_reported_done(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.root))
    assert killed(new, tmp_path, "done").returncode == 9
    ready = desktop_start(new)
    assert ready["import"]["state"] == "done" and status_of(new.data, ready["import"]["import_id"])["recovered"]
    assert (new.data / "dsh" / "skills" / "我的 技能" / "SKILL.md").is_file()  # the import stays


def test_a_killed_rollback_is_finished_at_the_next_start(older, tmp_path, no_viewer):
    older_before = full_snapshot(older.root)
    dry = desktop_bundle(tmp_path / "dry", helper=False)
    request(dry.data, action="import", source=str(older.root))
    import_id = desktop_start(dry)["import"]["import_id"]
    request(dry.data, action="rollback", import_id=import_id)
    done = killed(dry, tmp_path, "never")
    assert done.returncode == 0, done.stderr
    changes = int(done.stdout.split()[-1])
    for point in range(1, changes + 1):
        new = desktop_bundle(tmp_path / f"kill-{point}", helper=False)
        before = snapshot(new.data, RUNTIME)
        request(new.data, action="import", source=str(older.root))
        import_id = desktop_start(new)["import"]["import_id"]
        request(new.data, action="rollback", import_id=import_id)
        assert killed(new, tmp_path, str(point)).returncode == 9
        assert status_of(new.data, import_id)["state"] == "running"
        ready = desktop_start(new)
        assert (ready["import"]["action"], ready["import"]["state"]) == ("rollback", "rolled-back"), point
        status = status_of(new.data, import_id)
        assert status["state"] == "rolled-back" and status["kept_changed"] == []
        assert snapshot(new.data, RUNTIME) == before, point
    assert full_snapshot(older.root) == older_before


def test_a_long_import_announces_itself_until_ready(older, tmp_path, no_viewer, monkeypatch):
    """The app gives a start a fixed time to become ready: while an import runs, the supervisor says so at once and
    then at each IMPORT_PROGRESS_S, all before READY."""
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.root))
    real = oso_launcher.import_user_data

    def slow(*args, **kwargs):
        time.sleep(0.5)
        return real(*args, **kwargs)

    monkeypatch.setattr(oso_launcher, "import_user_data", slow)
    monkeypatch.setattr(oso_launcher, "IMPORT_PROGRESS_S", 0.1)
    lines = desktop_output(new)
    kinds = [line.split(" ", 1)[0] for line in lines]
    first_ready = kinds.index("OSO_DESKTOP_READY")
    assert kinds[:first_ready].count("OSO_DESKTOP_IMPORTING") >= 3
    assert "OSO_DESKTOP_IMPORTING" not in kinds[first_ready:]
    beats = [json.loads(line.split(" ", 1)[1]) for line in lines[:first_ready]]
    assert {b["action"] for b in beats} == {"import"}
    assert json.loads(lines[first_ready].split(" ", 1)[1])["import"]["state"] == "done"
    assert desktop_output(new)[0].startswith("OSO_DESKTOP_READY ")  # no request: no such line


# ------------------------------------------------------------------------------------------------- edge cases

def test_an_import_into_a_folder_never_started_leaves_the_installation_records_behind(older, tmp_path):
    root = make_bundle(tmp_path / "新版 OS Optics (1.1.0)", "1.1.0")
    new = oso_launcher.Bundle(root)
    new.prepare_data()
    assert not (new.data / "dsh" / ".credentials.yaml").exists()
    report = oso_launcher.import_user_data(new, older.data.resolve())
    secrets = (new.data / "dsh" / ".credentials.yaml").read_text(encoding="utf-8")
    assert "host-authentication-token" not in secrets and "fixture-older-installation-secret" not in secrets
    assert "llm-pi-ai/openai" in secrets and "mcp-oauth/github" in secrets and "fixture-older-lab-key" in secrets
    credentials = report["credentials"]
    assert credentials["installation_records"] == ["host-authentication-token/browser-signing"]
    assert set(credentials["added_records"]) == {"llm-pi-ai/openai", "mcp-oauth/github"}
    assert set(credentials["added_refs"]) == {"LAB_GATEWAY_API_KEY", "SHARED_API_KEY"}


def test_a_conversation_that_names_the_older_folder_through_a_link_is_the_older_folders(tmp_path):
    real = tmp_path / "真的 文件夹"
    (real / "workspace").mkdir(parents=True)
    link = tmp_path / "链接"
    os.symlink(real, link, target_is_directory=True)
    roots = [os.path.realpath(real)]
    assert oso_launcher.in_older_folder(str(link / "workspace"), roots)
    assert oso_launcher.in_older_folder(str(real / "workspace"), roots)
    assert not oso_launcher.in_older_folder(str(tmp_path / "其他"), roots)


def summary_lines(report: dict, bundle: oso_launcher.Bundle, source: Path) -> str:
    out = io.StringIO()
    oso_launcher.import_summary(bundle, report, source, file=out)
    return out.getvalue()


def test_the_notices_name_where_the_settings_came_from_and_only_the_routes_imported(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.root), lang="en")
    path = Path(desktop_start(new)["import"]["report"])
    report = json.loads(path.read_text(encoding="utf-8")) | {"report": str(path)}
    report["providers"] = {"profile": oso_launcher.DESKTOP_PROFILE_PATCH, "status": "merged",
                           "routes": [{"id": "lab-gateway", "result": "added"},
                                      {"id": "desk-gateway", "result": "conflict-kept-this-folder"}]}
    report["credentials"]["routes"] = [{"route": "lab-gateway", "resolves": False, "via": None},
                                       {"route": "desk-gateway", "resolves": False, "via": None}]
    report["desktop_profile"] = {"profile": oso_launcher.DESKTOP_PROFILE_PATCH, "added": ["added-entry"],
                                 "conflicts": ["differing-entry"], "skipped": []}
    report["settings"] = {"profile": oso_launcher.DESKTOP_PROFILE_PATCH, "from": oso_launcher.WEB_PROFILE_PATCH}
    from_web = summary_lines(report, new, older.data)
    assert "web workbench" in from_web
    keys = [line for line in from_web.splitlines() if "no API key here yet" in line]
    assert len(keys) == 1 and "lab-gateway" in keys[0] and "desk-gateway" not in keys[0]  # not this folder's own
    report["settings"]["from"] = oso_launcher.DESKTOP_PROFILE_PATCH  # an older desktop data folder
    from_desktop = summary_lines(report, new, older.data)
    assert "web workbench" not in from_desktop
    assert "added-entry" in from_desktop and "differing-entry" in from_desktop
    report["carry_conversations"] = False
    assert "each one is continued" not in summary_lines(report, new, older.data)


def test_a_bundle_missing_the_import_helper_says_so_in_the_report(older, tmp_path, no_viewer, monkeypatch):
    new = desktop_bundle(tmp_path, helper=False)
    node = new.node  # the bundle's runtime is there, the helper is not: a packaging defect, not a source checkout
    node.parent.mkdir(parents=True, exist_ok=True)
    node.write_bytes(b"")
    write_tree(new.root, {"app/node_modules/yaml/package.json": "{}"})
    monkeypatch.setattr(oso_launcher, "IMPORT_HELPER", "not-shipped.cjs")
    assert oso_launcher.import_tools_missing(new) == ["helper"] and oso_launcher.import_tools(new) is None
    request(new.data, action="import", source=str(older.root))
    report = json.loads(Path(desktop_start(new)["import"]["report"]).read_text(encoding="utf-8"))
    assert report["providers"]["status"] == "helper-missing" and report["providers"]["missing"] == ["helper"]


def test_the_import_helper_reads_and_copies_entries_that_use_anchors_and_aliases(tmp_path):
    root = make_bundle(tmp_path / "OS Optics", "1.1.0", helper=True)
    tools = oso_launcher.import_tools(oso_launcher.Bundle(root))
    layer_text = HEAD + ("- id: one\n  config: &shared\n    source: older\n    n: 1\n"
                         "- id: other\n  config: *shared\n")
    answer = oso_launcher.run_import_helper(tools, {"op": "parse-profiles", "texts": {"x": layer_text}})
    values = {e["id"]: e["value"] for e in answer["x"]["entries"]}
    assert values["other"]["config"] == {"source": "older", "n": 1} == values["one"]["config"]
    target = HEAD + "- id: mine\n  config: &shared\n    source: mine\n- id: mine2\n  config: *shared\n"
    applied = oso_launcher.run_import_helper(tools, {"op": "apply-profile", "target": target, "incoming": layer_text,
                                                     "add_entries": [1], "conflict_entries": [0, 1]})
    check = oso_launcher.run_import_helper(tools, {"op": "parse-profiles", "texts": {
        "t": applied["text"], "c": applied["conflict_text"]}})
    merged = {e["id"]: e["value"] for e in check["t"]["entries"]}
    assert merged["mine2"]["config"] == {"source": "mine"}  # this folder's own alias still names its own anchor
    assert merged["other"]["config"] == {"source": "older", "n": 1}
    assert [e["value"]["config"] for e in check["c"]["entries"]] == [{"source": "older", "n": 1}] * 2


# ------------------------------------------------------------------------------------------------- Live history of 1.0

#: The Live records of the Kit of OS Optics 1.0 (os-optics-kit 0.8.0), in the shapes it writes (fields as found in a
#: v1.0.0 folder's channel after `live run`): one design case with one version and one finished attempt.
def v1_design(project: str, case: str, run_dir: str) -> dict[str, str]:
    created = {"created_at": "2026-12-16T05:43:49.892Z", "created_t": 1797399829.8928053}
    project_copy = json.dumps({"schema": "os-optics.project", "surfaces": [case]}, indent=1) + "\n"
    digest = hashlib.sha256(project_copy.encode()).hexdigest()
    version = {"schema": "os-optics-kit.live.version", "schema_version": 1, "case_id": case, "version_id": "v1",
               "number": 1, "parent": None, "parent_basis": "root", "document_sha256": "1" * 64,
               "project": project, "label": None, "agent": "fixture", "changes": None, "project_sha256": digest,
               "project_copy": "versions/v1.project.json", **created}
    attempt = {"schema": "os-optics-kit.live.attempt", "schema_version": 1, "case_id": case, "attempt": 1,
               "version_id": "v1", "label": None, "agent": "fixture", "project": project, "project_sha256": digest,
               "document_sha256": "1" * 64, "run_dir": run_dir, "started_at": created["created_at"], "pid": 620,
               "wavelengths_nm": [532.0], "changes": None, "engine_args": []}
    end = {"schema": "os-optics-kit.live.end", "schema_version": 1, "case_id": case, "version_id": "v1",
           "attempt": 1, "exit_code": 0, "finished_at": "2026-12-16T05:43:52.145Z", "run_dir": run_dir,
           "execution_outcome": "COMPLETED", "run_manifest": {"sha256": "2" * 64, "size": 4484, "mtime_ns": 1},
           "run_project_sha256": digest, "input_binding": "exact", "events": 2}
    return {"case.json": json.dumps({"schema": "os-optics-kit.live.case", "schema_version": 1, "case_id": case,
                                     "title": f"{case} (v1)", "created_by": "fixture", **created}, indent=1),
            "current.json": json.dumps({"schema": "os-optics-kit.live.current", "schema_version": 1, "case_id": case,
                                        "version_id": "v1", "by": "fixture", "reason": "run"}, indent=1),
            "versions/v1.json": json.dumps(version, indent=1), "versions/v1.project.json": project_copy,
            "attempts/1.json": json.dumps(attempt, indent=1), "attempts/beat-1.json": "{\"t\": 1}\n",
            "attempts/events-1.jsonl": "{\"seq\": 1}\n{\"seq\": 2}\n", "attempts/end-1.json": json.dumps(end, indent=1),
            "registry.lock": ""}


def v1_channel(data: Path, project: str, windows: bool = False, posix: bool = False) -> str:
    """The folder of the Live channel the Kit of OS Optics 1.0 used for ``project``, relative to the data folder: in
    its user cache (XDG_CACHE_HOME=<data>/xdg/cache; Windows: LOCALAPPDATA=<data>/localappdata), named
    sha256(the Project's folder, resolved; lowercased on Windows)[:16] (live/channel.py folder_channel). ``posix``:
    the channel a Kit on a POSIX host wrote for a POSIX ``project``, its folder by POSIX rules whatever the host of the
    test (the launcher reads it as os.path.dirname of the recorded path, which keeps its "/" on Windows too)."""
    folder = posixpath.dirname(project) if posix else str(Path(project).parent)
    key = hashlib.sha256((folder.lower() if windows else folder).encode("utf-8")).hexdigest()[:16]
    return f"{'localappdata' if windows else 'xdg/cache'}/os-optics-kit/live/{key}"


def put_v1_design(data: Path, project: str, case: str, windows: bool = False, records: bool = True,
                  posix: bool = False) -> str:
    channel = v1_channel(data, project, windows, posix)
    files = v1_design(project, case, posixpath.join(posixpath.dirname(project), "results", case) if posix
                      else str(Path(project).parent / "results" / case))
    if not records:  # a case registered but never run, whose records name no Project
        files = {"case.json": files["case.json"]}
    write_tree(data, {f"{channel}/designs/{case}/{rel}": text for rel, text in files.items()})
    return f"{channel}/designs/{case}"


def live_files(data: Path, design_rel: str) -> dict[str, str]:
    return {rel: digest for rel, digest in oso_launcher.tree_listing(data / design_rel) if not rel.endswith(".lock")}


def test_the_v1_live_history_of_the_older_workspace_is_added_here_and_undone(older, tmp_path, no_viewer):
    ws = os.path.realpath(older.data / "workspace")
    (older.data / "workspace" / "notes").mkdir(exist_ok=True)
    # where the older folder was before it was moved: its workspace by its last two names (data/workspace), recorded
    # as the Kit of OS Optics 1.0 on this OS did (live/registry.py: Path.resolve().as_posix(), on Windows with its
    # drive, C:/...; live/channel.py: on Windows the channel in LOCALAPPDATA, named by the lowercased path)
    earlier = Path(Path(tmp_path.anchor), "媒体", "旧 位置", "OS Optics 1.0", older.data.name, "workspace").as_posix()
    ours = {"older-live": put_v1_design(older.data, f"{ws}/deliverable/older-live.json", "older-live"),
            "beam-expander": put_v1_design(older.data, f"{earlier}/deliverable/project.json", "beam-expander",
                                           windows=sys.platform == "win32"),
            "Windows case": put_v1_design(older.data, f"{ws}/lens.json", "Windows case", windows=True),
            "notes-case": put_v1_design(older.data, f"{ws}/notes/p.json", "notes-case", records=False)}
    # another folder's, written by the Kit of OS Optics 1.0 on a POSIX host (ELSEWHERE is a POSIX path on any host)
    elsewhere = put_v1_design(older.data, f"{ELSEWHERE}/telescope.json", "telescope", posix=True)
    clash = put_v1_design(older.data, f"{ws}/deliverable/desk-live.json", "desk-live")
    write_tree(older.data, {"xdg/cache/os-optics-kit/run-dirs/a1cf87625bb79e2a968969890abf2680.lock": ""})
    new = desktop_bundle(tmp_path, helper=False)
    own = {"workspace/.os-optics/VERSION": "1\n",
           "workspace/.os-optics/live/designs/desk-live/case.json": "{\"case_id\": \"desk-live\"}\n",
           "workspace/.os-optics/live/designs/desk-live/attempts/1.json": "{\"attempt\": 1}\n"}
    write_tree(new.data, own)
    new_before = snapshot(new.data, RUNTIME)
    older_before = full_snapshot(older.root)

    request(new.data, action="import", source=str(older.root))
    imported = desktop_start(new)["import"]
    assert imported["state"] == "done", imported
    folder = new.data / "oso" / "i" / imported["import_id"]
    report = json.loads(Path(imported["report"]).read_text(encoding="utf-8"))
    live = report["live"]
    channel = "workspace/.os-optics/live/designs"
    for name, source_rel in ours.items():  # each design whole, beside this workspace's own, records as they were
        assert name in live["added"]
        assert live_files(new.data, f"{channel}/{name}") == live_files(older.data, source_rel), name
        assert not (new.data / channel / name / "registry.lock").exists()
    assert "设计 A" in live["added"]  # the older workspace's own channel (a later Kit's) as before
    placed = {f["path"] for f in report["files"]}
    assert {f"{channel}/older-live/{rel}" for rel in live_files(older.data, ours["older-live"])} <= placed
    # this workspace's own design of the same name stays; the older one is kept in c/, named
    assert all((new.data / rel).read_text(encoding="utf-8") == text for rel, text in own.items())
    assert "desk-live" in live["conflicts"]
    [kept] = [k for k in live["conflicts_kept"] if k.endswith("/desk-live")]
    assert live_files(folder, kept) == live_files(older.data, clash)
    # another folder's history is not this workspace's: it is named, never silently left out
    [other] = [item for item in live["not_carried"] if "telescope" in item["designs"]]
    assert other["reason"] == "other-folder" and other["folder"] == ELSEWHERE
    assert other["channel"] == str(Path(elsewhere).parent.parent.as_posix())
    assert "telescope" not in live["added"] and not (new.data / channel / "telescope").exists()
    assert not (new.data / "xdg" / "cache" / "os-optics-kit").exists()  # the cache itself is never copied
    summary = summary_lines(report | {"report": imported["report"]}, new, older.data)
    assert "telescope" in summary and "older-live" in summary
    assert full_snapshot(older.root) == older_before

    request(new.data, action="rollback", import_id=imported["import_id"])
    assert desktop_start(new)["import"]["state"] == "rolled-back"
    for name in ours:
        assert not (new.data / channel / name).exists()
    assert snapshot(new.data, RUNTIME) == new_before
    assert full_snapshot(older.root) == older_before


def test_a_v1_live_channel_too_deep_for_windows_paths_stops_the_import_before_anything_is_copied(older, tmp_path):
    ws = os.path.realpath(older.data / "workspace")
    name = "a-long-case-name-" + "x" * 200  # longer than any other path of the import
    put_v1_design(older.data, f"{ws}/deliverable/p.json", name)
    new = desktop_bundle(tmp_path, helper=False)
    before = snapshot(new.data, RUNTIME)
    with pytest.raises(oso_launcher.LaunchError) as stopped:
        oso_launcher.import_user_data(new, older.data, desktop=True, max_path=len(str(new.data)) + 100)
    assert stopped.value.code == "IMPORT_PATH_TOO_LONG" and name in stopped.value.values["path"]
    assert snapshot(new.data, RUNTIME) == before


# ------------------------------------------------------------------------------------------------- undo and settings

def parsed_layer(tools, text: str) -> dict:
    answer = oso_launcher.run_import_helper(tools, {"op": "parse-profiles", "texts": {"x": text}})["x"]
    assert answer["ok"], answer
    return {e["id"]: e["value"] for e in answer["entries"]}


def use_older_model(new: oso_launcher.Bundle) -> None:
    """What "Use the older folder's model" does: the runtime's settings update of the default model, in place."""
    profile = new.data / oso_launcher.DESKTOP_PROFILE_PATCH
    text = profile.read_text(encoding="utf-8")
    mine = "    provider: desk-gateway\n    model: desk-model\n"
    assert text.count(mine) == 1
    profile.write_text(text.replace(mine, "    provider: lab-gateway\n    model: lab-model\n"), encoding="utf-8")


def default_of(tools, new: oso_launcher.Bundle) -> dict | None:
    entries = parsed_layer(tools, (new.data / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8"))
    return (entries.get("agent-default-model") or {}).get("config")


def test_undo_after_use_older_model_puts_back_this_folders_default_and_takes_out_the_routes(older, tmp_path,
                                                                                           no_viewer):
    new = desktop_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    request(new.data, action="import", source=str(older.root))
    import_id = desktop_start(new)["import"]["import_id"]
    report = json.loads((new.data / "oso" / "i" / import_id / "report.json").read_text(encoding="utf-8"))
    added = sorted(r["id"] for r in report["providers"]["routes"] if r["result"] == "added")
    assert "lab-gateway" in added
    use_older_model(new)
    assert default_of(tools, new) == {"provider": "lab-gateway", "model": "lab-model"}
    used = (new.data / oso_launcher.DESKTOP_PROFILE_PATCH).read_bytes()

    request(new.data, action="rollback", import_id=import_id)
    undone = desktop_start(new)["import"]
    assert undone["state"] == "rolled-back"
    status = status_of(new.data, import_id)
    # the user's change made the layer one the file undo leaves; it counts as restored once the settings undo has
    # brought it back to exactly what it was before the import
    kept = oso_launcher.DESKTOP_PROFILE_PATCH in [k["path"] for k in status["kept_changed"]]
    profile = new.data / oso_launcher.DESKTOP_PROFILE_PATCH
    assert kept != (profile.read_bytes() == OWN_PROFILE.encode("utf-8"))
    # the key the import brought is gone, so the default goes back to this folder's own, which still works
    assert "LAB_GATEWAY_API_KEY" not in (new.data / "dsh" / ".credentials.yaml").read_text(encoding="utf-8")
    assert default_of(tools, new) == {"provider": "desk-gateway", "model": "desk-model"}
    assert status["default_model_restored"] == {"from": {"provider": "lab-gateway", "model": "lab-model"},
                                                "to": {"provider": "desk-gateway", "model": "desk-model"}}
    assert status["default_model_error"] is None
    # the routes it added and nobody changed are taken out of the layer; this folder's own stay as they were
    routes = parsed_layer(tools, (new.data / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8"))[
        "llm-pi-ai"]["config"]["providers"]
    assert not set(added) & set(routes)
    own = parsed(OWN_ENTRIES)[1][1]["config"]["providers"]
    assert routes == own
    assert sorted(status["settings_undo"]["routes_removed"]) == added
    saved = new.data / "oso" / "i" / import_id / status["settings_undo"]["saved"]
    assert saved.read_bytes() == used  # the layer as the user left it is kept
    # a new import finds the older routes missing again (not "already here")
    request(new.data, action="import", source=str(older.root))
    again = json.loads(Path(desktop_start(new)["import"]["report"]).read_text(encoding="utf-8"))
    assert {r["id"]: r["result"] for r in again["providers"]["routes"]}["lab-gateway"] == "added"


def test_undo_keeps_an_imported_route_the_user_changed_and_still_restores_an_unusable_default(older, tmp_path,
                                                                                              no_viewer):
    new = desktop_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    request(new.data, action="import", source=str(older.root))
    import_id = desktop_start(new)["import"]["import_id"]
    use_older_model(new)
    profile = new.data / oso_launcher.DESKTOP_PROFILE_PATCH
    text = profile.read_text(encoding="utf-8")
    assert text.count("127.0.0.1:9/lab") == 1
    profile.write_text(text.replace("127.0.0.1:9/lab", "127.0.0.1:9/lab-edited"), encoding="utf-8")
    request(new.data, action="rollback", import_id=import_id)
    desktop_start(new)
    status = status_of(new.data, import_id)
    routes = parsed_layer(tools, profile.read_text(encoding="utf-8"))["llm-pi-ai"]["config"]["providers"]
    assert routes["lab-gateway"]["baseURL"].endswith("/lab-edited")  # the user's own edit stays
    assert "lab-gateway" in status["settings_undo"]["routes_kept"]
    assert default_of(tools, new) == {"provider": "desk-gateway", "model": "desk-model"}  # its key went away


def test_undo_says_when_neither_the_default_nor_the_one_before_can_be_used(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    secrets = new.data / "dsh" / ".credentials.yaml"
    secrets.write_text(OWN_CREDENTIALS.replace("  DESK_GATEWAY_API_KEY: fixture-new-desk-key\n", ""),
                       encoding="utf-8")  # this folder's own default had no key before the import either
    request(new.data, action="import", source=str(older.root))
    import_id = desktop_start(new)["import"]["import_id"]
    use_older_model(new)
    request(new.data, action="rollback", import_id=import_id)
    desktop_start(new)
    status = status_of(new.data, import_id)
    assert status["default_model_restored"] is None
    assert status["default_model_error"] == {"code": "IMPORT_UNDO_DEFAULT_MODEL_UNUSABLE",
                                             "params": {"route": "lab-gateway", "model": "lab-model"}}
    assert default_of(tools, new) == {"provider": "lab-gateway", "model": "lab-model"}  # left; the app asks


def test_undo_takes_out_the_default_the_import_added_when_this_folder_had_none(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    profile = new.data / oso_launcher.DESKTOP_PROFILE_PATCH
    profile.write_text(layer(OWN_ENTRIES[:2]), encoding="utf-8")  # no default model of its own
    request(new.data, action="import", source=str(older.root))
    import_id = desktop_start(new)["import"]["import_id"]
    assert default_of(tools, new) == {"provider": "lab-gateway", "model": "lab-model"}  # the older one, usable
    text = profile.read_text(encoding="utf-8")
    profile.write_text(text.replace("designMode: user-directed", "designMode: autonomous"), encoding="utf-8")
    request(new.data, action="rollback", import_id=import_id)
    desktop_start(new)
    status = status_of(new.data, import_id)
    assert default_of(tools, new) is None  # as before the import: the app's own default
    assert status["default_model_restored"] == {"from": {"provider": "lab-gateway", "model": "lab-model"},
                                                "to": None}
    assert "designMode: autonomous" in profile.read_text(encoding="utf-8")  # the user's change stays


def test_the_helper_edits_a_layer_keeping_what_it_does_not_touch(tmp_path):
    root = make_bundle(tmp_path / "OS Optics", "1.1.0", helper=True)
    tools = oso_launcher.import_tools(oso_launcher.Bundle(root))
    text = layer(OLDER_ENTRIES).replace("    designMode: autonomous\n", "    designMode: autonomous  # mine\n")
    edited = oso_launcher.run_import_helper(tools, {
        "op": "edit-profile", "target": text, "remove_entries": ["webserver"], "remove_routes": ["openai"],
        "route_entry": "llm-pi-ai", "default_entry": "agent-default-model",
        "default_model": {"provider": "local", "model": "local-model"}})["text"]
    assert edited.startswith(HEAD) and "# mine" in edited
    entries = parsed_layer(tools, edited)
    assert "webserver" not in entries and "openai" not in entries["llm-pi-ai"]["config"]["providers"]
    assert set(entries["llm-pi-ai"]["config"]["providers"]) == set(OLDER_ENTRIES[1]["config"]["providers"]) - {"openai"}
    assert entries["agent-default-model"]["config"] == {"provider": "local", "model": "local-model"}
    cleared = oso_launcher.run_import_helper(tools, {"op": "edit-profile", "target": edited,
                                                     "default_entry": "agent-default-model", "default_model": None})
    assert "agent-default-model" not in parsed_layer(tools, cleared["text"])


# ------------------------------------------------------------------------------------------------- older titles

def test_the_older_workspace_title_follows_the_requests_language_without_doubling(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.root), lang="en")
    first = desktop_start(new)["import"]["import_id"]
    records = json.loads((new.data / oso_launcher.WORKSPACE_STORAGE).read_text(encoding="utf-8"))["tables"][
        "workspaces"]
    english = oso_launcher.message("import.older_workspace_title", "en", title="我的 光学 项目")
    assert records["w-old"]["title"] == english
    # the user renames something in the list; the undo keeps it (changed since), with the English title
    storage = new.data / oso_launcher.WORKSPACE_STORAGE
    storage.write_text(storage.read_text(encoding="utf-8").replace('"initialized": true', '"initialized": true '),
                       encoding="utf-8")
    request(new.data, action="rollback", import_id=first)
    desktop_start(new)
    request(new.data, action="import", source=str(older.root), lang="zh-CN")
    desktop_start(new)
    records = json.loads(storage.read_text(encoding="utf-8"))["tables"]["workspaces"]
    chinese = oso_launcher.message("import.older_workspace_title", "zh-CN", title="我的 光学 项目")
    assert records["w-old"]["title"] == chinese  # one mark, in the language of this request


def test_a_record_an_earlier_import_marked_is_not_marked_twice(tmp_path):
    marked = oso_launcher.message("import.older_workspace_title", "zh-CN",
                                  title=oso_launcher.message("import.older_workspace_title", "en", title="镜头"))
    incoming = json.loads(workspace_list({"w1": workspace_record("/older/data/workspace", ["s1"], marked)}, "w1"))
    merged, info = oso_launcher.merge_workspace_lists(
        None, incoming, [], older=lambda path: True,
        mark=lambda title: oso_launcher.message("import.older_workspace_title", "en",
                                                title=oso_launcher.older_title_base(title)))
    assert merged["tables"]["workspaces"]["w1"]["title"] == \
        oso_launcher.message("import.older_workspace_title", "en", title="镜头")


@pytest.mark.parametrize("lang", ["en", "zh-CN"])
def test_a_command_line_import_marks_the_older_workspace_in_the_launchers_language(older, tmp_path, monkeypatch,
                                                                                    lang):
    new = desktop_bundle(tmp_path, helper=False)
    monkeypatch.setenv("OSO_LANG", lang)
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", None)
    assert oso_launcher.import_data(new, older.root, desktop=True) == 0
    records = json.loads((new.data / oso_launcher.WORKSPACE_STORAGE).read_text(encoding="utf-8"))["tables"][
        "workspaces"]
    assert records["w-old"]["title"] == oso_launcher.message("import.older_workspace_title", lang,
                                                             title="我的 光学 项目")


# ------------------------------------------------------------------------------------------------- review round 2

def portable_bundle(tmp_path: Path, helper: bool) -> oso_launcher.Bundle:
    """A portable OS Optics 1.1 after its first start: its web settings layer still the shipped default."""
    new = oso_launcher.Bundle(make_bundle(tmp_path / "新版 OS Optics (1.1.0)", "1.1.0", helper=helper))
    new.prepare_data()
    new.default_workspace()
    return new


def portable_start(new: oso_launcher.Bundle) -> dict:
    """What a portable start does with a pending in-app request before the workbench runs."""
    return oso_launcher.process_import_request(new, desktop=False, file=io.StringIO())


def test_undo_of_a_portable_import_that_replaced_the_default_layer_takes_out_its_routes_and_default(older, tmp_path):
    new = portable_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    web = new.data / oso_launcher.WEB_PROFILE_PATCH
    before = parsed_layer(tools, web.read_text(encoding="utf-8"))
    request(new.data, action="import", source=str(older.root))
    done = portable_start(new)
    assert done["state"] == "done", done
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    assert oso_launcher.WEB_PROFILE_PATCH in report["replaced_defaults"]  # placed whole, not merged
    added = sorted(r["id"] for r in report["providers"]["routes"] if r["result"] == "added")
    assert added == sorted(OLDER_ENTRIES[1]["config"]["providers"])  # this folder had none of them
    entries = parsed_layer(tools, web.read_text(encoding="utf-8"))
    older_default = OLDER_ENTRIES[2]["config"]
    assert entries["agent-default-model"]["config"] == older_default
    assert report["default_model"]["before"] == (before.get("agent-default-model") or {}).get("config")
    # the user changes the layer afterwards: the file undo leaves it
    web.write_text(web.read_text(encoding="utf-8").replace("designMode: autonomous", "designMode: user-directed"),
                   encoding="utf-8")

    request(new.data, action="rollback", import_id=done["import_id"])
    assert portable_start(new)["state"] == "rolled-back"
    status = status_of(new.data, done["import_id"])
    assert oso_launcher.WEB_PROFILE_PATCH in [k["path"] for k in status["kept_changed"]]
    secrets = new.data / "dsh" / ".credentials.yaml"
    assert "LAB_GATEWAY_API_KEY" not in (secrets.read_text(encoding="utf-8") if secrets.exists() else "")
    entries = parsed_layer(tools, web.read_text(encoding="utf-8"))
    # what the import brought and nobody changed is gone, the default with it (this folder had none: the app's own)
    assert "agent-default-model" not in entries and "llm-pi-ai" not in entries
    assert sorted(status["settings_undo"]["routes_removed"]) == added
    assert status["default_model_restored"] == {"from": older_default, "to": None}
    assert status["default_model_error"] is None
    assert entries["os-optics-workbench"]["config"] == {"designMode": "user-directed"}  # the user's change stays


def test_undo_of_a_portable_import_into_a_folder_without_a_layer_keeps_only_the_users_changes(older, tmp_path):
    new = portable_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    web = new.data / oso_launcher.WEB_PROFILE_PATCH
    web.unlink()  # (a folder whose layer was taken out: the import copies the older one)
    request(new.data, action="import", source=str(older.root))
    done = portable_start(new)
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    assert report["providers"]["layer"] == "copied" and report["default_model"]["before"] is None
    web.write_text(web.read_text(encoding="utf-8") + "- id: mine\n  config:\n    note: kept\n", encoding="utf-8")
    request(new.data, action="rollback", import_id=done["import_id"])
    portable_start(new)
    status = status_of(new.data, done["import_id"])
    entries = parsed_layer(tools, web.read_text(encoding="utf-8"))
    assert set(entries) == {"mine"}  # nothing of the older layer was changed: all of it went
    assert status["default_model_restored"]["to"] is None


def test_a_resumed_undo_reports_the_settings_it_restored_before_it_was_stopped(older, tmp_path, no_viewer):
    new = desktop_bundle(tmp_path, helper=True)
    tools = oso_launcher.import_tools(new)
    request(new.data, action="import", source=str(older.root))
    import_id = desktop_start(new)["import"]["import_id"]
    use_older_model(new)
    folder = new.data / "oso" / "i" / import_id
    # the first run of the undo edits the layer back and is stopped before it can write its status
    oso_launcher.write_import_status(folder, "rollback", "running")
    oso_launcher.undo_import(new, folder, json.loads((folder / "report.json").read_text(encoding="utf-8")))
    ready = desktop_start(new)["import"]
    assert (ready["action"], ready["state"]) == ("rollback", "rolled-back")
    status = status_of(new.data, import_id)
    assert status["recovered"] and status["kept_changed"] == []  # the layer is exactly what it was: restored
    assert default_of(tools, new) == OWN_ENTRIES[2]["config"]
    assert status["default_model_restored"] == {"from": OLDER_ENTRIES[2]["config"], "to": OWN_ENTRIES[2]["config"]}


def test_two_older_folders_with_one_live_design_name_add_the_newest_and_keep_the_other_apart(older, tmp_path):
    ws = os.path.realpath(older.data / "workspace")
    (older.data / "workspace" / "sub").mkdir()
    first = put_v1_design(older.data, f"{ws}/p.json", "dup")
    second = put_v1_design(older.data, f"{ws}/sub/p.json", "dup")
    (older.data / second / "attempts" / "2.json").write_text("{\"attempt\": 2}\n", encoding="utf-8")
    outcomes = {}
    for newer, other in ((first, second), (second, first)):
        for rel, _ in oso_launcher.tree_listing(older.data / other):  # the other one was last worked on earlier
            os.utime(older.data / other / rel, ns=(1_700_000_000_000_000_000,) * 2)
        for rel, _ in oso_launcher.tree_listing(older.data / newer):
            os.utime(older.data / newer / rel, ns=(1_800_000_000_000_000_000,) * 2)
        new = desktop_bundle(tmp_path / newer.replace("/", "_"), helper=False)
        report = oso_launcher.import_user_data(new, older.data, desktop=True)
        live = report["live"]
        added = new.data / "workspace" / ".os-optics" / "live" / "designs" / "dup"
        assert live["added"].count("dup") == 1 and live_files(new.data, added.relative_to(new.data).as_posix()) \
            == live_files(older.data, newer)
        assert "dup" not in live["conflicts"]  # not a clash with this workspace's own history
        [duplicate] = live["duplicates"]
        assert duplicate["name"] == "dup" and duplicate["added_from"] == newer
        kept = Path(report["conflicts_folder"]).parent / duplicate["kept"]
        assert live_files(kept.parent, kept.name) == live_files(older.data, other)
        summary = summary_lines(report, new, older.data)
        assert oso_launcher.message("import.live_duplicates", names="dup", folder=kept) in summary
        assert oso_launcher.message("import.live_conflicts", names="dup", folder=kept) not in summary
        outcomes[newer] = duplicate["added_from"]
    assert outcomes == {first: first, second: second}  # the newest wins, whichever channel it is in


def test_undo_keeps_an_imported_live_design_the_user_went_on_with_whole(older, tmp_path, no_viewer):
    ws = os.path.realpath(older.data / "workspace")
    put_v1_design(older.data, f"{ws}/p.json", "continued")
    put_v1_design(older.data, f"{ws}/q.json", "untouched")
    new = desktop_bundle(tmp_path, helper=False)
    request(new.data, action="import", source=str(older.root))
    import_id = desktop_start(new)["import"]["import_id"]
    designs = new.data / "workspace" / ".os-optics" / "live" / "designs"
    imported = live_files(new.data, (designs / "continued").relative_to(new.data).as_posix())
    write_tree(designs / "continued", {"attempts/2.json": "{\"attempt\": 2}\n",
                                       "current.json": "{\"version_id\": \"v2\"}\n"})
    request(new.data, action="rollback", import_id=import_id)
    assert desktop_start(new)["import"]["state"] == "rolled-back"
    status = status_of(new.data, import_id)
    rel = (designs / "continued").relative_to(new.data).as_posix()
    assert {"path": rel, "aside": None} in status["kept_changed"]
    kept = live_files(new.data, rel)
    assert set(imported) <= set(kept) and "attempts/2.json" in kept  # whole: the Kit still lists it
    assert not (designs / "untouched").exists()


def test_a_live_channel_of_another_folders_workspace_that_is_still_there_is_not_this_ones(older, tmp_path):
    """The earlier-place rule (<data folder name>/workspace) carries the history of a place the older folder has left
    or was copied from (that folder keeps the same channel), not that of another OS Optics folder's workspace still
    there, which the older Kit was pointed at with Choose workspace."""
    def data_of(name: str) -> Path:
        return tmp_path / name / older.data.name

    (data_of("another OS Optics") / "workspace").mkdir(parents=True)
    (data_of("copied from") / "workspace").mkdir(parents=True)
    theirs = put_v1_design(older.data, f"{data_of('another OS Optics') / 'workspace'}/p.json", "theirs")
    put_v1_design(data_of("another OS Optics"), f"{data_of('another OS Optics') / 'workspace'}/p.json", "own-run")
    copied = put_v1_design(older.data, f"{data_of('copied from') / 'workspace'}/p.json", "copied")
    write_tree(data_of("copied from"), {f"{copied}/{rel}": (older.data / copied / rel).read_bytes()
                                        for rel, _ in oso_launcher.tree_listing(older.data / copied)})
    put_v1_design(older.data, f"{data_of('gone') / 'workspace'}/p.json", "moved")
    new = desktop_bundle(tmp_path / "new", helper=False)
    live = oso_launcher.import_user_data(new, older.data, desktop=True)["live"]
    assert "copied" in live["added"] and "moved" in live["added"]
    assert "theirs" not in live["added"]
    [item] = [item for item in live["not_carried"] if "theirs" in item["designs"]]
    assert item["reason"] == "other-folder" and item["channel"] == str(Path(theirs).parent.parent.as_posix())


def test_a_windows_1_0_live_channel_finds_its_folder_in_the_moved_workspace_by_windows_rules(tmp_path, monkeypatch):
    """A channel the Kit of OS Optics 1.0 wrote on Windows (in LOCALAPPDATA, named by the lowercased backslash path of
    the Project's folder; its records name the Project as Path.resolve().as_posix(), C:/...) names that folder, which
    lies in the older workspace by Windows rules (here ntpath's on any host: names and drive letters in any case,
    either separator) at a place it records and at the place the older folder was moved away from, and in no other
    folder."""
    import ntpath
    folder = "C:\\Users\\Someone\\Desktop\\OSO-1.0.0-win-x64\\data\\workspace\\deliverable"
    channel = tmp_path / oso_launcher.kit_channel_key(folder, True)
    write_tree(channel, {"designs/beam-expander/versions/v1.json":
                         json.dumps({"project": ntpath.join(folder, "project.json").replace("\\", "/")})})
    assert oso_launcher.channel_folder(channel, True) == folder
    monkeypatch.setattr(os.path, "normcase", ntpath.normcase)
    source = tmp_path / "data"
    moved = ["e:\\Moved\\OSO-1.0.0-win-x64\\data\\workspace"]
    assert oso_launcher.older_workspace_rel(folder, moved, source) == "deliverable"  # the place it was moved from
    chosen = [*moved, "c:/users/someone/documents/OPTICS work"]  # a place the runtime's workspace list records
    assert oso_launcher.older_workspace_rel("C:\\Users\\Someone\\Documents\\Optics Work\\deliverable\\sub", chosen,
                                            source) == "deliverable/sub"
    assert oso_launcher.older_workspace_rel("C:\\Users\\Someone\\Projects\\lens", chosen, source) is None


def test_live_records_of_kits_before_1_0_are_named_in_the_summary(older, tmp_path):
    channel = f"xdg/cache/os-optics-kit/live/{'0' * 16}"
    write_tree(older.data, {f"{channel}/streams/run.jsonl": "{\"seq\": 1}\n"})
    new = desktop_bundle(tmp_path, helper=False)
    report = oso_launcher.import_user_data(new, older.data, desktop=True)
    [item] = [i for i in report["live"]["not_carried"] if i["reason"] == "earlier-layout"]
    summary = summary_lines(report, new, older.data)
    assert oso_launcher.message("import.live_earlier_layout", count=1,
                                folder=older.data / Path(item["channel"]).parent) in summary
