"""Upgrade check of a built OS Optics distribution from a published release (os-optics-agent#15, #1 VM 6).

    python tools/oso_upgrade.py --archive OSO-...tar.gz|zip (--old-archive FILE --old-sums SHA256SUMS | --old-release
        TAG [--repo OWNER/NAME]) [--work DIR] [--out DIR] [--report FILE]

#15 release acceptance 3: upgrade from an older sample to this version, with the default data folder and with
``OSO_DATA_DIR``; after a restart a skill the user made is loaded and called, the existing conversation and design tree
are back, the new official skill and the workbench work; a repeated import, a conflict and an import that stopped
halfway recover. The older sample is a published release's portable archive of the same platform (``--old-release``
downloads it from the GitHub release and checks it against that release's SHA256SUMS; ``--old-archive`` takes a file).

In each of two scenarios the older version is started, given the user's own data (a skill with a script in
``dsh/skills``, a skill in ``agents/skills``, global instructions in ``dsh/AGENTS.md``, the Models settings of the
``web`` profile and a headless profile, a fake key in ``.env`` and in the keys file, a design tree made with the
bundled Kit (``os-optics-kit node commit``) and a conversation from a headless task against a loopback stub model),
then the new version imports it (``--import-data``) and starts:

  default   the older OS Optics folder's own ``data`` into the new folder's ``data``
  data-dir  an older ``OSO_DATA_DIR`` into a new, separate ``OSO_DATA_DIR`` that the new version has already used once
            (both folder names hold spaces and Chinese characters); the first import is stopped halfway (its process
            tree killed once it is staging files), and the new folder has its own copy of one of the user's skills,
            with other content (a conflict)

Checks, each PASS or FAIL with its evidence (the smoke report's format), per scenario ``<s>``:

  old-release        the older archive's SHA-256 is the one its release's SHA256SUMS lists (and this lock's
                     product.published, where it names the same file; with ``--old-release published`` the lock must
                     name it)
  <s>-old            the older version started, took the user's data, ran the headless task with its own key, skills
                     and instructions, and its Kit recorded a design-tree node
  <s>-interrupted    (data-dir) the import stopped halfway left the user's files where they were; the next import
                     finished
  <s>-import         --import-data exited 0 and put every file of the user's in place, unchanged: skills, the
                     skill's script, instructions, Models settings, the key in .env, the keys file's entry (merged by
                     name, same value), the conversation's files, the design tree; the older official skill copy and
                     the older runtime were not imported
  <s>-conflict       (data-dir) the new folder's own differing copy stayed, the older one is in oso/i/<n>/c/ and the
                     report names it
  <s>-import-again   a second import of the same folder exits 0, copies nothing and changes no file of the user's
  <s>-restart        the new version starts (a running start): its workbench answers, it is this bundle's version,
                     and the older conversation is continued in the new workspace
  <s>-skills         a headless task of the new version: its model got the user's key, both user skills and the
                     instructions, and calling the ``skill`` tool loaded the user's skill (its body) and the new
                     official skill (its body, from the new folder's app/skills, whose digest is this lock's)
  <s>-session        the continued conversation resumes (``--headless --session-id``): the model gets the older task
  <s>-design-tree    the new version's Kit lists the older node (``node log``) and shows it (``node show``)
  no-credential-leak the fake keys are in no OS Optics log, command output or import report, nor in this report

Standard library only (with tools/oso_smoke.py and tools/oso_coexist.py beside it). Exit status 0 when nothing
failed.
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
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oso_coexist  # noqa: E402
import oso_smoke  # noqa: E402

WINDOWS = sys.platform == "win32"
KEY_ENV = "OSO_UPGRADE_STUB_KEY"
SAVED_KEY_REF = "OSO_UPGRADE_SAVED_KEY"
USER_SKILL = "oso-upgrade-mine"
AGENTS_SKILL = "oso-upgrade-agents"
CONFLICT_SKILL = "oso-upgrade-conflict"
OFFICIAL_SKILL = "optical-design"
FINAL_TEXT = "TERMINAL: upgrade check complete."
#: How many attachment files the older folder gets, so that an import takes long enough to be stopped halfway.
FILLER_FILES = 1500
API = "https://api.github.com"
REPO = Path(__file__).resolve().parents[1]

SKILL_FILE = """---
name: {name}
description: {description}
---

# {name}

A skill of the upgrade check's user. Body marker {marker}. Run tool.py for the marker of its script.
"""


# ------------------------------------------------------------------------------------------------- the older release

def download(url: str, dest: Path, token: str | None, accept: str) -> None:
    headers = {"Accept": accept, "User-Agent": "os-optics-agent-upgrade-check"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    last: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=600) as response, \
                    open(dest, "wb") as handle:
                shutil.copyfileobj(response, handle, 1 << 20)
            return
        except OSError as exc:  # urllib.error.URLError is an OSError
            last = exc
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"could not download {url.split('?', 1)[0]}: {last}")


def fetch_release(repo: str, tag: str, target: str, dest: Path) -> tuple[Path, Path]:
    """The portable archive of ``target`` of the release ``tag`` and its SHA256SUMS, downloaded into ``dest``."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    meta = dest / "release.json"
    download(f"{API}/repos/{repo}/releases/tags/{tag}", meta, token, "application/vnd.github+json")
    release = json.loads(meta.read_text(encoding="utf-8"))
    if release.get("draft") or not release.get("published_at"):
        raise RuntimeError(f"{tag} is not a published release")
    assets = {a["name"]: a for a in release.get("assets", [])}
    names = [n for n in assets if re.fullmatch(rf"OSO-[^/]+-{re.escape(target)}\.(?:tar\.gz|zip)", n)]
    if len(names) != 1 or "SHA256SUMS" not in assets:
        raise RuntimeError(f"{tag} has no single portable archive of {target} with SHA256SUMS: {sorted(assets)}")
    paths = []
    for name in (names[0], "SHA256SUMS"):
        path = dest / name
        download(f"{API}/repos/{repo}/releases/assets/{assets[name]['id']}", path, token, "application/octet-stream")
        paths.append(path)
    return paths[0], paths[1]


def sums_entry(sums: Path, name: str) -> str | None:
    for line in sums.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    return None


def tree_digest(root: Path) -> str:
    """The skill digest of versions.lock.json (skill.history_sha256): SHA-256 of the sorted lines
    '<sha256>  <relative path>' of the folder's files (launcher tree_listing; links are not expected here)."""
    lines = sorted((p.relative_to(root).as_posix(), oso_coexist.file_sha256(p))
                   for p in oso_coexist.walk_files(root))
    return hashlib.sha256("".join(f"{d}  {rel}\n" for rel, d in lines).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------- stub model

class ScriptedModel:
    """An OpenAI-compatible Chat Completions model (SSE) on 127.0.0.1. A task whose text holds
    ``[oso-upgrade-skills:a,b]`` gets one ``skill`` tool call per name, in order, then the final text; any other task
    gets the final text at once. Each request is recorded: whether it offered tools, the key it carried (kept here,
    never reported), its body text and the text of its tool results."""

    TAG = re.compile(r"\[oso-upgrade-skills:([\w,.-]+)\]")

    def __init__(self) -> None:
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
                messages = body.get("messages") or []
                results = [content_text(m.get("content")) for m in messages if m.get("role") == "tool"]
                owner.requests.append({"agent": bool(body.get("tools")), "results": results,
                                       "key": auth[7:] if auth.lower().startswith("bearer ") else auth,
                                       "text": raw.decode("utf-8", "replace")})
                if not self.path.endswith("/chat/completions"):
                    return self._json(404, {"error": {"message": "not served"}})
                call = None
                if body.get("tools"):
                    # the newest task (a user message; the runtime adds its reminders as user messages after it)
                    tasks = [(i, owner.TAG.search(json.dumps(m.get("content"), ensure_ascii=False)))
                             for i, m in enumerate(messages) if m.get("role") == "user"]
                    tagged = [(i, t) for i, t in tasks if t]
                    task_at, tag = tagged[-1] if tagged else (len(messages), None)
                    names = tag.group(1).split(",") if tag else []
                    # one tool result per call made for this task
                    done = sum(1 for m in messages[task_at + 1:] if m.get("role") == "tool")
                    if done < len(names):
                        call = {"id": f"call_upgrade_{done}", "name": "skill",
                                "arguments": json.dumps({"name": names[done]})}
                self._stream(body, FINAL_TEXT if body.get("tools") else "Upgrade check", call)

            def _json(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, body, text, call):
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.end_headers()

                def chunk(delta, finish=None, usage=None):
                    doc = {"id": "chatcmpl-upgrade", "object": "chat.completion.chunk", "created": 1,
                           "model": body.get("model", "coexist-model"),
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

        self.server = oso_coexist._Server(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def mark(self) -> int:
        return len(self.requests)

    def since(self, mark: int) -> list[dict]:
        return self.requests[mark:]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ------------------------------------------------------------------------------------------------- the check

class Scenario:
    """One upgrade: the older folder's data (``old_data``) into the new one's (``new_data``)."""

    def __init__(self, check: "Upgrade", name: str, old_root: Path, new_root: Path, old_data_dir: Path | None,
                 new_data_dir: Path | None) -> None:
        self.check, self.name = check, name
        self.old_root, self.new_root = old_root, new_root
        self.old_env_dir, self.new_env_dir = old_data_dir, new_data_dir
        self.old_data = old_data_dir or old_root / "data"
        self.new_data = new_data_dir or new_root / "data"
        self.old, self.new = oso_smoke.Smoke(old_root, "off"), oso_smoke.Smoke(new_root, "off")
        nonce = uuid.uuid4().hex[:12]
        self.key = f"sk-upgrade-{name}-{uuid.uuid4().hex}"
        self.saved_key = f"sk-upgrade-saved-{name}-{uuid.uuid4().hex}"
        self.markers = {"skill description": f"upgrade-skill-{nonce}", "skill body": f"upgrade-body-{nonce}",
                        "skill script": f"upgrade-script-{nonce}", "agents skill": f"upgrade-agents-{nonce}",
                        "instructions": f"upgrade-instructions-{nonce}", "conversation": f"upgrade-task-{nonce}",
                        "conflict": f"upgrade-conflict-old-{nonce}", "conflict here": f"upgrade-conflict-new-{nonce}"}
        self.model = ScriptedModel()
        self.node_id: str | None = None
        self.old_sessions: set[str] = set()
        self.user_files: dict[str, str] = {}  # rel path in the data folder -> sha256, as the user left them

    # ---------------------------------------------------------------------------------------------- plumbing

    def env(self, which: str, extra: dict | None = None) -> dict:
        env = self.check.user_env({"OSO_LANG": "en", "OSO_NO_PAUSE": "1", "OPENSCI_CATALOG_CHECK_INTERVAL": "0"})
        folder = self.old_env_dir if which == "old" else self.new_env_dir
        if folder is not None:
            env["OSO_DATA_DIR"] = str(folder)
        env.update(extra or {})
        return env

    def run(self, which: str, args: list, log: str, timeout: float = 900) -> subprocess.CompletedProcess:
        smoke = self.old if which == "old" else self.new
        return self.check.run(smoke.launch(*args), env=self.env(which), cwd=self.check.work, timeout=timeout,
                              log=self.check.outputs / f"{self.name}-{log}.log")

    def record(self, check: str, problems: list[str], evidence: dict) -> None:
        self.check.record(f"{self.name}-{check}", "FAIL" if problems else "PASS", detail=problems or evidence)

    def kit(self, which: str, args: list, log: str) -> subprocess.CompletedProcess:
        root = self.old_root if which == "old" else self.new_root
        return self.check.run(kit_command(root) + [str(a) for a in args],
                              env=self.env(which, {"MPLCONFIGDIR": str(self.check.work / "mpl")}),
                              cwd=self.check.work, timeout=600, log=self.check.outputs / f"{self.name}-{log}.log")

    # ---------------------------------------------------------------------------------------------- the older version

    def provider(self) -> str:
        return oso_coexist.PROVIDER_LAYER.format(who="OS Optics upgrade check", base_url=self.model.base_url,
                                                 key_env=KEY_ENV)

    def write_user_data(self) -> None:
        """What a user of the older version made: skills (one with a script), instructions, Models settings, keys."""
        data, m = self.old_data, self.markers
        skill = data / "dsh" / "skills" / USER_SKILL
        skill.mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text(SKILL_FILE.format(name=USER_SKILL, marker=m["skill body"],
                                                          description=f"Upgrade check skill {m['skill description']}."),
                                        encoding="utf-8")
        (skill / "tool.py").write_text(f"print({m['skill script']!r})\n", encoding="utf-8")
        agents = data / "agents" / "skills" / AGENTS_SKILL
        agents.mkdir(parents=True, exist_ok=True)
        (agents / "SKILL.md").write_text(SKILL_FILE.format(name=AGENTS_SKILL, marker=m["agents skill"],
                                                           description=f"Upgrade check agents skill {m['agents skill']}."),
                                         encoding="utf-8")
        conflict = data / "dsh" / "skills" / CONFLICT_SKILL
        conflict.mkdir(parents=True, exist_ok=True)
        (conflict / "SKILL.md").write_text(SKILL_FILE.format(name=CONFLICT_SKILL, marker=m["conflict"],
                                                             description="Upgrade check conflict skill (older copy)."),
                                           encoding="utf-8")
        (data / "dsh" / "AGENTS.md").write_text(f"# My instructions\n\nMarker {m['instructions']}.\n", encoding="utf-8")
        # the Models settings of the workbench (the web profile: added to its default, as the Models page does) and of
        # the headless profile the task runs in
        web = data / "dsh" / "profiles" / "web" / "cordis.patch.yml"
        web.write_text(web.read_text(encoding="utf-8").rstrip("\n") + "\n" + self.provider(), encoding="utf-8")
        headless = data / "dsh" / "profiles" / "headless" / "cordis.patch.yml"
        headless.parent.mkdir(parents=True, exist_ok=True)
        headless.write_text(self.provider(), encoding="utf-8")
        dotenv = data / "dsh" / ".env"
        dotenv.write_text((dotenv.read_text(encoding="utf-8") if dotenv.is_file() else "") + f"{KEY_ENV}={self.key}\n",
                          encoding="utf-8")
        # an API key saved in the keys file (refs), beside the sign-in records every start writes
        creds = data / "dsh" / ".credentials.yaml"
        text = creds.read_text(encoding="utf-8") if creds.is_file() else "version: 1\n"
        if re.search(r"(?m)^refs:\s*$", text):
            text = re.sub(r"(?m)^refs:\s*$", f"refs:\n  {SAVED_KEY_REF}: {self.saved_key}", text, count=1)
        else:
            text = text.rstrip("\n") + f"\nrefs:\n  {SAVED_KEY_REF}: {self.saved_key}\n"
        creds.write_text(text, encoding="utf-8")
        # attachments enough to make the import's copy take a while (data-dir: it is stopped halfway)
        filler = data / "dsh" / "attachments" / "oso-upgrade-check"
        filler.mkdir(parents=True, exist_ok=True)
        for i in range(FILLER_FILES):
            (filler / f"a{i:04d}.bin").write_bytes(os.urandom(8192))

    def prepare_old(self) -> None:
        problems: list[str] = []
        evidence: dict = {}
        first = self.run("old", ["--exit-after-ready", "--no-browser"], "old-first-start")
        ready = ready_line(first.stdout)
        if first.returncode != 0 or ready is None:
            problems.append(f"the older version did not start: exit {first.returncode}: "
                            f"{(first.stdout + first.stderr)[-1500:]}")
        else:
            evidence["version"] = ready.get("version")
            self.write_user_data()
            mark = self.model.mark()
            task = self.run("old", ["--headless", "--json", f"Remember the marker {self.markers['conversation']}."],
                            "old-task")
            requests = self.model.since(mark)
            problems += task_problems(task, requests, self.key, {k: self.markers[k] for k in (
                "skill description", "agents skill", "instructions", "conversation")}, "the older task")
            session = next((e.get("sessionId") for e in oso_smoke._json_events(task.stdout)
                            if e.get("type") == "session"), None)
            evidence["session"] = session
            self.old_sessions = session_ids(self.old_data)
            if session not in self.old_sessions:
                problems.append(f"the older task's conversation {session} is not in {self.old_data / 'dsh' / 'sessions'}")
            case = self.check.work / f"{self.name} case"
            steps = [(["cases", "copy", "ideal-lens-focus", "--dest", case], "old-case"),
                     (["node", "commit", case / "ideal-lens-focus" / "project.json", "--workspace",
                       self.old_data / "workspace", "-m", "upgrade check baseline"], "old-node")]
            for args, log in steps:
                done = self.kit("old", args, log)
                if done.returncode != 0:
                    problems.append(f"os-optics-kit {args[0]} {args[1]} exited {done.returncode}: "
                                    f"{(done.stdout + done.stderr)[-1200:]}")
                    break
            else:
                self.node_id = (oso_smoke._last_json(done.stdout) or {}).get("node_id")
                evidence["node"] = self.node_id
                if not self.node_id:
                    problems.append(f"no node id from os-optics-kit node commit: {done.stdout[-600:]}")
            self.user_files = {rel: oso_coexist.file_sha256(self.old_data / rel) for rel in self.user_paths()}
            evidence["user_files"] = len(self.user_files)
        self.record("old", problems, evidence)

    def user_paths(self) -> list[str]:
        rels = [f"dsh/skills/{USER_SKILL}/SKILL.md", f"dsh/skills/{USER_SKILL}/tool.py",
                f"agents/skills/{AGENTS_SKILL}/SKILL.md", "dsh/AGENTS.md", "dsh/profiles/web/cordis.patch.yml",
                "dsh/profiles/headless/cordis.patch.yml"]
        rels += [p.relative_to(self.old_data).as_posix() for p in oso_coexist.walk_files(self.old_data / "dsh" / "sessions")
                 if not p.name.endswith(".lock")]
        tree = self.old_data / "workspace" / ".os-optics"
        rels += [p.relative_to(self.old_data).as_posix() for p in oso_coexist.walk_files(tree)
                 if not p.relative_to(tree).parts[0] in ("run", "tmp", "live") and not p.name.endswith(".lock")]
        return rels

    # ---------------------------------------------------------------------------------------------- the import

    def prepare_new(self) -> None:
        """data-dir: the new version has used its own data folder once, and the user made a skill of the same name
        there (other content) before importing."""
        first = self.run("new", ["--exit-after-ready", "--no-browser"], "new-first-start")
        if first.returncode != 0:
            raise RuntimeError(f"the new version did not start on its own data folder: exit {first.returncode}: "
                               f"{(first.stdout + first.stderr)[-1500:]}")
        conflict = self.new_data / "dsh" / "skills" / CONFLICT_SKILL / "SKILL.md"
        conflict.parent.mkdir(parents=True, exist_ok=True)
        conflict.write_text(SKILL_FILE.format(name=CONFLICT_SKILL, marker=self.markers["conflict here"],
                                              description="Upgrade check conflict skill (this folder's own)."),
                            encoding="utf-8")

    def source(self) -> Path:
        return self.old_root if self.old_env_dir is None else self.old_env_dir

    def interrupted_import(self) -> None:
        """An import whose process tree is killed once it is staging files, then the same import again."""
        smoke = self.new
        imports = self.new_data / "oso" / "i"
        log = self.check.outputs / f"{self.name}-import-killed.log"
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
        with open(log, "w", encoding="utf-8", errors="replace") as handle:
            proc = subprocess.Popen(smoke.command(smoke.launch("--import-data", self.source())), env=self.env("new"),
                                    cwd=str(self.check.work), stdin=subprocess.DEVNULL, stdout=handle,
                                    stderr=subprocess.STDOUT, **kwargs)
            staged, deadline = 0, time.monotonic() + 600
            while time.monotonic() < deadline and proc.poll() is None:
                staged = sum(1 for _ in imports.glob("*/s/dsh/attachments/oso-upgrade-check/*")) if imports.is_dir() else 0
                if staged:
                    break
                time.sleep(0.02)
            exited = proc.poll()
            kill_tree(proc)
        problems = []
        evidence = {"staged_when_stopped": staged, "exited_by_itself": exited}
        if exited is not None:
            problems.append(f"the import ended (exit {exited}) before it could be stopped halfway; "
                            f"raise FILLER_FILES ({FILLER_FILES})")
        reports = sorted(imports.glob("*/report.json"))
        stopped = json.loads(reports[-1].read_text(encoding="utf-8")) if reports else {}
        evidence["status_when_stopped"] = stopped.get("status")
        if stopped.get("status") == "complete":
            problems.append("the stopped import's report says it was complete")
        # nothing of the user's went missing: the new folder's own skill is as it was
        here = self.new_data / "dsh" / "skills" / CONFLICT_SKILL / "SKILL.md"
        if self.markers["conflict here"] not in here.read_text("utf-8", "replace"):
            problems.append("the stopped import changed the new folder's own skill")
        self.interrupted = (problems, evidence)

    def do_import(self) -> None:
        mark = self.model.mark()
        done = self.run("new", ["--import-data", self.source()], "import")
        problems, evidence = [], {"exit": done.returncode}
        if done.returncode != 0:
            problems.append(f"--import-data exited {done.returncode}: {(done.stdout + done.stderr)[-2000:]}")
        report = self.latest_report()
        evidence["report"] = {k: report.get(k) for k in ("import_id", "status", "tree", "identical")}
        evidence["report"]["copied"] = len(report.get("copied") or [])
        if report.get("status") != "complete":
            problems.append(f"the import report's status is {report.get('status')!r}")
        for rel, digest in self.user_files.items():
            if rel.startswith("dsh/sessions/"):
                continue  # the conversation is checked by -restart and -session (the import may leave a log out)
            if rel == "dsh/profiles/web/cordis.patch.yml":
                continue  # below: this version's own default stays where it differs from the older default
            target = self.new_data / rel
            if not target.is_file() or oso_coexist.file_sha256(target) != digest:
                problems.append(f"{rel}: not imported unchanged")
        web = (self.new_data / "dsh" / "profiles" / "web" / "cordis.patch.yml").read_text("utf-8", "replace")
        if self.model.base_url not in web:
            problems.append("the Models settings of the web profile do not hold the user's model")
        sessions = [r for r in self.user_files if r.startswith("dsh/sessions/") and r.endswith(".zstd")]
        imported_sessions = [r for r in sessions if (self.new_data / r).is_file()]
        evidence["conversation_logs"] = f"{len(imported_sessions)} of {len(sessions)}"
        if not imported_sessions and not report.get("sessions_left_out"):
            problems.append("no conversation log of the older folder was imported")
        dotenv = (self.new_data / "dsh" / ".env").read_text("utf-8", "replace")
        if f"{KEY_ENV}={self.key}" not in dotenv.splitlines():
            problems.append(".env lacks the user's key")
        creds = (self.new_data / "dsh" / ".credentials.yaml").read_text("utf-8", "replace")
        if f"  {SAVED_KEY_REF}: {self.saved_key}" not in creds.splitlines():
            problems.append(f"the keys file lacks the user's saved key {SAVED_KEY_REF}")
        evidence["credentials"] = {k: v for k, v in (report.get("credentials") or {}).items() if k != "path"}
        for rel in ("dsh/skills/optical-design", "agents/skills/optical-design"):
            if (self.new_data / rel).exists():
                problems.append(f"an official skill copy is in the new data folder: {rel}")
        runtime = self.new_data / "dsh" / "profiles" / "web" / "package.json"
        if runtime.is_file() and runtime.read_bytes() == (self.old_data / "dsh/profiles/web/package.json").read_bytes() \
                and runtime.read_bytes() != (self.new_root / "data/dsh/profiles/web/package.json").read_bytes():
            problems.append("the older workbench runtime (dsh/profiles/web/package.json) replaced the new one")
        if self.model.since(mark):
            problems.append("the import called the model")
        if self.interrupted_state() is not None:
            p, e = self.interrupted_state()
            p = p + [f"after the import that stopped: {x}" for x in problems]
            self.record("interrupted", p, e | {"then": "the same import finished" if not problems else "failed"})
        self.record("import", problems, evidence)
        if self.new_env_dir is not None:
            self.conflict_check(report)

    def interrupted_state(self):
        return getattr(self, "interrupted", None)

    def latest_report(self) -> dict:
        reports = sorted((self.new_data / "oso" / "i").glob("*/report.json"), key=lambda p: p.stat().st_mtime)
        return json.loads(reports[-1].read_text(encoding="utf-8")) if reports else {}

    def conflict_check(self, report: dict) -> None:
        rel = f"dsh/skills/{CONFLICT_SKILL}/SKILL.md"
        here = (self.new_data / rel).read_text("utf-8", "replace")
        problems = []
        if self.markers["conflict here"] not in here:
            problems.append("the new folder's own copy was replaced")
        kept = list((self.new_data / "oso" / "i").glob(f"*/c/{rel}"))
        if not any(self.markers["conflict"] in p.read_text("utf-8", "replace") for p in kept):
            problems.append(f"the older copy is not kept in oso/i/<n>/c/{rel}")
        named = [c for r in sorted((self.new_data / "oso" / "i").glob("*/report.json"))
                 for c in json.loads(r.read_text(encoding="utf-8")).get("conflicts") or []]
        if not any(rel in json.dumps(c) for c in named):
            problems.append(f"no import report names the conflict {rel}")
        self.record("conflict", problems, {"kept": [str(p.relative_to(self.new_data)) for p in kept]})

    def import_again(self) -> None:
        skip = ("oso/i/", "oso/logs/", "oso/run/")
        before = {k: v for k, v in oso_coexist.tree_snapshot(self.new_data).items() if not k.startswith(skip)}
        done = self.run("new", ["--import-data", self.source()], "import-again")
        after = {k: v for k, v in oso_coexist.tree_snapshot(self.new_data).items() if not k.startswith(skip)}
        report = self.latest_report()
        diff = oso_coexist.diff_snapshots(before, after)
        changed = sorted(diff["added"] + diff["removed"] + diff["changed"])
        problems = []
        if done.returncode != 0:
            problems.append(f"the second import exited {done.returncode}: {(done.stdout + done.stderr)[-1500:]}")
        if report.get("copied"):
            problems.append(f"the second import copied {len(report['copied'])} files: {report['copied'][:10]}")
        if changed:
            problems.append(f"the second import changed {len(changed)} files: {changed[:20]}")
        self.record("import-again", problems, {"exit": done.returncode, "status": report.get("status"),
                                               "identical": report.get("identical")})

    # ---------------------------------------------------------------------------------------------- the new version

    def restart(self) -> None:
        smoke = self.new
        workspace = self.new_data / "workspace"
        # Import can rewrite paths and workspace IDs. Compare against this folder immediately before migration.
        before = workspace_v2_sha256(self.new_data)
        lock_file = self.new_data / "oso" / "run" / "launcher.json"
        with contextlib.suppress(FileNotFoundError):
            lock_file.unlink()
        log = self.check.outputs / f"{self.name}-restart.log"
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        handle = open(log, "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        proc = subprocess.Popen(smoke.command(smoke.launch("--no-browser")), env=self.env("new"),
                                cwd=str(self.check.work), stdin=subprocess.DEVNULL, stdout=handle,
                                stderr=subprocess.STDOUT, **kwargs)
        problems: list[str] = []
        evidence: dict = {}
        try:
            ready, deadline = None, time.monotonic() + 600
            while time.monotonic() < deadline and proc.poll() is None:
                with contextlib.suppress(OSError, ValueError):
                    doc = json.loads(lock_file.read_text(encoding="utf-8"))
                    if doc.get("origin") and doc.get("viewer") is not None:
                        ready = doc
                        break
                time.sleep(0.5)
            if ready is None:
                problems.append(f"the new version did not start (exit {proc.poll()}): "
                                f"{log.read_text('utf-8', 'replace')[-2000:]}")
            else:
                port = int(ready["origin"].rsplit(":", 1)[1])
                status = oso_coexist.answers(port)
                version = ready.get("version")
                evidence = {"workbench": status, "version": version, "viewer_on": not (ready.get("viewer") or {}).get(
                    "disabled"), "workspace": ready.get("workspace")}
                if not 0 < status < 500:
                    problems.append(f"the workbench answers GET / with {status}")
                if version != self.new.lock["product"]["version"] and not str(version).startswith(
                        self.new.lock["product"]["version"]):
                    problems.append(f"the running version is {version}, not {self.new.lock['product']['version']}")
                if Path(ready.get("workspace", "")).resolve() != workspace.resolve():
                    problems.append(f"the workspace is {ready.get('workspace')}, not {workspace}")
                # the older conversation is continued in the new workspace (a new conversation with its history)
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    self.continued = sorted(session_ids(self.new_data) - self.old_sessions)
                    if self.continued:
                        break
                    time.sleep(1)
                evidence["continued"] = self.continued
                if not self.continued:
                    problems.append("no conversation of the older folder was continued in the new workspace")
        finally:
            stopped = smoke._stop_launcher(proc)
            handle.close()
        if not stopped:
            problems.append("the new version did not stop within 60 s of its stop signal")
        check_workspace_backup(self.new_data, before, problems, evidence,
                               fresh_from=self.old_data if self.new_env_dir is None else None)
        self.record("restart", problems, evidence)

    def skills(self) -> None:
        mark = self.model.mark()
        task = self.run("new", ["--headless", "--json",
                                f"Use my skills. [oso-upgrade-skills:{USER_SKILL},{OFFICIAL_SKILL}]"], "skills")
        requests = self.model.since(mark)
        problems = task_problems(task, requests, self.key, {k: self.markers[k] for k in (
            "skill description", "agents skill", "instructions")}, "the new version's task")
        results = [r["results"] for r in requests if r["agent"]]
        final = results[-1] if results else []
        official = self.new_root / "app" / "skills" / OFFICIAL_SKILL
        digest = tree_digest(official) if official.is_dir() else None
        expect = self.new.lock.get("skill", {}).get("history_sha256")
        body = ""
        if (official / "SKILL.md").is_file():
            lines = (official / "SKILL.md").read_text("utf-8", "replace").splitlines()
            if lines and lines[0].strip() == "---":  # the front matter is not part of what the tool returns
                lines = lines[next((i for i, x in enumerate(lines[1:], 1) if x.strip() == "---"), 0) + 1:]
            body = next((line.strip() for line in lines if len(line.strip()) > 40), "")
        loaded = {}
        if len(final) < 2:
            problems.append(f"the skill tool was not called twice ({len(final)} tool results)")
        else:
            loaded = {USER_SKILL: skill_base(final[0]), OFFICIAL_SKILL: skill_base(final[1])}
            if self.markers["skill body"] not in final[0]:
                problems.append(f"calling {USER_SKILL} did not load its body: {final[0][:400]}")
            if not same_path(loaded[USER_SKILL], self.new_data / "dsh" / "skills" / USER_SKILL):
                problems.append(f"{USER_SKILL} was loaded from {loaded[USER_SKILL]}, not the new data folder")
            if not body or body not in final[1]:
                problems.append(f"calling {OFFICIAL_SKILL} did not load the new folder's skill: {final[1][:400]}")
            if not same_path(loaded[OFFICIAL_SKILL], official):
                problems.append(f"{OFFICIAL_SKILL} was loaded from {loaded[OFFICIAL_SKILL]}, not {official}")
        if digest != expect:
            problems.append(f"the new folder's {OFFICIAL_SKILL} has digest {digest}, the lock pins {expect}")
        self.record("skills", problems, {"exit": task.returncode, "tool_results": len(final), "loaded_from": loaded,
                                         "official_digest": digest, "requests": len(requests)})

    def session(self) -> None:
        continued = getattr(self, "continued", [])
        ids = continued or sorted(self.old_sessions)
        problems, evidence = [], {"session": ids[:1], "continued": bool(continued)}
        if not ids:
            problems.append("no conversation to resume")
        else:
            mark = self.model.mark()
            task = self.run("new", ["--headless", "--json", "--session-id", ids[0], "Continue."], "session")
            requests = [r for r in self.model.since(mark) if r["agent"]]
            evidence["exit"] = task.returncode
            if task.returncode != 0:
                problems.append(f"--session-id {ids[0]} exited {task.returncode}: {(task.stdout + task.stderr)[-1500:]}")
            if not requests or self.markers["conversation"] not in requests[0]["text"]:
                problems.append("the resumed conversation did not give the model the older task")
            if any(r["key"] != self.key for r in requests):
                problems.append("a request of the resumed conversation did not carry the user's key")
        self.record("session", problems, evidence)

    def design_tree(self) -> None:
        problems, evidence = [], {"node": self.node_id}
        if not self.node_id:
            problems.append("the older version recorded no node")
        else:
            workspace = self.new_data / "workspace"
            log = self.kit("new", ["node", "log", "--workspace", workspace, "--all"], "node-log")
            nodes = [n.get("node_id") for n in (oso_smoke._last_json(log.stdout) or {}).get("nodes", [])]
            evidence["nodes"] = len(nodes)
            if log.returncode != 0 or self.node_id not in nodes:
                problems.append(f"node log does not list {self.node_id}: exit {log.returncode} {log.stdout[-800:]}")
            show = self.kit("new", ["node", "show", self.node_id, "--workspace", workspace], "node-show")
            if show.returncode != 0:
                problems.append(f"node show exited {show.returncode}: {(show.stdout + show.stderr)[-800:]}")
        self.record("design-tree", problems, evidence)

    def leak_scope(self) -> list[Path]:
        return [self.new_data / "oso" / "logs", self.new_data / "oso" / "i", self.old_data / "oso" / "logs"]


#: The runner's credentials that no OS Optics process of this check gets: the GitHub token the release download uses
#: (and the Actions runtime's own), so that neither version could read, log or send it.
RUNNER_SECRETS = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
                            "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_URL"})


class Upgrade:
    def __init__(self, archive: Path, old_archive: Path, old_sums: Path | None, work: Path, out: Path,
                 require_lock: bool = False) -> None:
        self.archive, self.old_archive, self.old_sums, self.work, self.out = archive, old_archive, old_sums, work, out
        #: the older archive is the lock's product.published one (``--old-release published``): the lock must list it
        self.require_lock = require_lock
        self.outputs = out / "upgrade-outputs"
        self.outputs.mkdir(parents=True, exist_ok=True)
        self.home = work / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        self.results: list[dict] = []
        self.scenarios: list[Scenario] = []
        self.new_info: dict = {}
        self.old_info: dict = {}

    def record(self, name: str, status: str, **evidence) -> None:
        self.results.append({"check": name, "status": status, **evidence})
        detail = evidence.get("detail") or evidence.get("error") or ""
        print(f"[upgrade] {status:4} {name} {str(detail)[:4000 if status == 'FAIL' else 400]}", flush=True)
        if evidence.get("trace"):
            print(evidence["trace"], flush=True)

    def user_env(self, extra: dict | None = None) -> dict:
        """One user, with a home of this check's own (no DSH_*, OSO_* or npm settings of the runner, and none of its
        credentials: RUNNER_SECRETS)."""
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("DSH_", "OSO_", "NPM_CONFIG_", "PNPM_", "PYTHONHOME", "PYTHONPATH"))
               and k.upper() not in RUNNER_SECRETS}
        env["HOME"] = str(self.home)
        if WINDOWS:
            env["USERPROFILE"] = str(self.home)
            env["APPDATA"] = str(self.home / "AppData" / "Roaming")
            env["LOCALAPPDATA"] = str(self.home / "AppData" / "Local")
            for name in ("APPDATA", "LOCALAPPDATA"):
                Path(env[name]).mkdir(parents=True, exist_ok=True)
        env["NO_PROXY"] = ",".join(filter(None, [env.get("NO_PROXY"), "127.0.0.1", "localhost"]))
        env.update(extra or {})
        return env

    def run(self, argv: list, *, env: dict, cwd: Path, timeout: float, log: Path) -> subprocess.CompletedProcess:
        argv = [str(a) for a in argv]
        try:
            done = subprocess.run(oso_smoke.Smoke.command(argv), env=env, cwd=str(cwd), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=timeout,
                                  stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            done = subprocess.CompletedProcess(argv, 124, oso_coexist._text(exc.stdout),
                                               oso_coexist._text(exc.stderr) + "\n[timed out]")
        log.write_text(f"$ {argv}\nexit {done.returncode}\n--- stdout\n{done.stdout}\n--- stderr\n{done.stderr}",
                       encoding="utf-8")
        return done

    def check_old_release(self) -> bool:
        actual = oso_coexist.file_sha256(self.old_archive)
        listed = sums_entry(self.old_sums, self.old_archive.name) if self.old_sums else None
        lock = json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8")) \
            if (REPO / "versions.lock.json").is_file() else {}
        published = {a.get("file"): a.get("sha256") for a in
                     lock.get("product", {}).get("published", {}).get("artifacts", [])}
        problems = []
        if listed is None:
            problems.append(f"SHA256SUMS lists no {self.old_archive.name}")
        elif listed != actual:
            problems.append(f"{self.old_archive.name}: SHA-256 {actual}, SHA256SUMS lists {listed}")
        if self.require_lock and self.old_archive.name not in published:
            problems.append(f"this lock's product.published lists no {self.old_archive.name}")
        elif self.old_archive.name in published and published[self.old_archive.name] != actual:
            problems.append(f"{self.old_archive.name}: this lock's product.published lists "
                            f"{published[self.old_archive.name]}")
        self.record("old-release", "FAIL" if problems else "PASS", detail=problems or {
            "archive": self.old_archive.name, "sha256": actual,
            "in_lock": self.old_archive.name in published})
        return not problems

    def main(self) -> None:
        if not self.check_old_release():
            return
        layouts = (("default", "o1", "n1", None, None),
                   ("data-dir", "o2", "n2", self.work / "旧 data", self.work / "新 data"))
        for name, old_name, new_name, old_dir, new_dir in layouts:
            old_root = oso_smoke.unpack(self.old_archive, self.work / old_name)
            new_root = oso_smoke.unpack(self.archive, self.work / new_name)
            self.old_info = json.loads((old_root / "build-info.json").read_text(encoding="utf-8"))
            self.new_info = json.loads((new_root / "build-info.json").read_text(encoding="utf-8"))
            scenario = Scenario(self, name, old_root, new_root, old_dir, new_dir)
            self.scenarios.append(scenario)
            try:
                scenario.prepare_old()
                if any(r["check"] == f"{name}-old" and r["status"] == "FAIL" for r in self.results):
                    continue
                if new_dir is not None:
                    scenario.prepare_new()
                    scenario.interrupted_import()
                scenario.do_import()
                scenario.import_again()
                scenario.restart()
                scenario.skills()
                scenario.session()
                scenario.design_tree()
            except Exception as exc:  # noqa: BLE001 - the other scenario still runs
                import traceback  # noqa: PLC0415
                self.record(f"{name}-run", "FAIL", error=f"{type(exc).__name__}: {exc}",
                            trace=traceback.format_exc()[-3000:])
            finally:
                scenario.model.close()
        # the fake keys in what OS Optics logged or reported, and in this check's command outputs
        problems = []
        for scenario in self.scenarios:
            for key in (scenario.key, scenario.saved_key):
                hits = oso_coexist.find_secret([*scenario.leak_scope(), self.outputs], key)
                problems += [f"a fake key of {scenario.name} is in {h}" for h in hits]
        self.record("no-credential-leak", "FAIL" if problems else "PASS", detail=problems or {
            "searched": ["oso/logs", "oso/i", str(self.outputs)]})

    def keys(self) -> list[str]:
        return [k for s in self.scenarios for k in (s.key, s.saved_key)]


# ------------------------------------------------------------------------------------------------- helpers

def content_text(content) -> str:
    """The text of a Chat Completions message content (a string, or a list of text parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return json.dumps(content, ensure_ascii=False)


def skill_base(result: str) -> str | None:
    """The folder a ``skill`` tool result says the skill was loaded from."""
    found = re.search(r"Base directory for this skill: ([^\r\n]+)", result)
    return found.group(1).strip() if found else None


def same_path(text: str | None, folder: Path) -> bool:
    if not text:
        return False
    return os.path.normcase(os.path.realpath(text)) == os.path.normcase(os.path.realpath(folder))


def ready_line(text: str) -> dict | None:
    for line in text.splitlines():
        if line.startswith("OSO_READY "):
            with contextlib.suppress(ValueError):
                return json.loads(line[len("OSO_READY "):])
    return None


def workspace_v2_sha256(data: Path) -> str | None:
    """Digest the exact bytes that the next runtime start should save for a rollback to a v2 reader."""
    source = data / "dsh" / "storages" / "workspace.json"
    if not source.is_file():
        return None
    content = source.read_bytes()
    doc = json.loads(content)
    unit = doc.get("unit") if isinstance(doc, dict) else None
    if isinstance(unit, dict) and unit.get("name") == "workspace" and unit.get("version") == 2:
        return hashlib.sha256(content).hexdigest()
    return None


def check_workspace_backup(data: Path, before: str | None, problems: list[str], evidence: dict, *,
                           fresh_from: Path | None = None) -> None:
    """Record the rollback copy after restart without putting the user's list in the report."""
    if before is not None:
        backup = data / "oso" / "backup" / "workspace-v2.json"
        after = oso_coexist.file_sha256(backup) if backup.is_file() and not backup.is_symlink() else None
        evidence["workspace_v2"] = {"imported_sha256": before, "backup_sha256": after}
        if after != before:
            problems.append("oso/backup/workspace-v2.json does not match the imported version 2 workspace list")
    elif fresh_from is not None and workspace_v2_sha256(fresh_from) is not None:
        # A previously used folder can already have a v3 list. The fresh import must bring the v2 list.
        problems.append("the fresh import lost the version 2 workspace list before the first start")


def session_ids(data: Path) -> set[str]:
    folder = data / "dsh" / "sessions"
    return {p.name for p in folder.glob("*/session-*") if p.is_dir()} if folder.is_dir() else set()


def task_problems(task: subprocess.CompletedProcess, requests: list[dict], key: str, present: dict[str, str],
                  who: str) -> list[str]:
    agent = [r for r in requests if r["agent"]]
    problems = []
    if task.returncode != 0:
        problems.append(f"{who} exited {task.returncode}: {(task.stdout + task.stderr)[-1500:]}")
    if not agent:
        problems.append(f"{who}: no agent request reached the model ({len(requests)} requests)")
    if any(r["key"] != key for r in requests):
        problems.append(f"{who}: a request did not carry the user's key")
    for what, marker in present.items():
        if agent and marker not in agent[0]["text"]:
            problems.append(f"{who}: the model did not get the {what} ({marker})")
    return problems


def kit_command(root: Path) -> list[str]:
    """The bundled os-optics-kit: bin/os-optics-kit (Windows: .exe, or the .cmd wrapper of OS Optics 1.2 and older)."""
    names = ("os-optics-kit.exe", "os-optics-kit.cmd") if WINDOWS else ("os-optics-kit",)
    return [str(next((root / "bin" / n for n in names if (root / "bin" / n).is_file()), root / "bin" / names[0]))]


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop ``proc`` and its children at once, as a closed window or a power loss would (no clean-up)."""
    if proc.poll() is None:
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(60)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_upgrade", description=__doc__.split("\n")[0])
    parser.add_argument("--archive", type=Path, required=True, help="the new version's portable archive")
    parser.add_argument("--old-archive", type=Path, help="the older version's portable archive")
    parser.add_argument("--old-sums", type=Path, help="the SHA256SUMS of the older version's release")
    parser.add_argument("--old-release", help="download the older archive of this release tag (e.g. v1.2.0; "
                        "published: the last published release, versions.lock.json product.published.tag)")
    parser.add_argument("--repo", default="JunLin615/os-optics-agent")
    parser.add_argument("--work", type=Path, help="where to work (default: a new temporary folder)")
    parser.add_argument("--out", type=Path, default=Path("upgrade-evidence"))
    parser.add_argument("--report", type=Path, help="write the results as JSON (default: <out>/upgrade.json)")
    args = parser.parse_args(argv)
    if bool(args.old_archive) == bool(args.old_release):
        parser.error("give --old-archive (with --old-sums) or --old-release")
    work = Path(tempfile.mkdtemp(prefix="u-", dir=args.work))  # short: the Windows root budget
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    archive = args.archive.resolve()
    old_archive, old_sums = args.old_archive, args.old_sums
    check = None
    results: list[dict] = []
    try:
        if args.old_release:
            tag = args.old_release
            if tag == "published":  # the last published release, as this repository's lock names it
                tag = json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))["product"]["published"]["tag"]
            target = archive_target(archive)
            downloads = work / "dl"
            downloads.mkdir()
            old_archive, old_sums = fetch_release(args.repo, tag, target, downloads)
        check = Upgrade(archive, Path(old_archive).resolve(), Path(old_sums).resolve() if old_sums else None, work, out,
                        require_lock=args.old_release == "published")
        check.main()
    except Exception as exc:  # noqa: BLE001 - the report must still be written
        import traceback  # noqa: PLC0415
        results.append({"check": "run", "status": "FAIL", "error": f"{type(exc).__name__}: {exc}",
                        "trace": traceback.format_exc()[-3000:]})
    results = (check.results if check else []) + results
    keys = check.keys() if check else []
    report = {"bundle": check.new_info.get("archive") or archive.name if check else archive.name,
              "old": (check.old_info.get("version") if check else None) or (Path(old_archive).name if old_archive else None),
              "new": check.new_info.get("version") if check else None,
              "host": {"platform": sys.platform, "machine": platform.machine(), "release": platform.release()},
              "results": results}
    text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    if any(form in text.encode("utf-8") for key in keys for form in oso_coexist.secret_forms(key)):
        report["results"] = [r if not any(k in json.dumps(r) for k in keys) else
                             {"check": r["check"], "status": "FAIL", "detail": "redacted: it held a test key"}
                             for r in results]
        report["results"].append({"check": "report", "status": "FAIL", "detail": "the report held a test key"})
        text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    target = args.report or (args.out / "upgrade.json")
    target.write_text(text, encoding="utf-8")
    failed = [r["check"] for r in report["results"] if r["status"] == "FAIL"]
    print(f"[upgrade] {'FAILED: ' + ', '.join(failed) if failed else 'all checks passed'}", flush=True)
    return 1 if failed else 0


def archive_target(archive: Path) -> str:
    """The platform of an archive named OSO-<version>-<target>.tar.gz|zip (a dev build too)."""
    name = re.sub(r"\.(tar\.gz|zip)$", "", archive.name)
    found = re.search(r"-((?:win|linux|darwin)-(?:x64|arm64))$", name)
    if not found:
        raise RuntimeError(f"no platform in the archive name {archive.name}")
    return found.group(1)


if __name__ == "__main__":
    sys.exit(main())
