"""OS Optics launcher: starts the Viewer, then the private runtime with the OS Optics workbench.

The platform scripts (launch.sh, launch.command, launch.cmd) clear PYTHONHOME and PYTHONPATH, merge the proxy bypass
list and run this file with the bundled Python (``python -I``). It uses only the standard library, plus the bundled
os-optics-kit for the Viewer's instance check.

    launch.sh [--workspace DIR] [--no-browser] [--lan-only]      start OS Optics (default)
    launch.sh --check                                            verify the installation (SHA256SUMS, versions)
    launch.sh --print-env                                        print the child environment as JSON and exit
    launch.sh --exit-after-ready                                 start, verify the Viewer and workbench, stop, exit 0
    launch.sh --headless [DSH ARGS...]                           run the headless profile in the workspace

Every child process gets the environment of ``child_environment``: OS Optics-owned DSH_HOME, DSH_AGENTS_HOME, HOME,
TMPDIR, XDG_*_HOME and (Windows) USERPROFILE, APPDATA and LOCALAPPDATA under the data directory, no inherited DSH_*,
npm_config_* or PNPM_* variable, telemetry off, the bundled catalog, no user site, no package index, the merged
NO_PROXY list and no PYTHONHOME. The calling shell and the system settings are never changed.
"""
from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

PRODUCT = "OS Optics"
LOOPBACK = "127.0.0.1"
LOOPBACK_BYPASS = ("127.0.0.1", "localhost")
#: Windows: the bundle root must stay short (MAX_PATH) unless long paths are enabled.
WINDOWS_ROOT_MAX = 60
VIEWER_START_TIMEOUT_S = 120.0
WORKBENCH_START_TIMEOUT_S = 90.0
#: Harness launcher contract (os-optics-harness dsh/composition/launcher-environment.json); the build copies the file
#: to app/composition/ and these defaults are used only when it is missing (unit tests). The launcher applies its
#: ``set``, ``unset`` and overlays but not its ``paths`` (HOME/.os-optics/runtime of an installer's per-user data
#: directory): this portable distribution keeps the layout of os-optics-agent#1 (data/dsh, data/agents), where the
#: build pre-installs the workbench plugin and the skill. See docs/install.md, "Folders".
DEFAULT_CONTRACT = {
    "set": {"DSH_TELEMETRY_DISABLED": "1", "DSH_TELEMETRY_MODE": "DISABLED"},
    "unset": ["DSH_PERMISSION_MODE", "DSH_TELEMETRY_OTLP_URL", "DSH_PRODUCT_ANALYTICS_OTLP_URL", "PI_CACHE_RETENTION",
              "XDG_RUNTIME_DIR"],
    "overlays": {"common": ["os-optics.patch.yml"], "gui": ["os-optics-gui.patch.yml"],
                 "lanOnly": ["lan-only.patch.yml"], "lanOnlyGui": ["lan-only-gui.patch.yml"]},
    "overlayOrder": ["common", "gui", "lanOnly", "lanOnlyGui"],
}
#: Variables a caller's shell could use to redirect the bundled runtimes; never inherited by OS Optics children.
SCRUBBED = ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONEXECUTABLE", "VIRTUAL_ENV",
            "CONDA_PREFIX", "NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS_OVERRIDE", "DSH_CLIENT_BUILD_PROFILE")
#: Prefixes of variables through which a separate DeepSeek Harness installation, or the caller's npm and pnpm, could
#: reach the private runtime and its plugin manager (DSH_PROFILE, npm_config_prefix, PNPM_HOME, ...): every inherited
#: one is dropped (case-insensitively); the launcher then sets its own DSH_* values.
SCRUBBED_PREFIXES = ("DSH_", "NPM_CONFIG_", "PNPM_")
IDENTITY_PATCH = "os-optics-identity.patch.yml"
#: Folders of the data directory that every start creates (the child environment points into them).
PRIVATE_DIRS = ("home", "tmp", "mpl", "pycache", "oso/run", "oso/logs", "dsh", "agents", "xdg/data", "xdg/cache",
                "xdg/config", "xdg/state", "localappdata", "appdata")


class LaunchError(Exception):
    """A startup error shown to the user (one line, then the details)."""

    def __init__(self, code: str, message: str, details: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.details = details


# ------------------------------------------------------------------------------------------------- pure functions

def split_bypass(value: str | None) -> list[str]:
    """Entries of one NO_PROXY value: comma or whitespace separated, empty entries dropped."""
    if not value:
        return []
    return [item for item in re.split(r"[,\s]+", value.strip()) if item]


def merge_no_proxy(inherited: list[str | None], lan_hosts: list[str] = ()) -> str:
    """The OS Optics bypass list: every inherited entry (NO_PROXY, then no_proxy) in order, then 127.0.0.1 and
    localhost, then the configured LAN model hosts; duplicates (case-insensitive) dropped, first spelling kept."""
    seen: set[str] = set()
    merged: list[str] = []
    for item in [entry for value in inherited for entry in split_bypass(value)] + list(LOOPBACK_BYPASS) + \
            [host for host in lan_hosts if host]:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            merged.append(item)
    return ",".join(merged)


def is_lan_host(host: str) -> bool:
    """A host that names a loopback, private or link-local address, or a non-public name (single label, .local,
    .lan, .internal, .home.arpa). Public names are never bypassed automatically: a proxy may be their only route."""
    host = host.strip().strip("[]").rstrip(".").lower()
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa", ".localhost"))
    return address.is_private or address.is_loopback or address.is_link_local


_BASE_URL = re.compile(r"""^\s*base_?url\s*:\s*['"]?([^'"\s#]+)""", re.IGNORECASE | re.MULTILINE)


def configured_model_hosts(patch_texts: list[str]) -> list[str]:
    """Hosts of the custom model endpoints (``baseURL:``) the Models page wrote, in order, LAN hosts only."""
    hosts: list[str] = []
    for text in patch_texts:
        for url in _BASE_URL.findall(text):
            try:
                host = urlsplit(url).hostname
            except ValueError:
                continue
            if host and is_lan_host(host) and host not in hosts:
                hosts.append(host)
    return hosts


def read_host_list(text: str) -> list[str]:
    """Hosts of lan-model-hosts.txt: one per line or comma separated, '#' starts a comment."""
    hosts: list[str] = []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        hosts.extend(split_bypass(line))
    return hosts


def path_entries(root: Path, os_name: str) -> list[str]:
    """PATH entries of the bundle, first to last: the python -m wrappers, Python, Node, the runtime's own tools."""
    if os_name == "win32":
        return [str(root / "bin"), str(root / "runtime" / "python"), str(root / "runtime" / "python" / "Scripts"),
                str(root / "runtime" / "node"), str(root / "app" / "node_modules" / ".bin")]
    return [str(root / "bin"), str(root / "runtime" / "python" / "bin"), str(root / "runtime" / "node" / "bin"),
            str(root / "app" / "node_modules" / ".bin")]


def child_environment(inherited: dict[str, str], *, root: Path, data: Path, os_name: str,
                      lan_hosts: list[str] = (), contract: dict | None = None, version: str = "") -> dict[str, str]:
    """The environment of every OS Optics child process (Viewer, runtime, tools), from the caller's environment.

    The caller's proxy settings are kept for other destinations; loopback and the configured LAN model hosts are
    added to the bypass list. On Windows the environment is case-insensitive: one NO_PROXY entry is written."""
    contract = contract or DEFAULT_CONTRACT
    windows = os_name == "win32"
    env = dict(inherited)
    for name in list(env):
        upper = name.upper()
        if upper in SCRUBBED or name in contract.get("unset", ()) or upper in ("NO_PROXY",) or \
                upper.startswith(SCRUBBED_PREFIXES):
            del env[name]
    no_proxy = merge_no_proxy([inherited.get("NO_PROXY"), inherited.get("no_proxy")] if not windows else
                              [next((v for k, v in inherited.items() if k.upper() == "NO_PROXY"), None)], lan_hosts)
    env.update(contract.get("set", {}))
    env.update({
        "HOME": str(data / "home"),
        "DSH_HOME": str(data / "dsh"),
        "DSH_AGENTS_HOME": str(data / "agents"),
        "TMPDIR": str(data / "tmp"),
        # the runtime's plugin manager (pnpm) keeps its store, cache and state under these: never the caller's
        "XDG_DATA_HOME": str(data / "xdg" / "data"),
        "XDG_CACHE_HOME": str(data / "xdg" / "cache"),
        "XDG_CONFIG_HOME": str(data / "xdg" / "config"),
        "XDG_STATE_HOME": str(data / "xdg" / "state"),
        "OPENSCI_CATALOG_DIR": str(data / "opensci" / "catalog"),
        "OPENSCI_CATALOG_CHECK_INTERVAL": "0",
        "PYTHONNOUSERSITE": "1",
        "PYTHONPYCACHEPREFIX": str(data / "pycache"),
        "PYTHONUTF8": "1",
        "PIP_NO_INDEX": "1",
        "PIP_FIND_LINKS": str(root / "wheels"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(data / "mpl"),
        "OS_OPTICS_PRODUCT": PRODUCT,
        "OS_OPTICS_ROOT": str(root),
        "OS_OPTICS_DATA": str(data),
        "NO_PROXY": no_proxy,
    })
    if version:
        env["OS_OPTICS_VERSION"] = version
    if windows:
        env["TEMP"] = env["TMP"] = str(data / "tmp")
        # Node's os.homedir() reads USERPROFILE on Windows (libuv uv_os_homedir; HOME on POSIX, set above), and npm
        # and pnpm keep their global configuration, prefix, store and cache under APPDATA and LOCALAPPDATA: all of
        # them point into the data folder, keeping the existing spelling of each name (the environment is
        # case-insensitive). Windows' own known-folder APIs do not read these variables.
        for name, sub in (("USERPROFILE", "home"), ("APPDATA", "appdata"), ("LOCALAPPDATA", "localappdata")):
            key = next((k for k in env if k.upper() == name), name)
            env[key] = str(data / sub)
    else:
        env["no_proxy"] = no_proxy
    path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
    env[path_key] = os.pathsep.join(path_entries(root, os_name) + split_path(inherited.get(path_key, "")))
    if os_name.startswith("linux"):
        overlay = root / "runtime" / "lib"
        if overlay.is_dir() and any(overlay.iterdir()):
            env["LD_LIBRARY_PATH"] = os.pathsep.join([str(overlay)] + split_path(inherited.get("LD_LIBRARY_PATH", "")))
    return env


def split_path(value: str) -> list[str]:
    return [item for item in value.split(os.pathsep) if item]


def overlay_files(composition: Path, contract: dict, *, profile: str, lan_only: bool) -> list[Path]:
    """The --patch overlays in the harness contract's order, then the OS Optics identity overlay (GUI profiles)."""
    groups = ["common"] + (["gui"] if profile != "headless" else [])
    if lan_only:
        groups += ["lanOnly"] + (["lanOnlyGui"] if profile != "headless" else [])
    files = [composition / name for group in contract.get("overlayOrder", []) if group in groups
             for name in contract.get("overlays", {}).get(group, [])]
    if profile != "headless":
        files.append(composition / IDENTITY_PATCH)
    return files


def windows_root_problem(root: Path, long_paths_enabled: bool) -> str | None:
    if len(str(root)) <= WINDOWS_ROOT_MAX or long_paths_enabled:
        return None
    return (f"the OS Optics folder path is {len(str(root))} characters long; keep it at most {WINDOWS_ROOT_MAX} "
            f"(for example C:\\OSO\\{root.name}) or enable Windows long paths (LongPathsEnabled)")


def redact_token(text: str) -> str:
    return re.sub(r"([?&]token=)[^\s&]+", r"\1<redacted>", text)


# ------------------------------------------------------------------------------------------------- the bundle

class Bundle:
    def __init__(self, root: Path, data: Path | None = None) -> None:
        self.root = root
        self.data = data or root / "data"
        self.windows = sys.platform == "win32"
        lock = root / "versions.lock.json"
        self.lock = json.loads(lock.read_text(encoding="utf-8")) if lock.is_file() else {}
        self.version = str(self.lock.get("product", {}).get("version", ""))
        contract_file = root / "app" / "composition" / "launcher-environment.json"
        self.contract = json.loads(contract_file.read_text(encoding="utf-8")) if contract_file.is_file() \
            else DEFAULT_CONTRACT

    @property
    def python(self) -> Path:
        return self.root / "runtime" / "python" / ("python.exe" if self.windows else "bin/python3")

    @property
    def node(self) -> Path:
        return self.root / "runtime" / "node" / ("node.exe" if self.windows else "bin/node")

    @property
    def dsh(self) -> Path:
        return self.root / "app" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"

    def tool(self, name: str) -> list[str]:
        """Argv of a bundled Python tool (what the bin/ wrapper runs)."""
        module = {"os-optics": "os_optics", "os-optics-kit": "os_optics_kit", "os-optics-lens": "os_optics_lens"}[name]
        return [str(self.python), "-s", "-P", "-m", module]

    def lan_hosts(self, environ: dict[str, str]) -> list[str]:
        hosts: list[str] = []
        listed = self.data / "oso" / "lan-model-hosts.txt"
        if listed.is_file():
            hosts += read_host_list(listed.read_text(encoding="utf-8", errors="replace"))
        hosts += split_bypass(environ.get("OSO_LAN_MODEL_HOSTS", ""))
        profiles = self.data / "dsh" / "profiles"
        texts = [p.read_text(encoding="utf-8", errors="replace") for p in sorted(profiles.glob("*/cordis.patch.yml"))] \
            if profiles.is_dir() else []
        return hosts + [h for h in configured_model_hosts(texts) if h not in hosts]

    def environment(self, environ: dict[str, str] | None = None) -> dict[str, str]:
        environ = dict(os.environ if environ is None else environ)
        return child_environment(environ, root=self.root, data=self.data, os_name=sys.platform,
                                 lan_hosts=self.lan_hosts(environ), contract=self.contract, version=self.version)

    def prepare_data(self) -> None:
        for sub in PRIVATE_DIRS:
            (self.data / sub).mkdir(parents=True, exist_ok=True)
        seed = self.root / "data"
        if self.data.resolve() != seed.resolve() and seed.is_dir():
            # a separate data directory (OSO_DATA_DIR) starts as a copy of the bundle's seed; existing files are kept
            for src in seed.rglob("*"):
                dest = self.data / src.relative_to(seed)
                if src.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)

    def default_workspace(self) -> Path:
        workspace = self.data / "workspace"
        if not workspace.exists() and (self.root / "workspace").is_dir():
            shutil.copytree(self.root / "workspace", workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace


def long_paths_enabled() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import winreg  # noqa: PLC0415
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            return winreg.QueryValueEx(key, "LongPathsEnabled")[0] == 1
    except OSError:
        return False


def check_ipv4_loopback() -> None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((LOOPBACK, 0))
    except OSError as exc:
        raise LaunchError("IPV4_LOOPBACK_UNAVAILABLE", "IPv4 loopback (127.0.0.1) is not available on this computer; "
                          "the OS Optics workbench and Viewer require it", str(exc)) from exc


def port_free(port: int) -> bool:
    if not 1024 <= port <= 65535:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((LOOPBACK, port))
        except OSError:
            return False
    return True


def os_assigned_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOOPBACK, 0))
        return probe.getsockname()[1]


def write_private(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=1)
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------- children

class Child:
    """A managed child process whose output goes to a log file; ``first_line`` / ``match`` read its stdout."""

    def __init__(self, name: str, argv: list[str], *, env: dict, cwd: Path, log: Path) -> None:
        self.name = name
        log.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(log, "a", encoding="utf-8", errors="replace")  # noqa: SIM115
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(argv, env=env, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, creationflags=flags,
                                     start_new_session=sys.platform != "win32")
        self.lines: list[str] = []
        self.stderr: list[str] = []
        self._event = threading.Event()
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, self.stderr), daemon=True).start()

    def _pump(self, stream, sink: list[str]) -> None:
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            sink.append(line)
            self.log.write(f"[{self.name}] {redact_token(line)}\n")
            self.log.flush()
            self._event.set()
        self._event.set()

    def wait_for(self, predicate, timeout: float):
        """The first stdout line for which ``predicate`` returns a value, or None when the process exits first."""
        deadline = time.monotonic() + timeout
        checked = 0
        while time.monotonic() < deadline:
            while checked < len(self.lines):
                value = predicate(self.lines[checked])
                checked += 1
                if value is not None:
                    return value
            if self.proc.poll() is not None and checked >= len(self.lines):
                time.sleep(0.1)
                if checked >= len(self.lines):
                    return None
            self._event.wait(0.2)
            self._event.clear()
        raise LaunchError("STARTUP_TIMEOUT", f"{self.name} did not become ready within {timeout:.0f} s")

    def stop(self, grace: float = 8.0) -> None:
        if self.proc.poll() is None:
            try:
                if sys.platform == "win32":
                    self.proc.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(self.proc.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                self.proc.wait(grace)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    if sys.platform == "win32":
                        self.proc.kill()
                    else:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(5)
        self.log.close()


def _json_line(line: str):
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        doc = json.loads(line)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _wait_or_stop(child: "Child", predicate, timeout: float):
    """``child.wait_for``; a child that is still starting when the wait ends (STARTUP_TIMEOUT) is stopped first, so a
    failed start never leaves a process (in its own session or process group) behind."""
    try:
        return child.wait_for(predicate, timeout)
    except BaseException:
        child.stop()
        raise


# ------------------------------------------------------------------------------------------------- the Viewer

#: The Viewer's endpoint descriptor, relative to the workspace: the only place the OS Optics workbench plugin
#: (os-optics-harness) reads it from.
DESCRIPTOR_REL = (".os-optics", "run", "viewer.json")
#: Creates the workspace's design-tree store through the Kit's own API (idempotent; validates an existing VERSION).
_CREATE_STORE = (
    "import json, sys\n"
    "try:\n"
    "    from os_optics_kit.tree.store import open_store\n"
    "except ImportError:\n"
    "    print(json.dumps({'store': None})); sys.exit(0)\n"
    "open_store(sys.argv[1], create=True)\n"
    "print(json.dumps({'store': 'ok'}))\n")


def descriptor_file(workspace: Path) -> Path:
    return workspace.joinpath(*DESCRIPTOR_REL)


def viewer_supports_tree(bundle: Bundle, env: dict) -> bool:
    out = subprocess.run(bundle.tool("os-optics-kit") + ["view", "--help"], env=env, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=120)
    return "--tree" in out.stdout


def ensure_tree_store(bundle: Bundle, workspace: Path, env: dict) -> bool:
    """Whether the workspace holds a design-tree store (``.os-optics/VERSION``), creating one through the bundled
    Kit's API when there is none. False only for a Kit without design trees; a store the Kit refuses (another
    schema version, damaged) is a startup error."""
    if (workspace / ".os-optics" / "VERSION").is_file():
        return True
    argv = [str(bundle.python), "-s", "-P", "-c", _CREATE_STORE, str(workspace)]
    out = subprocess.run(argv, env=env, cwd=str(workspace), capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=120)
    doc = _json_line(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else None
    if out.returncode != 0 or doc is None:
        raise LaunchError("TREE_STORE", f"could not create the design-tree store of the workspace {workspace}",
                          out.stderr[-2000:])
    return doc.get("store") == "ok" and (workspace / ".os-optics" / "VERSION").is_file()


def kit_workspace_of(bundle: Bundle, path: Path) -> Path | None:
    """The workspace the bundled Kit's Viewer assigns to the input ``path`` (where it publishes its descriptor), or
    None when this Kit does not say."""
    sys.path.insert(0, str(_site_packages(bundle)))
    try:
        from os_optics_kit.viewer import endpoint  # noqa: PLC0415
    except ImportError:
        return None
    finally:
        sys.path.pop(0)
    workspace_of = getattr(endpoint, "workspace_of", None)
    return Path(workspace_of(path)).resolve() if workspace_of is not None else None


def viewer_target(bundle: Bundle, workspace: Path, env: dict) -> list[str]:
    """The Viewer's input, chosen so that its descriptor is ``<workspace>/.os-optics/run/viewer.json``, the file the
    workbench plugin reads. The workspace gets a design-tree store first (created with the Kit's API when missing).

    A Kit with the design-tree source views the delivered Project (else a starter Project at the workspace root)
    with ``--tree <workspace>`` (os-optics-kit#161, the pinned Kit), which publishes the descriptor in that workspace
    and records it as the descriptor's ``tree_root``. An older Kit without ``--tree`` (os-optics-kit#162 alone)
    publishes it in the workspace of its input - the nearest folder holding ``.os-optics/VERSION`` - so the delivered
    Project is viewed only when the Kit resolves it to the workspace; otherwise the input stays at the workspace root
    (the starter Project)."""
    workspace = workspace.resolve()
    has_store = ensure_tree_store(bundle, workspace, env)
    delivered = workspace / "deliverable" / "project.json"
    if has_store and viewer_supports_tree(bundle, env):
        project = delivered if delivered.is_file() else starter_file(bundle, workspace, env)
        return [str(project), "--tree", str(workspace)]  # --tree after PATH (os-optics-kit view)
    if delivered.is_file() and kit_workspace_of(bundle, delivered) == workspace:
        return [str(delivered)]
    return [str(starter_file(bundle, workspace, env))]


def starter_file(bundle: Bundle, workspace: Path, env: dict) -> Path:
    start = workspace / ".os-optics-viewer-start.json"
    if not start.is_file():
        start.write_bytes(starter_project(bundle, env))
    return start


#: A catalog-free Kit case: the Viewer's starter Project must not need the online catalog.
STARTER_CASE = "ideal-lens-focus"


def starter_project(bundle: Bundle, env: dict) -> bytes:
    """A native Project for the Viewer to show before the first design: a catalog-free Kit case, else the engine's
    example (which needs the catalog)."""
    with tempfile.TemporaryDirectory(dir=env.get("TMPDIR")) as tmp:
        out = subprocess.run(bundle.tool("os-optics-kit") + ["cases", "copy", STARTER_CASE, "--dest", tmp], env=env,
                             capture_output=True, timeout=300, cwd=tmp)
        project = Path(tmp) / STARTER_CASE / "project.json"
        if out.returncode == 0 and project.is_file():
            return project.read_bytes()
        out = subprocess.run(bundle.tool("os-optics") + ["project", "example"], env=env, capture_output=True,
                             timeout=300, cwd=tmp)
    if out.returncode != 0 or not out.stdout.strip().startswith(b"{"):
        raise LaunchError("VIEWER_INPUT", "could not prepare the Viewer's starter Project",
                          out.stderr.decode("utf-8", "replace")[-2000:] + out.stdout.decode("utf-8", "replace")[-1000:])
    return out.stdout


def verify_viewer(bundle: Bundle, workspace: Path, parent_origin: str, record: dict, env: dict,
                  tree_root: Path | None = None) -> dict:
    """Kit instance verification: the descriptor is a private canonical http://127.0.0.1:<port>/ endpoint that
    admits exactly this workbench origin (never a ``:*`` wildcard), serves the design tree ``tree_root`` when the
    Viewer was started with ``--tree``, and its Viewer answers the authenticated (HMAC) health check."""
    sys.path.insert(0, str(_site_packages(bundle)))
    try:
        from os_optics_kit.viewer import endpoint  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    endpoint_file = Path(record.get("embed", {}).get("endpoint_file") or endpoint.default_endpoint_file(workspace))
    expected = descriptor_file(workspace)
    if os.path.normcase(str(endpoint_file.resolve())) != os.path.normcase(str(expected.resolve())):
        raise LaunchError("VIEWER_DESCRIPTOR", f"the Viewer published its descriptor at {endpoint_file}, not at "
                          f"{expected}, where the OS Optics workbench reads it")
    descriptor = endpoint.read_descriptor(endpoint_file)
    if descriptor is None:
        raise LaunchError("VIEWER_DESCRIPTOR", f"the Viewer published no valid private descriptor at {endpoint_file}")
    port = endpoint.canonical_port(descriptor)
    if port is None or descriptor.get("url") != f"http://{LOOPBACK}:{port}/":
        raise LaunchError("VIEWER_DESCRIPTOR", f"the Viewer descriptor names {descriptor.get('url')!r}, not a "
                          f"canonical http://{LOOPBACK}:<port>/ endpoint")
    origins = (descriptor.get("embed") or {}).get("parent_origins") or []
    if parent_origin not in origins:
        raise LaunchError("VIEWER_DESCRIPTOR", f"the Viewer does not admit the workbench origin {parent_origin}")
    if origins != [parent_origin]:
        raise LaunchError("VIEWER_DESCRIPTOR", f"the Viewer admits {origins}, not exactly the workbench origin "
                          f"{parent_origin}")
    if tree_root is not None:
        served = descriptor.get("tree_root")
        if not served or os.path.normcase(str(Path(served).resolve())) != \
                os.path.normcase(str(Path(tree_root).resolve())):
            raise LaunchError("VIEWER_DESCRIPTOR", f"the Viewer serves the design tree {served!r}, not the "
                              f"workspace's {tree_root}")
    if record.get("instance_id") and record.get("instance_id") != descriptor.get("instance_id"):
        raise LaunchError("VIEWER_DESCRIPTOR", "the Viewer descriptor names another instance than the one started")
    if not endpoint.probe(descriptor):
        raise LaunchError("VIEWER_IDENTITY", "the Viewer at the published endpoint failed the instance check")
    return {key: descriptor[key] for key in ("url", "origin", "port", "pid", "instance_id", "kit_version",
                                             "started_at", "input", "tree_root") if key in descriptor} | \
        {"endpoint_file": str(expected)}


def retract_descriptor(bundle: Bundle, info: dict | None, wait_s: float = 2.0) -> bool:
    """Remove the descriptor of a Viewer this launcher started and has stopped, if it still names that instance.
    On Windows the stop is CTRL_BREAK (or TerminateProcess after the grace period), which the Viewer cannot answer
    by retracting its own descriptor; elsewhere the Viewer normally retracted it already and this finds nothing."""
    info = info or {}
    if not info.get("instance_id") or not info.get("endpoint_file") or info.get("reused"):
        return False
    sys.path.insert(0, str(_site_packages(bundle)))
    try:
        from os_optics_kit.viewer import endpoint  # noqa: PLC0415
    except ImportError:
        return False
    finally:
        sys.path.pop(0)
    return bool(endpoint.retract(Path(info["endpoint_file"]), info["instance_id"], wait_s=wait_s))


def _site_packages(bundle: Bundle) -> Path:
    if bundle.windows:
        return bundle.root / "runtime" / "python" / "Lib" / "site-packages"
    found = sorted((bundle.root / "runtime" / "python" / "lib").glob("python3*/site-packages"))
    return found[-1] if found else bundle.root / "runtime" / "python" / "lib"


def _wait_exit(child: "Child", timeout: float, message: str, *, raise_error: bool = False) -> None:
    """Wait for a child that should be exiting. One still running after ``timeout`` is stopped (never left behind),
    then, with ``raise_error``, reported as VIEWER_FAILED; without it the caller reports its own error."""
    try:
        child.proc.wait(timeout)
    except subprocess.TimeoutExpired:
        child.stop()
        if raise_error:
            raise LaunchError("VIEWER_FAILED", f"{message} within {timeout:.0f} s; it was stopped",
                              "\n".join(child.stderr[-20:])) from None


def start_viewer(bundle: Bundle, workspace: Path, parent_origin: str, env: dict) -> tuple[Child | None, dict]:
    target = viewer_target(bundle, workspace, env)
    tree_root = Path(target[target.index("--tree") + 1]) if "--tree" in target else None
    argv = bundle.tool("os-optics-kit") + ["view", *target, "--live", "--embed",
                                          "--ensure", "--no-open", "--port", "0", "--parent-origin", parent_origin]
    child = Child("viewer", argv, env=env, cwd=workspace, log=bundle.data / "oso" / "logs" / "viewer.log")
    record = _wait_or_stop(child, _json_line, VIEWER_START_TIMEOUT_S)
    if record is None or record.get("error"):
        _wait_exit(child, 10, "the OS Optics Viewer reported an error but did not exit")
        error = record.get("error") if record else None
        if error is None:
            error = next((doc.get("error") for doc in map(_json_line, child.stderr) if doc and doc.get("error")), None)
        child.stop()
        code = (error or {}).get("code", "VIEWER_FAILED")
        message = (error or {}).get("message", "the Viewer exited before it was ready")
        hint = " (IPv4 loopback 127.0.0.1 is required)" \
            if str(code).startswith("EMBED_") and code not in VIEWER_OPTIONAL_ERRORS else ""
        raise LaunchError(code, f"the OS Optics Viewer could not start: {message}{hint}",
                          "\n".join(child.stderr[-20:]))
    if record.get("reused"):
        _wait_exit(child, 30, "the OS Optics Viewer's reuse check did not exit", raise_error=True)
        child.stop()
        return None, verify_viewer(bundle, workspace, parent_origin, record, env, tree_root) | {"reused": True}
    try:
        return child, verify_viewer(bundle, workspace, parent_origin, record, env, tree_root) | {"reused": False}
    except LaunchError:
        child.stop()
        raise


#: Viewer startup errors after which OS Optics still starts, without the embedded Viewer: a folder above the
#: workspace that another user owns or may write to (the Kit's endpoint rule, like ssh's StrictModes, refuses to
#: publish the Viewer's private descriptor there). A folder ownership quirk must not stop the whole application; every
#: other Viewer error still does.
VIEWER_OPTIONAL_ERRORS = ("EMBED_ENDPOINT_UNPROTECTED",)
_UNSAFE_ANCESTOR = re.compile(r"its ancestor (?P<folder>.+?) (?P<why>belongs to another user|is writable by other "
                              r"users|is writable by its group)")
_UNSAFE_AT = re.compile(r"cannot keep the viewer endpoint private at (?P<at>.+?): (?P<why>.+)$", re.S)


def viewer_off(exc: LaunchError) -> dict:
    """The launcher record of a start without the Viewer (``viewer`` in launcher.json and OSO_READY): the error
    code, a plain-words reason and, when the Kit names it, the parent folder at fault."""
    message = str(exc)
    ancestor = _UNSAFE_ANCESTOR.search(message)
    at = _UNSAFE_AT.search(message)
    if ancestor:
        why = {"belongs to another user": "belongs to another user"}.get(ancestor.group("why"),
                                                                        "can be changed by other users")
        reason = f"the parent folder {ancestor.group('folder')} {why}"
    elif at:
        reason = f"the folder {at.group('at')} cannot be kept private ({at.group('why').strip()})"
    else:
        reason = message
    return {"disabled": exc.code, "reason": reason, "folder": ancestor.group("folder") if ancestor else None,
            "message": message}


def holds_bundle(folder: str | None, bundle: "Bundle | None") -> bool:
    """Whether ``folder`` is the bundle's root or data folder or one of their parent folders (as given or resolved):
    then other users can change OS Optics itself, not only the Viewer's folder."""
    if not folder or bundle is None:
        return False
    named = {os.path.normcase(os.path.normpath(p)) for p in (os.path.abspath(folder), os.path.realpath(folder))}
    for place in (bundle.root, bundle.data):
        for form in (os.path.abspath(place), os.path.realpath(place)):
            path = Path(form)
            if any(os.path.normcase(os.path.normpath(p)) in named for p in (path, *path.parents)):
                return True
    return False


def viewer_off_warning(info: dict, bundle: "Bundle | None" = None) -> str:
    """The one-line warning of a start without the Viewer. When the unsafe folder holds the OS Optics folder itself
    (holds_bundle), it does not say that everything else works: other users could change OS Optics' own files."""
    start = (f"{PRODUCT}: the 3D viewer is off for this session because {info['reason']}, so {PRODUCT} cannot keep "
             f"the viewer's connection details private.")
    move = (f"move the {PRODUCT} folder (and your workspace, if it is elsewhere) into a folder only you own, such as "
            f"your home folder, and start {PRODUCT} again. [{info['disabled']}]")
    if holds_bundle(info.get("folder"), bundle):
        return (f"{start} Other users can also change the {PRODUCT} folder itself ({bundle.root}), and with it the "
                f"programs {PRODUCT} runs: that matters more than the 3D viewer. To be safe, {move}")
    return f"{start} Everything else works. To turn the viewer on, {move}"


def start_viewer_or_off(bundle: Bundle, workspace: Path, parent_origin: str, env: dict,
                        warned: set | None = None) -> tuple[Child | None, dict]:
    """``start_viewer``; a VIEWER_OPTIONAL_ERRORS refusal gives no Viewer (None) and its ``viewer_off`` record, after
    a warning on stderr (once per reason in ``warned``). The workbench then shows that no Viewer runs for the
    workspace: no descriptor is published."""
    try:
        return start_viewer(bundle, workspace, parent_origin, env)
    except LaunchError as exc:
        if exc.code not in VIEWER_OPTIONAL_ERRORS:
            raise
        info = viewer_off(exc)
        if warned is None or info["reason"] not in warned:
            print(viewer_off_warning(info, bundle), file=sys.stderr, flush=True)
        if warned is not None:
            warned.add(info["reason"])
        return None, info


# ------------------------------------------------------------------------------------------------- the workbench

_URL = re.compile(r"dsh web: (http://\S+)")


def start_workbench(bundle: Bundle, workspace: Path, port: int, env: dict, *, lan_only: bool) -> tuple[Child, str]:
    patches = overlay_files(bundle.root / "app" / "composition", bundle.contract, profile="web", lan_only=lan_only)
    argv = [str(bundle.node), str(bundle.dsh), "--profile", "web",
            *[arg for patch in patches for arg in ("--patch", str(patch))],
            "--no-open", "--host", LOOPBACK, "--port", str(port)]
    child = Child("workbench", argv, env=env, cwd=workspace, log=bundle.data / "oso" / "logs" / "workbench.log")
    url = _wait_or_stop(child, lambda line: (m := _URL.search(line)) and m.group(1), WORKBENCH_START_TIMEOUT_S)
    if url is None:
        child.stop()
        busy = any("EADDRINUSE" in line for line in child.stderr + child.lines)
        raise LaunchError("WORKBENCH_PORT_BUSY" if busy else "WORKBENCH_FAILED",
                          "the OS Optics workbench runtime did not start", redact_token("\n".join(child.stderr[-30:])))
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    if origin != f"http://{LOOPBACK}:{port}":
        child.stop()
        raise LaunchError("WORKBENCH_ORIGIN", f"the runtime serves {origin}, expected http://{LOOPBACK}:{port}")
    return child, url


def choose_port(state_file: Path) -> int:
    try:
        preferred = int(json.loads(state_file.read_text(encoding="utf-8")).get("workbench_port", 0))
    except (OSError, ValueError, AttributeError):
        preferred = 0
    return preferred if port_free(preferred) else os_assigned_port()


def launch(bundle: Bundle, args: argparse.Namespace) -> int:
    check_ipv4_loopback()
    bundle.prepare_data()
    env = bundle.environment()
    workspace = Path(args.workspace).resolve() if args.workspace else bundle.default_workspace()
    workspace.mkdir(parents=True, exist_ok=True)
    run_dir = bundle.data / "oso" / "run"
    state_file = bundle.data / "oso" / "state.json"
    lock_file = run_dir / "launcher.json"
    if lock_file.is_file() and not args.exit_after_ready:
        running = running_instance(lock_file)
        if running is not None:
            print(f"{PRODUCT} is already running from this folder.")
            _open(running["url"], args)
            return 0
    lan_only = args.lan_only or (bundle.data / "oso" / "lan-only").exists() or env.get("OSO_LAN_ONLY") == "1"
    viewer = workbench = None
    viewer_info: dict = {}
    warned: set[str] = set()

    def retract_stopped(child: "Child | None", info: dict, wait_s: float = 2.0) -> None:
        """After stopping a Viewer this launcher started: retract its descriptor, only once its process has exited
        (a Viewer that survived its stop keeps the descriptor that lets the next --ensure find it)."""
        if child is None:
            return
        with contextlib.suppress(Exception):
            if child.proc.poll() is None:
                child.proc.wait(1)
            if child.proc.poll() is not None:
                retract_descriptor(bundle, info, wait_s=wait_s)

    def stop_children(grace: float = 8.0) -> None:
        # reads the current viewer and workbench (a restarted Viewer included)
        for child in (workbench, viewer):
            if child is not None:
                child.stop(grace)
        with contextlib.suppress(OSError, ValueError):
            if lock_file.is_file() and json.loads(lock_file.read_text(encoding="utf-8")).get("pid") == os.getpid():
                lock_file.unlink()
        retract_stopped(viewer, viewer_info, wait_s=0.5 if grace < 8.0 else 2.0)

    restore_signals = install_stop_handlers(on_console_close=lambda: stop_children(grace=2.0))
    try:
        for attempt in range(3):
            port = choose_port(state_file)
            origin = f"http://{LOOPBACK}:{port}"
            viewer, viewer_info = start_viewer_or_off(bundle, workspace, origin, env, warned)  # Viewer first
            try:
                workbench, url = start_workbench(bundle, workspace, port, env, lan_only=lan_only)
                break
            except LaunchError as exc:
                if viewer is not None:
                    viewer.stop()
                    retract_stopped(viewer, viewer_info)
                    viewer = None
                if exc.code != "WORKBENCH_PORT_BUSY" or attempt == 2:
                    raise
        write_private(state_file, {"workbench_port": port})
        ready = {"product": PRODUCT, "version": bundle.version, "pid": os.getpid(), "url": url, "origin": origin,
                 "workspace": str(workspace), "viewer": viewer_info, "lan_only": lan_only,
                 "workbench_pid": workbench.proc.pid}
        write_private(lock_file, ready)
        shown = "Viewer off" if viewer_info.get("disabled") else \
            f"Viewer {viewer_info.get('url')}{', reused' if viewer_info.get('reused') else ''}"
        print(f"{PRODUCT} {bundle.version}: workbench {origin}/ ({shown}); workspace {workspace}")
        if args.exit_after_ready:
            summary = {key: value for key, value in ready.items() if key != "url"}
            summary["workbench_http"] = probe_workbench(url)
            print("OSO_READY " + json.dumps(summary, sort_keys=True), flush=True)
            return 0
        _open(url, args)
        print("Press Ctrl+C to stop OS Optics.")
        while workbench.proc.poll() is None:
            if viewer is not None and viewer.proc.poll() is not None:
                print("The Viewer stopped; restarting it.", file=sys.stderr)
                viewer, viewer_info = start_viewer_or_off(bundle, workspace, origin, env, warned)
                if viewer_info.get("disabled"):
                    write_private(lock_file, ready | {"viewer": viewer_info})
            time.sleep(1.0)
        return workbench.proc.returncode or 0
    except KeyboardInterrupt:
        return 0
    finally:
        ignore_stop_signals()  # a second signal must not interrupt the cleanup
        try:
            stop_children()
        finally:
            restore_signals()


#: Signals that end a start: Ctrl+C, ``kill``, and the hang-up sent when the Terminal window behind launch.sh or
#: launch.command is closed. The children run in their own sessions (process groups), so they never receive these
#: themselves; the handlers turn each into SystemExit, and launch()'s cleanup stops them.
STOP_SIGNALS = ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK")
#: Windows console events that end the process right after the handlers return: close, log off, shut down.
CONSOLE_CLOSE_EVENTS = (2, 5, 6)


def _stop_signals() -> list[int]:
    return [getattr(signal, name) for name in STOP_SIGNALS if hasattr(signal, name)]


def _exit_on_signal(signum, frame) -> None:
    raise SystemExit(0 if signum == signal.SIGINT else 128 + int(signum))


def install_stop_handlers(on_console_close=None):
    """Install the stop handlers (main thread only); returns a function that restores the previous ones.

    POSIX: SIGINT, SIGTERM and SIGHUP raise SystemExit, so the ``finally`` of launch() stops the children. Windows:
    SIGINT and SIGBREAK (Ctrl+C, Ctrl+Break) do the same, and a console control handler runs ``on_console_close``
    synchronously for the close, log-off and shut-down events, after which Windows ends the process without
    running Python's own cleanup."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    previous: dict[int, object] = {}
    for sig in _stop_signals():
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            previous[sig] = signal.signal(sig, _exit_on_signal)
    console = _console_close_handler(on_console_close) if sys.platform == "win32" and on_console_close else None

    def restore() -> None:
        for sig, handler in previous.items():
            with contextlib.suppress(OSError, ValueError, RuntimeError, TypeError):
                signal.signal(sig, handler if handler is not None else signal.SIG_DFL)
        if console is not None:
            with contextlib.suppress(Exception):
                import ctypes  # noqa: PLC0415
                ctypes.windll.kernel32.SetConsoleCtrlHandler(console, False)

    return restore


def ignore_stop_signals() -> None:
    if threading.current_thread() is not threading.main_thread():
        return
    for sig in _stop_signals():
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            signal.signal(sig, signal.SIG_IGN)


def _console_close_handler(on_close):
    """Register a Windows console control handler for CONSOLE_CLOSE_EVENTS; returns it (kept referenced) or None.
    Ctrl+C and Ctrl+Break are passed on to Python's own handlers (SIGINT, SIGBREAK)."""
    try:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415
        handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    except (ImportError, AttributeError):
        return None

    def handle(event: int) -> bool:
        if event not in CONSOLE_CLOSE_EVENTS:
            return False
        with contextlib.suppress(BaseException):
            on_close()
        return True

    callback = handler_type(handle)
    if not ctypes.windll.kernel32.SetConsoleCtrlHandler(callback, True):
        return None
    return callback


def running_instance(lock_file: Path) -> dict | None:
    """The OS Optics start recorded in launcher.json, if it is still running: its launcher process and its workbench
    process exist and the workbench origin answers HTTP. A record left by a crash whose process ID was reused by
    another program is not one."""
    try:
        running = json.loads(lock_file.read_text(encoding="utf-8"))
        pid, workbench_pid = int(running.get("pid", 0)), int(running.get("workbench_pid", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    url = running.get("url")
    if not isinstance(url, str) or not url or not _alive(pid) or not _alive(workbench_pid):
        return None
    origin = running.get("origin") or f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    return running if answers_http(origin) else None


def answers_http(origin: str, timeout: float = 5.0) -> bool:
    """Whether ``origin`` answers an HTTP request directly (never through a proxy); any status counts. The sign-in
    link is never used here, so its token is not spent."""
    from urllib.error import HTTPError  # noqa: PLC0415
    from urllib.request import ProxyHandler, build_opener  # noqa: PLC0415
    try:
        with build_opener(ProxyHandler({})).open(origin.rstrip("/") + "/", timeout=timeout):
            return True
    except HTTPError:
        return True
    except (OSError, ValueError):
        return False


def probe_workbench(url: str) -> dict:
    """GET the workbench page directly (never through a proxy): its status and its <title>."""
    from http.cookiejar import CookieJar  # noqa: PLC0415
    from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener  # noqa: PLC0415
    try:  # the sign-in link sets a session cookie and redirects to the page
        with build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar())).open(url, timeout=30) as response:
            body = response.read(1 << 20).decode("utf-8", "replace")
            title = re.search(r"<title>([^<]*)</title>", body)
            return {"status": response.status, "title": title.group(1) if title else None}
    except OSError as exc:
        return {"status": None, "error": str(exc)}


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True)
        return tasklist_has_pid(out.stdout, pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def tasklist_has_pid(csv_text: str, pid: int) -> bool:
    """Whether ``tasklist /FO CSV /NH`` output lists ``pid`` (its second column, compared exactly)."""
    import csv  # noqa: PLC0415
    return any(len(row) > 1 and row[1].strip() == str(pid) for row in csv.reader(csv_text.splitlines()))


def _open(url: str, args: argparse.Namespace) -> None:
    if args.no_browser:
        print(f"Open {redact_token(url)} (the full sign-in link is in {PRODUCT}'s data/oso/run/launcher.json).")
        return
    import webbrowser  # noqa: PLC0415
    if not webbrowser.open(url):
        print(f"Open this link in a browser: {url}")


# ------------------------------------------------------------------------------------------------- other commands

def headless(bundle: Bundle, args: argparse.Namespace, rest: list[str]) -> int:
    bundle.prepare_data()
    env = bundle.environment()
    workspace = Path(args.workspace).resolve() if args.workspace else bundle.default_workspace()
    lan_only = args.lan_only or env.get("OSO_LAN_ONLY") == "1"
    patches = overlay_files(bundle.root / "app" / "composition", bundle.contract, profile="headless",
                            lan_only=lan_only)
    argv = [str(bundle.node), str(bundle.dsh), "--profile", "headless",
            *[arg for patch in patches for arg in ("--patch", str(patch))], *rest]
    return subprocess.run(argv, env=env, cwd=str(workspace), stdin=subprocess.DEVNULL).returncode


#: Shipped files under data/ that --check verifies too: the installed workbench plugin code of the runtime's
#: profiles (pnpm's own bookkeeping files there change on every install and are left out). The rest of data/ is
#: the user's state (settings, sessions, catalog updates) and is not checked.
DATA_CODE = re.compile(r"^data/dsh/profiles/[^/]+/node_modules/"
                       r"(?!\.modules\.yaml$|\.pnpm-workspace-state[^/]*$|\.pnpm/lock\.yaml$)")


def check(bundle: Bundle) -> int:
    """Verify the shipped files against SHA256SUMS - the program files, and under data/ the installed plugin code
    (in the data directory in use, OSO_DATA_DIR included) - and report the versions."""
    import hashlib  # noqa: PLC0415
    sums = bundle.root / "SHA256SUMS"
    problems: list[str] = []
    checked = {"files": 0, "data_files": 0}
    if not sums.is_file():
        problems.append("SHA256SUMS is missing")
    else:
        for line in sums.read_text(encoding="utf-8").splitlines():
            digest, _, rel = line.partition("  ")
            if not rel:
                continue
            if rel.startswith("data/"):
                if not DATA_CODE.match(rel):
                    continue
                path = bundle.data / rel[len("data/"):]
                checked["data_files"] += 1
            else:
                path = bundle.root / rel
                checked["files"] += 1
            if path.is_symlink():
                continue
            if not path.is_file():
                problems.append(f"missing: {rel}")
                continue
            h = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    h.update(block)
            if h.hexdigest() != digest:
                problems.append(f"changed: {rel}")
    print(json.dumps({"product": PRODUCT, "version": bundle.version, "root": str(bundle.root),
                      "data": str(bundle.data), "checked": checked,
                      "status": "OK" if not problems else "DAMAGED", "problems": problems[:50]}, indent=1))
    return 0 if not problems else 1


def _tolerant_output() -> None:
    """Folder names may hold any character (the smoke uses CJK and brackets), and on Windows a redirected stdout or
    stderr uses the ANSI code page, where printing such a path raises UnicodeEncodeError. ``-I`` ignores
    PYTHONIOENCODING, so make the streams escape what they cannot encode instead of stopping the launcher."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    _tolerant_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    rest: list[str] = []
    if "--headless" in argv:
        index = argv.index("--headless")
        argv, rest = argv[:index + 1], argv[index + 1:]
    parser = argparse.ArgumentParser(prog="launch", description=f"Start {PRODUCT}.")
    parser.add_argument("--workspace", help="the workspace folder (default: the starter workspace in the data folder)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser; print the address")
    parser.add_argument("--lan-only", action="store_true", help="LAN-only deployment: no web search or fetch")
    parser.add_argument("--print-env", action="store_true", help="print the child environment as JSON and exit")
    parser.add_argument("--check", action="store_true", help="verify the installation and exit")
    parser.add_argument("--exit-after-ready", action="store_true", help="start, verify, stop and exit (smoke test)")
    parser.add_argument("--headless", action="store_true", help="run the headless profile with the remaining args")
    args = parser.parse_args(argv)
    root = Path(os.environ.get("OSO_ROOT") or Path(__file__).resolve().parents[2])
    data = Path(os.environ["OSO_DATA_DIR"]).resolve() if os.environ.get("OSO_DATA_DIR") else None
    bundle = Bundle(root, data)
    try:
        if sys.platform == "win32":
            problem = windows_root_problem(root, long_paths_enabled())
            if problem:
                raise LaunchError("WINDOWS_PATH_TOO_LONG", problem)
        if args.print_env:
            print(json.dumps(bundle.environment(), indent=1, sort_keys=True))
            return 0
        if args.check:
            return check(bundle)
        if args.headless:
            return headless(bundle, args, rest)
        args.no_browser = args.no_browser or args.exit_after_ready
        return launch(bundle, args)
    except LaunchError as exc:
        print(f"{PRODUCT} could not start [{exc.code}]: {exc}", file=sys.stderr)
        if exc.details:
            print(exc.details, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
