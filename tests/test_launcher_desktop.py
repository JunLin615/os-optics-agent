"""The desktop app's side of the launcher (D4): the per-user desktop data folder (never inside the installed program
folder), --desktop-supervisor (one OSO_DESKTOP_READY line, the Viewer kept until stdin closes or a stop signal) and
--import-data --desktop, which maps the portable web workbench's settings into the desktop profile while the older
folder keeps working (rollback). Folder names hold Chinese characters and spaces."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_desktop", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LaunchError = oso_launcher.LaunchError
HEAD = "# Your patch layer for this dsh profile\n"
MODEL = "- id: llm-pi-ai\n  name: \"@deepseek-ai/dsh-llm-pi-ai\"\n  config:\n    routes:\n      - my-route\n"
DEFAULT_MODEL = "- id: agent-default-model\n  config:\n    model: my-route/deepseek-chat\n"
DESIGN_MODE = "- id: os-optics-workbench\n  name: \"@os-optics/dsh-plugin-os-optics\"\n  config:\n" \
              "    designMode: user-directed\n"
PRESET = "- id: agent-preset-registry\n  config:\n    selectedDefault: os-optics-lead\n"
SERVER = "- id: webserver\n  config:\n    host: 0.0.0.0\n"
#: Rows as the web app bundle inserts them (observed in @deepseek-ai/dsh-web-app of 0.2.2-rc.5).
WEB_APP_PATCH = """- id: system-prompt
  config: {}
- insert:
    - id: webserver
      name: '@deepseek-ai/dsh-host-webserver'
      config: {}
    - id: web-runtime
      name: '@deepseek-ai/dsh-web-app'
    - id: agent-preset-registry
      name: '@deepseek-ai/dsh-agent-preset-registry'
"""


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def make_bundle(root: Path, version: str) -> Path:
    plugin = "plugins/dsh-plugin-os-optics-0.1.0.tgz"
    write_tree(root, {
        "app/skills/optical-design/SKILL.md": "# optical-design\n",
        "app/node_modules/@deepseek-ai/dsh-web-app/cordis.patch.yml": WEB_APP_PATCH,
        "app/node_modules/@deepseek-ai/dsh-web-app/package.json": json.dumps({"name": "@deepseek-ai/dsh-web-app"}),
        plugin: "tarball",
        "data/dsh/.env": "# defaults\n", "data/dsh/profiles/web/cordis.patch.yml": HEAD,
        "data/dsh/profiles/web/package.json": json.dumps(
            {"dependencies": {"@os-optics/dsh-plugin-os-optics": f"file:../../../../{plugin}"}}),
        "data/oso/lan-model-hosts.txt": "# LAN hosts\n",
        "workspace/AGENTS.md": f"instructions {version}\n"})
    (root / "versions.lock.json").write_text(json.dumps({"product": {"version": version}}), encoding="utf-8")
    (root / "app" / "launcher").mkdir(parents=True, exist_ok=True)  # where a bundle carries the launcher
    for name in ("oso_launcher.py", "oso_import_helper.cjs"):
        shutil.copy2(LAUNCHER_DIR / name, root / "app" / "launcher" / name)
    lines = [f"{digest}  {rel}\n" for rel, digest in oso_bundle.tree_listing(root) if rel != "SHA256SUMS"]
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    return root


#: The user's work in a portable folder: what must survive the move to the desktop app.
USER_FILES = {
    "dsh/.credentials.yaml": "keys: secret\n",
    "dsh/sessions/项目 一/session-1.jsonl.zst": "zstd",
    "dsh/attachments/v1/objects/ab/abcd": "png",
    "dsh/skills/我的 技能/SKILL.md": "# mine\n",
    "agents/skills/镜头 skill/SKILL.md": "# lens\n",
    "oso/settings.json": "{\"design_mode\": \"user-directed\"}\n",
    "oso/lan-model-hosts.txt": "# LAN hosts\n10.0.0.5\n",
    "workspace/deliverable/project.json": "{\"design\": 1}",
    "workspace/我的 项目/lens.json": "{}",
    "workspace/.os-optics/VERSION": "1\n",
    "workspace/.os-optics/nodes/n1.json": "{}",
}


@pytest.fixture
def portable(tmp_path) -> Path:
    root = make_bundle(tmp_path / "便携 OS Optics (1.0.0)", "1.0.0")
    write_tree(root / "data", USER_FILES | {
        "dsh/profiles/web/cordis.patch.yml": HEAD + MODEL + DEFAULT_MODEL + DESIGN_MODE + PRESET + SERVER})
    if os.name == "posix":
        os.chmod(root / "data" / "dsh" / ".credentials.yaml", 0o644)
    return root


@pytest.fixture
def installed(tmp_path) -> Path:
    return make_bundle(tmp_path / "Programs" / "OS Optics", "1.1.0")


def listing(root: Path) -> dict[str, str]:
    return dict(oso_launcher.tree_listing(root))


def bundled_launcher(root: Path) -> types.ModuleType:
    """The launcher a bundle carries (<root>/app/launcher/oso_launcher.py), loaded from there: the desktop
    supervisor takes its folder from its own place, never from OSO_ROOT (C1).

    Loaded the way the desktop app runs it (``python -I -B``): no bytecode is written next to it, so the program folder
    stays exactly as installed. The interpreter's own setting is restored afterwards."""
    spec_ = importlib.util.spec_from_file_location(f"oso_launcher_{abs(hash(str(root)))}",
                                                   root / "app" / "launcher" / "oso_launcher.py")
    module = importlib.util.module_from_spec(spec_)
    dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec_.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = dont_write
    return module


# ------------------------------------------------------------------------------------------------- data folder

@pytest.mark.parametrize("os_name", ["win32", "darwin", "linux"])
def test_the_desktop_data_folder_is_per_user_and_named_for_the_platform(os_name, tmp_path):
    home = tmp_path / "用户"
    environ = {"HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData" / "Local"),
               "XDG_DATA_HOME": str(home / "xdg data")}
    found = oso_launcher.default_desktop_data(environ, os_name)
    expected_parent = {"win32": home / "AppData" / "Local", "darwin": home / "Library" / "Application Support",
                       "linux": home / "xdg data"}[os_name]
    assert found == expected_parent / oso_launcher.DESKTOP_DATA_NAMES[os_name]
    # without the platform variables: the platform's documented default below the home folder
    bare = oso_launcher.default_desktop_data({"HOME": str(home), "USERPROFILE": str(home),
                                              "XDG_DATA_HOME": "relative/is/ignored"}, os_name)
    assert bare.parent == {"win32": home / "AppData" / "Local", "darwin": expected_parent,
                           "linux": home / ".local" / "share"}[os_name]


def test_desktop_mode_never_follows_a_portable_oso_data_dir(installed, tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setenv("OSO_ROOT", str(installed))
    monkeypatch.setenv("OSO_DATA_DIR", str(tmp_path / "portable data"))
    monkeypatch.setattr(oso_launcher, "default_desktop_data", lambda environ, os_name=None: home / "OS Optics")
    assert oso_launcher.main(["--desktop", "--print-env"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["DSH_HOME"] == str((home / "OS Optics" / "dsh").resolve())
    chosen = tmp_path / "chosen"
    assert oso_launcher.main(["--desktop", "--data-dir", str(chosen), "--print-env"]) == 0
    assert json.loads(capsys.readouterr().out)["DSH_HOME"] == str(chosen.resolve() / "dsh")


@pytest.mark.parametrize("inside", ["data", "resources/data"])
def test_a_desktop_data_folder_inside_the_program_folder_is_refused(installed, tmp_path, monkeypatch, capsys,
                                                                    inside):
    monkeypatch.setenv("OSO_ROOT", str(tmp_path / "another OS Optics"))  # a stale variable: not the folder served
    before = listing(installed)
    code = bundled_launcher(installed).main(["--desktop-supervisor", "--data-dir", str(installed / inside)])
    out, err = capsys.readouterr()
    assert code == 3 and "DESKTOP_DATA_IN_INSTALL" in err
    [line] = [line for line in out.splitlines() if line.startswith("OSO_DESKTOP_ERROR ")]
    doc = json.loads(line[len("OSO_DESKTOP_ERROR "):])
    assert doc["schema"] == "os-optics-agent.desktop-error" and doc["code"] == "DESKTOP_DATA_IN_INSTALL"
    assert doc["what"] and doc["hint"] and "{" not in doc["what"] + doc["hint"]
    assert listing(installed) == before  # nothing was written there


# ------------------------------------------------------------------------------------------------- supervisor

class Viewer:
    def __init__(self) -> None:
        self.stopped = 0
        self.proc = types.SimpleNamespace(poll=lambda: None)

    def stop(self, grace=8.0):
        self.stopped += 1


@pytest.fixture
def supervised(installed, tmp_path, monkeypatch):
    started: list = []

    def start(bundle, workspace, parent_origin, env, warned=None, on_spawn=None):
        viewer = Viewer()
        started.append({"viewer": viewer, "origin": parent_origin, "workspace": workspace, "env": env})
        return viewer, {"url": "http://127.0.0.1:41001/", "instance_id": "abc", "reused": False}

    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", start)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    bundle = oso_launcher.Bundle(installed, tmp_path / "用户 数据" / "OS Optics")
    return bundle, started


def ready_line(text: str, kind: str = "OSO_DESKTOP_READY") -> dict:
    [line] = [line for line in text.splitlines() if line.startswith(kind + " ")]
    return json.loads(line[len(kind) + 1:])


class AppStdin(io.BytesIO):
    """The app's pipe: it closes once the supervisor has printed ``last`` (or after 30 s)."""

    def __init__(self, out: io.StringIO, last: str = "OSO_DESKTOP_VIEWER ") -> None:
        super().__init__()
        self.out, self.last = out, last

    def read1(self, size=-1):
        deadline = time.monotonic() + 30
        while self.last not in self.out.getvalue() and time.monotonic() < deadline:
            time.sleep(0.02)
        return b""


def test_the_supervisor_announces_everything_the_app_needs_and_stops_the_viewer_when_stdin_closes(supervised):
    bundle, started = supervised
    out = io.StringIO()
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=AppStdin(out), out=out) == 0
    ready = ready_line(out.getvalue())
    assert ready["schema"] == "os-optics-agent.desktop-ready" and ready["schema_version"] == 1
    assert ready["data_dir"] == str(bundle.data) and ready["workspace"] == str(bundle.data / "workspace")
    assert ready["env"] == bundle.environment(shell="desktop") and ready["env"]["DSH_HOME"] == str(bundle.data / "dsh")
    assert ready["env"][oso_launcher.SHELL_ENV] == "desktop" and ready["env"][oso_launcher.DATA_DIR_ENV] == ready[
        "data_dir"]
    assert ready["import"] is None  # no import was asked for
    assert ready["plugin"] == str((bundle.root / "plugins" / "dsh-plugin-os-optics-0.1.0.tgz").resolve())
    assert ready["viewer"] == {"parent_origin_required": oso_launcher.DESKTOP_PARENT_ORIGIN, "starting": True}
    viewer = ready_line(out.getvalue(), "OSO_DESKTOP_VIEWER")
    assert viewer == {"parent_origin_required": oso_launcher.DESKTOP_PARENT_ORIGIN,
                               "url": "http://127.0.0.1:41001/", "instance_id": "abc", "reused": False}
    assert started[0]["origin"] == oso_launcher.DESKTOP_PARENT_ORIGIN
    expected = oso_launcher.overlay_files(bundle.root / "app" / "composition", bundle.contract,
                                          profile=oso_launcher.DESKTOP_PROFILE, lan_only=False)
    assert ready["patch_files"] == [str(p) for p in expected]
    assert ready["lang"] in oso_launcher.LANGUAGES
    assert started[0]["viewer"].stopped >= 1  # stdin closed: the Viewer is stopped
    assert not list((bundle.data / "oso" / "run").glob("headless-*.json"))  # its run record is gone
    assert out.getvalue().count("\n") == 2  # stdout carries only the machine-readable lines


@pytest.mark.parametrize("markers, mode", [([], "online"), (["offline"], "offline"),
                                          (["lan-only"], "managed"), (["offline", "lan-only"], "managed")])
def test_desktop_host_and_viewer_receive_the_same_offline_choice(supervised, monkeypatch, markers, mode):
    bundle, started = supervised
    monkeypatch.delenv("OSO_LAN_ONLY", raising=False)
    monkeypatch.setenv("OPENSCI_CATALOG_CHECK_INTERVAL", "60")
    (bundle.data / "oso").mkdir(parents=True, exist_ok=True)
    for marker in markers:
        (bundle.data / "oso" / marker).touch()
    out = io.StringIO()
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=AppStdin(out), out=out) == 0
    ready = ready_line(out.getvalue())
    assert ready["lan_only"] == bool(markers)
    assert ready["env"] == started[0]["env"]
    assert ready["env"]["OS_OPTICS_OFFLINE_MODE"] == mode
    assert ready["env"]["OPENSCI_CATALOG_CHECK_INTERVAL"] == ("0" if markers else "60")
    assert any("lan-only.patch.yml" in p for p in ready["patch_files"]) == bool(markers)


def test_the_supervisor_fills_pythons_caches_after_ready_and_stops_that_too(supervised, monkeypatch):
    bundle, _started = supervised
    out, filling = io.StringIO(), Viewer()
    seen: list = []
    monkeypatch.setattr(oso_launcher, "start_python_caches",
                        lambda bundle, env: seen.append((out.getvalue()[:18], env)) or filling)
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=AppStdin(out), out=out) == 0
    assert seen == [("OSO_DESKTOP_READY ", bundle.environment(shell="desktop"))] and filling.stopped == 1


def test_the_supervisor_admits_the_origin_the_app_names_and_runs_without_a_viewer_that_fails(supervised,
                                                                                              monkeypatch):
    bundle, _started = supervised

    def refuse(bundle, workspace, parent_origin, env, warned=None, on_spawn=None):
        raise LaunchError("EMBED_ORIGIN_INVALID", f"--parent-origin {parent_origin} is not accepted")

    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", refuse)
    out = io.StringIO()
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin="dsh-app:")
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=AppStdin(out), out=out) == 0
    viewer = ready_line(out.getvalue(), "OSO_DESKTOP_VIEWER")
    assert viewer["parent_origin_required"] == "dsh-app:" and viewer["disabled"] == "EMBED_ORIGIN_INVALID"
    assert "url" not in viewer


def test_the_supervisor_tries_a_viewer_that_failed_at_the_start_again(supervised, monkeypatch):
    """A slow first start (STARTUP_TIMEOUT) left the app without a Viewer until it was started again."""
    bundle, started = supervised
    working, tries = oso_launcher.start_viewer_or_off, []

    def start(*args, **kwargs):
        tries.append(args)
        if len(tries) == 1:
            raise LaunchError("STARTUP_TIMEOUT", "viewer did not become ready within 120 s")
        return working(*args, **kwargs)

    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", start)
    out = io.StringIO()
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=AppStdin(out, '"url"'), out=out) == 0
    said = [json.loads(line.partition(" ")[2]) for line in out.getvalue().splitlines()
            if line.startswith("OSO_DESKTOP_VIEWER ")]
    assert said[0]["disabled"] == "STARTUP_TIMEOUT" and said[1]["instance_id"] == "abc" and len(said) == 2
    assert started[0]["viewer"].stopped >= 1


#: Workbench origins and how a browser serializes each (event.origin): the desktop app's and a Web workbench's.
WORKBENCH_ORIGINS = {oso_launcher.DESKTOP_PARENT_ORIGIN: oso_launcher.DESKTOP_PARENT_ORIGIN,
                     "http://127.0.0.1:5173": "http://127.0.0.1:5173", "http://localhost:05173": "http://localhost:5173"}


@pytest.mark.parametrize("origin", list(WORKBENCH_ORIGINS))
def test_the_kit_is_given_each_workbench_origin_in_a_form_its_own_grammar_accepts(installed, origin):
    """Against the real Kit (os_optics_kit.viewer.embed, the version CI's test job installs: the lock's git build when
    builds.os-optics-kit is set, else the published wheel): the value the launcher gives ``view --parent-origin`` must
    pass that Kit's validation and admit the page's origin. The published Kit 0.8.0 refuses the exact ``dsh-app://app``
    (EMBED_ORIGIN_INVALID) and is given the scheme source ``dsh-app:``; the git-built Kit accepts the exact origin."""
    embed = pytest.importorskip("os_optics_kit.viewer.embed")
    source = oso_launcher.kit_parent_origin(oso_launcher.Bundle(installed), origin)
    admitted = embed.parent_origins([source])  # raises EMBED_ORIGIN_INVALID for a form the Kit refuses
    assert admitted == (source,)
    assert embed.origin_allowed(WORKBENCH_ORIGINS[origin], admitted)
    assert not embed.origin_allowed("null", admitted) and not embed.origin_allowed("https://example.com", admitted)


def test_without_an_importable_kit_the_same_rule_applies(installed, monkeypatch):
    """Without a Kit the launcher gives the exact origin (canonical spelling); a Kit that accepts the exact origin
    (C2) is given the same; only a Kit that refuses it (0.8.0) gets its scheme source."""
    bundle = oso_launcher.Bundle(installed)
    with_kit = {origin: oso_launcher.kit_parent_origin(bundle, origin) for origin in ("dsh-app://app",
                                                                                       "http://127.0.0.1:5173")}
    monkeypatch.setitem(sys.modules, "os_optics_kit", None)  # import os_optics_kit.* raises ImportError
    monkeypatch.delitem(sys.modules, "os_optics_kit.viewer", raising=False)
    monkeypatch.delitem(sys.modules, "os_optics_kit.viewer.embed", raising=False)
    without = {origin: oso_launcher.kit_parent_origin(bundle, origin) for origin in with_kit}
    assert without == {"dsh-app://app": "dsh-app://app", "http://127.0.0.1:5173": "http://127.0.0.1:5173"}
    assert oso_launcher.kit_parent_origin(bundle, "DSH-APP://APP") == "dsh-app://app"
    if importlib.util.find_spec("os_optics_kit") is not None and kit_accepts_exact_origin():
        assert with_kit == without


def test_a_default_supervisor_start_gives_the_kit_an_origin_it_accepts(installed, tmp_path, monkeypatch):
    """The whole default path, with only the Viewer process faked: --desktop-supervisor without --parent-origin runs
    ``os-optics-kit view ... --parent-origin X``; X must pass the real Kit's grammar and admit dsh-app://app, and the
    Viewer is verified against X (it is not reported off with EMBED_ORIGIN_INVALID)."""
    embed = pytest.importorskip("os_optics_kit.viewer.embed")
    runs: list = []

    class FakeViewer:
        def __init__(self, name, argv, *, env, cwd, log):
            runs.append(argv)
            self.name = name
            self.proc = types.SimpleNamespace(pid=0, poll=lambda: None, wait=lambda timeout=None: 0)
            self.stderr: list = []

        def wait_for(self, predicate, timeout):
            return {"instance_id": "abc"}

        def stop(self, grace=8.0):
            pass

    verified: list = []

    def verify(bundle, workspace, parent_origin, record, env, tree_root=None):
        verified.append(parent_origin)
        return {"url": "http://127.0.0.1:41001/", "instance_id": "abc", "parent_origins": [parent_origin]}

    monkeypatch.setattr(oso_launcher, "Child", FakeViewer)
    monkeypatch.setattr(oso_launcher, "viewer_target", lambda bundle, workspace, env: [str(workspace)])
    monkeypatch.setattr(oso_launcher, "verify_viewer", verify)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    bundle = oso_launcher.Bundle(installed, tmp_path / "用户 数据" / "OS Optics")
    out = io.StringIO()
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    assert oso_launcher.desktop_supervisor(bundle, args, stdin=AppStdin(out), out=out) == 0
    [argv] = runs
    given = argv[argv.index("--parent-origin") + 1]
    assert embed.origin_allowed(oso_launcher.DESKTOP_PARENT_ORIGIN, embed.parent_origins([given]))
    assert verified == [given]
    viewer = ready_line(out.getvalue(), "OSO_DESKTOP_VIEWER")
    assert "disabled" not in viewer and viewer["url"] == "http://127.0.0.1:41001/"
    assert viewer["parent_origin_required"] == oso_launcher.DESKTOP_PARENT_ORIGIN and viewer["parent_origins"] == [given]


def test_desktop_overlays_follow_the_contract_order():
    contract = {"overlays": {"common": ["c.yml"], "gui": ["g.yml"], "desktop": ["d.yml"], "lanOnly": ["l.yml"],
                             "lanOnlyGui": ["lg.yml"]},
                "overlayOrder": ["common", "desktop", "gui", "lanOnly", "lanOnlyGui"]}
    files = oso_launcher.overlay_files(Path("/c"), contract, profile=oso_launcher.DESKTOP_PROFILE, lan_only=True)
    assert [p.name for p in files] == ["c.yml", "d.yml", "g.yml", "l.yml", "lg.yml", oso_launcher.IDENTITY_PATCH]
    web = oso_launcher.overlay_files(Path("/c"), contract, profile="web", lan_only=False)
    assert "d.yml" not in [p.name for p in web]
    del contract["overlayOrder"][1]  # a contract without the desktop group in its order: after the listed ones
    files = oso_launcher.overlay_files(Path("/c"), contract, profile=oso_launcher.DESKTOP_PROFILE, lan_only=False)
    assert [p.name for p in files] == ["c.yml", "g.yml", "d.yml", oso_launcher.IDENTITY_PATCH]


def kit_accepts_exact_origin() -> bool:
    try:
        from os_optics_kit.viewer import embed
        embed.validate_parent_origin(oso_launcher.DESKTOP_PARENT_ORIGIN)
    except Exception:  # noqa: BLE001 - no Kit, or Kit 0.8.0 (EMBED_ORIGIN_INVALID)
        return False
    return True


def supervisor_process(installed: Path, data: Path | bytes, tmp_path: Path, env: dict | None = None,
                       lang: str = "en") -> subprocess.Popen:
    """The real launcher as the desktop app runs it (the bundle's own copy, -I -B): a bundle without a Kit, so the
    Viewer is reported off. OSO_ROOT names another folder: the supervisor never follows it (C1)."""
    base = {k: v for k, v in os.environ.items() if not k.startswith(("OSO_", "PYTHON", "LC_", "LANG"))}
    base.update(OSO_ROOT=str(tmp_path / "stale OSO_ROOT"), OSO_DATA_DIR=str(tmp_path / "stale data"), OSO_LANG=lang)
    base.update(env or {})
    return subprocess.Popen([sys.executable, "-I", "-B", str(installed / "app" / "launcher" / "oso_launcher.py"),
                             "--desktop-supervisor", "--data-dir", data], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=base, cwd=tmp_path)


@pytest.mark.parametrize("how", ["stdin", *(["sigterm"] if os.name == "posix" else [])])
def test_the_supervisor_process_runs_until_stdin_closes_or_a_stop_signal(installed, tmp_path, how):
    data = tmp_path / "用户 数据"
    proc = supervisor_process(installed, data, tmp_path)
    try:
        line = proc.stdout.readline().decode("utf-8")
        ready = ready_line(line)
        assert ready["data_dir"] == str(data.resolve()) and ready["viewer"]["starting"]
        assert ready_line(proc.stdout.readline().decode("utf-8"), "OSO_DESKTOP_VIEWER")["disabled"]
        [record] = (data / "oso" / "run").glob("headless-*.json")
        assert json.loads(record.read_text(encoding="utf-8"))["kind"] == "desktop"
        assert oso_launcher.data_in_use(data)  # an import or refresh waits for the app
        assert proc.poll() is None
        if how == "stdin":
            proc.stdin.close()
        else:
            proc.send_signal(signal.SIGTERM)
        code = proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            stream.close()
    assert code == 0  # either is the app's way to stop it
    assert not list((data / "oso" / "run").glob("headless-*.json"))
    assert not oso_launcher.data_in_use(data)


# ------------------------------------------------------------------------------------------------- import

def test_web_profile_settings_map_into_the_desktop_profile():
    web = HEAD + MODEL + DESIGN_MODE + PRESET + SERVER + "- insert:\n    - id: mine\n"
    mapped = oso_launcher.map_web_to_desktop(web, None, {"webserver"})
    assert mapped["added"] == ["llm-pi-ai", "os-optics-workbench", "agent-preset-registry"]
    assert mapped["skipped"] == ["webserver", "?"] and mapped["conflicts"] == []
    assert mapped["text"] == HEAD + MODEL + DESIGN_MODE + PRESET
    again = oso_launcher.map_web_to_desktop(web, mapped["text"], {"webserver"})
    assert again["text"] is None and again["identical"] == mapped["added"]
    other = DESIGN_MODE.replace("user-directed", "autonomous")
    conflict = oso_launcher.map_web_to_desktop(web, HEAD + other, {"webserver"})
    assert conflict["conflicts"] == ["os-optics-workbench"] and conflict["conflict_text"] == DESIGN_MODE
    assert conflict["text"] == HEAD + other + MODEL + PRESET  # the desktop's own value stays
    assert oso_launcher.map_web_to_desktop("[{id: x}]\n", None, set()) == {"unreadable": True}


def test_only_the_web_apps_own_rows_and_server_are_web_only(installed):
    assert oso_launcher.web_only_rows(installed) == {"webserver", "web-runtime"}
    write_tree(installed, {"app/node_modules/@deepseek-ai/dsh-desktop-app/cordis.patch.yml":
                           "- insert:\n    - id: webserver\n      name: '@deepseek-ai/dsh-host-webserver'\n"})
    assert oso_launcher.web_only_rows(installed) == {"web-runtime"}  # the desktop bundle has one too


def test_import_into_the_desktop_data_folder_keeps_the_users_work_and_the_old_folder_works(
        portable, installed, tmp_path, monkeypatch, capsys):
    desktop = tmp_path / "用户 数据" / "OS Optics"
    monkeypatch.setenv("OSO_ROOT", str(installed))
    monkeypatch.delenv("OSO_DATA_DIR", raising=False)
    before = listing(portable)
    assert oso_launcher.main(["--import-data", str(portable), "--desktop", "--data-dir", str(desktop)]) == 0
    out = capsys.readouterr().out
    for rel, text in USER_FILES.items():  # sessions, attachments, projects, design tree, private skills, defaults
        assert (desktop / rel).read_text(encoding="utf-8") == text, rel
    web_patch = (desktop / oso_launcher.WEB_PROFILE_PATCH).read_text(encoding="utf-8")
    assert web_patch == (portable / "data" / oso_launcher.WEB_PROFILE_PATCH).read_text(encoding="utf-8")
    desktop_patch = (desktop / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8")
    assert desktop_patch == HEAD + MODEL + DEFAULT_MODEL + DESIGN_MODE + PRESET  # never the web server's address
    assert "web workbench" in out and "webserver" in out
    if os.name == "posix":
        assert stat.S_IMODE((desktop / "dsh" / ".credentials.yaml").stat().st_mode) == 0o600
    # rollback: the portable folder was only read and still starts with all its work
    assert listing(portable) == before
    old = oso_launcher.Bundle(portable)
    old.prepare_data()
    for rel, text in USER_FILES.items():
        assert (old.data / rel).read_text(encoding="utf-8") == text, rel


def test_a_desktop_setting_the_user_already_changed_is_kept_and_reported(portable, installed, tmp_path):
    desktop = tmp_path / "desktop data"
    bundle = oso_launcher.Bundle(installed, desktop)
    bundle.prepare_data()
    mine = DESIGN_MODE.replace("user-directed", "autonomous")
    write_tree(desktop, {oso_launcher.DESKTOP_PROFILE_PATCH: HEAD + mine})
    report = oso_launcher.import_user_data(bundle, (portable / "data").resolve(), desktop=True)
    assert (desktop / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8") == \
        HEAD + mine + MODEL + DEFAULT_MODEL + PRESET
    assert report["desktop_profile"]["conflicts"] == ["os-optics-workbench"]
    kept = Path(report["conflicts_folder"]) / oso_launcher.DESKTOP_PROFILE_PATCH
    assert kept.read_text(encoding="utf-8") == DESIGN_MODE
    assert (Path(report["replaced_folder"]) / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8") == \
        HEAD + mine  # what the import replaced is kept


def test_an_older_desktop_profile_is_imported_as_it_is(portable, installed, tmp_path):
    """A source that already has a desktop profile (an earlier desktop data folder) brings its own settings; the web
    workbench's are not mapped over them, and the desktop profile's runtime files are never imported."""
    write_tree(portable / "data", {oso_launcher.DESKTOP_PROFILE_PATCH: HEAD + PRESET,
                                   "dsh/profiles/desktop/node_modules/x/index.js": "code"})
    desktop = tmp_path / "desktop data"
    bundle = oso_launcher.Bundle(installed, desktop)
    bundle.prepare_data()
    report = oso_launcher.import_user_data(bundle, (portable / "data").resolve(), desktop=True)
    assert (desktop / oso_launcher.DESKTOP_PROFILE_PATCH).read_text(encoding="utf-8") == HEAD + PRESET
    assert report["desktop_profile"] is None
    assert not (desktop / "dsh/profiles/desktop/node_modules").exists()


def test_an_unreadable_web_profile_is_said_and_not_mapped(portable, installed, tmp_path, monkeypatch, capsys):
    write_tree(portable / "data", {oso_launcher.WEB_PROFILE_PATCH: "[{id: llm-pi-ai, config: {}}]\n"})
    desktop = tmp_path / "desktop data"
    monkeypatch.setenv("OSO_ROOT", str(installed))
    assert oso_launcher.main(["--import-data", str(portable), "--desktop", "--data-dir", str(desktop)]) == 0
    assert "set the models again" in capsys.readouterr().out.lower()
    assert not (desktop / oso_launcher.DESKTOP_PROFILE_PATCH).exists()


def test_a_separate_data_folder_gets_the_shipped_seed_and_never_a_used_portable_folders_work(portable, tmp_path):
    """The desktop app (or OSO_DATA_DIR) started from a portable folder that was used before: only what the bundle
    shipped under data/ (SHA256SUMS) is seeded; the portable folder's sessions, credentials and reports stay there,
    and what the user deleted in the separate folder does not come back at the next start."""
    separate = tmp_path / "desktop data"
    bundle = oso_launcher.Bundle(portable, separate)
    bundle.prepare_data()
    shipped = [rel[len("data/"):] for rel in oso_launcher.shipped_files(portable) if rel.startswith("data/")]
    assert shipped and all((separate / rel).is_file() for rel in shipped if not oso_launcher.is_managed(rel))
    for rel in set(USER_FILES) - set(shipped):
        assert not (separate / rel).exists(), rel
    assert not (separate / "oso" / "i").exists() and not (separate / "dsh" / ".credentials.yaml").exists()
    (separate / "oso" / "lan-model-hosts.txt").unlink()
    write_tree(separate, {"dsh/AGENTS.md": "mine\n"})
    bundle.prepare_data()
    assert (separate / "oso" / "lan-model-hosts.txt").is_file()  # a file the bundle ships is seeded again
    assert (separate / "dsh" / "AGENTS.md").read_text(encoding="utf-8") == "mine\n"
