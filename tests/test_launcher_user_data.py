"""The user's space in the data folder (os-optics-agent#15): official skills outside it, product-managed runtime files
refreshed on upgrade with backups, an unchanged legacy official skill retired, and --import-data, which copies the
user's files of an older OS Optics without overwriting anything, repeatably and without touching the source or a
separate DeepSeek Harness installation (~/.dsh, ~/.agents). Folder names hold Chinese characters and spaces."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_user_data", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LaunchError = oso_launcher.LaunchError
SKILL = {"SKILL.md": "# optical-design\n", "commands.md": "commands\n"}
OLD_SKILL = {"SKILL.md": "# optical-design (0.0.9)\n", "commands.md": "commands\n"}


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def make_bundle(root: Path, version: str, *, plugin: str, skill: dict = SKILL, lockfile: bool = True,
                pinned_skill: str | None = None, extra_data: dict | None = None) -> Path:
    """A bundle as the build lays it out: the official skill in app/skills, the seed data (the workbench profile's
    runtime, the default .env and Models settings, an empty user skill folder), a starter workspace, SHA256SUMS."""
    files = {f"app/skills/optical-design/{name}": text for name, text in skill.items()} | {
        "app/launcher/oso_launcher.py": "launcher\n",
        "data/dsh/.env": "# defaults\n",
        "data/dsh/profiles/web/cordis.patch.yml": "[]\n",
        "data/dsh/profiles/web/package.json": json.dumps({"version": plugin}),
        f"data/dsh/profiles/web/node_modules/@os-optics/dsh-plugin-os-optics/index-{plugin}.js": plugin,
        "data/dsh/profiles/web/node_modules/@os-optics/dsh-plugin-os-optics/package.json": plugin,
        "data/oso/lan-model-hosts.txt": "# LAN hosts\n",
        "data/opensci/catalog/releases/r1.json": "{}",
        "workspace/AGENTS.md": f"instructions {version}\n",
        "workspace/scripts/evaluate.py": f"# evaluate {version}\n",
    } | (extra_data or {})
    if lockfile:
        files["data/dsh/profiles/web/pnpm-lock.yaml"] = f"lock {plugin}\n"
    write_tree(root, files)
    (root / "data" / "agents" / "skills").mkdir(parents=True, exist_ok=True)
    lock = {"product": {"version": version}, "skill": {"name": "optical-design"}}
    if pinned_skill:
        lock["skill"]["history_sha256"] = pinned_skill
    (root / "versions.lock.json").write_text(json.dumps(lock), encoding="utf-8")
    lines = [f"{digest}  {rel}\n" for rel, digest in oso_bundle.tree_listing(root) if rel != "SHA256SUMS"]
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    return root


def listing(root: Path) -> dict[str, str]:
    return dict(oso_launcher.tree_listing(root)) if root.exists() else {}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.fixture
def new_bundle(tmp_path) -> Path:
    return make_bundle(tmp_path / "新版 OS Optics (0.1.0)", "0.1.0", plugin="new")


@pytest.fixture
def old_bundle(tmp_path) -> Path:
    """An older bundle (official skill among the user's skills, as before #15) that the user has worked with."""
    root = make_bundle(tmp_path / "旧版 OS Optics (0.0.9)", "0.0.9", plugin="old")
    write_tree(root / "data", {
        "dsh/.credentials.yaml": "keys: secret\n",
        "dsh/.env": "# defaults\nHTTPS_PROXY=http://proxy:3128\n",
        "dsh/profiles/web/cordis.patch.yml": "- my model\n",
        "dsh/profiles/web/github-review/cordis.yml": "mine\n",
        "dsh/profiles/web/.plugin-manager/run.json": "{}",
        "dsh/sessions/项目 一/session-1.jsonl": "{}\n",
        "dsh/sessions/项目 一/session.lock": "4242",
        "dsh/storages/settings.json": "{}",
        "dsh/attachments/v1/objects/ab/abcd": "png",
        "dsh/AGENTS.md": "global rules\n",
        "dsh/skills/我的 技能/SKILL.md": "# mine\n",
        "dsh/cache/models.json": "cache",
        "agents/AGENTS.md": "shared rules\n",
        "agents/skills/镜头 skill/SKILL.md": "# lens\n",
        "oso/lan-model-hosts.txt": "# LAN hosts\n10.0.0.5\n",
        "oso/state.json": "{\"workbench_port\": 41000}",
        "oso/logs/workbench.log": "log\n",
        "oso/run/launcher.json": "{}",
        "workspace/AGENTS.md": "instructions 0.0.9\n",
        "workspace/deliverable/project.json": "{\"design\": 1}",
        "workspace/results/runs/final/summary.json": "{}",
        "workspace/.os-optics/VERSION": "1\n",
        "workspace/.os-optics/nodes/n1.json": "{}",
        "workspace/.os-optics/run/viewer.json": "{}",
        "workspace/scripts/__pycache__/evaluate.cpython-312.pyc": "pyc",
    })
    write_tree(root / "data" / "agents" / "skills" / "optical-design", SKILL)  # the official copy, unchanged
    return root


# ------------------------------------------------------------------------------------------------- official skills

def test_the_launcher_digest_is_the_builds_skill_digest(tmp_path):
    write_tree(tmp_path / "技能 a", SKILL | {"refs/x.md": "x"})
    assert oso_launcher.tree_digest(tmp_path / "技能 a") == oso_bundle.tree_digest(tmp_path / "技能 a")


def test_the_child_environment_names_app_skills_and_drops_an_inherited_value(new_bundle, tmp_path):
    bundle = oso_launcher.Bundle(new_bundle, tmp_path / "数据 目录")
    env = bundle.environment({"DSH_BUNDLED_SKILL_DIR": str(tmp_path / "other"), "DSH_HOME": "/home/u/.dsh",
                              "PATH": "/usr/bin"})
    assert env["DSH_BUNDLED_SKILL_DIR"] == str(new_bundle / "app" / "skills")
    assert env["DSH_HOME"] == str(tmp_path / "数据 目录" / "dsh")
    assert bundle.official_skills() == {"optical-design": new_bundle / "app" / "skills" / "optical-design"}


def test_a_user_copy_of_an_official_skill_is_announced_once(new_bundle, capsys):
    bundle = oso_launcher.Bundle(new_bundle)
    write_tree(new_bundle / "data" / "dsh" / "skills" / "optical-design", {"SKILL.md": "# my version\n"})
    report = bundle.prepare_data()
    assert report["user_copies"] == [new_bundle / "data" / "dsh" / "skills" / "optical-design"]
    oso_launcher.announce_data(bundle, report)
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and "optical-design" in out[0] and "instead of the official" in out[0]
    oso_launcher._LANGUAGE = "zh-CN"
    try:
        oso_launcher.announce_data(bundle, report)
    finally:
        oso_launcher._LANGUAGE = None
    assert "而不是官方技能" in capsys.readouterr().out


def test_an_unchanged_legacy_official_skill_is_retired_to_a_backup(new_bundle):
    data = new_bundle / "data"
    write_tree(data / "agents" / "skills" / "optical-design", SKILL)
    report = oso_launcher.Bundle(new_bundle).prepare_data()
    assert not (data / "agents" / "skills" / "optical-design").exists()
    [retired] = report["retired"]
    assert retired["name"] == "optical-design" and retired["backup"].is_relative_to(data / "oso" / "backup")
    assert listing(retired["backup"]) == listing(new_bundle / "app" / "skills" / "optical-design")
    assert report["user_copies"] == []


def test_a_legacy_skill_that_matches_the_pinned_digest_is_retired_too(tmp_path):
    old = tmp_path / "old skill"
    write_tree(old, OLD_SKILL)
    root = make_bundle(tmp_path / "新版 OS Optics", "0.1.0", plugin="new",
                       pinned_skill=oso_launcher.tree_digest(old))
    write_tree(root / "data" / "agents" / "skills" / "optical-design", OLD_SKILL)
    assert [r["name"] for r in oso_launcher.Bundle(root).prepare_data()["retired"]] == ["optical-design"]


def test_a_changed_legacy_official_skill_stays_and_is_reported(new_bundle):
    data = new_bundle / "data"
    write_tree(data / "agents" / "skills" / "optical-design", SKILL | {"SKILL.md": "# my edits\n"})
    report = oso_launcher.Bundle(new_bundle).prepare_data()
    assert read(data / "agents" / "skills" / "optical-design" / "SKILL.md") == "# my edits\n"
    assert report["retired"] == [] and report["user_copies"] == [data / "agents" / "skills" / "optical-design"]


# ------------------------------------------------------------------------------------------------- managed refresh

def test_the_managed_paths_are_the_profile_runtime_only():
    assert oso_launcher.is_managed("dsh/profiles/web/package.json")
    assert oso_launcher.is_managed("dsh/profiles/web/pnpm-lock.yaml")
    assert oso_launcher.is_managed("dsh/profiles/web/node_modules")
    assert oso_launcher.is_managed("dsh/profiles/web/node_modules/@os-optics/x/index.js")
    for rel in ("dsh/profiles/web/cordis.patch.yml", "dsh/.env", "dsh/.credentials.yaml", "dsh/sessions/a",
                "agents/skills/x/SKILL.md", "oso/lan-model-hosts.txt", "workspace/AGENTS.md",
                "dsh/profiles/web/node_modules_extra"):
        assert not oso_launcher.is_managed(rel), rel


def test_a_version_change_refreshes_the_runtime_keeps_user_files_and_backs_up(tmp_path, old_bundle, new_bundle):
    data = tmp_path / "我的 数据 (OSO_DATA_DIR)"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    assert json.loads(read(data / "dsh/profiles/web/package.json")) == {"version": "old"}
    write_tree(data, {"dsh/profiles/web/cordis.patch.yml": "- my model\n", "dsh/.credentials.yaml": "keys\n",
                      "dsh/sessions/s/1.jsonl": "{}\n", "oso/lan-model-hosts.txt": "10.0.0.5\n"})
    user_before = {rel: d for rel, d in listing(data).items()
                   if not oso_launcher.is_managed(rel) and not rel.startswith("oso/managed")}

    report = oso_launcher.Bundle(new_bundle, data).prepare_data()

    web = data / "dsh" / "profiles" / "web"
    assert listing(web / "node_modules") == listing(new_bundle / "data/dsh/profiles/web/node_modules")
    assert read(web / "package.json") == read(new_bundle / "data/dsh/profiles/web/package.json")
    assert read(web / "pnpm-lock.yaml") == "lock new\n"
    backup = report["refreshed"]
    assert backup is not None and backup.parent == data / "oso" / "backup"
    assert json.loads(read(backup / "dsh/profiles/web/package.json")) == {"version": "old"}
    assert read(backup / "dsh/profiles/web/pnpm-lock.yaml") == "lock old\n"
    assert (backup / "dsh/profiles/web/node_modules/@os-optics/dsh-plugin-os-optics/index-old.js").is_file()
    assert not (web / "node_modules/@os-optics/dsh-plugin-os-optics/index-old.js").exists()
    after = listing(data)
    assert {rel: after.get(rel) for rel in user_before} == user_before  # nothing of the user's changed
    record = json.loads(read(data / "oso" / "managed.json"))
    assert record["version"] == "0.1.0" and "pending" not in record
    assert not [p for p in web.iterdir() if p.name.endswith(".new-oso")]

    # idempotent: the same version again changes nothing and makes no new backup
    backups = sorted(p.name for p in (data / "oso" / "backup").iterdir())
    again = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert again["refreshed"] is None and listing(data) == after
    assert sorted(p.name for p in (data / "oso" / "backup").iterdir()) == backups


def test_a_lockfile_the_new_seed_lacks_is_moved_aside(tmp_path, old_bundle):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    no_lock = make_bundle(tmp_path / "新版 无锁", "0.1.0", plugin="new", lockfile=False)
    report = oso_launcher.Bundle(no_lock, data).prepare_data()
    assert not (data / "dsh/profiles/web/pnpm-lock.yaml").exists()
    assert read(report["refreshed"] / "dsh/profiles/web/pnpm-lock.yaml") == "lock old\n"


def test_an_interrupted_refresh_is_resumed_safely(tmp_path, old_bundle, new_bundle, monkeypatch):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    real_replace = os.replace

    def failing_replace(src, dst):
        if Path(dst).name == "node_modules":
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(oso_launcher.os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        oso_launcher.Bundle(new_bundle, data).prepare_data()
    pending = json.loads(read(data / "oso" / "managed.json"))["pending"]
    assert pending["version"] == "0.1.0"
    monkeypatch.setattr(oso_launcher.os, "replace", real_replace)

    report = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert report["refreshed"] == data / "oso" / "backup" / pending["stamp"]  # the same backup folder
    web = data / "dsh" / "profiles" / "web"
    assert listing(web / "node_modules") == listing(new_bundle / "data/dsh/profiles/web/node_modules")
    backup = report["refreshed"] / "dsh" / "profiles" / "web"
    assert sorted(p.name for p in backup.iterdir()) == ["node_modules", "package.json", "pnpm-lock.yaml"]
    assert not [p for p in web.iterdir() if p.name.endswith(".new-oso")]
    assert json.loads(read(backup / "package.json")) == {"version": "old"}  # the old copy, kept once
    assert "pending" not in json.loads(read(data / "oso" / "managed.json"))


def test_a_running_start_defers_the_refresh(tmp_path, old_bundle, new_bundle, monkeypatch):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    before = listing(data / "dsh")
    monkeypatch.setattr(oso_launcher, "running_instance", lambda lock_file: {"url": "http://127.0.0.1:1/"})
    report = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert report["deferred"] is True and report["refreshed"] is None
    assert listing(data / "dsh") == before


def test_the_bundles_own_data_folder_is_never_refreshed(new_bundle):
    before = listing(new_bundle / "data" / "dsh")
    report = oso_launcher.Bundle(new_bundle).prepare_data()
    assert report["refreshed"] is None and listing(new_bundle / "data" / "dsh") == before


# ------------------------------------------------------------------------------------------------- --import-data

def run_import(new_bundle: Path, source: Path, data: Path | None = None) -> dict:
    bundle = oso_launcher.Bundle(new_bundle, data)
    bundle.prepare_data()
    return oso_launcher.import_user_data(bundle, oso_launcher.import_source_data(source))


def test_import_copies_the_users_files_and_nothing_of_the_product(new_bundle, old_bundle):
    source_before = listing(old_bundle)
    report = run_import(new_bundle, old_bundle)
    data = new_bundle / "data"
    for rel in ("dsh/.credentials.yaml", "dsh/sessions/项目 一/session-1.jsonl", "dsh/storages/settings.json",
                "dsh/attachments/v1/objects/ab/abcd", "dsh/AGENTS.md", "dsh/skills/我的 技能/SKILL.md",
                "agents/AGENTS.md", "agents/skills/镜头 skill/SKILL.md", "dsh/profiles/web/github-review/cordis.yml",
                "workspace/deliverable/project.json", "workspace/results/runs/final/summary.json",
                "workspace/.os-optics/VERSION", "workspace/.os-optics/nodes/n1.json"):
        assert read(data / rel) == read(old_bundle / "data" / rel), rel
        assert rel in report["copied"], rel
    # the defaults this version shipped are replaced by the user's settings (the defaults are kept)
    for rel in ("dsh/.env", "dsh/profiles/web/cordis.patch.yml", "oso/lan-model-hosts.txt"):
        assert read(data / rel) == read(old_bundle / "data" / rel), rel
        assert rel in report["replaced_defaults"]
    assert read(Path(report["report"]).parent / "replaced" / "dsh" / ".env") == "# defaults\n"
    # the product's runtime, caches, leases, per-start state and the old official skill are not imported
    assert json.loads(read(data / "dsh/profiles/web/package.json")) == {"version": "new"}
    assert read(data / "dsh/profiles/web/pnpm-lock.yaml") == "lock new\n"
    assert not (data / "dsh/profiles/web/node_modules/@os-optics/dsh-plugin-os-optics/index-old.js").exists()
    for rel in ("dsh/cache", "dsh/sessions/项目 一/session.lock", "dsh/profiles/web/.plugin-manager",
                "oso/state.json", "oso/logs/workbench.log", "workspace/.os-optics/run/viewer.json",
                "workspace/scripts/__pycache__", "agents/skills/optical-design"):
        assert not (data / rel).exists(), rel
    assert report["retired_official_skills"] == ["optical-design"]
    assert not any(oso_launcher.is_managed(rel) for rel in report["copied"] + report["conflicts"])
    # this version's starter files win; the old ones are kept as conflicts
    assert read(data / "workspace/AGENTS.md") == "instructions 0.1.0\n"
    assert "workspace/AGENTS.md" in report["conflicts"]
    assert read(Path(report["conflicts_folder"]) / "workspace" / "AGENTS.md") == "instructions 0.0.9\n"
    assert listing(old_bundle) == source_before  # the source is only read
    doc = json.loads(read(Path(report["report"])))
    assert doc["status"] == "complete" and doc["schema"] == "os-optics-agent.import-report"
    assert not Path(report["staging"]).exists()


def test_import_keeps_a_differing_file_and_skips_an_identical_one(new_bundle, old_bundle):
    data = new_bundle / "data"
    write_tree(data, {"dsh/.credentials.yaml": "keys: newer\n", "dsh/AGENTS.md": "global rules\n"})
    report = run_import(new_bundle, old_bundle)
    assert read(data / "dsh/.credentials.yaml") == "keys: newer\n"
    assert "dsh/.credentials.yaml" in report["conflicts"]
    assert read(Path(report["conflicts_folder"]) / "dsh" / ".credentials.yaml") == "keys: secret\n"
    assert "dsh/AGENTS.md" not in report["copied"] + report["conflicts"]
    assert report["identical"] >= 1


def test_import_twice_reports_everything_as_already_present(new_bundle, old_bundle, capsys, monkeypatch):
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    first = capsys.readouterr().out
    assert "imported" in first and "kept as they are" in first
    after_first = listing(new_bundle / "data")
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    second = capsys.readouterr().out
    assert "nothing was copied" in second and "kept as they are" not in second
    reports = sorted((new_bundle / "data" / "oso" / "imports").glob("*/report.json"))
    assert len(reports) == 2
    doc = json.loads(read(reports[-1]))
    assert doc["copied"] == doc["replaced_defaults"] == doc["conflicts"] == []
    assert doc["already_kept_conflicts"] and doc["identical"] > 0
    changed = {rel for rel, d in listing(new_bundle / "data").items()
               if after_first.get(rel) != d and not rel.startswith("oso/")}
    assert changed == set()


def test_import_from_a_data_folder_into_an_oso_data_dir(tmp_path, old_bundle, new_bundle):
    target = tmp_path / "新的 数据 目录"
    report = run_import(new_bundle, old_bundle / "data", target)
    assert read(target / "dsh/.credentials.yaml") == "keys: secret\n"
    assert read(target / "dsh/profiles/web/cordis.patch.yml") == "- my model\n"  # the seeded default was replaced
    assert json.loads(read(target / "dsh/profiles/web/package.json")) == {"version": "new"}
    assert report["source"] == str((old_bundle / "data").resolve())


def test_a_changed_legacy_official_skill_is_imported_and_reported_at_the_next_start(new_bundle, old_bundle):
    write_tree(old_bundle / "data" / "agents" / "skills" / "optical-design", {"SKILL.md": "# my edits\n"})
    report = run_import(new_bundle, old_bundle)
    assert report["retired_official_skills"] == []
    assert "agents/skills/optical-design/SKILL.md" in report["copied"]
    assert oso_launcher.Bundle(new_bundle).prepare_data()["user_copies"] == \
        [new_bundle / "data" / "agents" / "skills" / "optical-design"]


def test_an_old_skill_digest_from_the_sources_lock_is_recognised(tmp_path, new_bundle):
    old_skill = tmp_path / "旧 技能"
    write_tree(old_skill, OLD_SKILL)
    old = make_bundle(tmp_path / "旧版 (0.0.8)", "0.0.8", plugin="old", pinned_skill=oso_launcher.tree_digest(old_skill))
    write_tree(old / "data" / "agents" / "skills" / "optical-design", OLD_SKILL)
    report = run_import(new_bundle, old)
    assert report["retired_official_skills"] == ["optical-design"]
    assert not (new_bundle / "data" / "agents" / "skills" / "optical-design").exists()


def test_a_failed_import_leaves_a_report_and_no_half_written_file_and_can_be_run_again(new_bundle, old_bundle,
                                                                                      monkeypatch):
    real_replace = os.replace

    def failing_replace(src, dst):
        if Path(dst).name == "session-1.jsonl":
            raise OSError("file in use")
        return real_replace(src, dst)

    monkeypatch.setattr(oso_launcher.os, "replace", failing_replace)
    with pytest.raises(LaunchError) as caught:
        run_import(new_bundle, old_bundle)
    assert caught.value.code == "IMPORT_FAILED"
    data = new_bundle / "data"
    [report_file] = (data / "oso" / "imports").glob("*/report.json")
    doc = json.loads(read(report_file))
    assert doc["status"] == "failed" and "file in use" in doc["error"]
    assert not (data / "dsh/sessions/项目 一/session-1.jsonl").exists()
    for rel in doc["copied"]:  # what was moved into place is complete
        assert read(data / rel) == read(old_bundle / "data" / rel)
    monkeypatch.setattr(oso_launcher.os, "replace", real_replace)
    report = run_import(new_bundle, old_bundle)
    assert read(data / "dsh/sessions/项目 一/session-1.jsonl") == "{}\n"
    assert "dsh/sessions/项目 一/session-1.jsonl" in report["copied"]
    assert not (report_file.parent / "staging").exists()  # the failed import's staging copies were cleared


def test_import_never_touches_a_separate_dsh_installation(tmp_path, new_bundle, old_bundle, monkeypatch, capsys):
    home = tmp_path / "用户 主目录"
    write_tree(home, {".dsh/.credentials.yaml": "standalone keys\n", ".dsh/skills/独立 skill/SKILL.md": "# dsh\n",
                      ".dsh/AGENTS.md": "standalone\n", ".agents/skills/shared/SKILL.md": "# shared\n"})
    before = listing(home)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("DSH_HOME", str(home / ".dsh"))
    monkeypatch.setenv("DSH_AGENTS_HOME", str(home / ".agents"))
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    capsys.readouterr()
    assert listing(home) == before
    data = new_bundle / "data"
    assert not (data / "dsh/skills/独立 skill").exists() and not (data / "agents/skills/shared").exists()
    assert read(data / "dsh/.credentials.yaml") == "keys: secret\n"


def test_import_exits_without_starting_the_workbench(new_bundle, old_bundle, monkeypatch, capsys):
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    monkeypatch.setattr(oso_launcher, "launch", lambda *a: pytest.fail("the workbench was started"))
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    assert "OSO_READY" not in capsys.readouterr().out


@pytest.mark.parametrize("which", ["bundle", "data"])
def test_import_refuses_this_os_optics_own_folder(new_bundle, which, monkeypatch, capsys):
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    source = new_bundle if which == "bundle" else new_bundle / "data"
    assert oso_launcher.main(["--import-data", str(source)]) == 3
    assert "[IMPORT_SAME]" in capsys.readouterr().err
    assert not (new_bundle / "data" / "oso" / "imports").exists()


def test_import_refuses_a_folder_that_is_not_os_optics(tmp_path, new_bundle, monkeypatch, capsys):
    other = tmp_path / "随便 一个 文件夹"
    write_tree(other, {"notes.txt": "x"})
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(other)]) == 3
    err = capsys.readouterr().err
    assert "[IMPORT_SOURCE]" in err and "not an OS Optics folder" in err


def test_import_refuses_while_os_optics_runs(new_bundle, old_bundle, monkeypatch, capsys):
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    target_lock = new_bundle / "data" / "oso" / "run" / "launcher.json"
    monkeypatch.setattr(oso_launcher, "running_instance",
                        lambda lock_file: {"url": "x"} if lock_file == target_lock else None)
    before = listing(new_bundle / "data")
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 3
    assert "[IMPORT_RUNNING]" in capsys.readouterr().err
    assert listing(new_bundle / "data") == before


def test_check_verifies_the_official_skill(new_bundle, capsys):
    bundle = oso_launcher.Bundle(new_bundle)
    assert oso_launcher.check(bundle) == 0
    capsys.readouterr()
    (new_bundle / "app/skills/optical-design/SKILL.md").write_text("tampered", encoding="utf-8")
    assert oso_launcher.check(bundle) == 1
    assert json.loads(capsys.readouterr().out)["problems"] == ["changed: app/skills/optical-design/SKILL.md"]


def test_the_import_summary_is_bilingual():
    for key in ("import.done", "import.nothing", "import.conflicts", "import.report", "data.refreshed",
                "data.skill_user_copy", "IMPORT_SAME.what", "IMPORT_RUNNING.hint"):
        assert oso_launcher.message(key, "en", product="OS Optics", copied=1, source="s", data="d", present=2,
                                    count=1, folder="f", paths="p", report="r", backup="b", names="n") != \
            oso_launcher.message(key, "zh-CN", product="OS Optics", copied=1, source="s", data="d", present=2,
                                 count=1, folder="f", paths="p", report="r", backup="b", names="n")


def test_sha256_helper_matches_hashlib(tmp_path):
    (tmp_path / "文件 a").write_bytes(b"abc")
    assert oso_launcher.file_sha256(tmp_path / "文件 a") == hashlib.sha256(b"abc").hexdigest()
