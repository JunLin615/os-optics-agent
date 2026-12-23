"""Trials through the existing portable launcher: ``launch.sh`` or ``launch.cmd --headless --json``.

The launcher is used as a client would use it. Each team gets its own data folder, workspace, home and environment.
``rehearse`` answers with the fixture model on loopback. ``launch`` starts an operator's own configuration. Neither
changes the launcher, a prompt or a default. A control the launcher does not have is reported as unsupported.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import report
from .mock_model import MODEL_ID, Script, Step, TrialModel, material_marker
from .records import (TOKEN, TrialError, clean_folder, effective_calls, make_manifest, parse, read_json, write_json,
                      write_ndjson, write_new)
from .rehearsal import history
from .schedule import MAX_TEAMS

LAUNCHERS = {"win32": "launch.cmd"}
DRIVER = "app/composition/os-optics-headless.mjs"
#: The nearest assignment the current host knows (docs/en/farema.md). It is not the arm's policy: posts, permissions and
#: limits of a run manifest need a host that reads one.
ASSIGNMENT = {"B0": {"team_arch": "off"}, "B1": {"team_arch": "conventional_ma"}, "Full": {}}
#: The variables a run inherits. No credential, proxy or agent setting of the caller reaches it.
KEPT = ("PATH", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS")
FIXTURE_KEY = "OSO_TRIAL_FIXTURE_KEY"
PAGES = 4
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


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_bundle(root) -> dict:
    """What is about to run: the portable folder's own build record and the digests of the files that start a run."""
    root = Path(root).absolute()
    name = LAUNCHERS.get(sys.platform, "launch.sh")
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
            "sha256": {n: _digest(root / n) for n in needed}}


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


def _end_group(process: subprocess.Popen) -> None:
    """End the launcher and everything in its process group: ask first, then kill."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
        return
    for sig, grace_s in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 0.0)):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            return
        end = time.monotonic() + grace_s
        # WNOWAIT leaves the exit status for _wait. The kill follows even then: a child may have stayed in the group
        while time.monotonic() < end and not os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
            time.sleep(0.05)


def _wait(process: subprocess.Popen, deadline: float) -> tuple[str, int | None, int | None]:
    """How the process ended, its exit code and the CPU of it and the children it waited for (null on Windows)."""
    ended = "exited"
    if sys.platform == "win32":
        try:
            process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            ended = "wall limit"
            _end_group(process)
            process.wait()
        return ended, process.returncode, None
    while True:
        pid, status, usage = os.wait4(process.pid, os.WNOHANG)
        if pid:
            process.returncode = os.waitstatus_to_exitcode(status)
            return ended, process.returncode, round((usage.ru_utime + usage.ru_stime) * 1e6)
        if ended == "exited" and time.monotonic() >= deadline:
            ended = "wall limit"
            _end_group(process)
        time.sleep(0.02)


def read_events(text: str) -> tuple[list[dict], int]:
    """The driver's JSON lines, and how many lines were not JSON objects."""
    rows, bad = [], 0
    for line in text.splitlines():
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
                 assignment: dict | None = None, manifest_env: str | None = None, lan_only: bool = True) -> None:
        self.bundle, self.folder, self.manifest = Path(bundle).absolute(), folder, manifest
        self.data, self.workspace = clean_folder(folder / "data"), clean_folder(folder / "workspace")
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
        self.env, self.lan_only = environment(folder, extra=extra), lan_only
        self.started = time.monotonic()
        self.processes: list[dict] = []

    def start(self, label: str, task: str, *, resume: str | None = None) -> dict:
        name = LAUNCHERS.get(sys.platform, "launch.sh")
        # the task goes through stdin: launch.cmd would interpret some of its characters
        argv = [str(self.bundle / name), "--data-dir", str(self.data), "--workspace", str(self.workspace),
                *(["--lan-only"] if self.lan_only else []), "--headless", "--json",
                *(["--session-id", resume] if resume else []), "-"]
        deadline = self.started + self.manifest["wall_limit_us"] / 1e6
        begun = time.monotonic_ns()
        with open(self.folder / f"{label}.stdout.ndjson", "xb") as out, open(self.folder / f"{label}.stderr.txt", "xb") as err:
            process = subprocess.Popen(argv, cwd=self.folder, env=self.env, stdin=subprocess.PIPE, stdout=out, stderr=err,
                                       start_new_session=sys.platform != "win32")
            try:
                process.stdin.write(task.encode())
                process.stdin.close()
            except OSError:
                pass  # it ended before reading its task: the exit code and stderr say why
            ended, code, cpu = _wait(process, deadline)
        events, bad = read_events((self.folder / f"{label}.stdout.ndjson").read_text(encoding="utf-8", errors="replace"))
        final = next((e for e in reversed(events) if e.get("type") == "final"), {})
        row = {"label": label, "ended": ended, "exit_code": code, "wall_us": (time.monotonic_ns() - begun) // 1000,
               "host_cpu_us": cpu, "session_id": next((e.get("sessionId") for e in events if e.get("type") == "session"), None),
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
        lead = f"lead-{number}"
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
        self.expect.append({"actor": lead, "markers": self.marks})
        if self._bad(work):
            return None
        # the host decides where a bound session's relative path lands, so ask the folder, not the script
        written = [p for p in self.run.workspace.rglob(f"handoff-{number}.md") if p.is_file()]
        if len(written) != 1:
            self.failed = f"round {number}: {len(written)} handoff files"
            return None
        take = (("read",), {"file_path": str(written[0])})
        # the same session in a new process
        again = f"resumed-{number}"
        brief = self.model.script(name, again, Script("Resumed.", (Step((take,)),)))
        row = self.run.start(f"round-{number}-resume", f"{brief} Continue from the handoff.", resume=work["session_id"])
        self.handoffs.append({"from": lead, "to": again, "kind": "same session, new process", "markers": [*self.marks, note]})
        if self._bad(row):
            return None
        # a successor with nothing but the files
        fresh = f"successor-{number}"
        brief = self.model.script(name, fresh, Script("Continuing.", (Step((*self.reads, take)),)))
        row = self.run.start(f"round-{number}-successor", f"{brief} Take over from the files.")
        self.handoffs.append({"from": lead, "to": fresh, "kind": "new session, files only", "markers": [*self.marks, note]})
        if self._bad(row):
            return None
        self.rounds.append({"round": number, "started_us": started, "wall_us": self.model.now_us() - started})
        return work["session_id"]

    def _bad(self, row: dict) -> bool:
        if row["ended"] == "exited" and row["exit_code"] == 0 and row["session_id"]:
            return False
        self.failed = f"{row['label']}: {row['ended']}, exit {row['exit_code']}"
        return True


def rehearse(bundle, out, *, teams: int = 1, arm: str = "B1", rounds: int = 1, max_calls: int = 4,
             history_bytes: int = 65_536, manifest_env: str | None = None, trial_id: str = "launcher-rehearsal",
             wall_limit_s: int = 300) -> dict:
    """Run ``teams`` real launcher processes at once against the fixture and write the evidence into ``out``."""
    if not 1 <= teams <= MAX_TEAMS or rounds < 1 or not 1024 <= history_bytes <= 160_000:
        raise TrialError(f"1 to {MAX_TEAMS} teams, at least one round, 1024 to 160000 bytes of history")
    if manifest_env is not None and not TOKEN.fullmatch(manifest_env):
        raise TrialError("the manifest variable is not a name")
    bundle = Path(bundle).absolute()
    identity = inspect_bundle(bundle)
    out = clean_folder(out)
    with TrialModel() as model:
        profile = FIXTURE_PROFILE.format(base_url=model.base_url, key=FIXTURE_KEY, model=MODEL_ID, context=262_144)
        members = []
        for name in (f"t{n}" for n in range(1, teams + 1)):
            manifest = make_manifest(f"{trial_id}-{name}", arm=arm, max_calls=max_calls, wall_limit_us=wall_limit_s * 10**6)
            run = Run(bundle, clean_folder(out / name), manifest, profile=profile, env={FIXTURE_KEY: "fixture"},
                      assignment=ASSIGNMENT[arm], manifest_env=manifest_env)
            members.append(FixtureTeam(name, run, model, history_bytes=history_bytes, seed=trial_id))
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

        threads = [threading.Thread(target=drive, args=(m,)) for m in members]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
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
           manifest_env: str | None = None, assignment: dict | None = None, lan_only: bool = True) -> dict:
    """Start one launcher per manifest with the operator's own provider configuration and one plain task. The driver
    sees processes, not model calls: import the service's record of them with the ``report`` command."""
    if not manifests or len(manifests) > MAX_TEAMS or not task.strip():
        raise TrialError(f"1 to {MAX_TEAMS} manifests and a task")
    if len({m["run_id"] for m in manifests}) != len(manifests):
        raise TrialError("every team needs its own run_id")
    if missing := [n for n in pass_env if n not in os.environ]:
        raise TrialError(f"not set in this environment: {', '.join(missing)}")
    bundle = Path(bundle).absolute()
    identity = inspect_bundle(bundle)
    profile = Path(provider_patch).read_text(encoding="utf-8")
    out = clean_folder(out)
    env = {name: os.environ[name] for name in pass_env}
    runs = [Run(bundle, clean_folder(out / f"t{n}"), manifest, profile=profile, env=env, assignment=assignment,
                manifest_env=manifest_env, lan_only=lan_only) for n, manifest in enumerate(manifests, 1)]
    start = time.monotonic_ns()
    threads = [threading.Thread(target=run.start, args=("run", task)) for run in runs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    evidence = [{"team": f"t{n}", "manifest": run.manifest, "rounds": [], "expect": [], "handoffs": [], "questions": None,
                 "host_cpu_us": run.host_cpu_us(), "processes": run.processes,
                 "workspace_id": str(run.workspace.resolve()), "controls": _controls(bundle, manifest_env)}
                for n, run in enumerate(runs, 1)]
    write_json(out / "evidence.json", evidence)
    host = {"kind": "launcher", "bundle": identity, "assignment": assignment, "manifest_variable": manifest_env,
            "launcher_ran": any(p["session_id"] for r in runs for p in r.processes),
            "driver_names_variable": reads_manifest(bundle, manifest_env), "wall_us": (time.monotonic_ns() - start) // 1000}
    write_json(out / "host.json", host | {"deployment": deployment, "synthetic": False})
    return {"deployment": deployment, "host": host, "teams": evidence}
