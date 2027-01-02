"""Coexistence check of a built OS Optics distribution with a separate DeepSeek Harness (DSH) of the user's own.

    python tools/oso_coexist.py --archive OSO-...tar.gz|zip [--work DIR] [--out DIR] [--report FILE] [--npm NPM]

os-optics-agent #1 (VM 6) and #15 (release acceptance 1): on a machine where the user installed, configured and
started DSH themselves, installing, starting, restarting, importing into a second folder (--import-data, same version;
the upgrade from an older release is tools/oso_upgrade.py) and removing OS Optics must leave
that DSH as it was and usable, each runtime must load its own runtime, settings, credential and private skills, and no
OS Optics log or test report may hold the other installation's credential.

The standalone DSH is the version the bundle's versions.lock.json pins (dsh.npm, dsh.version), installed with ``npm
install -g --prefix`` into its own folder (npm and node from PATH: a Node.js of the user's own, never the bundle's),
with its own home: ``<home>/.dsh`` (models settings in its home-level layer, a fake API key in ``.env`` and
``.credentials.yaml``, a private skill, global instructions in AGENTS.md) and ``<home>/.agents`` (a second private
skill). OS Optics runs as the same user (the same HOME and, on Windows, USERPROFILE). Two loopback stub models (one per
runtime, OpenAI-compatible) record what each runtime sends: its key, the skill catalog and the instructions it got.

Checks, each PASS or FAIL with its evidence (the smoke report's format):

  standalone-install    npm installed the lock's dsh version into the standalone prefix; its --version says so
  standalone-running    the standalone web profile serves on its own 127.0.0.1 port (started with --port, kept
                        running until the end)
  standalone-own        a standalone headless task: the standalone stub model got the standalone key, the
                        standalone's two private skills and its AGENTS.md, and none of OS Optics' skills
  oso-start             OS Optics starts (a running start) while the standalone runs: its workbench and Viewer ports
                        differ from the standalone's, both workbenches answer at the same time, and OS Optics' runtime
                        process is the bundle's own (its command line names the bundle, never the standalone prefix)
  oso-restart           the same, a second time
  oso-own               an OS Optics headless task: the OS Optics stub model got OS Optics' own key, its private skill
                        (in the data folder's user skills) and its official skill, and nothing of the standalone's
                        (key, skills, AGENTS.md)
  oso-import            a second OS Optics folder imports the first one's user data (--import-data) and starts; the
                        imported private skill is there, nothing of the standalone is
  oso-remove            both OS Optics folders and their data are removed
  standalone-unchanged  every file of the standalone's home folders (.dsh, .agents) and of its install prefix is as it
                        was before OS Optics was installed (content, type, mode and modification time), except the
                        files the standalone itself changed while idle in a control window of the same length of
                        probes (its own churn: those that changed again while OS Optics ran are reported, not
                        failed); other new or changed files in the shared home are listed
  standalone-usable     the standalone web server answered throughout and still answers; its stub model got no
                        request between its two tasks; a second standalone task still runs with its own key
  no-credential-leak    the standalone's key appears in no OS Optics log, command output, data folder, import report
                        or workspace OS Optics worked in, and not in this report; OS Optics' own stub key appears in
                        no OS Optics log

Standard library only (with tools/oso_smoke.py beside it). Exit status 0 when nothing failed.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.server
import json
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oso_smoke  # noqa: E402

WINDOWS = sys.platform == "win32"
#: The environment variable both stub models' keys are read from (each runtime has its own value of it).
STANDALONE_KEY_ENV = "COEXIST_STANDALONE_API_KEY"
OSO_KEY_ENV = "OSO_COEXIST_STUB_KEY"
STANDALONE_SKILL = "coexist-standalone-private"
STANDALONE_AGENTS_SKILL = "coexist-standalone-agents"
OSO_SKILL = "coexist-oso-private"
FINAL_TEXT = "TERMINAL: coexistence check complete."
#: How long the control window watches the idle standalone for files it changes by itself.
CONTROL_WINDOW_S = 8.0

PROVIDER_LAYER = """# OS Optics coexistence check ({who}): a loopback stub model, removed with this test folder.
- id: llm-pi-ai
  config:
    providers:
      coexist-stub:
        displayName: Coexistence stub
        api: openai-completions
        baseURL: {base_url}
        apiKeyEnv: {key_env}
        cacheRetention: none
        compat:
          supportsStore: false
          supportsDeveloperRole: false
          maxTokensField: max_tokens
        models:
          - id: coexist-model
            name: Coexistence stub
            contextWindow: 32768
            maxTokens: 4096
            input: [text]
- id: agent-default-model
  config:
    provider: coexist-stub
    model: coexist-model
"""

SKILL_FILE = """---
name: {name}
description: {description}
---

# {name}

A private skill of the coexistence check ({owner}). Marker {marker}.
"""


# ------------------------------------------------------------------------------------------------- files

def tree_snapshot(root: Path) -> dict[str, tuple]:
    """Every entry below ``root`` (``root`` itself not included), keyed by its POSIX relative path: ("dir", mode),
    ("file", sha256, size, mode, mtime_ns) or ("link", target). Links are never followed; an entry that vanishes while
    it is read is left out. Modes are the permission bits (POSIX only: on Windows they say nothing about access)."""
    out: dict[str, tuple] = {}
    if not root.is_dir():
        return out
    for current, dirs, files in os.walk(root, followlinks=False):
        here = Path(current)
        for name in sorted(dirs + files):
            path = here / name
            rel = path.relative_to(root).as_posix()
            try:
                st = path.lstat()
                if stat.S_ISLNK(st.st_mode) or _junction(path):
                    out[rel] = ("link", os.readlink(path))
                elif stat.S_ISDIR(st.st_mode):
                    out[rel] = ("dir", None if WINDOWS else stat.S_IMODE(st.st_mode))
                else:
                    out[rel] = ("file", file_sha256(path), st.st_size, None if WINDOWS else stat.S_IMODE(st.st_mode),
                                st.st_mtime_ns)
            except OSError:
                continue
        # do not descend into links (os.walk lists them in dirs when they point at folders)
        dirs[:] = [d for d in dirs if not (here / d).is_symlink() and not _junction(here / d)]
    return out


def _junction(path: Path) -> bool:
    """A Windows directory junction (Python 3.12+ can tell; os.walk does not descend into one either way)."""
    return WINDOWS and bool(getattr(path, "is_junction", lambda: False)())


def walk_files(top: Path):
    """``top`` if it is a file, else every file below it, never through a link."""
    if top.is_file():
        yield top
        return
    for current, dirs, files in os.walk(top, followlinks=False):
        for name in sorted(files):
            path = Path(current) / name
            if not path.is_symlink():
                yield path


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def diff_snapshots(before: dict[str, tuple], after: dict[str, tuple], ignore=()) -> dict[str, list[str]]:
    """What changed from ``before`` to ``after``: added, removed and changed paths (a change of type, content, size,
    mode or link target), and ``touched`` (only the modification time differs). Paths in ``ignore`` are left out."""
    ignore = set(ignore)
    result: dict[str, list[str]] = {"added": [], "removed": [], "changed": [], "touched": []}
    for rel in sorted(set(before) | set(after)):
        if rel in ignore:
            continue
        old, new = before.get(rel), after.get(rel)
        if old == new:
            continue
        if old is None:
            result["added"].append(rel)
        elif new is None:
            result["removed"].append(rel)
        elif old[0] == new[0] == "file" and old[:4] == new[:4]:
            result["touched"].append(rel)
        else:
            result["changed"].append(rel)
    return result


def changed_paths(diff: dict[str, list[str]]) -> list[str]:
    return sorted(p for paths in diff.values() for p in paths)


def standalone_changes(baseline: dict[str, tuple], after: dict[str, tuple], churn, trees) -> dict[str, dict]:
    """What changed from ``baseline`` to ``after``, in three parts: ``strict`` (in the standalone's ``trees``, not its
    own ``churn``: each one fails the check), ``churn`` (paths the idle standalone changed by itself in the control
    window that changed again: reported, not failed, as OS Optics cannot be told from the standalone there) and
    ``others`` (the rest of the shared home: reported)."""
    churn = set(churn)
    diff = diff_snapshots(baseline, after)
    inside = {k: [p for p in v if any(p == t or p.startswith(t + "/") for t in trees)] for k, v in diff.items()}
    return {"strict": {k: [p for p in v if p not in churn] for k, v in inside.items()},
            "churn": {k: [p for p in v if p in churn] for k, v in diff.items()},
            "others": {k: [p for p in v if p not in inside[k] and p not in churn] for k, v in diff.items()}}


def split_by_prefix(snapshot: dict[str, tuple], prefixes) -> tuple[dict[str, tuple], dict[str, tuple]]:
    """(entries at or below one of ``prefixes``, every other entry)."""
    prefixes = tuple(prefixes)
    inside = {rel: v for rel, v in snapshot.items()
              if any(rel == p or rel.startswith(p + "/") for p in prefixes)}
    return inside, {rel: v for rel, v in snapshot.items() if rel not in inside}


def secret_forms(secret: str) -> list[bytes]:
    """The byte forms a text file may hold ``secret`` in: UTF-8 (and ASCII), UTF-16 LE and BE, JSON-escaped."""
    forms = [secret.encode("utf-8"), secret.encode("utf-16-le"), secret.encode("utf-16-be"),
             json.dumps(secret, ensure_ascii=True)[1:-1].encode("ascii")]
    return list(dict.fromkeys(f for f in forms if f))


def find_secret(paths, secret: str, chunk: int = 1 << 20) -> list[str]:
    """The files among ``paths`` (files, or folders searched through, links not followed) that hold ``secret`` in
    any of secret_forms. Reads in overlapping chunks, so a match across a chunk boundary is found too."""
    forms = secret_forms(secret)
    overlap = max(len(f) for f in forms) - 1
    hits = []
    for top in paths:
        for path in walk_files(Path(top)):
            try:
                with open(path, "rb") as handle:
                    tail = b""
                    while True:
                        block = handle.read(chunk)
                        if not block:
                            break
                        window = tail + block
                        if any(f in window for f in forms):
                            hits.append(str(path))
                            break
                        tail = window[-overlap:] if overlap else b""
            except OSError:
                continue
    return hits


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def answers(port: int) -> int:
    """The HTTP status of GET / on 127.0.0.1:``port`` (0: nothing answers)."""
    status, _, _ = oso_smoke._get(port, "/")
    return status


def process_command_line(pid: int) -> str | None:
    """The command line of process ``pid``, or None where it cannot be read."""
    try:
        if sys.platform.startswith("linux"):
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip() or None
        if WINDOWS:
            # UTF-8 output: the bundle's folder name has Chinese characters
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                                  f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            return out.stdout.strip() or None
        out = subprocess.run(["ps", "-o", "command=", "-p", str(int(pid))], capture_output=True, text=True, timeout=30)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def same_or_below(path: str, folder: Path) -> bool:
    a = os.path.normcase(os.path.abspath(path))
    b = os.path.normcase(os.path.abspath(str(folder)))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def mentions_folder(command_line: str | None, folder: Path) -> bool:
    """Whether a command line names ``folder`` (or a path below it), case-insensitively on Windows."""
    if not command_line:
        return False
    text, name = command_line, str(folder.resolve())
    if WINDOWS:
        text, name = text.lower().replace("/", "\\"), name.lower()
    return name in text


# ------------------------------------------------------------------------------------------------- stub model

class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class RecordingModel:
    """An OpenAI-compatible Chat Completions model (SSE) on 127.0.0.1 that answers every request with one final text
    and records what each request carried: its path, whether it offered tools (an agent turn, not a title), the key
    it was sent (kept here, never reported) and its body text (for the skill catalog and instructions)."""

    def __init__(self, label: str) -> None:
        self.label = label
        self.requests: list[dict] = []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401
                pass

            def do_GET(self):  # noqa: N802
                self._json(200, {"object": "list", "data": [{"id": "coexist-model", "object": "model"}]})

            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("content-length", 0) or 0))
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    body = {}
                auth = self.headers.get("authorization", "")
                owner.requests.append({"path": self.path, "agent": bool(body.get("tools")),
                                       "key": auth[7:] if auth.lower().startswith("bearer ") else auth,
                                       "text": raw.decode("utf-8", "replace")})
                if not self.path.endswith("/chat/completions"):
                    return self._json(404, {"error": {"message": "not served"}})
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.end_headers()
                text = FINAL_TEXT if body.get("tools") else "Coexistence check"
                for delta, finish, usage in (({"role": "assistant", "content": text}, None, None),
                                             ({}, "stop", {"prompt_tokens": 64, "completion_tokens": 8,
                                                           "total_tokens": 72})):
                    doc = {"id": "chatcmpl-coexist", "object": "chat.completion.chunk", "created": 1,
                           "model": body.get("model", "coexist-model"),
                           "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                    if usage:
                        doc["usage"] = usage
                    self.wfile.write(f"data: {json.dumps(doc)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

            def _json(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def mark(self) -> int:
        return len(self.requests)

    def since(self, mark: int) -> list[dict]:
        return self.requests[mark:]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def request_problems(requests: list[dict], *, who: str, key: str, present: dict[str, str],
                     absent: dict[str, str], foreign_keys: dict[str, str]) -> tuple[list[str], dict]:
    """Judge what one runtime sent its stub model. ``present``/``absent``: {what: marker} that its agent requests must
    (must not) hold; ``foreign_keys``: {whose: key} that no request may carry or hold. Evidence never holds a key."""
    agent = [r for r in requests if r["agent"]]
    problems = []
    if not agent:
        problems.append(f"{who}: no agent request reached its stub model ({len(requests)} requests)")
    if any(r["key"] != key for r in requests):
        problems.append(f"{who}: a request did not carry its own key "
                        f"({sum(r['key'] != key for r in requests)} of {len(requests)})")
    for what, marker in present.items():
        if agent and not all(marker in r["text"] for r in agent):
            problems.append(f"{who}: an agent request lacks {what} ({marker})")
    for what, marker in absent.items():
        if any(marker in r["text"] for r in requests):
            problems.append(f"{who}: a request holds {what} ({marker})")
    for whose, value in foreign_keys.items():
        if any(value and (value == r["key"] or value in r["text"]) for r in requests):
            problems.append(f"{who}: a request carries {whose} key")
    evidence = {"requests": len(requests), "agent_requests": len(agent),
                "own_key": bool(requests) and all(r["key"] == key for r in requests),
                "present": {what: bool(agent) and all(m in r["text"] for r in agent) for what, m in present.items()},
                "absent": {what: not any(m in r["text"] for r in requests) for what, m in absent.items()}}
    return problems, evidence


# ------------------------------------------------------------------------------------------------- the check

class Coexist:
    def __init__(self, archive: Path, work: Path, out: Path, npm: str) -> None:
        self.archive, self.work, self.out, self.npm = archive, work, out, npm
        self.results: list[dict] = []
        self.nonce = uuid.uuid4().hex[:12]
        # fake credentials: unique per run, so a hit can only come from this run
        self.standalone_key = f"sk-coexist-standalone-{uuid.uuid4().hex}"
        self.oso_key = f"sk-coexist-oso-{uuid.uuid4().hex}"
        self.markers = {"standalone skill": f"standalone-skill-{self.nonce}",
                        "standalone agents skill": f"standalone-agents-skill-{self.nonce}",
                        "standalone AGENTS.md": f"standalone-instructions-{self.nonce}",
                        "OS Optics skill": f"oso-skill-{self.nonce}"}
        # short names: the OS Optics folders below ``work`` must stay within the Windows root budget
        self.home = work / "home"
        self.prefix = work / "sdsh"
        self.standalone_ws = self.home / "projects" / "standalone-workspace"
        self.oso_outputs = out / "oso-outputs"
        self.standalone_outputs = out / "standalone-outputs"
        for folder in (self.home, self.prefix, self.standalone_ws, self.oso_outputs, self.standalone_outputs):
            folder.mkdir(parents=True, exist_ok=True)
        self.node = shutil.which("node")
        self.standalone_proc: subprocess.Popen | None = None
        self.standalone_port: int | None = None
        self.standalone_log: Path = self.standalone_outputs / "standalone-web.log"
        self.answered: list[dict] = []  # every probe of the standalone while OS Optics worked
        self.bundles: list[Path] = []
        self.smokes: dict[Path, oso_smoke.Smoke] = {}
        self.stub_standalone = RecordingModel("standalone")
        self.stub_oso = RecordingModel("oso")
        self.oso_logs_copied: list[Path] = []

    # ---------------------------------------------------------------------------------------------- plumbing

    def record(self, name: str, status: str, **evidence) -> None:
        self.results.append({"check": name, "status": status, **evidence})
        detail = evidence.get("detail") or evidence.get("error") or ""
        print(f"[coexist] {status:4} {name} {str(detail)[:4000 if status == 'FAIL' else 400]}", flush=True)

    def user_env(self, extra: dict | None = None) -> dict:
        """The one user both installations belong to: the same home (HOME, and on Windows USERPROFILE, APPDATA and
        LOCALAPPDATA, where npm, pnpm and a Node program keep their per-user files) and the standalone's ``dsh`` on
        PATH, as a global npm install leaves it. No DSH_* variable (the standalone uses its defaults: ~/.dsh)."""
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DSH_", "NPM_CONFIG_", "PNPM_"))}
        env["HOME"] = str(self.home)
        env["OPENSCI_CATALOG_CHECK_INTERVAL"] = "0"  # scripted cases use the bundle's seed
        if WINDOWS:
            env["USERPROFILE"] = str(self.home)
            env["APPDATA"] = str(self.home / "AppData" / "Roaming")
            env["LOCALAPPDATA"] = str(self.home / "AppData" / "Local")
            for name in ("APPDATA", "LOCALAPPDATA"):
                Path(env[name]).mkdir(parents=True, exist_ok=True)
        path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
        env[path_key] = os.pathsep.join([str(self.standalone_bin_dir()), env.get(path_key, "")])
        env["NO_PROXY"] = ",".join(filter(None, [env.get("NO_PROXY"), "127.0.0.1", "localhost"]))
        env.update(extra or {})
        return env

    def standalone_bin_dir(self) -> Path:
        return self.prefix if WINDOWS else self.prefix / "bin"

    def standalone_package(self) -> Path:
        base = self.prefix / "node_modules" if WINDOWS else self.prefix / "lib" / "node_modules"
        return base.joinpath(*self.dsh_npm.split("/"))

    def standalone_cli(self) -> list[str]:
        pkg = json.loads((self.standalone_package() / "package.json").read_text(encoding="utf-8"))
        binary = pkg["bin"]["dsh"] if isinstance(pkg.get("bin"), dict) else pkg["bin"]
        return [self.node or "node", str(self.standalone_package() / binary)]

    def run(self, argv: list, *, env: dict, cwd: Path, timeout: float, log: Path) -> subprocess.CompletedProcess:
        argv = [str(a) for a in argv]
        try:
            done = subprocess.run(oso_smoke.Smoke.command(argv), env=env, cwd=str(cwd), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=timeout,
                                  stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            done = subprocess.CompletedProcess(argv, 124, _text(exc.stdout), _text(exc.stderr) + "\n[timed out]")
        log.write_text(f"$ {argv}\nexit {done.returncode}\n--- stdout\n{done.stdout}\n--- stderr\n{done.stderr}",
                       encoding="utf-8")
        return done

    def probe_standalone(self, when: str) -> int:
        status = answers(self.standalone_port) if self.standalone_port else 0
        alive = self.standalone_proc is not None and self.standalone_proc.poll() is None
        self.answered.append({"when": when, "status": status, "alive": alive})
        return status

    # ---------------------------------------------------------------------------------------------- standalone

    def install_standalone(self) -> bool:
        bundle_lock = archive_lock(self.archive)
        self.dsh_npm = bundle_lock["dsh"]["npm"]
        self.dsh_version = bundle_lock["dsh"]["version"]
        npm = shutil.which(self.npm) or self.npm
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("NPM_CONFIG_PREFIX",))}
        done = self.run([npm, "install", "--global", "--prefix", self.prefix, "--no-audit", "--no-fund",
                         f"{self.dsh_npm}@{self.dsh_version}"], env=env, cwd=self.work, timeout=1500,
                        log=self.standalone_outputs / "npm-install.log")
        problems = []
        if done.returncode != 0:
            problems.append(f"npm install exited {done.returncode}: {(done.stdout + done.stderr)[-2000:]}")
        version = None
        if not problems:
            try:
                installed = json.loads((self.standalone_package() / "package.json").read_text(encoding="utf-8"))
                version = installed.get("version")
            except (OSError, ValueError) as exc:
                problems.append(f"no installed package.json: {exc}")
        if version is not None and version != self.dsh_version:
            problems.append(f"npm installed {self.dsh_npm} {version}, the lock pins {self.dsh_version}")
        reported = None
        if not problems:
            out = self.run([*self.standalone_cli(), "--version"], env=self.user_env(), cwd=self.standalone_ws,
                           timeout=120, log=self.standalone_outputs / "dsh-version.log")
            reported = (out.stdout or out.stderr).strip()
            if out.returncode != 0 or not oso_smoke.exact_version_in(self.dsh_version, reported):
                problems.append(f"dsh --version exited {out.returncode}: {reported[-300:]!r}")
        self.record("standalone-install", "FAIL" if problems else "PASS", detail=problems or {
            "package": self.dsh_npm, "version": version, "reported": reported[-200:] if reported else None,
            "node": self.node, "prefix": str(self.prefix)})
        return not problems

    def configure_standalone(self) -> None:
        """The user's own DSH settings: models (the home-level layer ~/.dsh/cordis.patch.yml, for every profile), a
        key (.env for the headless profile, the credentials file for the web profile), two private skills and global
        instructions (AGENTS.md)."""
        dsh, agents = self.home / ".dsh", self.home / ".agents"
        # the home-level user layer, which DSH applies to every profile (above each profile's own layer): an OS
        # Optics runtime that read it would send its requests to the standalone's model with the standalone's key
        dsh.mkdir(parents=True, exist_ok=True)
        (dsh / "cordis.patch.yml").write_text(PROVIDER_LAYER.format(
            who="standalone DSH", base_url=self.stub_standalone.base_url, key_env=STANDALONE_KEY_ENV),
            encoding="utf-8")
        (dsh / ".env").write_text(f"{STANDALONE_KEY_ENV}={self.standalone_key}\n", encoding="utf-8")
        (dsh / ".credentials.yaml").write_text(f"version: 1\nrefs:\n  {STANDALONE_KEY_ENV}: {self.standalone_key}\n",
                                               encoding="utf-8")
        if not WINDOWS:
            for name in (".env", ".credentials.yaml"):
                os.chmod(dsh / name, 0o600)
        for root, name, marker in ((dsh, STANDALONE_SKILL, self.markers["standalone skill"]),
                                   (agents, STANDALONE_AGENTS_SKILL, self.markers["standalone agents skill"])):
            skill = root / "skills" / name / "SKILL.md"
            skill.parent.mkdir(parents=True, exist_ok=True)
            skill.write_text(SKILL_FILE.format(name=name, owner="standalone DSH", marker=marker,
                                               description=f"Standalone DSH private skill {marker}."),
                             encoding="utf-8")
        (dsh / "AGENTS.md").write_text(f"# Global instructions of the standalone DSH\n\nMarker "
                                       f"{self.markers['standalone AGENTS.md']}.\n", encoding="utf-8")

    def start_standalone(self) -> bool:
        self.standalone_port = free_port()
        argv = [*self.standalone_cli(), "--profile", "web", "--no-open", "--host", "127.0.0.1",
                "--port", str(self.standalone_port)]
        handle = open(self.standalone_log, "w", encoding="utf-8", errors="replace")  # noqa: SIM115 - kept open
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
        self.standalone_proc = subprocess.Popen(argv, env=self.user_env(), cwd=str(self.standalone_ws),
                                                stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                                **kwargs)
        self._standalone_handle = handle
        url, deadline = None, time.monotonic() + 300
        while time.monotonic() < deadline and self.standalone_proc.poll() is None:
            found = re.search(r"dsh web: (http://\S+)", self.standalone_log.read_text("utf-8", "replace"))
            if found:
                url = found.group(1)
                break
            time.sleep(0.5)
        problems = []
        if url is None:
            problems.append(f"the standalone web profile did not start (exit {self.standalone_proc.poll()}): "
                            f"{self.standalone_log.read_text('utf-8', 'replace')[-2500:]}")
        elif not url.startswith(f"http://127.0.0.1:{self.standalone_port}/"):
            problems.append(f"the standalone serves {url.split('?', 1)[0]}, not port {self.standalone_port}")
        status = self.probe_standalone("started") if url else 0
        if url and not 0 < status < 500:
            problems.append(f"the standalone web server answers GET / with {status}")
        self.record("standalone-running", "FAIL" if problems else "PASS", detail=problems or {
            "port": self.standalone_port, "status": status, "pid": self.standalone_proc.pid})
        return not problems

    def stop_standalone(self) -> None:
        proc = self.standalone_proc
        if proc is None or proc.poll() is not None:
            return
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            oso_smoke.stop_process_group(proc, grace=10)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(30)
        self._standalone_handle.close()

    def standalone_task(self, name: str) -> tuple[list[str], dict]:
        mark = self.stub_standalone.mark()
        done = self.run([*self.standalone_cli(), "--profile", "headless", "--json",
                         "Say that the coexistence check is complete."], env=self.user_env(),
                        cwd=self.standalone_ws, timeout=600, log=self.standalone_outputs / f"{name}.log")
        problems, evidence = request_problems(
            self.stub_standalone.since(mark), who="standalone", key=self.standalone_key,
            present={k: self.markers[k] for k in ("standalone skill", "standalone agents skill",
                                                  "standalone AGENTS.md")} | {"its skill name": STANDALONE_SKILL},
            absent={"OS Optics' private skill": self.markers["OS Optics skill"], "OS Optics' skill name": OSO_SKILL,
                    "OS Optics' official skill": "optical-design"},
            foreign_keys={"OS Optics'": self.oso_key})
        if done.returncode != 0:
            problems.append(f"the standalone task exited {done.returncode}: {(done.stdout + done.stderr)[-1500:]}")
        evidence["exit"] = done.returncode
        return problems, evidence

    # ---------------------------------------------------------------------------------------------- OS Optics

    def unpack(self, name: str) -> Path:
        root = oso_smoke.unpack(self.archive, self.work / name)
        self.bundles.append(root)
        smoke = oso_smoke.Smoke(root, "off")
        self.smokes[root] = smoke
        return root

    def oso_env(self, root: Path, extra: dict | None = None) -> dict:
        env = self.user_env({"OSO_LANG": "en", "OSO_NO_PAUSE": "1"})
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        env.update(extra or {})
        return env

    def configure_oso(self, root: Path) -> None:
        """OS Optics' own models settings (headless profile), its own key and a private skill of its user."""
        data = root / "data"
        layer = data / "dsh" / "profiles" / "headless" / "cordis.patch.yml"
        layer.parent.mkdir(parents=True, exist_ok=True)
        layer.write_text(PROVIDER_LAYER.format(who="OS Optics", base_url=self.stub_oso.base_url, key_env=OSO_KEY_ENV),
                         encoding="utf-8")
        dotenv = data / "dsh" / ".env"
        previous = dotenv.read_text(encoding="utf-8") if dotenv.is_file() else ""
        dotenv.write_text(previous + f"{OSO_KEY_ENV}={self.oso_key}\n", encoding="utf-8")
        skill = data / "dsh" / "skills" / OSO_SKILL / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(SKILL_FILE.format(name=OSO_SKILL, owner="OS Optics", marker=self.markers["OS Optics skill"],
                                           description=f"OS Optics private skill {self.markers['OS Optics skill']}."),
                         encoding="utf-8")

    def oso_start(self, root: Path, name: str) -> tuple[list[str], dict]:
        """A running start (no --exit-after-ready) while the standalone runs, checked from outside, then stopped."""
        smoke = self.smokes[root]
        workspace = self.work / f"{name} workspace"
        workspace.mkdir(exist_ok=True)
        lock_file = root / "data" / "oso" / "run" / "launcher.json"
        with contextlib.suppress(FileNotFoundError):
            lock_file.unlink()
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
        log = self.oso_outputs / f"{name}.log"
        handle = open(log, "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        proc = subprocess.Popen(smoke.command(smoke.launch("--workspace", str(workspace), "--no-browser")),
                                env=self.oso_env(root), cwd=str(self.work), stdin=subprocess.DEVNULL, stdout=handle,
                                stderr=subprocess.STDOUT, creationflags=flags)
        problems: list[str] = []
        evidence: dict = {}
        try:
            ready, deadline = None, time.monotonic() + 600
            while time.monotonic() < deadline and proc.poll() is None:
                with contextlib.suppress(OSError, ValueError):
                    doc = json.loads(lock_file.read_text(encoding="utf-8"))
                    if Path(doc.get("workspace", "")).resolve() == workspace.resolve():
                        ready = doc
                        break
                time.sleep(0.5)
            if ready is None:
                problems.append(f"OS Optics did not start (exit {proc.poll()}): "
                                f"{log.read_text('utf-8', 'replace')[-2000:]}")
            else:
                port = int(ready["origin"].rsplit(":", 1)[1])
                viewer = ready.get("viewer") or {}
                ports = {"standalone": self.standalone_port, "workbench": port, "viewer": viewer.get("port")}
                if port == self.standalone_port:
                    problems.append(f"OS Optics' workbench took the standalone's port {port}")
                if viewer.get("port") == self.standalone_port:
                    problems.append(f"OS Optics' Viewer took the standalone's port {viewer.get('port')}")
                both = {"oso": answers(port), "standalone": self.probe_standalone(f"{name}: running")}
                if not all(0 < s < 500 for s in both.values()):
                    problems.append(f"not both answer at the same time: {both}")
                cmdline = process_command_line(int(ready.get("workbench_pid") or 0))
                if cmdline is None:
                    problems.append("the OS Optics runtime's command line cannot be read")
                elif not mentions_folder(cmdline, root) or mentions_folder(cmdline, self.prefix):
                    problems.append(f"the OS Optics runtime is not the bundle's own: {cmdline[:600]}")
                evidence = {"ports": ports, "answers": both, "viewer_on": not viewer.get("disabled"),
                            "runtime_is_bundled": bool(cmdline) and mentions_folder(cmdline, root),
                            "version": ready.get("version")}
        finally:
            stopped = smoke._stop_launcher(proc)
            handle.close()
        if not stopped:
            problems.append("OS Optics did not stop within 60 s of its stop signal")
        after = self.probe_standalone(f"{name}: after the stop")
        if not 0 < after < 500:
            problems.append(f"the standalone stopped answering after OS Optics stopped ({after})")
        return problems, evidence

    def oso_task(self, root: Path) -> tuple[list[str], dict]:
        smoke = self.smokes[root]
        workspace = self.work / "oso task workspace"
        workspace.mkdir(exist_ok=True)
        mark = self.stub_oso.mark()
        done = self.run(smoke.launch("--workspace", workspace, "--headless", "--json",
                                     "Say that the coexistence check is complete."),
                        env=self.oso_env(root), cwd=self.work, timeout=600, log=self.oso_outputs / "oso-task.log")
        problems, evidence = request_problems(
            self.stub_oso.since(mark), who="OS Optics", key=self.oso_key,
            present={"its private skill": self.markers["OS Optics skill"], "its skill name": OSO_SKILL,
                     "its official skill": smoke.lock.get("skill", {}).get("name", "optical-design")},
            absent={k: self.markers[k] for k in ("standalone skill", "standalone agents skill",
                                                 "standalone AGENTS.md")}
            | {"the standalone's skill name": STANDALONE_SKILL, "the standalone agents skill name":
               STANDALONE_AGENTS_SKILL},
            foreign_keys={"the standalone's": self.standalone_key})
        if done.returncode != 0:
            problems.append(f"the OS Optics task exited {done.returncode}: {(done.stdout + done.stderr)[-1500:]}")
        evidence["exit"] = done.returncode
        self.probe_standalone("after the OS Optics task")
        return problems, evidence

    def oso_import(self, old: Path, new: Path) -> tuple[list[str], dict]:
        smoke = self.smokes[new]
        done = self.run(smoke.launch("--import-data", old), env=self.oso_env(new), cwd=self.work, timeout=900,
                        log=self.oso_outputs / "oso-import.log")
        problems = []
        if done.returncode != 0:
            problems.append(f"--import-data exited {done.returncode}: {(done.stdout + done.stderr)[-2000:]}")
        imported = new / "data" / "dsh" / "skills" / OSO_SKILL / "SKILL.md"
        if not imported.is_file() or self.markers["OS Optics skill"] not in imported.read_text("utf-8", "replace"):
            problems.append(f"the imported data folder lacks the user's private skill ({OSO_SKILL})")
        for marker in ("standalone skill", "standalone agents skill", "standalone AGENTS.md"):
            hits = find_secret([new / "data"], self.markers[marker])
            if hits:
                problems.append(f"the imported data folder holds the {marker}: {hits[:3]}")
        reports = sorted((new / "data" / "oso" / "i").glob("*/report.json"))
        start, started = self.oso_start(new, "oso-after-import")
        problems += [f"after the import: {p}" for p in start]
        return problems, {"exit": done.returncode, "reports": [str(r.relative_to(new)) for r in reports],
                          "start": started}

    def oso_workspaces(self) -> list[Path]:
        """The workspaces OS Optics worked in (oso_start, oso_task): ``<work>/<name> workspace``."""
        return sorted(p for p in self.work.iterdir() if p.is_dir() and p.name.endswith(" workspace"))

    def keep_oso_logs(self, root: Path, label: str) -> None:
        """Copy the OS Optics folder's logs and import reports into the evidence before the folder is removed."""
        dest = self.oso_outputs / f"{label}-data"
        for rel in ("oso/logs", "oso/i"):
            src = root / "data" / Path(rel)
            if src.is_dir():
                shutil.copytree(src, dest / rel, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("s", "c", "r"))  # staging and conflict copies: data
        self.oso_logs_copied.append(dest)

    # ---------------------------------------------------------------------------------------------- the run

    def snapshot(self) -> dict[str, tuple]:
        """The standalone's files: the shared home (``home/...``) and its install prefix (``install/...``)."""
        out = {f"home/{rel}": v for rel, v in tree_snapshot(self.home).items()}
        out.update({f"install/{rel}": v for rel, v in tree_snapshot(self.prefix).items()})
        return out

    STANDALONE_TREES = ("home/.dsh", "home/.agents", "install")

    def main(self) -> None:
        if not self.install_standalone():
            return
        self.configure_standalone()
        if not self.start_standalone():
            return
        problems, evidence = self.standalone_task("standalone-task-1")
        self.record("standalone-own", "FAIL" if problems else "PASS", detail=problems or evidence)
        # from here until its second task nothing may call the standalone's model (OS Optics least of all)
        between = self.stub_standalone.mark()
        # a control window: what the running standalone changes by itself while it is probed now and then
        time.sleep(3)
        before = self.snapshot()
        for _ in range(3):
            time.sleep(CONTROL_WINDOW_S / 3)
            self.probe_standalone("control window")
        baseline = self.snapshot()
        churn = set(changed_paths(diff_snapshots(before, baseline)))
        print(f"[coexist] the idle standalone changed {len(churn)} of its files by itself: {sorted(churn)[:20]}",
              flush=True)

        # OS Optics is installed (unpacked), started, restarted and given a task while the standalone runs
        a = self.unpack("a")
        print(f"[coexist] OS Optics at {a}", flush=True)
        for name in ("oso-start", "oso-restart"):
            problems, evidence = self.oso_start(a, name)
            self.record(name, "FAIL" if problems else "PASS", detail=problems or evidence)
        self.configure_oso(a)
        problems, evidence = self.oso_task(a)
        self.record("oso-own", "FAIL" if problems else "PASS", detail=problems or evidence)
        b = self.unpack("b")
        problems, evidence = self.oso_import(a, b)
        self.record("oso-import", "FAIL" if problems else "PASS", detail=problems or evidence)

        # what OS Optics wrote, before it goes: the standalone's key must be in none of it (its data folders, its
        # outputs and the workspaces it worked in)
        leak_scope = [a / "data", b / "data", self.oso_outputs, *self.oso_workspaces()]
        self.keep_oso_logs(a, "a")
        self.keep_oso_logs(b, "b")
        data_hits = find_secret(leak_scope, self.standalone_key)
        problems = []
        for root in (a, b):
            if sys.version_info >= (3, 12):
                shutil.rmtree(root.parent.parent, onexc=_writable_again)
            else:
                shutil.rmtree(root.parent.parent, onerror=_writable_again)
            if root.exists():
                problems.append(f"{root} is still there")
        self.probe_standalone("after the removal")
        self.record("oso-remove", "FAIL" if problems else "PASS", detail=problems or {"removed": len(self.bundles)})

        after = self.snapshot()
        parts = standalone_changes(baseline, after, churn, self.STANDALONE_TREES)
        strict, churned, others = parts["strict"], parts["churn"], parts["others"]
        since_install = diff_snapshots(before, after)
        changed = changed_paths(strict)
        self.record("standalone-unchanged", "FAIL" if changed else "PASS",
                    detail={k: v[:40] for k, v in strict.items() if v} if changed else {
                        "files": sum(1 for rel in after if any(rel == t or rel.startswith(t + "/")
                                                                for t in self.STANDALONE_TREES)),
                        "own_churn": sorted(churn)[:40]},
                    own_churn=sorted(churn)[:200], other_home_changes={k: v[:40] for k, v in others.items() if v},
                    own_churn_changed_again={k: v[:200] for k, v in churned.items() if v},
                    changed_since_control_window_start=len(changed_paths(since_install)))
        if any(churned.values()):
            print(f"[coexist] NOTE files the idle standalone changes by itself changed again while OS Optics ran "
                  f"(not failed): {churned}", flush=True)
        if any(others.values()):
            print(f"[coexist] NOTE other files of the shared home changed: {others}", flush=True)

        problems = [f"the standalone did not answer {p['when']} (status {p['status']}, alive {p['alive']})"
                    for p in self.answered if not (0 < p["status"] < 500 and p["alive"])]
        stray = len(self.stub_standalone.since(between))
        if stray:
            problems.append(f"the standalone's model got {stray} requests between its two tasks, while OS Optics ran")
        task, evidence = self.standalone_task("standalone-task-2")
        evidence["requests_between_tasks"] = stray
        problems += [f"after OS Optics: {p}" for p in task]
        self.record("standalone-usable", "FAIL" if problems else "PASS",
                    detail=problems or {"probes": len(self.answered), "task": evidence})

        # OS Optics' logs and command outputs, and its data folders while they existed
        log_hits = find_secret([self.oso_outputs], self.oso_key)
        log_hits = [h for h in log_hits if not h.endswith(".env")]
        problems = [f"the standalone's key is in {h}" for h in data_hits]
        problems += [f"OS Optics' own stub key is in its log or output {h}" for h in log_hits]
        self.record("no-credential-leak", "FAIL" if problems else "PASS",
                    detail=problems or {"searched": [str(p) for p in leak_scope]})

    def close(self) -> None:
        self.stop_standalone()
        for stub in (self.stub_standalone, self.stub_oso):
            with contextlib.suppress(Exception):
                stub.close()


def archive_lock(archive: Path) -> dict:
    """The versions.lock.json of a bundle archive (its top folder's), read without unpacking it."""
    import tarfile  # noqa: PLC0415
    import zipfile  # noqa: PLC0415
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            name = next(n for n in zf.namelist() if re.fullmatch(r"[^/]+/versions\.lock\.json", n))
            return json.loads(zf.read(name).decode("utf-8"))
    with tarfile.open(archive) as tf:
        member = next(m for m in tf if re.fullmatch(r"(\./)?[^/]+/versions\.lock\.json", m.name))
        return json.loads(tf.extractfile(member).read().decode("utf-8"))


def _text(value) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


def _writable_again(function, path, excinfo) -> None:
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        function(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_coexist", description=__doc__.split("\n")[0])
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--work", type=Path, help="where to work (default: a new temporary folder)")
    parser.add_argument("--out", type=Path, default=Path("coexist-evidence"),
                        help="the evidence folder: command outputs, OS Optics' logs and the report")
    parser.add_argument("--report", type=Path, help="write the results as JSON (default: <out>/coexist.json)")
    parser.add_argument("--npm", default="npm", help="the npm that installs the standalone DSH")
    args = parser.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="c-", dir=args.work))  # short: the Windows root budget
    args.out.mkdir(parents=True, exist_ok=True)
    check = Coexist(args.archive.resolve(), work, args.out.resolve(), args.npm)
    try:
        check.main()
    except Exception as exc:  # noqa: BLE001 - the report must still be written
        import traceback  # noqa: PLC0415
        check.record("run", "FAIL", error=f"{type(exc).__name__}: {exc}", trace=traceback.format_exc()[-3000:])
    finally:
        check.close()
    report = {"bundle": check.bundles[0].name if check.bundles else None,
              "target": check.smokes[check.bundles[0]].info.get("target") if check.bundles else None,
              "host": {"platform": sys.platform, "machine": platform.machine(), "release": platform.release()},
              "network_disabled": False, "dsh": {"npm": getattr(check, "dsh_npm", None),
                                                 "version": getattr(check, "dsh_version", None)},
              "results": check.results}
    text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    leaked = any(form in text.encode("utf-8") for key in (check.standalone_key, check.oso_key)
                 for form in secret_forms(key))
    if leaked:  # a bug of this check: say so instead of publishing the key
        report["results"] = [r if not any(k in json.dumps(r) for k in (check.standalone_key, check.oso_key)) else
                             {"check": r["check"], "status": "FAIL", "detail": "redacted: it held a test key"}
                             for r in check.results]
        report["results"].append({"check": "report", "status": "FAIL", "detail": "the report held a test key"})
        text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    target = args.report or (args.out / "coexist.json")
    target.write_text(text, encoding="utf-8")
    failed = [r["check"] for r in report["results"] if r["status"] == "FAIL"]
    print(f"[coexist] {'FAILED: ' + ', '.join(failed) if failed else 'all checks passed'}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
