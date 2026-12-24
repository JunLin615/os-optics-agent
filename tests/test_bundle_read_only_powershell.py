"""Read-only PowerShell on Windows (os-optics-harness#51). PowerShell writes its script-policy probe to temp at startup;
the runtime's read-only sandbox refused that, so it started in ConstrainedLanguage: the executor's UTF-8 preamble
failed, and cmdlets printed in the console's code page. The build changes the packaged sandbox runner (the
dsh-sandbox-windows-acl edits of packaging/identity/overlay.json, packaging/runtime/oso-probe-dir.js). Here the
overlay's edits are applied to the pinned package and the real runner is run."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()
EDITS = json.loads((REPO / LOCK["identity"]["overlay"]).read_text(encoding="utf-8"))["edits"]
SCOPE = Path("node_modules", "@deepseek-ai")
RUNNER = SCOPE / "dsh-sandbox-windows-acl" / "lib" / "runner.js"
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
PWSH = Path(os.environ.get("ProgramFiles", r"C:\Program Files"), "PowerShell", "7", "pwsh.exe")
MODE = "$ExecutionContext.SessionState.LanguageMode"


def test_an_edit_puts_its_files_beside_the_changed_file(tmp_path):
    target = tmp_path / "lib" / "a.js"
    target.parent.mkdir()
    target.write_text("one", encoding="utf-8")
    edit = {"file": "lib/a.js", "sha256_before": oso_bundle.sha256_file(target), "replace": [["one", "two"]],
            "beside": ["packaging/runtime/oso-probe-dir.js"]}
    oso_bundle.overlay_edits(tmp_path, [edit])
    assert target.read_text(encoding="utf-8") == "two"
    assert (target.parent / "oso-probe-dir.js").read_bytes() == \
        (REPO / "packaging" / "runtime" / "oso-probe-dir.js").read_bytes()
    with pytest.raises(oso_bundle.BuildError, match="not the file"):  # another runtime
        oso_bundle.overlay_edits(tmp_path, [edit])


class Sandbox:
    """The installed runtime, a workspace with a Chinese name and a temp."""

    def __init__(self, node: str, app: Path, published: Path, root: Path) -> None:
        self.node, self.app, self.published = node, app, published
        self.workspace, self.temp = root / "工作区", root / "temp"
        self.workspace.mkdir()
        self.temp.mkdir()
        (self.workspace / "说明.txt").write_text("x", encoding="utf-8")
        executor = (app / SCOPE / "dsh-pwsh-local" / "lib" / "index.js").read_text(encoding="utf-8")
        self.preamble = re.search(r'const ENCODING_PREAMBLE = "([^"\\]+)";', executor).group(1)

    def run(self, argv, *, mode="read-only", published=False):
        # no PSModulePath: from PowerShell 7 it names 7's modules, which 5.1 cannot load
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("TEMP", "TMP", "PSMODULEPATH")}
        done = subprocess.run(
            [self.node, str(self.published if published else self.app / RUNNER), "--workspace", str(self.workspace),
             "--temp", str(self.temp), "--mode", mode, "--", *map(str, argv)],
            cwd=self.workspace, env={**env, "TEMP": str(self.temp), "TMP": str(self.temp)},
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        print(json.dumps([str(argv[-1])[-300:], mode, published, done.returncode, done.stdout, done.stderr]))
        return done

    def shell(self, command, program=POWERSHELL, **options):
        """As dsh-pwsh-local starts a command."""
        return self.run([program, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", self.preamble + command],
                        **options)

    def probe_folders(self):
        return [p.name for p in self.temp.iterdir() if p.name != "dsh-acl-locks"]


def install(packages: dict, roots: list[str], app: Path) -> None:
    """The packages ``roots`` and what they need on win-x64, as the app lockfile pins them. No package lies in
    another's node_modules. (All of the runtime is some 400 packages; npm took over 10 minutes on a hosted runner.)"""
    todo, seen = list(roots), set()
    while todo:
        name = todo.pop()
        entry = packages[f"node_modules/{name}"]
        if name in seen or "win32" not in entry.get("os", ["win32"]) or "x64" not in entry.get("cpu", ["x64"]):
            continue
        seen.add(name)
        for kind in ("dependencies", "optionalDependencies", "peerDependencies"):
            todo += entry.get(kind, {})
        with urllib.request.urlopen(entry["resolved"], timeout=60) as response:
            data = response.read()
        assert "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode() == entry["integrity"], name
        folder = app / "node_modules" / name
        folder.parent.mkdir(parents=True, exist_ok=True)
        archive = app / "package.tgz"
        archive.write_bytes(data)
        oso_bundle.extract_single_root(archive, folder)


@pytest.fixture(scope="module")
def runtime(tmp_path_factory):
    """(node, app, published runner): the bundle's Node.js, the sandbox and the PowerShell executor of its runtime with
    the overlay's edits, and the runner before them."""
    if sys.platform != "win32":
        pytest.skip("Windows only")
    app = tmp_path_factory.mktemp("app")
    node, archive = LOCK["node"], LOCK["node"]["archives"]["win-x64"]
    path = oso_bundle.fetch(node["url"].format(version=node["version"], archive=archive), node["sha256"]["win-x64"],
                            app, archive)
    with zipfile.ZipFile(path) as zf:
        exe = zf.extract(f"{archive.removesuffix('.zip')}/node.exe", app)
    packages = json.loads((REPO / LOCK["dsh"]["lockfile"]).read_text(encoding="utf-8"))["packages"]
    install(packages, ["@deepseek-ai/dsh-sandbox-windows-acl", "@deepseek-ai/dsh-pwsh-local"], app)
    package = app / RUNNER.parents[1]
    shutil.copytree(package, package.with_name("published"))
    oso_bundle.overlay_edits(app, [edit for edit in EDITS if "dsh-sandbox-windows-acl" in edit["file"]])
    return exe, app, package.with_name("published") / "lib" / "runner.js"


@pytest.fixture
def sandbox(runtime, tmp_path):
    return Sandbox(*runtime, tmp_path)


@pytest.mark.parametrize("program", [POWERSHELL, PWSH], ids=["5.1", "7"])
def test_read_only_powershell_keeps_its_language_and_utf8_output(sandbox, program):
    if not program.is_file():
        pytest.skip(f"no {program}")
    before = sandbox.shell(MODE, program, published=True)
    # when this changes, the runtime no longer needs the edits
    assert before.stdout.strip().splitlines()[0] == "ConstrainedLanguage"
    done = sandbox.shell(f"{MODE}; (Get-ChildItem -Name); $env:TEMP; $env:TMP; @(Get-ChildItem env:OSO_AMBIENT*).Count",
                         program)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.split() == ["FullLanguage", "说明.txt", str(sandbox.temp), str(sandbox.temp), "0"]
    assert sandbox.probe_folders() == []  # the folder goes with the command


def test_read_only_powershell_gains_only_new_files_in_the_probe_folder(sandbox):
    places = {"workspace": "$PWD", "temp": "$env:TEMP", "probe": "$probe"}
    done = sandbox.shell("$probe = (Get-ChildItem $env:TEMP -Filter dsh-ps-*).FullName; " + "; ".join(
        f"try {{ [IO.File]::WriteAllText((Join-Path {where} new.txt), 'y'); '{name} file written' }} "
        f"catch {{ '{name} file refused' }}; "
        f"try {{ [void][IO.Directory]::CreateDirectory((Join-Path {where} sub)); '{name} folder written' }} "
        f"catch {{ '{name} folder refused' }}" for name, where in places.items())
        + "; try { [IO.File]::WriteAllText((Join-Path $PWD 说明.txt), 'y'); 'old written' } catch { 'old refused' }")
    assert done.stdout.strip().splitlines() == [
        "workspace file refused", "workspace folder refused", "temp file refused", "temp folder refused",
        "probe file written", "probe folder refused", "old refused"]
    assert [p.name for p in sandbox.workspace.iterdir()] == ["说明.txt"]
    assert (sandbox.workspace / "说明.txt").read_text(encoding="utf-8") == "x"
    assert sandbox.probe_folders() == []


def test_programs_of_a_read_only_powershell_keep_the_ambient_temp(sandbox):
    # in a temp that takes files but no folders, mkdtemp would look for a free name without end
    done = sandbox.shell(f"& '{sys.executable}' -c 'import tempfile; tempfile.mkdtemp()'; exit $LASTEXITCODE")
    assert done.returncode == 1 and "No usable temporary directory" in done.stderr


def test_other_commands_are_as_before(sandbox):
    assert sandbox.run([os.environ["ComSpec"], "/d", "/c", "echo %TEMP%"]).stdout.strip() == str(sandbox.temp)
    done = sandbox.shell(f"Set-Content -Path made.txt -Value y; {MODE}", mode="workspace-write")
    assert done.stdout.strip() == "FullLanguage", done.stderr
    assert (sandbox.workspace / "made.txt").is_file()
