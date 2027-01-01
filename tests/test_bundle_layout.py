"""The distribution layout, the relocatable wrappers and the reproducible archives (issue #1)."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()


def fake_bundle(root, target):
    """The skeleton of a complete bundle: every path of the layout, empty."""
    windows = target == "win-x64"
    for rel in oso_bundle.LAYOUT_COMMON:
        path = root / rel
        if "." in path.name and not rel.endswith(("node_modules", "catalog")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        else:
            path.mkdir(parents=True, exist_ok=True)
    for name in oso_bundle.TARGETS[target]["launchers"]:
        (root / name).write_text("x", encoding="utf-8")
    (root / "bin").mkdir(exist_ok=True)
    for name in oso_bundle.TOOLS:
        for suffix in (".exe", ".cmd") if windows else ("",):
            (root / "bin" / (name + suffix)).write_text("x", encoding="utf-8")
    (root / "plugins").mkdir(exist_ok=True)
    (root / "plugins" / f"dsh-plugin-os-optics-{LOCK['harness']['plugin']['version']}.tgz").write_bytes(b"x")
    for rel in (["runtime/node/node.exe", "runtime/python/python.exe"] if windows
                else ["runtime/node/bin/node", "runtime/python/bin/python3"]):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"x")
    custom = root / oso_bundle.stdlib_rel(windows, LOCK["python"]["version"]) / oso_bundle.SITECUSTOMIZE
    custom.parent.mkdir(parents=True, exist_ok=True)
    custom.write_text("x", encoding="utf-8")
    return root


@pytest.mark.parametrize("target", sorted(oso_bundle.TARGETS))
def test_the_issue_layout_is_checked(tmp_path, target):
    root = fake_bundle(tmp_path / f"OSO-0.1.0-{target}", target)
    version = LOCK["harness"]["plugin"]["version"]
    assert oso_bundle.layout_problems(root, target, version) == []
    (root / "data" / "dsh" / ".env").unlink()
    (root / "launch.sh" if target == "win-x64" else root / "launch.cmd").write_text("x", encoding="utf-8")
    found = oso_bundle.layout_problems(root, target, version)
    assert "missing data/dsh/.env" in found
    assert any("does not belong" in p for p in found)


def test_the_official_skill_ships_in_app_and_the_user_skill_folder_ships_empty(tmp_path):
    """os-optics-agent#15: the official skill is in app/skills (the runtime's bundled skill root), not among the
    user's skills in data/agents/skills, which ships as an empty folder."""
    assert "app/skills/optical-design/SKILL.md" in oso_bundle.LAYOUT_COMMON
    assert "data/agents/skills" in oso_bundle.LAYOUT_COMMON
    assert not [rel for rel in oso_bundle.LAYOUT_COMMON if rel.startswith("data/agents/skills/")]
    root = fake_bundle(tmp_path / "OSO-0.1.0-linux-x64", "linux-x64")
    version = LOCK["harness"]["plugin"]["version"]
    assert (root / "data" / "agents" / "skills").is_dir()
    assert oso_bundle.layout_problems(root, "linux-x64", version) == []
    (root / "data" / "agents" / "skills" / "optical-design").mkdir()
    assert any("must ship empty" in p for p in oso_bundle.layout_problems(root, "linux-x64", version))


def test_the_skill_step_installs_into_app_skills(tmp_path, monkeypatch):
    builder = object.__new__(oso_bundle.BundleBuilder)
    unpinned = {**LOCK, "skill": {**LOCK["skill"], "history_sha256": None}}  # a dev build computes the digest
    builder.stage, builder.lock, builder.computed, builder.dev = tmp_path / "OSO", unpinned, {}, True
    calls = []

    def tool(name, args, capture=False):
        calls.append(args)
        dest = args[args.index("--dest") + 1]
        (dest / "optical-design").mkdir(parents=True)
        (dest / "optical-design" / "SKILL.md").write_text("skill", encoding="utf-8")

    builder.tool = tool
    builder.skill()
    assert calls[0][-1] == builder.stage / "app" / "skills"
    assert (builder.stage / "app" / "skills" / "optical-design" / "SKILL.md").is_file()
    assert (builder.stage / "data" / "agents" / "skills").is_dir()
    assert not any((builder.stage / "data" / "agents" / "skills").iterdir())
    assert builder.computed["official_skills"] == "app/skills"


def test_each_target_ships_its_own_launcher_and_archive():
    """Windows starts from a .cmd and gets a zip (its extractor; the build replaces links, which a zip cannot hold);
    the POSIX targets start from launch.sh (launch.command is the same script, double-clickable in Finder) and keep
    links and modes in a tar.gz."""
    for name, spec in oso_bundle.TARGETS.items():
        assert spec == oso_bundle.target_specs(LOCK)[name]
        if spec["os"] == "win32":
            assert spec["launchers"] == ("launch.cmd",) and spec["archive"] == "zip", name
        else:
            assert spec["archive"] == "tar.gz", name
            assert {oso_bundle.LAUNCHER_SOURCES[launcher] for launcher in spec["launchers"]} == {"launch.sh"}, name


def test_the_bin_wrappers_are_relocatable():
    posix = oso_bundle.POSIX_WRAPPER.format(name="os-optics", module="os_optics")
    assert "unset PYTHONHOME PYTHONPATH" in posix
    assert '"$root/runtime/python/bin/python3" -s -P -m os_optics "$@"' in posix
    windows = oso_bundle.WINDOWS_WRAPPER.format(name="os-optics", module="os_optics")
    assert '"%OSO_BIN_ROOT%\\runtime\\python\\python.exe" -X utf8 -s -P -m os_optics %*' in windows
    assert 'set "PYTHONHOME="' in windows
    assert oso_bundle.crlf(windows).count(b"\r\n") == windows.count("\n")
    assert b"\r\r\n" not in oso_bundle.crlf(windows)
    assert "/home" not in posix and "C:\\" not in windows


def test_the_windows_bin_wrappers_run_one_blas_thread_unless_the_caller_chose_a_count():
    windows = oso_bundle.WINDOWS_WRAPPER.format(name="os-optics", module="os_optics")
    assert 'if not defined OPENBLAS_NUM_THREADS set "OPENBLAS_NUM_THREADS=1"' in windows.splitlines()
def test_the_engines_wrapper_hands_its_command_line_to_the_kits_live_feed_where_asked():
    """Inside OS Optics (OS_OPTICS_KIT_LIVE_AUTO, the launcher's) and with a bundled Kit that has the module,
    ``os-optics`` runs ``os_optics_kit.live.auto``, so an ordinary ``project run`` feeds the Live view while it runs.
    Elsewhere, and with an older Kit, it runs the Engine as before."""
    windows = oso_bundle.wrapper_text("os-optics", "os_optics", windows=True).splitlines()
    assert windows[-4:] == [
        'set "OSO_BIN_MODULE=os_optics"',
        'if defined OS_OPTICS_KIT_LIVE_AUTO if exist "%OSO_BIN_ROOT%\\runtime\\python\\Lib\\site-packages'
        '\\os_optics_kit\\live\\auto.py" set "OSO_BIN_MODULE=os_optics_kit.live.auto"',
        '"%OSO_BIN_ROOT%\\runtime\\python\\python.exe" -X utf8 -s -P -m %OSO_BIN_MODULE% %*',
        "exit /b %ERRORLEVEL%"]
    posix = oso_bundle.wrapper_text("os-optics", "os_optics", windows=False)
    assert posix.endswith(
        'module=os_optics\n'
        'if [ -n "${OS_OPTICS_KIT_LIVE_AUTO:-}" ]; then\n'
        '  for feed in "$root"/runtime/python/lib/python3*/site-packages/os_optics_kit/live/auto.py; do\n'
        '    if [ -f "$feed" ]; then module=os_optics_kit.live.auto; fi\n'
        '  done\n'
        'fi\n'
        'exec "$root/runtime/python/bin/python3" -s -P -m "$module" "$@"\n')
    launcher = load_launcher(REPO / "packaging" / "launcher" / "oso_launcher.py", "oso_launcher_live_feed")
    assert oso_bundle.LIVE_FEED_ENV == launcher.LIVE_FEED_ENV == "OS_OPTICS_KIT_LIVE_AUTO"


def test_the_other_tools_wrappers_are_their_templates():
    """The Harness plugin reads the Kit's wrapper to start the Kit itself: its last command stays as it was."""
    for name, module in oso_bundle.TOOLS.items():
        if module == "os_optics":
            continue
        assert oso_bundle.wrapper_text(name, module, windows=True) == \
            oso_bundle.WINDOWS_WRAPPER.format(name=name, module=module)
        assert oso_bundle.wrapper_text(name, module, windows=False) == \
            oso_bundle.POSIX_WRAPPER.format(name=name, module=module)


def test_windows_cmd_overrides_catalog_checks_only_for_lan_only():
    for name, module in oso_bundle.TOOLS.items():
        script = oso_bundle.wrapper_text(name, module, windows=True)
        assert [line for line in script.splitlines() if "OPENSCI_CATALOG_CHECK_INTERVAL" in line] == [
            'if "%OSO_LAN_ONLY%"=="1" set "OPENSCI_CATALOG_CHECK_INTERVAL=0"',
            'if exist "%OSO_BIN_DATA%\\oso\\lan-only" set "OPENSCI_CATALOG_CHECK_INTERVAL=0"']


@pytest.mark.skipif(sys.platform == "win32", reason="runs the POSIX wrappers")
def test_wrappers_override_catalog_checks_only_for_lan_only(tmp_path):
    python = tmp_path / "runtime" / "python" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\nprintf %s "$OPENSCI_CATALOG_CHECK_INTERVAL"\n', encoding="utf-8")
    python.chmod(0o755)
    (tmp_path / "bin").mkdir()
    env = {"PATH": os.environ["PATH"], "OPENSCI_CATALOG_CHECK_INTERVAL": "120"}
    for name, module in oso_bundle.TOOLS.items():
        wrapper = tmp_path / "bin" / name
        wrapper.write_text(oso_bundle.wrapper_text(name, module, windows=False), encoding="utf-8")
        wrapper.chmod(0o755)
        assert subprocess.check_output([wrapper], env={"PATH": env["PATH"]}) == b""
        assert subprocess.check_output([wrapper], env=env) == b"120"
        assert subprocess.check_output([wrapper], env=env | {"OSO_LAN_ONLY": "1"}) == b"0"
        data = tmp_path / "other data" / name
        (data / "oso").mkdir(parents=True)
        (data / "oso" / "lan-only").touch()
        assert subprocess.check_output([wrapper], env=env | {"OS_OPTICS_DATA": str(data)}) == b"0"


@pytest.mark.parametrize("local_file", [True, False])
def test_the_seed_has_no_build_machines_check_time_or_etag(tmp_path, monkeypatch, local_file):
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.work = tmp_path / "bundle", tmp_path / "build"
    builder.work.mkdir()
    builder.runtimes = SimpleNamespace(python="python")
    release = "2026-01-01.1"
    data = b"optical release"
    builder.lock = {"catalog": {"release": release, "sha256": hashlib.sha256(data).hexdigest()}}
    builder.dev, builder.computed = False, {}
    source = tmp_path / "local.json"
    source.write_bytes(data)
    commands = []

    def tool(argv, *, env, capture):
        assert env["OPENSCI_CATALOG_CHECK_INTERVAL"] == "0"
        store = Path(env["OPENSCI_CATALOG_DIR"])
        path = store / "releases" / f"{release}.json"
        command, *args = argv[argv.index("catalog") + 1:]
        commands.append(command)
        if command == "sync":
            assert args == ["--release", release]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            (store / "state.json").write_text("checked at build time")
        if command == "import":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(Path(args[0]).read_bytes())
            (store / "state.json").write_text("fresh import")

    monkeypatch.setattr(oso_bundle, "run", tool)
    builder.catalog(source if local_file else None, no_catalog=False)
    seed = builder.stage / "data" / "opensci" / "catalog"
    assert (seed / "releases" / f"{release}.json").read_bytes() == data
    assert (seed / "state.json").read_text() == "fresh import"
    assert commands == ([] if local_file else ["sync"]) + ["import", "use", "verify"]


def test_the_bin_wrappers_use_the_data_folders_kit_settings():
    # `bin/os-optics-kit mode set ...` from a terminal changes the same file as the workbench header and the launcher.
    posix = oso_bundle.POSIX_WRAPPER.format(name="os-optics-kit", module="os_optics_kit")
    assert 'export OS_OPTICS_USER_SETTINGS="${OS_OPTICS_USER_SETTINGS:-$data/oso/settings.json}"' in posix
    assert 'export OS_OPTICS_USER_SKILLS="${OS_OPTICS_USER_SKILLS:-$data/dsh/skills}"' in posix
    windows = oso_bundle.WINDOWS_WRAPPER.format(name="os-optics-kit", module="os_optics_kit")
    assert ('if not defined OS_OPTICS_USER_SETTINGS set '
            '"OS_OPTICS_USER_SETTINGS=%OSO_BIN_DATA%\\oso\\settings.json"') in windows
    assert 'if not defined OS_OPTICS_USER_SKILLS set "OS_OPTICS_USER_SKILLS=%OSO_BIN_DATA%\\dsh\\skills"' in windows


@pytest.mark.skipif(sys.platform == "win32", reason="runs the POSIX wrapper")
def test_a_bin_wrapper_of_the_desktop_app_uses_the_apps_data(tmp_path):
    """From a plain terminal: the folder the app itself uses, never the installation folder, which an update replaces."""
    root = tmp_path / "OS Optics" / "resources" / "payload"
    for folder in ("bin", "runtime/python/bin"):
        (root / folder).mkdir(parents=True)
    python = root / "runtime" / "python" / "bin" / "python3"
    python.write_text('#!/bin/sh\nprintf %s "$OPENSCI_CATALOG_DIR"\n', encoding="utf-8")
    wrapper = root / "bin" / "os-optics-kit"
    wrapper.write_text(oso_bundle.wrapper_text("os-optics-kit", "os_optics_kit", windows=False), encoding="utf-8")
    for program in (python, wrapper):
        program.chmod(0o755)
    launcher = load_launcher(REPO / "packaging" / "launcher" / "oso_launcher.py", "oso_launcher_wrapper_data")
    plain = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")}

    def used(env: dict) -> Path:
        done = subprocess.run([str(wrapper)], env=env, capture_output=True, text=True, timeout=60, check=True)
        return Path(done.stdout).parents[1]

    assert used(plain) == root / "data"  # an unpacked archive
    elsewhere = tmp_path / "my data (1)"
    moved = plain | {"OSO_DATA_DIR": str(elsewhere)}
    assert used(moved) == root / "data"  # the launcher has not made that folder yet
    (elsewhere / "opensci" / "catalog").mkdir(parents=True)
    assert used(moved) == elsewhere
    (root.parent / "app.asar").touch()
    for env in (plain, plain | {"XDG_DATA_HOME": str(tmp_path / "xdg")}, plain | {"XDG_DATA_HOME": "relative"}, moved):
        assert used(env) == launcher.default_desktop_data(env)
    assert used(plain | {"OS_OPTICS_DATA": str(tmp_path / "chosen")}) == tmp_path / "chosen"


def test_a_windows_bin_wrapper_of_the_desktop_app_uses_the_apps_data(tmp_path):
    spec = importlib.util.spec_from_file_location("tool_main", REPO / "packaging" / "python" / oso_bundle.TOOL_MAIN)
    tool_main = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool_main)
    root, local = tmp_path / "resources" / "payload", str(tmp_path / "local")
    root.mkdir(parents=True)
    assert tool_main.default_data({"LOCALAPPDATA": local}, str(root)) == str(root / "data")
    elsewhere = tmp_path / "my data (1)"
    moved = {"LOCALAPPDATA": local, "OSO_DATA_DIR": str(elsewhere)}
    assert tool_main.default_data(moved, str(root)) == str(root / "data")  # the launcher has not made that folder yet
    (elsewhere / "opensci" / "catalog").mkdir(parents=True)
    assert tool_main.default_data(moved, str(root)) == str(elsewhere)
    (root.parent / "app.asar").touch()
    for env in ({"LOCALAPPDATA": local}, moved):
        assert tool_main.default_data(env, str(root)) == str(Path(local) / "OS Optics")
    assert tool_main.default_data({}, str(root)) == str(root / "data")
    lines = oso_bundle.wrapper_text("os-optics", "os_optics", windows=True).splitlines()
    app = lines.index('if not defined OSO_BIN_DATA if defined LOCALAPPDATA if exist "%OSO_BIN_ROOT%\\..\\app.asar" '
                      'set "OSO_BIN_DATA=%LOCALAPPDATA%\\OS Optics"')
    assert lines[app - 1] == 'set "OSO_BIN_DATA=%OS_OPTICS_DATA%"'
    assert lines[app + 1] == ('if not defined OSO_BIN_DATA if defined OSO_DATA_DIR if exist '
                              '"%OSO_DATA_DIR%\\opensci\\catalog" set "OSO_BIN_DATA=%OSO_DATA_DIR%"')
    assert lines[app + 2] == 'if not defined OSO_BIN_DATA set "OSO_BIN_DATA=%OSO_BIN_ROOT%\\data"'


def test_pip_launchers_get_the_relocatable_trampoline():
    line = oso_bundle.PBS_TRAMPOLINE.format(python="python3.12")
    assert line.startswith("#!/bin/sh\n'''exec' \"$(dirname -- \"$(realpath -- \"$0\")\")/python3.12\"")


def test_the_profile_is_made_relocatable(tmp_path):
    root = tmp_path / "OSO"
    profile = root / "data" / "dsh" / "profiles" / "web"
    (profile / "node_modules" / ".pnpm").mkdir(parents=True)
    (profile / ".plugin-manager" / "logs").mkdir(parents=True)
    tarball = root / "plugins" / "dsh-plugin-os-optics-0.1.0.tgz"
    tarball.parent.mkdir(parents=True)
    tarball.write_bytes(b"x")
    spec = f"file:{tarball.as_posix()}"
    (profile / "package.json").write_text(json.dumps({"dependencies": {"@os-optics/dsh-plugin-os-optics": spec}}))
    (profile / "pnpm-lock.yaml").write_text(f"        specifier: {spec}\n")
    (profile / "node_modules" / ".modules.yaml").write_text(
        '{\n  "nodeLinker": "hoisted",\n  "storeDir": "/build/pnpm-store/v10",\n  "virtualStoreDir": ".pnpm",\n'
        '  "prunedAt": "Fri, 11 Dec 2026 20:57:34 GMT"\n}\n')
    (profile / "node_modules" / ".pnpm-workspace-state-v1.json").write_text("{}")
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.relocatable_profile(profile, tarball)
    deps = json.loads((profile / "package.json").read_text())["dependencies"]
    assert deps["@os-optics/dsh-plugin-os-optics"] == "file:../../../../plugins/dsh-plugin-os-optics-0.1.0.tgz"
    assert str(tmp_path) not in (profile / "pnpm-lock.yaml").read_text()
    modules = (profile / "node_modules" / ".modules.yaml").read_text()
    assert "storeDir" not in modules and "prunedAt" not in modules and json.loads(modules)["nodeLinker"] == "hoisted"
    assert not (profile / "node_modules" / ".pnpm-workspace-state-v1.json").exists()
    assert not (profile / ".plugin-manager" / "logs").exists()


def sample_tree(root):
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(root / "bin" / "tool", 0o775)
    (root / "data").mkdir()
    (root / "data" / "a.txt").write_text("a", encoding="utf-8")
    (root / "z.txt").write_text("z", encoding="utf-8")
    if sys.platform != "win32":
        os.symlink("tool", root / "bin" / "alias")
    return root


def test_tar_archives_are_reproducible(tmp_path):
    root = sample_tree(tmp_path / "OSO-0.1.0-linux-x64")
    first, second = tmp_path / "1.tar.gz", tmp_path / "2.tar.gz"
    oso_bundle.write_tar_gz(root, first, 1_700_000_000)
    os.utime(root / "z.txt", (1, 1))  # a different file time must not change the archive
    oso_bundle.write_tar_gz(root, second, 1_700_000_000)
    assert first.read_bytes() == second.read_bytes()
    with tarfile.open(first) as tar:
        members = {m.name: m for m in tar.getmembers()}
    assert list(members) == sorted(members)
    if sys.platform != "win32":  # tar bundles are built natively on POSIX hosts; Windows has no execute bit
        assert members["OSO-0.1.0-linux-x64/bin/tool"].mode == 0o755
    assert members["OSO-0.1.0-linux-x64/z.txt"].mode == 0o644
    assert {m.uid for m in members.values()} == {0} and {m.mtime for m in members.values()} == {1_700_000_000}
    if sys.platform != "win32":
        assert members["OSO-0.1.0-linux-x64/bin/alias"].issym()


def test_the_yaml_form_of_modules_yaml_loses_its_build_machine_keys():
    text = "nodeLinker: hoisted\nprunedAt: Fri, 11 Dec 2026 20:57:34 GMT\nstoreDir: /build/store\nlayoutVersion: 5\n"
    assert oso_bundle.portable_modules_yaml(text) == "nodeLinker: hoisted\nlayoutVersion: 5\n"


@pytest.mark.skipif(sys.platform == "win32", reason="tar bundles keep POSIX symbolic links")
@pytest.mark.parametrize("make, text", [
    (lambda root: os.symlink("/etc/passwd", root / "bin" / "abs"), "absolute symbolic link"),
    (lambda root: os.symlink("../../outside", root / "bin" / "up"), "outside the bundle"),
    # lexically inside, physically outside: a folder on the way is itself a link
    (lambda root: (os.symlink(".", root / "here"), os.symlink("here/..", root / "x")), "resolves outside the bundle"),
    (lambda root: (os.symlink("..", root / "bin" / "parent"), os.symlink("parent/..", root / "bin" / "y")),
     "resolves outside the bundle"),
])
def test_tar_archives_refuse_links_that_leave_the_bundle(tmp_path, make, text):
    root = sample_tree(tmp_path / "OSO-0.1.0-linux-x64")
    make(root)
    with pytest.raises(oso_bundle.BuildError) as caught:
        oso_bundle.write_tar_gz(root, tmp_path / "x.tar.gz", 1_700_000_000)
    assert text in str(caught.value)


@pytest.mark.skipif(sys.platform == "win32", reason="tar bundles keep POSIX symbolic links")
def test_tar_archives_keep_relative_links_inside_the_bundle(tmp_path):
    root = sample_tree(tmp_path / "OSO-0.1.0-linux-x64")
    os.symlink("../data/a.txt", root / "bin" / "a")
    oso_bundle.write_tar_gz(root, tmp_path / "x.tar.gz", 1_700_000_000)
    with tarfile.open(tmp_path / "x.tar.gz") as tar:
        assert tar.getmember("OSO-0.1.0-linux-x64/bin/a").linkname == "../data/a.txt"


def test_zip_archives_are_reproducible(tmp_path):
    root = tmp_path / "OSO-0.1.0-win-x64"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "os-optics.cmd").write_text("@echo off\r\n", encoding="utf-8")
    (root / "launch.cmd").write_text("@echo off\r\n", encoding="utf-8")
    first, second = tmp_path / "1.zip", tmp_path / "2.zip"
    oso_bundle.write_zip(root, first, 1_700_000_000)
    os.utime(root / "launch.cmd", (1, 1))
    oso_bundle.write_zip(root, second, 1_700_000_000)
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as zf:
        names = zf.namelist()
    assert names == sorted(names) and "OSO-0.1.0-win-x64/launch.cmd" in names


def test_tree_digest_is_order_and_time_independent(tmp_path):
    a = sample_tree(tmp_path / "a")
    digest = oso_bundle.tree_digest(a)
    os.utime(a / "z.txt", (5, 5))
    assert oso_bundle.tree_digest(a) == digest
    (a / "z.txt").write_text("changed", encoding="utf-8")
    assert oso_bundle.tree_digest(a) != digest


def test_pins_files_parse():
    pins = oso_bundle.read_pins(REPO / "packaging" / "constraints.txt")
    built = oso_bundle.git_builds(LOCK)
    assert {n: pins.get(n) for n in oso_bundle.TOOLS} == {
        n: LOCK["wheels"][n] if n in oso_bundle.CONSTRAINED and n not in built else None for n in oso_bundle.TOOLS}
    lines = [line for line in (REPO / "packaging" / "constraints.txt").read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    assert len(pins) == len(lines), "every constraint is an exact == pin"



def short_lib_builder(tmp_path, windows, infos=1):
    """A builder whose stage holds a site-packages with os-optics-lens; py() runs this interpreter with that
    site-packages added the way site.py adds the bundled one (so the .pth line is read)."""
    import subprocess

    builder = oso_bundle.BundleBuilder.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.lock, builder.computed = tmp_path / "OSO", windows, LOCK, {}
    site = builder.site_packages()
    (site / "os_optics_lens").mkdir(parents=True)
    (site / "os_optics_lens" / "__init__.py").write_text("", encoding="utf-8")
    for n in range(infos):
        info = site / f"os_optics_lens-0.2.{n}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: os-optics-lens\nVersion: 0.2.{n}\n",
                                       encoding="utf-8")

    def py(args, *, env=None, capture=False):
        assert args[0] == "-c"
        # without this interpreter's own site-packages: a test environment may hold a git-built lens
        code = (f"import site,sys;sys.path[:]=[p for p in sys.path if 'site-packages' not in p];"
                f"site.addsitedir({str(site)!r});{args[1]}")
        return subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)

    builder.py = py
    return builder, site


@pytest.mark.parametrize("windows", [True, False])
def test_short_lib_moves_the_lens_distribution_and_adds_a_pth(tmp_path, windows):
    builder, site = short_lib_builder(tmp_path, windows)
    version = ".".join(LOCK["python"]["version"].split(".")[:2])
    expected_site = "runtime/python/Lib/site-packages" if windows else f"runtime/python/lib/python{version}/site-packages"
    assert site == builder.stage / expected_site
    builder.short_lib()
    short = builder.stage / oso_bundle.SHORT_LIB
    assert sorted(p.name for p in short.iterdir()) == ["os_optics_lens", "os_optics_lens-0.2.0.dist-info"]
    assert not (site / "os_optics_lens").exists()
    pth = (site / oso_bundle.SHORT_LIB_PTH).read_bytes()
    assert pth == ("../../../pylib\n" if windows else "../../../../pylib\n").encode()
    assert builder.computed["short_lib"]["os-optics-lens"] == "0.2.0"


@pytest.mark.parametrize("infos", [0, 2])
def test_short_lib_needs_exactly_one_dist_info(tmp_path, infos):
    builder, _ = short_lib_builder(tmp_path, False, infos=infos)
    with pytest.raises(oso_bundle.BuildError, match="one .dist-info"):
        builder.short_lib()


@pytest.mark.parametrize("windows", [True, False])
def test_deep_distributions_move_to_the_short_lib(tmp_path, windows):
    """os-optics-lens's corpus paths do not fit under site-packages within the Windows budget (os-optics-agent#1):
    the build moves it to runtime/pylib, which a relative .pth line in site-packages puts back on sys.path."""
    assert oso_bundle.SHORT_LIB in oso_bundle.LAYOUT_COMMON
    stage = tmp_path / "OSO"
    minor = ".".join(LOCK["python"]["version"].split(".")[:2])
    site = stage / ("runtime/python/Lib/site-packages" if windows else f"runtime/python/lib/python{minor}/site-packages")
    site.mkdir(parents=True)
    rel = os.path.relpath(stage / oso_bundle.SHORT_LIB, site).replace(os.sep, "/")
    assert os.path.normpath(os.path.join(site, rel)) == os.path.normpath(stage / oso_bundle.SHORT_LIB)
    # a lens record path as the corpus names it: too long under site-packages on Windows, inside the budget here
    record = ("os_optics_lens/_data/corpus/records/flaresim-fujifilm-x/flaresim-fujifilm-x-fujifilm-fujinon-xf50-140mm"
              "-f2-8-r-lm-ois-wr-with-fujifilm-fujinon-xf1-4x-tc-wr/project.json")
    assert len(f"runtime/python/Lib/site-packages/{record}") > oso_bundle.WINDOWS_MAX_RELATIVE
    assert len(f"{oso_bundle.SHORT_LIB}/{record}") <= oso_bundle.WINDOWS_MAX_RELATIVE


@pytest.mark.parametrize("windows", [True, False])
def test_the_build_ships_the_bytecode_that_the_launcher_recognises(tmp_path, monkeypatch, windows):
    """Unchecked-hash bytecode of the packages, without the build folder's path; no test suites and no package data.
    An older cache and the caller's PYTHONPYCACHEPREFIX do not get in the way."""
    import py_compile

    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "elsewhere"))
    builder = oso_bundle.BundleBuilder.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.lock, builder.computed = tmp_path / "tests" / "OSO", windows, LOCK, {}
    builder.runtimes = SimpleNamespace(python=sys.executable)
    site, short = builder.site_packages(), builder.stage / oso_bundle.SHORT_LIB
    shipped = [builder.stdlib() / "os.py", site / "os_optics_kit" / "__init__.py", short / "os_optics_lens" / "a.py"]
    for path in shipped + [site / "numpy" / "tests" / "test_a.py", site / "os_optics_kit" / "_data" / "case.py",
                           builder.stage / "workspace" / "scripts" / "evaluate.py"]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def f():\n    pass\n", encoding="utf-8")
    with monkeypatch.context() as own:
        own.setattr(sys, "pycache_prefix", None)
        py_compile.compile(str(shipped[0]), invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)  # by an import
    builder.python_bytecode()
    found = sorted(builder.stage.rglob("*.pyc"))
    assert sorted((p.parent.parent, p.name.split(".")[0]) for p in found) == sorted((p.parent, p.stem) for p in shipped)
    assert builder.computed["python_bytecode"] == {"files": 3, "bytes": sum(p.stat().st_size for p in found)}
    assert {oso_bundle.pyc_flags(p) for p in found} == {0b01}
    assert not any(str(tmp_path).encode() in p.read_bytes() for p in found)
    launcher = load_launcher(REPO / "packaging" / "launcher" / "oso_launcher.py", "oso_launcher_for_bytecode")
    assert launcher.bundled_bytecode(builder.stage)
    (short / "os_optics_lens" / "broken.py").write_text("def (\n", encoding="utf-8")
    with pytest.raises(oso_bundle.BuildError, match="compileall"):
        builder.python_bytecode()


def test_pruned_app_folders_leave_the_bundle_and_the_measured_depth(tmp_path):
    """PRUNED_APP_PATHS leave the installed app (the rest of their package stays) and the deepest path the build
    records (check_paths: max_relative_path) is measured after pruning; a path the runtime no longer installs is
    skipped."""
    stage = tmp_path / "OSO"
    app = stage / "app"
    for rel in oso_bundle.PRUNED_APP_PATHS:
        deep = app / rel / ("x" * 60 + ".md")
        deep.parent.mkdir(parents=True)
        deep.write_text("x", encoding="utf-8")
        (app / rel).parent.joinpath("kept.js").write_text("x", encoding="utf-8")
    (app / "node_modules" / "shallow.js").write_text("x", encoding="utf-8")
    deepest_before = max(len(p.relative_to(stage).as_posix()) for p in stage.rglob("*"))

    assert oso_bundle.prune_app_paths(app) == list(oso_bundle.PRUNED_APP_PATHS)
    for rel in oso_bundle.PRUNED_APP_PATHS:
        assert not (app / rel).exists() and (app / rel).parent.joinpath("kept.js").is_file()
    assert oso_bundle.prune_app_paths(app) == []  # nothing left to prune: skipped, not an error

    builder = oso_bundle.BundleBuilder.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.computed = stage, True, {}
    builder.check_paths()
    assert builder.computed["max_relative_path"] == max(len(p.relative_to(stage).as_posix()) for p in stage.rglob("*"))
    assert builder.computed["max_relative_path"] < deepest_before


def test_names_the_desktop_packager_drops_are_refused_and_the_starter_workspace_ships_none(tmp_path):
    """A file named like PACKAGER_DROPPED_NAMES is missing from the installed desktop app (its packager skips it), so
    the app would fail its own SHA256SUMS check: check_paths refuses such a file anywhere in the bundle, and the starter
    workspace the build copies holds none (its folders that only held one are created by the launcher instead)."""
    stage = tmp_path / "OSO"
    (stage / "app" / "node_modules" / "pkg").mkdir(parents=True)
    (stage / "app" / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
    builder = oso_bundle.BundleBuilder.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.windows, builder.computed = stage, False, {}
    builder.check_paths()  # nothing dropped: passes
    for name in oso_bundle.PACKAGER_DROPPED_NAMES:
        (stage / "workspace" / "results").mkdir(parents=True, exist_ok=True)
        placeholder = stage / "workspace" / "results" / name
        placeholder.write_text("", encoding="utf-8")
        with pytest.raises(oso_bundle.BuildError, match="the desktop packager drops"):
            builder.check_paths()
        placeholder.unlink()

    builder.stage = tmp_path / "staged"
    builder.workspace_and_data()
    assert (builder.stage / "workspace" / "scripts").is_dir()
    assert not [p for p in builder.stage.rglob("*") if p.name in oso_bundle.PACKAGER_DROPPED_NAMES]
    builder.check_paths()


def load_launcher(path, name):
    """The launcher module at ``path`` (a bundle's app/launcher/oso_launcher.py), loaded the way it runs there."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_headless_sources(sources, *, broken=None):
    (sources / "composition").mkdir(parents=True, exist_ok=True)
    contract = {"overlays": {"headless": ["os-optics-headless.patch.yml"]}} if broken != "contract" else {}
    (sources / "composition" / "launcher-environment.json").write_text(json.dumps(contract), encoding="utf-8")
    (sources / "plugins").mkdir(exist_ok=True)
    with tarfile.open(sources / "plugins" / LOCK["harness"]["plugin"]["tarball"], "w:gz") as archive:
        for name in oso_bundle.HEADLESS_FILES:
            if name.endswith(".mjs") and broken == "missing":
                continue
            member = tarfile.TarInfo(f"package/lib/{name}")
            content = f"packaged {name}".encode()
            member.size = len(content)
            if name.endswith(".mjs"):
                if broken == "link":
                    member.type = tarfile.SYMTYPE
                    member.linkname = "index.js"
                    member.size = 0
                elif broken == "empty":
                    member.size = 0
                elif broken == "duplicate":
                    archive.addfile(member, io.BytesIO(content))
            archive.addfile(member, io.BytesIO(content))


@pytest.mark.parametrize("broken", ["contract", "missing", "link", "empty", "duplicate"])
def test_missing_or_ambiguous_headless_runtime_blocks_a_bundle(tmp_path, broken):
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.lock, builder.sources_dir = tmp_path / "app-test", LOCK, tmp_path / "sources"
    write_headless_sources(builder.sources_dir, broken=broken)
    with pytest.raises(oso_bundle.BuildError, match="headless"):
        builder.composition_and_launchers()


@pytest.mark.parametrize("members", [0, 1, 2])
def test_the_run_host_ships_beside_the_driver_only_when_the_harness_has_it(tmp_path, members):
    """An older pinned harness has no run host and still builds; one that has it puts it beside the driver, where no
    overlay of the bundle names it; two copies are ambiguous."""
    name = oso_bundle.OPTIONAL_HEADLESS_FILES[0]
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.lock, builder.sources_dir = tmp_path / "app-test", LOCK, tmp_path / "sources"
    builder.spec = next(iter(oso_bundle.target_specs(LOCK).values()))
    write_headless_sources(builder.sources_dir)
    packed = builder.sources_dir / "plugins" / LOCK["harness"]["plugin"]["tarball"]
    with tarfile.open(packed, "w:gz") as archive:
        for file in (*oso_bundle.HEADLESS_FILES, *[name] * members):
            content = f"packaged {file}".encode()
            member = tarfile.TarInfo(f"package/lib/{file}")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    if members == 2:
        with pytest.raises(oso_bundle.BuildError, match="os-optics-run-host"):
            builder.composition_and_launchers()
        return
    builder.composition_and_launchers()
    composition = builder.stage / "app" / "composition"
    assert (composition / name).is_file() == bool(members)
    assert f"app/composition/{name}" not in oso_bundle.LAYOUT_COMMON
    assert name not in (composition / "launcher-environment.json").read_text(encoding="utf-8")


def test_a_built_payload_has_the_import_tools_the_launcher_resolves(tmp_path):
    """The build copies the launcher's files into app/launcher/, and the launcher shipped there finds its import tools
    (import_tools: the bundled Node.js, the helper beside itself, app/node_modules/yaml) in a bundle the layout check
    passes; each tool it resolves that is taken away is named by the layout check as well as by the launcher, so a
    payload without the helper or without yaml cannot be built (os-optics-agent C3: no "helper-missing" imports).
    The bundle is one for this host's OS (the launcher resolves the layout of the OS it runs on: runtime/node/node.exe
    on Windows, runtime/node/bin/node elsewhere)."""
    host_os = "linux" if sys.platform.startswith("linux") else sys.platform
    target = next(name for name, spec in sorted(oso_bundle.TARGETS.items()) if spec["os"] == host_os)
    root = fake_bundle(tmp_path / f"OSO-0.1.0-{target}", target)
    (root / "versions.lock.json").write_text(json.dumps(LOCK), encoding="utf-8")
    version = LOCK["harness"]["plugin"]["version"]
    # the build's own step writes app/launcher and app/composition (the skeleton's placeholders go first)
    for rel in ("app/launcher", "app/composition"):
        for path in sorted((root / rel).rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        (root / rel).rmdir()
    (tmp_path / "sources" / "composition").mkdir(parents=True)
    write_headless_sources(tmp_path / "sources")
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.lock, builder.sources_dir = root, LOCK, tmp_path / "sources"
    builder.spec = oso_bundle.target_specs(LOCK)[target]
    builder.composition_and_launchers()
    for name in oso_bundle.HEADLESS_FILES:
        assert (root / "app" / "composition" / name).read_bytes() == f"packaged {name}".encode()
        assert f"app/composition/{name}" in oso_bundle.LAYOUT_COMMON
    for name in os.listdir(REPO / "packaging" / "launcher"):
        if (root / "app" / "launcher" / name).exists():
            assert (root / "app" / "launcher" / name).read_bytes() == \
                (REPO / "packaging" / "launcher" / name).read_bytes(), name

    launcher = load_launcher(root / "app" / "launcher" / "oso_launcher.py", "oso_launcher_in_payload")
    bundle = launcher.Bundle(root)
    assert oso_bundle.layout_problems(root, target, version) == []
    assert launcher.import_tools_missing(bundle) == []
    node, helper, yaml_dir = launcher.import_tools(bundle)
    # the npm packages check-lock requires of the app lockfile are the ones the launcher loads
    assert yaml_dir.parent == root / "app" / "node_modules"
    assert yaml_dir.name in oso_bundle.LAUNCHER_NPM_PACKAGES
    resolved = {"node": node, "helper": helper, "yaml": yaml_dir / "package.json"}
    for what, path in resolved.items():
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        assert f"missing {rel}" not in oso_bundle.layout_problems(root, target, version), what
        kept = path.read_bytes()
        path.unlink()
        assert launcher.import_tools_missing(bundle) == [what]
        assert f"missing {rel}" in oso_bundle.layout_problems(root, target, version), what
        path.write_bytes(kept)
    assert launcher.import_tools_missing(bundle) == []


def test_the_app_lockfile_installs_the_launchers_npm_packages_where_the_launcher_loads_them():
    """The import helper loads `yaml` from app/node_modules/yaml, which the app gets only through the runtime's own
    dependencies: check-lock requires the app lockfile to install it there as a runtime package (npm ci --omit=dev
    keeps it), and refuses a lockfile that nests it, drops it or marks it dev."""
    lockfile = json.loads((REPO / LOCK["dsh"]["lockfile"]).read_text(encoding="utf-8"))
    assert oso_bundle.launcher_npm_problems(lockfile, "app lockfile") == []
    for name in oso_bundle.LAUNCHER_NPM_PACKAGES:
        entry = lockfile["packages"][f"node_modules/{name}"]
        nested = {k: v for k, v in lockfile["packages"].items() if k != f"node_modules/{name}"}
        nested[f"node_modules/some-parent/node_modules/{name}"] = entry
        dev = {**lockfile["packages"], f"node_modules/{name}": {**entry, "dev": True}}
        for broken in (nested, dev):
            problems = oso_bundle.launcher_npm_problems({**lockfile, "packages": broken}, "app lockfile")
            assert any(name in p for p in problems), broken.get(f"node_modules/{name}")


def test_private_team_defaults_precede_user_settings_and_survive_partial_overrides(tmp_path):
    app = tmp_path / "app"
    runtime = app / "node_modules/@deepseek-ai"
    schema = runtime / "dsh-subagent/lib/index.js"
    layer = runtime / "dsh-headless/cordis.patch.yml"
    schema.parent.mkdir(parents=True)
    layer.parent.mkdir()
    layer.write_text("- id: headless-runner\n", encoding="utf-8")
    schema.write_text(
        "maxDepth: z.number().step(1).min(0).max(Number.MAX_SAFE_INTEGER).default(1).volatile(),\n"
        "maxActiveSubagents: z.number().step(1).min(1).max(Number.MAX_SAFE_INTEGER).default(8).volatile()",
        encoding="utf-8")
    composition = tmp_path / "composition"
    composition.mkdir()
    patch = composition / "os-optics-defaults.patch.yml"
    # Use another capacity to check the build follows the pinned Harness.
    rows = "# generated\n- id: subagent\n  config:\n    maxDepth: 3\n    maxActiveSubagents: 11\n"
    patch.write_text(rows, encoding="utf-8")
    oso_bundle.apply_team_defaults(app, composition)
    assert layer.read_text(encoding="utf-8") == "- id: headless-runner\n\n" + rows
    changed = schema.read_text(encoding="utf-8")
    assert ".default(3).volatile()" in changed and ".default(11).volatile()" in changed
    with pytest.raises(oso_bundle.BuildError, match="schema"):
        oso_bundle.apply_team_defaults(app, composition)
    patch.write_text(rows.replace("11", "0"), encoding="utf-8")
    with pytest.raises(oso_bundle.BuildError, match="unexpected subagent defaults"):
        oso_bundle.apply_team_defaults(app, composition)
