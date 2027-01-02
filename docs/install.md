# Installing OS Optics (standalone distribution)

[OS Optics Agent](../README.md) · English · [简体中文](zh-CN/install.md)

New here? Start with the [Quick Start](en/quick-start.md) · [快速入门（简体中文）](zh-CN/quick-start.md).

OS Optics ships as one folder per platform, `OSO-<version>-<target>`, with everything it needs inside: a private
Node.js and Python, the bundled runtime, the optical engine, the design tools and Viewer, starting prescriptions,
the optical-design skill and a pre-synced optical catalog. No runtime download or system-wide install is required,
and it coexists with any other Python, Node.js or DeepSeek Harness installation.

<!-- oso-release:platforms begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
| Archive | Platform | Minimum |
| --- | --- | --- |
| `OSO-<version>-win-x64.zip` | Windows x64 | Windows 10 or newer |
| `OSO-<version>-linux-x64.tar.gz` | Linux x86_64 | glibc 2.28 (RHEL/Rocky/Alma 8, Debian 10, Ubuntu 20.04) or newer |
| `OSO-<version>-darwin-arm64.tar.gz` | macOS, Apple silicon | macOS 13.5 or newer |
| `OSO-<version>-darwin-x64.tar.gz` | macOS, Intel | macOS 13.5 or newer |
| `OSO-<version>-win-x64-setup.exe` | Windows x64, desktop app | Windows 10 or newer |

Not available yet: Linux aarch64 (Kylin, UOS).
<!-- oso-release:platforms end -->

Download them from the [latest release](https://github.com/JunLin615/os-optics-agent/releases/latest). On the release page, the files are listed under **Assets** at the bottom; click a file name to download it. Every archive has a `.sha256` file beside it; check it before
extracting (`sha256sum -c`, `shasum -a 256 -c`, or `Get-FileHash` in PowerShell).

## Requirements on every platform

- **IPv4 loopback.** The workbench and the Viewer listen on `127.0.0.1` only. A machine where `127.0.0.1` is
  unavailable (IPv6-only loopback, a firewall that blocks loopback) cannot run the v1 workbench: the launcher stops
  with `IPV4_LOOPBACK_UNAVAILABLE` or an `EMBED_*` error naming the problem.
- **A private folder.** Extract into a folder you own, for example your home folder or `C:\OSO`. On Windows, the other
  accounts of the computer can read a new folder such as `C:\OSO`, with the API keys in its `data` folder; on a shared
  computer use a folder in your user profile. The first start of such a data folder, and every `--check`, warns that
  other accounts can read the saved keys, names the folder and the accounts, and says what to do (see `OSO_DATA_DIR`
  below); OS Optics still starts and changes no permissions. On Linux and macOS
  the Viewer keeps its private endpoint in the workspace and refuses to start (`EMBED_ENDPOINT_UNPROTECTED`) when a
  parent folder belongs to another user or is writable by others without the sticky bit. OS Optics then starts
  without the embedded 3D viewer: the launcher prints a warning that names the folder, records
  `"viewer": {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "reason": ..., "folder": ...}` in `data/oso/run/launcher.json`,
  and the workbench shows that no Viewer runs for the workspace. Move the OS Optics folder (and the workspace) into a
  folder only you own and start again to turn the viewer on. After any other Viewer error OS Optics also starts, says
  what is wrong and tries the Viewer again by itself; only `--exit-after-ready`, the check of an installation, fails.
- **A model.** Add a provider, an API key or a LAN model endpoint in the workbench under **Settings -> Models**.

## Windows

1. Extract the `.zip` into a short folder such as `C:\OSO\` (in Extract All's dialog, replace the proposed
   `...\Downloads\OSO-<version>-win-x64` with it). Windows' own tools stop at 260 characters for a whole path, and
   each version measures how deep its files go (`max_relative_path` in `build-info.json`). A longer folder is
   refused with `WINDOWS_PATH_TOO_LONG`, which names your folder's length and the limit of that version.
   Long paths (`LongPathsEnabled`) do not help Extract All. If they are on and the extraction left files out, the
   start stops with `WINDOWS_EXTRACT_INCOMPLETE`. 7-Zip can extract into a longer folder.
2. Double-click `launch.cmd`. A console window shows the progress; the workbench opens in your browser.
3. SmartScreen may warn about `launch.cmd` from the internet: choose **More info -> Run anyway**, or unblock the
   archive first (right-click the `.zip` -> **Properties** -> **Unblock**) before extracting.

## Linux

```sh
tar -xzf OSO-<version>-linux-x64.tar.gz
./OSO-<version>-linux-x64/launch.sh
```

`launch.sh` checks the glibc version first and stops on anything older than the minimum above (CentOS 7 class systems are not
supported). Headless servers: add `--no-browser` and open the printed address through an SSH tunnel
(`ssh -L <port>:127.0.0.1:<port> host`); the full sign-in link is in `data/oso/run/launcher.json`.

## macOS and Gatekeeper

```sh
tar -xzf OSO-<version>-darwin-arm64.tar.gz     # or open the archive in Finder
open OSO-<version>-darwin-arm64/launch.command
```

The distribution is not notarized. Gatekeeper treats a downloaded archive as quarantined:

- Extracting with `tar` in Terminal does not quarantine the files; opening `launch.command` from Finder may still
  ask for confirmation. If macOS says it "cannot be opened because the developer cannot be verified", Control-click
  (or right-click) `launch.command`, choose **Open**, then **Open** again. On macOS 15 and later, allow it in
  **System Settings -> Privacy & Security -> Open Anyway**.
- On its first start `launch.command` removes the quarantine attribute from its own folder
  (`xattr -dr com.apple.quarantine`), so the bundled runtime's binaries are not stopped one by one. Every binary the
  build modified is ad-hoc signed; the others keep their vendors' signatures.

## Proxies and LAN models

OS Optics keeps your proxy settings for internet destinations and never changes the calling shell or the system
settings. For its own processes it adds, after the entries you already have in `NO_PROXY`/`no_proxy`:

- `127.0.0.1` and `localhost` (the Viewer and the workbench must never go through a proxy), and
- the LAN model hosts: private addresses and non-public names (`gpu-node`, `*.local`, `*.lan`, `*.internal`) of
  custom endpoints saved in **Settings -> Models**, one host per line in `data/oso/lan-model-hosts.txt`, and
  `OSO_LAN_MODEL_HOSTS=host1,host2` (portable bundle only).

A public name is never added automatically, since the proxy may be its only route: list it in
`lan-model-hosts.txt` if it must bypass the proxy. Restart OS Optics after changing the list.

The browser workbench and Viewer both use `127.0.0.1`. Keep your browser's normal loopback proxy bypass enabled.
A proxy can still see connections to remote models, the catalog service and any web tools or packages you use.

`OSO_LAN_MODEL_HOSTS` and `OSO_LAN_ONLY` are read by the portable bundle only; the desktop app starts without any
inherited `OSO_*` variable. In the desktop app, list the hosts in `oso/lan-model-hosts.txt` and create an empty file
`oso/lan-only` for LAN-only mode, both in the desktop app's data folder: `%LOCALAPPDATA%\OS Optics` (Windows),
`~/Library/Application Support/OS Optics` (macOS) or `$XDG_DATA_HOME/os-optics` (Linux; by default
`~/.local/share/os-optics`).

## Catalog access and offline mode

**New installations and upgrades** check the OpenSci catalog service by default, even with a local model.
The engine checks optical and mechanical catalogs on use, normally once per hour. It can fetch missing releases,
check a display index and download permitted 3D models when needed. These requests identify the catalog version
or asset digest and expose normal connection metadata such as your IP address. They carry no project file or chat.
A model provider's requests are separate.

- **Settings → Network → Offline mode** disables automatic catalog and 3D downloads, web search, web fetch and the
  default DeepSeek cloud route. Use a local or LAN model. Fully quit and restart OS Optics after changing the setting.
- To start offline from the first run, create an empty `oso/offline` under your data folder before launching
  (`data/oso/offline` in a standard portable folder). The switch controls this file. An existing `oso/lan-only`,
  `--lan-only` or portable `OSO_LAN_ONLY=1` enforces the same restrictions and locks the switch.
- To disable only automatic catalog and display access, set `OPENSCI_CATALOG_CHECK_INTERVAL=0`. A positive value
  sets the interval in seconds. Use up to nine ASCII digits. An unset or empty value uses 3600, and a malformed
  value disables automatic access. Offline mode takes priority over a positive value.
- Set `OPENSCI_CATALOG_URL` to use an intranet mirror. Explicit commands such as `os-optics catalog sync` and
  `os-optics view … --fetch-display` still contact the configured service. Terminals, custom endpoints and plugins
  can make their own connections. For strict isolation, enforce network restrictions at the system or gateway.

The bundled catalog and verified cached files remain available offline. Keep your data folder, including
`opensci/catalog/`, across upgrades. A model you already downloaded for local use stays available if its offer ends.
An unavailable model you never downloaded cannot be retrieved from that old offer.

## Folders

| Path | What it holds |
| --- | --- |
| `launch.cmd`, `launch.sh`, `launch.command` | the launcher of the platform |
| `runtime/` | the private Node.js and Python |
| `app/` | the runtime (`node_modules`), its OS Optics composition, the launcher and the official skills (`app/skills`) |
| `bin/` | `os-optics`, `os-optics-kit`, `os-optics-lens` with the bundled Python (for a terminal) |
| `plugins/` | the OS Optics workbench plugin |
| `wheels/` | the Python packages of this release, for offline repairs |
| `workspace/` | the starter workspace; the first start copies it to `data/workspace` |
| `data/` | everything that changes: settings, keys, sessions, your skills, catalog, logs (`data/oso/logs`) |
| `SHA256SUMS`, `versions.lock.json`, `build-info.json` | checksums and the exact version of every component |
| `LICENSE`, `THIRD_PARTY_NOTICES.md` | the OS Optics license (MIT) and the licenses of the bundled third-party software |

Set `OSO_DATA_DIR` to keep `data/` elsewhere. `launch.sh --check` (or `launch.cmd --check`) verifies every shipped
file against `SHA256SUMS`, including the installed workbench plugin code under `data/dsh/profiles/*/node_modules` (the
program folder's copy as long as this version has not started with the `OSO_DATA_DIR` folder).

The saved API keys and provider sign-ins live in `data/dsh/.credentials.yaml`. On Windows a portable folder or an
`OSO_DATA_DIR` folder takes the permissions of the folder it is in, so on a shared drive or in a new folder such as
`C:\OSO` other accounts of the computer can read them; the desktop app's default `%LOCALAPPDATA%\OS Optics` is private.
When other accounts can read the keys, the first start of the data folder prints a warning that names the folder and
the accounts, and `--check` prints it every time on stderr and records it as `"shared_data"` in its JSON (`null` when
the keys are private); the status stays `OK`. On Linux and macOS that is when everyone may read that file and pass
through every folder above it, or when its group may read it, another account is in that group (listed in it, or with
it as primary group) and every folder above it lets that group (or everyone) through; a home folder that only you may
enter keeps the file private. The warning comes again when the folder or its readers change. OS Optics never changes
the permissions itself, so that a folder two accounts share on purpose, or a drive used on a second computer, keeps
working. To keep the keys private, keep the data folder inside your own user profile, or remove the other accounts'
read access in the Security tab of the folder's Properties (Linux and macOS: `chmod 600 data/dsh/.credentials.yaml`).

Every OS Optics process keeps your own home folder (`HOME`, on Windows `USERPROFILE`), so **Choose workspace**, `~`
and the agent's terminal reach your files. OS Optics' own state is named folder by folder in `data/`:
`DSH_HOME=data/dsh`, `DSH_AGENTS_HOME=data/agents`, `DSH_BUNDLED_SKILL_DIR=app/skills` (the official skills,
searched after the project's and your own), `TMPDIR` (and `TEMP`/`TMP`) `=data/tmp`,
`XDG_DATA_HOME`/`XDG_CACHE_HOME`/`XDG_CONFIG_HOME`/`XDG_STATE_HOME=data/xdg/...`, npm's user configuration
(`data/xdg/config/npmrc`), `CLAUDE_CONFIG_DIR`/`CODEX_HOME`/`KIMI_CODE_HOME=data/oso/foreign/...` (empty, so the workbench's
"import MCP servers" never reads Claude Code's, Codex's or Kimi Code's settings; it can still read Antigravity's and
ZCode's under your home folder when you ask it to) and, on Windows, `APPDATA=data/appdata` and
`LOCALAPPDATA=data/localappdata`. The runtime's plugin manager (pnpm) therefore never writes into a separate
DeepSeek Harness installation's folders, and `~/.dsh`/`~/.agents` are never read. Two things are shared with
programs outside OS Optics: an OpenSci sign-in token (`~/.opensci/token`) and, on macOS, the font cache of the
office document preview. Python's compiled code ships with the packages (`__pycache__`). Versions up to 1.0 used `data/home` as the home folder.

A separate DSH installation may also be configured through the environment. The launcher therefore drops every
inherited `DSH_*`, `npm_config_*` / `NPM_CONFIG_*` and `PNPM_*` variable (case-insensitively) and sets only its own
`DSH_HOME`, `DSH_AGENTS_HOME`, `DSH_BUNDLED_SKILL_DIR` and telemetry values. Other variables, such as the caller's proxy settings, are kept.

The Viewer publishes its endpoint descriptor at `<workspace>/.os-optics/run/viewer.json`, the only place the workbench
reads it. The launcher creates a design-tree store (`<workspace>/.os-optics/VERSION`) with the Kit's own API when the
workspace has none, and starts the Viewer with `--tree <workspace>` when the Kit has it. A Kit without `--tree`
publishes the descriptor in the nearest folder holding a store, so a delivered `deliverable/project.json` is still
shown; the launcher checks the descriptor's location on every start. It passes the workbench's exact origin
(`--parent-origin http://127.0.0.1:<port>`, never a `:*` wildcard) and refuses a Viewer whose descriptor admits any
other origin, serves another design tree than the workspace's (`tree_root`, with `--tree`), or fails the Kit's
authenticated (HMAC) health check. The workbench then verifies the Viewer page itself with the bridge v1 challenge
(`/api/embed/proof`) before it shows or messages it; the smoke test's `viewer-embed` check exercises that route on a
running start.

Closing the Terminal window behind `launch.sh` or `launch.command` (SIGHUP), `kill` (SIGTERM) and Ctrl+C stop the
Viewer and the workbench, which run in their own sessions. On Windows, Ctrl+C, Ctrl+Break and closing the console
window do the same. When the launcher itself is killed, Windows ends both with it; on Linux and macOS the next start
of the same data folder stops them first. A headless task ends with its launcher in the same ways. To keep
OS Optics running on a server after you close the terminal, start it with `nohup`.

These paths differ on purpose from the `paths` block of the harness contract
(`app/composition/launcher-environment.json`, `DSH_HOME=home/.os-optics/runtime`): that block describes an
installer that picks a per-user data directory, while this portable distribution follows the folder layout of
os-optics-agent#1 (`data/dsh`, `data/agents`), into which the build pre-installs the workbench plugin (the official
skill ships in `app/skills`, os-optics-agent#15).
The launcher applies the contract's `set`, `unset` and overlay order, not its `paths`; both layouts keep the runtime
state out of the user's own home folder.

## Upgrading

Extract the new version beside the old one, then run `launch.sh --import-data <old OS Optics folder>` (or
`launch.cmd`/`launch.command`) once: it copies your keys, settings, sessions, skills, global instructions, lens assets
(`oso/lens/`), LAN host list and workspace into the new data folder, never the product's own runtime files, keeps any file that differs (the
old copy goes to `data/oso/i/<n>/c/`; the design tree is imported as one unit) and can be run again safely. A shared
`OSO_DATA_DIR` needs no import: a start of the new version replaces the product-managed files there
(`dsh/profiles/web/package.json`, `pnpm-lock.yaml`, `node_modules`) and moves the old ones to `oso/backup/<n>/`.
Delete the old folder, and `oso/backup/`, once the new one works. Details and the manual list: [Upgrade and
uninstall](en/upgrade-uninstall.md).

## Start options

```
launch.sh [--workspace DIR] [--no-browser] [--lan-only]
launch.sh --check | --print-env | --exit-after-ready
launch.sh --print-paths [--workspace DIR]
launch.sh [--data-dir DIR] [--workspace DIR] [--lan-only] --headless [--json] [--session-id ID] TASK
launch.sh --import-data OLD_FOLDER [--import-conversations-from FOLDER]
```

Run `./launch.sh --headless "Task"` or `.\launch.cmd --headless "Task"` in the portable root for one task.
Autonomous mode defaults to full [FAREMA with optional ablations](en/farema.md). Pass `-` to read stdin.
OS Optics uses its bundled runtime and separate [CLI model settings](en/models.md).

`--print-paths` prints, as JSON, where each kind of your files is kept (settings, keys, memory, skills, tools,
workflows, lens assets, sessions, projects, logs), who owns it and what an upgrade does with it, and with `--workspace`
that project's folders and the skill each name loads there; it changes nothing ([Where your files are
kept](en/workspace.md#where-your-files-are-kept)).

`--lan-only` (or `data/oso/lan-only`) enforces [offline mode](#catalog-access-and-offline-mode). `--exit-after-ready` starts the
Viewer and the workbench, verifies both and exits; the release smoke test uses it.

The launcher's messages follow the system language, English or Simplified Chinese; `OSO_LANG=en` or `OSO_LANG=zh-CN`
chooses (portable bundle). In the desktop app they follow the app's language instead: the app starts the launcher
without any inherited `OSO_*` variable and passes the language chosen in its Settings as `OSO_LANG`, so the start-up
errors and the results of an import and its undo are in that language from the next start after a change, and an
`OSO_LANG` set in the login environment does not change them. Machine-readable output (`--check`, `--print-env`, `--print-paths`, `OSO_READY`, `data/oso/run/launcher.json`) and the exit
codes are the same in both. After an error, a plain double-click start of `launch.cmd` (no arguments) waits for a key so
the window stays readable; a start with any argument (`--headless`, `--check`, `--exit-after-ready`, ...) never waits,
so scripts are not blocked, and `OSO_NO_PAUSE=1` turns the wait off as well. What each error code means: [Troubleshooting](en/troubleshooting.md).

## Building the distribution

The runtime is installed with `npm ci --ignore-scripts`; the build then runs `npm rebuild` for exactly the packages
that `packaging/app/package.json` allows in `allowScripts` (`name@version: true`). `check-lock` refuses a lockfile
with an install script that has no `allowScripts` entry, true or false.

See `tools/oso_bundle.py` (every input is pinned in `versions.lock.json`; the build refuses any mismatch) and
`tools/oso_smoke.py`; `.github/workflows/distribution.yml` builds each target natively and smoke-tests it.

<!-- oso-release:gui-hosts begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
The `gui` job runs `tools/oso_gui_check.py` on the bundles for: Windows x64; Linux x86_64; macOS, Apple silicon (the selected platforms with a `gui` host in `.github/distribution-hosts.json`).
<!-- oso-release:gui-hosts end -->

The check launches the
packaged app on a fresh workspace with a scripted mock model, drives the workbench and the embedded Viewer in
Chromium, and uploads screenshots and a test record (`gui-check.json`, `gui-check.md`). Among its steps: the first
run with no model (the Start view opens by itself and follows Light/Dark in English and Chinese); no DeepSeek Harness
brand in the workbench chrome, and no DeepSeek session-log upload or chat import in Settings -> General (the forbidden strings and the fish logo are read from the
bundled runtime, so a re-pin re-reads them); Settings -> Agent presets names OS Optics, never DSH or "DeepSeek Chat on the web" (os-optics-harness#8; with a workbench plugin older than its fix the step reads `KNOWN`, a labelled known failure that does not fail the check); and a Live run started by the agent's own shell tool, which the open
Viewer must show without a restart (the check sets no Live channel of its own). The same job then runs `tools/oso_proxy_check.py` on a
second copy of the bundle with Offline mode enabled. The launcher's caller has `HTTP_PROXY`, `HTTPS_PROXY` and `ALL_PROXY` set to a recording
proxy (with an inherited `NO_PROXY` entry and a LAN model host), and Chromium uses another one through its own proxy
setting (`--proxy-server`, with no bypass list of the check's). The workbench must load, frame the authenticated Viewer
and get one brief's answer from the mock model, the running Host and Viewer (Linux) must carry the merged bypass list,
and neither proxy may receive a request for `127.0.0.1`, `localhost` or `::1`, nor an outside request of the product
(the browser's own background requests are listed, not failed). Two controls show that the browser does use its proxy
and that the recorder catches loopback traffic when a browser is told to proxy it. Its record is the artifact
`proxy-<target>`. To rerun only these two checks
on bundles an earlier run built (a change to the check only), dispatch the workflow with
`gui_bundles_from_run=<run id>`; after a repin, an ordinary dispatch rebuilds the bundles and runs the check on them.

The `coexistence` job runs `tools/oso_coexist.py` on the Linux x86_64, Windows x64 and macOS Apple silicon bundles (the
platforms with a `coexist` host in `.github/distribution-hosts.json`). It installs the lock's `@deepseek-ai/dsh` with npm into a
separate folder, gives it its own `~/.dsh` and `~/.agents` (models settings, a fake key, private skills, global
instructions) and keeps it running on its own port. Beside it, as the same user, OS Optics is installed, started,
restarted, given a headless task, imported into a second folder with `--import-data` and removed. The check fails when
any file of the separate installation changed (its own changes while idle are listed apart), when either runtime sends
its model the other's key or skills, or when an OS Optics log, output or report holds the other installation's key.
The same job then runs `tools/oso_upgrade.py`: it downloads the last published release's portable archive of the same
platform (`product.published` in `versions.lock.json`), checks it against that release's `SHA256SUMS`, gives it the
user's data (a skill with a script, global instructions, Models settings, a fake key, a conversation and a design tree
made with the bundled Kit) and imports it with `--import-data`, once from the default data folder and once from an
`OSO_DATA_DIR` into a new one whose name holds spaces and Chinese characters (there with a conflict and an import that
is stopped halfway and run again). After a restart the new runtime must load and call the user's skill and the new
official skill, continue the conversation, and its Kit must list the design tree; a repeated import must change
nothing. Last, the job runs the skill-scope test that needs a real portable folder
(`tests/test_launcher_user_space.py`, `OSO_TEST_BUNDLE`). Their record is the artifact `coexist-<target>`. To rerun only that check, dispatch with
`coexistence_bundles_from_run=<run id>`. A dev dispatch can build part of the selection with `targets` (for example
`linux-x64,win-x64`); a tag and a release-grade run always build all of it.

```sh
python tools/oso_bundle.py check-lock [--strict]
python tools/oso_bundle.py sources --out sources --engine-repo <os-optics clone> --kit-repo <os-optics-kit clone>
python tools/oso_bundle.py lock-refresh --wheels --engine-wheel sources/<engine wheel> --kit-wheel sources/<kit wheel> --write
python tools/oso_bundle.py build --target linux-x64 [--dev] --sources sources [--catalog-file FILE | --no-catalog]
python tools/oso_smoke.py --archive dist/OSO-<version>-linux-x64.tar.gz
```

### Working from sibling sources

`versions.lock.json` says what a release ships. Development of this repository or of a sibling needs no change to it:

```sh
python tools/oso_sources.py select --out run/sources.json                      # the live main of the four sources
python tools/oso_sources.py select --out run/sources.json engine=../os-optics kit=<commit> lens lc   # or your choice
python tools/oso_sources.py build --sources run/sources.json --out run/wheels
python tools/oso_sources.py env --sources run/wheels/build.json --venv run/env
```

(`run` is a folder outside this repository. Use a Python 3.12 that has pip.)

- **One selection per run.** `select` resolves each source once: `main`, a full commit, or a checkout with its local
  edits, which the file lists; Git's settings for that checkout decide about line endings, as in a commit. `build`,
  `env`, `export` and `oso_mains.py --sources` read the commits from that file.
  A source that is missing or has changed since is an error; no step takes a published package instead.
- **Versions name the source:** `<version>+git.<commit>`, with `.d<tree>` added for local edits. `--version kit=1.0.0`
  stages exactly the version you name. No tracked file changes.
- **Ranges between these packages are release metadata.** When the Kit or LC states a range that leaves the selected
  engine out, its wheel requires that engine instead, and `build.json` records the stated and the built requirement.
  Third-party requirements are never changed. `env` resolves them with pip, under this repository's constraints unless
  you pass `--unconstrained`, and stops when `pip check` finds a problem.
- **Preview a manifest:** `python tools/oso_sources.py preview --sources run/wheels/build.json --out run/preview.json
  --target linux-x64` lists the components, revisions, wheels, digests, runtime and catalog. `--artifact` adds a file,
  `--host-inputs` what the Harness's `scripts/host-inputs.mjs` prints, and `--build-info` a bundle that `oso_mains.py`
  built: pass the `mains-report.json` of that run as `--sources`, because a Lens wheel that another Python built can
  have another digest.
  It has a schema of its own, names no URL or tag, and names a version only when you pass `--version`. The release
  manifest itself is still written by `tools/oso_bundle.py release` alone.

To sample some revisions without changing them, `select` the repositories, `export` their files to a new folder and probe
there. `note` keeps what you saw:

```sh
python tools/oso_sources.py note --sources run/sources.json --out run/note.json --basis ran \
    --scenario "beam expander from the starter workspace" --outcome "the run completed; the target is met" \
    --evidence run/log.txt --limitation "Linux only"
```

A `mains-report.json` given as `--sources` brings its result and steps. `--prior <earlier note>` cites an older observation with
the revisions that moved since, so it stays apart from what was run now. A note records an observation; it certifies nothing.

### Checking the current mains together

```sh
python tools/oso_mains.py --work <new folder>
```

This development check builds the distribution from the current `main` of the engine, Kit, Lens and Harness, runs the
smoke test on it and runs this repository's tests on its packages. It works in a copy of this repository (local edits
included) and never changes `versions.lock.json`, so its result is no input of a release.

- The commits come from the repositories' live `main`. `--engine-commit`, `--kit-commit`, `--lens-commit` and
  `--harness-commit` test other commits. `--engine-repo` and the like only name a local clone to copy the commits from.
  `--sources` takes the four commits of a selection ([above](#working-from-sibling-sources)) or of an earlier report.
- `mains-report.json` in the folder records the commits, each step and its result, and where the bundle's Python
  imports each package from. Every file of those packages is compared with the wheel built from the commit, and the
  source files with the commit, because the version alone does not tell a `main` from the last release.
- The check covers the platform it runs on, its Python wheels included; `--all-platforms` resolves the wheels of every
  platform, which shows an unmet requirement of another one. A release build refuses a table resolved for one platform.
  On Windows the tests that need a real Kit, Harness plugin or bundle are skipped. No archive is packed.
- An engine whose version lies outside `engine_range` or the Kit's own range is no failure: the copy follows it, and the
  report lists the ranges a release has to move under `release_ranges`.
- A failure that asks for another runtime, Node.js, Python or third-party version is fixed in this repository first.

### Engine and Kit built from git

A package under `builds` in `versions.lock.json` (`os-optics`, `os-optics-kit`, `os-optics-lens`) is installed from a
wheel built from the pinned commit instead of the published PyPI wheel: its version is the published one with the local
part `+git.<commit>` (for example `0.17.0+git.9509256`), and its SHA-256 is pinned in `builds.<name>.sha256`. No git
build is pinned in `packaging/constraints.txt` (delete the `os-optics-lens` line there to build Lens from git); the
wheel's own requirements must resolve to the pinned versions.

- **The supported way to make these wheels** is the `sources` command: on the Linux `sources` job of
  `.github/workflows/distribution.yml`, or locally with `--engine-repo`, `--kit-repo` and `--lens-repo` (clones that contain
  the pinned commits). It exports the commit with `git archive` with `core.autocrlf`, `core.eol` and attributes overridden,
  writes the local version into the version file (for the Kit also into `skills.json` and `cases.json`) byte for byte,
  and builds with the pinned backend from `packaging/build-constraints.txt` without build isolation. The same commit gives the same wheel on any machine.
- **A wheel built another way** (for example `pip wheel` in a Windows checkout, where Git may turn line endings into
  CRLF) has other bytes and so another SHA-256: the build, `lock-refresh` and the smoke test refuse it. Use the wheel
  that `sources` made, or rerun `sources`; never re-pin a hash to a wheel built outside it.
- **Checks:** the build refuses a wheel whose SHA-256, name or version differs from the lock; the bundle installs
  every Python package with `--require-hashes`; the smoke test compares the installed versions of the engine, Kit and
  Lens and the `--version` of `bin/os-optics` and `bin/os-optics-kit` exactly with the lock, and compares the installed
  engine Viewer assets with the shipped engine wheel (`engine-assets`). `build-info.json` records the asset digest.
- **From published wheels to the first git build:** a lock without `builds.<name>` hashes no build backend. Add the entry,
  then run `python tools/oso_bundle.py lock-refresh --wheels --only-backend --write` before `sources`.
- **Back to the published wheel:** delete `builds.<name>` (`builds.note` says how), then run
  `python tools/oso_bundle.py lock-refresh --wheels [--engine-wheel W] [--kit-wheel W] [--lens-wheel W] --write` (one
  wheel for each remaining git build; for Lens also restore its line in `packaging/constraints.txt` and run
  `lock-refresh --repo-files --write`), `python tools/oso_bundle.py notices --write` and `python tools/oso_bundle.py docs --write`:
  the PyPI rows of `wheels.<name>` come back, check-lock passes, and the build installs the published wheel by its
  pinned hashes. The generated limitations follow the engine the lock installs: a git build's
  `builds.os-optics.viewer_theme` when it declares one, else the published version, `wheels.os-optics`. os-optics
  0.18.0 and later theme the classic page's 3D scene (`ENGINE_VIEWER_THEME_SINCE` in `tools/oso_bundle.py`); with
  0.17.0 or earlier the limitations say that the scene keeps its own backdrop.
- **What differs from the published engine** is what `builds.os-optics.note` names. Measured for the pinned build on
  every Kit case: the results and targets are the same (`os-optics-kit cases verify --all` matches under both); the
  run records differ in the engine version and build id and, for a modulator element, in the model fidelity the git
  build states. A different commit needs its own comparison.
- **CI:** the ci workflow tests the packages a bundle of the same commit ships. With `builds.<name>` set, its `sources`
  job builds the pinned wheels exactly as the distribution workflow does (`tools/oso_bundle.py sources`), and the test
  job installs them with `packaging/constraints.txt`, then runs `oso_bundle.check_tested_packages`, which fails the job
  before any test runs unless the engine and Kit under test are the bundle's (the git build's local version and the
  lock's wheel). With no git build, the `sources` job is skipped and the test job installs the published wheels. A
  test job whose `sources` job failed or was skipped while the lock has a git build fails; it never passes on other
  packages.
- **A pinned commit must be pushed:** every build fetches `builds.<name>.commit` (and `harness.commit`) from the
  repository the lock names. A commit that exists only in a local clone cannot be fetched there, so CI's `sources` and
  test jobs fail (the message says the commit must be pushed) until it is pushed or the lock is re-pinned to a pushed
  commit. A local build can use a clone that has it (`--engine-repo`, `--kit-repo`, `--lens-repo`, `--harness-repo`). Any other fetch
  failure (network, proxy, access) is reported with git's own message and does not mean the pin is wrong.

### Versions, skill history and desktop candidates

- `product.version` is the candidate being built; `product.published` is the last published release (its tag, files,
  checksums and minimum systems). The README's download table is written from `product.published`, so a candidate never
  links to files that do not exist; check-lock requires the candidate to be newer than the published release. After a
  release is published, set `product.published` to it and run `docs --write`.
- `skill.released_history_sha256` lists only the skill digests of published releases;
  `skill.unreleased_history_sha256` lists earlier candidate digests that installed workspaces may still carry. A
  re-pin never marks its skill released: on the release commit, run
  `python tools/oso_bundle.py lock-refresh --mark-released --write`. A tag build (`check-lock --version v<version>`), a
  release-grade check or build (`check-lock --strict`, a build without `--dev`) and the draft release refuse a skill
  that is not marked released; dev builds do not.
- **Exercise the installed Windows app** on a branch with `gh workflow run distribution.yml --ref <branch> -f targets=win-x64 -f desktop_smoke=true`.
  For a full release rehearsal replace `-f targets=win-x64` with `-f release_grade=true`. The Windows runner installs
  the verified setup file from the same build and runs the pinned Harness behaviour smoke. Look for
  `desktop-smoke-evidence-win-x64-<attempt>` alongside the installer. This optional check requires a fresh Windows
  desktop build, so it cannot run on earlier bundles or a tag.
- **Unsigned desktop candidates** of Windows or macOS: dispatch the workflow (a dev run: `release_grade` off) with
  `desktop_candidates` (for example `win-x64,darwin-arm64`; the choices are the platforms with a desktop entry and a desktop host that
  `release.desktop` does not select). They are built by the same harness packaging step, with its toolchain
  preflight, from the dev portable archive (`OSO-<version>-dev-<target>...`), uploaded as `candidate-desktop-<target>`
  workflow artifacts and never added to a draft or release; the release selection does not change.
  `desktop-record --candidate` refuses a release-grade payload.
