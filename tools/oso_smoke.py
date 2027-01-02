"""Offline smoke test of a built OS Optics distribution: the clean-machine checks that can run unattended.

    python tools/oso_smoke.py (--archive OSO-...tar.gz|zip | --bundle DIR) [--work DIR] [--report FILE]
                              [--offline auto|require|off] [--sudo-netns] [--require-viewer] [--skip CHECK]...

The archive is extracted (or the folder copied) under a path with a space and Chinese characters, so every check
also proves that the distribution is relocatable. Checks, each PASS, FAIL or SKIP with its evidence:

  integrity      the launcher's --check: every shipped file matches SHA256SUMS
  versions       os-optics, os-optics-kit and os-optics-lens: the installed distributions' exact versions are the
                 bundle lock's (a git build's full local version, builds.<name>.version, else wheels.<name>) and bin/
                 reports the same; Node.js, the runtime (dsh --version), Python
  engine-assets  the installed engine's Viewer assets (os_optics/viewer/assets, which the classic page's engine frame
                 loads) are, file for file and byte for byte, those of the os-optics wheel the bundle ships in wheels/
  python-stack   the scientific stack and native modules import offline; NumPy's BLAS solves a system
  python-tempdir the bundled Python's tempfile (-I and -s -P launches): a TemporaryDirectory takes a file; on Windows
                 its folder inherits its parent's access (the bundle's sitecustomize; no access list of its own, which
                 the app's sandbox could not write into)
  node-native    the runtime's native modules load (node-pty, koffi, sharp) and ripgrep runs
  import-helper  the launcher shipped in app/launcher finds its import tools (import_tools: the bundled Node.js, the
                 helper beside it, app/node_modules/yaml) and, through its own run_import_helper, the helper parses a
                 settings layer whose route is an alias and reads a plain and a zstd-compressed Session header
  catalog        the pre-synced catalog verifies offline at the pinned release (SKIP in a dev build without one)
  kit-case       a Kit case runs with the bundled engine and renders an HTML page (render --html-only)
  lens           os-optics-lens hands off a native Project that the engine checks
  environment    the launcher's child environment: private DSH_HOME, telemetry off, no PYTHONHOME, NO_PROXY merged;
                 the official skill in app/skills (DSH_BUNDLED_SKILL_DIR), the user's skill folder empty
  launch         launcher start in smoke mode, network disabled where the OS allows: the Viewer binds 127.0.0.1 and
                 publishes its descriptor, passes the HMAC instance check, the workbench serves "OS Optics", and no
                 loopback request went through the (recording) HTTP proxy. A start without the Viewer (the launcher's
                 EMBED_ENDPOINT_UNPROTECTED fallback) fails unless the smoke itself finds, as the launcher's user,
                 the parent folder the launcher names owned by another user or writable by others (then a NOTE);
                 with --require-viewer (CI) any start without the Viewer fails
  viewer-embed   a running start (no --exit-after-ready): the descriptor at <workspace>/.os-optics/run/viewer.json
                 serves the workspace's design tree (--tree), admits exactly the workbench origin; the Viewer page
                 carries the embed bridge and frame-ancestors for that origin; /api/embed/proof answers the workbench
                 bridge v1 challenge (HMAC-SHA-256 over ["os-optics.viewer-auth.v1", nonce, instance_id, origin],
                 checked here as os-optics-harness's workbench checks it) and refuses cross-site requests and other
                 instances; the tree API answers; a stop signal retracts the descriptor (SKIP when the Viewer is
                 off as the launch check accepts it; FAIL with --require-viewer)
  tool-roundtrip the headless profile, with a loopback stub model, calls a tool and returns its result to the model
  agent-run      one headless task of an explicit FAREMA assignment through every layer: the launcher, the runtime with
                 the workbench plugin, the agent's shell tool, the bundled Kit and engine. The Kit confirms the
                 assignment the model was given (one digest on both sides), an engine run leaves its run directory in
                 the conversation's design folder, written by the lock's engine, and a refused Project comes back to the
                 model as a failed command while the task still ends well. A malformed assignment, and a model that
                 cannot be reached, end the launcher with a non-zero exit code and an error in its JSON output

Linux: the network is disabled with a network namespace. As root that is ``unshare -n``; otherwise ``unshare -rn``
(a user namespace), which shows every root-owned folder (``/`` included) as another user's, so the Viewer refuses to
keep its endpoint there and the offline start runs without it. ``--sudo-netns`` creates the namespace with
passwordless sudo instead and drops back to this user (groups and umask) before anything runs, so ownership is seen
as it is (CI); when that namespace cannot be made, the launch check fails (there is no fallback to a user namespace).

Windows: the bin tools run as their .exe, started directly; the .cmd launcher and wrappers run as
``cmd.exe /d /v:off /s /c ""<file>" <args>"``. Plain ``cmd /c`` strips the first and the last quote of the line, which
splits a quoted path with spaces and parentheses.

Standard library only. Exit status 0 when nothing failed.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import hmac
import http.client
import http.server
import json
import os
import platform
import re
import signal
import shutil
import socket
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path

RELOCATED_NAME = "OS Optics 光学 smoke (1)"
WINDOWS = sys.platform == "win32"


def windows_command_line(argv: list, comspec: str = "cmd.exe") -> str:
    """The CreateProcess command line that runs a .cmd/.bat file with arguments through cmd.exe, as a user's console
    would: ``"<comspec>" /d /v:off /s /c ""<file>" <args>"``. With /s, cmd strips exactly the outer pair of quotes and
    runs the rest as typed, so a quoted path with spaces, parentheses or CJK and quoted arguments stay intact (plain
    ``cmd /c "<file>" "<arg>"`` strips the first and the last quote of the line instead, splitting the path). /d skips
    the AutoRun commands and /v:off keeps delayed expansion off for this line even where the registry turns it on
    (DelayedExpansion=1), so a ``!`` in a path or an argument is never expanded, quoted or not.

    The file is always quoted; an argument is quoted when it is empty or holds whitespace or a character cmd treats
    specially, with the C runtime's rules for backslashes before the closing quote (the batch file passes ``%*`` on to
    python.exe). Double quotes, percent signs and line breaks cannot pass through cmd unchanged and are refused."""
    special = set(' \t&|<>^(),;=!')
    parts = []
    for index, arg in enumerate(map(str, argv)):
        if any(c in arg for c in '"%\r\n'):
            raise ValueError(f"cannot pass {arg!r} through cmd.exe unchanged")
        if index == 0 or not arg or any(c in special for c in arg):
            arg = '"' + re.sub(r'(\\+)$', r'\1\1', arg) + '"'
        parts.append(arg)
    return f'"{comspec}" /d /v:off /s /c "{" ".join(parts)}"'


#: What a child of the launcher keeps in the OS Optics data folder, never shared with another installation: the
#: runtime's homes, the plugin manager's npm/pnpm configuration, store, cache and state, temporary files, the
#: catalog and Matplotlib's settings (and on Windows the npm/pnpm folders of APPDATA and LOCALAPPDATA).
DATA_OWNED = ("DSH_HOME", "DSH_AGENTS_HOME", "MPLCONFIGDIR", "OPENSCI_CATALOG_DIR", "TMPDIR", "XDG_DATA_HOME",
              "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "npm_config_userconfig")
DATA_OWNED_WINDOWS = ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP")


def data_folder_problems(child: dict, data: Path, user_home: str | None, windows: bool = WINDOWS) -> list[str]:
    """The child environment keeps OS Optics' own state in ``data`` and leaves HOME the user's own (the workspace
    picker, ``~`` in the agent's paths and terminal, git and fonts reach the user's files)."""
    problems = []
    for name in DATA_OWNED + (DATA_OWNED_WINDOWS if windows else ()):
        if not child.get(name) or not Path(child[name]).resolve().is_relative_to(data):
            problems.append(f"{name}={child.get(name)!r} is not under the OS Optics data folder")
    if not windows and user_home and child.get("HOME") != user_home:
        problems.append(f"HOME={child.get('HOME')!r} is not the user's own ({user_home})")
    return problems


class Smoke:
    def __init__(self, root: Path, offline: str, sudo_netns: bool = False, require_viewer: bool = False) -> None:
        self.root = root
        self.offline = offline
        self.sudo_netns = sudo_netns
        self.require_viewer = require_viewer
        self.netns_mode: str | None = None
        self.netns_owner_view: str | None = None
        self.netns_error: str | None = None
        self.results: list[dict] = []
        self.lock = json.loads((root / "versions.lock.json").read_text(encoding="utf-8"))
        self.info = json.loads((root / "build-info.json").read_text(encoding="utf-8"))
        self.python = root / "runtime" / "python" / ("python.exe" if WINDOWS else "bin/python3")
        self.node = root / "runtime" / "node" / ("node.exe" if WINDOWS else "bin/node")
        self.dsh = root / "app" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
        self.launcher = root / ("launch.cmd" if WINDOWS else "launch.command" if sys.platform == "darwin"
                                else "launch.sh")
        self.scratch = Path(tempfile.mkdtemp(prefix="oso-smoke-"))
        self.netns = self._netns_prefix()

    # ---------------------------------------------------------------------------------------------- plumbing

    def record(self, name: str, status: str, **evidence) -> None:
        self.results.append({"check": name, "status": status, **evidence})
        detail = evidence.get("detail") or evidence.get("error") or ""
        print(f"[smoke] {status:4} {name} {str(detail)[:4000 if status == 'FAIL' else 300]}", flush=True)

    def env(self, extra: dict | None = None) -> dict:
        """A plain user environment: nothing from a developer's Python or Node may leak in."""
        keep = ("PATH", "SystemRoot", "SYSTEMROOT", "ComSpec", "PATHEXT", "WINDIR", "LANG", "LC_ALL", "TERM",
                "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH", "USER",
                "LOGNAME", "TZ", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS")
        env = {k: v for k, v in os.environ.items() if k in keep}
        env["HOME"] = str(self.scratch / "user-home")
        (self.scratch / "user-home").mkdir(exist_ok=True)
        if not WINDOWS:
            env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        # the launcher's messages follow the system language; the checks read its English warning text. launch.cmd
        # waits for a key after an error (stdin is NUL here, so it would not wait); the smoke never wants that
        env["OSO_LANG"] = "en"
        env["OSO_NO_PAUSE"] = "1"
        # Exercise the shipped seed independently of the public service. check_environment also tests
        # the production default and the stronger deployment override.
        env["OPENSCI_CATALOG_CHECK_INTERVAL"] = "0"
        env.update(extra or {})
        return env

    def run(self, argv: list, *, env: dict | None = None, cwd: Path | None = None, timeout: float = 600,
            offline: bool = False) -> subprocess.CompletedProcess:
        env = env or self.env()
        argv = [str(a) for a in argv]
        cwd = str(cwd or self.scratch)
        if not (offline and self.netns):
            return subprocess.run(self.command(argv), env=env, cwd=cwd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
        with self.offline_command(argv, env) as command:
            if self.netns_mode == "sudo":
                # sudo forks: a kill on timeout would reach sudo only and orphan the program; stop the whole group
                return run_process_group(command, env=env, cwd=cwd, timeout=timeout)
            # unshare and LOOPBACK_UP exec the program in place: the process subprocess.run kills is the program
            return subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)

    @contextlib.contextmanager
    def offline_command(self, argv: list[str], env: dict):
        """``argv`` in the network namespace. sudo resets the environment, so in the sudo namespace ``env`` travels in
        a file that only this user can read (mode 0600, in the private scratch folder), never on a command line:
        LOOPBACK_UP_AS reads it as this user, after it has dropped root, and deletes it before the program starts;
        it is deleted here too when the command is over (a helper that failed early)."""
        if self.netns_mode != "sudo":
            yield self.netns + argv
            return
        fd, path = tempfile.mkstemp(prefix="netns-env-", suffix=".json", dir=self.scratch)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(env, handle)
            yield self.netns + [path] + argv
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)

    @staticmethod
    def command(argv: list[str]) -> list[str] | str:
        """Windows: a .cmd or .bat file runs through cmd.exe /d /v:off /s /c (windows_command_line)."""
        if WINDOWS and argv and argv[0].lower().endswith((".cmd", ".bat")):
            return windows_command_line(argv, os.environ.get("ComSpec") or "cmd.exe")
        return argv

    def bin(self, name: str) -> list[str]:
        return [str(self.root / "bin" / (f"{name}.exe" if WINDOWS else name))]

    def launch(self, *args: str) -> list[str]:
        return [str(self.launcher), *map(str, args)]

    def _netns_prefix(self) -> list[str] | None:
        """A command prefix that runs a program with no network but loopback (a Linux network namespace whose
        loopback interface is brought up before the program starts): ``unshare -n`` as root; with --sudo-netns,
        ``sudo -n unshare -n`` that drops back to this user (groups and umask) before the program starts, and nothing
        else: when sudo cannot make it, ``netns_error`` says why (the launch check fails with it); else ``unshare
        -rn`` (also a user namespace, where root-owned files appear to belong to nobody). Sets ``netns_mode``."""
        if self.offline == "off" or not sys.platform.startswith("linux"):
            return None
        sudo_only = self.sudo_netns and os.geteuid() != 0
        if not shutil.which("unshare"):
            if sudo_only:
                self._netns_failed("unshare is not installed")
            return None
        if os.geteuid() == 0:
            candidates = [("root", ["unshare", "-n", "--", sys.executable, "-I", "-c", LOOPBACK_UP])]
        elif sudo_only:
            if not shutil.which("sudo"):
                self._netns_failed("sudo is not installed")
                return None
            groups = ",".join(str(g) for g in os.getgroups())
            candidates = [("sudo", ["sudo", "-n", "unshare", "-n", "--", sys.executable, "-I", "-c", LOOPBACK_UP_AS,
                                    str(os.getuid()), str(os.getgid()), groups, f"{current_umask():04o}"])]
        else:
            candidates = [("userns", ["unshare", "-rn", sys.executable, "-I", "-c", LOOPBACK_UP])]
        probe_code = ("import json, os, socket; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(); "
                      "c = socket.create_connection(s.getsockname(), timeout=5); m = os.umask(0); os.umask(m); "
                      "print(json.dumps({'ok': True, 'uid': os.getuid(), 'umask': m, "
                      "'root_owner': os.stat('/').st_uid}))")
        for mode, prefix in candidates:
            self.netns, self.netns_mode = prefix, mode
            try:
                with self.offline_command([sys.executable, "-I", "-c", probe_code], self.env()) as argv:
                    if mode == "sudo":
                        probe = run_process_group(argv, env=None, cwd=str(self.scratch), timeout=60)
                    else:
                        probe = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                                               stdin=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired) as exc:
                probe = subprocess.CompletedProcess(prefix, None, "", f"{type(exc).__name__}: {exc}")
            doc = _last_json(probe.stdout) if probe.returncode == 0 else None
            if doc and doc.get("ok") and (mode == "userns" or doc.get("uid") == os.getuid()) and \
                    (mode != "sudo" or doc.get("umask") == current_umask()):
                self.netns_owner_view = "as-is" if doc.get("root_owner") == 0 else "remapped"
                return prefix
            if mode == "sudo":
                self.netns, self.netns_mode = None, None
                self._netns_failed(f"the probe exited {probe.returncode}, printed {probe.stdout.strip()[-300:]!r}, "
                                   f"stderr: {probe.stderr.strip()[-1500:]!r}")
                return None
        self.netns, self.netns_mode = None, None
        return None

    def _netns_failed(self, why: str) -> None:
        self.netns_error = ("--sudo-netns: no network namespace could be made with passwordless sudo (sudo -n "
                            f"unshare -n), and there is no fallback to a user namespace: {why}")
        print(f"[smoke] {self.netns_error}", flush=True)

    # ---------------------------------------------------------------------------------------------- checks

    def check_integrity(self) -> None:
        out = self.run(self.launch("--check"), offline=True)
        doc = _last_json(out.stdout)
        ok = out.returncode == 0 and doc and doc.get("status") == "OK"
        self.record("integrity", "PASS" if ok else "FAIL", detail=(doc or {}).get("problems") or out.stderr[-500:])

    def check_versions(self) -> None:
        found, wrong = {}, {}
        expect = tool_versions(self.lock)
        code = ("import json,importlib.metadata as m;"
                f"print(json.dumps({{n: m.version(n) for n in {sorted(expect)!r}}}))")
        out = self.run([self.python, "-I", "-c", code], offline=True)
        installed = _last_json(out.stdout) or {}
        for name, wanted in expect.items():  # the whole version: a git build's local part included
            found[name] = installed.get(name)
            if installed.get(name) != wanted:
                wrong[name] = installed.get(name) or out.stderr[-300:]
        for name in ("os-optics", "os-optics-kit"):  # the bin/ wrappers name the same exact version
            tools = {name: self.bin(name)}
            if WINDOWS:  # beside the .exe
                tools[f"{name}.cmd"] = [str(Path(self.bin(name)[0]).with_suffix(".cmd"))]
            for tool, argv in tools.items():
                out = self.run(argv + ["--version"], offline=True)
                text = (out.stdout + out.stderr).strip()
                found[f"bin/{tool}"] = text
                if out.returncode != 0 or not exact_version_in(expect[name], text):
                    wrong[f"bin/{tool}"] = text
        out = self.run([self.python, "-I", "-c", "import platform;print(platform.python_version())"])
        found["python"] = out.stdout.strip()
        if found["python"] != self.lock["python"]["version"]:
            wrong["python"] = found["python"]
        out = self.run([self.node, "-v"])
        found["node"] = out.stdout.strip()
        if found["node"] != f"v{self.lock['node']['version']}":
            wrong["node"] = found["node"]
        env = self.env({"DSH_HOME": str(self.scratch / "dsh-version"), "DSH_TELEMETRY_DISABLED": "1"})
        out = self.run([self.node, self.dsh, "--version"], env=env, offline=True)
        found["dsh"] = out.stdout.strip()
        if found["dsh"] != self.lock["dsh"]["version"]:
            wrong["dsh"] = found["dsh"] + out.stderr[-300:]
        self.record("versions", "FAIL" if wrong else "PASS", detail=wrong or found, versions=found)

    def check_engine_assets(self) -> None:
        version = tool_versions(self.lock)["os-optics"]
        stem = f"os_optics-{version}-"
        wheels = sorted(p for p in (self.root / "wheels").glob("*.whl") if p.name.lower().startswith(stem))
        if len(wheels) != 1:
            self.record("engine-assets", "FAIL", detail=f"wheels/ holds {[p.name for p in wheels]}, expected one "
                                                        f"os-optics {version} wheel")
            return
        want = wheel_listing(wheels[0], ENGINE_ASSETS)
        code = ("import hashlib,importlib.util,json,pathlib;"
                "root=pathlib.Path(importlib.util.find_spec('os_optics').origin).parent/'viewer'/'assets';"
                "print(json.dumps({p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() "
                "for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}))")
        out = self.run([self.python, "-I", "-c", code], offline=True)
        have = _last_json(out.stdout)
        if not want or have is None:
            self.record("engine-assets", "FAIL", detail=f"no assets: wheel {len(want)}, installed {out.stderr[-500:]}")
            return
        problems = [f"missing {r}" for r in sorted(set(want) - set(have))]
        problems += [f"not in the wheel: {r}" for r in sorted(set(have) - set(want))]
        problems += [f"{r} differs from the wheel" for r in sorted(set(want) & set(have)) if want[r] != have[r]]
        self.record("engine-assets", "FAIL" if problems else "PASS",
                    detail=problems or {"wheel": wheels[0].name, "files": len(want),
                                        "viewer.js": want.get("viewer.js")})

    def check_python_stack(self) -> None:
        code = (
            "import json, numpy, scipy, scipy.linalg, matplotlib, shapely, pydantic, pydantic_core, PIL, "
            "contourpy, kiwisolver, fontTools, ezdxf, OCP, os_optics, os_optics_kit, os_optics_lens\n"
            "import matplotlib.pyplot as plt\n"
            "from shapely.geometry import Point\n"
            "a = numpy.random.default_rng(1).random((300, 300)) + 300 * numpy.eye(300)\n"
            "x = numpy.linalg.solve(a, numpy.ones(300))\n"
            "assert numpy.allclose(a @ x, 1)\n"
            "assert abs(Point(0, 0).buffer(1).area - 3.1416) < 0.01\n"
            "fig = plt.figure(); plt.plot([0, 1]); fig.savefig(__import__('io').BytesIO(), format='png')\n"
            "cfg = numpy.show_config(mode='dicts') if hasattr(numpy, 'show_config') else {}\n"
            "blas = (cfg.get('Build Dependencies', {}).get('blas', {}) or {}).get('name')\n"
            "print(json.dumps({'numpy': numpy.__version__, 'scipy': scipy.__version__, 'blas': blas, "
            "'matplotlib_backend': matplotlib.get_backend()}))\n")
        out = self.run([self.python, "-I", "-c", code], env=self.env({"MPLBACKEND": "Agg",
                                                                       "MPLCONFIGDIR": str(self.scratch / "mpl")}),
                       offline=True)
        doc = _last_json(out.stdout)
        self.record("python-stack", "PASS" if out.returncode == 0 and doc else "FAIL",
                    detail=doc or out.stderr[-1500:])

    def check_python_tempdir(self) -> None:
        results, ok = {}, True
        for flags in (["-I"], ["-s", "-P"]):
            out = self.run([self.python, *flags, "-c", TEMPDIR_PROBE], env=self.env(), offline=True)
            doc = _last_json(out.stdout)
            good = out.returncode == 0 and bool(doc) and doc.get("wrote") is True
            if WINDOWS:
                good = good and doc.get("inherit") is True and doc.get("protected") is False
            ok = ok and good
            results[" ".join(flags)] = doc or out.stderr[-800:]
        self.record("python-tempdir", "PASS" if ok else "FAIL", detail=results)

    def check_node_native(self) -> None:
        app = self.root / "app"
        code = (
            "const out = {};\n"
            "for (const name of ['node-pty', 'koffi', 'sharp']) {\n"
            "  try { require(require.resolve(name, { paths: [process.argv[1]] })); out[name] = 'loaded' }\n"
            "  catch (e) { out[name] = 'ERROR ' + e.message.split('\\n')[0] }\n"
            "}\n"
            "try { out.rg = require(require.resolve('@vscode/ripgrep', { paths: [process.argv[1]] })).rgPath }\n"
            "catch (e) { out.rg = 'ERROR ' + e.message.split('\\n')[0] }\n"
            "console.log(JSON.stringify(out))\n")
        out = self.run([self.node, "-e", code, app / "node_modules" / "@deepseek-ai" / "dsh"], offline=True)
        doc = _last_json(out.stdout) or {}
        problems = {k: v for k, v in doc.items() if str(v).startswith("ERROR")}
        rg = doc.get("rg")
        if rg and not str(rg).startswith("ERROR"):
            ver = self.run([rg, "--version"])
            doc["rg_version"] = ver.stdout.splitlines()[0] if ver.returncode == 0 else f"ERROR {ver.stderr[-200:]}"
            if ver.returncode != 0:
                problems["rg"] = doc["rg_version"]
        status = "PASS" if doc and not problems else "FAIL"
        self.record("node-native", status, detail=problems or doc or out.stderr[-800:])

    def check_import_helper(self) -> None:
        """--import-data and the in-app import merge the older folder's model routes with the helper the launcher
        runs on the bundled Node.js; a bundle without it imports settings entry by entry only ("helper-missing")."""
        work = self.scratch / "import-helper"
        work.mkdir(exist_ok=True)
        header = {"type": "session", "id": "smoke-session", "cwd": str(work)}
        line = json.dumps(header) + "\n"
        (work / "plain.jsonl").write_text(line, encoding="utf-8")
        zstd = ("require('fs').writeFileSync(process.argv[1], "
                "require('zlib').zstdCompressSync(Buffer.from(process.argv[2], 'utf8')))")
        made = self.run([self.node, "-e", zstd, work / "packed.jsonl.zst", line], offline=True)
        if made.returncode != 0:
            self.record("import-helper", "FAIL", detail=f"the bundled Node.js cannot write zstd: {made.stderr[-500:]}")
            return
        layer = ("- id: llm-pi-ai\n  config:\n    providers:\n"
                 "      smoke: &route {baseUrl: 'http://127.0.0.1:9/v1', models: [smoke-model]}\n"
                 "      again: *route\n")
        code = (
            "import importlib.util, json, pathlib, sys\n"
            "root, work, layer = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n"
            "spec = importlib.util.spec_from_file_location('oso_launcher_smoke', "
            "root / 'app' / 'launcher' / 'oso_launcher.py')\n"
            "launcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(launcher)\n"
            "bundle = launcher.Bundle(root)\n"
            "missing = launcher.import_tools_missing(bundle)\n"
            "if missing:\n"
            "    print(json.dumps({'missing': missing})); sys.exit(0)\n"
            "tools = launcher.import_tools(bundle)\n"
            "paths = [str(work / 'plain.jsonl'), str(work / 'packed.jsonl.zst')]\n"
            "print(json.dumps({'tools': [str(t) for t in tools],\n"
            "    'profiles': launcher.run_import_helper(tools, {'op': 'parse-profiles', 'texts': {'smoke': layer}}),\n"
            "    'headers': launcher.run_import_helper(tools, {'op': 'session-headers', 'paths': paths}),\n"
            "    'paths': paths}))\n")
        out = self.run([self.python, "-I", "-c", code, self.root, work, layer], offline=True)
        doc = _last_json(out.stdout)
        if doc is None:
            self.record("import-helper", "FAIL", detail=f"exit {out.returncode}: {out.stderr[-1500:]}")
            return
        if doc.get("missing"):
            self.record("import-helper", "FAIL", detail=f"the launcher finds no {', '.join(doc['missing'])} for "
                                                        f"imports (app/launcher, app/node_modules/yaml, runtime/node)")
            return
        problems = []
        profile = (doc.get("profiles") or {}).get("smoke") or {}
        entries = profile.get("entries") or []
        providers = ((entries[0].get("value") or {}).get("config") or {}).get("providers") if entries else None
        if not profile.get("ok") or len(entries) != 1 or entries[0].get("id") != "llm-pi-ai":
            problems.append(f"parse-profiles answered {profile}")
        elif not isinstance(providers, dict) or not providers.get("smoke") or providers.get("again") != providers["smoke"]:
            problems.append(f"parse-profiles did not resolve the route alias: {providers}")
        for path in doc.get("paths", []):
            if (doc.get("headers") or {}).get(path) != header:
                problems.append(f"session-headers read {(doc.get('headers') or {}).get(path)} from {Path(path).name}")
        # a helper outside the bundle (another drive, on Windows) is shown by its full path
        helper, root = Path(doc["tools"][1]).resolve(), self.root.resolve()
        yaml_manifest = self.root / "app" / "node_modules" / "yaml" / "package.json"
        yaml_version = json.loads(yaml_manifest.read_text(encoding="utf-8")).get("version")
        self.record("import-helper", "FAIL" if problems else "PASS",
                    detail=problems or {"helper": (helper.relative_to(root) if helper.is_relative_to(root)
                                                   else helper).as_posix(),
                                        "yaml": yaml_version, "ops": ["parse-profiles", "session-headers"]})

    def check_catalog(self) -> None:
        store = self.root / "data" / "opensci" / "catalog"
        release = self.lock["catalog"]["release"]
        if not (store / "releases" / f"{release}.json").is_file():
            if self.info.get("release_grade"):
                self.record("catalog", "FAIL", detail=f"a release build lacks catalog release {release}")
            else:
                self.record("catalog", "SKIP", detail="dev build without a pre-synced catalog")
            return
        env = self.env({"OPENSCI_CATALOG_DIR": str(self._copy_data_tree("opensci")), "OPENSCI_CATALOG_CHECK_INTERVAL": "0"})
        out = self.run(self.bin("os-optics") + ["catalog", "verify"], env=env, offline=True)
        status = self.run(self.bin("os-optics") + ["catalog", "status"], env=env, offline=True)
        ok = out.returncode == 0 and release in status.stdout
        self.record("catalog", "PASS" if ok else "FAIL", detail=(out.stdout + out.stderr)[-800:])

    def _copy_data_tree(self, name: str) -> Path:
        dest = self.scratch / "catalog-copy"
        if not dest.exists():
            shutil.copytree(self.root / "data" / name / "catalog", dest)
        return dest

    def check_kit_case(self) -> None:
        work = self.scratch / "kit case"
        work.mkdir()
        env = self.env({"MPLCONFIGDIR": str(self.scratch / "mpl")})
        steps = [
            self.bin("os-optics-kit") + ["cases", "copy", "ideal-lens-focus", "--dest", work],
            self.bin("os-optics") + ["project", "run", work / "ideal-lens-focus" / "project.json", "--out-dir",
                                     work / "run"],
            self.bin("os-optics-kit") + ["summary", work / "run"],
            self.bin("os-optics-kit") + ["render", work / "run", "--out", work / "render", "--camera", "86,8",
                                         "--html-only"],
        ]
        for argv in steps:
            out = self.run(argv, env=env, offline=True)
            if out.returncode != 0:
                self.record("kit-case", "FAIL", detail=f"{' '.join(map(str, argv[-6:]))}: {(out.stdout + out.stderr)[-1200:]}")
                return
        pages = sorted(p.name for p in (work / "render").rglob("*.html"))
        self.record("kit-case", "PASS" if pages else "FAIL", detail={"case": "ideal-lens-focus", "html": pages[:5]})

    def check_lens(self) -> None:
        work = self.scratch / "lens"
        work.mkdir()
        out = self.run(self.bin("os-optics-lens") + ["search", "--mode", "starting_point", "--limit", "1"], offline=True)
        doc = _last_json(out.stdout)
        try:
            record_id = doc["result"]["candidates"][0]["record_id"]
        except (TypeError, KeyError, IndexError):
            self.record("lens", "FAIL", detail=(out.stdout + out.stderr)[-800:])
            return
        out = self.run(self.bin("os-optics-lens") + ["project", record_id, "--out", work / "project.json"],
                       offline=True)
        if out.returncode != 0:
            self.record("lens", "FAIL", detail=(out.stdout + out.stderr)[-800:])
            return
        check = self.run(self.bin("os-optics") + ["project", "check", work / "project.json"], offline=True)
        self.record("lens", "PASS" if check.returncode == 0 else "FAIL",
                    detail={"record": record_id, "check": (check.stdout + check.stderr)[-600:]})

    def check_environment(self) -> None:
        inherited = "corp.example,.intra.example"
        other = str(self.scratch / "separate-dsh")
        env = self.env({"NO_PROXY": inherited, "PYTHONHOME": str(self.scratch / "bogus-python-home"),
                        "PYTHONPATH": str(self.scratch), "OSO_LAN_MODEL_HOSTS": "10.20.30.40,gpu-node",
                        "HTTPS_PROXY": "http://127.0.0.1:9", "DSH_HOME": other, "DSH_PROFILE": "web",
                        "DSH_BUNDLED_SKILL_DIR": other, "npm_config_prefix": other, "PNPM_HOME": other})
        del env["OPENSCI_CATALOG_CHECK_INTERVAL"]
        out = self.run(self.launch("--print-env"), env=env)
        child = _last_json(out.stdout) or {}
        data = (self.root / "data").resolve()
        problems = []
        no_proxy = child.get("NO_PROXY", "").split(",")
        if no_proxy[:2] != ["corp.example", ".intra.example"]:
            problems.append(f"NO_PROXY does not keep the inherited entries first: {child.get('NO_PROXY')}")
        for host in ("127.0.0.1", "localhost", "10.20.30.40", "gpu-node"):
            if host not in no_proxy:
                problems.append(f"NO_PROXY lacks {host}")
        if not WINDOWS and child.get("no_proxy") != child.get("NO_PROXY"):
            problems.append("no_proxy differs from NO_PROXY")
        for name in ("PYTHONHOME", "PYTHONPATH", "DSH_PERMISSION_MODE", "DSH_TELEMETRY_OTLP_URL", "DSH_PROFILE",
                     "npm_config_prefix", "PNPM_HOME"):
            if name in child:
                problems.append(f"{name} is passed to the runtime")
        # PYTHONDONTWRITEBYTECODE: the launcher found the bundle's own bytecode (bundled_bytecode)
        expect = {"DSH_TELEMETRY_DISABLED": "1", "PYTHONNOUSERSITE": "1", "PIP_NO_INDEX": "1", "MPLBACKEND": "Agg",
                  "OS_OPTICS_PRODUCT": "OS Optics", "PYTHONDONTWRITEBYTECODE": "1",
                  "OS_OPTICS_OFFLINE_MODE": "online", "OPENSCI_CATALOG_CHECK_INTERVAL": "3600"}
        problems += [f"{k}={child.get(k)!r}, expected {v!r}" for k, v in expect.items() if child.get(k) != v]
        managed = self.run(self.launch("--lan-only", "--print-env"), env=env | {"OPENSCI_CATALOG_CHECK_INTERVAL": "60"})
        lan = _last_json(managed.stdout) or {}
        if (managed.returncode or lan.get("OS_OPTICS_OFFLINE_MODE") != "managed" or
                lan.get("OPENSCI_CATALOG_CHECK_INTERVAL") != "0" or lan.get("OSO_LAN_ONLY") != "1"):
            problems.append("--lan-only did not disable automatic catalog access")
        problems += data_folder_problems(child, data, env.get("HOME"))
        if Path(child.get("PIP_FIND_LINKS", "/")).resolve() != (self.root / "wheels").resolve():
            problems.append(f"PIP_FIND_LINKS={child.get('PIP_FIND_LINKS')!r}")
        problems += skill_layout_problems(self.root, child, self.lock.get("skill", {}).get("name", "optical-design"))
        # the shell launchers merge NO_PROXY the same way before Python starts
        dry = self.run(self.launch(), env=env | {"OSO_LAUNCH_DRY_RUN": "1"})
        shell = dict(line.split("=", 1) for line in dry.stdout.splitlines() if "=" in line)
        if shell.get("NO_PROXY", "").split(",")[:4] != ["corp.example", ".intra.example", "127.0.0.1", "localhost"]:
            problems.append(f"the shell launcher's NO_PROXY is {shell.get('NO_PROXY')!r}")
        if shell.get("PYTHONHOME") not in ("<unset>", ""):
            problems.append(f"the shell launcher keeps PYTHONHOME={shell.get('PYTHONHOME')!r}")
        self.record("environment", "FAIL" if problems or out.returncode != 0 else "PASS",
                    detail=problems or {k: child.get(k) for k in ("NO_PROXY", "DSH_HOME", "OPENSCI_CATALOG_DIR")})

    def check_launch(self) -> None:
        """Two starts: with the network disabled (where the OS allows), then online through a recording proxy."""
        offline = bool(self.netns)
        if self.netns_error:
            self.record("launch", "FAIL", detail=self.netns_error, network_disabled=False, netns=None)
            return
        if self.offline == "require" and not offline:
            self.record("launch", "FAIL", detail="--offline require, but this machine cannot disable the network")
            return
        runs = []
        if offline:
            dead = "http://127.0.0.1:9"
            runs.append(self._launch_once(self.env({"HTTP_PROXY": dead, "HTTPS_PROXY": dead, "NO_PROXY": "corp.example"}),
                                          offline=True, proxy=None))
        proxy = RecordingProxy()
        try:
            env = self.env({"HTTP_PROXY": proxy.url, "HTTPS_PROXY": proxy.url, "http_proxy": proxy.url,
                            "https_proxy": proxy.url, "ALL_PROXY": proxy.url, "NO_PROXY": "corp.example"})
            runs.append(self._launch_once(env, offline=False, proxy=proxy))
        finally:
            proxy.close()
        runs.append(self._launch_delivered())
        problems = [p for run in runs for p in run["problems"]]
        notes = [n for run in runs for n in run.get("notes", [])]
        if not problems and all(run.get("viewer_off") for run in runs):
            notes.append("no start exercised the embedded Viewer")
        for note in notes:
            print(f"[smoke] NOTE launch: {note}", flush=True)
        logs = self.root / "data" / "oso" / "logs"
        self.record("launch", "FAIL" if problems else "PASS",
                    detail=problems or ({"notes": notes, "ready": runs[0]["ready"]} if notes else runs[0]["ready"]),
                    network_disabled=offline, netns=self.netns_mode, runs=runs, notes=notes,
                    logs={p.name: p.read_text("utf-8", "replace")[-1500:] for p in logs.glob("*.log")} if problems
                    else None)

    def _launch_delivered(self) -> dict:
        """A workspace with a delivered Project and no design tree yet: the launcher creates the store, and the
        Viewer's descriptor is at <workspace>/.os-optics/run/viewer.json (where the workbench plugin reads it), not
        under deliverable/."""
        workspace = self.scratch / "delivered workspace"
        (workspace / "deliverable").mkdir(parents=True, exist_ok=True)
        starter = self.root / "data" / "workspace" / ".os-optics-viewer-start.json"
        if not starter.is_file():
            return {"mode": "delivered", "problems": ["delivered: the first start wrote no starter Project"]}
        shutil.copy2(starter, workspace / "deliverable" / "project.json")
        run = self._launch_once(self.env(), offline=False, proxy=None, workspace=workspace)
        run["mode"] = "delivered"
        viewer = (run["ready"] or {}).get("viewer", {})
        if run["ready"] is not None and not run.get("viewer_off"):
            if not (workspace / ".os-optics" / "VERSION").is_file():
                run["problems"].append("delivered: the workspace has no design-tree store")
            delivered = (workspace / "deliverable" / "project.json").resolve()
            if Path(str((viewer.get("input") or {}).get("path", ""))).resolve() != delivered:
                run["problems"].append(f"delivered: the Viewer shows {viewer.get('input')}, not {delivered}")
        return run

    def _launch_once(self, env: dict, *, offline: bool, proxy: "RecordingProxy | None",
                     workspace: Path | None = None) -> dict:
        started = time.monotonic()
        args = ("--workspace", str(workspace)) if workspace else ()
        out = self.run(self.launch(*args, "--exit-after-ready"), env=env, timeout=600, offline=offline)
        seconds = round(time.monotonic() - started, 1)
        ready = None
        for line in out.stdout.splitlines():
            if line.startswith("OSO_READY "):
                ready = json.loads(line[len("OSO_READY "):])
        mode = "offline" if offline else "proxied"
        problems, notes, viewer_off = [], [], False
        if out.returncode != 0 or ready is None:
            problems.append(f"{mode}: exit {out.returncode}: {(out.stdout + out.stderr)[-2000:]}")
        elif (ready.get("viewer") or {}).get("disabled"):
            viewer_off = True
            found, note = self._viewer_off(ready, out.stderr, offline=offline)
            problems += [f"{mode}: {p}" for p in found]
            if self.require_viewer:
                problems.append(f"{mode}: {self._viewer_required(ready, note)}")
            elif note:
                notes.append(f"{mode}: {note}")
            http = ready.get("workbench_http", {})
            if http.get("status") != 200 or http.get("title") != "OS Optics":
                problems.append(f"{mode}: workbench page {http}")
        else:
            viewer = ready.get("viewer", {})
            if not re.fullmatch(r"http://127\.0\.0\.1:\d+/", str(viewer.get("url"))):
                problems.append(f"{mode}: Viewer url {viewer.get('url')!r}")
            if viewer.get("port") == int(ready["origin"].rsplit(":", 1)[1]):
                problems.append(f"{mode}: the Viewer and the workbench share a port")
            expected = Path(ready["workspace"]) / ".os-optics" / "run" / "viewer.json"
            if Path(str(viewer.get("endpoint_file", ""))).resolve() != expected.resolve():
                problems.append(f"{mode}: the Viewer descriptor is {viewer.get('endpoint_file')!r}, not {expected}")
            if self.kit_has_tree() and (not viewer.get("tree_root") or
                                        Path(viewer["tree_root"]).resolve() != Path(ready["workspace"]).resolve()):
                problems.append(f"{mode}: the Viewer serves the design tree {viewer.get('tree_root')!r}, not the "
                                f"workspace {ready['workspace']} (view --tree)")
            http = ready.get("workbench_http", {})
            if http.get("status") != 200 or http.get("title") != "OS Optics":
                problems.append(f"{mode}: workbench page {http}")
        if ready is not None:
            problems += [f"{mode}: {p}" for p in self._workspace_opened(ready)]
        seen = list(proxy.requests) if proxy else []
        loopback = [r for r in seen if re.search(r"(127\.0\.0\.1|localhost|\[::1\])", r)]
        if loopback:
            problems.append(f"{mode}: loopback requests went through the proxy: {loopback[:3]}")
        return {"mode": mode, "seconds": seconds, "ready": ready, "proxied": seen[:20], "problems": problems,
                "notes": notes, "viewer_off": viewer_off}

    def _workspace_opened(self, ready: dict) -> list[str]:
        """The launcher registered its workspace with the workbench runtime before a browser could open it
        (``workbench_workspace``): the runtime opens no folder by itself, and a browser with no saved selection opens
        the most recently used registered Workspace. Registration is idempotent: a workspace this smoke already saw
        registered is never created again (a later start leaves the user's Workspaces as they are)."""
        opened = ready.get("workbench_workspace") or {}
        if opened.get("registered") is not True:
            return [f"the workbench did not get the workspace {ready.get('workspace')}: {opened.get('error', opened)}"]
        problems = []
        if os.path.normcase(os.path.realpath(str(opened.get("path")))) != \
                os.path.normcase(os.path.realpath(str(ready.get("workspace")))):
            problems.append(f"the workbench registered {opened.get('path')!r}, not the workspace "
                            f"{ready.get('workspace')}")
        registered = self.__dict__.setdefault("registered_workspaces", {})  # workspace -> its workbench id
        key = os.path.normcase(os.path.realpath(str(ready.get("workspace"))))
        if opened.get("created") and key in registered:
            problems.append(f"the workspace {ready.get('workspace')} was registered again by a later start")
        registered.setdefault(key, opened.get("id"))
        if registered[key] != opened.get("id"):
            problems.append(f"the workspace {ready.get('workspace')} changed its workbench id: {registered[key]} -> "
                            f"{opened.get('id')}")
        return problems

    def _viewer_off(self, ready: dict, stderr: str, *, offline: bool) -> tuple[list[str], str | None]:
        """A start without the Viewer (the launcher's EMBED_ENDPOINT_UNPROTECTED fallback): a problem unless the
        smoke itself, as the launcher's user and in the same namespace, finds the parent folder the launcher names
        owned by another user or writable by others; then a note that says so."""
        viewer = ready.get("viewer") or {}
        problems = []
        if viewer.get("disabled") != "EMBED_ENDPOINT_UNPROTECTED":
            problems.append(f"the launcher started without the Viewer for {viewer.get('disabled')!r}")
        if "3D viewer is off" not in stderr:
            problems.append("the launcher started without the Viewer but printed no warning")
        descriptor = workspace_descriptor_dir(Path(ready["workspace"]))
        found = self.unsafe_ancestor(descriptor, offline=offline)
        named = viewer.get("folder")
        if not named or not found or os.path.normpath(found["folder"]) != os.path.normpath(named):
            problems.append(f"the launcher started without the Viewer ({viewer.get('reason')}), but the smoke finds "
                            f"{'the first unsafe parent folder at ' + found['folder'] if found else 'every parent folder private'} "
                            f"for {descriptor}")
            return problems, None
        note = (f"the Viewer is off as intended: {found['folder']} {found['why']} (its owner is uid {found['owner']}, "
                f"the launcher runs as uid {found['euid']})")
        if offline and self.netns_owner_view == "remapped":
            note += ("; the user namespace that disables the network shows root-owned folders as another user's: "
                     "run with --sudo-netns to check the Viewer with the network off")
        return problems, note

    @staticmethod
    def _viewer_required(ready: dict, note: str | None) -> str:
        viewer = ready.get("viewer") or {}
        return (f"--require-viewer: the launcher started without the Viewer ({viewer.get('disabled')}: "
                f"{note or viewer.get('reason')})")

    def unsafe_ancestor(self, folder: Path, *, offline: bool) -> dict | None:
        """The first parent folder of ``folder`` that the Kit's endpoint rule refuses (UNSAFE_ANCESTOR_PROBE), seen
        as the launcher sees it (offline: in the network namespace), or None (Windows: never; its rule is the ACL)."""
        if WINDOWS:
            return None
        out = self.run([sys.executable, "-I", "-c", UNSAFE_ANCESTOR_PROBE, str(folder)], offline=offline, timeout=120)
        doc = _last_json(out.stdout)
        return doc if doc and doc.get("folder") else None

    def kit_has_tree(self) -> bool:
        """Whether the bundled Kit's Viewer has the design-tree source (``view --tree``, os-optics-kit#161)."""
        if not hasattr(self, "_kit_tree"):
            out = self.run(self.bin("os-optics-kit") + ["view", "--help"], offline=True)
            self._kit_tree = out.returncode == 0 and "--tree" in out.stdout
        return self._kit_tree

    def check_viewer_embed(self) -> None:
        """A running start, checked from outside as the workbench plugin sees it, then stopped with a signal."""
        workspace = self.scratch / "embed workspace"
        workspace.mkdir()
        lock_file = self.root / "data" / "oso" / "run" / "launcher.json"
        with contextlib.suppress(FileNotFoundError):
            lock_file.unlink()  # left by nothing but a crashed earlier start
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
        proc = subprocess.Popen(self.command(self.launch("--workspace", str(workspace), "--no-browser")),
                                env=self.env(), cwd=str(self.scratch), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=flags)
        output: list[str] = []
        threading.Thread(target=lambda: output.extend(proc.stdout), daemon=True).start()
        problems: list[str] = []
        evidence: dict = {}
        skipped = None
        try:
            ready = None
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline and proc.poll() is None:
                with contextlib.suppress(OSError, ValueError):
                    doc = json.loads(lock_file.read_text(encoding="utf-8"))
                    if Path(doc.get("workspace", "")).resolve() == workspace.resolve():
                        ready = doc
                        break
                time.sleep(0.5)
            if ready is None:
                problems.append(f"the launcher did not start (exit {proc.poll()}): {''.join(output)[-2000:]}")
            else:
                # the running workbench itself, through its API: the launcher's workspace is one of its Workspaces
                problems += self._workspace_opened(ready)
                live = runtime_workspace(ready.get("url", ""), workspace)
                evidence["workbench_workspace"] = live
                if live.get("created") is not False or os.path.normcase(os.path.realpath(str(live.get("path")))) != \
                        os.path.normcase(os.path.realpath(str(workspace))):
                    problems.append(f"the running workbench does not have the workspace {workspace}: {live}")
            if ready is not None and (ready.get("viewer") or {}).get("disabled"):
                # the warning precedes launcher.json on the launcher's output; wait for the reader thread to see it
                warned = time.monotonic() + 10
                while "3D viewer is off" not in "".join(output) and time.monotonic() < warned:
                    time.sleep(0.1)
                found, note = self._viewer_off(ready, "".join(output), offline=False)
                problems += found
                if self.require_viewer:
                    problems.append(self._viewer_required(ready, note))
                elif note and not found:
                    skipped = note
            elif ready is not None:
                embed, found = self._embed_checks(ready, workspace)
                evidence.update(embed)
                problems += found
        finally:
            stopped = self._stop_launcher(proc)
        if not stopped:
            problems.append("the launcher did not stop within 60 s of its stop signal")
        elif ready is not None:
            descriptor = workspace / ".os-optics" / "run" / "viewer.json"
            if descriptor.exists():
                problems.append("the stopped Viewer did not retract its descriptor")
            if lock_file.exists():
                problems.append("the stopped launcher left data/oso/run/launcher.json")
            pid = (ready.get("viewer") or {}).get("pid")
            if pid and _pid_alive(int(pid)):
                problems.append(f"the Viewer (pid {pid}) outlived the launcher")
        if skipped and not problems:
            self.record("viewer-embed", "SKIP", detail=skipped)
            return
        self.record("viewer-embed", "FAIL" if problems else "PASS", detail=problems or evidence)

    def _stop_launcher(self, proc: subprocess.Popen) -> bool:
        if proc.poll() is None:
            proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
        try:
            proc.wait(60)
            return True
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)
            return False

    def _embed_checks(self, ready: dict, workspace: Path) -> tuple[dict, list[str]]:
        problems: list[str] = []
        origin = ready["origin"]
        file = workspace / ".os-optics" / "run" / "viewer.json"
        try:
            descriptor = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return {}, [f"no descriptor at {file}: {exc}"]
        if not WINDOWS and file.stat().st_mode & 0o777 != 0o600:
            problems.append(f"the descriptor has mode {oct(file.stat().st_mode & 0o777)}, not 0600")
        if (descriptor.get("schema"), descriptor.get("schema_version")) != ("os-optics-kit.viewer-endpoint", 1):
            problems.append(f"descriptor schema {descriptor.get('schema')!r} {descriptor.get('schema_version')!r}")
        port = descriptor.get("port")
        viewer_origin = f"http://127.0.0.1:{port}"
        if descriptor.get("url") != viewer_origin + "/" or descriptor.get("origin") != viewer_origin or \
                descriptor.get("url") != (ready.get("viewer") or {}).get("url"):
            problems.append(f"descriptor url {descriptor.get('url')!r}, launcher {ready.get('viewer')}")
        if (descriptor.get("embed") or {}).get("parent_origins") != [origin]:
            problems.append(f"the Viewer admits {(descriptor.get('embed') or {}).get('parent_origins')}, not exactly "
                            f"the workbench origin {origin}")
        if self.kit_has_tree() and (not descriptor.get("tree_root") or
                                    Path(descriptor["tree_root"]).resolve() != workspace.resolve()):
            problems.append(f"the descriptor's tree_root is {descriptor.get('tree_root')!r}, not {workspace}")
        instance = descriptor.get("instance_id", "")
        try:
            secret = _b64u_decode(descriptor.get("secret", ""))
        except ValueError:
            return {}, problems + ["the descriptor's secret is not unpadded base64url"]
        if not isinstance(port, int):
            return {}, problems + [f"descriptor port {port!r}"]

        status, headers, body = _get(port, "/")
        csp = headers.get("content-security-policy", "")
        ancestors = next((d.strip() for d in csp.split(";") if d.strip().startswith("frame-ancestors")), "")
        if status != 200 or ancestors != f"frame-ancestors 'self' {origin}" or "x-frame-options" in headers:
            problems.append(f"Viewer page {status}: {ancestors!r}, X-Frame-Options {headers.get('x-frame-options')!r}")
        if b"embed-bridge" not in body:
            problems.append("the Viewer page does not load the embed bridge")
        status, _h, body = _get(port, "/api/embed/config")
        config = _json_or_none(body) or {}
        if status != 200 or config.get("instance_id") != instance or config.get("origin") != viewer_origin or \
                config.get("parent_origins") != [origin]:
            problems.append(f"/api/embed/config {status} {config}")

        def proof(nonce: str, instance_id: str = instance, site: str = "same-origin") -> tuple[int, dict]:
            query = f"/api/embed/proof?nonce={nonce}&instance_id={instance_id}"
            st, _hd, data = _get(port, query, {"Sec-Fetch-Site": site, "Referer": viewer_origin + "/"})
            return st, _json_or_none(data) or {}

        nonce = _b64u(os.urandom(32))
        status, answer = proof(nonce)
        expected = _bridge_proof(secret, nonce, instance, viewer_origin)
        verified = status == 200 and hmac.compare_digest(str(answer.get("proof")), expected)
        if status != 200 or answer.get("v") != 1 or answer.get("nonce") != nonce or \
                answer.get("instance_id") != instance or not hmac.compare_digest(str(answer.get("proof")), expected):
            problems.append(f"the bridge proof does not verify: {status} {answer}")
        for label, other in (("the workbench origin", _bridge_proof(secret, nonce, instance, origin)),
                             ("another nonce", _bridge_proof(secret, _b64u(os.urandom(32)), instance, viewer_origin))):
            if hmac.compare_digest(str(answer.get("proof")), other):
                problems.append(f"the proof also verifies for {label}")
        refusals = {"cross-site": proof(_b64u(os.urandom(32)), site="cross-site")[0],
                    "other instance": proof(_b64u(os.urandom(32)), "f" * 32)[0],
                    "bad nonce": proof("too-short")[0]}
        if refusals != {"cross-site": 403, "other instance": 409, "bad nonce": 400}:
            problems.append(f"proof refusals {refusals}")
        status, _h, body = _get(port, "/api/tree/state")
        tree = _json_or_none(body)
        if self.kit_has_tree() and (status != 200 or not isinstance(tree, dict)):
            problems.append(f"/api/tree/state {status} {body[:300]!r}")
        workbench = _open_workbench(ready["url"])
        if workbench.get("status") != 200 or workbench.get("title") != "OS Optics":
            problems.append(f"workbench page {workbench}")
        evidence = {"origin": origin, "viewer": viewer_origin, "tree_root": descriptor.get("tree_root"),
                    "frame_ancestors": ancestors, "proof_verified": verified,
                    "refusals": refusals, "tree_state": status}
        return evidence, problems

    @contextlib.contextmanager
    def headless_model(self, base_url: str):
        """The headless profile answers from the loopback model at ``base_url`` while the block runs."""
        data = self.root / "data"
        profile = data / "dsh" / "profiles" / "headless"
        profile.mkdir(parents=True, exist_ok=True)
        layer = profile / "cordis.patch.yml"
        previous = layer.read_text(encoding="utf-8") if layer.is_file() else None
        dotenv = data / "dsh" / ".env"
        previous_env = dotenv.read_text(encoding="utf-8") if dotenv.is_file() else ""
        layer.write_text(STUB_PROVIDER.format(base_url=base_url), encoding="utf-8")
        dotenv.write_text(previous_env + "OSO_SMOKE_STUB_KEY=smoke-key\n", encoding="utf-8")
        try:
            yield
        finally:
            if previous is None:
                layer.unlink()
            else:
                layer.write_text(previous, encoding="utf-8")
            dotenv.write_text(previous_env, encoding="utf-8")

    def check_agent_run(self) -> None:
        import oso_mock_model  # noqa: PLC0415 - beside this file, also in a tools-only checkout

        workspace = self.scratch / "agent run workspace"
        out = self.run(self.bin("os-optics-kit") + ["cases", "copy", "ideal-lens-focus", "--dest", workspace])
        project = workspace / "ideal-lens-focus" / "project.json"
        if out.returncode != 0:
            self.record("agent-run", "FAIL", detail=(out.stdout + out.stderr)[-800:])
            return
        refused = workspace / "refused.json"
        refused.write_text("{}\n", encoding="utf-8")
        commands = agent_run_commands(project, refused)
        mock = oso_mock_model.MockModel()
        mock.script_tools("agentrun", [(("bash", "pwsh"), {"description": "OS Optics smoke", "command": command,
                                                           "timeoutMs": 300_000}) for command in commands])
        task = "Run the design and check the second Project. [os-optics-mock-tag:agentrun]"

        def headless(assignment: str):
            started = time.monotonic()
            done = self.run(self.launch("--workspace", workspace, "--headless", "--json", task), timeout=600,
                            env=self.env({"OS_OPTICS_FAREMA": assignment}))
            return done, _json_events(done.stdout), round(time.monotonic() - started, 1)

        try:
            with self.headless_model(mock.base_url):
                ran = headless('{"mission_review":"full_history"}')
                requests = [r for r in mock.requests() if r["classification"] in ("tool-call", "final")]
                before = len(mock.requests())
                malformed = headless('{"mission_review":"sometimes"}')
                asked = len(mock.requests()) - before
                mock.close()
                unreachable = headless("{}")
        finally:
            with contextlib.suppress(Exception):
                mock.close()
        manifests = [json.loads(p.read_text(encoding="utf-8"))
                     for p in workspace.glob("designs/*/*/results/agent-run/manifest.json")]
        expect = tool_versions(self.lock)["os-optics"]
        problems = agent_run_problems(ran[0].returncode, ran[1], requests, manifests, expect)
        problems += launcher_failure_problems("a malformed assignment", malformed[0].returncode, malformed[1],
                                              "OS_OPTICS_FAREMA")
        if asked:
            problems.append(f"a malformed assignment still made {asked} model requests")
        problems += launcher_failure_problems("an unreachable model", unreachable[0].returncode, unreachable[1],
                                              "TRANSPORT")
        self.record("agent-run", "FAIL" if problems else "PASS", detail=problems or {
            "assignment": requests[0]["farema"], "tool": requests[0]["scripted_tool"], "engine": expect,
            "exit_codes": [out.returncode for out, _, _ in (ran, malformed, unreachable)],
            "seconds": [seconds for *_, seconds in (ran, malformed, unreachable)]},
            **({"stderr": [out.stderr[-600:] for out, _, _ in (ran, malformed, unreachable)]} if problems else {}))

    def check_tool_roundtrip(self) -> None:
        nonce = uuid.uuid4().hex
        workspace = self.scratch / "round trip workspace"
        workspace.mkdir()
        (workspace / "design-notes.txt").write_text(f"smoke nonce {nonce}\n", encoding="utf-8")
        stub = StubModel(nonce)
        try:
            with self.headless_model(stub.base_url):
                out = self.run(self.launch("--workspace", workspace, "--headless", "--json",
                                           "Read design-notes.txt and report the nonce it holds."), timeout=300)
        finally:
            stub.close()
        events = _json_events(out.stdout)
        kinds = [e.get("type") for e in events]
        call = next((e for e in events if e.get("type") == "tool_call"), {})
        result = next((e for e in events if e.get("type") == "tool_result"), {})
        final = next((e for e in events if e.get("type") == "final"), {})
        problems = list(stub.violations)
        if out.returncode != 0:
            problems.append(f"exit {out.returncode}: {out.stderr[-1500:]}")
        if call.get("tool") != "read" or result.get("status") != "completed" or nonce not in str(result.get("result")):
            problems.append(f"tool call/result {call} {str(result)[:400]}")
        if stub.agent_requests < 2 or not stub.saw_result:
            problems.append(f"the tool result did not reach the model (agent requests {stub.agent_requests})")
        if final.get("text") != STUB_FINAL:
            problems.append(f"final {final}")
        self.record("tool-roundtrip", "FAIL" if problems else "PASS",
                    detail=problems or {"events": kinds, "agent_requests": stub.agent_requests})


# ------------------------------------------------------------------------------------------------- helpers

def skill_layout_problems(root: Path, child: dict, name: str) -> list[str]:
    """os-optics-agent#15: the official skill ships in app/skills, which the child environment names as the runtime's
    bundled skill root (DSH_BUNDLED_SKILL_DIR, an inherited value replaced), and the user's skill folder
    data/agents/skills ships empty."""
    problems = []
    official = root / "app" / "skills"
    if not child.get("DSH_BUNDLED_SKILL_DIR") or \
            Path(child["DSH_BUNDLED_SKILL_DIR"]).resolve() != official.resolve():
        problems.append(f"DSH_BUNDLED_SKILL_DIR={child.get('DSH_BUNDLED_SKILL_DIR')!r}, expected {official}")
    if not (official / name / "SKILL.md").is_file():
        problems.append(f"app/skills/{name}/SKILL.md is missing")
    user = root / "data" / "agents" / "skills"
    if not user.is_dir():
        problems.append("data/agents/skills (the user's skill folder) is missing")
    elif any(user.iterdir()):
        problems.append(f"data/agents/skills is not empty: {sorted(p.name for p in user.iterdir())[:5]}")
    return problems


LOOPBACK_UP = (
    "import fcntl, os, socket, struct, sys\n"
    "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
    "req = struct.pack('16sh', b'lo', 0)\n"
    "flags = struct.unpack('16sh', fcntl.ioctl(s, 0x8913, req))[1]\n"
    "fcntl.ioctl(s, 0x8914, struct.pack('16sh', b'lo', flags | 1))\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n")
#: LOOPBACK_UP for a namespace made by root through sudo: brings loopback up, then becomes the user again and restores
#: the user's umask (sudo may widen it) before the program starts. argv: uid, gid, comma-separated groups, the octal
#: umask, the environment file (Smoke.offline_command: JSON, mode 0600, read as the user and deleted before the
#: program starts - sudo resets the environment), the program and its arguments.
LOOPBACK_UP_AS = (
    "import fcntl, json, os, socket, struct, sys\n"
    "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
    "req = struct.pack('16sh', b'lo', 0)\n"
    "flags = struct.unpack('16sh', fcntl.ioctl(s, 0x8913, req))[1]\n"
    "fcntl.ioctl(s, 0x8914, struct.pack('16sh', b'lo', flags | 1))\n"
    "s.close()\n"
    "uid, gid = int(sys.argv[1]), int(sys.argv[2])\n"
    "os.setgroups([int(g) for g in sys.argv[3].split(',') if g])\n"
    "os.setgid(gid)\n"
    "os.setuid(uid)\n"
    "assert os.getuid() == os.geteuid() == uid and os.getgid() == os.getegid() == gid\n"
    "os.umask(int(sys.argv[4], 8))\n"
    "with open(sys.argv[5], encoding='utf-8') as f:\n"
    "    env = json.load(f)\n"
    "os.unlink(sys.argv[5])\n"
    "os.execvpe(sys.argv[6], sys.argv[6:], env)\n")
#: The Kit's rule for the folders above the Viewer's endpoint directory (os-optics-kit viewer/endpoint.py
#: _check_ancestors, like ssh's StrictModes), restated with the standard library: the first parent folder, of the path
#: as given and of its resolved form, that is owned by neither this user nor root, or is writable by others or by a
#: group that is not its owner's private group, without the sticky bit. Prints {"folder": null} when there is none.
UNSAFE_ANCESTOR_PROBE = r"""
import grp, json, os, pwd, stat, sys
from pathlib import Path

def private_group(st):
    try:
        owner, group = pwd.getpwuid(st.st_uid), grp.getgrgid(st.st_gid)
    except KeyError:
        return False
    if owner.pw_gid != st.st_gid or group.gr_name != owner.pw_name or any(n != owner.pw_name for n in group.gr_mem):
        return False
    return all(e.pw_uid == owner.pw_uid for e in pwd.getpwall() if e.pw_gid == st.st_gid)

folder, found, seen = sys.argv[1], None, set()
for ancestor in (*Path(os.path.abspath(folder)).parents, *Path(os.path.realpath(folder)).parents):
    if os.fspath(ancestor) in seen:
        continue
    seen.add(os.fspath(ancestor))
    try:
        st = os.stat(ancestor)
    except FileNotFoundError:
        continue
    why = None
    if st.st_uid not in (os.geteuid(), 0):
        why = "belongs to another user"
    elif st.st_mode & stat.S_ISVTX:
        continue
    elif st.st_mode & 0o002:
        why = "is writable by other users"
    elif st.st_mode & 0o020 and not private_group(st):
        why = "is writable by its group"
    if why:
        found = {"folder": ancestor.as_posix(), "why": why, "owner": st.st_uid, "mode": oct(stat.S_IMODE(st.st_mode))}
        break
print(json.dumps(dict(found or {"folder": None}, euid=os.geteuid())))
"""
STUB_FINAL = "TERMINAL: smoke round trip complete."
STUB_PROVIDER = """# OS Optics smoke test only: a loopback stub model (tools/oso_smoke.py), removed after the test.
- id: llm-pi-ai
  config:
    providers:
      oso-smoke-stub:
        displayName: OS Optics smoke stub
        api: openai-completions
        baseURL: {base_url}
        apiKeyEnv: OSO_SMOKE_STUB_KEY
        cacheRetention: none
        compat:
          supportsStore: false
          supportsDeveloperRole: false
          maxTokensField: max_tokens
        models:
          - id: smoke-model
            name: Smoke stub
            contextWindow: 32768
            maxTokens: 4096
            input: [text]
- id: agent-default-model
  config:
    provider: oso-smoke-stub
    model: smoke-model
"""


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class StubModel:
    """A scripted OpenAI-compatible (Chat Completions, SSE) model on 127.0.0.1: one `read` tool call, then text."""

    def __init__(self, nonce: str) -> None:
        self.nonce, self.agent_requests, self.saw_result, self.violations = nonce, 0, False, []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401
                pass

            def do_GET(self):  # noqa: N802
                self._json(200, {"object": "list", "data": [{"id": "smoke-model", "object": "model"}]})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                if not self.path.endswith("/chat/completions"):
                    owner.violations.append(f"unexpected {self.path}")
                    return self._json(404, {"error": {"message": "not served"}})
                if not body.get("tools"):
                    return self._stream(body, text="OS Optics smoke session")
                owner.agent_requests += 1
                if owner.agent_requests == 1:
                    names = [t.get("function", {}).get("name") for t in body["tools"]]
                    if "read" not in names:
                        owner.violations.append(f"no read tool offered: {names}")
                    if not {"requirement", "subagent"}.issubset(names):
                        owner.violations.append("OS Optics design or delegation tools unavailable")
                    if not any("lead of an OS Optics optical design team" in json.dumps(m.get("content"))
                               for m in body.get("messages", []) if m.get("role") in {"system", "developer"}):
                        owner.violations.append("headless smoke expected the default autonomous lead")
                    return self._stream(body, call={"id": "call_oso_smoke", "name": "read",
                                                    "arguments": json.dumps({"file_path": "design-notes.txt"})})
                tool = [m for m in body.get("messages", []) if m.get("role") == "tool"]
                owner.saw_result = any(owner.nonce in json.dumps(m.get("content")) for m in tool)
                return self._stream(body, text=STUB_FINAL)

            def _json(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, body, text=None, call=None):
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.end_headers()

                def chunk(delta, finish=None, usage=None):
                    doc = {"id": "chatcmpl-oso-smoke", "object": "chat.completion.chunk", "created": 1,
                           "model": body.get("model", "smoke-model"),
                           "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                    if usage:
                        doc["usage"] = usage
                    self.wfile.write(f"data: {json.dumps(doc)}\n\n".encode())

                if call:
                    chunk({"role": "assistant", "content": None, "tool_calls": [
                        {"index": 0, "id": call["id"], "type": "function",
                         "function": {"name": call["name"], "arguments": ""}}]})
                    chunk({"tool_calls": [{"index": 0, "function": {"arguments": call["arguments"]}}]})
                    finish = "tool_calls"
                else:
                    chunk({"role": "assistant", "content": text})
                    finish = "stop"
                chunk({}, finish, {"prompt_tokens": 64, "completion_tokens": 8, "total_tokens": 72})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class RecordingProxy:
    """An HTTP(S) proxy that only records what was sent to it and refuses everything (502)."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _refuse(self):
                owner.requests.append(f"{self.command} {self.path}")
                self.send_response(502)
                self.send_header("content-length", "0")
                self.end_headers()

            do_GET = do_POST = do_PUT = do_HEAD = do_CONNECT = do_OPTIONS = _refuse  # noqa: N815

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def current_umask() -> int:
    """This process's umask (os.umask can only be read by setting it; set straight back)."""
    mask = os.umask(0o077)
    os.umask(mask)
    return mask


def _signal_group(pgid: int, sig: int) -> None:
    # a member that sudo runs as root may refuse this user's signal; the others still get it
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def stop_process_group(proc: subprocess.Popen, grace: float = 5.0) -> None:
    """SIGTERM to the process group of ``proc`` (a session leader), up to ``grace`` seconds for the group to go, then
    SIGKILL to whatever of it is left."""
    pgid = proc.pid
    _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        proc.poll()  # reaps the leader, which a zombie would otherwise keep in the group
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        time.sleep(0.1)
    _signal_group(pgid, signal.SIGKILL)


def run_process_group(argv: list[str], *, env: dict | None, cwd: str, timeout: float) -> subprocess.CompletedProcess:
    """subprocess.run(capture_output=True, text=True) in a new session and process group: on the timeout (or an
    interruption) the whole group is stopped (stop_process_group), not only the first process. For ``sudo``, whose
    program is its child: without a terminal (stdin is /dev/null here) sudo runs it in the same process group."""
    proc = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                            start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop_process_group(proc)
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # a process outside the group still holds the pipes
            for stream in (proc.stdout, proc.stderr):
                stream.close()
            proc.kill()
            proc.wait()
            stdout, stderr = "", ""
        raise subprocess.TimeoutExpired(argv, timeout, output=stdout, stderr=stderr) from None
    except BaseException:
        stop_process_group(proc)
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError("not unpadded base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _bridge_proof(secret: bytes, nonce: str, instance_id: str, origin: str) -> str:
    """The workbench bridge v1 proof (os-optics-harness dsh-plugin-os-optics README, os-optics-kit embed_auth):
    HMAC-SHA-256 keyed with the descriptor's secret over the UTF-8 compact JSON array
    ["os-optics.viewer-auth.v1", nonce, instance_id, viewer origin], unpadded base64url."""
    message = json.dumps(["os-optics.viewer-auth.v1", nonce, instance_id, origin], ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    return _b64u(hmac.new(secret, message, hashlib.sha256).digest())


def _get(port: int, path: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    """A direct GET on 127.0.0.1 (never through a proxy); (0, {}, b"") when nothing answers."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read(4 << 20)
    except (OSError, http.client.HTTPException):
        return 0, {}, b""
    finally:
        conn.close()


def _open_workbench(url: str) -> dict:
    """The workbench page through its sign-in link (a session cookie, then a redirect), never through a proxy."""
    from http.cookiejar import CookieJar  # noqa: PLC0415
    from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener  # noqa: PLC0415
    if not re.fullmatch(r"http://127\.0\.0\.1:\d+/.*", url):
        return {"status": None, "error": "not a loopback address"}
    try:
        with build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar())).open(url, timeout=30) as response:
            title = re.search(r"<title>([^<]*)</title>", response.read(1 << 20).decode("utf-8", "replace"))
            return {"status": response.status, "title": title.group(1) if title else None}
    except OSError as exc:
        return {"status": None, "error": str(exc)}


def workspace_descriptor_dir(workspace: Path) -> Path:
    """Where the Viewer keeps its endpoint descriptor: <workspace>/.os-optics/run (the folder the Kit protects)."""
    return workspace / ".os-optics" / "run"


def _json_or_none(data: bytes):
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def runtime_workspace(url: str, workspace: Path) -> dict:
    """Ask the running workbench for ``workspace`` the way the workbench's Choose workspace does (``workspace/create``
    through the runtime's API sign-in, GET /connect with the launch token): ``created`` is false when the runtime
    already has it. Direct connection to 127.0.0.1; the token never leaves it and is never printed."""
    from urllib.parse import parse_qs, urlencode, urlsplit  # noqa: PLC0415
    parts = urlsplit(url)
    token = (parse_qs(parts.query).get("token") or [""])[0]
    if parts.hostname != "127.0.0.1" or not parts.port or not token:
        return {"error": "no sign-in link in data/oso/run/launcher.json"}
    connection = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=30)
    try:
        connection.request("GET", "/connect?" + urlencode({"token": token, "interactions": "none"}))
        response = connection.getresponse()
        response.read()
        cookie = next((v.split(";", 1)[0] for v in response.headers.get_all("Set-Cookie") or []), None)
        if cookie is None:
            return {"error": f"API sign-in: HTTP {response.status}"}
        body = json.dumps({"type": "client-request", "rpcId": "oso-smoke", "method": "workspace/create",
                           "payload": {"args": {"request": {"path": str(workspace)}}}})
        connection.request("POST", "/api/workspace/create", body=body.encode("utf-8"),
                           headers={"Content-Type": "application/json", "Cookie": cookie})
        response = connection.getresponse()
        doc = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except (OSError, ValueError) as exc:
        return {"error": str(exc)}
    finally:
        connection.close()
    result = doc.get("result") or {}
    if result.get("ok") is not True:
        return {"error": result.get("error") or doc}
    value = result.get("value") or {}
    return {"created": value.get("created"), "path": (value.get("workspace") or {}).get("path"),
            "id": (value.get("workspace") or {}).get("workspaceId")}


def _pid_alive(pid: int) -> bool:
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True)
        return f'"{pid}"' in out.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


#: The engine's Viewer assets inside the os-optics wheel (and below site-packages once installed).
ENGINE_ASSETS = "os_optics/viewer/assets/"


def tool_versions(lock: dict) -> dict[str, str]:
    """The exact version of each Python tool a bundle of ``lock`` installs: a git build's local version
    (builds.<name>.version, tools/oso_bundle.py), else the published wheel's (wheels.<name>)."""
    builds = lock.get("builds") or {}
    return {name: str(builds[name]["version"]) if isinstance(builds.get(name), dict) and builds[name].get("version")
            else str(lock["wheels"][name]) for name in ("os-optics", "os-optics-kit", "os-optics-lens")}


def exact_version_in(version: str, text: str) -> bool:
    """Whether ``text`` names exactly ``version``: not a longer one (0.17.0 is not in 0.17.0+git.x or 0.17.01) and
    not a prefix of it (0.17.0+git.x is not in 0.17.0)."""
    return re.search(rf"(?<![\w.+-]){re.escape(version)}(?![\w.+-])", text) is not None


def wheel_listing(wheel: Path, prefix: str) -> dict[str, str]:
    """{path below ``prefix``: sha256} of a wheel's files under ``prefix``."""
    with zipfile.ZipFile(wheel) as zf:
        return {i.filename[len(prefix):]: hashlib.sha256(zf.read(i)).hexdigest() for i in zf.infolist()
                if i.filename.startswith(prefix) and not i.is_dir()}


def agent_run_commands(project: Path, refused: Path) -> list[str]:
    """The agent-run task's shell commands, for bash and PowerShell: the paths are quoted and otherwise as they are."""
    return ["os-optics-kit mode farema",
            f'os-optics project run "{project.as_posix()}" --out-dir results/agent-run',
            f'os-optics project check "{refused.as_posix()}"']


def agent_run_problems(code: int, events: list[dict], requests: list[dict], manifests: list[dict],
                       engine: str) -> list[str]:
    """What the agent-run task shows of a broken chain: ``events`` are the launcher's JSON output, ``requests`` the
    model's log (oso_mock_model), ``manifests`` the run directories in the conversation's design folder."""
    problems = []
    final = next((e for e in events if e.get("type") == "final"), {})
    if code != 0 or (final.get("reason") or {}).get("kind") != "completed":
        problems.append(f"the task ended with exit {code}: {str(final or events[-1:])[:400]}")
    results = [str(e.get("result")) for e in events if e.get("type") == "tool_result"]
    back = requests[-1].get("step_results") or [] if requests else []
    if len(results) != 3 or len(back) != 3:
        return [*problems, f"{len(results)} tool results in the output, {len(back)} at the model, not 3: "
                           f"{str(results)[-600:]}"]
    for what, text in (("the Kit command", back[0]), ("the engine run", back[1])):
        last = (text.strip().splitlines() or [""])[-1]
        if re.fullmatch(r"\[.*\]", last):  # [exit code: N], [killed by signal: S]: how the runtime marks a failure
            problems.append(f"{what} reached the model as {last}: {text[-400:]}")
    confirmed = _last_json(results[0])
    digest = ((confirmed or {}).get("farema") or {}).get("sha256")
    if not digest or {r.get("farema") for r in requests} != {digest}:
        problems.append(f"the Kit confirms the assignment {digest}, the model was given "
                        f"{sorted({str(r.get('farema')) for r in requests})}: {results[0][:300]}")
    built = [((m.get("engine_run") or {}).get("engine_version"), (m.get("status") or {}).get("simulation_status"))
             for m in manifests]
    if built != [(engine, "PASS")]:
        problems.append(f"the engine run left {built} in the design folder, not one PASS run of {engine}: "
                        f"{results[1][-400:]}")
    if "PROJECT_INVALID" not in back[2] or not re.search(r"exit code: [1-9]", back[2]):
        problems.append(f"the refused Project did not reach the model as a failed command: {back[2][-400:]}")
    return problems


def launcher_failure_problems(what: str, code: int, events: list[dict], named: str) -> list[str]:
    """``--headless --json`` reports ``what`` as a failure: a non-zero exit code and a last event that names it."""
    last = events[-1] if events else {}
    failed = last.get("type") == "error" or (last.get("reason") or {}).get("kind") == "error"
    if code != 0 and failed and named in json.dumps(last):
        return []
    return [f"{what} ended with exit {code} and {str(last)[:400]}"]


def _json_events(text: str) -> list[dict]:
    """The events of a ``--headless --json`` run."""
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def _last_json(text: str):
    """The last JSON document of a program's output (a single line, or the whole text)."""
    with_braces = text.strip()
    for candidate in [with_braces] + list(reversed(text.splitlines())):
        candidate = candidate.strip()
        if candidate.startswith("{"):
            try:
                return json.loads(candidate)
            except ValueError:
                continue
    return None


def unpack(archive: Path, work: Path) -> Path:
    dest = work / RELOCATED_NAME
    dest.mkdir(parents=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(dest)
    else:
        with tarfile.open(archive) as tf:
            tf.extractall(dest, filter="tar")  # keeps modes and the runtime's symbolic links
    (top,) = list(dest.iterdir())
    return top


#: The python-tempdir probe: a TemporaryDirectory that takes a file, whether tempfile.mkdtemp is the bundle's
#: inheriting one (packaging/python/sitecustomize.py) and, on Windows, whether the folder's access list is protected
#: (SE_DACL_PROTECTED: no inherited entries, what Python 3.12.4+ gives a 0o700 folder).
TEMPDIR_PROBE = """
import json, os, sys, tempfile
protected = None
with tempfile.TemporaryDirectory() as folder:
    with open(os.path.join(folder, "probe.txt"), "w", encoding="utf-8") as f:
        f.write("ok")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        advapi = ctypes.WinDLL("advapi32")
        dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
        if advapi.GetNamedSecurityInfoW(folder, 1, 4, None, None, ctypes.byref(dacl), None, ctypes.byref(sd)) == 0:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            if advapi.GetSecurityDescriptorControl(sd, ctypes.byref(control), ctypes.byref(revision)):
                protected = bool(control.value & 0x1000)
            ctypes.windll.kernel32.LocalFree(sd)
print(json.dumps({"wrote": True, "inherit": bool(getattr(tempfile.mkdtemp, "__oso_inherit__", False)),
                  "protected": protected}))
"""

CHECKS = ("integrity", "versions", "engine-assets", "python-stack", "python-tempdir", "node-native", "import-helper", "catalog", "kit-case",
          "lens", "environment", "launch", "viewer-embed", "tool-roundtrip", "agent-run")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_smoke", description=__doc__.split("\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--bundle", type=Path, help="a built bundle folder (copied before the checks)")
    parser.add_argument("--work", type=Path, help="where to unpack (default: a new temporary folder)")
    parser.add_argument("--report", type=Path, help="write the results as JSON")
    parser.add_argument("--offline", choices=("auto", "require", "off"), default="auto")
    parser.add_argument("--sudo-netns", action="store_true",
                        help="Linux, not root: disable the network in a namespace made with passwordless sudo, then "
                             "run as this user (file ownership as it is), instead of a user namespace; when sudo "
                             "cannot make it, the launch check fails (no fallback)")
    parser.add_argument("--require-viewer", action="store_true",
                        help="fail the launch and viewer-embed checks on a start without the embedded Viewer, even one "
                             "the launcher may make (EMBED_ENDPOINT_UNPROTECTED in a folder that is not private); CI")
    parser.add_argument("--skip", action="append", default=[], choices=CHECKS)
    args = parser.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="oso-smoke-", dir=args.work)) if args.work else Path(tempfile.mkdtemp(prefix="oso-smoke-"))
    if args.archive:
        root = unpack(args.archive.resolve(), work)
    else:
        root = work / RELOCATED_NAME / args.bundle.name
        shutil.copytree(args.bundle, root, symlinks=True)
    print(f"[smoke] bundle at {root}", flush=True)
    smoke = Smoke(root, args.offline, sudo_netns=args.sudo_netns, require_viewer=args.require_viewer)
    print(f"[smoke] network disabled for the offline checks: {bool(smoke.netns)}"
          f"{f' ({smoke.netns_mode} namespace, ownership {smoke.netns_owner_view})' if smoke.netns else ''}",
          flush=True)
    for name in CHECKS:
        if name in args.skip:
            smoke.record(name, "SKIP", detail="--skip")
            continue
        try:
            getattr(smoke, "check_" + name.replace("-", "_"))()
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
            smoke.record(name, "FAIL", error=f"{type(exc).__name__}: {exc}")
    report = {"bundle": root.name, "target": smoke.info.get("target"), "release_grade": smoke.info.get("release_grade"),
              "host": {"platform": sys.platform, "machine": platform.machine(), "release": platform.release()},
              "network_disabled": bool(smoke.netns), "netns": smoke.netns_mode, "results": smoke.results}
    if args.report:
        args.report.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    failed = [r["check"] for r in smoke.results if r["status"] == "FAIL"]
    print(f"[smoke] {'FAILED: ' + ', '.join(failed) if failed else 'all checks passed'}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
