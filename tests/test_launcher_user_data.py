"""The user's space in the data folder (os-optics-agent#15): official skills outside it, product-managed runtime files
refreshed on upgrade with backups, an unchanged legacy official skill retired, and --import-data, which copies the
user's files of an older OS Optics without overwriting anything, repeatably and without touching the source or a
separate DeepSeek Harness installation (~/.dsh, ~/.agents). Folder names hold Chinese characters and spaces."""
from __future__ import annotations

import errno
import hashlib
import importlib.util
import json
import os
import argparse
import shutil
import sqlite3
import sys
import time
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
        "dsh/sessions/项目 一/session-1/session.v4.jsonl.zstd": "{}\n",
        "dsh/sessions/项目 一/session.lock": "4242",
        "dsh/storages/settings.json": "{}",
        "dsh/attachments/v1/objects/ab/abcd": "png",
        "dsh/AGENTS.md": "global rules\n",
        "dsh/skills/我的 技能/SKILL.md": "# mine\n",
        "dsh/cache/models.json": "cache",
        "agents/AGENTS.md": "shared rules\n",
        "agents/skills/镜头 skill/SKILL.md": "# lens\n",
        "oso/lan-model-hosts.txt": "# LAN hosts\n10.0.0.5\n",
        "oso/settings.json": "{\"design_mode\": \"user-directed\"}\n",
        "oso/state.json": "{\"workbench_port\": 41000}",
        "oso/logs/workbench.log": "log\n",
        "oso/run/launcher.json": "{}",
        "workspace/AGENTS.md": "instructions 0.0.9\nmy own rule\n",  # edited; scripts/ is the untouched starter
        "workspace/deliverable/project.json": "{\"design\": 1}",
        "workspace/results/runs/final/summary.json": "{}",
        "workspace/.os-optics/VERSION": "1\n",
        "workspace/.os-optics/nodes/n1.json": "{}",
        "workspace/.os-optics/run/viewer.json": "{}",
        "workspace/scripts/evaluate.py": "# evaluate 0.0.9\n",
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

    def interrupted_replace(src, dst):  # the process stops (closed window) as the last path is put in place
        if Path(dst).name == "package.json":
            raise KeyboardInterrupt
        return real_replace(src, dst)

    monkeypatch.setattr(oso_launcher.os, "replace", interrupted_replace)
    with pytest.raises(KeyboardInterrupt):
        oso_launcher.Bundle(new_bundle, data).prepare_data()
    pending = json.loads(read(data / "oso" / "managed.json"))["pending"]
    assert pending["version"] == "0.1.0"
    web = data / "dsh" / "profiles" / "web"
    # node_modules went first: the new plugins never meet an older package.json's lockfile the other way round
    assert listing(web / "node_modules") == listing(new_bundle / "data/dsh/profiles/web/node_modules")
    monkeypatch.setattr(oso_launcher.os, "replace", real_replace)

    report = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert report["refreshed"] == data / "oso" / "backup" / pending["backup"]  # the same backup folder
    assert listing(web / "node_modules") == listing(new_bundle / "data/dsh/profiles/web/node_modules")
    assert read(web / "package.json") == read(new_bundle / "data/dsh/profiles/web/package.json")
    backup = report["refreshed"] / "dsh" / "profiles" / "web"
    assert sorted(p.name for p in backup.iterdir()) == ["node_modules", "package.json", "pnpm-lock.yaml"]
    assert not [p for p in web.iterdir() if p.name.endswith(".new-oso")]
    assert json.loads(read(backup / "package.json")) == {"version": "old"}  # the old copy, kept once
    assert "pending" not in json.loads(read(data / "oso" / "managed.json"))


def test_a_failed_swap_puts_the_old_copy_back_and_stops_before_the_rest(tmp_path, old_bundle, new_bundle, monkeypatch,
                                                                       capsys):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    real_replace = os.replace

    def failing_replace(src, dst):
        if Path(dst).name == "node_modules":
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(oso_launcher.os, "replace", failing_replace)
    bundle = oso_launcher.Bundle(new_bundle, data)
    report = bundle.prepare_data()  # the start goes on
    web = data / "dsh" / "profiles" / "web"
    assert report["refresh_failed"] == ["dsh/profiles/web/node_modules", "dsh/profiles/web/pnpm-lock.yaml",
                                        "dsh/profiles/web/package.json"]
    assert report["moved"] == [] and "disk full" in report["refresh_error"]
    assert (web / "node_modules/@os-optics/dsh-plugin-os-optics/index-old.js").is_file()  # put back whole
    assert json.loads(read(web / "package.json")) == {"version": "old"} and read(web / "pnpm-lock.yaml") == "lock old\n"
    assert not [p for p in web.iterdir() if p.name.endswith(".new-oso")]
    oso_launcher.announce_data(bundle, report)
    assert "tried again at the next start" in capsys.readouterr().out
    monkeypatch.setattr(oso_launcher.os, "replace", real_replace)
    again = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert again["refresh_failed"] == [] and listing(web / "node_modules") == listing(
        new_bundle / "data/dsh/profiles/web/node_modules")


def test_a_staging_failure_changes_nothing_and_the_start_goes_on(tmp_path, old_bundle, new_bundle, monkeypatch, capsys):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    before = listing(data / "dsh")
    real_copy = oso_launcher.copy_any

    def failing_copy(src, dest):  # the last path to stage fails: the ones staged before it are dropped too
        if Path(dest).name == "package.json.new-oso":
            raise OSError(28, "No space left on device")
        return real_copy(src, dest)

    monkeypatch.setattr(oso_launcher, "copy_any", failing_copy)
    bundle = oso_launcher.Bundle(new_bundle, data)
    report = bundle.prepare_data()
    assert set(report["refresh_failed"]) == {"dsh/profiles/web/node_modules", "dsh/profiles/web/pnpm-lock.yaml",
                                             "dsh/profiles/web/package.json"}
    assert "No space left" in report["refresh_error"] and not report["moved"] and report["refreshed"] is None
    assert listing(data / "dsh") == before  # untouched, nothing staged left behind
    assert not list((data / "oso" / "backup").glob("*/dsh"))  # nothing moved aside
    record = json.loads(read(data / "oso" / "managed.json"))
    assert record["version"] == "0.0.9"  # the refresh is still due
    oso_launcher.announce_data(bundle, report)
    assert "were not updated" in capsys.readouterr().out
    monkeypatch.setattr(oso_launcher, "copy_any", real_copy)
    again = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert again["refresh_failed"] == [] and sorted(again["moved"]) == sorted(
        m.rstrip("/") for m in oso_launcher.MANAGED_PATHS)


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
    for rel in ("dsh/.credentials.yaml", "dsh/sessions/项目 一/session-1/session.v4.jsonl.zstd", "dsh/storages/settings.json",
                "dsh/attachments/v1/objects/ab/abcd", "dsh/AGENTS.md", "dsh/skills/我的 技能/SKILL.md",
                "agents/AGENTS.md", "agents/skills/镜头 skill/SKILL.md", "dsh/profiles/web/github-review/cordis.yml",
                "workspace/deliverable/project.json", "workspace/results/runs/final/summary.json",
                "workspace/.os-optics/VERSION", "workspace/.os-optics/nodes/n1.json", "oso/settings.json"):
        assert read(data / rel) == read(old_bundle / "data" / rel), rel
        assert rel in report["copied"], rel
    # the defaults this version shipped are replaced by the user's settings (the defaults are kept)
    for rel in ("dsh/.env", "dsh/profiles/web/cordis.patch.yml", "oso/lan-model-hosts.txt"):
        assert read(data / rel) == read(old_bundle / "data" / rel), rel
        assert rel in report["replaced_defaults"]
    assert read(Path(report["report"]).parent / "r" / "dsh" / ".env") == "# defaults\n"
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
    # this version's starter files win; the old ones the user edited are kept as conflicts, untouched ones are old
    # defaults (the old SHA256SUMS lists the starter workspace as workspace/<path>)
    assert read(data / "workspace/AGENTS.md") == "instructions 0.1.0\n"
    assert "workspace/AGENTS.md" in report["conflicts"]
    assert read(Path(report["conflicts_folder"]) / "workspace" / "AGENTS.md") == "instructions 0.0.9\nmy own rule\n"
    assert read(data / "workspace/scripts/evaluate.py") == "# evaluate 0.1.0\n"
    assert "workspace/scripts/evaluate.py" in report["old_defaults_kept"]
    assert "workspace/scripts/evaluate.py" not in report["conflicts"]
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
    reports = sorted((new_bundle / "data" / "oso" / "i").glob("*/report.json"))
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


def test_a_failed_import_takes_back_what_it_placed_and_can_be_run_again(new_bundle, old_bundle, monkeypatch):
    """C3: an import that stops part-way (a file in use) leaves this data folder as it was: what it had already put
    in place is removed again and what it replaced is back. Its report says so, and the same import then runs."""
    data = new_bundle / "data"
    started = oso_launcher.Bundle(new_bundle)
    started.prepare_data()
    started.default_workspace()  # a folder that was started once
    write_tree(data, {"dsh/.env": "# defaults\n"})  # this version's default, which the import replaces
    def state() -> tuple[dict, set]:
        files = {rel: digest for rel, digest in listing(data).items() if not rel.startswith("oso/i/")}
        folders = {Path(d).relative_to(data).as_posix() for d, _, _ in os.walk(data)}
        return files, {d for d in folders if d != "oso/i" and not d.startswith("oso/i/")}

    before = state()
    real_replace = os.replace
    placed = []

    def failing_replace(src, dst):
        if Path(dst).name == "session.v4.jsonl.zstd":
            raise OSError("file in use")
        if Path(src).is_relative_to(data / "oso" / "i") and "/s/" in Path(src).as_posix():
            placed.append(dst)
        return real_replace(src, dst)

    monkeypatch.setattr(oso_launcher.os, "replace", failing_replace)
    with pytest.raises(LaunchError) as caught:
        run_import(new_bundle, old_bundle)
    assert caught.value.code == "IMPORT_FAILED"
    assert placed  # it had put files in place before it stopped
    [report_file] = (data / "oso" / "i").glob("*/report.json")
    doc = json.loads(read(report_file))
    assert doc["status"] == "failed" and "file in use" in doc["error"]
    assert doc["undone"]["kept_changed"] == [] and doc["undone"]["removed"]
    assert state() == before  # this folder is exactly as it was, files and folders
    monkeypatch.setattr(oso_launcher.os, "replace", real_replace)
    report = run_import(new_bundle, old_bundle)
    assert read(data / "dsh/sessions/项目 一/session-1/session.v4.jsonl.zstd") == "{}\n"
    assert "dsh/sessions/项目 一/session-1/session.v4.jsonl.zstd" in report["copied"]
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
    assert not (new_bundle / "data" / "oso" / "i").exists()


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


# ------------------------------------------------------------------------------------------------- review follow-ups

def fake_kit_env(tmp_path: Path) -> dict:
    """An os_optics_kit whose open_store(create=True) writes VERSION and an (empty) database, as a store would."""
    pkg = tmp_path / "fakekit" / "os_optics_kit"
    (pkg / "tree").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "tree" / "__init__.py").write_text("")
    (pkg / "tree" / "store.py").write_text(
        "import pathlib\n"
        "def open_store(workspace, *, create=False):\n"
        "    root = pathlib.Path(workspace) / '.os-optics'\n"
        "    root.mkdir(exist_ok=True)\n"
        "    (root / 'VERSION').write_text('1\\n')\n"
        "    (root / 'tree.sqlite').write_bytes(b'SQLite format 3\\x00 empty')\n")
    return {"PYTHONPATH": str(pkg.parent), "PATH": os.environ.get("PATH", "")}


def first_start(new_bundle: Path, tmp_path: Path, monkeypatch) -> oso_launcher.Bundle:
    """What the new version's first start does to the data folder and the default workspace (store created)."""
    monkeypatch.setattr(oso_launcher.Bundle, "python", property(lambda self: Path(sys.executable)))
    bundle = oso_launcher.Bundle(new_bundle)
    bundle.prepare_data()
    workspace = bundle.default_workspace()
    assert oso_launcher.ensure_tree_store(bundle, workspace, fake_kit_env(tmp_path)) is True
    return bundle


def test_import_after_the_first_start_takes_the_design_tree_whole(new_bundle, old_bundle, tmp_path, monkeypatch):
    bundle = first_start(new_bundle, tmp_path, monkeypatch)
    store = new_bundle / "data" / "workspace" / ".os-optics"
    (store / "run").mkdir()
    (store / "run" / "viewer.json").write_text("{}")  # the new Viewer's runtime file does not make it used
    created = listing(store)
    report = oso_launcher.import_user_data(bundle, oso_launcher.import_source_data(old_bundle))
    assert report["tree"] == "imported"
    incoming = {rel: d for rel, d in listing(old_bundle / "data/workspace/.os-optics").items()
                if not rel.startswith("run/")}
    assert listing(store) == incoming and sorted(incoming) == ["VERSION", "nodes/n1.json"]
    assert listing(Path(report["replaced_folder"]) / "workspace" / ".os-optics") == created  # the fresh store, kept
    assert "workspace/.os-optics/nodes/n1.json" in report["copied"]
    assert not (Path(report["conflicts_folder"]) / "workspace" / ".os-optics").exists()


def test_an_import_keeps_this_folders_live_channel_beside_the_imported_tree(new_bundle, old_bundle, tmp_path,
                                                                          monkeypatch):
    """A store holding only VERSION and an agent-run Live channel is fresh, so the import takes the older design tree
    whole; the Live channel is this workspace's Live history (part of neither tree) and stays in the workspace."""
    bundle = first_start(new_bundle, tmp_path, monkeypatch)
    store = new_bundle / "data" / "workspace" / ".os-optics"
    write_tree(store, {"live/designs/demo/case.json": "{\"case\": \"demo\"}", "live/designs/demo/attempts/1.json": "{}",
                       "run/viewer.json": "{}"})
    live = listing(store / "live")
    report = oso_launcher.import_user_data(bundle, oso_launcher.import_source_data(old_bundle))
    assert report["tree"] == "imported" and "workspace/.os-optics/nodes/n1.json" in report["copied"]
    assert listing(store / "live") == live and report["tree_runtime_kept"] == ["live"]
    aside = Path(report["replaced_folder"]) / "workspace" / ".os-optics"
    assert not (aside / "live").exists() and (aside / "run" / "viewer.json").is_file()  # run/ is rewritten at start
    assert sorted(rel for rel in listing(store) if not rel.startswith("live/")) == ["VERSION", "nodes/n1.json"]


def test_a_live_channel_that_cannot_be_put_back_is_named_with_where_it_is(new_bundle, old_bundle, tmp_path,
                                                                          monkeypatch, capsys):
    first_start(new_bundle, tmp_path, monkeypatch)
    store = new_bundle / "data" / "workspace" / ".os-optics"
    write_tree(store, {"live/designs/demo/case.json": "{}"})
    rename = os.rename

    def refuse_live(src, dst, *args, **kwargs):
        if Path(src).name == "live":
            raise PermissionError("in use")
        return rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(oso_launcher.os, "rename", refuse_live)
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    out = capsys.readouterr().out
    doc = json.loads(read(sorted((new_bundle / "data" / "oso" / "i").glob("*/report.json"))[-1]))
    assert doc["tree"] == "imported" and doc["tree_runtime_kept"] == []
    aside = Path(doc["tree_runtime_aside"][0]["path"])
    assert set(listing(aside)) == {"designs/demo/case.json"} and not (store / "live").exists()
    assert "Live history could not be put back" in out and str(aside) in out


def test_a_used_design_tree_keeps_and_the_incoming_tree_goes_whole_to_conflicts(new_bundle, old_bundle, tmp_path,
                                                                               monkeypatch, capsys):
    first_start(new_bundle, tmp_path, monkeypatch)
    store = new_bundle / "data" / "workspace" / ".os-optics"
    write_tree(store, {"nodes/mine.json": "{\"mine\": 1}"})
    before = listing(store)
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    out = capsys.readouterr().out
    assert listing(store) == before  # nothing merged into the user's tree
    [report_file] = (new_bundle / "data" / "oso" / "i").glob("*/report.json")
    doc = json.loads(read(report_file))
    assert doc["tree"] == "conflict" and not any(rel.startswith("workspace/.os-optics") for rel in doc["copied"])
    kept = Path(doc["conflicts_folder"]) / "workspace" / ".os-optics"
    assert sorted(listing(kept)) == ["VERSION", "nodes/n1.json"]  # whole, without run/
    assert "kept whole in" in out and str(kept) in out


def test_sqlite_sidecars_are_never_imported_and_an_unclean_database_waits(new_bundle, old_bundle):
    data = old_bundle / "data"
    write_tree(data, {"dsh/storages/state.db": "db", "dsh/storages/state.db-shm": "shm",
                      "dsh/storages/state.db-wal": "", "dsh/storages/busy.db": "db",
                      "dsh/storages/busy.db-wal": "unwritten pages", "dsh/storages/notes-wal": "a user file"})
    report = run_import(new_bundle, old_bundle)
    target = new_bundle / "data" / "dsh" / "storages"
    assert read(target / "state.db") == "db" and read(target / "notes-wal") == "a user file"
    for name in ("state.db-shm", "state.db-wal", "busy.db", "busy.db-wal"):
        assert not (target / name).exists(), name
    assert report["unclean_databases"] == ["dsh/storages/busy.db"]
    assert set(report["skipped_sidecars"]) == {"dsh/storages/state.db-shm", "dsh/storages/state.db-wal",
                                               "dsh/storages/busy.db-wal"}


def test_a_design_tree_with_an_unwritten_log_is_not_imported(new_bundle, old_bundle):
    write_tree(old_bundle / "data" / "workspace" / ".os-optics", {"tree.sqlite": "db", "tree.sqlite-wal": "pages"})
    report = run_import(new_bundle, old_bundle)
    assert report["tree"] == "unclean" and report["tree_unclean"] == ["workspace/.os-optics/tree.sqlite-wal"]
    assert not (new_bundle / "data" / "workspace" / ".os-optics").exists()


def test_moves_are_renames_only_and_a_skill_that_cannot_move_stays_whole(new_bundle, monkeypatch, capsys):
    data = new_bundle / "data"
    write_tree(data / "agents" / "skills" / "optical-design", SKILL)
    monkeypatch.setattr(oso_launcher.shutil, "move", lambda *a: pytest.fail("copy-and-delete move"))
    real_rename = os.rename

    def failing_rename(src, dst):
        if Path(src).name == "optical-design":
            raise PermissionError("in use")
        return real_rename(src, dst)

    monkeypatch.setattr(oso_launcher.os, "rename", failing_rename)
    bundle = oso_launcher.Bundle(new_bundle)
    report = bundle.prepare_data()
    assert report["retired"] == [] and report["retire_failed"][0]["name"] == "optical-design"
    assert listing(data / "agents" / "skills" / "optical-design") == listing(new_bundle / "app/skills/optical-design")
    assert not list((data / "oso" / "backup").glob("*/dsh"))  # nothing moved aside
    oso_launcher.announce_data(bundle, report)
    assert "could not be moved" in capsys.readouterr().out


def test_a_runtime_file_in_use_stays_and_the_refresh_is_retried(tmp_path, old_bundle, new_bundle, monkeypatch, capsys):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    real_rename = os.rename

    def failing_rename(src, dst):
        if Path(src).name == "node_modules":
            raise PermissionError("in use")
        return real_rename(src, dst)

    monkeypatch.setattr(oso_launcher.os, "rename", failing_rename)
    bundle = oso_launcher.Bundle(new_bundle, data)
    report = bundle.prepare_data()
    web = data / "dsh" / "profiles" / "web"
    # node_modules goes first; the package.json and lockfile after it stay too, so they keep matching it
    assert report["refresh_failed"] == ["dsh/profiles/web/node_modules", "dsh/profiles/web/pnpm-lock.yaml",
                                        "dsh/profiles/web/package.json"]
    assert (web / "node_modules/@os-optics/dsh-plugin-os-optics/index-old.js").is_file()  # whole, untouched
    assert json.loads(read(web / "package.json")) == {"version": "old"}
    assert not [p for p in web.iterdir() if p.name.endswith(".new-oso")]
    assert "pending" in json.loads(read(data / "oso" / "managed.json"))
    oso_launcher.announce_data(bundle, report)
    assert "tried again at the next start" in capsys.readouterr().out
    monkeypatch.setattr(oso_launcher.os, "rename", real_rename)
    again = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert again["refresh_failed"] == [] and again["moved"] == ["dsh/profiles/web/node_modules",
                                                               "dsh/profiles/web/pnpm-lock.yaml",
                                                               "dsh/profiles/web/package.json"]
    assert listing(web / "node_modules") == listing(new_bundle / "data/dsh/profiles/web/node_modules")


def test_a_missing_managed_path_is_restored(tmp_path, new_bundle):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(new_bundle, data).prepare_data()
    oso_launcher.remove_any(data / "dsh/profiles/web/node_modules")
    report = oso_launcher.Bundle(new_bundle, data).prepare_data()
    assert listing(data / "dsh/profiles/web/node_modules") == listing(new_bundle / "data/dsh/profiles/web/node_modules")
    assert report["moved"] == [] and report["refresh_failed"] == []


def test_read_only_files_are_removed_with_their_folder_and_by_an_undo(tmp_path):
    """Windows refuses to remove a file with the read-only attribute, which git's objects and packs carry."""
    objects = tmp_path / "repo" / ".git" / "objects"
    objects.mkdir(parents=True)
    (objects / "pack").write_bytes(b"x")
    (objects / "pack").chmod(0o444)
    oso_launcher.remove_any(tmp_path / "repo")
    assert not (tmp_path / "repo").exists()

    data, folder = tmp_path / "data", tmp_path / "import"
    placed = data / "workspace" / "pack"
    placed.parent.mkdir(parents=True)
    folder.mkdir()
    placed.write_bytes(b"imported")
    placed.chmod(0o444)
    report = {"files": [{"path": "workspace/pack", "sha256": hashlib.sha256(b"imported").hexdigest()}]}
    assert oso_launcher.undo_import_files(data, folder, report)["removed"] == ["workspace/pack"]
    assert not placed.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows network share")
def test_a_database_on_a_network_share_is_read(tmp_path):
    drive, rest = os.path.splitdrive(str(tmp_path.resolve()))
    share = Path(f"\\\\localhost\\{drive[0]}${rest}")
    if not share.is_dir():
        pytest.skip("this computer has no administrative share")
    for name, rows in (("empty.sqlite", 0), ("used.sqlite", 1)):
        connection = sqlite3.connect(tmp_path / name)
        connection.execute("CREATE TABLE nodes (id TEXT)")
        connection.executemany("INSERT INTO nodes VALUES (?)", [("n",)] * rows)
        connection.commit()
        connection.close()
        assert oso_launcher.empty_database(share / name) is (rows == 0), name


def test_plugins_added_to_the_web_profile_are_reported(tmp_path, old_bundle, new_bundle, capsys):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    (data / "dsh/profiles/web/package.json").write_text(json.dumps(
        {"dependencies": {"@os-optics/dsh-plugin-os-optics": "x", "github-review": "1.0"}}), encoding="utf-8")
    seed = new_bundle / "data/dsh/profiles/web/package.json"
    seed.write_text(json.dumps({"dependencies": {"@os-optics/dsh-plugin-os-optics": "y"}}), encoding="utf-8")
    bundle = oso_launcher.Bundle(new_bundle, data)
    report = bundle.prepare_data()
    assert report["dropped_plugins"] == ["github-review"]
    oso_launcher.announce_data(bundle, report)
    out = capsys.readouterr().out
    assert "github-review" in out and "dsh/profiles/web/package.json" in out


def test_import_reports_web_plugins_and_takes_other_profiles_plugin_lists(new_bundle, old_bundle):
    write_tree(old_bundle / "data", {
        "dsh/profiles/web/package.json": json.dumps({"dependencies": {"github-review": "1.0"},
                                                     "dsh": {"profile": {"bundles": ["github-review"]}}}),
        "dsh/profiles/mine/package.json": "{\"dependencies\": {}}",
        "dsh/profiles/mine/pnpm-lock.yaml": "lock\n",
        "dsh/profiles/mine/node_modules/.pnpm/x/index.js": "x",
        "dsh/profiles/mine/.plugin-manager/run.json": "{}"})
    report = run_import(new_bundle, old_bundle)
    assert report["web_plugins_not_imported"] == ["github-review"]
    assert {"dsh/profiles/web/package.json", "dsh/profiles/web/node_modules",
            "dsh/profiles/mine/node_modules"} <= set(report["skipped_product_files"])
    assert {"dsh/profiles/mine/package.json", "dsh/profiles/mine/pnpm-lock.yaml"} <= set(report["copied"])
    for rel in ("dsh/profiles/mine/.plugin-manager", "dsh/profiles/mine/node_modules"):
        assert not (new_bundle / "data" / rel).exists(), rel


def test_old_defaults_never_replace_this_versions_defaults(tmp_path, new_bundle):
    old = make_bundle(tmp_path / "旧版 默认", "0.0.9", plugin="old",
                      extra_data={"data/dsh/.env": "# old defaults\n", "data/oso/lan-model-hosts.txt": "# old\n"})
    report = run_import(new_bundle, old)
    data = new_bundle / "data"
    assert read(data / "dsh/.env") == "# defaults\n" and read(data / "oso/lan-model-hosts.txt") == "# LAN hosts\n"
    assert {"dsh/.env", "oso/lan-model-hosts.txt"} <= set(report["old_defaults_kept"])
    assert report["replaced_defaults"] == []


def test_untouched_old_starter_files_are_old_defaults_not_conflicts(tmp_path, new_bundle, capsys, monkeypatch):
    old = make_bundle(tmp_path / "旧版 起始", "0.0.9", plugin="old")
    shutil.copytree(old / "workspace", old / "data" / "workspace")  # what the older version's first start did
    report = run_import(new_bundle, old)
    assert {"workspace/AGENTS.md", "workspace/scripts/evaluate.py"} <= set(report["old_defaults_kept"])
    assert report["conflicts"] == [] and report["replaced_defaults"] == []
    assert read(new_bundle / "data/workspace/AGENTS.md") == "instructions 0.1.0\n"
    # this version's own starter files are never "defaults" an older edited copy may replace
    assert "workspace/AGENTS.md" not in oso_launcher._shipped_digests(new_bundle)
    # (the digest of the file as written: text mode writes CRLF on Windows)
    assert oso_launcher._shipped_digests(new_bundle, workspace=True)["workspace/AGENTS.md"] == \
        oso_launcher.file_sha256(new_bundle / "workspace" / "AGENTS.md")


def test_an_old_lan_host_list_without_hosts_is_not_a_setting(tmp_path, new_bundle, old_bundle):
    data = tmp_path / "新的 数据"  # an OSO_DATA_DIR source has no SHA256SUMS to tell its defaults
    (old_bundle / "data/oso/lan-model-hosts.txt").write_text("# an older comment\n", encoding="utf-8")
    source = tmp_path / "旧 数据"
    shutil.copytree(old_bundle / "data", source)
    report = run_import(new_bundle, source, data)
    assert read(data / "oso/lan-model-hosts.txt") == "# LAN hosts\n"
    assert "oso/lan-model-hosts.txt" not in report["replaced_defaults"]


def test_every_released_official_skill_is_recognised(tmp_path):
    old = tmp_path / "old skill"
    write_tree(old, OLD_SKILL)
    root = make_bundle(tmp_path / "新版", "0.1.0", plugin="new")
    lock = json.loads(read(root / "versions.lock.json"))
    lock["skill"].update(history_sha256="e" * 64, released_history_sha256=[oso_launcher.tree_digest(old), "e" * 64])
    (root / "versions.lock.json").write_text(json.dumps(lock), encoding="utf-8")
    write_tree(root / "data" / "agents" / "skills" / "optical-design", OLD_SKILL)
    retired, failed = oso_launcher.Bundle(root).retire_legacy_skills()
    assert [r["name"] for r in retired] == ["optical-design"] and failed == []


def test_flat_and_linked_skills_shadow_an_official_one_by_their_frontmatter_name(new_bundle, tmp_path):
    data = new_bundle / "data"
    write_tree(data / "dsh" / "skills", {"lens-notes.md": "---\nname: optical-design\ndescription: x\n---\nbody\n",
                                         "other.md": "---\nname: other\ndescription: x\n---\n"})
    elsewhere = tmp_path / "别处 技能"
    write_tree(elsewhere, {"SKILL.md": "---\nname: \"optical-design\"\ndescription: x\n---\n"})
    (data / "agents" / "skills" / "linked").symlink_to(elsewhere, target_is_directory=True)
    copies = oso_launcher.Bundle(new_bundle).prepare_data()["user_copies"]
    assert copies == [data / "dsh" / "skills" / "lens-notes.md", data / "agents" / "skills" / "linked"]
    assert oso_launcher.skill_name(copies[0]) == "optical-design"


def test_links_are_detected_with_the_bundle_tools_helper(tmp_path):
    write_tree(tmp_path / "真 目录", {"a.txt": "a"})
    (tmp_path / "链接").symlink_to(tmp_path / "真 目录", target_is_directory=True)
    assert oso_launcher.is_link(tmp_path / "链接") and oso_bundle.is_link(tmp_path / "链接")
    assert not oso_launcher.is_link(tmp_path / "真 目录")
    digest = oso_launcher.file_sha256(tmp_path / "真 目录/a.txt")
    assert oso_launcher.tree_listing(tmp_path) == [("真 目录/a.txt", digest), ("链接", f"link:{tmp_path / '真 目录'}")]


def test_a_running_headless_profile_defers_the_refresh(tmp_path, old_bundle, new_bundle, monkeypatch):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    marker = data / "oso" / "run" / oso_launcher.HEADLESS_RECORD.format(pid=os.getppid())
    marker.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")
    monkeypatch.setattr(oso_launcher, "running_instance", lambda lock_file: None)
    assert oso_launcher.data_in_use(data)
    assert oso_launcher.Bundle(new_bundle, data).prepare_data()["deferred"] is True
    marker.write_text(json.dumps({"pid": 0}), encoding="utf-8")  # a record left by a run that ended
    assert not oso_launcher.data_in_use(data)


@pytest.mark.parametrize("depth", [173, 140, 100])
def test_a_long_data_folder_is_refused_on_windows_like_a_long_root(depth):
    """The separate data folder's limit follows the deepest seeded data file the bundle measured: that file, backed
    up or staged during an import, still fits within MAX_PATH."""
    root = Path("C:/OSO/OSO-0.1.0-win-x64")
    limit = oso_launcher.windows_data_limit(depth)
    assert limit + 1 + oso_launcher.DATA_PATH_EXTRA + depth == oso_launcher.WINDOWS_MAX_PATH
    assert oso_launcher.windows_data_problem(root / "data", root, False, depth) is None
    fits = Path("C:/" + "d" * (limit - len("C:/")))
    assert oso_launcher.windows_data_problem(fits, root, False, depth) is None
    too_long = Path(str(fits) + "x")
    problem = oso_launcher.windows_data_problem(too_long, root, False, depth)
    assert problem.code == "WINDOWS_DATA_PATH_TOO_LONG" and problem.values == {"length": limit + 1, "limit": limit}
    assert oso_launcher.windows_data_problem(too_long, root, True, depth) is None  # only long-path-aware programs
    # unmeasured: the bundle's own deepest path (less data/) bounds it; nothing measured: the old 50 characters
    assert oso_launcher.windows_data_limit(None, depth + len("data/")) == limit
    assert oso_launcher.windows_data_limit(None) == 50
    assert oso_launcher.error_texts("WINDOWS_DATA_PATH_TOO_LONG") == ("WINDOWS_DATA_PATH_TOO_LONG.what",
                                                                      "WINDOWS_DATA_PATH_TOO_LONG.hint")


def test_staging_conflicts_and_backups_add_little_to_a_path(new_bundle, old_bundle):
    report = run_import(new_bundle, old_bundle)
    data = new_bundle / "data"
    for key in ("staging", "conflicts_folder", "replaced_folder"):
        assert len(str(Path(report[key]).relative_to(data))) <= len("oso/i/99/s")
    assert Path(report["report"]).parent.parent == data / "oso" / "i"


# ------------------------------------------------------------------------------------------------- second review

class FakeStat:
    def __init__(self, tag, directory=True):
        import stat as st
        self.st_mode = st.S_IFDIR | 0o755 if directory else st.S_IFREG | 0o644
        self.st_file_attributes = 0x400 | (0x10 if directory else 0)
        if tag is not None:
            self.st_reparse_tag = tag


@pytest.mark.parametrize("module", [oso_launcher, oso_bundle])
@pytest.mark.parametrize("tag, link", [(0xA000000C, True), (0xA0000003, True), (0x9000601A, False),
                                       (0x80000013, False), (None, True)])
def test_only_symlinks_and_junctions_are_links_not_onedrive_or_dedup_folders(module, tag, link, monkeypatch):
    # 0x9000601A: a OneDrive Files-On-Demand folder; 0x80000013: a deduplicated one; None: the kind is unknown
    monkeypatch.setattr(module.os.path, "islink", lambda path: False)
    monkeypatch.setattr(module.os.path, "isjunction", lambda path: False, raising=False)
    monkeypatch.setattr(module.os, "lstat", lambda path: FakeStat(tag))
    assert module.is_link("C:/Users/x/OneDrive/folder") is link


def test_everything_the_import_leaves_out_is_named_in_the_summary(new_bundle, old_bundle, tmp_path, monkeypatch,
                                                                  capsys):
    data = old_bundle / "data"
    elsewhere = tmp_path / "别处"
    write_tree(elsewhere, {"tree/VERSION": "1\n", "tree/nodes/n9.json": "{}", "skill/SKILL.md": "# x\n"})
    (data / "dsh" / "skills" / "linked skill").symlink_to(elsewhere / "skill", target_is_directory=True)
    oso_launcher.remove_any(data / "workspace" / ".os-optics")
    (data / "workspace" / ".os-optics").symlink_to(elsewhere / "tree", target_is_directory=True)
    # the workbench's own links in a solution's folder, made before the older folder was moved here
    solution, before = data / "workspace" / "designs" / "expander" / "s1", tmp_path / "earlier" / "workspace"
    solution.mkdir(parents=True)
    write_tree(data, {"oso/workspace-locations.json": json.dumps({"locations": [str(before)]})})
    (solution / "scripts").symlink_to(before / "scripts", target_is_directory=True)
    (solution / "schemas").symlink_to(elsewhere / "schemas", target_is_directory=True)
    write_tree(data, {"dsh/profiles/mine/package.json": "{}", "dsh/profiles/mine/node_modules/x/index.js": "x"})
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 0
    out = capsys.readouterr().out
    assert "dsh/skills/linked skill" in out and "links or junctions were not imported" in out
    assert "workspace/.os-optics) is a link" in out
    assert "profiles mine were not imported" in out
    [report_file] = (new_bundle / "data" / "oso" / "i").glob("*/report.json")
    doc = json.loads(read(report_file))
    assert doc["tree"] == "linked" and "workspace/.os-optics" in doc["skipped_links"]
    assert "workspace/designs/expander/s1/schemas" in doc["skipped_links"]  # it leads elsewhere: the user's
    assert "workspace/designs/expander/s1/scripts" not in doc["skipped_links"]
    assert not (new_bundle / "data" / "workspace" / ".os-optics" / "nodes").exists()
    for key in ("import.links", "import.tree_linked", "import.profile_plugins", "data.skill_retire_deferred"):
        assert oso_launcher.MESSAGES["en"][key] != oso_launcher.MESSAGES["zh-CN"][key]


def test_a_backup_is_an_exact_copy_with_its_empty_folders(tmp_path, old_bundle, new_bundle):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()
    (data / "dsh/profiles/web/node_modules/.bin").mkdir()  # an empty folder of the old runtime
    old = listing(data / "dsh/profiles/web/node_modules")
    report = oso_launcher.Bundle(new_bundle, data).prepare_data()
    kept = report["refreshed"] / "dsh/profiles/web/node_modules"
    assert (kept / ".bin").is_dir() and listing(kept) == old


def lock_of_another_process(data: Path, age: float = 0.0, pid: int | None = None) -> Path:
    lock = data / "oso" / "run" / oso_launcher.DATA_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": os.getppid() if pid is None else pid, "created": 0}), encoding="utf-8")
    os.utime(lock, (os.path.getmtime(lock) - age,) * 2)
    return lock


def test_the_data_lock_is_exclusive_reentrant_and_survives_no_crash(tmp_path):
    data = tmp_path / "数据"
    first, second = oso_launcher.DataLock(data), oso_launcher.DataLock(data)
    assert first.acquire() and second.acquire()  # re-entrant within one process
    second.release()
    assert first.path.is_file()
    first.release()
    assert not first.path.exists()
    lock = lock_of_another_process(data)
    assert oso_launcher.DataLock(data).acquire() is False  # another live process holds it
    lock_of_another_process(data, age=oso_launcher.DATA_LOCK_STALE_S + 60)  # held too long: its PID may be reused
    with oso_launcher.DataLock(data) as locked:
        assert locked and json.loads(read(lock))["pid"] == os.getpid()
    lock_of_another_process(data, pid=2 ** 22 + 12345)  # its process is gone
    with oso_launcher.DataLock(data) as locked:
        assert locked
    lock.write_text("", encoding="utf-8")  # created, never written: stale only after a while
    assert oso_launcher.DataLock(data).acquire() is False
    os.utime(lock, (os.path.getmtime(lock) - 120,) * 2)
    with oso_launcher.DataLock(data) as locked:
        assert locked


def test_a_held_lock_defers_the_refresh_the_retirement_and_refuses_an_import(tmp_path, old_bundle, new_bundle,
                                                                            monkeypatch, capsys):
    data = tmp_path / "数据 目录"
    oso_launcher.Bundle(old_bundle, data).prepare_data()  # the 0.0.9 seed brings its official skill along
    write_tree(data / "agents" / "skills" / "optical-design", SKILL)  # an unchanged legacy official skill
    before = listing(data / "dsh") | {"skill:" + k: v for k, v in listing(data / "agents").items()}
    lock_of_another_process(data)
    monkeypatch.setattr(oso_launcher, "running_instance", lambda lock_file: None)
    bundle = oso_launcher.Bundle(new_bundle, data)
    report = bundle.prepare_data()
    assert report["deferred"] is True and report["retired"] == []
    assert [item["name"] for item in report["retire_deferred"]] == ["optical-design"]
    assert report["user_copies"] == []  # waiting to be retired, not the user's own copy
    assert listing(data / "dsh") | {"skill:" + k: v for k, v in listing(data / "agents").items()} == before
    oso_launcher.announce_data(bundle, report)
    out = capsys.readouterr().out
    assert "stays in your skills folder until the next start" in out and "updated at the next start" in out
    monkeypatch.setenv("OSO_ROOT", str(new_bundle))
    monkeypatch.setenv("OSO_DATA_DIR", str(data))
    assert oso_launcher.main(["--import-data", str(old_bundle)]) == 3
    assert "IMPORT_RUNNING" in capsys.readouterr().err


def test_a_running_start_defers_the_retirement_too(new_bundle, monkeypatch):
    write_tree(new_bundle / "data" / "agents" / "skills" / "optical-design", SKILL)
    monkeypatch.setattr(oso_launcher, "running_instance", lambda lock_file: {"url": "http://127.0.0.1:1/"})
    report = oso_launcher.Bundle(new_bundle).prepare_data()
    assert report["retired"] == [] and report["retire_deferred"]
    assert (new_bundle / "data" / "agents" / "skills" / "optical-design" / "SKILL.md").is_file()


def test_an_old_headless_record_with_a_reused_pid_does_not_hold_the_folder(tmp_path, monkeypatch):
    data = tmp_path / "数据"
    marker = data / "oso" / "run" / oso_launcher.HEADLESS_RECORD.format(pid=os.getppid())
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")  # a live process...
    monkeypatch.setattr(oso_launcher, "running_instance", lambda lock_file: None)
    assert oso_launcher.data_in_use(data)
    os.utime(marker, (os.path.getmtime(marker) - oso_launcher.HEADLESS_STALE_S - 1,) * 2)
    assert not oso_launcher.data_in_use(data)  # ...but the record has not been touched by a run for too long
    stop = __import__("threading").Event()
    oso_launcher._keep_touching(marker, stop, every=0.05)
    __import__("time").sleep(0.3)
    stop.set()
    assert oso_launcher.data_in_use(data)  # a running headless run keeps its record fresh


def sqlite_store(store: Path, rows: int) -> None:
    import sqlite3
    write_tree(store, {"VERSION": "1\n"})
    connection = sqlite3.connect(store / "tree.sqlite")
    connection.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    connection.execute("INSERT INTO meta VALUES ('schema', '1')")
    connection.execute("CREATE TABLE nodes (id TEXT)")
    connection.executemany("INSERT INTO nodes VALUES (?)", [(f"n{i}",) for i in range(rows)])
    connection.commit()
    connection.close()


def test_a_store_without_design_nodes_is_fresh_even_after_the_viewer_wrote_to_it(tmp_path):
    store = tmp_path / "工作 区" / ".os-optics"
    sqlite_store(store, rows=0)
    digest = oso_launcher.store_digest(store)
    assert oso_launcher.tree_store_state(store, "0" * 64) == "fresh"  # the recorded digest no longer matches
    before = listing(store)
    used = tmp_path / "其他" / ".os-optics"
    sqlite_store(used, rows=1)
    assert oso_launcher.tree_store_state(used, None) == "used"
    assert oso_launcher.tree_store_state(used, oso_launcher.store_digest(used)) == "fresh"  # as recorded
    write_tree(store, {"events/1.json": "{}"})
    assert oso_launcher.tree_store_state(store, digest) == "used"  # any other file is work
    assert {k: v for k, v in listing(store).items() if not k.startswith("events/")} == before  # read only
    (store / "events" / "1.json").unlink()
    (store / "tree.sqlite").write_bytes(b"not a database")
    assert oso_launcher.tree_store_state(store, None) == "used"


def test_a_live_channel_in_the_store_is_runtime_not_design_tree_work(tmp_path):
    """The Kit publishes agent-run Live runs to the workspace's .os-optics/live: that channel neither makes a store
    'used' (an import would set the older design tree aside) nor travels with an imported store."""
    store = tmp_path / "ws" / ".os-optics"
    write_tree(store, {"VERSION": "1\n", "live/cases/demo/attempts/1/state.json": "{}", "live/run-dirs/x.lock": ""})
    assert oso_launcher.tree_store_state(store, None) == "fresh"
    assert [rel for rel, _ in oso_launcher.store_listing(store)] == ["VERSION"]
    dest = tmp_path / "copy" / ".os-optics"
    oso_launcher.copy_store(store, dest)
    assert not (dest / "live").exists() and (dest / "VERSION").is_file()
    write_tree(store, {"events/1.json": "{}"})
    assert oso_launcher.tree_store_state(store, None) == "used"  # work beside the channel still counts


def test_backups_and_staged_copies_stay_within_windows_max_path():
    """Whatever the measured depth, a data folder within its limit keeps every backed-up or staged seeded file within
    MAX_PATH, and the bundle's own deepest file fits below a root within its limit."""
    for depth in (oso_bundle.WINDOWS_MAX_RELATIVE, 178, 120):
        root_limit = oso_launcher.windows_root_limit(depth)
        assert root_limit + 1 + depth == oso_launcher.WINDOWS_MAX_PATH < 260
        data_depth = depth - len("data/")
        worst = oso_launcher.windows_data_limit(data_depth) + 1 + oso_launcher.DATA_PATH_EXTRA + data_depth
        assert worst == oso_launcher.WINDOWS_MAX_PATH
    assert oso_launcher.DATA_PATH_EXTRA >= max(len(oso_launcher.STAGED_SUFFIX), len("oso/i/999/s/"))


def test_a_start_refuses_while_an_import_holds_the_data_folder(new_bundle, monkeypatch, capsys):
    data = new_bundle / "data"
    lock = data / "oso" / "run" / "data.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": os.getppid(), "created": time.time(), "kind": "import"}), encoding="utf-8")
    monkeypatch.setattr(oso_launcher, "_alive", lambda pid: True)
    bundle = oso_launcher.Bundle(new_bundle)
    with pytest.raises(oso_launcher.LaunchError) as caught:
        oso_launcher.launch(bundle, argparse.Namespace())
    assert caught.value.code == "IMPORTING"
    assert oso_launcher.DataLock(data).held_by_import()
    lock.write_text(json.dumps({"pid": os.getppid(), "created": time.time(), "kind": "start"}), encoding="utf-8")
    assert not oso_launcher.DataLock(data).held_by_import(), "another start's lock is not an import"


def test_an_earlier_staging_folder_is_cleared_only_for_the_same_existing_source(tmp_path, new_bundle, old_bundle):
    imports = new_bundle / "data" / "oso" / "i"
    gone = imports / "1"
    write_tree(gone / "s", {"dsh/sessions/唯一 副本.jsonl": "only copy"})
    (gone / "report.json").write_text(json.dumps({"source": str(tmp_path / "已删除 的 旧版" / "data")}), encoding="utf-8")
    same = imports / "2"
    write_tree(same / "s", {"leftover.txt": "x"})
    (same / "report.json").write_text(json.dumps({"source": str(oso_launcher.import_source_data(old_bundle))}),
                                      encoding="utf-8")
    run_import(new_bundle, old_bundle)
    assert (gone / "s" / "dsh" / "sessions" / "唯一 副本.jsonl").read_text(encoding="utf-8") == "only copy"
    assert not (same / "s").exists()


def test_a_file_that_appears_during_the_import_is_kept(new_bundle, old_bundle, monkeypatch):
    data = new_bundle / "data"
    # a start writes the credentials after the import planned its copy (is_link runs on that path only after the copy was planned)
    original = oso_launcher.is_link
    created = {"done": False}

    def is_link(path):
        if not created["done"] and Path(path) == data / "dsh" / ".credentials.yaml":
            created["done"] = True
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text("entered meanwhile", encoding="utf-8")
        return original(path)

    monkeypatch.setattr(oso_launcher, "is_link", is_link)
    report = run_import(new_bundle, old_bundle)
    assert (data / "dsh" / ".credentials.yaml").read_text(encoding="utf-8") == "entered meanwhile"
    assert any(item["path"] == "dsh/.credentials.yaml" for item in report["not_moved"])


def test_the_starter_workspace_gets_its_empty_folders(tmp_path):
    """The bundle ships no placeholder files (a desktop packager drops .gitkeep), so the launcher creates the starter
    workspace's empty folders when it copies the starter workspace. STARTER_FOLDERS are exactly the repository
    workspace's folders that hold nothing but such placeholders."""
    repo_workspace = Path(__file__).resolve().parents[1] / "workspace"
    placeholders_only = sorted(p.parent.relative_to(repo_workspace).as_posix() for p in repo_workspace.rglob(".gitkeep")
                               if all(c.name == ".gitkeep" for c in p.parent.iterdir()))
    assert sorted(oso_launcher.STARTER_FOLDERS) == placeholders_only
    root = make_bundle(tmp_path / "OS Optics", "0.1.0", plugin="new")
    for folder in oso_launcher.STARTER_FOLDERS:
        assert not (root / "workspace" / folder).exists()
    workspace = oso_launcher.Bundle(root).default_workspace()
    for folder in oso_launcher.STARTER_FOLDERS:
        assert (workspace / folder).is_dir() and not any((workspace / folder).iterdir())


def starter_bundle(root: Path, version: str, **scripts: str) -> Path:
    return make_bundle(root, version, plugin=version, extra_data={
        f"workspace/scripts/{name}.py": f"# {text}\n" for name, text in scripts.items()})


def started(root: Path, data: Path) -> tuple[oso_launcher.Bundle, dict]:
    bundle = oso_launcher.Bundle(root, data)
    report = bundle.prepare_data()
    bundle.default_workspace()
    return bundle, report


def test_an_upgrade_updates_the_starter_files_the_user_left_alone(tmp_path, capsys):
    """A data folder that outlives its version (OSO_DATA_DIR, the desktop app) keeps its workspace. Its scripts and
    instructions belong to one version of the Kit, so the ones the user never changed follow the program."""
    data = tmp_path / "数据"
    old = starter_bundle(tmp_path / "old", "1.3.0", _common="common 1", merit="merit 1", gone="gone 1")
    new = starter_bundle(tmp_path / "new", "1.4.0", _common="common 2", merit="merit 2", gone="gone 2", added="added 2")
    started(old, data)
    workspace = data / "workspace"
    write_tree(workspace, {"scripts/merit.py": "# merit 1\n# my figure of merit\n", "notes.md": "mine\n"})
    (workspace / "scripts" / "gone.py").unlink()
    bundle, report = started(new, data)
    assert read(workspace / "AGENTS.md") == "instructions 1.4.0\n"
    assert read(workspace / "scripts/_common.py") == "# common 2\n"
    assert read(workspace / "scripts/added.py") == "# added 2\n"
    assert read(workspace / "scripts/merit.py") == "# merit 1\n# my figure of merit\n"
    assert read(workspace / "notes.md") == "mine\n" and not (workspace / "scripts" / "gone.py").exists()
    kept = report["starter_backup"] / "workspace"
    assert read(kept / "scripts/_common.py") == "# common 1\n" and read(kept / "AGENTS.md") == "instructions 1.3.0\n"
    oso_launcher.announce_data(bundle, report)
    said = capsys.readouterr().out
    assert "scripts/_common.py" in said and str(report["starter_backup"]) in said
    assert "were not updated or added for this version, because you changed them" in said and "scripts/merit.py" in said
    before = listing(data / "workspace")
    _, again = started(new, data)  # once per version
    assert "starter_updated" not in again and "starter_kept" not in again and listing(workspace) == before


def test_an_edited_common_script_keeps_the_scripts_that_import_it(tmp_path):
    data = tmp_path / "data"
    started(starter_bundle(tmp_path / "old", "1.3.0", _common="common 1", post="post 1"), data)
    write_tree(data / "workspace", {"scripts/_common.py": "# my common\n"})
    new = starter_bundle(tmp_path / "new", "1.4.0", _common="common 2", post="post 2", tool="tool 2")
    _, report = started(new, data)
    assert read(data / "workspace/scripts/post.py") == "# post 1\n"
    assert read(data / "workspace/AGENTS.md") == "instructions 1.4.0\n"
    assert not (data / "workspace/scripts/tool.py").exists()  # it may need what the user's _common.py does not have
    assert report["starter_kept"] == ["scripts/_common.py", "scripts/evaluate.py", "scripts/post.py", "scripts/tool.py"]
    _, again = started(new, data)
    assert "starter_kept" not in again
    # The user takes the version's own _common.py back: the next version adds what was held back.
    write_tree(data / "workspace", {"scripts/_common.py": "# common 2\n"})
    _, report = started(starter_bundle(tmp_path / "next", "1.5.0", _common="common 3", post="post 3", tool="tool 3"), data)
    assert read(data / "workspace/scripts/tool.py") == "# tool 3\n"
    assert read(data / "workspace/scripts/post.py") == "# post 3\n"


def test_a_starter_file_that_cannot_be_replaced_is_tried_again(tmp_path, monkeypatch):
    data = tmp_path / "data"
    started(starter_bundle(tmp_path / "old", "1.3.0", _common="common 1"), data)
    new, replace = starter_bundle(tmp_path / "new", "1.4.0", _common="common 2"), os.replace

    def in_use(src, dst):
        if Path(dst).name == "_common.py":
            raise PermissionError("in use")
        replace(src, dst)
    with monkeypatch.context() as patch:
        patch.setattr(oso_launcher.os, "replace", in_use)
        _, report = started(new, data)
    assert "in use" in report["starter_error"] and not report["starter_updated"]
    assert read(data / "workspace/scripts/_common.py") == "# common 1\n"
    assert not list((data / "workspace/scripts").glob("*" + oso_launcher.STAGED_SUFFIX))
    _, report = started(new, data)
    assert "scripts/_common.py" in report["starter_updated"] and not report["starter_error"]


#: workspace/requirements.txt of v1.2.0. The data folders of 1.0.0 to 1.2.0 have no record of what was copied into them.
V1_2_0_REQUIREMENTS = """# Pinned by os-optics-agent versions.lock.json (C9); CI checks that the two agree.
os-optics==0.19.0
os-optics-kit==0.10.0
"""


def test_starter_files_of_a_release_without_a_record_are_recognised(tmp_path):
    data = tmp_path / "data"
    new = make_bundle(tmp_path / "new", "1.3.0", plugin="new", extra_data={"workspace/requirements.txt": "new\n"})
    write_tree(data / "workspace", {"AGENTS.md": "instructions of a user\n"})
    (data / "workspace/requirements.txt").write_bytes(V1_2_0_REQUIREMENTS.encode())  # LF on every system, as shipped
    _, report = started(new, data)
    assert report["starter_updated"] == ["requirements.txt"] and "AGENTS.md" in report["starter_kept"]
    assert read(data / "workspace/requirements.txt") == "new\n"


def test_an_import_from_a_bare_data_folder_knows_its_untouched_starter_files(new_bundle, tmp_path):
    """A folder used as OSO_DATA_DIR has no SHA256SUMS beside it: its own record tells its starter files from edits."""
    data = tmp_path / "old data"
    started(starter_bundle(tmp_path / "old", "1.3.0", _common="common 1"), data)
    write_tree(data / "workspace", {"AGENTS.md": "my instructions\n"})
    bundle = oso_launcher.Bundle(new_bundle)
    bundle.default_workspace()
    report = oso_launcher.import_user_data(bundle, oso_launcher.import_source_data(data))
    assert "workspace/scripts/evaluate.py" in report["old_defaults_kept"]
    assert "workspace/AGENTS.md" in report["conflicts"] and "workspace/scripts/evaluate.py" not in report["conflicts"]


@pytest.mark.parametrize("cut", ["opensci/catalog/release.json", "workspace/scripts/evaluate.py"])
def test_a_first_start_that_fills_the_disk_is_completed_by_the_next(tmp_path, monkeypatch, cut):
    """A half-copied file would count as the user's own and stay so: with a cut catalog the Engine refuses every design
    until the catalog is downloaded again."""
    root, data = tmp_path / "program", tmp_path / "数据"
    make_bundle(root, "1.4.0", plugin="1.4.0", extra_data={"data/opensci/catalog/release.json": "the whole catalog\n",
                                                           "workspace/scripts/evaluate.py": "# evaluate\n"})
    real_copy = shutil.copyfile

    def full_disk(src, dst, **kwargs):
        if Path(src) != root / ("data" if cut.startswith("opensci") else "") / cut:
            return real_copy(src, dst, **kwargs)
        Path(dst).write_bytes(Path(src).read_bytes()[:5])
        raise OSError(errno.ENOSPC, "No space left on device", str(dst))

    monkeypatch.setattr(shutil, "_winapi", None, raising=False)  # copy2 on Windows: through copyfile, as elsewhere
    monkeypatch.setattr(shutil, "copyfile", full_disk)
    with pytest.raises(OSError):
        started(root, data)
    assert not (data / cut).exists()
    monkeypatch.setattr(shutil, "copyfile", real_copy)
    started(root, data)
    assert read(data / "opensci/catalog/release.json") == "the whole catalog\n"
    assert read(data / "workspace/scripts/evaluate.py") == "# evaluate\n"
    assert read(data / "workspace/AGENTS.md") == "instructions 1.4.0\n"
    assert not list(data.rglob("*.new-oso"))


def test_a_first_copy_waits_for_a_virus_scanner_and_a_full_disk_leaves_no_probe(tmp_path, monkeypatch):
    """Windows refuses to rename a folder while another program reads a file in it."""
    replace, refused = os.replace, []

    def scanned(src, dst):
        if Path(dst).name == "workspace" and len(refused) < 2:
            refused.append(dst)
            raise PermissionError(errno.EACCES, "Access is denied", str(src))
        return replace(src, dst)

    root, data = tmp_path / "program", tmp_path / "data"
    make_bundle(root, "1.4.0", plugin="1.4.0")
    monkeypatch.setattr(oso_launcher.time, "sleep", lambda _s: None)
    monkeypatch.setattr(oso_launcher.os, "replace", scanned)
    bundle, _report = started(root, data)
    assert len(refused) == 2 and read(data / "workspace/AGENTS.md") == "instructions 1.4.0\n"

    def full_disk(self, content):
        self.touch()
        raise OSError(errno.ENOSPC, "No space left on device", str(self))

    monkeypatch.setattr(Path, "write_bytes", full_disk)
    with pytest.raises(oso_launcher.LaunchError) as caught:
        oso_launcher.check_data_folder(bundle)
    assert caught.value.code == "DATA_FOLDER" and not list(data.rglob(".probe-*"))


def test_files_that_lost_their_text_in_a_power_loss_are_set_aside_and_named_once(tmp_path, capsys):
    """After a power loss a file written shortly before can keep its name and size and read as NUL bytes, or be empty.
    The runtime does not start on such settings; every script fails on such a scripts/_common.py."""
    root, data = starter_bundle(tmp_path / "program", "1.4.0", _common="common"), tmp_path / "数据"
    started(root, data)
    blank = {"dsh/.credentials.yaml": b"\0" * 40, "dsh/profiles/web/cordis.patch.yml": b"",
             "dsh/storages/workspace.json": b"", "oso/designs/bindings.json": b"\0" * 9,
             "workspace/scripts/_common.py": b"", "workspace/AGENTS.md": b"\0" * 20}
    for rel, content in blank.items():
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_bytes(content)
    (data / "dsh/.env").write_bytes(b"")  # the user may have emptied it
    (data / "workspace/scripts/evaluate.py").write_text("# mine\n", encoding="utf-8")
    bundle, report = started(root, data)
    lost = report["lost_files"]
    assert sorted(lost["paths"]) == sorted(blank)
    assert {rel: (lost["backup"] / rel).read_bytes() for rel in blank} == blank
    assert read(data / "dsh/profiles/web/cordis.patch.yml") == "[]\n"
    assert read(data / "workspace/scripts/_common.py") == "# common\n"
    assert read(data / "workspace/AGENTS.md") == "instructions 1.4.0\n"
    assert read(data / "dsh/.env") == "" and read(data / "workspace/scripts/evaluate.py") == "# mine\n"
    assert not any((data / rel).exists() for rel in blank if rel.startswith(("dsh/.c", "dsh/s", "oso/")))
    oso_launcher.announce_data(bundle, report)
    said = capsys.readouterr().out
    assert "scripts/_common.py" in said and "dsh/.credentials.yaml" in said and str(lost["backup"]) in said
    assert started(root, data)[1]["lost_files"] == {}


def test_an_instruction_file_the_user_emptied_stays_empty(tmp_path):
    root, data = starter_bundle(tmp_path / "program", "1.4.0", _common="common"), tmp_path / "data"
    started(root, data)
    (data / "workspace/AGENTS.md").write_bytes(b"")
    assert started(root, data)[1]["lost_files"] == {} and read(data / "workspace/AGENTS.md") == ""


def test_a_file_with_utf_16_text_has_not_lost_it(tmp_path):
    """``>`` and ``>>`` of Windows PowerShell write UTF-16, half of it NUL bytes: the user's text, not a damaged file."""
    root, data = starter_bundle(tmp_path / "program", "1.4.0", _common="common"), tmp_path / "data"
    started(root, data)
    texts = {data / "workspace/AGENTS.md": b"instructions 1.4.0\n" + "Use mm a一\r\n".encode("utf-16-le"),
             data / "oso/lan-model-hosts.txt": "10.0.0.5\r\n".encode("utf-16")}
    for path, content in texts.items():
        path.write_bytes(content)
    assert started(root, data)[1]["lost_files"] == {} and {path: path.read_bytes() for path in texts} == texts


def test_a_damaged_starter_file_that_cannot_be_replaced_stays_and_leaves_no_copy_beside_it(tmp_path, monkeypatch):
    root, data = starter_bundle(tmp_path / "program", "1.4.0", _common="common"), tmp_path / "data"
    started(root, data)
    common = data / "workspace/scripts/_common.py"
    common.write_bytes(b"")
    before = sorted(path.name for path in common.parent.iterdir())

    def in_use(source, target, real=os.replace):
        if Path(target) == common:
            raise PermissionError(13, "in use")
        return real(source, target)

    monkeypatch.setattr(oso_launcher.os, "replace", in_use)
    assert started(root, data)[1]["lost_files"] == {}
    assert sorted(path.name for path in common.parent.iterdir()) == before and common.read_bytes() == b""
    monkeypatch.undo()
    assert started(root, data)[1]["lost_files"]["paths"] == ["workspace/scripts/_common.py"]
    assert read(common) == "# common\n"


def test_files_that_lost_their_text_stay_while_a_workbench_uses_the_folder(tmp_path, monkeypatch):
    root, data = starter_bundle(tmp_path / "program", "1.4.0", _common="common"), tmp_path / "data"
    started(root, data)
    (data / "dsh/.credentials.yaml").write_bytes(b"\0" * 9)
    monkeypatch.setattr(oso_launcher, "data_in_use", lambda *_: True)
    assert started(root, data)[1]["lost_files"] == {}
    assert (data / "dsh/.credentials.yaml").read_bytes() == b"\0" * 9


@pytest.mark.parametrize("rel", ["package.json", "node_modules/@os-optics/dsh-plugin-os-optics/index-1.4.0.js"])
@pytest.mark.parametrize("content", [b"", b"\0" * 5000])
def test_runtime_files_that_lost_their_text_are_copied_again(tmp_path, rel, content):
    root, data = starter_bundle(tmp_path / "program", "1.4.0", _common="common"), tmp_path / "data"
    started(root, data)
    path = data / "dsh/profiles/web" / rel
    path.write_bytes(content)
    assert started(root, data)[1]["refreshed"]
    assert path.read_bytes() == (root / "data/dsh/profiles/web" / rel).read_bytes()
    assert not started(root, data)[1].get("refreshed")
