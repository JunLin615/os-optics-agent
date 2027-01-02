"""The Harness starts the packaged Kit on Windows the way the bundle's own wrappers do.

A Windows bundle runs the Kit through ``bin\\os-optics-kit.exe`` (tool_exe; tests/test_tool_exe.py) or
``bin\\os-optics-kit.cmd`` (WINDOWS_WRAPPER), which starts ``runtime\\python\\python.exe -X utf8 -s -P -m os_optics_kit`` after
clearing PYTHONHOME and PYTHONPATH. pip's own ``os-optics-kit.exe`` launcher is removed at build time (it embeds absolute
paths). The Harness plugin's host-started review starts the bundle's Python directly in the packaged app (the launcher
sets OS_OPTICS_ROOT): ``resolveKitCommand`` in the plugin's ``src/team-observer.ts``.

Built here with the real BundleBuilder.wrappers and relocatable_scripts (Windows target) in a folder whose name has
spaces, parentheses and Unicode, and the real launcher's path_entries and child_environment: the generated .cmd is
parsed for its Python, flags and environment, and the .exe's program must set the same environment.
With OSO_TEST_HARNESS_PLUGIN naming the Harness plugin package (packages/dsh-plugin-os-optics; precedent:
test_launcher_import_design_mode.py), Node.js loads the plugin's own resolver (type stripping) and must pick exactly
that Python with exactly those flags and that environment, also when a different global ``os-optics-kit.exe`` is on
PATH, and name the packaged Python when it is missing instead of falling back to the global one. Without the plugin
those tests skip, saying so. Nothing is started."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

spec = importlib.util.spec_from_file_location("oso_launcher", REPO / "packaging" / "launcher" / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)

HARNESS_PLUGIN = os.environ.get("OSO_TEST_HARNESS_PLUGIN")
FOLDER = "OS Optics 光学 (1)"
#: The line of the .cmd wrapper that starts the Kit: the bundle's Python, its flags, then the caller's arguments.
START = re.compile(r'^"%OSO_BIN_ROOT%\\(?P<exe>[^"]+)" (?P<flags>.+) %\*$', re.MULTILINE)
DEFAULT = re.compile(r'^if not defined (\w+) set "\1=(.*)"$', re.MULTILINE)
CLEARED = re.compile(r'^set "(\w+)="$', re.MULTILINE)
ALWAYS = re.compile(r'^set "(\w+)=([^%"]+)"$', re.MULTILINE)

RESOLVER_DRIVER = r"""
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const [plugin, input] = process.argv.slice(2)
const m = await import(pathToFileURL(plugin + '/src/team-observer.ts').href)
const { env, base } = JSON.parse(readFileSync(input, 'utf8'))
const resolved = await m.resolveKitCommand({ env, platform: 'win32' })
const kitEnv = 'missing' in resolved ? null : m.kitProcessEnv(base, resolved, 'win32')
process.stdout.write(JSON.stringify({ resolved, kitEnv }))
"""


def windows_bundle(tmp_path: Path) -> Path:
    """The Windows bundle's Kit entry points, as the build makes them: bin/ from BundleBuilder.wrappers, and
    runtime/python with pip's launchers after relocatable_scripts (which removes every non-pip .exe)."""
    root = tmp_path / FOLDER
    root.mkdir()
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.computed = root, True, {}
    stub = root / "runtime" / "python" / "Lib" / "site-packages" / oso_bundle.TOOL_EXE_STUB
    stub.parent.mkdir(parents=True)
    stub.write_bytes(b"MZ stand-in")
    builder.wrappers()
    scripts = root / "runtime" / "python" / "Scripts"
    scripts.mkdir(parents=True)
    (root / "runtime" / "python" / "python.exe").write_bytes(b"MZ stand-in")
    for name in ("os-optics-kit.exe", "os-optics.exe", "os-optics-lens.exe", "pip.exe", "pip3.exe"):
        (scripts / name).write_bytes(b"MZ pip launcher")
    builder.relocatable_scripts()
    return root


def wrapper(root: Path) -> dict:
    """What the generated bin/os-optics-kit.cmd runs: the Python (as a path below ``root``), its flags, the variables
    it clears, sets and defaults (with the data folder as ``data``)."""
    text = (root / "bin" / "os-optics-kit.cmd").read_bytes().decode("utf-8").replace("\r\n", "\n")
    start = START.search(text)
    assert start is not None, text
    data = str(root / "data")

    def expand(value: str) -> str:
        assert value.startswith("%OSO_BIN_DATA%\\") or "%" not in value, value
        if not value.startswith("%OSO_BIN_DATA%\\"):
            return value
        return os.path.join(data, *value[len("%OSO_BIN_DATA%\\"):].split("\\"))

    return {
        "file": str(root.joinpath(*start["exe"].split("\\"))),
        "flags": start["flags"].split(" "),
        "cleared": sorted(name for name in CLEARED.findall(text) if not name.startswith("OSO_")),
        "set": {name: value for name, value in ALWAYS.findall(text) if not name.startswith("OSO_")},
        "defaults": {name: expand(value) for name, value in DEFAULT.findall(text) if not name.startswith("OSO_")},
    }


def plugin_resolver() -> tuple[str, Path] | None:
    node = shutil.which("node")
    if not HARNESS_PLUGIN or node is None or not (Path(HARNESS_PLUGIN) / "src" / "team-observer.ts").is_file():
        return None
    return node, Path(HARNESS_PLUGIN).resolve()


def resolve(tmp_path: Path, env: dict, base: dict) -> dict:
    found = plugin_resolver()
    if found is None:
        pytest.skip("OSO_TEST_HARNESS_PLUGIN names no Harness plugin package with src/team-observer.ts (and Node.js)")
    driver, data = tmp_path / "resolver-driver.mjs", tmp_path / "resolver-input.json"
    driver.write_text(RESOLVER_DRIVER, encoding="utf-8")
    data.write_text(json.dumps({"env": env, "base": base}), encoding="utf-8")
    done = subprocess.run([found[0], str(driver), str(found[1]), str(data)], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return json.loads(done.stdout)


def plant_global_kit(tmp_path: Path) -> Path:
    """A different Kit installed elsewhere on the machine, as pip installs it on Windows."""
    folder = tmp_path / "Python313" / "Scripts"
    folder.mkdir(parents=True)
    (folder / "os-optics-kit.exe").write_bytes(b"MZ another Kit")
    (folder / "os-optics-kit.exe").chmod(0o755)
    return folder


def test_the_windows_bundle_runs_its_kit_through_its_own_wrappers_only(tmp_path):
    root = windows_bundle(tmp_path)
    cmd = wrapper(root)
    assert cmd["file"] == str(root / "runtime" / "python" / "python.exe")
    assert cmd["flags"] == ["-X", "utf8", "-s", "-P", "-m", "os_optics_kit"]
    assert cmd["cleared"] == ["PYTHONHOME", "PYTHONPATH"]
    assert cmd["set"] == {"PYTHONNOUSERSITE": "1"}
    assert set(cmd["defaults"]) == {"OPENSCI_CATALOG_DIR", "OPENSCI_CATALOG_CHECK_INTERVAL", "MPLBACKEND",
                                    "MPLCONFIGDIR", "OS_OPTICS_USER_SKILLS", "OS_OPTICS_USER_SETTINGS",
                                    "OPENBLAS_NUM_THREADS"}
    # The .exe's program sets what the .cmd sets, and clears what it clears.
    spec = importlib.util.spec_from_file_location("tool_main", REPO / "packaging" / "python" / oso_bundle.TOOL_MAIN)
    tool_main = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool_main)
    environ = {"PYTHONHOME": "C:\\Python313", "PYTHONPATH": "x"}
    tool_main.prepare(environ, str(root))
    assert environ == {**cmd["set"], **cmd["defaults"]}
    # No other folder on the bundle's PATH holds a Kit: pip's launcher, with its absolute path, is gone.
    entries = oso_launcher.path_entries(root, "win32")
    assert entries[0] == str(root / "bin")
    kits = sorted(p.name for entry in entries if Path(entry).is_dir() for p in Path(entry).iterdir()
                  if p.name.lower().startswith("os-optics-kit"))
    assert kits == ["os-optics-kit.cmd", "os-optics-kit.exe"]
    assert (root / "runtime" / "python" / "Scripts" / "pip.exe").is_file()


def test_the_plugin_starts_the_same_python_with_the_same_flags_and_environment(tmp_path):
    root = windows_bundle(tmp_path)
    cmd = wrapper(root)
    other = plant_global_kit(tmp_path)
    data = root / "data"
    launched = oso_launcher.child_environment({"PATH": str(other), "PYTHONHOME": "C:\\Python313", "PYTHONPATH": "x"},
                                              root=root, data=data, os_name="win32")
    assert launched["OS_OPTICS_ROOT"] == str(root)
    assert "PYTHONHOME" not in launched and "PYTHONPATH" not in launched
    # The Host's environment as the launcher gives it, with the Windows PATH (the global Kit first, to be ignored).
    env = {**launched, "PATH": ";".join([str(other), *oso_launcher.path_entries(root, "win32")]),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    base = {"PYTHONHOME": "C:\\Python313", "PythonPath": "x", "DSH_SESSION_ID": "S-lead", "OS_OPTICS_DATA": str(data)}
    out = resolve(tmp_path, env, base)
    resolved = out["resolved"]
    assert resolved["via"] == "packaged", resolved
    assert resolved["file"] == cmd["file"]
    assert resolved["args"] == cmd["flags"]
    assert resolved["root"] == str(root)
    assert sorted(resolved["unsetEnv"]) == cmd["cleared"]
    assert resolved["setEnv"] == cmd["set"]
    # The packaged Python itself defaults the BLAS threads (packaging/python/sitecustomize.py): a start without the
    # wrapper has the wrapper's value, whether the plugin names it or not.
    named = {oso_launcher.BLAS_THREADS: cmd["defaults"][oso_launcher.BLAS_THREADS], **resolved["defaultEnv"]}
    # The fallback in an older Host without a launcher is deliberately offline. The launcher always
    # supplies the resolved interval, which must take priority over that fallback.
    assert named == {**cmd["defaults"], "OPENSCI_CATALOG_CHECK_INTERVAL": "0"}
    # The Kit's environment: PYTHONHOME and PYTHONPATH gone in any spelling, the wrapper's defaults in place.
    kit_env = out["kitEnv"]
    assert not [name for name in kit_env if name.upper() in ("PYTHONHOME", "PYTHONPATH")], kit_env
    assert kit_env == {"DSH_SESSION_ID": "S-lead", "OS_OPTICS_DATA": str(data), **cmd["set"], **resolved["defaultEnv"]}
    # Under the launcher the defaults change nothing: child_environment already sets each to the same value.
    assert {name: launched[name] for name in cmd["defaults"]} == cmd["defaults"]
    assert launched["PYTHONNOUSERSITE"] == "1"


@pytest.mark.parametrize("raw, managed, expected", [(None, False, "3600"), ("120", False, "120"),
                                                    ("0", False, "0"), ("120", True, "0")])
def test_real_host_kit_environment_preserves_the_launchers_interval(tmp_path, raw, managed, expected):
    root = windows_bundle(tmp_path)
    source = {} if raw is None else {"OPENSCI_CATALOG_CHECK_INTERVAL": raw}
    launched = oso_launcher.child_environment(source, root=root, data=root / "data", os_name="win32", lan_only=managed)
    result = resolve(tmp_path, launched, launched)
    assert result["kitEnv"]["OPENSCI_CATALOG_CHECK_INTERVAL"] == expected


def test_the_plugin_never_falls_back_to_another_kit_when_the_packaged_python_is_missing(tmp_path):
    root = windows_bundle(tmp_path)
    (root / "runtime" / "python" / "python.exe").unlink()
    other = plant_global_kit(tmp_path)
    env = {"OS_OPTICS_ROOT": str(root), "Path": ";".join([str(other), *oso_launcher.path_entries(root, "win32")]),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    out = resolve(tmp_path, env, {})
    assert out["resolved"] == {"missing": "packaged", "file": wrapper(root)["file"], "root": str(root)}
    assert out["kitEnv"] is None
