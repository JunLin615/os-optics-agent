"""OS Optics launcher: starts the Viewer, then the private runtime with the OS Optics workbench.

The platform scripts (launch.sh, launch.command, launch.cmd) clear PYTHONHOME and PYTHONPATH, merge the proxy bypass
list and run this file with the bundled Python (``python -I``). It uses only the standard library, plus the bundled
os-optics-kit for the Viewer's instance check.

    launch.sh [--workspace DIR] [--no-browser] [--lan-only]      start OS Optics (default)
    launch.sh --check                                            verify the installation (SHA256SUMS, versions)
    launch.sh --print-env                                        print the child environment as JSON and exit
    launch.sh --exit-after-ready                                 start, verify the Viewer and workbench, stop, exit 0
    launch.sh --headless [DSH ARGS...]                           run the headless profile in the workspace
    launch.sh --import-data OLD [--desktop]                      import the user data of an older OS Optics, then exit
    python -I -B oso_launcher.py --desktop-supervisor            for the desktop app: OSO_DESKTOP_READY <json>, then
                    [--data-dir D] [--parent-origin dsh-app://app]   keep the Viewer until stdin closes

The desktop app runs the supervisor with ``-B``: Python's interpreter start imports a few modules before this file can
apply its bytecode rule (own_bytecode), and only -B (or shipped unchecked-hash bytecode) keeps them from being cached
beside the program files of a read-only or signed installation.

Every child process gets the environment of ``child_environment``: OS Optics-owned DSH_HOME, DSH_AGENTS_HOME, TMPDIR,
XDG_*_HOME, npm user configuration, CLAUDE_CONFIG_DIR and CODEX_HOME (FOREIGN_HOMES) and (Windows) APPDATA and
LOCALAPPDATA under the data directory, the user's own HOME (USERPROFILE), no inherited DSH_*, npm_config_* or PNPM_* variable, telemetry off, the bundled catalog, no user
site, no package index, the merged NO_PROXY list and no PYTHONHOME. The calling shell and the system settings are
never changed.

The data folder holds two kinds of files (os-optics-agent#15). Product-managed runtime files (``MANAGED_PATHS``) belong
to this version: a separate data folder (OSO_DATA_DIR) gets them refreshed from the bundle when the version changes,
the replaced copies moved to ``oso/backup/<n>/``. Everything else is the user's and is never overwritten. The
official skills live in ``app/skills`` (``DSH_BUNDLED_SKILL_DIR``), outside the data folder; ``--import-data`` copies
the user's files of an older OS Optics into this one. A separate DeepSeek Harness installation (``~/.dsh``,
``~/.agents``) is never read or changed.
"""
from __future__ import annotations

import sys

if __name__ == "__main__":  # nothing is written beside the program files before main() knows the data folder
    sys.dont_write_bytecode = True  # (own_bytecode); compiling the few modules imported until then takes ~0.1 s

import argparse  # noqa: E402 - after the bytecode rule above, which applies to every import
import contextlib
import filecmp
import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

PRODUCT = "OS Optics"
LOOPBACK = "127.0.0.1"
LOOPBACK_BYPASS = ("127.0.0.1", "localhost")
#: Windows MAX_PATH: 260 characters with the terminating NUL, so a path of at most 259 characters works in every
#: program, including Windows Explorer's own "Extract All" and cmd.exe, which LongPathsEnabled never makes long-path
#: aware (measured limit of the Windows API; os-optics-agent#1).
WINDOWS_MAX_PATH = 259
#: The deepest path inside a bundle that records no measurement (build-info.json ``computed.max_relative_path``): the
#: most the builder ever accepted (its historical WINDOWS_MAX_RELATIVE, 260 - 60 - 2), so such a bundle keeps the old
#: 60-character root rule. Every release since 1.0.0 records the measured depth, and the root budget is derived from it.
UNMEASURED_MAX_RELATIVE = 198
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
    "overlays": {"common": ["os-optics.patch.yml"], "gui": ["os-optics-gui.patch.yml", "os-optics-team-gui.patch.yml"],
                 "lanOnly": ["lan-only.patch.yml"], "lanOnlyGui": ["lan-only-gui.patch.yml"]},
    "overlayOrder": ["common", "gui", "lanOnly", "lanOnlyGui"],
}
#: Variables a caller's shell could use to redirect the bundled runtimes; never inherited by OS Optics children.
SCRUBBED = ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONEXECUTABLE", "PYTHONPYCACHEPREFIX",
            "VIRTUAL_ENV", "CONDA_PREFIX", "NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS_OVERRIDE",
            "DSH_CLIENT_BUILD_PROFILE")
#: Prefixes of variables through which a separate DeepSeek Harness installation, or the caller's npm and pnpm, could
#: reach the private runtime and its plugin manager (DSH_PROFILE, npm_config_prefix, PNPM_HOME, ...): every inherited
#: one is dropped (case-insensitively); the launcher then sets its own DSH_* values.
SCRUBBED_PREFIXES = ("DSH_", "NPM_CONFIG_", "PNPM_")
#: Variables through which the pinned runtime finds another agent's user configuration when asked to import from it
#: (observed on @deepseek-ai/dsh 0.3.0-rc.2: client-ui-connectors scanImports/importServers read Claude Code's
#: .claude.json in CLAUDE_CONFIG_DIR, else the home folder, and Codex's config.toml in CODEX_HOME, else ~/.codex; an
#: empty value counts as unset). Each points to a folder of the data folder that OS Optics never fills, so the home
#: folder can stay the user's (workspace choice, ``~``) without exposing those settings. A caller's value is replaced.
FOREIGN_HOMES = {"CLAUDE_CONFIG_DIR": "oso/foreign/claude", "CODEX_HOME": "oso/foreign/codex"}
#: The bytecode cache of a separate data folder (PYTHONPYCACHEPREFIX, see child_environment): short, for MAX_PATH.
PYCACHE_DIR = "pyc"
IDENTITY_PATCH = "os-optics-identity.patch.yml"
#: Folders of the data directory that every start creates (the child environment points into them).
PRIVATE_DIRS = ("tmp", "mpl", "oso/run", "oso/logs", "dsh", "agents", "agents/skills", "xdg/data", "xdg/cache",
                "xdg/config", "xdg/state", "localappdata", "appdata")
#: The official skills of this OS Optics, relative to the bundle: DSH's bundled skill root (``DSH_BUNDLED_SKILL_DIR``,
#: searched after the project's, the agent preset's and the user's skills), replaced on every upgrade.
OFFICIAL_SKILLS = ("app", "skills")
#: The user's own skill folders in the data folder (``$DSH_HOME/skills``, ``$DSH_AGENTS_HOME/skills``): a skill there
#: with an official skill's name is used instead of the official one.
USER_SKILL_DIRS = ("dsh/skills", "agents/skills")
#: Where the Kit writes the user's own private skills (``os-optics-kit team skill new --scope user``, os-optics-agent
#: #12): the runtime's user skill folder, so the runtime lists them and every upgrade keeps them.
KIT_USER_SKILLS = "dsh/skills"
#: The Kit's user settings file (``os-optics-kit mode``: the design mode, os-optics-agent#12), which the workbench
#: header's Design mode setting also writes: in the data folder, so every upgrade and --import-data keeps it.
KIT_USER_SETTINGS = "oso/settings.json"
#: Caller variables that would point the Kit elsewhere or override the user's saved design mode in every child.
KIT_SCRUBBED = ("OS_OPTICS_USER_SKILLS", "OS_OPTICS_USER_SETTINGS", "OS_OPTICS_DESIGN_MODE")
#: Where builds before os-optics-agent#15 installed the official skill, among the user's skills.
LEGACY_SKILL_DIR = "agents/skills"
#: Product-managed paths in the data folder (a trailing "/" marks a folder): the workbench profile's runtime, which the
#: bundle seeds and each version replaces. Everything else in the data folder is the user's: credentials, .env, the
#: Models settings (dsh/profiles/web/cordis.patch.yml), sessions, storages, attachments, skills, AGENTS.md, agents/,
#: oso/lan-model-hosts.txt, oso/settings.json, the workspace, logs. The pre-synced catalog is copied when missing and
#: then left to the user (catalog sync).
MANAGED_PATHS = ("dsh/profiles/web/package.json", "dsh/profiles/web/pnpm-lock.yaml", "dsh/profiles/web/node_modules/")
#: The order in which a refresh swaps them: the installed plugins first, so that a refresh that stops halfway never
#: leaves a new package.json or lockfile beside an older node_modules (only the reverse, which the next start completes).
MANAGED_SWAP_ORDER = ("dsh/profiles/web/node_modules/", "dsh/profiles/web/pnpm-lock.yaml",
                      "dsh/profiles/web/package.json")
#: The suffix of a refresh's staged copy, beside the path it replaces.
STAGED_SUFFIX = ".new-oso"
#: What the data folder last received of MANAGED_PATHS (version and fingerprint) and the official skills it has seen.
MANAGED_RECORD = "oso/managed.json"
#: The parts of an older data folder that --import-data copies (files, or folders with everything below them)...
IMPORT_ROOTS = ("dsh", "agents", "workspace", "oso/lan-model-hosts.txt", "oso/lan-only", KIT_USER_SETTINGS)
#: ...except these: the product-managed runtime of the web profile (MANAGED_PATHS; plugins a user added there are listed
#: in the report, not imported), the installed plugins of every other profile (node_modules: pnpm's links cannot be
#: copied; the profile's package.json and lockfile are imported), every profile's plugin-manager run state, a
#: refresh's staged copy, caches, session leases and folders being created, Python caches, the workspace's OS
#: Optics folder, which is imported as one unit (TREE_STORE_REL), and everything of the desktop profile but its user
#: layer (the desktop app installs and owns that profile's packages).
IMPORT_EXCLUDED = re.compile(r"^dsh/profiles/web/(package\.json|pnpm-lock\.yaml)(/|$)"
                             r"|^dsh/profiles/[^/]+/(node_modules|\.plugin-manager)(/|$)"
                             r"|^dsh/cache(/|$)|(^|/)session\.lock$|(^|/)\.dsh-mkdir-[^/]*(/|$)"
                             r"|^workspace/\.os-optics(/|$)|(^|/)__pycache__(/|$)|\.new-oso(/|$)"
                             r"|^dsh/profiles/desktop/(?!cordis\.patch\.yml$)[^/]+(/|$)")
#: The workspace's OS Optics folder: the design-tree store (VERSION, the Kit's database and objects), the agent's
#: presentation events, project skills (.os-optics/skills). --import-data treats it as one unit, without its runtime
#: folders and without SQLite sidecar files. Runtime folders: run/ (the Viewer's descriptor) and live/ (the Kit's Live
#: channel for Projects in this workspace, written by every agent-run `live run`; Live history, not design-tree work,
#: so a store that holds only VERSION and a Live channel is still fresh and an import does not set the older tree aside).
TREE_STORE_REL = "workspace/.os-optics"
TREE_STORE_RUNTIME = ("run", "live")
#: Runtime folders of this data folder's store that stay in its workspace when an import replaces a fresh store with the
#: older design tree: the Live channel is this workspace's Live history (agent-run runs), part of neither tree.
TREE_STORE_KEPT_ON_IMPORT = ("live",)
#: SQLite's sidecar files: never copied on their own. A database whose write-ahead log or rollback journal holds data
#: was not closed cleanly, and is not imported without them.
SQLITE_SIDECARS = ("-wal", "-shm", "-journal")
SQLITE_DATA_SIDECARS = ("-wal", "-journal")
#: Where the launcher records the design-tree stores it created ({workspace: listing digest}), so that a store nobody
#: has used since counts as fresh for --import-data.
TREE_STORES_RECORD = "oso/tree-stores.json"
#: --import-data's folders, kept short for Windows' MAX_PATH: oso/i/<n>/ holds report.json and s/ (staging),
#: c/ (conflicts: the imported copies that were not put in place) and r/ (replaced: the defaults or the fresh design
#: tree that the import replaced). Backups of a refresh or a retired skill go to oso/backup/<n>/.
IMPORTS_DIR = "oso/i"
BACKUP_DIR = "oso/backup"
#: The most a refresh or an import adds to a path of the data folder: a backup (oso/backup/<n>/, three digits), which
#: is longer than an import folder (oso/i/<n>/s/) and a staged copy's suffix (.new-oso).
DATA_PATH_EXTRA = len("oso/backup/999/")
#: Where the launcher records the folders the data folder's own workspace (``<data>/workspace``) has had: a moved
#: OS Optics folder leaves absolute paths of its earlier places in the runtime's workspace list, which --import-data
#: rewrites to the new place.
WORKSPACE_LOCATIONS = "oso/workspace-locations.json"
WORKSPACE_LOCATIONS_KEPT = 20
#: The runtime's workspace list (@deepseek-ai/dsh-workspace, storage unit "workspace" of dsh-storage-json): absolute,
#: realpath-canonical workspace paths and the Sessions each one owns. Format version 2, observed on dsh 0.2.2-rc.5 and
#: 0.3.0-rc.2 (packages/workspace/workspace/src/spec.ts); --import-data rewrites and merges only a version it knows.
WORKSPACE_STORAGE = "dsh/storages/workspace.json"
WORKSPACE_STORAGE_VERSIONS = (2,)
#: The desktop profile of the runtime: ``$DSH_HOME/profiles/desktop`` (upstream apps/desktop src/paths.ts,
#: resolveDesktopPaths, observed at dsh-v0.2.2-rc.5 and dsh-v0.3.0-rc.2). Its cordis.patch.yml is the profile's user
#: layer, where the portable web profile keeps the Models settings, the design mode and the default preset.
DESKTOP_PROFILE = "desktop"
WEB_PROFILE_PATCH = "dsh/profiles/web/cordis.patch.yml"
DESKTOP_PROFILE_PATCH = f"dsh/profiles/{DESKTOP_PROFILE}/cordis.patch.yml"
#: The desktop app's origin (Electron's privileged dsh-app scheme): the parent the Viewer must admit by default. The
#: Kit is given it in the form its grammar accepts (kit_parent_origin: the scheme source ``dsh-app:``, observed on
#: os-optics-kit 0.8.0 and Kit main 41f38c9, which accept no exact custom-scheme origin).
DESKTOP_PARENT_ORIGIN = "dsh-app://app"
#: The per-user data folder of the desktop app, by platform (never inside the installed program folder).
DESKTOP_DATA_NAMES = {"win32": "OS Optics", "darwin": "OS Optics", "linux": "os-optics"}
#: Files that hold secrets: owner-only (0600) after every import.
SECRET_FILES = ("dsh/.credentials.yaml",)
#: Scopes of the credential records (``records:`` in dsh/.credentials.yaml, keyed ``<scope>/<id>``) that belong to the
#: installation rather than to the user: the signing keys of its browser sign-in and its device-login journals, which
#: every start writes (observed on dsh 0.3.0-rc.2: authentication-token browser-auth.ts and login-store.ts,
#: remote-connection remote-auth.ts and remote-credentials.ts). An import keeps this folder's and never takes the
#: older folder's: with them the new folder would accept the browser sessions the older one signed. Every other
#: record (a provider sign-in or API key saved in Models, an MCP sign-in) is the user's and is imported.
INSTALLATION_RECORD_SCOPES = ("client-connection", "client-remote-connection", "host-authentication-token")
#: The starter workspace's own empty folders (the agent's deliverable and results; workspace/scripts and the
#: instructions write there). The bundle ships no placeholder files in them, so the launcher creates them when it
#: copies the starter workspace.
STARTER_FOLDERS = ("deliverable", "results")
#: Running headless profiles record themselves here (oso/run/headless-<pid>.json), so that a refresh or an import
#: waits for them as for a workbench start (oso/run/launcher.json). The run touches its record every
#: HEADLESS_HEARTBEAT_S; a record not touched for HEADLESS_STALE_S is left over from a run that ended (its process ID
#: may belong to another program by now).
HEADLESS_RECORD = "headless-{pid}.json"
HEADLESS_HEARTBEAT_S = 60.0
HEADLESS_STALE_S = 600.0
#: The lock that refreshes, retirements and imports hold (oso/run/data.lock, created exclusively): a start holds it
#: until it has recorded itself (launcher.json, or a headless record), so that two starts, or an import and a start,
#: never both change the data folder. A lock whose process is gone, or older than DATA_LOCK_STALE_S, was left by a
#: crash; one that names no process is stale after DATA_LOCK_UNNAMED_STALE_S.
DATA_LOCK = "data.lock"
DATA_LOCK_STALE_S = 3 * 3600.0
DATA_LOCK_UNNAMED_STALE_S = 60.0


class LaunchError(Exception):
    """A startup error shown to the user (one line, then the details)."""

    def __init__(self, code: str, message: str, details: str = "", values: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details
        #: The numbers and names the plain-words message shows ({length}, {limit}, ...).
        self.values = dict(values or {})


# ------------------------------------------------------------------------------------------------- languages

#: The languages of the launcher's messages for people. Machine-readable output (``--check``, ``--print-env``,
#: ``OSO_READY``, launcher.json, error codes in brackets) is the same in every language.
LANGUAGES = ("en", "zh-CN")
#: Where the language comes from, first to last: the OS Optics override, then the POSIX locale variables (the
#: first one that is set and is not C or POSIX decides), then the system's display language (Windows, macOS).
LANGUAGE_VARIABLES = ("OSO_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")


def normalize_language(value: str | None) -> str | None:
    """``en`` or ``zh-CN`` for a locale name (``zh_CN.UTF-8``, ``zh-Hans-CN``, ``zh``, ``en_US``, ``de_DE``...),
    None when it names no language (empty, ``C``, ``POSIX``). Every Chinese locale reads Simplified Chinese and
    every other language English, the two languages of the messages."""
    if not value:
        return None
    name = value.strip().split(":", 1)[0].split(".", 1)[0].split("@", 1)[0].replace("_", "-").lower()
    if name in ("", "c", "posix"):
        return None
    return "zh-CN" if name == "zh" or name.startswith("zh-") or name == "cn" else "en"


def windows_language(langid: int) -> str:
    """The message language of a Windows LANGID (GetUserDefaultUILanguage): its primary language 0x04 is Chinese."""
    return "zh-CN" if (int(langid) & 0x3FF) == 0x04 else "en"


def detect_language(environ: dict[str, str], system_language=None) -> str:
    """The language of the launcher's messages. ``system_language`` returns the system's display language as a
    locale name or None (called only when no variable decides); by default it asks Windows or macOS."""
    for name in LANGUAGE_VARIABLES:
        found = normalize_language(environ.get(name))
        if found:
            return found
    system_language = _system_language if system_language is None else system_language
    with contextlib.suppress(Exception):
        found = normalize_language(system_language())
        if found:
            return found
    return "en"


def _system_language() -> str | None:
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415
        return windows_language(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    if sys.platform == "darwin":
        # a launch.command opened from Finder may start without LANG; AppleLanguages lists the display languages
        out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True,
                             timeout=3, stdin=subprocess.DEVNULL)
        names = re.findall(r'"?([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*)"?\s*,?\s*$', out.stdout, re.MULTILINE)
        return names[0] if out.returncode == 0 and names else None
    return None


#: The message language of this start; main() sets it, and current_language() detects it when it is unset.
_LANGUAGE: str | None = None


def current_language() -> str:
    return _LANGUAGE or detect_language(dict(os.environ))


def launcher_command() -> str:
    """The file name of this platform's launcher, for the "what to try" hints."""
    return "launch.cmd" if sys.platform == "win32" else "launch.command" if sys.platform == "darwin" else "launch.sh"


#: Every message for people, by language. Both languages have the same keys and the same {placeholders}
#: (checked by tests/test_launcher_messages.py).
MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "step.checking": "Checking this computer (IPv4 loopback 127.0.0.1)...",
        "step.data": "Preparing the data folder: {data}",
        "step.viewer": "Starting the 3D viewer...",
        "step.workbench": "Starting the workbench (the first start can take a minute)...",
        "step.port_busy": "The workbench port was taken; trying another port...",
        "step.browser": "Opening the workbench in your browser...",
        "ready": "{product} {version}: workbench {origin}/ ({viewer}); workspace {workspace}",
        "ready.viewer_off": "Viewer off",
        "ready.viewer": "Viewer {url}",
        "ready.viewer_reused": "Viewer {url}, reused",
        "already_running": "{product} is already running from this folder.",
        "stop_hint": "Press Ctrl+C to stop OS Optics.",
        "viewer_restart": "The Viewer stopped; restarting it.",
        "open_printed": "Open {url} (the full sign-in link is in {product}'s data/oso/run/launcher.json).",
        "open_manual": "Open this link in a browser: {url}",
        "workspace_not_opened": "{product}: the workbench could not open the workspace {workspace} by itself "
                                "({reason}). OS Optics runs: in the workbench, use Choose workspace to select that "
                                "folder.",
        "error.headline": "{product} could not start: {what}",
        "error.try": "What to try: {hint}",
        "error.details": "Technical details [{code}]: {message}",
        "error.logs": "Logs: {logs}",
        "viewer_off.start": "{product}: the 3D viewer is off for this session because {reason}, so {product} cannot "
                            "keep the viewer's connection details private.",
        "viewer_off.move": "move the {product} folder (and your workspace, if it is elsewhere) into a folder only you "
                           "own, such as your home folder, and start {product} again. [{code}]",
        "viewer_off.bundle": "{start} Other users can also change the {product} folder itself ({root}), and with it "
                             "the programs {product} runs: that matters more than the 3D viewer. To be safe, {move}",
        "viewer_off.ok": "{start} Everything else works. To turn the viewer on, {move}",
        "reason.another_user": "the parent folder {folder} belongs to another user",
        "reason.others_write": "the parent folder {folder} can be changed by other users",
        "IPV4_LOOPBACK_UNAVAILABLE.what": "this computer does not offer the IPv4 loopback address 127.0.0.1, which "
                                          "the workbench and the 3D viewer need.",
        "IPV4_LOOPBACK_UNAVAILABLE.hint": "check that IPv4 is enabled and that no firewall or security software blocks "
                                          "127.0.0.1, then start OS Optics again.",
        "WINDOWS_PATH_TOO_LONG.what": "the OS Optics folder path is too long for Windows: it has {length} characters, "
                                      "and this version needs at most {limit}.",
        "WINDOWS_PATH_TOO_LONG.hint": "move the OS Optics folder to a shorter path, for example C:\\OSO\\, and start "
                                      "it there. If Windows' Extract All put it inside another folder of the same name, "
                                      "move the inner folder up one level.",
        "WINDOWS_EXTRACT_INCOMPLETE.what": "{missing} files of OS Optics are missing: their paths are longer than "
                                           "Windows allows, so the extraction left them out.",
        "WINDOWS_EXTRACT_INCOMPLETE.hint": "extract the archive again into a shorter folder, for example C:\\OSO\\ "
                                           "(this version needs a folder path of at most {limit} characters). Turning "
                                           "on Windows long paths does not help Windows' own Extract All.",
        "WINDOWS_DATA_PATH_TOO_LONG.what": "the data folder path is too long for Windows: it has {length} characters, "
                                           "and this version needs at most {limit}.",
        "WINDOWS_DATA_PATH_TOO_LONG.hint": "choose a shorter data folder, for example C:\\OSO-data\\, or ask an "
                                           "administrator to turn on Windows long paths (LongPathsEnabled).",
        "DESKTOP_DATA_IN_INSTALL.what": "the data folder is inside the installed program folder, which an update or "
                                        "an uninstall replaces.",
        "DESKTOP_DATA_IN_INSTALL.hint": "choose a data folder outside the program folder, or leave the default "
                                        "(your user's application data folder).",
        "STARTUP_TIMEOUT.what": "a part of OS Optics did not finish starting in time.",
        "STARTUP_TIMEOUT.hint": "start OS Optics again: a first start, a slow disk or a virus scan can make it slower. "
                                "If it keeps happening, look at the logs.",
        "WORKBENCH_PORT_BUSY.what": "no free local port was found for the workbench after three tries.",
        "WORKBENCH_PORT_BUSY.hint": "close programs you do not need, or restart the computer, then start OS Optics "
                                    "again.",
        "WORKBENCH_FAILED.what": "the workbench did not start.",
        "WORKBENCH_FAILED.hint": "run \"{check} --check\" to verify the installation, then look at workbench.log in "
                                 "the logs folder. Extracting the archive again into a new folder often helps.",
        "WORKBENCH_ORIGIN.what": "the workbench answered on an unexpected address.",
        "WORKBENCH_ORIGIN.hint": "start OS Optics again; if it keeps happening, report it with the logs.",
        "TREE_STORE.what": "the workspace's design history (its .os-optics folder) could not be opened.",
        "TREE_STORE.hint": "make sure the workspace folder is yours and writable. A workspace from a newer OS Optics "
                           "needs that version; or start with another workspace (--workspace DIR).",
        "VIEWER_INPUT.what": "the 3D viewer's starting design could not be prepared.",
        "VIEWER.what": "the 3D viewer did not start or could not be verified.",
        "VIEWER.hint": "start OS Optics again. If it keeps happening, check that the workspace folder is yours and "
                       "writable, run \"{check} --check\", and look at viewer.log in the logs folder.",
        "EMBED.what": "the 3D viewer could not open its private local connection.",
        "EMBED.hint": "check that no firewall or security software blocks 127.0.0.1 and that the workspace folder is "
                      "yours, then start OS Optics again.",
        "OS_ERROR.what": "a file or folder could not be read or written.",
        "OS_ERROR.hint": "check that the OS Optics folder and the workspace are yours, writable and not full, then "
                         "start OS Optics again.",
        "MISSING_FILE.what": "a file that OS Optics needs is missing.",
        "MISSING_FILE.hint": "run \"{check} --check\" to list missing or changed files, then extract the whole archive "
                             "again into a new folder.",
        "UNKNOWN.what": "an unexpected problem stopped the start.",
        "UNKNOWN.hint": "run \"{check} --check\" to verify the installation, then look at the logs.",
        "data.refreshed": "{product}: the workbench runtime files in the data folder were updated for this version; "
                          "the replaced copies ({paths}) are in {backup}. Delete that folder once this version works.",
        "data.refresh_incomplete": "{product}: the workbench runtime files {paths} were not updated ({error}); they "
                                   "stay as they are and the update is tried again at the next start.",
        "data.web_plugins": "{product}: the plugins {names} that were added to the workbench's web profile belong to "
                            "the replaced runtime files and are no longer installed; add them again.",
        "data.refresh_deferred": "{product}: another start uses this data folder, so its workbench runtime files are "
                                 "updated at the next start.",
        "data.skill_retired": "{product}: the earlier official skill {name} was moved out of your skills folder to "
                              "{backup}; this version's official skill is used.",
        "data.skill_retire_failed": "{product}: the earlier official skill {name} could not be moved out of your "
                                    "skills folder ({error}); it stays and is used instead of this version's official "
                                    "skill.",
        "data.skill_retire_deferred": "{product}: another start uses this data folder, so the earlier official skill "
                                      "{name} stays in your skills folder until the next start; until then it is used "
                                      "instead of this version's official skill.",
        "data.skill_user_copy": "{product}: your own copy of the skill {names} ({paths}) is used instead of the "
                                "official one, and upgrades do not update it. Rename or remove it to use the official "
                                "skill.",
        "import.done": "{product}: imported {copied} files from {source} into {data}; {present} were already there.",
        "import.nothing": "{product}: everything in {source} is already in {data} ({present} files); nothing was "
                          "copied.",
        "import.conflicts": "{count} files differ from the ones already here and were kept as they are; the imported "
                            "copies are in {folder}: {paths}",
        "import.tree": "The workspace already holds a design tree with work in it, so the imported design tree "
                       "(workspace/.os-optics) was not used or merged; it is kept whole in {folder}.",
        "import.tree_unclean": "The design tree of the older OS Optics was not imported: its database was not closed "
                               "cleanly ({paths}). Start the older OS Optics once, stop it, then import again.",
        "import.tree_runtime_aside": "This workspace's Live history could not be put back beside the imported design "
                                     "tree; it is kept whole in {path}. Move that folder into {workspace} by hand.",
        "import.unclean": "{count} database files were not imported because they were not closed cleanly: {paths}. "
                          "Start the older OS Optics once, stop it, then import again.",
        "import.web_plugins": "The plugins {names} that were added to the older workbench's web profile were not "
                              "imported (the profile's runtime belongs to each version); add them again.",
        "import.old_defaults": "Unchanged defaults of the older OS Optics were not imported; this version's are kept: "
                               "{paths}",
        "import.not_moved": "{count} files could not be put in place and were kept in {folder} instead: {paths}",
        "import.retired": "The earlier official skill {names} was not imported: this version ships its own.",
        "import.links": "{count} links or junctions were not imported (links are never followed): {paths}. Copy what "
                        "they point to by hand if you need it.",
        "import.tree_linked": "The design tree of the older OS Optics (workspace/.os-optics) is a link, a junction or "
                              "not a folder, so it was not imported. Copy the folder it points to by hand if you need "
                              "it.",
        "import.profile_plugins": "The installed plugins (node_modules) of the profiles {names} were not imported; "
                                  "their plugin lists were. Install those plugins again in this version.",
        "import.workspaces": "The workspace list now names {workspace} instead of the older folder's workspace "
                             "({old}); duplicate entries merged: {merged}.",
        "import.sessions_moved": "{count} conversations were started in the older folder. They are kept with this "
                                 "workspace and are listed once the older folder is deleted or moved; they can be read "
                                 "but not continued. To continue that work, start a new conversation here: this "
                                 "workspace has the same files.",
        "import.workspaces_unknown": "The workspace list ({path}) has a format this version does not know, so its "
                                     "folder paths were not updated; choose the workspace again with Choose workspace.",
        "import.desktop": "The Models settings, the design mode and the default preset of the web workbench were "
                          "copied into the desktop app's settings ({profile}): {ids}.",
        "import.desktop_conflicts": "{count} desktop settings differ from the web workbench's and were kept as they "
                                    "are; the web workbench's are in {folder}: {ids}",
        "import.desktop_skipped": "Settings that only apply to the web workbench were not copied to the desktop app: "
                                  "{ids}",
        "import.desktop_unread": "The web workbench's settings file ({path}) could not be read entry by entry, so it "
                                 "was not copied into the desktop app; set the models again in the desktop app.",
        "import.report": "Report: {report}",
        "IMPORT_SOURCE.what": "the folder to import from is not an OS Optics folder or data folder.",
        "IMPORT_SOURCE.hint": "give the folder of the older OS Optics (the one with launch.sh, launch.command or "
                              "launch.cmd), its data folder, or the folder you used as OSO_DATA_DIR.",
        "IMPORT_SAME.what": "the folder to import from is this OS Optics' own data folder.",
        "IMPORT_SAME.hint": "give the folder of the older OS Optics, or its data folder, not this one.",
        "IMPORT_RUNNING.what": "OS Optics is running from one of the two data folders, so its files may be changing.",
        "IMPORT_RUNNING.hint": "stop every OS Optics (Ctrl+C in its window, or close the window), then import again. "
                               "If none is running, a crashed start may have left oso/run/data.lock in the data "
                               "folder: delete that file and import again.",
        "IMPORTING.what": "an import into this data folder (--import-data) is still running.",
        "IMPORTING.hint": "wait until the import has printed its summary, then start OS Optics again.",
        "IMPORT_FAILED.what": "the import stopped before it finished; the files already moved into place are complete, "
                              "the rest stayed in the import's staging folder.",
        "IMPORT_FAILED.hint": "fix the cause shown below (often a full disk or a file in use), then run the same "
                              "import again: it continues where it stopped.",
        "IMPORT_PATH_TOO_LONG.what": "a file to import would get a path of {length} characters, longer than Windows "
                                     "allows ({limit}); nothing was imported. Conversations are stored in folders "
                                     "named after their workspace's full path, so a long folder counts twice.",
        "IMPORT_PATH_TOO_LONG.hint": "turn on Windows long paths (see Troubleshooting: they do apply to the import), "
                                     "or move both OS Optics folders to shorter paths such as C:\\OSO\\old and "
                                     "C:\\OSO\\new, then import again. The file: {path}",
    },
    "zh-CN": {
        "step.checking": "正在检查本机环境（IPv4 回环地址 127.0.0.1）……",
        "step.data": "正在准备数据文件夹：{data}",
        "step.viewer": "正在启动 3D 查看器……",
        "step.workbench": "正在启动工作台（首次启动可能需要约一分钟）……",
        "step.port_busy": "工作台端口已被占用，正在换一个端口……",
        "step.browser": "正在浏览器中打开工作台……",
        "ready": "{product} {version}：工作台 {origin}/（{viewer}）；工作区 {workspace}",
        "ready.viewer_off": "3D 查看器已关闭",
        "ready.viewer": "3D 查看器 {url}",
        "ready.viewer_reused": "3D 查看器 {url}，沿用已在运行的实例",
        "already_running": "{product} 已经在从此文件夹运行。",
        "stop_hint": "按 Ctrl+C 停止 OS Optics。",
        "viewer_restart": "3D 查看器已停止，正在重新启动。",
        "open_printed": "请打开 {url}（完整的登录链接见 {product} 的 data/oso/run/launcher.json）。",
        "open_manual": "请在浏览器中打开此链接：{url}",
        "workspace_not_opened": "{product}：工作台未能自动打开工作区 {workspace}（{reason}）。OS Optics 仍在运行：请在工作台中"
                                "通过“选择工作区”选择该文件夹。",
        "error.headline": "{product} 无法启动：{what}",
        "error.try": "可以尝试：{hint}",
        "error.details": "技术细节 [{code}]：{message}",
        "error.logs": "日志：{logs}",
        "viewer_off.start": "{product}：本次会话的 3D 查看器已关闭，因为{reason}，{product} 无法保证查看器的连接信息不被"
                            "他人读取。",
        "viewer_off.move": "请把 {product} 文件夹（以及位于别处的工作区）移到只属于你的文件夹中（例如你的主文件夹），然后"
                           "重新启动 {product}。[{code}]",
        "viewer_off.bundle": "{start}其他用户还能修改 {product} 文件夹本身（{root}）及其运行的程序，这比 3D 查看器更重要。"
                             "为安全起见，{move}",
        "viewer_off.ok": "{start}其余功能均可正常使用。若要开启查看器，{move}",
        "reason.another_user": "上级文件夹 {folder} 属于其他用户",
        "reason.others_write": "上级文件夹 {folder} 可被其他用户修改",
        "IPV4_LOOPBACK_UNAVAILABLE.what": "本机无法使用 IPv4 回环地址 127.0.0.1，而工作台和 3D 查看器都需要它。",
        "IPV4_LOOPBACK_UNAVAILABLE.hint": "确认已启用 IPv4，且防火墙或安全软件没有拦截 127.0.0.1，然后重新启动 OS Optics。",
        "WINDOWS_PATH_TOO_LONG.what": "OS Optics 文件夹的路径对 Windows 来说太长：它有 {length} 个字符，而本版本最多允许 "
                                      "{limit} 个字符。",
        "WINDOWS_PATH_TOO_LONG.hint": "把 OS Optics 文件夹移到较短的路径（例如 C:\\OSO\\），然后从那里启动。如果 Windows "
                                      "的“全部解压缩”把它放进了另一个同名文件夹里，请把里面那个文件夹向上移一层。",
        "WINDOWS_EXTRACT_INCOMPLETE.what": "缺少 {missing} 个 OS Optics 文件：它们的路径超出了 Windows 允许的长度，解压时被"
                                           "漏掉了。",
        "WINDOWS_EXTRACT_INCOMPLETE.hint": "把压缩包重新解压到较短的文件夹，例如 C:\\OSO\\（本版本要求文件夹路径不超过 "
                                           "{limit} 个字符）。开启 Windows 长路径支持对 Windows 自带的“全部解压缩”无效。",
        "WINDOWS_DATA_PATH_TOO_LONG.what": "数据文件夹的路径对 Windows 来说太长：它有 {length} 个字符，而本版本最多允许 "
                                           "{limit} 个字符。",
        "WINDOWS_DATA_PATH_TOO_LONG.hint": "换一个较短的数据文件夹，例如 C:\\OSO-data\\，或请管理员开启 Windows 长路径支持"
                                           "（LongPathsEnabled）。",
        "DESKTOP_DATA_IN_INSTALL.what": "数据文件夹位于已安装的程序文件夹内，而更新或卸载会替换该文件夹。",
        "DESKTOP_DATA_IN_INSTALL.hint": "请选择程序文件夹之外的数据文件夹，或使用默认位置（你的用户应用数据文件夹）。",
        "STARTUP_TIMEOUT.what": "OS Optics 的某个组件没有在规定时间内完成启动。",
        "STARTUP_TIMEOUT.hint": "重新启动 OS Optics：首次启动、磁盘较慢或杀毒软件扫描都会让启动变慢。如果反复出现，请查看日志。",
        "WORKBENCH_PORT_BUSY.what": "尝试三次后仍未找到可供工作台使用的本地端口。",
        "WORKBENCH_PORT_BUSY.hint": "关闭不需要的程序或重启电脑，然后重新启动 OS Optics。",
        "WORKBENCH_FAILED.what": "工作台没有启动。",
        "WORKBENCH_FAILED.hint": "运行“{check} --check”校验安装文件，然后查看日志文件夹中的 workbench.log。把压缩包重新解压到"
                                 "一个新文件夹通常可以解决问题。",
        "WORKBENCH_ORIGIN.what": "工作台在一个意外的地址上响应。",
        "WORKBENCH_ORIGIN.hint": "重新启动 OS Optics；如果反复出现，请附上日志报告问题。",
        "TREE_STORE.what": "无法打开工作区的设计历史（其中的 .os-optics 文件夹）。",
        "TREE_STORE.hint": "确认工作区文件夹属于你且可写。来自更新版本 OS Optics 的工作区需要用该版本打开；也可以换一个工作区"
                           "（--workspace DIR）。",
        "VIEWER_INPUT.what": "无法准备 3D 查看器的初始设计。",
        "VIEWER.what": "3D 查看器没有启动，或未通过校验。",
        "VIEWER.hint": "重新启动 OS Optics。如果反复出现，请确认工作区文件夹属于你且可写，运行“{check} --check”，并查看日志"
                       "文件夹中的 viewer.log。",
        "EMBED.what": "3D 查看器无法建立它的私有本地连接。",
        "EMBED.hint": "确认防火墙或安全软件没有拦截 127.0.0.1，且工作区文件夹属于你，然后重新启动 OS Optics。",
        "OS_ERROR.what": "无法读取或写入某个文件或文件夹。",
        "OS_ERROR.hint": "确认 OS Optics 文件夹和工作区属于你、可写且磁盘未满，然后重新启动 OS Optics。",
        "MISSING_FILE.what": "缺少 OS Optics 需要的文件。",
        "MISSING_FILE.hint": "运行“{check} --check”列出缺失或被修改的文件，然后把完整的压缩包重新解压到一个新文件夹。",
        "UNKNOWN.what": "启动被一个意外问题中止。",
        "UNKNOWN.hint": "运行“{check} --check”校验安装文件，然后查看日志。",
        "data.refreshed": "{product}：数据文件夹中的工作台运行时文件已更新为本版本；被替换的旧文件（{paths}）保存在 {backup}。"
                          "确认本版本工作正常后可删除该文件夹。",
        "data.refresh_incomplete": "{product}：工作台运行时文件 {paths} 未能更新（{error}），保持原样；下次启动时会再次尝试更新。",
        "data.web_plugins": "{product}：你添加到工作台 web 配置的插件 {names} 属于被替换的运行时文件，现已不再安装；请重新添加。",
        "data.refresh_deferred": "{product}：另一个实例正在使用此数据文件夹，工作台运行时文件将在下次启动时更新。",
        "data.skill_retired": "{product}：旧版官方技能 {name} 已从你的技能文件夹移到 {backup}；现在使用本版本的官方技能。",
        "data.skill_retire_failed": "{product}：旧版官方技能 {name} 无法移出你的技能文件夹（{error}）；它保留在原处，并会代替"
                                    "本版本的官方技能被使用。",
        "data.skill_retire_deferred": "{product}：另一个实例正在使用此数据文件夹，旧版官方技能 {name} 暂时保留在你的技能文件夹中，"
                                      "下次启动时再移走；在此之前它会代替本版本的官方技能被使用。",
        "data.skill_user_copy": "{product}：正在使用你自己的技能副本 {names}（{paths}），而不是官方技能，升级不会更新它。"
                                "如需使用官方技能，请将其重命名或删除。",
        "import.done": "{product}：已从 {source} 导入 {copied} 个文件到 {data}；另有 {present} 个文件已经存在。",
        "import.nothing": "{product}：{source} 中的内容已全部存在于 {data}（{present} 个文件），未复制任何文件。",
        "import.conflicts": "有 {count} 个文件与现有文件不同，现有文件保持不变；导入的副本保存在 {folder}：{paths}",
        "import.tree": "工作区中已有包含工作内容的设计树，因此导入的设计树（workspace/.os-optics）未被使用或合并；它被完整保存在 "
                       "{folder}。",
        "import.tree_unclean": "旧版 OS Optics 的设计树未导入：其数据库未正常关闭（{paths}）。请启动一次旧版 OS Optics 并将其停止，"
                               "然后重新导入。",
        "import.tree_runtime_aside": "本工作区的 Live 历史未能放回到导入的设计树旁；它被完整保存在 {path}。请手动把该文件夹移到 "
                                     "{workspace} 中。",
        "import.unclean": "{count} 个数据库文件因未正常关闭而未导入：{paths}。请启动一次旧版 OS Optics 并将其停止，然后重新导入。",
        "import.web_plugins": "你添加到旧版工作台 web 配置的插件 {names} 未导入（该配置的运行时文件属于各个版本）；请重新添加。",
        "import.old_defaults": "旧版 OS Optics 未修改过的默认文件未导入，保留本版本的默认文件：{paths}",
        "import.not_moved": "有 {count} 个文件无法放到位，已改为保存在 {folder}：{paths}",
        "import.retired": "未导入旧版官方技能 {names}：本版本自带该技能。",
        "import.links": "有 {count} 个链接或联接点未导入（导入从不跟随链接）：{paths}。如需要，请手动复制它们指向的内容。",
        "import.tree_linked": "旧版 OS Optics 的设计树（workspace/.os-optics）是链接、联接点或不是文件夹，因此未导入。如需要，"
                              "请手动复制它指向的文件夹。",
        "import.profile_plugins": "配置 {names} 中已安装的插件（node_modules）未导入，但其插件列表已导入。请在本版本中重新安装"
                                  "这些插件。",
        "import.workspaces": "工作区列表现在指向 {workspace}，不再指向旧文件夹的工作区（{old}）；合并了 {merged} 个重复条目。",
        "import.sessions_moved": "有 {count} 个对话是在旧文件夹中开始的。它们归入本工作区，在旧文件夹被删除或移走后显示在列表中；"
                                 "这些对话可以查看，但不能继续。要继续那些工作，请在这里新建一个对话：本工作区中的文件是一样的。",
        "import.workspaces_unknown": "工作区列表（{path}）的格式本版本无法识别，因此其中的文件夹路径没有更新；请用“选择工作区”重新"
                                     "选择工作区。",
        "import.desktop": "网页工作台的模型设置、设计模式和默认预设已复制到桌面应用的设置（{profile}）：{ids}。",
        "import.desktop_conflicts": "有 {count} 项桌面应用设置与网页工作台的不同，已保持不变；网页工作台的设置保存在 {folder}：{ids}",
        "import.desktop_skipped": "仅适用于网页工作台的设置没有复制到桌面应用：{ids}",
        "import.desktop_unread": "无法逐项读取网页工作台的设置文件（{path}），因此没有复制到桌面应用；请在桌面应用中重新设置模型。",
        "import.report": "报告：{report}",
        "IMPORT_SOURCE.what": "要导入的文件夹不是 OS Optics 文件夹或数据文件夹。",
        "IMPORT_SOURCE.hint": "请指定旧版 OS Optics 的文件夹（含 launch.sh、launch.command 或 launch.cmd 的文件夹）、它的数据"
                              "文件夹，或你曾用作 OSO_DATA_DIR 的文件夹。",
        "IMPORT_SAME.what": "要导入的文件夹就是本 OS Optics 自己的数据文件夹。",
        "IMPORT_SAME.hint": "请指定旧版 OS Optics 的文件夹或它的数据文件夹，而不是本文件夹。",
        "IMPORT_RUNNING.what": "有 OS Optics 正在使用这两个数据文件夹之一，其中的文件可能正在变化。",
        "IMPORT_RUNNING.hint": "停止所有 OS Optics（在其窗口中按 Ctrl+C，或关闭窗口），然后重新导入。"
                               "如果没有正在运行的 OS Optics，可能是之前异常退出的启动在数据文件夹中留下了 oso/run/data.lock："
                               "删除该文件后重新导入。",
        "IMPORTING.what": "仍有导入（--import-data）正在向这个数据文件夹写入。",
        "IMPORTING.hint": "等导入打印出摘要后，再重新启动 OS Optics。",
        "IMPORT_FAILED.what": "导入在完成前中止；已移到位的文件是完整的，其余文件仍在本次导入的暂存文件夹中。",
        "IMPORT_FAILED.hint": "排除下面显示的原因（通常是磁盘已满或文件被占用），然后再次运行同样的导入：它会从中断处继续。",
        "IMPORT_PATH_TOO_LONG.what": "有文件导入后的路径将达到 {length} 个字符，超过 Windows 允许的长度（{limit}）；没有导入任何文件。"
                                     "对话保存在以其工作区完整路径命名的文件夹中，因此较长的文件夹路径会被计算两次。",
        "IMPORT_PATH_TOO_LONG.hint": "开启 Windows 长路径（见“故障排除”：它对导入有效），或把两个 OS Optics 文件夹都移到较短的路径，"
                                     "例如 C:\\OSO\\old 和 C:\\OSO\\new，然后重新导入。该文件：{path}",
    },
}


class _Values(dict):
    """Message values: a placeholder without a value is shown as it is, never an error."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def message(key: str, language: str | None = None, **values) -> str:
    """The message ``key`` in ``language`` (default: this start's), English when that language lacks it."""
    table = MESSAGES.get(language or current_language(), MESSAGES["en"])
    return table.get(key, MESSAGES["en"][key]).format_map(_Values(values))


def say(key: str, *, file=None, **values) -> None:
    print(message(key, **values), file=file or sys.stdout, flush=True)


def step(key: str, **values) -> None:
    """One startup progress line: printed just before the step it names runs."""
    print("-> " + message(key, **values), flush=True)


def error_texts(code: str) -> tuple[str, str]:
    """The message keys of a startup error: what went wrong and what to try."""
    code = str(code)
    table = MESSAGES["en"]
    if f"{code}.what" in table:
        what = f"{code}.what"
        hint = f"{code}.hint" if f"{code}.hint" in table else "VIEWER.hint"
        return what, hint
    if code.startswith("EMBED_"):
        return "EMBED.what", "EMBED.hint"
    if code.startswith("VIEW"):
        return "VIEWER.what", "VIEWER.hint"
    return "UNKNOWN.what", "UNKNOWN.hint"


def error_report(code: str, technical: str, details: str = "", logs: Path | None = None,
                 language: str | None = None, values: dict | None = None) -> str:
    """The text a failed start prints on stderr: what went wrong in plain words, what to try, then the technical
    detail (the error code and the original message) and the details, unchanged, on the lines after. ``values`` fill
    the plain-words placeholders ({length}, {limit}, ...)."""
    code = str(code)  # a Viewer error code comes from the Kit's JSON and need not be a string
    what, hint = error_texts(code)
    values = dict(values or {})
    values.setdefault("check", launcher_command())
    lines = [message("error.headline", language, product=PRODUCT, what=message(what, language, **values)),
             message("error.try", language, hint=message(hint, language, **values)),
             message("error.details", language, code=code, message=technical)]
    if logs is not None:
        lines.append(message("error.logs", language, logs=logs))
    if details:
        lines.append(details)
    return "\n".join(lines)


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
                      lan_hosts: list[str] = (), contract: dict | None = None, version: str = "",
                      bytecode: bool = False) -> dict[str, str]:
    """The environment of every OS Optics child process (Viewer, runtime, tools), from the caller's environment.

    The caller's proxy settings are kept for other destinations; loopback and the configured LAN model hosts are
    added to the bypass list. On Windows the environment is case-insensitive: one NO_PROXY entry is written.

    HOME (and USERPROFILE on Windows) stay the user's own: the workspace picker, ``~`` in the agent's paths and
    terminal, git and the user's fonts then reach the user's files. What OS Optics must not share with another
    installation is pointed into the data folder by name instead: the runtime's homes (DSH_HOME, DSH_AGENTS_HOME,
    which @deepseek-ai/dsh-home-paths reads before any ~/.dsh or ~/.agents), the plugin manager's npm/pnpm
    configuration, store, cache and state (npm_config_userconfig, XDG_*_HOME, and on Windows APPDATA and LOCALAPPDATA),
    temporary files, pip's and matplotlib's configuration, the catalog and the Kit's settings and skills.

    Other agents' settings that the runtime can read on request are pointed into the data folder too (FOREIGN_HOMES:
    the Connectors page's "import MCP servers" of dsh 0.3 reads Claude Code's and Codex's user configuration from
    CLAUDE_CONFIG_DIR and CODEX_HOME, else from the home folder), so it finds none of the user's.

    Python bytecode (``bytecode``: the bundle ships it precompiled, unchecked-hash .pyc, see bundled_bytecode): then
    nothing is written (PYTHONDONTWRITEBYTECODE). Without it, a data folder inside the program folder (the portable
    archive) lets Python cache bytecode in __pycache__ beside each module, within the measured depth of the bundle
    (a mirrored PYTHONPYCACHEPREFIX repeats the whole folder path and passes Windows MAX_PATH much sooner); a
    separate data folder (the desktop app, OSO_DATA_DIR) gets the cache there (PYTHONPYCACHEPREFIX=<data>/pyc), so the
    program folder, which may be read-only or signed, is never written. A cache file whose mirrored path would pass
    MAX_PATH is not written (Python skips it silently; that module is compiled at each start)."""
    contract = contract or DEFAULT_CONTRACT
    windows = os_name == "win32"
    env = dict(inherited)
    for name in list(env):
        upper = name.upper()
        if upper in SCRUBBED or name in contract.get("unset", ()) or upper in ("NO_PROXY", *KIT_SCRUBBED) or \
                upper.startswith(SCRUBBED_PREFIXES):
            del env[name]
    no_proxy = merge_no_proxy([inherited.get("NO_PROXY"), inherited.get("no_proxy")] if not windows else
                              [next((v for k, v in inherited.items() if k.upper() == "NO_PROXY"), None)], lan_hosts)
    env.update(contract.get("set", {}))
    env.update({
        "DSH_HOME": str(data / "dsh"),
        "DSH_AGENTS_HOME": str(data / "agents"),
        # the official skills, after the project's, the agent preset's and the user's (os-optics-agent#15)
        "DSH_BUNDLED_SKILL_DIR": str(root.joinpath(*OFFICIAL_SKILLS)),
        "TMPDIR": str(data / "tmp"),
        # the runtime's plugin manager (pnpm) keeps its store, cache and state under these: never the caller's
        "XDG_DATA_HOME": str(data / "xdg" / "data"),
        "XDG_CACHE_HOME": str(data / "xdg" / "cache"),
        "XDG_CONFIG_HOME": str(data / "xdg" / "config"),
        "XDG_STATE_HOME": str(data / "xdg" / "state"),
        "OPENSCI_CATALOG_DIR": str(data / "opensci" / "catalog"),
        "OPENSCI_CATALOG_CHECK_INTERVAL": "0",
        "PYTHONNOUSERSITE": "1",
        "PYTHONUTF8": "1",
        # pip reads no user or site configuration file (a user's pip.conf could require a virtualenv or an index)
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_NO_INDEX": "1",
        "PIP_FIND_LINKS": str(root / "wheels"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(data / "mpl"),
        "OS_OPTICS_PRODUCT": PRODUCT,
        "OS_OPTICS_ROOT": str(root),
        "OS_OPTICS_DATA": str(data),
        # the Kit's user-scope private skills: the runtime's user skill folder in the data folder (#12)
        "OS_OPTICS_USER_SKILLS": str(data.joinpath(*KIT_USER_SKILLS.split("/"))),
        # the user's design mode (Autonomous or User-Directed), shared by the workbench header and the Kit (#12)
        "OS_OPTICS_USER_SETTINGS": str(data.joinpath(*KIT_USER_SETTINGS.split("/"))),
        "NO_PROXY": no_proxy,
        # the plugin manager's (pnpm's) user configuration: never the user's own ~/.npmrc
        "npm_config_userconfig": str(data / "xdg" / "config" / "npmrc"),
    })
    for name, rel in FOREIGN_HOMES.items():
        env[name] = str(data.joinpath(*rel.split("/")))
    if bytecode:
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    elif not inside_folder(data, root):
        env["PYTHONPYCACHEPREFIX"] = str(data / PYCACHE_DIR)
    if version:
        env["OS_OPTICS_VERSION"] = version
    if windows:
        env["TEMP"] = env["TMP"] = str(data / "tmp")
        # npm and pnpm keep their global configuration, prefix, store and cache under APPDATA and LOCALAPPDATA: both
        # point into the data folder, keeping the existing spelling of each name (the environment is
        # case-insensitive). USERPROFILE stays the user's (see above); Windows' known-folder APIs read none of these.
        for name, sub in (("APPDATA", "appdata"), ("LOCALAPPDATA", "localappdata")):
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


def inside_folder(path: Path, folder: Path) -> bool:
    """Whether ``path`` is ``folder`` or lies below it (as written, compared case-insensitively on Windows)."""
    a, b = (os.path.normcase(os.path.abspath(str(p))) for p in (path, folder))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def own_bytecode(bundle: "Bundle") -> None:
    """The launcher process caches its own bytecode by child_environment's rule (``python -I`` ignores
    PYTHONPYCACHEPREFIX and PYTHONDONTWRITEBYTECODE): beside the modules only when the data folder is inside the
    program folder, else in the data folder; nothing with shipped unchecked-hash bytecode. The few modules imported
    before this (the standard library's, about 0.1 s to compile) are not written (sys.dont_write_bytecode at start)."""
    if bundle.bytecode:
        sys.dont_write_bytecode = True
        return
    if not inside_folder(bundle.data, bundle.root):
        sys.pycache_prefix = str(bundle.data / PYCACHE_DIR)
    sys.dont_write_bytecode = False


def split_path(value: str) -> list[str]:
    return [item for item in value.split(os.pathsep) if item]


def overlay_files(composition: Path, contract: dict, *, profile: str, lan_only: bool) -> list[Path]:
    """The --patch overlays in the harness contract's order, then the OS Optics identity overlay (GUI profiles). The
    desktop profile is a GUI profile that also takes the contract's ``desktop`` group when it has one (a group missing
    from ``overlayOrder`` comes after the listed ones)."""
    gui = profile != "headless"
    groups = ["common"] + (["gui"] if gui else []) + (["desktop"] if profile == DESKTOP_PROFILE else [])
    if lan_only:
        groups += ["lanOnly"] + (["lanOnlyGui"] if gui else [])
    order = list(contract.get("overlayOrder", []))
    order += [group for group in groups if group not in order]
    files = [composition / name for group in order if group in groups
             for name in contract.get("overlays", {}).get(group, [])]
    if profile != "headless":
        files.append(composition / IDENTITY_PATCH)
    return files


def windows_root_limit(max_relative: int | None) -> int:
    """The longest bundle folder path whose deepest file (``max_relative`` characters below it, as the build measured
    it; UNMEASURED_MAX_RELATIVE when it did not) stays within Windows MAX_PATH."""
    depth = UNMEASURED_MAX_RELATIVE if max_relative is None else int(max_relative)
    return WINDOWS_MAX_PATH - 1 - depth


def windows_root_problem(root: Path, long_paths_enabled: bool, max_relative: int | None = None,
                         shipped=None) -> "LaunchError | None":
    """Whether the bundle folder ``root`` is too long for Windows: None when it fits, else the error to show.

    The limit comes from the bundle's measured depth (windows_root_limit). LongPathsEnabled lets the bundled Python and
    Node read deeper paths, but Windows Explorer's Extract All (and cmd.exe) never use long paths: with it turned on,
    a longer folder works only when every file the extraction had to write past MAX_PATH is there. ``shipped()``
    lists the bundle's files (relative POSIX paths, from SHA256SUMS); a missing one is WINDOWS_EXTRACT_INCOMPLETE."""
    limit = windows_root_limit(max_relative)
    length = len(str(root))
    if length <= limit:
        return None
    depth = WINDOWS_MAX_PATH - 1 - limit
    values = {"length": length, "limit": limit}
    if not long_paths_enabled:
        return LaunchError("WINDOWS_PATH_TOO_LONG",
                           f"the OS Optics folder path is {length} characters long; its deepest file lies {depth} "
                           f"characters below it, so the folder path may have at most {limit} characters within "
                           f"Windows MAX_PATH ({WINDOWS_MAX_PATH} characters); Windows long paths are off",
                           values=values)
    deep = [rel for rel in (shipped() if shipped else []) if length + 1 + len(rel) > WINDOWS_MAX_PATH]
    missing = [rel for rel in deep if not (root / rel).exists()]
    if missing:
        return LaunchError("WINDOWS_EXTRACT_INCOMPLETE",
                           f"{len(missing)} of the {len(deep)} files whose path passes Windows MAX_PATH "
                           f"({WINDOWS_MAX_PATH} characters) under {root} ({length} characters) are missing, as an "
                           f"extraction without long-path support leaves them: {', '.join(missing[:3])}",
                           values=values | {"missing": len(missing)})
    return None


def shipped_files(root: Path) -> list[str]:
    """The files a bundle shipped, relative POSIX paths, from its SHA256SUMS (empty without one)."""
    try:
        text = (root / "SHA256SUMS").read_text(encoding="utf-8")
    except OSError:
        return []
    return [line.partition("  ")[2] for line in text.splitlines() if "  " in line]


def bundle_measurements(root: Path) -> dict:
    """What the build measured (build-info.json ``computed``): ``max_relative_path`` (deepest path below the bundle
    folder) and, when recorded, ``max_data_relative_path`` (deepest below its data/); {} for a bundle without them."""
    info = read_json(root / "build-info.json")
    computed = info.get("computed") if isinstance(info.get("computed"), dict) else {}
    found = {}
    for key in ("max_relative_path", "max_data_relative_path"):
        value = computed.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            found[key] = value
    return found


def bundled_bytecode(root: Path) -> bool:
    """Whether the bundle ships its Python bytecode precompiled in unchecked-hash mode (PEP 552: valid whatever the
    files' times after an extraction): the bundled standard library's ``os`` module and the Kit's package both have
    such a .pyc beside them. Then nothing needs writing beside the program files (child_environment)."""
    python = root / "runtime" / "python"
    groups = ([python / "Lib", python / "Lib" / "site-packages" / "os_optics_kit"],
              [*python.glob("lib/python3*")] + [*python.glob("lib/python3*/site-packages/os_optics_kit")])
    for folders in groups:
        stdlib = [f for f in folders if f.name != "os_optics_kit"]
        kit = [f for f in folders if f.name == "os_optics_kit"]
        if stdlib and kit and _unchecked_hash(stdlib, "os") and _unchecked_hash(kit, "__init__"):
            return True
    return False


def _unchecked_hash(folders: list[Path], module: str) -> bool:
    for folder in folders:
        for pyc in sorted((folder / "__pycache__").glob(f"{module}.*.pyc")):
            with contextlib.suppress(OSError):
                with open(pyc, "rb") as handle:
                    head = handle.read(8)
                if len(head) == 8 and int.from_bytes(head[4:8], "little") == 0b01:  # hash-based, unchecked
                    return True
    return False


def redact_token(text: str) -> str:
    return re.sub(r"([?&]token=)[^\s&]+", r"\1<redacted>", text)


# ------------------------------------------------------------------------------------------------- data ownership

#: Windows reparse points that redirect to another path (symbolic links, junctions and mount points); others, such as
#: OneDrive Files-On-Demand placeholders or deduplicated files, are ordinary files and folders.
LINK_REPARSE_TAGS = (getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
                     getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003))

def windows_data_limit(max_data_relative: int | None, max_relative: int | None = None) -> int:
    """The longest separate data folder path (OSO_DATA_DIR, the desktop data folder) whose deepest seeded file
    (``max_data_relative`` characters below it), once backed up or staged (DATA_PATH_EXTRA), stays within MAX_PATH.
    Without the data measurement, the bundle's deepest path less ``data/`` bounds it."""
    if max_data_relative is None:
        depth = UNMEASURED_MAX_RELATIVE if max_relative is None else int(max_relative)
        max_data_relative = depth - len("data/")
    return WINDOWS_MAX_PATH - 1 - DATA_PATH_EXTRA - int(max_data_relative)


def windows_data_problem(data: Path, root: Path, long_paths_enabled: bool, max_data_relative: int | None = None,
                         max_relative: int | None = None) -> "LaunchError | None":
    """A separate data folder longer than windows_data_limit: refused like a long bundle root, because its seeded
    files, backups and import folders would pass MAX_PATH. Long paths make it acceptable: only the long-path-aware
    bundled programs write there (no extraction)."""
    if long_paths_enabled or Path(data) == Path(root) / "data":
        return None
    limit = windows_data_limit(max_data_relative, max_relative)
    if len(str(data)) <= limit:
        return None
    return LaunchError("WINDOWS_DATA_PATH_TOO_LONG",
                       f"the data folder path is {len(str(data))} characters long; keep it at most {limit} (for "
                       f"example C:\\OSO-data) or enable Windows long paths (LongPathsEnabled)",
                       values={"length": len(str(data)), "limit": limit})


def data_relative_depth(root: Path) -> int | None:
    """The deepest path below the bundle's data/ folder: build-info's max_data_relative_path, else its SHA256SUMS."""
    measured = bundle_measurements(root).get("max_data_relative_path")
    if measured is not None:
        return measured
    lengths = [len(rel) - len("data/") for rel in shipped_files(root) if rel.startswith("data/")]
    return max(lengths) if lengths else None


def is_link(path: Path | str) -> bool:
    """A symbolic link, or a Windows junction or mount point (os.path.islink() misses those); not any other reparse
    point (a OneDrive Files-On-Demand or deduplicated folder is a folder). The same test as tools/oso_bundle.py."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        return False
    tag = getattr(st, "st_reparse_tag", None)
    if tag is None:  # a Python that cannot tell the kind: a directory reparse point is not followed
        return stat.S_ISDIR(st.st_mode)
    return tag in LINK_REPARSE_TAGS


def is_managed(rel: str) -> bool:
    """Whether ``rel`` (a POSIX path relative to the data folder) is a product-managed path or lies inside one."""
    for managed in MANAGED_PATHS:
        if managed.endswith("/") and (rel == managed[:-1] or rel.startswith(managed)):
            return True
        if rel == managed:
            return True
    return False


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sqlite_sidecar(path: Path) -> bool:
    """Whether ``path`` is a SQLite sidecar file (<database>-wal, -shm or -journal beside its database)."""
    name = path.name
    for suffix in SQLITE_SIDECARS:
        if name.endswith(suffix) and len(name) > len(suffix):
            base = path.with_name(name[:-len(suffix)])
            return base.is_file() and not is_link(base)
    return False


def unclean_database(path: Path) -> list[Path]:
    """The sidecars of the database ``path`` that still hold data (a write-ahead log or a rollback journal that is not
    empty): the database was not closed cleanly and is not complete without them."""
    found = []
    for suffix in SQLITE_DATA_SIDECARS:
        side = path.with_name(path.name + suffix)
        with contextlib.suppress(OSError):
            if side.is_file() and side.stat().st_size > 0:
                found.append(side)
    return found


def tree_listing(root: Path, skip=None) -> list[tuple[str, str]]:
    """(relative POSIX path, sha256 or 'link:<target>') of every file and link under ``root``, sorted, never
    following a link (or junction); the same listing as tools/oso_bundle.py, which pins the official skill by its
    digest (versions.lock.json). ``skip(rel, path)`` leaves out a file or folder and everything below it."""
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        dirnames.sort()
        links = [d for d in dirnames if is_link(base / d)]
        dirnames[:] = [d for d in dirnames if d not in links
                       and not (skip and skip((base / d).relative_to(root).as_posix(), base / d))]
        for name in filenames + links:
            path = base / name
            rel = path.relative_to(root).as_posix()
            if skip and skip(rel, path):
                continue
            if is_link(path):
                try:
                    target = os.readlink(path)
                except OSError:
                    target = "?"
                # Windows reports some link targets with the \\?\ prefix: list the plain path either way
                if target.startswith("\\\\?\\"):
                    target = target[4:]
                entries.append((rel, f"link:{target}"))
            else:
                entries.append((rel, file_sha256(path)))
    return sorted(entries)


def tree_digest(root: Path) -> str:
    """SHA-256 of the lines '<sha256>  <relative path>' of a folder's files, sorted by path (skill.history_sha256)."""
    text = "".join(f"{digest}  {rel}\n" for rel, digest in tree_listing(root))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _store_skip(rel: str, path: Path) -> bool:
    return rel.split("/", 1)[0] in TREE_STORE_RUNTIME or sqlite_sidecar(path)


def store_listing(store: Path) -> list[tuple[str, str]]:
    """The content of a workspace's OS Optics folder: tree_listing without its runtime folder and SQLite sidecars."""
    if not store.is_dir() or is_link(store):
        return []
    return tree_listing(store, _store_skip)


def store_unclean(store: Path) -> list[Path]:
    """The data-holding sidecars of the databases in a workspace's OS Optics folder (see unclean_database)."""
    return [side for rel, _ in store_listing(store) for side in unclean_database(store / rel)]


def store_digest(store: Path) -> str:
    text = "".join(f"{digest}  {rel}\n" for rel, digest in store_listing(store))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


#: A database file of a design-tree store, by its first bytes.
SQLITE_MAGIC = b"SQLite format 3\x00"


def empty_database(path: Path) -> bool:
    """Whether ``path`` is a SQLite database that holds no design node, read without the Kit and without writing:
    its ``nodes`` table (any case) has no row, or, when it has none, no table of it has a row. Anything that cannot
    be read so (another format, an error) counts as holding work."""
    try:
        with open(path, "rb") as handle:
            if handle.read(len(SQLITE_MAGIC)) != SQLITE_MAGIC:
                return False
        import sqlite3  # noqa: PLC0415
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except (OSError, ImportError, ValueError):
        return False
    try:
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                                       "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")]
        nodes = [t for t in tables if t.lower() == "nodes"]

        def rows(table: str) -> bool:
            quoted = '"' + table.replace('"', '""') + '"'
            return connection.execute(f"SELECT EXISTS (SELECT 1 FROM {quoted})").fetchone()[0] == 1

        return not any(rows(t) for t in (nodes or tables))
    except Exception:  # noqa: BLE001 - sqlite3.Error and anything else: not known to be empty
        return False
    finally:
        connection.close()


def tree_store_state(store: Path, created_digest: str | None = None) -> str:
    """'missing', 'fresh' or 'used': a workspace's OS Optics folder is fresh when it holds nothing but the design-tree
    store's VERSION file, or exactly what it held when the launcher created it (``created_digest``), or nothing but
    VERSION and SQLite databases without a design node (empty_database: the Kit may write to its database when the
    Viewer first opens it, which changes the digest without adding work), and no database in it holds unwritten data;
    anything else in it (nodes, events, project skills) is the user's work."""
    if not (store.exists() or is_link(store)):
        return "missing"
    if is_link(store) or not store.is_dir():
        return "used"
    listing = store_listing(store)
    if not listing:
        return "missing"
    if store_unclean(store):
        return "used"
    if {rel for rel, _ in listing} <= {"VERSION"}:
        return "fresh"
    if created_digest and store_digest(store) == created_digest:
        return "fresh"
    others = [rel for rel, digest in listing if rel != "VERSION"]
    if all(not digest.startswith("link:") for _, digest in listing) and all(empty_database(store / rel)
                                                                            for rel in others):
        return "fresh"
    return "used"


def copy_store(src: Path, dest: Path) -> None:
    """Copy a workspace's OS Optics folder without its runtime folder and SQLite sidecars."""
    dest.mkdir(parents=True, exist_ok=True)
    for rel, _digest in store_listing(src):
        copy_any(src / rel, dest / rel)


def same_content(a: Path, b: Path) -> bool:
    """Whether two files, two folders or two symbolic links hold the same content."""
    if is_link(a) or is_link(b):
        try:
            return is_link(a) and is_link(b) and os.readlink(a) == os.readlink(b)
        except OSError:
            return False
    if a.is_file() and b.is_file():
        return a.stat().st_size == b.stat().st_size and filecmp.cmp(a, b, shallow=False)
    if a.is_dir() and b.is_dir():
        return tree_listing(a) == tree_listing(b)
    return False


def time_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def new_numbered_folder(parent: Path) -> Path:
    """A new, empty folder ``parent/<n>`` with the next free number: a short name, for Windows' MAX_PATH."""
    parent.mkdir(parents=True, exist_ok=True)
    numbers = [int(p.name) for p in parent.iterdir() if p.name.isdigit()]
    number = max(numbers, default=0) + 1
    while True:
        try:
            (parent / str(number)).mkdir()
            return parent / str(number)
        except FileExistsError:
            number += 1


def remove_any(path: Path) -> None:
    if is_link(path):
        try:
            path.unlink()
        except (IsADirectoryError, PermissionError):
            os.rmdir(path)  # a Windows junction or directory link
    elif path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def copy_any(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir() and not is_link(src):
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest, follow_symlinks=False)


def move_aside(path: Path, dest: Path) -> Path:
    """Move ``path`` to ``dest``, or to ``dest.2``, ``dest.3``... when that is taken; returns where it went. Only a
    rename (backups and staging live inside the data folder, on its volume), never a copy and delete, so a file or
    folder is either moved whole or left where it was: an OSError means nothing moved."""
    candidate, number = dest, 1
    while candidate.exists() or is_link(candidate):
        number += 1
        candidate = dest.with_name(f"{dest.name}.{number}")
    candidate.parent.mkdir(parents=True, exist_ok=True)
    os.rename(path, candidate)
    return candidate


def read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def frontmatter_name(skill_file: Path) -> str | None:
    """The ``name`` of a skill file's YAML frontmatter (the name DSH loads it by), read without a YAML parser: the
    first ``name:`` line between the opening and closing ``---``. None when there is none."""
    try:
        with open(skill_file, encoding="utf-8", errors="replace") as handle:
            if handle.readline().strip() != "---":
                return None
            for _ in range(200):
                line = handle.readline()
                if not line or line.strip() == "---":
                    return None
                match = re.match(r"name\s*:\s*(.+?)\s*$", line)
                if match:
                    value = match.group(1)
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                        value = value[1:-1]
                    return value.strip() or None
    except OSError:
        return None
    return None


def skill_name(path: Path) -> str:
    """The name DSH loads a skill folder or a flat skill file by (see skill_folders)."""
    if path.is_dir():
        return frontmatter_name(path / "SKILL.md") or path.name
    return frontmatter_name(path) or (path.name[:-3] if path.name.endswith(".md") else path.name)


def skill_folders(folder: Path) -> dict[str, Path]:
    """The skills in a skills folder as DSH finds them: {name: path} of its sub-folders holding a SKILL.md and its
    flat ``<name>.md`` files, links to either included. The name is the frontmatter's ``name`` (what DSH uses), else
    the folder name or the file stem; the first entry in name order wins, as in DSH."""
    if not folder.is_dir():
        return {}
    skills: dict[str, Path] = {}
    for child in sorted(folder.iterdir(), key=lambda p: p.name):
        if child.is_dir() and (child / "SKILL.md").is_file() or child.is_file() and child.name.endswith(".md"):
            skills.setdefault(skill_name(child), child)
    return skills


def profile_plugins(package_json: Path) -> set[str]:
    """The plugins of a DSH profile: the dependencies of its package.json and the bundles it registers."""
    doc = read_json(package_json)
    names = set(doc.get("dependencies") or {}) if isinstance(doc.get("dependencies"), dict) else set()
    bundles = (doc.get("dsh") or {}).get("profile", {}).get("bundles") if isinstance(doc.get("dsh"), dict) else None
    if isinstance(bundles, list):
        names |= {b for b in bundles if isinstance(b, str)}
    return names


def lock_skill_digests(lock: dict) -> set[str]:
    """The official skill digests a versions.lock.json names: every released one (skill.released_history_sha256) and
    the pinned one (skill.history_sha256)."""
    skill = lock.get("skill") if isinstance(lock.get("skill"), dict) else {}
    released = skill.get("released_history_sha256")
    digests = {d for d in released if isinstance(d, str) and d} if isinstance(released, list) else set()
    if isinstance(skill.get("history_sha256"), str) and skill["history_sha256"]:
        digests.add(skill["history_sha256"])
    return digests


def prune_up(folder: Path, top: Path) -> None:
    """Remove ``folder`` and then each of its parents up to ``top`` (included) while they are empty: the folders a
    move created above an item that did not move. Nothing below ``folder`` is looked at, so what was moved stays an
    exact copy (empty folders included)."""
    folder, top = Path(folder), Path(top)
    if folder != top and top not in folder.parents:
        return
    while True:
        if is_link(folder) or not folder.is_dir():
            return
        try:
            os.rmdir(folder)  # only an empty folder
        except OSError:
            return
        if folder == top:
            return
        folder = folder.parent


def workspace_key(workspace: Path) -> str:
    return os.path.normcase(os.path.realpath(workspace))


def data_in_use(data: Path) -> bool:
    """Whether an OS Optics start runs from the data folder: a workbench start (oso/run/launcher.json) or a headless
    run (oso/run/headless-<pid>.json whose process is alive)."""
    run = data / "oso" / "run"
    if running_instance(run / "launcher.json") is not None:
        return True
    for record in run.glob(HEADLESS_RECORD.format(pid="*")) if run.is_dir() else ():
        try:
            pid = int(read_json(record).get("pid", 0))
            age = time.time() - record.stat().st_mtime
        except (TypeError, ValueError, OSError):
            continue
        if pid != os.getpid() and age < HEADLESS_STALE_S and _alive(pid):  # an old record: its PID may be reused
            return True
    return False


def _keep_touching(path: Path, stop: threading.Event, every: float = HEADLESS_HEARTBEAT_S) -> threading.Thread:
    """Touch ``path`` every ``every`` seconds until ``stop`` is set (the heartbeat of a headless record)."""
    def beat() -> None:
        while not stop.wait(every):
            with contextlib.suppress(OSError):
                os.utime(path)
    thread = threading.Thread(target=beat, name="oso-heartbeat", daemon=True)
    thread.start()
    return thread


#: The data locks this process holds: {lock path: how many DataLock objects hold it}.
_HELD_LOCKS: dict[str, int] = {}


class DataLock:
    """The exclusive lock of a data folder (oso/run/data.lock, DATA_LOCK): created with O_EXCL, holding the owner's
    process ID and the time. Re-entrant within this process, so prepare_data() inside a start or an import that
    already holds it goes ahead. ``acquire()`` never waits: it says whether this process now holds the lock. A lock
    left by a process that is gone, or older than DATA_LOCK_STALE_S, is removed first."""

    def __init__(self, data: Path, kind: str = "start") -> None:
        self.path = Path(data) / "oso" / "run" / DATA_LOCK
        self.key = os.path.normcase(os.path.abspath(self.path))
        self.kind = kind
        self.holding = False

    def held_by_import(self) -> bool:
        """Whether another live process holds this lock for an import (a start must not run beside one)."""
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            pid = int(doc.get("pid", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return False
        return doc.get("kind") == "import" and pid > 0 and pid != os.getpid() and _alive(pid)

    def acquire(self) -> bool:
        if self.holding:
            return True
        if _HELD_LOCKS.get(self.key):
            _HELD_LOCKS[self.key] += 1
            self.holding = True
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _attempt in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                if not self._remove_stale():
                    return False
                continue
            except OSError:
                return False
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "created": time.time(), "kind": self.kind}, handle)
            _HELD_LOCKS[self.key] = 1
            self.holding = True
            return True
        return False

    def release(self) -> None:
        if not self.holding:
            return
        self.holding = False
        _HELD_LOCKS[self.key] -= 1
        if _HELD_LOCKS[self.key] <= 0:
            del _HELD_LOCKS[self.key]
            with contextlib.suppress(OSError):
                self.path.unlink()

    def _remove_stale(self) -> bool:
        """Remove the lock when it is stale (see the class); whether it was."""
        try:
            text = self.path.read_text(encoding="utf-8")
            age = time.time() - self.path.stat().st_mtime
        except FileNotFoundError:
            return True  # released meanwhile
        except OSError:
            return False
        try:
            doc = json.loads(text)
            pid = int(doc.get("pid", 0)) if isinstance(doc, dict) else 0
        except (ValueError, TypeError):
            pid = 0
        stale = age > DATA_LOCK_STALE_S if pid > 0 and pid != os.getpid() and _alive(pid) else \
            pid > 0 or age > DATA_LOCK_UNNAMED_STALE_S
        if not stale:
            return False
        try:  # only the lock that was read: another process may have replaced a stale lock meanwhile
            if self.path.read_text(encoding="utf-8") != text:
                return False
            self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            return False
        return True

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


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
        self._bytecode: bool | None = None

    @property
    def bytecode(self) -> bool:
        """Whether the bundle ships precompiled unchecked-hash bytecode (bundled_bytecode), asked once."""
        if self._bytecode is None:
            self._bytecode = bundled_bytecode(self.root)
        return self._bytecode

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
                                 lan_hosts=self.lan_hosts(environ), contract=self.contract, version=self.version,
                                 bytecode=self.bytecode)

    @property
    def official_skills_dir(self) -> Path:
        return self.root.joinpath(*OFFICIAL_SKILLS)

    def official_skills(self) -> dict[str, Path]:
        return skill_folders(self.official_skills_dir)

    def known_official_digests(self, *extra_records: dict) -> set[str]:
        """Digests of official skill folders that OS Optics shipped: this version's, every released one the lock
        lists (skill.released_history_sha256, and the pinned skill.history_sha256), and the ones the data folder's
        managed.json (or another record given) has seen."""
        digests = {tree_digest(path) for path in self.official_skills().values() if path.is_dir()}
        digests |= lock_skill_digests(self.lock)
        for record in (read_json(self.data / MANAGED_RECORD), *extra_records):
            digests.update(d for d in record.get("official_skill_digests", []) if isinstance(d, str))
        return digests

    def prepare_data(self) -> dict:
        """Create the private folders; a separate data folder (OSO_DATA_DIR) gets the bundle's seed files it lacks
        and the product-managed ones of this version (refresh_managed); retire an unchanged legacy official skill.
        Returns what the start should tell the user (announce_data)."""
        for sub in PRIVATE_DIRS:
            (self.data / sub).mkdir(parents=True, exist_ok=True)
        report: dict = {"refreshed": None, "deferred": False, "moved": [], "dropped_plugins": [],
                        "refresh_failed": [], "retired": [], "retire_failed": [], "retire_deferred": [],
                        "user_copies": []}
        with DataLock(self.data) as locked:  # held already by a start or an import that runs this
            in_use: list[bool] = []

            def busy() -> bool:  # asked once: another start holds the lock or runs from the data folder
                if not in_use:
                    in_use.append(not locked or data_in_use(self.data))
                return in_use[0]

            seed = self.root / "data"
            if self.data.resolve() != seed.resolve() and seed.is_dir():
                self._copy_missing(seed)
                report.update(self.refresh_managed(busy))
            retirable = self.retirable_legacy_skills()
            if retirable and busy():
                report["retire_deferred"] = [{"name": name, "path": path} for name, path in retirable]
            elif retirable:
                report["retired"], report["retire_failed"] = self.retire_legacy_skills()
            waiting = {item["path"] for item in report["retire_deferred"]}
            report["user_copies"] = [path for path in self.user_skill_copies() if path not in waiting]
            self._remember_official_skills()
            with contextlib.suppress(OSError):
                self.remember_workspace_location()
        return report

    def workspace_locations(self) -> list[str]:
        """The folders this data folder's own workspace has had, newest first (WORKSPACE_LOCATIONS)."""
        return workspace_locations(self.data)

    def remember_workspace_location(self) -> None:
        """Record where this data folder's own workspace is now (when it exists), so that a later --import-data from
        this folder, after it was moved, recognises the earlier places in the runtime's workspace list."""
        workspace = self.data / "workspace"
        if not workspace.is_dir():
            return
        here = os.path.realpath(workspace)
        known = self.workspace_locations()
        if known[:1] == [here]:
            return
        kept = [here] + [p for p in known if os.path.normcase(p) != os.path.normcase(here)]
        write_private(self.data / WORKSPACE_LOCATIONS, {"schema": "os-optics-agent.workspace-locations",
                                                        "schema_version": 1,
                                                        "locations": kept[:WORKSPACE_LOCATIONS_KEPT]})

    def _copy_missing(self, seed: Path) -> None:
        """The user-owned seed files the data folder lacks (existing files are the user's and stay as they are).

        The seed is what the bundle shipped under data/ (its SHA256SUMS), not whatever that folder holds now: a
        portable folder that was used before keeps the user's sessions, credentials and import reports in its own
        data/, and a separate data folder (OSO_DATA_DIR, the desktop app's) must neither receive copies of them nor
        get back at every start what the user deleted there. Without SHA256SUMS (a source tree) the folder is the
        seed."""
        shipped = shipped_files(self.root) if (self.root / "SHA256SUMS").is_file() else None
        if shipped is not None:
            for rel in (r[len("data/"):] for r in shipped if r.startswith("data/")):
                source, dest = seed / rel, self.data / rel
                if is_managed(rel) or not (source.is_file() or is_link(source)) or dest.exists() or is_link(dest):
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest, follow_symlinks=False)
            return
        for dirpath, dirnames, filenames in os.walk(seed):
            base = Path(dirpath)
            rel_base = base.relative_to(seed).as_posix()
            prefix = "" if rel_base == "." else rel_base + "/"
            dirnames[:] = [d for d in dirnames if not is_managed(prefix + d)]
            (self.data / base.relative_to(seed)).mkdir(parents=True, exist_ok=True)
            for name in filenames:
                dest = self.data / base.relative_to(seed) / name
                if not is_managed(prefix + name) and not (dest.exists() or is_link(dest)):
                    shutil.copy2(base / name, dest, follow_symlinks=False)

    def managed_fingerprint(self) -> str:
        """A digest of the bundle's product-managed seed files: their lines in SHA256SUMS, else (a source checkout)
        the files themselves."""
        lines: list[str] = []
        sums = self.root / "SHA256SUMS"
        if sums.is_file():
            for line in sums.read_text(encoding="utf-8").splitlines():
                digest, _, rel = line.partition("  ")
                if rel.startswith("data/") and is_managed(rel[len("data/"):]):
                    lines.append(f"{digest}  {rel[len('data/'):]}")
        if not lines:
            seed = self.root / "data"
            for managed in MANAGED_PATHS:
                path = seed / managed.rstrip("/")
                if path.is_dir():
                    lines += [f"{digest}  {managed}{rel}" for rel, digest in tree_listing(path)]
                elif path.is_file():
                    lines.append(f"{file_sha256(path)}  {managed}")
        return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()

    def refresh_managed(self, busy=None) -> dict:
        """Replace the product-managed paths (MANAGED_PATHS) of a separate data folder with this bundle's seed when
        the version or the seed's fingerprint differs from oso/managed.json, or a managed path the seed has is
        missing. Every new copy is staged first, beside its path (<name>.new-oso: one volume; DATA_PATH_EXTRA keeps it
        within Windows' MAX_PATH); when staging fails nothing changes, the start goes on and the refresh stays due.
        Then each path in MANAGED_SWAP_ORDER (node_modules first) is moved (renamed) to oso/backup/<n>/, never
        deleted, and its staged copy renamed into place. A path that cannot be moved aside stays as it is, and so do
        the paths after it, so a new package.json or lockfile never meets an older node_modules; the refresh then stays
        pending. The record names the refresh while it runs, so an interrupted refresh resumes with the same backup
        folder: a path already identical to the seed is skipped. Nothing changes while another start uses the data
        folder (``busy()``, by default data_in_use)."""
        record_file = self.data / MANAGED_RECORD
        record = read_json(record_file)
        fingerprint = self.managed_fingerprint()
        pending = record.get("pending") if isinstance(record.get("pending"), dict) else None
        seed = self.root / "data"
        missing = [m for m in MANAGED_PATHS if (seed / m.rstrip("/")).exists()
                   and not ((self.data / m.rstrip("/")).exists() or is_link(self.data / m.rstrip("/")))]
        if pending is None and not missing and record.get("version") == self.version \
                and record.get("fingerprint") == fingerprint:
            return {}
        if (busy or (lambda: data_in_use(self.data)))():
            return {"deferred": True}
        todo: list[tuple[str, bool, bool]] = []
        for managed in MANAGED_SWAP_ORDER:
            rel = managed.rstrip("/")
            src, dest = seed / rel, self.data / rel
            src_there, dest_there = src.exists(), dest.exists() or is_link(dest)
            if not src_there and not dest_there or src_there and dest_there and same_content(src, dest):
                continue
            todo.append((rel, src_there, dest_there))
        staged: dict[str, Path] = {}

        def drop_staged() -> None:
            for path in staged.values():
                with contextlib.suppress(OSError):
                    remove_any(path)

        try:  # stage every new copy before anything is moved
            for rel, src_there, _dest_there in todo:
                if src_there:
                    dest = self.data / rel
                    staged[rel] = dest.with_name(dest.name + STAGED_SUFFIX)
                    remove_any(staged[rel])
                    copy_any(seed / rel, staged[rel])
        except OSError as exc:  # a full disk, a file in use: the runtime stays whole, the refresh stays due
            drop_staged()
            return {"refresh_failed": [rel for rel, _, _ in todo], "refresh_error": f"{type(exc).__name__}: {exc}"}
        name = str((pending or {}).get("backup") or "")
        if name.isdigit():
            backup = self.data / BACKUP_DIR / name
            backup.mkdir(parents=True, exist_ok=True)
        else:
            backup = new_numbered_folder(self.data / BACKUP_DIR)
        record["pending"] = {"backup": backup.name, "version": self.version, "fingerprint": fingerprint}
        write_private(record_file, record)
        web_package = self.data / "dsh" / "profiles" / "web" / "package.json"
        old_plugins = profile_plugins(web_package)
        moved: list[str] = []
        failed: list[str] = []
        error = ""
        for index, (rel, src_there, dest_there) in enumerate(todo):
            dest = self.data / rel
            aside = None
            try:
                if dest_there:
                    aside = move_aside(dest, backup / rel)
                if src_there:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(staged[rel], dest)
            except OSError as exc:  # a file in use: this path and the ones after it stay as they are
                if aside is not None:
                    os.rename(aside, dest)  # the old copy back; if even that fails, the start cannot go on
                failed = [r for r, _, _ in todo[index:]]
                error = f"{type(exc).__name__}: {exc}"
                break
            if aside is not None:
                moved.append(rel)
        drop_staged()  # what was not put in place
        dropped = sorted(old_plugins - profile_plugins(seed / "dsh" / "profiles" / "web" / "package.json")) \
            if "dsh/profiles/web/package.json" in moved else []
        for rel, _, _ in todo:  # the folders a move created above an item that did not move
            prune_up((backup / rel).parent, backup / rel.split("/", 1)[0])
        if not failed:
            prune_up(backup, backup)
            record.pop("pending", None)
            record.update({"schema": "os-optics-agent.managed-data", "schema_version": 1, "version": self.version,
                           "fingerprint": fingerprint, "managed_paths": list(MANAGED_PATHS),
                           "refreshed_at": time_stamp()})
            write_private(record_file, record)
        return {"refreshed": backup if backup.is_dir() else None, "moved": moved,
                "dropped_plugins": dropped, "refresh_failed": failed, "refresh_error": error}

    def retirable_legacy_skills(self) -> list[tuple[str, Path]]:
        """(name, folder) of each official skill that an older build installed among the user's skills
        (agents/skills/<folder>) and whose content is exactly a copy OS Optics shipped."""
        found: list[tuple[str, Path]] = []
        known: set[str] | None = None
        for name, official in self.official_skills().items():
            legacy = self.data / LEGACY_SKILL_DIR / official.name
            if is_link(legacy) or not legacy.is_dir() or not official.is_dir():
                continue
            known = self.known_official_digests() if known is None else known
            if tree_digest(legacy) in known:
                found.append((name, legacy))
        return found

    def retire_legacy_skills(self) -> tuple[list[dict], list[dict]]:
        """Move each retirable legacy official skill (retirable_legacy_skills) to oso/backup/<n>/; a changed copy
        stays (it is the user's now, and user_skill_copies reports it). Only a rename: a skill that cannot be moved
        stays whole and is reported. Returns (retired, failed)."""
        retired: list[dict] = []
        failed: list[dict] = []
        backup: Path | None = None
        for name, legacy in self.retirable_legacy_skills():
            backup = backup or new_numbered_folder(self.data / BACKUP_DIR)
            try:
                moved = move_aside(legacy, backup / LEGACY_SKILL_DIR / legacy.name)
                retired.append({"name": name, "backup": moved})
            except OSError as exc:
                failed.append({"name": name, "path": legacy, "error": f"{type(exc).__name__}: {exc}"})
                prune_up(backup / LEGACY_SKILL_DIR, backup)
        return retired, failed

    def user_skill_copies(self) -> list[Path]:
        """The user's skills (dsh/skills, agents/skills: folders, flat <name>.md files and links to either) named like
        an official skill: DSH uses them instead."""
        official = self.official_skills()
        return [path for sub in USER_SKILL_DIRS for name, path in skill_folders(self.data / sub).items()
                if name in official]

    def _remember_official_skills(self) -> None:
        """Record the digests of this version's official skills, so a later version recognises an unchanged copy."""
        digests = sorted(tree_digest(path) for path in self.official_skills().values() if path.is_dir())
        if not digests:
            return
        record_file = self.data / MANAGED_RECORD
        record = read_json(record_file)
        seen = [d for d in record.get("official_skill_digests", []) if isinstance(d, str)]
        if not set(digests) <= set(seen):
            record["official_skill_digests"] = sorted(set(seen) | set(digests))
            write_private(record_file, record)

    def created_tree_stores(self) -> dict:
        """{workspace key: store digest} of the design-tree stores the launcher created (TREE_STORES_RECORD)."""
        stores = read_json(self.data / TREE_STORES_RECORD).get("stores")
        return stores if isinstance(stores, dict) else {}

    def remember_created_store(self, workspace: Path) -> None:
        """Record what a store the launcher just created holds, so that --import-data sees it as fresh while nobody
        has used it. Whether the Kit's Viewer writes to the store's database when it first opens it is not pinned (the
        Kit is not part of this repository); if it does, the digest no longer matches and tree_store_state falls back
        to reading the databases for design nodes (empty_database)."""
        stores = self.created_tree_stores()
        stores[workspace_key(workspace)] = store_digest(workspace / ".os-optics")
        write_private(self.data / TREE_STORES_RECORD, {"schema": "os-optics-agent.tree-stores", "schema_version": 1,
                                                       "stores": stores})

    def default_workspace(self) -> Path:
        workspace = self.data / "workspace"
        if not workspace.exists() and (self.root / "workspace").is_dir():
            shutil.copytree(self.root / "workspace", workspace)
            for folder in STARTER_FOLDERS:  # empty in the bundle, so not shipped (a desktop packager drops them)
                (workspace / folder).mkdir(exist_ok=True)
        workspace.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            self.remember_workspace_location()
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
    created = doc.get("store") == "ok" and (workspace / ".os-optics" / "VERSION").is_file()
    if created:
        with contextlib.suppress(OSError):
            bundle.remember_created_store(workspace)  # --import-data may replace it while nobody has used it
    return created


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
        {"endpoint_file": str(expected), "parent_origins": list(origins)}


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


def kit_parent_origin(bundle: Bundle, origin: str) -> str:
    """The ``--parent-origin`` the bundled Kit is given so that its Viewer admits the workbench page at ``origin``.

    The Kit's own grammar decides (os_optics_kit.viewer.embed: validate_parent_origin, origin_allowed): ``origin`` in
    the Kit's canonical spelling when the Kit accepts it, else, for a custom-scheme origin such as the desktop app's
    ``dsh-app://app``, the scheme source (``dsh-app:``), which admits every page of that scheme: the narrowest form
    the Kit offers for it (a measured limit of Kit 0.8.0; a Kit that accepts the exact origin gets it). Without an
    importable Kit the same rule is applied without the check, and the Viewer reports any refusal itself."""
    parts = urlsplit(origin)
    scheme = (parts.scheme or "").lower()
    candidates = [origin] + ([f"{scheme}:"] if scheme and scheme not in ("http", "https") and parts.netloc else [])
    embed = None
    sys.path.insert(0, str(_site_packages(bundle)))
    try:
        from os_optics_kit.viewer import embed  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - no Kit (or a broken one): the Viewer start reports it
        embed = None
    finally:
        sys.path.pop(0)
    if embed is None or not hasattr(embed, "validate_parent_origin") or not hasattr(embed, "origin_allowed"):
        return candidates[-1]
    for candidate in candidates:
        try:
            canonical = embed.validate_parent_origin(candidate)
        except Exception:  # noqa: BLE001 - EMBED_ORIGIN_INVALID: try the next form
            continue
        if candidate == origin or embed.origin_allowed(origin, (canonical,)):
            return canonical  # the origin itself, in the Kit's spelling; else a source that admits it
    return origin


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
    """Start (or reuse) the Viewer of ``workspace`` for the workbench page at ``parent_origin``; it is given that origin
    in the form the bundled Kit accepts (kit_parent_origin) and verified to admit exactly that."""
    parent_origin = kit_parent_origin(bundle, parent_origin)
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


def viewer_off_reason(info: dict, language: str) -> str:
    """The reason of a start without the Viewer in ``language``. ``info["reason"]`` (in launcher.json) stays English;
    another language names the parent folder at fault in its own words, else keeps the Kit's English reason."""
    reason, folder = info.get("reason", ""), info.get("folder")
    if language == "en" or not folder:
        return reason
    key = "reason.another_user" if reason.endswith("belongs to another user") else "reason.others_write"
    return message(key, language, folder=folder)


def viewer_off_warning(info: dict, bundle: "Bundle | None" = None, language: str | None = None) -> str:
    """The one-line warning of a start without the Viewer. When the unsafe folder holds the OS Optics folder itself
    (holds_bundle), it does not say that everything else works: other users could change OS Optics' own files."""
    language = language or current_language()
    start = message("viewer_off.start", language, product=PRODUCT, reason=viewer_off_reason(info, language))
    move = message("viewer_off.move", language, product=PRODUCT, code=info["disabled"])
    if holds_bundle(info.get("folder"), bundle):
        return message("viewer_off.bundle", language, start=start, product=PRODUCT, root=bundle.root, move=move)
    return message("viewer_off.ok", language, start=start, move=move)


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


#: The runtime's API for callers outside the browser (@deepseek-ai/dsh-client-connection, "Browser authentication and
#: request trust"): ``GET /connect?token=...&interactions=none`` exchanges the process launch token for the signed
#: cookie of an owner API Peer, and ``POST /api/<namespace>/<method>`` with that cookie calls one Remote.
CONNECT_PATH = "connect"
WORKSPACE_CREATE = "workspace/create"
#: Each socket operation's limit, the whole registration's limit (the browser waits on it), and the tries for an
#: answer that may only mean the runtime's API is not ready yet (no connection, a broken reply, 404/502/503).
REGISTER_TIMEOUT_S = 8.0
REGISTER_DEADLINE_S = 20.0
REGISTER_ATTEMPTS = 3
REGISTER_RETRY_DELAY_S = 1.5
_NOT_READY_STATUSES = (404, 502, 503)


class WorkspaceNotOpened(Exception):
    """The workbench did not register the launcher's workspace: a warning, never a startup error."""


class _NotReady(WorkspaceNotOpened):
    """A failure worth another try: the runtime's API may not be serving yet."""


def register_workspace(url: str, workspace: Path, timeout: float | None = None) -> dict:
    """``_register_once``, tried again (``REGISTER_ATTEMPTS`` in all, ``REGISTER_RETRY_DELAY_S`` apart, within
    ``REGISTER_DEADLINE_S``) while the failure only says the runtime's API is not ready; a refusal is final."""
    per_operation = REGISTER_TIMEOUT_S if timeout is None else timeout
    deadline = time.monotonic() + REGISTER_DEADLINE_S
    attempt = 0
    while True:
        attempt += 1
        try:
            return _register_once(url, workspace, per_operation, deadline)
        except _NotReady:
            if attempt >= REGISTER_ATTEMPTS or time.monotonic() + REGISTER_RETRY_DELAY_S >= deadline:
                raise
        time.sleep(REGISTER_RETRY_DELAY_S)


def _register_once(url: str, workspace: Path, timeout: float, deadline: float) -> dict:
    """Register ``workspace`` as a Workspace of the running workbench, as selecting it with the workbench's Choose
    workspace does (``workspace/create``, @deepseek-ai/dsh-api-workspace-controller; idempotent: a folder already
    registered is returned unchanged, with ``created`` false).

    The runtime opens no folder by itself: a browser with no saved selection opens the most recently used registered
    Workspace (dsh-client-ui-workspace, restoreSelection), and with none registered it creates
    ``<Documents>/deepseek-harness/default-workspace`` (the system Documents folder; nothing at all where there is
    none, as on Linux). The launcher's workspace, where the Viewer runs, is registered before the browser opens, so a
    first start opens a Session in it; a later start in the same browser still returns to the Session it showed last.
    Direct connections only: never through a proxy, and the sign-in link's token stays on 127.0.0.1. Each sign-in
    leaves the runtime one API Peer that no WebSocket ever closes (one per try, at most three per start; harmless,
    freed when the runtime exits)."""
    import http.client  # noqa: PLC0415
    from urllib.parse import parse_qs, urlencode  # noqa: PLC0415
    parts = urlsplit(url)
    tokens = parse_qs(parts.query).get("token") or []
    if parts.scheme != "http" or parts.hostname != LOOPBACK or not parts.port or len(tokens) != 1:
        raise WorkspaceNotOpened(f"the workbench address {redact_token(url)} carries no sign-in token")
    base = parts.path.rsplit("/", 1)[0] + "/"  # the application's mount: "/" for dsh web
    def limit() -> float:
        """This operation's time: ``timeout``, never past the registration's ``deadline`` (at least 0.5 s)."""
        return max(0.5, min(timeout, deadline - time.monotonic()))

    connection = http.client.HTTPConnection(LOOPBACK, parts.port, timeout=limit())
    try:
        connection.request("GET", f"{base}{CONNECT_PATH}?" + urlencode({"token": tokens[0], "interactions": "none"}))
        connection.sock.settimeout(limit())
        response = connection.getresponse()
        response.read()
        cookie = next((value.split(";", 1)[0].strip() for value in response.headers.get_all("Set-Cookie") or []
                       if "=" in value.split(";", 1)[0]), None)
        if response.status in _NOT_READY_STATUSES:
            raise _NotReady(f"the workbench's API is not ready (HTTP {response.status})")
        if response.status not in (302, 303) or cookie is None:
            raise WorkspaceNotOpened(f"the workbench refused the API sign-in (HTTP {response.status})")
        body = json.dumps({"type": "client-request", "rpcId": f"oso-launcher-{os.getpid()}-{time.monotonic_ns()}",
                           "method": WORKSPACE_CREATE, "payload": {"args": {"request": {"path": str(workspace)}}}},
                          ensure_ascii=False).encode("utf-8")
        connection.timeout = limit()  # a reconnect (the sign-in reply may close the connection) uses it
        if connection.sock is not None:
            connection.sock.settimeout(connection.timeout)
        connection.request("POST", f"{base}api/{WORKSPACE_CREATE}", body=body,
                           headers={"Content-Type": "application/json", "Cookie": cookie})
        connection.sock.settimeout(limit())
        response = connection.getresponse()
        text = response.read().decode("utf-8", "replace")
    except (OSError, http.client.HTTPException) as exc:
        raise _NotReady(f"the workbench did not answer: {redact_token(str(exc))}") from exc
    finally:
        connection.close()
    if response.status in _NOT_READY_STATUSES:
        raise _NotReady(f"the workbench's API is not ready (HTTP {response.status})")
    try:
        message = json.loads(text)
    except ValueError:
        message = None
    result = message.get("result") if isinstance(message, dict) else None
    if not isinstance(result, dict):
        result = {}
    value = result.get("value") if result.get("ok") is True else None
    registered = value.get("workspace") if isinstance(value, dict) else None
    if response.status != 200 or not isinstance(registered, dict) or not registered.get("path"):
        error = result.get("error") if isinstance(result.get("error"), dict) else {}
        raise WorkspaceNotOpened(f"the workbench did not register the workspace {workspace}: HTTP "
                          f"{response.status} {error.get('code') or ''} {error.get('message') or text[:300]}".rstrip())
    return {"registered": True, "created": bool(value.get("created")), "id": registered.get("workspaceId"),
            "path": registered["path"], "title": registered.get("title")}


def register_workspace_or_warn(url: str, workspace: Path) -> dict:
    """``register_workspace``; when it fails the start goes on (the workbench works, and its Choose workspace
    registers the folder by hand) after a warning on stderr, and the record says why."""
    try:
        return register_workspace(url, workspace)
    except WorkspaceNotOpened as exc:
        say("workspace_not_opened", file=sys.stderr, product=PRODUCT, workspace=workspace, reason=str(exc))
        return {"registered": False, "error": str(exc)}


def choose_port(state_file: Path) -> int:
    try:
        preferred = int(json.loads(state_file.read_text(encoding="utf-8")).get("workbench_port", 0))
    except (OSError, ValueError, AttributeError):
        preferred = 0
    return preferred if port_free(preferred) else os_assigned_port()


def launch(bundle: Bundle, args: argparse.Namespace) -> int:
    step("step.checking")
    check_ipv4_loopback()
    hold = DataLock(bundle.data)  # until this start has recorded itself in launcher.json (data_in_use)
    if not hold.acquire() and hold.held_by_import():
        raise LaunchError("IMPORTING", f"an import into the data folder {bundle.data} is running")
    try:
        return _launch(bundle, args, hold)
    finally:
        hold.release()


def _launch(bundle: Bundle, args: argparse.Namespace, hold: DataLock) -> int:
    step("step.data", data=bundle.data)
    announce_data(bundle, bundle.prepare_data())
    env = bundle.environment()
    workspace = Path(args.workspace).resolve() if args.workspace else bundle.default_workspace()
    workspace.mkdir(parents=True, exist_ok=True)
    run_dir = bundle.data / "oso" / "run"
    state_file = bundle.data / "oso" / "state.json"
    lock_file = run_dir / "launcher.json"
    if lock_file.is_file() and not args.exit_after_ready:
        running = running_instance(lock_file)
        if running is not None:
            say("already_running", product=PRODUCT)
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
            step("step.viewer")
            viewer, viewer_info = start_viewer_or_off(bundle, workspace, origin, env, warned)  # Viewer first
            try:
                step("step.workbench")
                workbench, url = start_workbench(bundle, workspace, port, env, lan_only=lan_only)
                break
            except LaunchError as exc:
                if viewer is not None:
                    viewer.stop()
                    retract_stopped(viewer, viewer_info)
                    viewer = None
                if exc.code != "WORKBENCH_PORT_BUSY" or attempt == 2:
                    raise
                step("step.port_busy")
        write_private(state_file, {"workbench_port": port})
        # before the browser opens: its first page opens a Session in the workspace the Viewer runs for
        opened = register_workspace_or_warn(url, workspace)
        ready = {"product": PRODUCT, "version": bundle.version, "pid": os.getpid(), "url": url, "origin": origin,
                 "workspace": str(workspace), "viewer": viewer_info, "lan_only": lan_only,
                 "workbench_pid": workbench.proc.pid, "workbench_workspace": opened}
        write_private(lock_file, ready)
        hold.release()
        shown = message("ready.viewer_off") if viewer_info.get("disabled") else \
            message("ready.viewer_reused" if viewer_info.get("reused") else "ready.viewer", url=viewer_info.get("url"))
        say("ready", product=PRODUCT, version=bundle.version, origin=origin, viewer=shown, workspace=workspace)
        if args.exit_after_ready:
            summary = {key: value for key, value in ready.items() if key != "url"}
            summary["workbench_http"] = probe_workbench(url)
            print("OSO_READY " + json.dumps(summary, sort_keys=True), flush=True)
            return 0
        _open(url, args)
        say("stop_hint")
        while workbench.proc.poll() is None:
            if viewer is not None and viewer.proc.poll() is not None:
                say("viewer_restart", file=sys.stderr)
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
        say("open_printed", url=redact_token(url), product=PRODUCT)
        return
    import webbrowser  # noqa: PLC0415
    step("step.browser")
    if not webbrowser.open(url):
        say("open_manual", url=url)


# ------------------------------------------------------------------------------------------------- desktop supervisor

def default_desktop_data(environ: dict[str, str], os_name: str | None = None) -> Path:
    """The desktop app's per-user data folder: %LOCALAPPDATA%\\OS Optics (Windows; not the roaming profile),
    ~/Library/Application Support/OS Optics (macOS), $XDG_DATA_HOME/os-optics (else ~/.local/share/os-optics)."""
    os_name = os_name or sys.platform
    def home() -> str:
        return environ.get("USERPROFILE" if os_name == "win32" else "HOME") or os.path.expanduser("~")
    if os_name == "win32":
        base = environ.get("LOCALAPPDATA") or os.path.join(home(), "AppData", "Local")
        return Path(base) / DESKTOP_DATA_NAMES["win32"]
    if os_name == "darwin":
        return Path(home()) / "Library" / "Application Support" / DESKTOP_DATA_NAMES["darwin"]
    xdg = environ.get("XDG_DATA_HOME") or ""
    base = xdg if os.path.isabs(xdg) else os.path.join(home(), ".local", "share")
    return Path(base) / DESKTOP_DATA_NAMES["linux"]


def workbench_plugin(bundle: Bundle) -> Path | None:
    """The workbench plugin's package (tarball) the bundle ships: the file: dependency of the seeded web profile's
    package.json, which the build installs from it; else the newest one in plugins/."""
    profile = bundle.root / "data" / "dsh" / "profiles" / "web"
    dependencies = read_json(profile / "package.json").get("dependencies")
    for spec in (dependencies.values() if isinstance(dependencies, dict) else ()):
        if isinstance(spec, str) and spec.startswith("file:") and spec.endswith(".tgz"):
            found = (profile / spec[len("file:"):]).resolve()
            if found.is_file():
                return found
    packages = sorted((bundle.root / "plugins").glob("*.tgz"))
    return packages[-1].resolve() if packages else None


def desktop_viewer_info(info: dict, parent_origin: str) -> dict:
    """The ``viewer`` of OSO_DESKTOP_READY: where the Viewer runs, the origin the app's page must have
    (``parent_origin_required``) and the parent sources the Viewer admits for it (``parent_origins``, the Kit's
    spelling, see kit_parent_origin), or why it is off (``disabled``: the error code, ``reason``)."""
    shown = {"parent_origin_required": parent_origin}
    if info.get("disabled"):
        return shown | {key: info[key] for key in ("disabled", "reason", "folder") if info.get(key)}
    return shown | {key: info[key] for key in ("url", "instance_id", "endpoint_file", "reused", "parent_origins")
                    if key in info}


def desktop_supervisor(bundle: Bundle, args: argparse.Namespace, stdin=None, out=None) -> int:
    """--desktop-supervisor: prepare the data folder, the environment and the Kit Viewer for the desktop app, print
    one line ``OSO_DESKTOP_READY <json>`` (schema os-optics-agent.desktop-ready: the full environment the app gives its
    runtime Host, the overlays of the desktop profile, the workbench plugin's package, the Viewer, the workspace, the
    data folder, the message language), then keep the Viewer running (restarting it when it stops, each time with a
    line ``OSO_DESKTOP_VIEWER <json>``) until ``stdin`` reaches its end or a stop signal arrives; then stop it and
    exit 0 (either is the app's way to stop it).

    The app never starts the workbench through the launcher: it starts its own Host with ``env``. While the
    supervisor runs it records itself like a headless run (oso/run/headless-<pid>.json, data_in_use), so refreshes
    and imports of the data folder wait for it. Every message for people goes to stderr; stdout carries only the
    machine-readable lines. A Viewer that cannot start is reported in ``viewer`` (``disabled``) rather than stopping
    the app."""
    stdin = sys.stdin if stdin is None else stdin
    out = sys.stdout if out is None else out
    parent_origin = args.parent_origin or DESKTOP_PARENT_ORIGIN
    check_ipv4_loopback()
    hold = DataLock(bundle.data)
    if not hold.acquire() and hold.held_by_import():
        raise LaunchError("IMPORTING", f"an import into the data folder {bundle.data} is running")
    marker = bundle.data / "oso" / "run" / HEADLESS_RECORD.format(pid=os.getpid())
    heartbeat = threading.Event()
    viewer: Child | None = None
    info: dict = {}
    warned: set[str] = set()

    def emit(kind: str, payload: dict) -> None:
        out.write(f"{kind} {json.dumps(payload, sort_keys=True, ensure_ascii=False)}\n")
        out.flush()

    def stop_viewer() -> None:
        if viewer is not None:
            viewer.stop(2.0)
            with contextlib.suppress(Exception):
                if viewer.proc.poll() is not None:
                    retract_descriptor(bundle, info, wait_s=0.5)

    def viewer_or_off(workspace: Path, env: dict) -> tuple[Child | None, dict]:
        try:
            return start_viewer_or_off(bundle, workspace, parent_origin, env, warned)
        except LaunchError as exc:  # the app runs without the Viewer and shows why
            print(error_report(exc.code, str(exc), exc.details, _logs_folder(bundle), values=exc.values),
                  file=sys.stderr, flush=True)
            return None, {"disabled": exc.code, "reason": str(exc)}
        except (OSError, subprocess.SubprocessError) as exc:  # a missing or broken Kit: likewise
            technical = f"the OS Optics Viewer could not start: {type(exc).__name__}: {exc}"
            print(error_report("VIEWER_FAILED", technical, "", _logs_folder(bundle)), file=sys.stderr, flush=True)
            return None, {"disabled": "VIEWER_FAILED", "reason": technical}

    restore_signals = install_stop_handlers(on_console_close=stop_viewer)
    try:
        try:
            announce_data(bundle, bundle.prepare_data(), file=sys.stderr)
            env = bundle.environment()
            workspace = Path(args.workspace).resolve() if args.workspace else bundle.default_workspace()
            workspace.mkdir(parents=True, exist_ok=True)
            write_private(marker, {"pid": os.getpid(), "kind": "desktop", "started_at": time_stamp()})
        finally:
            hold.release()
        _keep_touching(marker, heartbeat)
        lan_only = args.lan_only or (bundle.data / "oso" / "lan-only").exists() or env.get("OSO_LAN_ONLY") == "1"
        viewer, info = viewer_or_off(workspace, env)
        plugin = workbench_plugin(bundle)
        patches = overlay_files(bundle.root / "app" / "composition", bundle.contract, profile=DESKTOP_PROFILE,
                                lan_only=lan_only)
        emit("OSO_DESKTOP_READY", {
            "schema": "os-optics-agent.desktop-ready", "schema_version": 1, "product": PRODUCT,
            "version": bundle.version, "pid": os.getpid(), "env": env, "patch_files": [str(p) for p in patches],
            "plugin": str(plugin) if plugin else None, "viewer": desktop_viewer_info(info, parent_origin),
            "workspace": str(workspace), "data_dir": str(bundle.data), "lang": current_language(),
            "lan_only": lan_only, "runtime": {"node": str(bundle.node), "dsh": str(bundle.dsh)}})
        closed = threading.Event()

        def watch_stdin() -> None:
            with contextlib.suppress(Exception):
                stream = getattr(stdin, "buffer", stdin)
                read = getattr(stream, "read1", stream.read)
                while read(1 << 16):
                    pass
            closed.set()

        threading.Thread(target=watch_stdin, name="oso-desktop-stdin", daemon=True).start()
        while not closed.wait(1.0):
            if viewer is not None and viewer.proc.poll() is not None:
                say("viewer_restart", file=sys.stderr)
                stop_viewer()
                viewer, info = viewer_or_off(workspace, env)
                emit("OSO_DESKTOP_VIEWER", desktop_viewer_info(info, parent_origin))
        return 0
    except (KeyboardInterrupt, SystemExit):  # a stop signal (SIGTERM from the app) is the documented way to stop
        return 0
    finally:
        ignore_stop_signals()
        try:
            heartbeat.set()
            stop_viewer()
            with contextlib.suppress(OSError):
                marker.unlink()
        finally:
            restore_signals()


# ------------------------------------------------------------------------------------------------- other commands

def announce_data(bundle: Bundle, report: dict, file=None) -> None:
    """The notices of prepare_data, one line each (stdout; the headless profile's JSON events keep it, so stderr)."""
    if report.get("refreshed") and report.get("moved"):
        say("data.refreshed", file=file, product=PRODUCT, backup=report["refreshed"],
            paths=", ".join(report["moved"]))
    if report.get("dropped_plugins"):
        say("data.web_plugins", file=file, product=PRODUCT, names=", ".join(report["dropped_plugins"]))
    if report.get("refresh_failed"):
        say("data.refresh_incomplete", file=file, product=PRODUCT, paths=", ".join(report["refresh_failed"]),
            error=report.get("refresh_error", ""))
    if report.get("deferred"):
        say("data.refresh_deferred", file=file, product=PRODUCT)
    for retired in report.get("retired", ()):
        say("data.skill_retired", file=file, product=PRODUCT, name=retired["name"], backup=retired["backup"])
    for failed in report.get("retire_failed", ()):
        say("data.skill_retire_failed", file=file, product=PRODUCT, name=failed["name"], error=failed["error"])
    for waiting in report.get("retire_deferred", ()):
        say("data.skill_retire_deferred", file=file, product=PRODUCT, name=waiting["name"])
    copies = report.get("user_copies") or []
    if copies:
        names = ", ".join(sorted({skill_name(p) for p in copies}))
        say("data.skill_user_copy", file=file, product=PRODUCT, names=names, paths=", ".join(str(p) for p in copies))


def headless(bundle: Bundle, args: argparse.Namespace, rest: list[str]) -> int:
    marker = bundle.data / "oso" / "run" / HEADLESS_RECORD.format(pid=os.getpid())
    lock = DataLock(bundle.data)
    if not lock.acquire() and lock.held_by_import():
        raise LaunchError("IMPORTING", f"an import into the data folder {bundle.data} is running")
    with lock:  # until the record below is written (data_in_use)
        announce_data(bundle, bundle.prepare_data(), file=sys.stderr)
        env = bundle.environment()
        workspace = Path(args.workspace).resolve() if args.workspace else bundle.default_workspace()
        lan_only = args.lan_only or env.get("OSO_LAN_ONLY") == "1"
        patches = overlay_files(bundle.root / "app" / "composition", bundle.contract, profile="headless",
                                lan_only=lan_only)
        argv = [str(bundle.node), str(bundle.dsh), "--profile", "headless",
                *[arg for patch in patches for arg in ("--patch", str(patch))], *rest]
        # data_in_use: refreshes and imports wait while the record is fresh; the heartbeat keeps it so
        write_private(marker, {"pid": os.getpid(), "started_at": time_stamp()})
    stop = threading.Event()
    _keep_touching(marker, stop)
    try:
        return subprocess.run(argv, env=env, cwd=str(workspace), stdin=subprocess.DEVNULL).returncode
    finally:
        stop.set()
        with contextlib.suppress(OSError):
            marker.unlink()


# ------------------------------------------------------------------------------------------------- --import-data

#: The profiles' runtime files that --import-data leaves out and lists (skipped_product_files).
WEB_RUNTIME = re.compile(r"^dsh/profiles/(web/(package\.json|pnpm-lock\.yaml)|[^/]+/node_modules)$")
#: A default whose shipped copy holds no setting of its own: replaced by an older copy only when that copy has some.
LAN_HOSTS_REL = "oso/lan-model-hosts.txt"


def import_source_data(source: Path) -> Path:
    """The data folder of ``source``: an OS Optics folder (its ``data/``) or a data folder itself (``data/`` of an
    OS Optics folder, or an OSO_DATA_DIR); LaunchError IMPORT_SOURCE for anything else."""
    source = Path(source)
    if (source / "versions.lock.json").is_file() and (source / "data").is_dir() and (source / "app").is_dir():
        source = source / "data"
    if source.is_dir() and (source / "dsh").is_dir() and ((source / "oso").is_dir() or (source / "agents").is_dir()):
        return source
    raise LaunchError("IMPORT_SOURCE", f"{source} is neither an OS Optics folder nor an OS Optics data folder "
                      "(one with dsh/ and oso/ or agents/)")


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _same_or_nested(a: Path, b: Path) -> bool:
    a, b = (Path(os.path.normcase(os.path.realpath(p))) for p in (a, b))
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _source_records(data: Path) -> list[dict]:
    """What the source says about the official skills it shipped: its bundle's lock and its managed.json."""
    records = [read_json(data / MANAGED_RECORD)]
    digests = lock_skill_digests(read_json(data.parent / "versions.lock.json"))
    if digests:
        records.append({"official_skill_digests": sorted(digests)})
    return records


def _incoming_files(source: Path, official: dict[str, Path], known: set[str]) -> tuple[list[str], dict]:
    """The files of ``source`` that --import-data considers one by one (IMPORT_ROOTS minus IMPORT_EXCLUDED), never
    following a link or junction, and what it leaves out: links, unchanged legacy official skills, the web profile's
    runtime, SQLite sidecars and databases that were not closed cleanly."""
    files: list[str] = []
    skipped: dict = {"links": [], "retired_skills": [], "product_files": [], "sidecars": [], "unclean": []}
    retired = set()
    for name, path in official.items():
        legacy = source / LEGACY_SKILL_DIR / path.name
        if legacy.is_dir() and not is_link(legacy) and tree_digest(legacy) in known:
            retired.add(f"{LEGACY_SKILL_DIR}/{path.name}")
            skipped["retired_skills"].append(name)
    for top in IMPORT_ROOTS:
        start = source / top
        if is_link(start):
            skipped["links"].append(top)
            continue
        if start.is_file():
            files.append(top)
            continue
        for dirpath, dirnames, filenames in os.walk(start):
            base = Path(dirpath).relative_to(source).as_posix()
            keep = []
            for name in sorted(dirnames):
                rel = f"{base}/{name}"
                if is_link(Path(dirpath) / name):
                    skipped["links"].append(rel)
                elif IMPORT_EXCLUDED.search(rel):
                    if WEB_RUNTIME.match(rel):
                        skipped["product_files"].append(rel)
                elif rel not in retired:
                    keep.append(name)
            dirnames[:] = keep
            for name in sorted(filenames):
                rel, path = f"{base}/{name}", Path(dirpath) / name
                if is_link(path):
                    skipped["links"].append(rel)
                elif IMPORT_EXCLUDED.search(rel):
                    if WEB_RUNTIME.match(rel):
                        skipped["product_files"].append(rel)
                elif sqlite_sidecar(path):
                    skipped["sidecars"].append(rel)
                elif unclean_database(path):
                    skipped["unclean"].append(rel)
                else:
                    files.append(rel)
    return files, skipped


def _shipped_digests(root: Path, workspace: bool = False) -> dict[str, str]:
    """{path under data/: sha256} of the files a bundle shipped in data/ (its SHA256SUMS): a file still equal to its
    shipped copy is a default the user never changed. With ``workspace``, also its starter workspace
    (``workspace/<path>`` in SHA256SUMS, which the first start copies to the data folder's ``workspace/<path>``)."""
    sums = root / "SHA256SUMS"
    shipped: dict[str, str] = {}
    if sums.is_file():
        for line in sums.read_text(encoding="utf-8").splitlines():
            digest, _, rel = line.partition("  ")
            if rel.startswith("data/"):
                shipped[rel[len("data/"):]] = digest
            elif workspace and rel.startswith("workspace/"):
                shipped.setdefault(rel, digest)
    return shipped


def workspace_locations(data: Path) -> list[str]:
    """The folders the data folder's own workspace has had, newest first (WORKSPACE_LOCATIONS; [] without a record,
    as in data folders of OS Optics 1.0)."""
    found = read_json(Path(data) / WORKSPACE_LOCATIONS).get("locations")
    return [p for p in found if isinstance(p, str) and p] if isinstance(found, list) else []


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def relocate_path(path: str, moves: list[tuple[str, str]]) -> str | None:
    """``path`` moved by the first (old folder, new folder) pair it equals or lies in; None when none applies."""
    key = _path_key(path)
    for old, new in moves:
        old_key = _path_key(old)
        if key == old_key:
            return new
        prefix = old_key.rstrip(os.sep) + os.sep
        if key.startswith(prefix):
            return os.path.join(new, os.path.normpath(path)[len(prefix):])
    return None


def workspace_moves(source: Path, data: Path) -> list[tuple[str, str]]:
    """(old, new) workspace folders for an import from the data folder ``source`` into ``data``: every place the
    source's own workspace has had (now, and as recorded) and every earlier place of this data folder's own workspace
    become this data folder's workspace. Folders outside the data folders (a --workspace elsewhere) stay as they are."""
    new = os.path.realpath(Path(data) / "workspace")
    olds = [os.path.realpath(Path(source) / "workspace"), *workspace_locations(source), *workspace_locations(data)]
    moves: list[tuple[str, str]] = []
    for old in olds:
        if _path_key(old) != _path_key(new) and all(_path_key(old) != _path_key(o) for o, _ in moves):
            moves.append((old, new))
    return moves


def missing_workspace_moves(docs: list, folders: list[Path], data: Path,
                            moves: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Earlier places of a data folder's own workspace that no record names (data folders of OS Optics 1.0 keep no
    WORKSPACE_LOCATIONS): a workspace-list record whose folder no longer exists and whose last two names are those of
    one of ``folders``' workspaces (``<data folder name>/workspace``, e.g. ``data/workspace`` of a moved OS Optics
    folder). Only such a folder is moved to this data folder's workspace; any other missing folder stays as it is."""
    new = os.path.realpath(Path(data) / "workspace")
    tails = {tuple(_path_key(part) for part in (Path(folder).name, "workspace")) for folder in folders}
    known = {_path_key(old) for old, _ in moves} | {_path_key(new)}
    found: list[tuple[str, str]] = []
    for doc in docs:
        try:
            records, order = _workspace_records(doc)
        except UnknownStorageFormat:
            continue
        for wid in order:
            path = records[wid]["path"]
            parts = Path(path).parts
            if (len(parts) >= 3 and Path(path).is_absolute() and _path_key(path) not in known
                    and tuple(_path_key(part) for part in parts[-2:]) in tails and not os.path.lexists(path)):
                found.append((path, new))
                known.add(_path_key(path))
    return found


class UnknownStorageFormat(ValueError):
    """A runtime storage file in a format --import-data does not know: it is imported as a plain file."""


def _workspace_records(doc: dict) -> tuple[dict, list[str]]:
    """The workspace records of a workspace list (WORKSPACE_STORAGE) and their order; UnknownStorageFormat for a
    file that is not the known format."""
    unit = doc.get("unit") if isinstance(doc, dict) else None
    tables = doc.get("tables") if isinstance(doc, dict) else None
    records = tables.get("workspaces") if isinstance(tables, dict) else None
    state = doc.get("global") if isinstance(doc, dict) else None
    if not (isinstance(unit, dict) and unit.get("name") == "workspace" and unit.get("version") in
            WORKSPACE_STORAGE_VERSIONS and isinstance(records, dict) and isinstance(state, dict)):
        version = unit.get("version") if isinstance(unit, dict) else None
        raise UnknownStorageFormat(f"not a workspace list of a known version (unit {unit!r}, version {version!r})")
    for record in records.values():
        if not (isinstance(record, dict) and isinstance(record.get("path"), str) and
                isinstance(record.get("sessionIds", []), list)):
            raise UnknownStorageFormat("a workspace record without a path or a session list")
    order = [i for i in state.get("workspaceIds") or [] if i in records]
    return records, order + [i for i in records if i not in order]


def _unique(items) -> list:
    seen: set = set()
    return [item for item in items if not (item in seen or seen.add(item))]


_CREDENTIAL_TOP = re.compile(r"^(version|refs|records):(.*)$")
_CREDENTIAL_REF = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_]*): ([^|>\s].*)$")
#: A record's first line: its key (the runtime's ``<scope>/<id>`` grammar, never quoted), then its value below it or,
#: in flow style, on the same line.
_CREDENTIAL_RECORD = re.compile(r"^  ([a-z][a-z0-9-]*)/([a-z][a-z0-9-]*):(?: (.*))?$")
#: A block scalar header (``key: |``, ``- >-``): its lines may hold blank or ``#`` lines that are content.
_BLOCK_SCALAR = re.compile(r"(?:^|:\s|^-\s)\s*[|>][1-9+-]{0,2}\s*(?:#.*)?$")


def _credential_sections(text: str) -> dict | None:
    """The top-level sections of a runtime credentials file (dsh/.credentials.yaml) as line lists, or None when it is
    not the plain layout the runtime writes (version 1, then refs/records blocks indented by two spaces). Blank and
    comment lines are left out; where one could be part of a record's value (a comment-like line indented into a
    record, or a blank line followed by more of a record) the layout is not read (None)."""
    sections: dict[str, list[str]] = {}
    current = None
    gap = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            if current == "records" and sections["records"]:
                if line.strip() and line[:3].isspace():
                    return None
                gap = True
            continue
        top = _CREDENTIAL_TOP.match(line)
        if top:
            current, gap = top.group(1), False
            if current in sections or (current == "version" and top.group(2).strip() != "1") \
                    or (current != "version" and top.group(2).strip() not in ("", "{}")):
                return None
            sections[current] = []
        elif current in ("refs", "records") and line.startswith("  "):
            if gap and current == "records" and line.startswith("   "):
                return None
            gap = False
            sections[current].append(line)
        else:
            return None
    return sections if sections.get("version") == [] else None


def _credential_records(lines: list[str]) -> dict[str, list[str]] | None:
    """The ``records`` section as {key: its lines}, in order, or None when a line is not a record's first line or an
    indented line of one, a key repeats, or a value is a block scalar (its text is not merged line by line)."""
    records: dict[str, list[str]] = {}
    current = None
    for line in lines:
        head = _CREDENTIAL_RECORD.match(line)
        if head:
            current = f"{head.group(1)}/{head.group(2)}"
            if current in records:
                return None
            records[current] = []
        elif current is None or not line.startswith("    "):
            return None
        if _BLOCK_SCALAR.search(line.strip()):
            return None
        records[current].append(line)
    return records


def merge_credentials(target: str, incoming: str) -> dict | None:
    """This folder's credentials file with what the older folder's adds, merged by name: its API-key references
    (``refs``) and its credential records (``records``: provider sign-ins and API keys saved in Models, MCP sign-ins)
    that this folder lacks. Records of INSTALLATION_RECORD_SCOPES stay this folder's own. A name both have with
    another value keeps this folder's value. Returns {"text", "added_refs", "kept_refs", "added_records",
    "kept_records", "installation_records"} (names only: added, kept with this folder's value, and the older folder's
    installation records not imported); ``text`` is ``target`` unchanged when nothing is added. None when either
    file is not the plain layout: the caller then treats the file as a whole (a conflict kept in c/)."""
    mine, theirs = _credential_sections(target), _credential_sections(incoming)
    if mine is None or theirs is None:
        return None
    for side in (mine, theirs):
        for line in side.get("refs", []):
            if not _CREDENTIAL_REF.match(line):
                return None  # a quoted multi-line value or other layout this text merge does not read
    my_records, their_records = _credential_records(mine.get("records", [])), \
        _credential_records(theirs.get("records", []))
    if my_records is None or their_records is None:
        return None
    refs: dict[str, str] = {}
    for line in mine.get("refs", []):
        name, value = _CREDENTIAL_REF.match(line).groups()
        refs[name] = value
    result: dict = {"added_refs": [], "kept_refs": [], "added_records": [], "kept_records": [],
                    "installation_records": []}
    for line in theirs.get("refs", []):
        name, value = _CREDENTIAL_REF.match(line).groups()
        if name not in refs:
            refs[name] = value
            result["added_refs"].append(name)
        elif refs[name] != value:
            result["kept_refs"].append(name)
    records = dict(my_records)
    for key, lines in their_records.items():
        if key.split("/", 1)[0] in INSTALLATION_RECORD_SCOPES:
            result["installation_records"].append(key)
        elif key not in records:
            records[key] = lines
            result["added_records"].append(key)
        elif records[key] != lines:
            result["kept_records"].append(key)
    if not (result["added_refs"] or result["added_records"]):
        return {"text": target, **result}  # nothing to add: the caller keeps this folder's file as it is
    text = ["version: 1"]
    if records:
        text += ["records:"] + [line for lines in records.values() for line in lines]
    if refs:
        text += ["refs:"] + [f"  {name}: {value}" for name, value in refs.items()]
    return {"text": "\n".join(text) + "\n", **result}


def merge_workspace_lists(target: dict | None, incoming: dict | None,
                          moves: list[tuple[str, str]]) -> tuple[dict, dict]:
    """The runtime's workspace list after an import: the records of ``target`` (this data folder's list, None when it
    has none) and of ``incoming`` (the older folder's), every path moved by ``moves`` (relocate_path), and records
    that then name the same folder merged into one: the first one's id and place (this folder's first), the Sessions of
    both (each Session in one record only), the older creation time, the newer update time, and a title the user gave
    rather than the default (the folder's name). Archived and pinned Sessions are joined. Returns the list and what
    changed: {"rewritten": [{"from", "to", "sessions"}], "merged": [...], "moved_sessions": n}."""
    import copy  # noqa: PLC0415
    info: dict = {"rewritten": [], "merged": [], "moved_sessions": 0}
    docs = [(doc, doc is incoming) for doc in (target, incoming) if doc is not None]
    if not docs:
        raise UnknownStorageFormat("no workspace list")
    parsed = [(_workspace_records(doc), from_incoming) for doc, from_incoming in docs]
    result = copy.deepcopy(docs[0][0])
    records: dict[str, dict] = {}
    order: list[str] = []
    by_path: dict[str, str] = {}
    ids: dict[tuple[bool, str], str] = {}
    for (source_records, source_order), from_incoming in parsed:
        for wid in source_order:
            record = copy.deepcopy(source_records[wid])
            moved = relocate_path(record["path"], moves)
            if moved is not None and moved != record["path"]:
                sessions = len(record.get("sessionIds") or [])
                info["rewritten"].append({"from": record["path"], "to": moved, "sessions": sessions})
                if from_incoming:
                    info["moved_sessions"] += sessions
                record["path"] = moved
            key = _path_key(record["path"])
            if key in by_path:
                keep = records[by_path[key]]
                default_title = os.path.basename(os.path.normpath(keep["path"]))
                keep["sessionIds"] = _unique([*(keep.get("sessionIds") or []), *(record.get("sessionIds") or [])])
                for field, pick in (("createdAt", min), ("updatedAt", max)):
                    values = [v for v in (keep.get(field), record.get(field)) if isinstance(v, str)]
                    if values:
                        keep[field] = pick(values)
                if keep.get("title") == default_title and record.get("title") not in (None, "", default_title):
                    keep["title"] = record["title"]
                ids[(from_incoming, wid)] = by_path[key]
                info["merged"].append({"path": keep["path"], "into": by_path[key], "from": wid})
                continue
            new_id = wid
            while new_id in records:  # the same id for another folder (never between installations: UUIDs)
                new_id = f"{wid}-{len(records)}"
            records[new_id] = record
            order.append(new_id)
            by_path[key] = new_id
            ids[(from_incoming, wid)] = new_id
    owned: set = set()
    for wid in order:  # a Session belongs to one workspace: the first that lists it
        sessions = [s for s in records[wid].get("sessionIds") or [] if s not in owned]
        owned.update(sessions)
        records[wid]["sessionIds"] = sessions
    states = [doc["global"] for doc, _ in docs]
    state = result["global"]
    state["workspaceIds"] = order
    state["initialized"] = any(bool(s.get("initialized")) for s in states)
    for field in ("archivedSessionIds", "pinnedSessionIds"):
        state[field] = _unique(item for s in states for item in (s.get(field) or []))
    defaults = [ids.get((from_incoming, s.get("defaultWorkspaceId"))) for s, (_, from_incoming) in zip(states, docs)]
    defaults = [d for d in defaults if d]
    if defaults:
        state["defaultWorkspaceId"] = defaults[0]
    else:
        state.pop("defaultWorkspaceId", None)
    if target is not None and incoming is not None and "pendingMutation" not in (target.get("global") or {}):
        state.pop("pendingMutation", None)  # the older folder's interrupted change does not apply here
    result["tables"]["workspaces"] = {wid: records[wid] for wid in order}
    return result, info


def merge_tree_stores(target: dict, incoming: dict, moves: list[tuple[str, str]], workspace: Path,
                      tree_imported: bool) -> dict:
    """The record of launcher-created design-tree stores (TREE_STORES_RECORD) after an import: this folder's records,
    plus the older folder's with their workspace keys moved (``moves``). The record of this folder's own workspace
    follows its store: when the older design tree was imported into it, the older folder's record of that tree (if
    any) replaces this one's."""
    def stores(doc: dict) -> dict:
        found = doc.get("stores") if isinstance(doc, dict) else None
        return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, str)} \
            if isinstance(found, dict) else {}

    own = workspace_key(workspace)
    merged = stores(target)
    if tree_imported:
        merged.pop(own, None)
    for key, digest in stores(incoming).items():
        moved = relocate_path(key, moves)
        new_key = workspace_key(Path(moved)) if moved is not None else key
        if new_key == own:
            if tree_imported:
                merged[own] = digest
        else:
            merged.setdefault(new_key, digest)
    return {"schema": "os-optics-agent.tree-stores", "schema_version": 1, "stores": merged}


_PATCH_ENTRY = re.compile(r"^- ", re.MULTILINE)
_PATCH_ID = re.compile(r"""^(?:- |  )id\s*:\s*['"]?([^'"\s#]+)""", re.MULTILINE)
_INSERTED_ROW = re.compile(r"""^[ \t]+-\s+id\s*:\s*['"]?([^'"\s#]+)['"]?[ \t]*\n[ \t]+name\s*:\s*['"]?"""
                           r"""([^'"\s#]+)""", re.MULTILINE)


def split_patch_entries(text: str) -> tuple[str, list[tuple[str | None, str]]] | None:
    """A profile patch layer (cordis.patch.yml: a top-level YAML array of loader patch entries) as (leading comment
    text, [(entry id, entry text)]), read without a YAML parser: every entry starts with ``- `` in the first column
    (the block style the runtime's Models page writes). None for any other shape (a flow-style list with entries)."""
    lines = text.splitlines(keepends=True)
    head: list[str] = []
    index = 0
    while index < len(lines) and (not lines[index].strip() or lines[index].lstrip().startswith("#")):
        head.append(lines[index])
        index += 1
    rest = "".join(lines[index:])
    if not rest.strip() or rest.strip() == "[]":
        return "".join(head), []
    if not rest.startswith("- "):
        return None
    starts = [m.start() for m in _PATCH_ENTRY.finditer(rest)] + [len(rest)]
    entries = []
    for begin, end in zip(starts, starts[1:]):
        block = rest[begin:end]
        found = _PATCH_ID.search(block)
        entries.append((found.group(1) if found else None, block if block.endswith("\n") else block + "\n"))
    return "".join(head), entries


def web_only_rows(root: Path) -> set[str]:
    """The ids of the rows only the web workbench has: the rows the web app bundle (@deepseek-ai/dsh-web-app) inserts
    whose plugin is the web app itself (its startup and runtime) or its HTTP server (dsh-host-webserver: where the
    workbench listens, which must never carry over to the desktop app), less any row a desktop app bundle that the
    installation ships (@deepseek-ai/dsh-desktop*) inserts too. Every other row (the Models settings' llm rows, the
    default model, the agent presets, the plugins' rows) exists in the desktop profile as well (observed in the
    dsh-web-app bundle of 0.2.2-rc.5; the desktop app's own bundle is not part of OS Optics 1.0)."""
    bundles = root / "app" / "node_modules" / "@deepseek-ai"
    web_app = read_json(bundles / "dsh-web-app" / "package.json").get("name") or "@deepseek-ai/dsh-web-app"

    def inserted(patch: Path) -> dict[str, str]:
        try:
            text = patch.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        return {m.group(1): m.group(2) for m in _INSERTED_ROW.finditer(text)}

    desktop: set[str] = set()
    for patch in bundles.glob("dsh-desktop*/cordis.patch.yml"):
        desktop |= set(inserted(patch))
    rows = inserted(bundles / "dsh-web-app" / "cordis.patch.yml")
    return {row for row, plugin in rows.items() if row not in desktop and
            (plugin == web_app or plugin.startswith(web_app + "/") or plugin.endswith("/dsh-host-webserver"))}


def map_web_to_desktop(web_text: str, desktop_text: str | None, web_only: set[str]) -> dict:
    """The web profile's user layer (Models settings, design mode, default preset...) mapped into the desktop
    profile's: entries the desktop layer lacks are added, identical ones kept, differing ones kept as they are in the
    desktop layer (conflicts), entries for web-only rows (``web_only``) and entries without an id left out.
    Returns {"text": new desktop text or None when unchanged, "added", "identical", "conflicts", "conflict_text",
    "skipped"}; {"unreadable": True} when either file is not in the block-list shape split_patch_entries reads."""
    web = split_patch_entries(web_text)
    desktop = split_patch_entries(desktop_text) if desktop_text is not None else (web[0] if web else "", [])
    if web is None or desktop is None:
        return {"unreadable": True}
    head, existing = desktop
    have = {entry_id: block for entry_id, block in existing if entry_id}
    added, identical, conflicts, skipped, conflict_blocks = [], [], [], [], []
    new_blocks = [block for _, block in existing]
    for entry_id, block in web[1]:
        if entry_id is None or entry_id in web_only:
            skipped.append(entry_id or "?")
        elif entry_id in have:
            if have[entry_id].strip() == block.strip():
                identical.append(entry_id)
            else:
                conflicts.append(entry_id)
                conflict_blocks.append(block)
        else:
            added.append(entry_id)
            new_blocks.append(block)
            have[entry_id] = block
    text = None
    if added:
        text = head + ("" if not head or head.endswith("\n") else "\n") + "".join(new_blocks)
    return {"text": text, "added": added, "identical": identical, "conflicts": conflicts, "skipped": skipped,
            "conflict_text": "".join(conflict_blocks)}


def longest_import_path(source: Path, data: Path, folder: Path, rels: list[str]) -> tuple[int, str]:
    """The longest path an import of ``rels`` (relative to the data folders) reads or writes, and that path: the
    source file, its copy in this data folder, and its copies in the import's staging, conflicts and backup folders
    (``folder``/s, c, r: all of one length)."""
    longest = (0, "")
    for rel in rels:
        native = rel.replace("/", os.sep)
        for path in (os.path.join(source, native), os.path.join(data, native), os.path.join(folder, "s", native)):
            if len(path) > longest[0]:
                longest = (len(path), path)
    return longest


def import_user_data(bundle: Bundle, source: Path, desktop: bool = False, max_path: int | None = None) -> dict:
    """Copy the user-owned files of an older OS Optics data folder ``source`` into ``bundle.data``; the report.

    A file missing here is copied; an identical one is skipped; an unchanged default of the older version (its
    SHA256SUMS) is not imported; one that is still this bundle's shipped default (``.env``, the Models settings, and
    ``oso/lan-model-hosts.txt`` when the older copy lists hosts) is replaced, the default kept in r/; any other that
    differs stays as it is and the incoming copy goes to c/<path> (and counts as present when an earlier import
    already kept the same copy). The workspace's OS Optics folder (TREE_STORE_REL, the design tree) is one unit: it is
    imported whole when this workspace has none or a fresh one (tree_store_state; the fresh one goes to r/ without its
    Live channel, TREE_STORE_KEPT_ON_IMPORT, which stays beside the imported tree), else kept whole in c/. The
    credentials file merges by name (merge_credentials). Product-managed paths, caches, SQLite sidecars and unchanged legacy official skills are never
    imported, links are never followed and the source is only read. Everything is first copied into oso/i/<n>/s
    (staging), then renamed into place; oso/i/<n>/report.json says how far it got, so a failed import can simply be
    run again. A file or folder that cannot be moved aside is left as it is and its incoming copy kept in c/.

    Absolute paths move with the data: the runtime's workspace list (WORKSPACE_STORAGE) is merged with this one's, its
    records of the older folder's workspace (where it is now and where it was, workspace_moves) renamed to this
    folder's workspace and duplicates merged (merge_workspace_lists); the record of launcher-created design trees
    (TREE_STORES_RECORD) likewise. The Sessions themselves keep the folder they started in (the runtime never rewrites
    a stored conversation). With ``desktop`` the data folder is the desktop app's: the web profile's user layer (Models
    settings, design mode, default preset) is also mapped into the desktop profile's (map_web_to_desktop). The
    credentials are owner-only (SECRET_FILES) afterwards.

    ``max_path``: the longest path the import may use (WINDOWS_MAX_PATH on Windows without long paths, where Python's
    file functions stop there; None elsewhere). A longer one stops the import before anything is copied
    (IMPORT_PATH_TOO_LONG): the runtime keeps each conversation in a folder named after its workspace's full path, so
    deep data folders reach it with the users' own files, which the bundle's measured depth does not cover."""
    data = bundle.data
    imports = data / IMPORTS_DIR
    earlier_folders = [p for p in sorted(imports.iterdir()) if p.is_dir()] if imports.is_dir() else []
    for old in earlier_folders:
        # What a failed import left in its staging folder is a copy of its source. Clear it only when that source is
        # this one and still exists; otherwise it may be the last copy (the old folder was deleted), so keep it.
        try:
            earlier_source = json.loads((old / "report.json").read_text(encoding="utf-8")).get("source")
        except (OSError, ValueError, AttributeError):
            earlier_source = None
        if earlier_source and source.is_dir() and _same_path(Path(earlier_source), source):
            with contextlib.suppress(OSError):
                remove_any(old / "s")
    earlier = [old / "c" for old in earlier_folders]
    folder = new_numbered_folder(imports)
    staging, conflicts, replaced = folder / "s", folder / "c", folder / "r"
    official = bundle.official_skills()
    known = bundle.known_official_digests(*_source_records(source))
    shipped = _shipped_digests(bundle.root)
    # the older version's untouched defaults, its starter workspace included (this version's starter files win)
    source_shipped = _shipped_digests(source.parent, workspace=True) \
        if source.name == "data" and (source.parent / "versions.lock.json").is_file() else {}
    seed = bundle.root / "data"
    separate_seed = seed.is_dir() and not _same_or_nested(seed, data)
    report: dict = {"schema": "os-optics-agent.import-report", "schema_version": 2, "product": PRODUCT,
                    "version": bundle.version, "source": str(source), "target": str(data), "started_at": time_stamp(),
                    "status": "planning", "copied": [], "replaced_defaults": [], "conflicts": [],
                    "already_kept_conflicts": [], "identical": 0, "old_defaults_kept": [], "not_moved": [],
                    "tree": None, "tree_unclean": [], "skipped_links": [], "skipped_product_files": [],
                    "web_plugins_not_imported": [], "skipped_sidecars": [], "unclean_databases": [],
                    "retired_official_skills": [], "tree_runtime_kept": [], "tree_runtime_aside": [],
                    "staging": str(staging), "conflicts_folder": str(conflicts), "replaced_folder": str(replaced),
                    "workspace_list": None, "desktop_profile": None}
    report_file = folder / "report.json"

    def save(status: str, **extra) -> None:
        report.update(status=status, **extra)
        write_private(report_file, report)

    def is_default(rel: str, target: Path, incoming: Path) -> bool:
        if rel == LAN_HOSTS_REL:  # an older copy without hosts is only its own comment text: keep this version's
            with contextlib.suppress(OSError):
                if not read_host_list(incoming.read_text(encoding="utf-8", errors="replace")):
                    return False
        if rel in shipped and file_sha256(target) == shipped[rel]:
            return True
        return separate_seed and (seed / rel).is_file() and same_content(seed / rel, target)

    def keep_as_conflict(staged: Path, rel: str, exc: OSError) -> None:
        dest = conflicts / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, dest)
        report["not_moved"].append({"path": rel, "error": f"{type(exc).__name__}: {exc}"})

    try:
        if not (data / "workspace").exists():
            bundle.default_workspace()  # this version's starter files win over the old copies (kept as conflicts)
        files, skipped = _incoming_files(source, official, known)
        if max_path is not None:
            tree_files = [f"{TREE_STORE_REL}/{rel}" for rel, _ in store_listing(source / TREE_STORE_REL)] \
                if (source / TREE_STORE_REL).is_dir() and not is_link(source / TREE_STORE_REL) else []
            length, path = longest_import_path(source, data, folder, files + tree_files)
            if length > max_path:
                raise LaunchError("IMPORT_PATH_TOO_LONG", f"the import would use the path {path} ({length} "
                                  f"characters; at most {max_path} without Windows long paths)",
                                  values={"length": length, "limit": max_path, "path": path})
        report.update(skipped_links=skipped["links"], retired_official_skills=skipped["retired_skills"],
                      skipped_product_files=skipped["product_files"], skipped_sidecars=skipped["sidecars"],
                      unclean_databases=skipped["unclean"])
        web_package = "dsh/profiles/web/package.json"
        if (source / web_package).is_file():
            here = data / web_package if (data / web_package).is_file() else seed / web_package
            report["web_plugins_not_imported"] = sorted(profile_plugins(source / web_package) - profile_plugins(here))
        plan: list[tuple[str, str]] = []
        written: dict[str, bytes] = {}  # what a "write" action puts in place: content the import composed
        moves = workspace_moves(source, data)
        if WORKSPACE_STORAGE in files:
            target_file = data / WORKSPACE_STORAGE
            try:
                incoming_doc = json.loads((source / WORKSPACE_STORAGE).read_text(encoding="utf-8"))
                target_doc = json.loads(target_file.read_text(encoding="utf-8")) \
                    if target_file.is_file() and not is_link(target_file) else None
                guessed = missing_workspace_moves([incoming_doc, target_doc] if target_doc else [incoming_doc],
                                                  [source, data], data, moves)
                moves = moves + guessed
                merged_doc, change = merge_workspace_lists(target_doc, incoming_doc, moves)
            except (OSError, ValueError) as exc:  # UnknownStorageFormat, a broken file: imported as a plain file
                report["workspace_list"] = {"status": "unknown_format", "error": f"{type(exc).__name__}: {exc}"}
            else:
                files.remove(WORKSPACE_STORAGE)
                text = json.dumps(merged_doc, indent=2, ensure_ascii=False) + "\n"
                report["workspace_list"] = {"status": "unchanged", **change,
                                            "workspace": os.path.realpath(data / "workspace"),
                                            "moves": [list(m) for m in moves],
                                            "missing_places": [old for old, _ in guessed]}
                if target_doc is None or merged_doc != target_doc:
                    written[WORKSPACE_STORAGE] = text.encode("utf-8")
                    plan.append(("write", WORKSPACE_STORAGE))
                    report["workspace_list"]["status"] = "merged" if target_doc is not None else "copied"
                else:
                    report["identical"] += 1
        for rel in SECRET_FILES:  # merged by name: a start always writes this folder's own installation records
            target_file, incoming_file = data / rel, source / rel
            if rel in files and target_file.is_file() and not is_link(target_file) \
                    and not same_content(incoming_file, target_file):
                merged = merge_credentials(target_file.read_text(encoding="utf-8", errors="replace"),
                                           incoming_file.read_text(encoding="utf-8", errors="replace"))
                if merged is not None:
                    files.remove(rel)
                    added = merged["added_refs"] or merged["added_records"]
                    kept = merged["kept_refs"] or merged["kept_records"]
                    if added:
                        written[rel] = merged["text"].encode("utf-8")
                        plan.append(("write", rel))
                    elif not kept:  # everything the older file holds is already here (a repeated import)
                        report["identical"] += 1
                    report["credentials"] = {"path": rel} | {k: v for k, v in merged.items() if k != "text"}
                    if kept:  # names only, never values: the older copy is kept whole in c/
                        if any(same_content(incoming_file, old / rel) for old in earlier if (old / rel).is_file()):
                            report["already_kept_conflicts"].append(rel)
                        else:
                            copy_any(incoming_file, conflicts / rel)
                            report["conflicts"].append(rel)
        if desktop and DESKTOP_PROFILE_PATCH not in files and (source / WEB_PROFILE_PATCH).is_file():
            target_file = data / DESKTOP_PROFILE_PATCH
            mapped = map_web_to_desktop(
                (source / WEB_PROFILE_PATCH).read_text(encoding="utf-8", errors="replace"),
                target_file.read_text(encoding="utf-8", errors="replace") if target_file.is_file() else None,
                web_only_rows(bundle.root))
            report["desktop_profile"] = {key: value for key, value in mapped.items()
                                         if key not in ("text", "conflict_text")} | {"profile": DESKTOP_PROFILE_PATCH}
            if mapped.get("text") is not None:
                written[DESKTOP_PROFILE_PATCH] = mapped["text"].encode("utf-8")
                plan.append(("write", DESKTOP_PROFILE_PATCH))
            if mapped.get("conflicts"):
                dest = conflicts / DESKTOP_PROFILE_PATCH
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(mapped["conflict_text"], encoding="utf-8")
        for rel in files:
            incoming, target = source / rel, data / rel
            if is_managed(rel):
                continue
            if not (target.exists() or is_link(target)):
                plan.append(("copy", rel))
            elif target.is_file() and same_content(incoming, target):
                report["identical"] += 1
            elif rel in source_shipped and file_sha256(incoming) == source_shipped[rel]:
                report["old_defaults_kept"].append(rel)
            elif target.is_file() and not is_link(target) and is_default(rel, target, incoming):
                plan.append(("replace", rel))
            elif any(same_content(incoming, old / rel) for old in earlier if (old / rel).is_file()):
                report["already_kept_conflicts"].append(rel)
            else:
                copy_any(incoming, conflicts / rel)
                report["conflicts"].append(rel)

        tree_src, tree_target = source / TREE_STORE_REL, data / TREE_STORE_REL
        incoming_tree = store_listing(tree_src)
        tree_action = None
        if is_link(tree_src) or tree_src.exists() and not tree_src.is_dir():
            report["tree"] = "linked"  # never followed: named in the summary
        elif incoming_tree:
            unclean = store_unclean(tree_src)
            created = bundle.created_tree_stores().get(workspace_key(data / "workspace"))
            state = tree_store_state(tree_target, created)
            if unclean:
                report["tree"] = "unclean"
                report["tree_unclean"] = [p.relative_to(source).as_posix() for p in unclean]
            elif state != "missing" and store_listing(tree_target) == incoming_tree:
                report["tree"] = "identical"
                report["identical"] += len(incoming_tree)
            elif state in ("missing", "fresh"):
                tree_action = state
            elif any(store_listing(old / TREE_STORE_REL) == incoming_tree for old in earlier):
                report["tree"] = "already_kept"
            else:
                copy_store(tree_src, conflicts / TREE_STORE_REL)
                report["tree"] = "conflict"

        save("staging")
        for action, rel in plan:
            if action == "write":
                (staging / rel).parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(staging / rel, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                             0o600 if rel in SECRET_FILES else 0o666)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(written[rel])
                continue
            copy_any(source / rel, staging / rel)
            if not same_content(source / rel, staging / rel):
                raise OSError(f"the staged copy of {rel} differs from the source")
        if tree_action:
            copy_store(tree_src, staging / TREE_STORE_REL)
            if store_listing(staging / TREE_STORE_REL) != incoming_tree:
                raise OSError(f"the staged copy of {TREE_STORE_REL} differs from the source")
        save("moving")
        for action, rel in plan:
            target = data / rel
            if action == "replace" or action == "write" and (target.exists() or is_link(target)):
                try:  # a composed file (write) replaces this folder's copy, which r/ keeps
                    move_aside(target, replaced / rel)
                except OSError as exc:  # in use: the default stays, the incoming copy is kept in c/
                    keep_as_conflict(staging / rel, rel, exc)
                    continue
            elif target.exists() or is_link(target):  # created since planning (a start running meanwhile): keep it
                keep_as_conflict(staging / rel, rel, FileExistsError(f"{rel} appeared during the import"))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / rel, target)
            report["replaced_defaults" if action == "replace" else "copied"].append(rel)
            if rel in SECRET_FILES:
                with contextlib.suppress(OSError):
                    os.chmod(target, 0o600)
        if tree_action:
            report["tree"] = "imported"
            aside = None
            if tree_target.exists() or is_link(tree_target):  # a fresh store (or only its runtime folder)
                try:
                    aside = move_aside(tree_target, replaced / TREE_STORE_REL)
                except OSError as exc:
                    keep_as_conflict(staging / TREE_STORE_REL, TREE_STORE_REL, exc)
                    report["tree"] = "not_moved"
            if report["tree"] == "imported":
                tree_target.parent.mkdir(parents=True, exist_ok=True)
                os.rename(staging / TREE_STORE_REL, tree_target)
                for name in TREE_STORE_KEPT_ON_IMPORT if aside is not None and not is_link(aside) else ():
                    kept = aside / name  # the staged store never holds it (copy_store leaves runtime folders out)
                    if (kept.exists() or is_link(kept)) and not (tree_target / name).exists():
                        try:  # only a rename: on failure it stays whole in r/, and the summary says where
                            os.rename(kept, tree_target / name)
                        except OSError as exc:
                            report["tree_runtime_aside"].append({"name": name, "path": str(kept),
                                                                 "error": f"{type(exc).__name__}: {exc}"})
                        else:
                            report["tree_runtime_kept"].append(name)
                report["copied"] += [f"{TREE_STORE_REL}/{rel}" for rel, _ in incoming_tree]
        incoming_stores = read_json(source / TREE_STORES_RECORD)
        if incoming_stores or report["tree"] == "imported":
            stores = merge_tree_stores(read_json(data / TREE_STORES_RECORD), incoming_stores, moves,
                                       data / "workspace", report["tree"] == "imported")
            if stores != read_json(data / TREE_STORES_RECORD):
                write_private(data / TREE_STORES_RECORD, stores)
        for rel in SECRET_FILES:  # owner-only, whatever mode the older copy had
            if (data / rel).is_file() and not is_link(data / rel):
                with contextlib.suppress(OSError):
                    os.chmod(data / rel, 0o600)
        remove_any(staging)
        save("complete", finished_at=time_stamp())
    except LaunchError as exc:  # stopped before anything was copied
        with contextlib.suppress(Exception):
            save("failed", error=f"{exc.code}: {exc}")
        raise
    except Exception as exc:
        with contextlib.suppress(Exception):
            save("failed", error=f"{type(exc).__name__}: {exc}")
        raise LaunchError("IMPORT_FAILED", f"the import from {source} stopped: {type(exc).__name__}: {exc}",
                          message("import.report", report=report_file)) from exc
    report["report"] = str(report_file)
    return report


def _listed(paths: list[str], limit: int = 10) -> str:
    return ", ".join(paths[:limit] + (["..."] if len(paths) > limit else []))


def import_data(bundle: Bundle, source: Path, desktop: bool = False) -> int:
    """--import-data: check the source and that no OS Optics runs on either folder, prepare this data folder, import
    the source's user data and print a short summary; the workbench is not started. ``desktop``: this data folder is
    the desktop app's (--desktop), so the web profile's settings are mapped into the desktop profile too."""
    source_data = Path(os.path.abspath(import_source_data(source)))  # the summary names it in full
    if _same_or_nested(source_data, bundle.data):
        raise LaunchError("IMPORT_SAME", f"{source_data} is, or overlaps, this OS Optics' data folder {bundle.data}")
    if data_in_use(source_data):
        raise LaunchError("IMPORT_RUNNING", f"an OS Optics start is running from the data folder {source_data}")
    with DataLock(bundle.data, kind="import") as locked:  # the source is only read, so it gets no lock file
        if not locked or data_in_use(bundle.data):
            raise LaunchError("IMPORT_RUNNING", f"an OS Optics start is running from the data folder {bundle.data}")
        step("step.data", data=bundle.data)
        announce_data(bundle, bundle.prepare_data())
        max_path = WINDOWS_MAX_PATH if sys.platform == "win32" and not long_paths_enabled() else None
        report = import_user_data(bundle, source_data.resolve(), desktop=desktop, max_path=max_path)
    imported = len(report["copied"]) + len(report["replaced_defaults"])
    present = report["identical"] + len(report["already_kept_conflicts"])
    if imported:
        say("import.done", product=PRODUCT, copied=imported, source=source_data, data=bundle.data, present=present)
    elif not report["conflicts"] and report["tree"] != "conflict":
        say("import.nothing", product=PRODUCT, source=source_data, data=bundle.data, present=present)
    if report["conflicts"]:
        say("import.conflicts", count=len(report["conflicts"]), folder=report["conflicts_folder"],
            paths=_listed(report["conflicts"]))
    if report["tree"] == "conflict":
        say("import.tree", folder=Path(report["conflicts_folder"]) / Path(TREE_STORE_REL))
    if report["tree"] == "unclean":
        say("import.tree_unclean", paths=_listed(report["tree_unclean"]))
    for item in report["tree_runtime_aside"]:
        say("import.tree_runtime_aside", path=item["path"], workspace=bundle.data / TREE_STORE_REL)
    if report["unclean_databases"]:
        say("import.unclean", count=len(report["unclean_databases"]), paths=_listed(report["unclean_databases"]))
    if report["not_moved"]:
        paths = [item["path"] for item in report["not_moved"]]
        say("import.not_moved", count=len(paths), folder=report["conflicts_folder"], paths=_listed(paths))
    if report["old_defaults_kept"]:
        say("import.old_defaults", paths=_listed(report["old_defaults_kept"]))
    if report["web_plugins_not_imported"]:
        say("import.web_plugins", names=", ".join(report["web_plugins_not_imported"]))
    if report["retired_official_skills"]:
        say("import.retired", names=", ".join(report["retired_official_skills"]))
    listed = report.get("workspace_list") or {}
    if listed.get("status") == "unknown_format":
        say("import.workspaces_unknown", path=bundle.data / WORKSPACE_STORAGE)
    elif listed.get("rewritten"):
        say("import.workspaces", workspace=listed["workspace"], merged=len(listed.get("merged") or []),
            old=", ".join(_unique(item["from"] for item in listed["rewritten"])))
        if listed.get("moved_sessions"):
            say("import.sessions_moved", count=listed["moved_sessions"])
    mapped = report.get("desktop_profile") or {}
    if mapped.get("unreadable"):
        say("import.desktop_unread", path=source_data / WEB_PROFILE_PATCH)
    if mapped.get("added"):
        say("import.desktop", profile=bundle.data / DESKTOP_PROFILE_PATCH, ids=", ".join(mapped["added"]))
    if mapped.get("conflicts"):
        say("import.desktop_conflicts", count=len(mapped["conflicts"]), ids=", ".join(mapped["conflicts"]),
            folder=Path(report["conflicts_folder"]) / Path(DESKTOP_PROFILE_PATCH))
    if mapped.get("skipped"):
        say("import.desktop_skipped", ids=", ".join(mapped["skipped"]))
    if report["tree"] == "linked":
        say("import.tree_linked")
    links = [rel for rel in report["skipped_links"] if rel != TREE_STORE_REL]
    if links:
        say("import.links", count=len(links), paths=_listed(links))
    profiles = sorted({rel.split("/")[2] for rel in report["skipped_product_files"]
                       if rel.endswith("/node_modules") and rel.split("/")[2] != "web"})
    if profiles:
        say("import.profile_plugins", names=", ".join(profiles))
    say("import.report", report=report["report"])
    return 0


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
    global _LANGUAGE
    _tolerant_output()
    _LANGUAGE = detect_language(dict(os.environ))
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
    parser.add_argument("--import-data", metavar="PATH", help="import the user data of an older OS Optics (its folder, "
                        "its data folder or its OSO_DATA_DIR) into this one, then exit")
    parser.add_argument("--data-dir", metavar="DIR", help="the data folder to use (instead of OSO_DATA_DIR, the "
                        "desktop app's per-user folder or the data folder beside this launcher)")
    parser.add_argument("--desktop", action="store_true", help="use the desktop app's data folder (default: the per-"
                        "user application data folder); with --import-data, also map the web workbench's settings "
                        "into the desktop app's")
    parser.add_argument("--desktop-supervisor", action="store_true", help="for the desktop app: prepare the data "
                        "folder and the Viewer, print OSO_DESKTOP_READY <json>, run until stdin closes")
    parser.add_argument("--parent-origin", help=f"the desktop app's origin the Viewer admits (default "
                        f"{DESKTOP_PARENT_ORIGIN})")
    args = parser.parse_args(argv)
    args.desktop = args.desktop or args.desktop_supervisor
    root = Path(os.environ.get("OSO_ROOT") or Path(__file__).resolve().parents[2])
    if args.data_dir:
        data = Path(args.data_dir).expanduser().resolve()
    elif args.desktop:  # never OSO_DATA_DIR: a portable setting must not redirect the desktop app
        data = default_desktop_data(dict(os.environ)).resolve()
    else:
        data = Path(os.environ["OSO_DATA_DIR"]).resolve() if os.environ.get("OSO_DATA_DIR") else None
    bundle = Bundle(root, data)
    if __name__ == "__main__":  # this process, not a test that imports the module
        own_bytecode(bundle)
    try:
        if args.desktop and _same_or_nested(bundle.data, root):
            raise LaunchError("DESKTOP_DATA_IN_INSTALL", f"the desktop data folder {bundle.data} lies in the "
                              f"installed program folder {root}, which an update or uninstall replaces")
        if sys.platform == "win32":
            check_windows_paths(bundle, long_paths_enabled())
        if args.desktop_supervisor:
            return desktop_supervisor(bundle, args)
        if args.print_env:
            print(json.dumps(bundle.environment(), indent=1, sort_keys=True))
            return 0
        if args.check:
            return check(bundle)
        if args.import_data:
            return import_data(bundle, Path(args.import_data), desktop=args.desktop)
        if args.headless:
            return headless(bundle, args, rest)
        args.no_browser = args.no_browser or args.exit_after_ready
        return launch(bundle, args)
    except LaunchError as exc:
        print(error_report(exc.code, str(exc), exc.details, _logs_folder(bundle), values=exc.values), file=sys.stderr,
              flush=True)
        if args.desktop_supervisor:
            desktop_error(exc.code, str(exc), exc.values)
        return 3
    except OSError as exc:
        # the exit code of the traceback this replaces; the error and its type stay on the technical line
        code = "MISSING_FILE" if isinstance(exc, FileNotFoundError) else "OS_ERROR"
        print(error_report(code, f"{type(exc).__name__}: {exc}", _keep_traceback(bundle), _logs_folder(bundle)),
              file=sys.stderr, flush=True)
        if args.desktop_supervisor:
            desktop_error(code, f"{type(exc).__name__}: {exc}")
        return 1


def desktop_error(code: str, technical: str, values: dict | None = None) -> None:
    """The machine-readable failure line of --desktop-supervisor (stdout): ``OSO_DESKTOP_ERROR <json>`` with the error
    code, the technical message and the plain-words what and hint in the message language."""
    what, hint = error_texts(code)
    values = dict(values or {})
    values.setdefault("check", launcher_command())
    print("OSO_DESKTOP_ERROR " + json.dumps({"schema": "os-optics-agent.desktop-error", "code": str(code),
                                             "message": technical, "lang": current_language(),
                                             "what": message(what, **values), "hint": message(hint, **values)},
                                            sort_keys=True, ensure_ascii=False), flush=True)


def check_windows_paths(bundle: Bundle, long_paths: bool) -> None:
    """The Windows path checks of a start: the bundle folder within the budget its measured depth leaves
    (windows_root_problem), a separate data folder within its own (windows_data_problem)."""
    measured = bundle_measurements(bundle.root)
    problem = windows_root_problem(bundle.root, long_paths, measured.get("max_relative_path"),
                                   shipped=lambda: shipped_files(bundle.root))
    if problem is None and not long_paths and Path(bundle.data) != Path(bundle.root) / "data":
        rough = windows_data_limit(None, measured.get("max_relative_path"))
        if len(str(bundle.data)) > rough:  # only then is the exact depth below data/ worth reading
            problem = windows_data_problem(bundle.data, bundle.root, long_paths, data_relative_depth(bundle.root),
                                           measured.get("max_relative_path"))
    if problem is not None:
        raise problem


def _keep_traceback(bundle: Bundle) -> str:
    """Keep the stack trace of the error being handled: appended to launcher.log in the logs folder, beside
    viewer.log and workbench.log, when that folder exists and is writable (the report already names the folder);
    otherwise it is returned, to be printed as the report's details."""
    trace = redact_token(traceback.format_exc()).rstrip()
    logs = _logs_folder(bundle)
    if logs is not None:
        try:
            with open(logs / "launcher.log", "a", encoding="utf-8", errors="replace") as log:
                log.write(f"[launcher] {time.strftime('%Y-%m-%d %H:%M:%S')}\n{trace}\n")
            return ""
        except OSError:
            pass
    return trace


def _logs_folder(bundle: Bundle) -> Path | None:
    logs = bundle.data / "oso" / "logs"
    return logs if logs.is_dir() else None


if __name__ == "__main__":
    sys.exit(main())
