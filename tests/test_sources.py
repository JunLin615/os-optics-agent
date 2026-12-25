"""tools/oso_sources.py: one selection of sibling sources, read by every later step, that says truthfully what was used
and never turns into a published package. Building and installing need the network and are run by hand (docs/install.md);
here the wheel build is replaced."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402
import oso_mains  # noqa: E402
import oso_sources  # noqa: E402


def run_git(folder: Path, *args) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                           *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repos(tmp_path, monkeypatch) -> dict[str, Path]:
    """A small repository for each component, taken for the real ones; this repository's stand-in included."""
    found = {}
    for name in (*oso_mains.COMPONENTS, "os-optics-agent"):
        folder = found[name] = tmp_path / "repos" / name
        folder.mkdir(parents=True)
        run_git(folder, "init", "-q", "-b", "main")
        path = folder / oso_sources.VERSION_FILES.get(name, "README.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('__version__ = "1.2.0"\n', encoding="utf-8", newline="\n")
        run_git(folder, "add", ".")
        run_git(folder, "commit", "-qm", "one")
    monkeypatch.setattr(oso_sources, "repository", lambda name: str(found[name]))
    real = oso_sources.select_one
    agent = str(REPO)
    monkeypatch.setattr(oso_sources, "select_one", lambda name, where: real(
        name, str(found[name]) if where == agent else where))
    return found


def call(*args) -> int:
    return oso_sources.main([str(a) for a in args])


def selection(tmp_path: Path, *choices) -> tuple[Path, dict]:
    path = tmp_path / f"selection-{len(list(tmp_path.glob('selection-*')))}.json"
    assert call("select", "--out", path, *choices) == 0
    return path, json.loads(path.read_text(encoding="utf-8"))


def test_main_is_resolved_once_and_edits_of_a_checkout_are_named(tmp_path, repos):
    engine, kit = repos["os-optics"], repos["os-optics-kit"]
    path, document = selection(tmp_path)
    assert set(document["commits"]) == set(oso_mains.COMPONENTS)
    assert document["agent"]["commit"] == run_git(repos["os-optics-agent"], "rev-parse", "HEAD")
    first = run_git(engine, "rev-parse", "HEAD")
    run_git(engine, "commit", "-q", "--allow-empty", "-m", "two")
    assert oso_sources.read_selection(path)["commits"]["os-optics"]["commit"] == first  # the moved main changes nothing

    (kit / "new.txt").write_text("local\n", encoding="utf-8")
    status = run_git(kit, "status", "--porcelain")
    path, document = selection(tmp_path, "engine", f"kit={kit}")
    entry = document["commits"]["os-optics-kit"]
    assert (entry["from"], entry["local_edits"]) == ("checkout", ["new.txt"])
    assert entry["tree"] != run_git(kit, "rev-parse", "HEAD^{tree}") and run_git(kit, "status", "--porcelain") == status

    assert call("export", "--sources", path, "--dest", tmp_path / "files", "kit") == 0
    assert (tmp_path / "files" / "os-optics-kit" / "new.txt").read_text(encoding="utf-8") == "local\n"
    # what was selected is what is used: a checkout edited again is refused
    (kit / "new.txt").write_text("again\n", encoding="utf-8")
    assert call("export", "--sources", path, "--dest", tmp_path / "later", "kit") == 2


def git_gives(checkout: Path) -> str:
    """The tree of a commit of everything in ``checkout``, made there by git itself."""
    run_git(checkout, "add", "--all")
    return run_git(checkout, "write-tree")


def test_the_tree_holds_a_link_and_a_file_staged_against_gitignore(tmp_path, repos):
    kit = repos["os-optics-kit"]
    (kit / ".gitignore").write_text("*.dat\n", encoding="utf-8")
    (kit / "a.dat").write_text("staged\n", encoding="utf-8")
    (kit / "ignored.dat").write_text("not staged\n", encoding="utf-8")
    try:
        (kit / "link").symlink_to("a.dat")
    except OSError:  # Windows without the right to make links: git writes the target into a file and keeps the mode
        run_git(kit, "config", "core.symlinks", "false")
        (kit / "link").write_bytes(b"a.dat")
        run_git(kit, "update-index", "--add", "--cacheinfo", f"120000,{run_git(kit, 'hash-object', '-w', 'link')},link")
    run_git(kit, "add", "-f", "a.dat", ".gitignore")
    run_git(kit, "add", "link")
    _, document = selection(tmp_path, f"kit={kit}")
    entry = document["commits"]["os-optics-kit"]
    assert entry["local_edits"] == [".gitignore", "a.dat", "link"] and entry["tree"] == run_git(kit, "write-tree")
    assert "120000 blob" in run_git(kit, "ls-tree", entry["tree"], "link")


@pytest.mark.parametrize("where", ["global", "repository"])
@pytest.mark.parametrize("attributes", ["", "*.txt text eol=lf\n*.cmd text eol=crlf\n*.bin binary\n"])
def test_the_tree_is_the_one_the_checkouts_own_git_settings_give(tmp_path, repos, monkeypatch, where, attributes):
    """What Git for Windows sets, in any of its files: work files with CRLF, no file modes, links as plain files. The
    recorded tree, the files listed as edited and the exported bytes follow them, and a clean checkout stays clean."""
    kit = repos["os-optics-kit"]
    (kit / ".gitattributes").write_bytes(attributes.encode())
    for name in ("a.txt", "b.py", "run.cmd"):
        (kit / name).write_bytes(b"one\ntwo\n")
    (kit / "raw.bin").write_bytes(b"\0a\r\nb\n")
    target = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=kit, input=b"a.txt", capture_output=True,
                            check=True).stdout.decode().strip()
    run_git(kit, "add", ".")
    run_git(kit, "update-index", "--add", "--cacheinfo", f"120000,{target},link")
    run_git(kit, "commit", "-qm", "files")

    config = tmp_path / "gitconfig"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    scope = ["--file", config] if where == "global" else ["--local"]
    for key, value in {"autocrlf": "true", "safecrlf": "true", "symlinks": "false", "filemode": "false"}.items():
        if where == "global" and key in ("symlinks", "filemode"):  # `git init` wrote filemode into the repository
            subprocess.run(["git", "config", "--unset", f"core.{key}"], cwd=kit)
        run_git(kit, "config", *scope, f"core.{key}", value)
    for path in [p for p in kit.iterdir() if p.name != ".git" and p.is_file() or p.is_symlink()]:
        path.unlink()
    run_git(kit, "checkout", "-q", "-f", "HEAD")
    assert (kit / "b.py").read_bytes() == b"one\r\ntwo\r\n" and not (kit / "link").is_symlink()
    (kit / "b.py").chmod(0o755)
    clean = run_git(kit, "rev-parse", "HEAD^{tree}")
    _, document = selection(tmp_path, f"kit={kit}")
    entry = document["commits"]["os-optics-kit"]
    assert "local_edits" not in entry and entry["tree"] == clean

    (kit / "b.py").write_bytes(b"one\r\nthree\r\n")
    (kit / "new.txt").write_bytes(b"new\r\n")
    path, document = selection(tmp_path, f"kit={kit}")
    entry = document["commits"]["os-optics-kit"]
    assert entry["local_edits"] == ["b.py", "new.txt"]
    assert call("export", "--sources", path, "--dest", tmp_path / "files") == 0
    files = tmp_path / "files" / "os-optics-kit"
    assert (files / "b.py").read_bytes() == b"one\nthree\n" and (files / "new.txt").read_bytes() == b"new\n"
    assert (files / "a.txt").read_bytes() == b"one\ntwo\n" and (files / "raw.bin").read_bytes() == b"\0a\r\nb\n"
    assert run_git(kit, "diff", "--cached", "--name-only") == ""  # the checkout was only read
    run_git(kit, "config", "core.safecrlf", "false")
    assert entry["tree"] == git_gives(kit)


def test_an_edit_of_the_same_size_right_after_a_commit_is_seen(tmp_path, repos):
    """The file keeps its size and, to the second, its time: git sees such an edit by the time of the index alone."""
    kit, moment = repos["os-optics-kit"], (1_700_000_000, 1_700_000_000)
    run_git(kit, "config", "core.trustctime", "false")  # a test cannot set that time
    (kit / "a.txt").write_bytes(b"one\n")
    os.utime(kit / "a.txt", moment)
    run_git(kit, "add", "a.txt")
    run_git(kit, "commit", "-qm", "file")
    (kit / "a.txt").write_bytes(b"two\n")
    for path in (kit / "a.txt", kit / ".git" / "index"):
        os.utime(path, moment)
    _, document = selection(tmp_path, f"kit={kit}")
    entry = document["commits"]["os-optics-kit"]
    assert entry.get("local_edits") == ["a.txt"] and entry["tree"] == git_gives(kit)


def test_bare_commits_are_a_selection(tmp_path, repos):
    engine = repos["os-optics"]
    path = tmp_path / "bare.json"
    path.write_text(json.dumps({"commits": {"os-optics": run_git(engine, "rev-parse", "HEAD")}}), encoding="utf-8")
    assert call("export", "--sources", path, "--dest", tmp_path / "files") == 0
    assert (tmp_path / "files" / "os-optics" / oso_sources.VERSION_FILES["os-optics"]).is_file()


@pytest.mark.parametrize("choice", ["engine=v1.2.0", "engine=abc123", "engine=/no/such/folder", "bench=main"])
def test_a_source_that_cannot_be_named_exactly_is_refused(tmp_path, repos, choice, capsys):
    assert call("select", "--out", tmp_path / "s.json", choice) == 2
    assert not (tmp_path / "s.json").exists() and choice.split("=")[0] in capsys.readouterr().err.replace("os-optics", "engine")


@pytest.fixture
def built(tmp_path, repos, monkeypatch):
    """`build` with the wheel build replaced by a file; its lock entries are kept."""
    entries = {}
    monkeypatch.setattr(oso_sources, "build_environment", lambda python, folder: folder)

    def build_git_wheel(lock, name, entry, vpy, work, dest, cache, repo, dev):
        entries[name] = entry
        (dest / entry["wheel"]).write_text(f"{name} {entry['commit']}", encoding="utf-8")
        return {"commit": entry["commit"], "version": entry["version"], "wheel": entry["wheel"],
                "sha256": oso_bundle.sha256_file(dest / entry["wheel"])}
    monkeypatch.setattr(oso_bundle, "build_git_wheel", build_git_wheel)
    return entries


def test_versions_name_the_source_and_only_an_explicit_one_replaces_them(tmp_path, repos, built, capsys):
    engine = repos["os-optics"]
    (engine / "edit.py").write_text("X = 1\n", encoding="utf-8")
    path, document = selection(tmp_path, f"engine={engine}", "kit", "lens")
    assert call("build", "--sources", path, "--out", tmp_path / "w", "--version", "lens=2.0.0rc1") == 0
    builds = json.loads((tmp_path / "w" / "build.json").read_text(encoding="utf-8"))["builds"]
    commits = {name: entry["commit"] for name, entry in document["commits"].items()}
    tree = document["commits"]["os-optics"]["tree"]
    engine_version = f"{oso_bundle.git_local_version('1.2.0', commits['os-optics'])}.d{tree[:7]}"
    assert {name: row["version"] for name, row in builds.items()} == {
        "os-optics": engine_version, "os-optics-kit": oso_bundle.git_local_version("1.2.0", commits["os-optics-kit"]),
        "os-optics-lens": "2.0.0rc1"}
    assert builds["os-optics"]["local_edits"] == ["edit.py"] and builds["os-optics"]["commit"] == commits["os-optics"]
    assert built["os-optics-kit"]["first_party"] == {"os-optics": engine_version}
    assert call("build", "--sources", path, "--out", tmp_path / "x", "--version", "lens=2.0.0-rc.1") == 2
    assert "2.0.0rc1" in capsys.readouterr().err
    assert call("build", "--sources", path, "--out", tmp_path / "y", "lc") == 2  # needed, not selected: never substituted


def test_a_changed_wheel_is_refused(tmp_path, repos, built, capsys):
    path, _ = selection(tmp_path, "engine")
    call("build", "--sources", path, "--out", tmp_path / "w")
    next((tmp_path / "w").glob("*.whl")).write_text("other", encoding="utf-8")
    assert call("env", "--sources", tmp_path / "w" / "build.json", "--venv", tmp_path / "env") == 2
    assert "os-optics" in capsys.readouterr().err and not (tmp_path / "env").exists()


def test_a_python_without_pip_is_named(tmp_path, repos, monkeypatch, capsys):
    path, _ = selection(tmp_path, "kit")
    for name in ("packaging", "pip", "pip._vendor", "pip._vendor.packaging"):
        monkeypatch.setitem(sys.modules, name, None)
    assert call("build", "--sources", path, "--out", tmp_path / "w") == 2
    assert f"{sys.executable} has no pip" in capsys.readouterr().err


def test_an_environment_with_a_published_sibling_is_refused(tmp_path, repos, built, monkeypatch, capsys):
    path, _ = selection(tmp_path, "kit")
    call("build", "--sources", path, "--out", tmp_path / "w")
    installed = {"other": {"os-optics": "1.2.0"}}
    monkeypatch.setattr(oso_sources, "run", lambda argv, capture=False: json.dumps(installed))
    assert call("env", "--sources", tmp_path / "w" / "build.json", "--venv", tmp_path / "env", "--unconstrained") == 2
    assert "os-optics 1.2.0 came from the package index" in capsys.readouterr().err
    probe = subprocess.run([sys.executable, "-c", oso_sources.PROBE, "{}", "pytest", "os-optics-none"],
                           capture_output=True, text=True, check=True)
    assert json.loads(probe.stdout) == {"other": {"pytest": pytest.__version__}}


def test_a_preview_is_no_release_manifest_and_names_only_what_was_chosen(tmp_path, repos, built, capsys):
    lens = repos["os-optics-lens"]
    (lens / "edit").write_text("x", encoding="utf-8")
    path, document = selection(tmp_path, "engine", f"lens={lens}", "harness")
    call("build", "--sources", path, "--out", tmp_path / "w", "engine")
    out = tmp_path / "preview.json"
    harness = document["commits"]["os-optics-harness"]["commit"]
    host = {"commits": {"os-optics-harness": {"commit": harness}}, "plugin": {"name": "p", "path": str(tmp_path)}}
    (tmp_path / "host.json").write_text(json.dumps(host), encoding="utf-8")
    base = ("preview", "--sources", tmp_path / "w" / "build.json", "--out", out, "--target", "linux-x64")
    assert call(*base, "--host-inputs", tmp_path / "host.json") == 0
    text = out.read_text(encoding="utf-8")
    preview = json.loads(text)
    assert preview["preview"] is True and preview["schema"] != "os-optics.release-manifest"
    assert "version" not in preview and "version" in preview["omitted"]
    assert "releases/download" not in text and str(tmp_path / "w") not in text and "path" not in preview["host"]["plugin"]
    assert "os-optics-lens" not in preview["components"]  # selected but not built: no version is made up for it
    assert any("os-optics-lens holds local edits" in item for item in preview["limitations"])
    assert preview["sources"]["os-optics"]["commit"] == document["commits"]["os-optics"]["commit"]
    assert call(*base, "--version", "9.9.9") == 0
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "9.9.9"

    info = {"name": "OSO-9-dev-linux-x64", "version": "9", "target": "linux-x64", "release_grade": False,
            "computed": {}, "agent_commit": document["agent"]["commit"],
            "sources": {"builds": {"os-optics": {"commit": "f" * 40}}, "harness": {"commit": harness}}}
    (tmp_path / "info.json").write_text(json.dumps(info), encoding="utf-8")
    assert call(*base, "--build-info", tmp_path / "info.json") == 2
    assert "other commits of os-optics " in capsys.readouterr().err
    host["commits"]["os-optics-harness"]["local_edits"] = ["a.ts"]
    (tmp_path / "host.json").write_text(json.dumps(host), encoding="utf-8")
    assert call(*base, "--host-inputs", tmp_path / "host.json") == 2
    assert "another state of os-optics-harness" in capsys.readouterr().err

    # the same commit and the same edited files, but other contents; and a bundle built without the edits
    (repos["os-optics-harness"] / "a.ts").write_text("one", encoding="utf-8")
    path, document = selection(tmp_path, "engine", f"harness={repos['os-optics-harness']}")
    base = ("preview", "--sources", path, "--out", out)
    entry = host["commits"]["os-optics-harness"] = document["commits"]["os-optics-harness"]
    for tree, code in ((entry["tree"], 0), ("0" * 40, 2)):
        host["commits"]["os-optics-harness"] = entry | {"tree": tree}
        (tmp_path / "host.json").write_text(json.dumps(host), encoding="utf-8")
        assert call(*base, "--host-inputs", tmp_path / "host.json") == code
    info["sources"]["builds"] = {}
    (tmp_path / "info.json").write_text(json.dumps(info), encoding="utf-8")
    capsys.readouterr()
    assert call(*base, "--build-info", tmp_path / "info.json") == 2
    assert "local edits of os-optics-harness" in capsys.readouterr().err


def test_a_note_keeps_earlier_observations_apart(tmp_path, repos):
    path, document = selection(tmp_path, "engine", "kit")
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    log = tmp_path / "log.txt"
    log.write_text("seen\n", encoding="utf-8")
    assert call("note", "--sources", path, "--out", first, "--basis", "ran", "--scenario", "one design") == 2  # no outcome
    assert call("note", "--sources", path, "--out", first, "--basis", "ran", "--scenario", "one design",
                "--outcome", "it ran", "--evidence", log, "--limitation", "one platform") == 0
    run_git(repos["os-optics"], "commit", "-q", "--allow-empty", "-m", "two")
    report = {"schema": oso_mains.REPORT_SCHEMA, "result": "FAIL", "steps": [{"step": "smoke", "ok": False}],
              "agent": {"commit": "a" * 40, "local_edits": []},
              "commits": selection(tmp_path, "engine", "kit")[1]["commits"]}
    (tmp_path / "mains-report.json").write_text(json.dumps(report), encoding="utf-8")
    assert call("note", "--sources", tmp_path / "mains-report.json", "--out", second, "--basis", "reported",
                "--scenario", "mains check", "--prior", first) == 0
    note = json.loads(second.read_text(encoding="utf-8"))
    assert (note["outcome"], note["report"]["steps"]) == ("FAIL", {"smoke": False})
    assert note["revisions"]["os-optics-agent"]["commit"] == "a" * 40
    [prior] = note["prior"]
    assert prior["outcome"] == "it ran" and prior["basis"] == "ran"
    assert prior["moved_since"]["os-optics"] == {"then": document["commits"]["os-optics"]["commit"],
                                                 "now": report["commits"]["os-optics"]["commit"]}
    assert "os-optics-kit" not in prior["moved_since"]
    assert all(set(entry) == {"repo", "commit"} for entry in note["revisions"].values())

    # local edits on the same commit are another source
    engine, third = repos["os-optics"], tmp_path / "third.json"
    (engine / "edit.py").write_text("X = 1\n", encoding="utf-8")
    path, document = selection(tmp_path, f"engine={engine}")
    assert call("note", "--sources", path, "--out", third, "--basis", "ran", "--scenario", "s", "--outcome", "o",
                "--prior", second) == 0
    moved = json.loads(third.read_text(encoding="utf-8"))["prior"][0]["moved_since"]["os-optics"]
    assert moved["now"].startswith(moved["then"]) and document["commits"]["os-optics"]["tree"] in moved["now"]


def test_private_files_stay_out_of_the_repository(tmp_path, repos, capsys):
    target = REPO / "selection-test.json"
    assert call("select", "--out", target, "engine") == 2
    assert not target.exists() and "private" in capsys.readouterr().err
