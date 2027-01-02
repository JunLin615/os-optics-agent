"""Where OS Optics keeps each kind of the user's assets (os-optics-agent#15): the user space table (USER_SPACE) agrees
with what the launcher imports and replaces and with both guides; a product-user skill reaches every project, a
project's private skill (.os-optics/skills) stays in it, a plain DeepSeek Harness never loads OS Optics' private
skills, and same-named skills follow the documented lookup order (SKILL_LOOKUP). Folder names hold Chinese characters
and spaces.

The lookup tests use the launcher's own model of the order (skill_lookup, resolve_skills), which mirrors the
workbench plugin (os-optics-harness dsh-plugin-os-optics src/project-skills.ts, tested there against the pinned
runtime). ``test_a_portable_folder_loads_skills_in_the_documented_order`` checks the same in a real portable folder
of this repository's build when OSO_TEST_BUNDLE names one (CI's test job builds no bundle, so it is skipped there)."""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from conftest import REPO
from designs import N_BK7
from test_launcher_user_data import make_bundle, oso_launcher, read, write_tree

launcher = oso_launcher
OWNERS = {"user", "agent", "product"}
UPGRADES = {"kept", "replaced", "updated", "disposable"}
LOADERS = {"runtime", "os-optics", "kit", "lens", "every host", None}
DOCS = (REPO / "docs" / "en" / "workspace.md", REPO / "docs" / "zh-CN" / "workspace.md")


def skill(folder: Path, name: str, description: str) -> Path:
    write_tree(folder / name, {"SKILL.md": f"---\nname: {name}\ndescription: {description}\n---\n\nBody of {name}.\n"})
    return folder / name


def fixed(path: str) -> str:
    """The part of a USER_SPACE path before its first placeholder, without a trailing slash."""
    return path.split("<", 1)[0].rstrip("/")


# ------------------------------------------------------------------------------------------------- the table

def test_every_asset_of_the_issue_has_a_user_and_a_project_place():
    by_scope = {scope: {row["asset"] for row in launcher.USER_SPACE if row["scope"] == scope}
                for scope in ("user", "project", "program")}
    assert {"settings", "credentials", "memory", "skills", "tools", "workflows", "lens", "sessions", "projects",
            "logs"} <= by_scope["user"]
    assert {"skills", "memory", "tools", "workflows", "design-tree"} <= by_scope["project"]
    assert {"official-skills", "official-lens"} <= by_scope["program"]
    for row in launcher.USER_SPACE:
        assert row["owner"] in OWNERS and row["upgrade"] in UPGRADES and row["loaded_by"] in LOADERS, row
        assert row["imported"] in ((True, False) if row["scope"] == "user" else (False, None)), row
        assert all(not p.startswith("/") and "\\" not in p for p in row["paths"]), row


def test_the_table_agrees_with_what_the_launcher_imports_and_replaces():
    for row in (r for r in launcher.USER_SPACE if r["scope"] == "user"):
        for path in row["paths"]:
            rel = fixed(path)
            under_root = any(rel == top or rel.startswith(top + "/") for top in launcher.IMPORT_ROOTS)
            carried = under_root and not launcher.IMPORT_EXCLUDED.search(rel)
            assert carried == row["imported"], (row["asset"], path)
            # nothing of the user's is a product-managed path, and every product-managed path is in the table
            assert launcher.is_managed(rel) == (row["upgrade"] == "replaced"), (row["asset"], path)
    replaced = [p for r in launcher.USER_SPACE if r["scope"] == "user" and r["upgrade"] == "replaced" for p in r["paths"]]
    assert sorted(replaced) == sorted(launcher.MANAGED_PATHS)
    rows = {(r["scope"], r["asset"]): r for r in launcher.USER_SPACE}
    assert rows[("program", "official-skills")]["paths"] == ("/".join(launcher.OFFICIAL_SKILLS) + "/",)
    assert rows[("user", "skills")]["paths"] == tuple(d + "/" for d in launcher.USER_SKILL_DIRS)
    assert launcher.KIT_USER_SKILLS + "/" in rows[("user", "skills")]["paths"]
    assert rows[("user", "lens")]["paths"] == (launcher.USER_LENS_DIR + "/",)
    assert launcher.TREE_STORE_REL.split("/", 1)[1] + "/" in rows[("project", "design-tree")]["paths"]
    # a project's private skills are where the workbench plugin reads them, never in a folder other hosts share
    assert rows[("project", "skills")]["paths"] == (".os-optics/skills/",)
    assert rows[("project", "skills")]["loaded_by"] == "os-optics"
    assert {fixed(p) for p in rows[("project", "tools")]["paths"] + rows[("project", "workflows")]["paths"]} == \
        {".os-optics/skills/"[:-1]}


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.parent.name)
def test_both_guides_list_every_place_of_the_table(doc):
    text = doc.read_text(encoding="utf-8")
    section = text[text.index("<!-- user-space -->"):text.index("<!-- /user-space -->")]
    for row in launcher.USER_SPACE:
        for path in row["paths"]:
            assert f"`{path}`" in section, (doc.name, row["asset"], path)
    assert "--print-paths" in text


def test_the_offline_choice_travels_with_the_users_settings(tmp_path):
    new = make_bundle(tmp_path / "new", "0.1.0", plugin="new")
    old = make_bundle(tmp_path / "old", "0.0.9", plugin="old")
    write_tree(old / "data", {"oso/offline": ""})
    bundle = launcher.Bundle(new)
    bundle.prepare_data()
    report = launcher.import_user_data(bundle, launcher.import_source_data(old))
    assert "oso/offline" in report["copied"]
    assert bundle.environment({})["OS_OPTICS_OFFLINE_MODE"] == "offline"


def test_import_data_carries_native_materials_without_a_lens_index(tmp_path):
    new = make_bundle(tmp_path / "new", "0.1.0", plugin="new")
    old = make_bundle(tmp_path / "old", "0.0.9", plugin="old")
    rel = "oso/materials.json"
    write_tree(old / "data", {rel: json.dumps([N_BK7]) + "\n"})
    bundle = launcher.Bundle(new)
    bundle.prepare_data()
    report = launcher.import_user_data(bundle, launcher.import_source_data(old))
    assert rel in report["copied"] and read(new / "data" / rel) == read(old / "data" / rel)


def test_import_data_carries_the_users_lens_assets(tmp_path):
    new = make_bundle(tmp_path / "新版 OS Optics (0.1.0)", "0.1.0", plugin="new")
    old = make_bundle(tmp_path / "旧版 OS Optics (0.0.9)", "0.0.9", plugin="old")
    write_tree(old / "data", {"oso/lens/我的 镜头/record.json": "{\"lens\": 1}", "oso/lens/index.sqlite": "not sqlite"})
    bundle = launcher.Bundle(new)
    bundle.prepare_data()
    report = launcher.import_user_data(bundle, launcher.import_source_data(old))
    for rel in ("oso/lens/我的 镜头/record.json", "oso/lens/index.sqlite"):
        assert rel in report["copied"] and read(new / "data" / rel) == read(old / "data" / rel), rel
    again = launcher.import_user_data(bundle, launcher.import_source_data(old))
    assert not any(rel.startswith("oso/lens/") for rel in again["copied"] + again["conflicts"])


# ------------------------------------------------------------------------------------------------- skill lookup

@pytest.fixture
def space(tmp_path):
    """A data folder, an OS Optics folder with its official skill, a home folder with a separate DeepSeek Harness
    installation's skills, and two projects A and B (git repositories) that share nothing but the user space."""
    root = tmp_path / "OS Optics 程序"
    data = tmp_path / "数据 folder"
    home = tmp_path / "home 用户"
    a, b = home / "项目 A", home / "project B"
    for project in (a, b):
        (project / ".git").mkdir(parents=True)
    skill(root / "app" / "skills", "optical-design", "official")
    skill(home / ".dsh" / "skills", "standalone-only", "the standalone DSH's own skill")
    return {"root": root, "data": data, "home": home, "a": a, "b": b}


def lookup(space, project, plain=False):
    return launcher.resolve_skills(launcher.skill_lookup(project, data=space["data"], root=space["root"],
                                                         home=space["home"], plain=plain))


def test_a_product_user_skill_reaches_every_project_and_a_private_one_stays_in_its_project(space):
    skill(space["data"] / "dsh" / "skills", "oso-user", "every project")
    skill(space["data"] / "agents" / "skills", "oso-agents-user", "every project too")
    skill(space["a"] / ".os-optics" / "skills", "oso-private-a", "project A only")
    in_a, in_b = lookup(space, space["a"]), lookup(space, space["b"] / "sub folder")
    for name, source in (("oso-user", "user"), ("oso-agents-user", "user"), ("optical-design", "official")):
        assert in_a[name]["source"] == in_b[name]["source"] == source, name
        assert in_a[name]["path"] == in_b[name]["path"], name
    assert in_a["oso-private-a"] == {"source": "project-private", "shadowed": [],
                                     "path": str(space["a"] / ".os-optics" / "skills" / "oso-private-a")}
    assert "oso-private-a" not in in_b
    # OS Optics never reads the standalone DSH's own homes
    assert "standalone-only" not in in_a and "standalone-only" not in in_b
    # the runtime's user folders are the data folder's, whichever project a start opens (the child environment
    # depends on no workspace), and an inherited DSH_HOME of a standalone installation is replaced
    env = launcher.child_environment({"PATH": "/usr/bin", "DSH_HOME": str(space["home"] / ".dsh")},
                                     root=space["root"], data=space["data"], os_name="linux")
    for project in (space["a"], space["b"]):
        user = [folder for source, folder in launcher.skill_lookup(project, data=space["data"], root=space["root"],
                                                                   home=space["home"]) if source == "user"]
        assert user == [Path(env["DSH_HOME"]) / "skills", Path(env["DSH_AGENTS_HOME"]) / "skills"]
    assert Path(env["DSH_BUNDLED_SKILL_DIR"]) == space["root"] / "app" / "skills"
    assert Path(env["OS_OPTICS_USER_SKILLS"]) == space["data"] / "dsh" / "skills"


def test_a_plain_dsh_opening_project_a_loads_no_private_skill_of_os_optics(space):
    skill(space["a"] / ".os-optics" / "skills", "oso-private-a", "project A only")
    skill(space["a"] / ".dsh" / "skills", "shared-a", "shared with every host")
    skill(space["data"] / "dsh" / "skills", "oso-user", "OS Optics user skill")
    plain = lookup(space, space["a"], plain=True)
    assert set(plain) == {"shared-a", "standalone-only"}
    assert plain["standalone-only"]["source"] == "dsh-user"
    folders = [folder for _, folder in launcher.skill_lookup(space["a"], data=space["data"], root=space["root"],
                                                             home=space["home"], plain=True)]
    assert not any(".os-optics" in folder.parts or launcher.inside_folder(folder, space["data"]) for folder in folders)


def test_the_starter_workspace_writes_nothing_where_other_hosts_read_skills(tmp_path):
    """OS Optics' own project files never land in .dsh/skills or .agents/skills, which a plain DSH (and other agent
    tools) read: the starter workspace has neither, and a first start's copy of it has neither."""
    for folder in (".dsh", ".agents"):
        assert not (REPO / "workspace" / folder).exists(), folder
    root = make_bundle(tmp_path / "OS Optics 0.1.0", "0.1.0", plugin="new")
    shutil.copytree(REPO / "workspace", root / "workspace", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    workspace = launcher.Bundle(root).default_workspace()
    assert workspace.is_dir()
    assert not any(p.name in (".dsh", ".agents") for p in workspace.rglob("*")), list(workspace.rglob(".*"))


def test_same_named_skills_follow_the_documented_order(space):
    a = space["a"]
    places = [("project-shared", a / ".dsh" / "skills"), ("project-shared", a / ".agents" / "skills"),
              ("user", space["data"] / "dsh" / "skills"), ("user", space["data"] / "agents" / "skills"),
              ("official", space["root"] / "app" / "skills"), ("project-private", a / ".os-optics" / "skills")]
    assert [(s, f) for s, f in launcher.skill_lookup(a, data=space["data"], root=space["root"], home=space["home"])] \
        == places
    # one name in every place: each place wins once every earlier place gives it up
    for index, (source, folder) in enumerate(places):
        skill(folder, "same-name", f"copy {index}")
    for index, (source, folder) in enumerate(places):
        found = lookup(space, a)["same-name"]
        assert (found["source"], found["path"]) == (source, str(folder / "same-name")), index
        assert [s["path"] for s in found["shadowed"]] == [str(f / "same-name") for _, f in places[index + 1:]]
        shutil.rmtree(folder / "same-name")
    # a user copy of an official skill is used instead of it; a private skill never replaces the official one
    skill(space["data"] / "dsh" / "skills", "optical-design", "my copy")
    skill(a / ".os-optics" / "skills", "optical-design", "private attempt")
    found = lookup(space, a)["optical-design"]
    assert found["source"] == "user"
    assert [s["source"] for s in found["shadowed"]] == ["official", "project-private"]
    # a flat <name>.md and a frontmatter name count as that name, as in DSH
    write_tree(a / ".agents" / "skills", {"flat.md": "---\nname: optical-design\ndescription: flat\n---\n"})
    assert lookup(space, a)["optical-design"]["path"] == str(a / ".agents" / "skills" / "flat.md")


def test_the_project_folder_is_the_git_root_but_never_the_home_folder(space):
    home, inner = space["home"], space["a"] / "lens" / "doublet"
    inner.mkdir(parents=True)
    assert launcher.project_root(inner) == launcher.project_root(inner, home) == space["a"]
    (home / ".git").mkdir()
    loose = home / "designs 设计" / "collimator"
    loose.mkdir(parents=True)
    # the runtime's shared folders follow the home repository; OS Optics' private ones stay with the project
    assert launcher.project_root(loose) == home and launcher.project_root(loose, home) == loose
    skill(loose / ".os-optics" / "skills", "loose-private", "this project only")
    assert lookup(space, loose)["loose-private"]["source"] == "project-private"
    assert "loose-private" not in lookup(space, space["b"])


# ------------------------------------------------------------------------------------------------- --print-paths

def test_print_paths_lists_the_user_space_and_changes_nothing(space, monkeypatch, capsys):
    skill(space["data"] / "dsh" / "skills", "oso-user", "every project")
    skill(space["a"] / ".os-optics" / "skills", "oso-private-a", "project A only")
    before = sorted(str(p) for p in space["data"].rglob("*")) + sorted(str(p) for p in space["a"].rglob("*"))
    monkeypatch.setenv("OSO_ROOT", str(space["root"]))
    monkeypatch.setenv("OSO_DATA_DIR", str(space["data"]))
    monkeypatch.setenv("HOME", str(space["home"]))
    monkeypatch.setenv("USERPROFILE", str(space["home"]))
    assert launcher.main(["--print-paths", "--workspace", str(space["a"])]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "os-optics-agent.user-space" and doc["project"] == str(space["a"].resolve())
    assert doc["data"] == str(space["data"].resolve()) and doc["program"] == str(space["root"])
    rows = {(r["scope"], r["asset"]): r for r in doc["entries"]}
    assert rows[("user", "lens")]["paths"] == [str(space["data"].resolve() / "oso" / "lens") + os.sep]
    assert rows[("project", "skills")]["paths"] == [str(space["a"].resolve() / ".os-optics" / "skills") + os.sep]
    assert {n: s["source"] for n, s in doc["skills"].items()} == {"oso-user": "user", "optical-design": "official",
                                                                  "oso-private-a": "project-private"}
    after = sorted(str(p) for p in space["data"].rglob("*")) + sorted(str(p) for p in space["a"].rglob("*"))
    assert after == before


def _print_paths(space, monkeypatch, capsys, workspace: Path) -> dict:
    monkeypatch.setenv("OSO_ROOT", str(space["root"]))
    monkeypatch.setenv("OSO_DATA_DIR", str(space["data"]))
    monkeypatch.setenv("HOME", str(space["home"]))
    monkeypatch.setenv("USERPROFILE", str(space["home"]))
    assert launcher.main(["--print-paths", "--workspace", str(workspace)]) == 0
    return json.loads(capsys.readouterr().out)


def test_print_paths_lists_only_the_skills_the_runtime_loads(space, monkeypatch, capsys):
    """The runtime (@deepseek-ai/dsh-skill-filesystem, and the plugin's project skills) skips a skill whose frontmatter
    lacks a ``name`` or a ``description`` or gives a name it does not accept, and the ``.system`` folder of the user's
    dsh/skills: --print-paths lists none of them (os-optics-agent#118)."""
    user = space["data"] / "dsh" / "skills"
    skill(user, "listed", "a real skill")
    write_tree(user, {"no-description/SKILL.md": "---\nname: no-description\n---\nbody\n",
                      "empty-description/SKILL.md": "---\nname: empty-description\ndescription: \"\"\n---\n",
                      "no-name/SKILL.md": "---\ndescription: has no name\n---\n",
                      "no-frontmatter/SKILL.md": "# just a heading\n",
                      "Bad_Name/SKILL.md": "---\nname: Bad_Name\ndescription: not kebab-case\n---\n",
                      "numeric.md": "---\nname: numeric\ndescription: 42\n---\n",
                      "folded.md": "---\nname: folded\ndescription: >-\n  a folded\n  description\n---\n",
                      ".system/system-only/SKILL.md": "---\nname: system-only\ndescription: runtime's own\n---\n",
                      ".system/SKILL.md": "---\nname: system-root\ndescription: runtime's own\n---\n"})
    write_tree(space["data"] / "agents" / "skills", {
        ".system/SKILL.md": "---\nname: agents-system\ndescription: read: only dsh/skills skips .system\n---\n"})
    doc = _print_paths(space, monkeypatch, capsys, space["a"])
    assert {n: s["source"] for n, s in doc["skills"].items()} == {
        "listed": "user", "folded": "user", "agents-system": "user", "optical-design": "official"}
    # the launcher's own bookkeeping (official skill copies, retirement) still finds every folder by its name
    assert {"no-description", "no-name", "Bad_Name"} <= set(launcher.skill_folders(user))


def test_frontmatter_fields_reads_strings_only():
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "SKILL.md"
        path.write_text("\ufeff---\nname: 'quoted'\ndescription: plain text # a comment\nlist:\n  - a\n"
                        "map:\n  k: v\nnull: ~\nflag: true\nnumber: 1.5\nversion: 1.2.0\nblock: |\n  line one\n"
                        "  line two\ncontinued: first\n  second\n---\nbody\n", encoding="utf-8")
        fields = launcher.frontmatter_fields(path)
        assert fields == {"name": "quoted", "description": "plain text", "list": None, "map": None, "null": None,
                          "flag": None, "number": None, "version": "1.2.0", "block": "line one line two",
                          "continued": "first second"}
        assert launcher.frontmatter_name(path) == "quoted"
        path.write_text("---\nname: open\n", encoding="utf-8")
        assert launcher.frontmatter_fields(path) is None and launcher.frontmatter_name(path) is None


def test_with_a_home_repository_the_shared_rows_follow_the_skill_lists_root(space, monkeypatch, capsys):
    """A home folder that is a git repository is the shared project root of a project without its own: --print-paths
    shows the shared rows (and the skill list) there, the private ones with the project, and says so; a start warns
    (os-optics-agent#118)."""
    home = space["home"]
    (home / ".git").mkdir()
    loose = home / "designs 设计" / "collimator"
    loose.mkdir(parents=True)
    skill(home / ".dsh" / "skills", "home-shared", "the home repository's shared skill")
    doc = _print_paths(space, monkeypatch, capsys, loose)
    rows = {(r["scope"], r["asset"]): r for r in doc["entries"]}
    resolved = loose.resolve()
    assert doc["project"] == str(resolved) and doc["shared_project"] == str(home.resolve())
    assert rows[("project", "shared-skills")]["paths"][0] == str(home.resolve() / ".dsh" / "skills") + os.sep
    assert rows[("project", "instructions")]["paths"][0] == str(home.resolve() / "AGENTS.md")
    assert rows[("project", "skills")]["paths"][0] == str(resolved / ".os-optics" / "skills") + os.sep
    # the skill list reads the same shared folder the rows name
    assert doc["skills"]["home-shared"]["source"] == "project-shared"
    assert doc["skills"]["home-shared"]["path"].startswith(rows[("project", "shared-skills")]["paths"][0])
    assert len(doc["warnings"]) == 1 and ".dsh/skills" in doc["warnings"][0]
    assert launcher.home_repository_shared(loose, home)
    out = __import__("io").StringIO()
    assert launcher.warn_home_repository(loose, home, file=out) and "git init" in out.getvalue()
    # a project with its own repository, or no home repository, gets neither
    (loose / ".git").mkdir()
    assert not launcher.home_repository_shared(loose, home)
    assert not launcher.warn_home_repository(loose, home, file=out)
    doc = _print_paths(space, monkeypatch, capsys, space["a"])
    assert doc["warnings"] == [] and doc["shared_project"] == doc["project"]
    # a start without a known home folder (no HOME or USERPROFILE) is not stopped by the check

    def no_home():
        raise RuntimeError("Could not determine home directory.")
    monkeypatch.setattr(launcher.Path, "home", staticmethod(no_home))
    assert launcher.warn_home_repository(loose, file=out) is False


def test_the_table_names_every_file_the_launcher_keeps_in_oso():
    """Every ``oso/...`` path the launcher writes is in the user space table (os-optics-agent#118)."""
    source = (REPO / "packaging" / "launcher" / "oso_launcher.py").read_text(encoding="utf-8")
    used = set(re.findall(r'"(oso/[^"\s{]+)"', source))
    used |= {"oso/" + "/".join(parts) for parts in
             (re.findall(r'"([\w.-]+)"', m) for m in re.findall(r'"oso"((?:\s*/\s*"[\w.-]+")+)', source))}
    places = [fixed(p) for r in launcher.USER_SPACE if r["scope"] == "user" for p in r["paths"]]
    missing = sorted(u for u in used if not any(u.rstrip("/") == p or u.startswith(p + "/") for p in places))
    assert not missing, missing
    rows = {(r["scope"], r["asset"]): r for r in launcher.USER_SPACE}
    assert ".os-optics/designs/<name>/team/skills/" in rows[("project", "task-skills")]["paths"]


@pytest.mark.parametrize("script", ("launch.sh", "launch.cmd"))
def test_the_launch_scripts_usage_names_print_paths(script):
    text = (REPO / "packaging" / "launcher" / script).read_text(encoding="utf-8")
    usage = text.split("LAN model hosts", 1)[0]
    assert "--print-paths [--workspace DIR]" in usage


# ------------------------------------------------------------------------------------------------- a real runtime

def _api(origin: str, cookie: str, method: str, request: dict) -> dict:
    parts = urlsplit(origin)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=60)
    try:
        body = json.dumps({"type": "client-request", "rpcId": str(uuid.uuid4()), "method": method,
                           "payload": {"args": {"request": request}}})
        connection.request("POST", f"/api/{method}", body=body.encode("utf-8"),
                           headers={"Content-Type": "application/json", "Cookie": cookie})
        response = connection.getresponse()
        doc = json.loads(response.read().decode("utf-8", "replace") or "{}")
    finally:
        connection.close()
    result = doc.get("result") or {}
    assert response.status == 200 and result.get("ok") is True, (method, response.status, doc)
    return result.get("value") or {}


def _sign_in(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    token = (parse_qs(parts.query).get("token") or [""])[0]
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=30)
    try:
        connection.request("GET", "/connect?" + urlencode({"token": token, "interactions": "none"}))
        response = connection.getresponse()
        response.read()
        cookie = next(v.split(";", 1)[0] for v in response.headers.get_all("Set-Cookie") or [])
    finally:
        connection.close()
    return f"{parts.scheme}://{parts.netloc}", cookie


def _skills_of(origin: str, cookie: str, folder: Path) -> dict[str, str]:
    workspace = _api(origin, cookie, "workspace/create", {"path": str(folder)})["workspace"]
    session = _api(origin, cookie, "session/create", {"workspaceId": workspace["workspaceId"]})
    listed = _api(origin, cookie, "skills/list", {"sessionId": session["sessionId"]})["skills"]
    return {row["name"]: row.get("description", "") for row in listed}


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        if sys.platform == "win32":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _start(argv: list, env: dict, cwd: Path, ready, timeout: float = 240.0):
    kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else \
        {"start_new_session": True}
    process = subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **kwargs)
    lines: list[str] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        if not line and process.poll() is not None:
            break
        lines.append(line)
        if (value := ready(line)) is not None:
            return process, value
    _stop(process)
    pytest.fail("did not start:\n" + launcher.redact_token("".join(lines[-40:])))


def test_a_portable_folder_loads_skills_in_the_documented_order(tmp_path):
    """The real runtime of a portable folder (OSO_TEST_BUNDLE): OS Optics in project A and B, then a plain DSH of the
    same runtime with its own home in project A."""
    root = Path(os.environ.get("OSO_TEST_BUNDLE") or "/nonexistent")
    bundle = launcher.Bundle(root, tmp_path / "data") if root.is_dir() else None
    if bundle is None or not bundle.dsh.is_file() or not bundle.node.is_file():
        pytest.skip("needs an unpacked portable OS Optics folder of this repository's build: OSO_TEST_BUNDLE")
    data, home = tmp_path / "数据 data", tmp_path / "home 用户"
    a, b = tmp_path / "项目 A", tmp_path / "project B"
    for project in (a, b):
        (project / ".git").mkdir(parents=True)
    skill(data / "dsh" / "skills", "oso-user", "user-level skill")
    skill(data / "dsh" / "skills", "same-name", "user-level copy")
    skill(a / ".os-optics" / "skills", "oso-private-a", "private to project A")
    skill(a / ".os-optics" / "skills", "oso-user", "private attempt to replace a user-level skill")
    skill(a / ".os-optics" / "skills", "same-name", "private copy")
    skill(a / ".dsh" / "skills", "same-name", "shared copy in .dsh")
    skill(a / ".agents" / "skills", "shared-a", "shared with every host")
    skill(home / ".dsh" / "skills", "standalone-only", "the standalone DSH's own skill")
    standalone = {p: p.read_bytes() for p in (home / ".dsh").rglob("*") if p.is_file()}
    standalone_listing = sorted((home / ".dsh").rglob("*"))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DSH_", "OSO_"))}
    env |= {"HOME": str(home), "USERPROFILE": str(home), "OSO_DATA_DIR": str(data), "OSO_LANG": "en"}
    names = ("launch.cmd",) if sys.platform == "win32" else ("launch.sh", "launch.command")  # macOS: .command
    script = next((root / name for name in names if (root / name).is_file()), root / names[0])
    record = data / "oso" / "run" / "launcher.json"

    def recorded(_line):
        doc = launcher.read_json(record) if record.is_file() else {}
        return doc.get("url") if doc.get("viewer") is not None else None

    process, url = _start([str(script), "--no-browser", "--workspace", str(a)], env, tmp_path, recorded)
    try:
        origin, cookie = _sign_in(url)
        in_a, in_b = _skills_of(origin, cookie, a), _skills_of(origin, cookie, b)
    finally:
        _stop(process)
    assert in_a["oso-private-a"] == "private to project A" and "oso-private-a" not in in_b
    assert in_a["oso-user"] == in_b["oso-user"] == "user-level skill"
    assert in_a["same-name"] == "shared copy in .dsh" and in_b["same-name"] == "user-level copy"
    assert in_a["shared-a"] == "shared with every host" and "shared-a" not in in_b
    assert "optical-design" in in_a and "optical-design" in in_b
    assert "standalone-only" not in in_a and "standalone-only" not in in_b
    # OS Optics changed nothing of the standalone installation's skills
    assert {p: p.read_bytes() for p in standalone} == standalone and sorted((home / ".dsh").rglob("*")) == standalone_listing

    # a plain DeepSeek Harness (the same runtime without OS Optics' profile, plugin and homes) opening project A
    plain_env = {k: v for k, v in env.items() if k != "OSO_DATA_DIR"} | {"DSH_TELEMETRY_DISABLED": "1"}
    pattern = re.compile(r"dsh web: (http://\S+)")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # the runtime's own web profile (dsh 0.3 requires --profile), as a user of a plain DeepSeek Harness starts it
    plain, plain_url = _start([str(bundle.node), str(bundle.dsh), "--profile", "web", "--no-open", "--host", "127.0.0.1",
                               "--port", str(port)], plain_env, a, lambda line: (m := pattern.search(line)) and m.group(1))
    try:
        origin, cookie = _sign_in(plain_url)
        in_plain = _skills_of(origin, cookie, a)
    finally:
        _stop(plain)
    assert "standalone-only" in in_plain and in_plain["same-name"] == "shared copy in .dsh"
    assert "oso-private-a" not in in_plain and "oso-user" not in in_plain and "optical-design" not in in_plain
