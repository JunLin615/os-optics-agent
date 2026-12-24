"""The desktop supervisor's contract with the app (C1, C2): its machine lines reach the app's UTF-8 reader exactly,
whatever code page or locale the launcher's stdout has (the lines are ASCII JSON written as bytes); the folder it
serves is always its own (a stale OSO_ROOT or OSO_DATA_DIR in the environment never redirects it, and neither
reaches the runtime); the Host learns which shell runs it (OS_OPTICS_SHELL, OS_OPTICS_DATA_DIR); the Viewer is
given exactly the desktop app's origin, and no sibling origin is admitted with it. Folder names hold Chinese
characters, Latin-1 letters and spaces.

The locale tests build a real GBK locale with ``localedef`` in the test's temporary folder (LOCPATH), so the
launcher runs as it would under a Chinese ANSI code page; they skip, saying why, where ``localedef`` is missing."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_machine_lines", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

#: Text a machine line carries in practice: a Windows profile path with Latin-1 letters, a CJK folder, an emoji (a
#: surrogate pair in JSON), a zh error text of the launcher and environment values.
AWKWARD = {"path": "C:\\Users\\José Öberg\\AppData\\Local\\OS Optics\\我的 数据 😀",
           "env": {"DSH_HOME": "/home/josé/数据 Ö/dsh", "OS_OPTICS_SHELL": "desktop", "EMPTY": ""},
           "what": oso_launcher.message("DESKTOP_DATA_IN_INSTALL.what", "zh-CN"),
           "list": ["ü", "€", "\u00a0", "\u2028"], "number": 1, "none": None}


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def make_bundle(root: Path, version: str) -> Path:
    """A bundle that carries its launcher where a build puts it (app/launcher/)."""
    write_tree(root, {"app/skills/optical-design/SKILL.md": "# optical-design\n",
                      "data/dsh/.env": "# defaults\n", "data/dsh/profiles/web/cordis.patch.yml": "[]\n",
                      "data/dsh/profiles/web/package.json": "{}", "data/oso/lan-model-hosts.txt": "# LAN hosts\n",
                      "workspace/AGENTS.md": f"instructions {version}\n"})
    (root / "versions.lock.json").write_text(json.dumps({"product": {"version": version}}), encoding="utf-8")
    (root / "app" / "launcher").mkdir(parents=True, exist_ok=True)
    for name in ("oso_launcher.py", "oso_import_helper.cjs"):
        shutil.copy2(LAUNCHER_DIR / name, root / "app" / "launcher" / name)
    lines = [f"{digest}  {rel}\n" for rel, digest in oso_bundle.tree_listing(root) if rel != "SHA256SUMS"]
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    return root


@pytest.fixture
def installed(tmp_path) -> Path:
    return make_bundle(tmp_path / "Programs" / "OS Optics", "1.1.0")


@pytest.fixture(scope="session")
def gbk_locale(tmp_path_factory) -> dict[str, str]:
    """Environment variables that run a process under a real zh_CN.GBK locale."""
    localedef = shutil.which("localedef")
    if localedef is None:
        pytest.skip("localedef is not installed: no GBK locale can be built here")
    folder = tmp_path_factory.mktemp("locale")
    done = subprocess.run([localedef, "-i", "zh_CN", "-f", "GBK", str(folder / "zh_CN.GBK")], capture_output=True,
                          timeout=120)
    if not (folder / "zh_CN.GBK").is_dir():
        pytest.skip(f"localedef could not build zh_CN.GBK: {done.stderr.decode('utf-8', 'replace')[-300:]}")
    env = {"LOCPATH": str(folder), "LC_ALL": "zh_CN.GBK", "LANG": "zh_CN.GBK"}
    probe = subprocess.run([sys.executable, "-I", "-c", "import sys; print(sys.stdout.encoding)"],
                           capture_output=True, env=clean_env(env), timeout=60)
    if probe.stdout.strip().lower() != b"gbk":
        pytest.skip(f"Python does not take the GBK locale here (stdout encoding {probe.stdout!r})")
    return env


def clean_env(extra: dict[str, str]) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OSO_", "PYTHON", "LC_", "LANG"))}
    return env | extra


def machine_lines(raw: bytes) -> list[tuple[str, dict]]:
    raw.decode("ascii")  # every machine line is ASCII: the same in every code page
    out = []
    for line in raw.decode("ascii").splitlines():
        kind, _, payload = line.partition(" ")
        out.append((kind, json.loads(payload)))
    return out


# ------------------------------------------------------------------------------------------------- C1: bytes

def test_a_machine_line_round_trips_exactly_through_a_gbk_stream():
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="gbk", errors="strict", newline="\n")
    stream.write("text written before ")  # earlier text output goes first, in order
    oso_launcher.machine_line("OSO_DESKTOP_READY", AWKWARD, stream)
    head, _, line = raw.getvalue().partition(b"before ")
    assert head == b"text written "
    assert machine_lines(line) == [("OSO_DESKTOP_READY", AWKWARD)]


def test_a_desktop_error_line_carries_the_zh_text_exactly_through_a_gbk_stream(monkeypatch):
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", "zh-CN")
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="gbk", errors="strict")
    oso_launcher.desktop_error("DESKTOP_DATA_IN_INSTALL", "C:\\Users\\José\\数据 😀 lies in the program folder",
                               out=stream)
    [(kind, doc)] = machine_lines(raw.getvalue())
    assert kind == "OSO_DESKTOP_ERROR" and doc["lang"] == "zh-CN"
    assert doc["what"] == oso_launcher.message("DESKTOP_DATA_IN_INSTALL.what", "zh-CN")
    assert doc["hint"] == oso_launcher.message("DESKTOP_DATA_IN_INSTALL.hint", "zh-CN")
    assert doc["message"] == "C:\\Users\\José\\数据 😀 lies in the program folder"


def test_a_machine_line_is_exact_from_a_process_whose_stdout_is_gbk(gbk_locale, tmp_path):
    """The launcher's own process under a GBK locale (its stdout a pipe, so Python encodes it as GBK; -I ignores
    PYTHONIOENCODING): CJK, Latin-1 letters GBK lacks (Ö), an emoji and zh text come out exactly."""
    payload = tmp_path / "payload.json"
    payload.write_text(json.dumps(AWKWARD), encoding="utf-8")
    code = ("import importlib.util, json, sys\n"
            "spec = importlib.util.spec_from_file_location('l', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "print('a person reads this line', flush=True)\n"
            "m.machine_line('OSO_DESKTOP_READY', json.loads(open(sys.argv[2], encoding='utf-8').read()))\n")
    done = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(LAUNCHER_DIR / "oso_launcher.py"),
                           str(payload)], capture_output=True, env=clean_env(gbk_locale), timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    first, _, rest = done.stdout.partition(b"\n")
    assert first == b"a person reads this line"
    assert machine_lines(rest) == [("OSO_DESKTOP_READY", AWKWARD)]


def supervisor(installed: Path, data, tmp_path: Path, env: dict[str, str]) -> subprocess.Popen:
    """The bundle's own launcher as the desktop app runs it; OSO_ROOT and OSO_DATA_DIR name other folders."""
    stale = {"OSO_ROOT": str(tmp_path / "stale root"), "OSO_DATA_DIR": str(tmp_path / "stale data")}
    return subprocess.Popen([sys.executable, "-I", "-B", str(installed / "app" / "launcher" / "oso_launcher.py"),
                             "--desktop-supervisor", "--data-dir", data], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=clean_env(stale | env), cwd=tmp_path)


def finish(proc: subprocess.Popen) -> tuple[bytes, bytes, int]:
    try:
        out, err = proc.communicate(timeout=60)  # stdin closes: the supervisor stops
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    return out, err, proc.returncode


def test_the_supervisor_ready_line_is_exact_under_a_gbk_locale(gbk_locale, installed, tmp_path):
    """The whole supervisor under GBK, its data folder named in GBK bytes as a Chinese Linux system names it: the
    READY line names that folder exactly (the app gets the same characters the system has)."""
    name = "用户 数据 José"
    data = os.fsencode(tmp_path) + b"/" + name.encode("gbk")
    proc = supervisor(installed, data, tmp_path, gbk_locale | {"OSO_LANG": "zh-CN"})
    out, err, code = finish(proc)
    assert code == 0, err.decode("gbk", "replace")
    (kind, ready), *_viewer = machine_lines(out)
    assert kind == "OSO_DESKTOP_READY"
    assert ready["data_dir"].encode("gbk") == data and ready["data_dir"].endswith(name)
    assert ready["env"]["DSH_HOME"] == ready["data_dir"] + "/dsh"
    assert ready["env"][oso_launcher.SHELL_ENV] == "desktop" and ready["env"][oso_launcher.DATA_DIR_ENV] == \
        ready["data_dir"]
    assert "OSO_ROOT" not in ready["env"] and "OSO_DATA_DIR" not in ready["env"]  # never handed to the runtime
    assert ready["lang"] == "zh-CN" and ready["version"] == "1.1.0"  # the bundle's own version: its own folder
    assert ready["plugin"] is None or ready["plugin"].startswith(str(installed))


def test_the_supervisor_error_line_carries_zh_text_exactly_under_a_gbk_locale(gbk_locale, installed, tmp_path):
    before = sorted(p.relative_to(installed).as_posix() for p in installed.rglob("*"))
    proc = supervisor(installed, str(installed / "data"), tmp_path, gbk_locale | {"OSO_LANG": "zh-CN"})
    out, _err, code = finish(proc)
    assert code == 3
    [(kind, doc)] = machine_lines(out)
    assert kind == "OSO_DESKTOP_ERROR" and doc["code"] == "DESKTOP_DATA_IN_INSTALL"
    assert doc["what"] == oso_launcher.message("DESKTOP_DATA_IN_INSTALL.what", "zh-CN")
    assert doc["hint"] == oso_launcher.message("DESKTOP_DATA_IN_INSTALL.hint", "zh-CN")
    assert str(installed) in doc["message"]  # the program folder the launcher sits in, not the stale OSO_ROOT
    assert sorted(p.relative_to(installed).as_posix() for p in installed.rglob("*")) == before


# ------------------------------------------------------------------------------------------------- C1: root, env

def test_the_supervisor_serves_its_own_folder_whatever_oso_root_says(tmp_path):
    here = tmp_path / "Programs" / "OS Optics" / "app" / "launcher" / "oso_launcher.py"
    stale = {"OSO_ROOT": str(tmp_path / "便携 OS Optics")}
    assert oso_launcher.launcher_root(stale, desktop_supervisor=True, here=here) == here.parents[2]
    assert oso_launcher.launcher_root({}, desktop_supervisor=False, here=here) == here.parents[2]
    # the launch scripts of a portable folder name it for their own process
    assert oso_launcher.launcher_root(stale, desktop_supervisor=False, here=here) == Path(stale["OSO_ROOT"])


def test_a_stale_oso_root_never_points_the_desktop_app_at_another_folder(installed, tmp_path):
    """A desktop app started from a portable folder's shell: OSO_ROOT names that portable folder (version 1.0.0).
    The supervisor serves the installed app's own folder."""
    other = make_bundle(tmp_path / "便携 OS Optics (1.0.0)", "1.0.0")
    proc = subprocess.Popen([sys.executable, "-I", "-B", str(installed / "app" / "launcher" / "oso_launcher.py"),
                             "--desktop-supervisor", "--data-dir", str(tmp_path / "用户 数据")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tmp_path,
                            env=clean_env({"OSO_ROOT": str(other), "OSO_DATA_DIR": str(other / "data"),
                                           "OSO_LANG": "en"}))
    out, err, code = finish(proc)
    assert code == 0, err.decode("utf-8", "replace")
    (_kind, ready), *_viewer = machine_lines(out)
    assert ready["version"] == "1.1.0" and ready["data_dir"] == str((tmp_path / "用户 数据").resolve())
    assert not any(str(other) in str(value) for value in ready["env"].values())
    assert not (other / "data" / "dsh" / "sessions").exists() and not (other / "data" / "oso" / "run").exists()


def test_the_child_environment_names_the_shell_and_drops_launcher_variables(tmp_path):
    bundle = oso_launcher.Bundle(make_bundle(tmp_path / "OS Optics", "1.1.0"), tmp_path / "数据")
    inherited = {"PATH": "/usr/bin", "OSO_ROOT": "/elsewhere", "OSO_DATA_DIR": "/elsewhere/data",
                 "OSO_DATA": "/x", "OS_OPTICS_SHELL": "desktop"}
    portable = bundle.environment(inherited)
    desktop = bundle.environment(inherited, shell="desktop")
    for env in (portable, desktop):
        assert not {"OSO_ROOT", "OSO_DATA_DIR", "OSO_DATA"} & set(env)
        assert env[oso_launcher.DATA_DIR_ENV] == str(bundle.data)
    assert portable[oso_launcher.SHELL_ENV] == "portable" and desktop[oso_launcher.SHELL_ENV] == "desktop"
    assert oso_launcher.Bundle(bundle.root, bundle.data, shell="desktop").environment(inherited)[
        oso_launcher.SHELL_ENV] == "desktop"
    with pytest.raises(ValueError):
        bundle.environment(inherited, shell="browser")


# ------------------------------------------------------------------------------------------------- C2: origin

#: Origins a Viewer started for the desktop app (dsh-app://app) must refuse (C2).
SIBLINGS = ["dsh-app://shell", "dsh-app://main", "dsh-app://appx", "dsh-app://app.evil", "dsh-app://app:1234",
            "dsh-app://app/path", "dsh-app://user@app", "dsh-app://*", "dsh-other://app", "dsh-app-evil://app",
            "http://app", "null", "file://"]


@pytest.fixture
def no_kit(monkeypatch):
    monkeypatch.setitem(sys.modules, "os_optics_kit", None)  # import os_optics_kit.* raises ImportError
    monkeypatch.delitem(sys.modules, "os_optics_kit.viewer", raising=False)
    monkeypatch.delitem(sys.modules, "os_optics_kit.viewer.embed", raising=False)


@pytest.fixture
def kit_with_exact_origins(monkeypatch):
    """os_optics_kit.viewer.embed that accepts the exact custom-scheme origin (C2): the installed Kit when it does,
    else the Kit source named by OSO_TEST_KIT_SRC (its tools/ folder); skipped, saying why, otherwise."""
    def accepts(embed) -> bool:
        try:
            return embed.validate_parent_origin("dsh-app://app") == "dsh-app://app"
        except Exception:  # noqa: BLE001 - EMBED_ORIGIN_INVALID: an older Kit
            return False

    with_kit = None
    try:
        from os_optics_kit.viewer import embed as installed_embed
    except Exception:  # noqa: BLE001
        installed_embed = None
    if installed_embed is not None and accepts(installed_embed):
        with_kit = installed_embed
    elif os.environ.get("OSO_TEST_KIT_SRC"):
        saved = {k: v for k, v in sys.modules.items() if k == "os_optics_kit" or k.startswith("os_optics_kit.")}
        for name in saved:
            del sys.modules[name]
        sys.path.insert(0, os.environ["OSO_TEST_KIT_SRC"])
        try:
            from os_optics_kit.viewer import embed as source_embed
            if accepts(source_embed):
                with_kit = source_embed
                yield with_kit
                return
        finally:
            sys.path.remove(os.environ["OSO_TEST_KIT_SRC"])
            for name in [k for k in sys.modules if k == "os_optics_kit" or k.startswith("os_optics_kit.")]:
                del sys.modules[name]
            sys.modules.update(saved)
    if with_kit is None:
        pytest.skip("no Kit that accepts the exact dsh-app://app origin: the installed Kit predates C2 and "
                    "OSO_TEST_KIT_SRC names no Kit source that does")
    yield with_kit


def test_without_a_kit_the_viewer_is_given_exactly_the_desktop_apps_origin(installed, no_kit):
    bundle = oso_launcher.Bundle(installed)
    assert oso_launcher.kit_parent_origin(bundle, "dsh-app://app") == oso_launcher.DESKTOP_PARENT_ORIGIN == \
        "dsh-app://app"
    assert oso_launcher.kit_parent_origin(bundle, "DSH-APP://APP") == "dsh-app://app"  # canonical spelling


@pytest.mark.parametrize("sibling", SIBLINGS)
def test_no_sibling_origin_is_mistaken_for_the_desktop_apps(installed, no_kit, sibling):
    """The launcher's canonical spelling never turns another origin into dsh-app://app."""
    assert oso_launcher.exact_origin(sibling) != oso_launcher.DESKTOP_PARENT_ORIGIN
    assert oso_launcher.kit_parent_origin(oso_launcher.Bundle(installed), sibling) != \
        oso_launcher.DESKTOP_PARENT_ORIGIN


@pytest.mark.parametrize("sibling", SIBLINGS)
def test_a_viewer_started_for_the_desktop_app_refuses_every_sibling_origin(installed, kit_with_exact_origins,
                                                                         sibling):
    embed = kit_with_exact_origins
    given = oso_launcher.kit_parent_origin(oso_launcher.Bundle(installed), "dsh-app://app")
    assert given == "dsh-app://app"  # the exact origin, no scheme-wide source
    admitted = embed.parent_origins([given])
    assert embed.origin_allowed("dsh-app://app", admitted)
    assert not embed.origin_allowed(sibling, admitted)
    assert oso_launcher.kit_parent_origin(oso_launcher.Bundle(installed), "DSH-APP://APP") == "dsh-app://app"


def test_an_older_kit_that_refuses_the_exact_origin_still_admits_the_desktop_app(installed, monkeypatch):
    """Kit 0.8.0 knows only the scheme source: the launcher gives that, and only because the Kit refuses the
    exact origin (verify_viewer then requires the Viewer to admit exactly what it was given)."""
    calls: list[str] = []

    def validate(value):
        calls.append(value)
        if value != "dsh-app:":
            raise ValueError("EMBED_ORIGIN_INVALID")
        return value

    old_kit = types.SimpleNamespace(validate_parent_origin=validate,
                                    origin_allowed=lambda origin, patterns: origin.startswith("dsh-app://"))
    package = types.ModuleType("os_optics_kit")
    viewer = types.ModuleType("os_optics_kit.viewer")
    viewer.embed = old_kit
    package.viewer = viewer
    monkeypatch.setitem(sys.modules, "os_optics_kit", package)
    monkeypatch.setitem(sys.modules, "os_optics_kit.viewer", viewer)
    monkeypatch.setitem(sys.modules, "os_optics_kit.viewer.embed", old_kit)
    assert oso_launcher.kit_parent_origin(oso_launcher.Bundle(installed), "dsh-app://app") == "dsh-app:"
    assert calls == ["dsh-app://app", "dsh-app:"]  # the exact origin was tried first


# ------------------------------------------------------------------------------------------------- C6: skills

def test_official_skill_digests_are_every_list_a_lock_names():
    lock = {"skill": {"released_history_sha256": ["r1", "r2"], "unreleased_history_sha256": ["u1"],
                      "history_sha256": "h"}}
    assert oso_launcher.lock_skill_digests(lock) == {"r1", "r2", "u1", "h"}
    older = {"skill": {"released_history_sha256": ["r1"], "history_sha256": "h0"}}  # a lock from before C6
    assert oso_launcher.lock_skill_digests(older) == {"r1", "h0"}
    assert oso_launcher.lock_skill_digests({}) == set()
    odd = {"skill": {"released_history_sha256": "r1", "unreleased_history_sha256": [None, "", 3, "u2"]}}
    assert oso_launcher.lock_skill_digests(odd) == {"u2"}  # malformed entries are ignored, never fatal
