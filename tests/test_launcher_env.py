"""The OS Optics launchers' child environment: private runtime paths, no PYTHONHOME, the merged proxy bypass list."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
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


# ------------------------------------------------------------------------------------------------- the rest

def test_private_runtime_paths_and_settings():
    env = env_for({"HOME": "/home/u", "PATH": "/usr/bin"})
    assert env["DSH_HOME"] == str(DATA / "dsh")
    assert env["DSH_AGENTS_HOME"] == str(DATA / "agents")
    assert env["HOME"] == str(DATA / "home") and env["TMPDIR"] == str(DATA / "tmp")
    assert env["DSH_TELEMETRY_DISABLED"] == "1"
    assert env["OPENSCI_CATALOG_DIR"] == str(DATA / "opensci" / "catalog")
    assert env["OPENSCI_CATALOG_CHECK_INTERVAL"] == "0"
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
        assert not [k for k in env if k.upper().startswith(("NPM_CONFIG_", "PNPM_"))], os_name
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


def test_windows_home_and_appdata_point_into_data():
    """Node's os.homedir() reads USERPROFILE on Windows; npm and pnpm keep global state under (LOCAL)APPDATA."""
    env = env_for({"UserProfile": r"C:\Users\u", "AppData": r"C:\Users\u\AppData\Roaming",
                   "LOCALAPPDATA": r"C:\Users\u\AppData\Local", "Path": r"C:\Windows"}, os_name="win32")
    assert env["UserProfile"] == str(DATA / "home") == env["HOME"]
    assert env["AppData"] == str(DATA / "appdata") and env["LOCALAPPDATA"] == str(DATA / "localappdata")
    for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        assert len([k for k in env if k.upper() == name]) == 1, name
    posix = env_for({"HOME": "/home/u", "PATH": "/usr/bin"})
    assert "USERPROFILE" not in posix and "APPDATA" not in posix and posix["HOME"] == str(DATA / "home")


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
    assert [p.name for p in headless] == ["os-optics.patch.yml"]


def test_the_harness_contract_file_matches_the_defaults_when_present():
    built = REPO / "build" / "sources" / "composition" / "launcher-environment.json"
    if not built.is_file():
        pytest.skip("no prepared sources in build/sources")
    import json
    contract = json.loads(built.read_text(encoding="utf-8"))
    assert contract["set"]["DSH_TELEMETRY_DISABLED"] == "1"


def test_windows_root_length():
    assert oso_launcher.windows_root_problem(Path("C:/OSO/OSO-0.1.0-win-x64"), False) is None
    long_root = Path("C:/Users/someone/Downloads/" + "x" * 40 + "/OSO-0.1.0-win-x64")
    assert "LongPathsEnabled" in oso_launcher.windows_root_problem(long_root, False)
    assert oso_launcher.windows_root_problem(long_root, True) is None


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
def test_launch_sh_keeps_wildcards_literal(tmp_path):
    root = fake_root(tmp_path, hosts="")
    shutil.copy2(LAUNCHER_DIR / "launch.sh", root / "launch.sh")
    (root / "a-file-that-a-glob-would-match").write_text("x")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OSO_LAUNCH_DRY_RUN": "1", "NO_PROXY": "*"}
    out = subprocess.run(["sh", str(root / "launch.sh")], env=env, capture_output=True, text=True, check=True,
                         cwd=root)
    assert dry_run_output(out.stdout)["NO_PROXY"] == "*,127.0.0.1,localhost"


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
