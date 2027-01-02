"""OS Optics launcher: starts the Viewer and the private runtime with the OS Optics workbench.

The platform scripts (launch.sh, launch.command, launch.cmd) clear PYTHONHOME and PYTHONPATH, merge the proxy bypass
list and run this file with the bundled Python (``python -I``). It uses only the standard library, plus the bundled
os-optics-kit for the Viewer's instance check.

    launch.sh [--workspace DIR] [--no-browser] [--lan-only]      start OS Optics (default)
    launch.sh --check                                            verify the installation (SHA256SUMS, versions)
    launch.sh --print-env                                        print the child environment as JSON and exit
    launch.sh --print-paths [--workspace DIR]                    print where the user's files are kept, as JSON
    launch.sh --exit-after-ready                                 start, verify the Viewer and workbench, stop, exit 0
    launch.sh --headless [OPTIONS] TASK                          run one OS Optics task without a workbench
    launch.sh --import-data OLD [--desktop]                      import the user data of an older OS Optics, then exit
                    [--import-conversations-from DIR]            also continue conversations started in DIR here
    python -I -B oso_launcher.py --desktop-supervisor            for the desktop app: OSO_DESKTOP_READY <json>, then
                    [--data-dir D] [--parent-origin dsh-app://app]   keep the Viewer until stdin closes

The desktop app runs the supervisor with ``-B``: Python's interpreter start imports a few modules before this file can
apply its bytecode rule (own_bytecode), and only -B (or shipped unchecked-hash bytecode) keeps them from being cached
beside the program files of a read-only or signed installation.

Every child process gets the environment of ``child_environment``: OS Optics-owned DSH_HOME, DSH_AGENTS_HOME, TMPDIR,
XDG_*_HOME, npm user configuration, CLAUDE_CONFIG_DIR, CODEX_HOME and KIMI_CODE_HOME (FOREIGN_HOMES) and (Windows) APPDATA and
LOCALAPPDATA under the data directory, the user's own HOME (USERPROFILE), no inherited DSH_*, npm_config_* or PNPM_* variable, telemetry off, the bundled catalog, no user
site, no package index, the merged NO_PROXY list and no PYTHONHOME. The calling shell and the system settings are
never changed.

The data folder holds two kinds of files (os-optics-agent#15). Product-managed runtime files (``MANAGED_PATHS``) belong
to this version: a separate data folder (OSO_DATA_DIR) gets them refreshed from the bundle when the version changes,
the replaced copies moved to ``oso/backup/<n>/``. Everything else is the user's and is never overwritten. The
official skills live in ``app/skills`` (``DSH_BUNDLED_SKILL_DIR``), outside the data folder; ``--import-data`` copies
the user's files of an older OS Optics into this one. A separate DeepSeek Harness installation (``~/.dsh``,
``~/.agents``) is never read or changed, unless the home folder is itself a git repository: a project folder in it
without a repository of its own then has the home folder as its shared project root, whose ``AGENTS.md``,
``.dsh/skills`` and ``.agents/skills`` every agent tool reads as the project's (warn_home_repository). ``USER_SPACE``
lists where each kind of the user's assets lives (data folder, project folder, program folder), who owns it and what an
upgrade does with it; ``--print-paths`` prints it resolved.
"""
from __future__ import annotations

import sys

if __name__ == "__main__":  # nothing is written beside the program files before main() knows the data folder
    sys.dont_write_bytecode = True  # (own_bytecode); compiling the few modules imported until then takes ~0.1 s

import argparse  # noqa: E402 - after the bytecode rule above, which applies to every import
import base64
import calendar
import contextlib
import filecmp
import functools
import hashlib
import ipaddress
import itertools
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
HEADLESS_PATCH = "os-optics-headless.patch.yml"
HEADLESS_DRIVER = "os-optics-headless.mjs"
DEFAULT_CONTRACT = {
    "set": {"DSH_TELEMETRY_DISABLED": "1", "DSH_TELEMETRY_MODE": "DISABLED"},
    "unset": ["DSH_PERMISSION_MODE", "DSH_TELEMETRY_OTLP_URL", "DSH_PRODUCT_ANALYTICS_OTLP_URL", "PI_CACHE_RETENTION",
              "XDG_RUNTIME_DIR"],
    "overlays": {"common": ["os-optics.patch.yml"], "headless": [HEADLESS_PATCH],
                 "gui": ["os-optics-gui.patch.yml", "os-optics-team-gui.patch.yml"],
                 "lanOnly": ["lan-only.patch.yml"], "lanOnlyGui": ["lan-only-gui.patch.yml"]},
    "overlayOrder": ["common", "headless", "gui", "lanOnly", "lanOnlyGui"],
}
#: Variables a caller's shell could use to redirect the bundled runtimes; never inherited by OS Optics children.
SCRUBBED = ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONEXECUTABLE", "PYTHONPYCACHEPREFIX",
            "VIRTUAL_ENV", "CONDA_PREFIX", "NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS_OVERRIDE",
            "DSH_CLIENT_BUILD_PROFILE",
            # the launch scripts' own choice of this OS Optics (launch.sh/launch.cmd set OSO_ROOT for their process;
            # launch.cmd also leaves OSO_DATA) and a portable data folder: a child that starts another OS Optics, or a
            # desktop app started from such a shell, must find its own folders, never this one's (os-optics-agent C1)
            "OSO_ROOT", "OSO_DATA_DIR", "OSO_DATA")
#: Prefixes of variables through which a separate DeepSeek Harness installation, or the caller's npm and pnpm, could
#: reach the private runtime and its plugin manager (DSH_PROFILE, npm_config_prefix, PNPM_HOME, ...): every inherited
#: one is dropped (case-insensitively); the launcher then sets its own DSH_* values.
SCRUBBED_PREFIXES = ("DSH_", "NPM_CONFIG_", "PNPM_")
#: Variables through which the pinned runtime finds another agent's user configuration when asked to import from it
#: (observed on @deepseek-ai/dsh 0.3.0-rc.2 and 0.4.0-rc.2: client-ui-connectors scanImports/importServers read Claude
#: Code's .claude.json in CLAUDE_CONFIG_DIR, else the home folder, Codex's config.toml in CODEX_HOME, else ~/.codex,
#: and since 0.4.0 Kimi Code's mcp.json in KIMI_CODE_HOME, else ~/.kimi-code; an empty value counts as unset). Each
#: points to a folder of the data folder that OS Optics never fills, so the home folder can stay the user's (workspace
#: choice, ``~``) without exposing those settings. A caller's value is replaced. The 0.4.0 importers of Antigravity
#: (~/.gemini/config/mcp_config.json) and ZCode (~/.zcode/cli/config.json) have no variable of their own: they read
#: under HOME (USERPROFILE), which stays the user's, and only when the user asks for the import.
FOREIGN_HOMES = {"CLAUDE_CONFIG_DIR": "oso/foreign/claude", "CODEX_HOME": "oso/foreign/codex",
                 "KIMI_CODE_HOME": "oso/foreign/kimi-code"}
#: The bytecode cache of a separate data folder (PYTHONPYCACHEPREFIX, see child_environment): short, for MAX_PATH.
PYCACHE_DIR = "pyc"
#: Which OS Optics the Python caches were filled for, and a file of each cache (start_python_caches).
PYTHON_CACHES_RECORD = "oso/python-caches.json"
#: Folders of the bundled Python that no tool imports from; site-packages is its own entry of sys.path.
PYTHON_CACHES_SKIPPED = frozenset({"__pycache__", "site-packages", "test", "tests", "idlelib", "turtledemo", "lib2to3",
                                   "ensurepip", "pip"})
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
#: Linux: a link to the user's own font folder (link_user_fonts), in the children's XDG_DATA_HOME.
USER_FONTS = "xdg/data/fonts"
#: The Kit's user settings file (``os-optics-kit mode``: the design mode, os-optics-agent#12), which the workbench
#: header's Design mode setting also writes: in the data folder, so every upgrade and --import-data keeps it.
KIT_USER_SETTINGS = "oso/settings.json"
#: The Kit looks beside its settings for the user's standalone native material collection.
KIT_MATERIALS = "oso/materials.json"
#: Caller variables that would point the Kit elsewhere or override the user's saved design mode in every child.
KIT_SCRUBBED = ("OS_OPTICS_USER_SKILLS", "OS_OPTICS_USER_SETTINGS", "OS_OPTICS_DESIGN_MODE")
#: Caller variables that would point every child's os-optics-lens at an index of the caller's shell (another
#: installation's, say) instead of the one it ships with: a lens index of the user's own is named in the command that
#: uses it (``--index``, or OS_OPTICS_LENS_INDEX set there), not inherited from the shell that started OS Optics.
LENS_SCRUBBED = ("OS_OPTICS_LENS_INDEX",)
#: Where builds before os-optics-agent#15 installed the official skill, among the user's skills.
LEGACY_SKILL_DIR = "agents/skills"
#: The user's own lens assets in the data folder (os-optics-agent#15): lens records and indexes the user builds with
#: ``os-optics-lens``, used with ``--index`` (or OS_OPTICS_LENS_INDEX); the lens index that ships with the bundled
#: os-optics-lens stays in the program folder and is replaced by every version. Kept and imported like dsh/.
USER_LENS_DIR = "oso/lens"
#: The user space of OS Optics (os-optics-agent#15), one row per kind of asset: where it lives (``scope``: ``user`` in
#: the data folder, ``project`` in a project folder, ``program`` in the OS Optics folder, which a new version
#: replaces), who keeps it (``owner``: ``user``, ``agent`` for what the agent writes on the user's behalf, ``product``
#: for what OS Optics itself writes), what an upgrade does with it (``upgrade``: ``kept``; ``replaced`` by the new
#: version; ``updated``: a new version updates the starter copies of the data folder's workspace that nobody changed,
#: as described in docs/en/upgrade-uninstall.md; ``disposable``, made again as needed), whether ``--import-data`` carries it to a new data folder
#: (``imported``; project folders other than the data folder's workspace are never moved) and what reads it
#: (``loaded_by``: ``runtime``, ``os-optics`` (the workbench plugin only, never a plain DeepSeek Harness), ``kit``,
#: ``lens``, ``every host``, or None). A ``<name>`` in a path is a placeholder. The guides' tables
#: (docs/en/workspace.md, docs/zh-CN/workspace.md) list the same rows; ``--print-paths`` prints them resolved.
#: No row adds a runtime concept: OS Optics keeps no memory, tool or workflow store of its own. What a session
#: remembers is the global instructions (AGENTS.md) and the skills; a private tool or workflow is a skill whose folder
#: holds the scripts and the steps.
USER_SPACE = (
    {"asset": "settings", "scope": "user", "paths": ("dsh/.env", "dsh/profiles/<profile>/cordis.patch.yml",
                                                     KIT_USER_SETTINGS, "oso/lan-model-hosts.txt", "oso/lan-only", "oso/offline"),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "credentials", "scope": "user", "paths": ("dsh/.credentials.yaml",),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "memory", "scope": "user", "paths": ("dsh/AGENTS.md", "agents/AGENTS.md"),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "skills", "scope": "user", "paths": ("dsh/skills/", "agents/skills/"),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "tools", "scope": "user", "paths": ("dsh/skills/<name>/",),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "workflows", "scope": "user", "paths": ("dsh/skills/<name>/SKILL.md",),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "materials", "scope": "user", "paths": (KIT_MATERIALS,),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "kit"},
    {"asset": "lens", "scope": "user", "paths": (USER_LENS_DIR + "/",),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "lens"},
    {"asset": "sessions", "scope": "user", "paths": ("dsh/sessions/", "dsh/storages/", "dsh/attachments/"),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "projects", "scope": "user", "paths": ("workspace/", "dsh/storages/workspace.json"),
     "owner": "user", "upgrade": "kept", "imported": True, "loaded_by": "runtime"},
    {"asset": "design-bindings", "scope": "user", "paths": ("oso/designs/bindings.json",),
     "owner": "product", "upgrade": "kept", "imported": False, "loaded_by": "os-optics"},
    {"asset": "logs", "scope": "user", "paths": ("oso/logs/",),
     "owner": "product", "upgrade": "kept", "imported": False, "loaded_by": None},
    {"asset": "backups", "scope": "user", "paths": ("oso/backup/", "oso/i/"),
     "owner": "product", "upgrade": "kept", "imported": False, "loaded_by": None},
    {"asset": "bookkeeping", "scope": "user", "paths": ("oso/managed.json", "oso/state.json", "oso/tree-stores.json",
                                                        "oso/workspace-locations.json", "oso/python-caches.json"),
     "owner": "product", "upgrade": "kept", "imported": False, "loaded_by": None},
    {"asset": "runtime", "scope": "user", "paths": ("dsh/profiles/web/package.json", "dsh/profiles/web/pnpm-lock.yaml",
                                                    "dsh/profiles/web/node_modules/"),
     "owner": "product", "upgrade": "replaced", "imported": False, "loaded_by": "runtime"},
    {"asset": "caches", "scope": "user", "paths": ("tmp/", "mpl/", "pyc/", "xdg/", "appdata/", "localappdata/",
                                                   "oso/run/", "oso/foreign/", "opensci/catalog/"),
     "owner": "product", "upgrade": "disposable", "imported": False, "loaded_by": None},
    {"asset": "official-skills", "scope": "program", "paths": ("app/skills/",),
     "owner": "product", "upgrade": "replaced", "imported": False, "loaded_by": "runtime"},
    {"asset": "official-lens", "scope": "program", "paths": ("runtime/",),
     "owner": "product", "upgrade": "replaced", "imported": False, "loaded_by": "lens"},
    {"asset": "instructions", "scope": "project", "paths": ("AGENTS.md", "CLAUDE.md"),
     "owner": "product", "upgrade": "updated", "imported": None, "loaded_by": "every host"},
    {"asset": "shared-skills", "scope": "project", "paths": (".dsh/skills/", ".agents/skills/"),
     "owner": "user", "upgrade": "kept", "imported": None, "loaded_by": "every host"},
    {"asset": "skills", "scope": "project", "paths": (".os-optics/skills/",),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": "os-optics"},
    {"asset": "task-skills", "scope": "project", "paths": (".os-optics/team/skills/",
                                                           ".os-optics/designs/<name>/team/skills/"),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": "kit"},
    {"asset": "memory", "scope": "project", "paths": (".os-optics/team/", ".os-optics/designs/<name>/team/"),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": "kit"},
    {"asset": "tools", "scope": "project", "paths": (".os-optics/skills/<name>/",),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": "os-optics"},
    {"asset": "workflows", "scope": "project", "paths": (".os-optics/skills/<name>/SKILL.md",),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": "os-optics"},
    {"asset": "design-tree", "scope": "project", "paths": (".os-optics/",),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": "kit"},
    {"asset": "lens", "scope": "project", "paths": ("deliverable/", "results/"),
     "owner": "agent", "upgrade": "kept", "imported": None, "loaded_by": None},
    {"asset": "starter-files", "scope": "project", "paths": ("scripts/", "schemas/", "requirements.txt"),
     "owner": "product", "upgrade": "updated", "imported": None, "loaded_by": None},
    {"asset": "viewer-state", "scope": "project", "paths": (".os-optics/run/", ".os-optics/live/"),
     "owner": "product", "upgrade": "disposable", "imported": None, "loaded_by": "os-optics"},
)
#: Where OS Optics looks for a skill, first match wins (os-optics-harness dsh-plugin-os-optics src/project-skills.ts;
#: the agent preset's own skills come after the project's shared folders and the runtime's built-in skills after the
#: official ones: both live inside the runtime and are not listed here). (source, scope, folder).
SKILL_LOOKUP = (("project-shared", "project", ".dsh/skills"), ("project-shared", "project", ".agents/skills"),
                ("user", "user", "dsh/skills"), ("user", "user", "agents/skills"),
                ("official", "program", "/".join(OFFICIAL_SKILLS)),
                ("project-private", "project", ".os-optics/skills"))
#: Where a plain DeepSeek Harness looks (its own homes ~/.dsh and ~/.agents): never .os-optics/skills, which only the
#: OS Optics workbench plugin reads, and never the OS Optics data folder.
PLAIN_DSH_SKILL_LOOKUP = (("project-shared", "project", ".dsh/skills"), ("project-shared", "project", ".agents/skills"),
                          ("dsh-user", "home", ".dsh/skills"), ("dsh-user", "home", ".agents/skills"))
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
#: The text files that keep the runtime from starting, or silently lose the user's choices, once a power loss has left
#: them without their text (lost_text; move_lost_files_aside).
TEXT_FILES = ("dsh/.env", "dsh/.credentials.yaml", "dsh/profiles/*/cordis.patch.yml", "dsh/storages/*.json",
              KIT_USER_SETTINGS, "oso/lan-model-hosts.txt", "oso/designs/bindings.json")
#: The suffix of a refresh's staged copy, beside the path it replaces.
STAGED_SUFFIX = ".new-oso"
#: What the data folder last received of MANAGED_PATHS (version and fingerprint) and the official skills it has seen.
MANAGED_RECORD = "oso/managed.json"
#: The parts of an older data folder that --import-data copies (files, or folders with everything below them)...
IMPORT_ROOTS = ("dsh", "agents", "workspace", "oso/lan-model-hosts.txt", "oso/lan-only", "oso/offline", KIT_USER_SETTINGS,
                KIT_MATERIALS, USER_LENS_DIR)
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
#: Each import's journal (oso/i/<n>/placing.jsonl): one JSON line per change to the data folder, written before the
#: change (undo_import_files reads it through journal_changes when an import was stopped).
IMPORT_JOURNAL = "placing.jsonl"
BACKUP_DIR = "oso/backup"
#: The most a refresh or an import adds to a path of the data folder: a backup (oso/backup/<n>/, three digits), which
#: is longer than an import folder (oso/i/<n>/s/) and a staged copy's suffix (.new-oso).
DATA_PATH_EXTRA = len("oso/backup/999/")
#: How the plugin's Host learns which shell runs it and where its data folder is (in-app import, C3): the desktop app
#: (``desktop``: the supervisor relaunches the app for a request) or a portable start (``portable``: a request is
#: honoured at the next start). Set in every child environment; an inherited value is replaced.
SHELL_ENV = "OS_OPTICS_SHELL"
DATA_DIR_ENV = "OS_OPTICS_DATA_DIR"
SHELLS = ("desktop", "portable")
#: Where the launcher records the folders the data folder's own workspace (``<data>/workspace``) has had: a moved
#: OS Optics folder leaves absolute paths of its earlier places in the runtime's workspace list, which --import-data
#: rewrites to the new place.
WORKSPACE_LOCATIONS = "oso/workspace-locations.json"
WORKSPACE_LOCATIONS_KEPT = 20
#: The runtime's workspace list (@deepseek-ai/dsh-workspace, storage unit "workspace" of dsh-storage-json): absolute,
#: realpath-canonical workspace paths and the Sessions each one owns. Format version 2, observed on dsh 0.2.2-rc.5 and
#: 0.3.0-rc.2 (packages/workspace/workspace/src/spec.ts); --import-data rewrites and merges only a version it knows.
WORKSPACE_STORAGE = "dsh/storages/workspace.json"
#: Version 2 records name their folder (``path``); since @deepseek-ai/dsh 0.4.0 (version 3) a record names its default
#: environment (``defaultEnvironmentId``, in the ``environments`` table), whose first resource is the folder, and the
#: runtime still reads a version 2 record there and rewrites it at its next start.
WORKSPACE_STORAGE_VERSIONS = (2, 3)
#: A copy of a version 2 workspace list, kept before the runtime's first start rewrites it to version 3: OS Optics
#: 1.2.0 (dsh 0.3) refuses a version 3 list (version-mismatch) and then starts no workspace service, so going back on
#: the same data folder restores this copy (docs/en/upgrade-uninstall.md "Going back"). In oso/backup/, with the
#: other backups: never imported, refreshed before runtime startup whenever the version 2 list differs
#: (keep_workspace_list_before_the_runtime).
WORKSPACE_STORAGE_V2_BACKUP = f"{BACKUP_DIR}/workspace-v2.json"
#: The desktop profile of the runtime: ``$DSH_HOME/profiles/desktop`` (upstream apps/desktop src/paths.ts,
#: resolveDesktopPaths, observed at dsh-v0.2.2-rc.5 and dsh-v0.3.0-rc.2). Its cordis.patch.yml is the profile's user
#: layer, where the portable web profile keeps the Models settings, the design mode and the default preset.
DESKTOP_PROFILE = "desktop"
WEB_PROFILE_PATCH = "dsh/profiles/web/cordis.patch.yml"
DESKTOP_PROFILE_PATCH = f"dsh/profiles/{DESKTOP_PROFILE}/cordis.patch.yml"
#: The desktop app's origin (Electron's privileged dsh-app scheme): the parent the Viewer must admit by default, and
#: exactly that one (C2): a Kit that accepts the exact custom-scheme origin is given it, and so is the Viewer when no
#: Kit can be asked (kit_parent_origin). Only a Kit whose grammar refuses it (os-optics-kit 0.8.0, Kit 885b6ed and
#: older) gets the scheme source ``dsh-app:``, the one form such a Kit offers.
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
#: The starter files that OS Optics 1.0.0 to 1.2.0 shipped, {path: starter_digest of each version}. Those versions kept
#: no record of what they copied into data/workspace; later ones do (managed.json ``starter``), so this list is
#: complete and no later release adds to it.
EARLY_STARTER_FILES = {
    ".claude/hooks/ask_gate.py": ("403c58607aceee00", "a66d23fada5ffdde"),
    ".claude/settings.json": ("27aa4c5964f873f2",),
    ".gitignore": ("eadad262f125b1cf", "ea8f68199f6467e7"),
    "AGENTS.md": ("43b39a4082ed4740", "716f38ac15b56322", "500cb27b3d266981"),
    "CLAUDE.md": ("85171b27337e43a7", "4a2bba5c9c702fc3", "cde21fa4b57f8e76"),
    "README.md": ("1a7c7e77c66ea8ca", "1e8c107fb21f1811"),
    "requirements.txt": ("bf48d76fc3246e9f", "ff5ceb98ffe537d6", "8144fd984240c8ee"),
    "schemas/outcome.v1.schema.json": ("2372a194334c562c",),
    "schemas/outcome.v2.schema.json": ("ff5aab1c1596fab6", "ca55be46ecedb724"),
    "scripts/_common.py": ("69625b66e421ea9b", "2a4d88f88be7b54a"),
    "scripts/evaluate.py": ("a8bf6225c112915c",),
    "scripts/merit.py": ("a67f8ee42d13ebea",),
    "scripts/outcome.py": ("e0cd82af3bb3de33", "2fe4bb9ac45f0810", "9fe33902c52a6d61"),
    "scripts/post.py": ("856fbc7c8b12624c",),
    "scripts/sweep.py": ("a8c5c8cbc56c96a8",),
}
#: The other starter scripts import it: they are updated only together with it.
STARTER_COMMON = "scripts/_common.py"
#: Running headless profiles record themselves here (oso/run/headless-<pid>.json), so that a refresh or an import
#: waits for them as for a workbench start (oso/run/launcher.json). The run touches its record every
#: HEADLESS_HEARTBEAT_S. A record names its process exactly (own_record); one of an earlier version, which does not,
#: counts as left over when it was not touched for HEADLESS_STALE_S (its process ID may belong to another program by
#: now). The next start removes the records of processes that are gone (forget_ended_runs).
HEADLESS_RECORD = "headless-{pid}.json"
HEADLESS_HEARTBEAT_S = 60.0
HEADLESS_STALE_S = 600.0
#: The lock that refreshes, retirements and imports hold (oso/run/data.lock, created exclusively): a start holds it
#: until it has recorded itself (launcher.json, or a headless record), so that two starts, or an import and a start,
#: never both change the data folder. A lock whose process is gone, or older than DATA_LOCK_STALE_S, was left by a
#: crash; one that names no process is stale after DATA_LOCK_UNNAMED_STALE_S.
DATA_LOCK = "data.lock"
#: The Viewer, workbench and headless runtime a launcher starts, one record each (record_runtime), so the next start can
#: stop one whose launcher was ended without its cleanup (stop_left_children).
CHILD_RECORD = "child-{pid}.json"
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


#: The program folder when the desktop app started this launcher (main() sets it): the app has no folder with launch
#: files that the person knows, and a check without --desktop reads the data folder of a portable installation.
_desktop_root: Path | None = None


def launcher_command() -> str:
    """How a person runs this installation's launcher, for the "what to try" hints."""
    if _desktop_root is not None:
        return f'"{_desktop_root / _launch_script()}" --desktop'
    return _launch_script()


def _launch_script() -> str:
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
        "running_workspace": "The link opens the workspace {workspace} in it.",
        "step.other_start": "{product} is already starting from this folder; waiting for it...",
        "stop_hint": "Press Ctrl+C to stop OS Optics.",
        "headless.help": "OS Optics uses its bundled DSH and private data. Place --data-dir, --workspace and "
                         "--lan-only before --headless. Set OS_OPTICS_FAREMA for an ablation.",
        "viewer_not_started": "The 3D viewer could not start ({reason}). {product} goes on without it and tries again "
                              "by itself, less and less often. [{code}]",
        "viewer.project_unread": "{path} is not an OS Optics Project that can be read ({why}), so the 3D viewer opens "
                                 "with an example instead. The file was not changed.",
        "viewer_restart": "The Viewer stopped; restarting it.",
        "viewer_restart_failed": "The 3D viewer could not be restarted ({reason}). Everything else goes on without it; "
                                 "{product} tries again by itself, less and less often. [{code}]",
        "viewer_back": "The 3D viewer runs again.",
        "workbench_stopped": "The workbench stopped by itself (exit code {code}), so {product} ends. Start {product} "
                             "again to go on; the end of {log} may say why.",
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
        "WORKBENCH_FAILED.hint": "run {check} --check to verify the installation, then look at workbench.log in "
                                 "the logs folder. Extracting the archive again into a new folder often helps.",
        "WORKBENCH_ORIGIN.what": "the workbench answered on an unexpected address.",
        "WORKBENCH_ORIGIN.hint": "start OS Optics again; if it keeps happening, report it with the logs.",
        "TREE_STORE.what": "the workspace's design history (its .os-optics folder) could not be opened.",
        "TREE_STORE.hint": "make sure the workspace folder is yours and writable. A workspace from a newer OS Optics "
                           "needs that version; or start with another workspace (--workspace DIR).",
        "VIEWER_INPUT.what": "the 3D viewer's starting design could not be prepared.",
        "VIEWER.what": "the 3D viewer did not start or could not be verified.",
        "VIEWER.hint": "start OS Optics again. If it keeps happening, check that the workspace folder is yours and "
                       "writable, run {check} --check, and look at viewer.log in the logs folder.",
        "EMBED.what": "the 3D viewer could not open its private local connection.",
        "EMBED.hint": "check that no firewall or security software blocks 127.0.0.1 and that the workspace folder is "
                      "yours, then start OS Optics again.",
        "OS_ERROR.what": "a file or folder could not be read or written.",
        "OS_ERROR.hint": "check that the OS Optics folder and the workspace are yours, writable and not full, then "
                         "start OS Optics again.",
        "DATA_FOLDER.what": "the data folder {folder} cannot be written.",
        "DATA_FOLDER.hint": "OS Optics keeps your settings and conversations there. If it is on a drive or network share "
                            "that is not connected, connect it; otherwise make sure the folder is yours, writable and "
                            "its disk not full. OSO_DATA_DIR or --data-dir, when used, says where it is. Then start "
                            "OS Optics again.",
        "WORKSPACE_MISSING.what": "the workspace folder {folder} is not there.",
        "WORKSPACE_MISSING.hint": "if it is on a drive or network share that is not connected, connect it; if you moved "
                                  "or renamed the folder, name its new place. Your conversations are kept. For a new, "
                                  "empty workspace there, create the folder first. Without --workspace, OS Optics "
                                  "starts with its own workspace.",
        "MISSING_FILE.what": "a file that OS Optics needs is missing.",
        "MISSING_FILE.hint": "run {check} --check to list missing or changed files, then extract the whole archive "
                             "again into a new folder.",
        "UNKNOWN.what": "an unexpected problem stopped the start.",
        "UNKNOWN.hint": "run {check} --check to verify the installation, then look at the logs.",
        "data.lost_files": "{product}: these files had lost their content, as after a power loss: {paths}. They were "
                           "moved to {backup} and new ones are used. Check the models, API keys and design mode in "
                           "Settings.",
        "data.workspace_backup": "{product}: a copy of the workspace list as OS Optics 1.2.0 and earlier read it is "
                                 "in {backup}. To go back to such a version with this data folder, copy it over "
                                 "{path} first.",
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
        "data.starter_updated": "{product}: these files of the workspace, unchanged since an earlier version put them "
                                "there, were updated for this version: {paths}. The old ones are in {backup}.",
        "data.starter_kept": "{product}: these files of the workspace were not updated or added for this version, "
                             "because you changed them or a script they need: {paths}. This version's own are in {folder}.",
        "data.starter_failed": "{product}: not all files of the workspace's scripts and instructions could be updated "
                               "for this version ({error}); this is tried again at the next start.",
        "data.starter_deferred": "{product}: another start uses this data folder, so the workspace's scripts and "
                                 "instructions are updated at the next start.",
        "paths.home_repository": "the home folder {home} is a git repository and {project} has none of its own, so "
                                 "every agent tool, OS Optics included, reads {home}'s AGENTS.md, .dsh/skills and "
                                 ".agents/skills as this project's shared files",
        "paths.home_repository_start": "{product}: your home folder {home} is a git repository and the workspace "
                                       "{project} has none of its own, so this project's sessions also read "
                                       "{home}'s AGENTS.md, .dsh/skills and .agents/skills as its shared files "
                                       "(as every agent tool does). Run 'git init' in the workspace to keep them "
                                       "apart.",
        "data.skill_user_copy": "{product}: your own copy of the skill {names} ({paths}) is used instead of the "
                                "official one, and upgrades do not update it. Rename or remove it to use the official "
                                "skill.",
        "data.shared": "{product}: other accounts on this computer can read the API keys and sign-ins {product} saves "
                       "in {folder} (readable by: {who}). This does not stop {product}, which changes no permissions "
                       "itself. To keep them private, keep the data folder inside your own user profile, as the "
                       "desktop app's default %LOCALAPPDATA%\\OS Optics is, or remove the read access of the other "
                       "accounts in the Security tab of the folder's Properties.",
        "data.shared_posix": "{product}: other accounts on this computer can read the API keys and sign-ins {product} "
                             "saves in {file} (permissions {mode}). This does not stop {product}, which changes no "
                             "permissions itself. To keep them private, run: chmod 600 \"{file}\"",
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
        "import.workspaces": "Workspace entries of folders that no longer exist ({old}) were joined with the "
                             "folder each became; duplicate entries merged: {merged}.",
        "import.sessions_moved": "{count} conversations were started in the older folder. They stay exactly as they "
                                 "were, under the workspace \"{title}\". When OS Optics starts, each one is "
                                 "continued in this workspace as a new conversation that carries its whole history, "
                                 "and the older one is archived (sidebar, Archived). Continue here does the same "
                                 "for any that is not. The older folder is only read, never changed.",
        "import.sessions_listed": "{count} conversations were started in the older folder. They stay exactly as they "
                                  "were, listed under the workspace \"{title}\". Continue here continues one in this "
                                  "workspace as a new conversation that carries its whole history. The older folder "
                                  "is only read, never changed.",
        "import.sessions_listed_only": "{count} conversations are listed under the workspace \"{title}\" of the "
                                       "older folder. Their logs were not found among the older folder's "
                                       "conversations, so they are not continued in this workspace.",
        "import.sessions_no_list": "{count} conversations were started in the older folder, which has no workspace "
                                   "list this version can read. Each one can be continued in this workspace as a new "
                                   "conversation that carries its whole history: when OS Optics starts, or with "
                                   "Continue here. The older folder is only read, never changed.",
        "import.sessions_chosen": "{count} conversations started in the folders you named ({folders}) are continued in "
                                  "this workspace too.",
        "import.sessions_left_out": "{count} conversations of the older folder were left out, because this version's "
                                    "runtime cannot load their logs and could then list no conversation at all: "
                                    "{names}. Copies are in {folder}; the older folder was not changed.",
        "import.sessions_left_out_unread": "{count} conversations of the older folder could not be read from the disk "
                                           "and were left out: {names}. Check that you may read them in the older "
                                           "folder, then import again.",
        "import.sessions_elsewhere": "{count} conversations were copied but no workspace lists them here, because they "
                                     "were started outside the older workspace: {folders}. To continue them in this "
                                     "workspace, import again and add --import-conversations-from with that folder. "
                                     "It carries over their history only and gives no access to the folder.",
        "import.sessions_elsewhere_new": "{count} conversations were started outside the older workspace: {folders}. "
                                         "The workbench lists them under that folder if it still exists; new work "
                                         "there changes that folder. To continue them in this workspace instead, "
                                         "import again and add --import-conversations-from with that folder. It "
                                         "carries over their history only and gives no access to the folder.",
        "import.older_records": "The workspace \"{title}\" is the older folder's own. Work on in this workspace: a new "
                                "conversation started in that entry would write into the older folder.",
        "import.older_workspace_title": "{title} (older OS Optics folder)",
        "import.live": "Live history of the older folder added to this workspace: {count} designs ({names}).",
        "import.live_conflicts": "Live designs with the same name but other runs are here already, so the older "
                                 "folder's were kept in {folder}: {names}",
        "import.live_not_carried": "Live history of {count} designs belongs to folders outside the older workspace, "
                                   "so it was not added here; it stays in {folder}: {names}",
        "import.live_duplicates": "Folders of the older workspace had Live designs of the same name; the one changed "
                                  "last was added here and the others were kept in {folder}: {names}",
        "import.live_earlier_layout": "Live records of {count} folders were written by a Kit older than OS Optics "
                                      "1.0, which this version does not show; they stay in {folder}.",
        "import.routes": "Model routes of the older folder added beside this folder's own: {ids}.",
        "import.routes_conflicts": "Model routes this folder already has with other settings kept this folder's "
                                   "settings: {ids}. The older folder's are in {folder}.",
        "import.default_model": "This folder's default model {kept} stays; the older folder used {older}. Choose it in "
                                "Models (or Use the older folder's model) if you want it.",
        "import.route_keys": "These imported model routes have no API key here yet (none saved for them, and no "
                             "variable of that name is set): {routes}. Add the key in Models.",
        "import.interrupted": "Import {import_id} was stopped before it finished (the app was closed or stopped while "
                              "it ran). Everything it had put in this folder was taken out again, so nothing here "
                              "changed; start the import again.",
        "import.rollback_resumed": "Undoing import {import_id} was stopped before it finished; it is finished now.",
        "import.request_invalid": "The import request could not be read ({reason}); nothing was imported. It was moved "
                                  "to {path}.",
        "import.deferred": "{product}: another start uses this data folder, so the requested import waits for a start "
                           "that has the folder to itself.",
        "import.failed": "The import did not run, and nothing in this folder changed [{code}]: {message}",
        "import.rolled_back": "Import {import_id} was undone: {removed} imported files removed, {restored} earlier "
                              "copies put back.",
        "import.rollback_kept": "Files changed since the import were kept as they are (their earlier copies stay in "
                                "the import's r/ folder): {paths}",
        "import.rollback_routes": "Model routes the import added and nobody changed were taken out of the settings "
                                  "that changed since: {ids}.",
        "import.rollback_default_model": "The default model for new chats used what the undo took out ({older}), so "
                                         "it is {kept} again, as before the import.",
        "import.rollback_default_model_cleared": "The default model for new chats used what the undo took out "
                                                 "({older}); this folder had none before the import, so the app's own "
                                                 "default applies again.",
        "import.rollback_default_model_unusable": "The default model for new chats ({older}) cannot be used after the "
                                                  "undo (its route or key came from the import) and the one before "
                                                  "the import cannot be used either; choose a model in Models.",
        "import.rollback_failed": "The import could not be undone [{code}]: {message}",
        "import.workspaces_unknown": "The workspace list ({path}) has a format this version does not know, so its "
                                     "folder paths were not updated; choose the workspace again with Choose workspace.",
        "import.desktop": "Settings of the web workbench that the desktop app did not have were copied into its "
                          "settings ({profile}): {ids}.",
        "import.desktop_conflicts": "{count} desktop settings differ from the web workbench's and were kept as they "
                                    "are; the web workbench's are in {folder}: {ids}",
        "import.desktop_skipped": "Settings that only apply to the web workbench were not copied to the desktop app: "
                                  "{ids}",
        "import.desktop_unread": "The web workbench's settings file ({path}) could not be read entry by entry, so it "
                                 "was not copied into the desktop app; set the models again in the desktop app.",
        "import.settings_added": "Settings of the older folder that this folder did not have were added to its "
                                 "settings ({profile}): {ids}.",
        "import.settings_conflicts": "{count} settings of the older folder differ from this folder's; this folder's "
                                     "were kept, and the older folder's are in {folder}: {ids}",
        "import.settings_unread": "The older folder's settings file ({path}) could not be read entry by entry, so it "
                                  "was kept whole in the import's c/ folder; this folder's settings did not change.",
        "import.design_mode_kept": "Design mode: this folder's ({mode}) stays; the older folder used {older}.",
        "import.design_mode_older": "Design mode: {mode}, the older folder's (this folder had not chosen one).",
        "design_mode.autonomous": "Autonomous",
        "design_mode.user-directed": "User-directed",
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
        "DESKTOP_RUNNING.what": "the OS Optics desktop app is open and uses this data folder.",
        "DESKTOP_RUNNING.hint": "go on in the desktop app, or quit it first and then start OS Optics again.",
        "IMPORT_FAILED.what": "the import stopped before it finished; what it had put in place was taken back, so this "
                              "folder is as it was.",
        "IMPORT_FAILED.hint": "fix the cause shown below (often a full disk or a file in use), then run the same "
                              "import again.",
        "IMPORT_REQUEST_INVALID.what": "the in-app import request could not be read.",
        "IMPORT_REQUEST_INVALID.hint": "start the import again from OS Optics.",
        "IMPORT_ROLLBACK_UNAVAILABLE.what": "there is no completed import to undo.",
        "IMPORT_ROLLBACK_UNAVAILABLE.hint": "only an import that completed, and was not undone already, can be undone.",
        "IMPORT_ROLLBACK_NOT_LATEST.what": "only the latest import can be undone.",
        "IMPORT_ROLLBACK_NOT_LATEST.hint": "undo the latest import first, then the earlier one.",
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
        "running_workspace": "打开的链接会在其中显示工作区 {workspace}。",
        "step.other_start": "{product} 正在从此文件夹启动，正在等待其完成……",
        "stop_hint": "按 Ctrl+C 停止 OS Optics。",
        "headless.help": "OS Optics 使用内置 DSH 和独立数据目录。请把 --data-dir、--workspace、--lan-only 放在 "
                         "--headless 前。消融实验可设置 OS_OPTICS_FAREMA。",
        "viewer_not_started": "3D 查看器无法启动（{reason}）。{product} 在没有查看器的情况下继续运行，并会自动重试，间隔逐渐加长。"
                              "[{code}]",
        "viewer.project_unread": "{path} 不是可以读取的 OS Optics 项目（{why}），因此 3D 查看器先打开一个示例。该文件没有改动。",
        "viewer_restart": "3D 查看器已停止，正在重新启动。",
        "viewer_restart_failed": "3D 查看器无法重新启动（{reason}）。其余功能继续运行；{product} 会自动重试，间隔逐渐加长。"
                                 "[{code}]",
        "viewer_back": "3D 查看器已恢复运行。",
        "workbench_stopped": "工作台自行停止（退出代码 {code}），{product} 随之结束。请重新启动 {product} 以继续；原因可能记录在 "
                             "{log} 的末尾。",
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
        "DATA_FOLDER.what": "数据文件夹 {folder} 无法写入。",
        "DATA_FOLDER.hint": "OS Optics 把你的设置和对话保存在这里。如果它位于尚未连接的磁盘或网络共享上，请先连接；否则请确认该文件夹属于你、可写且磁盘未满。"
                            "如果使用了 OSO_DATA_DIR 或 --data-dir，它的位置由该设置决定。然后重新启动 OS Optics。",
        "WORKSPACE_MISSING.what": "工作区文件夹 {folder} 不存在。",
        "WORKSPACE_MISSING.hint": "如果它位于尚未连接的磁盘或网络共享上，请先连接；如果你移动或重命名了该文件夹，请指定它的新位置。你的对话都会保留。"
                                  "如果要在那里新建一个空工作区，请先创建该文件夹。不带 --workspace 时，OS Optics 使用自己的工作区启动。",
        "MISSING_FILE.what": "缺少 OS Optics 需要的文件。",
        "MISSING_FILE.hint": "运行“{check} --check”列出缺失或被修改的文件，然后把完整的压缩包重新解压到一个新文件夹。",
        "UNKNOWN.what": "启动被一个意外问题中止。",
        "UNKNOWN.hint": "运行“{check} --check”校验安装文件，然后查看日志。",
        "data.lost_files": "{product}：以下文件的内容已丢失（断电后可能出现这种情况）：{paths}。它们已移到 {backup}，并改用新文件。请在"
                           "“设置”中检查模型、API 密钥和设计模式。",
        "data.workspace_backup": "{product}：已将 OS Optics 1.2.0 及更早版本可读的工作区列表另存一份到 {backup}。"
                                 "若要在此数据文件夹上回退到这些版本，请先用它覆盖 {path}。",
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
        "data.starter_updated": "{product}：工作区中的以下文件自旧版本放入后未被修改，现已更新到本版本：{paths}。旧文件保存在 {backup}。",
        "data.starter_kept": "{product}：工作区中的以下文件没有更新到本版本或没有加入，因为你修改过它们，或修改过它们所需的脚本：{paths}。"
                             "本版本自带的文件在 {folder}。",
        "data.starter_failed": "{product}：工作区的脚本和说明未能全部更新到本版本（{error}）；下次启动时会再试。",
        "data.starter_deferred": "{product}：另一个实例正在使用此数据文件夹，工作区的脚本和说明将在下次启动时更新。",
        "paths.home_repository": "主文件夹 {home} 本身是 git 仓库，而 {project} 没有自己的仓库，因此包括 OS Optics 在内的"
                                 "每个智能体工具都会把 {home} 的 AGENTS.md、.dsh/skills 和 .agents/skills 当作本项目的共享文件读取",
        "paths.home_repository_start": "{product}：你的主文件夹 {home} 本身是 git 仓库，而工作区 {project} 没有自己的仓库，"
                                       "因此本项目的会话也会把 {home} 的 AGENTS.md、.dsh/skills 和 .agents/skills "
                                       "当作共享文件读取（每个智能体工具都是如此）。在工作区中运行 'git init' 可将两者分开。",
        "data.skill_user_copy": "{product}：正在使用你自己的技能副本 {names}（{paths}），而不是官方技能，升级不会更新它。"
                                "如需使用官方技能，请将其重命名或删除。",
        "data.shared": "{product}：这台电脑上的其他账户可以读取 {product} 保存在 {folder} 中的 API 密钥和登录信息"
                       "（可读取者：{who}）。这不会阻止 {product} 运行，{product} 也不会自行更改权限。要让它们保持私密，"
                       "请把数据文件夹放在你自己的用户配置文件夹中（桌面应用默认的 %LOCALAPPDATA%\\OS Optics 就是"
                       "这样），或在该文件夹“属性”的“安全”选项卡中去掉其他账户的读取权限。",
        "data.shared_posix": "{product}：这台电脑上的其他账户可以读取 {product} 保存在 {file} 中的 API 密钥和登录信息"
                             "（权限 {mode}）。这不会阻止 {product} 运行，{product} 也不会自行更改权限。要让它们保持"
                             "私密，请运行：chmod 600 \"{file}\"",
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
        "import.workspaces": "已不存在的文件夹（{old}）的工作区条目已并入它们各自现在的文件夹；合并了 {merged} 个重复条目。",
        "import.sessions_moved": "有 {count} 个对话是在旧文件夹中开始的。它们保持原样，属于工作区“{title}”。OS Optics "
                                 "启动时，会在本工作区中把每个对话继续为一个带有完整历史的新对话，并将原对话归档（侧栏“已归档”）；"
                                 "尚未继续的对话可以用“在这里继续”继续。旧文件夹只会被读取，不会被修改。",
        "import.sessions_listed": "有 {count} 个对话是在旧文件夹中开始的。它们保持原样，列在工作区“{title}”下。用“在这里继续”"
                                  "可以在本工作区把其中一个对话继续为一个带有完整历史的新对话。旧文件夹只会被读取，不会被修改。",
        "import.sessions_listed_only": "旧文件夹的工作区“{title}”下列有 {count} 个对话。在旧文件夹的对话记录中没有找到它们的日志，"
                                       "因此它们不会在本工作区中继续。",
        "import.sessions_no_list": "有 {count} 个对话是在旧文件夹中开始的。旧文件夹没有本版本可读取的工作区列表。"
                                   "每个对话都可以在本工作区继续为一个带有完整历史的新对话：在 OS Optics 启动时，或使用“在这里继续”。"
                                   "旧文件夹只会被读取，不会被修改。",
        "import.sessions_chosen": "在你指定的文件夹（{folders}）中开始的 {count} 个对话也会在本工作区中继续。",
        "import.sessions_left_out": "旧文件夹中有 {count} 个对话未放入：本版本的运行时无法加载它们的日志，放入后会导致所有对话都无法列出："
                                    "{names}。副本保存在 {folder}；旧文件夹没有被修改。",
        "import.sessions_left_out_unread": "旧文件夹中有 {count} 个对话无法从磁盘读取，因此未导入：{names}。请确认你有权读取旧文件夹中的"
                                           "这些内容，然后重新导入。",
        "import.sessions_elsewhere": "有 {count} 个对话已复制，但这里没有工作区列出它们，因为它们是在旧工作区之外开始的：{folders}。如需在"
                                     "本工作区继续它们，请重新导入，并用 --import-conversations-from 指定该文件夹。这只会带入对话历史，"
                                     "不会授予对该文件夹的访问权限。",
        "import.sessions_elsewhere_new": "有 {count} 个对话是在旧工作区之外开始的：{folders}。如果该文件夹仍然存在，工作台会在它下面列出这些"
                                         "对话；在那里进行的新工作会修改该文件夹。如需改为在本工作区继续它们，请重新导入，并用 "
                                         "--import-conversations-from 指定该文件夹。这只会带入对话历史，不会授予对该文件夹的访问权限。",
        "import.older_records": "工作区“{title}”属于旧文件夹。请在本工作区继续工作：在那个条目中"
                                "开始的新对话会写入旧文件夹。",
        "import.older_workspace_title": "{title}（旧 OS Optics 文件夹）",
        "import.live": "旧文件夹的 Live 历史已加入本工作区：{count} 个设计（{names}）。",
        "import.live_conflicts": "本工作区已有同名但运行记录不同的 Live 设计，因此旧文件夹的这些设计保存在 {folder}：{names}",
        "import.live_not_carried": "有 {count} 个设计的 Live 历史属于旧工作区之外的文件夹，因此没有加入这里；它们仍在 {folder}：{names}",
        "import.live_duplicates": "旧工作区的不同文件夹中有同名的 Live 设计；每组中最后修改的那个已加入这里，其余的保存在 {folder}：{names}",
        "import.live_earlier_layout": "有 {count} 个文件夹的 Live 记录由早于 OS Optics 1.0 的 Kit 写入，本版本不显示它们；它们仍在 {folder}。",
        "import.routes": "旧文件夹的模型线路已加入，本文件夹自己的线路保持不变：{ids}。",
        "import.routes_conflicts": "本文件夹已有设置不同的同名模型线路，保留了本文件夹的设置：{ids}。旧文件夹的设置保存在 {folder}。",
        "import.default_model": "本文件夹的默认模型 {kept} 保持不变；旧文件夹使用的是 {older}。如需使用它，请在“模型”中选择"
                                "（或使用“采用旧文件夹的模型”）。",
        "import.route_keys": "这些导入的模型线路在这里还没有 API 密钥（没有为它们保存密钥，也没有设置同名变量）：{routes}。"
                             "请在“模型”中添加密钥。",
        "import.interrupted": "导入 {import_id} 在完成前被停止（运行时应用被关闭或停止）。它已放入本文件夹的内容都已重新移出，"
                              "因此这里没有任何改变；请重新开始导入。",
        "import.rollback_resumed": "撤销导入 {import_id} 曾在完成前被停止；现已完成。",
        "import.request_invalid": "无法读取导入请求（{reason}），没有导入任何内容。该请求已移到 {path}。",
        "import.deferred": "{product}：另一个实例正在使用此数据文件夹，所请求的导入将在独占该文件夹的下一次启动时进行。",
        "import.failed": "导入没有执行，本文件夹中的内容没有任何改变 [{code}]：{message}",
        "import.rolled_back": "已撤销导入 {import_id}：删除了 {removed} 个导入的文件，恢复了 {restored} 个原有文件。",
        "import.rollback_kept": "导入后被修改过的文件保持不变（它们原来的副本仍在本次导入的 r/ 文件夹中）：{paths}",
        "import.rollback_routes": "导入时加入且之后没有改动过的模型线路，已从导入后被修改过的设置中移除：{ids}。",
        "import.rollback_default_model": "新对话的默认模型使用了撤销所移除的内容（{older}），因此已恢复为导入前的 {kept}。",
        "import.rollback_default_model_cleared": "新对话的默认模型使用了撤销所移除的内容（{older}）；本文件夹在导入前没有设置默认模型，"
                                                 "因此重新使用应用自己的默认模型。",
        "import.rollback_default_model_unusable": "撤销后无法使用新对话的默认模型（{older}）（它的线路或密钥来自这次导入），导入前的默认模型"
                                                  "也无法使用；请在“模型”中选择一个模型。",
        "import.rollback_failed": "无法撤销导入 [{code}]：{message}",
        "import.workspaces_unknown": "工作区列表（{path}）的格式本版本无法识别，因此其中的文件夹路径没有更新；请用“选择工作区”重新"
                                     "选择工作区。",
        "import.desktop": "桌面应用没有的网页工作台设置已复制到其设置（{profile}）：{ids}。",
        "import.desktop_conflicts": "有 {count} 项桌面应用设置与网页工作台的不同，已保持不变；网页工作台的设置保存在 {folder}：{ids}",
        "import.desktop_skipped": "仅适用于网页工作台的设置没有复制到桌面应用：{ids}",
        "import.desktop_unread": "无法逐项读取网页工作台的设置文件（{path}），因此没有复制到桌面应用；请在桌面应用中重新设置模型。",
        "import.settings_added": "旧文件夹中本文件夹没有的设置已加入其设置（{profile}）：{ids}。",
        "import.settings_conflicts": "旧文件夹有 {count} 项设置与本文件夹的不同；保留了本文件夹的设置，旧文件夹的设置保存在 {folder}：{ids}",
        "import.settings_unread": "无法逐项读取旧文件夹的设置文件（{path}），因此它被完整保存在本次导入的 c/ 文件夹中；本文件夹的设置没有改变。",
        "import.design_mode_kept": "设计模式：保留本文件夹的“{mode}”；旧文件夹使用的是“{older}”。",
        "import.design_mode_older": "设计模式：使用旧文件夹的“{mode}”（本文件夹此前没有选择过）。",
        "design_mode.autonomous": "自主设计",
        "design_mode.user-directed": "用户主导",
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
        "DESKTOP_RUNNING.what": "OS Optics 桌面应用正在运行，并使用这个数据文件夹。",
        "DESKTOP_RUNNING.hint": "请在桌面应用中继续使用，或先退出它，再重新启动 OS Optics。",
        "IMPORT_FAILED.what": "导入在完成前中止；已放到位的内容都已撤回，本文件夹保持原样。",
        "IMPORT_FAILED.hint": "排除下面显示的原因（通常是磁盘已满或文件被占用），然后再次运行同样的导入。",
        "IMPORT_REQUEST_INVALID.what": "无法读取应用内的导入请求。",
        "IMPORT_REQUEST_INVALID.hint": "请在 OS Optics 中重新开始导入。",
        "IMPORT_ROLLBACK_UNAVAILABLE.what": "没有可以撤销的已完成导入。",
        "IMPORT_ROLLBACK_UNAVAILABLE.hint": "只有已完成且尚未撤销的导入才能撤销。",
        "IMPORT_ROLLBACK_NOT_LATEST.what": "只能撤销最近一次导入。",
        "IMPORT_ROLLBACK_NOT_LATEST.hint": "请先撤销最近一次导入，再撤销更早的导入。",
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


def put_line(text: str, file=None) -> None:
    """Print to ``file`` (stdout). A text nobody can read (a full disk, a closed pipe) never ends what is running."""
    with contextlib.suppress(OSError):
        print(text, file=file or sys.stdout, flush=True)


def say(key: str, *, file=None, **values) -> None:
    put_line(message(key, **values), file)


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


#: The thread count of the OpenBLAS that numpy and scipy load (child_environment, the bin wrappers).
BLAS_THREADS = "OPENBLAS_NUM_THREADS"
#: Asks bin/os-optics for a live feed of ordinary runs (tools/oso_bundle.py LIVE_FEED_ENV, the Kit's live.auto).
LIVE_FEED_ENV = "OS_OPTICS_KIT_LIVE_AUTO"


def apply_network_settings(env: dict[str, str], data: Path, *, windows: bool, lan_only: bool) -> None:
    """Resolve the launcher's network settings once, before choosing patches or starting any children.

    OS_OPTICS_OFFLINE_MODE also tells the Host that this launcher understands the oso/offline preference.
    Deployment controls have priority over that preference. A zero interval alone leaves cloud models and
    web tools available. Keep the validation in sync with the standalone bin wrappers (including tool_main).
    """
    interval = "OPENSCI_CATALOG_CHECK_INTERVAL"
    mode = "OS_OPTICS_OFFLINE_MODE"
    if windows:
        for key in list(env):
            if key.upper() in (interval, mode, "OSO_LAN_ONLY") and key != key.upper():
                env[key.upper()] = env.pop(key)
    if lan_only or env.get("OSO_LAN_ONLY") == "1" or (data / "oso" / "lan-only").exists():
        env[mode] = "managed"
    elif (data / "oso" / "offline").exists():
        env[mode] = "offline"
    else:
        env[mode] = "online"
    if env[mode] != "online":
        env["OSO_LAN_ONLY"] = "1"
        env[interval] = "0"
    else:
        # The engine treats malformed settings as permission to check. Fail closed for invalid overrides.
        raw = env.get(interval) or "3600"
        env[interval] = raw if re.fullmatch(r"[0-9]{1,9}", raw) else "0"


def child_environment(inherited: dict[str, str], *, root: Path, data: Path, os_name: str,
                      lan_hosts: list[str] = (), contract: dict | None = None, version: str = "",
                      bytecode: bool = False, shell: str = "portable", lan_only: bool = False) -> dict[str, str]:
    """The environment of every OS Optics child process (Viewer, runtime, tools), from the caller's environment.

    The caller's proxy settings are kept for other destinations; loopback and the configured LAN model hosts are
    added to the bypass list. On Windows the environment is case-insensitive: one NO_PROXY entry is written.

    HOME (and USERPROFILE on Windows) stay the user's own: the workspace picker, ``~`` in the agent's paths and
    terminal, git and the user's fonts then reach the user's files. What OS Optics must not share with another
    installation is pointed into the data folder by name instead: the runtime's homes (DSH_HOME, DSH_AGENTS_HOME,
    which @deepseek-ai/dsh-home-paths reads before any ~/.dsh or ~/.agents), the plugin manager's npm/pnpm
    configuration, store, cache and state (npm_config_userconfig, XDG_*_HOME, and on Windows APPDATA and LOCALAPPDATA),
    temporary files, pip's and matplotlib's configuration, the catalog and the Kit's settings and skills. A caller's
    KIT_SCRUBBED and LENS_SCRUBBED variables (the Kit's settings, skills and design mode, os-optics-lens's index) are
    dropped, so the shell that started OS Optics cannot point every child elsewhere.

    Other agents' settings that the runtime can read on request are pointed into the data folder too (FOREIGN_HOMES:
    the Connectors page's "import MCP servers" reads Claude Code's, Codex's and Kimi Code's user configuration from
    CLAUDE_CONFIG_DIR, CODEX_HOME and KIMI_CODE_HOME, else from the home folder), so it finds none of the user's.

    Python bytecode (``bytecode``: the bundle ships it precompiled, unchecked-hash .pyc, see bundled_bytecode): then
    nothing is written (PYTHONDONTWRITEBYTECODE). Without it, a data folder inside the program folder (the portable
    archive) lets Python cache bytecode in __pycache__ beside each module, within the measured depth of the bundle
    (a mirrored PYTHONPYCACHEPREFIX repeats the whole folder path and passes Windows MAX_PATH much sooner); a
    separate data folder (the desktop app, OSO_DATA_DIR) gets the cache there (PYTHONPYCACHEPREFIX=<data>/pyc), so the
    program folder, which may be read-only or signed, is never written. A cache file whose mirrored path would pass
    MAX_PATH is not written (Python skips it silently; that module is compiled at each start).

    ``shell`` (SHELLS) and the data folder are given to the plugin's Host as OS_OPTICS_SHELL and OS_OPTICS_DATA_DIR
    (in-app import). The launch scripts' OSO_ROOT, OSO_DATA and a portable OSO_DATA_DIR are never passed on."""
    if shell not in SHELLS:
        raise ValueError(f"shell must be one of {SHELLS}, not {shell!r}")
    contract = contract or DEFAULT_CONTRACT
    windows = os_name == "win32"
    env = dict(inherited)
    for name in list(env):
        upper = name.upper()
        if upper in SCRUBBED or name in contract.get("unset", ()) or \
                upper in ("NO_PROXY", *KIT_SCRUBBED, *LENS_SCRUBBED) or upper.startswith(SCRUBBED_PREFIXES):
            del env[name]
    no_proxy = merge_no_proxy([inherited.get("NO_PROXY"), inherited.get("no_proxy")] if not windows else
                              [next((v for k, v in inherited.items() if k.upper() == "NO_PROXY"), None)], lan_hosts)
    env.update(contract.get("set", {}))
    apply_network_settings(env, data, windows=windows, lan_only=lan_only)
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
        "PYTHONNOUSERSITE": "1",
        "PYTHONUTF8": "1",
        # pip reads no user or site configuration file (a user's pip.conf could require a virtualenv or an index)
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_NO_INDEX": "1",
        "PIP_FIND_LINKS": str(root / "wheels"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(data / "mpl"),
        # an ordinary "os-optics project run ... --out-dir D" feeds the Live view while it runs: bin/os-optics hands
        # the command line to the bundled Kit (os_optics_kit.live.auto) where this is set; "0" turns it off
        LIVE_FEED_ENV: inherited.get(LIVE_FEED_ENV, "1"),
        "OS_OPTICS_PRODUCT": PRODUCT,
        "OS_OPTICS_ROOT": str(root),
        "OS_OPTICS_DATA": str(data),
        SHELL_ENV: shell,
        DATA_DIR_ENV: str(data),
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
        # One BLAS thread per process unless the caller chose a count. numpy and scipy each load an OpenBLAS that
        # reserves a buffer per thread (the logical CPUs) at import, and Windows counts the reservation against
        # the commit limit at once: on a 12-thread machine importing the engine committed 813 MB (106 MB with one
        # thread) and a field-points run peaked at 1.2 GB (0.5 GB), no faster. A few tool processes side by side
        # (helpers, parallel runs) then end in "OpenBLAS error: Memory allocation still failed" or MemoryError.
        # The Kit's study workers already run with one thread.
        if not any(k.upper() == BLAS_THREADS for k in env):
            env[BLAS_THREADS] = "1"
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
    groups = ["common", "gui" if gui else "headless"] + (["desktop"] if profile == DESKTOP_PROFILE else [])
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
    return re.sub(r"([?&]token=)[^\s&#]+", r"\1<redacted>", text)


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
        # SQLite takes no host in a file URI: a network share (file://server/share/...) is a path with four slashes
        uri = re.sub(r"^file://(?=[^/])", "file:////", path.resolve().as_uri())
        connection = sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True)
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


def keep_workspace_list_backup(data: Path) -> str | None:
    """Copy the runtime's workspace list (WORKSPACE_STORAGE) to WORKSPACE_STORAGE_V2_BACKUP while it is version 2,
    before this version's runtime rewrites it to version 3 at its first start; the list itself is never touched here
    (the runtime migrates it). A version 2 list is always the newest state that OS Optics 1.2.0 can read, so it
    replaces an older copy: after going back, adding workspaces in 1.2.0 and upgrading again, the copy holds them too.
    A copy that already holds the same list, or that is a link, is left as it is, and a version 3 list never touches
    it. Returns the copy's path when this call wrote it, None otherwise (no list, another version, the same copy
    already there, or a copy that could not be written: the start goes on without it)."""
    source, backup = data / WORKSPACE_STORAGE, data / WORKSPACE_STORAGE_V2_BACKUP
    # Check each component from the data folder outwards before looking at either file.
    for path in (backup, source):
        rel = path.relative_to(data)
        if any(is_link(data / part) for part in (*reversed(rel.parents), rel)):
            return None
    if not source.is_file():
        return None
    try:
        content = source.read_bytes()
        doc = json.loads(content.decode("utf-8"))
    except (OSError, ValueError):
        return None
    unit = doc.get("unit") if isinstance(doc, dict) else None
    if not (isinstance(unit, dict) and unit.get("name") == "workspace" and unit.get("version") == 2):
        return None
    if os.path.lexists(backup) and not backup.is_file():
        return None
    with contextlib.suppress(OSError):
        if backup.is_file() and backup.read_bytes() == content:
            return None
    staged = backup.with_name(backup.name + STAGED_SUFFIX)
    try:
        backup.parent.mkdir(parents=True, exist_ok=True)
        # Unlink only the staging entry. Never truncate a linked file or remove a directory tree.
        staged.unlink(missing_ok=True)
        with open(staged, "xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if is_link(backup):
            return None
        os.replace(staged, backup)  # complete or absent: a power loss never leaves half a copy to keep for good
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            staged.unlink()
    return str(backup)


def continues(longer: Path, prefix: Path) -> bool:
    """Whether the file ``longer`` starts with every byte of the file ``prefix`` and holds more (an append-only log
    carried on after it was copied): it then holds all that ``prefix`` holds. Links are never read."""
    try:
        if is_link(longer) or is_link(prefix) or not (longer.is_file() and prefix.is_file()) \
                or longer.stat().st_size <= prefix.stat().st_size:
            return False
        with open(longer, "rb") as big, open(prefix, "rb") as small:
            while chunk := small.read(1 << 20):
                if big.read(len(chunk)) != chunk:
                    return False
        return True
    except OSError:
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


def _writable_again(function, path, error: BaseException) -> None:
    """Windows refuses to remove what carries the read-only attribute (git's objects and packs do): clear it and call
    ``function`` once more. Elsewhere, and for any other error, the error stands. The ``onexc`` of shutil.rmtree."""
    if sys.platform != "win32" or not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def remove_file(path: Path) -> None:
    """Remove one file or link to a file, read-only or not."""
    try:
        os.unlink(path)
    except PermissionError as exc:
        _writable_again(os.unlink, path, exc)


def remove_any(path: Path) -> None:
    if is_link(path):
        try:
            path.unlink()
        except (IsADirectoryError, PermissionError):
            os.rmdir(path)  # a Windows junction or directory link
    elif path.is_file():
        remove_file(path)
    elif path.is_dir():
        shutil.rmtree(path, onexc=_writable_again)


def copy_any(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir() and not is_link(src):
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest, follow_symlinks=False)


def copy_whole(src: Path, dest: Path) -> None:
    """Copy a file or folder to ``dest``, which is not there yet: beside it first, then a rename. A copy that a full disk
    or a stop cuts short leaves no ``dest``, which later starts would take for the user's own and never complete."""
    staged = dest.with_name(dest.name + STAGED_SUFFIX)
    try:
        remove_any(staged)
        copy_any(src, staged)
        for wait in (0.2, 0.8, 2.0, None):
            try:
                os.replace(staged, dest)
                break
            except PermissionError:  # Windows, while a virus scanner still reads a new file (a folder's: any in it)
                if wait is None:
                    raise
                time.sleep(wait)
    except OSError:
        with contextlib.suppress(OSError):
            remove_any(staged)
        raise


def aside_place(dest: Path) -> Path:
    """``dest``, or ``dest.2``, ``dest.3``... when that is taken: where move_aside puts a file."""
    candidate, number = dest, 1
    while candidate.exists() or is_link(candidate):
        number += 1
        candidate = dest.with_name(f"{dest.name}.{number}")
    return candidate


def move_aside(path: Path, dest: Path, place: Path | None = None) -> Path:
    """Move ``path`` to ``dest``, or to ``dest.2``, ``dest.3``... when that is taken (``place``: the one aside_place
    chose); returns where it went. Only a rename (backups and staging live inside the data folder, on its volume),
    never a copy and delete, so a file or folder is either moved whole or left where it was: an OSError means nothing
    moved."""
    candidate = place if place is not None else aside_place(dest)
    candidate.parent.mkdir(parents=True, exist_ok=True)
    os.rename(path, candidate)
    return candidate


def starter_digest(path: Path) -> str:
    """What the records of starter files hold of a file: the first 16 digits of its SHA-256."""
    return file_sha256(path)[:16]


def copied_starter_files(record: dict) -> dict:
    """The starter files ``record`` (managed.json) knows in the workspace, with their digests. ``starter_held_back``: what
    is there instead of the files that a changed _common.py held back (None: nothing)."""
    doc = {}
    for key in ("starter", "starter_held_back"):
        doc |= record[key] if isinstance(record.get(key), dict) else {}
    return {rel: digest for rel, digest in doc.items() if digest}


def known_starter_file(rel: str, path: Path, record: dict) -> bool:
    """Whether ``path`` is the starter file ``rel`` as OS Optics copied it: a version up to 1.2.0, or the one that
    ``record`` (managed.json) names. Any other content is the user's."""
    return path.is_file() and not is_link(path) \
        and starter_digest(path) in {*EARLY_STARTER_FILES.get(rel, ()), copied_starter_files(record).get(rel)}


def read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def lost_text(path: Path, empty: bool = True) -> bool:
    """Whether the text file ``path`` lost its content in a power loss: the file system kept its name and size, but the
    text not yet written reads as NUL bytes, or (``empty``) nothing is left. A file written or appended to in UTF-16
    (``>`` and ``>>`` of Windows PowerShell) is not lost: it has never more than two NUL bytes in a row."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    return b"\0\0\0" in data or not data.strip(b"\0") and (empty or bool(data))


def lost_copy(source: Path, copy: Path) -> bool:
    """Whether ``copy`` of the file or folder ``source`` holds a file that starts with nothing but NUL bytes, or is
    empty, where the source's is not: a power loss soon after it was copied."""
    for path in source.rglob("*") if source.is_dir() else (source,):
        if path.is_file() and path.stat().st_size:
            with contextlib.suppress(OSError), open(copy / path.relative_to(source), "rb") as handle:
                if not handle.read(4096).strip(b"\0"):
                    return True
    return False


#: The skill names the runtime accepts (@deepseek-ai/dsh-skill SKILL_NAME): kebab-case, lower case.
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
#: Plain YAML scalars that are not strings (null, booleans, numbers): a ``name`` or ``description`` of one of these is
#: no string, and the runtime skips the skill.
_YAML_NOT_STRING = re.compile(r"(~|null|Null|NULL|true|True|TRUE|false|False|FALSE"
                              r"|[-+]?(\d[\d_]*)?\.?\d+([eE][-+]?\d+)?|0x[0-9a-fA-F]+|0o[0-7]+"
                              r"|[-+]?\.(inf|Inf|INF)|\.(nan|NaN|NAN))")


def frontmatter_fields(skill_file: Path) -> dict[str, str | None] | None:
    """The top-level string fields of a skill file's YAML frontmatter, read without a YAML parser: {key: text, or None
    for a value that is no string (empty, null, a number, a boolean, a list or a mapping)}. A quoted value is
    unquoted; a block scalar (``|``, ``>``) or a plain value continued on indented lines is their text. None when the
    file has no frontmatter (no opening and closing ``---``) or cannot be read."""
    try:
        with open(skill_file, encoding="utf-8-sig", errors="replace") as handle:
            if handle.readline().rstrip("\r\n").rstrip() != "---":
                return None
            lines = []
            for _ in range(400):
                line = handle.readline()
                if not line:
                    return None
                if line.rstrip("\r\n").rstrip() == "---":
                    break
                lines.append(line.rstrip("\r\n"))
            else:
                return None
    except OSError:
        return None
    fields: dict[str, str | None] = {}
    index = 0
    while index < len(lines):
        match = re.match(r"([A-Za-z_][\w-]*)\s*:(?:\s+(.*?))?\s*$", lines[index])
        index += 1
        if not match:
            continue
        key, value = match.group(1), (match.group(2) or "")
        if value and value[0] == "#":
            value = ""
        more = []
        while index < len(lines) and (not lines[index].strip() or lines[index][:1] in " \t"):
            more.append(lines[index].strip())
            index += 1
        more = [m for m in more if m and not m.startswith("#")]
        if value and value[0] in "|>":
            text = " ".join(more) if more else None
        elif not value:
            # an indented continuation: a list (``- x``) or a mapping (``k: v``) is no string, other lines are text
            text = None if not more or re.match(r"(-\s|-$|[\w-]+\s*:(\s|$))", more[0]) else " ".join(more)
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            text = value[1:-1]
        elif value[0] in "[{" or _YAML_NOT_STRING.fullmatch(value):
            text = None
        else:
            text = " ".join([re.sub(r"\s+#.*$", "", value), *more]).strip()
        fields.setdefault(key, text if text else None)
    return fields


def frontmatter_name(skill_file: Path) -> str | None:
    """The ``name`` of a skill file's YAML frontmatter (the name DSH loads it by; frontmatter_fields). None when there
    is none."""
    name = (frontmatter_fields(skill_file) or {}).get("name")
    return name.strip() or None if name else None


def skill_file_of(path: Path) -> Path:
    """The file that defines a skill folder (its SKILL.md) or a flat skill file (itself)."""
    return path / "SKILL.md" if path.is_dir() else path


def loadable_skill(path: Path) -> str | None:
    """The name the runtime loads a skill folder or flat skill file by, or None when it skips it: as
    @deepseek-ai/dsh-skill-filesystem (and the workbench plugin's project skills) read it, the frontmatter must give
    a ``name`` the runtime accepts (SKILL_NAME) and a non-empty ``description``, both strings."""
    fields = frontmatter_fields(skill_file_of(path)) or {}
    name, description = fields.get("name"), fields.get("description")
    if not name or not description or not SKILL_NAME.fullmatch(name):
        return None
    return name


def skill_name(path: Path) -> str:
    """The name DSH loads a skill folder or a flat skill file by (see skill_folders), else the folder name or the file
    stem (for messages about a skill the runtime skips)."""
    if path.is_dir():
        return frontmatter_name(path / "SKILL.md") or path.name
    return frontmatter_name(path) or (path.name[:-3] if path.name.endswith(".md") else path.name)


#: A folder of the runtime's own system skills, skipped in the user's ``dsh/skills`` and a home folder's ``.dsh/skills``
#: (@deepseek-ai/dsh-skill-filesystem ``skipSystem``).
SYSTEM_SKILLS = ".system"


def skill_folders(folder: Path, skip_system: bool = False, strict: bool = False) -> dict[str, Path]:
    """The skills in a skills folder as DSH finds them: {name: path} of its sub-folders holding a SKILL.md and its
    flat ``<name>.md`` files, links to either included. The name is the frontmatter's ``name`` (what DSH uses), else
    the folder name or the file stem; the first entry in name order wins, as in DSH. ``strict``: only the skills the
    runtime loads (loadable_skill: a frontmatter ``name`` it accepts and a ``description``; it skips any other), as
    ``--print-paths`` lists them. ``skip_system``: the ``.system`` folder is not read (SYSTEM_SKILLS)."""
    if not folder.is_dir():
        return {}
    skills: dict[str, Path] = {}
    for child in sorted(folder.iterdir(), key=lambda p: p.name):
        if skip_system and child.name == SYSTEM_SKILLS:
            continue
        if child.is_dir() and (child / "SKILL.md").is_file() or child.is_file() and child.name.endswith(".md"):
            name = loadable_skill(child) if strict else skill_name(child)
            if name is not None:
                skills.setdefault(name, child)
    return skills


def project_root(cwd: Path, home: Path | None = None) -> Path:
    """The project folder of ``cwd`` as the runtime finds it: the nearest folder upwards holding a ``.git`` entry, else
    ``cwd`` itself. With ``home`` (the rule of OS Optics' private project folders), a ``.git`` in the home folder does
    not count, so a home-folder repository never makes every project share one private folder."""
    cwd = Path(os.path.abspath(cwd))
    skip = os.path.normcase(os.path.abspath(home)) if home is not None else None
    for folder in (cwd, *cwd.parents):
        if (folder / ".git").exists() and os.path.normcase(str(folder)) != skip:
            return folder
    return cwd


def skill_lookup(project: Path, *, data: Path, root: Path, home: Path, plain: bool = False) -> list[tuple[str, Path]]:
    """The skill folders, first match wins, of a session in ``project`` (any folder in it): OS Optics' order
    (SKILL_LOOKUP) or, with ``plain``, a plain DeepSeek Harness's (PLAIN_DSH_SKILL_LOOKUP) for the same project."""
    shared, private = project_root(project), project_root(project, home)
    bases = {"user": data, "program": root, "home": home}
    folders = []
    for source, scope, rel in PLAIN_DSH_SKILL_LOOKUP if plain else SKILL_LOOKUP:
        base = (private if source == "project-private" else shared) if scope == "project" else bases[scope]
        folders.append((source, base.joinpath(*rel.split("/"))))
    return folders


#: The lookup places (source, folder) whose ``.system`` folder the runtime skips: its user roots ``dsh/skills``
#: (DSH_HOME) and a plain DeepSeek Harness's ``~/.dsh/skills``, never ``.agents/skills`` or a project's folders.
SYSTEM_SKIPPING = {("user", "dsh/skills"), ("dsh-user", ".dsh/skills")}


def resolve_skills(folders: list[tuple[str, Path]]) -> dict[str, dict]:
    """{name: {"source", "path", "shadowed": [{"source", "path"}]}}: the skill each name loads from ``folders``
    (skill_lookup, first match wins) and the same-named ones it hides. A skill the runtime skips (skill_folders: no
    frontmatter ``name`` or ``description``; a ``.system`` folder of SYSTEM_SKIPPING) is not listed."""
    found: dict[str, dict] = {}
    for source, folder in folders:
        system = (source, f"{folder.parent.name}/{folder.name}") in SYSTEM_SKIPPING
        for name, path in skill_folders(folder, skip_system=system, strict=True).items():
            if name in found:
                found[name]["shadowed"].append({"source": source, "path": str(path)})
            else:
                found[name] = {"source": source, "path": str(path), "shadowed": []}
    return found


def print_paths(bundle: "Bundle", workspace: str | None = None) -> dict:
    """What ``--print-paths`` prints: the user space (USER_SPACE, resolved) of this data folder and of ``workspace``
    (else the data folder's own workspace), and the skill each name loads in that project (SKILL_LOOKUP; the agent
    preset's and the runtime's built-in skills are not listed). ``project`` is OS Optics' private project folder,
    ``shared_project`` the one every agent tool reads (the git root, the home folder's too): the rows of the files
    every host reads (instructions, shared skills) and the skill list's shared places use it. ``warnings`` says when
    they differ because the home folder is a git repository (home_repository_shared). Reads only: nothing is created
    or changed."""
    project = Path(workspace).expanduser().resolve() if workspace else bundle.data / "workspace"
    home = Path.home()
    shared = home_repository_shared(project, home)
    return {"schema": "os-optics-agent.user-space", "schema_version": 1, "data": str(bundle.data),
            "program": str(bundle.root), "project": str(project_root(project, home)),
            "shared_project": str(project_root(project)),
            "warnings": [message("paths.home_repository", "en", home=home, project=project_root(project, home))]
            if shared else [],
            "entries": user_space(data=bundle.data, root=bundle.root, project=project, home=home),
            "skills": resolve_skills(skill_lookup(project, data=bundle.data, root=bundle.root, home=home))}


def home_repository_shared(project: Path, home: Path) -> bool:
    """True when ``project``'s shared project root (the one every agent tool reads: AGENTS.md, .dsh/skills,
    .agents/skills) is the home folder, because the home folder is a git repository and the project has none of its
    own: OS Optics then reads ``~/AGENTS.md``, ``~/.dsh/skills`` and ``~/.agents/skills`` as the project's shared
    files (the runtime's project rule), though its private folders stay with the project."""
    return os.path.normcase(str(project_root(project))) == os.path.normcase(os.path.abspath(home)) and \
        os.path.normcase(str(project_root(project, home))) != os.path.normcase(os.path.abspath(home))


def warn_home_repository(workspace: Path, home: Path | None = None, file=None) -> bool:
    """The warning of a start whose workspace shares its project root with a home-folder git repository
    (home_repository_shared), on ``file`` (stderr). Never stops the start, also when no home folder is known (an
    environment without HOME or USERPROFILE). True when it warned."""
    try:
        home = Path.home() if home is None else home
        shared = home_repository_shared(Path(workspace), home)
    except (OSError, RuntimeError, KeyError):
        return False
    if shared:
        say("paths.home_repository_start", file=sys.stderr if file is None else file, product=PRODUCT, home=home,
            project=project_root(Path(workspace), home))
    return shared


def user_space(*, data: Path, root: Path, project: Path | None = None, home: Path | None = None) -> list[dict]:
    """USER_SPACE with every path made absolute: the data folder's (``user``), the OS Optics folder's (``program``)
    and, with ``project``, that project folder's: OS Optics' private project folder (project_root with ``home``) for
    its own rows, the shared project root that every host reads (project_root, the git root) for the rows that
    ``every host`` reads, as skill_lookup does."""
    bases = {"user": data, "program": root}
    if project is not None:
        bases["project"] = project_root(project, home)
        bases["shared"] = project_root(project)
    rows = []
    for row in USER_SPACE:
        scope = "shared" if row["scope"] == "project" and row["loaded_by"] == "every host" else row["scope"]
        base = bases.get(scope)
        if base is None:
            continue
        paths = [str(base.joinpath(*p.rstrip("/").split("/"))) + (os.sep if p.endswith("/") else "")
                 for p in row["paths"]]
        rows.append(row | {"paths": paths})
    return rows


def profile_plugins(package_json: Path) -> set[str]:
    """The plugins of a DSH profile: the dependencies of its package.json and the bundles it registers."""
    doc = read_json(package_json)
    names = set(doc.get("dependencies") or {}) if isinstance(doc.get("dependencies"), dict) else set()
    bundles = (doc.get("dsh") or {}).get("profile", {}).get("bundles") if isinstance(doc.get("dsh"), dict) else None
    if isinstance(bundles, list):
        names |= {b for b in bundles if isinstance(b, str)}
    return names


#: The lock's lists of official skill digests the launcher recognises (C6): the published releases' and the
#: pre-release builds' that testers may have installed, kept only for recognition. Older locks have only the first.
SKILL_HISTORY_LISTS = ("released_history_sha256", "unreleased_history_sha256")


def lock_skill_digests(lock: dict) -> set[str]:
    """The official skill digests a versions.lock.json names: every released one (skill.released_history_sha256),
    every pre-release one kept for recognition (skill.unreleased_history_sha256, absent from older locks) and the
    one this lock builds (skill.history_sha256). An unchanged copy of any of them is OS Optics' own, not the user's."""
    skill = lock.get("skill") if isinstance(lock.get("skill"), dict) else {}
    digests: set[str] = set()
    for name in SKILL_HISTORY_LISTS:
        listed = skill.get(name)
        if isinstance(listed, list):
            digests |= {d for d in listed if isinstance(d, str) and d}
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


def project_key(cwd: str) -> str:
    """The runtime's folder name for the Sessions of the project ``cwd`` (``dsh/sessions/<key>/``): a port of
    @deepseek-ai/dsh-session-persistence-jsonl ``projectKey`` (src/format.ts, dsh-v0.3.0-rc.2), checked against its
    test vectors. Over UTF-16 code units: ``/``, ``\\`` and ``:`` become ``-`` (a run of them one ``-``), ASCII
    ``[A-Za-z0-9._-]`` stays, every other unit (``~``, a space, CJK, each half of a surrogate pair) becomes ``~XXXX``;
    leading ``-`` are dropped (``root`` when nothing is left) and the result is cut to 251 units inside ``--...--``.
    The path is used as given (no normalisation or case folding), and the key has no ``:``, so it is a valid Windows
    file name."""
    if not cwd:
        raise ValueError("cannot encode an empty project path")
    units = cwd.encode("utf-16-le", "surrogatepass")
    readable: list[str] = []
    separator_run = False
    for index in range(0, len(units), 2):
        code = int.from_bytes(units[index:index + 2], "little")
        ch = chr(code)
        if ch in "/\\:":
            if not separator_run:
                readable.append("-")
            separator_run = True
        elif ch != "~" and ch.isascii() and (ch.isalnum() or ch in "._-"):
            readable.append(ch)
            separator_run = False
        else:
            readable.append("~%04X" % code)
            separator_run = False
    slug = "".join(readable).lstrip("-") or "root"
    return f"--{slug[:251]}--"


def workspace_key(workspace: Path) -> str:
    return os.path.normcase(os.path.realpath(workspace))


def data_users(data: Path) -> list[str]:
    """The other OS Optics starts that run from the data folder, by kind: "workbench" (oso/run/launcher.json) and
    one per live headless record (oso/run/headless-<pid>.json): "desktop" for the desktop app's supervisor, else
    "headless". This process's own record does not count."""
    run = data / "oso" / "run"
    users = []
    if running_instance(run / "launcher.json") is not None:
        users.append("workbench")
    for record in sorted(run.glob(HEADLESS_RECORD.format(pid="*"))) if run.is_dir() else ():
        try:
            doc = read_json(record)
            pid = int(doc.get("pid", 0))
            age = time.time() - record.stat().st_mtime
        except (TypeError, ValueError, OSError):
            continue
        # an old record that does not name its process exactly: its PID may be reused
        if pid != os.getpid() and _record_alive(doc) and (age < HEADLESS_STALE_S or doc.get("process")):
            users.append("desktop" if doc.get("kind") == "desktop" else "headless")
    return users


def forget_ended_runs(data: Path) -> None:
    """Remove the headless and desktop records (HEADLESS_RECORD) of processes that are gone: ended without cleanup."""
    for record in sorted((data / "oso" / "run").glob(HEADLESS_RECORD.format(pid="*"))):
        with contextlib.suppress(OSError):
            doc = read_json(record)
            unreadable = not isinstance(doc.get("pid"), int)
            if time.time() - record.stat().st_mtime >= HEADLESS_STALE_S if unreadable else not _record_alive(doc):
                record.unlink()


def data_in_use(data: Path) -> bool:
    """Whether an OS Optics start runs from the data folder (data_users)."""
    return bool(data_users(data))


#: How long a start with a pending in-app import waits for the desktop app's earlier supervisor to finish stopping
#: (the app relaunches for the import while its earlier instance still stops the Viewer), and how often it looks.
HANDOVER_WAIT_S = 15.0
HANDOVER_POLL_S = 0.2
#: While the desktop supervisor imports, it prints OSO_DESKTOP_IMPORTING this often (the app's start timeout).
IMPORT_PROGRESS_S = 10.0


#: How long a start in the browser waits for a desktop app that was just quit.
DESKTOP_QUIT_WAIT_S = 5.0


def handover_users(data: Path, wait_s: float = HANDOVER_WAIT_S, poll_s: float = HANDOVER_POLL_S) -> list[str]:
    """data_users, after waiting up to ``wait_s`` for them to go while they are only desktop supervisors (they stop
    with the app that relaunched); any other start is not waited for."""
    deadline = time.monotonic() + wait_s
    users = data_users(data)
    while users and set(users) == {"desktop"} and time.monotonic() < deadline:
        time.sleep(poll_s)
        users = data_users(data)
    return users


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

    def holder(self) -> str | None:
        """What another live process holds this lock for ("start", "import"), None when none does."""
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            pid = int(doc.get("pid", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return None
        return (doc.get("kind") or "start") if pid > 0 and pid != os.getpid() and _record_alive(doc) else None

    def held_by_import(self) -> bool:
        """Whether another live process holds this lock for an import (a start must not run beside one)."""
        return self.holder() == "import"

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
                json.dump(own_record() | {"created": time.time(), "kind": self.kind}, handle)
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
        stale = age > DATA_LOCK_STALE_S if pid > 0 and pid != os.getpid() and _record_alive(doc) else \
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
    def __init__(self, root: Path, data: Path | None = None, shell: str = "portable") -> None:
        self.root = root
        self.data = data or root / "data"
        #: the shell this start serves (SHELLS): the desktop app's supervisor, or a portable start
        self.shell = shell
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

    def environment(self, environ: dict[str, str] | None = None, shell: str | None = None,
                    *, lan_only: bool = False) -> dict[str, str]:
        environ = dict(os.environ if environ is None else environ)
        return child_environment(environ, root=self.root, data=self.data, os_name=sys.platform,
                                 lan_hosts=self.lan_hosts(environ), contract=self.contract, version=self.version,
                                 bytecode=self.bytecode, shell=shell or self.shell, lan_only=lan_only)

    @property
    def official_skills_dir(self) -> Path:
        return self.root.joinpath(*OFFICIAL_SKILLS)

    def official_skills(self) -> dict[str, Path]:
        return skill_folders(self.official_skills_dir)

    def known_official_digests(self, *extra_records: dict) -> set[str]:
        """Digests of official skill folders that OS Optics shipped: this version's, every one the lock lists
        (lock_skill_digests: released, unreleased and the pinned skill.history_sha256), and the ones the data folder's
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
        link_user_fonts(self.data, os.environ)
        report: dict = {"refreshed": None, "deferred": False, "moved": [], "dropped_plugins": [],
                        "refresh_failed": [], "retired": [], "retire_failed": [], "retire_deferred": [],
                        "user_copies": []}
        with DataLock(self.data) as locked:  # held already by a start or an import that runs this
            if locked:
                forget_ended_runs(self.data)
            in_use: list[bool] = []

            def busy() -> bool:  # asked once: another start holds the lock or runs from the data folder
                if not in_use:
                    in_use.append(not locked or data_in_use(self.data))
                return in_use[0]

            report["lost_files"] = self.move_lost_files_aside(busy)
            seed = self.root / "data"
            if self.data.resolve() != seed.resolve() and seed.is_dir():
                self._copy_missing(seed)
                report.update(self.refresh_managed(busy))
            retirable = self.retirable_legacy_skills()
            if retirable and busy():
                report["retire_deferred"] = [{"name": name, "path": path} for name, path in retirable]
            elif retirable:
                report["retired"], report["retire_failed"] = self.retire_legacy_skills()
            report.update(self.refresh_starter(busy))
            waiting = {item["path"] for item in report["retire_deferred"]}
            report["user_copies"] = [path for path in self.user_skill_copies() if path not in waiting]
            self._remember_official_skills()
            with contextlib.suppress(OSError):
                self.remember_workspace_location()
        return report

    def move_lost_files_aside(self, busy) -> dict:
        """Move the TEXT_FILES and the starter files of the workspace that lost their text (lost_text) to
        oso/backup/<n>/, and put this version's starter files in place of theirs; the runtime and _copy_missing make the
        others anew. Returns {"paths", "backup"}, {} when there is nothing to do."""
        # an empty .env, credentials or host list works, and the user may have emptied an instruction file
        lost = [path for pattern in TEXT_FILES for path in sorted(self.data.glob(pattern))
                if path.is_file() and lost_text(path, empty=path.suffix in (".json", ".yml"))]
        starters = {self.data / "workspace" / rel: self.root / "workspace" / rel for rel in self.starter_files()}
        lost += [path for path in starters if path.is_file() and lost_text(path, empty=path.suffix in (".py", ".json"))]
        if not lost or busy():
            return {}
        backup, moved = new_numbered_folder(self.data / BACKUP_DIR), []
        for path in lost:
            rel = path.relative_to(self.data).as_posix()
            fresh = path.with_name(path.name + STAGED_SUFFIX)
            try:
                if path in starters:  # never missing in between: a missing one counts as deleted by the user
                    shutil.copy2(starters[path], fresh)
                    move_aside_copy(path, backup / rel)
                    os.replace(fresh, path)
                else:
                    move_aside(path, backup / rel)
                moved.append(rel)
            except OSError:  # in use: the next start tries again
                with contextlib.suppress(OSError):
                    fresh.unlink()
        prune_up(backup, backup)
        return {"paths": moved, "backup": backup} if moved else {}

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
                copy_whole(source, dest)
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
                    copy_whole(base / name, dest)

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
                   and (not ((self.data / m.rstrip("/")).exists() or is_link(self.data / m.rstrip("/")))
                        or lost_copy(seed / m, self.data / m))]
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

    def starter_files(self) -> dict[str, str]:
        """{path: starter_digest} of the starter workspace this bundle ships."""
        root = self.root / "workspace"
        return {path.relative_to(root).as_posix(): starter_digest(path) for path in sorted(root.rglob("*"))
                if path.is_file() and path.name != ".gitkeep" and "__pycache__" not in path.parts}

    def refresh_starter(self, busy) -> dict:
        """Bring the starter files of the data folder's own workspace (its instructions, scripts and schemas) to this
        version, once per version: they work with the bundled Kit and Engine. Only a file that is still exactly as OS
        Optics copied it changes, and the old one goes to oso/backup/<n>/workspace/; a file the user edited or deleted
        stays so. A file that cannot be replaced (in use) is tried again at the next start."""
        workspace, record_file = self.data / "workspace", self.data / MANAGED_RECORD
        shipped, record = self.starter_files(), read_json(self.data / MANAGED_RECORD)
        if not shipped or not workspace.is_dir() or is_link(workspace) or record.get("starter") == shipped:
            return {}
        outdated = [rel for rel, digest in shipped.items() if (workspace / rel).is_file()
                    and starter_digest(workspace / rel) != digest]
        # a file this version adds, unless the user deleted the one an earlier version copied
        before = {*EARLY_STARTER_FILES, *copied_starter_files(record)}
        added = [rel for rel in shipped if rel not in before and not os.path.lexists(workspace / rel)]
        update = [rel for rel in outdated if known_starter_file(rel, workspace / rel, record)] + added
        held = {}
        if STARTER_COMMON in outdated and STARTER_COMMON not in update:
            held = {rel: None if rel in added else starter_digest(workspace / rel) for rel in update
                    if rel.startswith("scripts/")}
            update = [rel for rel in update if rel not in held]
        if update and busy():
            return {"starter_deferred": True}
        backup, replaced, error = None, [], ""
        # _common.py first: when it stays, so do the scripts that need it
        for rel in sorted(update, key=lambda r: r != STARTER_COMMON):
            target = workspace / rel
            staged = target.with_name(target.name + STAGED_SUFFIX)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.root / "workspace" / rel, staged)
                if target.exists():
                    backup = backup or new_numbered_folder(self.data / BACKUP_DIR)
                    move_aside_copy(target, backup / "workspace" / rel)
                    os.replace(staged, target)
                    replaced.append(rel)
                else:
                    os.replace(staged, target)
            except OSError as exc:
                with contextlib.suppress(OSError):
                    staged.unlink()
                error = f"{type(exc).__name__}: {exc}"
                break
        if not error:
            write_private(record_file, record | {"starter": shipped, "starter_held_back": held})
        return {"starter_updated": replaced, "starter_backup": backup, "starter_error": error,
                "starter_kept": [rel for rel in outdated + added if rel not in update]}

    def default_workspace(self) -> Path:
        workspace = self.data / "workspace"
        if is_link(workspace) and not workspace.exists():  # to a drive that is away (named_workspace)
            return workspace
        if not workspace.exists() and (self.root / "workspace").is_dir():
            copy_whole(self.root / "workspace", workspace)
            write_private(self.data / MANAGED_RECORD, read_json(self.data / MANAGED_RECORD)
                          | {"starter": self.starter_files()})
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
        if sys.platform != "win32":
            # as the runtime binds it: closed connections of the start that just stopped (TIME_WAIT, a minute) do not
            # count, else a restart moves to another address. On Windows they never do, and the option means more.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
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


# ------------------------------------------------------------------------------------------------- processes

@functools.lru_cache(maxsize=1)
def _kernel32():
    """The Windows process and job functions used here, with their signatures (a HANDLE is wider than ctypes' int)."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    times = [ctypes.POINTER(w.FILETIME)] * 4
    for name, result, arguments in (
            ("OpenProcess", w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]), ("CloseHandle", w.BOOL, [w.HANDLE]),
            ("WaitForSingleObject", w.DWORD, [w.HANDLE, w.DWORD]), ("GetProcessTimes", w.BOOL, [w.HANDLE, *times]),
            ("QueryFullProcessImageNameW", w.BOOL, [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]),
            ("TerminateProcess", w.BOOL, [w.HANDLE, w.UINT]), ("CreateJobObjectW", w.HANDLE, [w.LPVOID, w.LPCWSTR]),
            ("SetInformationJobObject", w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]),
            ("AssignProcessToJobObject", w.BOOL, [w.HANDLE, w.HANDLE])):
        function = getattr(dll, name)
        function.restype, function.argtypes = result, arguments
    return dll


_WAIT_TIMEOUT = 0x102  # WaitForSingleObject: the process still runs
_ACCESS_DENIED = 5
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY = 0x1000 | 0x00100000  # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE


@contextlib.contextmanager
def _windows_process(pid: int, access: int = 0):
    """A handle to the process ``pid`` (None when it cannot be opened), closed at the end."""
    handle = _kernel32().OpenProcess(_PROCESS_QUERY | access, False, pid)
    try:
        yield handle
    finally:
        if handle:
            _kernel32().CloseHandle(handle)


def _windows_marker(handle) -> str | None:
    """The creation time of the running process behind ``handle`` (process_marker), else None."""
    from ctypes import byref, wintypes  # noqa: PLC0415
    created, *others = [wintypes.FILETIME() for _ in range(4)]
    if not handle or _kernel32().WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT or \
            not _kernel32().GetProcessTimes(handle, byref(created), *map(byref, others)):
        return None
    return str(created.dwHighDateTime << 32 | created.dwLowDateTime)


def _alive(pid: int) -> bool:
    """Whether a process ``pid`` exists; it may be another program that got a reused ID (_record_alive)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415
        with _windows_process(pid) as handle:
            if not handle:
                return ctypes.get_last_error() == _ACCESS_DENIED  # another user's
            return _kernel32().WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def process_marker(pid: int) -> str | None:
    """When the running process ``pid`` started, in the system's own terms: with the ID it names one process for
    good, which the ID alone does not (systems reuse it). None when there is no such process or it cannot be told."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        with _windows_process(pid) as handle:
            return _windows_marker(handle)
    try:
        if sys.platform.startswith("linux"):
            state, *fields = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            return None if state in "ZX" else f"{boot}:{fields[18]}"  # field 22, starttime (ticks since the boot)
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10,
                             env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"}, stdin=subprocess.DEVNULL)
        return " ".join(out.stdout.split()) or None
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def process_start(pid: int) -> tuple[float, str] | None:
    """When the running process ``pid`` started (seconds since the epoch, to about a second) and its program's path,
    None when either cannot be told."""
    marker = process_marker(pid)
    if marker is None:
        return None
    try:
        if sys.platform == "win32":
            import ctypes  # noqa: PLC0415
            with _windows_process(pid) as handle:
                name = ctypes.create_unicode_buffer(32768)
                if not _kernel32().QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(ctypes.c_ulong(len(name)))):
                    return None
            return int(marker) / 1e7 - 11644473600, name.value  # 100 ns steps since 1601
        if sys.platform.startswith("linux"):
            [boot] = re.findall(r"^btime (\d+)$", Path("/proc/stat").read_text(), re.MULTILINE)
            return int(boot) + int(marker.rpartition(":")[2]) / os.sysconf("SC_CLK_TCK"), os.readlink(f"/proc/{pid}/exe")
        out = subprocess.run(["ps", "-ww", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL)
        return calendar.timegm(time.strptime(marker, "%a %b %d %H:%M:%S %Y")), out.stdout.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@functools.lru_cache(maxsize=1)
def _own_marker(pid: int) -> str | None:
    return process_marker(pid)


def own_record() -> dict:
    """What a record of this process holds to name it: ``pid`` and ``process`` (process_marker)."""
    marker = _own_marker(os.getpid())
    return {"pid": os.getpid()} | ({"process": marker} if marker else {})


def _record_alive(doc: dict) -> bool:
    """Whether the process a record names (own_record) still runs. A record without ``process`` (an earlier version's)
    or a process that cannot be examined is judged by the ID alone."""
    try:
        pid = int(doc.get("pid", 0))
    except (TypeError, ValueError):
        return False
    if not _alive(pid):
        return False
    marker = process_marker(pid) if doc.get("process") else None
    return marker is None or marker == doc["process"]


def _stop_recorded(pid: int, marker: str | None, grace: float = 3.0) -> bool:
    """Stop the process ``pid`` if it is the one that started at ``marker``, never another one; whether it is gone.
    POSIX: its process group (every Child leads one), SIGTERM and then SIGKILL. Windows: TerminateProcess through the
    handle that was checked."""
    if not marker or process_marker(pid) != marker:
        return True
    if sys.platform == "win32":
        with _windows_process(pid, _PROCESS_TERMINATE) as handle:
            if _windows_marker(handle) != marker:
                return process_marker(pid) != marker  # gone meanwhile, or not ours to stop
            _kernel32().TerminateProcess(handle, 1)
            return _kernel32().WaitForSingleObject(handle, 5000) != _WAIT_TIMEOUT
    for sig, wait_s in ((signal.SIGTERM, grace), (signal.SIGKILL, 2.0)):
        with contextlib.suppress(OSError):
            if process_marker(pid) == marker:
                (os.killpg if os.getpgid(pid) == pid else os.kill)(pid, sig)
        deadline = time.monotonic() + wait_s
        while process_marker(pid) == marker and time.monotonic() < deadline:
            time.sleep(0.05)
    return process_marker(pid) != marker


#: The job objects of this process (Windows), by whether their processes' own children belong to them too.
_JOBS: dict[bool, int] = {}
_JOBS_LOCK = threading.Lock()


def _job(tree: bool) -> int | None:
    """The kill-on-close job object of this process: Windows ends its processes when this process's handle, the only
    one (never inherited), is closed, however this process ends."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", w.DWORD), ("working_set", ctypes.c_size_t * 2),
                    ("processes", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD * 2),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    with _JOBS_LOCK:
        if tree not in _JOBS:
            job = _kernel32().CreateJobObjectW(None, None)
            # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, and JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK without the tree
            limits = Limits(flags=0x2000 | (0 if tree else 0x1000))
            if not job or not _kernel32().SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                return None
            _JOBS[tree] = job
        return _JOBS[tree]


def end_with_launcher(proc: subprocess.Popen, tree: bool) -> bool:
    """Windows: make ``proc`` end with this process even when no cleanup runs (TerminateProcess, a crash); with
    ``tree`` whatever it starts, too. Whether that worked (elsewhere False: stop_left_children covers both).

    Only the children are in the job, never this process, so a browser it opens for the user stays. The process is
    assigned right after its creation: Python and Node take far longer to start a process of their own, and one whose
    launcher dies in between is left to stop_left_children. A job around this process (the desktop app's, a CI
    runner's) is no obstacle: Windows 8 and later nest jobs."""
    if sys.platform != "win32":
        return False
    job = _job(tree)
    return bool(job and _kernel32().AssignProcessToJobObject(job, int(proc._handle)))


def record_child(bundle: "Bundle", child: "Child", info: dict | None = None) -> None:
    """Record a Child (CHILD_RECORD) with this launcher, and a verified Viewer's descriptor (``info``). Child.stop
    removes the record."""
    if path := record_runtime(bundle, child.name, child.proc.pid, info):
        child.record = path


def record_runtime(bundle: "Bundle", name: str, pid: int, info: dict | None = None) -> Path | None:
    """Keep the runtime and launcher identities together so the next start can check both."""
    marker = process_marker(pid)
    if marker is None:
        return None
    path = bundle.data / "oso" / "run" / CHILD_RECORD.format(pid=pid)
    try:
        write_private(path, {"name": name, "pid": pid, "process": marker, "launcher": own_record()} |
                      {key: info[key] for key in ("instance_id", "endpoint_file") if info and key in info})
    except OSError:
        return None
    return path


def stop_left_children(bundle: "Bundle") -> None:
    """Stop the Viewers and runtimes of this data folder whose launcher ended without its cleanup (killed, a
    crash), and retract those Viewers' descriptors: else a Viewer would be reused by this start and stopped by none.
    Those of a launcher that still runs are left alone, and so is a process that is not exactly the recorded one."""
    for path in sorted((bundle.data / "oso" / "run").glob(CHILD_RECORD.format(pid="*"))):
        doc = read_json(path)
        launcher, pid = doc.get("launcher"), doc.get("pid")
        if isinstance(launcher, dict) and _record_alive(launcher):
            continue
        if isinstance(pid, int):
            running = bool(doc.get("process")) and process_marker(pid) == doc["process"]
            if not _stop_recorded(pid, doc.get("process")):
                print(f"The {doc.get('name')} of an earlier start (process {pid}) could not be stopped.",
                      file=sys.stderr, flush=True)
                continue
            if running:
                print(f"Stopped the {doc.get('name')} (process {pid}) of an earlier start that ended without its "
                      "cleanup.", file=sys.stderr, flush=True)
        together([lambda doc=doc: retract_descriptor(bundle, doc, wait_s=0.5)], RETRACT_LIMIT_S)
        with contextlib.suppress(OSError):
            path.unlink()
    stop_children_of_1_2(bundle)


def stop_children_of_1_2(bundle: "Bundle") -> None:
    """The same for a launcher up to 1.2.0, which made no child records: its launcher.json names the workbench runtime
    and the Viewer, and its VIEWER_STATUS the projects whose own Viewer it had started. Such a runtime keeps the
    conversations it had open, so none of them can go on in the new one. A process is stopped only when it was there
    before the file that names it was written, which rules out a reused ID, and its program is the Node.js or Python of
    an OS Optics folder."""
    record = bundle.data / "oso" / "run" / "launcher.json"
    doc = read_json(record)
    try:
        written = record.stat().st_mtime + 2  # process_start is good to about a second
    except OSError:
        return

    def named(pid, program: str, before: float = written) -> bool:
        found = process_start(pid) if isinstance(pid, int) else None
        return found is not None and found[0] <= before and \
            f"/runtime/{program}/" in os.path.normcase(found[1]).replace("\\", "/")

    launcher = doc.get("pid")
    if doc.get("process") or not isinstance(launcher, int):  # a later version's, or no record
        return
    if _alive(launcher) and (process_start(launcher) or (0.0, ""))[0] <= written:  # it still runs
        return
    viewer = doc.get("viewer") if isinstance(doc.get("viewer"), dict) else {}
    for name, pid, program in (("workbench", doc.get("workbench_pid"), "node"),
                               ("Viewer", None if viewer.get("reused") else viewer.get("pid"), "python")):
        if named(pid, program) and _stop_recorded(pid, process_marker(pid)):
            print(f"Stopped the {name} (process {pid}) of an earlier start that ended without its cleanup.",
                  file=sys.stderr, flush=True)
            if pid == viewer.get("pid"):
                together([lambda: retract_descriptor(bundle, viewer, wait_s=0.5)], RETRACT_LIMIT_S)
    status = read_json(bundle.data / VIEWER_STATUS)

    def stop_project_viewer(entry: dict) -> None:
        descriptor = Path(entry["path"]).joinpath(*DESCRIPTOR_REL)
        info = read_json(descriptor)
        if entry.get("state") == "running" and entry.get("instance_id") == info.get("instance_id") and \
                named(info.get("pid"), "python", descriptor.stat().st_mtime + 2) and \
                _stop_recorded(info["pid"], process_marker(info["pid"])):
            print(f"Stopped the Viewer (process {info['pid']}) of an earlier start that ended without its cleanup.",
                  file=sys.stderr, flush=True)
            retract_descriptor(bundle, {**info, "endpoint_file": str(descriptor)}, wait_s=0.5)

    if status.get("pid") == launcher:  # the limit: a project folder may lie on a drive that is away
        together([lambda entry=entry: stop_project_viewer(entry) for entry in status.get("workspaces") or []],
                 limit_s=6.0)


#: How long the main loop or a quit waits for a Viewer's descriptor to be removed: it lies in the project folder, and
#: a file call on an unreachable network drive can take a minute. The next start replaces one that stays behind.
RETRACT_LIMIT_S = 1.0


def together(works, limit_s: float | None = None) -> None:
    """Run every callable in a (daemon) thread of its own and wait for them, at most ``limit_s`` in all."""
    def run(work) -> None:
        with contextlib.suppress(Exception):
            work()

    threads = [threading.Thread(target=run, args=(work,), daemon=True) for work in works]
    for thread in threads:
        thread.start()
    deadline = None if limit_s is None else time.monotonic() + limit_s
    for thread in threads:
        thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))


# ------------------------------------------------------------------------------------------------- children

# Every process this launcher starts gets ``stdin=subprocess.DEVNULL`` (or its own ``input``), never the launcher's
# stdin. The desktop supervisor keeps a thread blocked reading its stdin, the app's pipe (desktop_supervisor:
# watch_stdin). On Windows that pipe is synchronous: while the read is pending, every other operation on the pipe
# waits behind it, in any process that holds it. A child that inherited it stops as soon as it touches its own stdin,
# which Python does while it starts, so the helper runs no code and ends in its timeout (a project's Viewer then
# never starts: VIEWER_FAILED, TimeoutExpired). tests/test_launcher_children.py checks every call in this file.

class Child:
    """A managed child process whose output goes to a log file; ``first_line`` / ``match`` read its stdout. On Windows
    it ends with this process however that ends (end_with_launcher); what the workbench runtime starts is left out:
    it may be an editor or a browser opened for the user. ``idle`` runs it only with processor time nothing else wants
    (Windows; elsewhere the child calls os.nice)."""

    record: Path | None = None  # record_child
    #: POSIX: how long ``stop`` waits before it asks a second time (WORKBENCH_STOP_AGAIN_S); None: it asks once.
    stop_again_s: float | None = None

    def __init__(self, name: str, argv: list[str], *, env: dict, cwd: Path, log: Path, idle: bool = False) -> None:
        self.name = name
        log.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(log, "a", encoding="utf-8", errors="replace")  # noqa: SIM115
        self._log(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {name} starts")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        if idle and sys.platform == "win32":
            flags |= subprocess.IDLE_PRIORITY_CLASS
        self.proc = subprocess.Popen(argv, env=env, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, creationflags=flags,
                                     start_new_session=sys.platform != "win32")
        if not end_with_launcher(self.proc, tree=name != "workbench") and sys.platform == "win32":
            self._log(f"[{name}] no job object: this process may outlive a launcher that is killed")
        self.lines: list[str] = []
        self.stderr: list[str] = []
        self._event = threading.Event()
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, self.stderr), daemon=True).start()

    def _log(self, line: str) -> None:
        """Without a log when the disk is full: a pipe nobody reads any more would block the child at its next line."""
        with contextlib.suppress(OSError, ValueError):  # ValueError: closed by ``stop``
            self.log.write(line + "\n")
            self.log.flush()

    def _pump(self, stream, sink: list[str]) -> None:
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            sink.append(line)
            self._log(f"[{self.name}] {redact_token(line)}")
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
            again = self.stop_again_s if sys.platform != "win32" else None
            waits = [grace] if again is None or again >= grace else [again, grace - again]
            for wait_s in waits:
                with contextlib.suppress(OSError):
                    if sys.platform == "win32":
                        self.proc.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        os.killpg(self.proc.pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(wait_s)
                    break
            else:
                with contextlib.suppress(OSError):
                    if sys.platform == "win32":
                        self.proc.kill()
                    else:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(5)
        with contextlib.suppress(OSError):  # what a full disk did not take
            self.log.close()
        if self.record is not None and self.proc.poll() is not None:
            with contextlib.suppress(OSError):
                self.record.unlink()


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


# ------------------------------------------------------------------------------------------------- Python's caches

# The agent's commands run in the runtime's sandbox, which lets them read the data and program folders but not write
# them. Python's bytecode cache and Matplotlib's font list therefore never got filled for what only those commands
# import, and each command compiled it again. A bundle ships the bytecode (bundled_bytecode); the launcher fills the rest
# (everything, for a bundle without it), outside the sandbox: the sandbox must not write the caches, because an
# unconfined process (the Viewer) would later run what was put there.

def link_user_fonts(data: Path, environ: dict[str, str]) -> None:
    """Linux: make the fonts the user installed for themselves visible to the children. Fontconfig, Matplotlib, Pillow
    and LibreOffice look for them in XDG_DATA_HOME/fonts, and the children's XDG_DATA_HOME is a folder of the data
    folder (child_environment). Without the link a figure with Chinese labels shows boxes although a font is installed.
    A folder that holds fonts already is left alone, and so is a data folder on a drive that cannot hold links."""
    if not sys.platform.startswith("linux"):
        return
    link = data.joinpath(*USER_FONTS.split("/"))
    with contextlib.suppress(OSError, RuntimeError):  # RuntimeError: no home folder
        base = environ.get("XDG_DATA_HOME") or ""
        fonts = (Path(base) if os.path.isabs(base) else Path.home() / ".local" / "share") / "fonts"
        if os.path.realpath(fonts) == os.path.realpath(link):  # linked already, or started by a child of OS Optics
            return
        if link.is_symlink():
            link.unlink()
        elif link.is_dir():
            link.rmdir()  # only an empty one
        if fonts.is_dir():
            link.symlink_to(fonts)


def font_folders(data: Path) -> list[Path]:
    """Where a font a person installs goes, in the folders Matplotlib searches; the user's own folder last."""
    home = Path.home()
    if sys.platform == "win32":
        return [Path(os.environ.get("WINDIR") or "C:\\Windows", "Fonts"),
                home / "AppData" / "Local" / "Microsoft" / "Windows" / "Fonts"]
    if sys.platform == "darwin":
        return [Path("/Library/Fonts"), home / "Library" / "Fonts"]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".fonts",
            data.joinpath(*USER_FONTS.split("/"))]


def fonts_changed_at(data: Path) -> int:
    """The newest change of a font folder: installing or removing a font changes the folder it lies in. Matplotlib
    never looks again once it has a list, and the agent's commands cannot renew it."""
    newest = 0
    with contextlib.suppress(OSError, RuntimeError):  # RuntimeError: no home folder
        for top in font_folders(data):
            for folder, _names, _files in os.walk(top):
                with contextlib.suppress(OSError):
                    newest = max(newest, os.stat(folder).st_mtime_ns)
    return newest


def python_caches_key(bundle: Bundle) -> dict:
    """What the caches were filled for: another version, build, installation or folder, or a font installed since,
    needs them filled again."""
    try:
        built = (bundle.root / "SHA256SUMS").stat()
        stamp = [built.st_size, built.st_mtime_ns]
    except OSError:
        stamp = []
    return {"version": bundle.version, "root": str(bundle.root), "build": stamp, "fonts": fonts_changed_at(bundle.data)}


def python_caches_filled(bundle: Bundle) -> bool:
    record = read_json(bundle.data / PYTHON_CACHES_RECORD)
    files = record.get("files")
    return record.get("bundle") == python_caches_key(bundle) and isinstance(files, list) and \
        all(isinstance(name, str) and os.path.exists(name) for name in files)  # a deleted cache is filled again


def start_python_caches(bundle: Bundle, env: dict) -> Child | None:
    """Start filling Python's caches in the background (fill_python_caches in a process of its own, which the caller
    stops with its other children); None when they are filled already or it cannot start. Never an error: without the
    caches every command still works, only slower."""
    try:
        if not bundle.python.is_file() or python_caches_filled(bundle):
            return None
        argv = [str(bundle.python), "-I", "-B", str(Path(__file__).resolve()), "--fill-python-caches",
                "--data-dir", str(bundle.data)]
        return Child("python-caches", argv, env=env | {"OSO_ROOT": str(bundle.root)}, cwd=bundle.root,
                     log=bundle.data / "oso" / "logs" / "python-caches.log", idle=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def python_sources():
    """The modules of this Python (sys.path of ``python -I``), OS Optics' own packages first."""
    folders = [Path(entry) for entry in sys.path if os.path.isdir(entry)]
    own = [package for folder in folders for package in sorted(folder.glob("os_optics*")) if package.is_dir()]
    for top in own + folders:
        for folder, names, files in os.walk(top):
            names[:] = sorted(name for name in names if name not in PYTHON_CACHES_SKIPPED)
            for name in sorted(files):
                if name.endswith(".py"):
                    yield os.path.join(folder, name)


def _try_lock(handle) -> bool:
    """Lock an open file without waiting; the system releases it when the process ends, however it ends."""
    try:
        if sys.platform == "win32":
            import msvcrt  # noqa: PLC0415
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def fill_python_caches(bundle: Bundle) -> int:
    """--fill-python-caches, run by start_python_caches with the bundled Python: compile the modules the tools can
    import, where own_bytecode's rule puts them (nothing when the bundle ships its bytecode: the cache an older version
    left in a separate data folder is then removed), and save Matplotlib's font list. Each compiled file is written whole and an up-to-date one is kept, so a run that was cut short goes on at
    the next start. A module whose cache cannot be written (a path past MAX_PATH) is left out, as Python itself does."""
    import compileall  # noqa: PLC0415
    import importlib.util  # noqa: PLC0415
    import warnings  # noqa: PLC0415
    warnings.simplefilter("ignore")  # other projects' code
    if hasattr(os, "nice"):
        os.nice(19)
    launcher, began, files, key = os.getppid(), time.monotonic(), [], python_caches_key(bundle)
    lock = bundle.data / "oso" / "run" / "python-caches.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a", encoding="utf-8") as handle:
        if not _try_lock(handle) or python_caches_filled(bundle):  # another start is filling them, or just has
            return 0
        if sys.dont_write_bytecode:
            shutil.rmtree(bundle.data / PYCACHE_DIR, ignore_errors=True)
        for source in python_sources() if not sys.dont_write_bytecode else ():
            if os.getppid() != launcher:  # the launcher was killed (POSIX)
                return 0
            compileall.compile_file(source, quiet=2)
            if not files:
                files.append(importlib.util.cache_from_source(source))
                if not os.path.exists(files[0]):
                    put_line(f"the bytecode cache cannot be written: {files[0]}")
                    return 0
        if importlib.util.find_spec("matplotlib") is not None:
            for left in (bundle.data / "mpl").glob("*.matplotlib-lock"):  # by a process killed while it saved the list
                with contextlib.suppress(OSError):
                    if time.time() - left.stat().st_mtime > 60:
                        left.unlink()
            for old in (bundle.data / "mpl").glob("fontlist-*.json"):  # Matplotlib would keep it as it is
                with contextlib.suppress(OSError):
                    old.unlink()
            import matplotlib  # noqa: PLC0415
            from matplotlib.font_manager import FontManager  # noqa: PLC0415 - importing it saves the list
            files.append(os.path.join(matplotlib.get_cachedir(), f"fontlist-v{FontManager.__version__}.json"))
        write_private(bundle.data / PYTHON_CACHES_RECORD, {"bundle": key, "files": files})
    put_line(f"filled in {time.monotonic() - began:.1f} s")  # nobody reads it when the launcher was killed meanwhile
    return 0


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


def ensure_tree_store(bundle: Bundle, workspace: Path, env: dict) -> bool:
    """Whether the workspace holds a design-tree store (``.os-optics/VERSION``), creating one through the bundled
    Kit's API when there is none. False only for a Kit without design trees; a store the Kit refuses (another
    schema version, damaged) keeps the Viewer from starting."""
    if (workspace / ".os-optics" / "VERSION").is_file():
        return True
    argv = [str(bundle.python), "-s", "-P", "-c", _CREATE_STORE, str(workspace)]
    out = subprocess.run(argv, env=env, cwd=str(workspace), capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=120, stdin=subprocess.DEVNULL)
    doc = _json_line(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else None
    if out.returncode != 0 or doc is None:
        raise LaunchError("TREE_STORE", f"could not create the design-tree store of the workspace {workspace}",
                          out.stderr[-2000:])
    created = doc.get("store") == "ok" and (workspace / ".os-optics" / "VERSION").is_file()
    if created:
        with contextlib.suppress(OSError):
            bundle.remember_created_store(workspace)  # --import-data may replace it while nobody has used it
    return created


def viewer_target(bundle: Bundle, workspace: Path, env: dict) -> list[str]:
    """The Viewer's input, chosen so that its descriptor is ``<workspace>/.os-optics/run/viewer.json``, the file the
    workbench plugin reads. The workspace gets a design-tree store first (created with the Kit's API when missing).

    The delivered Project (else a starter Project at the workspace root) is viewed with ``--tree <workspace>``
    (os-optics-kit#161), which publishes the descriptor in that workspace and records it as the descriptor's
    ``tree_root``. A Kit without design trees gets the starter Project alone."""
    workspace = workspace.resolve()
    if not ensure_tree_store(bundle, workspace, env):
        return [str(starter_file(bundle, workspace, env))]
    project = delivered_project(workspace) or starter_file(bundle, workspace, env)
    return [str(project), "--tree", str(workspace)]  # --tree after PATH (os-optics-kit view)


def project_problem(path: Path) -> str | None:
    """Why the Viewer could not open ``path`` as a Project at all (damaged by a power loss, half written, another
    document), None when it looks like one."""
    try:
        doc = json.loads(path.read_bytes())  # as the Kit reads it: UTF-16 and a byte order mark are fine
    except OSError as exc:
        return exc.strerror or type(exc).__name__
    except ValueError:
        return "not JSON"
    return None if isinstance(doc, dict) and doc.get("schema") == "opensci.project" else "not a Project document"


def delivered_project(workspace: Path) -> Path | None:
    """The workspace's delivered Project, for the Viewer to open with; one it could not open is only named."""
    delivered = workspace / "deliverable" / "project.json"
    if not delivered.is_file():
        return None
    why = project_problem(delivered)
    if why:
        say("viewer.project_unread", file=sys.stderr, path=delivered, why=why)
    return None if why else delivered


def starter_at(path: Path, bundle: Bundle, env: dict) -> Path:
    """The starter Project at ``path``, OS Optics' own file: written when it is missing or can no longer be read."""
    if not path.is_file() or project_problem(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        staged = path.with_name(path.name + STAGED_SUFFIX)
        staged.write_bytes(starter_project(bundle, env))
        os.replace(staged, path)
    return path


def starter_file(bundle: Bundle, workspace: Path, env: dict) -> Path:
    return starter_at(workspace / ".os-optics-viewer-start.json", bundle, env)


#: A catalog-free Kit case: the Viewer's starter Project must not need the online catalog.
STARTER_CASE = "ideal-lens-focus"


def starter_project(bundle: Bundle, env: dict) -> bytes:
    """A native Project for the Viewer to show before the first design: a catalog-free Kit case, else the engine's
    example (which needs the catalog)."""
    with tempfile.TemporaryDirectory(dir=env.get("TMPDIR")) as tmp:
        out = subprocess.run(bundle.tool("os-optics-kit") + ["cases", "copy", STARTER_CASE, "--dest", tmp], env=env,
                             capture_output=True, timeout=300, cwd=tmp, stdin=subprocess.DEVNULL)
        project = Path(tmp) / STARTER_CASE / "project.json"
        if out.returncode == 0 and project.is_file():
            return project.read_bytes()
        out = subprocess.run(bundle.tool("os-optics") + ["project", "example"], env=env, capture_output=True,
                             timeout=300, cwd=tmp, stdin=subprocess.DEVNULL)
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


def keep_published(bundle: Bundle, info: dict, descriptor: dict | None) -> dict | None:
    """Publish the ``descriptor`` of a Viewer this launcher runs again when its file has gone or names a Viewer that
    does not answer: another OS Optics (another data folder) that opened the same project replaces it, and removes its
    own when it quits. One that names another Viewer at work stays. Returns the descriptor to pass the next time."""
    if not info.get("instance_id") or not info.get("endpoint_file"):
        return None
    sys.path.insert(0, str(_site_packages(bundle)))
    try:
        from os_optics_kit.viewer import endpoint  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    place = Path(info["endpoint_file"])
    with endpoint.locked(place, 0.5):
        current = endpoint.read_descriptor(place)
        if current is not None and current.get("instance_id") == info["instance_id"]:
            return current
        if descriptor is not None and (current is None or not endpoint.probe(current)):
            endpoint.publish(place, descriptor)
    return descriptor


def exact_origin(origin: str) -> str:
    """``origin`` as a browser serializes it when it is a custom-scheme origin of one host label (``DSH-APP://APP`` is
    ``dsh-app://app``); any other value unchanged (the Kit, when it can be asked, decides those)."""
    parts = urlsplit(origin.strip())
    scheme, host = (parts.scheme or "").lower(), parts.netloc.lower()
    if scheme and scheme not in ("http", "https") and re.fullmatch(r"[a-z0-9-]+", host or "") and \
            not parts.path and not parts.query and not parts.fragment:
        return f"{scheme}://{host}"
    return origin


def kit_parent_origin(bundle: Bundle, origin: str) -> str:
    """The ``--parent-origin`` the bundled Kit is given so that its Viewer admits the workbench page at ``origin``.

    The exact origin, in the Kit's canonical spelling, whenever the Kit accepts it (os_optics_kit.viewer.embed:
    validate_parent_origin; a Kit with C2 accepts ``<custom-scheme>://<host>``, so the desktop app's ``dsh-app://app``
    admits no other ``dsh-app://`` page). Without an importable Kit the exact origin is given too (exact_origin), and
    the Viewer reports any refusal itself. Only a Kit whose grammar refuses the exact custom-scheme origin (Kit 0.8.0)
    gets the scheme source (``dsh-app:``), the narrowest form such a Kit offers; verify_viewer then still requires
    that the Viewer admits exactly what it was given."""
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
        return exact_origin(origin)
    for candidate in candidates:
        try:
            canonical = embed.validate_parent_origin(candidate)
        except Exception:  # noqa: BLE001 - EMBED_ORIGIN_INVALID: try the next form
            continue
        if candidate == origin or embed.origin_allowed(exact_origin(origin), (canonical,)):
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


def start_viewer(bundle: Bundle, workspace: Path, parent_origin: str, env: dict,
                 target_of=None, on_spawn=None) -> tuple[Child | None, dict]:
    """Start (or reuse) the Viewer of ``workspace`` for the workbench page at ``parent_origin``; it is given that origin
    in the form the bundled Kit accepts (kit_parent_origin) and verified to admit exactly that. ``target_of`` chooses
    the Viewer's input (viewer_target, the OS Optics workspace's; project_viewer_target for a project's).
    ``on_spawn(child)`` is called as soon as the Kit process exists, before it is ready (ProjectViewers.close stops a
    start that is still under way through it)."""
    parent_origin = kit_parent_origin(bundle, parent_origin)
    target = (target_of or viewer_target)(bundle, workspace, env)
    tree_root = Path(target[target.index("--tree") + 1]) if "--tree" in target else None
    argv = bundle.tool("os-optics-kit") + ["view", *target, "--live", "--embed",
                                          "--ensure", "--no-open", "--port", "0", "--parent-origin", parent_origin]
    child = Child("viewer", argv, env=env, cwd=workspace, log=bundle.data / "oso" / "logs" / "viewer.log")
    try:
        record_child(bundle, child)
        if on_spawn is not None:
            on_spawn(child)
        record = child.wait_for(_json_line, VIEWER_START_TIMEOUT_S)
        if record is None or record.get("error"):
            _wait_exit(child, 10, "the OS Optics Viewer reported an error but did not exit")
            error = record.get("error") if record else None
            if error is None:
                error = next((doc.get("error") for doc in map(_json_line, child.stderr) if doc and doc.get("error")), None)
            code = (error or {}).get("code", "VIEWER_FAILED")
            message = (error or {}).get("message", "the Viewer exited before it was ready")
            hint = " (IPv4 loopback 127.0.0.1 is required)" \
                if str(code).startswith("EMBED_") and code not in VIEWER_OPTIONAL_ERRORS else ""
            path = (error or {}).get("path")
            if path and str(path) not in str(message):
                message = f"{message} ({path})"
            raise LaunchError(code, f"the OS Optics Viewer could not start: {message}{hint}",
                              "\n".join(child.stderr[-20:]))
        if record.get("reused"):
            _wait_exit(child, 30, "the OS Optics Viewer's reuse check did not exit", raise_error=True)
            child.stop()
            return None, verify_viewer(bundle, workspace, parent_origin, record, env, tree_root) | {"reused": True}
        info = verify_viewer(bundle, workspace, parent_origin, record, env, tree_root) | {"reused": False}
        record_child(bundle, child, info)
        return child, info
    except BaseException:  # any failure, or a stop signal: the caller never learns of this process
        child.stop()
        raise


#: Viewer startup errors after which OS Optics still starts, without the embedded Viewer: a folder above the
#: workspace that another user owns or may write to (the Kit's endpoint rule, like ssh's StrictModes, refuses to
#: publish the Viewer's private descriptor there). It stays off for this start; after any other error it is tried again
#: (WorkspaceViewer).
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
                        warned: set | None = None, target_of=None, on_spawn=None) -> tuple[Child | None, dict]:
    """``start_viewer``; a VIEWER_OPTIONAL_ERRORS refusal gives no Viewer (None) and its ``viewer_off`` record, after
    a warning on stderr (once per reason in ``warned``). The workbench then shows that no Viewer runs for the
    workspace: no descriptor is published."""
    try:
        return start_viewer(bundle, workspace, parent_origin, env, target_of, on_spawn)
    except LaunchError as exc:
        if exc.code not in VIEWER_OPTIONAL_ERRORS:
            raise
        info = viewer_off(exc)
        if warned is None or info["reason"] not in warned:
            put_line(viewer_off_warning(info, bundle), sys.stderr)
        if warned is not None:
            warned.add(info["reason"])
        return None, info


#: One rule for every Viewer, the OS Optics workspace's and the projects': one that ends or cannot start is started
#: again at once, and after VIEWER_RETRY_S the second time. After VIEWER_TRIES failures in a row it counts as failed:
#: the user can see it, and the next tries come after VIEWER_PAUSE_S, then after twice the pause before, at most
#: VIEWER_PAUSE_MAX_S. A Viewer that ran for VIEWER_STEADY_S starts counting again.
VIEWER_TRIES = 3
VIEWER_RETRY_S = 5.0
VIEWER_PAUSE_S = 60.0
VIEWER_PAUSE_MAX_S = 1800.0
VIEWER_STEADY_S = 300.0
#: How often a reused Viewer (one this launcher did not start) is checked to be still running.
REUSED_CHECK_S = 10.0
#: The reason given for a Viewer that starts and then ends each time.
VIEWER_ENDS_AGAIN = "the Viewer stopped again after each start"


class ViewerTries:
    """How often one Viewer failed in a row, and when it may be started again (``next``)."""

    def __init__(self, now: float) -> None:
        self.failures, self.next = 0, now
        self.since: float | None = None  # when the running Viewer became ready

    @property
    def exhausted(self) -> bool:
        return self.failures >= VIEWER_TRIES

    def ready(self, now: float) -> None:
        self.since = now

    def steady(self, now: float) -> bool:
        return self.since is not None and now - self.since >= VIEWER_STEADY_S

    def failed(self, now: float) -> None:
        """It ended, or did not start."""
        if self.steady(now):
            self.failures = 0
        self.since = None
        self.failures += 1
        if self.exhausted:
            pause = min(VIEWER_PAUSE_S * 2 ** min(self.failures - VIEWER_TRIES, 16), VIEWER_PAUSE_MAX_S)
        else:
            pause = VIEWER_RETRY_S if self.failures > 1 else 0.0
        self.next = now + pause


class WorkspaceViewer:
    """The OS Optics workspace's Viewer. ``start`` starts it the first time, in the caller's thread; whatever keeps it
    from starting is raised. From then on ``tick`` (the start's 1 s loop) starts it again when it has ended or could
    not start (``failed``), by the rule above, in a thread of its own: a start may take VIEWER_START_TIMEOUT_S, and the
    loop has other work. No failure of the Viewer ends the workbench with its running conversations.

    ``info`` is the record of the Viewer that runs, or says why none does (viewer_off); ``publish`` gets each new one,
    from ``tick``. People read of the first VIEWER_TRIES failures in a row, and that it runs again; after that only
    the record changes. A Viewer the Kit refuses in this folder (VIEWER_OPTIONAL_ERRORS) stays off. One the Kit reused
    is not this launcher's and never stopped by it, but once it has ended the same rule applies: ``--ensure`` then
    finds the one its owner started again, or starts one. ``stop``: from any thread, more than once; nothing is started
    after it."""

    def __init__(self, bundle: Bundle, workspace: Path, parent_origin: str, env: dict, warned: set | None = None,
                 publish=lambda info: None, clock=time.monotonic) -> None:
        self.bundle, self.workspace, self.parent_origin, self.env = bundle, workspace, parent_origin, env
        self.warned, self.publish, self.clock = warned, publish, clock
        self.child: Child | None = None
        self.info: dict = {}
        self.tries = ViewerTries(clock())
        self._waiting = False  # none runs, and it is to be started again
        self._reused: dict | None = None  # the process of a reused Viewer, as own_record names one
        self._checked = 0.0  # when it was last seen running
        self._spawned: Child | None = None  # the Kit process of the start under way
        self._worker: threading.Thread | None = None
        self._failure: Exception | None = None
        self._lock = threading.Lock()
        self._closed = False

    def start(self) -> dict:
        child, info = start_viewer_or_off(self.bundle, self.workspace, self.parent_origin, self.env, self.warned,
                                          on_spawn=self._on_spawn)
        reused = {"pid": info.get("pid"), "process": process_marker(info.get("pid") or 0)} \
            if info.get("reused") else None
        with self._lock:
            self.child, self.info, self._spawned = child, info, None
            self._reused, self._checked = reused, self.clock()
            closed = self._closed
        if child is not None or reused is not None:
            self.tries.ready(self.clock())
        if closed:  # ``stop`` came between the Viewer's start and its record here
            self.stop(2.0)
        return info

    def failed(self, exc: Exception) -> dict:
        """The start failed: count it, and try again later."""
        self.info = viewer_off(exc if isinstance(exc, LaunchError)
                               else LaunchError("VIEWER_FAILED", f"{type(exc).__name__}: {exc}"))
        self.tries.failed(self.clock())
        self._waiting = True
        return self.info

    def tick(self) -> None:
        if self._closed or (self._worker is not None and self._worker.is_alive()):
            return
        if self._worker is not None:  # a start has ended
            self._worker, failure, self._failure = None, self._failure, None
            if failure is not None:
                self.failed(failure)
                self._say_failed()
            self.publish(self.info)
        now = self.clock()
        if self.child is not None or self._reused is not None:
            if self._runs(now):
                if self.tries.exhausted and self.tries.steady(now):
                    self.tries.failures = 0
                    say("viewer_back", file=sys.stderr)
                return
            if self._closed:  # ended by ``stop``
                return
            self._ended(now)
        if self._waiting and now >= self.tries.next:
            self._waiting = False
            self._worker = threading.Thread(target=self._start_again, name="oso-viewer", daemon=True)
            self._worker.start()

    def _runs(self, now: float) -> bool:
        if self.child is not None:
            return self.child.proc.poll() is None
        if now - self._checked < REUSED_CHECK_S:
            return True
        self._checked = now
        return _record_alive(self._reused)

    def _ended(self, now: float) -> None:
        """The Viewer ended by itself."""
        self._discard(2.0)
        self.child, self._reused, self._waiting = None, None, True
        self.tries.failed(now)
        if self.tries.exhausted:
            self.info = viewer_off(LaunchError("VIEWER_FAILED", VIEWER_ENDS_AGAIN))
            self._say_failed()
            self.publish(self.info)
        else:
            say("viewer_restart", file=sys.stderr)

    def _say_failed(self) -> None:
        if self.tries.failures <= VIEWER_TRIES:
            say("viewer_restart_failed", file=sys.stderr, product=PRODUCT, reason=self.info["reason"],
                code=self.info["disabled"])

    def _start_again(self) -> None:
        try:
            if not self._closed:
                self.start()
        except Exception as exc:  # noqa: BLE001 - an error of the Kit's own code, too
            self._failure = exc

    def _on_spawn(self, child: Child) -> None:
        with self._lock:
            self._spawned = child
            closed = self._closed
        if closed:
            child.stop(2.0)

    def _discard(self, grace: float) -> None:
        """Stop the Viewer, and retract its descriptor only once its process has exited: a Viewer that survived its
        stop keeps the descriptor that lets the next --ensure find it."""
        child, info = self.child, self.info
        if child is not None:
            child.stop(grace)  # one that has ended: closes its log and removes its record
            if child.proc.poll() is not None:
                together([lambda: retract_descriptor(self.bundle, info, wait_s=0.5)], RETRACT_LIMIT_S)

    def stop(self, grace: float = 8.0) -> None:
        with self._lock:
            self._closed = True
            spawned = self._spawned
        if spawned is not None:
            spawned.stop(grace)
        self._discard(grace)
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(1.0)  # a start under way finds this closed and stops what it started


# ------------------------------------------------------------------------------------------------- project Viewers

#: The projects (workspaces other than the OS Optics workspace) whose Viewer the workbench wants now: written only by
#: the workbench plugin's Host (os-optics-harness ``src/workspace-viewer.ts``), after it checked that each one is a
#: workspace of the runtime's own list and that a workbench window shows it in a view with the Viewer.
VIEWER_REQUESTS = "oso/run/viewer-requests.json"
VIEWER_REQUESTS_SCHEMA = "os-optics-agent.viewer-requests"
#: What this start does about each requested project (read by the plugin's Host for the Viewer pane).
VIEWER_STATUS = "oso/run/viewer-status.json"
VIEWER_STATUS_SCHEMA = "os-optics-agent.viewer-status"
#: At most this many project Viewers run at once, besides the OS Optics workspace's (the Host asks for no more; the
#: newest requests win).
PROJECT_VIEWERS_MAX = 3
#: The Viewer's home Project in a project without a delivery: in the project's private OS Optics folder, never at its
#: root (the user's own files).
PROJECT_HOME_REL = (".os-optics", "run", "viewer-home.json")
#: Folders of the data folder that are OS Optics' own (never a project).
PRIVATE_DATA_FOLDERS = ("dsh", "oso", "agents", "xdg", "tmp", "appdata", "localappdata", "mpl", "pyc", "opensci")


def read_viewer_requests(data: Path) -> list[Path]:
    """The project folders requested in ``data``'s VIEWER_REQUESTS, newest request first (as the Host writes them):
    absolute paths only, each once, at most PROJECT_VIEWERS_MAX; [] without a valid file."""
    path = data / VIEWER_REQUESTS
    if not path.is_file() or is_link(path):
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict) or doc.get("schema") != VIEWER_REQUESTS_SCHEMA or doc.get("v") != 1 or \
            not isinstance(doc.get("workspaces"), list):
        return []
    found: list[Path] = []
    seen: set[str] = set()
    for item in doc["workspaces"]:
        where = item.get("path") if isinstance(item, dict) else None
        if not isinstance(where, str) or not where or len(where) > 4096 or "\x00" in where or \
                not os.path.isabs(where):
            continue
        key = os.path.normcase(os.path.normpath(where))
        if key not in seen:
            seen.add(key)
            found.append(Path(where))
    return found[:PROJECT_VIEWERS_MAX]


def project_refusal(bundle: Bundle, folder: Path) -> tuple[str, str] | None:
    """Why no Viewer is started for the project ``folder`` (code, plain reason), or None. A Viewer keeps its design
    tree and endpoint in ``<folder>/.os-optics``, so the folder must be a real project folder: not a whole drive or the
    home folder, and not one of OS Optics' own program or data folders."""
    try:
        resolved = folder.resolve()
    except OSError:
        resolved = folder
    if not folder.is_absolute() or not resolved.is_dir():
        return "PROJECT_MISSING", f"the project folder {folder} does not exist"
    home = None
    with contextlib.suppress(RuntimeError, OSError):
        home = Path.home().resolve()
    if resolved.parent == resolved or (home is not None and _same_path(resolved, home)):
        return "PROJECT_TOO_WIDE", f"{folder} is a whole drive or the home folder, not a project folder"
    def real(path: Path) -> Path:
        return Path(os.path.normcase(os.path.realpath(path)))

    here, root, data = real(resolved), real(bundle.root), real(bundle.data)
    in_root = here.is_relative_to(root) and not here.is_relative_to(data)  # a portable data folder is in the root
    if here in (root, data) or in_root or any(here.is_relative_to(real(bundle.data / name))
                                              for name in PRIVATE_DATA_FOLDERS):
        return "PROJECT_PRIVATE", f"{folder} is one of OS Optics' own folders"
    return None


def project_viewer_target(bundle: Bundle, workspace: Path, env: dict) -> list[str]:
    """The Viewer input for a project (viewer_target's rules, with the home Project in the project's private
    ``.os-optics/run`` folder instead of at its root): the delivered Project if there is one, else the catalog-free
    starter, and ``--tree <workspace>`` so that the Viewer shows the project's own design tree and live channel and
    publishes its descriptor at ``<workspace>/.os-optics/run/viewer.json``. Embedded for a conversation, the Live page
    never presents the home Project as that conversation's design (the Kit's scope rule)."""
    workspace = workspace.resolve()
    if not ensure_tree_store(bundle, workspace, env):
        return viewer_target(bundle, workspace, env)
    project = delivered_project(workspace) or starter_at(workspace.joinpath(*PROJECT_HOME_REL), bundle, env)
    return [str(project), "--tree", str(workspace)]


def clear_viewer_requests(data: Path) -> None:
    """Remove an earlier start's VIEWER_REQUESTS (one that ended without its cleanup): no window of this start asked
    yet. Called before the workbench runtime starts, so its plugin Host never adopts that list."""
    with contextlib.suppress(OSError):
        (data / VIEWER_REQUESTS).unlink()


class ProjectViewers:
    """The Viewers of the projects the workbench shows (VIEWER_REQUESTS), next to the OS Optics workspace's Viewer,
    which the supervisor and the portable start keep as before.

    Who and when: the plugin's Host lists a project while a workbench window shows one of its conversations in a view
    with the Viewer (Command Center, Engineering View), and takes it off when no window has for a while, when a
    window switches to Chat Only, or when the project leaves the runtime's workspace list. Each ``tick`` (the start's
    1 s loop) compares the list with what runs: a newly listed project gets its Viewer, started by the bundled Kit
    exactly as the OS Optics workspace's is (start_viewer: ``view ... --tree <project> --live --embed --ensure
    --port 0 --parent-origin <this start's workbench origin>``, verify_viewer: canonical descriptor at
    ``<project>/.os-optics/run/viewer.json``, exactly this origin, the project's design tree, the authenticated
    instance check); one that is no longer listed is stopped (Child.stop: the process group on POSIX, CTRL_BREAK and
    then TerminateProcess on Windows) and its descriptor retracted when it still names the stopped instance. A
    Viewer the Kit reused (``--ensure`` found a healthy one of the same project and input that this launcher did not
    start) is used but never stopped. One of this launcher's stays published (keep_published). Starts run one at a
    time on a worker thread, so the loop never waits for one, nor for a file call on a project folder (a network
    drive may be unreachable): the worker makes those too.
    At most PROJECT_VIEWERS_MAX run; a project whose Viewer fails VIEWER_TRIES times in a row is reported ``failed``
    until a later try succeeds (ViewerTries); one that is listed afresh is tried at once.
    ``close`` (the app quits, or the portable start ends) stops them all.

    What the plugin reads (VIEWER_STATUS): per listed project ``starting``, ``running``, ``reused``, ``off`` (the Kit
    refused the folder, e.g. EMBED_ENDPOINT_UNPROTECTED), ``refused`` (project_refusal) or ``failed``, with a code and
    a plain reason. Nothing here reads or runs anything from the project folder."""

    def __init__(self, bundle: Bundle, parent_origin: str, env: dict, startup: Path | None, warned: set | None = None,
                 clock=time.monotonic, clear: bool = True) -> None:
        self.bundle, self.parent_origin, self.env = bundle, parent_origin, env
        self.startup = startup.resolve() if startup is not None else None
        self._startup_names = {self.key(path) for path in (startup, self.startup) if path is not None}
        self.warned = warned if warned is not None else set()
        self.clock = clock
        self.entries: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._jobs: list[str] = []
        self._wake = threading.Event()
        self._closed = False
        self._worker: threading.Thread | None = None
        self._written: str | None = None
        self._spawned: Child | None = None  # the Kit process of the start under way, before it is ready
        self._ending: list[dict] = []  # no longer listed, their Viewers being stopped by a tick
        if clear:  # before the workbench runtime (and so the plugin's Host) starts; the portable start clears earlier
            clear_viewer_requests(bundle.data)
        self._write_status()

    @staticmethod
    def key(path: Path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))

    def _is_startup(self, path: Path) -> bool:
        with contextlib.suppress(OSError, ValueError):
            return self.startup is not None and _same_path(path.resolve(), self.startup)
        return False

    # -- the loop

    def tick(self) -> None:
        """One comparison of the requested projects with the running Viewers (never blocks on a start)."""
        # by name only: another name of the OS Optics workspace is found by the worker (state "startup")
        wanted = [p for p in read_viewer_requests(self.bundle.data) if self.key(p) not in self._startup_names]
        now = self.clock()
        with self._lock:
            if self._closed:
                return
            keys = {self.key(p): p for p in wanted}
            for key in list(self.entries):
                if key not in keys:
                    self._ending.append(self.entries.pop(key))
            for key, path in keys.items():
                entry = self.entries.get(key)
                if entry is None:
                    entry = self.entries[key] = {"path": path, "state": "new", "tries": ViewerTries(now),
                                                 "child": None, "info": {}, "checked": now, "admitted": False,
                                                 "descriptor": None}
                self._advance(key, entry, now)
            self._write_status()
            stopping = list(self._ending)
        for entry in stopping:
            self._stop(entry)
            with self._lock:
                self._ending.remove(entry)

    def _advance(self, key: str, entry: dict, now: float) -> None:
        state = entry["state"]
        if state in ("refused", "off", "starting", "startup"):
            return
        child, tries = entry["child"], entry["tries"]
        if state == "running" and child is not None and child.proc.poll() is not None:
            self._stop(entry)
            entry.update(child=None, state="exited", code="VIEWER_FAILED", reason=VIEWER_ENDS_AGAIN)
            tries.failed(now)
            if tries.failures <= VIEWER_TRIES:
                put_line(f"The Viewer of the project {entry['path']} stopped.", sys.stderr)
        elif state == "running" and now - entry["checked"] >= REUSED_CHECK_S:
            entry["checked"] = now
            self._queue(key)
        elif state == "reused" and now - entry["checked"] >= REUSED_CHECK_S:
            entry["checked"] = now
            if not _record_alive({"pid": entry["info"].get("pid"), "process": entry["process"]}):
                entry["state"], tries.next = "exited", now
        if entry["state"] in ("new", "exited") and now >= tries.next:
            entry["state"] = "starting"
            self._queue(key)

    def _queue(self, key: str) -> None:
        if key not in self._jobs:
            self._jobs.append(key)
        self._ensure_worker()
        self._wake.set()

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._work, name="oso-project-viewers", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while True:
            with self._lock:
                if self._closed:
                    return
                key = self._jobs.pop(0) if self._jobs else None
                entry = self.entries.get(key) if key is not None else None
                path = entry["path"] if entry is not None else None
            if key is None:
                if not self._wake.wait(5.0):
                    with self._lock:
                        if not self._jobs:
                            self._worker = None
                            return
                self._wake.clear()
                continue
            if entry is not None and entry["state"] == "running":
                self._keep(key, entry)
                continue
            if entry is None or entry["state"] != "starting":  # done already: it was listed twice before its turn
                continue
            child, info, outcome = None, {}, "running"
            try:
                if not entry["admitted"] and not self._admit(entry):
                    continue
                child, info = start_viewer_or_off(self.bundle, path, self.parent_origin, self.env, self.warned,
                                                  target_of=project_viewer_target, on_spawn=self._on_spawn)
                outcome = "off" if info.get("disabled") else "running" if child is not None else "reused"
                entry["descriptor"] = None
                if outcome == "running":
                    with contextlib.suppress(Exception):
                        entry["descriptor"] = keep_published(self.bundle, info, None)
            except LaunchError as exc:
                outcome, info = "error", {"disabled": exc.code, "reason": str(exc)}
            except Exception as exc:  # noqa: BLE001 - any other failure is this project's, never the loop's end
                outcome, info = "error", {"disabled": "VIEWER_FAILED", "reason": f"{type(exc).__name__}: {exc}"}
                with self._lock:
                    leftover = self._spawned
                if leftover is not None and leftover.proc.poll() is None:  # a Kit process the failed start left
                    self._stop_spawned(leftover)
            orphan = None
            with self._lock:
                self._spawned = None
                if self._closed or self.entries.get(key) is not entry:  # released (or quitting) while it started
                    orphan = {"child": child, "info": info}
                else:
                    now = self.clock()
                    if outcome in ("running", "reused"):
                        entry["process"] = process_marker(info.get("pid") or 0) if outcome == "reused" else None
                        entry.update(child=child, info=info, state=outcome, checked=now, code=None, reason=None)
                        entry["tries"].ready(now)
                    elif outcome == "off":
                        entry.update(state="off", code=info.get("disabled"), reason=info.get("reason"))
                    else:
                        entry["tries"].failed(now)
                        entry.update(state="exited", code=info.get("disabled"), reason=info.get("reason"))
                        if entry["tries"].failures <= VIEWER_TRIES:
                            put_line(error_report(info["disabled"], info["reason"], "", _logs_folder(self.bundle)),
                                     sys.stderr)
                    self._write_status()
            if orphan is not None:
                self._stop(orphan)

    def _keep(self, key: str, entry: dict) -> None:
        """Keep a running Viewer published (the worker thread: file calls on the project folder)."""
        with contextlib.suppress(Exception):
            entry["descriptor"] = keep_published(self.bundle, entry["info"], entry["descriptor"])
        with self._lock:
            kept = not self._closed and self.entries.get(key) is entry and entry["state"] == "running"
        if not kept:  # released, ended or quitting meanwhile
            self._retract(entry)

    def _admit(self, entry: dict) -> bool:
        """Whether a newly listed project gets a Viewer (the worker thread: file calls on the folder); else its state
        says why. False also for one that was released meanwhile."""
        startup = self._is_startup(entry["path"])
        refusal = None if startup else project_refusal(self.bundle, entry["path"])
        with self._lock:
            entry["admitted"] = not startup and refusal is None
            if startup:
                entry["state"] = "startup"
            elif refusal is not None:
                entry.update(state="refused", code=refusal[0], reason=refusal[1])
            self._write_status()
            return entry["admitted"] and not self._closed and any(entry is known for known in self.entries.values())

    def _on_spawn(self, child: Child) -> None:
        """The start's Kit process exists: ``close`` can now stop it; if the set closed meanwhile, stop it at once."""
        with self._lock:
            closed = self._closed
            if not closed:
                self._spawned = child
        if closed:
            self._stop_spawned(child)

    # -- stopping

    def _stop_spawned(self, child: Child) -> None:
        """Stop the Kit process of a start that is not ready yet, and retract the descriptor it may have published
        already (one that names this process)."""
        child.stop(2.0)
        together([lambda: self._retract_spawned(child)], RETRACT_LIMIT_S)

    def _retract_spawned(self, child: Child) -> None:
        if child.proc.poll() is not None:
            sys.path.insert(0, str(_site_packages(self.bundle)))
            try:
                from os_optics_kit.viewer import endpoint  # noqa: PLC0415
            finally:
                sys.path.pop(0)
            target = Path(child.proc.args[child.proc.args.index("--tree") + 1]) if "--tree" in child.proc.args \
                else None
            if target is not None:
                place = endpoint.default_endpoint_file(target)
                descriptor = endpoint.read_descriptor(place)
                if isinstance(descriptor, dict) and descriptor.get("pid") == child.proc.pid and \
                        descriptor.get("instance_id"):
                    endpoint.retract(place, descriptor["instance_id"], wait_s=0.5)

    def _retract(self, entry: dict, wait_s: float = 0.5) -> None:
        with contextlib.suppress(Exception):
            retract_descriptor(self.bundle, entry.get("info"), wait_s=wait_s)

    def _stop(self, entry: dict) -> None:
        """Stop a Viewer this launcher started (never a reused one) and retract its descriptor once it has exited."""
        child = entry.get("child")
        if child is None:
            return
        child.stop(2.0)
        if child.proc.poll() is not None:
            together([lambda: self._retract(entry)], RETRACT_LIMIT_S)

    def close(self, wait_s: float = 10.0) -> None:
        """Stop every project Viewer, a start still under way included (its Kit process is stopped here, so a quit
        that does not wait for the worker thread leaves nothing running), and remove the request and status files."""
        with self._lock:
            self._closed = True
            entries = [*self.entries.values(), *self._ending]
            self.entries.clear()
            worker, spawned, self._spawned = self._worker, self._spawned, None
        self._wake.set()
        works = [functools.partial(self._stop, entry) for entry in entries]
        if spawned is not None:  # a start under way: its process is stopped here, not left to the worker thread
            works.append(functools.partial(self._stop_spawned, spawned))
        together(works)
        if worker is not None and worker is not threading.current_thread():
            worker.join(wait_s)  # its start, if any, finds the set closed and stops what it started
        for rel in (VIEWER_REQUESTS, VIEWER_STATUS):
            with contextlib.suppress(OSError):
                (self.bundle.data / rel).unlink()

    # -- status

    def status(self) -> dict:
        shown = []
        for entry in self.entries.values():
            if entry["state"] == "startup":  # the OS Optics workspace under another name: its own Viewer serves it
                continue
            state = {"new": "starting", "exited": "starting"}.get(entry["state"], entry["state"])
            if state == "starting" and entry["tries"].exhausted:  # also while a later try is under way
                state = "failed"
            item = {"path": str(entry["path"]), "state": state}
            if state in ("running", "reused"):
                item |= {k: entry["info"][k] for k in ("url", "instance_id") if k in entry["info"]}
            for name in ("code", "reason"):
                if entry.get(name) and state not in ("running", "reused"):
                    item[name] = entry[name]
            shown.append(item)
        return {"schema": VIEWER_STATUS_SCHEMA, "v": 1, "pid": os.getpid(), "max": PROJECT_VIEWERS_MAX,
                "startup": str(self.startup) if self.startup is not None else None, "workspaces": shown}

    def _write_status(self) -> None:
        if self._closed:
            return
        doc = self.status()
        text = json.dumps(doc, sort_keys=True)
        if text != self._written:
            with contextlib.suppress(OSError):
                write_private(self.bundle.data / VIEWER_STATUS, doc)
                self._written = text


# ------------------------------------------------------------------------------------------------- the workbench

_URL = re.compile(r"dsh web: (http://\S+)")


#: The runtime takes its plugins down when it is asked to stop. While they are still being loaded that never finishes,
#: and it gives up after 5 s (@deepseek-ai/dsh, process-shutdown.ts); a second request ends it at once. Once it is ready
#: it needs about 0.2 s and is asked only once. On Windows it ends at the first request anyway.
WORKBENCH_STOP_AGAIN_S = 1.0


def start_workbench(bundle: Bundle, workspace: Path, port: int, env: dict, *, lan_only: bool) -> Child:
    """Start the workbench's process; workbench_url waits until it is ready."""
    patches = overlay_files(bundle.root / "app" / "composition", bundle.contract, profile="web", lan_only=lan_only)
    argv = [str(bundle.node), str(bundle.dsh), "--profile", "web",
            *[arg for patch in patches for arg in ("--patch", str(patch))],
            "--no-open", "--host", LOOPBACK, "--port", str(port)]
    child = Child("workbench", argv, env=env, cwd=workspace, log=bundle.data / "oso" / "logs" / "workbench.log")
    child.stop_again_s = WORKBENCH_STOP_AGAIN_S  # until it is ready (workbench_url)
    record_child(bundle, child)
    return child


def workbench_url(child: Child, port: int) -> str:
    """The sign-in link of the workbench ``start_workbench`` started, once it is ready."""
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
    child.stop_again_s = None
    return url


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
    first start opens a Session in it; a later start in the same browser returns to the Session it showed last,
    unless it names its workspace (``workspace_link``).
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


#: The mark a start with --workspace puts on its link: ``#os-optics-open=<workspace id>.<this start>``. A browser keeps
#: it over the sign-in's redirect and sends it to no server, so only the page this link opens has it. The workbench
#: (os-optics-harness, src/client/named-start.ts) then shows that workspace instead of the conversation the browser had
#: last, takes the mark out of the address, and follows each mark once.
OPEN_MARK = "os-optics-open"


def workspace_link(url: str, opened: dict) -> str:
    """``url`` marked to open the workspace ``register_workspace_or_warn`` returned; unmarked when it failed."""
    url = url.split("#", 1)[0]
    if not opened.get("registered") or not opened.get("id"):
        return url
    return f"{url}#{OPEN_MARK}={opened['id']}.{os.urandom(8).hex()}"


def check_data_folder(bundle: Bundle) -> None:
    """Refuse a data folder that nothing can be written to, by name (its drive is away, it is read-only or somebody
    else's), before a start or an import meets it at some file."""
    probe = bundle.data / "oso" / "run" / f".probe-{os.getpid()}"
    try:
        probe.parent.mkdir(parents=True, exist_ok=True)
        try:
            probe.write_bytes(b"\n")
        finally:  # a full disk can make the file and refuse its content
            probe.unlink(missing_ok=True)
    except OSError as exc:
        raise LaunchError("DATA_FOLDER", f"{type(exc).__name__}: {exc}", values={"folder": bundle.data}) from exc


# ------------------------------------------------------------------------------------------------- shared data folder

#: The file of the data folder that holds the saved API keys and provider sign-ins. The runtime replaces it with a new
#: file at each save, so on Windows the new file takes the permissions its folder hands down.
CREDENTIALS_FILE = "dsh/.credentials.yaml"
#: The record of the shared-data-folder warning a start gave (warn_shared_data): a start warns once for a data folder
#: and its readers, --check every time.
SHARED_DATA_RECORD = "oso/run/shared-data-warning.json"
#: Windows accounts and groups whose read access is no warning: the system, the Administrators (who can take any file
#: anyway), TrustedInstaller, CREATOR OWNER and OWNER RIGHTS (they stand for the owner of each file: the user).
_TRUSTED_SIDS = frozenset({"S-1-5-18", "S-1-5-32-544", "S-1-3-0", "S-1-3-4",
                           "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"})
#: SID prefixes that name no other account: the user's own logon session and app-container capabilities.
_TRUSTED_SID_PREFIXES = ("S-1-5-5-", "S-1-15-")
_EVERYONE_SID = "S-1-1-0"
#: The rights of an ACE that let its account read a file: FILE_READ_DATA, GENERIC_ALL, GENERIC_READ, MAXIMUM_ALLOWED.
_READ_RIGHTS = 0x1 | 0x10000000 | 0x80000000 | 0x02000000
_ALLOWED_ACE, _DENIED_ACE = 0, 1
_OBJECT_INHERIT_ACE, _INHERIT_ONLY_ACE = 0x1, 0x8


def _readers_of_aces(aces, own: str | None, for_files: bool) -> list[str]:
    """The SIDs other than ``own`` (the user's) and _TRUSTED_SIDS that ``aces`` (a DACL's (type, flags, mask, SID
    string) in order) let read: with ``for_files``, the files a folder's ACEs hand down to (OBJECT_INHERIT_ACE), else
    the object itself (not INHERIT_ONLY_ACE). Windows takes the first ACE that decides a right, so a deny of a SID, or
    of Everyone, before an allow takes that allow back."""
    readers: list[str] = []
    denied: set[str] = set()
    for kind, flags, mask, sid in aces:
        applies = bool(flags & _OBJECT_INHERIT_ACE) if for_files else not flags & _INHERIT_ONLY_ACE
        if not applies or not mask & _READ_RIGHTS:
            continue
        if kind == _DENIED_ACE:
            if sid == _EVERYONE_SID:
                break
            denied.add(sid)
        elif kind == _ALLOWED_ACE and sid not in denied and sid != own and sid not in _TRUSTED_SIDS and \
                not sid.startswith(_TRUSTED_SID_PREFIXES) and sid not in readers:
            readers.append(sid)
    return readers


@functools.lru_cache(maxsize=1)
def _advapi32():
    """The Windows security functions used here, with their signatures."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415
    dll = ctypes.WinDLL("advapi32", use_last_error=True)
    pointer = ctypes.POINTER
    for name, restype, argtypes in (
            ("GetNamedSecurityInfoW", w.DWORD, [w.LPCWSTR, ctypes.c_int, w.DWORD, pointer(w.LPVOID),
                                                pointer(w.LPVOID), pointer(w.LPVOID), pointer(w.LPVOID),
                                                pointer(w.LPVOID)]),
            ("GetAce", w.BOOL, [w.LPVOID, w.DWORD, pointer(w.LPVOID)]),
            ("ConvertSidToStringSidW", w.BOOL, [w.LPVOID, pointer(w.LPWSTR)]),
            ("ConvertStringSidToSidW", w.BOOL, [w.LPCWSTR, pointer(w.LPVOID)]),
            ("LookupAccountSidW", w.BOOL, [w.LPCWSTR, w.LPVOID, w.LPWSTR, pointer(w.DWORD), w.LPWSTR,
                                           pointer(w.DWORD), pointer(ctypes.c_int)]),
            ("OpenProcessToken", w.BOOL, [w.HANDLE, w.DWORD, pointer(w.HANDLE)]),
            ("GetTokenInformation", w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, pointer(w.DWORD)])):
        function = getattr(dll, name)
        function.restype, function.argtypes = restype, argtypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.restype, kernel.LocalFree.argtypes = w.LPVOID, [w.LPVOID]
    kernel.GetCurrentProcess.restype, kernel.GetCurrentProcess.argtypes = w.HANDLE, []
    kernel.CloseHandle.restype, kernel.CloseHandle.argtypes = w.BOOL, [w.HANDLE]
    return dll, kernel


def _sid_string(address: int) -> str:
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415
    advapi, kernel = _advapi32()
    text = w.LPWSTR()
    if not advapi.ConvertSidToStringSidW(w.LPVOID(address), ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return text.value
    finally:
        kernel.LocalFree(ctypes.cast(text, w.LPVOID))


def _windows_own_sid() -> str:
    """The SID of the account this process runs as (its token's TokenUser)."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415
    advapi, kernel = _advapi32()
    token = w.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = w.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser: asks for the size first
        buffer = ctypes.create_string_buffer(max(size.value, 1))
        if not advapi.GetTokenInformation(token, 1, ctypes.cast(buffer, w.LPVOID), size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _sid_string(ctypes.c_void_p.from_buffer(buffer).value)  # TOKEN_USER.User.Sid comes first
    finally:
        kernel.CloseHandle(token)


def _windows_aces(path: Path) -> list[tuple[int, int, int, str]]:
    """The allow and deny ACEs of ``path``'s DACL, in order, as (type, flags, mask, SID string); a NULL DACL, which
    lets every account do everything, as one inheritable allow of all rights to Everyone."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415
    advapi, kernel = _advapi32()

    class Acl(ctypes.Structure):
        _fields_ = [("revision", ctypes.c_ubyte), ("sbz1", ctypes.c_ubyte), ("size", ctypes.c_ushort),
                    ("count", ctypes.c_ushort), ("sbz2", ctypes.c_ushort)]

    class Ace(ctypes.Structure):  # ACCESS_ALLOWED_ACE and ACCESS_DENIED_ACE: the SID starts at SidStart
        _fields_ = [("type", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", ctypes.c_ushort),
                    ("mask", ctypes.c_uint32), ("sid_start", ctypes.c_uint32)]

    dacl, descriptor = w.LPVOID(), w.LPVOID()
    error = advapi.GetNamedSecurityInfoW(str(path), 1, 0x4, None, None, ctypes.byref(dacl), None,  # SE_FILE_OBJECT,
                                         ctypes.byref(descriptor))  # DACL_SECURITY_INFORMATION
    if error:
        raise ctypes.WinError(error)
    try:
        if not dacl.value:
            return [(_ALLOWED_ACE, _OBJECT_INHERIT_ACE, _READ_RIGHTS, _EVERYONE_SID)]
        aces = []
        for index in range(Acl.from_address(dacl.value).count):
            entry = w.LPVOID()
            if not advapi.GetAce(dacl, index, ctypes.byref(entry)):
                raise ctypes.WinError(ctypes.get_last_error())
            ace = Ace.from_address(entry.value)
            if ace.type in (_ALLOWED_ACE, _DENIED_ACE):  # object and callback ACEs are not used on files
                aces.append((ace.type, ace.flags, ace.mask, _sid_string(entry.value + Ace.sid_start.offset)))
        return aces
    finally:
        kernel.LocalFree(descriptor)


def _windows_account_name(sid: str) -> str | None:
    """``DOMAIN\\name`` of a SID string (``Everyone``, ``BUILTIN\\Users``); None for a SID that names no account of
    this computer or its domain (an account of another computer, on a drive brought from there, or a deleted one);
    the SID itself when the name cannot be told otherwise."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes as w  # noqa: PLC0415
    advapi, kernel = _advapi32()
    binary = w.LPVOID()
    if not advapi.ConvertStringSidToSidW(sid, ctypes.byref(binary)):
        return sid
    try:
        name, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        name_size, domain_size, use = w.DWORD(len(name)), w.DWORD(len(domain)), ctypes.c_int()
        if not advapi.LookupAccountSidW(None, binary, name, ctypes.byref(name_size), domain,
                                        ctypes.byref(domain_size), ctypes.byref(use)):
            return None if ctypes.get_last_error() == 1332 else sid  # ERROR_NONE_MAPPED
        return f"{domain.value}\\{name.value}" if domain.value else name.value
    finally:
        kernel.LocalFree(binary)


def windows_reader_sids(data: Path, aces=None, own_sid=None) -> list[str]:
    """The SIDs of the other accounts and groups that can read the saved keys of the data folder ``data``: those that
    the ACL of the credentials' folder (dsh, else the nearest folder that exists above it) hands down to new files -
    the runtime writes the file anew at each save - and those of the file as it is now. No account names are looked
    up (windows_account_names), which can be slow on a computer whose domain is out of reach. ``aces`` and
    ``own_sid`` stand in for the Windows calls in tests."""
    aces, own_sid = aces or _windows_aces, own_sid or _windows_own_sid
    secret = data / CREDENTIALS_FILE
    folder = secret.parent if secret.parent.is_dir() else data
    if not folder.is_dir():
        return []
    own = own_sid()
    sids = _readers_of_aces(aces(folder), own, for_files=True)
    if secret.is_file():
        sids += [sid for sid in _readers_of_aces(aces(secret), own, for_files=False) if sid not in sids]
    return sids


def windows_account_names(sids, account_name=None) -> list[str]:
    """The account names (``DOMAIN\\name``) of ``sids``, leaving out those that name no account of this computer or
    its domain (_windows_account_name). ``account_name`` stands in for it in tests."""
    return [name for name in map(account_name or _windows_account_name, sids) if name]


def windows_data_readers(data: Path, aces=None, own_sid=None, account_name=None) -> list[str]:
    """The names of the other accounts of this computer that can read the saved keys of the data folder ``data``
    (windows_reader_sids, windows_account_names). ``aces``, ``own_sid`` and ``account_name`` stand in for the Windows
    calls in tests."""
    return windows_account_names(windows_reader_sids(data, aces, own_sid), account_name)


#: The most entries of the account database a check reads for accounts whose primary group is the credentials file's
#: group (posix_group_accounts). It bounds the scan, not the read: pwd.getpwall returns the whole database first.
_MAX_POSIX_ACCOUNTS = 10000


def posix_group_accounts(gid: int, group_entry=None, accounts=None):
    """The names of the accounts in the group ``gid``, lazily: those its group entry lists (grp), then those whose
    primary group it is (pwd, which group entries leave out; at most _MAX_POSIX_ACCOUNTS entries). A database that
    cannot be read adds nobody. ``group_entry`` and ``accounts`` stand in for grp.getgrgid and pwd.getpwall."""
    try:
        if group_entry is None:
            import grp  # noqa: PLC0415 - POSIX only, imported where it is used
            group_entry = grp.getgrgid
        members = list(group_entry(gid).gr_mem)
    except Exception:  # noqa: BLE001 - a gid without an entry, or no group database: nobody listed
        members = []
    yield from members
    try:
        if accounts is None:
            import pwd  # noqa: PLC0415 - POSIX only, imported where it is used
            accounts = pwd.getpwall
        for entry in itertools.islice(accounts(), _MAX_POSIX_ACCOUNTS):
            if entry.pw_gid == gid:
                yield entry.pw_name
    except Exception:  # noqa: BLE001 - no account database (or a broken one): nobody more
        return


def posix_others_can_read(secret: Path, group_members=None, folders=None) -> bool:
    """Whether accounts other than the user can read the file ``secret``: it is readable by everyone and every folder
    above it lets everyone through (o+x), or it is readable by its group, that group has another account
    (``group_members``: posix_group_accounts, the group entry's members and the accounts whose primary group it is)
    and every folder above lets the group or everyone through. A home folder that only its owner may enter (macOS,
    many Linux systems) keeps the file private. ``group_members`` and ``folders`` (default: every folder above the
    file) stand in for the system in tests."""
    import pwd  # noqa: PLC0415
    info = secret.stat()
    mode = stat.S_IMODE(info.st_mode)
    me = pwd.getpwuid(os.getuid()).pw_name
    everyone = bool(mode & 0o004)
    # the account database is read only when the group could read the file (posix_group_accounts is lazy)
    group = bool(mode & 0o040) and any(name != me for name in (group_members or posix_group_accounts)(info.st_gid))
    for folder in (secret.parents if folders is None else folders):
        through = stat.S_IMODE(folder.stat().st_mode)
        everyone = everyone and bool(through & 0o001)
        group = group and bool(through & 0o011)
        if not (everyone or group):
            return False
    return True


def shared_data_problem(data: Path, os_name: str | None = None, readers=None, posix_readable=None,
                        account_name=None, named: bool = True) -> dict | None:
    """What makes the saved keys of the data folder ``data`` readable by other accounts of this computer, None when
    nothing does or it cannot be told. Windows: ``{"folder", "sids", "readers"}`` (windows_reader_sids, and their
    account names, windows_account_names; None when no SID names an account here); with ``named`` false the account
    names are not looked up and ``"readers"`` is left out (name_shared_data adds them). Elsewhere the credentials file
    that other accounts can read (``{"folder", "file", "mode"}``, posix_others_can_read): the launcher writes it with
    0o600. The failures of reading permissions (OSError and the like) give None; any other error is raised, and the
    starts and --check (shared_data_or_none) ignore it. ``readers``, ``posix_readable`` and ``account_name`` stand in
    for windows_reader_sids, posix_others_can_read and _windows_account_name."""
    os_name = os_name or sys.platform
    try:
        if os_name == "win32":
            sids = (readers or windows_reader_sids)(data)
            if not sids:
                return None
            problem = {"folder": str(data), "sids": list(sids)}
            return name_shared_data(problem, account_name) if named else problem
        secret = data / CREDENTIALS_FILE
        if not secret.is_file() or not (posix_readable or posix_others_can_read)(secret):
            return None
        return {"folder": str(data), "file": str(secret), "mode": f"{stat.S_IMODE(secret.stat().st_mode):04o}"}
    except (OSError, AttributeError, ValueError, TypeError, KeyError, ImportError):  # no answer is no warning
        return None


def name_shared_data(problem: dict, account_name=None) -> dict | None:
    """``problem`` (shared_data_problem) with the account names of its SIDs as ``"readers"``; None when none of them
    names an account of this computer or its domain. A problem without SIDs (POSIX) stays as it is. A lookup that
    fails raises (shared_data_or_none)."""
    if "sids" not in problem:
        return problem
    names = windows_account_names(problem["sids"], account_name)
    return dict(problem, readers=names) if names else None


def shared_data_or_none(bundle: Bundle, find, *args, failed=None, **kwargs):
    """``find(*args, **kwargs)`` (a step of the shared-data detection), or ``failed`` when it fails in any way: the
    detection never stops a start or --check (the Windows calls through ctypes can raise ctypes.ArgumentError,
    OverflowError or RuntimeError, beyond the errors shared_data_problem expects). The stack trace goes to
    launcher.log when the logs folder exists."""
    try:
        return find(*args, **kwargs)
    except Exception:  # noqa: BLE001 - no answer is no warning
        with contextlib.suppress(Exception):
            _keep_traceback(bundle)
        return failed


def shared_data_warning(problem: dict, language: str | None = None) -> str:
    if "readers" in problem:
        return message("data.shared", language, product=PRODUCT, folder=problem["folder"],
                       who=", ".join(problem["readers"]))
    return message("data.shared_posix", language, product=PRODUCT, file=problem["file"], mode=problem["mode"])


_LOOKUP_FAILED = object()


def warn_shared_data(bundle: Bundle, file=None) -> dict | None:
    """The warning of a start whose data folder other accounts can read (shared_data_problem), on ``file``: once for a
    data folder and the SIDs (or file mode) that let them read (SHARED_DATA_RECORD), so that the next starts stay
    quiet until that changes; --check warns every time. The account names are looked up only for a warning that is
    printed. Returns the problem the record holds, None when there is none (or the detection failed). Never stops the
    start or changes a permission."""
    problem = shared_data_or_none(bundle, shared_data_problem, bundle.data, named=False)
    record = bundle.data / SHARED_DATA_RECORD
    if problem is None:
        with contextlib.suppress(OSError):
            record.unlink(missing_ok=True)  # warn again if the folder is shared later
        return None
    if read_json(record).get("problem") == problem:
        return problem
    named = shared_data_or_none(bundle, name_shared_data, problem, failed=_LOOKUP_FAILED)
    if named is _LOOKUP_FAILED:
        return None  # no record: the next start looks again
    if named is not None:
        with contextlib.suppress(Exception):  # an unprintable console is no reason to stop
            put_line(shared_data_warning(named), file)
    with contextlib.suppress(OSError):  # also when no SID names an account here: no lookups at the next start
        write_private(record, {"schema": "os-optics-agent.shared-data-warning", "problem": problem,
                               "warned_at": time_stamp()})
    return problem


def named_workspace(bundle: Bundle, folder: str | Path | None) -> Path:
    """The start's workspace folder (``--workspace``, else the data folder's own), created when it is new. One the
    workbench has listed before and that is gone now (renamed, moved, on a drive that is away) is not made again: the
    empty folder would hide why the designs are gone, and be in the way of the real one when it comes back."""
    workspace = Path(folder or bundle.default_workspace()).resolve()
    if workspace.is_dir():
        return workspace
    try:
        records = _workspace_records(read_json(bundle.data / WORKSPACE_STORAGE))[0].values()
    except UnknownStorageFormat:
        records = ()
    if any(_path_key(record["path"]) == _path_key(str(workspace)) for record in records):
        raise LaunchError("WORKSPACE_MISSING", f"{workspace} was used before and is not there now",
                          values={"folder": workspace})
    try:
        workspace.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        if os.path.lexists(workspace):
            raise
        raise LaunchError("WORKSPACE_MISSING", f"{type(exc).__name__}: {exc}", values={"folder": workspace}) from exc
    return workspace


def choose_port(state_file: Path) -> int:
    try:
        preferred = int(json.loads(state_file.read_text(encoding="utf-8")).get("workbench_port", 0))
    except (OSError, ValueError, AttributeError):
        preferred = 0
    return preferred if port_free(preferred) else os_assigned_port()


#: How long a start waits for an earlier one of the same data folder to be ready: as long as that one may take.
OTHER_START_WAIT_S = VIEWER_START_TIMEOUT_S + WORKBENCH_START_TIMEOUT_S + 30.0


def take_turn(hold: DataLock) -> None:
    """Take the data folder's lock for a workbench start, waiting while another start holds it: started twice in a row
    (a second double-click while the first still loads), the second then finds the workbench running and opens it
    instead of running another one on the same sessions. Without the lock the start goes on as well: the other start
    took longer than OTHER_START_WAIT_S, or the lock names no running process and is not ours to take."""
    deadline = time.monotonic() + OTHER_START_WAIT_S
    waiting, unnamed = False, 0
    while not hold.acquire():
        holder = hold.holder()
        if holder == "import":
            raise LaunchError("IMPORTING", f"an import into the data folder {hold.path.parents[2]} is running")
        unnamed = 0 if holder else unnamed + 1  # None: released just now, being written, or it cannot be made
        if unnamed > 2 or time.monotonic() >= deadline:
            return
        if holder and not waiting:
            waiting = True
            step("step.other_start", product=PRODUCT)
        time.sleep(0.5)


def launch(bundle: Bundle, args: argparse.Namespace) -> int:
    step("step.checking")
    check_ipv4_loopback()
    hold = DataLock(bundle.data)  # until this start has recorded itself in launcher.json (data_in_use)
    try:
        take_turn(hold)
        return _launch(bundle, args, hold)
    except KeyboardInterrupt:  # before _launch has its own stop handlers
        return 0
    finally:
        hold.release()


def _launch(bundle: Bundle, args: argparse.Namespace, hold: DataLock) -> int:
    step("step.data", data=bundle.data)
    stop_left_children(bundle)
    recovered = recover_at_start(bundle, hold)  # before prepare_data, which would recreate what a stop took out
    announce_data(bundle, bundle.prepare_data())
    warn_shared_data(bundle)
    run_dir = bundle.data / "oso" / "run"
    state_file = bundle.data / "oso" / "state.json"
    lock_file = run_dir / "launcher.json"
    if lock_file.is_file() and not args.exit_after_ready:
        running = running_instance(lock_file)
        if running is not None:
            say("already_running", product=PRODUCT)
            url = running["url"].split("#", 1)[0]  # the mark was for that start
            if args.workspace:
                workspace = named_workspace(bundle, args.workspace)
                opened = register_workspace_or_warn(url, workspace)
                url = workspace_link(url, opened)
                if opened["registered"]:
                    say("running_workspace", workspace=workspace)
            if url != running["url"]:  # the record holds the full link of what this start printed
                with contextlib.suppress(OSError):
                    write_private(lock_file, running | {"url": url})
            _open(url, args)
            return 0
    if "desktop" in handover_users(bundle.data, wait_s=DESKTOP_QUIT_WAIT_S):  # each would undo the other's changes
        raise LaunchError("DESKTOP_RUNNING", f"the desktop app runs with the data folder {bundle.data}")
    imported = None  # an in-app import or rollback the plugin requested: before the workbench starts (C3)
    users = (handover_users(bundle.data) if import_request_key(bundle.data) else data_users(bundle.data)) \
        if hold.holding else ["lock"]
    if not users:
        imported = process_import_request(bundle, desktop=False) or recovered
    elif import_request_key(bundle.data):
        say("import.deferred", product=PRODUCT)
        imported = deferred_import(bundle.data, users)
    keep_workspace_list_before_the_runtime(bundle)
    env = bundle.environment(shell="portable", lan_only=args.lan_only)
    workspace = named_workspace(bundle, args.workspace)
    warn_home_repository(workspace)
    lan_only = env["OS_OPTICS_OFFLINE_MODE"] != "online"
    workbench = caches = None
    viewer: WorkspaceViewer | None = None
    warned: set[str] = set()
    projects: ProjectViewers | None = None  # the Viewers of the projects the workbench shows (ProjectViewers)

    def stop_children(grace: float = 8.0) -> None:
        if caches is not None:
            caches.stop(0)  # it has nothing to finish: every file is written whole
        if projects is not None:
            projects.close(wait_s=2.0 if grace < 8.0 else 10.0)
        for child in (workbench, viewer):
            if child is not None:
                child.stop(grace)
        with contextlib.suppress(OSError, ValueError):
            if lock_file.is_file() and json.loads(lock_file.read_text(encoding="utf-8")).get("pid") == os.getpid():
                lock_file.unlink()

    restore_signals = install_stop_handlers(on_console_close=lambda: stop_children(grace=2.0))
    try:
        clear_viewer_requests(bundle.data)  # before the workbench's plugin Host could adopt it (ProjectViewers)
        for attempt in range(3):
            port = choose_port(state_file)
            origin = f"http://{LOOPBACK}:{port}"
            step("step.viewer")
            step("step.workbench")
            # Side by side: the Viewer needs only the workbench's address, and the workbench nothing of the Viewer
            # (its page reads the Viewer's descriptor, and the browser opens once both are ready).
            workbench = start_workbench(bundle, workspace, port, env, lan_only=lan_only)
            viewer = WorkspaceViewer(bundle, workspace, origin, env, warned)
            try:
                viewer_info = viewer.start()
            except Exception as exc:  # noqa: BLE001 - an error of the Kit's own code, too
                if args.exit_after_ready:  # a check of the installation
                    raise
                viewer_info = viewer.failed(exc)
                say("viewer_not_started", file=sys.stderr, product=PRODUCT, reason=viewer_info["reason"],
                    code=viewer_info["disabled"])
                hint = error_texts(viewer_info["disabled"])[1]
                if hint != "UNKNOWN.hint":
                    say("error.try", file=sys.stderr, hint=message(hint, check=launcher_command()))
            try:
                url = workbench_url(workbench, port)
                break
            except LaunchError as exc:
                viewer.stop()
                if exc.code != "WORKBENCH_PORT_BUSY" or attempt == 2:
                    raise
                step("step.port_busy")
        if read_json(state_file).get("workbench_port") != port:  # the page's own settings belong to this address
            write_private(state_file, {"workbench_port": port})
        projects = ProjectViewers(bundle, origin, env, workspace, warned, clear=False)
        # before the browser opens: its first page opens a Session in the workspace the Viewer runs for
        opened = register_workspace_or_warn(url, workspace)
        if args.workspace:
            url = workspace_link(url, opened)
        ready = {"product": PRODUCT, "version": bundle.version, **own_record(), "url": url, "origin": origin,
                 "workspace": str(workspace), "viewer": viewer_info, "lan_only": lan_only,
                 "workbench_pid": workbench.proc.pid, "workbench_workspace": opened, "import": imported}
        write_private(lock_file, ready)

        def record_viewer(info: dict) -> None:
            with contextlib.suppress(OSError):  # a full disk: the record only informs
                link = read_json(lock_file).get("url") or url  # a later start may have put its own link there
                write_private(lock_file, ready | {"url": link, "viewer": info})

        viewer.publish = record_viewer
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
        caches = start_python_caches(bundle, env)
        while workbench.proc.poll() is None:
            viewer.tick()
            projects.tick()
            time.sleep(1.0)
        say("workbench_stopped", file=sys.stderr, product=PRODUCT, code=workbench.proc.returncode,
            log=bundle.data / "oso" / "logs" / "workbench.log")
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


#: A further stop signal this soon after the first (Ctrl+C pressed twice, SIGTERM with SIGHUP) is the same stop: raising
#: again could leave a ``finally`` before ignore_stop_signals(), and the children running. Later ones count again.
STOP_REPEAT_S = 2.0
_stopped_at: float | None = None


def _exit_on_signal(signum, frame) -> None:
    global _stopped_at
    now = time.monotonic()
    if _stopped_at is not None and now - _stopped_at < STOP_REPEAT_S:
        return
    _stopped_at = now
    raise SystemExit(0 if signum == signal.SIGINT else 128 + int(signum))


def install_stop_handlers(on_console_close=None):
    """Install the stop handlers (main thread only); returns a function that restores the previous ones.

    POSIX: SIGINT, SIGTERM and SIGHUP raise SystemExit, so the ``finally`` of launch() stops the children. Windows:
    SIGINT and SIGBREAK (Ctrl+C, Ctrl+Break) do the same, and a console control handler runs ``on_console_close``
    synchronously for the close, log-off and shut-down events, after which Windows ends the process without
    running Python's own cleanup."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    global _stopped_at
    _stopped_at = None
    previous: dict[int, object] = {}
    hangup = getattr(signal, "SIGHUP", None)
    for sig in _stop_signals():
        if sig == hangup and signal.getsignal(sig) == signal.SIG_IGN:  # started with nohup: outlives its terminal
            continue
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
    if not isinstance(url, str) or not url or not _record_alive(running) or not _alive(workbench_pid):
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
    """What OSO_DESKTOP_VIEWER says: where the Viewer runs, the origin the app's page must have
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
    runtime Host, the overlays of the desktop profile, the workbench plugin's package, the workspace, the data folder,
    the message language, and ``import``: the in-app import or rollback this start honoured, see
    process_import_request, else null), then start the Viewer while the app starts its Host (``viewer`` says
    ``starting``; a line ``OSO_DESKTOP_VIEWER <json>`` follows once it runs or is off) and keep it running
    (restarting it when it stops, with another such line) until ``stdin`` reaches its end or a stop signal arrives; then stop it and
    exit 0 (either is the app's way to stop it). The end of ``stdin`` stops everything from the thread that sees it: the
    app waits only 5 s, which the main thread may spend in a Viewer's restart or a file call. A new in-app import
    request (oso/run/import-request.json, written by the plugin's Host while the app runs) gives one line
    ``OSO_DESKTOP_RELAUNCH {"reason": "import"|"rollback"}``: the app restarts through its normal quit (running tasks
    confirmed), and the next start honours the request before the Host runs. That start first waits (handover_users, up
    to HANDOVER_WAIT_S) for the earlier instance's supervisor, which may still be stopping; while it imports it prints
    ``OSO_DESKTOP_IMPORTING {"action", "elapsed_s"}`` at once and every IMPORT_PROGRESS_S (an import may take long: the
    app should not time out). When another start still uses the data folder, READY's ``import`` says "deferred"
    (IMPORT_DEFERRED) and the request stays pending; once that start has gone, one OSO_DESKTOP_RELAUNCH follows. Every
    machine line is ASCII (machine_line).

    The app never starts the workbench through the launcher: it starts its own Host with ``env``. While the
    supervisor runs it records itself like a headless run (oso/run/headless-<pid>.json, data_in_use), so refreshes
    and imports of the data folder wait for it. Every message for people goes to stderr; stdout carries only the
    machine-readable lines. A Viewer that cannot start is reported (``disabled``) rather than stopping the app, and
    is tried again later (WorkspaceViewer).

    Next to the OS Optics workspace's Viewer, the supervisor keeps the Viewers of the projects the workbench shows
    (ProjectViewers: VIEWER_REQUESTS from the plugin's Host, at most PROJECT_VIEWERS_MAX, each stopped once no window
    shows it) and stops them all, before the workspace's Viewer, when it stops."""
    own_process = stdin is None  # else a caller's thread (a test): the process is not this function's to end
    stdin = sys.stdin if stdin is None else stdin
    out = sys.stdout if out is None else out
    parent_origin = args.parent_origin or DESKTOP_PARENT_ORIGIN
    check_ipv4_loopback()
    hold = DataLock(bundle.data)
    if not hold.acquire() and hold.held_by_import():
        raise LaunchError("IMPORTING", f"an import into the data folder {bundle.data} is running")
    marker = bundle.data / "oso" / "run" / HEADLESS_RECORD.format(pid=os.getpid())
    heartbeat = threading.Event()
    viewer: WorkspaceViewer | None = None
    caches: Child | None = None
    warned: set[str] = set()
    projects: ProjectViewers | None = None  # the Viewers of the projects the workbench shows (ProjectViewers)
    closed = threading.Event()  # the end has begun: nothing is started any more
    finished = threading.Event()
    ending = threading.Lock()

    emitting = threading.Lock()

    def emit(kind: str, payload: dict) -> None:
        with emitting:
            machine_line(kind, payload, out)

    def import_with_progress() -> dict | None:
        """process_import_request, announcing it first and every IMPORT_PROGRESS_S while it runs (one line
        ``OSO_DESKTOP_IMPORTING {"action", "elapsed_s"}`` each), so that the app does not take a long import for a
        start that hangs."""
        request, _why = read_import_request(bundle.data)
        if request is None:
            return process_import_request(bundle, desktop=True, file=sys.stderr)
        action = request["action"]
        done = threading.Event()
        began = time.monotonic()

        def beat() -> None:
            while True:
                with contextlib.suppress(Exception):
                    emit("OSO_DESKTOP_IMPORTING", {"action": action, "elapsed_s": int(time.monotonic() - began)})
                if done.wait(IMPORT_PROGRESS_S):
                    return

        beating = threading.Thread(target=beat, name="oso-desktop-importing", daemon=True)
        beating.start()
        try:
            return process_import_request(bundle, desktop=True, file=sys.stderr)
        finally:
            done.set()
            beating.join(2.0)

    def shut_down() -> None:
        """Stop every child and remove this start's record; from any thread, more than once."""
        closed.set()
        with ending:
            together(([lambda: viewer.stop(2.0)] if viewer is not None else []) +
                     ([lambda: projects.close(wait_s=1.0)] if projects is not None else []) +
                     ([lambda: caches.stop(0)] if caches is not None else []))  # nothing to finish: whole files
            heartbeat.set()
            with contextlib.suppress(OSError):
                marker.unlink()

    def start_viewer_first() -> None:
        """The app runs without a Viewer that cannot start, and shows why."""
        try:
            viewer.start()
        except Exception as exc:  # noqa: BLE001 - a missing or broken Kit, too
            if closed.is_set():  # stopped by the quit
                return
            if not isinstance(exc, LaunchError):
                exc = LaunchError("VIEWER_FAILED", f"the OS Optics Viewer could not start: {type(exc).__name__}: {exc}")
            viewer.failed(exc)
            put_line(error_report(exc.code, str(exc), exc.details, _logs_folder(bundle), values=exc.values), sys.stderr)

    restore_signals = install_stop_handlers(on_console_close=shut_down)
    try:
        try:
            stop_left_children(bundle)
            recovered = recover_at_start(bundle, hold, file=sys.stderr)  # before prepare_data (see there)
            announce_data(bundle, bundle.prepare_data(), file=sys.stderr)
            warn_shared_data(bundle, file=sys.stderr)
            imported, relaunched, deferred = None, None, None
            # the earlier instance of a relaunched app may still be stopping: a pending request waits for it
            users = (handover_users(bundle.data) if import_request_key(bundle.data) else data_users(bundle.data)) \
                if hold.holding else ["lock"]
            if not users:  # no other start uses the folder: the Host is not up
                imported = import_with_progress() or recovered
            else:  # honoured once no other start uses the folder (the loop below then relaunches the app for it)
                deferred = import_request_key(bundle.data)
                if deferred:
                    say("import.deferred", file=sys.stderr, product=PRODUCT)
                    imported = deferred_import(bundle.data, users)
            keep_workspace_list_before_the_runtime(bundle, file=sys.stderr)
            env = bundle.environment(shell="desktop", lan_only=args.lan_only)
            workspace = named_workspace(bundle, args.workspace)
            write_private(marker, own_record() | {"kind": "desktop", "started_at": time_stamp()})
        finally:
            hold.release()
        _keep_touching(marker, heartbeat)
        lan_only = env["OS_OPTICS_OFFLINE_MODE"] != "online"
        projects = ProjectViewers(bundle, parent_origin, env, workspace, warned)
        viewer = WorkspaceViewer(bundle, workspace, parent_origin, env, warned, publish=lambda info: emit(
            "OSO_DESKTOP_VIEWER", desktop_viewer_info(info, parent_origin)))
        plugin = workbench_plugin(bundle)
        patches = overlay_files(bundle.root / "app" / "composition", bundle.contract, profile=DESKTOP_PROFILE,
                                lan_only=lan_only)
        emit("OSO_DESKTOP_READY", {
            "schema": "os-optics-agent.desktop-ready", "schema_version": 1, "product": PRODUCT,
            "version": bundle.version, "pid": os.getpid(), "env": env, "patch_files": [str(p) for p in patches],
            "plugin": str(plugin) if plugin else None, "viewer": {"parent_origin_required": parent_origin, "starting": True},
            "workspace": str(workspace), "data_dir": str(bundle.data), "lang": current_language(),
            "lan_only": lan_only, "runtime": {"node": str(bundle.node), "dsh": str(bundle.dsh)}, "import": imported})

        def watch_stdin() -> None:
            with contextlib.suppress(Exception):
                stream = getattr(stdin, "buffer", stdin)
                read = getattr(stream, "read1", stream.read)
                while read(1 << 16):
                    pass
            closed.set()
            if own_process:
                shut_down()
                if not finished.wait(1.0):  # the main thread is held up; everything it would do is done
                    os._exit(0)

        threading.Thread(target=watch_stdin, name="oso-desktop-stdin", daemon=True).start()
        if not closed.is_set():
            start_viewer_first()
        if not closed.is_set():
            viewer.publish(viewer.info)
            caches = start_python_caches(bundle, env)
        while not closed.wait(1.0):
            pending = import_request_key(bundle.data)  # an in-app import or rollback: the app restarts for it
            if pending is not None and pending == deferred and not data_users(bundle.data) and \
                    not (bundle.data / "oso" / "run" / DATA_LOCK).exists():
                deferred = None  # the other start has gone: a restart can honour it now
            if pending is not None and pending != relaunched and pending != deferred:
                relaunched = pending
                emit("OSO_DESKTOP_RELAUNCH", {"reason": pending.split(":", 1)[0]})
            viewer.tick()
            projects.tick()
        return 0
    except (KeyboardInterrupt, SystemExit):  # a stop signal (SIGTERM from the app) is the documented way to stop
        return 0
    finally:
        ignore_stop_signals()
        try:
            shut_down()
        finally:
            restore_signals()
            finished.set()


# ------------------------------------------------------------------------------------------------- other commands

def keep_workspace_list_before_the_runtime(bundle: Bundle, file=None) -> str | None:
    """At a start, just before the runtime is started (after prepare_data and an in-app import, which may have
    brought the list): keep_workspace_list_backup, and say where the copy is when this start made it. --import-data
    starts no runtime and makes none."""
    made = keep_workspace_list_backup(bundle.data)
    if made:
        say("data.workspace_backup", file=file, product=PRODUCT, backup=made, path=bundle.data / WORKSPACE_STORAGE)
    return made


def announce_data(bundle: Bundle, report: dict, file=None) -> None:
    """The notices of prepare_data, one line each (stdout; the headless profile's JSON events keep it, so stderr)."""
    if report.get("lost_files"):
        say("data.lost_files", file=file, product=PRODUCT, backup=report["lost_files"]["backup"],
            paths=", ".join(report["lost_files"]["paths"]))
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
    if report.get("starter_updated"):
        say("data.starter_updated", file=file, product=PRODUCT, paths=", ".join(report["starter_updated"]),
            backup=report["starter_backup"])
    if report.get("starter_kept"):
        say("data.starter_kept", file=file, product=PRODUCT, paths=", ".join(report["starter_kept"]),
            folder=bundle.root / "workspace")
    if report.get("starter_error"):
        say("data.starter_failed", file=file, product=PRODUCT, error=report["starter_error"])
    if report.get("starter_deferred"):
        say("data.starter_deferred", file=file, product=PRODUCT)
    copies = report.get("user_copies") or []
    if copies:
        names = ", ".join(sorted({skill_name(p) for p in copies}))
        say("data.skill_user_copy", file=file, product=PRODUCT, names=names, paths=", ".join(str(p) for p in copies))


def headless_overlays(bundle: Bundle, *, lan_only: bool) -> list[Path]:
    # The generic DSH driver has no role composition. A missing OS Optics
    # entry must fail before model access, including for an unassigned run.
    folder = bundle.root / "app" / "composition"
    patches = overlay_files(folder, bundle.contract, profile="headless", lan_only=lan_only)
    if patches.count(folder / HEADLESS_PATCH) != 1:
        raise LaunchError("MISSING_FILE", f"launcher-environment.json must select {HEADLESS_PATCH} exactly once")
    for path in [*patches, folder / HEADLESS_DRIVER]:
        if not path.is_file() or not path.stat().st_size:
            raise LaunchError("MISSING_FILE", str(path))
    return patches


#: How long a stopped headless task may take to end by itself (the runtime ends its tools first, within 5 s).
TASK_STOP_S = 8.0


def run_task(argv: list[str], *, stdin, bundle: Bundle | None = None, **kwargs) -> int:
    """Run the headless task in the foreground and return its exit code. A stop signal to this process ends the task
    too, which would otherwise work on without anybody reading it; the exit code is then 128 + the signal. Ctrl+C
    reaches the task by itself (one terminal, one process group), and a second signal would cut its cleanup short, so
    it is only waited for at first. On Windows the task also ends with a launcher that is terminated."""
    restore_signals = install_stop_handlers()
    task: subprocess.Popen | None = None
    record = None
    try:
        task = subprocess.Popen(argv, stdin=stdin, **kwargs)
        end_with_launcher(task, tree=False)
        if bundle is not None:
            record = record_runtime(bundle, "headless task", task.pid)
        return task.wait()
    except SystemExit as stop:  # _exit_on_signal
        ignore_stop_signals()
        if task is not None:
            for end in (task.terminate, task.kill) if stop.code else (task.poll, task.terminate, task.kill):
                end()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    task.wait(TASK_STOP_S)
                    break
        return stop.code or 128 + signal.SIGINT
    finally:
        restore_signals()
        if record is not None and task.poll() is not None:
            with contextlib.suppress(OSError):
                record.unlink()


def headless(bundle: Bundle, args: argparse.Namespace, rest: list[str]) -> int:
    marker = bundle.data / "oso" / "run" / HEADLESS_RECORD.format(pid=os.getpid())
    lock = DataLock(bundle.data)
    if not lock.acquire() and lock.held_by_import():
        raise LaunchError("IMPORTING", f"an import into the data folder {bundle.data} is running")
    with lock:  # until the record below is written (data_in_use)
        stop_left_children(bundle)
        announce_data(bundle, bundle.prepare_data(), file=sys.stderr)
        warn_shared_data(bundle, file=sys.stderr)
        keep_workspace_list_before_the_runtime(bundle, file=sys.stderr)
        env = bundle.environment(lan_only=args.lan_only)
        workspace = named_workspace(bundle, args.workspace)
        lan_only = env["OS_OPTICS_OFFLINE_MODE"] != "online"
        patches = headless_overlays(bundle, lan_only=lan_only)
        argv = [str(bundle.node), str(bundle.dsh), "--profile", "headless",
                *[arg for patch in patches for arg in ("--patch", str(patch))], *rest]
        # data_in_use: refreshes and imports wait while the record is fresh; the heartbeat keeps it so
        write_private(marker, own_record() | {"started_at": time_stamp()})
    stop = threading.Event()
    caches: Child | None = None
    _keep_touching(marker, stop)
    try:
        # Only format explicit help. Never transform a task or its JSON events,
        # even if a literal "--help" appears in the prompt after "--".
        if set(rest) <= {"--help", "-h", "--json"} and ("--help" in rest or "-h" in rest):
            help_run = subprocess.run(argv, env=env, cwd=str(workspace), stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
            # Redirected help keeps the same UTF-8 stream as the Node CLI,
            # including on Windows systems with an ANSI default code page.
            if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8")
            if help_run.returncode == 0:
                say("headless.help")
            command = (".\\" if sys.platform == "win32" else "./") + launcher_command()
            sys.stdout.write(help_run.stdout.replace("dsh --profile headless", command + " --headless"))
            return help_run.returncode
        # Only this foreground CLI command can consume the caller's task stream.
        # DSH decides when to read it (piped input or "-"). Desktop supervision
        # uses a separate entry point and always keeps its own control pipe.
        task_input = sys.stdin if sys.stdin is not None else subprocess.DEVNULL
        caches = start_python_caches(bundle, env)
        return run_task(argv, bundle=bundle, env=env, cwd=str(workspace), stdin=task_input)
    finally:
        stop.set()
        if caches is not None:
            caches.stop(0)  # it has nothing to finish: every file is written whole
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


def workbench_link(source: Path, rel: str) -> bool:
    """Whether the link ``rel`` is the workbench's own: from the folder of a design's solution to scripts/ or schemas/
    of its workspace. The workbench makes it again when a conversation works on that solution."""
    if not rel.startswith("workspace/designs/") or not rel.endswith(("/scripts", "/schemas")):
        return False
    try:
        target = os.readlink(source / rel).removeprefix("\\\\?\\")  # a Windows junction
    except OSError:
        return False
    name = rel.rsplit("/", 1)[1]
    return _path_key(target) in {_path_key(os.path.join(place, name))
                                 for place in (str(source / "workspace"), *workspace_locations(source))}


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
                    if not workbench_link(source, rel):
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
                    if not workbench_link(source, rel):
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


def missing_places(doc, folder: Path, known: set[str]) -> list[str]:
    """Earlier places of a data folder's own workspace that no record of places names (data folders of OS Optics 1.0
    keep no WORKSPACE_LOCATIONS): the records of the workspace list ``doc`` whose folder no longer exists and whose
    last two names are those of ``folder``'s workspace (``<data folder name>/workspace``, e.g. ``data/workspace`` of a
    moved OS Optics folder), less the ``known`` path keys. Any other missing folder is no OS Optics workspace."""
    tail = (_path_key(Path(folder).name), _path_key("workspace"))
    found: list[str] = []
    try:
        records, order = _workspace_records(doc)
    except UnknownStorageFormat:
        return found
    for wid in order:
        path = records[wid]["path"]
        parts = Path(path).parts
        if (len(parts) >= 3 and Path(path).is_absolute() and _path_key(path) not in known
                and tuple(_path_key(part) for part in parts[-2:]) == tail and not os.path.lexists(path)):
            found.append(path)
            known.add(_path_key(path))
    return found


def workspace_list_places(source: Path, data: Path, incoming_doc: dict, target_doc: dict | None) -> dict:
    """Where the records of an import's two workspace lists belong (merge_workspace_lists, C3).

    ``older``: the older folder's workspace now (``older_workspace``) and the folders it lies in (``older_roots``:
    the source data folder and, for an OS Optics folder, the folder itself); its records keep their path. Earlier
    places that no longer exist (recorded in either folder's WORKSPACE_LOCATIONS, or recognised by their last two
    names, missing_places) are joined with the folder they became: the older folder's with its workspace, this
    folder's with this workspace. A place that still exists is never moved (its Sessions name it as their folder)."""
    own = os.path.realpath(Path(data) / "workspace")
    older_workspace = os.path.realpath(Path(source) / "workspace")
    roots = [os.path.realpath(source)]
    if Path(source).name == "data" and (Path(source).parent / "versions.lock.json").is_file():
        roots.append(os.path.realpath(Path(source).parent))
    known = {_path_key(own), _path_key(older_workspace)}
    source_places = [p for p in workspace_locations(source) if _path_key(p) not in known and not os.path.lexists(p)]
    known |= {_path_key(p) for p in source_places}
    data_places = [p for p in workspace_locations(data) if _path_key(p) not in known and not os.path.lexists(p)]
    known |= {_path_key(p) for p in data_places}
    guessed_source = missing_places(incoming_doc, Path(source), known)
    guessed_data = missing_places(target_doc, Path(data), known) if target_doc is not None else []
    to_older = [(p, older_workspace) for p in source_places + guessed_source]
    to_own = [(p, own) for p in data_places + guessed_data]
    return {"workspace": own, "older_workspace": older_workspace, "older_roots": roots,
            "incoming_moves": to_older + to_own, "target_moves": to_own + to_older,
            "missing_places": guessed_source + guessed_data}


def in_older_folder(path: str, roots: list[str]) -> bool:
    """Whether ``path`` is one of ``roots`` or lies in one (whole folder names; case-insensitive on Windows), as
    written or with its links resolved (``roots`` are real paths; a conversation's folder may name the older folder
    through a link, a subst drive or /var for /private/var)."""
    keys = {_path_key(path)}
    with contextlib.suppress(OSError, ValueError):
        keys.add(_path_key(os.path.realpath(path)))
    for root in roots:
        root_key = _path_key(root)
        if any(key == root_key or key.startswith(root_key.rstrip(os.sep) + os.sep) for key in keys):
            return True
    return False


class UnknownStorageFormat(ValueError):
    """A runtime storage file in a format --import-data does not know: it is imported as a plain file."""


def _environment_folder(doc: dict, environment_id) -> str | None:
    """The main directory of an environment of a version 3 workspace list: its first resource, a folder."""
    environments = (doc.get("tables") or {}).get("environments")
    environment = environments.get(environment_id) if isinstance(environments, dict) and isinstance(environment_id, str) \
        else None
    resources = environment.get("resources") if isinstance(environment, dict) else None
    first = resources[0] if isinstance(resources, list) and resources else None
    return first["path"] if isinstance(first, dict) and first.get("kind") == "dir" and isinstance(first.get("path"), str) \
        else None


def _workspace_records(doc: dict) -> tuple[dict, list[str]]:
    """The workspace records of a workspace list (WORKSPACE_STORAGE) and their order; UnknownStorageFormat for a
    file that is not the known format. Every record has its folder as ``path``: a version 3 record that names its
    default environment gets that environment's folder (in place; _stored_workspace_records takes it out again)."""
    unit = doc.get("unit") if isinstance(doc, dict) else None
    tables = doc.get("tables") if isinstance(doc, dict) else None
    records = tables.get("workspaces") if isinstance(tables, dict) else None
    state = doc.get("global") if isinstance(doc, dict) else None
    if not (isinstance(unit, dict) and unit.get("name") == "workspace" and unit.get("version") in
            WORKSPACE_STORAGE_VERSIONS and isinstance(records, dict) and isinstance(state, dict)):
        version = unit.get("version") if isinstance(unit, dict) else None
        raise UnknownStorageFormat(f"not a workspace list of a known version (unit {unit!r}, version {version!r})")
    for record in records.values():
        if not (isinstance(record, dict) and isinstance(record.get("sessionIds", []), list)):
            raise UnknownStorageFormat("a workspace record without a session list")
        if not isinstance(record.get("path"), str):
            folder = _environment_folder(doc, record.get("defaultEnvironmentId")) if unit["version"] >= 3 else None
            if folder is None:
                raise UnknownStorageFormat("a workspace record without a folder")
            record["path"] = folder
    order = [i for i in state.get("workspaceIds") or [] if i in records]
    return records, order + [i for i in records if i not in order]


def _unique_folders(paths) -> list:
    """``paths`` without a folder listed again (the same folder by _path_key: on Windows in any case), first kept."""
    seen: set = set()
    return [path for path in paths if not (_path_key(path) in seen or seen.add(_path_key(path)))]


def _stored_workspace_records(result: dict, version_3: bool) -> list[dict]:
    """Put the records of a merged workspace list (merge_workspace_lists) back in their stored form. With a version 3
    list on either side the result is version 3: a record that came with an environment (``_env``, from a version 3
    list, either side) keeps it, under its own id, with its main folder set to the record's (a moved folder); a record
    without one (a version 2 list's) is stored by its folder, which the runtime accepts in a version 3 list and
    rewrites at its next start. An environment id that another kept record already owns (a copied folder's list) is
    given a new one. Otherwise (version 2 on both sides) every record keeps its folder.

    A folder an environment lists twice (a move that made another of its folders its main folder) is listed once: the
    runtime refuses to store such an environment (dsh 0.4 environments.ts resourceTuple). Returns the renamed
    environments, [{"workspace", "from", "to", "incoming", "sessions"}]: a Session follows its environment by id (its
    log's last ``environment/change``), so the import points the renamed copy's conversations to the new id."""
    tables = result["tables"]
    environments: dict = {}
    renamed: list[dict] = []
    if version_3:
        result["unit"] = {**result["unit"], "version": 3}
        environments = tables.get("environments") if isinstance(tables.get("environments"), dict) else {}
        tables["environments"] = environments
    owned: set = set()
    for wid, record in tables["workspaces"].items():
        carried = record.pop("_env", None)
        from_incoming = record.pop("_from", None)
        if not (version_3 and carried is not None):
            record.pop("defaultEnvironmentId", None)
            continue
        environment_id, environment = carried
        main = {**environment["resources"][0], "path": record["path"]}
        seen = {_path_key(record["path"])}
        resources = [main]
        for resource in environment["resources"][1:]:
            path = resource.get("path") if isinstance(resource, dict) else None
            if isinstance(path, str):
                if _path_key(path) in seen:
                    continue  # the same folder again: the runtime refuses an environment that lists one twice
                seen.add(_path_key(path))
            resources.append(resource)
        environment["resources"] = resources
        if environment_id in owned:
            n = 1
            while f"{environment_id}-{n}" in environments or f"{environment_id}-{n}" in owned:
                n += 1
            renamed.append({"workspace": wid, "from": environment_id, "to": f"{environment_id}-{n}",
                            "incoming": bool(from_incoming), "sessions": list(record.get("sessionIds") or [])})
            environment_id = f"{environment_id}-{n}"
        environments[environment_id] = environment
        owned.add(environment_id)
        record["defaultEnvironmentId"] = environment_id
        del record["path"]
    return renamed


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
    another value keeps this folder's value. Returns {"text", "added_refs", "identical_refs", "kept_refs",
    "added_records", "identical_records", "kept_records", "installation_records"} (names only: added, already here
    with the same value, kept with this folder's value, and the older folder's installation records not imported); ``text`` is ``target`` unchanged when nothing is added. None when either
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
    result: dict = {"added_refs": [], "identical_refs": [], "kept_refs": [], "added_records": [],
                    "identical_records": [], "kept_records": [], "installation_records": []}
    for line in theirs.get("refs", []):
        name, value = _CREDENTIAL_REF.match(line).groups()
        if name not in refs:
            refs[name] = value
            result["added_refs"].append(name)
        else:
            result["kept_refs" if refs[name] != value else "identical_refs"].append(name)
    records = dict(my_records)
    for key, lines in their_records.items():
        if key.split("/", 1)[0] in INSTALLATION_RECORD_SCOPES:
            result["installation_records"].append(key)
        elif key not in records:
            records[key] = lines
            result["added_records"].append(key)
        else:
            result["kept_records" if records[key] != lines else "identical_records"].append(key)
    if not (result["added_refs"] or result["added_records"]):
        return {"text": target, **result}  # nothing to add: the caller keeps this folder's file as it is
    text = ["version: 1"]
    if records:
        text += ["records:"] + [line for lines in records.values() for line in lines]
    if refs:
        text += ["refs:"] + [f"  {name}: {value}" for name, value in refs.items()]
    return {"text": "\n".join(text) + "\n", **result}


def older_title_base(title: str) -> str:
    """``title`` without the marks that say a workspace record is an older folder's (import.older_workspace_title, in
    any message language), as earlier imports gave it: marking the result again gives one mark, in one language."""
    affixes = [tuple(MESSAGES[lang]["import.older_workspace_title"].split("{title}", 1)) for lang in LANGUAGES]
    changed = True
    while changed:
        changed = False
        for prefix, suffix in affixes:
            if len(title) > len(prefix) + len(suffix) and title.startswith(prefix) and title.endswith(suffix):
                title, changed = title[len(prefix):len(title) - len(suffix)], True
    return title


def merge_workspace_lists(target: dict | None, incoming: dict | None, moves: list[tuple[str, str]],
                          incoming_moves: list[tuple[str, str]] | None = None, older=None, mark=None) -> tuple[dict, dict]:
    """The runtime's workspace list after an import: the records of ``target`` (this data folder's list, None when it
    has none) and of ``incoming`` (the older folder's). ``moves`` (relocate_path) apply to this folder's records and
    ``incoming_moves`` (default ``moves``) to the older folder's; the import passes only places that no longer exist
    (a moved folder's earlier place), whose Sessions the runtime keeps listed under any record (their folder is
    missing). Records that then name the same folder are merged into one: the first one's id and place (this folder's
    first), the Sessions of both (each Session in one record only), the older creation time, the newer update time,
    and a title the user gave rather than the default (the folder's name). Archived and pinned Sessions are joined.

    An older-folder record (``older(path)`` true for a record of ``incoming``: a workspace in the older folder) keeps
    its own path and is never moved onto this folder's workspace: the runtime lists a Session under a record only
    while the record's folder is the Session's own (its immutable header cwd) or that folder is missing, and drops
    the others from the record at its next change for good. Its title is ``mark(title)`` (it says the record is the
    older folder's), and it never becomes the default workspace. Records of other folders stay exactly as they are.

    Returns the list and what changed: {"rewritten": [{"from", "to", "sessions"}], "merged": [...],
    "older_records": [{"id", "path", "title", "sessions", "read_only_intent"}], "older_sessions": n,
    "renamed_environments": [...]} (_stored_workspace_records)."""
    import copy  # noqa: PLC0415
    info: dict = {"rewritten": [], "merged": [], "older_records": [], "older_sessions": 0, "renamed_environments": []}
    docs = [(doc, doc is incoming) for doc in (target, incoming) if doc is not None]
    if not docs:
        raise UnknownStorageFormat("no workspace list")
    incoming_moves = moves if incoming_moves is None else incoming_moves
    result = copy.deepcopy(docs[0][0])
    # Read copies: a version 3 record gets its folder as ``path`` while it is read (_workspace_records), and carries
    # its default environment (``_env``: id and record) so that its other folders and its id stay with it.
    parsed = []
    for doc, from_incoming in docs:
        read = copy.deepcopy(doc)
        source_records, source_order = _workspace_records(read)
        environments = (read.get("tables") or {}).get("environments")
        for record in source_records.values():
            environment_id = record.get("defaultEnvironmentId")
            if read["unit"]["version"] >= 3 and _environment_folder(read, environment_id) is not None:
                record["_env"] = (environment_id, copy.deepcopy(environments[environment_id]))
            record["_from"] = from_incoming
        parsed.append(((source_records, source_order), from_incoming))
    version_3 = any(doc["unit"]["version"] >= 3 for doc, _ in docs)
    records: dict[str, dict] = {}
    order: list[str] = []
    by_path: dict[str, list[str]] = {}  # a folder's records, first first (dsh 0.4: several may share one)
    ids: dict[tuple[bool, str], str] = {}

    def folders(record: dict) -> list[str]:
        """A record's folders: its main folder, then the other folders of its environment (none without one)."""
        carried = record.get("_env")
        extra = [r["path"] for r in (carried[1].get("resources") or [])[1:]
                 if isinstance(r, dict) and isinstance(r.get("path"), str)] if carried else []
        return _unique_folders([record["path"], *extra])

    def foldable(keep: dict, record: dict) -> bool:
        """Whether ``record`` (same main folder) is folded into ``keep``. Two records of one list stay apart when
        either has an environment. Across the lists a record is folded unless its environment has other folders
        and is not ``keep``'s own (the same id, or the id an earlier import renamed it to, with the same folders): its
        conversations follow that environment by id, so it stays a workspace of its own. The same workspace imported again is folded, as before."""
        mine, theirs = keep.get("_env"), record.get("_env")
        if keep.get("_from") == record.get("_from"):
            return mine is None and theirs is None
        if theirs is None or len(folders(record)) == 1:
            return True
        if mine is None:
            return False
        renamed = mine[0].startswith(f"{theirs[0]}-") and mine[0][len(theirs[0]) + 1:].isdigit() and \
            [_path_key(f) for f in folders(keep)] == [_path_key(f) for f in folders(record)]
        return mine[0] == theirs[0] or renamed  # renamed: the id an earlier import gave it (_stored_workspace_records)
    older_ids: list[str] = []
    for (source_records, source_order), from_incoming in parsed:
        for wid in source_order:
            record = copy.deepcopy(source_records[wid])
            moved = relocate_path(record["path"], incoming_moves if from_incoming else moves)
            if moved is not None and moved != record["path"]:
                info["rewritten"].append({"from": record["path"], "to": moved,
                                          "sessions": len(record.get("sessionIds") or [])})
                record["path"] = moved
            carried = record.get("_env")
            if carried is not None:  # the environment's other folders move with the main one
                resources = carried[1].get("resources") or []
                for i, resource in enumerate(resources[1:], 1):
                    if isinstance(resource, dict) and isinstance(resource.get("path"), str):
                        elsewhere = relocate_path(resource["path"], incoming_moves if from_incoming else moves)
                        if elsewhere is not None:
                            resources[i] = {**resource, "path": elsewhere}
            from_older = bool(from_incoming and older is not None and older(record["path"]))
            key = _path_key(record["path"])
            # Since dsh 0.4 several workspaces may share a main folder (foldable says which records are one).
            candidates = [c for c in by_path.get(key, []) if foldable(records[c], record)]
            same = [c for c in candidates if carried is not None and records[c].get("_env") is not None
                    and records[c]["_env"][0] == carried[0]]
            into = (same or candidates or [None])[0]
            if into is not None:
                keep = records[into]
                default_title = os.path.basename(os.path.normpath(keep["path"]))
                keep["sessionIds"] = _unique([*(keep.get("sessionIds") or []), *(record.get("sessionIds") or [])])
                for field, pick in (("createdAt", min), ("updatedAt", max)):
                    values = [v for v in (keep.get(field), record.get(field)) if isinstance(v, str)]
                    if values:
                        keep[field] = pick(values)
                given = record.get("title") not in (None, "", default_title)
                marked = isinstance(keep.get("title"), str) and older_title_base(keep["title"]) != keep["title"]
                if from_older and mark is not None and marked:  # an earlier import's mark, in this import's language
                    keep["title"] = mark(keep["title"])
                elif keep.get("title") == default_title and (given or from_older and mark is not None):
                    title = record["title"] if given else default_title
                    keep["title"] = mark(title) if from_older and mark is not None else title
                ids[(from_incoming, wid)] = into
                info["merged"].append({"path": keep["path"], "into": into, "from": wid})
                if from_older and into not in older_ids:
                    older_ids.append(into)
                continue
            if from_older and mark is not None:
                title = record.get("title") if isinstance(record.get("title"), str) and record.get("title") else \
                    os.path.basename(os.path.normpath(record["path"]))
                record["title"] = mark(title)
            new_id = wid
            while new_id in records:  # the same id for another folder (never between installations: UUIDs)
                new_id = f"{wid}-{len(records)}"
            records[new_id] = record
            order.append(new_id)
            by_path.setdefault(key, []).append(new_id)
            ids[(from_incoming, wid)] = new_id
            if from_older:
                older_ids.append(new_id)
    owned: set = set()
    for wid in order:  # a Session belongs to one workspace: the first that lists it
        sessions = [s for s in records[wid].get("sessionIds") or [] if s not in owned]
        owned.update(sessions)
        records[wid]["sessionIds"] = sessions
    for wid in older_ids:
        count = len(records[wid].get("sessionIds") or [])
        # read_only_intent: the record stays so that its conversations can be read; work there would write into the
        # older folder, so the plugin offers Continue here instead (import.older_records says so)
        info["older_records"].append({"id": wid, "path": records[wid]["path"], "title": records[wid].get("title"),
                                      "sessions": count, "read_only_intent": True})
        info["older_sessions"] += count
    states = [doc["global"] for doc, _ in docs]
    state = result["global"]
    state["workspaceIds"] = order
    state["initialized"] = any(bool(s.get("initialized")) for s in states)
    for field in ("archivedSessionIds", "pinnedSessionIds"):
        state[field] = _unique(item for s in states for item in (s.get(field) or []))
    defaults = [ids.get((from_incoming, s.get("defaultWorkspaceId"))) for s, (_, from_incoming) in zip(states, docs)]
    defaults = [d for d in defaults if d and d not in older_ids]  # never open the older folder's workspace by default
    if defaults:
        state["defaultWorkspaceId"] = defaults[0]
    else:
        state.pop("defaultWorkspaceId", None)
    if target is not None and incoming is not None and "pendingMutation" not in (target.get("global") or {}):
        state.pop("pendingMutation", None)  # the older folder's interrupted change does not apply here
    result["tables"]["workspaces"] = {wid: records[wid] for wid in order}
    info["renamed_environments"] = _stored_workspace_records(result, version_3)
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


def map_web_to_desktop(web_text: str, desktop_text: str | None, web_only: set[str],
                       keep: set[str] = frozenset()) -> dict:
    """The web profile's user layer (Models settings, design mode, default preset...) mapped into the desktop
    profile's: entries the desktop layer lacks are added, identical ones kept, differing ones kept as they are in the
    desktop layer (conflicts), entries for web-only rows (``web_only``) and entries without an id left out. An entry
    in ``keep`` that the desktop layer lacks is a conflict too: this folder decided it elsewhere (plan_design_mode).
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
        elif entry_id in keep:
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


# ------------------------------------------------------------------------------------------------- import: settings

#: What standard-library Python cannot read for an import: the YAML settings layers (with the `yaml` package the
#: runtime itself uses, app/node_modules/yaml) and zstd-compressed Session logs. Run with the bundled Node.js; it
#: ships beside this file (app/launcher/), see its header for the requests it answers.
IMPORT_HELPER = "oso_import_helper.cjs"
IMPORT_HELPER_TIMEOUT_S = 120.0
#: The settings entries an import merges below the entry level: the providers (model routes, by route id) of the
#: Models settings, and the default model (observed on dsh 0.3.0-rc.2: llm-pi-ai config.ts, agent-default-model).
LLM_ENTRY = "llm-pi-ai"
DEFAULT_MODEL_ENTRY = "agent-default-model"
#: The credential record of the API key or sign-in saved in Models for one route (llm-pi-ai auth.ts recordKeyFor).
ROUTE_RECORD = "llm-pi-ai/{route}"
#: The first lines of the file in c/ that keeps the older folder's differing settings entries.
SETTINGS_CONFLICT_HEADER = (" Settings entries of the older OS Optics folder that differ from this folder's. This\n"
                            " folder's own entries were kept; copy what you want from here into the profile.")


class ImportHelperError(RuntimeError):
    """The import helper could not run or answered with an error."""


def import_tools_missing(bundle: "Bundle") -> list[str]:
    """Which of the import's tools this OS Optics lacks: "node" (runtime/node), "helper" (app/launcher/
    IMPORT_HELPER, beside this launcher) and "yaml" (app/node_modules/yaml); [] when it has them all."""
    helper = Path(__file__).resolve().with_name(IMPORT_HELPER)
    yaml_dir = bundle.root / "app" / "node_modules" / "yaml"
    return [name for name, ok in (("node", bundle.node.is_file()), ("helper", helper.is_file()),
                                  ("yaml", (yaml_dir / "package.json").is_file())) if not ok]


def import_tools(bundle: "Bundle") -> tuple[Path, Path, Path] | None:
    """(Node.js, the helper, the `yaml` package folder) of this OS Optics, or None when one is missing
    (import_tools_missing; the import then falls back to reading settings entry by entry, and its report says which
    part is missing: in a bundle with its runtime that is a packaging defect, "helper-missing")."""
    if import_tools_missing(bundle):
        return None
    return bundle.node, Path(__file__).resolve().with_name(IMPORT_HELPER), bundle.root / "app" / "node_modules" / "yaml"


def run_import_helper(tools: tuple[Path, Path, Path], request: dict) -> dict:
    """One request to the import helper (IMPORT_HELPER) and its answer; ImportHelperError when it fails."""
    node, helper, yaml_dir = tools
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("NODE_OPTIONS", "NODE_PATH") and not k.upper().startswith("NPM_CONFIG_")}
    payload = json.dumps(dict(request, yaml=str(yaml_dir)), ensure_ascii=True).encode("ascii")
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: no console window from the desktop app
    try:
        done = subprocess.run([str(node), str(helper)], input=payload, capture_output=True, env=env,
                              timeout=IMPORT_HELPER_TIMEOUT_S, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ImportHelperError(f"the import helper could not run: {type(exc).__name__}: {exc}") from exc
    try:
        answer = json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        answer = None
    if done.returncode != 0 or not isinstance(answer, dict):
        why = answer.get("error") if isinstance(answer, dict) else done.stderr.decode("utf-8", "replace")[-500:]
        raise ImportHelperError(f"the import helper failed (exit {done.returncode}): {why}")
    return answer


def _entry_config(value) -> dict:
    config = value.get("config") if isinstance(value, dict) else None
    return config if isinstance(config, dict) else {}


def entry_providers(value) -> dict:
    """The routes (``config.providers``: {route id: profile}) of a Models settings entry (LLM_ENTRY)."""
    providers = _entry_config(value).get("providers")
    return providers if isinstance(providers, dict) else {}


def model_choice(value) -> dict | None:
    """{"provider", "model"} of a default-model entry (DEFAULT_MODEL_ENTRY), or None when it names none."""
    config = _entry_config(value)
    provider, model = config.get("provider"), config.get("model")
    if isinstance(provider, str) and provider and isinstance(model, str) and model:
        return {"provider": provider, "model": model}
    return None


def route_offers(providers: dict, choice: dict | None) -> bool:
    """Whether the routes ``providers`` serve the model ``choice``: its route exists and, when the route lists its
    models, lists that model."""
    if choice is None or not isinstance(providers.get(choice["provider"]), dict):
        return False
    models = providers[choice["provider"]].get("models")
    if not isinstance(models, list) or not models:
        return True
    return any((m.get("id") if isinstance(m, dict) else m) == choice["model"] for m in models)


def value_digest(value) -> str:
    """SHA-256 of a settings value as JSON (sorted keys): how an undo knows that an entry or route the import added is
    still as the import left it, without keeping its content (a route may hold a key)."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _without_routes(value) -> dict:
    """A Models settings entry without its routes (the rest is compared as a whole)."""
    if not isinstance(value, dict):
        return {"value": value}
    rest = {k: v for k, v in value.items() if k != "config"}
    rest["config"] = {k: v for k, v in _entry_config(value).items() if k != "providers"}
    return rest


def plan_profile_merge(target: list[tuple[str | None, object]] | None, incoming: list[tuple[str | None, object]],
                       skip: set[str] = frozenset(), keep: set[str] = frozenset()) -> dict:
    """What an import does with a settings layer (a profile's cordis.patch.yml, parsed: [(entry id, value)]): pure
    decisions, no file is read. ``target`` is this folder's layer (None: it has none), ``incoming`` the older folder's;
    entries without an id, repeated ids and ``skip`` (web-only rows) are left out.

    - an entry this folder lacks is added; an equal one is identical; another one keeps this folder's value and the
      older entry is kept in c/ (a conflict, never dropped);
    - the Models settings (LLM_ENTRY) merge route by route: a route this folder lacks is added, an equal one is
      identical, another one keeps this folder's (``conflict-kept-this-folder``, the older entry kept in c/);
    - the default model (DEFAULT_MODEL_ENTRY): this folder's stays; without one, the older folder's is taken only
      when a route after the merge serves it, else it is kept in c/;
    - an entry in ``keep`` that this folder lacks is a conflict all the same: this folder decided what it holds
      elsewhere (the design mode in its settings file, plan_design_mode).

    Returns {"add_entries": [incoming index], "add_routes": [route id], "conflict_entries": [incoming index],
    "settings": {"added", "merged", "identical", "conflicts", "skipped"}, "routes": [{"id", "result",
    "api_key_env", "sha256" (an added route's value_digest)}] (the older folder's routes; api_key_env of the profile in
    use after the merge), "added_sha256": {added entry id: value_digest}, "default_model": {"kept", "older",
    "older_usable", "before" (this folder's own before the import, None without one)}} (the digests and "before" let
    an undo take out what the import added once the layer changed since, undo_profile_settings)."""
    have: dict[str, object] = {}
    for entry_id, value in target or ():
        if entry_id and entry_id not in have:
            have[entry_id] = value
    settings: dict[str, list] = {"added": [], "merged": [], "identical": [], "conflicts": [], "skipped": []}
    plan: dict = {"add_entries": [], "add_routes": [], "conflict_entries": [], "settings": settings, "routes": [],
                  "added_sha256": {}}
    providers_after = dict(entry_providers(have.get(LLM_ENTRY)))
    seen: set[str] = set()
    default_index: int | None = None

    def conflict(index: int, entry_id: str) -> None:
        settings["conflicts"].append(entry_id)
        if index not in plan["conflict_entries"]:
            plan["conflict_entries"].append(index)

    for index, (entry_id, value) in enumerate(incoming):
        if not isinstance(entry_id, str) or not entry_id or entry_id in skip or entry_id in seen:
            settings["skipped"].append(entry_id if isinstance(entry_id, str) and entry_id else "?")
            continue
        seen.add(entry_id)
        if entry_id == DEFAULT_MODEL_ENTRY:
            default_index = index
            continue
        theirs = entry_providers(value) if entry_id == LLM_ENTRY else {}
        if entry_id not in have and entry_id in keep:
            conflict(index, entry_id)
            continue
        if entry_id not in have:
            plan["add_entries"].append(index)
            settings["added"].append(entry_id)
            plan["added_sha256"][entry_id] = value_digest(value)
            for route, profile in theirs.items():
                plan["routes"].append({"id": route, "result": "added", "profile": profile})
                providers_after[route] = profile
            continue
        if have[entry_id] == value:
            settings["identical"].append(entry_id)
            plan["routes"] += [{"id": route, "result": "identical", "profile": profile}
                               for route, profile in theirs.items()]
            continue
        if entry_id != LLM_ENTRY:
            conflict(index, entry_id)
            continue
        mine = entry_providers(have[entry_id])
        differs = _without_routes(have[entry_id]) != _without_routes(value)
        for route, profile in theirs.items():
            if route not in mine:
                plan["add_routes"].append(route)
                plan["routes"].append({"id": route, "result": "added", "profile": profile})
                providers_after[route] = profile
            elif mine[route] == profile:
                plan["routes"].append({"id": route, "result": "identical", "profile": profile})
            else:
                plan["routes"].append({"id": route, "result": "conflict-kept-this-folder", "profile": mine[route]})
                differs = True
        if plan["add_routes"]:
            settings["merged"].append(entry_id)
        if differs:
            conflict(index, entry_id)
        elif not plan["add_routes"]:
            settings["identical"].append(entry_id)
    kept = model_choice(have.get(DEFAULT_MODEL_ENTRY))
    older = model_choice(incoming[default_index][1]) if default_index is not None else None
    if default_index is not None:
        value = incoming[default_index][1]
        if DEFAULT_MODEL_ENTRY in have:
            if have[DEFAULT_MODEL_ENTRY] == value:
                settings["identical"].append(DEFAULT_MODEL_ENTRY)
            else:
                conflict(default_index, DEFAULT_MODEL_ENTRY)
        elif route_offers(providers_after, older):
            plan["add_entries"].append(default_index)
            plan["added_sha256"][DEFAULT_MODEL_ENTRY] = value_digest(value)
            settings["added"].append(DEFAULT_MODEL_ENTRY)
            kept = older
        else:  # no route here serves it: the older choice is kept in c/, not made the default
            conflict(default_index, DEFAULT_MODEL_ENTRY)
    plan["default_model"] = {"kept": kept, "older": older, "older_usable": route_offers(providers_after, older),
                             "before": model_choice(have.get(DEFAULT_MODEL_ENTRY))}
    for route in plan["routes"]:
        profile = route.pop("profile")
        if route["result"] == "added":
            route["sha256"] = value_digest(profile)
        env = profile.get("apiKeyEnv") if isinstance(profile, dict) else None
        route["api_key_env"] = env if isinstance(env, str) and env else None
    return plan


def merge_profile_layers(tools: tuple[Path, Path, Path], target_text: str | None, incoming_text: str,
                         skip: set[str] = frozenset(), keep: set[str] = frozenset()) -> dict:
    """plan_profile_merge on two settings layers read with the runtime's YAML parser (the import helper), then the
    plan applied to this folder's layer, its comments and the rest of its text kept. Returns the plan with "text"
    (the new layer, None when nothing is added) and "conflict_text" (the older entries kept in c/, or None);
    {"unreadable": True, "error"} when a layer is not a YAML list of entries."""
    parsed = run_import_helper(tools, {"op": "parse-profiles", "texts": {"target": target_text,
                                                                         "incoming": incoming_text}})
    sides = {}
    for name in ("target", "incoming"):
        found = parsed.get(name)
        if found is None and name == "target" and target_text is None:
            sides[name] = None
        elif isinstance(found, dict) and found.get("ok") and isinstance(found.get("entries"), list):
            sides[name] = [(e.get("id") if isinstance(e, dict) else None, e.get("value") if isinstance(e, dict) else e)
                           for e in found["entries"]]
        else:
            return {"unreadable": True, "error": f"{name}: {(found or {}).get('error', 'not read')}"}
    plan = plan_profile_merge(sides["target"], sides["incoming"], skip, keep)
    applied = run_import_helper(tools, {"op": "apply-profile", "target": target_text, "incoming": incoming_text,
                                        "add_entries": plan["add_entries"], "add_routes": plan["add_routes"],
                                        "route_entry": LLM_ENTRY, "conflict_entries": plan["conflict_entries"],
                                        "conflict_header": SETTINGS_CONFLICT_HEADER})
    return plan | {"text": applied.get("text"), "conflict_text": applied.get("conflict_text")}


def whole_layer_plan(tools: tuple[Path, Path, Path], target_text: str | None, incoming_text: str) -> dict | None:
    """What an undo needs of a settings layer the import puts in place whole (this folder had none, or only the
    shipped default: import_user_data copies or replaces the file): the older layer's entries this folder's lacked
    (``settings.added`` with ``added_sha256``), its routes (``routes``: added, with value_digest; identical; replaced,
    an other value this folder's layer had, which the copy in r/ keeps) and the default model (``kept`` and ``older``
    the older folder's, ``before`` this folder's own, None without one), in the form plan_profile_merge gives, so
    undo_profile_settings takes out what the import added once the layer changed since. None when a layer is not a
    YAML list of entries (the file is then placed and undone as a file only)."""
    parsed = run_import_helper(tools, {"op": "parse-profiles", "texts": {"target": target_text,
                                                                         "incoming": incoming_text}})
    sides: dict[str, dict] = {}
    for name, text in (("target", target_text), ("incoming", incoming_text)):
        found = parsed.get(name)
        if text is None and found is None:
            sides[name] = {}
            continue
        if not (isinstance(found, dict) and found.get("ok") and isinstance(found.get("entries"), list)):
            return None
        entries: dict[str, object] = {}
        for entry in found["entries"]:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"] \
                    and entry["id"] not in entries:
                entries[entry["id"]] = entry.get("value")
        sides[name] = entries
    have, theirs = sides["target"], sides["incoming"]
    settings: dict = {"added": [], "merged": [], "identical": [], "conflicts": [], "skipped": [], "added_sha256": {}}
    for entry_id, value in theirs.items():
        if entry_id not in have:
            settings["added"].append(entry_id)
            settings["added_sha256"][entry_id] = value_digest(value)
        elif have[entry_id] == value:
            settings["identical"].append(entry_id)
    mine, older_routes = entry_providers(have.get(LLM_ENTRY)), entry_providers(theirs.get(LLM_ENTRY))
    routes = []
    for route, profile in older_routes.items():
        result = "added" if route not in mine else "identical" if mine[route] == profile else "replaced"
        env = profile.get("apiKeyEnv") if isinstance(profile, dict) else None
        routes.append({"id": route, "result": result, "api_key_env": env if isinstance(env, str) and env else None}
                      | ({"sha256": value_digest(profile)} if result == "added" else {}))
    older = model_choice(theirs.get(DEFAULT_MODEL_ENTRY))
    return {"settings": settings, "routes": routes,
            "default_model": {"kept": older, "older": older, "older_usable": route_offers(older_routes, older),
                              "before": model_choice(have.get(DEFAULT_MODEL_ENTRY))}}


# ------------------------------------------------------------------------------------------------- import: design mode

#: The workbench plugin's entry in a profile's settings layer. Its ``config.designMode`` is the design mode older
#: workbench plugins saved there (deprecated): it is read only for the one-shot migration (migrated_design_mode).
WORKBENCH_ENTRY = "os-optics-workbench"
#: The Kit user settings file (KIT_USER_SETTINGS): its schema, its design-mode key and the keys that describe the file.
#: The file is the only store of the design mode (Harness policy.ts, the Kit's os_optics_kit.design_mode).
KIT_SETTINGS_SCHEMA = "os-optics-kit.settings"
DESIGN_MODE_KEY = "design_mode"
KIT_SETTINGS_FILE_KEYS = (DESIGN_MODE_KEY, "schema", "schema_version")
DEFAULT_DESIGN_MODE = "autonomous"
#: The mode an old profile entry hands to the settings file once (the only value the migration carries).
MIGRATED_DESIGN_MODE = "user-directed"
#: The names a stored design mode may have, as the Kit and the plugin read them (os_optics_kit.design_mode._ALIASES).
_DESIGN_MODE_NAMES = {"autonomous": "autonomous", "自主设计": "autonomous", "user-directed": "user-directed",
                      "user_directed": "user-directed", "userdirected": "user-directed", "用户主导": "user-directed"}


def design_mode_name(value) -> str | None:
    """The design mode a stored value names (the Kit's normalize), else None."""
    if not isinstance(value, str):
        return None
    word = value.strip()
    return _DESIGN_MODE_NAMES.get(word.lower().replace(" ", "-")) or _DESIGN_MODE_NAMES.get(word)


def read_kit_settings(path: Path) -> tuple[str, dict | None]:
    """The Kit user settings file as the Kit and the plugin read it: ("missing", None), ("unreadable", None) when it
    is not UTF-8 JSON object text (or is a link, which an import never follows), or ("ok", document)."""
    if is_link(path):
        return "unreadable", None
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "unreadable", None
    try:
        text = raw.decode("utf-8").removeprefix("\ufeff")
        doc = json.loads(text) if text.strip() else {}
    except ValueError:
        return "unreadable", None
    return ("ok", doc) if isinstance(doc, dict) else ("unreadable", None)


def kit_settings_writable(doc: dict) -> bool:
    """Whether the Kit and the plugin would write this settings document (its schema or none, version 1 at most)."""
    schema, version = doc.get("schema"), doc.get("schema_version")
    newer = isinstance(version, (int, float)) and not isinstance(version, bool) and float(version).is_integer() \
        and version > 1
    return schema in (None, KIT_SETTINGS_SCHEMA) and not newer


def migrated_design_mode(state: str, doc: dict | None, saved: str | None) -> str | None:
    """The mode the one-shot migration writes into the settings file on a start (Harness policy.ts): an old profile
    entry's ``designMode: user-directed`` (``saved``) when the file has no design_mode and may be written (missing,
    or readable in the Kit's schema). None when there is nothing to migrate: the file decides."""
    writable = state == "missing" or (state == "ok" and DESIGN_MODE_KEY not in doc and kit_settings_writable(doc))
    return MIGRATED_DESIGN_MODE if writable and saved == MIGRATED_DESIGN_MODE else None


def effective_design_mode(state: str, doc: dict | None, saved: str | None = None) -> str:
    """The design mode a start runs (env aside), with the Kit's precedence: the settings file's design_mode, else the
    default (also for an unreadable file or a value that is not a mode); ``saved`` (an old profile entry's mode)
    counts only through the one-shot migration (migrated_design_mode)."""
    named = design_mode_name(doc.get(DESIGN_MODE_KEY)) if state == "ok" else None
    return migrated_design_mode(state, doc, saved) or named or DEFAULT_DESIGN_MODE


def workbench_entries(tools, texts: dict[str, str | None]) -> dict[str, dict]:
    """For each settings layer named in ``texts``: {"present": it has the plugin's entry (WORKBENCH_ENTRY),
    "saved": the design mode an older plugin saved in that entry, or None}. Read with the runtime's YAML parser (the
    import helper), else entry by entry (split_patch_entries) for the block style the runtime writes."""
    out = {name: {"present": False, "saved": None} for name in texts}
    parsed = None
    if tools is not None:
        with contextlib.suppress(ImportHelperError):
            parsed = run_import_helper(tools, {"op": "parse-profiles", "texts": texts})
    for name, text in texts.items():
        if text is None:
            continue
        found = (parsed or {}).get(name)
        if isinstance(found, dict) and found.get("ok") and isinstance(found.get("entries"), list):
            for entry in found["entries"]:
                if isinstance(entry, dict) and entry.get("id") == WORKBENCH_ENTRY:
                    out[name] = {"present": True,
                                 "saved": design_mode_name(_entry_config(entry.get("value")).get("designMode"))}
                    break
            continue
        split = split_patch_entries(text)
        for entry_id, block in split[1] if split else ():
            if entry_id == WORKBENCH_ENTRY:
                value = re.search(r"""^[ \t]+designMode\s*:\s*['"]?([^'"\n#]+?)['"]?[ \t]*(?:#.*)?$""", block,
                                  re.MULTILINE)
                out[name] = {"present": True, "saved": design_mode_name(value.group(1)) if value else None}
                break
    return out


def plan_design_mode(this_file: tuple[str, dict | None], older_file: tuple[str, dict | None], this_entry: dict,
                     older_entry: dict) -> dict:
    """One decision for the design mode an import leaves (pure: nothing is read). The Kit user settings file
    (``this_file``/``older_file``: read_kit_settings) is its only store; a profile entry of an older plugin
    (``this_entry``/``older_entry``: workbench_entries) counts only through the one-shot migration
    (effective_design_mode).

    - This folder has its own design mode (``own``): a design_mode, an unreadable file or another schema's file in
      its settings file, or a migration it still owes (its entry saved user-directed and its file has no
      design_mode). Then this folder's mode stays: the older file's design_mode is not taken, and the profile merge
      keeps the older folder's entry out when this folder has none (``keep_entry``).
    - Otherwise this folder never chose a mode (the default applies): the older folder's mode (as its own start
      would run it) comes into the file.
    - Every other key of the older file is added where this folder's file lacks it; one it has with another value
      stays as it is here (``kept_keys``); the older file is then kept whole in c/ (``save_older``), as it is when
      its design mode was not taken or it could not be merged.
    - Afterwards the file alone decides: where the next start would still migrate a profile entry's mode, the import
      writes the mode it reports into the file itself (a missing or writable file only).

    Returns {"own", "keep_entry", "before" (this folder's mode before the import), "older" (the older folder's),
    "after" (the mode the next start runs), "result" (identical: both ran the same mode; kept: this folder's mode
    stays; older: the older folder's is taken), "file": {"result" (absent: the older folder has no settings file;
    identical; added; merged; not-taken: this folder has none and the older one only held what this folder decided;
    kept-this-folder), "added_keys", "identical_keys", "kept_keys"}, "doc" (the file to place, None: none),
    "copy_older" (that file is the older file as it is), "save_older"}."""
    this_state, this_doc = this_file
    older_state, older_doc = older_file
    before = effective_design_mode(this_state, this_doc, this_entry["saved"])
    older = effective_design_mode(older_state, older_doc, older_entry["saved"])
    own = this_state == "unreadable" or (this_state == "ok" and (
        DESIGN_MODE_KEY in this_doc or not kit_settings_writable(this_doc))) or \
        migrated_design_mode(this_state, this_doc, this_entry["saved"]) is not None
    file: dict = {"result": "absent", "added_keys": [], "identical_keys": [], "kept_keys": []}
    out = {"own": own, "keep_entry": own and not this_entry["present"], "before": before, "older": older,
           "after": before, "result": None, "file": file, "doc": None, "copy_older": False, "save_older": False}
    mergeable = older_doc if older_state == "ok" and kit_settings_writable(older_doc) else None
    this_mergeable = this_state == "missing" or (this_state == "ok" and kit_settings_writable(this_doc))
    if older_state != "missing" and not this_mergeable:
        file["result"], out["save_older"] = "kept-this-folder", True
    elif older_state != "missing":
        base = dict(this_doc or {})
        for key, value in (mergeable or {}).items():
            if key in KIT_SETTINGS_FILE_KEYS:
                continue
            if key not in base:
                base[key] = value
                file["added_keys"].append(key)
            elif base[key] == value:
                file["identical_keys"].append(key)
            else:
                file["kept_keys"].append(key)
        if not own:
            if mergeable is not None and DESIGN_MODE_KEY in mergeable:
                base[DESIGN_MODE_KEY] = mergeable[DESIGN_MODE_KEY]
            elif older != DEFAULT_DESIGN_MODE:  # the older folder's migration, done here
                base[DESIGN_MODE_KEY] = older
        mode_left = own and older != before and (mergeable is None or DESIGN_MODE_KEY in mergeable)
        out["save_older"] = bool(file["kept_keys"]) or mergeable is None or mode_left
        if this_state == "missing":
            if any(key not in ("schema", "schema_version") for key in base):
                if mergeable is not None and base == {key: value for key, value in mergeable.items()
                                                      if key not in ("schema", "schema_version")}:
                    out["doc"], out["copy_older"] = mergeable, True
                else:
                    origin = mergeable or {}
                    out["doc"] = base | {"schema": origin.get("schema") or KIT_SETTINGS_SCHEMA,
                                         "schema_version": origin.get("schema_version") or 1}
                file["result"] = "added"
            else:
                file["result"] = "not-taken" if out["save_older"] else "identical"
        elif base != this_doc:
            out["doc"] = base | {key: base.get(key) or default for key, default in
                                 (("schema", KIT_SETTINGS_SCHEMA), ("schema_version", 1))}
            file["result"] = "merged"
        else:
            file["result"] = "kept-this-folder" if out["save_older"] else "identical"
    # the file alone decides from now on: where the next start would migrate the profile entry it finds (this
    # folder's, else the older folder's unless the merge keeps it out) or would not run the mode this decision
    # reports, that mode goes into the file (a missing or writable one: `own` is otherwise already in force)
    entry_after = this_entry["saved"] if this_entry["present"] else None if out["keep_entry"] else older_entry["saved"]
    state_after, doc_after = ("ok", out["doc"]) if out["doc"] is not None else this_file
    intended = before if own else older
    if migrated_design_mode(state_after, doc_after, entry_after) or \
            effective_design_mode(state_after, doc_after, entry_after) != intended:
        doc = dict(doc_after or {})
        out["doc"] = doc | {DESIGN_MODE_KEY: intended, "schema": doc.get("schema") or KIT_SETTINGS_SCHEMA,
                            "schema_version": doc.get("schema_version") or 1}
        out["copy_older"] = False
        state_after, doc_after = "ok", out["doc"]
    out["after"] = effective_design_mode(state_after, doc_after)
    out["result"] = "identical" if older == before else "kept" if out["after"] == before else "older"
    return out


def design_mode_line(report: dict, lang: str | None = None) -> str | None:
    """The summary line about the design mode an import leaves (report ``design_mode``), None when there is none to
    tell: both folders ran the same mode."""
    mode = report.get("design_mode") or {}
    if mode.get("result") not in ("kept", "older"):
        return None
    name = {m: message(f"design_mode.{m}", lang) for m in ("autonomous", "user-directed")}
    return message(f"import.design_mode_{mode['result']}", lang, mode=name.get(mode.get("after"), mode.get("after")),
                   older=name.get(mode.get("older"), mode.get("older")))


# ------------------------------------------------------------------------------------------------- import: credentials

def credential_names(text: str | None) -> dict | None:
    """The names in a runtime credentials file: {"refs": set, "records": set} (never a value); None when it is not
    the plain layout the runtime writes (merge_credentials)."""
    if text is None:
        return {"refs": set(), "records": set()}
    sections = _credential_sections(text)
    if sections is None:
        return None
    refs = set()
    for line in sections.get("refs", []):
        found = _CREDENTIAL_REF.match(line)
        if not found:
            return None
        refs.add(found.group(1))
    records = _credential_records(sections.get("records", []))
    return None if records is None else {"refs": refs, "records": set(records)}


def env_file_names(path: Path) -> set[str]:
    """The variable names a dotenv file (``NAME=value`` lines, ``export`` allowed) gives a non-empty value."""
    names: set[str] = set()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return names
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip().strip("\"'")
        if sep and value and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            names.add(name)
    return names


def route_key_status(routes: list[dict], credentials: dict | None, env_files: list[Path],
                     environ: dict[str, str]) -> list[dict]:
    """For each route of the older folder: whether its key resolves after the import, by name only (C3; the runtime's
    order: a ``refs`` entry of the credentials file, the process environment, a .env file), or through the route's
    saved record (``records['llm-pi-ai/<route>']``). ``resolves`` is None for a route that names no key variable and
    has no record (a keyless local model, or one signed in elsewhere)."""
    refs = (credentials or {}).get("refs", set())
    records = (credentials or {}).get("records", set())
    from_files = set().union(*(env_file_names(path) for path in env_files)) if env_files else set()
    out = []
    for route in routes:
        name, via = route.get("api_key_env"), None
        if ROUTE_RECORD.format(route=route["id"]) in records:
            via = "record"
        elif name and name in refs:
            via = "refs"
        elif name and environ.get(name):
            via = "environment"
        elif name and name in from_files:
            via = "env-file"
        resolves = True if via else (False if name else None)
        out.append({"route": route["id"], "result": route["result"], "api_key_env": name, "resolves": resolves,
                    "via": via})
    return out


# ------------------------------------------------------------------------------------------------- import: sessions

#: A Session's log (session/session-persistence-jsonl format.ts generationLogFilename): ``session.v<n>.jsonl``
#: (``session.jsonl`` for format 0), zstd-compressed with ``.zstd``; the highest generation is the one in use.
SESSION_LOG = re.compile(r"^session(?:\.v([1-9][0-9]*))?\.jsonl(\.zstd)?$")
SESSIONS_REL = "dsh/sessions"
SESSION_CACHE = "dsh/storages/session_projcache/sessions"
#: Header fields whose presence the runtime refuses (format.ts assertNoRetiredHeaderFields).
RETIRED_HEADER_FIELDS = ("sandboxMode", "approvalPolicy")


def _iso_ms(value) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(value / 1000)) + f".{int(value) % 1000:03d}Z"
    return value if isinstance(value, str) and value else None


def session_folder_name(sid: str) -> str:
    """The runtime's folder name for the Session ``sid`` (session-persistence-jsonl format.ts ``encodeSegment``)."""
    if sid in (".", ".."):
        return "~002E" * len(sid)
    units = sid.encode("utf-16-le", "surrogatepass")
    chars = [chr(int.from_bytes(units[i:i + 2], "little")) for i in range(0, len(units), 2)]
    return "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "~%04X" % ord(ch) for ch in chars)


def _folders_below(folder: Path) -> list[Path]:
    return [p for p in sorted(folder.iterdir()) if not is_link(p)]


def _find_session(folder: Path) -> dict | None:
    """The stored Session whose own folder is ``folder``: {"log", "generation", "problem"}, None when it holds no log."""
    try:
        logs = [(int(m.group(1) or 0), bool(m.group(2)), p) for p in _folders_below(folder)
                if (m := SESSION_LOG.match(p.name))]
        if not logs:
            return None
        generation, _packed, log = max(logs)
        problem = None
        if not all(p.is_file() for _, _, p in logs):
            problem = "layout"
        elif not all(packed for _, packed, _ in logs):
            problem = "encoding"
        for _, _, path in logs if problem != "layout" else ():
            with open(path, "rb") as handle:
                handle.read(1)
    except OSError:
        return {"log": None, "generation": None, "problem": "unreadable"}
    return {"log": log, "generation": generation, "problem": problem}


def _header_problem(header: dict | None, log: Path, generation: int) -> str | None:
    """Why the runtime cannot list the log with this ``header`` (stored_sessions), None when it can."""
    if header is None:
        return "header"
    if any(name in header for name in RETIRED_HEADER_FIELDS):
        return "header"
    version = header.get("version")
    if isinstance(version, (int, float)) and not isinstance(version, bool) and version != generation:
        return "version"
    sid, cwd = header.get("id"), header.get("cwd")
    if not isinstance(sid, str) or not sid or not (cwd is None or isinstance(cwd, str) and cwd):
        return "header"
    names = ("_no-cwd" if cwd is None else project_key(cwd), session_folder_name(sid))
    if names != (log.parent.parent.name, log.parent.name):
        try:  # another spelling of the same folder, on a file system that ignores case
            if not os.path.samefile(log.parent.parent.parent.joinpath(*names), log.parent):
                return "identity"
        except OSError:
            return "identity"
    return None


def stored_sessions(tools, source: Path, data: Path) -> list[dict]:
    """The conversations stored in the older folder ``source`` (<dsh home>/sessions/<project key>/<session>/, links
    never followed): [{"id", "title", "created_at", "cwd", "messages", "log", "origin", "path", "problem", ...}].
    The header is the log's first line (zstd logs through the import helper ``tools``; without it, the runtime's
    projection cache stands in); the title and the number of prompts (``messages``) come from the projection cache.

    ``problem`` names why the pinned runtime cannot load the log, None when it can. The runtime lists a store as a
    whole (JsonlSessionPersistence.list, observed on dsh 0.3.0-rc.2): one log it refuses leaves the workbench without
    any conversation or workspace, so an import must not put such a log beside the others:
    ``encoding`` (an uncompressed log; the store is zstd), ``layout`` (a log directly in a project folder, the layout
    before Session folders, or a folder named as a log), ``version`` (the header's format is not the file name's),
    ``identity`` (the header's id and folder are not those the log is stored under), ``duplicate`` (the same id under
    another project, here or in ``source``), ``header`` (no readable header, or fields the runtime retired) and
    ``unreadable`` (the operating system refuses to read it). A log with a sound header and a damaged body is no
    problem here: the runtime lists it and says so when it is opened."""
    root = source / SESSIONS_REL
    found: list[dict] = []
    if not root.is_dir() or is_link(root):
        return found
    try:
        projects = [p for p in _folders_below(root) if p.is_dir()]
    except OSError:
        projects = []
        found.append({"path": root, "log": None, "generation": None, "problem": "unreadable"})
    for folder in projects:
        try:
            for child in _folders_below(folder):
                if child.name.endswith((".jsonl", ".jsonl.zstd")) and child.is_file():
                    found.append({"path": child, "log": child, "generation": None, "problem": "layout"})
                elif child.is_dir() and (session := _find_session(child)) is not None:
                    found.append({"path": child} | session)
        except OSError:
            found.append({"path": folder, "log": None, "generation": None, "problem": "unreadable"})
    headers: dict[str, dict | None] = {}
    packed = [str(s["log"]) for s in found if s["log"] and s["log"].name.endswith(".zstd") and s["log"].is_file()]
    if packed and tools is not None:
        with contextlib.suppress(ImportHelperError):
            headers.update(run_import_helper(tools, {"op": "session-headers", "paths": packed}))
    out: list[dict] = []
    for item in found:
        path, log, problem = item["path"], item["log"], item["problem"]
        header = headers.get(str(log))
        if problem is None and str(log) in headers:
            problem = _header_problem(header, log, item["generation"])
        elif log is not None and not log.name.endswith(".zstd"):
            with contextlib.suppress(OSError, ValueError):
                with open(log, encoding="utf-8") as handle:
                    header = json.loads(handle.readline())
        header = header if isinstance(header, dict) and header.get("type") == "session" else {}
        sid = header.get("id") if problem is None and isinstance(header.get("id"), str) else \
            path.name.split(".jsonl", 1)[0]
        cache = read_json(source / SESSION_CACHE / f"{sid}.json").get("record")
        cache = cache if isinstance(cache, dict) else {}
        identity = cache.get("identity") if isinstance(cache.get("identity"), dict) else {}
        rows = cache.get("rows") if isinstance(cache.get("rows"), dict) else {}
        cwd = header.get("cwd") if isinstance(header.get("cwd"), str) else identity.get("cwd")
        title = (rows.get("title") or {}).get("val") if isinstance(rows.get("title"), dict) else None
        outline = (rows.get("turnOutline") or {}).get("val") if isinstance(rows.get("turnOutline"), dict) else None
        turns = outline.get("turns") if isinstance(outline, dict) else None
        out.append({"id": sid, "title": title if isinstance(title, str) and title else None,
                    "created_at": _iso_ms(header.get("createdAt", identity.get("createdAt"))),
                    "cwd": cwd if isinstance(cwd, str) and cwd else None,
                    "messages": len(turns) if isinstance(turns, list) else None,
                    "log": (log or path).relative_to(source).as_posix(), "origin": header.get("origin"),
                    "parent": header.get("parentSession") if isinstance(header.get("parentSession"), str) else None,
                    "path": path.relative_to(source).as_posix(), "problem": problem,
                    "current": bool(identity.get("cwd")) and path.parent.name == project_key(str(identity["cwd"]))})
    places: dict[str, str] = {}  # Session folder name -> the project folder it is stored under: this folder's first,
    with contextlib.suppress(OSError):  # then, of the older folder's, the one the runtime last used (its cache)
        places.update((p.parent.name, p.parent.parent.name) for p in (data / SESSIONS_REL).glob("*/*/session*.jsonl*"))
    for item in sorted(out, key=lambda item: not item["current"]):
        project, name = item["path"].split("/")[-2:]
        if item["problem"] is None and places.setdefault(name, project) != project:
            item["problem"] = "duplicate"
    return out


SESSION_FIELDS = ("id", "title", "created_at", "cwd", "messages", "log")


def follow_renamed_environments(tools, source: Path, data: Path, files: list[str], stored: list[dict],
                                renamed: list[dict]) -> dict:
    """The logs to bring with one more event, for the environments an import renamed (_stored_workspace_records): a
    copied folder's workspace whose environment id this folder already uses gets a new id, and its conversations (the
    Sessions its record lists, and their subagents' Sessions) follow their environment by id (dsh 0.4
    session-environment: the log's last ``environment/change``). Each log of such a conversation that this import
    copies here, and whose last ``environment/change`` names the old id, gets one event naming the new id (the
    import helper composes it; the older folder's log is never changed). Returns {"written": {rel: bytes},
    "followed": [{"session", "from", "to"}], "not_followed": [{"session", "from", "to", "reason"}]}."""
    out: dict = {"written": {}, "followed": [], "not_followed": []}
    moves = {}  # session id -> (from, to)
    for item in renamed:
        if item["incoming"]:
            for sid in item["sessions"]:
                moves.setdefault(sid, (item["from"], item["to"]))
    by_id = {s["id"]: s for s in stored if s["problem"] is None}
    added = True
    while added:  # a subagent's Session follows the environment its creator's log named
        added = False
        for sid, item in by_id.items():
            if sid not in moves and item.get("origin") == "subagent" and item.get("parent") in moves:
                moves[sid] = moves[item["parent"]]
                added = True
    logs = []
    for sid, (old, new) in moves.items():
        item = by_id.get(sid)
        rel = item["log"] if item else None
        if rel is None or rel not in files:
            continue
        if os.path.lexists(data / rel):
            out["not_followed"].append({"session": sid, "from": old, "to": new, "reason": "log-exists"})
            continue  # a log already here is never changed
        logs.append((sid, rel, old, new))
    if not logs:
        return out
    answer: dict = {}
    reason = "helper-missing"
    if tools is not None:
        try:
            answer = run_import_helper(tools, {"op": "follow-environment", "time": int(time.time() * 1000),
                                               "logs": [{"path": str(source / rel), "from": old, "to": new}
                                                        for _, rel, old, new in logs]})
            reason = "not-named"  # the log names no such event (the next turn records the new id) or is damaged
        except ImportHelperError:
            reason = "helper-failed"
    for sid, rel, old, new in logs:
        entry = {"session": sid, "from": old, "to": new}
        found = answer.get(str(source / rel))
        if not isinstance(found, dict):
            out["not_followed"].append(entry | {"reason": reason})
            continue
        try:
            body = (source / rel).read_bytes()
            frame = base64.b64decode(found["frame"], validate=True)
        except (OSError, KeyError, TypeError, ValueError):
            body, frame = None, b""
        if body is None or len(body) != found.get("size"):
            out["not_followed"].append(entry | {"reason": "changed"})
            continue
        out["written"][rel] = body + frame
        out["followed"].append(entry)
    return out


def leave_out_sessions(source: Path, conflicts: Path, files: list[str], stored: list[dict]) -> list[dict]:
    """Take the conversations the runtime cannot load (stored_sessions ``problem``) out of the ``files`` to import and
    keep a copy of each in ``conflicts``; the report's ``sessions_left_out``: SESSION_FIELDS, "reason" and "saved"
    (where the copy is, relative to the import's folder; None when it could not be read)."""
    left_out = []
    for item in stored:
        if item["problem"] is None:
            continue
        rels = [rel for rel in files if rel == item["path"] or rel.startswith(f"{item['path']}/")]
        saved = f"{conflicts.name}/{item['path']}" if rels and item["problem"] != "unreadable" else None
        try:
            for rel in rels if saved else ():
                copy_any(source / rel, conflicts / rel)
        except OSError:  # it cannot be read after all
            remove_any(conflicts / item["path"])
            item["problem"], saved = "unreadable", None
        gone = set(rels)
        files[:] = [rel for rel in files if rel not in gone]
        left_out.append({key: item[key] for key in SESSION_FIELDS} | {"reason": item["problem"], "saved": saved})
    return left_out


def listed_session_ids(data: Path) -> set[str] | None:
    """The conversations the workspace list of ``data`` names; None without a list this version knows (the runtime
    makes a missing one at its first start: a workspace for each conversation's folder that still exists)."""
    try:
        records, _order = _workspace_records(read_json(data / WORKSPACE_STORAGE))
    except UnknownStorageFormat:
        return None
    return {sid for record in records.values() for sid in record.get("sessionIds") or [] if isinstance(sid, str)}


# ------------------------------------------------------------------------------------------------- import: Live history

#: Where the Kit of OS Optics 1.0 (os-optics-kit 0.8.0, live/channel.py channels_root and folder_channel) kept the
#: Live channel of every Project folder: in its user cache, which the 1.0 launcher points into the data folder
#: (XDG_CACHE_HOME=<data>/xdg/cache; on Windows LOCALAPPDATA=<data>/localappdata), one channel per folder named
#: sha256(the folder's resolved path)[:16] (the path lowercased on Windows). Later Kits keep a workspace's channel in
#: the workspace (TREE_STORE_REL/live). Each item: (the channels' folder below the data folder, whether the Kit that
#: wrote there lowercased the path).
KIT_CACHE_CHANNELS = (("xdg/cache/os-optics-kit/live", False), ("localappdata/os-optics-kit/live", True))
#: How far below a workspace the folders of its Projects are looked for when a channel names no Project
#: (older_live_channels): a channel's own records name its folder in every other case.
LIVE_FOLDER_DEPTH = 6
LIVE_FOLDER_LIMIT = 20000
_CHANNEL_KEY = re.compile(r"^[0-9a-f]{16}$")


def kit_channel_key(folder: str, lower: bool) -> str:
    """The name of the Live channel the Kit of OS Optics 1.0 used for the Project folder ``folder`` (its resolved
    path as text; ``lower``: a Windows writer, which lowercases it)."""
    return hashlib.sha256((folder.lower() if lower else folder).encode("utf-8")).hexdigest()[:16]


def _recorded_projects(channel: Path) -> list[str]:
    """The Project paths a Live channel's own records name (each design's versions and attempts, ``project``)."""
    found: list[str] = []
    designs = channel / "designs"
    if not designs.is_dir() or is_link(designs):
        return found
    for design in sorted(designs.iterdir()):
        if is_link(design) or not design.is_dir():
            continue
        for sub in ("versions", "attempts"):
            folder = design / sub
            if is_link(folder) or not folder.is_dir():
                continue
            for record in sorted(folder.glob("*.json")):
                if is_link(record) or len(found) > 200:
                    continue
                project = read_json(record).get("project")
                if isinstance(project, str) and project and project not in found:
                    found.append(project)
    return found


def channel_folder(channel: Path, lower: bool) -> str | None:
    """The Project folder a cache Live channel of OS Optics 1.0 belongs to, read from its own records: the folder of a
    Project they name whose key (kit_channel_key) is the channel's name; None when no record names one."""
    for project in _recorded_projects(channel):
        variants = [project, project.replace("/", "\\")] if lower else [project]
        for variant in variants:
            parent = (variant.rsplit("\\", 1)[0] if lower and "\\" in variant else os.path.dirname(variant)) or variant
            if kit_channel_key(parent, lower) == channel.name:
                return parent
    return None


def _path_parts(path: str) -> list[str]:
    return [part for part in re.split(r"[\\/]+", path) if part]


def _copy_origin(place: Path, channel: Path) -> bool:
    """Whether the data folder of ``place`` (a workspace at an earlier place of the older one that is still there)
    keeps the Live ``channel`` itself, with a design the same as one in it: the older folder is a copy of that folder,
    and the history is its own too (a channel a Kit wrote for another folder's workspace is not in that folder)."""
    def listing(design: Path) -> list:
        return [(rel, digest) for rel, digest in tree_listing(design) if not rel.endswith(".lock")]

    designs = channel / "designs"
    ours = [d for d in sorted(designs.iterdir()) if d.is_dir() and not is_link(d)] \
        if designs.is_dir() and not is_link(designs) else []
    for root_rel, _lower in KIT_CACHE_CHANNELS:
        theirs = place.parent.joinpath(*root_rel.split("/"), channel.name, "designs")
        if is_link(theirs) or not theirs.is_dir():
            continue
        for design in ours:
            there = theirs / design.name
            if there.is_dir() and not is_link(there) and listing(there) == listing(design):
                return True
    return False


def older_workspace_rel(folder: str, places: list[str], source: Path, channel: Path | None = None) -> str | None:
    """Where ``folder`` (a Project folder named by the older folder's own Live channel) lies in the older workspace,
    relative to it ("" for the workspace itself), or None when it is not in it. The workspace is recognised at any of
    its ``places`` (now and where it was before), and at an earlier place that no record names: a folder whose last
    two names are those of the older folder's workspace (``<data folder name>/workspace``, the rule of
    missing_places) when nothing is at that place now, or when what is there is the folder the older one was copied
    from (_copy_origin with the ``channel`` that names ``folder``); a workspace still at that place otherwise is
    another OS Optics folder's, which the older Kit was pointed at with Choose workspace: not this one's history."""
    key_parts = [os.path.normcase(p) for p in _path_parts(folder)]
    for place in places:
        base = [os.path.normcase(p) for p in _path_parts(place)]
        if base and key_parts[:len(base)] == base:
            return "/".join(_path_parts(folder)[len(base):])
    tail = [os.path.normcase(source.name), os.path.normcase("workspace")]
    for index in range(len(key_parts) - 1, 0, -1):
        if key_parts[index - 1:index + 1] == tail and index >= 2:
            # an earlier place is one the workspace has left: a workspace still there is another OS Optics folder's
            # (one this Kit was pointed at with Choose workspace), whose history is not this one's
            place = next((base for base in [Path(folder), *Path(folder).parents]
                          if [os.path.normcase(base.parent.name), os.path.normcase(base.name)] == tail), None)
            if place is not None and place.is_dir() and _path_key(os.path.realpath(place)) not in {
                    _path_key(os.path.realpath(p)) for p in [source / "workspace", *places]} \
                    and not (channel is not None and _copy_origin(place, channel)):
                return None
            return "/".join(_path_parts(folder)[index + 1:])
    return None


def _workspace_folders(workspace: Path) -> list[str]:
    """``workspace``'s own folder and the folders below it (LIVE_FOLDER_DEPTH, LIVE_FOLDER_LIMIT), relative, links
    never followed, its OS Optics folder left out."""
    found = [""]
    if not workspace.is_dir() or is_link(workspace):
        return found
    for dirpath, dirnames, _ in os.walk(workspace):
        base = Path(dirpath)
        rel = base.relative_to(workspace).as_posix()
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = sorted(d for d in dirnames if not is_link(base / d) and not (depth == 0 and d == ".os-optics")
                             and depth < LIVE_FOLDER_DEPTH)
        found += [(base / d).relative_to(workspace).as_posix() for d in dirnames]
        if len(found) > LIVE_FOLDER_LIMIT:
            break
    return found


def older_live_channels(source: Path, places: list[str]) -> list[dict]:
    """The Live channels the Kit of OS Optics 1.0 kept in the older data folder's user cache (KIT_CACHE_CHANNELS),
    each with the Project folder it belongs to: [{"channel": its path relative to ``source``, "path", "folder" (the
    Project folder, None when not known), "rel" (that folder in the older workspace, None when it is not there),
    "designs": [design names], "streams": whether it holds the per-Project streams of still earlier Kits}].

    A channel's folder is read from its own records (channel_folder); a channel that names no Project is matched by
    its name against the folders of the older workspace at each of its ``places``. The source is only read; links are
    never followed."""
    out: list[dict] = []
    candidates: dict[tuple[str, bool], tuple[str, str]] | None = None
    for root_rel, lower in KIT_CACHE_CHANNELS:
        root, parts = source / root_rel, root_rel.split("/")
        if any(is_link(source.joinpath(*parts[:i])) for i in range(1, len(parts) + 1)) or not root.is_dir():
            continue
        for channel in sorted(root.iterdir()):
            if not _CHANNEL_KEY.match(channel.name) or is_link(channel) or not channel.is_dir():
                continue
            designs_dir = channel / "designs"
            designs = sorted(d.name for d in designs_dir.iterdir() if d.is_dir() and not is_link(d)) \
                if designs_dir.is_dir() and not is_link(designs_dir) else []
            streams = (channel / "streams").is_dir() and any((channel / "streams").iterdir())
            if not designs and not streams:
                continue
            folder = channel_folder(channel, lower)
            rel = older_workspace_rel(folder, places, source, channel) if folder is not None else None
            if folder is None:  # no record names its Project: the folders of the older workspace, by key
                if candidates is None:
                    candidates = {}
                    own = _workspace_folders(source / "workspace")
                    for place in places:
                        for sub in own:
                            path = os.path.join(place, *sub.split("/")) if sub else place
                            for low in (False, True):
                                candidates.setdefault((kit_channel_key(path, low), low), (path, sub))
                found = candidates.get((channel.name, lower))
                if found is not None:
                    folder, rel = found
            out.append({"channel": channel.relative_to(source).as_posix(), "path": channel, "folder": folder,
                        "rel": rel, "designs": designs, "streams": bool(streams)})
    return out


def newest_live_first(sources: list[tuple[Path, str]]) -> list[tuple[Path, str]]:
    """The older Live designs to import (import_user_data's live_sources: (design folder, where a differing copy is
    kept)) with designs of the same name, which two folders of the older workspace can each have (the Kit of OS
    Optics 1.0 kept one channel per Project folder), most recently changed first (the newest file in it; the
    channels' order when equal), so the one an import adds is the one last worked on; names keep their first order."""
    def newest(design: Path) -> int:
        stamps = [0]
        for dirpath, _dirnames, filenames in os.walk(design):  # links never followed
            for name in filenames:
                with contextlib.suppress(OSError):
                    stamps.append(os.lstat(os.path.join(dirpath, name)).st_mtime_ns)
        return max(stamps)

    first: dict[str, int] = {}
    counts: dict[str, int] = {}
    for index, (design, _kept) in enumerate(sources):
        first.setdefault(design.name, index)
        counts[design.name] = counts.get(design.name, 0) + 1
    keys = {index: (first[design.name], -newest(design) if counts[design.name] > 1 else 0, index)
            for index, (design, _kept) in enumerate(sources)}
    return [sources[index] for index in sorted(keys, key=keys.__getitem__)]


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


def import_user_data(bundle: Bundle, source: Path, desktop: bool = False, max_path: int | None = None, *,
                     folder: Path | None = None, carry_conversations: bool = True, lang: str | None = None,
                     conversation_folders: tuple[str, ...] = ()) -> dict:
    """Copy the user-owned files of an older OS Optics data folder ``source`` into ``bundle.data``; the report.

    A file missing here is copied; an identical one is skipped; an unchanged default of the older version (its
    SHA256SUMS) is not imported; one that is still this bundle's shipped default (``.env``, the Models settings, and
    ``oso/lan-model-hosts.txt`` when the older copy lists hosts) is replaced, the default kept in r/; any other that
    differs stays as it is and the incoming copy goes to c/<path> (and counts as present when an earlier import
    already kept the same copy). The workspace's OS Optics folder (TREE_STORE_REL, the design tree) is one unit: it is
    imported whole when this workspace has none or a fresh one (tree_store_state; the fresh one goes to r/ without its
    Live channel, TREE_STORE_KEPT_ON_IMPORT, which stays beside the imported tree), else kept whole in c/. The older
    workspace's Live history is added design by design to this workspace's channel: its own channel's designs and those
    of the channels the Kit of OS Optics 1.0 kept in the older folder's user cache for the older workspace and its
    folders (older_live_channels; ``live``: added, identical, conflicts kept in c/, the channels, and those of other
    folders, not carried but named). The credentials file merges by
    name (merge_credentials). The settings layer of the profile this folder uses (the desktop profile with
    ``desktop``, else the web profile) merges entry by entry and the model routes route by route (merge_profile_layers;
    this folder's routes, keys and default model stay). Product-managed paths, caches, SQLite sidecars and unchanged
    legacy official skills are never imported, links are never followed and the source is only read. Everything is
    first copied into oso/i/<n>/s (staging), then renamed into place.

    The report (oso/i/<n>/report.json) lists every file the import placed (``files``: path, sha256, added or replaced
    and where the replaced copy went in r/) and every folder it created, so that the import can be undone
    (rollback_import). An import that fails part-way undoes what it placed: this folder stays as it was.

    The runtime's workspace list (WORKSPACE_STORAGE) is merged with this one's (merge_workspace_lists): the older
    folder's records keep their folder, marked as the older folder's, so its conversations stay listed (a record moved
    onto this workspace loses them at the runtime's next change); records of other folders stay as they are. The
    conversations themselves keep the folder they started in (the runtime never rewrites a stored conversation):
    ``sessions`` lists those of the older folder, which the OS Optics plugin continues in this workspace when
    ``carry_conversations`` is set. ``sessions_elsewhere`` lists the ones started in other folders, which are copied
    but not continued unless the user names their folder (``conversation_folders``: absolute paths; only the history
    is carried, no folder is opened). A conversation the runtime cannot load would keep it from listing any
    (stored_sessions), so it is not put in place: its copy goes to c/ and ``sessions_left_out`` names it. A copied
    folder's environment that this list already has under its id is stored under a new one, and the conversations
    that follow it get one event that names the new id (follow_renamed_environments: the copy here, never the older
    folder's log). A log here that continues the older one (the older log is its start) counts as identical.
    The record of launcher-created design trees (TREE_STORES_RECORD) follows the tree.
    The credentials are owner-only (SECRET_FILES) afterwards.

    ``max_path``: the longest path the import may use (WINDOWS_MAX_PATH on Windows without long paths, where Python's
    file functions stop there; None elsewhere). A longer one stops the import before anything is copied
    (IMPORT_PATH_TOO_LONG): the runtime keeps each conversation in a folder named after its workspace's full path, so
    deep data folders reach it with the users' own files, which the bundle's measured depth does not cover.
    ``folder``: the import's folder (oso/i/<n>) when the caller created it; ``lang``: the language of the title that
    marks the older folder's workspace."""
    data = bundle.data
    lang = lang or current_language()
    imports = data / IMPORTS_DIR
    earlier_folders = [p for p in sorted(imports.iterdir()) if p.is_dir() and p != folder] if imports.is_dir() else []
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
    folder = folder or new_numbered_folder(imports)
    staging, conflicts, replaced = folder / "s", folder / "c", folder / "r"
    official = bundle.official_skills()
    known = bundle.known_official_digests(*_source_records(source))
    shipped = _shipped_digests(bundle.root)
    # the older version's untouched defaults, its starter workspace included (this version's starter files win)
    source_shipped = _shipped_digests(source.parent, workspace=True) \
        if source.name == "data" and (source.parent / "versions.lock.json").is_file() else {}
    source_record = read_json(source / MANAGED_RECORD)  # of a data folder without its program folder (OSO_DATA_DIR)
    seed = bundle.root / "data"
    separate_seed = seed.is_dir() and not _same_or_nested(seed, data)
    tools = import_tools(bundle)
    report: dict = {"schema": "os-optics-agent.import-report", "schema_version": 3, "product": PRODUCT,
                    "version": bundle.version, "import_id": folder.name, "source": str(source), "target": str(data),
                    "desktop": bool(desktop), "carry_conversations": bool(carry_conversations), "lang": lang,
                    "started_at": time_stamp(), "status": "planning", "copied": [], "replaced_defaults": [],
                    "conflicts": [], "already_kept_conflicts": [], "identical": 0, "old_defaults_kept": [],
                    "not_moved": [], "tree": None, "tree_unclean": [], "skipped_links": [], "skipped_product_files": [],
                    "web_plugins_not_imported": [], "skipped_sidecars": [], "unclean_databases": [],
                    "retired_official_skills": [], "tree_runtime_kept": [], "tree_runtime_aside": [],
                    "staging": str(staging), "conflicts_folder": str(conflicts), "replaced_folder": str(replaced),
                    "workspace_list": None, "desktop_profile": None, "providers": None, "default_model": None,
                    "settings": None, "design_mode": None, "credentials": None,
                    "sessions": [], "sessions_elsewhere": [], "sessions_left_out": [],
                    "conversation_folders": list(conversation_folders), "live": None, "skills": None,
                    "attachments": None, "files": [], "created_dirs": [], "tree_aside": None}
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

    journal_file = folder / IMPORT_JOURNAL
    journal_handle: list = []

    def journal(entry: dict) -> None:
        """Record a change to this data folder BEFORE making it (IMPORT_JOURNAL): an import stopped at any point,
        even by a kill, is undone from it (recover_interrupted_imports)."""
        if not journal_handle:
            journal_handle.append(open(journal_file, "a", encoding="utf-8"))  # noqa: SIM115 - closed below
        journal_handle[0].write(json.dumps(entry, ensure_ascii=True, sort_keys=True) + "\n")
        journal_handle[0].flush()

    def make_parents(target: Path) -> None:
        """Create the missing folders above ``target`` in this data folder, recording each (created_dirs)."""
        missing, parent = [], target.parent
        while parent != data and data in parent.parents and not (parent.exists() or is_link(parent)):
            missing.append(parent)
            parent = parent.parent
        for path in reversed(missing):
            rel_dir = path.relative_to(data).as_posix()
            journal({"dir": rel_dir})
            path.mkdir()
            report["created_dirs"].append(rel_dir)

    def file_entry(rel: str, content: Path, aside: Path | None) -> dict:
        """The ``files`` entry of ``rel`` whose content is now at ``content`` (its staged copy, before the rename)."""
        digest = file_sha256(content) if content.is_file() and not is_link(content) else None
        return {"path": rel, "sha256": digest, "kind": "replaced" if aside is not None else "added",
                "aside": aside.relative_to(folder).as_posix() if aside is not None else None}

    def placed(entry: dict) -> None:
        report["files"].append(entry)

    def put(staged: Path, rel: str, replace: bool) -> bool:
        """Rename the staged copy of ``rel`` into place (``replace``: this folder's copy moved to r/ first); False
        when this folder's copy is in use or appeared meanwhile (the staged copy is then kept in c/)."""
        target, aside = data / rel, None
        there = target.exists() or is_link(target)
        if there and not replace:  # created since planning (a start running meanwhile): keep it
            keep_as_conflict(staged, rel, FileExistsError(f"{rel} appeared during the import"))
            return False
        place = aside_place(replaced / rel) if there else None
        entry = file_entry(rel, staged, place)
        journal({"file": entry})
        if place is not None:
            try:
                aside = move_aside(target, replaced / rel, place)
            except OSError as exc:  # in use: this folder's copy stays, the incoming copy is kept in c/
                keep_as_conflict(staged, rel, exc)
                return False
        make_parents(target)
        try:
            os.replace(staged, target)
        except OSError:
            if aside is not None:
                os.rename(aside, target)  # this folder's copy back before the import is undone
            raise
        placed(entry)
        return True

    try:
        if not (data / "workspace").exists():
            bundle.default_workspace()  # this version's starter files win over the old copies (kept as conflicts)
        files, skipped = _incoming_files(source, official, known)
        live_src = source / TREE_STORE_REL / "live" / "designs"
        live_ok = live_src.is_dir() and not any(is_link(p) for p in (source / TREE_STORE_REL, live_src.parent,
                                                                      live_src))
        live_designs = [d for d in sorted(live_src.iterdir()) if d.is_dir() and not is_link(d)] if live_ok else []
        # the Live history: the older workspace's own channel (a later Kit's), then the channels the Kit of OS Optics
        # 1.0 kept in its user cache for the folders of the older workspace; (design, where a differing copy goes)
        live_sources = [(d, f"{TREE_STORE_REL}/live/designs/{d.name}") for d in live_designs]
        older_places = _unique([os.path.realpath(source / "workspace"), os.path.abspath(source / "workspace"),
                                *workspace_locations(source)])
        live_channels = older_live_channels(source, older_places)
        for channel in live_channels:
            if channel["rel"] is not None:
                live_sources += [(channel["path"] / "designs" / name, f"{channel['channel']}/designs/{name}")
                                 for name in channel["designs"]]
        if max_path is not None:
            tree_files = [f"{TREE_STORE_REL}/{rel}" for rel, _ in store_listing(source / TREE_STORE_REL)] \
                if (source / TREE_STORE_REL).is_dir() and not is_link(source / TREE_STORE_REL) else []
            live_files = [f"{base}/{rel}" for d, kept in live_sources for rel, _ in tree_listing(d)
                          for base in (f"{TREE_STORE_REL}/live/designs/{d.name}", kept)]
            length, path = longest_import_path(source, data, folder, files + tree_files + live_files)
            if length > max_path:
                raise LaunchError("IMPORT_PATH_TOO_LONG", f"the import would use the path {path} ({length} "
                                  f"characters; at most {max_path} without Windows long paths)",
                                  values={"length": length, "limit": max_path, "path": path})
        report.update(skipped_links=skipped["links"], retired_official_skills=skipped["retired_skills"],
                      skipped_product_files=skipped["product_files"], skipped_sidecars=skipped["sidecars"],
                      unclean_databases=skipped["unclean"])
        stored = stored_sessions(tools, source, data)
        report["sessions_left_out"] = leave_out_sessions(source, conflicts, files, stored)
        web_package = "dsh/profiles/web/package.json"
        if (source / web_package).is_file():
            here = data / web_package if (data / web_package).is_file() else seed / web_package
            report["web_plugins_not_imported"] = sorted(profile_plugins(source / web_package) - profile_plugins(here))
        plan: list[tuple[str, str]] = []
        written: dict[str, bytes] = {}  # what a "write" action puts in place: content the import composed
        tree_moves = workspace_moves(source, data)
        if WORKSPACE_STORAGE in files:
            target_file = data / WORKSPACE_STORAGE
            try:
                incoming_doc = json.loads((source / WORKSPACE_STORAGE).read_text(encoding="utf-8"))
                target_text = target_file.read_text(encoding="utf-8") \
                    if target_file.is_file() and not is_link(target_file) else None
                target_doc = json.loads(target_text) if target_text is not None else None
                if not isinstance(incoming_doc, dict):
                    raise UnknownStorageFormat("not a workspace list")
                places = workspace_list_places(source, data, incoming_doc, target_doc)
                gone = {s["id"] for s in stored if s["problem"]} - {s["id"] for s in stored if not s["problem"]}
                for record in _workspace_records(incoming_doc)[0].values():  # no entry for a log left out
                    record["sessionIds"] = [sid for sid in record.get("sessionIds") or [] if sid not in gone]
                merged_doc, change = merge_workspace_lists(
                    target_doc, incoming_doc, places["target_moves"], places["incoming_moves"],
                    older=lambda path: in_older_folder(path, places["older_roots"]),
                    mark=lambda title: message("import.older_workspace_title", lang, title=older_title_base(title)))
            except (OSError, ValueError) as exc:  # UnknownStorageFormat, a broken file: imported as a plain file
                report["workspace_list"] = {"status": "unknown_format", "error": f"{type(exc).__name__}: {exc}"}
            else:
                files.remove(WORKSPACE_STORAGE)
                text = json.dumps(merged_doc, indent=2, ensure_ascii=False) + "\n"
                report["workspace_list"] = {"status": "unchanged", **change, "workspace": places["workspace"],
                                            "older_workspace": places["older_workspace"],
                                            "older_roots": places["older_roots"],
                                            "moves": [list(m) for m in places["incoming_moves"]],
                                            "missing_places": places["missing_places"]}
                follow = follow_renamed_environments(tools, source, data, files, stored,
                                                     change["renamed_environments"])
                for rel, content in follow["written"].items():
                    files.remove(rel)
                    written[rel] = content
                    plan.append(("create", rel))  # composed, and only where this folder has no such log
                report["workspace_list"].update(environments_followed=follow["followed"],
                                                environments_not_followed=follow["not_followed"])
                # Against the file as it is: reading a version 3 list gives its records their folder in place.
                if target_doc is None or merged_doc != json.loads(target_text):
                    written[WORKSPACE_STORAGE] = text.encode("utf-8")
                    plan.append(("write", WORKSPACE_STORAGE))
                    report["workspace_list"]["status"] = "merged" if target_doc is not None else "copied"
                else:
                    report["identical"] += 1
        for rel in SECRET_FILES:  # merged by name: a start always writes this folder's own installation records
            target_file, incoming_file = data / rel, source / rel
            if rel not in files:
                continue
            if not (target_file.is_file() and not is_link(target_file)):
                # a folder never started: the older file without its installation records (they stay with each
                # installation: a start writes this folder's own), merged against an empty file
                merged = None if os.path.lexists(target_file) else \
                    merge_credentials("version: 1\n", incoming_file.read_text(encoding="utf-8", errors="replace"))
                if merged is None:  # a layout this merge does not read: copied whole, as before
                    names = credential_names(incoming_file.read_text(encoding="utf-8", errors="replace"))
                    report["credentials"] = {"path": rel, "added_refs": sorted((names or {}).get("refs", ())),
                                             "added_records": sorted((names or {}).get("records", ())),
                                             "unreadable": names is None}
                    continue
                files.remove(rel)
                if merged["added_refs"] or merged["added_records"]:
                    written[rel] = merged["text"].encode("utf-8")
                    plan.append(("create", rel))  # composed, and only where this folder still has none
                report["credentials"] = {"path": rel} | {k: v for k, v in merged.items() if k != "text"}
                continue
            if same_content(incoming_file, target_file):
                names = credential_names(incoming_file.read_text(encoding="utf-8", errors="replace"))
                report["credentials"] = {"path": rel, "identical_refs": sorted((names or {}).get("refs", ())),
                                         "identical_records": sorted((names or {}).get("records", ())),
                                         "unreadable": names is None}
                continue
            merged = merge_credentials(target_file.read_text(encoding="utf-8", errors="replace"),
                                       incoming_file.read_text(encoding="utf-8", errors="replace"))
            if merged is None:
                report["credentials"] = {"path": rel, "unreadable": True}
                continue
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
        # the settings layer of the profile this folder uses: merged entry by entry, model routes route by route
        profile = DESKTOP_PROFILE_PATCH if desktop else WEB_PROFILE_PATCH
        incoming_profile = DESKTOP_PROFILE_PATCH if desktop and DESKTOP_PROFILE_PATCH in files else WEB_PROFILE_PATCH
        incoming_file, target_file = source / incoming_profile, data / profile
        # the design mode, stored in the Kit settings file (an older plugin's entry in that layer counts only for the
        # one-shot migration): one decision (plan_design_mode), so that what the report says is what the next start runs
        older_kit = read_kit_settings(source / KIT_USER_SETTINGS) if KIT_USER_SETTINGS in files else ("missing", None)
        if KIT_USER_SETTINGS in files:
            files.remove(KIT_USER_SETTINGS)

        def layer_text(path: Path) -> str | None:
            return path.read_text(encoding="utf-8", errors="replace") if path.is_file() and not is_link(path) else None

        workbench = workbench_entries(tools, {"target": layer_text(target_file), "incoming": layer_text(incoming_file)})
        mode_plan = plan_design_mode(read_kit_settings(data / KIT_USER_SETTINGS), older_kit, workbench["target"],
                                     workbench["incoming"])
        keep = {WORKBENCH_ENTRY} if mode_plan["keep_entry"] else set()
        if incoming_file.is_file() and not is_link(incoming_file) and (incoming_profile in files or
                                                                         incoming_profile != profile):
            # an older layer copied whole would bring its design-mode entry this folder decided against
            forced = bool(keep) and workbench["incoming"]["present"] and tools is not None
            plain = not forced and incoming_profile == profile and (
                not (target_file.exists() or is_link(target_file)) or same_content(incoming_file, target_file)
                or incoming_profile in source_shipped and file_sha256(incoming_file) == source_shipped[incoming_profile]
                or target_file.is_file() and not is_link(target_file) and is_default(profile, target_file,
                                                                                     incoming_file))
            target_there = target_file.exists() or is_link(target_file)
            placed_whole = plain and (not target_there or not same_content(incoming_file, target_file) and not (
                incoming_profile in source_shipped and file_sha256(incoming_file) == source_shipped[incoming_profile]))
            if placed_whole and tools is not None:  # copied or replaced whole below: what an undo needs to know
                try:
                    whole = whole_layer_plan(tools, target_file.read_text(encoding="utf-8", errors="replace")
                                             if target_there else None,
                                             incoming_file.read_text(encoding="utf-8", errors="replace"))
                except (OSError, ImportHelperError) as exc:
                    report["providers"] = {"profile": profile, "status": "helper-failed", "error": str(exc)}
                else:
                    if whole is not None:
                        layer = "replaced" if target_there else "copied"
                        report["settings"] = {"profile": profile, "from": incoming_profile, "how": "file",
                                              "layer": layer, "saved": None} | whole["settings"]
                        report["providers"] = {"profile": profile, "status": "merged", "saved": None,
                                               "layer": layer, "routes": whole["routes"]}
                        report["default_model"] = whole["default_model"]
            if not plain:
                skip = web_only_rows(bundle.root) if incoming_profile != profile else set()
                incoming_text = incoming_file.read_text(encoding="utf-8", errors="replace")
                target_text = target_file.read_text(encoding="utf-8", errors="replace") \
                    if target_file.is_file() and not is_link(target_file) else None
                merged, how = None, "yaml"
                if tools is not None:
                    try:
                        merged = merge_profile_layers(tools, target_text, incoming_text, skip, keep)
                    except ImportHelperError as exc:
                        report["providers"] = {"profile": profile, "status": "helper-failed", "error": str(exc)}
                if merged is None and incoming_profile != profile:  # the entry-level reading of OS Optics 1.0
                    how = "entries"
                    mapped = map_web_to_desktop(incoming_text, target_text, skip, keep)
                    merged = {"unreadable": True} if mapped.get("unreadable") else {
                        "text": mapped["text"], "conflict_text": mapped["conflict_text"],
                        "settings": {"added": mapped["added"], "merged": [], "identical": mapped["identical"],
                                     "conflicts": mapped["conflicts"], "skipped": mapped["skipped"]},
                        "routes": None, "default_model": None}
                if merged is None:  # no helper: the file stays a whole-file conflict below
                    missing = import_tools_missing(bundle) if tools is None else []
                    report["providers"] = report["providers"] or {
                        "profile": profile, "status": "helper-missing" if missing and "node" not in missing
                        else "not-merged"} | ({"missing": missing} if missing else {})
                elif merged.get("unreadable"):
                    report["providers"] = {"profile": profile, "status": "unreadable", "error": merged.get("error")}
                    report["desktop_profile"] = {"unreadable": True, "profile": profile, "from": incoming_profile}
                else:
                    if incoming_profile == profile:  # merged here; a web layer mapped into the desktop's stays a file
                        files.remove(incoming_profile)
                    saved = f"c/{profile}" if merged.get("conflict_text") else None
                    if merged.get("text") is not None:
                        written[profile] = merged["text"].encode("utf-8")
                        plan.append(("write", profile))
                    elif not merged["settings"]["conflicts"]:
                        report["identical"] += 1
                    if saved:
                        dest = conflicts / profile
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(merged["conflict_text"], encoding="utf-8")
                    settings = merged["settings"]
                    report["settings"] = {"profile": profile, "from": incoming_profile, "how": how,
                                          "saved": saved} | settings | {"added_sha256": merged.get("added_sha256")
                                                                        or {}}
                    report["desktop_profile"] = {"profile": profile, "added": settings["added"] + settings["merged"],
                                                 "identical": settings["identical"],
                                                 "conflicts": settings["conflicts"], "skipped": settings["skipped"]}
                    if merged.get("routes") is not None:
                        report["providers"] = {"profile": profile, "status": "merged", "saved": saved,
                                               "routes": merged["routes"]}
                        report["default_model"] = merged["default_model"]
                    else:  # a bundle with its runtime but without the helper or `yaml`: a packaging defect
                        missing = import_tools_missing(bundle) if tools is None else []
                        status = "helper-missing" if missing and "node" not in missing else "entry-level"
                        report["providers"] = {"profile": profile, "status": status, "saved": saved} | (
                            {"missing": missing} if missing else {})
        kit_target, kit_incoming, kit_saved = data / KIT_USER_SETTINGS, source / KIT_USER_SETTINGS, None
        if mode_plan["doc"] is not None:
            if mode_plan["copy_older"]:
                plan.append(("copy", KIT_USER_SETTINGS))
            else:
                written[KIT_USER_SETTINGS] = (json.dumps(mode_plan["doc"], indent=1, ensure_ascii=False)
                                              + "\n").encode("utf-8")
                plan.append(("write" if kit_target.exists() or is_link(kit_target) else "create", KIT_USER_SETTINGS))
        if older_kit[0] != "missing":
            if mode_plan["save_older"]:  # what was not taken of the older file: kept whole in c/, never dropped
                if any(same_content(kit_incoming, old / KIT_USER_SETTINGS) for old in earlier
                       if (old / KIT_USER_SETTINGS).is_file()):
                    report["already_kept_conflicts"].append(KIT_USER_SETTINGS)
                else:
                    copy_any(kit_incoming, conflicts / KIT_USER_SETTINGS)
                    report["conflicts"].append(KIT_USER_SETTINGS)
                    kit_saved = f"c/{KIT_USER_SETTINGS}"
            elif mode_plan["doc"] is None:
                report["identical"] += 1
        report["design_mode"] = {key: mode_plan[key] for key in ("before", "older", "after", "result", "own")} | {
            "file": {"path": KIT_USER_SETTINGS, "saved": kit_saved} | mode_plan["file"]}
        for rel in files:
            incoming, target = source / rel, data / rel
            if is_managed(rel):
                continue
            if not (target.exists() or is_link(target)):
                plan.append(("copy", rel))
            elif target.is_file() and same_content(incoming, target):
                report["identical"] += 1
            elif rel.startswith(f"{SESSIONS_REL}/") and SESSION_LOG.match(Path(rel).name) \
                    and continues(target, incoming):
                report["identical"] += 1  # the same conversation carried on here (or followed a renamed environment)
            elif rel in source_shipped and file_sha256(incoming) == source_shipped[rel] or rel.startswith("workspace/") \
                    and known_starter_file(rel[len("workspace/"):], incoming, source_record):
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
            if action in ("write", "create"):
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
            if put(staging / rel, rel, replace=action in ("replace", "write")):
                report["replaced_defaults" if action == "replace" else "copied"].append(rel)
                if rel in SECRET_FILES:
                    with contextlib.suppress(OSError):
                        os.chmod(data / rel, 0o600)
        if tree_action:
            report["tree"] = "imported"
            aside = None
            if tree_target.exists() or is_link(tree_target):  # a fresh store (or only its runtime folder)
                place = aside_place(replaced / TREE_STORE_REL)
                journal({"tree_aside": {"path": TREE_STORE_REL, "aside": place.relative_to(folder).as_posix()}})
                try:
                    aside = move_aside(tree_target, replaced / TREE_STORE_REL, place)
                except OSError as exc:
                    keep_as_conflict(staging / TREE_STORE_REL, TREE_STORE_REL, exc)
                    report["tree"] = "not_moved"
            if report["tree"] == "imported":
                make_parents(tree_target)
                staged_tree = staging / TREE_STORE_REL
                tree_dirs = [TREE_STORE_REL] + sorted(
                    f"{TREE_STORE_REL}/{Path(d).relative_to(staged_tree).as_posix()}"
                    for d, _, _ in os.walk(staged_tree) if Path(d) != staged_tree)
                tree_entries = [file_entry(f"{TREE_STORE_REL}/{rel}", staged_tree / rel, None)
                                for rel, _ in incoming_tree]
                for rel_dir in tree_dirs:
                    journal({"dir": rel_dir})
                for entry in tree_entries:
                    journal({"file": entry})
                try:
                    os.rename(staged_tree, tree_target)
                except OSError:
                    if aside is not None:
                        os.rename(aside, tree_target)
                    raise
                report["created_dirs"] += tree_dirs
                if aside is not None:
                    report["tree_aside"] = {"path": TREE_STORE_REL, "aside": aside.relative_to(folder).as_posix()}
                for entry in tree_entries:
                    placed(entry)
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
        # the older workspace's Live history: each design of its channels whole (lock files are runtime), added to
        # this workspace's channel beside its own designs; one of the same name with other runs stays as it is here
        # and the older one is kept in c/ (live_sources). The records are copied as they are (they are evidence: the
        # runs they name stay where they ran).
        live = {"this_folder": "kept" if report["tree_runtime_kept"] else
                "aside" if report["tree_runtime_aside"] else None, "added": [], "identical": [], "conflicts": [],
                "conflicts_kept": [], "duplicates": [], "channels": [], "not_carried": []}
        placed_live: dict[str, str] = {}  # design name -> where the copy this import added came from
        for channel in live_channels:
            item = {"channel": channel["channel"], "folder": channel["folder"], "designs": channel["designs"]}
            if channel["rel"] is not None:
                live["channels"].append(item | {"workspace_folder": channel["rel"]})
            elif channel["designs"]:  # another folder's history: it stays in the older folder, named here
                live["not_carried"].append(item | {"reason": "other-folder" if channel["folder"] else
                                                   "unknown-folder"})
            if channel["streams"]:  # the per-Project streams of Kits before OS Optics 1.0: not a design case
                live["not_carried"].append(item | {"designs": [], "reason": "earlier-layout"})
        for design, kept_rel in newest_live_first(live_sources):
            rel = f"{TREE_STORE_REL}/live/designs/{design.name}"
            wanted = [(r, d) for r, d in tree_listing(design) if not r.endswith(".lock") and not d.startswith("link:")]
            if not wanted:
                continue
            dest = data / rel
            if dest.exists() or is_link(dest):
                here = [(r, d) for r, d in tree_listing(dest) if not r.endswith(".lock")] if dest.is_dir() else None
                if here == wanted:
                    if design.name not in placed_live:
                        live["identical"].append(design.name)
                    continue
                for item, _ in wanted:
                    copy_any(design / item, conflicts / kept_rel / item)
                if design.name in placed_live:  # two folders of the older workspace used one name: not this one's
                    live["duplicates"].append({"name": design.name, "kept": f"c/{kept_rel}",
                                               "added_from": placed_live[design.name]})
                else:
                    live["conflicts"].append(design.name)
                    live["conflicts_kept"].append(f"c/{kept_rel}")
                continue
            staged = staging / rel
            for item, _ in wanted:
                copy_any(design / item, staged / item)
            if [(r, d) for r, d in tree_listing(staged)] != wanted:
                raise OSError(f"the staged copy of {rel} differs from the source")
            make_parents(dest)
            design_dirs = [rel] + sorted(f"{rel}/{Path(d).relative_to(staged).as_posix()}"
                                         for d, _, _ in os.walk(staged) if Path(d) != staged)
            design_entries = [file_entry(f"{rel}/{item}", staged / item, None) for item, _ in wanted]
            for rel_dir in design_dirs:
                journal({"dir": rel_dir})
            for entry in design_entries:
                journal({"file": entry})
            os.rename(staged, dest)
            report["created_dirs"] += design_dirs
            for entry in design_entries:
                placed(entry)
            live["added"].append(design.name)
            placed_live[design.name] = kept_rel
            report["copied"] += [f"{rel}/{item}" for item, _ in wanted]
        report["live"] = live
        incoming_stores = read_json(source / TREE_STORES_RECORD)
        if incoming_stores or report["tree"] == "imported":
            stores = merge_tree_stores(read_json(data / TREE_STORES_RECORD), incoming_stores, tree_moves,
                                       data / "workspace", report["tree"] == "imported")
            if stores != read_json(data / TREE_STORES_RECORD):
                staged = staging / TREE_STORES_RECORD
                write_private(staged, stores)
                put(staged, TREE_STORES_RECORD, replace=True)
        for rel in SECRET_FILES:  # owner-only, whatever mode the older copy had
            if (data / rel).is_file() and not is_link(data / rel):
                with contextlib.suppress(OSError):
                    os.chmod(data / rel, 0o600)
        summarize_import(report, stored, source, data)
        remove_any(staging)
        save("complete", finished_at=time_stamp())
    except LaunchError as exc:  # stopped before anything was copied
        with contextlib.suppress(Exception):
            save("failed", error=f"{exc.code}: {exc}")
        raise
    except BaseException as exc:  # an error, or a stop signal (SystemExit) or Ctrl+C: undo what was placed
        for handle in journal_handle:
            with contextlib.suppress(OSError):
                handle.close()
        journal_handle.clear()
        undone = None
        with contextlib.suppress(Exception):
            undone = undo_import_files(data, folder, journal_changes(folder), journal=True)
        stopped = not isinstance(exc, Exception)
        with contextlib.suppress(Exception):
            save("failed", error=f"{type(exc).__name__}: {exc}", undone=undone, interrupted=stopped)
        if stopped:
            raise
        raise LaunchError("IMPORT_FAILED", f"the import from {source} stopped: {type(exc).__name__}: {exc}",
                          message("import.report", report=report_file)) from exc
    finally:
        for handle in journal_handle:
            with contextlib.suppress(OSError):
                handle.close()
    report["report"] = str(report_file)
    return report


def summarize_import(report: dict, stored: list[dict], source: Path, data: Path) -> None:
    """The parts of the report the in-app result shows (C3): the older folder's conversations (``sessions``, those of
    the ``conversation_folders`` marked ``chosen``) and the other ones it brought (``sessions_elsewhere``, ``listed``:
    a workspace here names it), from ``stored`` (stored_sessions), the model routes' keys by identity, the private
    skills and the attachments."""
    listed = report.get("workspace_list") or {}
    roots = listed.get("older_roots") or [os.path.realpath(source)]
    places = {_path_key(p) for p in [*(m[0] for m in listed.get("moves") or []), *(listed.get("missing_places") or [])]}
    chosen = _unique([p for f in report["conversation_folders"] for p in (os.path.abspath(f), os.path.realpath(f))])
    here = listed_session_ids(data) or set()
    for item in stored:
        if item["problem"] or not (data / item["log"]).is_file():
            continue
        if item["origin"] in ("subagent", "side"):  # part of the conversation that started it, never continued itself
            continue
        cwd, session = item["cwd"], {key: item[key] for key in SESSION_FIELDS}
        if cwd and (in_older_folder(cwd, roots) or _path_key(cwd) in places):
            report["sessions"].append(session)
        elif cwd and in_older_folder(cwd, chosen):
            report["sessions"].append(session | {"chosen": True})
        else:
            report["sessions_elsewhere"].append(session | {"listed": item["id"] in here})
    credentials = report.get("credentials") or {"path": SECRET_FILES[0]}
    secret = data / SECRET_FILES[0]
    names = credential_names(secret.read_text(encoding="utf-8", errors="replace")) \
        if secret.is_file() and not is_link(secret) else credential_names(None)
    routes = (report.get("providers") or {}).get("routes")
    if routes is not None:
        credentials["routes"] = route_key_status(routes, names, [data / "dsh" / ".env", data / "workspace" / ".env"],
                                                 dict(os.environ))
    report["credentials"] = credentials
    copied = report["copied"] + report["replaced_defaults"]

    def skills(paths: list[str]) -> list[str]:
        return sorted({"/".join(p.split("/")[:3]) for p in paths
                       if p.startswith(tuple(f"{d}/" for d in USER_SKILL_DIRS)) and p.count("/") >= 3})

    report["skills"] = {"added": skills(copied), "conflicts": skills(report["conflicts"]),
                        "retired": report["retired_official_skills"]}
    report["attachments"] = {"added": sum(p.startswith("dsh/attachments/") for p in copied),
                             "conflicts": sum(p.startswith("dsh/attachments/") for p in report["conflicts"])}


def journal_changes(folder: Path) -> dict:
    """What an import recorded in its journal (IMPORT_JOURNAL) before each change it made to the data folder, in the
    form undo_import_files reads: {"files", "created_dirs", "tree_aside"}. A torn last line (the import was killed
    while writing it) is left out: its change was never made."""
    changes: dict = {"files": [], "created_dirs": [], "tree_aside": None}
    try:
        lines = (folder / IMPORT_JOURNAL).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return changes
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("file"), dict) and isinstance(entry["file"].get("path"), str):
            changes["files"].append(entry["file"])
        elif isinstance(entry.get("dir"), str):
            changes["created_dirs"].append(entry["dir"])
        elif isinstance(entry.get("tree_aside"), dict):
            changes["tree_aside"] = entry["tree_aside"]
    return changes


#: Where an import adds the designs of the older workspace's Live history (one folder per design).
LIVE_DESIGNS_REL = f"{TREE_STORE_REL}/live/designs"


def changed_live_designs(data: Path, files: list[dict]) -> list[str]:
    """The Live designs an import added (``files`` under LIVE_DESIGNS_REL/<name>/) that were worked on since: a file
    in one differs from what the import placed, or one was added (a new attempt). An undo keeps such a design whole
    (the Kit lists a design by its case.json, so a design without the files the import brought would drop out of Live
    with the user's later work in it); one only taken from is undone as usual. Lock files are the Kit's runtime."""
    recorded: dict[str, dict[str, str | None]] = {}
    for entry in files:
        rel = entry.get("path")
        if not isinstance(rel, str) or entry.get("aside") or not rel.startswith(f"{LIVE_DESIGNS_REL}/"):
            continue
        name, _, inside = rel[len(LIVE_DESIGNS_REL) + 1:].partition("/")
        if inside:
            recorded.setdefault(f"{LIVE_DESIGNS_REL}/{name}", {})[inside] = entry.get("sha256")
    changed = []
    for design, placed_files in recorded.items():
        root = data / design
        if is_link(root) or not root.is_dir():
            continue
        if any(not rel.endswith(".lock") and placed_files.get(rel, "") != digest for rel, digest in tree_listing(root)):
            changed.append(design)
    return changed


def undo_import_files(data: Path, folder: Path, report: dict, journal: bool = False) -> dict:
    """Undo what an import placed (its report's ``files``, ``created_dirs`` and ``tree_aside``), newest first: a file
    still as the import left it (same sha256) is removed and the copy it replaced (r/) put back; a file changed since is
    left as it is and listed (``kept_changed``, with where the replaced copy is); folders the import created are
    removed when empty; a design tree the import set aside comes back when the imported one is gone. A replaced copy
    that is no longer in r/ was put back by an earlier undo that was stopped (the undo is resumable). ``journal``: the
    entries come from the import's journal (journal_changes), recorded before each change, so an entry may name a
    change that never happened: a file that is not the imported one and has no copy in r/ is then this folder's own
    and is left alone. Returns {"removed", "restored", "kept_changed", "tree"}."""
    result: dict = {"removed": [], "restored": [], "kept_changed": [], "tree": None}
    kept_designs = [] if journal else changed_live_designs(data, report.get("files") or [])
    for entry in reversed(report.get("files") or []):
        rel, aside = entry["path"], entry.get("aside")
        if any(rel.startswith(f"{design}/") for design in kept_designs):
            continue  # a Live design worked on since: it stays whole (below)
        target = data / rel
        there = target.exists() or is_link(target)
        current = file_sha256(target) if there and target.is_file() and not is_link(target) else None
        earlier = folder / aside if aside else None
        earlier_there = earlier is not None and (earlier.exists() or is_link(earlier))
        if there and current != entry.get("sha256"):
            if journal and not earlier_there:
                continue  # never placed: this folder's own file (or one whose move aside never happened)
            if not journal and aside and not earlier_there:
                result["restored"].append(rel)  # put back by an earlier, stopped undo
                continue
            result["kept_changed"].append({"path": rel, "aside": aside})
            continue
        if there:
            remove_file(target)
        if earlier_there:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(earlier, target)
            result["restored"].append(rel)
        elif there:
            result["removed"].append(rel)
    result["kept_changed"] += [{"path": design, "aside": None} for design in kept_designs]
    tree_aside = report.get("tree_aside")
    tree = data / TREE_STORE_REL

    def remove_created_dirs() -> None:
        for rel in reversed(report.get("created_dirs") or []):
            with contextlib.suppress(OSError):
                os.rmdir(data / rel)

    # first the folders the import made inside this workspace's runtime folders (its Live designs, added to this
    # workspace's own channel), which go back with this workspace's store below; then the rest
    remove_created_dirs()
    if tree_aside and (folder / tree_aside["aside"]).is_dir():  # (a journal may name a move never made)
        set_aside = folder / tree_aside["aside"]
        for name in TREE_STORE_RUNTIME:  # this workspace's runtime folders go back with its own store
            here = tree / name
            if not (here.exists() or is_link(here)):
                continue
            with contextlib.suppress(OSError):
                if not (set_aside / name).exists():
                    os.rename(here, set_aside / name)
                elif name == "run":  # a Viewer descriptor of the imported tree: runtime only
                    remove_any(here)
    remove_created_dirs()
    if tree_aside:
        set_aside = folder / tree_aside["aside"]
        if (set_aside.exists() or is_link(set_aside)) and not (tree.exists() or is_link(tree)):
            os.rename(set_aside, tree)
            result["tree"] = "restored"
        elif set_aside.exists() or is_link(set_aside):
            result["tree"] = "kept_aside"
    return result


#: Where an undo keeps a settings layer as it was before undo_profile_settings edited it (oso/i/<n>/u/<path>).
UNDO_SAVED = "u"
#: What undo_profile_settings did, written before it replaces the layer, so a stopped undo's rerun can say so.
UNDO_OUTCOME = f"{UNDO_SAVED}/settings-undo.json"
UNDO_DEFAULT_MODEL_UNUSABLE = "IMPORT_UNDO_DEFAULT_MODEL_UNUSABLE"


def undo_profile_settings(bundle: Bundle, folder: Path, report: dict, result: dict) -> dict | None:
    """The settings part of an undo, when the settings layer the import merged into changed since (it is then in
    ``result["kept_changed"]`` of undo_import_files and stays, with the user's changes): read and edited with the
    runtime's YAML parser (the import helper), it loses what the import added and nobody changed since - the routes
    (``providers.routes`` added, same value_digest) and the entries (``settings.added_sha256``). The default model for
    new chats then is checked: when it names a route or a key the import brought (an added route, an API-key
    reference or record in ``credentials.added_refs``/``added_records``) and cannot be used after the undo (its route
    is gone, does not offer the model, or its key no longer resolves: route_key_status), it goes back to this
    folder's own from before the import (``default_model.before``; none then: the entry is taken out, the app's own
    default applies) when that one can be used, else it stays and the outcome says so (UNDO_DEFAULT_MODEL_UNUSABLE).
    The layer as it was is kept in oso/i/<n>/u/ first. Resumable: a second run finds nothing left to do.

    Returns None when the layer was not changed since the import (the file undo restored it whole), else {"profile",
    "status" (edited; restored: edited back to exactly what it was before the import, then no longer kept_changed,
    undo_import; unchanged, helper-missing, unreadable, failed), "routes_removed", "routes_kept" (added routes
    changed since: kept), "entries_removed", "saved" (the copy in u/, None), "default_model": None or {"state"
    (restored, cleared, unusable), "from", "to", "error"}}."""
    settings, providers = report.get("settings") or {}, report.get("providers") or {}
    profile = settings.get("profile") or providers.get("profile")
    if not profile or not any(item.get("path") == profile for item in result.get("kept_changed") or []):
        return None
    out: dict = {"profile": profile, "status": "unchanged", "routes_removed": [], "routes_kept": [],
                 "entries_removed": [], "saved": None, "default_model": None}
    data = bundle.data
    path = data / profile
    tools = import_tools(bundle)
    if tools is None:
        out["status"] = "helper-missing"
        return out
    if not path.is_file() or is_link(path):
        return out
    try:
        text = path.read_text(encoding="utf-8")
        parsed = run_import_helper(tools, {"op": "parse-profiles", "texts": {"layer": text}}).get("layer")
        if not (isinstance(parsed, dict) and parsed.get("ok") and isinstance(parsed.get("entries"), list)):
            out["status"] = "unreadable"
            return out
        entries: dict[str, object] = {}
        for entry in parsed["entries"]:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"] not in entries:
                entries[entry["id"]] = entry.get("value")
        added_entries = settings.get("added_sha256") or {}
        added_routes = {r["id"]: r.get("sha256") for r in providers.get("routes") or []
                        if isinstance(r, dict) and r.get("result") == "added" and isinstance(r.get("id"), str)}
        for entry_id, digest in added_entries.items():
            if entry_id != DEFAULT_MODEL_ENTRY and entry_id in entries and digest == value_digest(entries[entry_id]):
                out["entries_removed"].append(entry_id)
        # an added Models entry nobody changed goes whole, with every route in it (the helper takes out the entry)
        entry_gone = LLM_ENTRY in out["entries_removed"]
        routes_now = entry_providers(entries.get(LLM_ENTRY))
        for route, digest in added_routes.items():
            if route in routes_now:
                same = entry_gone or digest is not None and digest == value_digest(routes_now[route])
                out["routes_removed" if same else "routes_kept"].append(route)
        routes_after = {} if entry_gone else {k: v for k, v in routes_now.items() if k not in out["routes_removed"]}
        secret = data / SECRET_FILES[0]
        names = credential_names(secret.read_text(encoding="utf-8", errors="replace")
                                 if secret.is_file() and not is_link(secret) else None) or {"refs": set(),
                                                                                            "records": set()}
        brought = report.get("credentials") or {}
        keys_brought = set(brought.get("added_refs") or [])
        records_brought = set(brought.get("added_records") or [])

        def key_env(choice: dict) -> str | None:
            env = routes_after.get(choice["provider"], {}).get("apiKeyEnv") \
                if isinstance(routes_after.get(choice["provider"]), dict) else None
            return env if isinstance(env, str) and env else None

        def usable(choice: dict) -> bool:
            if not route_offers(routes_after, choice):
                return False
            [found] = route_key_status([{"id": choice["provider"], "result": "", "api_key_env": key_env(choice)}],
                                       names, [data / "dsh" / ".env", data / "workspace" / ".env"], dict(os.environ))
            return found["resolves"] is not False

        current = model_choice(entries.get(DEFAULT_MODEL_ENTRY))
        old_env = entry_providers(entries.get(LLM_ENTRY)).get(current["provider"]) if current else None
        old_env = old_env.get("apiKeyEnv") if isinstance(old_env, dict) else None
        implicated = current is not None and (current["provider"] in added_routes or old_env in keys_brought
                                              or ROUTE_RECORD.format(route=current["provider"]) in records_brought)
        edit: dict = {}
        if implicated and not usable(current):
            model = report.get("default_model") or {}
            if "before" in model:
                before = model["before"]
            else:  # a report of an earlier version: kept is this folder's own unless the import added the entry
                before = None if DEFAULT_MODEL_ENTRY in (settings.get("added") or []) else model.get("kept")
            if before is None:
                edit["default_model"] = None
                out["default_model"] = {"state": "cleared", "from": current, "to": None, "error": None}
            elif usable(before):
                edit["default_model"] = before
                out["default_model"] = {"state": "restored", "from": current, "to": before, "error": None}
            else:
                out["default_model"] = {"state": "unusable", "from": current, "to": None, "error": {
                    "code": UNDO_DEFAULT_MODEL_UNUSABLE, "params": {"route": current["provider"],
                                                                    "model": current["model"]}}}
        if not (out["entries_removed"] or out["routes_removed"] or edit):
            done = read_json(folder / UNDO_OUTCOME)  # an earlier run of this undo edited the layer and was stopped
            return done if done.get("status") == "edited" and done.get("profile") == profile else out
        answer = run_import_helper(tools, {"op": "edit-profile", "target": text,
                                           "remove_entries": out["entries_removed"],
                                           "remove_routes": [] if entry_gone else out["routes_removed"],
                                           "route_entry": LLM_ENTRY,
                                           "default_entry": DEFAULT_MODEL_ENTRY} | edit)
        new_text = answer.get("text")
        if not isinstance(new_text, str):
            raise ImportHelperError("the import helper returned no settings layer")
        saved = move_aside_copy(path, folder / UNDO_SAVED / profile)
        out["saved"] = saved.relative_to(folder).as_posix()
        write_private(folder / UNDO_OUTCOME, out | {"status": "edited"})  # what a resumed undo then reports
        tmp = path.with_name(f".{path.name}.oso-undo")
        tmp.write_bytes(new_text.encode("utf-8"))
        with contextlib.suppress(OSError):
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
        out["status"] = "edited"
    except (OSError, ValueError, ImportHelperError) as exc:  # the layer stays as the user left it
        out.update(status="failed", error=f"{type(exc).__name__}: {exc}")
    return out


def move_aside_copy(path: Path, dest: Path) -> Path:
    """A copy of the file ``path`` at ``dest`` (or ``dest.2``... when taken, aside_place); returns where."""
    place = aside_place(dest)
    place.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, place)
    return place


def undo_outcome(result: dict) -> dict:
    """The fields of a rollback's status.json (C3) beside its counts: ``settings_undo`` (undo_profile_settings),
    ``default_model_restored`` ({"from", "to"}: the default model for new chats went back to this folder's own from
    before the import, ``to`` None: it had none, the app's own default applies) and ``default_model_error`` ({"code":
    UNDO_DEFAULT_MODEL_UNUSABLE, "params": {"route", "model"}}: it names what the undo took out and stays)."""
    settings = result.get("settings")
    model = (settings or {}).get("default_model") or {}
    restored = {"from": model["from"], "to": model["to"]} if model.get("state") in ("restored", "cleared") else None
    return {"settings_undo": settings, "default_model_restored": restored, "default_model_error": model.get("error")}


def tell_undo(result: dict, file=None) -> None:
    """The settings part of an undo for people (undo_profile_settings), one line each."""
    settings = result.get("settings") or {}
    if settings.get("routes_removed"):
        say("import.rollback_routes", file=file, ids=", ".join(settings["routes_removed"]))
    model = settings.get("default_model") or {}
    if model.get("state") == "restored":
        say("import.rollback_default_model", file=file, older=_choice(model["from"]), kept=_choice(model["to"]))
    elif model.get("state") == "cleared":
        say("import.rollback_default_model_cleared", file=file, older=_choice(model["from"]))
    elif model.get("state") == "unusable":
        say("import.rollback_default_model_unusable", file=file, older=_choice(model["from"]))


def latest_import(data: Path) -> Path | None:
    """The folder (oso/i/<n>) of the newest import that completed and was not undone."""
    imports = data / IMPORTS_DIR
    numbered = sorted((p for p in imports.iterdir() if p.name.isdigit() and p.is_dir()), key=lambda p: int(p.name),
                      reverse=True) if imports.is_dir() else []
    for folder in numbered:
        if read_json(folder / "report.json").get("status") == "complete":
            return folder
    return None


def rollback_check(bundle: Bundle, import_id: str) -> tuple[Path, Path, dict]:
    """(folder, report file, report) of the import ``import_id`` (oso/i/<n>) when it can be undone: it completed and
    is the latest one that did (latest_import). LaunchError IMPORT_ROLLBACK_UNAVAILABLE (no such completed import) or
    IMPORT_ROLLBACK_NOT_LATEST."""
    data = bundle.data
    folder = data / IMPORTS_DIR / str(import_id)
    report_file = folder / "report.json"
    report = read_json(report_file)
    if not str(import_id).isdigit() or not folder.is_dir() or report.get("status") != "complete":
        raise LaunchError("IMPORT_ROLLBACK_UNAVAILABLE", f"there is no completed import {import_id} in {data} to undo",
                          values={"import_id": str(import_id)})
    latest = latest_import(data)
    if latest is None or latest.name != folder.name:
        raise LaunchError("IMPORT_ROLLBACK_NOT_LATEST", f"only the latest import ({latest.name if latest else '-'}) "
                          f"can be undone, not {import_id}",
                          values={"import_id": str(import_id), "latest": latest.name if latest else ""})
    return folder, report_file, report


def undo_import(bundle: Bundle, folder: Path, report: dict) -> dict:
    """undo_import_files, then the settings that changed since the import (undo_profile_settings, ``settings``)."""
    result = undo_import_files(bundle.data, folder, report)
    try:
        result["settings"] = undo_profile_settings(bundle, folder, report, result)
    except Exception as exc:  # noqa: BLE001 - the files are undone; the settings layer stays as the user left it
        result["settings"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}", "default_model": None}
    settings = result["settings"] or {}
    for item in list(result["kept_changed"]):  # a layer the settings undo brought back to what it was: restored
        before = folder / item["aside"] if item.get("aside") else None
        # (also when an earlier run of this undo made the edit and was stopped before it could say so: the rerun
        # finds nothing left to do, settings status "unchanged")
        if item["path"] == settings.get("profile") and settings.get("status") in ("edited", "unchanged") \
                and before is not None and before.is_file() and same_content(before, bundle.data / item["path"]):
            result["kept_changed"].remove(item)
            result["restored"].append(item["path"])
            settings["status"] = "restored"
    return result


def rollback_import(bundle: Bundle, import_id: str) -> dict:
    """Undo the import ``import_id`` (rollback_check) with undo_import; its report is marked rolled back."""
    folder, report_file, report = rollback_check(bundle, import_id)
    result = undo_import(bundle, folder, report)
    report.update(status="rolled-back", rolled_back_at=time_stamp(), rollback=result)
    write_private(report_file, report)
    return result | {"report": str(report_file)}


def _listed(paths: list[str], limit: int = 10) -> str:
    return ", ".join(paths[:limit] + (["..."] if len(paths) > limit else []))


def _choice(value: dict | None) -> str:
    return f"{value['provider']}/{value['model']}" if value else "-"


def import_summary(bundle: Bundle, report: dict, source_data: Path, file=None) -> None:
    """The summary of an import for people, one line each (stdout; the desktop supervisor's on stderr)."""
    def tell(key: str, **values) -> None:
        say(key, file=file, **values)

    imported = len(report["copied"]) + len(report["replaced_defaults"])
    present = report["identical"] + len(report["already_kept_conflicts"])
    if imported:
        tell("import.done", product=PRODUCT, copied=imported, source=source_data, data=bundle.data, present=present)
    elif not report["conflicts"] and report["tree"] != "conflict":
        tell("import.nothing", product=PRODUCT, source=source_data, data=bundle.data, present=present)
    if report["conflicts"]:
        tell("import.conflicts", count=len(report["conflicts"]), folder=report["conflicts_folder"],
             paths=_listed(report["conflicts"]))
    if report["tree"] == "conflict":
        tell("import.tree", folder=Path(report["conflicts_folder"]) / Path(TREE_STORE_REL))
    if report["tree"] == "unclean":
        tell("import.tree_unclean", paths=_listed(report["tree_unclean"]))
    for item in report["tree_runtime_aside"]:
        tell("import.tree_runtime_aside", path=item["path"], workspace=bundle.data / TREE_STORE_REL)
    live = report.get("live") or {}
    if live.get("added"):
        tell("import.live", count=len(live["added"]), names=_listed(live["added"]))
    if live.get("conflicts"):
        kept = live.get("conflicts_kept") or []
        tell("import.live_conflicts", names=_listed(live["conflicts"]),
             folder=Path(report["conflicts_folder"]).parent / kept[0] if len(kept) == 1 else
             Path(report["conflicts_folder"]))
    others = [item for item in live.get("not_carried") or [] if item.get("designs")]
    if others:
        names = [name for item in others for name in item["designs"]]
        tell("import.live_not_carried", count=len(names), names=_listed(names),
             folder=source_data / Path(others[0]["channel"]).parent)
    if live.get("duplicates"):
        kept = [item["kept"] for item in live["duplicates"]]
        tell("import.live_duplicates", names=_listed(sorted({item["name"] for item in live["duplicates"]})),
             folder=Path(report["conflicts_folder"]).parent / kept[0] if len(kept) == 1 else
             Path(report["conflicts_folder"]))
    earlier = [item for item in live.get("not_carried") or [] if item.get("reason") == "earlier-layout"]
    if earlier:
        tell("import.live_earlier_layout", count=len(earlier), folder=source_data / Path(earlier[0]["channel"]).parent)
    if report["unclean_databases"]:
        tell("import.unclean", count=len(report["unclean_databases"]), paths=_listed(report["unclean_databases"]))
    if report["not_moved"]:
        paths = [item["path"] for item in report["not_moved"]]
        tell("import.not_moved", count=len(paths), folder=report["conflicts_folder"], paths=_listed(paths))
    if report["old_defaults_kept"]:
        tell("import.old_defaults", paths=_listed(report["old_defaults_kept"]))
    if report["web_plugins_not_imported"]:
        tell("import.web_plugins", names=", ".join(report["web_plugins_not_imported"]))
    if report["retired_official_skills"]:
        tell("import.retired", names=", ".join(report["retired_official_skills"]))
    listed = report.get("workspace_list") or {}
    if listed.get("status") == "unknown_format":
        tell("import.workspaces_unknown", path=bundle.data / WORKSPACE_STORAGE)
    elif listed.get("rewritten"):
        tell("import.workspaces", merged=len(listed.get("merged") or []),
             old=", ".join(_unique(item["from"] for item in listed["rewritten"])))
    older = listed.get("older_records") or []
    title = older[0]["title"] if older else listed.get("older_workspace")
    sessions = report.get("sessions") or []
    found = sum(not s.get("chosen") for s in sessions)
    if found:  # the conversations the plugin continues here (or offers to, without carry_conversations)
        tell("import.sessions_no_list" if title is None else "import.sessions_moved"
             if report.get("carry_conversations", True) else "import.sessions_listed", count=found, title=title)
    elif listed.get("older_sessions"):
        tell("import.sessions_listed_only", count=listed["older_sessions"], title=title)
    if len(sessions) > found:
        tell("import.sessions_chosen", count=len(sessions) - found, folders=_listed(report["conversation_folders"]))
    left_out = report.get("sessions_left_out") or []
    for key, items in (("import.sessions_left_out", [s for s in left_out if s["saved"]]),
                       ("import.sessions_left_out_unread", [s for s in left_out if not s["saved"]])):
        if items:
            tell(key, count=len(items), names=_listed([s["title"] or s["id"] for s in items]),
                 folder=Path(report["conflicts_folder"]) / Path(SESSIONS_REL))
    unlisted = [s for s in report.get("sessions_elsewhere") or [] if not s["listed"]]
    if unlisted:
        tell("import.sessions_elsewhere_new" if listed_session_ids(bundle.data) is None else
             "import.sessions_elsewhere", count=len(unlisted),
             folders=_listed(_unique(s["cwd"] or s["title"] or s["id"] for s in unlisted)))
    for record in older:
        tell("import.older_records", title=record["title"])
    routes = (report.get("providers") or {}).get("routes") or []
    added = [r["id"] for r in routes if r["result"] == "added"]
    differing = [r["id"] for r in routes if r["result"] == "conflict-kept-this-folder"]
    if added:
        tell("import.routes", ids=", ".join(added))
    if differing:
        tell("import.routes_conflicts", ids=", ".join(differing),
             folder=Path(report["conflicts_folder"]) / Path(report["providers"]["profile"]))
    model = report.get("default_model") or {}
    if model.get("older") and model.get("kept") and model["older"] != model["kept"]:
        tell("import.default_model", kept=_choice(model["kept"]), older=_choice(model["older"]))
    added_routes = set(added)  # only the routes this import added: a route kept as this folder's is its own
    missing = [r["route"] for r in (report.get("credentials") or {}).get("routes") or []
               if r["resolves"] is False and r["route"] in added_routes]
    if missing:
        tell("import.route_keys", routes=", ".join(missing))
    mapped = report.get("desktop_profile") or {}
    settings = report.get("settings") or {}
    profile = mapped.get("profile") or settings.get("profile") or (DESKTOP_PROFILE_PATCH if report.get("desktop")
                                                                   else WEB_PROFILE_PATCH)
    # the web workbench's settings mapped into the desktop app's, or a profile merged with the same profile
    source_profile = settings.get("from") or mapped.get("from") or WEB_PROFILE_PATCH
    from_web = source_profile == WEB_PROFILE_PATCH and profile == DESKTOP_PROFILE_PATCH
    if mapped.get("unreadable"):
        tell("import.desktop_unread" if from_web else "import.settings_unread", path=source_data / source_profile)
    if mapped.get("added") and (report.get("desktop") or not from_web):
        tell("import.desktop" if from_web else "import.settings_added", profile=bundle.data / profile,
             ids=", ".join(mapped["added"]))
    if mapped.get("conflicts"):
        tell("import.desktop_conflicts" if from_web else "import.settings_conflicts", count=len(mapped["conflicts"]),
             ids=", ".join(mapped["conflicts"]), folder=Path(report["conflicts_folder"]) / Path(profile))
    if mapped.get("skipped") and report.get("desktop") and from_web:
        tell("import.desktop_skipped", ids=", ".join(mapped["skipped"]))
    mode_line = design_mode_line(report)
    if mode_line:
        print(mode_line, file=file or sys.stdout, flush=True)
    if report["tree"] == "linked":
        tell("import.tree_linked")
    links = [rel for rel in report["skipped_links"] if rel != TREE_STORE_REL]
    if links:
        tell("import.links", count=len(links), paths=_listed(links))
    profiles = sorted({rel.split("/")[2] for rel in report["skipped_product_files"]
                       if rel.endswith("/node_modules") and rel.split("/")[2] != "web"})
    if profiles:
        tell("import.profile_plugins", names=", ".join(profiles))
    tell("import.report", report=report["report"])


def import_preflight(bundle: Bundle, source: Path) -> Path:
    """The data folder to import from (import_source_data), checked: not this data folder (nor inside it or around
    it), and no OS Optics runs from it. LaunchError IMPORT_SOURCE, IMPORT_SAME or IMPORT_RUNNING."""
    source_data = Path(os.path.abspath(import_source_data(source)))  # the summary names it in full
    if _same_or_nested(source_data, bundle.data):
        raise LaunchError("IMPORT_SAME", f"{source_data} is, or overlaps, this OS Optics' data folder {bundle.data}",
                          values={"source": str(source_data), "data": str(bundle.data)})
    if data_in_use(source_data):
        raise LaunchError("IMPORT_RUNNING", f"an OS Optics start is running from the data folder {source_data}",
                          values={"source": str(source_data)})
    return source_data


def import_max_path() -> int | None:
    return WINDOWS_MAX_PATH if sys.platform == "win32" and not long_paths_enabled() else None


IMPORT_STATUS = "status.json"
#: A rollback that was refused (not the latest import, or none to undo) is recorded here, never in the import's own
#: status.json, which keeps saying how the import ended.
ROLLBACK_STATUS = "rollback-status.json"


def write_import_status(folder: Path, action: str, state: str, error: dict | None = None,
                        name: str = IMPORT_STATUS, **extra) -> Path:
    """oso/i/<n>/status.json (schema os-optics-agent.import-status v1, C3): the outcome of the last action on the
    import <n> (``state`` "running" while it runs: one that a start finds still running was stopped, see
    recover_interrupted_imports); messages are codes with their values, localized by the reader."""
    status = folder / name
    write_private(status, {"schema": "os-optics-agent.import-status", "v": 1, "action": action, "state": state,
                           "import_id": folder.name, "error": error, "finished_at": time_stamp(), **extra})
    return status


def _status_or_none(folder: Path, action: str, state: str, error: dict | None = None, **extra) -> Path | None:
    """write_import_status, None when the file cannot be written (the start goes on; READY still says it)."""
    try:
        return write_import_status(folder, action, state, error, **extra)
    except OSError:
        return None


def _error_of(exc: BaseException) -> dict:
    if isinstance(exc, LaunchError):
        return {"code": exc.code, "params": {k: str(v) for k, v in exc.values.items()} | {"message": str(exc)}}
    return {"code": "IMPORT_FAILED", "params": {"message": f"{type(exc).__name__}: {exc}"}}


def _interrupted_error(folder: Path) -> dict:
    return {"code": "IMPORT_INTERRUPTED", "params": {"import_id": folder.name}}


def import_data(bundle: Bundle, source: Path, desktop: bool = False, conversation_folders: tuple[str, ...] = ()) -> int:
    """--import-data: check the source and that no OS Optics runs on either folder, prepare this data folder, import
    the source's user data and print a short summary; the workbench is not started. ``desktop``: this data folder is
    the desktop app's (--desktop), so the web profile's settings are mapped into the desktop profile too. The import
    also gets a status (oso/i/<n>/status.json), so that the app continues its conversations at the next start, those
    started in the ``conversation_folders`` included."""
    source_data = import_preflight(bundle, source)
    with DataLock(bundle.data, kind="import") as locked:  # the source is only read, so it gets no lock file
        if not locked or data_in_use(bundle.data):
            raise LaunchError("IMPORT_RUNNING", f"an OS Optics start is running from the data folder {bundle.data}")
        step("step.data", data=bundle.data)
        recover_interrupted_imports(bundle)  # before prepare_data, which would recreate what a stop took out
        announce_data(bundle, bundle.prepare_data())
        folder = new_numbered_folder(bundle.data / IMPORTS_DIR)
        write_import_status(folder, "import", "running")
        try:
            report = import_user_data(bundle, source_data.resolve(), desktop=desktop, max_path=import_max_path(),
                                      folder=folder, conversation_folders=conversation_folders)
        except LaunchError as exc:
            _status_or_none(folder, "import", "failed", _error_of(exc))
            raise
        except BaseException:  # Ctrl+C: import_user_data has undone what it placed
            _status_or_none(folder, "import", "failed", _interrupted_error(folder))
            raise
        write_import_status(folder, "import", "done")
    import_summary(bundle, report, source_data)
    return 0


# ------------------------------------------------------------------------------------------------- in-app import

#: The in-app import's request (C3): written by the OS Optics plugin's Host (a temporary file renamed into place),
#: honoured by the next start before the Host runs (the desktop app's supervisor also relaunches the app for it).
IMPORT_REQUEST = "oso/run/import-request.json"
IMPORT_REQUEST_SCHEMA = "os-optics-agent.import-request"
#: Where a request that cannot be read or honoured goes, so that it is not tried again (the reason is in READY's
#: ``import``).
IMPORT_REQUEST_REJECTED = "oso/run/import-request.rejected.json"


def read_import_request(data: Path) -> tuple[dict | None, str | None]:
    """The pending in-app import request of ``data``: (request, None), (None, reason) for one that is not valid, or
    (None, None) when there is none."""
    path = data / IMPORT_REQUEST
    if not path.is_file() or is_link(path):
        return None, None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"unreadable: {type(exc).__name__}"
    if not isinstance(doc, dict) or doc.get("schema") != IMPORT_REQUEST_SCHEMA or doc.get("v") != 1:
        return None, "not an os-optics-agent.import-request v1"
    action = doc.get("action")
    if action == "import":
        if not isinstance(doc.get("source"), str) or not os.path.isabs(doc["source"]):
            return None, "an import needs the absolute source folder"
    elif action == "rollback":
        if not (isinstance(doc.get("import_id"), str) and doc["import_id"].isdigit()):
            return None, "a rollback needs the import_id of an import"
    else:
        return None, f"unknown action {action!r}"
    carry = doc.get("carry_conversations", True)
    lang = doc.get("lang") if doc.get("lang") in LANGUAGES else None
    return {"action": action, "source": doc.get("source"), "import_id": doc.get("import_id"),
            "carry_conversations": carry if isinstance(carry, bool) else True, "lang": lang,
            "requested_at": doc.get("requested_at")}, None


def import_request_key(data: Path) -> str | None:
    """A fingerprint of the valid pending request (its bytes), None without one: the supervisor relaunches the app
    once per request."""
    request, _why = read_import_request(data)
    if request is None:
        return None
    with contextlib.suppress(OSError):
        return f"{request['action']}:{file_sha256(data / IMPORT_REQUEST)}"
    return None


def deferred_import(data: Path, users: list[str]) -> dict | None:
    """READY's ``import`` for a valid pending request that this start cannot honour because other starts use the
    data folder (``users``, data_users): state "deferred"; the request stays pending. None without a request."""
    request, _why = read_import_request(data)
    if request is None:
        return None
    return {"action": request["action"], "import_id": request["import_id"] if request["action"] == "rollback" else
            None, "state": "deferred", "report": None, "status": None,
            "error": {"code": "IMPORT_DEFERRED", "params": {"users": ",".join(users)}}}


def interrupted_imports(data: Path) -> list[Path]:
    """The import folders (oso/i/<n>, oldest first) whose import or rollback was stopped before it ended: status
    "running", or an in-app request moved in without any status."""
    imports = data / IMPORTS_DIR
    found = []
    numbered = sorted((p for p in imports.iterdir() if p.name.isdigit() and p.is_dir()), key=lambda p: int(p.name)) \
        if imports.is_dir() else []
    for folder in numbered:
        status = folder / IMPORT_STATUS
        if status.is_file() and read_json(status).get("state") == "running" or \
                not status.is_file() and (folder / "request.json").is_file():
            found.append(folder)
    return found


def recover_interrupted_imports(bundle: Bundle, file=None) -> dict | None:
    """Finish what a stopped import or rollback left (a kill, a stop signal, a power cut while the app restarted for
    it), at a start that holds the data lock and has the folder to itself. An import is undone from its journal
    (journal_changes: every change it made is recorded before it is made) and its staging removed (kept when its
    source is gone: it may be the last copy, as import_user_data keeps it): status "failed",
    IMPORT_INTERRUPTED (its report says what was undone). One whose report says it completed is "done". A stopped
    rollback is finished (the undo is resumable). Returns READY's ``import`` for the last one, None without one."""
    data = bundle.data
    last = None
    for folder in interrupted_imports(data):
        status = read_json(folder / IMPORT_STATUS)
        report_file = folder / "report.json"
        report = read_json(report_file)
        if status.get("action") == "rollback":
            result = undo_import(bundle, folder, report)
            if report.get("status") != "rolled-back":
                report.update(status="rolled-back", rolled_back_at=time_stamp(), rollback=result)
                write_private(report_file, report)
            path = write_import_status(folder, "rollback", "rolled-back", kept_changed=result["kept_changed"],
                                       restored=len(result["restored"]), removed=len(result["removed"]),
                                       tree=result["tree"], recovered=True, **undo_outcome(result))
            say("import.rollback_resumed", file=file, import_id=folder.name)
            tell_undo(result, file=file)
            last = {"action": "rollback", "import_id": folder.name, "state": "rolled-back",
                    "report": str(report_file), "status": str(path), "error": None}
        elif report.get("status") == "complete":
            path = write_import_status(folder, "import", "done", recovered=True)
            last = {"action": "import", "import_id": folder.name, "state": "done", "report": str(report_file),
                    "status": str(path), "error": None}
        else:
            undone = undo_import_files(data, folder, journal_changes(folder), journal=True)
            source = report.get("source")
            if isinstance(source, str) and Path(source).is_dir():  # else its staging may be the last copy: kept
                with contextlib.suppress(OSError):
                    remove_any(folder / "s")
            error = _interrupted_error(folder)
            if report:
                report.update(status="failed", error=f"IMPORT_INTERRUPTED: stopped while {report.get('status')}",
                              undone=undone, interrupted=True)
                write_private(report_file, report)
            path = write_import_status(folder, "import", "failed", error, undone=undone)
            say("import.interrupted", file=file, import_id=folder.name)
            last = {"action": "import", "import_id": folder.name, "state": "failed",
                    "report": str(report_file) if report_file.is_file() else None, "status": str(path),
                    "error": error}
    return last


def recover_at_start(bundle: Bundle, hold: "DataLock", file=None) -> dict | None:
    """recover_interrupted_imports at a start, before prepare_data (which would recreate a default file that a stopped
    import or rollback had taken out, so its copy could not come back): only while this start holds the data lock and
    no other start uses the folder. Never raises an error (the next start tries again)."""
    if not hold.holding:
        return None
    try:
        if not interrupted_imports(bundle.data) or data_users(bundle.data):
            return None
        return recover_interrupted_imports(bundle, file=file)
    except Exception as exc:  # noqa: BLE001 - the start goes on
        with contextlib.suppress(Exception):
            say("import.failed", file=file, code="IMPORT_RECOVERY_FAILED", message=f"{type(exc).__name__}: {exc}")
        return None


def _set_request_aside(data: Path) -> None:
    """Move the pending request out of the way (IMPORT_REQUEST_REJECTED), else remove it: never tried again."""
    request_file = data / IMPORT_REQUEST
    try:
        os.replace(request_file, data / IMPORT_REQUEST_REJECTED)
    except OSError:
        with contextlib.suppress(OSError):
            request_file.unlink()


def process_import_request(bundle: Bundle, desktop: bool, file=None) -> dict | None:
    """Honour the pending in-app import request (C3) at a start: inside the start's data lock, after prepare_data
    (and recover_at_start before it), before the Host runs. An import runs
    import_user_data (``desktop`` for the desktop app's data folder) after the same checks as --import-data; a
    rollback runs rollback_import. The request moves to oso/i/<n>/request.json (a rollback's to
    oso/i/<n>/rollback-request.json, beside its import's request) and oso/i/<n>/status.json says how it ended ("running"
    while it runs; a refused rollback leaves it as it is and is recorded in rollback-status.json). A failure leaves
    this data folder as it was and the start goes on: this never raises an error (a request it cannot even file is set
    aside, IMPORT_REQUEST_REJECTED). Returns READY's ``import``: {"action", "import_id", "state" (done, failed,
    rolled-back), "report", "status", "error"}, or None without a request."""
    data = bundle.data
    try:
        return _process_import_request(bundle, desktop, file)
    except Exception as exc:  # noqa: BLE001 - e.g. oso/i cannot be written: the request is set aside, READY follows
        request, _why = read_import_request(data)
        _set_request_aside(data)
        error = _error_of(exc)
        with contextlib.suppress(Exception):
            say("import.failed", file=file, code=error["code"], message=error["params"].get("message", ""))
        return {"action": request["action"] if request else None, "import_id": None, "state": "failed",
                "report": None, "status": None, "error": error}


def _process_import_request(bundle: Bundle, desktop: bool, file=None) -> dict | None:
    data = bundle.data
    request_file = data / IMPORT_REQUEST
    request, why = read_import_request(data)
    if request is None and why is None:
        return None
    if request is None:
        _set_request_aside(data)
        say("import.request_invalid", file=file, path=data / IMPORT_REQUEST_REJECTED, reason=why)
        return {"action": None, "import_id": None, "state": "failed", "report": None, "status": None,
                "error": {"code": "IMPORT_REQUEST_INVALID", "params": {"reason": why}}}
    lang = request["lang"] or current_language()
    if request["action"] == "rollback":
        folder = data / IMPORTS_DIR / request["import_id"]
        try:
            rollback_check(bundle, request["import_id"])
        except LaunchError as exc:  # refused: nothing changes; the import's own status stays as it is
            error = _error_of(exc)
            refused = None
            if folder.is_dir():
                os.replace(request_file, folder / "rollback-request.json")
                refused = _status_or_none(folder, "rollback", "failed", error, name=ROLLBACK_STATUS)
            else:
                _set_request_aside(data)
            say("import.rollback_failed", file=file, code=exc.code, message=str(exc))
            return {"action": "rollback", "import_id": request["import_id"], "state": "failed", "report": None,
                    "status": str(refused) if refused else None, "error": error}
        os.replace(request_file, folder / "rollback-request.json")
        write_import_status(folder, "rollback", "running")
        with contextlib.suppress(OSError):
            (folder / ROLLBACK_STATUS).unlink()  # an earlier refusal is superseded
        try:
            result = rollback_import(bundle, request["import_id"])
        except Exception as exc:  # noqa: BLE001 - stopped part way: the import can be undone again (resumable)
            error = _error_of(exc)
            status = _status_or_none(folder, "rollback", "failed", error)
            say("import.rollback_failed", file=file, code=error["code"], message=error["params"].get("message", ""))
            return {"action": "rollback", "import_id": folder.name, "state": "failed", "report": None,
                    "status": str(status) if status else None, "error": error}
        status = _status_or_none(folder, "rollback", "rolled-back", kept_changed=result["kept_changed"],
                                 restored=len(result["restored"]), removed=len(result["removed"]),
                                 tree=result["tree"], **undo_outcome(result))
        say("import.rolled_back", file=file, import_id=folder.name, removed=len(result["removed"]),
            restored=len(result["restored"]))
        if result["kept_changed"]:
            say("import.rollback_kept", file=file, paths=_listed([item["path"] for item in result["kept_changed"]]))
        tell_undo(result, file=file)
        return {"action": "rollback", "import_id": folder.name, "state": "rolled-back", "report": result["report"],
                "status": str(status) if status else None, "error": None}
    folder = new_numbered_folder(data / IMPORTS_DIR)
    try:
        os.replace(request_file, folder / "request.json")
    except OSError:
        with contextlib.suppress(OSError):
            folder.rmdir()
        raise
    write_import_status(folder, "import", "running")
    try:
        source_data = import_preflight(bundle, Path(request["source"]))
        report = import_user_data(bundle, source_data.resolve(), desktop=desktop, max_path=import_max_path(),
                                  folder=folder, carry_conversations=request["carry_conversations"], lang=lang)
    except Exception as exc:  # noqa: BLE001 - every failure leaves the data folder as it was; the start goes on
        error = _error_of(exc)
        status = _status_or_none(folder, "import", "failed", error)
        say("import.failed", file=file, code=error["code"], message=error["params"].get("message", ""))
        report_file = folder / "report.json"
        return {"action": "import", "import_id": folder.name, "state": "failed",
                "report": str(report_file) if report_file.is_file() else None,
                "status": str(status) if status else None, "error": error}
    except BaseException:  # a stop signal: import_user_data has undone what it placed
        _status_or_none(folder, "import", "failed", _interrupted_error(folder))
        raise
    status = _status_or_none(folder, "import", "done")
    try:
        import_summary(bundle, report, source_data, file=file)
    except Exception:  # noqa: BLE001 - the import is done; its report has everything the summary would say
        with contextlib.suppress(Exception):
            say("import.report", file=file, report=report["report"])
    return {"action": "import", "import_id": folder.name, "state": "done", "report": report["report"],
            "status": str(status) if status else None, "error": None}


#: Shipped files under data/ that --check verifies too: the installed workbench plugin code of the runtime's
#: profiles (pnpm's own bookkeeping files there change on every install and are left out). The rest of data/ is
#: the user's state (settings, sessions, catalog updates) and is not checked.
DATA_CODE = re.compile(r"^data/dsh/profiles/[^/]+/node_modules/"
                       r"(?!\.modules\.yaml$|\.pnpm-workspace-state[^/]*$|\.pnpm/lock\.yaml$)")


def check(bundle: Bundle) -> int:
    """Verify the shipped files against SHA256SUMS - the program files, and under data/ the installed plugin code
    (in the data directory in use, OSO_DATA_DIR included) - and report the versions. A separate data directory that this
    version has not started from yet has no plugin code of its own to check: the next start installs it from the
    bundle's data/, which is checked instead. ``shared_data`` names what lets other accounts of this computer read the
    saved keys of the data folder in use (shared_data_problem, also a warning on stderr), null when nothing does: it
    never changes the status."""
    import hashlib  # noqa: PLC0415
    sums = bundle.root / "SHA256SUMS"
    problems: list[str] = []
    checked = {"files": 0, "data_files": 0}
    data = bundle.data
    record = read_json(data / MANAGED_RECORD)
    if data.resolve() != (bundle.root / "data").resolve() and \
            (record.get("version"), record.get("fingerprint")) != (bundle.version, bundle.managed_fingerprint()):
        data = bundle.root / "data"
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
                path = data / rel[len("data/"):]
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
    shared = shared_data_or_none(bundle, shared_data_problem, bundle.data)
    if shared is not None:
        with contextlib.suppress(Exception):  # an unprintable stderr is no reason to give no report
            put_line(shared_data_warning(shared), sys.stderr)
    print(json.dumps({"product": PRODUCT, "version": bundle.version, "root": str(bundle.root),
                      "data": str(bundle.data), "checked": checked,
                      "status": "OK" if not problems else "DAMAGED", "problems": problems[:50],
                      "shared_data": shared}, indent=1))
    return 0 if not problems else 1


def _tolerant_output(desktop_supervisor: bool = False) -> None:
    """Folder names may hold any character (the smoke uses CJK and brackets), and on Windows a redirected stdout or
    stderr uses the ANSI code page, where printing such a path raises UnicodeEncodeError. ``-I`` ignores
    PYTHONIOENCODING, so make the streams escape what they cannot encode instead of stopping the launcher. The desktop
    supervisor's stderr is always UTF-8: the app appends it to supervisor.log beside its own UTF-8 lines."""
    for stream in (sys.stdout, sys.stderr):
        utf8 = {"encoding": "utf-8"} if desktop_supervisor and stream is sys.stderr else {}
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(errors="backslashreplace", **utf8)


def main(argv: list[str] | None = None) -> int:
    global _LANGUAGE
    argv = list(sys.argv[1:] if argv is None else argv)
    _tolerant_output("--desktop-supervisor" in argv)
    _LANGUAGE = detect_language(dict(os.environ))
    rest: list[str] = []
    if "--headless" in argv:
        index = argv.index("--headless")
        argv, rest = argv[:index + 1], argv[index + 1:]
    parser = argparse.ArgumentParser(prog="launch", description=f"Start {PRODUCT}.")
    parser.add_argument("--workspace", help="the workspace folder (default: the starter workspace in the data folder)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser; print the address")
    parser.add_argument("--lan-only", action="store_true",
                        help="Disable automatic catalog access, web tools and the default cloud model")
    parser.add_argument("--print-env", action="store_true", help="print the child environment as JSON and exit")
    parser.add_argument("--print-paths", action="store_true", help="print where your settings, skills, sessions and "
                        "other files are kept, who owns them and what an upgrade does with them, as JSON, and exit; "
                        "with --workspace, also that project's folders and the skill each name loads there")
    parser.add_argument("--check", action="store_true", help="verify the installation and exit")
    parser.add_argument("--exit-after-ready", action="store_true", help="start, verify, stop and exit (smoke test)")
    parser.add_argument("--headless", action="store_true", help="run one OS Optics task without a workbench (options and task follow)")
    parser.add_argument("--import-data", metavar="PATH", help="import the user data of an older OS Optics (its folder, "
                        "its data folder or its OSO_DATA_DIR) into this one, then exit")
    parser.add_argument("--import-conversations-from", metavar="DIR", action="append", default=[],
                        help="with --import-data: also continue the older OS Optics' conversations that were started "
                        "in DIR (or below it) in this workspace; repeatable. Only their history is carried over")
    parser.add_argument("--data-dir", metavar="DIR", help="the data folder to use (instead of OSO_DATA_DIR, the "
                        "desktop app's per-user folder or the data folder beside this launcher)")
    parser.add_argument("--desktop", action="store_true", help="use the desktop app's data folder (default: the per-"
                        "user application data folder); with --import-data, also map the web workbench's settings "
                        "into the desktop app's")
    parser.add_argument("--desktop-supervisor", action="store_true", help="for the desktop app: prepare the data "
                        "folder and the Viewer, print OSO_DESKTOP_READY <json>, run until stdin closes")
    parser.add_argument("--parent-origin", help=f"the desktop app's origin the Viewer admits (default "
                        f"{DESKTOP_PARENT_ORIGIN})")
    parser.add_argument("--fill-python-caches", action="store_true", help=argparse.SUPPRESS)  # start_python_caches
    args = parser.parse_args(argv)
    if args.import_conversations_from and not args.import_data:
        parser.error("--import-conversations-from needs --import-data")
    args.desktop = args.desktop or args.desktop_supervisor
    root = launcher_root(dict(os.environ), args.desktop_supervisor)
    if args.data_dir:
        data = Path(args.data_dir).expanduser().resolve()
    elif args.desktop:  # never OSO_DATA_DIR: a portable setting must not redirect the desktop app
        data = default_desktop_data(dict(os.environ)).resolve()
    else:
        data = Path(os.environ["OSO_DATA_DIR"]).resolve() if os.environ.get("OSO_DATA_DIR") else None
    bundle = Bundle(root, data, shell="desktop" if args.desktop else "portable")
    global _desktop_root
    _desktop_root = root if args.desktop else None
    if __name__ == "__main__":  # this process, not a test that imports the module
        own_bytecode(bundle)
    try:
        if args.fill_python_caches:
            return fill_python_caches(bundle)
        if args.desktop and _same_or_nested(bundle.data, root):
            raise LaunchError("DESKTOP_DATA_IN_INSTALL", f"the desktop data folder {bundle.data} lies in the "
                              f"installed program folder {root}, which an update or uninstall replaces")
        if sys.platform == "win32":
            check_windows_paths(bundle, long_paths_enabled())
        if not (args.print_env or args.print_paths or args.check):
            check_data_folder(bundle)
        if args.desktop_supervisor:
            return desktop_supervisor(bundle, args)
        if args.print_env:
            print(json.dumps(bundle.environment(lan_only=args.lan_only), indent=1, sort_keys=True))
            return 0
        if args.print_paths:
            print(json.dumps(print_paths(bundle, args.workspace), indent=1, ensure_ascii=False))
            return 0
        if args.check:
            return check(bundle)
        if args.import_data:
            return import_data(bundle, Path(args.import_data), desktop=args.desktop,
                               conversation_folders=tuple(map(os.path.abspath, args.import_conversations_from)))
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


def machine_line(kind: str, payload: dict, out=None) -> None:
    """One machine-readable line of --desktop-supervisor on stdout (``<KIND> <json>``; C1): the JSON is pure ASCII
    (``ensure_ascii``: every other character, a path's CJK or Latin-1 letters, an emoji as a surrogate pair, is a
    ``\\uXXXX`` escape), written as bytes to the stream's binary buffer and flushed. ASCII reads the same in every
    code page and locale, so the app's UTF-8 reader gets exactly the launcher's text whatever ANSI code page a
    redirected stdout has under ``-I`` (which ignores PYTHONIOENCODING and PYTHONUTF8). A text-only stream (a test's
    StringIO) gets the same ASCII text."""
    out = sys.stdout if out is None else out
    line = f"{kind} {json.dumps(payload, sort_keys=True, ensure_ascii=True)}\n".encode("ascii")
    buffer = getattr(out, "buffer", None)
    if buffer is not None:
        with contextlib.suppress(AttributeError, ValueError, OSError):
            out.flush()  # anything already written as text goes first
        buffer.write(line)
        buffer.flush()
    else:
        out.write(line.decode("ascii"))
        out.flush()


def launcher_root(environ: dict[str, str], desktop_supervisor: bool, here: Path | None = None) -> Path:
    """The OS Optics folder this start serves. The launch scripts name it (OSO_ROOT, set for their own process); the
    desktop app's supervisor always takes it from this file's place (``<root>/app/launcher/oso_launcher.py``): an
    inherited OSO_ROOT (a desktop app started from a portable folder's shell, or a stale user variable) must never
    point an installed app at another folder (C1)."""
    here = Path(__file__).resolve() if here is None else here
    if desktop_supervisor or not environ.get("OSO_ROOT"):
        return here.parents[2]
    return Path(environ["OSO_ROOT"])


def desktop_error(code: str, technical: str, values: dict | None = None, out=None) -> None:
    """The machine-readable failure line of --desktop-supervisor (stdout): ``OSO_DESKTOP_ERROR <json>`` with the error
    code, the technical message and the plain-words what and hint in the message language (machine_line)."""
    what, hint = error_texts(code)
    values = dict(values or {})
    values.setdefault("check", launcher_command())
    machine_line("OSO_DESKTOP_ERROR", {"schema": "os-optics-agent.desktop-error", "code": str(code),
                                       "message": technical, "lang": current_language(),
                                       "what": message(what, **values), "hint": message(hint, **values)}, out)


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
