"""The Windows bundle's ``bin\\<tool>.exe`` (os-optics-agent#34): the tools get the arguments they are called with, and can
be started by name, without cmd.exe.

Built with the real BundleBuilder.wrappers in a folder named like "OS Optics 光学 (1)", around small stand-in tools that
write down what reached them. On Windows the .exe files start as a user, PowerShell or a Python script starts them; the
Python beside them is this Python under the bundle's folder names (its program files and a pyvenv.cfg), and the launcher
is this Python's pip's, the file the bundle takes from its own pip. Elsewhere this Python runs the .exe files itself, as
the launcher would: they are zip archives with a launcher in front."""
from __future__ import annotations

import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

WINDOWS = sys.platform == "win32"
windows_only = pytest.mark.skipif(not WINDOWS, reason="starts the .exe files, which only Windows runs")
FOLDER = "OS Optics 光学 (1)"

#: A stand-in tool: records what reached it in $ECHO_OUT, then does what its first argument says.
STAND_IN = r'''
import json, os, sys

def record():
    with open(os.environ["ECHO_OUT"], "w", encoding="utf-8") as handle:
        json.dump({"argv": sys.argv[1:], "argv0": sys.argv[0], "path": sys.path, "env": dict(os.environ),
                   "flags": [sys.flags.no_user_site, sys.flags.safe_path, sys.flags.utf8_mode],
                   "module": __spec__.name, "pid": os.getpid(), "executable": sys.executable}, handle)

def main():
    record()
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "exit":
        os._exit(int(sys.argv[2]))
    if mode == "pipe":
        sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1])
        sys.stderr.write("on stderr")
        return 4
    if mode == "leave":  # a process that writes its file seconds after this one has ended
        import subprocess
        subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(5); open(sys.argv[1], 'w').close()",
                          os.environ["ECHO_OUT"] + ".left"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    if mode == "worker":
        import multiprocessing
        from os_optics_kit import work
        with multiprocessing.get_context("spawn").Pool(1) as pool:
            print(json.dumps(pool.apply(work.seen)))
    if mode == "wait":
        import signal, time
        def stop(*_):
            print("stopped in order", flush=True)
            raise SystemExit(7)
        if len(sys.argv) > 2:
            signal.signal(signal.SIGBREAK, stop)
        print("ready", flush=True)
        end = time.monotonic() + 60
        while time.monotonic() < end:
            time.sleep(0.1)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
'''
WORK = "import os, sys\n\ndef seen():\n    return [sys.path, os.environ.get('MPLBACKEND'), sys.modules['__main__'].__name__]\n"


def pip_launcher() -> bytes:
    import pip  # noqa: PLC0415
    return (Path(pip.__file__).parents[1] / oso_bundle.TOOL_EXE_STUB).read_bytes()


def bundle(root: Path, *, live: bool = True) -> Path:
    """A Windows bundle's bin/ and runtime/python, with stand-ins for the tools."""
    python = root / "runtime" / "python"
    site = python / "Lib" / "site-packages"
    stub = site / oso_bundle.TOOL_EXE_STUB
    stub.parent.mkdir(parents=True)
    stub.write_bytes(pip_launcher() if WINDOWS else b"MZ stand-in")
    for module in (*oso_bundle.TOOLS.values(), *(["os_optics_kit/live"] if live else [])):
        (site / module).mkdir()
        (site / module / "__init__.py").write_text("", encoding="utf-8")
        name = "auto.py" if module.endswith("live") else "__main__.py"
        (site / module / name).write_text(STAND_IN, encoding="utf-8")
    (site / "os_optics_kit" / "work.py").write_text(WORK, encoding="utf-8")
    if WINDOWS:
        base = Path(sys.base_prefix)
        for path in (base / "python.exe", *base.glob("*.dll")):
            shutil.copy2(path, python / path.name)
        (python / "pyvenv.cfg").write_text(f"home = {base}\ninclude-system-site-packages = false\n", encoding="utf-8")
        # a Python with a pyvenv.cfg looks for its packages one folder up
        (python.parent / "Lib" / "site-packages").mkdir(parents=True)
        (python.parent / "Lib" / "site-packages" / "bundle.pth").write_text("..\\..\\python\\Lib\\site-packages\n",
                                                                           encoding="utf-8")
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.computed = root, True, {}
    builder.wrappers()
    assert builder.computed["tool_exe_stub"]["path"] == f"runtime/python/Lib/site-packages/{oso_bundle.TOOL_EXE_STUB}"
    return root


@pytest.fixture
def root(tmp_path):
    return bundle(tmp_path / FOLDER)


@pytest.fixture
def cwd(tmp_path):
    folder = tmp_path / "a design"
    folder.mkdir()
    return folder


@pytest.fixture
def environ(tmp_path):
    """The caller's environment: nothing of Python or OS Optics set."""
    kept = {name: value for name, value in os.environ.items()
            if not name.upper().startswith(("PYTHON", "OS_OPTICS", "OPENSCI", "MPL", "OPENBLAS", "COV"))}
    return {**kept, "ECHO_OUT": str(tmp_path / "echo.json")}


def command(root: Path, name: str, *args: str, suffix: str = ".exe") -> list[str]:
    exe = str(root / "bin" / (name + suffix))
    return [exe, *args] if WINDOWS else [sys.executable, "-X", "utf8", "-s", "-P", exe, *args]


def start(root: Path, name: str, *args: str, env: dict, cwd: Path, **options) -> subprocess.CompletedProcess:
    if not WINDOWS:  # this Python has the real tools too: the bundle's come first
        env = {**env, "PYTHONPATH": os.pathsep.join(
            [str(root / "runtime" / "python" / "Lib" / "site-packages"), *filter(None, [env.get("PYTHONPATH")])])}
    return subprocess.run(command(root, name, *args), env=env, cwd=cwd, capture_output=True, timeout=120, **options)


def echo(env: dict) -> dict:
    return json.loads(Path(env["ECHO_OUT"]).read_text(encoding="utf-8"))


#: The rows of the issue's table and other text that cmd.exe or a careless quoting changes.
ARGUMENTS = ["team", "init", "--text", "line one\nline two\r\nline three", "--tag", "zzz>stray.txt", "--mandate",
             "BFL>=20mm", "a&b", "a|b", "r^2", "<in", "100%USERNAME%", "%PATH%", "!x!",
             '[{"op":"set","path":"/a b","value":5}]', 'say "hi"', "", " ", "a\tb", "C:\\x y\\", "\\\\server\\share\\",
             'back\\"slash', "it's", "`tick`", "$env:X", "中文 光学 é 🔭", "(1)", "--flag=a b", "*.json"]


# ------------------------------------------------------------------------------------------------- everywhere

def test_the_exe_is_the_launcher_the_line_that_names_python_and_the_program(root):
    site = root / "runtime" / "python" / "Lib" / "site-packages"
    stub = (site / oso_bundle.TOOL_EXE_STUB).read_bytes()
    for name, module in oso_bundle.TOOLS.items():
        data = (root / "bin" / f"{name}.exe").read_bytes()
        assert data.startswith(stub + b"#!<launcher_dir>\\..\\runtime\\python\\python.exe -X utf8 -s -P\nPK\x03\x04")
        assert data == oso_bundle.tool_exe(stub, module)
        assert (root / "bin" / f"{name}.cmd").is_file()  # still there for who calls it
        assert str(root).encode() not in data


def test_a_bundled_pip_without_the_launcher_stops_the_build(tmp_path):
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.computed = tmp_path, True, {}
    with pytest.raises(oso_bundle.BuildError, match="t64.exe"):
        builder.wrappers()


@pytest.mark.parametrize("name, module", sorted(oso_bundle.TOOLS.items()))
def test_every_argument_arrives_unchanged(root, cwd, environ, name, module):
    done = start(root, name, *ARGUMENTS, env=environ, cwd=cwd)
    assert done.returncode == 0, done.stderr
    seen = echo(environ)
    assert seen["argv"] == ARGUMENTS
    assert seen["module"] == f"{module}.__main__"
    assert Path(seen["argv0"]).name == "__main__.py"  # as python -m has it
    assert list(cwd.iterdir()) == []  # no "stray.txt", no "20mm"


def test_the_caller_s_python_folders_stay_out_and_the_bundle_s_data_is_used(root, cwd, environ, tmp_path):
    foreign = tmp_path / "other python"
    (foreign / "os_optics_kit").mkdir(parents=True)
    (foreign / "os_optics_kit" / "__main__.py").write_text("raise SystemExit('the wrong kit')", encoding="utf-8")
    env = {**environ, "PYTHONPATH": str(foreign), "MPLBACKEND": "svg", "OS_OPTICS_USER_SKILLS": ""}
    done = start(root, "os-optics-kit", env=env, cwd=cwd)
    assert done.returncode == 0, done.stderr
    seen = echo(env)
    assert str(foreign) not in seen["path"]
    assert not [p for p in seen["path"] if p.lower().endswith(".exe") or p in ("", str(cwd))]
    assert seen["flags"] == [1, True, 1]  # UTF-8 mode, for output sent to a file or a program
    got, data = seen["env"], root / "data"
    assert "PYTHONPATH" not in got and "PYTHONHOME" not in got and got["PYTHONNOUSERSITE"] == "1"
    assert got["MPLBACKEND"] == "svg" and got["OPENBLAS_NUM_THREADS"] == "1"
    assert got["OS_OPTICS_USER_SKILLS"] == str(data / "dsh" / "skills")  # empty counts as not set, as in the .cmd
    assert got["OPENSCI_CATALOG_DIR"] == str(data / "opensci" / "catalog")
    env["OS_OPTICS_DATA"] = str(tmp_path / "data elsewhere")
    assert start(root, "os-optics-kit", env=env, cwd=cwd).returncode == 0
    assert echo(env)["env"]["MPLCONFIGDIR"] == str(tmp_path / "data elsewhere" / "mpl")


def test_the_working_folder_stays_out_whatever_pythonpath_says(root, environ):
    """An empty entry of PYTHONPATH (a stray separator) is the working folder; an agent's lies inside the bundle."""
    work = root / "data" / "workspace"
    work.mkdir(parents=True)
    (work / "os_optics_kit.py").write_text("raise SystemExit('the wrong kit')", encoding="utf-8")
    for foreign in (os.pathsep + str(root / "nowhere"), str(root / "nowhere") + os.pathsep, str(work)):
        env = {**environ, "PYTHONPATH": foreign}
        done = start(root, "os-optics-kit", env=env, cwd=work)
        assert done.returncode == 0, done.stderr
        here = os.path.normcase(work)
        assert not [p for p in echo(env)["path"] if os.path.normcase(os.path.abspath(p)) == here or not p], foreign


def test_the_engine_s_command_line_goes_to_the_live_feed_where_the_launcher_asks(tmp_path, cwd, environ):
    fed, plain = bundle(tmp_path / "fed"), bundle(tmp_path / "plain", live=False)
    asked = {**environ, "OS_OPTICS_KIT_LIVE_AUTO": "1"}
    for root, name, env, module in ((fed, "os-optics", asked, "os_optics_kit.live.auto"),
                                    (fed, "os-optics", environ, "os_optics.__main__"),
                                    (plain, "os-optics", asked, "os_optics.__main__"),
                                    (fed, "os-optics-kit", asked, "os_optics_kit.__main__")):
        done = start(root, name, "project", "run", "a&b.json", env=env, cwd=cwd)
        assert done.returncode == 0, done.stderr
        assert (echo(env)["module"], echo(env)["argv"]) == (module, ["project", "run", "a&b.json"])


def test_exit_codes_and_the_standard_streams_pass_through(root, cwd, environ):
    for code in (0, 3, 130, *([0xC0000005] if WINDOWS else [])):
        signed = code - (1 << 32) if code >> 31 else code
        assert start(root, "os-optics-lens", "exit", str(signed), env=environ, cwd=cwd).returncode == code
    text = bytes(range(256)) * 1000
    done = start(root, "os-optics-kit", "pipe", env=environ, cwd=cwd, input=text)
    assert (done.returncode, done.stdout, done.stderr) == (4, text[::-1], b"on stderr")


def test_worker_processes_start_clean(root, cwd, environ):
    """A spawned worker prepares itself from its parent's main module: it must not run the .exe's program again."""
    done = start(root, "os-optics-kit", "worker", env=environ, cwd=cwd)
    assert done.returncode == 0, done.stderr
    path, backend, main = json.loads(done.stdout)
    assert not [p for p in path if p.lower().endswith(".exe")] and backend == "Agg" and main == "__main__"


# ------------------------------------------------------------------------------------------------- Windows

@windows_only
def test_the_launcher_of_the_bundle_is_for_x64_consoles():
    stub = pip_launcher()
    header = struct.unpack_from("<I", stub, 0x3C)[0]
    assert struct.unpack_from("<H", stub, header + 4)[0] == 0x8664
    assert struct.unpack_from("<H", stub, header + 24 + 68)[0] == 3  # IMAGE_SUBSYSTEM_WINDOWS_CUI


@windows_only
def test_python_starts_the_tools_by_name(root, cwd, environ, monkeypatch):
    monkeypatch.setenv("PATH", str(root / "bin") + os.pathsep + os.environ["PATH"])
    for name in oso_bundle.TOOLS:
        assert Path(shutil.which(name)).suffix.lower() == ".exe"  # before the .cmd in PATHEXT
        done = subprocess.run([name, *ARGUMENTS], env={**environ, "PATH": os.environ["PATH"]}, cwd=cwd,
                              capture_output=True, timeout=120)
        assert done.returncode == 0, done.stderr
        assert echo(environ)["argv"] == ARGUMENTS
    assert list(cwd.iterdir()) == []


@windows_only
def test_powershell_passes_the_issue_s_rows(root, cwd, environ, tmp_path):
    """Windows PowerShell 5.1, the agent's shell. The table's row with double quotes inside is left out: this shell
    removes them for every program it starts."""
    script = tmp_path / "rows.ps1"
    script.write_text("os-optics-kit team init --text \"line one`nline two\" --tag 'zzz>stray.txt' --mandate 'BFL>=20mm' "
                      "--tag 'a&b' --expr 'r^2' -m '100%USERNAME%' '中文 光学' 'a b (1)!'\nexit $LASTEXITCODE\n",
                      encoding="utf-8-sig")
    shell = Path(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    env = {**environ, "PATH": str(root / "bin") + os.pathsep + os.environ["PATH"]}
    done = subprocess.run([str(shell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], env=env,
                          cwd=cwd, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    assert echo(environ)["argv"] == ["team", "init", "--text", "line one\nline two", "--tag", "zzz>stray.txt",
                                     "--mandate", "BFL>=20mm", "--tag", "a&b", "--expr", "r^2", "-m", "100%USERNAME%",
                                     "中文 光学", "a b (1)!"]
    assert list(cwd.iterdir()) == []


@windows_only
@pytest.mark.parametrize("name", sorted(oso_bundle.TOOLS))
def test_the_exe_gives_a_tool_what_the_cmd_gives_it(root, cwd, environ, name):
    env = {**environ, "OS_OPTICS_KIT_LIVE_AUTO": "1", "PYTHONUTF8": "1", "PYTHONPATH": str(cwd)}
    seen = []
    for suffix in (".exe", ".cmd"):
        done = subprocess.run([str(root / "bin" / (name + suffix)), "plain"], env=env, cwd=cwd, capture_output=True,
                              timeout=120)
        assert done.returncode == 0, done.stderr
        one = echo(env)
        one["env"] = {key: os.path.normpath(value) for key, value in one["env"].items()
                      if key.startswith(("PYTHON", "OS_OPTICS", "OPENSCI", "MPL", "OPENBLAS"))}
        one["path"] = [os.path.normcase(os.path.normpath(p)) for p in one["path"]]
        one["executable"], one["argv0"] = (os.path.normcase(os.path.normpath(one[k])) for k in ("executable", "argv0"))
        del one["pid"]
        seen.append(one)
    assert seen[0] == seen[1]
    assert len(seen[0]["env"]) >= 9


@windows_only
@pytest.mark.parametrize("interval, marker, expected", [
    (None, None, "3600"), ("0", None, "0"), ("2340", None, "2340"), ("-1", None, "0"),
    ("4294967296", None, "0"), ('7" & echo surprise > stray.txt & rem "', None, "0"),
    ("90", "lan-only", "0"), ("90", "offline", "0"), ("90", "env", "0"),
])
def test_exe_and_cmd_obey_offline_preferences_even_before_first_launch(root, cwd, environ, tmp_path,
                                                                     interval, marker, expected):
    env = dict(environ)
    if interval is not None:
        env["OPENSCI_CATALOG_CHECK_INTERVAL"] = interval
    if marker == "env":
        env["OSO_LAN_ONLY"] = "1"
    elif marker:
        data = tmp_path / "preferred data (!)"
        (data / "oso").mkdir(parents=True)
        (data / "oso" / marker).touch()
        env["OSO_DATA_DIR"] = str(data)
    for suffix in (".exe", ".cmd"):
        done = subprocess.run([str(root / "bin" / ("os-optics" + suffix))], env=env, cwd=cwd,
                              capture_output=True, timeout=120)
        assert done.returncode == 0, done.stderr
        assert echo(env)["env"]["OPENSCI_CATALOG_CHECK_INTERVAL"] == expected
        assert not (cwd / "stray.txt").exists()


@windows_only
def test_the_cmd_still_clears_another_python_s_home(root, cwd, environ, tmp_path):
    env = {**environ, "PYTHONHOME": str(tmp_path / "Python27")}
    done = subprocess.run([str(root / "bin" / "os-optics-kit.cmd")], env=env, cwd=cwd, capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr


def _waiting(root: Path, *args: str, env: dict, cwd: Path) -> subprocess.Popen:
    proc = subprocess.Popen(command(root, "os-optics-kit", "wait", *args), env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    assert proc.stdout.readline().strip() == b"ready", proc.communicate(timeout=60)
    return proc


@windows_only
def test_ctrl_break_reaches_the_tool_which_ends_in_its_own_time(root, cwd, environ):
    proc = _waiting(root, "stoppable", env=environ, cwd=cwd)
    proc.send_signal(signal.CTRL_BREAK_EVENT)
    out, err = proc.communicate(timeout=30)
    assert (proc.returncode, out.strip()) == (7, b"stopped in order"), err


@windows_only
def test_ending_the_exe_ends_the_tool(root, cwd, environ):
    """What subprocess.run(..., timeout=) does. The tool holds the pipes, so an orphan would hold this call too."""
    proc = _waiting(root, env=environ, cwd=cwd)
    started = time.monotonic()
    proc.kill()
    proc.communicate(timeout=30)
    assert time.monotonic() - started < 20


@windows_only
def test_a_process_the_tool_leaves_running_outlives_the_exe(root, cwd, environ, tmp_path):
    """The launcher ends the tool with itself, not what the tool started to run on (a viewer, an Agent's job)."""
    done = start(root, "os-optics-kit", "leave", env=environ, cwd=cwd)
    assert done.returncode == 0, done.stderr
    left, end = tmp_path / "echo.json.left", time.monotonic() + 60
    while not left.exists() and time.monotonic() < end:
        time.sleep(0.2)
    assert left.exists()


@windows_only
def test_the_real_kit_records_a_request_of_two_lines(tmp_path, cwd, environ):
    root = tmp_path / FOLDER
    bundle(root)
    for module in oso_bundle.TOOLS.values():
        shutil.rmtree(root / "runtime" / "python" / "Lib" / "site-packages" / module)
    (root / "runtime" / "Lib" / "site-packages" / "real.pth").write_text(sysconfig.get_path("purelib") + "\n",
                                                                         encoding="utf-8")
    done = start(root, "os-optics", "--version", env=environ, cwd=cwd)
    assert done.returncode == 0 and b"os-optics" in done.stdout, done.stderr
    done = start(root, "os-optics-kit", "team", "init", "--text", "line one\nline two > 20mm", env=environ, cwd=cwd)
    assert done.returncode == 0, (done.stdout, done.stderr)
    records = [p.read_text(encoding="utf-8", errors="replace") for p in cwd.rglob("*") if p.is_file()]
    assert any("line two > 20mm" in text for text in records), sorted(cwd.rglob("*"))
    assert not (cwd / "20mm").exists()
