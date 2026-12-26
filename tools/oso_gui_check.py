"""Packaged-GUI acceptance check: the real built bundle, its real workbench and its real pinned Viewer, in Chromium.

    python tools/oso_gui_check.py (--archive OSO-...tar.gz|zip | --bundle DIR) --out DIR [--work DIR]
                                  [--case beam-expander] [--log-thumbnails] [--headed]

Needs Playwright for Python and its Chromium (``pip install playwright==<tools.playwright of
.github/distribution-hosts.json>`` and ``python -m playwright install --with-deps chromium``); everything else is the standard library and the bundle itself. Nothing here needs a real
model or credential: the model is the scripted loopback mock of tools/oso_mock_model.py.

What it does, each step PASS, FAIL or SKIP with what was expected and what was observed:

  first-run     before anything else, the app on its fresh data folder with no model: the workbench's Start view
                shows by itself and follows the runtime's appearance (English/Chinese x light/dark set through
                Settings -> General; its colours and its pixels are light in Light and dark in Dark) and the Viewer
                follows too; the data folder is then put back as it was, so the next steps start fresh again
  launch        unpack the archive under a path with a space and Chinese characters, preseed a fresh profile with
                the mock model (the web profile's cordis.patch.yml and data/dsh/.env, as Settings -> Models would
                save it), put a Kit case in a fresh workspace as its delivered Project, start the launcher
                (--no-browser) and require the embedded Viewer
  project       run the case with ``os-optics-kit live run`` (the Live page's case, results and activity) and record
                it in the workspace design tree with ``os-optics-kit node commit``, through the bundle's bin/ tools
  first-open    open the launcher's URL in a fresh browser: with no user action the workbench is bound to a Session
                in the launched workspace (which the launcher registered), in Command Center (no stored view choice,
                and the Live document laid out so),
                and its connected Viewer's Live page is scoped to that new conversation and waits for its first
                visualization (window.__live.scope() state "waiting", nothing featured, "targets met" shows "—"):
                neither the delivered Project nor the project step's run (no conversation) is shown as this design
  viewer-embedded  the framed Viewer is the launcher's, connected and authenticated, and the browser blocked none of
                its responses
  brand         no DeepSeek Harness brand in the workbench chrome, in English/light and Chinese/dark: none of the
                runtime's own fallback brand strings (sidebar build name, empty-conversation headline, Preview badge)
                and none of its DeepSeek data-sharing or chat-import rows in Settings -> General, all read from the
                bundled runtime's dictionaries in every language they hold; no fish logo (its path or viewBox, read
                from the bundled runtime) anywhere in the page
  agent-presets Settings -> Agent presets, in English/light and Chinese/dark, names OS Optics and never the runtime
                (os-optics-harness#8): no visible text of the section, nor of Creator mode's guide, shows DSH,
                DeepSeek Harness or the runtime's comparison with "DeepSeek Chat on the web" (its own Chat mode text,
                read from the bundled runtime in every language), and the section and Creator mode's card name OS
                Optics. When the bundle's workbench plugin predates the copy that fixes it (os-optics-harness#154, read
                from the bundled plugin), what it finds is recorded as a KNOWN failure of that issue: labelled, with its
                evidence, and not counted in the exit status, since only a re-pin of the harness fixes it
  workbench     the Live page in the Viewer frame, the one composer; one brief through the composer reaches the mock's
                final answer
  policy        one OS Optics policy: the new Autonomous Session's first model request already offers the Agent Teams
                task tools and its model menu showed Agent teamwork on before it; the packaged composition (dsh
                --dump-config with the launcher's overlays) takes the delegation depth and the parallel tool calls per
                step from the workbench plugin's own bundle layer (Settings -> Subagent / Agent loop), patched by no
                later layer
  progress      the model request carries the progress-updates section; a scripted reply with an update and a tool
                call, then the final answer: the update stays above the final answer once the turn has folded, in
                Command Center, Engineering View and Chat Only
  agent-live    the ordinary path: the scripted model's tool call runs ``os-optics project run --progress json
                --out-dir ...`` (no ``live run``, no case named, no publication by the check) through the agent's own
                shell tool (``bash``/``pwsh``, in the agent's sandbox, with the launcher's environment: the check sets
                no Live channel for it) on a second Project in the delivered folder; the host publishes the finished
                run by itself, and the already-open Viewer, not reloaded, learns of a new run of a case this
                conversation published and its 3D stage draws that run's bench (the Live page's and the renderer's
                state; before/after pixels are recorded only: the stage animates); the run is recorded for that
                conversation (``live case list`` sessions) and the Live page's scope is "own" with that case
  attribution   a second conversation B in the same workspace: its Live page waits (A's case never featured); B's
                agent publishes another case, which B features with its own "targets met"; back in A, A's case and
                A's count return in the same Viewer document (no reload); back in B, B's case
  prefs-*       English/light, English/dark, Chinese/light, Chinese/dark set through Settings -> General (Language,
                Appearance) as a user does; each time the workbench's own setting (its diagnostics, <html lang>)
                and the Viewer document inside the iframe (data-os-optics-theme, lang, data-host-prefs) must agree,
                and the Live page's 3D stage must be light in Light and dark in Dark in the window's pixels;
                the activity chart is where the Live page's layout puts it: always shown in the presentation layout;
                in the embedded workspace layout (diagnostics on demand) the diagnostics drawer is collapsed as the
                page comes and opening it with its control (#diagbtn) shows the chart (the check closes it again);
                a screenshot shows the design tree, the status text, a chart and the conversation
  engine-classic  the engine's classic page inside the workbench Viewer, opened as a user does from the Live page
                (key A: the Live page's Inspect overlay, or with an older Kit the Viewer frame itself): the classic
                page's engine frame is the bundled engine theming its own 3D scene (data-scene-theme "engine",
                <html data-os-optics-theme-applied> = the workbench's Appearance) and its pixels are light in Light and
                dark in Dark, at once, after switching the Appearance twice in place, back on the Live page (Escape;
                the Live stage's pixels too) and after reopening it
  running       a held run (the mock answers only when released): language and theme switched while it runs; the run
                keeps running and is not restarted, the composer draft survives, the Viewer keeps its document, its
                selected design-tree node and its camera mode
  sessions      a second workspace and Session: its brief's answer only, never the first one's, and never the first
                workspace's Viewer or result (no Viewer, or a Live page scoped to its own conversation with none of the
                first workspace's cases); back to the first Session: its own answer, its Viewer and its selected node
  navigation    the workbench is the runtime's Conversation seat, so it shows by itself (the check never clicks an OS
                Optics entry) within a few seconds of: a click on the active Session's row, New session and New
                session again (the blank Session reused), New session in another workspace whose stored view is Chat
                Only (Chat Only, no Viewer frame), a Session row after the Plugins page (which stays until then) and a
                reload; each time with one composer and the workspace's own view, and within one workspace the same
                Viewer frame and document
  chat-only     the first workspace, whose Viewer runs, in Chat Only: a reload, and a reload whose session/list answer
                is held so that the page does not yet know its workspace, attach no frame and send no request to the
                Viewer's origin, counted from the navigation on; back in Command Center one Viewer frame, one Live
                page drawing
  error         the mock drops one connection: the conversation shows a readable failure and the composer offers
                Continue; Continue completes the run
  scale         a browser that runs at scale 1.5 and 2 (not OS display scaling): the Viewer is drawn over its whole
                frame, with screenshots
  restart       the launcher is stopped and started again on the same data folder; a fresh browser profile (English,
                light system preferences) gets the Chinese/dark preference from the host, and the Viewer follows;
                reconnected, the Live stage and the engine's classic page are dark in pixels too

The steps of the per-conversation Live scope (first-open, agent-live, attribution, sessions), workbench navigation and
policy rest on the OS Optics contracts of the bundled Harness and Kit (Live ``scope()``, the workbench as the
Conversation seat, the policy's bundle defaults and Team mode, the progress-updates section): a bundle without them
fails those steps by name, never passes them.

A language switch counts once the Settings dialog, its Language selector, <html lang> and the host locale agree and stay
so; every state on the way is recorded (language_switches). After each step, whatever its outcome, Settings are closed,
and after a failed one the look it started from is set again, so one slow switch fails one step.

Writes <out>/gui-check.json and <out>/gui-check.md (build, platform, steps, expected, observed, screenshot names, each
step's browser console errors (deeper stacks with OSO_GUI_STACK_LIMIT), passed or not, its seconds, its longest
waits, the runner's pace before and after it and a Viewer reload during it, so that a slow runner can be told from a
hang; a step reads PASS, FAIL, SKIP or KNOWN) and the screenshots. No secret
is written: the launcher's sign-in link is never logged or stored, the mock's key is a fixed placeholder and the
request log keeps only the length of the Authorization header. Exit status 0 when no step failed (a KNOWN step is
reported, not counted).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oso_mock_model  # noqa: E402
import oso_smoke  # noqa: E402

WINDOWS = sys.platform == "win32"
VIEWPORT = {"width": 1400, "height": 860}
MOCK_PROVIDER = "os-optics-mock"
MOCK_KEY_ENV = "OSO_GUI_MOCK_API_KEY"
MOCK_KEY = "mock-not-a-secret"
#: The Preview Notice version the pinned runtime acknowledges (dsh-client-ui-settings-models onboarding copy), as the
#: harness's own browser tests preseed it (test/harness/runtime.mjs), so the first page is the workbench.
WELCOME_NOTICE_VERSION = "2026-09-28.1"
FALLBACK_CASE = "expansion-focus"  # catalog-free, also a Keplerian beam expander
DEFAULT_TIMEOUT_S = 30.0
#: A Playwright action's time limit, a screenshot's at browser scale 1 included (times TIME_SCALE; new_context).
ACTION_TIMEOUT_S = 30.0
#: Every wait is multiplied by this (OSO_GUI_TIME_SCALE; the hosted Windows runner renders WebGL in software and
#: needs about twice as long). A wait still ends as soon as its condition holds.
TIME_SCALE = max(1.0, float(os.environ.get("OSO_GUI_TIME_SCALE") or 1))

#: The runtime's own labels of the controls the check uses, per active language (observed on DSH 0.2.2-rc.5 and, under
#: the same dictionary keys, on 0.3.0-rc.2; re-read them from the pinned runtime's dictionaries when versions.lock.json
#: "dsh" moves:
#: dsh-client-ui-settings-general, dsh-client-ui-theme, dsh-client-locale, dsh-client-ui-conversation,
#: dsh-client-ui-chat, dsh-client-ui-workspace).
LABELS = {
    "en": {"settings": "Settings", "general": "General", "light": "Light", "dark": "Dark", "language": "Language",
           "continue": "Continue generating", "turn_error": "This turn failed", "stop": "Stop generating",
           "new_session": "New session in {name}", "plugins": "Plugins", "team_on": "On",
           "agent_presets": "Agent presets"},
    "zh": {"settings": "设置", "general": "通用设置", "light": "浅色", "dark": "深色", "language": "语言",
           "continue": "继续生成", "turn_error": "本轮运行失败", "stop": "停止生成",
           "new_session": "在“{name}”中新建会话", "plugins": "插件", "team_on": "开启",
           "agent_presets": "Agent 预设"},
}
#: The ``plugins`` row (dsh-client-ui-plugin-manager ``panel``) and the model menu's Agent teamwork state
#: (dsh-client-ui-agent-team ``mode.on``) were read from @deepseek-ai/dsh 0.3.0-rc.2's dictionaries too, and so was
#: ``agent_presets``, the Settings section's nav label and heading (dsh-client-ui-agent-preset ``nav``).
LANGUAGE_OPTION = {"en": "English", "zh": "中文"}
VIEWER_LOCALE = {"en": "en", "zh": "zh-CN"}
LOOKS = (("en", "light"), ("en", "dark"), ("zh", "light"), ("zh", "dark"))

#: A language switch is over once everything that shows the language says the same (language_problems) for
#: LANGUAGE_STABLE_S; a starved hosted runner has needed more than 38 s to get there (#30), so the wait allows
#: LANGUAGE_SWITCH_S (times TIME_SCALE). It ends as soon as its condition holds.
LANGUAGE_STABLE_S = 1.0
LANGUAGE_SWITCH_S = 60.0
#: The runtime shows a language choice at once and writes it to the profile afterwards; a settings reload before the
#: write lands (the runtime reloads them after any other settings change, the theme too) shows the stored, older
#: language until it does, and the page then changes back (#30). So a page that leaves the language it was set to is
#: given LANGUAGE_RETURN_S (times TIME_SCALE) to come back by itself: a reversion that settles back is kept, with its
#: timings, as a warning of the step; one that does not come back fails it.
LANGUAGE_RETURN_S = 30.0
#: After a switch the check also waits (bounded, advisory) until the profile's settings hold the new language, so that
#: its next settings change reloads the new one, and records how long the write took (the window in which a user's
#: next change would show the older language).
LANGUAGE_STORE_S = 20.0

#: What the OS Optics chrome must never show of the runtime's own brand and DeepSeek services, as (where, runtime
#: package, dictionary key); the strings themselves are read from the bundled runtime's dictionaries, in every language
#: they hold, so a re-pin re-reads them (keys observed on @deepseek-ai/dsh 0.3.0-rc.2). "page": nowhere in the
#: workbench page (the Viewer frame is the Kit's); "badge": no element whose own text is it; "settings": not in
#: Settings -> General. The runtime draws the first three when no plugin fills its brand slots (sidebar.brand.name,
#: conversation.content's headline); the last four are rows the identity overlay leaves out.
BRAND_KEYS = (
    ("page", "dsh-client-locale", "brand.localBuild"),
    ("page", "dsh-client-ui-conversation", "hero.headline"),
    ("badge", "dsh-client-ui-conversation", "hero.preview"),
    ("settings", "dsh-client-ui-settings-session-log", "title"),
    ("settings", "dsh-client-ui-settings-session-log", "description"),
    ("settings", "dsh-deepseek-chat-import", "settings.title"),
    ("settings", "dsh-deepseek-chat-import", "settings.description"),
)
#: The runtime's fish logo (the fallback of sidebar.brand.mark and conversation.hero.brand.mark): its package and the
#: names of its viewBox and path constants (observed on @deepseek-ai/dsh 0.3.0-rc.2), read from the bundled runtime.
FISH_SOURCE = ("dsh-client-ui-primitives", "FISH_LOGO_VIEWBOX", "FISH_LOGO_PATH")
RUNTIME_SCOPE = ("app", "node_modules", "@deepseek-ai")

#: Settings -> Agent presets (the agent-presets step, JunLin615/os-optics-harness#8): the runtime's section speaks for
#: the runtime ("Customize DSH through conversation", Chat mode "close to DeepSeek Chat on the web"); the workbench
#: plugin shows OS Optics copy over it since os-optics-harness#154. What its visible text must never show, as (what,
#: pattern), matched against whitespace-normalised text: "dsh-doc", a skill's name, is not the product. Besides these,
#: the runtime's own text of PRESET_RUNTIME_KEYS (read from the bundled runtime in every language it holds) must not be
#: shown either.
PRESET_FORBIDDEN = (
    ("the runtime's name DSH", re.compile(r"(?<![A-Za-z0-9])DSH(?![A-Za-z0-9])")),
    ("the runtime's name DeepSeek Harness", re.compile(r"DeepSeek\s*Harness", re.IGNORECASE)),
    ("the comparison with DeepSeek Chat on the web", re.compile(r"DeepSeek\s*Chat\s+on\s+the\s+web|DeepSeek\s*网页端",
                                                                 re.IGNORECASE)),
)
#: The runtime package of the section and its dictionary keys whose text compares Chat mode with the vendor's web chat
#: (observed on @deepseek-ai/dsh 0.3.0-rc.2).
PRESET_PACKAGE = "dsh-client-ui-agent-preset"
PRESET_RUNTIME_KEYS = ("presetChatDescription",)
#: The product's name, which the section and Creator mode's card must show.
PRODUCT_WORDING = "OS Optics"
#: The workbench plugin carries the preset copy (os-optics-harness#154) when its built client (lib/client.js of the
#: bundled plugin tarball) holds one of these: the function that installs it, the label of its slot registrations.
PRESET_COPY_MARKERS = ("installPresetCopy", "agent-preset copy")
PRESET_COPY_ISSUE = ("JunLin615/os-optics-harness#8: fixed in the workbench plugin by os-optics-harness#154, which the "
                     "bundle's pinned harness (versions.lock.json harness.commit) does not contain; a re-pin of the "
                     "harness at a joint release fixes it")

#: The agent-driven Live run (agent-live): the shell tools the scripted model asks for, first offered first (the
#: runtime offers ``bash`` on POSIX and ``pwsh`` on Windows), the second Project it runs (a catalog-free Kit case,
#: so the stage shows a design other than the one already on it) and its Live case.
AGENT_SHELL_TOOLS = ("bash", "pwsh")
#: The runtime's model tool that binds a conversation to a requirement and solution (os-optics-harness
#: design-binding-contract.ts REQUIREMENT_TOOL, and its earlier name DESIGN_TOOL). In a workspace that already has
#: requirements an unbound conversation runs read-only until its lead chooses one (the requirement-choice gate), so a
#: scripted turn that writes chooses first: agent-live continues the project step's requirement (its tree holds the
#: committed node), attribution's Session B starts a new one of its own.
REQUIREMENT_TOOLS = ("requirement", "design")
ATTRIBUTION_REQUIREMENT = {"name": "Attribution B", "statement": "A second design of the packaged-GUI check, made by "
                           "Session B in the first workspace: the catalog-free beam expander, run live."}
AGENT_LIVE_CASE = "ideal-lens-focus"
#: The Project's name in the delivered folder and its run folder. The Live case of its ordinary run is the one the
#: host's publication gives it (the Kit's own key for the Project), read from the Live page (published_cases).
AGENT_LIVE_KEY = "agent-live"
#: The attribution step: a second conversation (Session B) of the first workspace publishes its own Live case, a
#: catalog-free design other than the first conversation's.
ATTRIBUTION_CASE = FALLBACK_CASE
ATTRIBUTION_KEY = "attribution-b"

#: Workbench navigation (the workbench is the runtime's Conversation seat): after a navigation the check lets the
#: runtime settle this long (the old follower re-selected the workbench up to 2 s later), then the workbench must show
#: within NAV_WITHIN_S, with no click on any OS Optics entry.
NAV_SETTLE_S = 2.5
#: The runtime's call that tells a page its Sessions and their folders (chat-only holds its answer).
SESSION_LIST_ROUTE = "**/api/session/list"
NAV_WITHIN_S = 5.0
#: New session creates (or reuses) a Session before the workbench can show it: a starved hosted runner has needed 19 s
#: for that (#30). A New session landing may take this long (times TIME_SCALE); one past NAV_WITHIN_S is a warning.
NEW_SESSION_WITHIN_S = 20.0

#: The product defaults the workbench plugin's own bundle patch (os-optics-harness packages/dsh-plugin-os-optics
#: cordis.patch.yml, generated from src/policy.ts TUNING: deployment tuning, not constitution) gives the runtime's
#: Settings rows: (row id, config key) -> value. Re-read them from src/policy.ts when versions.lock.json "harness"
#: moves the tuning. The values come from the bundle layer, below the profile, so Settings can change and reset them.
POLICY_PLUGIN = "@os-optics/dsh-plugin-os-optics"
POLICY_TUNING = {("subagent", "maxDepth"): 3, ("agent-loop", "maxParallelToolCalls"): 16}


class CheckFailed(Exception):
    pass


#: The page whose event loop a wait runs (set_pump): with Playwright's sync API, route handlers and other browser
#: events are only served while the script is inside a Playwright call, so a wait must not sleep outside one.
_PUMP: list = []


def set_pump(page) -> None:
    _PUMP[:] = [page]


def _pause(seconds: float) -> None:
    if _PUMP:
        try:
            _PUMP[0].wait_for_timeout(seconds * 1000)
            return
        except Exception:  # noqa: BLE001 - a closed page: plain sleep
            _PUMP.clear()
    time.sleep(seconds)


#: The waits of the running step (Record.run sets it): each wait of at least WAIT_KEPT_S, and every one that timed out,
#: as {what, s, limit, ok}, so that the record shows where a step spent its time: a hang is one wait that ran to its
#: limit while the others were quick, a slow runner is many long waits (and a slow pace, runner_pace).
_STEP_WAITS: list = []
WAIT_KEPT_S = 1.0
WAITS_KEPT = 60


def _note_wait(what: str, waited: float, limit: float, ok: bool) -> None:
    if not _STEP_WAITS or (ok and waited < WAIT_KEPT_S):
        return
    waits = _STEP_WAITS[0]
    waits.append({"what": redact(what)[:160], "s": round(waited, 1), "limit": round(limit), "ok": ok})
    if len(waits) > WAITS_KEPT:  # keep the failed waits and the longest ones
        waits.remove(min((w for w in waits if w["ok"]), key=lambda w: w["s"], default=waits[0]))


def wait_until(fn, what: str, timeout: float = DEFAULT_TIMEOUT_S, interval: float = 0.25):
    """Poll ``fn`` until it returns a truthy value; CheckFailed naming ``what`` and the last value otherwise. A wait
    for a condition, never a sleep standing in for an assertion. Its time goes to the step's record (_note_wait)."""
    timeout *= TIME_SCALE
    started = time.monotonic()
    deadline = started + timeout
    last, error = None, None
    while True:
        try:
            last = fn()
            error = None
            if last:
                waited = time.monotonic() - started
                if waited >= 15:  # timing for a slow runner's log; the wait itself still ends on its condition
                    print(f"[gui]   waited {waited:.0f} s for {what}", flush=True)
                _note_wait(what, waited, timeout, True)
                return last
        except Exception as exc:  # noqa: BLE001 - a page that is still changing
            error = f"{type(exc).__name__}: {exc}"
        if time.monotonic() >= deadline:
            waited = time.monotonic() - started
            _note_wait(what, waited, timeout, False)
            # the wait's own time: past its limit when fn itself took long (a nested wait, a slow page call)
            took = f" (it took {waited:.0f} s)" if waited > timeout + max(1.0, 0.25 * timeout) else ""
            raise CheckFailed(f"timed out after {timeout:.0f} s{took} waiting for {what}; last value {last!r}"
                              + (f"; last error {error}" if error else ""))
        _pause(interval)


#: The fixed piece of work runner_pace times: about 10 ms on an idle hosted runner.
_PACE_WORK = 150_000


def runner_pace(page=None) -> dict:
    """How fast this machine runs now: ``cpu_ms``, the time of a fixed piece of Python work; with ``page``, how long its
    main thread takes for one animation frame and one ordinary task (``frame_ms``, ``task_ms``, each capped at 5 s);
    the load average where the OS has one. Compared with the check's first sample (Record.meta pace_baseline), it
    tells a slow runner from a hang."""
    started = time.perf_counter()
    total = 0
    for i in range(_PACE_WORK):
        total += i * i
    out: dict = {"cpu_ms": round((time.perf_counter() - started) * 1000, 1)}
    if hasattr(os, "getloadavg"):
        with contextlib.suppress(OSError):
            out["load"] = round(os.getloadavg()[0], 2)
    if page is not None:
        try:
            if not page.is_closed():
                out.update(page.evaluate("""async () => {
                    const capped = (p) => Promise.race([p, new Promise(r => setTimeout(r, 5000))])
                    const time = async (step) => { const t = performance.now(); await capped(step());
                        return Math.round(performance.now() - t) }
                    const channel = new MessageChannel()
                    return {frame_ms: await time(() => new Promise(r => requestAnimationFrame(r))),
                            task_ms: await time(() => new Promise(r => {
                                channel.port1.onmessage = r; channel.port2.postMessage(0) }))}
                }"""))
        except Exception as exc:  # noqa: BLE001 - a page being replaced: the CPU sample still counts
            out["page"] = f"{type(exc).__name__}"
    return out


def pace_ratio(sample: dict | None, baseline: dict | None) -> float | None:
    """How many times slower than the baseline the sample's CPU work ran (None without both)."""
    if not sample or not baseline or not baseline.get("cpu_ms") or sample.get("cpu_ms") is None:
        return None
    return round(sample["cpu_ms"] / max(baseline["cpu_ms"], 0.1), 1)


def pumped(fn, what: str, timeout: float = 960):
    """``fn()`` (a subprocess, never a Playwright call) in a worker thread while this thread keeps serving the
    browser's events: with Playwright's sync API the script's event handlers (the console record) only run inside a
    Playwright call, so a blocking subprocess here would leave them unserved for minutes."""
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
            box["error"] = exc
    worker = threading.Thread(target=target, name=what, daemon=True)
    worker.start()
    wait_until(lambda: not worker.is_alive(), what, timeout / TIME_SCALE, interval=0.25)
    if "error" in box:
        raise box["error"]
    return box["value"]


def top_processes(n: int = 8) -> list | str:
    """The processes using the most CPU time, for a diagnosis of a slow machine (a few fields, no command lines)."""
    try:
        if WINDOWS:
            command = ("Get-Process | Sort-Object CPU -Descending | Select-Object -First " + str(int(n)) + " Name,Id,"
                       "@{n='CPU_s';e={[math]::Round($_.CPU,1)}},@{n='WS_MB';e={[math]::Round($_.WorkingSet64/1MB)}} "
                       "| ConvertTo-Json -Compress")
            # a starved runner has needed more than 20 s for this (#121): the wait scales like every other one
            out = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                                 capture_output=True, text=True, timeout=20 * TIME_SCALE, check=False)
            if out.returncode != 0 or not out.stdout.strip():
                return f"powershell exit {out.returncode}: {(out.stderr or '').strip()[:300]}"
            rows = json.loads(out.stdout)
            return rows if isinstance(rows, list) else [rows]  # ConvertTo-Json gives an object for one row
        # GNU ps sorts with --sort; BSD (macOS) ps has no --sort and sorts by CPU with -r
        sort = ["-r"] if sys.platform == "darwin" else ["--sort=-pcpu"]
        out = subprocess.run(["ps", "-Ao", "pid,comm,pcpu,time,rss", *sort], capture_output=True, text=True,
                             timeout=20 * TIME_SCALE, check=False)
        if out.returncode != 0 or not out.stdout.strip():
            return f"ps exit {out.returncode}: {(out.stderr or '').strip()[:300]}"
        return out.stdout.splitlines()[: n + 1]
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return f"{type(exc).__name__}: {exc}"


def redact(text: str) -> str:
    text = re.sub(r"([?&#]token=)[^\s&\"']+", r"\1<redacted>", str(text))
    return re.sub(r"(dsh-auth-)[^\s;\"']+", r"\1<redacted>", text)


def annotation(kind: str, title: str, text: str) -> str:
    """A GitHub Actions workflow command (``::warning title=...::...``): the title is a property, whose ``%``, CR, LF,
    ``:`` and ``,`` are escaped (a bare comma would end it), the text is the message, whose ``%``, CR and LF are."""
    def data(value: str) -> str:
        return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::{kind} title={data(title).replace(':', '%3A').replace(',', '%2C')}::{data(text)}"


# ------------------------------------------------------------------------------------------------------- record

class Record:
    def __init__(self, out: Path, log_screenshots: bool) -> None:
        self.out = out
        self.log_screenshots = log_screenshots
        self.steps: list[dict] = []
        self.meta: dict = {}
        self.diagnose = None  # () -> dict, what a failed step records about the app and the page
        self.deadline: float | None = None  # time.monotonic() after which the remaining steps are skipped
        self._running: dict | None = None  # the step the browser's console errors belong to
        #: () -> (step, failed) -> None: called before a step, gives what puts the page back after it (page_guard)
        self.guard = None
        #: () -> the workbench page or None: runner_pace times its main thread before and after each step
        self.pace_page = None
        #: () -> the workbench's Viewer iframe generation (its frameKey) or None: a change within a step means the
        #: Viewer was reloaded or its frame recreated during it (recorded as viewer_frame_key)
        self.frame_key = None

    def console_error(self, line: str) -> None:
        """Keep one browser console error with the step it came in, passed or not (each text once, with its count)."""
        if self._running is None:
            return
        kept = self._running.setdefault("console_errors", {})
        if line in kept or len(kept) < 20:
            kept[line] = kept.get(line, 0) + 1

    def watch(self, context) -> None:
        """Record the console errors and uncaught errors of every page of a browser context."""
        context.on("console", lambda msg: self.console_error(console_line(msg.type, msg.text))
                   if msg.type == "error" else None)
        context.on("weberror", lambda err: self.console_error(
            console_line("pageerror", getattr(err.error, "stack", None) or str(err.error))))

    def run(self, sid: str, title: str, expected: str, body, requires: tuple[str, ...] = ()) -> None:
        """Run one step: ``body(step)``; its exception or a recorded problem fails it, a failed prerequisite skips it."""
        entry = {"id": sid, "title": title, "expected": expected, "observed": {}, "screenshots": [], "status": None}
        self.steps.append(entry)
        if self.deadline is not None and time.monotonic() > self.deadline:
            entry["status"] = "SKIP"
            entry["observed"]["skipped"] = "the check's time budget (--budget-minutes) ran out"
            print(f"[gui] SKIP {sid}: time budget", flush=True)
            return
        missing = [r for r in requires if self.status(r) != "PASS"]
        if missing:
            entry["status"] = "SKIP"
            entry["observed"]["skipped"] = f"needs {', '.join(missing)} to pass"
            print(f"[gui] SKIP {sid}: needs {', '.join(missing)}", flush=True)
            return
        print(f"[gui] .... {sid}: {title}", flush=True)
        handle = _Step(self, entry)
        pace_start = self._pace()
        self.meta.setdefault("pace_baseline", pace_start)
        key_start = self._frame_key()
        waits: list[dict] = []
        _STEP_WAITS[:] = [waits]
        started = time.monotonic()
        self._running = entry
        restore = None
        if self.guard is not None:
            with contextlib.suppress(Exception):
                restore = self.guard()
        try:
            body(handle)
            entry["status"] = "FAIL" if handle.problems else "KNOWN" if handle.known else "PASS"
        except Exception as exc:  # noqa: BLE001 - one failed step is recorded, the rest still run
            entry["status"] = "FAIL"
            entry["observed"]["error"] = redact(f"{type(exc).__name__}: {exc}")
            if not isinstance(exc, CheckFailed):
                entry["observed"]["traceback"] = redact(traceback.format_exc()[-3000:])
            with contextlib.suppress(Exception):
                if handle.page is not None:
                    handle.shot(f"fail-{sid}")
        if _PUMP:
            _pause(0.05)  # the errors already on their way to the script belong to this step
        self._running = None
        _STEP_WAITS.clear()
        entry["seconds"] = round(time.monotonic() - started, 1)
        entry["waits"] = sorted(waits, key=lambda w: -w["s"])
        entry["pace"] = {"start": pace_start, "end": self._pace()}
        key_end = self._frame_key()
        # the Viewer was reloaded (or its frame recreated) while the step ran; None is no workbench page to ask (before
        # the workbench opens, while the app restarts), which says nothing about its frame
        if None not in (key_start, key_end) and key_start != key_end:
            entry["viewer_frame_key"] = {"start": key_start, "end": key_end}
            print(f"[gui]   the Viewer iframe was recreated during {sid} (frameKey {key_start} -> {key_end})", flush=True)
        if entry.get("console_errors"):
            print(f"[gui]   {sum(entry['console_errors'].values())} browser console errors in {sid}", flush=True)
            for line, count in entry["console_errors"].items():
                print(f"[gui]     {count} x {line.splitlines()[0][:300]}", flush=True)
        if entry["status"] == "FAIL":
            print(f"[gui] timing {sid}: {timing_summary(entry, self.meta.get('pace_baseline'))}", flush=True)
        if entry["status"] == "FAIL" and self.diagnose is not None:
            try:
                entry["observed"]["diagnosis"] = self.diagnose()
            except Exception as exc:  # noqa: BLE001
                entry["observed"]["diagnosis"] = f"{type(exc).__name__}: {exc}"
            print(f"[gui] diagnosis {sid}: {redact(json.dumps(entry['observed']['diagnosis'], ensure_ascii=False))}",
                  flush=True)
        if restore is not None:  # whatever the outcome, so that one failed step does not take the next ones with it
            try:
                restore(handle, entry["status"] == "FAIL")
            except Exception as exc:  # noqa: BLE001
                handle.check(False, redact(f"the page could not be put back after the step: "
                                           f"{type(exc).__name__}: {exc}"))
            if handle.problems:
                entry["status"] = "FAIL"
        if handle.problems:
            entry["observed"]["problems"] = handle.problems
        if handle.known:
            entry["observed"]["known_failure"] = {"issue": handle.known_issue, "findings": handle.known}
            print(f"[gui]   KNOWN FAILURE {sid} ({handle.known_issue}): {'; '.join(handle.known)[:1500]}", flush=True)
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(annotation("warning", f"Packaged-GUI check {sid} (known failure, not counted)",
                                 f"{handle.known_issue}: {'; '.join(handle.known)[:700]}"), flush=True)
        if handle.warnings:
            entry["observed"]["warnings"] = [redact(w) for w in handle.warnings]
            for w in entry["observed"]["warnings"]:
                print(f"[gui]   WARNING {sid}: {w[:1500]}", flush=True)
                if os.environ.get("GITHUB_ACTIONS") == "true":  # an annotation on the run, beside the verdict
                    print(annotation("warning", f"Packaged-GUI check {sid}", w[:900]), flush=True)
        detail = entry["observed"].get("error") or entry["observed"].get("problems") or ""
        print(f"[gui] {entry['status']:4} {sid} ({entry['seconds']:.1f} s) {str(detail)[:1500]}", flush=True)

    def _pace(self) -> dict:
        page = None
        if self.pace_page is not None:
            with contextlib.suppress(Exception):
                page = self.pace_page()
        return runner_pace(page)

    def _frame_key(self):
        if self.frame_key is None:
            return None
        try:
            return self.frame_key()
        except Exception:  # noqa: BLE001 - no workbench page (yet), or one being replaced
            return None

    def status(self, sid: str) -> str | None:
        return next((s["status"] for s in self.steps if s["id"] == sid), None)

    def write(self) -> None:
        doc = {"schema": "os-optics-agent.gui-check", "schema_version": 1, **self.meta, "steps": self.steps,
               "summary": {k: sum(1 for s in self.steps if s["status"] == k) for k in ("PASS", "FAIL", "SKIP", "KNOWN")},
               "warnings": {s["id"]: s["observed"]["warnings"] for s in self.steps if s["observed"].get("warnings")}}
        text = redact(json.dumps(doc, indent=1, ensure_ascii=False))
        (self.out / "gui-check.json").write_text(text + "\n", encoding="utf-8")
        if self.log_screenshots:  # the log-only reader gets the record too (already redacted)
            print("===BEGIN-TEXT gui-check.json===", text, "===END-TEXT gui-check.json===", sep="\n", flush=True)
        lines = [f"# Packaged-GUI check: {self.meta.get('bundle')}", ""]
        build = self.meta.get("build", {})
        lines += [(f"- Build: {build.get('version')} ({'release' if build.get('release_grade') else 'dev'}), "
                   f"target {build.get('target')}, lock {str(build.get('lock_sha256'))[:12]}"),
                  f"- CI run: {self.meta.get('ci', {}).get('run_url') or 'local'}",
                  f"- Host: {self.meta.get('host')}",
                  f"- Browser: {self.meta.get('browser')}",
                  f"- Optical project: {self.meta.get('case')}",
                  f"- Result: {doc['summary']}", ""]
        baseline = self.meta.get("pace_baseline")
        lines += ["| Step | Status | Seconds | Expected | Observed | Screenshots |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for s in self.steps:
            observed = "; ".join(f"{k}: {_short(v)}" for k, v in s["observed"].items() if k != "traceback")
            if s.get("console_errors"):
                observed += f"; browser console errors: {sum(s['console_errors'].values())}"
            if s.get("viewer_frame_key"):
                observed += (f"; the Viewer iframe was recreated (frameKey {s['viewer_frame_key']['start']} -> "
                             f"{s['viewer_frame_key']['end']})")
            ratio = pace_ratio(((s.get("pace") or {}).get("end")), baseline)
            seconds = "" if s.get("seconds") is None else f"{s['seconds']}" + (f" (pace x{ratio})" if ratio else "")
            lines.append(f"| {s['id']}: {s['title']} | {s['status']} | {seconds} | {_cell(s['expected'])} | "
                         f"{_cell(observed)} | {', '.join(s['screenshots'])} |")
        timed = [s for s in self.steps if s["status"] == "FAIL" and s.get("seconds") is not None]
        if timed:
            lines += ["", "## Time of the failed steps", "",
                      f"Pace x1 is the runner's speed at the start of the check ({_pace_text(baseline, baseline)}): a "
                      "slow runner shows a high pace and many long waits, a hang one wait that ran to its limit.", ""]
            lines += [f"- {s['id']}: {_cell(timing_summary(s, baseline, waits=8))}" for s in timed]
        errors = [s for s in self.steps if s.get("console_errors")]
        if errors:
            lines += ["", "## Browser console errors (passed steps too)", ""]
            for s in errors:
                for line, count in s["console_errors"].items():
                    head = line.splitlines()[0][:300]
                    frames = [f.strip() for f in line.splitlines()[1:4]]
                    lines.append(f"- {s['id']}: {count} x `{_cell(head).replace('`', chr(39))}`"
                                 + (f" ({_cell(' / '.join(frames)).replace('`', chr(39))})" if frames else ""))
        known = [s for s in self.steps if s["status"] == "KNOWN"]
        if known:
            lines += ["", "## Known failures (seen, labelled, not counted as failed)", ""] + [
                f"- {s['id']}: {_cell(s['observed']['known_failure']['issue'])}: "
                f"{_cell('; '.join(s['observed']['known_failure']['findings']))}" for s in known]
        if doc["warnings"]:
            lines += ["", "## Warnings (seen, not failed)", ""] + [
                f"- {sid}: {_cell(w)}" for sid, found in doc["warnings"].items() for w in found]
        notes = self.meta.get("notes") or []
        if notes:
            lines += ["", "## Notes", ""] + [f"- {n}" for n in notes]
        (self.out / "gui-check.md").write_text(redact("\n".join(lines)) + "\n", encoding="utf-8")


def _pace_text(sample: dict | None, baseline: dict | None) -> str:
    if not sample:
        return "no sample"
    ratio = pace_ratio(sample, baseline)
    parts = [f"pace x{ratio}" if ratio is not None else "pace ?", f"cpu {sample.get('cpu_ms')} ms"]
    parts += [f"{k.split('_')[0]} {sample[k]} ms" for k in ("frame_ms", "task_ms") if sample.get(k) is not None]
    if sample.get("load") is not None:
        parts.append(f"load {sample['load']}")
    return ", ".join(parts)


#: A step's pace (runner_pace against the check's first sample) from which the runner counts as slow, and up to which it
#: counts as running at its usual speed (in between: no verdict).
SLOW_PACE = 3.0
USUAL_PACE = 1.8


def timing_verdict(entry: dict, baseline: dict | None) -> str | None:
    """What the timing of a failed step suggests: a slow runner (its pace at the start or end of the step at least
    SLOW_PACE), or a hang (a wait ran to its limit while the runner kept its usual speed); None when it is unclear."""
    pace = entry.get("pace") or {}
    ratios = [r for r in (pace_ratio(pace.get("start"), baseline), pace_ratio(pace.get("end"), baseline)) if r]
    timed_out = [w for w in entry.get("waits") or [] if not w["ok"]]
    if ratios and max(ratios) >= SLOW_PACE:
        return f"a slow runner (pace up to x{max(ratios)})"
    if ratios and timed_out and max(ratios) <= USUAL_PACE:
        return f"a hang or a lost event: {timed_out[0]['what']} ran to its limit on a runner at its usual speed"
    return None


def timing_summary(entry: dict, baseline: dict | None, waits: int = 4) -> str:
    """One line on where a step spent its time: its seconds, the runner's pace at its start and end against the
    check's first sample (pace x1 is as fast as at the start; the page's frame and task times show a starved browser),
    its longest waits (a timed-out one with "timed out") and a Viewer reload during it."""
    pace = entry.get("pace") or {}
    text = (f"{entry.get('seconds')} s; at the start {_pace_text(pace.get('start'), baseline)}; at the end "
            f"{_pace_text(pace.get('end'), baseline)}")
    longest = (entry.get("waits") or [])[:waits]
    if longest:
        text += "; longest waits: " + "; ".join(
            f"{w['what']} {w['s']} s of {w['limit']}{'' if w['ok'] else ' (timed out)'}" for w in longest)
    key = entry.get("viewer_frame_key")
    if key:
        text += f"; the Viewer iframe was recreated during the step (frameKey {key['start']} -> {key['end']})"
    verdict = timing_verdict(entry, baseline)
    return text + (f"; looks like {verdict}" if verdict else "")


#: OSO_GUI_STACK_LIMIT: the JS stack depth the check's pages keep, set by an init script in every page of new_context
#: (unset: V8's default of 10 frames, which cut the React #185 stack off at the store's setter, before its caller:
#: #121, found with 60). Opt-in, because a deeper stack makes every exception the pages throw dearer to create.
STACK_TRACE_LIMIT = int(os.environ.get("OSO_GUI_STACK_LIMIT") or 0)
CONSOLE_LINE_CHARS = 8000


def console_line(kind: str, text: str) -> str:
    """One console message for the record: redacted, with the runtime's combined script URLs (one names dozens of
    packages) cut to their position and a script's cache-busting ``?rev=`` left out, so that an error's whole stack
    stays readable within the limit."""
    text = re.sub(r"\?\?@[^\s)]*?(:\d+:\d+)", r"??...\1", text)
    text = re.sub(r"\?rev=[0-9a-f]+(:\d+:\d+)", r"\1", text)
    return redact(f"{kind}: " + text)[:CONSOLE_LINE_CHARS]


def _short(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 400 else text[:400] + "…"


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


class _Step:
    def __init__(self, record: Record, entry: dict) -> None:
        self.record, self.entry = record, entry
        self.problems: list[str] = []
        self.warnings: list[str] = []  # what the step saw that a user may notice but that did not fail it
        #: what the step found that a known, tracked defect explains and only a step outside this repository fixes
        #: (known_failure): the step reads KNOWN, not PASS, and the check's exit status does not count it
        self.known: list[str] = []
        self.known_issue: str | None = None
        self.page = None

    def observe(self, key: str, value) -> None:
        self.entry["observed"][key] = value

    def check(self, ok: bool, problem: str) -> bool:
        if not ok:
            self.problems.append(problem)
        return ok

    def known_failure(self, problem: str, issue: str) -> bool:
        """Record ``problem`` as a known failure tracked by ``issue`` (a step records one issue): False, like check."""
        if self.known_issue not in (None, issue):
            raise ValueError(f"one step, one known issue: {self.known_issue!r}, then {issue!r}")
        self.known_issue = issue
        if problem not in self.known:
            self.known.append(problem)
        return False

    def warn(self, warning: str) -> None:
        if warning not in self.warnings:
            self.warnings.append(warning)

    def shot(self, name: str, page=None, full_page: bool = False, timeout_ms: float | None = None) -> str:
        """A screenshot kept in the record; ``timeout_ms`` (default: the context's, 30 s times TIME_SCALE) for a page
        with more pixels to draw."""
        page = page or self.page
        file = f"{len(self.record.steps):02d}-{name}.png"
        path = self.record.out / file
        page.screenshot(path=str(path), full_page=full_page, **({} if timeout_ms is None else {"timeout": timeout_ms}))
        self.entry["screenshots"].append(file)
        if self.record.log_screenshots:
            log_thumbnail(path)
        return file


def log_thumbnail(path: Path, width: int = 1000, quality: int = 50) -> None:
    """Print a review thumbnail of a screenshot in the log: a downscaled JPEG (at most ``width`` px wide), base64 on
    one line between ``THUMB-BEGIN <name>`` and ``THUMB-END``, for a reviewer who can read the job's log but not its
    artifact. The full-size PNG stays in the artifact only."""
    data = path.read_bytes()
    print(f"[gui] screenshot {path.name} sha256 {hashlib.sha256(data).hexdigest()} bytes {len(data)}", flush=True)
    try:
        import io  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415 - optional, only for the review thumbnails
    except ImportError:
        print(f"[gui] review thumbnail of {path.name} skipped: Pillow is not installed", flush=True)
        return
    with Image.open(path) as image:
        image = image.convert("RGB")
        if image.width > width:
            image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
    print(f"THUMB-BEGIN {path.stem}.jpg (review thumbnail, {image.width}x{image.height}, JPEG q{quality})")
    print(base64.b64encode(buffer.getvalue()).decode("ascii"))
    print("THUMB-END", flush=True)


# ------------------------------------------------------------------------------------------------------- the app

class App:
    """The unpacked bundle, its fresh workspace and data, and one running launcher at a time."""

    def __init__(self, root: Path, scratch: Path) -> None:
        self.root = root
        self.scratch = scratch
        self.data = root / "data"
        self.launcher = root / ("launch.cmd" if WINDOWS else "launch.command" if sys.platform == "darwin"
                                else "launch.sh")
        self.workspace = scratch / "gui workspace"
        self.lock_file = self.data / "oso" / "run" / "launcher.json"
        self.proc: subprocess.Popen | None = None
        self.output: list[str] = []
        self.info = json.loads((root / "build-info.json").read_text(encoding="utf-8"))
        self._tool_env: dict | None = None

    def base_env(self) -> dict:
        keep = ("PATH", "SystemRoot", "SYSTEMROOT", "ComSpec", "PATHEXT", "WINDIR", "LANG", "LC_ALL", "TERM",
                "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH", "USER", "LOGNAME",
                "TZ", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "TEMP", "TMP", "TMPDIR")
        env = {k: v for k, v in os.environ.items() if k in keep}
        home = self.scratch / "user-home"
        home.mkdir(exist_ok=True)
        env["HOME"] = str(home)
        if not WINDOWS:
            env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        # No OS_OPTICS_KIT_LIVE_CHANNEL: the Viewer, the agent and this check's own runs use the Live channel the Kit
        # chooses for the delivered Project's folder, as they do for a user.
        env.update({"OSO_LANG": "en", "OSO_NO_PAUSE": "1"})
        return env

    def run(self, argv: list, env: dict | None = None, timeout: float = 600) -> subprocess.CompletedProcess:
        argv = [str(a) for a in argv]
        return subprocess.run(oso_smoke.Smoke.command(argv), env=env or self.base_env(), cwd=str(self.scratch),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL)

    def tool_env(self) -> dict:
        """The launcher's own child environment (--print-env), the one its Viewer and agent run with."""
        if self._tool_env is None:
            out = self.run([self.launcher, "--print-env"])
            if out.returncode != 0:
                raise CheckFailed(f"--print-env exit {out.returncode}: {out.stderr[-1500:]}")
            env = oso_smoke._last_json(out.stdout)
            if not isinstance(env, dict):
                raise CheckFailed(f"--print-env printed no JSON: {out.stdout[-500:]}")
            self._tool_env = {str(k): str(v) for k, v in (env.get("env") or env).items()}
        return self._tool_env

    def kit(self, *args, timeout: float = 900) -> subprocess.CompletedProcess:
        tool = self.root / "bin" / ("os-optics-kit.exe" if WINDOWS else "os-optics-kit")
        return self.run([tool, *args], env=self.tool_env(), timeout=timeout)

    def dump_config(self) -> str:
        """``dsh --profile web --dump-config`` with the launcher's own overlays (its overlay_files, read from the
        bundle's launcher) and environment: the composition the packaged workbench runs, printed without booting."""
        python = self.root / "runtime" / "python" / ("python.exe" if WINDOWS else "bin/python3")
        code = ("import importlib.util, json, pathlib, sys\n"
                "root = pathlib.Path(sys.argv[1])\n"
                "spec = importlib.util.spec_from_file_location('oso_launcher_gui', "
                "root / 'app' / 'launcher' / 'oso_launcher.py')\n"
                "launcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(launcher)\n"
                "bundle = launcher.Bundle(root)\n"
                "patches = launcher.overlay_files(root / 'app' / 'composition', bundle.contract, profile='web', "
                "lan_only=False)\n"
                "print(json.dumps({'node': str(bundle.node), 'dsh': str(bundle.dsh), "
                "'patches': [str(p) for p in patches]}))\n")
        out = self.run([python, "-I", "-c", code, self.root], env=self.tool_env(), timeout=120)
        plan = oso_smoke._last_json(out.stdout)
        if out.returncode != 0 or not isinstance(plan, dict):
            raise CheckFailed(f"the bundle's launcher named no overlays: exit {out.returncode}: {out.stderr[-1500:]}")
        argv = [plan["node"], plan["dsh"], "--profile", "web",
                *[arg for patch in plan["patches"] for arg in ("--patch", patch)], "--dump-config"]
        dump = subprocess.run(argv, env=self.tool_env(), cwd=str(self.workspace), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL)
        if dump.returncode != 0 or "- id:" not in dump.stdout:
            raise CheckFailed(f"dsh --dump-config exit {dump.returncode}: {dump.stderr[-1500:]}")
        return dump.stdout

    def preseed_model(self, base_url: str) -> dict:
        """The mock as a configured model provider of the web profile (the file Settings -> Models writes), its key in
        data/dsh/.env. Returns what was there before (logged; a fresh bundle has no provider)."""
        profile = self.data / "dsh" / "profiles" / "web" / "cordis.patch.yml"
        before = profile.read_text(encoding="utf-8") if profile.is_file() else ""
        clash = [i for i in ("llm-pi-ai", "agent-default-model", "ui-settings-general", "ui-settings-models")
                 if re.search(rf"^\s*-?\s*id:\s*['\"]?{re.escape(i)}['\"]?\s*$", before, re.M)]
        if clash:
            raise CheckFailed(f"the bundle's web profile already configures {clash}: {before[:2000]}")
        if before.strip() and not re.match(r"^(\s*#.*\n|\s*\n)*\s*(-|\[\])", before + "\n"):
            raise CheckFailed(f"the web profile patch is not a YAML list: {before[:2000]}")
        body = re.sub(r"^\s*\[\]\s*$", "", before, flags=re.M).rstrip()
        profile.parent.mkdir(parents=True, exist_ok=True)
        profile.write_text((body + "\n" if body else "") + PROVIDER_PATCH.format(
            provider=MOCK_PROVIDER, key_env=MOCK_KEY_ENV, base_url=base_url, welcome=WELCOME_NOTICE_VERSION),
            encoding="utf-8")
        dotenv = self.data / "dsh" / ".env"
        previous = dotenv.read_text(encoding="utf-8") if dotenv.is_file() else ""
        dotenv.write_text(previous + ("" if not previous or previous.endswith("\n") else "\n")
                          + f"{MOCK_KEY_ENV}={MOCK_KEY}\n", encoding="utf-8")
        return {"profile_patch_before": before.strip() or "(empty)", "dotenv_lines_before": len(previous.splitlines())}

    def start(self, workspace: Path | None = None) -> dict:
        workspace = workspace or self.workspace
        with contextlib.suppress(FileNotFoundError):
            self.lock_file.unlink()  # left only by a crashed earlier start
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
        self.output = []
        argv = [str(self.launcher), "--workspace", str(workspace), "--no-browser"]
        self.proc = subprocess.Popen(oso_smoke.Smoke.command(argv), env=self.base_env(), cwd=str(self.scratch),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace", creationflags=flags,
                                     **({} if WINDOWS else {"start_new_session": True}))
        proc = self.proc
        threading.Thread(target=lambda: self.output.extend(proc.stdout), daemon=True).start()

        def ready():
            if proc.poll() is not None:
                raise CheckFailed(f"the launcher exited {proc.returncode}: {redact(''.join(self.output)[-3000:])}")
            with contextlib.suppress(OSError, ValueError):
                doc = json.loads(self.lock_file.read_text(encoding="utf-8"))
                if Path(doc.get("workspace", "")).resolve() == workspace.resolve():
                    return doc
            return None
        return wait_until(ready, "data/oso/run/launcher.json for the workspace", timeout=240, interval=0.5)

    def stop(self) -> dict:
        proc, self.proc = self.proc, None
        if proc is None:
            return {"stopped": "not running"}
        if proc.poll() is None:
            if WINDOWS:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(60)
            clean = True
        except subprocess.TimeoutExpired:
            clean = False
            if WINDOWS:
                # the launcher runs under cmd.exe: end the whole tree (node, the Viewer), not only cmd.exe
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
                with contextlib.suppress(OSError):
                    proc.kill()
            else:
                oso_smoke.stop_process_group(proc)
            proc.wait(10)
        return {"exit": proc.returncode, "within_60s": clean, "launcher_json_left": self.lock_file.exists(),
                "viewer_descriptor_left": (self.workspace / ".os-optics" / "run" / "viewer.json").exists()}


PROVIDER_PATCH = """# OS Optics packaged-GUI check only (tools/oso_gui_check.py): a scripted loopback model, as Settings -> Models saves
# a custom OpenAI-compatible endpoint. No retries, so a dropped connection reaches the conversation once.
- id: llm-pi-ai
  config:
    providers:
      {provider}:
        displayName: OS Optics Mock
        apiKeyEnv: {key_env}
        api: openai-completions
        baseURL: {base_url}
        compat:
          supportsDeveloperRole: false
          maxTokensField: max_tokens
          supportsStore: false
        retryPolicy:
          mode: normal
          maxRetries: 0
        models:
          - id: os-optics-mock-model
            name: OS Optics Mock Model
            contextWindow: 128000
            maxTokens: 4096
            input: [text]
            reasoningEfforts: false
- id: agent-default-model
  config:
    provider: {provider}
    model: os-optics-mock-model
- id: ui-settings-general
  name: "@deepseek-ai/dsh-client-ui-settings-general"
  config:
    welcomeNoticeVersion: {welcome}
- id: ui-settings-models
  config:
    credentialOnboarding: false
"""


# ------------------------------------------------------------------------------------------------------- the page

def _either(key: str) -> re.Pattern:
    """A control's label in any language the check knows, as a whole name."""
    return re.compile("^\\s*(?:" + "|".join(re.escape(labels[key]) for labels in LABELS.values()) + ")\\s*$")


#: What shows the language, in one evaluation so that it is one moment of the page: see Workbench.language_state.
LANGUAGE_STATE_JS = """({headings, options}) => {
    const seen = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const own = e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.data).join('').trim();
    const named = (text, words) => (Object.entries(words).find(([, w]) => text === w) || [null])[0];
    const d = [...document.querySelectorAll('[role="dialog"][data-shortcut-modal="settings"]')].find(seen);
    let heading = null, selector = null;
    if (d) {
        for (const e of d.querySelectorAll('*')) {
            heading = seen(e) ? named(own(e), headings) : null; if (heading) break; }
        for (const b of d.querySelectorAll('button[aria-haspopup="menu"]')) {
            selector = seen(b) ? named((b.innerText || '').trim(), options) : null; if (selector) break; } }
    const text = (globalThis.__OS_OPTICS_WORKBENCH__?.diagnostics() ?? '');
    return {html_lang: document.documentElement.lang || null,
            host_locale: (text.match(/^Host locale: (.*)$/m) || [null, null])[1],
            dialog: !!d, heading, selector} }"""


def language_problems(state: dict, lang: str) -> list[str]:
    """What of a language_state does not show ``lang``; the dialog's parts count while it is open."""
    problems = [f"{what} is {state.get(key)!r}" for key, what in
                (("html_lang", "<html lang>"), ("host_locale", "the host locale"))
                if not str(state.get(key) or "").lower().startswith(lang)]
    if state.get("dialog"):
        problems += [f"{what} shows {state.get(key)!r}" for key, what in
                     (("heading", "the Settings dialog's Language row"), ("selector", "the Language selector"))
                     if state.get(key) != lang]
    return problems


def note_state(trail: list, state: dict, origin: float) -> None:
    """Add ``state`` to ``trail`` when it differs from the last one, with its time since ``origin``; the trail keeps
    its first state and the last 19."""
    if not trail or {k: v for k, v in trail[-1].items() if k != "at_s"} != state:
        trail.append({"at_s": round(time.monotonic() - origin, 1), **state})
        del trail[1:-19]


def shown_at(trail: list, lang: str) -> float | None:
    """When a trail first shows ``lang`` in every part (language_problems), or None."""
    return next((t["at_s"] for t in trail if not language_problems(t, lang)), None)


def flip_backs(trail: list, lang: str) -> list[dict]:
    """The times a page that already showed ``lang`` showed something else again, and when it came back: the
    transient reversion of #30 (``back_at_s`` None: it had not come back when the trail ended)."""
    found: list[dict] = []
    shown, away = False, None
    for t in trail:
        ok = not language_problems(t, lang)
        if ok and away is not None:
            found[-1]["back_at_s"] = t["at_s"]
            away = None
        elif not ok and shown and away is None:
            away = t
            found.append({"left_at_s": t["at_s"], "back_at_s": None,
                          "showed": {k: t.get(k) for k in ("html_lang", "host_locale", "heading", "selector")}})
        shown = shown or ok
    return found


def switch_warnings(entry: dict) -> list[str]:
    """What a language switch saw that did not fail it: a reversion that settled back, a flip back on the way, a write
    to the profile that was not seen."""
    out = []
    name = f"switch {LANGUAGE_OPTION.get(entry['from'])} -> {LANGUAGE_OPTION.get(entry['to'])}"
    back = entry.get("transient_reversion")
    if back:
        out.append(f"{name}: before it, the page had left {LANGUAGE_OPTION.get(entry['from'])} by itself "
                   f"({'; '.join(language_problems(back['seen'], entry['from']))}) and came back to it "
                   f"{back['back_after_s']} s later, by itself (the transient reversion tracked in JunLin615/os-optics-harness#166)")
    for flip in entry.get("flipped_back") or []:
        out.append(f"{name}: the page showed {LANGUAGE_OPTION.get(entry['to'])}, then something else from "
                   f"{flip['left_at_s']} s to {flip['back_at_s']} s after the choice ({flip['showed']}), then settled "
                   f"in {LANGUAGE_OPTION.get(entry['to'])} (the transient reversion tracked in JunLin615/os-optics-harness#166)")
    store = entry.get("store_not_seen")
    if store:
        out.append(f"{name}: the profile's settings did not hold {LANGUAGE_OPTION.get(entry['to'])} within "
                   f"{store['after_s']} s (stored: {store['stored']}); its next settings change may show the older one")
    return out


def note_switches(step: _Step, w: Workbench, since: int = 0) -> None:
    """Record the language switches a step made; fail the step for a language the page had left by itself and did not
    come back to, and warn of a reversion that settled back."""
    made = w.switches[since:]
    if made:
        step.observe("language_switches", made)
    for entry in made:
        if entry.get("reverted"):
            step.check(False, entry["reverted"])
        for warning in switch_warnings(entry):
            step.warn(warning)


class Workbench:
    """One browser page on the workbench, and the helpers that act on it as a user does."""

    def __init__(self, page, origin: str, lang: str = "en") -> None:
        self.page = page
        self.origin = origin
        self.lang = lang  # the runtime language the page shows now ("en" | "zh"): the last one seen settled
        self.switches: list[dict] = []  # every language switch: the states before, on the way and after
        #: () -> the profile's stored settings (stored_settings); None: not read
        self.stored = None

    # ---- reading

    def L(self, key: str) -> str:  # noqa: N802
        return LABELS[self.lang][key]

    def session_id(self) -> str:
        loc = self.page.locator("[data-os-optics-workbench]")
        return (loc.first.get_attribute("data-session-id") or "") if loc.count() else ""

    def run_status(self) -> str | None:
        loc = self.page.locator("[data-os-optics-chat-header] [data-os-optics-run-status]")
        return loc.first.get_attribute("data-os-optics-run-status") if loc.count() else None

    def viewer_state(self) -> dict:
        loc = self.page.locator("[data-os-optics-viewer-state]")
        if not loc.count():
            return {}
        el = loc.first
        frame = self.page.locator("[data-os-optics-viewer-frame]")
        return {"state": el.get_attribute("data-os-optics-viewer-state"),
                "authenticated": el.get_attribute("data-os-optics-viewer-authenticated"),
                "url": frame.first.get_attribute("data-os-optics-viewer-url") if frame.count() else None}

    def diagnostics(self) -> dict:
        text = self.page.evaluate("() => globalThis.__OS_OPTICS_WORKBENCH__?.diagnostics() ?? ''")
        out = {}
        for line in text.splitlines():
            key, _, value = line.partition(": ")
            if key in ("Host locale", "Viewer locale", "Theme", "Viewer state", "Viewer page", "Run status",
                       "Authenticated", "Kit version", "Presentation", "View", "Workspace", "Refusal",
                       "Refusal detail", "Viewer origin", "Viewer instance", "Verified instance", "Viewer started",
                       "Pool", "Last endpoint read"):
                out[key] = value
        return out

    def latency(self) -> dict:
        """How long the workbench page takes for one animation frame and for one ordinary task (ms, mean of up to 5).
        The Viewer's frames may share the page's main thread: where they fill it, a click is still handled but the
        answers it waits for come one task per frame."""
        return self.page.evaluate("""async () => {
            const mean = async (step) => {
                const t = performance.now(); let n = 0
                do { await step(); n++ } while (n < 5 && performance.now() - t < 5000)
                return Math.round((performance.now() - t) / n)
            }
            const channel = new MessageChannel()
            return {
                frame_ms: await mean(() => new Promise(r => requestAnimationFrame(r))),
                task_ms: await mean(() => new Promise(r => {
                    channel.port1.onmessage = r; channel.port2.postMessage(0) })),
            }
        }""")

    def language_state(self) -> dict:
        """Everything that shows the language, read in one go: <html lang>, the workbench's host locale, and in the
        open Settings dialog the heading of the Language row and the choice its selector shows (None: not shown)."""
        return self.page.evaluate(LANGUAGE_STATE_JS, {
            "headings": {lang: labels["language"] for lang, labels in LABELS.items()}, "options": LANGUAGE_OPTION})

    def settle_language(self, lang: str, trail: list | None = None, timeout: float | None = None,
                        origin: float | None = None) -> dict:
        """Wait (bounded) until the open Settings dialog, its Language selector, <html lang> and the host locale all
        show ``lang`` and stay so for LANGUAGE_STABLE_S. ``trail`` collects each different state on the way (timed
        from ``origin``, by default now), so a language that came and went leaves its evidence."""
        trail = [] if trail is None else trail
        origin = time.monotonic() if origin is None else origin
        since: list[float] = []
        last: dict = {}

        def settled() -> bool:
            now = time.monotonic()
            last.clear()
            last.update(self.language_state())
            note_state(trail, last, origin)
            if language_problems(last, lang):
                since.clear()
                return False
            since[1:] = [now]
            return since[-1] - since[0] >= LANGUAGE_STABLE_S
        try:
            wait_until(settled, f"the page settled in {LANGUAGE_OPTION[lang]}", timeout or LANGUAGE_SWITCH_S)
        except CheckFailed as exc:
            raise CheckFailed(f"the page did not settle in {LANGUAGE_OPTION[lang]}: "
                              f"{'; '.join(language_problems(last, lang)) or 'it kept changing'}; {exc}; states seen: "
                              f"{json.dumps(trail, ensure_ascii=False)}") from None
        return dict(last)

    def host_document(self) -> dict:
        return self.page.evaluate("""() => ({lang: document.documentElement.lang,
            dark: document.body.getAttribute('data-ds-dark-theme'),
            scheme: getComputedStyle(document.documentElement).colorScheme})""")

    def probe(self) -> dict:
        return self.page.evaluate("""() => { const a = globalThis.__OS_OPTICS_WORKBENCH__; if (!a) return null;
            const v = a.viewer(); return {layout: a.layout(), frameKey: v?.frameKey, state: v?.state,
            authenticated: v?.authenticated, page: v?.page, url: v?.endpoint?.url,
            statuses: a.runStatusHistory().map(s => [s.sessionId, s.status])} }""")

    def viewer_frame(self, wait: bool = True):
        """The Viewer document inside the visible boundary iframe (the Viewer is its only child frame). ``wait=False``:
        the frame as it is now, or None (for a caller that waits itself, so that its own time limit holds)."""
        def find():
            handle = self.page.locator("[data-os-optics-viewer-frame]").first.element_handle(timeout=2000 * TIME_SCALE)
            boundary = handle.content_frame() if handle else None
            frames = boundary.child_frames if boundary else []
            return frames[0] if frames and frames[0].url.startswith("http") else None
        if not wait:
            try:
                return find()
            except Exception:  # noqa: BLE001 - no frame yet, or one being replaced
                return None
        return wait_until(find, "the Viewer document inside the workbench iframe")

    def classic_document(self, timeout: float = 30):
        """The engine's classic (audit) page the Live page opened: its Inspect overlay frame (a same-origin child of
        the Live page), or the Viewer document itself when the Kit's key A left the Live page for it (a Kit without
        the overlay). Returns (frame, how)."""
        def find():
            # the frame as it is now: a wait for it here would spend this wait's own limit (#121)
            viewer = self.viewer_frame(wait=False)
            if viewer is None:
                return None
            for child in viewer.child_frames:
                if urlsplit(child.url).path == "/audit":
                    return child, "inspect-overlay"
            if urlsplit(viewer.url).path == "/audit":
                return viewer, "viewer-frame"
            return None
        return wait_until(find, "the engine's classic page inside the workbench Viewer", timeout)

    def viewer_prefs(self) -> dict:
        return self.viewer_frame().evaluate("""() => ({theme: document.documentElement.getAttribute('data-os-optics-theme'),
            lang: document.documentElement.getAttribute('lang'),
            hostPrefs: document.documentElement.getAttribute('data-host-prefs'),
            title: document.title})""")

    def chat_text(self) -> str:
        loc = self.page.locator("[data-os-optics-chat]")
        return loc.first.inner_text() if loc.count() else ""

    def composer(self):
        return self.page.locator("[data-os-optics-chat] [data-composer-input]").first

    def composer_text(self) -> str:
        return self.composer().evaluate("el => el.value ?? el.innerText")

    # ---- acting

    def workbench_shown(self) -> bool:
        loc = self.page.locator("[data-os-optics-workbench]")
        return bool(loc.count()) and loc.first.is_visible()

    def expect_workbench(self, timeout: float = 60, what: str = "") -> None:
        """The workbench must show by itself: it is the runtime's Conversation seat, so every Session navigation
        (startup, reload, a Session row, New session) lands in it. Never clicks anything: a page that shows another
        view fails ("landed on the runtime's own conversation page")."""
        try:
            wait_until(self.workbench_shown, f"the OS Optics workbench{' ' + what if what else ''}", timeout,
                       interval=0.2)
        except CheckFailed as exc:
            raise CheckFailed(f"landed on the runtime's own conversation page, not the OS Optics workbench"
                              f"{' ' + what if what else ''}: {exc}") from None

    def view(self) -> str | None:
        """The workbench's view on screen: presentation (Command Center), workspace (Engineering View), chat."""
        loc = self.page.locator("[data-os-optics-workbench]")
        return loc.first.get_attribute("data-os-optics-view") if loc.count() else None

    def set_view(self, view: str) -> None:
        """Pick a view with the workbench's own switch, as a user does (stored for the focused workspace)."""
        button = self.page.locator(f'[data-os-optics-views] [data-os-optics-view-button="{view}"]').first
        button.click()
        wait_until(lambda: self.view() == view, f"the workbench in view {view}", 15)

    def viewer_frames(self) -> int:
        return self.page.locator("[data-os-optics-viewer-frame]").count()

    def rendered_layout(self, want: str, timeout: float = 20) -> tuple[dict | None, list[str]]:
        """The Live document's parts once it is laid out as ``want`` (or as they are past the deadline), and what is
        wrong with them (rendered_layout_problems)."""
        got: list = [None]

        def rendered() -> bool:
            got[0] = self.viewer_frame().evaluate(VIEWER_PARTS_JS)
            return not rendered_layout_problems(got[0], want)
        with contextlib.suppress(CheckFailed):
            wait_until(rendered, f"the Live document laid out as {want}", timeout)
        return got[0], rendered_layout_problems(got[0], want)

    def live_state(self) -> dict | None:
        return self.viewer_frame().evaluate(LIVE_STATE_JS)

    def wait_ready(self, *, viewer: str | None = "connected") -> str:
        page = self.page
        self.expect_workbench()
        wait_until(lambda: self.session_id().startswith("session-"), "the workbench bound to a Session", 60)
        wait_until(lambda: page.locator("[data-composer-input]").count() == 1, "exactly one composer", 30)
        if viewer is not None:
            wait_until(lambda: self.viewer_state().get("state") == viewer and
                       (viewer != "connected" or self.viewer_state().get("authenticated") == "true"),
                       f"the Viewer {viewer} and authenticated", 60)
        return self.session_id()

    def submit_timed(self, text: str, mock, tag: str, step: _Step, key: str, timeout: float = 300) -> float:
        """Submit, then wait until the scripted model receives the turn's first request; records how long the brief
        took from Enter to the model (the composer shows its send spinner meanwhile)."""
        before = len(mock.requests(tag=tag))
        started = time.monotonic()
        self.submit(text)
        wait_until(lambda: len(mock.requests(tag=tag)) > before, f"the model to receive the {tag!r} turn", timeout)
        seconds = round(time.monotonic() - started, 1)
        step.observe(key, seconds)
        return seconds

    def submit(self, text: str) -> None:
        self.composer().click()
        self.page.keyboard.type(text)
        self.page.keyboard.press("Enter")

    def open_settings(self):
        page = self.page
        dialog = page.locator('[role="dialog"][data-shortcut-modal="settings"]')
        if dialog.count() and dialog.first.is_visible():
            return dialog.first
        # in either language: a switch may still be landing, and the language itself is judged by settle_language
        trigger = page.get_by_role("button", name=_either("settings"))
        wait_until(lambda: any(trigger.nth(i).is_visible() for i in range(trigger.count())),
                   f"the Settings button ({self.L('settings')})", 20)
        next(trigger.nth(i) for i in range(trigger.count()) if trigger.nth(i).is_visible()).click()
        dialog.first.wait_for(state="visible", timeout=15_000 * TIME_SCALE)
        general = dialog.first.get_by_role("button", name=_either("general"))
        if general.count():
            general.first.click()
        return dialog.first

    def open_agent_presets(self):
        """Settings -> Agent presets, as a user opens it: (the Settings dialog, the section), once its cards show."""
        dialog = self.open_settings()
        label = self.L("agent_presets")
        nav = dialog.get_by_role("button", name=label, exact=True)
        if not nav.count():
            nav = dialog.get_by_text(label, exact=True)
        wait_until(lambda: nav.count() >= 1, f"the Settings row {label}", 15)
        nav.first.click()
        section = dialog.locator("section").filter(
            has=self.page.get_by_role("heading", level=2, name=label, exact=True)).first
        section.wait_for(state="visible", timeout=15_000 * TIME_SCALE)
        wait_until(lambda: section.locator("[data-agent-preset-id]").count() > 0, "the Agent presets roster", 20)
        return dialog, section

    def close_settings(self) -> None:
        dialog = self.page.locator('[role="dialog"][data-shortcut-modal="settings"]')

        def shown() -> bool:
            return bool(dialog.count()) and dialog.first.is_visible()
        for attempt in range(3):  # Escape closes an open menu of the dialog first, then the dialog
            if not shown():
                return
            self.page.keyboard.press("Escape")
            try:
                wait_until(lambda: not shown(), "the Settings dialog to close", 3 if attempt == 0 else 10)
            except CheckFailed:
                if attempt == 2:
                    raise

    def set_language(self, lang: str) -> None:
        """Pick the language in Settings -> General and wait until the page has settled in it. Reads what the page
        shows first: ``self.lang`` changes only once a language is seen settled, and a page that had left that
        language by itself is recorded as ``reverted`` (note_switches fails the step for it)."""
        dialog = self.open_settings()
        entry: dict = {"from": self.lang, "to": lang, "settled": False, "trail": []}
        pending = self.switch_pending()
        self.switches.append(entry)
        before = wait_until(lambda: (st := self.language_state()).get("selector") and st,
                            "the Language selector in Settings", 30)
        entry["before"] = before
        if not pending and language_problems(before, self.lang):
            before = self._await_return(entry, before)
        clicked = before["selector"] != lang
        kept = self._safe(self.stored) if clicked and self.stored is not None else None
        if clicked:
            dialog.locator('button[aria-haspopup="menu"]').filter(
                has_text=LANGUAGE_OPTION[before["selector"]]).first.click()
            self._menu_option(LANGUAGE_OPTION[lang]).click()
        started = time.monotonic()
        if clicked and self.stored is not None:
            self._await_store(entry, lang, started, kept)
        entry["after"] = self.settle_language(lang, entry["trail"], origin=started)
        flips = flip_backs(entry["trail"], lang)
        if flips:
            entry["flipped_back"] = flips
        entry.update(settled=True, seconds=round(time.monotonic() - started, 1))
        self.lang = lang

    def _await_return(self, entry: dict, seen: dict) -> dict:
        """The page shows something other than the language it was set to (``seen``), with no switch of the check's
        on its way: wait (bounded, LANGUAGE_RETURN_S) for it to come back by itself. Back: kept as
        ``transient_reversion`` with its timings (a warning). Not back: ``reverted`` with the states seen (a failure).
        Returns the page's state afterwards."""
        noticed = time.monotonic()
        trail = [{"at_s": 0.0, **seen}]
        try:
            back = self.settle_language(self.lang, trail, LANGUAGE_RETURN_S, origin=noticed)
        except CheckFailed:
            entry["reversion_trail"] = trail
            entry["reverted"] = (
                f"the page was left in {LANGUAGE_OPTION[self.lang]} and now shows something else: "
                f"{'; '.join(language_problems(seen, self.lang))}; it did not come back to "
                f"{LANGUAGE_OPTION[self.lang]} within {LANGUAGE_RETURN_S * TIME_SCALE:.0f} s; states seen: "
                f"{json.dumps(trail[-6:], ensure_ascii=False)}")
            return wait_until(lambda: (st := self.language_state()).get("selector") and st,
                              "the Language selector in Settings", 30)
        entry["transient_reversion"] = {"seen": seen, "back_after_s": shown_at(trail, self.lang), "trail": trail}
        return back

    def _await_store(self, entry: dict, lang: str, started: float, kept) -> None:
        """Wait (bounded, LANGUAGE_STORE_S, advisory) until the profile's settings differ from ``kept`` (read before the
        choice) and hold ``lang``, adding what the page shows meanwhile to the switch's trail; records
        ``stored_after_s``, or ``store_not_seen``."""
        def stored() -> bool:
            note_state(entry["trail"], self.language_state(), started)
            now = self.stored()
            return now != kept and lang in stored_languages(now)
        try:
            wait_until(stored, f"{LANGUAGE_OPTION[lang]} in the profile's settings", LANGUAGE_STORE_S, interval=0.2)
            entry["stored_after_s"] = round(time.monotonic() - started, 1)
        except CheckFailed:
            now = self._safe(self.stored)
            entry["store_not_seen"] = {"after_s": round(time.monotonic() - started, 1),
                                       "stored": stored_languages(now) if isinstance(now, dict) else now}

    def _menu_option(self, label: str):
        page = self.page
        for role in ("menuitemradio", "menuitem", "option", "menuitemcheckbox"):
            loc = page.get_by_role(role, name=label, exact=True)
            if loc.count():
                return loc.first
        loc = page.locator('[role="menu"]').get_by_text(label, exact=True)
        wait_until(lambda: loc.count() >= 1, f"the menu option {label}", 10)
        return loc.first

    def set_theme(self, theme: str) -> None:
        dialog = self.open_settings()
        cube = dialog.get_by_role("button", name=self.L(theme), exact=True)
        wait_until(lambda: cube.count() >= 1, f"the Appearance choice {self.L(theme)}", 15)
        if cube.first.get_attribute("aria-pressed") != "true":
            cube.first.click()
        wait_until(lambda: cube.first.get_attribute("aria-pressed") == "true", f"{self.L(theme)} selected", 15)
        wait_until(lambda: self.diagnostics().get("Theme") == theme, f"the workbench's theme {theme}", 15)

    def set_prefs(self, lang: str, theme: str) -> None:
        self.set_language(lang)
        self.set_theme(theme)
        self.close_settings()

    def switch_pending(self) -> bool:
        """Whether the last language switch was never seen settled: it may still land later."""
        return bool(self.switches) and not self.switches[-1]["settled"]

    def displayed_language(self) -> str | None:
        """The language <html lang> and the host locale both name, or None while they disagree."""
        st = self.language_state()
        return next((lang for lang in LABELS if not language_problems(dict(st, dialog=None), lang)), None)

    def put_back(self, lang: str, theme: str) -> dict:
        """After a failed step: Settings closed and the look the step started from. Does nothing more when the page
        already has it and no switch is still on its way."""
        self.close_settings()
        pending = self.switch_pending()
        if pending or self.displayed_language() != lang or self.diagnostics().get("Theme") != theme:
            try:
                self.set_prefs(lang, theme)
            finally:
                self.close_settings()
                self.lang = self.displayed_language() or self.lang  # the labels the next step looks for
        return {"language": self.lang, "theme": self.diagnostics().get("Theme"), "switch_was_pending": pending}

    def expect_viewer_prefs(self, lang: str, theme: str, step: _Step | None = None, label: str = "") -> dict:
        """The Viewer document must carry the workbench's setting: compared with what the workbench itself reports."""
        diag = self.diagnostics()
        host = self.host_document()
        want = {"theme": theme, "lang": VIEWER_LOCALE[lang], "hostPrefs": "1"}
        problems = []
        if diag.get("Theme") != theme:
            problems.append(f"workbench theme {diag.get('Theme')!r}, set {theme!r}")
        if not diag.get("Host locale", "").startswith(lang) or diag.get("Viewer locale") != VIEWER_LOCALE[lang]:
            problems.append(f"workbench locale {diag.get('Host locale')!r}/{diag.get('Viewer locale')!r}, set {lang!r}")
        if not str(host.get("lang", "")).lower().startswith(lang):
            problems.append(f"workbench <html lang> {host.get('lang')!r}, set {lang!r}")
        got = {}
        try:
            got = wait_until(lambda: (p := self.viewer_prefs()) and all(p.get(k) == v for k, v in want.items()) and p,
                             f"the Viewer document at {want}", 20)
        except CheckFailed as exc:
            problems.append(str(exc))
        observed = {"workbench": {"theme": diag.get("Theme"), "host_locale": diag.get("Host locale"),
                                  "viewer_locale": diag.get("Viewer locale"), "html_lang": host.get("lang"),
                                  "body_dark": host.get("dark")},
                    "viewer_document": got or self._safe(self.viewer_prefs)}
        if step is not None:
            step.observe(f"prefs{label}", observed)
            for p in problems:
                step.check(False, p)
        elif problems:
            raise CheckFailed("; ".join(problems))
        return observed

    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            return f"{type(exc).__name__}: {exc}"

    def session_row(self, session_id: str, workspace_id: str | None = None):
        """The visible sidebar row of a Session, opening its workspace's row first when needed."""
        page = self.page
        row = page.locator(f'[data-row-key="session:{session_id}"]')

        def shown():
            return row.count() and row.first.is_visible()
        if not shown():
            rows = ([page.locator(f'[data-row-key="workspace:{workspace_id}"]')] if workspace_id else
                    [page.locator('[data-row-key^="workspace:"]').nth(i)
                     for i in range(page.locator('[data-row-key^="workspace:"]').count())])
            for wrow in rows:
                for _ in range(2):  # a click toggles the row: at most twice
                    if shown():
                        break
                    with contextlib.suppress(Exception):
                        wrow.first.click() if workspace_id else wrow.click()
                    with contextlib.suppress(CheckFailed):
                        wait_until(shown, f"the row of {session_id}", 3)
        wait_until(shown, f"the row of {session_id}", 15)
        return row.first

    def open_session(self, session_id: str, workspace_id: str | None = None) -> None:
        """Switch to a Session through its row in the sidebar: the workbench shows it by itself."""
        self.session_row(session_id, workspace_id).click()
        self.expect_session(session_id, 15, f"after a click on the row of {session_id}")

    def expect_session(self, session_id: str, timeout: float, what: str) -> None:
        """The workbench (never the runtime's own conversation page) bound to ``session_id``."""
        try:
            wait_until(lambda: self.workbench_shown() and self.session_id() == session_id,
                       f"the workbench on {session_id} {what}", timeout, interval=0.2)
        except CheckFailed as exc:
            if not self.workbench_shown():
                raise CheckFailed(f"landed on the runtime's own conversation page, not the OS Optics workbench "
                                  f"{what}") from None
            raise CheckFailed(f"the workbench shows {self.session_id()!r}, not {session_id} {what}: {exc}") from None

    def register_workspace(self, path: Path) -> dict:
        """Register ``path`` as a workspace (what Open folder does; an already registered folder is kept): its id,
        title and whether it was new."""
        created = self.api("workspace", "create", {"path": str(path)})
        ws = (created or {}).get("workspace") or {}
        return {"id": ws.get("workspaceId"), "title": ws.get("title") or ws.get("name") or path.name,
                "created": (created or {}).get("created")}

    def click_new_session(self, ws: dict) -> None:
        """New session through the workspace row's own button (the runtime reuses the workspace's blank Session)."""
        row = self.page.locator(f'[data-row-key="workspace:{ws["id"]}"]')
        wait_until(lambda: row.count() >= 1 and row.first.is_visible(), f"the workspace {ws['title']!r} in the sidebar",
                   20)
        if row.first.get_attribute("aria-expanded") == "false":
            row.first.click()
        row.first.hover()
        self.page.locator(f'button[aria-label="{self.L("new_session").format(name=ws["title"])}"]').first.click()

    def new_session_in(self, path: Path) -> tuple[dict, str]:
        """Register ``path`` as a workspace and start a Session in it from its sidebar row; returns the registration
        and the new Session id."""
        before = self.session_id()
        ws = self.register_workspace(path)
        self.click_new_session(ws)
        self.expect_workbench(what=f"after New session in {ws['title']!r}")
        wait_until(lambda: self.session_id() not in ("", before), f"a new Session in {ws['title']!r}", 20)
        wait_until(lambda: self.page.locator("[data-composer-input]").count() == 1, "exactly one composer", 30)
        return ws, self.session_id()

    def api(self, namespace: str, method: str, request=None, args=None):
        """The runtime's API as the page calls it (the browser's own session cookie)."""
        payload = {"args": args if args is not None else ({} if request is None else {"request": request})}
        res = self.page.request.post(f"{self.origin}/api/{namespace}/{method}", data=json.dumps({
            "type": "client-request", "rpcId": str(uuid.uuid4()), "method": f"{namespace}/{method}",
            "payload": payload}), headers={"content-type": "application/json"})
        body = res.json() if "json" in (res.headers.get("content-type") or "") else res.text()
        result = body.get("result") if isinstance(body, dict) else None
        if res.status == 200 and isinstance(result, dict) and result.get("ok") is True:
            return result.get("value")
        raise CheckFailed(f"{namespace}/{method}: HTTP {res.status} {json.dumps(body)[:1500]}")


# ------------------------------------------------------------------------------------------------------- the check

def build_meta(app: App, archive: Path | None) -> dict:
    info = app.info
    ci = {}
    if os.environ.get("GITHUB_RUN_ID"):
        ci = {"run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
              "sha": os.environ.get("GITHUB_SHA"), "ref": os.environ.get("GITHUB_REF"),
              "run_url": f"{os.environ.get('GITHUB_SERVER_URL')}/{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/"
                         f"{os.environ['GITHUB_RUN_ID']}"}
    components = info.get("components") if isinstance(info.get("components"), dict) else {}
    return {"bundle": app.root.name, "archive": archive.name if archive else None,
            "archive_sha256": _sha256(archive) if archive else None,
            "build": {k: info.get(k) for k in ("product", "version", "target", "release_grade", "dev", "lock_sha256",
                                                "source_commit", "commit", "built_at", "build_id") if k in info},
            "components": {k: (v.get("version") if isinstance(v, dict) else v) for k, v in components.items()},
            "host": {"platform": sys.platform, "machine": platform.machine(), "release": platform.release(),
                     "python": platform.python_version()},
            "ci": ci, "time_scale": TIME_SCALE, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_case(app: App, case: str, step: _Step) -> str:
    """The Kit case as the workspace's delivered Project (deliverable/project.json), before the first start."""
    dest = app.scratch / "cases"
    for name in (case, FALLBACK_CASE) if case != FALLBACK_CASE else (case,):
        out = app.kit("cases", "copy", name, "--dest", dest)
        project = dest / name / "project.json"
        if out.returncode == 0 and project.is_file():
            deliverable = app.workspace / "deliverable"
            deliverable.mkdir(parents=True, exist_ok=True)
            shutil.copy2(project, deliverable / "project.json")
            step.observe("case", name)
            return name
        step.observe(f"cases copy {name}", f"exit {out.returncode}: {out.stderr[-600:]}")
    raise CheckFailed("no Kit case could be copied")


def http_status(url: str, timeout: float = 5) -> str:
    """A direct GET from this process (no proxy): the HTTP status, or why there was none."""
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


SETTINGS_FILES = ("dsh/cordis.patch.yml", "dsh/profiles/web/cordis.patch.yml")


def read_shared(path: Path) -> str:
    """A file's text, read without getting in the way of another process replacing it. On Windows Python's open()
    denies delete sharing, so while the check holds the file open the runtime's atomic write (a rename over it) fails
    with EPERM, and after a few retries the runtime gives the write up (dsh-atomic-write); a check that polls the
    settings file would then cause the very reversion it looks for. This opens it with read, write and delete
    sharing, as Node does."""
    if os.name != "nt":
        return path.read_text(encoding="utf-8")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    generic_read, share_all, open_existing, normal = 0x80000000, 0x7, 3, 0x80
    handle = kernel32.CreateFileW(str(path), generic_read, share_all, None, open_existing, normal, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except OSError:
        kernel32.CloseHandle(handle)
        raise
    with open(fd, "rb") as f:  # closes the handle too
        return f.read().decode("utf-8")


def stored_settings(app: App) -> dict:
    """The theme and locale entries of the profile's settings files (``- id: ui-theme`` / ``- id: locale`` blocks of
    cordis.patch.yml), as lines; nothing else of the file."""
    out: dict = {}
    for rel in SETTINGS_FILES:
        path = app.data / rel
        text = read_shared(path) if path.is_file() else ""
        blocks: dict = {}
        current = None
        for line in text.splitlines():
            m = re.match(r"\s*-\s+id:\s*['\"]?([\w.-]+)", line)
            if m:
                current = m.group(1) if m.group(1) in ("ui-theme", "locale") else None
            if current:
                blocks.setdefault(current, []).append(line.strip()[:120])
        if blocks:
            out[rel] = {k: v[:12] for k, v in blocks.items()}
    return out


def persisted_prefs(app: App, lang: str, theme: str) -> bool:
    """Whether a settings file's ui-theme entry holds ``preference: <theme>`` and its locale entry names ``lang``."""
    for blocks in stored_settings(app).values():
        theme_text = "\n".join(blocks.get("ui-theme", []))
        locale_text = "\n".join(blocks.get("locale", []))
        if (re.search(rf"preference:\s*['\"]?{theme}\b", theme_text)
                and re.search(rf":\s*['\"]?{lang}(?:-\w+)?['\"]?\s*$", locale_text, re.M)):
            return True
    return False


def stored_languages(stored: dict) -> list[str]:
    """The languages (keys of LABELS) the locale entries of stored_settings name, in file order."""
    found = []
    for blocks in stored.values():
        for line in blocks.get("locale", []):
            m = re.search(r":\s*['\"]?([a-z]{2})(?:-\w+)?['\"]?\s*$", line)
            if m and m.group(1) in LABELS and m.group(1) not in found:
                found.append(m.group(1))
    return found


# ------------------------------------------------------------------------------------------------------- the runtime's own strings

_JS_STRING = r"""(?P<q>['"`])(?P<v>(?:\\.|(?!(?P=q))[^\\])*)(?P=q)"""


def _js_unescape(text: str) -> str:
    def one(m):
        c = m.group(1)
        if c.startswith("u"):
            return chr(int(c[1:], 16))
        return {"n": "\n", "t": "\t", "r": "\r", "0": "\0"}.get(c, c)
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", one, text)


def _package_sources(package_dir: Path) -> tuple[list[Path], list[Path]]:
    """A runtime package's dictionary sources: its TypeScript locale modules first (``src/**/locales*.ts``,
    ``src/locales/*.ts``), then its built client code (``lib/**/*.js``)."""
    src = package_dir / "src"
    dictionaries = sorted({*src.rglob("locales*.ts"), *src.rglob("locales/*.ts")}) if src.is_dir() else []
    built = sorted(f for f in (package_dir / "lib").rglob("*.js")) if (package_dir / "lib").is_dir() else []
    return [f for f in dictionaries if not f.name.endswith(".d.ts")], built


def runtime_strings(root: Path, package: str, key: str) -> list[str]:
    """Every value of dictionary ``key`` in the bundled runtime package (every language its dictionaries hold), read
    from its locale modules, else from its built client code. CheckFailed when the package or the key is not found: a
    re-pinned runtime that moved them must be re-read, never checked against nothing."""
    package_dir = root.joinpath(*RUNTIME_SCOPE, package)
    if not package_dir.is_dir():
        raise CheckFailed(f"the bundled runtime has no package {package} (re-read BRAND_KEYS for the pinned runtime)")
    pattern = re.compile(r"(?<![\w.$-])(?P<k>['\"]?)" + re.escape(key) + r"(?P=k)\s*:\s*" + _JS_STRING)
    for files in _package_sources(package_dir):
        values: list[str] = []
        for file in files:
            text = file.read_text(encoding="utf-8", errors="replace")
            values += [_js_unescape(m.group("v")) for m in pattern.finditer(text)]
        values = list(dict.fromkeys(v for v in values if v.strip()))
        if values:
            return values
    raise CheckFailed(f"no dictionary entry {key!r} in the bundled {package} (re-read BRAND_KEYS for the pinned runtime)")


def runtime_fish(root: Path) -> dict:
    """The runtime's fish logo as it ships: {"viewbox": [0, 0, w, h], "path": d}, from its source or built code."""
    package, viewbox_name, path_name = FISH_SOURCE
    package_dir = root.joinpath(*RUNTIME_SCOPE, package)
    box = re.compile(re.escape(viewbox_name) + r"\s*=\s*\{\s*width\s*:\s*([\d.]+)\s*,\s*height\s*:\s*([\d.]+)\s*\}")
    path = re.compile(re.escape(path_name) + r"\s*=\s*" + _JS_STRING)
    files = [f for group in _package_sources(package_dir) for f in group] if package_dir.is_dir() else []
    if package_dir.is_dir():
        files = sorted((package_dir / "src").rglob("*.tsx")) + files if (package_dir / "src").is_dir() else files
    found: dict = {}
    for file in files:
        text = file.read_text(encoding="utf-8", errors="replace")
        if "viewbox" not in found and (m := box.search(text)):
            found["viewbox"] = [0.0, 0.0, float(m.group(1)), float(m.group(2))]
        if "path" not in found and (m := path.search(text)):
            found["path"] = " ".join(_js_unescape(m.group("v")).split())
        if len(found) == 2:
            return found
    raise CheckFailed(f"the fish logo ({viewbox_name}, {path_name}) is not in the bundled {package} "
                      "(re-read FISH_SOURCE for the pinned runtime)")


def brand_strings(root: Path) -> dict:
    """{where: {"<package> <key>": [values]}} for BRAND_KEYS, from the bundled runtime."""
    out: dict = {}
    for where, package, key in BRAND_KEYS:
        out.setdefault(where, {})[f"{package} {key}"] = runtime_strings(root, package, key)
    return out


def _norm(text: str) -> str:
    return " ".join(str(text).split())


def brand_findings(page_text: str, leaves: list[str], svgs: list[dict], strings: dict, fish: dict) -> list[str]:
    """What of the runtime's brand a workbench page shows: ``page_text`` (its document's visible text, frames not
    included), ``leaves`` (the own text of its visible leaf elements), ``svgs`` ([{"viewBox", "paths"}]) against
    ``strings`` (brand_strings, without "settings") and ``fish`` (runtime_fish)."""
    found = []
    text = _norm(page_text)
    for name, values in strings.get("page", {}).items():
        found += [f"{name} {v!r} in the page" for v in values if _norm(v) and _norm(v) in text]
    own = {_norm(t) for t in leaves}
    for name, values in strings.get("badge", {}).items():
        found += [f"{name} {v!r} as an element's text" for v in values if _norm(v) in own]
    for svg in svgs:
        box = [float(x) for x in re.findall(r"-?[\d.]+", str(svg.get("viewBox") or ""))]
        if len(box) == 4 and all(abs(a - b) < 1e-6 for a, b in zip(box, fish["viewbox"])):
            found.append(f"an svg with the fish logo's viewBox {svg.get('viewBox')!r}")
        if any(_norm(d) == fish["path"] for d in svg.get("paths") or []):
            found.append("an svg drawing the fish logo's path")
    return found


def settings_findings(dialog_text: str, strings: dict) -> list[str]:
    text = _norm(dialog_text)
    return [f"{name} {v!r} in Settings -> General" for name, values in strings.get("settings", {}).items()
            for v in values if _norm(v) and _norm(v) in text]


def plugin_preset_copy(root: Path) -> dict:
    """Whether the bundle's workbench plugin carries the OS Optics copy of Settings -> Agent presets
    (os-optics-harness#154), read from its built client in the bundled plugin tarball (plugins/): {"plugin": file name,
    "preset_copy": bool, "markers": [the PRESET_COPY_MARKERS found]}. CheckFailed when the bundle has no one plugin
    tarball with a lib/client.js."""
    tarballs = sorted((root / "plugins").glob("dsh-plugin-os-optics-*.tgz"))
    if len(tarballs) != 1:
        raise CheckFailed(f"the bundle has {len(tarballs)} workbench plugin tarballs in plugins/, not one")
    try:
        with tarfile.open(tarballs[0], "r:gz") as archive:
            member = archive.extractfile("package/lib/client.js")
            text = member.read().decode("utf-8", errors="replace") if member is not None else ""
    except (KeyError, tarfile.TarError, OSError) as exc:
        raise CheckFailed(f"the bundled {tarballs[0].name} has no readable lib/client.js: {exc}") from exc
    if not text:
        raise CheckFailed(f"the bundled {tarballs[0].name} has an empty lib/client.js")
    markers = [m for m in PRESET_COPY_MARKERS if m in text]
    return {"plugin": tarballs[0].name, "preset_copy": bool(markers), "markers": markers}


def stale_marker_warning(gate: dict, findings: int) -> str | None:
    """The warning of an Agent presets step whose bundled plugin lacks PRESET_COPY_MARKERS (``gate``, from
    plugin_preset_copy) although the page showed none of the runtime's naming (``findings``: 0): the fix is there
    under another name, so the markers are stale and a later regression would read KNOWN instead of FAIL. None
    otherwise."""
    if gate.get("preset_copy") or findings:
        return None
    return (f"the bundled {gate.get('plugin')} holds none of the preset-copy markers {list(PRESET_COPY_MARKERS)}, yet "
            f"the page already shows the fixed wording: the markers look stale (update PRESET_COPY_MARKERS), and until "
            f"then a regression here would be labelled a known failure of {PRESET_COPY_ISSUE.split(':', 1)[0]}")


def preset_findings(text: str, runtime: dict, where: str) -> list[str]:
    """What of the runtime's own naming the visible ``text`` of an Agent presets surface shows: PRESET_FORBIDDEN, and
    any of ``runtime`` ({"<package> <key>": [the runtime's texts]}, PRESET_RUNTIME_KEYS read by runtime_strings)."""
    shown = _norm(text)
    found = [f"{where} shows {what} ({m.group(0)!r})" for what, pattern in PRESET_FORBIDDEN
             if (m := pattern.search(shown))]
    for name, values in runtime.items():
        found += [f"{where} shows the runtime's own {name} {v[:90]!r}" for v in values if _norm(v) and _norm(v) in shown]
    return found


def preset_wording_problems(section_text: str, creator_text: str | None, where: str) -> list[str]:
    """The OS Optics wording an Agent presets section must show: the product's name in the section and, where the
    roster has Creator mode (``creator_text`` its card's text, None when the roster has no such card), in its card."""
    problems = []
    if PRODUCT_WORDING not in _norm(section_text):
        problems.append(f"{where} does not name {PRODUCT_WORDING}")
    if creator_text is not None and PRODUCT_WORDING not in _norm(creator_text):
        problems.append(f"{where}: Creator mode's card does not name {PRODUCT_WORDING}")
    return problems


def luminance(css_color: str) -> float | None:
    """Relative luminance (0-1, WCAG) of a CSS ``rgb()``/``rgba()`` colour; None for anything else."""
    m = re.match(r"rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)", str(css_color or ""))
    if not m:
        return None
    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(float(x)) for x in m.groups())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


#: An element's effective background: its own or its nearest ancestor's first opaque background colour.
OPAQUE_BACKGROUND_JS = r"""el => { for (let n = el; n; n = n.parentElement) {
    const b = getComputedStyle(n).backgroundColor;
    if (b && b !== 'transparent' && !/^rgba\(.*,\s*0\)$/.test(b)) return b; } return null }"""


#: The middle of the 0-255 grey scale and of WCAG relative luminance: a light surface lies above it, a dark one below.
MID_GREY, MID_LUMINANCE = 127.5, luminance("rgb(118, 118, 118)")


def look_problems(theme: str, background: str | None, mean_grey: float | None, host_dark: bool) -> list[str]:
    """Whether a surface follows the runtime's appearance ``theme``: its effective CSS background and the mean grey of
    its pixels on the light side of the middle in Light and on the dark side in Dark, as the host document's own dark
    flag says."""
    problems = []
    dark = theme == "dark"
    if host_dark != dark:
        problems.append(f"the workbench document is {'dark' if host_dark else 'light'} with Appearance {theme}")
    lum = luminance(background or "")
    if lum is None:
        problems.append(f"no opaque background colour ({background!r})")
    elif (lum < MID_LUMINANCE) != dark:
        problems.append(f"its background {background} (luminance {lum:.2f}) is not {theme}")
    if mean_grey is None:
        problems.append("its pixels were not measured")
    elif (mean_grey < MID_GREY) != dark:
        problems.append(f"its pixels average grey {mean_grey:.0f} of 255: not {theme}")
    return problems


#: The classic (audit) page's engine frame, read in that page's document: the page's theme, whether the active engine
#: frame is the engine theming its own scene (viewer.js sets data-scene-theme "engine" when the engine's
#: window.__opensciViewer.themeSupport is 1, "document" when it is not), the theme the Kit gave the engine document, the
#: theme the engine says its 3D scene follows (data-os-optics-theme-applied, engine-theme.js contract) and the engine
#: document's effective background. Names observed on os-optics-kit 0.8.0+git.885b6ed and its Inspect overlay rework
#: (viewer.js, engine-theme.js) with os-optics 0.17.0+git.9509256 (viewer.js themeSupport 1).
CLASSIC_STATE_JS = """() => { const f = document.querySelector('.engine-frame.active'); let d = null;
    try { d = f && f.contentDocument; } catch (e) { d = null; }
    const w = d && d.defaultView, v = w && w.__opensciViewer;
    let bg = null;
    for (let n = d && d.body; n; n = n.parentElement) { const b = w.getComputedStyle(n).backgroundColor;
        if (b && b !== 'transparent' && !/^rgba\\(.*,\\s*0\\)$/.test(b)) { bg = b; break; } }
    return {pageTheme: document.documentElement.getAttribute('data-os-optics-theme'), path: location.pathname,
            frame: !!f, sceneTheme: f ? f.getAttribute('data-scene-theme') : null,
            engineTheme: d ? d.documentElement.getAttribute('data-os-optics-theme') : null,
            applied: d ? d.documentElement.getAttribute('data-os-optics-theme-applied') : null,
            themeSupport: v ? (v.themeSupport ?? null) : null, engineBackground: bg,
            loaded: !!(d && d.readyState === 'complete')} }"""

#: A point of the Live page's 3D stage that nothing covers (relative to #stage), or null: a click there only gives the
#: page the keyboard (the stage has no click action; an open tree closes on a press outside it).
FREE_STAGE_POINT_JS = """() => { const st = document.getElementById('stage'); if (!st) return null;
    const r = st.getBoundingClientRect();
    for (const fy of [0.5, 0.4, 0.6, 0.3, 0.7]) for (const fx of [0.5, 0.4, 0.6, 0.3, 0.7]) {
        const x = r.left + r.width * fx, y = r.top + r.height * fy, e = document.elementFromPoint(x, y);
        if (e && st.contains(e)) return {x: Math.round(x - r.left), y: Math.round(y - r.top)}; }
    return null }"""

#: The engine document's 3D scene: the index of its largest visible canvas (the renderer's), or -1.
ENGINE_SCENE_CANVAS_JS = """() => { let best = -1, area = 0;
    document.querySelectorAll('canvas').forEach((c, i) => { const r = c.getBoundingClientRect();
        if (r.width * r.height > area) { area = r.width * r.height; best = i; } });
    return area >= 64 ? best : -1 }"""

#: The Live page's 3D stage: the renderer's canvas (window.__live.stage, live-scene.js), for its box in the window.
LIVE_STAGE_JS = """() => { const st = window.__live && window.__live.stage;
    const c = st && st.renderer && st.renderer.domElement; return c && c.isConnected ? c : null }"""

#: The Live page's parts a user sees (boxes in the frame), its layout (<html data-os-optics-layout>: "workspace" or
#: "presentation"; null for a Kit without layouts) and its diagnostics control (#diagbtn, the workspace layout's
#: drawer of commands, activity and rate: #status).
VIEWER_PARTS_JS = """() => {
    const r = id => { const e = document.getElementById(id); if (!e) return null;
        const b = e.getBoundingClientRect(); return {w: Math.round(b.width), h: Math.round(b.height),
        hidden: !!e.hidden, text: (e.innerText || '').trim().slice(0, 160)} };
    const btn = document.getElementById('diagbtn');
    return {layout: document.documentElement.getAttribute('data-os-optics-layout'),
            tree: r('dtree'), treeItems: document.querySelectorAll('#dtree [role=treeitem]').length,
            results: r('results'), status: r('status'), activityChart: r('trace'), rateChart: r('rate'),
            tabs: r('tabs-track'), diagButton: r('diagbtn'),
            diagExpanded: btn ? btn.getAttribute('aria-expanded') : null,
            noGL: window.__live?.stage?.noGL ?? null} }"""


def _shown(part: dict | None) -> bool:
    return bool(part) and not part.get("hidden") and part.get("w", 0) > 0 and part.get("h", 0) > 0


def rendered_layout_problems(parts: dict | None, want: str) -> list[str]:
    """Whether the Live document (VIEWER_PARTS_JS) is laid out as ``want``, not only named so: Command Center
    ("presentation") shows the activity chart and no diagnostics control; Engineering View ("workspace") shows the
    control, and the chart only in the drawer it opens."""
    if not parts:
        return ["the Live document was not read"]
    problems = []
    if parts.get("layout") != want:
        problems.append(f"the Live document's layout is {parts.get('layout')!r}, not {want!r}")
    if _shown(parts.get("diagButton")) != (want == "workspace"):
        problems.append(f"layout {want}: the Live page's diagnostics control is "
                        f"{'missing' if want == 'workspace' else 'on screen'}")
    if want == "presentation" and not _shown(parts.get("activityChart")):
        problems.append("layout presentation: the Live page's activity chart is not on screen")
    if want == "workspace" and parts.get("diagExpanded") != "true" and _shown(parts.get("activityChart")):
        problems.append("layout workspace: the activity chart is on screen while the diagnostics drawer is closed")
    return problems


#: Every iframe put into the workbench page from its navigation on, also one removed again at once: the Viewer's
#: boundary frame ("viewer"), the hidden frame in which the workbench checks that a Viewer answers ("probe", short-lived
#: and repeated while a view shows the Viewer; it draws nothing) or another one.
FRAME_LOG_JS = """if (window === window.top) { window.__osGuiFrames = [];
    new MutationObserver(records => { for (const r of records) for (const n of r.addedNodes) {
        if (n.nodeType !== 1) continue;
        for (const f of n.matches('iframe') ? [n] : n.querySelectorAll('iframe')) window.__osGuiFrames.push({
            kind: f.hasAttribute('data-os-optics-viewer-frame') ? 'viewer' : f.hasAttribute('data-os-optics-probe')
                ? 'probe' : 'other', at_ms: Math.round(performance.now())}); }
    }).observe(document, {childList: true, subtree: true}); }"""


def frame_counts(frames: list[dict]) -> dict:
    return {kind: sum(1 for f in frames if f["kind"] == kind) for kind in ("viewer", "probe", "other")}


def activity_chart_problems(closed: dict, opened: dict | None) -> list[str]:
    """Why the Live page's activity chart is not where its layout puts it (VIEWER_PARTS_JS states). The presentation
    layout (and a Kit without layouts) always shows its instrument deck: the chart is visible in ``closed``, the page
    as it is. The workspace layout shows diagnostics on demand: as the page is (``closed``) the drawer is collapsed
    (its control shown, not expanded, no chart), and after the user's click on the control (``opened``) the control
    is expanded and the drawer shows the chart. Empty when it is."""
    if closed.get("layout") != "workspace":
        return [] if _shown(closed.get("activityChart")) else ["no visible activity chart in the Viewer"]
    problems = []
    if not _shown(closed.get("diagButton")):
        problems.append("the workspace layout shows no diagnostics control")
    if closed.get("diagExpanded") != "false" or _shown(closed.get("status")) or _shown(closed.get("activityChart")):
        problems.append("the workspace layout's diagnostics drawer is not collapsed by default "
                        f"(aria-expanded {closed.get('diagExpanded')!r})")
    if opened is None:
        problems.append("the diagnostics drawer was not opened")
    elif opened.get("diagExpanded") != "true" or not _shown(opened.get("activityChart")):
        problems.append("opening diagnostics shows no activity chart "
                        f"(aria-expanded {opened.get('diagExpanded')!r})")
    return problems


def engine_classic_problems(state: dict | None, theme: str) -> list[str]:
    """Why the classic page's engine frame (CLASSIC_STATE_JS) does not show the bundled engine theming its own 3D
    scene in ``theme``: an engine without theme support keeps the scene document's backdrop (data-scene-theme
    "document") and never marks data-os-optics-theme-applied, whatever the Kit page around it does."""
    if not state:
        return ["no classic page"]
    problems = []
    if not state.get("frame"):
        return ["the classic page has no active engine frame"]
    if state.get("pageTheme") != theme:
        problems.append(f"the classic page is {state.get('pageTheme')!r}, the workbench {theme!r}")
    if state.get("themeSupport") != 1 or state.get("sceneTheme") != "engine":
        problems.append(f"the engine does not theme its 3D scene (themeSupport {state.get('themeSupport')!r}, "
                        f"data-scene-theme {state.get('sceneTheme')!r}): not the theme-capable engine")
    if state.get("engineTheme") != theme or state.get("applied") != theme:
        problems.append(f"the engine document is {state.get('engineTheme')!r} and its scene follows "
                        f"{state.get('applied')!r} (data-os-optics-theme-applied), not {theme!r}")
    return problems


def agent_runs(before: dict, after: dict, case_key: str) -> list[str]:
    """The attempts of case ``case_key`` the Live page learnt of between two LIVE_STATE_JS states (``atts`` maps an
    attempt's key to its case; an older list of keys counts by its ``<case>/`` prefix)."""
    def of_case(st: dict) -> set:
        atts = st.get("atts") or {}
        if isinstance(atts, dict):
            return {k for k, c in atts.items() if c == case_key}
        return {k for k in atts if str(k).startswith(case_key + "/")}
    return sorted(of_case(after) - of_case(before))


def published_cases(before: dict, after: dict, session: str | None = None) -> list[str]:
    """The cases of the attempts the Live page learnt of between two LIVE_STATE_JS states, in the page's order: those
    conversation ``session`` published when the page records who published them (``sessions``), else every new one.
    An ordinary ``os-optics project run`` names no case, so the case its publication gets is read here."""
    def cases_of(st: dict) -> dict:
        atts = st.get("atts") or {}
        return atts if isinstance(atts, dict) else {k: str(k).split("/", 1)[0] for k in atts}
    old, new = cases_of(before), cases_of(after)
    fresh = [k for k in new if k not in old and new[k]]
    who = after.get("sessions") if isinstance(after.get("sessions"), dict) else {}
    if session is not None and any(who.get(k) for k in fresh):
        fresh = [k for k in fresh if who.get(k) == session]
    return list(dict.fromkeys(new[k] for k in fresh))


def stage_changed(before: dict, after: dict, case_key: str, frames_later: int | None = None) -> list[str]:
    """Why the Viewer's stage did not move to the run of case ``case_key`` between two Live page states (LIVE_STATE_JS).
    The verdict is the page's own state, not pixels (the Live stage animates and its camera moves, so two shots differ
    with or without a new run): a new attempt of that case, the case featured, its bench the featured model with a
    snapshot other than before's, the renderer drawing that very model (in its scene, the curtain lifted, WebGL on)
    and, given ``frames_later`` (the renderer's frame count a moment after ``after``), frames drawn since. Empty when
    it moved."""
    problems = []
    if not agent_runs(before, after, case_key):
        problems.append(f"the Live page learnt of no new run of {case_key!r}")
    if after.get("caseKey") != case_key or after.get("owner") != case_key:
        problems.append(f"the stage features {after.get('caseKey')!r} / {after.get('owner')!r}, not {case_key!r}")
    elif after.get("snapshot") in (None, before.get("snapshot")):
        problems.append(f"the bench of {case_key!r} has no snapshot of its own ({after.get('snapshot')!r})")
    stage = after.get("stage") or {}
    if stage.get("owner") != case_key or not stage.get("featured"):
        problems.append(f"the 3D stage draws {stage.get('owner')!r}, not the featured bench of {case_key!r}")
    elif not stage.get("inScene"):
        problems.append("the featured bench is not in the 3D scene")
    if stage.get("curtainHeld"):
        problems.append("the stage is still curtained")
    if stage.get("noGL"):
        problems.append("the stage has no WebGL, so nothing is drawn")
    if frames_later is not None and isinstance(stage.get("frames"), int) and frames_later <= stage["frames"]:
        problems.append(f"the renderer drew no frame after the move (frame {stage['frames']} -> {frames_later})")
    return problems


NO_COUNT = "\u2014"  # the stats strip's "targets met" with nothing to count


def scope_problems(st: dict | None, session: str, want: str, case_key: str | None = None,
                   others: tuple[str, ...] = ()) -> list[str]:
    """Why the Live page (a LIVE_STATE_JS state) is not scoped to conversation ``session`` in scope state ``want``
    (contract C2). ``waiting``: nothing of this conversation yet, so nothing featured (no case of another conversation,
    no home bench presented as this design) and "targets met" shows NO_COUNT. ``own``: ``case_key`` is this
    conversation's, featured, with a count of its own. Either way the stage never features a case of ``others``
    (another conversation's or workspace's). Empty when it is."""
    if not st:
        return ["no Live page state"]
    scope = st.get("scope")
    if not isinstance(scope, dict):
        return ["the Live page has no scope() (a Kit without per-conversation scope, or the page is not the Live page)"]
    problems = []
    own = list(scope.get("own") or [])
    featured = st.get("caseKey")
    if scope.get("session") != session:
        problems.append(f"the Live page is scoped to {scope.get('session')!r}, not this conversation {session!r}")
    if scope.get("state") != want:
        problems.append(f"the Live page's scope state is {scope.get('state')!r}, not {want!r}")
    if want == "waiting":
        if own:
            problems.append(f"a new conversation already owns {own}")
        if featured is not None:
            problems.append(f"a conversation with nothing published features {featured!r}")
        if st.get("met") != NO_COUNT:
            problems.append(f"'targets met' shows {st.get('met')!r} for a conversation with no result, not {NO_COUNT}")
    elif want == "own":
        if case_key not in own:
            problems.append(f"{case_key!r} is not among the conversation's own cases {own}")
        if featured != case_key:
            problems.append(f"the stage features {featured!r}, not the conversation's own {case_key!r}")
        if st.get("met") in (None, "", NO_COUNT):
            problems.append(f"'targets met' shows {st.get('met')!r}, not the conversation's own count")
    if featured is not None and featured in others:
        problems.append(f"the stage features {featured!r}, a case of another conversation")
    return problems


def case_sessions(case_list: dict | None, case_key: str) -> list | None:
    """The publishing conversations ``os-optics-kit live case list`` records for ``case_key`` (its ``sessions``), or
    None when the case or the field is missing."""
    for row in (case_list or {}).get("cases") or []:
        if isinstance(row, dict) and row.get("case_key") == case_key:
            sessions = row.get("sessions")
            return list(sessions) if isinstance(sessions, list) else None
    return None


def dump_rows(text: str) -> dict:
    """The top-level rows of ``dsh --dump-config`` output: {row id: {"layers": the "# == ..." header naming the row's
    origin and the layers that patched it, "body": the row's lines}}."""
    rows: dict = {}
    header, current = "", None
    for line in str(text).splitlines():
        if line.startswith("# =="):
            header, current = line[4:].strip(), None
            continue
        m = re.match(r"- id:\s*['\"]?([\w.@/-]+)", line)
        if m:
            current = rows.setdefault(m.group(1), {"layers": header, "body": []})
        elif line and not line[0].isspace():
            current = None
        if current is not None:
            current["body"].append(line)
    return rows


def policy_problems(dump: str, tuning: dict, plugin: str) -> list[str]:
    """Why the composed runtime (``dsh --dump-config`` of the packaged profile with the launcher's overlays) does not
    take each of ``tuning``'s product defaults ({(row id, key): value}) from the plugin's own bundle layer (``plugin``,
    below the profile, so Settings shows, changes and resets it): the row is missing, holds another value, was not
    patched by the plugin, or a later layer (the profile file or a --patch overlay, named by path) patched it."""
    rows = dump_rows(dump)
    problems = []
    for (row_id, key), value in tuning.items():
        row = rows.get(row_id)
        if row is None:
            problems.append(f"the composed runtime has no {row_id!r} row")
            continue
        body = "\n".join(row["body"])
        found = re.search(rf"^\s+{re.escape(key)}:\s*(\S+)\s*$", body, re.M)
        got = found.group(1) if found else None
        if got != str(value):
            problems.append(f"{row_id}.{key} is {got!r}, not the product default {value}")
        layers = [part.strip() for part in re.split(r",\s*patched by\s*|,\s*", row["layers"])]
        if plugin not in layers[1:]:
            problems.append(f"{row_id} is not patched by the plugin bundle {plugin} (layers: {row['layers']!r})")
        later = [layer for layer in layers[1:] if layer != plugin and re.match(r"^([A-Za-z]:)?[\\/]", layer)]
        if later:
            problems.append(f"{row_id} is also patched by {later}: a profile or overlay layer, not the product default")
    return problems


def progress_problems(chat: str, update: str, final: str) -> list[str]:
    """Why a conversation's text does not show a turn's progress update above its final answer (after the turn)."""
    problems = []
    if update not in chat:
        problems.append("the progress update is not shown")
    if final not in chat:
        problems.append("the final answer is not shown")
    if not problems and chat.index(update) > chat.rindex(final):
        problems.append("the progress update is not above the final answer")
    return problems


class Pixels:
    """Grey-level statistics of PNG screenshots, decoded and measured by Chromium itself in a blank page of its own
    context (no image library, nothing injected into the app's pages)."""

    _JS = """async ([images, boxes, viewport]) => {
        const grey = async b64 => { const img = new Image(); img.src = 'data:image/png;base64,' + b64;
            await img.decode(); const c = new OffscreenCanvas(img.width, img.height); const g = c.getContext('2d');
            g.drawImage(img, 0, 0); return {g, scale: img.width / viewport}; };
        const shots = await Promise.all(images.map(grey));
        const lum = d => { const out = new Float32Array(d.length / 4);
            for (let i = 0, j = 0; i < d.length; i += 4, j++) out[j] = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
            return out; };
        return boxes.map(b => { const s = shots[0].scale;
            const x = Math.max(0, Math.round(b.x * s)), y = Math.max(0, Math.round(b.y * s));
            const w = Math.max(1, Math.round(b.width * s)), h = Math.max(1, Math.round(b.height * s));
            const a = lum(shots[0].g.getImageData(x, y, w, h).data);
            let mean = 0, low = 255, high = 0;
            for (const v of a) { mean += v; if (v < low) low = v; if (v > high) high = v; } mean /= a.length;
            if (shots.length < 2) return {mean, spread: high - low};
            const o = lum(shots[1].g.getImageData(x, y, w, h).data);
            let diff = 0, moved = 0; for (let i = 0; i < a.length; i++) { const d = Math.abs(a[i] - o[i]); diff += d; if (d > 32) moved++; }
            return {mean, diff: diff / a.length, moved: moved / a.length}; }); }"""

    def __init__(self, browser) -> None:
        self.browser = browser
        self._page = None

    def measure(self, images: list[bytes], boxes: list[dict], viewport_width: int) -> list[dict]:
        if self._page is None:
            self._page = self.browser.new_context().new_page()
        return self._page.evaluate(self._JS, [[base64.b64encode(i).decode("ascii") for i in images],
                                              [{k: b[k] for k in ("x", "y", "width", "height")} for b in boxes],
                                              viewport_width])

    def close(self) -> None:
        if self._page is not None:
            with contextlib.suppress(Exception):
                self._page.context.close()
            self._page = None


#: The workbench page's brand-relevant state: its visible text (frames not included), the own text of its visible
#: leaf elements, its svgs, and (observations only) the sidebar's logo row, the empty conversation's headline and its
#: Preview badges (CSS-module class names observed on @deepseek-ai/dsh 0.3.0-rc.2).
BRAND_STATE_JS = """() => {
    const shown = e => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
    const leaves = [...document.body.querySelectorAll('*')].filter(e => !e.children.length && shown(e))
        .map(e => (e.textContent || '').trim()).filter(t => t && t.length <= 120);
    const svgs = [...document.querySelectorAll('svg')].map(s => ({viewBox: s.getAttribute('viewBox'),
        paths: [...s.querySelectorAll('path')].map(p => p.getAttribute('d') || '').filter(d => d.length > 40)}));
    const hero = document.querySelector('[class*="titleGroup"]'), logo = document.querySelector('[class*="logoRow"]');
    return {text: document.body.innerText, leaves, svgs, hero: hero ? hero.innerText.trim() : null,
            sidebar: logo ? logo.innerText.trim() : null,
            previewBadges: [...document.querySelectorAll('[class*="previewBadge"]')].filter(shown).length} }"""

#: The Live page's state the agent-live step compares: the runs it knows (attempt key -> its case), its cases, what it
#: features (case, attempt, the bench model's case and snapshot) and what its 3D stage holds (the model the renderer
#: draws, whether that model's group is in the scene, the curtain, WebGL, the renderer's frame count). Names of
#: window.__live, its stage and #curtain observed on os-optics-kit 0.8.0+git.d0e3c04 Live pages (live.js, live-scene.js;
#: unchanged by KL2's working tree). Revisit when the lock's Kit moves: a renamed field fails the step, never passes it.
#: Per-conversation scope (the round's contract C2): ``scope`` is window.__live.scope() ({session, lineage, own: [case
#: keys], state: off|waiting|own|reference}, null for a Kit without it), ``met`` the stats strip's "targets met" text
#: (#nums .n-met, "—" when this conversation has no result), ``sessions`` each attempt's publishing conversation where
#: the page keeps it (an observation only).
LIVE_STATE_JS = """() => { const L = window.__live; if (!L || !L.live) return null; const S = L.show || {}, m = S.model;
    const st = L.stage || {}, sm = st.model || null, info = st.renderer && st.renderer.info;
    const atts = {}, sessions = {};
    for (const [k, a] of Object.entries(L.live.atts)) {
        atts[k] = (a && a.caseKey) || null; sessions[k] = (a && a.session) || null; }
    const curtain = document.getElementById('curtain'), met = document.querySelector('#nums .n-met b');
    let scope = null; try { scope = typeof L.scope === 'function' ? L.scope() : null; } catch (e) { scope = null; }
    return {atts, sessions, scope, met: met ? met.textContent.trim() : null, home: !!L.live.home,
            cases: L.live.caseOrder.slice(), caseKey: S.caseKey || null, attemptKey: S.attemptKey || null,
            owner: m ? m.owner || null : null, snapshot: m ? m.snapshotId || null : null,
            stage: {owner: sm ? sm.owner || null : null, snapshot: sm ? sm.snapshotId || null : null,
                    featured: !!sm && sm === m,
                    inScene: !!(sm && st.scene && st.scene.children.includes(sm.group)),
                    curtainHeld: !!(curtain && curtain.classList.contains('hold')), noGL: !!st.noGL,
                    frames: info && info.render ? info.render.frame : null},
            connected: !!L.live.connected} }"""


#: The OS Optics runtime's design bindings, relative to the data folder (OS_OPTICS_DATA_DIR): which design and working
#: copy each Session is bound to (the plugin's BINDINGS_FILE, the store every shell call's DSH_OSO_DESIGN_* come from).
BINDINGS_FILE = ("oso", "designs", "bindings.json")


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except (OSError, ValueError):
        return False
    return True


def bound_working_folder(data: Path, session: str | None, workspace: Path) -> Path | None:
    """The working folder of the design ``session`` is bound to, as the runtime recorded the binding: its ``dir``
    (DSH_OSO_DESIGN_DIR of the Session's shell calls), else the folder of the design's registration
    (``<workspace>/.os-optics/designs/<id>/design.json`` ``workdir``, then ``main`` or ``variants/<variant>``). None
    when the Session has no binding, or its folder is not an existing folder inside ``workspace``."""
    binding = session_binding(data, session)
    if binding is None:
        return None
    folder = Path(binding["dir"]) if isinstance(binding.get("dir"), str) and binding["dir"] else None
    if folder is None:
        with contextlib.suppress(OSError, ValueError, TypeError):
            record = json.loads((workspace / ".os-optics" / "designs" / binding["design"] / "design.json")
                                .read_text(encoding="utf-8"))
            variant = binding.get("variant")
            folder = workspace.joinpath(*str(record["workdir"]).split("/"),
                                        *(("variants", variant) if isinstance(variant, str) and variant else ("main",)))
    return folder if folder is not None and folder.is_dir() and _inside(folder, workspace) else None


def session_binding(data: Path, session: str | None) -> dict | None:
    """The binding the runtime recorded for conversation ``session`` (``<data>/oso/designs/bindings.json``
    ``sessions.<id>``: design, solution, dir, origin, ...), or None when it has none."""
    try:
        doc = json.loads(data.joinpath(*BINDINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sessions = doc.get("sessions") if isinstance(doc, dict) else None
    binding = sessions.get(session) if isinstance(sessions, dict) and session else None
    return binding if isinstance(binding, dict) and isinstance(binding.get("design"), str) else None


def requirement_answer(text: str) -> dict | None:
    """The ``requirement`` tool's answer in a tool result (its JSON document: ok, action, binding, error, ...), or None
    when the result holds none (a shell may wrap it, so the first JSON object with ``ok`` and ``action`` counts)."""
    decoder = json.JSONDecoder()
    text = str(text)
    at = text.find("{")
    while at >= 0:
        with contextlib.suppress(ValueError):
            doc = decoder.raw_decode(text[at:])[0]
            if isinstance(doc, dict) and "ok" in doc and "action" in doc:
                return doc
        at = text.find("{", at + 1)
    return None


def tool_output_documents(text: str) -> dict:
    """The first ``{"live": ...}``, ``{"warning": ...}`` and ``{"error": ...}`` documents ``os-optics-kit live run``
    prints on stderr, found in a shell tool's result (a shell may prefix a line): {"live", "warning", "error"}."""
    found: dict = {"live": None, "warning": None, "error": None}
    decoder = json.JSONDecoder()
    for line in str(text).splitlines():
        for key in found:
            at = line.find('{"' + key + '"')
            if at < 0 or found[key] is not None:
                continue
            with contextlib.suppress(ValueError):
                found[key] = decoder.raw_decode(line[at:])[0].get(key)
    return found


def live_run(app: App, case: str, n: int) -> dict:
    project = app.workspace / "deliverable" / "project.json"
    run_dir = app.workspace / "results" / f"gui-run-{n}"
    out = app.kit("live", "run", project, "--out-dir", run_dir, "--case", case, "--case-title",
                  case.replace("-", " ").title(), "--agent", "gui-check")
    live = next((json.loads(line)["live"] for line in out.stderr.splitlines()
                 if line.startswith('{"live"')), None)
    return {"exit": out.returncode, "run_dir": run_dir, "live": live,
            "summary": oso_smoke._last_json(out.stdout), "stderr": out.stderr[-800:] if out.returncode else ""}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_gui_check", description=__doc__.split("\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--bundle", type=Path, help="a built bundle folder (copied first)")
    parser.add_argument("--out", type=Path, required=True, help="screenshots and the test record")
    parser.add_argument("--work", type=Path, help="where to unpack (default: a new temporary folder); on Linux and "
                        "macOS its parents must be private to this user (the Viewer's endpoint rule)")
    parser.add_argument("--case", default="beam-expander", help="the Kit case to open (default: beam-expander)")
    parser.add_argument("--log-thumbnails", dest="log_screenshots", action="store_true",
                        help="also print a small JPEG review thumbnail of every screenshot and the record on stdout "
                             "(for a reader of the job log; needs Pillow)")
    parser.add_argument("--headed", action="store_true", help="show the browser (local debugging)")
    parser.add_argument("--budget-minutes", type=float, default=0,
                        help="skip the steps that would start after this many minutes (0: no budget), so a slow "
                             "runner still writes its record before the job's own timeout")
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - only this check needs it

    args.out.mkdir(parents=True, exist_ok=True)
    for old in args.out.glob("*.png"):
        old.unlink()
    record = Record(args.out, args.log_screenshots)
    if args.budget_minutes > 0:
        record.deadline = time.monotonic() + args.budget_minutes * 60
    work = Path(tempfile.mkdtemp(prefix="oso-gui-", dir=args.work))
    if args.archive:
        root = oso_smoke.unpack(args.archive.resolve(), work)
    else:
        root = work / oso_smoke.RELOCATED_NAME / args.bundle.name
        shutil.copytree(args.bundle, root, symlinks=True)
    scratch = work / "scratch"
    scratch.mkdir()
    app = App(root, scratch)
    record.meta = build_meta(app, args.archive)
    notes = record.meta["notes"] = []
    mock = oso_mock_model.MockModel(log_file=args.out / "mock-requests.jsonl")
    print(f"[gui] bundle at {root}; mock model at {mock.base_url}", flush=True)
    state: dict = {}
    try:
        with sync_playwright() as pw:
            # Hosted runners have no GPU. SwiftShader works everywhere; on Windows, OSO_GUI_ANGLE=d3d11-warp picks
            # Direct3D's software rasteriser, which keeps the Viewer's WebGL loop from starving the rest of the page.
            angle = os.environ.get("OSO_GUI_ANGLE") or "swiftshader"
            browser = pw.chromium.launch(headless=not args.headed, args=browser_args(angle))
            record.meta["browser"] = f"Chromium {browser.version} (Playwright, headless={not args.headed})"
            record.meta["angle"] = angle
            try:
                run_steps(record, app, mock, browser, args, state, notes)
            finally:
                with contextlib.suppress(Exception):
                    browser.close()
    finally:
        with contextlib.suppress(Exception):
            state.setdefault("final_stop", app.stop())
        mock.close()
        record.meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        record.write()
    failed = [s["id"] for s in record.steps if s["status"] == "FAIL"]
    # A step skipped because the time budget ran out was never checked, so the check must not read as passed.
    out_of_time = [s["id"] for s in record.steps
                   if s["status"] == "SKIP" and "budget" in str(s["observed"].get("skipped", ""))]
    verdict = []
    if failed:
        verdict.append("FAILED: " + ", ".join(failed))
    if out_of_time:
        verdict.append("NOT CHECKED (time budget ran out): " + ", ".join(out_of_time))
    known = [s["id"] for s in record.steps if s["status"] == "KNOWN"]
    if known:
        verdict += ([] if verdict else ["no step failed"]) + ["KNOWN FAILURE (labelled, not counted): " + ", ".join(known)]
    warned = [s["id"] for s in record.steps if s["observed"].get("warnings")]
    if warned:
        verdict += ([] if verdict else ["no step failed"]) + ["warnings in: " + ", ".join(warned)]
    print(f"[gui] {'; '.join(verdict) or 'no step failed'}; record in {args.out}", flush=True)
    return 1 if failed or out_of_time else 0


def replace_tree(source: Path, dest: Path, attempts: int = 5) -> None:
    """``dest`` becomes ``source`` (moved): a just-stopped process may still hold a file for a moment on Windows."""
    for attempt in range(attempts):
        try:
            if dest.exists():
                shutil.rmtree(dest)
            shutil.move(str(source), str(dest))
            return
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(2)


MOCK_MODEL_NAME = "OS Optics Mock Model"


def in_language(text: str, lang: str) -> bool:
    """Whether a piece of UI text reads in ``lang`` as far as the check can tell: Chinese text has CJK ideographs,
    English text has none."""
    return bool(re.search(r"[\u4e00-\u9fff]", str(text))) == (lang == "zh")


#: The Start view as it reads now: its title (StartView's h1) and its text.
START_VIEW_JS = """() => { const s = document.querySelector('[data-os-optics-start]'), h = s && s.querySelector('h1');
    const text = e => ((e && e.innerText) || '').replace(/\\s+/g, ' ').trim();
    return {heading: text(h), text: text(s).slice(0, 2000)} }"""


def settled_start_view(page, lang: str, timeout: float = 30) -> dict:
    """The Start view once its title reads in ``lang`` and two reads in a row are the same, or, past the deadline, as
    it is then: start_view_problems judges it."""
    seen: list[dict] = []

    def settled() -> bool:
        seen.append(page.evaluate(START_VIEW_JS))
        return bool(seen[-1]["heading"]) and in_language(seen[-1]["heading"], lang) and seen[-2:-1] == seen[-1:]
    with contextlib.suppress(CheckFailed):
        wait_until(settled, f"the Start view in {LANGUAGE_OPTION[lang]}", timeout)
    return seen[-1] if seen else {"heading": "", "text": ""}


def start_view_problems(looks: dict) -> list[str]:
    """Every appearance ("zh-dark": {"before_screenshot", "after_screenshot"}) must have its title in its own language,
    before and after its screenshot, and no Chinese text may equal the English one."""
    problems = []
    english = {seen["text"] for look, doc in looks.items() if look.startswith("en-")
               for seen in (doc["before_screenshot"], doc["after_screenshot"])}
    for look, doc in looks.items():
        lang = look.split("-")[0]
        for when in ("before_screenshot", "after_screenshot"):
            seen, at = doc[when], when.replace("_", " its ")
            if not seen["heading"] or not in_language(seen["heading"], lang):
                problems.append(f"{look}: {at}, the Start view's title {seen['heading']!r} is not in "
                                f"{LANGUAGE_OPTION[lang]}")
            elif lang == "zh" and seen["text"] in english:
                problems.append(f"{look}: {at}, the Start view's text is the English one")
    return problems


def team_menu_state(w: Workbench) -> dict:
    """The Agent teamwork row of the composer's model menu (dsh-client-ui-agent-team's summary: its label, then On or
    Off): {"text", "state"}, with the language the page was set to and what it displayed at that moment
    ("set_language", "displayed"); "state" None with an "error" when the menu or the row could not be read. Closes
    the menu."""
    page = w.page
    trigger = page.locator('[data-os-optics-chat] button[aria-haspopup="menu"]').filter(has_text=MOCK_MODEL_NAME)
    try:
        wait_until(lambda: trigger.count() >= 1 and trigger.first.is_visible() and trigger.first.is_enabled(),
                   "the composer's model menu", 15)
        trigger.first.click()
        row = page.locator('[data-model-menu] [data-model-menu-pane="agent-team"]')
        wait_until(lambda: row.count() >= 1 and row.first.is_visible(), "the model menu's Agent teamwork row", 10)
        # a row drawn before the last language switch reached it may still read the earlier language for a moment:
        # wait for the page's language, bounded (the caller judges whatever it then reads)
        with contextlib.suppress(CheckFailed):
            wait_until(lambda: in_language(row.first.inner_text(), w.lang), "the Agent teamwork row in the page's "
                       "language", 30)
        text = row.first.inner_text().strip()
        shown = w.language_state()
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return {"text": text, "state": lines[-1] if lines else None, "set_language": w.lang,
                "displayed": {k: shown.get(k) for k in ("html_lang", "host_locale")}}
    except Exception as exc:  # noqa: BLE001 - recorded; the first model request decides
        return {"state": None, "error": redact(f"{type(exc).__name__}: {exc}")[:400]}
    finally:
        with contextlib.suppress(Exception):
            if page.locator("[data-model-menu]").count():
                page.keyboard.press("Escape")
                wait_until(lambda: not page.locator("[data-model-menu]").count(), "the model menu closed", 5)


def team_menu_problems(menu: dict) -> list[str]:
    """What a team_menu_state says against Agent teamwork being on, in the language the page was set to when the menu
    was read. A page or a row in another language is named as that, not as a switched-off team."""
    lang = menu["set_language"]
    problems = [f"when the model menu was read, {p} (the page was set to {LANGUAGE_OPTION[lang]})"
                for p in language_problems(menu["displayed"], lang)]
    if not in_language(menu["text"], lang):
        problems.append(f"the model menu's Agent teamwork row {menu['text']!r} is not in {LANGUAGE_OPTION[lang]}")
    if menu["state"] not in [labels["team_on"] for labels in LABELS.values()]:
        problems.append(f"the model menu shows Agent teamwork {menu['state']!r}, not {LABELS[lang]['team_on']!r}")
    return problems


def browser_args(angle: str) -> list[str]:
    return ["--enable-unsafe-swiftshader", f"--use-angle={angle}", "--ignore-gpu-blocklist"]


def far_quarter(box: dict) -> dict:
    """The lower right quarter of a box: blank when a frame is drawn in only a part of its area."""
    w, h = box["width"] / 2, box["height"] / 2
    return {"x": box["x"] + w, "y": box["y"] + h, "width": w, "height": h}


def new_context(browser, record: Record, **extra):
    ctx = browser.new_context(**({"viewport": VIEWPORT, "locale": "en-US", "color_scheme": "light"} | extra))
    ctx.set_default_timeout(ACTION_TIMEOUT_S * 1000 * TIME_SCALE)
    if STACK_TRACE_LIMIT > 0:
        ctx.add_init_script(f"Error.stackTraceLimit = {STACK_TRACE_LIMIT}")
    record.watch(ctx)
    return ctx


def run_steps(record: Record, app: App, mock, browser, args, state: dict, notes: list) -> None:
    alpha, beta, held, flaky = "alpha", "beta", "held", "flaky"
    pixels = Pixels(browser)

    def _look(s, w, theme: str, name: str, locate, extra=lambda: []) -> dict:
        """A surface in the window's pixels: ``locate()`` gives its (box, CSS background) or None while it is not
        there; it must be light in Light and dark in Dark (look_problems) and ``extra()`` must name no problem. A
        scene redraws after a theme change, so the check retries for a bounded time before it fails; the record is
        the full-window screenshot it keeps and that screenshot's own measurement."""
        last: dict = {}

        def measured(image: bytes | None = None) -> list[str]:
            got = locate()
            if not got:
                last.update({"problems": ["the surface is not on screen"]})
                return last["problems"]
            box, background = got
            grey = pixels.measure([image or w.page.screenshot()], [box], VIEWPORT["width"])[0]["mean"]
            host = w.host_document()
            host_dark = host.get("dark") not in (None, "false")
            problems = look_problems(theme, background, grey, host_dark) + extra()
            last.update({"box": {k: round(box[k]) for k in ("x", "y", "width", "height")}, "background": background,
                         "pixels_mean_grey": round(grey, 1), "host_dark": host.get("dark"), "problems": problems})
            return problems
        with contextlib.suppress(CheckFailed):
            wait_until(lambda: not measured(), f"{name} {theme} in pixels", 20)
        file = s.shot(name, page=w.page)
        problems = measured((record.out / file).read_bytes())  # the kept screenshot's own measurement decides
        for problem in problems:
            s.check(False, f"{name}: {problem}")
        return dict(last, screenshot=file)

    def stage_look(s, w, theme: str, name: str) -> dict:
        """The Live page's 3D stage (its renderer's canvas) in the window's pixels."""
        def locate():
            frame = w.viewer_frame()
            handle = frame.evaluate_handle(LIVE_STAGE_JS).as_element()
            box = handle.bounding_box() if handle else None
            if not box or box["width"] < 8 or box["height"] < 8:
                return None
            return box, handle.evaluate(OPAQUE_BACKGROUND_JS)
        return _look(s, w, theme, name, locate)

    def classic_look(s, w, theme: str, name: str) -> dict:
        """The 3D scene of the classic page's engine frame (its renderer's canvas) in the window's pixels, and the
        engine's own theme state. The scene, not the whole frame: an engine without theme support still gets its
        panels themed by the Kit, only its scene keeps the scene document's backdrop."""
        holder: dict = {}

        def locate():
            classic, how = w.classic_document(10)
            st = classic.evaluate(CLASSIC_STATE_JS)
            holder.update(state=st, opened=how)
            handle = classic.locator(".engine-frame.active").first.element_handle() if st.get("frame") else None
            engine = handle.content_frame() if handle else None
            if not st.get("loaded") or engine is None:
                return None
            index = engine.evaluate(ENGINE_SCENE_CANVAS_JS)
            if index < 0:
                return None
            canvas = engine.locator("canvas").nth(index)
            box = canvas.bounding_box()
            if not box or box["width"] < 8 or box["height"] < 8:
                return None
            return box, canvas.evaluate(OPAQUE_BACKGROUND_JS)
        found = _look(s, w, theme, name, locate, lambda: engine_classic_problems(holder.get("state"), theme))
        return dict(found, engine=holder.get("state"), opened=holder.get("opened"))

    def press_in(w, frame, key: str, click: str | None = None) -> None:
        """A key pressed in ``frame``'s document, as on a keyboard. ``click``: a plain text element of that document
        the user clicks first (a click is what moves the keyboard into a framed page for sure); otherwise the frames
        from the workbench page down to it get the focus (their iframe elements, outermost first) and the document's
        own focused control lets go of it. Then the key goes to the page."""
        target = frame.locator(click).first if click else None
        if target is not None and target.count() and target.is_visible():
            target.click()
            w.page.keyboard.press(key)
            return
        chain = []
        f = frame
        while f is not None and f.parent_frame is not None:
            chain.append(f)
            f = f.parent_frame
        for inner in reversed(chain):
            inner.frame_element().focus()
        # the key belongs to this document, not to a frame inside it (the classic page's engine frame keeps the focus
        # it had): a focus held by an inner frame moves to the document's first visible button
        frame.evaluate("""() => { const a = document.activeElement;
            if (a && a !== document.body && a.tagName !== 'IFRAME' && a.blur) a.blur();
            if (document.activeElement && document.activeElement.tagName === 'IFRAME') {
                const b = [...document.querySelectorAll('button')].find(x => x.offsetParent && !x.disabled);
                if (b) b.focus(); } }""")
        w.page.keyboard.press(key)

    def open_classic(w) -> str:
        """Key A on the Live page, as a user opens the classic page of what is on air."""
        frame = w.viewer_frame()
        wait_until(lambda: frame.evaluate("() => !!window.__live"), "the Live page in the Viewer frame", 60)
        for attempt in range(3):  # a Live page that has just loaded may not listen for keys yet: the user presses again
            point = frame.evaluate(FREE_STAGE_POINT_JS)
            if point:  # a click on the bare stage gives the Live page the keyboard
                frame.locator("#stage").first.click(position=point)
                w.page.keyboard.press("a")
            else:
                press_in(w, frame, "a")
            try:
                return w.classic_document(10 if attempt < 2 else 30)[1]
            except CheckFailed:
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def back_to_live(w, how: str) -> None:
        """Escape on the classic page: the overlay closes (the Live page was never left), or the Kit's classic page
        goes back to the Live page in the Viewer frame."""
        classic, _ = w.classic_document(10)
        press_in(w, classic, "Escape", click="#app-title")  # the classic page's title: plain text
        if how == "inspect-overlay":
            wait_until(lambda: not any(urlsplit(c.url).path == "/audit" for c in w.viewer_frame().child_frames),
                       "the Inspect overlay closed", 15)
        wait_until(lambda: w.viewer_frame().evaluate("() => !!window.__live"), "the Live page in the Viewer frame", 60)
        wait_until(lambda: w.viewer_state().get("state") == "connected"
                   and w.viewer_state().get("authenticated") == "true", "the Viewer connected and authenticated", 60)

    def scoped(w, session: str, want: str, case_key: str | None = None, others: tuple[str, ...] = (), extra=None,
               what: str = "", timeout: float = 20) -> tuple[dict, list[str]]:
        """Wait (bounded) until the Live page is scoped to ``session`` in state ``want`` (scope_problems) and
        ``extra(state)`` names no problem; returns the last state and its problems (the caller records them)."""
        def problems_of(st) -> list[str]:
            return scope_problems(st, session, want, case_key, others) + (list(extra(st)) if extra and st else [])

        def ok():
            st = w.live_state()
            return st if st and not problems_of(st) else None
        st = None
        with contextlib.suppress(CheckFailed):
            st = wait_until(ok, what or f"the Live page {want} for {session}", timeout)
        if st is None:
            try:
                st = w.live_state() or {}
            except Exception as exc:  # noqa: BLE001 - a frame being replaced
                st = {"error": f"{type(exc).__name__}: {exc}"}
        return st, problems_of(st)

    # ---------------------------------------------------------------------------------------- 0 first run, no model
    def _step_0(s):
        # The fresh data folder is kept aside and put back afterwards: the next steps start on a fresh profile again.
        pristine = app.scratch / "data-before-first-run"
        shutil.copytree(app.data, pristine, symlinks=True)
        first = app.scratch / "first run"
        first.mkdir()
        try:
            _first_run_body(s, first)
        finally:
            _PUMP.clear()
            stopped = app.stop()
            s.observe("stop", stopped)
            s.check(stopped.get("within_60s") is True and not stopped.get("launcher_json_left"),
                    f"the launcher did not stop cleanly: {stopped}")
            replace_tree(pristine, app.data)

    def _first_run_body(s, first: Path):
        ready = app.start(first)
        s.observe("launcher", {k: ready.get(k) for k in ("product", "version", "origin")})
        ctx = new_context(browser, record)
        w = None
        try:
            p = ctx.new_page()
            set_pump(p)
            s.page = p
            p.goto(ready["url"])
            w = Workbench(p, ready["origin"])
            w.stored = lambda: stored_settings(app)
            p.locator("[data-os-optics-workbench]").first.wait_for(state="visible", timeout=90_000 * TIME_SCALE)
            start = p.locator("[data-os-optics-start]").first
            wait_until(lambda: start.is_visible(), "the Start view, shown by itself on a first run with no model", 60)
            s.observe("start_view", {"shown_by_itself": True, "route": start.get_attribute("data-os-optics-route")})
            wait_until(lambda: w.viewer_state().get("state") == "connected"
                       and w.viewer_state().get("authenticated") == "true", "the Viewer connected and authenticated", 90)
            looks: dict = {}
            s.observe("start_view_looks", looks)  # filled as it goes: a failure keeps what was seen before it
            for lang, theme in LOOKS:
                w.set_prefs(lang, theme)
                w.expect_viewer_prefs(lang, theme, s, label=f"_{lang}_{theme}")
                if not s.check(start.is_visible(), f"the Start view closed when the look changed to {lang}/{theme}"):
                    p.locator("[data-os-optics-start-toggle]").first.click()
                    wait_until(lambda: start.is_visible(), "the Start view again", 15)
                text = settled_start_view(p, lang)
                box = start.bounding_box()
                image = (record.out / s.shot(f"first-run-{lang}-{theme}", page=p)).read_bytes()
                grey = pixels.measure([image], [box], VIEWPORT["width"])[0]["mean"]
                background = start.evaluate(OPAQUE_BACKGROUND_JS)
                host = w.host_document()
                host_dark = host.get("dark") not in (None, "false")  # the runtime's flag: present (empty) in Dark
                looks[f"{lang}-{theme}"] = {"background": background, "pixels_mean_grey": round(grey, 1),
                                            "host_dark": host.get("dark"), "color_scheme": host.get("scheme"),
                                            "html_lang": host.get("lang"), "before_screenshot": text,
                                            "after_screenshot": p.evaluate(START_VIEW_JS)}
                for problem in look_problems(theme, background, grey, host_dark):
                    s.check(False, f"{lang}/{theme}: the Start view does not follow the appearance: {problem}")
            for problem in start_view_problems(looks):
                s.check(False, problem)
        finally:
            if w is not None:
                note_switches(s, w)
            ctx.close()
    record.run("first-run", "First run with no model: the Start view by itself, following the appearance",
               "on a fresh data folder with no model, the workbench opens its Start view with no user action; through "
               "Settings -> General in English/Chinese x light/dark its background and its pixels are light in Light "
               "and dark in Dark (as the workbench document) and the Viewer follows; the data folder is then put back",
               body=_step_0)

    # ---------------------------------------------------------------------------------------- 1 launch
    def _step_1(s):
        s.observe("bundle_root_has_space_and_cjk", " " in str(app.root) and "光学" in str(app.root))
        app.workspace.mkdir(parents=True)
        state["case"] = record.meta["case"] = prepare_case(app, args.case, s)
        s.observe("profile", app.preseed_model(mock.base_url))
        ready = app.start()
        state["ready"] = ready
        viewer = ready.get("viewer") or {}
        s.observe("launcher", {k: ready.get(k) for k in ("product", "version", "origin", "lan_only")}
                  | {"viewer": {k: viewer.get(k) for k in ("url", "disabled", "reused", "tree_root")}})
        s.check(not viewer.get("disabled"), f"the launcher started without the Viewer: {viewer}")
        s.check(str(ready.get("origin", "")).startswith("http://127.0.0.1:"), f"origin {ready.get('origin')}")
    record.run("launch", "Unpack and start the packaged app on a fresh workspace and profile",
               "the launcher starts the Viewer (not disabled) and the workbench on 127.0.0.1; the web profile "
               "uses the scripted mock model", body=_step_1)

    # ---------------------------------------------------------------------------------------- 2 the optical project
    def _step_2(s):
        run = live_run(app, state["case"], 1)
        s.observe("live_run", {k: v for k, v in run.items() if k != "run_dir"} | {"run_dir": run["run_dir"].name})
        if run["exit"] not in (0, 1) and state["case"] != FALLBACK_CASE:
            notes.append(f"{state['case']} did not run offline in this bundle (exit {run['exit']}); "
                         f"the check used the catalog-free {FALLBACK_CASE} instead")
            s.observe("fallback", FALLBACK_CASE)
            # the delivered Project stays the Viewer's home scene; the Live case and tree use the fallback
            out = app.kit("cases", "copy", FALLBACK_CASE, "--dest", app.scratch / "cases")
            if out.returncode != 0:
                raise CheckFailed(f"cases copy {FALLBACK_CASE}: {out.stderr[-600:]}")
            shutil.copy2(app.scratch / "cases" / FALLBACK_CASE / "project.json",
                         app.workspace / "deliverable" / "project.json")
            state["case"] = record.meta["case"] = FALLBACK_CASE
            run = live_run(app, state["case"], 1)
            s.observe("live_run_fallback", {k: v for k, v in run.items() if k != "run_dir"})
        # The Engine exits 1 when a run completes with a target unmet (outcome FAIL) and 2 or more for errors and
        # refusals; either completed outcome is a run to show. node commit below insists on a COMPLETED record.
        s.check(run["exit"] in (0, 1), f"live run exit {run['exit']}: {run['stderr']}")
        commit = app.kit("node", "commit", app.workspace / "deliverable" / "project.json", "--branch", "main",
                         "-m", f"{state['case']} baseline (packaged-GUI check)", "--run", run["run_dir"],
                         "--workspace", app.workspace)
        doc = oso_smoke._last_json(commit.stdout) or {}
        s.observe("node_commit", {k: doc.get(k) for k in ("status", "node_id", "branch", "metrics", "created",
                                                          "requirement", "solution", "requirement_created")}
                  if commit.returncode == 0 else f"exit {commit.returncode}: {commit.stderr[-600:]}")
        s.check(commit.returncode == 0 and doc.get("status") == "COMPLETED", "node commit failed")
        state["node_id"] = doc.get("node_id")
        # A Kit with requirements registers one for a commit outside a host in a workspace that has none, makes it
        # current and commits into its tree (``requirement``); an earlier Kit commits into the workspace-wide tree.
        state["requirement"] = doc.get("requirement") if isinstance(doc.get("requirement"), str) else None
    record.run("project", "Run the optical project and record it in the design tree",
               "os-optics-kit live run of the case completes (the Live page's case, results, activity) and "
               "node commit records it on branch main (with a Kit that has requirements: in the requirement it "
               "registers, the workspace's first)", requires=("launch",), body=_step_2)

    # ---------------------------------------------------------------------------------------- 3 open the workbench
    context = new_context(browser, record)
    page = context.new_page()
    set_pump(page)
    origin = (state.get("ready") or {}).get("origin", "")
    wb = Workbench(page, origin)
    wb.stored = lambda: stored_settings(app)
    record.pace_page = lambda: page
    record.frame_key = lambda: (wb.probe() or {}).get("frameKey")
    console: list[str] = []

    def on_console(msg) -> None:
        if msg.type in ("error", "warning"):
            console.append(console_line(msg.type, msg.text))
            del console[:-40]
    page.on("console", on_console)
    page.on("pageerror", lambda exc: console.append(console_line("pageerror", str(exc))))
    failed_requests: list[dict] = []

    def on_request_failed(request) -> None:
        # which request failed and why (the URL without its query: a sign-in link carries a token there)
        failed_requests.append({"url": request.url.split("?", 1)[0][:200], "type": request.resource_type,
                                "failure": redact(str(request.failure))[:200],
                                "frame": (request.frame.url.split("?", 1)[0][:120] if request.frame else None)})
        del failed_requests[:-20]
    page.on("requestfailed", on_request_failed)
    # Every new Session is one request of the page: sent and answered or not tells a lost click from a late one.
    session_creates: list[dict] = []

    def on_request(request) -> None:
        if request.method == "POST" and request.url.split("?", 1)[0].endswith("/api/session/create"):
            session_creates.append({"request": request, "sent": time.monotonic(), "answered_after_s": None})

    def on_request_finished(request) -> None:
        for sent in session_creates:
            if sent["request"] == request:
                sent["answered_after_s"] = round(time.monotonic() - sent["sent"], 1)
    page.on("request", on_request)
    page.on("requestfinished", on_request_finished)

    def diagnose() -> dict:
        out: dict = {"launcher_running": app.proc is not None and app.proc.poll() is None,
                     "launcher_output_tail": redact("".join(app.output)[-2500:])}
        viewer_url = ((state.get("ready") or {}).get("viewer") or {}).get("url")
        out["viewer_http"] = http_status(viewer_url) if viewer_url else "no Viewer url"
        desc = app.workspace / ".os-optics" / "run" / "viewer.json"
        try:
            doc = json.loads(desc.read_text(encoding="utf-8"))
            out["viewer_descriptor"] = {k: v for k, v in doc.items()
                                        if not re.search(r"token|secret|key|hmac|nonce", k, re.I)}
        except (OSError, ValueError) as exc:
            out["viewer_descriptor"] = f"{type(exc).__name__}: {exc}"
        with contextlib.suppress(Exception):
            out["workbench_probe"] = wb.probe()
        with contextlib.suppress(Exception):
            out["workbench_diagnostics"] = wb.diagnostics()
        with contextlib.suppress(Exception):
            out["page_latency"] = wb.latency()
        out["session_creates"] = [{"sent_s_ago": round(time.monotonic() - c["sent"], 1),
                                   "answered_after_s": c["answered_after_s"]} for c in session_creates[-5:]]
        resource = [line for line in console if "Failed to load resource" in line]
        out["console"] = [line[:2000] for line in console if "Failed to load resource" not in line][-20:]
        out["console_failed_resources"] = {"count": len(resource), "last": resource[-3:]}
        out["failed_requests"] = failed_requests[-20:]
        with contextlib.suppress(Exception):
            # the Viewer document's own view: its scripts and what each resource load returned
            out["viewer_document"] = wb.viewer_frame().evaluate("""() => ({
                path: location.pathname, ready: document.readyState, live: !!window.__live,
                resources: performance.getEntriesByType('resource').map(e => [
                    new URL(e.name).pathname, e.initiatorType, e.responseStatus ?? null, Math.round(e.duration)])
                    .slice(-40)})""")
        log = app.data / "oso" / "logs" / "workbench.log"
        with contextlib.suppress(OSError):
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
            out["workbench_log_tail"] = [redact(line)[:300] for line in lines[-40:]
                                         if not re.search(r"cookie|authorization|api[_-]?key|secret|password", line,
                                                          re.I)]
        vlog = app.data / "oso" / "logs" / "viewer.log"
        with contextlib.suppress(OSError):
            lines = vlog.read_text(encoding="utf-8", errors="replace").splitlines()
            out["viewer_log_tail"] = [redact(line)[:300] for line in lines[-30:]
                                      if not re.search(r"cookie|authorization|token|key|hmac|secret|password|nonce|proof",
                                                       line, re.I)]
        out["top_processes"] = top_processes()
        out["mock_tail"] = [{k: r.get(k) for k in ("seq", "classification", "tag", "hold", "fail_once", "last_role",
                                                    "answer", "released", "roles", "user_tags")} for r in mock.requests()[-12:]]
        return out
    record.diagnose = diagnose

    def page_guard():
        """Before a step: remember its look. After it, whatever its outcome: Settings closed, and after a failure the
        look back as well, so the next steps start on a usable page in a known language."""
        if page.is_closed():
            return None
        since, lang, theme = len(wb.switches), wb.lang, wb.diagnostics().get("Theme")

        def restore(s, failed: bool) -> None:
            note_switches(s, wb, since)
            if page.is_closed() or not page.locator("[data-os-optics-workbench], [data-shortcut-modal]").count():
                return
            if not wb.switch_pending() and wb.displayed_language() != wb.lang:
                # left by the page itself: given LANGUAGE_RETURN_S to come back (#30), kept as evidence either way
                seen, noticed = wb.language_state(), time.monotonic()
                try:
                    wait_until(lambda: wb.displayed_language() == wb.lang, "the page in the language it was set to",
                               LANGUAGE_RETURN_S)
                    s.warn(f"at the end of the step the page had left {LANGUAGE_OPTION[wb.lang]} by itself ({seen}) "
                           f"and came back to it {time.monotonic() - noticed:.1f} s later (the runtime's transient "
                           f"reversion, JunLin615/os-optics-harness#166)")
                except CheckFailed:
                    failed = not s.check(False, f"the page was set to {LANGUAGE_OPTION[wb.lang]} and no longer shows "
                                         f"it at the end of the step, nor {LANGUAGE_RETURN_S * TIME_SCALE:.0f} s "
                                         f"later: first {seen}, then {wb.language_state()}")
            if not failed:
                wb.close_settings()
            elif theme is not None:
                s.observe("page_put_back", wb._safe(lambda: wb.put_back(lang, theme)))
        return restore
    record.guard = page_guard

    def blocked_by_response() -> list[str]:
        return [line for line in console if "ERR_BLOCKED_BY_RESPONSE" in line]

    def _step_3a(s):
        s.page = page
        ready = state["ready"]
        # the launcher registered its workspace with the workbench before any browser could open (launcher.json)
        opened = ready.get("workbench_workspace") or {}
        s.observe("launcher_workbench_workspace", {k: opened.get(k) for k in ("registered", "created", "id", "path",
                                                                              "error")})
        s.check(opened.get("registered") is True, f"the launcher did not register its workspace: {opened}")
        same = os.path.normcase(os.path.realpath(str(opened.get("path")))) == \
            os.path.normcase(os.path.realpath(str(app.workspace)))
        s.check(bool(opened.get("path")) and same,
                f"the launcher registered {opened.get('path')!r}, not {str(app.workspace)!r}")
        state["workspace_a"] = opened.get("id")
        page.goto(ready["url"])
        page.locator("[data-os-optics-workbench]").first.wait_for(state="visible", timeout=60_000 * TIME_SCALE)
        bound = wait_until(lambda: wb.session_id().startswith("session-") and wb.session_id(),
                           "the workbench bound to a Session, with no user action", 30)
        state["session_a"] = bound
        diag = wb.diagnostics()
        s.observe("first_open", {"session": bound, "workspace": diag.get("Workspace"),
                                 "launched_workspace": app.workspace.name, "refusal": diag.get("Refusal"),
                                 "view": diag.get("View")})
        # a workspace without a stored choice opens in Command Center (the Live page's presentation layout)
        s.check(diag.get("View") == "presentation",
                f"the workbench opens in view {diag.get('View')!r}, not Command Center (presentation)")
        if Path(diag.get("Workspace", "")).name != app.workspace.name:
            raise CheckFailed(f"the first page's Session is in {diag.get('Workspace')!r}, not the launched workspace "
                              f"{app.workspace.name!r} (the one the Viewer runs for)")
        wait_until(lambda: wb.viewer_state().get("state") == "connected"
                   and wb.viewer_state().get("authenticated") == "true", "the Viewer connected and authenticated", 60)
        s.observe("viewer", wb.viewer_state())

        # The Live page is scoped to this conversation (C2): a new Session has published nothing, so the page waits
        # for its first visualization; the workspace's delivered Project (the home bench) and the check's own run of
        # the project step (no conversation) are never presented as this design.
        st, problems = scoped(wb, bound, "waiting", what="the Live page waiting for this conversation's first "
                              "visualization", timeout=60)
        s.observe("live_scope", {k: st.get(k) for k in ("scope", "caseKey", "owner", "met", "home", "cases")}
                  | {"noGL": (st.get("stage") or {}).get("noGL")})
        # the workbench's own word for its view is not enough: the Live document must be laid out so
        parts, layout_problems = wb.rendered_layout("presentation")
        s.observe("live_layout", {k: (parts or {}).get(k) for k in ("layout", "diagButton", "activityChart")})
        s.shot("first-open")
        for problem in layout_problems:
            s.check(False, problem)
        for problem in problems:
            s.check(False, f"a new conversation's Live page: {problem}")
        s.check(not (st.get("stage") or {}).get("noGL"), "the Viewer has no WebGL: nothing can be drawn")
    record.run("first-open", "Open the launcher's URL in a fresh browser: the launched workspace, waiting for its "
               "design",
               "with no user action, the workbench is bound to a Session in the workspace the launcher started "
               "(--workspace, registered by the launcher), in Command Center (no stored view choice), and shows its "
               "connected Viewer's Live page scoped to that new conversation: scope state waiting (window.__live."
               "scope()), nothing featured, 'targets met' —, and laid out as Command Center; neither the "
               "delivered Project nor the check's own "
               "unattributed run is presented as this design", requires=("launch",), body=_step_3a)

    def _step_3b(s):
        s.page = page
        vs = wb.viewer_state()
        diag = wb.diagnostics()
        s.observe("viewer", vs | {"page": diag.get("Viewer page"), "kit": diag.get("Kit version"),
                                  "refusal": diag.get("Refusal")})
        blocked = blocked_by_response()
        s.observe("console_blocked_by_response", {"count": len(blocked), "last": blocked[-3:]})
        s.check(vs.get("state") == "connected" and vs.get("authenticated") == "true", f"Viewer state {vs}")
        s.check(vs.get("url") == (state["ready"].get("viewer") or {}).get("url"),
                f"the workbench frames {vs.get('url')}, the launcher started {state['ready'].get('viewer')}")
        s.check(not blocked, "the browser blocked a response of the Viewer (Cross-Origin-Resource-Policy)")
        s.shot("viewer-embedded")
    record.run("viewer-embedded", "The real Viewer is shown inside the workbench (no test workaround)",
               "the workbench probes the launcher's Viewer URL, frames it and proves it: state connected, "
               "authenticated; the browser blocks none of the Viewer's responses", requires=("first-open",),
               body=_step_3b)

    # ---------------------------------------------------------------------------------------- brand
    def _step_brand(s):
        s.page = page
        strings = brand_strings(app.root)
        fish = runtime_fish(app.root)
        s.observe("runtime_strings", {where: {name: values[:3] + ([f"... {len(values)} in all"] if len(values) > 3
                                                                    else []) for name, values in found.items()}
                                      for where, found in strings.items()})
        s.observe("runtime_fish", {"viewbox": fish["viewbox"], "path_sha256": hashlib.sha256(
            fish["path"].encode("utf-8")).hexdigest()[:16]})
        for lang, theme in (("en", "light"), ("zh", "dark")):
            wb.set_prefs(lang, theme)
            # the first Session has no message yet: its conversation shows the empty-conversation headline
            got = wait_until(lambda: (st := page.evaluate(BRAND_STATE_JS)) and st.get("hero") is not None and st,
                             "the empty conversation's headline", 20)
            found = brand_findings(got["text"], got["leaves"], got["svgs"], strings, fish)
            s.observe(f"page_{lang}_{theme}", {"sidebar_brand": got.get("sidebar"), "hero": got.get("hero"),
                                               "preview_badges": got.get("previewBadges"), "svgs": len(got["svgs"]),
                                               "runtime_brand_found": found})
            for problem in found:
                s.check(False, f"{lang}/{theme}: the workbench shows the runtime's brand: {problem}")
            s.check(not got.get("previewBadges"), f"{lang}/{theme}: the empty conversation shows a Preview badge")
            s.shot(f"brand-{lang}-{theme}")
            dialog = wb.open_settings()
            text = dialog.inner_text()
            found = settings_findings(text, strings)
            s.observe(f"settings_general_{lang}_{theme}", {"rows": len([t for t in text.splitlines() if t.strip()]),
                                                           "runtime_deepseek_rows_found": found})
            for problem in found:
                s.check(False, f"{lang}/{theme}: {problem}")
            dialog.evaluate("""d => { for (const e of d.querySelectorAll('*')) { const cs = getComputedStyle(e);
                if (e.scrollHeight > e.clientHeight + 20 && /(auto|scroll)/.test(cs.overflowY)) e.scrollTop = e.scrollHeight } }""")
            s.shot(f"brand-settings-general-{lang}-{theme}")
            wb.close_settings()
        wb.set_prefs("en", "light")  # the look the next steps start from
    record.run("brand", "No DeepSeek Harness brand in the workbench chrome",
               "in English/light and Chinese/dark: none of the runtime's fallback brand strings (its sidebar build "
               "name, empty-conversation headline and Preview badge, read from the bundled runtime's dictionaries in "
               "every language) in the page and no fish logo (path or viewBox, read from the bundled runtime); "
               "Settings -> General has none of the runtime's DeepSeek session-log upload or chat-import rows",
               requires=("first-open",), body=_step_brand)

    # ---------------------------------------------------------------------------------------- agent presets
    def _step_agent_presets(s):
        s.page = page
        gate = plugin_preset_copy(app.root)
        s.observe("workbench_plugin", gate)
        runtime = {f"{PRESET_PACKAGE} {key}": runtime_strings(app.root, PRESET_PACKAGE, key)
                   for key in PRESET_RUNTIME_KEYS}
        s.observe("runtime_strings", {name: values[:2] + ([f"... {len(values)} in all"] if len(values) > 2 else [])
                                      for name, values in runtime.items()})

        def found(problem: str) -> None:
            # the copy that fixes it is in the bundled plugin: a real failure; else the known one of harness#8
            if gate["preset_copy"]:
                s.check(False, problem)
            else:
                s.known_failure(problem, PRESET_COPY_ISSUE)
        dialogs = page.locator('[role="dialog"]')
        findings = 0
        for lang, theme in (("en", "light"), ("zh", "dark")):
            wb.set_prefs(lang, theme)
            _dialog, section = wb.open_agent_presets()
            where = f"{lang}/{theme} Settings -> Agent presets"
            text = section.inner_text()
            ids = [section.locator("[data-agent-preset-id]").nth(i).get_attribute("data-agent-preset-id")
                   for i in range(section.locator("[data-agent-preset-id]").count())]
            creator = section.locator('[data-agent-preset-id="cordis"]')
            creator_text = creator.first.inner_text() if creator.count() else None
            problems = preset_findings(text, runtime, where) + preset_wording_problems(text, creator_text, where)
            observed = {"presets": ids, "names_product": PRODUCT_WORDING in _norm(text),
                        "deepseek_mentions": len(re.findall(r"DeepSeek|深度求索", text)), "findings": list(problems)}
            s.shot(f"agent-presets-{lang}-{theme}")
            if creator.count():
                # Creator mode's guide (its card's first help button, after the card's own button) reads the same copy
                before = dialogs.count()
                creator.first.get_by_role("button").nth(1).click()
                wait_until(lambda: dialogs.count() > before and dialogs.last.is_visible(), "Creator mode's guide", 15)
                guide = dialogs.last.inner_text()
                guide_where = f"{lang}/{theme} Creator mode's guide"
                guide_problems = preset_findings(guide, runtime, guide_where)
                if PRODUCT_WORDING not in _norm(guide):
                    guide_problems.append(f"{guide_where} does not name {PRODUCT_WORDING}")
                observed["guide"] = {"names_product": PRODUCT_WORDING in _norm(guide), "findings": guide_problems}
                problems += guide_problems
                s.shot(f"agent-presets-guide-{lang}-{theme}")
                page.keyboard.press("Escape")
                wait_until(lambda: dialogs.count() <= before, "Creator mode's guide to close", 10)
            else:
                observed["guide"] = "no Creator mode in the roster"
            s.observe(f"agent_presets_{lang}_{theme}", observed)
            findings += len(problems)
            for problem in problems:
                found(problem)
            wb.close_settings()
        if (stale := stale_marker_warning(gate, findings)) is not None:
            s.warn(stale)
        wb.set_prefs("en", "light")  # the look the next steps start from
    record.run("agent-presets", "Settings -> Agent presets names OS Optics, not the runtime",
               "in English/light and Chinese/dark, Settings -> Agent presets and Creator mode's guide show no DSH, "
               "DeepSeek Harness or the runtime's comparison with DeepSeek Chat on the web (its Chat mode text, read "
               "from the bundled runtime in every language), and the section and Creator mode's card name OS Optics "
               "(os-optics-harness#8); with a workbench plugin older than its fix (os-optics-harness#154) a finding "
               "is a labelled KNOWN failure of that issue, not counted", requires=("first-open",),
               body=_step_agent_presets)

    def _step_3(s):
        s.page = page
        wb.expect_workbench()
        if wb.session_id() != state.get("session_a"):
            wb.open_session(state["session_a"], state.get("workspace_a"))
        wb.wait_ready()
        vs = wb.viewer_state()
        state["viewer_url"] = vs.get("url")
        s.observe("viewer", vs | {"page": wb.diagnostics().get("Viewer page"),
                                   "kit": wb.diagnostics().get("Kit version")})
        s.check(vs.get("url") == (state["ready"].get("viewer") or {}).get("url"),
                f"the workbench shows {vs.get('url')}, the launcher started {state['ready'].get('viewer')}")
        def live_page():
            frame = wb.viewer_frame()
            frame.wait_for_load_state()
            got = frame.evaluate("() => ({live: !!window.__live, noGL: window.__live?.stage?.noGL ?? null, "
                                 "tree: window.OSOpticsTree?.state?.() ?? null})")
            return got if got.get("live") else None
        gl = {"live": False}
        with contextlib.suppress(CheckFailed):
            gl = wait_until(live_page, "the Live page in the Viewer frame", 30)
        s.observe("live_page", gl)
        s.check(gl.get("live") is True, "the Viewer document is not the Live page")
        # the model menu before the Session's first message (the policy step judges it)
        state["team_menu_before_first_message"] = team_menu_state(wb)
        wb.submit_timed(f"Design a 2x beam expander for a 780 nm beam. [os-optics-mock-tag:{alpha}]", mock, alpha, s,
                        "enter_to_model_s")
        wait_until(lambda: f"[task {alpha}]" in wb.chat_text(), "the alpha answer in the conversation", 90)
        wait_until(lambda: wb.run_status() == "finished", "run status finished", 30)
        s.observe("run_status", wb.run_status())
        s.observe("mock", [(r["classification"], r.get("tag")) for r in mock.requests()
                           if r["classification"] not in ("models",)])
        s.shot("workbench")
    record.run("workbench", "The Live page in the workbench; one brief reaches the mock's answer",
               "the Session shows one composer and the connected Viewer's Live page; the brief's final answer is "
               "shown and the run status ends finished", requires=("viewer-embedded",), body=_step_3)

    # ---------------------------------------------------------------------------------------- one OS Optics policy
    def _step_policy(s):
        s.page = page
        # Team mode (DSH Agent Teams) was on for the new Autonomous Session before its first message: the very first
        # model request of its first brief offers the team task tools
        first = next(iter(mock.requests(classification="tool-call", tag=alpha)), None)
        s.observe("first_model_request", {k: first.get(k) for k in ("seq", "team_tools", "progress_section")}
                  if first else None)
        s.check(bool(first and first.get("team_tools")), "the new Autonomous Session's first model request offers no "
                "Agent Teams task tools: Team mode was not on before the first message")
        # the model menu said so before that message (read by the workbench step), and says so now
        menu = state.get("team_menu_before_first_message") or {}
        if menu.get("state") is None:
            menu = dict(team_menu_state(wb), read="after the first message")
        else:
            menu = dict(menu, read="before the first message")
        s.observe("model_menu_agent_teamwork", menu)
        if menu.get("state") is None:
            notes.append(f"policy: the model menu's Agent teamwork row was not read ({menu.get('error')}); the first "
                         "model request decided")
        else:
            for problem in team_menu_problems(menu):
                s.check(False, problem)
        # delegation depth and parallel tool calls: product defaults from the plugin's own bundle layer, which
        # Settings -> Subagent and Settings -> Agent loop show, change and reset
        dump = pumped(app.dump_config, "dsh --dump-config of the packaged profile", 240)
        rows = dump_rows(dump)
        s.observe("composition", {row_id: {"layers": (rows.get(row_id) or {}).get("layers"),
                                           "body": (rows.get(row_id) or {}).get("body", [])[:12]}
                                  for row_id in sorted({r for r, _ in POLICY_TUNING})})
        for problem in policy_problems(dump, POLICY_TUNING, POLICY_PLUGIN):
            s.check(False, problem)
    record.run("policy", "One OS Optics policy: Team mode for a new Autonomous Session, defaults from the plugin",
               "the first model request of the new Autonomous Session's first brief offers the Agent Teams task tools "
               "(Team mode on before the first message) and its model menu showed Agent teamwork on before that "
               "message; the packaged "
               "composition (dsh --dump-config with the launcher's overlays) takes subagent maxDepth "
               f"{POLICY_TUNING[('subagent', 'maxDepth')]} and agent-loop maxParallelToolCalls "
               f"{POLICY_TUNING[('agent-loop', 'maxParallelToolCalls')]} from the plugin bundle, patched by no "
               "profile or overlay layer", requires=("workbench",), body=_step_policy)

    # ---------------------------------------------------------------------------------------- progress updates
    def _step_progress(s):
        s.page = page
        tag = "progress"
        if wb.session_id() != state.get("session_a"):
            wb.open_session(state["session_a"], state.get("workspace_a"))
        wb.wait_ready()
        view_before = wb.view() or "presentation"
        wb.submit_timed(f"Record the brief and tell me what you do next. [oso-gui-progress] "
                        f"[os-optics-mock-tag:{tag}]", mock, tag, s, "enter_to_model_s")
        update, final = oso_mock_model.progress_text(tag), f"[task {tag}]"
        wait_until(lambda: final in wb.chat_text(), "the progress turn's final answer", 90)
        wait_until(lambda: wb.run_status() == "finished", "run status finished", 30)
        call = next(iter(mock.requests(classification="tool-call", tag=tag)), {})
        s.observe("model_request", {k: call.get(k) for k in ("seq", "progress_section", "team_tools")})
        s.check(call.get("progress_section") is True, "the lead's model request carries no progress-updates section "
                "(behavior:progress-updates)")
        seen = {}
        try:
            for view in ("presentation", "workspace", "chat"):
                wb.set_view(view)
                with contextlib.suppress(CheckFailed):
                    wait_until(lambda: not progress_problems(wb.chat_text(), update, final), f"the update in {view}",
                               10)
                chat = wb.chat_text()
                problems = progress_problems(chat, update, final)
                if view != "chat":
                    problems += wb.rendered_layout(view)[1]
                seen[view] = {"problems": problems, "screenshot": s.shot(f"progress-{view}")}
                for problem in problems:
                    s.check(False, f"{view}, after the turn folded: {problem}")
        finally:
            s.observe("views", seen)
            wb.set_view(view_before)
        wb.wait_ready()
    record.run("progress", "A progress update written with a tool call stays readable after the turn folds",
               "the lead's model request carries the progress-updates section; a scripted reply with an update and a "
               "tool call, then the final answer: in Command Center, Engineering View and Chat Only the update is "
               "shown above the final answer once the turn has folded, and the Live document is laid out as the view",
               requires=("workbench",), body=_step_progress)

    # ---------------------------------------------------------------------------------------- agent-driven Live
    def script_live_run(s, case_name: str, key: str, seat: str, *, ordinary: bool = False,
                        choose: dict | None = None) -> str:
        """Kit case ``case_name`` as a Project in the delivered folder (deliverable/<key>.json) and the scripted
        model's next turn of the returned tag: one tool call of the agent's own shell tool that runs it as Live case
        ``key`` (``os-optics-kit live run``, in the agent's sandbox, with the launcher's environment), or with
        ``ordinary`` the way the workspace guidance runs a Project: ``os-optics project run --progress json
        --out-dir results/runs/<key>``, no Live case named, nothing published by the agent. With ``choose`` (the
        arguments of the runtime's ``requirement`` tool) the turn first binds its conversation with that call, as a
        lead does in a workspace that already has requirements, and the shell call follows its result."""
        tag = key.replace("-", "")
        copied = app.kit("cases", "copy", case_name, "--dest", app.scratch / f"case-{key}")
        source = app.scratch / f"case-{key}" / case_name / "project.json"
        if copied.returncode != 0 or not source.is_file():
            raise CheckFailed(f"cases copy {case_name}: exit {copied.returncode}: {copied.stderr[-600:]}")
        shutil.copy2(source, app.workspace / "deliverable" / f"{key}.json")
        # the Project by its absolute path (a user input the agent reads), the outputs relative and no workdir: the
        # call runs, once, in the working folder of the conversation's binding (the effective folder of a call without
        # a workdir): the one ``choose`` made, else the one the runtime registers at the first write of a workspace
        # without requirements
        project = json.dumps((app.workspace / "deliverable" / f"{key}.json").as_posix())
        command = (f"os-optics project run {project} --progress json --out-dir results/runs/{key}"
                   if ordinary else f"os-optics-kit live run {project} --out-dir results/{key} "
                   f"--case {key} --agent {seat}")
        shell = (AGENT_SHELL_TOOLS, {"description": f"Run the {key} design", "command": command, "timeoutMs": 600_000})
        mock.script_tools(tag, [(REQUIREMENT_TOOLS, choose), shell] if choose is not None else [shell])
        s.observe(f"{key}_command", command)
        if choose is not None:
            s.observe(f"{key}_choice", choose)
        return tag

    def agent_run_dir(session: str, rel: Path) -> Path | None:
        """Where the scripted call of conversation ``session`` wrote ``rel``: the working folder of the design the
        runtime bound it to at that first design write (its binding, bound_working_folder); None when it is unbound."""
        folder = bound_working_folder(app.data, session, app.workspace)
        return None if folder is None else folder / rel

    def agent_turn(s, tag: str, brief: str) -> dict:
        """Submit the brief of a scripted Live-run turn and wait for its answer: the Kit's documents of the agent's
        last tool result (tool_output_documents), the result's tail and, for a turn that chose its requirement first,
        the ``requirement`` tool's answer (``choice``: its document, or None when it is not one)."""
        steps = mock.steps_of(tag)
        wb.submit_timed(f"{brief} [os-optics-mock-tag:{tag}]", mock, tag, s, "enter_to_model_s")
        for step in range(steps):
            call = wait_until(lambda: mock.requests(classification="tool-call", tag=tag, step=step),
                              f"the scripted tool call (step {step + 1} of {steps})", 30 if step == 0 else 120)[-1]
            s.observe(f"{tag}_tool" + ("" if step == steps - 1 else f"_{step}"),
                      call.get("scripted_tool") or {"offered_tools": call.get("offered_tools")})
            if not call.get("scripted_tool"):
                wanted = AGENT_SHELL_TOOLS if step == steps - 1 else REQUIREMENT_TOOLS
                raise CheckFailed(f"the runtime offers none of the tools {wanted}: {call.get('offered_tools')}")
        final = wait_until(lambda: mock.requests(classification="final", tag=tag),
                           "the agent's tool result back at the model", 600)[-1]
        result = final.get("tool_result") or ""
        docs = tool_output_documents(result)
        if steps > 1:
            results = final.get("step_results") or []
            docs["choice"] = requirement_answer(results[0] if results else "")
            s.observe(f"{tag}_choice_result", docs["choice"] or {"text": (results[0] if results else "")[-1200:]})
        s.observe(f"{tag}_tool_result", {k: v for k, v in docs.items() if k != "choice"} | {"tail": result[-1200:]})
        wait_until(lambda: f"[task {tag}]" in wb.chat_text(), "the agent's answer in the conversation", 90)
        wait_until(lambda: wb.run_status() == "finished", "run status finished", 30)
        return docs

    def case_list() -> dict:
        """``os-optics-kit live case list`` of the first workspace's Live channel."""
        out = app.kit("live", "case", "list", "--project", app.workspace / "deliverable" / "project.json")
        doc = oso_smoke._last_json(out.stdout) if out.returncode == 0 else None
        return doc if isinstance(doc, dict) else {"error": f"exit {out.returncode}: {out.stderr[-600:]}"}

    def _step_agent_live(s):
        s.page = page
        wb.expect_workbench()
        if wb.session_id() != state.get("session_a"):
            wb.open_session(state["session_a"], state.get("workspace_a"))
        wb.wait_ready()
        a = state["session_a"]
        s.observe("live_channel_set_by", {"check": app.base_env().get("OS_OPTICS_KIT_LIVE_CHANNEL"),
                                          "launcher_env": app.tool_env().get("OS_OPTICS_KIT_LIVE_CHANNEL")})
        s.check("OS_OPTICS_KIT_LIVE_CHANNEL" not in app.base_env(), "the check sets a Live channel for the app")
        # a second Project in the delivered Project's folder (a design other than the one on stage), run the ordinary
        # way: no live run, no case named, no publication by the agent or by this check
        # In a workspace that has requirements (the project step's commit registered one), A runs read-only until it
        # chooses: its turn continues that requirement, whose tree holds the committed node, then runs the Project.
        wanted = state.get("requirement")
        choose = None if wanted is None else {"action": "continue", "requirement": wanted}
        tag = script_live_run(s, AGENT_LIVE_CASE, AGENT_LIVE_KEY, "gui-agent", ordinary=True, choose=choose)
        frame = wb.viewer_frame()
        frame.evaluate("() => { window.__osGuiMark = 'kept' }")
        frame_key = (wb.probe() or {}).get("frameKey")
        canvas = frame.locator("canvas").first
        box = (canvas.bounding_box() if canvas.count() else None) or \
            page.locator("[data-os-optics-viewer-frame]").first.bounding_box()
        before = wait_until(lambda: frame.evaluate(LIVE_STATE_JS), "the Live page's state", 20)
        first = (record.out / s.shot("agent-live-before")).read_bytes()
        _pause(1)
        second = page.screenshot()
        docs = agent_turn(s, tag, "Run the second design.")
        rel = Path("results") / "runs" / AGENT_LIVE_KEY
        run_dir = agent_run_dir(a, rel)
        calls = mock.requests(classification="tool-call", tag=tag)
        steps = mock.steps_of(tag)
        # the runtime's user-role context after the tool result (the workspace instructions again, for the working
        # folder the binding moved the conversation to): the mock answers it as the turn's end
        finals = mock.requests(classification="final", tag=tag)
        binding = session_binding(app.data, a)
        s.observe("agent_run", {"run_dir": None if run_dir is None else str(run_dir), "tool_calls": len(calls),
                                "context_after_tool": finals[-1].get("context_after_tool") if finals else None,
                                "binding": None if binding is None else {k: binding.get(k) for k in (
                                    "design", "solution", "variant", "origin", "dir")}})
        s.check(len(calls) == steps, f"the scripted turn made {len(calls)} tool calls, not {steps}")
        if wanted is not None:
            choice = docs.get("choice") or {}
            s.check(choice.get("ok") is True and (choice.get("binding") or {}).get("requirement") == wanted,
                    f"the requirement tool did not bind the conversation to the project's requirement {wanted}: "
                    f"{_short(choice) if choice else 'no requirement-tool answer'}")
            s.check((binding or {}).get("design") == wanted, f"conversation {a} is bound to "
                    f"{(binding or {}).get('design')!r}, not the project's requirement {wanted}")
        s.check(run_dir is not None, "the agent's turn left the conversation without a design binding (no working "
                "folder recorded for it)")
        s.check(not (app.workspace / rel).exists(), f"the agent's run wrote into the workspace root ({rel})")
        ran = run_dir is not None and (run_dir / "manifest.json").is_file()
        s.check(ran, f"the agent's ordinary project run left no run directory ({run_dir})")
        s.check(docs["live"] is None, "the agent's tool call published through live run, not the ordinary path")

        def arrived():
            st = frame.evaluate(LIVE_STATE_JS) or {}
            keys = published_cases(before, st, a)
            return st if len(keys) == 1 and not stage_changed(before, st, keys[0]) else None
        after = None
        with contextlib.suppress(CheckFailed):
            after = wait_until(arrived, "the Viewer's stage to draw the agent's run, published by the host",
                               90 if ran else 10)
        after = after or frame.evaluate(LIVE_STATE_JS) or {}
        keys = published_cases(before, after, a)
        s.check(len(keys) == 1, f"the host published {len(keys)} new case(s) of this conversation for one ordinary "
                f"run, not one: {keys}")
        key = keys[0] if keys else AGENT_LIVE_KEY
        state["agent_live_key"] = key
        _pause(1)  # the new bench drawn
        latest = (record.out / s.shot("agent-live-after")).read_bytes()
        frames_later = ((frame.evaluate(LIVE_STATE_JS) or {}).get("stage") or {}).get("frames")
        # pixels are an observation only: the stage animates and its camera moves, so shots differ with no new run
        # (dist-r2: 22.1 against a 2.5 one-second noise) and a correct run can differ less (5.3)
        noise, change = pixels.measure([first, second], [box], VIEWPORT["width"])[0], \
            pixels.measure([first, latest], [box], VIEWPORT["width"])[0]
        shown = ("caseKey", "attemptKey", "owner", "snapshot", "stage", "cases")
        s.observe("viewer_stage", {"case": key, "before": {k: before.get(k) for k in shown},
                                   "after": {k: after.get(k) for k in shown},
                                   "new_runs": agent_runs(before, after, key), "frames_later": frames_later,
                                   "pixels (observation)": {"noise_1s": noise, "change": change}})
        for problem in stage_changed(before, after, key, frames_later):
            s.check(False, f"the open Viewer did not show the agent's run: {problem}")
        s.check(wb.viewer_frame().evaluate("() => window.__osGuiMark ?? null") == "kept"
                and (wb.probe() or {}).get("frameKey") == frame_key, "the Viewer was reloaded or its frame recreated")
        # attribution (C2): the run is recorded for this conversation, and the Live page counts it as its own
        own, problems = scoped(wb, a, "own", key, what="the agent's case as this conversation's own")
        sessions = case_sessions(case_list(), key)
        state["a_met"] = own.get("met")
        s.observe("attribution", {"conversation": a, "case": key, "case_list_sessions": sessions,
                                  "scope": own.get("scope"), "met": own.get("met"),
                                  "attempt_sessions": own.get("sessions"), "view": wb.view()})
        s.check(a in (sessions or []), f"the agent's run is not recorded for its conversation {a} "
                f"(live case list: sessions {sessions!r})")
        for problem in problems:
            s.check(False, f"the agent's case is not shown as this conversation's own: {problem}")
    record.run("agent-live", "An ordinary project run by the agent reaches the open Viewer as this design's",
               "the scripted turn first continues the project step's requirement with the runtime's requirement "
               "tool (when that commit registered one: the workspace's requirements make an unbound conversation "
               "read-only until it chooses), then its tool call runs os-optics project run --progress json "
               "--out-dir (no live run, no case named, no publication by the check) through the agent's own shell "
               "tool, in the bound solution's working folder (its sandbox, the "
               "launcher's environment, no Live channel set by the check) on a second Project in the delivered "
               "folder: the host publishes the finished run, and the open Viewer (not reloaded) learns of a new run "
               "of one case this conversation published, features it, and its 3D stage draws that bench (the "
               "renderer's model, in its scene, curtain lifted, frames drawn); stage pixels before/after are "
               "recorded, not judged; the run is recorded for that conversation (live case list sessions) and the "
               "Live page's scope is 'own' with that case", requires=("workbench", "project"), body=_step_agent_live)

    # ---------------------------------------------------------------------------------------- attribution A -> B -> A
    def _step_attribution(s):
        s.page = page
        a = state["session_a"]
        a_key = state.get("agent_live_key") or AGENT_LIVE_KEY  # A's case, as agent-live read it from the Live page
        ws_a = wb.register_workspace(app.workspace)
        if wb.session_id() != a:
            wb.open_session(a, ws_a["id"])
        wb.wait_ready()
        frame = wb.viewer_frame()
        frame.evaluate("() => { window.__osGuiAttrMark = 'kept' }")
        frame_key = (wb.probe() or {}).get("frameKey")

        def same_document(name: str) -> None:
            kept = wb.viewer_frame().evaluate("() => window.__osGuiAttrMark ?? null") == "kept"
            s.check(kept and (wb.probe() or {}).get("frameKey") == frame_key,
                    f"{name}: the Viewer was reloaded or its frame recreated (one workspace, one Viewer)")
        a_met = state.get("a_met")

        def a_count(st: dict) -> list[str]:
            return [] if st.get("met") == a_met else [f"'targets met' shows {st.get('met')!r}, A showed {a_met!r}"]
        try:
            # B: a new conversation in the same workspace waits for its own first visualization
            wb.click_new_session(ws_a)
            b = wait_until(lambda: wb.workbench_shown() and wb.session_id() not in ("", a) and wb.session_id(),
                           "a new Session B in the first workspace", 20)
            wb.wait_ready()
            s.observe("conversations", {"a": a, "b": b})
            st, problems = scoped(wb, b, "waiting", others=(a_key,), what="B waiting for its first "
                                  "visualization")
            tabs = wb.viewer_frame().evaluate("() => (document.getElementById('tabs-track') || {}).innerText || ''")
            s.observe("b_waiting", {k: st.get(k) for k in ("scope", "caseKey", "met", "cases")} | {"tabs": tabs[:400]})
            s.shot("attribution-b-waiting")
            for problem in problems:
                s.check(False, f"B before it published: {problem}")
            same_document("A -> B")
            # B publishes a design of its own
            # the workspace has requirements (the project's): B chooses a new one of its own before it writes
            choose = None if state.get("requirement") is None else {"action": "new", **ATTRIBUTION_REQUIREMENT}
            tag = script_live_run(s, ATTRIBUTION_CASE, ATTRIBUTION_KEY, "gui-agent-b", choose=choose)
            docs = agent_turn(s, tag, "Run this conversation's design live.")
            if choose is not None:
                choice, b_binding = docs.get("choice") or {}, session_binding(app.data, b) or {}
                s.observe("b_binding", {k: b_binding.get(k) for k in ("design", "solution", "variant", "origin", "dir")})
                s.check(choice.get("ok") is True and (choice.get("binding") or {}).get("requirement") not in
                        (None, state["requirement"]), f"B's requirement tool did not start a requirement of its own: "
                        f"{_short(choice) if choice else 'no requirement-tool answer'}")
                s.check(b_binding.get("design") not in (None, state["requirement"]),
                        f"B is bound to {b_binding.get('design')!r}, not a requirement of its own")
            s.check(docs["live"] is not None, f"B's live run published nothing: {docs['error'] or docs['warning']}")
            st_b, problems = scoped(wb, b, "own", ATTRIBUTION_KEY, others=(a_key,),
                                    extra=lambda x: stage_changed(st, x, ATTRIBUTION_KEY), what="B's own case",
                                    timeout=60)
            b_met = st_b.get("met")
            listing = case_list()
            s.observe("b_published", {k: st_b.get(k) for k in ("scope", "caseKey", "met", "cases")}
                      | {"sessions": {k: case_sessions(listing, k) for k in (a_key, ATTRIBUTION_KEY)}})
            s.shot("attribution-b-own")
            for problem in problems:
                s.check(False, f"B after it published: {problem}")
            s.check(b in (case_sessions(listing, ATTRIBUTION_KEY) or []) and
                    a not in (case_sessions(listing, ATTRIBUTION_KEY) or []),
                    f"B's case is not recorded for B alone: {case_sessions(listing, ATTRIBUTION_KEY)!r}")
            s.check(b not in (case_sessions(listing, a_key) or []),
                    f"A's case is recorded for B too: {case_sessions(listing, a_key)!r}")
            # back to A: its own case and count, in the same Viewer document
            wb.open_session(a, ws_a["id"])
            st_a, problems = scoped(wb, a, "own", a_key, others=(ATTRIBUTION_KEY,), extra=a_count,
                                    what="A's own case again")
            s.observe("a_again", {k: st_a.get(k) for k in ("scope", "caseKey", "met")})
            s.shot("attribution-a-again")
            for problem in problems:
                s.check(False, f"back in A: {problem}")
            same_document("B -> A")
            # and B again
            wb.open_session(b, ws_a["id"])
            def b_count(x: dict) -> list[str]:
                return [] if x.get("met") == b_met else [f"'targets met' shows {x.get('met')!r}, B showed {b_met!r}"]
            st_b2, problems = scoped(wb, b, "own", ATTRIBUTION_KEY, others=(a_key,), extra=b_count,
                                     what="B's own case again")
            s.observe("b_again", {k: st_b2.get(k) for k in ("scope", "caseKey", "met")})
            for problem in problems:
                s.check(False, f"back in B: {problem}")
            same_document("A -> B again")
        finally:
            with contextlib.suppress(Exception):
                if wb.session_id() != a:
                    wb.open_session(a, ws_a["id"])
        wb.wait_ready()
    record.run("attribution", "Each conversation's Live page shows its own design, never another's as its own",
               "a new Session B in the first workspace: the Live page waits (scope waiting, nothing featured, 'targets "
               "met' —, A's case not featured); B's agent starts a requirement of its own (the requirement tool, "
               "action new, when the workspace has requirements) and publishes a different case (its own shell tool, "
               "live run): "
               "B's case is featured with its own count and recorded for B only; back in A: A's case and A's count "
               "again, the same Viewer document (no reload); back in B: B's case", requires=("agent-live",),
               body=_step_attribution)

    # ---------------------------------------------------------------------------------------- the Viewer's own state
    viewer_ok = record.status("workbench") == "PASS"
    def _step_4(s):
        s.page = page
        frame = wb.viewer_frame()
        # A bound conversation's design tree is its requirement's: the committed node is in it when the conversation
        # on screen is bound to the project step's requirement (agent-live chose it).
        shown, wanted = wb.session_id(), state.get("requirement")
        binding = session_binding(app.data, shown)
        s.observe("conversation", {"session": shown, "is_a": shown == state.get("session_a"), "requirement": wanted,
                                   "bound_to": (binding or {}).get("design"),
                                   "solution": (binding or {}).get("solution") or (binding or {}).get("variant")})
        if wanted is not None and (binding or {}).get("design") != wanted:
            raise CheckFailed(f"the conversation on screen ({shown}) is bound to {(binding or {}).get('design')!r}, not "
                              f"the project's requirement {wanted}: its design tree is not the one that holds the "
                              f"committed node {state.get('node_id')} (agent-live binds A to it)")
        frame.evaluate("() => { window.__osGuiMark = 'kept' }")
        treebtn = frame.locator("#treebtn")
        wait_until(lambda: treebtn.is_visible(), "the Live page's TREE button", 30)
        treebtn.click()
        items = frame.locator('#dtree [role="treeitem"]')
        wait_until(lambda: items.count() >= 1, "a node in the design tree", 30)
        target = frame.locator(f'#dtree [role="treeitem"][data-node="{state.get("node_id")}"]')
        (target.first if target.count() else items.first).click()
        selected = wait_until(lambda: frame.evaluate("() => window.OSOpticsTree.state().selected"),
                              "a selected design-tree node", 15)
        state["selected"] = selected
        s.check(not state.get("node_id") or selected == state["node_id"],
                f"selected {selected}, committed {state.get('node_id')}")
        camera_before = frame.evaluate("() => window.__live.camera()")
        frame.locator("#camdir").click()
        camera = wait_until(lambda: (c := frame.evaluate("() => window.__live.camera()")) != camera_before and c,
                            "the camera mode to change", 10)
        state["camera"] = camera
        state["frame_key"] = (wb.probe() or {}).get("frameKey")
        s.observe("selected_node", selected)
        s.observe("camera", {"before": camera_before, "after": camera})
        s.observe("tree", frame.evaluate("() => window.OSOpticsTree.state()"))
    record.run("viewer-select", "Select a design-tree node and the wide camera in the Viewer",
               "the conversation on screen (A) is bound to the project step's requirement, and the Live page's TREE "
               "button opens that requirement's design tree with the committed node; selecting it and switching the "
               "camera are reflected in the page's own state",
               requires=("workbench", "project"), body=_step_4)

    # ---------------------------------------------------------------------------------------- 4 four looks
    combos = list(LOOKS)
    for lang, theme in combos:
        def _step_5(s, lang=lang, theme=theme):
            s.page = page
            # fresh activity for the chart; the browser's events are served meanwhile
            run = pumped(lambda: live_run(app, state["case"], 2 + combos.index((lang, theme))), "the live run")
            s.observe("live_attempt", (run.get("live") or {}).get("attempt") if run["exit"] in (0, 1)
                      else f"exit {run['exit']}")
            s.observe("top_processes_after_run", top_processes(5))
            key_before = (wb.probe() or {}).get("frameKey")
            wb.set_prefs(lang, theme)
            # A user acts on the Viewer once the workbench shows it connected. A busy machine may have made the Viewer
            # slow (or briefly lost) during the run: the workbench must recover by itself and take its overlay down;
            # the check waits for that, bounded, and records how long it took and whether the frame was reloaded
            # (recovery re-challenges the same frame first; a reload is the workbench's last resort).
            started = time.monotonic()
            def _connected() -> bool:
                st = wb.viewer_state()
                return st.get("state") == "connected" and st.get("authenticated") == "true"
            wait_until(_connected, "the Viewer connected and authenticated again (the workbench recovers by itself)",
                       90)
            s.observe("viewer_connected_after_s", round(time.monotonic() - started, 1))
            key_after = (wb.probe() or {}).get("frameKey")
            s.observe("viewer_frame_key", {"before": key_before, "after": key_after,
                                           "reloaded": key_before is not None and key_after != key_before})
            wb.expect_viewer_prefs(lang, theme, s)
            wait_until(lambda: wb.viewer_frame().evaluate("() => !!window.__live"), "the Live page in the Viewer frame",
                       60)
            s.observe("live_stage_look", stage_look(s, wb, theme, f"live-stage-{lang}-{theme}"))
            frame = wb.viewer_frame()
            if viewer_ok and record.status("viewer-select") == "PASS":
                dtree_open = frame.evaluate("() => !document.getElementById('dtree').hidden")
                if not dtree_open:
                    frame.locator("#treebtn").click()
            visible = frame.evaluate(VIEWER_PARTS_JS)
            s.observe("viewer_parts", visible)
            chat = wb.chat_text()
            s.observe("conversation_has_answer", f"[task {alpha}]" in chat)
            s.check(f"[task {alpha}]" in chat, "the conversation panel does not show the earlier answer")
            s.check(visible.get("treeItems", 0) >= 1 or record.status("viewer-select") != "PASS",
                    "the design tree shows no node")
            s.observe("run_status_text", page.locator("[data-os-optics-chat-header]").first.inner_text()[:200])
            opened = None
            if visible.get("layout") == "workspace":
                # diagnostics on demand: the page as it is (drawer collapsed), then as a user opens it (#diagbtn);
                # the check closes it again, so every look starts from the page's default
                s.shot(f"{lang}-{theme}-workspace")
                if _shown(visible.get("diagButton")):
                    frame.locator("#diagbtn").click()
                    with contextlib.suppress(CheckFailed):
                        wait_until(lambda: _shown(wb.viewer_frame().evaluate(VIEWER_PARTS_JS).get("activityChart")),
                                   "the diagnostics drawer's activity chart", 10)
                    opened = wb.viewer_frame().evaluate(VIEWER_PARTS_JS)
                    s.observe("viewer_parts_diagnostics_open", opened)
            for problem in activity_chart_problems(visible, opened):
                s.check(False, problem)
            s.shot(f"{lang}-{theme}")
            if opened is not None and opened.get("diagExpanded") == "true":
                wb.viewer_frame().locator("#diagbtn").click()
                with contextlib.suppress(CheckFailed):
                    wait_until(lambda: wb.viewer_frame().evaluate(VIEWER_PARTS_JS).get("diagExpanded") == "false",
                               "the diagnostics drawer collapsed again", 10)
                closed_again = wb.viewer_frame().evaluate(VIEWER_PARTS_JS).get("diagExpanded") == "false"
                s.observe("diagnostics_closed_again", closed_again)
                s.check(closed_again, "the diagnostics control does not collapse the drawer again")
        record.run(f"prefs-{lang}-{theme}", f"{'English' if lang == 'en' else 'Chinese'} / {theme} through "
                   "Settings", f"Settings -> General -> Language {LANGUAGE_OPTION[lang]} and Appearance "
                   f"{LABELS[lang][theme]}: the workbench reports locale {lang} and theme {theme}; the Viewer "
                   f"document has data-os-optics-theme={theme}, lang={VIEWER_LOCALE[lang]}, data-host-prefs=1; "
                   f"the Live page's 3D stage is {theme} in the window's pixels; the activity chart is shown "
                   "(workspace layout: the diagnostics drawer is collapsed by default and its control opens it "
                   "with the chart); the screenshot shows the design tree, the status, a chart and the conversation",
                   requires=("workbench",), body=_step_5)

    # ---------------------------------------------------------------------------------------- engine classic page
    def _step_engine_classic(s):
        s.page = page
        wb.expect_workbench()
        wb.wait_ready()
        theme = wb.diagnostics().get("Theme") or "light"
        other = "light" if theme == "dark" else "dark"
        frame = wb.viewer_frame()
        frame.evaluate("() => { window.__osGuiClassicMark = 'kept' }")
        how = open_classic(wb)
        s.observe("opened_by", {"key": "A", "classic_page_in": how})
        looks = {"open": classic_look(s, wb, theme, f"engine-classic-open-{theme}")}
        for i, t in enumerate((other, theme)):  # switched in place, and back
            wb.set_theme(t)
            wb.close_settings()
            looks[f"switched-{i + 1}-{t}"] = classic_look(s, wb, t, f"engine-classic-switched-{i + 1}-{t}")
        back_to_live(wb, how)
        looks["back-live"] = stage_look(s, wb, theme, f"engine-classic-back-live-{theme}")
        kept = wb.viewer_frame().evaluate("() => window.__osGuiClassicMark || null") == "kept"
        s.observe("live_page_kept_behind_the_classic_page", kept)
        if how == "inspect-overlay":
            s.check(kept, "the Live page was reloaded behind its Inspect overlay")
        how_again = open_classic(wb)
        looks["reopened"] = classic_look(s, wb, theme, f"engine-classic-reopened-{theme}")
        back_to_live(wb, how_again)
        s.observe("looks", looks)
        s.observe("engine", {k: (looks["open"].get("engine") or {}).get(k) for k in ("themeSupport", "sceneTheme")})
    record.run("engine-classic", "The engine's classic page inside the workbench follows the appearance",
               "key A on the Live page opens the classic page inside the workbench Viewer (the Inspect overlay, or "
               "the Viewer frame with an older Kit); its engine frame is the bundled engine theming its own 3D scene "
               "(themeSupport 1, data-scene-theme engine, data-os-optics-theme-applied = the Appearance) and its "
               "pixels are light in Light and dark in Dark: when opened, after the Appearance is switched and "
               "switched back in place, back on the Live page (whose stage follows too) and when reopened",
               requires=("workbench", "project"), body=_step_engine_classic)

    # ---------------------------------------------------------------------------------------- 5 switches while running
    def _step_6(s):
        s.page = page
        frame = wb.viewer_frame()
        frame.evaluate("() => { window.__osGuiMark = 'kept' }")
        frame_key = (wb.probe() or {}).get("frameKey")
        try:
            _running_body(s, frame_key)
        finally:
            mock.release(held)  # never leave the Session busy for the next steps

    def _running_body(s, frame_key):
        wb.submit_timed(f"Survey the expander tolerances. [oso-gui-hold] [os-optics-mock-tag:{held}]", mock, held, s,
                        "enter_to_model_s")
        wait_until(lambda: mock.requests(classification="final", tag=held), "the held run to reach its final request",
                   90)
        wait_until(lambda: wb.run_status() == "running", "run status running", 15)
        draft = "Draft: next check the L2 spacing at 780 nm"
        wb.composer().click()
        page.keyboard.type(draft)
        start_lang, start_theme = wb.lang, wb.diagnostics().get("Theme")
        switches = [("en" if start_lang == "zh" else "zh", start_theme),
                    ("en" if start_lang == "zh" else "zh", "light" if start_theme == "dark" else "dark")]
        for i, (lang, theme) in enumerate(switches):
            wb.set_prefs(lang, theme)
            wb.expect_viewer_prefs(lang, theme, s, label=f"_{i + 1}_{lang}_{theme}")
            s.check(wb.run_status() == "running", f"after switch {i + 1} the run status is {wb.run_status()}")
        s.shot(f"running-{wb.lang}-{wb.diagnostics().get('Theme')}")
        tool_calls = mock.requests(classification="tool-call", tag=held)
        released = mock.requests(classification="hold-ended", tag=held)
        s.observe("mock_requests_for_run", {"tool_calls": len(tool_calls), "final_requests":
                                            len(mock.requests(classification="final", tag=held)),
                                            "released": len(released)})
        s.check(len(tool_calls) == 1, f"the run was restarted: {len(tool_calls)} tool-call requests")
        s.check(not released, "the held answer was released before the check let it go")
        s.check(wb.run_status() == "running", f"run status {wb.run_status()} before release")
        text = wb.composer_text()
        s.observe("draft_after_switches", text)
        s.check(draft in text, "the composer draft did not survive the switches")
        frame_now = wb.viewer_frame()
        mark = frame_now.evaluate("() => window.__osGuiMark ?? null")
        s.observe("viewer_document_kept", mark == "kept")
        s.check(mark == "kept", "the Viewer document was reloaded during the switches")
        s.check((wb.probe() or {}).get("frameKey") == frame_key, "the Viewer iframe was recreated")
        if state.get("selected"):
            sel = frame_now.evaluate("() => window.OSOpticsTree.state().selected")
            cam = frame_now.evaluate("() => window.__live.camera()")
            s.observe("viewer_selection_after", {"node": sel, "camera": cam})
            s.check(sel == state["selected"], f"selected node {sel}, was {state['selected']}")
            s.check(cam == state["camera"], f"camera {cam}, was {state['camera']}")
        mock.release(held)
        wait_until(lambda: f"[task {held}]" in wb.chat_text(), "the held run's answer after release", 60)
        wait_until(lambda: wb.run_status() == "finished", "run status finished after release", 30)
        s.observe("after_release", {"run_status": wb.run_status(), "draft": wb.composer_text()})
        s.check(draft in wb.composer_text(), "the draft was lost when the run finished")
        # clear the draft for the next steps
        wb.composer().click()
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.press("Delete")
    record.run("running", "Switch language and theme while a scripted run is running",
               "the held run stays running and is not restarted (one tool-call request, its final answer still "
               "held), the composer draft survives, the Viewer keeps its document, selected node and camera "
               "mode; the Viewer follows each switch; the run then finishes", requires=("workbench",), body=_step_6)

    # ---------------------------------------------------------------------------------------- 5b sessions
    def _step_7(s):
        s.page = page
        second = app.scratch / "second-bench"
        second.mkdir()
        s.observe("page_latency", wb.latency())
        ws, session_b = wb.new_session_in(second)
        s.observe("second_workspace", ws)
        s.observe("session_b", session_b)
        s.check(f"[task {alpha}]" not in wb.chat_text(), "the new Session shows the first Session's answer")
        wb.submit_timed(f"Check the second bench. [os-optics-mock-tag:{beta}]", mock, beta, s, "enter_to_model_s")
        wait_until(lambda: f"[task {beta}]" in wb.chat_text(), "the beta answer", 90)
        chat_b = wb.chat_text()
        vs_b = wb.viewer_state()
        s.observe("second_session", {"has_beta": f"[task {beta}]" in chat_b, "has_alpha": f"[task {alpha}]" in chat_b,
                                     "has_held": f"[task {held}]" in chat_b, "viewer": vs_b})
        s.check(f"[task {alpha}]" not in chat_b and f"[task {held}]" not in chat_b,
                "the second Session shows the first Session's results")
        s.check(vs_b.get("url") != state.get("viewer_url") or vs_b.get("state") != "connected",
                f"the second workspace shows the first workspace's Viewer: {vs_b}")
        # never a result of the first workspace: no Viewer of its own (no-endpoint), or a Live page of its own that
        # features none of the first workspace's cases
        cases_a = tuple(c for c in (state.get("case"), state.get("agent_live_key") or AGENT_LIVE_KEY, ATTRIBUTION_KEY)
                        if c)
        if vs_b.get("state") == "connected":
            st_b = wb.live_state() or {}
            s.observe("second_session_live", {k: st_b.get(k) for k in ("scope", "caseKey", "met", "cases")})
            s.check(st_b.get("caseKey") not in cases_a and not set(st_b.get("cases") or ()) & set(cases_a),
                    f"the second workspace's Live page shows the first workspace's cases: {st_b.get('cases')}")
            scope = st_b.get("scope") or {}
            s.check(scope.get("session") == session_b and scope.get("state") in ("waiting", "own"),
                    f"the second workspace's Live page is not scoped to its own conversation: {scope}")
        s.shot("second-session")
        # back to the first Session through its row in the sidebar
        wb.open_session(state["session_a"], state.get("workspace_a"))
        wait_until(lambda: wb.viewer_state().get("state") == "connected"
                   and wb.viewer_state().get("authenticated") == "true", "the first Viewer again", 30)
        chat_a = wb.chat_text()
        vs_a = wb.viewer_state()
        s.observe("first_session_again", {"has_alpha": f"[task {alpha}]" in chat_a,
                                          "has_beta": f"[task {beta}]" in chat_a, "viewer": vs_a})
        s.check(f"[task {alpha}]" in chat_a and f"[task {beta}]" not in chat_a,
                "the first Session does not show (only) its own results")
        s.check(vs_a.get("url") == state.get("viewer_url"), f"the first Session's Viewer is {vs_a.get('url')}")
        if state.get("selected"):
            frame = wb.viewer_frame()
            sel = frame.evaluate("() => window.OSOpticsTree?.state().selected ?? null")
            s.observe("selected_node_after_switch", sel)
            s.check(sel == state["selected"], f"selected node {sel} after the Session switch, was {state['selected']}")
        s.shot("first-session-again")
    record.run("sessions", "A second workspace and Session never show the first one's results",
               "in a second workspace's new Session the conversation holds only its own answer and the Viewer "
               "is not the first workspace's (no Viewer of its own, or a Live page of its own scoped to its "
               "conversation, featuring none of the first workspace's cases); back in the first Session its own "
               "answer, Viewer and selected node return", requires=("workbench",), body=_step_7)

    # ---------------------------------------------------------------------------------------- workbench navigation
    def _step_navigation(s):
        s.page = page
        a = state["session_a"]
        ws_a = wb.register_workspace(app.workspace)  # registered by the launcher already: its id and title
        s.observe("workspace_a", ws_a)
        if wb.session_id() != a:
            wb.open_session(a, ws_a["id"])
        wb.wait_ready()
        view_a = wb.view()
        frame = wb.viewer_frame()
        frame.evaluate("() => { window.__osGuiNavMark = 'kept' }")
        frame_key = (wb.probe() or {}).get("frameKey")
        s.observe("start", {"session": a, "view": view_a, "frame_key": frame_key})
        landings: dict = {}
        s.observe("landings", landings)

        def nav(name: str, act, *, session: str | None = None, leave: str | None = None, workspace: str | None = None,
                view: str | None = None, same_frame: bool = False, frames: int | None = None,
                within: float = NAV_WITHIN_S) -> dict:
            """``act()``, then (after NAV_SETTLE_S) the workbench must show within ``within`` with no click on any
            OS Optics entry: bound to ``session`` (any Session when None) and never to ``leave`` (the Session the
            navigation leaves: the page before it does not count as its landing), in the folder named ``workspace``
            when given, in ``view``, with exactly one composer, the very same Viewer frame and document when
            ``same_frame``, ``frames`` Viewer frames when given. A landing slower than NAV_WITHIN_S is a warning."""
            def landed() -> bool:
                sid = wb.session_id()
                return (wb.workbench_shown() and sid.startswith("session-") and (session is None or sid == session)
                        and (leave is None or sid != leave)
                        and (workspace is None or Path(wb.diagnostics().get("Workspace") or "").name == workspace))
            started = time.monotonic()
            act()
            _pause(NAV_SETTLE_S)
            try:
                what = (f"the workbench after {name}" + (f" on a Session other than {leave}" if leave else "")
                        + (f" in {workspace!r}" if workspace else ""))
                wait_until(landed, what, within, interval=0.2)
            except CheckFailed as exc:
                s.check(False, f"{name}: landed on the runtime's own conversation page, not the OS Optics workbench"
                        if not wb.workbench_shown() else f"{name}: {exc}")
            diag = wb._safe(wb.diagnostics)
            got = {"seconds": round(time.monotonic() - started, 1), "workbench": wb.workbench_shown(),
                   "session": wb.session_id(), "view": wb.view(), "viewer_frames": wb.viewer_frames(),
                   "workspace": Path(diag.get("Workspace") or "").name if isinstance(diag, dict) else None,
                   "composers": page.locator("[data-composer-input]").count()}
            if got["workbench"]:
                if view is not None:
                    s.check(got["view"] == view, f"{name}: the workbench shows view {got['view']!r}, not the "
                            f"workspace's own {view!r}")
                if frames is not None:
                    s.check(got["viewer_frames"] == frames,
                            f"{name}: {got['viewer_frames']} Viewer frames, not {frames}")
                s.check(got["composers"] == 1, f"{name}: {got['composers']} composers, not one")
                if same_frame:
                    kept = wb._safe(lambda: wb.viewer_frame().evaluate("() => window.__osGuiNavMark ?? null"))
                    got["same_viewer_document"] = kept == "kept" and (wb.probe() or {}).get("frameKey") == frame_key
                    s.check(got["same_viewer_document"], f"{name}: the Viewer frame was recreated or reloaded")
            if got["seconds"] > NAV_SETTLE_S + NAV_WITHIN_S * TIME_SCALE:
                s.warn(f"{name}: the workbench took {got['seconds']} s to land, more than "
                       f"{NAV_SETTLE_S + NAV_WITHIN_S * TIME_SCALE:.1f} s")
            landings[name] = got
            return got

        try:
            # the Session already on screen: its own row
            nav("active-session-row", lambda: wb.session_row(a, ws_a["id"]).click(), session=a, view=view_a,
                same_frame=True)
            # New session, then New session again while that Session is still blank (the runtime reuses it)
            # (the Session on screen has messages: New session must leave it, and a landing on it is no landing)
            blank = nav("new-session", lambda: wb.click_new_session(ws_a), leave=a, view=view_a, same_frame=True,
                        within=NEW_SESSION_WITHIN_S)["session"]
            got = nav("new-session-reused-blank", lambda: wb.click_new_session(ws_a), leave=a, view=view_a,
                      same_frame=True, within=NEW_SESSION_WITHIN_S)
            got["reused_blank"] = got["session"] == blank
            if not got["reused_blank"]:
                notes.append("navigation: New session on a blank Session started another one (the runtime did not "
                             "reuse the blank); the landing was checked all the same")
            s.shot("navigation-new-session")
            # another workspace whose stored view is Chat Only
            other = app.scratch / "nav chat only"
            other.mkdir(exist_ok=True)
            ws_n, session_n = wb.new_session_in(other)
            wb.set_view("chat")
            s.observe("chat_only_workspace", {"workspace": ws_n, "session": session_n})
            nav("session-row-back", lambda: wb.session_row(a, ws_a["id"]).click(), session=a, view=view_a)
            wb.wait_ready()  # the Viewer again (Chat Only had freed its frame)
            got = nav("new-session-chat-only-workspace", lambda: wb.click_new_session(ws_n), leave=a,
                      workspace=other.name, view="chat", frames=0, within=NEW_SESSION_WITHIN_S)
            s.check(got["session"] != a and got["workspace"] == other.name,
                    f"New session in {ws_n['title']!r} shows {got['session']} in {got['workspace']!r}")
            s.shot("navigation-chat-only")
            # a global page the user opens stays until a Session is picked: then the workbench shows that Session
            plugins = page.locator(f'nav button[aria-label="{wb.L("plugins")}"]')
            if plugins.count() and plugins.first.is_visible():
                plugins.first.click()
                _pause(3)
                stayed = not wb.workbench_shown()
                landings["plugins"] = {"workbench_took_the_page_back": not stayed, "viewer_frames": wb.viewer_frames()}
                s.check(stayed, "Plugins: the workbench took the page back from the page the user opened")
                s.shot("navigation-plugins")
            else:
                notes.append("navigation: the sidebar shows no Plugins row; the Session row after it was checked alone")
                landings["plugins"] = "no Plugins row in the sidebar"
            nav("session-row-after-plugins", lambda: wb.session_row(a, ws_a["id"]).click(), session=a, view=view_a)
            # a reload of the page: the runtime restores its Session, in the workbench (the page boots first)
            got = nav("reload", page.reload, within=60)
            s.check(got["session"] == a, f"reload: the workbench shows {got['session']!r}, not the Session that was "
                    f"open ({a})")
            s.check(got["view"] == (view_a if got["workspace"] != other.name else "chat"),
                    f"reload: the workbench shows view {got['view']!r}, not its workspace's own")
            s.shot("navigation-reload")
        finally:
            with contextlib.suppress(Exception):
                if not (wb.workbench_shown() and wb.session_id() == a):
                    wb.open_session(a, ws_a["id"])
        wb.wait_ready()
    record.run("navigation", "Every Session navigation lands in the workbench, with its workspace's view",
               "the workbench is the runtime's Conversation seat: a click on the active Session row, New session "
               "and New session again (the blank Session reused), New session in another workspace whose stored view is Chat Only (Chat "
               "Only, no Viewer frame), a Session row after the Plugins page (which stays until then) and a reload "
               "each show the workbench within a few seconds, with no click on any OS Optics entry, with exactly one "
               "composer and the workspace's own view; within one workspace the Viewer frame and document are kept",
               requires=("workbench",), body=_step_navigation)

    def back_to_first_session() -> None:
        """The first workspace's first Session, with its Viewer (the steps before may have moved elsewhere)."""
        if wb.session_id() != state.get("session_a"):
            wb.open_session(state["session_a"], state.get("workspace_a"))
        wb.wait_ready()

    # ---------------------------------------------------------------------------------------- Chat Only, reloaded
    def _step_chat_only(s):
        """The first workspace has a running Viewer, so a page that did not yet know its workspace is in Chat Only
        could mount it for a moment. The page learns its Session's workspace from ``session/list``: holding that
        answer keeps the page in that state for as long as the check looks."""
        s.page = page
        back_to_first_session()
        viewer = str(wb.viewer_state().get("url") or "").rstrip("/")
        if not viewer:
            raise CheckFailed("the first Session shows no Viewer to go without")
        view_before = wb.view() or "presentation"
        requests: list[str] = []
        held: list = []
        holding: list = []

        def on_session_list(route) -> None:
            if holding:
                held.append(route)
            else:
                route.continue_()

        def release() -> None:
            """Let the held answers go, then stop routing (Playwright continues what is still held when it stops)."""
            holding.clear()
            while held:
                held.pop(0).continue_()
            page.unroute(SESSION_LIST_ROUTE)

        def on_request(request) -> None:
            if request.url.startswith(viewer + "/"):
                requests.append(request.url.split("?", 1)[0][len(viewer):][:120])

        def seen() -> dict:
            frames = page.evaluate("() => window.__osGuiFrames ?? null")
            if frames is None:
                raise CheckFailed("the page's frame log is missing")
            return {"frames": frame_counts(frames), "viewer_requests": len(requests), "first_requests": requests[:5]}

        def expect_none(when: str, got: dict) -> None:
            s.check(not any(got["frames"].values()) and not got["viewer_requests"],
                    f"{when}, Chat Only is not without its Viewer: {got}")
        page.add_init_script(FRAME_LOG_JS)
        page.on("request", on_request)
        try:
            wb.set_view("chat")
            wait_until(lambda: wb.viewer_frames() == 0, "the Viewer frame gone in Chat Only", 15)
            for name, delayed in (("reload", False), ("reload_delayed", True)):
                requests.clear()
                if delayed:
                    holding.append(True)
                    page.route(SESSION_LIST_ROUTE, on_session_list)
                page.reload()
                if delayed:
                    wait_until(lambda: held and wb.workbench_shown(), "the workbench, with session/list held", 60)
                    _pause(NAV_SETTLE_S)
                    waiting = dict(seen(), session=wb.session_id(), workspace=wb.diagnostics().get("Workspace"),
                                   held=len(held))
                    s.observe("while_unidentified", waiting)
                    s.shot("chat-only-unidentified")
                    s.check(not waiting["workspace"], f"the page knew its workspace ({waiting['workspace']!r}) with "
                            "session/list held: the delayed case was not made")
                    expect_none("before the page knows its workspace", waiting)
                    release()
                wb.expect_session(state["session_a"], 60, f"after the {name}")
                with contextlib.suppress(CheckFailed):
                    wait_until(lambda: wb.view() == "chat", "the workspace's own view, Chat Only", 15)
                _pause(NAV_SETTLE_S)
                got = dict(seen(), view=wb.view())
                s.observe(name, got)
                s.check(got["view"] == "chat", f"after the {name} the workbench shows view {got['view']!r}, not the "
                        "workspace's own Chat Only")
                expect_none(f"after the {name}", got)
            s.shot("chat-only-reloaded")
            # the same counts see the Viewer once the user asks for it: one frame, one Live page that draws
            wb.set_view("presentation")
            wb.wait_ready()
            parts, problems = wb.rendered_layout("presentation")
            for problem in problems:
                s.check(False, f"back in Command Center: {problem}")
            _pause(NAV_SETTLE_S)

            def renderers() -> list[int]:
                """The render counts of every Live page in the window that has a renderer."""
                got = [f.evaluate("() => window.__live?.stage?.renderer?.info?.render?.frame ?? null")
                       for f in page.frames if f.url.startswith(viewer + "/")]
                return [n for n in got if n is not None]
            first = renderers()
            wait_until(lambda: len(now := renderers()) == 1 and len(first) == 1 and now[0] > first[0],
                       "one Live page drawing", 20)
            got = dict(seen(), viewer_frames_now=wb.viewer_frames(), renderers=len(renderers()),
                       layout=(parts or {}).get("layout"))
            s.observe("back_in_command_center", got)
            s.shot("chat-only-left")
            s.check(got["frames"]["viewer"] == 1 and got["viewer_frames_now"] == 1 and got["viewer_requests"] > 0,
                    f"back in Command Center there is not exactly one Viewer frame: {got}")
        finally:
            page.remove_listener("request", on_request)
            with contextlib.suppress(Exception):
                release()
            with contextlib.suppress(Exception):
                if wb.view() != view_before:
                    wb.set_view(view_before)
    record.run("chat-only", "A reload in Chat Only never shows the Viewer, also while the workspace is not yet known",
               "in the first workspace (its Viewer runs) set to Chat Only, a reload, and a reload whose session/list "
               "answer is held so that the page does not yet know its workspace, attach no frame and send no request "
               "to the Viewer's origin, counted from the navigation on; back in Command Center there is one Viewer "
               "frame with one Live page drawing, laid out as Command Center", requires=("workbench",),
               body=_step_chat_only)

    # ---------------------------------------------------------------------------------------- 7 a recoverable error
    def _step_8(s):
        s.page = page
        back_to_first_session()
        wait_until(lambda: wb.run_status() in ("ready", "finished", "failed"), "the Session idle before the brief", 120)
        wb.submit_timed(f"Re-check the expander. [oso-gui-fail-once] [os-optics-mock-tag:{flaky}]", mock, flaky, s,
                        "enter_to_model_s")
        wait_until(lambda: mock.requests(answer="connection-dropped", tag=flaky), "the dropped connection", 30)
        wait_until(lambda: wb.L("turn_error") in wb.chat_text(), f"the failure text {wb.L('turn_error')!r}", 60)
        chat = wb.chat_text()
        tail = chat[chat.rfind(wb.L("turn_error")):][:400]
        s.observe("failure_text", tail)
        wait_until(lambda: wb.run_status() == "failed", "run status failed", 20)
        s.observe("run_status_failed", wb.run_status())
        s.check(not re.search(r"Traceback|at \w+ \(|\bstack\b|ECONNRESET\s*\{", tail),
                "the failure text looks like a raw stack or object dump")
        s.shot("error")
        cont = page.locator(f'[data-os-optics-chat] button[aria-label="{wb.L("continue")}"]')
        wait_until(lambda: cont.count() >= 1 and cont.first.is_enabled(), f"the {wb.L('continue')!r} action", 20)
        cont.first.click()
        wait_until(lambda: f"[task {flaky}]" in wb.chat_text(), "the answer after Continue", 90)
        wait_until(lambda: wb.run_status() == "finished", "run status finished after Continue", 30)
        s.observe("after_continue", {"run_status": wb.run_status(),
                                     "mock": [(r["classification"], r.get("answer")) for r in
                                              mock.requests(tag=flaky)]})
        s.shot("error-recovered")
    record.run("error", "A dropped model connection is shown readably and Continue recovers",
               "the mock closes the run's first connection: the conversation shows the runtime's turn failure "
               "text, the run status is failed and the composer offers Continue; Continue completes the run "
               "with the mock's answer", requires=("workbench",), body=_step_8)

    # ---------------------------------------------------------------------------------------- 6 browser scaling
    def _step_9(s):
        # A browser that itself runs at the scale: Playwright's device_scale_factor is an emulation of the page's own
        # process, and the Viewer, which has another one, is then drawn in a part of its frame only.
        storage = context.storage_state()
        for dsf in (1.5, 2):
            scaled = browser.browser_type.launch(headless=not args.headed, args=[
                *browser_args(record.meta["angle"]), f"--force-device-scale-factor={dsf}",
                f"--window-size={VIEWPORT['width']},{VIEWPORT['height']}"])
            try:
                p = new_context(scaled, record, viewport=None, no_viewport=True, storage_state=storage).new_page()
                p.goto(origin + "/")
                w = Workbench(p, origin, wb.lang)
                w.wait_ready()
                w.expect_viewer_prefs(wb.lang, w.diagnostics().get("Theme") or "light", s, label=f"_dsf_{dsf}")
                ratio = p.evaluate("() => window.devicePixelRatio")
                s.observe(f"dsf_{dsf}", ratio)
                s.check(ratio == dsf, f"the page runs at {ratio}, not at {dsf}")

                # a screenshot at scale dsf has dsf² times the pixels, drawn in software on a hosted runner: its time
                # limit grows with them (#121: one at scale 2 ran past 30 s); the wait for the drawn Viewer too
                shot_ms = ACTION_TIMEOUT_S * 1000 * TIME_SCALE * dsf * dsf

                def drawn(w=w, p=p, shot_ms=shot_ms):
                    box = p.locator("[data-os-optics-viewer-frame]").first.bounding_box()
                    got = box and pixels.measure([p.screenshot(timeout=shot_ms)], [far_quarter(box)],
                                                 p.evaluate("innerWidth"))[0]
                    return got and got["spread"] > 16
                wait_until(drawn, f"the Viewer drawn over its whole frame at scale {dsf}", 30 * dsf * dsf)
                s.shot(f"browser-scale-{str(dsf).replace('.', '_')}", page=p, timeout_ms=shot_ms)
            finally:
                scaled.close()
        notes.append("The scale screenshots use Chromium's --force-device-scale-factor (browser scaling); OS display "
                     "scaling was not exercised.")
    record.run("scale", "Browser scale 1.5 and 2 (browser scaling only, not OS display scaling)",
               "in a browser that runs at each scale, the workbench and the Viewer render, and the Viewer is drawn "
               "over its whole frame",
               requires=("workbench",), body=_step_9)

    # ---------------------------------------------------------------------------------------- restart
    def _step_10(s):
        s.page = page
        back_to_first_session()
        wb.set_prefs("zh", "dark")
        wb.expect_viewer_prefs("zh", "dark", s, label="_before")
        # The host saves a settings change asynchronously: wait (bounded, not asserted here) until the profile's
        # settings file holds both, as a user who quits a few seconds later would have them, and record how long
        # it took; the assertion is what the restarted app shows.
        started = time.monotonic()
        with contextlib.suppress(CheckFailed):
            wait_until(lambda: persisted_prefs(app, "zh", "dark"), "the settings saved in the profile", 30)
        saved = persisted_prefs(app, "zh", "dark")
        s.observe("saved_before_stop", {"saved": saved, "seconds": round(time.monotonic() - started, 1)})
        context.close()
        stopped = app.stop()
        s.observe("stop", stopped)
        s.check(stopped.get("within_60s") is True and not stopped.get("launcher_json_left"),
                f"the launcher did not stop cleanly: {stopped}")
        s.observe("stored_settings", stored_settings(app))
        ready = app.start()
        s.observe("restarted", {"origin": ready.get("origin"), "viewer_url": (ready.get("viewer") or {}).get("url"),
                                "viewer_disabled": (ready.get("viewer") or {}).get("disabled")})
        ctx = new_context(browser, record)
        p = ctx.new_page()
        set_pump(p)
        s.page = p
        p.goto(ready["url"])
        w = Workbench(p, ready["origin"], "zh")
        w.wait_ready(viewer=None)
        landed = w.diagnostics().get("Workspace") or ""
        s.observe("restart_landing", {"session": w.session_id(), "workspace": landed})
        s.shot("restart-landing", page=p)
        if Path(landed).name != app.workspace.name or w.session_id() != state["session_a"]:
            w.open_session(state["session_a"], state.get("workspace_a"))  # the first Session, through the sidebar as a user would
        w.wait_ready()
        w.expect_viewer_prefs("zh", "dark", s, label="_after_restart")
        s.shot("restart-zh-dark", page=p)
        # reconnected to the restarted Viewer: the Live stage and the engine's classic page are dark in pixels too
        wait_until(lambda: w.viewer_frame().evaluate("() => !!window.__live"), "the Live page in the Viewer frame", 60)
        s.observe("live_stage_look_after_restart", stage_look(s, w, "dark", "restart-live-stage-dark"))
        if record.status("project") == "PASS":
            how = open_classic(w)
            s.observe("engine_classic_after_restart", classic_look(s, w, "dark", "restart-engine-classic-dark"))
            back_to_live(w, how)
        state["final_stop"] = app.stop()
        s.observe("final_stop", state["final_stop"])
        s.check(state["final_stop"].get("within_60s") is True and not state["final_stop"].get("launcher_json_left"),
                f"the launcher did not stop cleanly after the restart: {state['final_stop']}")
        ctx.close()
    record.run("restart", "Preferences persist across a restart of the app",
               "after Chinese/dark is set, the launcher stops cleanly and starts again; a fresh browser profile "
               "with English/light system preferences opens the workbench in Chinese/dark, and the Viewer "
               "document follows (zh-CN, dark); reconnected, the Live stage and the engine's classic page are dark "
               "in the window's pixels", requires=("workbench",), body=_step_10)
    pixels.close()

if __name__ == "__main__":
    sys.exit(main())
