"""Trials through the existing portable launcher: ``launch.sh``, ``launch.command`` or ``launch.cmd --headless --json``.

The launcher is used as a client would use it. Each team gets its own data folder, workspace, home and environment.
``rehearse`` answers with the fixture model on loopback. ``launch`` starts an operator's own configuration. Neither
changes the launcher, a prompt or a default. A control the launcher does not have is reported as unsupported. A host that
reads a run manifest is rehearsed by managed.py, which also says what such a host's own records prove.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import managed, report
from .mock_model import MODEL_ID, Script, Step, TrialModel, material_marker
from .records import (TOKEN, TrialError, clean_folder, effective_calls, is_name, is_token, launch_name, make_manifest,
                      parse, read_json, write_json, write_ndjson, write_new)
from .rehearsal import history
from .schedule import MAX_TEAMS

#: The launcher that a portable folder has on each platform (versions.lock.json). Linux: launch.sh.
LAUNCHERS = {"win32": "launch.cmd", "darwin": "launch.command"}
#: What the launcher copies whole from the portable folder's own data/ into a new data folder, whatever it holds. Of the
#: rest it copies the files that it shipped, with what they hold now.
SEED_TREE = "data/dsh/profiles/web/node_modules"
DRIVER = "app/composition/os-optics-headless.mjs"
#: The nearest assignment the current host knows (docs/en/farema.md). It is not the arm's policy: posts, permissions and
#: limits of a run manifest need a host that reads one.
ASSIGNMENT = {"B0": {"team_arch": "off"}, "B1": {"team_arch": "conventional_ma"}, "Full": {}}
#: The same for a host that reads the manifest. It never sends notices or starts reviewers on its own, and its arms start
#: from the same methods, so it refuses the ordinary Full setting.
MANAGED_ASSIGNMENT = {**ASSIGNMENT, "Full": {"host_guard": False, "method_inheritance": False}}
#: The variables a run inherits. No credential, proxy or agent setting of the caller reaches it.
KEPT = ("PATH", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS")
FIXTURE_KEY = "OSO_TRIAL_FIXTURE_KEY"
PLACE = re.compile(r"\{([a-z_]+)\}")
PAGES = 4
GRACE_S = 10.0
#: A managed host counts its wall limit from the assignment and then settles its records. The driver steps in only later.
MANAGED_GRACE_S = 90.0
GATE_S = 45.0
FIXTURE_PROFILE = """# Runtime trial only: every model call goes to the fixture on loopback (tools/runtime_trials).
- id: llm-pi-ai
  config:
    providers:
      trial-fixture:
        displayName: Trial fixture
        api: openai-completions
        baseURL: {base_url}
        apiKeyEnv: {key}
        cacheRetention: none
        retryPolicy: {{mode: normal, maxRetries: 1}}
        compat: {{supportsStore: false, supportsDeveloperRole: false, maxTokensField: max_tokens}}
        models:
          - {{id: {model}, name: Trial fixture, contextWindow: {context}, maxTokens: 4096, input: [text]}}
- id: agent-default-model
  config: {{provider: trial-fixture, model: {model}}}
"""


def read_host_plugins(path) -> list[dict]:
    """Profile rows of host plugins, as a JSON list of ``{"id", "name", "config"}``. The words that ``Run.places`` knows,
    such as ``{run_id}`` or ``{events}``, stand for the values of each run."""
    rows = read_json(path)
    if not isinstance(rows, list) or not rows:
        raise TrialError("host plugins: expected a JSON list of rows")
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"id", "name", "config"} or not is_token(row.get("id")) or \
                not is_name(row.get("name")) or not isinstance(row.get("config", {}), dict):
            raise TrialError("host plugins: a row has a short id, the name of a plugin and a config object")
    if len({r["id"] for r in rows}) != len(rows):
        raise TrialError("host plugins: two rows have one id")
    return rows


def plugin_rows(rows, places: dict, workspace: Path) -> str:
    """The rows for one run's profile. A path below the team's workspace is refused: the team could read or change it."""
    def fill(value):
        if isinstance(value, dict):
            return {k: fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [fill(v) for v in value]
        if not isinstance(value, str):
            return value
        if unknown := [w for w in PLACE.findall(value) if w not in places]:
            raise TrialError(f"host plugins: {{{unknown[0]}}} is not one of {', '.join(sorted(places))}")
        text = PLACE.sub(lambda found: places[found[1]], value)
        path = Path(url2pathname(urlsplit(text).path)) if text.startswith("file:") else Path(text)
        if path.is_absolute() and path.resolve() != workspace.resolve() and path.resolve().is_relative_to(workspace.resolve()):
            raise TrialError(f"host plugins: {text} lies in the team's workspace")
        return text
    # JSON is YAML. Not escaped: YAML reads a pair of surrogates as two characters
    return "".join(f"- insert:\n    - {json.dumps(fill(row), ensure_ascii=False)}\n" for row in rows)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def launcher_name() -> str:
    return LAUNCHERS.get(sys.platform, "launch.sh")


def check_seed(root: Path) -> dict:
    """Refuse a portable folder whose data/ no longer holds what it shipped. The launcher fills every new data folder from
    there, so the settings, provider and credentials of whoever used the folder before would reach each team."""
    seed, sums = root / "data", root / "SHA256SUMS"
    found = [p.relative_to(root).as_posix() for p in seed.rglob("*") if p.is_symlink() or p.is_file()] if seed.is_dir() else []
    if not sums.is_file():
        if found:
            raise TrialError(f"the portable folder has no SHA256SUMS, and its data/ is not empty ({found[0]}): nothing shows "
                             "that a run would start with neutral settings")
        return {"files": 0, "sha256": None}
    try:
        rows = [line.partition("  ") for line in sums.read_text(encoding="utf-8").splitlines()]
    except (OSError, UnicodeDecodeError) as error:
        raise TrialError(f"SHA256SUMS: cannot be read ({type(error).__name__})") from None
    shipped = {name: digest for digest, _, name in rows if name.startswith("data/")}
    wrong = [n for n, digest in shipped.items() if (root / n).is_symlink() or not (root / n).is_file() or
             _digest(root / n) != digest]
    # SHA256SUMS lists no links. One that stays inside the folder leads to files that are checked themselves
    wrong += [n for n in found if n.startswith(SEED_TREE + "/") and n not in shipped and not (
        (root / n).is_symlink() and (root / n).resolve().is_relative_to(root.resolve()))]
    if wrong:
        raise TrialError(f"the portable folder was changed since it was built: {', '.join(sorted(wrong)[:3])}"
                         f"{f' and {len(wrong) - 3} more' if len(wrong) > 3 else ''}. Its launcher would hand that to every "
                         "team. Extract a fresh copy")
    lines = "".join(f"{digest}  {name}\n" for name, digest in sorted(shipped.items()))
    return {"files": len(shipped), "sha256": hashlib.sha256(lines.encode()).hexdigest()}


def inspect_bundle(root) -> dict:
    """What is about to run: the portable folder's own build record, the digests of the files that start a run, and the
    shipped settings that every team starts with."""
    root = Path(root).absolute()
    name = launcher_name()
    needed = [name, "build-info.json", "app/launcher/oso_launcher.py", DRIVER]
    if missing := [n for n in needed if not (root / n).is_file()]:
        raise TrialError(f"not a portable folder with a headless driver: missing {', '.join(missing)}")
    info = read_json(root / "build-info.json")
    computed = info.get("computed") if isinstance(info.get("computed"), dict) else {}
    runtime = root / "app/node_modules/@deepseek-ai/dsh/package.json"
    return {"name": info.get("name"), "version": info.get("version"), "target": info.get("target"),
            "agent_commit": info.get("agent_commit"), "release_grade": info.get("release_grade"),
            "packages": {k: v for k, v in (computed.get("python_packages") or {}).items() if k.startswith("os-optics")},
            "runtime": read_json(runtime).get("version") if runtime.is_file() else None, "launcher": name,
            "sha256": {n: _digest(root / n) for n in needed}, "seed": check_seed(root)}


def reads_manifest(root, variable: str | None) -> bool:
    """Whether the bundled headless driver names the variable at all. One that does not would ignore it silently."""
    return variable is not None and variable.encode() in (Path(root) / DRIVER).read_bytes()


def environment(folder: Path, inherited=None, extra=None) -> dict:
    inherited = os.environ if inherited is None else inherited
    env = {k: v for k, v in inherited.items() if k.upper() in KEPT}
    home, tmp = folder / "home", folder / "tmp"
    for path in (home, tmp):
        path.mkdir(exist_ok=True)
    env |= {"HOME": str(home), "USERPROFILE": str(home), "TMPDIR": str(tmp), "TEMP": str(tmp), "TMP": str(tmp),
            "OSO_LANG": "en", "NO_COLOR": "1", "TERM": "dumb"}
    return env | (extra or {})


def _group_alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # macOS answers so for a group with nothing but ended processes
        return False
    return True


def _end_group(group: int, reap) -> None:
    """End everything in a launcher's process group: ask first, then kill. The runtime needs its time to stop tools
    that run in sessions of their own, so the wait is for the whole group and not only for the launcher."""
    for sig, grace_s in ((signal.SIGTERM, GRACE_S), (signal.SIGKILL, 5.0)):
        try:
            os.killpg(group, sig)
        except (ProcessLookupError, PermissionError):
            return
        end = time.monotonic() + grace_s
        while time.monotonic() < end:
            if reap() and not _group_alive(group):
                return
            time.sleep(0.05)


def _wait(process: subprocess.Popen, deadline: float, stop: threading.Event) -> dict:
    """How the process ended, its exit code, whether it left others in its group, and the CPU of it and the children
    it waited for. The CPU is null on Windows and for a run that was ended here, whose children nobody waited for."""
    windows, cpu = sys.platform == "win32", None

    def reap() -> bool:
        nonlocal cpu
        if windows:
            return process.poll() is not None
        if process.returncode is None:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                process.returncode = os.waitstatus_to_exitcode(status)
                cpu = round((usage.ru_utime + usage.ru_stime) * 1e6)
        return process.returncode is not None

    ended = "exited"
    while not reap():
        if stop.is_set() or time.monotonic() >= deadline:
            ended = "driver stopped" if stop.is_set() else "wall limit"
            break
        time.sleep(0.02)
    left = None
    if windows:
        if ended != "exited":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
    else:
        left = ended == "exited" and _group_alive(process.pid)
        if ended != "exited" or left:
            _end_group(process.pid, reap)
    while not reap():
        time.sleep(0.02)
    return {"ended": ended, "exit_code": process.returncode, "host_cpu_us": cpu if ended == "exited" else None,
            "left_processes": left}


@contextmanager
def _stoppable(stop: threading.Event):
    """Ctrl-C or a termination of the driver ends its launchers too, and the evidence so far is still written."""
    names = [getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n)]
    before = {}
    if threading.current_thread() is threading.main_thread():
        # one that the caller chose to ignore stays ignored: that is how nohup works
        before = {n: signal.signal(n, lambda *_: stop.set()) for n in names if signal.getsignal(n) != signal.SIG_IGN}
    try:
        yield
    finally:
        for name, handler in before.items():
            signal.signal(name, handler)


def _join(threads) -> None:
    for thread in threads:
        thread.start()
    for thread in threads:
        while thread.is_alive():  # in steps: Windows delivers no signal during an endless join
            thread.join(0.2)


def _plain_paths(*paths) -> None:
    """launch.cmd receives its paths through cmd.exe, which interprets these characters."""
    if sys.platform == "win32" and (bad := [str(p) for p in paths if set("&|<>^%!") & set(str(Path(p).absolute()))]):
        raise TrialError(f"on Windows a path must not contain any of & | < > ^ % !: {', '.join(bad)}")


def _windows_command(argv: list[str]) -> str:
    """Skip cmd AutoRun before it can consume the task file. /s removes the outer quote pair only."""
    if any(set('"%!\r\n') & set(arg) for arg in argv):
        raise TrialError("invalid Windows launcher argument")
    cmd = Path(os.environ["SYSTEMROOT"]) / "System32" / "cmd.exe"
    command = " ".join(f'"{arg}"' for arg in argv)
    return f'"{cmd}" /d /s /c "{command}"'


def read_events(text: str) -> tuple[list[dict], int]:
    """The driver's JSON lines, and how many lines were not JSON objects."""
    rows, bad = [], 0
    for line in text.split("\n"):  # not splitlines: U+2028 may stand in an answer
        if not line.strip():
            continue
        try:
            row = parse(line)
        except TrialError:
            row = None
        if isinstance(row, dict):
            rows.append(row)
        else:
            bad += 1
    return rows, bad


class Run:
    """One team's folder and the launcher processes started in it."""

    def __init__(self, bundle: Path, folder: Path, manifest: dict, *, profile: str, env: dict | None = None,
                 assignment: dict | None = None, manifest_env: str | None = None, lan_only: bool = True,
                 stop: threading.Event | None = None, host_plugins=(), grace_s: float = 0.0) -> None:
        self.bundle, self.folder, self.manifest = Path(bundle).absolute(), folder, manifest
        self.data, self.workspace = clean_folder(folder / "data"), clean_folder(folder / "workspace")
        # what host plugins write: beside the workspace, and new for this run
        self.host, self.grace_s = clean_folder(folder / "host"), grace_s
        self.events, self.observation = self.host / "events.ndjson", self.host / "observation.json"
        places = {"run_id": manifest["run_id"], "manifest": str(folder / "manifest.json"), "host": str(self.host),
                  "events": str(self.events), "observation": str(self.observation), "workspace": str(self.workspace),
                  "bundle": str(self.bundle), "bundle_uri": self.bundle.as_uri()}
        profile += plugin_rows(host_plugins, places, self.workspace)
        target = self.data / "dsh" / "profiles" / "headless"
        target.mkdir(parents=True)
        write_new(target / "cordis.patch.yml", profile)
        # beside the workspace, not in it: a team can read its workspace
        write_json(folder / "manifest.json", manifest)
        extra = dict(env or {})
        if assignment is not None:
            extra["OS_OPTICS_FAREMA"] = json.dumps(assignment, sort_keys=True)
        if manifest_env:
            extra[manifest_env] = str(folder / "manifest.json")
        self.assignment, self.stop = assignment, stop or threading.Event()
        self.env, self.lan_only = environment(folder, extra=extra), lan_only
        self.started = time.monotonic()
        self.processes: list[dict] = []

    def start(self, label: str, task: str, *, resume: str | None = None) -> dict:
        # the task goes through stdin: launch.cmd would interpret some of its characters
        argv = [str(self.bundle / launcher_name()), "--data-dir", str(self.data), "--workspace", str(self.workspace),
                *(["--lan-only"] if self.lan_only else []), "--headless", "--json",
                *(["--session-id", resume] if resume else []), "-"]
        deadline = self.started + self.manifest["wall_limit_us"] / 1e6 + self.grace_s
        # from a file, not a pipe: a launcher that never reads a long task must still meet its limit
        given = write_new(self.folder / f"{label}.task.txt", task)
        begun, utc = time.perf_counter_ns(), time.time_ns() // 1000
        with open(self.folder / f"{label}.stdout.ndjson", "xb") as out, open(given, "rb") as source, \
                open(self.folder / f"{label}.stderr.txt", "xb") as err:
            command = _windows_command(argv) if sys.platform == "win32" else argv
            process = subprocess.Popen(command, cwd=self.folder, env=self.env, stdin=source, stdout=out, stderr=err,
                                       start_new_session=sys.platform != "win32")
            how = _wait(process, deadline, self.stop)
        events, bad = read_events((self.folder / f"{label}.stdout.ndjson").read_text(encoding="utf-8", errors="replace"))
        final = next((e for e in reversed(events) if e.get("type") == "final"), {})
        row = {"label": label, **how, "wall_us": (time.perf_counter_ns() - begun) // 1000, "started_utc_us": utc,
               "session_id": next((e.get("sessionId") for e in events if e.get("type") == "session"), None),
               "resumed": resume, "final_reason": (final.get("reason") or {}).get("kind"), "final_seen": bool(final),
               "tool_calls": [e.get("tool") for e in events if e.get("type") == "tool_call"],
               "tool_results": [e.get("status") for e in events if e.get("type") == "tool_result"],
               "unreadable_lines": bad}
        self.processes.append(row)
        return row

    def host_cpu_us(self) -> int | None:
        values = [p["host_cpu_us"] for p in self.processes]
        return None if not values or None in values else sum(values)


def _controls(root: Path, manifest_env: str | None) -> dict:
    read = reads_manifest(root, manifest_env)
    # naming the variable is not an acknowledgement: only the host's own events show that it applied the manifest
    managed = "unknown" if read else "unsupported"
    return {**dict.fromkeys(("manifest_delivery", "arm_policy", "call_limit", "optical_cpu_meter", "exclusive_cores",
                             "run_observer", "question_handling", "fixed_posts", "reviewer_isolation",
                             "serial_inference"), managed), "clean_workspace": "enforced"}


class FixtureTeam:
    """The rehearsal of one team through the launcher: history, parallel helpers, a tool's return and two handoffs."""

    def __init__(self, name: str, run: Run, model: TrialModel, *, history_bytes: int, seed: str) -> None:
        self.name, self.run, self.model, self.seed = name, run, model, seed
        text, self.marks = history(name, seed, history_bytes)
        lines = text.splitlines()
        write_new(run.workspace / "history.txt", text)
        size = -(-len(lines) // PAGES)
        # absolute: a session bound to a design resolves relative paths in that design's folder
        self.reads = tuple((("read",), {"file_path": str(run.workspace / "history.txt"), "offset": n * size + 1, "limit": size})
                           for n in range(PAGES))
        self.solo = effective_calls(run.manifest) == 1
        self.rounds, self.expect, self.handoffs, self.failed = [], [], [], None

    def round(self, number: int, gate: str, session: str | None) -> str | None:
        started, name, arm = self.model.now_us(), self.name, self.run.manifest["arm"]
        note = material_marker(name, f"handoff-{number}", self.seed)
        lead, again, fresh = f"lead-{number}", f"resumed-{number}", f"successor-{number}"
        # expected from the start: a round that ends early leaves them unproven, not out of the count
        self.expect.append({"actor": lead, "markers": self.marks})
        resumed, successor = ({"from": lead, "to": to, "kind": kind, "markers": [*self.marks, note], "at_us": None,
                               "session_verified": None} for to, kind in (
            (again, "same session, new process"), (fresh, "new session, files only")))
        self.handoffs += [resumed, successor]
        earlier = {p["session_id"] for p in self.run.processes}
        write = Step(((("write",), {"file_path": f"handoff-{number}.md", "content":
                                    f"{note}\nopen question: option one or two\nhistory: history.txt\n"}),), gate=gate)
        steps = [Step(self.reads)]
        if not self.solo:
            helpers = []
            # with the lead's own next request these make as many calls at once as the team may have
            for n in range(1, effective_calls(self.run.manifest)):
                actor = f"helper-{number}-{n}"
                brief = self.model.script(name, actor, Script("Checked.", (Step(self.reads),), final_gate=gate))
                helpers.append((("subagent",), {"name": actor, "description": "Neutral check",
                                                "prompt": f"{brief} Read the rows and report.",
                                                **({"agent_preset": "os-optics-staff"} if arm == "Full" else {})}))
                self.expect.append({"actor": actor, "markers": self.marks})
            steps.append(Step(tuple(helpers)))
        brief = self.model.script(name, lead, Script("The work is written down.", (*steps, write)))
        work = self.run.start(f"round-{number}-work", f"{brief} Neutral rehearsal: read the rows, share the check, "
                              "write the handoff.", resume=session)
        if self._bad(work) or not self._session(work, {session} if session else None, earlier):
            return None
        # the host decides where a bound session's relative path lands, so ask the folder, not the script
        written = [p for p in self.run.workspace.rglob(f"handoff-{number}.md") if p.is_file()]
        if len(written) != 1:
            self.failed = f"round {number}: {len(written)} handoff files"
            return None
        take = (("read",), {"file_path": str(written[0])})
        # the same session in a new process
        brief = self.model.script(name, again, Script("Resumed.", (Step((take,)),)))
        resumed["at_us"] = self.model.now_us()
        row = self.run.start(f"round-{number}-resume", f"{brief} Continue from the handoff.", resume=work["session_id"])
        if self._bad(row):
            return None
        resumed["session_verified"] = self._session(row, {work["session_id"]})
        if self.failed:
            return None
        # a successor with nothing but the files
        brief = self.model.script(name, fresh, Script("Continuing.", (Step((*self.reads, take)),)))
        successor["at_us"] = self.model.now_us()
        earlier |= {p["session_id"] for p in self.run.processes}
        row = self.run.start(f"round-{number}-successor", f"{brief} Take over from the files.")
        if self._bad(row):
            return None
        successor["session_verified"] = self._session(row, None, earlier)
        if self.failed:
            return None
        self.rounds.append({"round": number, "started_us": started, "wall_us": self.model.now_us() - started})
        return work["session_id"]

    def _session(self, row: dict, wanted: set | None, earlier=()) -> bool:
        """Whether the process worked in the session it was given, or in one that no process had before."""
        right = row["session_id"] in wanted if wanted else row["session_id"] not in earlier
        if not right:
            self.failed = f"{row['label']}: session {row['session_id']} is {'another one' if wanted else 'not a new one'}"
        return right

    def _bad(self, row: dict) -> bool:
        if row["ended"] == "exited" and row["exit_code"] == 0 and row["session_id"]:
            return False
        self.failed = f"{row['label']}: {row['ended']}, exit {row['exit_code']}"
        return True


def rehearse(bundle, out, *, teams: int = 1, arm: str = "B1", rounds: int = 1, max_calls: int = 4,
             history_bytes: int = 65_536, manifest_env: str | None = None, trial_id: str = "launcher-rehearsal",
             wall_limit_s: int = 300, host_plugins=(), meter: str = "manual", numerical_job=None) -> dict:
    """Run ``teams`` real launcher processes at once against the fixture and write the evidence into ``out``. The last three
    options are for a host that reads the manifest: rows of its profile, who measures optical CPU, and one command (a list)
    that the team runs as a metered job."""
    if not 1 <= teams <= MAX_TEAMS or rounds < 1 or not 1024 <= history_bytes <= 160_000:
        raise TrialError(f"1 to {MAX_TEAMS} teams, at least one round, 1024 to 160000 bytes of history")
    if manifest_env is not None and not TOKEN.fullmatch(manifest_env):
        raise TrialError("the manifest variable is not a name")
    _plain_paths(bundle, out)
    bundle = Path(bundle).absolute()
    identity, stop = inspect_bundle(bundle), threading.Event()
    if reads_manifest(bundle, manifest_env):
        return managed.rehearse(bundle, out, identity=identity, stop=stop, teams=teams, arm=arm, rounds=rounds,
                                max_calls=max_calls, history_bytes=history_bytes, manifest_env=manifest_env,
                                trial_id=trial_id, wall_limit_s=wall_limit_s, host_plugins=host_plugins, meter=meter,
                                numerical_job=numerical_job)
    if host_plugins or meter != "manual" or numerical_job:
        raise TrialError("host plugins, a meter and numerical jobs need a host that reads the manifest variable")
    out, launch_id = clean_folder(out), launch_name(trial_id)
    with TrialModel() as model:
        profile = FIXTURE_PROFILE.format(base_url=model.base_url, key=FIXTURE_KEY, model=MODEL_ID, context=262_144)
        members = []
        for name in (f"t{n}" for n in range(1, teams + 1)):
            manifest = make_manifest(f"{launch_id}-{name}", arm=arm, max_calls=max_calls, wall_limit_us=wall_limit_s * 10**6)
            run = Run(bundle, clean_folder(out / name), manifest, profile=profile, env={FIXTURE_KEY: "fixture"},
                      assignment=ASSIGNMENT[arm], manifest_env=manifest_env, stop=stop)
            members.append(FixtureTeam(name, run, model, history_bytes=history_bytes, seed=launch_id))
        total = sum(effective_calls(m.run.manifest) for m in members)
        for number in range(1, rounds + 1):
            model.gate(f"all-{number}", total, GATE_S)

        def drive(member: FixtureTeam) -> None:
            session = None
            for number in range(1, rounds + 1):
                try:
                    session = member.round(number, f"all-{number}", session)
                except (OSError, TrialError) as error:
                    member.failed = f"round {number}: {type(error).__name__}: {error}"
                if member.failed:
                    return

        with _stoppable(stop):
            _join([threading.Thread(target=drive, args=(m,)) for m in members])
        calls = model.calls()
    evidence = [{"team": m.name, "manifest": m.run.manifest, "rounds": m.rounds, "expect": m.expect,
                 "handoffs": m.handoffs, "questions": None, "host_cpu_us": m.run.host_cpu_us(),
                 "processes": m.run.processes, "workspace_id": str(m.run.workspace.resolve()),
                 "controls": _controls(bundle, manifest_env)} for m in members]
    write_ndjson(out / "calls.ndjson", calls)
    write_json(out / "evidence.json", evidence)
    document = report.build(trial_id, synthetic=True, teams=evidence, calls=calls, host={
        "kind": "launcher", "launcher_ran": any(p["session_id"] for m in members for p in m.run.processes),
        "bundle": identity, "assignment": ASSIGNMENT[arm], "model": "fixture on loopback",
        "manifest_variable": manifest_env, "driver_names_variable": reads_manifest(bundle, manifest_env),
        "errors": [f"{m.name}: {m.failed}" for m in members if m.failed]})
    write_json(out / "report.json", document)
    return document


def launch(bundle, out, manifests, *, deployment: str, provider_patch, task: str, pass_env=(),
           manifest_env: str | None = None, assignment: dict | None = None, lan_only: bool = True,
           host_plugins=()) -> dict:
    """Start one launcher per manifest with the operator's own provider configuration and one plain task. The driver
    sees processes, not model calls: import the service's record of them with the ``report`` command."""
    if not manifests or len(manifests) > MAX_TEAMS or not task.strip():
        raise TrialError(f"1 to {MAX_TEAMS} manifests and a task")
    if len({m["run_id"] for m in manifests}) != len(manifests):
        raise TrialError("every team needs its own run_id")
    if manifest_env is not None and not TOKEN.fullmatch(manifest_env):
        raise TrialError("the manifest variable is not a name")
    if missing := [n for n in pass_env if n not in os.environ]:
        raise TrialError(f"not set in this environment: {', '.join(missing)}")
    _plain_paths(bundle, out)
    bundle = Path(bundle).absolute()
    identity, stop, errors = inspect_bundle(bundle), threading.Event(), []
    profile = Path(provider_patch).read_text(encoding="utf-8-sig")
    out = clean_folder(out)
    # whether the trial is a rehearsal shows in the calls: the fixture marks its own
    env, reads = {name: os.environ[name] for name in pass_env}, reads_manifest(bundle, manifest_env)
    nearest = MANAGED_ASSIGNMENT if reads else ASSIGNMENT
    runs = [Run(bundle, clean_folder(out / f"t{n}"), manifest, profile=profile, env=env,
                # with an assignment of its own the host derives the team policy from it
                assignment=assignment if assignment is not None or "assignment" in manifest else nearest[manifest["arm"]],
                manifest_env=manifest_env,
                lan_only=lan_only, stop=stop, host_plugins=host_plugins, grace_s=MANAGED_GRACE_S if reads else 0.0)
            for n, manifest in enumerate(manifests, 1)]

    def drive(name: str, run: Run) -> None:
        try:
            run.start("run", task)
        except (OSError, ValueError) as error:
            errors.append(f"{name}: {type(error).__name__}: {error}")

    start = time.perf_counter_ns()
    with _stoppable(stop):
        _join([threading.Thread(target=drive, args=(f"t{n}", run)) for n, run in enumerate(runs, 1)])
    seen = {f"t{n}": managed.measured(run, "run") for n, run in enumerate(runs, 1)} if reads else {}
    evidence = [{"team": f"t{n}", "manifest": run.manifest, "rounds": [], "expect": [], "handoffs": [], "questions": None,
                 "host_cpu_us": run.host_cpu_us(), "processes": run.processes,
                 "workspace_id": str(run.workspace.resolve()), "controls": _controls(bundle, manifest_env) |
                 {k: v["state"] for k, v in seen.get(f"t{n}", {"controls": {}})["controls"].items()}}
                for n, run in enumerate(runs, 1)]
    write_json(out / "evidence.json", evidence)
    host = {"kind": "launcher", "bundle": identity, "manifest_variable": manifest_env, "errors": sorted(errors),
            "assignment": {f"t{n}": run.assignment for n, run in enumerate(runs, 1)},
            "launcher_ran": any(p["session_id"] for r in runs for p in r.processes),
            "driver_names_variable": reads, "runs": {name: [row] for name, row in seen.items()},
            "wall_us": (time.perf_counter_ns() - start) // 1000}
    write_json(out / "host.json", host | {"deployment": deployment, "synthetic": False})
    return {"deployment": deployment, "host": host, "teams": evidence}
