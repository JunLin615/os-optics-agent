"""The OS Optics launchers' child environment: private runtime paths, no PYTHONHOME, the merged proxy bypass list."""
from __future__ import annotations

import contextlib
import importlib.util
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
spec = importlib.util.spec_from_file_location("oso_launcher", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)

ROOT = Path("/opt/OSO-0.1.0-linux-x64")
DATA = ROOT / "data"


def env_for(inherited, os_name="linux", lan_hosts=()):
    return oso_launcher.child_environment(inherited, root=ROOT, data=DATA, os_name=os_name, lan_hosts=list(lan_hosts),
                                          version="0.1.0")


# ------------------------------------------------------------------------------------------------- NO_PROXY

def test_inherited_entries_come_first_then_loopback_then_lan_hosts():
    merged = oso_launcher.merge_no_proxy(["corp.example, .intra.example", None], ["10.0.0.12", "gpu-node"])
    assert merged == "corp.example,.intra.example,127.0.0.1,localhost,10.0.0.12,gpu-node"


def test_duplicates_are_dropped_case_insensitively():
    merged = oso_launcher.merge_no_proxy(["LOCALHOST,a.example", "a.EXAMPLE,b.example"], ["localhost", "B.example"])
    assert merged == "LOCALHOST,a.example,b.example,127.0.0.1"


def test_an_empty_environment_still_bypasses_loopback():
    assert oso_launcher.merge_no_proxy([None, ""]) == "127.0.0.1,localhost"
    assert oso_launcher.merge_no_proxy(["*"]) == "*,127.0.0.1,localhost"


@pytest.mark.parametrize("host, lan", [
    ("10.1.2.3", True), ("192.168.0.5", True), ("172.16.9.9", True), ("127.0.0.1", True), ("[::1]", True),
    ("fe80::1", True), ("gpu-node", True), ("box.local", True), ("vllm.lan", True), ("x.internal", True),
    ("8.8.8.8", False), ("api.deepseek.com", False), ("example.org", False), ("", False),
])
def test_only_non_public_hosts_are_bypassed_automatically(host, lan):
    assert oso_launcher.is_lan_host(host) is lan


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_farema_assignment_survives_launch_without_stale_host_values(platform):
    profile = '{"mission_review":"full_history"}'
    assert "OS_OPTICS_FAREMA" not in env_for({}, os_name=platform)
    env = env_for({"OS_OPTICS_FAREMA": profile, "DSH_OSO_FAREMA": '{"team_arch":"off"}'}, os_name=platform)
    assert env["OS_OPTICS_FAREMA"] == profile
    assert "DSH_OSO_FAREMA" not in env


def test_model_hosts_come_from_the_models_page_layer():
    layer = """- id: llm-pi-ai
  config:
    providers:
      lan-vllm:
        baseURL: http://10.20.30.40:8000/v1
      cloud:
        baseURL: 'https://api.example.com/v1'
      ollama:
        baseUrl: "http://gpu-box:11434/v1"  # comment
"""
    assert oso_launcher.configured_model_hosts([layer]) == ["10.20.30.40", "gpu-box"]


def test_the_host_list_file_format():
    text = "# LAN hosts\n10.0.0.1\n gpu-a, gpu-b  # two on a line\n\n"
    assert oso_launcher.read_host_list(text) == ["10.0.0.1", "gpu-a", "gpu-b"]


def test_posix_children_get_both_spellings():
    env = env_for({"no_proxy": "corp.example", "HTTPS_PROXY": "http://proxy:3128"}, lan_hosts=["10.0.0.9"])
    assert env["NO_PROXY"] == env["no_proxy"] == "corp.example,127.0.0.1,localhost,10.0.0.9"
    assert env["HTTPS_PROXY"] == "http://proxy:3128"  # other destinations keep the caller's proxy


def test_windows_children_get_one_case_insensitive_entry():
    env = env_for({"No_Proxy": "corp.example", "Path": r"C:\Windows"}, os_name="win32")
    assert [k for k in env if k.upper() == "NO_PROXY"] == ["NO_PROXY"]
    assert env["NO_PROXY"] == "corp.example,127.0.0.1,localhost"
    assert env["Path"].endswith(r"C:\Windows") and "PATH" not in env
    assert env["TEMP"] == env["TMP"] == str(DATA / "tmp")


def test_windows_tools_run_one_blas_thread_unless_the_caller_chose_a_count():
    """Each OpenBLAS thread reserves its buffer when numpy or scipy is imported, and Windows counts that against the
    commit limit at once: a tool process with a thread per logical CPU commits several hundred MB it never uses."""
    assert env_for({"Path": r"C:\Windows"}, os_name="win32")["OPENBLAS_NUM_THREADS"] == "1"
    chosen = env_for({"Path": r"C:\Windows", "OpenBLAS_Num_Threads": "4"}, os_name="win32")
    assert {k: v for k, v in chosen.items() if k.upper() == "OPENBLAS_NUM_THREADS"} == {"OpenBLAS_Num_Threads": "4"}
    assert "OPENBLAS_NUM_THREADS" not in env_for({"PATH": "/usr/bin"})  # POSIX reserves lazily: unchanged
def test_ordinary_runs_feed_the_live_view_unless_the_caller_turned_it_off():
    """bin/os-optics hands "project run ... --out-dir D" to the Kit's live feed where this variable is set."""
    assert env_for({"PATH": "/usr/bin"})["OS_OPTICS_KIT_LIVE_AUTO"] == "1"
    assert env_for({"Path": r"C:\Windows"}, os_name="win32")["OS_OPTICS_KIT_LIVE_AUTO"] == "1"
    assert env_for({"PATH": "/usr/bin", "OS_OPTICS_KIT_LIVE_AUTO": "0"})["OS_OPTICS_KIT_LIVE_AUTO"] == "0"


# ------------------------------------------------------------------------------------------------- the rest

def test_private_runtime_paths_and_settings():
    env = env_for({"HOME": "/home/u", "PATH": "/usr/bin"})
    assert env["DSH_HOME"] == str(DATA / "dsh")
    assert env["DSH_AGENTS_HOME"] == str(DATA / "agents")
    assert env["TMPDIR"] == str(DATA / "tmp")
    assert env["DSH_TELEMETRY_DISABLED"] == "1"
    assert env["OPENSCI_CATALOG_DIR"] == str(DATA / "opensci" / "catalog")
    assert env["OPENSCI_CATALOG_CHECK_INTERVAL"] == "3600"
    assert env["OS_OPTICS_OFFLINE_MODE"] == "online"
    assert env["PYTHONNOUSERSITE"] == "1" and env["PIP_NO_INDEX"] == "1"
    assert env["PIP_FIND_LINKS"] == str(ROOT / "wheels")
    assert env["MPLBACKEND"] == "Agg" and env["MPLCONFIGDIR"] == str(DATA / "mpl")
    assert env["OS_OPTICS_PRODUCT"] == "OS Optics" and env["OS_OPTICS_VERSION"] == "0.1.0"
    path = env["PATH"].split(os.pathsep)
    assert path[0] == str(ROOT / "bin") and path[-1] == "/usr/bin"


def test_redirecting_variables_never_reach_a_child():
    inherited = {name: "x" for name in oso_launcher.SCRUBBED} | {
        "DSH_PERMISSION_MODE": "ask", "DSH_TELEMETRY_OTLP_URL": "http://collector", "XDG_RUNTIME_DIR": "/run/u",
        "PI_CACHE_RETENTION": "long", "PATH": "/usr/bin"}
    env = env_for(inherited)
    for name in [*oso_launcher.SCRUBBED, "DSH_PERMISSION_MODE", "DSH_TELEMETRY_OTLP_URL", "XDG_RUNTIME_DIR",
                 "PI_CACHE_RETENTION"]:
        assert name not in env, name
    assert "PYTHONHOME" not in env


def test_a_separate_dsh_npm_or_pnpm_setup_never_reaches_a_child():
    """Isolation from a separate DeepSeek Harness install: every inherited DSH_*, npm_config_* / NPM_CONFIG_* and
    PNPM_* variable is dropped; only the launcher's own DSH_* values are set."""
    inherited = {"DSH_HOME": "/home/u/.dsh", "DSH_PROFILE": "web", "DSH_AGENTS_HOME": "/home/u/.agents",
                 "DSH_BUNDLED_SKILL_DIR": "/home/u/skills", "dsh_bundled_skill_dir": "/x",
                 "DSH_TELEMETRY_DISABLED": "0", "Dsh_Plugin_Dir": "/x", "npm_config_prefix": "/home/u/.npm-global",
                 "NPM_CONFIG_USERCONFIG": "/home/u/.npmrc", "npm_config_registry": "https://registry.example",
                 "PNPM_HOME": "/home/u/.local/share/pnpm", "pnpm_store_dir": "/x", "NODE_ENV": "production",
                 "PATH": "/usr/bin"}
    for os_name in ("linux", "darwin", "win32"):
        env = env_for(inherited, os_name=os_name)
        dsh = {k: v for k, v in env.items() if k.upper().startswith("DSH_")}
        assert dsh == {"DSH_HOME": str(DATA / "dsh"), "DSH_AGENTS_HOME": str(DATA / "agents"),
                       "DSH_BUNDLED_SKILL_DIR": str(ROOT / "app" / "skills"),
                       **oso_launcher.DEFAULT_CONTRACT["set"]}, os_name
        npm = {k: v for k, v in env.items() if k.upper().startswith(("NPM_CONFIG_", "PNPM_"))}
        assert npm == {"npm_config_userconfig": str(DATA / "xdg" / "config" / "npmrc")}, os_name  # only our own
        assert env["NODE_ENV"] == "production"  # unrelated settings are kept


def test_the_official_skills_are_the_bundled_skill_root_outside_the_data_folder():
    """os-optics-agent#15: DSH reads the official skills from app/skills (its bundled root, after the project's, the
    preset's and the user's skills); the user's skill folders stay in the data folder."""
    for os_name in ("linux", "darwin", "win32"):
        env = env_for({"DSH_BUNDLED_SKILL_DIR": "/elsewhere", "PATH": "/usr/bin"}, os_name=os_name)
        assert env["DSH_BUNDLED_SKILL_DIR"] == str(ROOT / "app" / "skills"), os_name
        assert not Path(env["DSH_BUNDLED_SKILL_DIR"]).is_relative_to(DATA)
        assert [k for k in env if k.upper() == "DSH_BUNDLED_SKILL_DIR"] == ["DSH_BUNDLED_SKILL_DIR"]


def test_the_kits_user_skills_are_the_runtimes_user_skill_folder():
    """os-optics-agent#12: ``os-optics-kit team skill new --scope user`` writes where the runtime lists the user's own
    skills, in the data folder that upgrades keep; a caller's own setting never redirects it."""
    for os_name in ("linux", "darwin", "win32"):
        env = env_for({"OS_OPTICS_USER_SKILLS": "/elsewhere", "os_optics_user_skills": "/x", "PATH": "/usr/bin"},
                      os_name=os_name)
        assert env["OS_OPTICS_USER_SKILLS"] == str(DATA / "dsh" / "skills") == str(Path(env["DSH_HOME"]) / "skills")
        assert [k for k in env if k.upper() == "OS_OPTICS_USER_SKILLS"] == ["OS_OPTICS_USER_SKILLS"], os_name
        assert oso_launcher.KIT_USER_SKILLS in oso_launcher.USER_SKILL_DIRS


def test_the_design_mode_is_the_data_folders_kit_settings():
    """os-optics-agent#12: the workbench header and ``os-optics-kit mode`` share one settings file in the data folder,
    which upgrades and --import-data keep; a caller's own file or a forced mode never reaches a child."""
    for os_name in ("linux", "darwin", "win32"):
        env = env_for({"OS_OPTICS_USER_SETTINGS": "/elsewhere.json", "os_optics_design_mode": "user-directed",
                       "OS_OPTICS_DESIGN_MODE": "autonomous", "PATH": "/usr/bin"}, os_name=os_name)
        assert env["OS_OPTICS_USER_SETTINGS"] == str(DATA / "oso" / "settings.json"), os_name
        assert [k for k in env if k.upper() == "OS_OPTICS_USER_SETTINGS"] == ["OS_OPTICS_USER_SETTINGS"], os_name
        assert not [k for k in env if k.upper() == "OS_OPTICS_DESIGN_MODE"], os_name
    assert oso_launcher.KIT_USER_SETTINGS in oso_launcher.IMPORT_ROOTS
    assert not oso_launcher.is_managed(oso_launcher.KIT_USER_SETTINGS)


def test_lens_guidance_override_reaches_children_independently_of_the_index():
    for os_name in ("linux", "darwin", "win32"):
        for value in ("on", "off"):
            env = env_for({"OS_OPTICS_LENS_GUIDANCE": value, "OS_OPTICS_LENS_INDEX": "/other/index.sqlite",
                           "PATH": "/usr/bin"}, os_name=os_name)
            assert env["OS_OPTICS_LENS_GUIDANCE"] == value
            assert "OS_OPTICS_LENS_INDEX" not in env
            assert env["OS_OPTICS_USER_SETTINGS"] == str(DATA / "oso" / "settings.json")


def test_a_callers_lens_index_never_reaches_a_child():
    """os-optics-agent#118: like the Kit's settings (KIT_SCRUBBED), the caller's OS_OPTICS_LENS_INDEX would point every
    child's os-optics-lens at another index; it is dropped, in any letter case."""
    for os_name in ("linux", "darwin", "win32"):
        env = env_for({"OS_OPTICS_LENS_INDEX": "/elsewhere/index.sqlite", "os_optics_lens_index": "/x",
                       "PATH": "/usr/bin"}, os_name=os_name)
        assert not [k for k in env if k.upper() == "OS_OPTICS_LENS_INDEX"], os_name
    assert "OS_OPTICS_LENS_INDEX" in oso_launcher.LENS_SCRUBBED


def test_windows_appdata_points_into_data_and_the_home_stays_the_users():
    """npm and pnpm keep global state under (LOCAL)APPDATA: both point into the data folder. USERPROFILE (Node's
    os.homedir() on Windows) stays the user's: the workspace picker and ``~`` reach the user's own files."""
    env = env_for({"UserProfile": r"C:\Users\u", "AppData": r"C:\Users\u\AppData\Roaming",
                   "LOCALAPPDATA": r"C:\Users\u\AppData\Local", "Path": r"C:\Windows"}, os_name="win32")
    assert env["UserProfile"] == r"C:\Users\u" and "HOME" not in env
    assert env["AppData"] == str(DATA / "appdata") and env["LOCALAPPDATA"] == str(DATA / "localappdata")
    for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        assert len([k for k in env if k.upper() == name]) == 1, name
    posix = env_for({"HOME": "/home/u", "PATH": "/usr/bin"})
    assert "USERPROFILE" not in posix and "APPDATA" not in posix and posix["HOME"] == "/home/u"


#: Where the pinned runtime and the bundled tools would read or write another installation's settings when only the
#: home folder told them where: every one is named explicitly (observed in @deepseek-ai/dsh 0.2.2-rc.5 and 0.3.0-rc.2:
#: dsh-home-paths resolves DSH_HOME and DSH_AGENTS_HOME before ~/.dsh and ~/.agents; observed in 0.3.0-rc.2: the
#: Connectors import (client-ui-connectors scanImports) reads Claude Code's .claude.json from CLAUDE_CONFIG_DIR, else
#: the home folder, and Codex's config.toml from CODEX_HOME, else ~/.codex; pnpm reads npm_config_userconfig before
#: ~/.npmrc and XDG_*_HOME first; pip reads PIP_CONFIG_FILE; the Kit reads OS_OPTICS_USER_*; matplotlib MPLCONFIGDIR).
PRODUCT_STATE = {"DSH_HOME": "dsh", "DSH_AGENTS_HOME": "agents", "npm_config_userconfig": "xdg/config/npmrc",
                 "XDG_CONFIG_HOME": "xdg/config", "XDG_DATA_HOME": "xdg/data", "XDG_CACHE_HOME": "xdg/cache",
                 "XDG_STATE_HOME": "xdg/state", "MPLCONFIGDIR": "mpl", "OS_OPTICS_USER_SKILLS": "dsh/skills",
                 "OS_OPTICS_USER_SETTINGS": "oso/settings.json", "OPENSCI_CATALOG_DIR": "opensci/catalog",
                 "TMPDIR": "tmp"} | oso_launcher.FOREIGN_HOMES


@pytest.mark.parametrize("os_name", ["linux", "darwin", "win32"])
def test_the_home_stays_the_users_and_every_product_setting_is_named(os_name):
    """The decision of 2026-12-15 (lane AN): HOME/USERPROFILE are no longer redirected into the data folder, which put
    the workspace picker's start, ``~`` in the agent's paths and terminal, git and the user's fonts in an internal
    folder. Isolation from another DeepSeek Harness or agent installation never depended on it: every setting the
    runtime would otherwise find under the home folder is named explicitly, whatever the caller set."""
    home = r"C:\Users\u" if os_name == "win32" else "/home/u"
    hostile = {name: f"{home}/elsewhere" for name in PRODUCT_STATE} | {"NPM_CONFIG_USERCONFIG": f"{home}/.npmrc",
                                                                       "PIP_CONFIG_FILE": f"{home}/pip.conf"}
    env = env_for(hostile | {("USERPROFILE" if os_name == "win32" else "HOME"): home, "PATH": "/usr/bin"},
                  os_name=os_name)
    assert env["USERPROFILE" if os_name == "win32" else "HOME"] == home
    for name, rel in PRODUCT_STATE.items():
        assert env[name] == str(DATA.joinpath(*rel.split("/"))), name
    assert env["PIP_CONFIG_FILE"] == os.devnull and env["PYTHONNOUSERSITE"] == "1"
    assert not any(value.startswith(f"{home}/") for value in env.values() if value != env.get("PATH"))


@pytest.mark.parametrize("os_name", ["linux", "darwin", "win32"])
def test_where_python_caches_bytecode(os_name):
    """A data folder inside the program folder (the portable archive): no mirrored PYTHONPYCACHEPREFIX, which repeats
    the whole folder path (2 x the folder path + the module path) and passes Windows MAX_PATH long before the bundle's
    own files do; a caller's is dropped and Python caches beside the modules. A separate data folder (the desktop
    app's per-user folder, OSO_DATA_DIR): the cache goes there, so a read-only or signed program folder is never
    written. A bundle that ships unchecked-hash bytecode: nothing is written anywhere (PYTHONDONTWRITEBYTECODE)."""
    inherited = {"PYTHONPYCACHEPREFIX": "/elsewhere", "PATH": "/usr/bin"}
    separate = Path("/home/u/.local/share/os-optics")
    portable = env_for(inherited, os_name=os_name)
    assert "PYTHONPYCACHEPREFIX" not in portable and "PYTHONDONTWRITEBYTECODE" not in portable
    desktop = oso_launcher.child_environment(inherited, root=ROOT, data=separate, os_name=os_name)
    assert desktop["PYTHONPYCACHEPREFIX"] == str(separate / oso_launcher.PYCACHE_DIR)
    assert "PYTHONDONTWRITEBYTECODE" not in desktop
    for data in (DATA, separate):
        shipped = oso_launcher.child_environment(inherited, root=ROOT, data=data, os_name=os_name, bytecode=True)
        assert shipped["PYTHONDONTWRITEBYTECODE"] == "1" and "PYTHONPYCACHEPREFIX" not in shipped
    assert "pycache" not in oso_launcher.PRIVATE_DIRS and "home" not in oso_launcher.PRIVATE_DIRS
    assert not any(root.startswith(oso_launcher.PYCACHE_DIR) for root in oso_launcher.IMPORT_ROOTS)


@pytest.mark.parametrize("layout", ["portable", "separate"])
def test_python_never_writes_into_the_program_folder_of_a_separate_data_folder(tmp_path, layout):
    """With the real Python: an import under a desktop layout (separate data folder) leaves the program folder as it
    was and caches in the data folder; the portable layout caches beside the module, inside its own folder."""
    root = tmp_path / "program"
    module = root / "runtime" / "python" / "lib" / "oso_probe_module.py"
    module.parent.mkdir(parents=True)
    module.write_text("VALUE = 7\n", encoding="utf-8")
    data = root / "data" if layout == "portable" else tmp_path / "per-user" / "OS Optics"
    inherited = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "LANG")}
    env = oso_launcher.child_environment(inherited, root=root, data=data, os_name=sys.platform)
    env = {k: v for k, v in env.items() if not k.upper().startswith(("LD_LIBRARY_PATH",))}
    out = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import oso_probe_module;"
                          " print(oso_probe_module.VALUE)", str(module.parent)],
                         env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "7", out.stderr
    beside = list((module.parent / "__pycache__").glob("oso_probe_module.*.pyc"))
    cached = list((data / oso_launcher.PYCACHE_DIR).rglob("oso_probe_module.*.pyc"))
    if layout == "portable":
        assert beside and not cached
    else:
        assert not beside and cached
        assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == [
            "runtime", "runtime/python", "runtime/python/lib", "runtime/python/lib/oso_probe_module.py"]


def fake_python_tree(root: Path, windows: bool, mode) -> Path:
    """A bundle's runtime/python with the standard library's os module and the Kit's package compiled in ``mode``
    (py_compile.PycInvalidationMode, or None for no bytecode)."""
    import py_compile
    stdlib = root / "runtime" / "python" / ("Lib" if windows else "lib/python3.12")
    kit = stdlib / "site-packages" / "os_optics_kit"
    for source in (stdlib / "os.py", kit / "__init__.py"):
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("VALUE = 1\n", encoding="utf-8")
        if mode is not None:
            py_compile.compile(str(source), cfile=str(source.parent / "__pycache__" / f"{source.stem}.cpython-312.pyc"),
                               invalidation_mode=mode, doraise=True)
    return root


@pytest.mark.parametrize("windows", [False, True], ids=["posix-layout", "windows-layout"])
def test_shipped_bytecode_is_recognised_only_in_unchecked_hash_mode(tmp_path, windows):
    """Only unchecked-hash bytecode is valid whatever times an extraction gives the files; timestamp-based .pyc files
    may be stale after one, and Python must then be free to write fresh ones."""
    import py_compile
    modes = {"unchecked": py_compile.PycInvalidationMode.UNCHECKED_HASH,
             "checked": py_compile.PycInvalidationMode.CHECKED_HASH,
             "timestamp": py_compile.PycInvalidationMode.TIMESTAMP, "none": None}
    found = {name: oso_launcher.bundled_bytecode(fake_python_tree(tmp_path / name, windows, mode))
             for name, mode in modes.items()}
    assert found == {"unchecked": True, "checked": False, "timestamp": False, "none": False}
    bundle = oso_launcher.Bundle(tmp_path / "unchecked")
    assert bundle.environment({"PATH": "/usr/bin"})["PYTHONDONTWRITEBYTECODE"] == "1"
    assert "PYTHONDONTWRITEBYTECODE" not in oso_launcher.Bundle(tmp_path / "none").environment({"PATH": "/usr/bin"})


@pytest.mark.parametrize("layout", ["portable", "separate", "shipped"])
def test_the_launcher_process_itself_follows_the_same_bytecode_rule(tmp_path, layout):
    """``python -I`` ignores PYTHONPYCACHEPREFIX: the launcher, run as a program, sets its own process's rule once it
    knows the data folder (and writes nothing before that)."""
    root = tmp_path / "program"
    if layout == "shipped":
        fake_python_tree(root, sys.platform == "win32", __import__("py_compile").PycInvalidationMode.UNCHECKED_HASH)
    root.mkdir(exist_ok=True)
    data = root / "data" if layout == "portable" else tmp_path / "per-user" / "OS Optics"
    probe = ("import runpy, sys\n"
             "sys.argv = [sys.argv[1], '--print-env', '--data-dir', sys.argv[2]]\n"
             "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
             "except SystemExit:\n    pass\n"
             "print('RULE', sys.dont_write_bytecode, sys.pycache_prefix, file=sys.stderr)\n")
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "LANG")} | {
        "OSO_ROOT": str(root)}
    out = subprocess.run([sys.executable, "-I", "-c", probe, str(LAUNCHER_DIR / "oso_launcher.py"), str(data)],
                         env=env, capture_output=True, text=True, timeout=60)
    [rule] = [line for line in out.stderr.splitlines() if line.startswith("RULE ")]
    expected = {"portable": "RULE False None", "shipped": "RULE True None",
                "separate": f"RULE False {data / oso_launcher.PYCACHE_DIR}"}[layout]
    assert rule == expected, out.stderr
    printed = json.loads(out.stdout)
    assert printed.get("PYTHONPYCACHEPREFIX") == (str(data / oso_launcher.PYCACHE_DIR) if layout == "separate"
                                                   else None)


@pytest.mark.parametrize("os_name", ["linux", "darwin", "win32"])
def test_other_agents_settings_are_never_found_through_the_home_folder(os_name):
    """The runtime's Connectors import reads Claude Code's, Codex's and (since dsh 0.4) Kimi Code's MCP servers from
    CLAUDE_CONFIG_DIR, CODEX_HOME and KIMI_CODE_HOME, else from the home folder, which stays the user's: each points
    into the data folder (whatever the caller set),
    to folders OS Optics never fills; --import-data never copies them."""
    home = r"C:\Users\u" if os_name == "win32" else "/home/u"
    inherited = {"CLAUDE_CONFIG_DIR": f"{home}/.claude", "CODEX_HOME": f"{home}/.codex",
                 "KIMI_CODE_HOME": f"{home}/.kimi-code", "PATH": "/usr/bin",
                 ("USERPROFILE" if os_name == "win32" else "HOME"): home}
    env = env_for(inherited, os_name=os_name)
    assert set(oso_launcher.FOREIGN_HOMES) == {"CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME"}
    for name, rel in oso_launcher.FOREIGN_HOMES.items():
        assert env[name] == str(DATA.joinpath(*rel.split("/"))) and env[name].strip()  # an empty value counts as unset
    assert not any(rel.startswith(tuple(oso_launcher.IMPORT_ROOTS)) for rel in oso_launcher.FOREIGN_HOMES.values())


def test_the_linux_runtime_overlay_only_when_present(tmp_path):
    env = oso_launcher.child_environment({"PATH": "/usr/bin"}, root=tmp_path, data=tmp_path / "data", os_name="linux")
    assert "LD_LIBRARY_PATH" not in env
    (tmp_path / "runtime" / "lib").mkdir(parents=True)
    (tmp_path / "runtime" / "lib" / "libx.so").write_bytes(b"")
    env = oso_launcher.child_environment({"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/opt/lib"}, root=tmp_path,
                                         data=tmp_path / "data", os_name="linux")
    assert env["LD_LIBRARY_PATH"] == os.pathsep.join([str(tmp_path / "runtime" / "lib"), "/opt/lib"])


def test_overlays_follow_the_harness_contract(tmp_path):
    contract = oso_launcher.DEFAULT_CONTRACT
    web = oso_launcher.overlay_files(tmp_path, contract, profile="web", lan_only=True)
    assert [p.name for p in web] == ["os-optics.patch.yml", "os-optics-gui.patch.yml", "os-optics-team-gui.patch.yml",
                                     "lan-only.patch.yml", "lan-only-gui.patch.yml", "os-optics-identity.patch.yml"]
    headless = oso_launcher.overlay_files(tmp_path, contract, profile="headless", lan_only=False)
    assert [p.name for p in headless] == ["os-optics.patch.yml", "os-optics-headless.patch.yml"]
    lan = oso_launcher.overlay_files(tmp_path, contract, profile="headless", lan_only=True)
    assert [p.name for p in lan] == ["os-optics.patch.yml", "os-optics-headless.patch.yml", "lan-only.patch.yml"]


def test_headless_is_the_private_os_optics_driver_with_or_without_an_assignment(tmp_path, monkeypatch, capsys):
    from argparse import Namespace
    from types import SimpleNamespace

    root = tmp_path / "OS Optics"
    composition = root / "app" / "composition"
    composition.mkdir(parents=True)
    bundle = oso_launcher.Bundle(root)
    for name in ("os-optics.patch.yml", "os-optics-headless.patch.yml", "os-optics-headless.mjs", "lan-only.patch.yml"):
        (composition / name).write_text("fixture", encoding="utf-8")
    foreign = tmp_path / "other-dsh"
    foreign.mkdir()
    monkeypatch.setenv("DSH_HOME", str(foreign))
    monkeypatch.setenv("DSH_AGENTS_HOME", str(foreign))
    monkeypatch.setenv("DSH_PROFILE", "web")
    monkeypatch.setenv("DSH_OSO_FAREMA", "stale")
    monkeypatch.setenv("NODE_PATH", str(foreign))
    monkeypatch.setenv("PATH", str(foreign) + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(bundle, "prepare_data", lambda: {})
    monkeypatch.setattr(oso_launcher, "_keep_touching", lambda *args: None)
    calls = []

    def invoke(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=17)

    monkeypatch.setattr(oso_launcher, "run_task", lambda argv, **kwargs: invoke(argv, **kwargs).returncode)
    args, rest = Namespace(workspace=str(tmp_path), lan_only=True), ["--json", "--session-id", "s1", "-"]
    for raw in (None, '{"team_arch":"off"}'):
        if raw is None:
            monkeypatch.delenv("OS_OPTICS_FAREMA", raising=False)
        else:
            monkeypatch.setenv("OS_OPTICS_FAREMA", raw)
        assert oso_launcher.headless(bundle, args, rest) == 17
        argv, kwargs = calls[-1]
        assert argv[:4] == [str(bundle.node), str(bundle.dsh), "--profile", "headless"]
        assert bundle.node.is_relative_to(root) and bundle.dsh.is_relative_to(root)
        assert argv[4:-len(rest)] == [
            "--patch", str(composition / "os-optics.patch.yml"),
            "--patch", str(composition / "os-optics-headless.patch.yml"),
            "--patch", str(composition / "lan-only.patch.yml"),
        ]
        assert argv[-len(rest):] == rest
        assert kwargs["stdin"] is sys.stdin and kwargs["cwd"] == str(tmp_path.resolve())
        env = kwargs["env"]
        assert env["DSH_HOME"] == str(bundle.data / "dsh")
        assert env["DSH_AGENTS_HOME"] == str(bundle.data / "agents")
        assert not {"DSH_PROFILE", "DSH_OSO_FAREMA", "NODE_PATH"} & env.keys()
        assert env.get("OS_OPTICS_FAREMA") == raw
        assert not list((bundle.data / "oso" / "run").glob("headless-*.json"))
    assert len(calls) == 2
    assert oso_launcher.headless(bundle, args, ["--", "--help"]) == 17
    assert calls[-1][1]["stdin"] is sys.stdin and "stdout" not in calls[-1][1]
    monkeypatch.setattr(sys, "stdin", None)
    assert oso_launcher.headless(bundle, args, ["inline task"]) == 17
    assert calls[-1][1]["stdin"] == subprocess.DEVNULL

    def help_run(argv, **kwargs):
        assert argv[0] == str(bundle.node) and argv[-1] in ("-h", "--help")
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stdout"] == subprocess.PIPE
        return SimpleNamespace(returncode=0, stdout="Usage: dsh --profile headless\n  dsh --profile headless --json\n")

    monkeypatch.setattr(subprocess, "run", help_run)
    for flags in (["--help"], ["-h"], ["--json", "--help"]):
        assert oso_launcher.headless(bundle, args, flags) == 0
        text = capsys.readouterr().out
        assert "OS_OPTICS_FAREMA" in text and "dsh --profile" not in text
        assert text.count(oso_launcher.launcher_command() + " --headless") == 2
    assert not list(foreign.iterdir())


@pytest.mark.parametrize("raw, expected", [
    ("", "3600"), ("0", "0"), ("073", "073"), ("86400", "86400"), ("-1", "0"), ("1.5", "0"),
    ("later", "0"), (" 0", "0"), ("1\n", "0"), ("１", "0"), ("9" * 5000, "0"),
])
def test_windows_interval_overrides_are_case_insensitive_and_fail_closed(raw, expected):
    env = env_for({"OpenSci_Catalog_Check_Interval": raw, "OS_Optics_Offline_mode": "stale"}, os_name="win32")
    assert env["OPENSCI_CATALOG_CHECK_INTERVAL"] == expected
    assert env["OS_OPTICS_OFFLINE_MODE"] == "online"  # an interval of zero disables only automatic access
    assert "OpenSci_Catalog_Check_Interval" not in env and "OS_Optics_Offline_mode" not in env
    managed = env_for({"OPENSCI_CATALOG_CHECK_INTERVAL": raw, "Oso_Lan_Only": "1"}, os_name="win32")
    assert managed["OPENSCI_CATALOG_CHECK_INTERVAL"] == "0"
    assert managed["OS_OPTICS_OFFLINE_MODE"] == "managed" and managed["OSO_LAN_ONLY"] == "1"


@pytest.mark.parametrize("flags, markers, mode", [
    ([], [], "online"), ([], ["offline"], "offline"), ([], ["offline", "lan-only"], "managed"),
    (["--lan-only"], [], "managed"), (["--lan-only"], ["offline"], "managed"),
])
def test_print_env_reports_the_active_mode_and_deployment_override(tmp_path, flags, markers, mode):
    data = tmp_path / "user data"
    (data / "oso").mkdir(parents=True)
    for name in markers:
        (data / "oso" / name).touch()
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "LANG")} | {
        "OSO_ROOT": str(tmp_path), "OPENSCI_CATALOG_CHECK_INTERVAL": "120",
        "OPENSCI_CATALOG_URL": "http://catalog.lan", "OS_OPTICS_OFFLINE_MODE": "wrong"}
    result = subprocess.run([sys.executable, "-I", str(LAUNCHER_DIR / "oso_launcher.py"),
                             "--data-dir", str(data), *flags, "--print-env"], check=True, env=env,
                            capture_output=True, text=True, timeout=60)
    child = json.loads(result.stdout)
    assert child["OS_OPTICS_OFFLINE_MODE"] == mode
    assert child["OPENSCI_CATALOG_CHECK_INTERVAL"] == ("120" if mode == "online" else "0")
    assert (child.get("OSO_LAN_ONLY") == "1") == (mode != "online")
    assert child["OPENSCI_CATALOG_URL"] == env["OPENSCI_CATALOG_URL"]
    assert child["OS_OPTICS_DATA_DIR"] == str(data.resolve())


@pytest.mark.parametrize("switch", ["option", "file", "offline", "variable", None])
def test_every_lan_only_switch_applies_to_a_headless_task(tmp_path, monkeypatch, switch):
    folder = tmp_path / "app" / "composition"
    folder.mkdir(parents=True)
    for name in ("os-optics.patch.yml", oso_launcher.HEADLESS_PATCH, oso_launcher.HEADLESS_DRIVER):
        (folder / name).write_text("fixture", encoding="utf-8")
    (folder / "lan-only.patch.yml").write_text("fixture", encoding="utf-8")
    monkeypatch.delenv("OSO_LAN_ONLY", raising=False)
    monkeypatch.setenv("OPENSCI_CATALOG_CHECK_INTERVAL", "60")
    if switch in ("file", "offline"):
        (tmp_path / "data" / "oso").mkdir(parents=True)
        (tmp_path / "data" / "oso" / ("lan-only" if switch == "file" else "offline")).touch()
    elif switch == "variable":
        monkeypatch.setenv("OSO_LAN_ONLY", "1")
    seen = []
    monkeypatch.setattr(oso_launcher, "run_task", lambda argv, **kwargs: seen.append((argv, kwargs["env"])) or 0)
    args = types.SimpleNamespace(workspace=str(tmp_path), lan_only=switch == "option")
    assert oso_launcher.headless(oso_launcher.Bundle(tmp_path), args, ["task"]) == 0
    [(argv, env)] = seen
    assert (str(folder / "lan-only.patch.yml") in argv) == (switch is not None)
    assert env["OPENSCI_CATALOG_CHECK_INTERVAL"] == ("0" if switch else "60")
    assert env["OS_OPTICS_OFFLINE_MODE"] == ({None: "online", "offline": "offline"}.get(switch, "managed"))


def test_a_headless_task_in_a_new_workspace_folder_creates_it(tmp_path, monkeypatch):
    folder = tmp_path / "app" / "composition"
    folder.mkdir(parents=True)
    for name in ("os-optics.patch.yml", oso_launcher.HEADLESS_PATCH, oso_launcher.HEADLESS_DRIVER):
        (folder / name).write_text("fixture", encoding="utf-8")
    workspace = tmp_path / "designs" / "new"
    monkeypatch.setattr(oso_launcher, "run_task", lambda argv, cwd, **kwargs: 0 if Path(cwd).is_dir() else 1)
    args = types.SimpleNamespace(workspace=str(workspace), lan_only=False)
    assert oso_launcher.headless(oso_launcher.Bundle(tmp_path), args, ["task"]) == 0 and workspace.is_dir()


@pytest.mark.parametrize("missing", ["overlay", "driver", "contract"])
def test_incomplete_headless_bundle_never_starts_the_generic_runner(tmp_path, missing):
    folder = tmp_path / "app" / "composition"
    folder.mkdir(parents=True)
    bundle = oso_launcher.Bundle(tmp_path)
    for name in ("os-optics.patch.yml", oso_launcher.HEADLESS_PATCH, oso_launcher.HEADLESS_DRIVER):
        (folder / name).write_text("fixture", encoding="utf-8")
    if missing == "contract":
        bundle.contract = {"overlays": {"common": ["os-optics.patch.yml"]}}
    elif missing == "overlay":
        (folder / oso_launcher.HEADLESS_PATCH).write_bytes(b"")
    else:
        (folder / oso_launcher.HEADLESS_DRIVER).unlink()
    with pytest.raises(oso_launcher.LaunchError, match="os-optics-headless"):
        oso_launcher.headless_overlays(bundle, lan_only=False)


def test_the_harness_contract_file_matches_the_defaults_when_present():
    built = REPO / "build" / "sources" / "composition" / "launcher-environment.json"
    if not built.is_file():
        pytest.skip("no prepared sources in build/sources")
    import json
    contract = json.loads(built.read_text(encoding="utf-8"))
    assert contract["set"]["DSH_TELEMETRY_DISABLED"] == "1"


def win_root(length: int) -> Path:
    """A Windows bundle folder path of exactly ``length`` characters."""
    base = "C:\\Users\\zhangsan\\Downloads\\OSO-1.0.0-win-x64\\"
    return Path(base + "x" * (length - len(base)))


@pytest.mark.parametrize("depth", [178, 143, 120])
def test_the_root_budget_is_derived_from_the_measured_depth(depth):
    """The limit is MAX_PATH less the deepest path the build measured, so it follows the bundle: a deeper bundle
    allows a shorter folder, a shallower one a longer folder. The folder of exactly the limit fits, one more does not."""
    limit = oso_launcher.windows_root_limit(depth)
    assert limit + 1 + depth == oso_launcher.WINDOWS_MAX_PATH
    assert oso_launcher.windows_root_problem(win_root(limit), False, depth) is None
    problem = oso_launcher.windows_root_problem(win_root(limit + 1), False, depth)
    assert problem.code == "WINDOWS_PATH_TOO_LONG"
    assert problem.values == {"length": limit + 1, "limit": limit}


def test_explorers_default_nested_folder_fits_the_measured_budget():
    """Windows' Extract All proposes Downloads\\OSO-<version>-<target> and the archive's own folder nests inside it:
    C:\\Users\\zhangsan\\Downloads\\OSO-1.0.0-win-x64\\OSO-1.0.0-win-x64 has 63 characters. The fixed 60-character rule
    refused it; with 1.0.0's measured depth (178, os-optics-agent v1.0.0 build-info.json) it fits, for user names
    up to 25 characters."""
    nested = Path("C:\\Users\\zhangsan\\Downloads\\OSO-1.0.0-win-x64\\OSO-1.0.0-win-x64")
    assert len(str(nested)) == 63
    assert oso_launcher.windows_root_problem(nested, False, None) is not None  # the old rule (no measurement)
    assert oso_launcher.windows_root_problem(nested, False, 178) is None
    longest_user = oso_launcher.windows_root_limit(178) - len(str(nested)) + len("zhangsan")
    assert longest_user == 25


def test_an_unmeasured_bundle_keeps_the_old_sixty_character_rule():
    assert oso_launcher.windows_root_limit(None) == 60


def test_long_paths_do_not_excuse_files_the_extraction_left_out(tmp_path):
    """LongPathsEnabled lets Python and Node read long paths, but Windows Explorer's Extract All never writes them: a
    long folder is accepted only when every file past MAX_PATH is really there."""
    depth = 120
    root = tmp_path / ("r" * 10)
    limit = oso_launcher.windows_root_limit(depth)
    shallow, deep = "a/short.txt", "b/" + "d" * (depth - 2)
    long_root = Path(str(root) + "x" * max(0, limit + 5 - len(str(root))))
    assert len(str(long_root)) > limit
    (long_root / "a").mkdir(parents=True)
    (long_root / "a" / "short.txt").write_text("x", encoding="utf-8")
    shipped = lambda: [shallow, deep]  # noqa: E731
    over = [rel for rel in shipped() if len(str(long_root)) + 1 + len(rel) > oso_launcher.WINDOWS_MAX_PATH]
    assert over == [deep]
    problem = oso_launcher.windows_root_problem(long_root, True, depth, shipped)
    assert problem.code == "WINDOWS_EXTRACT_INCOMPLETE" and problem.values["missing"] == 1
    assert problem.values["limit"] == limit
    assert oso_launcher.windows_root_problem(long_root, False, depth, shipped).code == "WINDOWS_PATH_TOO_LONG"
    if sys.platform == "win32" and not oso_launcher.long_paths_enabled():
        return  # the deep file itself cannot be written here
    (long_root / "b").mkdir()
    (long_root / deep).write_text("x", encoding="utf-8")  # extracted with a long-path-aware tool
    assert oso_launcher.windows_root_problem(long_root, True, depth, shipped) is None


def test_the_measurements_come_from_the_bundles_build_info(tmp_path):
    import json
    (tmp_path / "build-info.json").write_text(json.dumps({"computed": {"max_relative_path": 150}}), encoding="utf-8")
    assert oso_launcher.bundle_measurements(tmp_path) == {"max_relative_path": 150}
    (tmp_path / "build-info.json").write_text(json.dumps({"computed": {"max_relative_path": "150"}}), encoding="utf-8")
    assert oso_launcher.bundle_measurements(tmp_path) == {}
    assert oso_launcher.bundle_measurements(tmp_path / "nowhere") == {}


@pytest.mark.parametrize("language", oso_launcher.LANGUAGES)
def test_the_path_messages_name_the_numbers_and_not_long_paths_as_a_fix(language):
    for code, values in (("WINDOWS_PATH_TOO_LONG", {"length": 91, "limit": 80}),
                         ("WINDOWS_EXTRACT_INCOMPLETE", {"missing": 7, "limit": 80})):
        text = oso_launcher.error_report(code, "technical", language=language, values=values)
        what_and_hint = "\n".join(text.splitlines()[:2])
        for value in values.values():
            assert str(value) in what_and_hint, (code, language)
        assert "{" not in what_and_hint
        assert "LongPathsEnabled" not in what_and_hint, (code, language)


def test_the_sign_in_token_is_redacted_from_logs():
    line = "dsh web: http://127.0.0.1:4000/?token=abc123SECRET&x=1"
    assert oso_launcher.redact_token(line) == "dsh web: http://127.0.0.1:4000/?token=<redacted>&x=1"


# ------------------------------------------------------------------------------------------------- the shell launchers

def fake_root(tmp_path, hosts="# comment\n10.9.8.7\ngpu-node # inline\n"):
    root = tmp_path / "OS Optics root (1)"  # a browser's second download of the same archive
    (root / "data" / "oso").mkdir(parents=True)
    (root / "data" / "oso" / "lan-model-hosts.txt").write_text(hosts, encoding="utf-8")
    return root


def dry_run_output(out: str) -> dict:
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX shell launcher")
@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_headless_json_keeps_first_launch_messages_on_stderr(tmp_path, locale):
    root = fake_root(tmp_path)
    shutil.copy2(LAUNCHER_DIR / "launch.sh", root / "launch.sh")
    tools = root / "runtime" / "python" / "bin"
    tools.mkdir(parents=True)
    # Simulate a macOS first launch without accessing any system attributes.
    for name, command in {
        "uname": "echo Darwin",
        "sw_vers": "echo 14.0",
        "xattr": "exit 0",
        "python3": '[ "$3" = --headless ] && [ "$4" = --json ] && [ "$5" = - ] || exit 2\ncat',
    }.items():
        tool = tools / name
        tool.write_text("#!/bin/sh\n" + command + "\n", encoding="utf-8")
        tool.chmod(0o755)
    env = {"PATH": str(tools) + os.pathsep + "/usr/bin:/bin", "OSO_LANG": locale}
    task = '{"type":"final","text":"ok"}\n'
    result = subprocess.run(["sh", str(root / "launch.sh"), "--headless", "--json", "-"], env=env, input=task,
                            capture_output=True, encoding="utf-8", check=True)
    assert result.stdout == task
    assert "macOS" in result.stderr


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX shell launcher")
def test_launch_sh_merges_no_proxy_and_drops_pythonhome(tmp_path):
    root = fake_root(tmp_path)
    shutil.copy2(LAUNCHER_DIR / "launch.sh", root / "launch.sh")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OSO_LAUNCH_DRY_RUN": "1",
           "NO_PROXY": "corp.example,LOCALHOST", "no_proxy": "corp.example,.intra.example",
           "OSO_LAN_MODEL_HOSTS": "10.9.8.7,lan-box", "PYTHONHOME": "/somewhere", "PYTHONPATH": "/elsewhere"}
    out = subprocess.run(["sh", str(root / "launch.sh")], env=env, capture_output=True, text=True, check=True)
    shown = dry_run_output(out.stdout)
    expected = "corp.example,LOCALHOST,.intra.example,127.0.0.1,10.9.8.7,gpu-node,lan-box"
    assert shown["NO_PROXY"] == shown["no_proxy"] == expected
    assert shown["PYTHONHOME"] == "<unset>"
    assert Path(shown["OSO_ROOT"]) == root.resolve()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX shell launcher")
def test_launch_sh_finds_its_folder_through_symbolic_links(tmp_path):
    root = fake_root(tmp_path)
    shutil.copy2(LAUNCHER_DIR / "launch.sh", root / "launch.sh")
    places = tmp_path / "bin", tmp_path / "desk top"
    for place in places:
        place.mkdir()
    (places[0] / "oso").symlink_to(root / "launch.sh")
    (places[1] / "OS Optics").symlink_to(Path("..") / "bin" / "oso")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OSO_LAUNCH_DRY_RUN": "1"}
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "bin").symlink_to(places[0])  # a relative link in a linked folder, as in /bin
    (places[0] / "near").symlink_to(Path("..") / root.name / "launch.sh")
    for link in (places[0] / "oso", places[1] / "OS Optics", Path("OS Optics"), tmp_path / "home" / "bin" / "near"):
        out = subprocess.run(["sh", str(link)], env=env, capture_output=True, text=True, check=True, cwd=places[1])
        assert Path(dry_run_output(out.stdout)["OSO_ROOT"]) == root.resolve()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX shell launcher")
def test_launch_sh_keeps_wildcards_literal(tmp_path):
    root = fake_root(tmp_path, hosts="")
    shutil.copy2(LAUNCHER_DIR / "launch.sh", root / "launch.sh")
    (root / "a-file-that-a-glob-would-match").write_text("x")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OSO_LAUNCH_DRY_RUN": "1", "NO_PROXY": "*"}
    out = subprocess.run(["sh", str(root / "launch.sh")], env=env, capture_output=True, text=True, check=True,
                         cwd=root)
    assert dry_run_output(out.stdout)["NO_PROXY"] == "*,127.0.0.1,localhost"


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows launcher")
def test_launch_cmd_works_in_a_linked_folder(tmp_path):
    """A junction (mklink /J, which needs no privilege) to the OS Optics folder is a folder like any other."""
    root = fake_root(tmp_path)
    shutil.copy2(LAUNCHER_DIR / "launch.cmd", root / "launch.cmd")
    link = tmp_path / "linked OSO"
    subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(root)], check=True, capture_output=True)
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith("OSO_")}
    out = subprocess.run(["cmd", "/d", "/c", str(link / "launch.cmd")], env=env | {"OSO_LAUNCH_DRY_RUN": "1"},
                         capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL)
    assert Path(dry_run_output(out.stdout)["OSO_ROOT"]) == link


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows launcher")
def test_launch_cmd_starts_from_a_network_share_and_says_why_a_link_or_copy_does_not(tmp_path):
    root = tmp_path / "OS Optics 光学 (1) & co"
    (root / "app" / "launcher").mkdir(parents=True)
    (root / "app" / "launcher" / "oso_launcher.py").write_text(
        "import json, os, sys\nprint(json.dumps([os.environ['OSO_ROOT'], sys.argv[1:]]))\n", encoding="utf-8")
    script = root / "launch.cmd"
    shutil.copy2(LAUNCHER_DIR / "launch.cmd", script)
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith("OSO_")}

    def start(path, cwd=None):
        out = subprocess.run(f'cmd /d /v:off /s /c ""{path}" --workspace "a (2) & b""', env=env, cwd=cwd,
                             capture_output=True, stdin=subprocess.DEVNULL)
        return out.returncode, *(text.decode("mbcs", "replace") for text in (out.stdout, out.stderr))

    code, _, error = start(script)
    assert code == 3 and "the bundled Python is missing" in error  # an incomplete folder, not a wrong place
    (root / "runtime").mkdir()
    subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(root / "runtime" / "python"), sys.base_prefix], check=True,
                   capture_output=True)
    places = [root]
    share = Path(rf"\\localhost\{root.drive[0]}$").joinpath(*root.parts[1:])  # needs an administrator, as on CI
    if share.is_dir():
        places.append(share)
    for place in places:
        for cwd in (None, place):  # Explorer starts it in its folder, which cmd cannot use on a share
            code, said, error = start(place / "launch.cmd", cwd)
            assert (code, json.loads(said.splitlines()[-1])) == (0, [str(place), ["--workspace", "a (2) & b"]]), error
    elsewhere = tmp_path / "desktop & more"
    elsewhere.mkdir()
    shutil.copy2(script, elsewhere / "copy.cmd")
    with contextlib.suppress(OSError):  # needs the developer mode or an administrator
        os.symlink(script, elsewhere / "link.cmd")
    for name in sorted(os.listdir(elsewhere)):
        code, said, error = start(elsewhere / name)
        assert code == 3 and not said and "is not in the OS Optics folder" in error and "make a shortcut" in error
        assert f'"{elsewhere}"' in error


#: A folder a user may extract to: spaces, parentheses (a browser's second download) and a CJK segment.
AWKWARD = ("OS Optics (1)", "光学 设计", "OSO-0.1.0 (x64)")


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX shell launcher")
def test_launch_sh_runs_from_an_awkward_path(tmp_path):
    root = fake_root(tmp_path.joinpath(*AWKWARD))
    shutil.copy2(LAUNCHER_DIR / "launch.sh", root / "launch.sh")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OSO_LAUNCH_DRY_RUN": "1", "LANG": "C.UTF-8"}
    out = subprocess.run(["sh", str(root / "launch.sh")], env=env, capture_output=True, check=True)
    shown = dry_run_output(out.stdout.decode("utf-8"))
    assert Path(shown["OSO_ROOT"]) == root.resolve()
    assert shown["NO_PROXY"] == "127.0.0.1,localhost,10.9.8.7,gpu-node"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch launcher")
@pytest.mark.parametrize("awkward", [False, True], ids=["plain", "spaces-parens-cjk"])
def test_launch_cmd_merges_no_proxy_and_drops_pythonhome(tmp_path, awkward):
    root = fake_root(tmp_path.joinpath(*AWKWARD) if awkward else tmp_path)
    shutil.copy2(LAUNCHER_DIR / "launch.cmd", root / "launch.cmd")
    env = dict(os.environ, OSO_LAUNCH_DRY_RUN="1", NO_PROXY="corp.example,LOCALHOST",
               OSO_LAN_MODEL_HOSTS="10.9.8.7,lan-box", PYTHONHOME=r"C:\somewhere")
    # as Explorer starts it: cmd /s /c ""<path>"" keeps a quoted path with ( ) intact; /u writes the echoed values
    # to the pipe as UTF-16, so a CJK folder name reads back exactly whatever the console code page
    command = f'cmd /d /u /s /c ""{root / "launch.cmd"}""'
    out = subprocess.run(command, env=env, capture_output=True, check=True)
    shown = dry_run_output(out.stdout.decode("utf-16-le"))
    assert shown["NO_PROXY"] == "corp.example,LOCALHOST,127.0.0.1,10.9.8.7,gpu-node,lan-box"
    assert shown["PYTHONHOME"] in ("<unset>", "")
    assert Path(shown["OSO_ROOT"]) == root


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch launcher")
def test_launch_cmd_runs_with_nothing_set_from_an_awkward_path(tmp_path):
    """No OSO_LAN_MODEL_HOSTS and no NO_PROXY (the win-x64 smoke's integrity and launch starts of run 48900340487
    failed with "which was unexpected at this time."), started as the smoke starts it, with a quoted argument."""
    root = fake_root(tmp_path.joinpath(*AWKWARD))
    shutil.copy2(LAUNCHER_DIR / "launch.cmd", root / "launch.cmd")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("NO_PROXY", "OSO_LAN_MODEL_HOSTS", "OSO_DATA_DIR")}
    env["OSO_LAUNCH_DRY_RUN"] = "1"
    command = f'cmd /d /u /s /c ""{root / "launch.cmd"}" --workspace "{tmp_path / "a workspace (2)"}""'
    out = subprocess.run(command, env=env, capture_output=True, check=True)
    shown = dry_run_output(out.stdout.decode("utf-16-le"))
    assert shown["NO_PROXY"] == "127.0.0.1,localhost,10.9.8.7,gpu-node"
    assert Path(shown["OSO_ROOT"]) == root


def test_launch_cmd_expands_no_path_inside_a_parenthesised_block():
    """A folder named like "OSO-0.1.0-win-x64 (1)" must not close a ( ... ) block: no %VAR% inside one."""
    depth, offending = 0, []
    for number, line in enumerate((LAUNCHER_DIR / "launch.cmd").read_text(encoding="utf-8").splitlines(), 1):
        code = line.strip()
        if code.lower().startswith("rem"):
            continue
        if depth and "%" in code.replace("%%", ""):
            offending.append(number)
        depth += code.count("(") - code.count(")") if not code.lower().startswith("echo") else 0
    assert offending == [] and depth == 0


def test_launch_cmd_has_windows_line_endings_in_the_bundle():
    text = (LAUNCHER_DIR / "launch.cmd").read_bytes()
    assert b"OSO_LAUNCH_DRY_RUN" in text
    assert "*.cmd text eol=crlf" in (REPO / ".gitattributes").read_text(encoding="utf-8")
