# Upgrade and uninstall

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/upgrade-uninstall.md)

OS Optics is one portable folder. It installs nothing into the system: no installer, no service, no system-wide
settings. Its processes keep their settings, keys, caches, temporary files and logs under `data/` (or under
`OSO_DATA_DIR`, if you set it). The desktop app keeps them in a per-user folder instead (see
[The desktop app](#the-desktop-app)).

OS Optics never reads or changes a separate DeepSeek Harness installation: its runtime uses `data/dsh` and
`data/agents`, never `~/.dsh` or `~/.agents`, and starting, upgrading or deleting OS Optics leaves those folders as
they are.

## Before upgrading an offline installation

Automatic catalog checks and permitted 3D downloads are now on by default, even with a local model. Existing
`oso/lan-only` deployments stay offline. If you relied on the earlier default, create an empty `oso/offline`
in the target data folder before starting the new version. See [Offline mode](../install.md#catalog-access-and-offline-mode).

Keep the data folder, including `opensci/catalog/`, to retain verified models that may no longer be offered.
Importing settings into a fresh folder carries the offline preference but skips the catalog cache. Back up the
original folder before replacing it.

## Your data and the product's files

The data folder holds two kinds of files. Every place, project folders included, with its owner and what an upgrade
does with it: [Where your files are kept](workspace.md#where-your-files-are-kept) (`launch.sh --print-paths` prints it).

- **Yours.** Everything you create or change: API keys (`dsh/.credentials.yaml`), `dsh/.env`, the Models settings
  (`dsh/profiles/web/cordis.patch.yml`), sessions (`dsh/sessions/`, `dsh/storages/`, `dsh/attachments/`), your global
  instructions (`dsh/AGENTS.md`, `agents/AGENTS.md`), your skills (`dsh/skills/`, `agents/skills/`), other files under
  `dsh/` and `agents/`, your lens assets (`oso/lens/`), native materials (`oso/materials.json`),
  `oso/lan-model-hosts.txt`, `oso/lan-only`, `oso/offline`, your Kit settings (`oso/settings.json`), the workspace (`workspace/`, with its design tree in
  `workspace/.os-optics/`) and the logs. OS Optics never overwrites them, except the untouched files of the starter
  workspace described next.
- **The product's.** The workbench runtime of the `web` profile: `dsh/profiles/web/package.json`, its lockfile
  `pnpm-lock.yaml` and `dsh/profiles/web/node_modules/`. They belong to one version and the next version replaces them.
  A plugin you added to the `web` profile yourself lives in these files, so it is not carried over: the new version
  names it when it replaces them, and the import names it too. Add such plugins again after an upgrade. A profile you
  created yourself is yours: the import copies its plugin list (`package.json`, `pnpm-lock.yaml`) but not its installed
  plugins (`node_modules`), so install those again in the new version.

The starter workspace's own files in `workspace/` (`AGENTS.md`, `CLAUDE.md`, `README.md`, `requirements.txt`,
`.gitignore`, `.claude/`, `scripts/` and `schemas/`) work with one version of the Engine and the Kit. When a new version
starts with a data folder that has older ones, it updates those that are still exactly as OS Optics put them there and
keeps the old ones in `oso/backup/<n>/workspace/`; the start lists them. A file you changed or deleted stays as you
left it. If you changed `scripts/_common.py`, all of `scripts/` stays and no new
script is added, because the scripts depend on it.

The official `optical-design` skill is not in the data folder: it ships in `app/skills/` of the OS Optics folder and
comes with every new version. Older versions installed it in `data/agents/skills/optical-design`. A start moves an
unchanged copy from there to `data/oso/backup/<n>/` (`<n>` is a number), so the new version's official skill is used. A
copy you changed stays where it is, and each start says that it is used instead of the official skill; so does any
skill of yours under that name, also a flat `<name>.md` file or a linked folder. If the unchanged copy cannot be moved
(a file in use), it stays whole where it is, the start says so, and the next start tries again; so it does while
another start or a `--headless` run uses the data folder.

## Upgrade

1. Stop OS Optics (Ctrl+C in its console window, or close the window).
2. Extract the new version beside the old one, for example `C:\OSO\OSO-<new>-win-x64` next to
   `C:\OSO\OSO-<old>-win-x64`. Check its `.sha256` first.
3. Import your data from the old version, before or after the new version's first start:

   ```sh
   ./OSO-<new>-linux-x64/launch.sh --import-data ./OSO-<old>-linux-x64        # macOS: launch.command
   C:\OSO\OSO-<new>-win-x64\launch.cmd --import-data C:\OSO\OSO-<old>-win-x64
   ```

   `--import-data` takes the old OS Optics folder, its `data` folder, or the folder an old version used as
   `OSO_DATA_DIR`. It copies your files (the list above) into the new data folder, prints a short summary and exits;
   it does not start the workbench.
4. Start the new version and check that your models, skills and workspace are there.
   The Viewer shows a result of the old version as "not current" when the new version has another Engine, and does not
   draw its beam or count its targets as met. The run and its record are kept; recompute the design to see it again.
5. Delete the old folder once the new one works and the conversations you still need are continued in it (see
   [Older conversations](troubleshooting.md#after-an-import-older-conversations)). You can also
   delete `data/oso/backup/` (the replaced product files and retired official skills, and the copy of the workspace
   list for [going back](#going-back)) and `data/oso/i/` (the import folders, see below) once you no longer need them.

What the import does:

- A file the new data folder lacks is copied. An identical file is skipped.
- A default that the new version shipped and that you have not changed yet (`dsh/.env`, the Models settings,
  `oso/lan-model-hosts.txt`) is replaced by yours; the default is kept in `data/oso/i/<n>/r/`. An old file that is
  still the old version's own unchanged default (known when you import from the old OS Optics folder, whose
  `SHA256SUMS` lists what it shipped, its starter workspace's `AGENTS.md` and `scripts/` included; for the starter workspace also when you import from a data
  folder alone) is not imported, so an older default never replaces a newer one; the summary
  lists these files. `oso/lan-model-hosts.txt` replaces the new default only when it lists at least one host.
- Any other file that exists and differs is kept as it is, and the old copy is saved as `data/oso/i/<n>/c/<path>`. The
  summary lists these files. This way the new version's own workspace files win over the old ones: if you edited the
  workspace's `AGENTS.md` or `scripts/`, your edited copies are in `c/` and are no longer in effect; compare them with
  the new files and copy back what you need.
- The keys file (`dsh/.credentials.yaml`) is merged by name, because every start writes its own browser sign-in
  key into it: the API keys and the model sign-ins saved in the old folder that the new one lacks are added. The new
  folder's own sign-in keys stay. When a key or sign-in is in both with different values, the new folder's value stays,
  the old file is kept in `c/`, and the report names it (names only, never values).
- The design mode (Autonomous or User-Directed) is stored in one place, `oso/settings.json`. Earlier versions also
  kept it in the workbench's settings; a User-Directed choice found only there is moved into `oso/settings.json` once
  (at the first start of this version, or by the import). The import treats the mode as one decision: a folder that
  chose its own design mode (its `oso/settings.json` holds one, or cannot be read) keeps it, and the old folder's is
  not taken; a folder that never chose one, started or not, takes the mode the old folder ran. Other entries of the
  old `oso/settings.json` that the new one lacks are added; an entry the new one has with another value stays, and
  the old file is kept in `c/`. The summary and the report (`design_mode`) say which mode is in force, and from then
  on `oso/settings.json` alone decides it; Undo puts the file back.
- The workbench's workspace list (`dsh/storages/workspace.json`) names workspaces by their full path. The import
  merges the old list into the new one and renames the old folder's workspace, wherever it was (also before a move),
  to the new `data/workspace`; entries that then name the same folder become one, with all their conversations.
  Workspaces outside the data folder (`--workspace`) keep their path. A list in a format this version does not know
  is imported as a plain file, and the summary asks you to choose the workspace again. The record of design trees
  the launcher created (`oso/tree-stores.json`) moves the same way.
- The design tree (`workspace/.os-optics/`: the tree store, its events and the project's private skills) is imported as
  one unit, never merged file by file. When the new workspace has no design tree yet, or only the empty one that its
  first start created, the old tree is put in place whole (an empty one goes to `r/`). When the new workspace's tree
  already holds work, it stays as it is and the old tree is kept whole in `data/oso/i/<n>/c/workspace/.os-optics/`;
  the summary says so. The viewer's runtime folder `.os-optics/run/` is never imported. The Live history is added
  design by design to the new workspace's own (`.os-optics/live/designs/`), which stays: the old workspace's channel,
  and the channels that OS Optics 1.0 kept in the old data folder's cache (`xdg/cache/os-optics-kit/live/`, on
  Windows `localappdata/os-optics-kit/live/`) for the old workspace and the folders in it, also from before the old
  folder was moved (a channel whose `data/workspace` folder still exists at another place belongs to that other
  folder and is not added). A design the new workspace already has with other runs stays, and the old one is kept in
  `c/`; when two folders of the old workspace each have a design of the same name, the one changed last is added and
  the other is kept in `c/`; the Live history of folders outside the old workspace stays in the old folder. The
  summary names each of these. The
  records are copied as they are. They name a run by the full path it had in the old folder; the Live page finds it in
  `data/workspace/` under the same relative path. A tree counts as empty when it
  holds exactly what the launcher created, or only its `VERSION` file and SQLite databases without a design node (the
  launcher reads them without the Kit: an empty `nodes` table, or no rows at all); the store format is the Kit's, so
  anything else counts as work, and a replaced empty tree is kept in `r/` in any case.
- Links and junctions are never followed or imported, nor is a design tree that is a link; the summary names them
  (the report too), so you can copy what they point to by hand. The workbench's own links from a design's folder to
  `scripts/` and `schemas/` are not named: it makes them again when the design is worked on. Folders that only look like links to Windows, such as
  OneDrive Files-On-Demand or deduplicated folders, are imported as folders.
- SQLite sidecar files (`*-wal`, `*-shm`, `*-journal`) are never imported. A database whose log still holds data was
  not closed cleanly and is not imported (for the design tree: the whole tree); the summary names it. Start the old
  version once, stop it, and import again.
- The product's files, caches, logs and the old official skill (when unchanged) are never imported. Plugins you added
  to the old `web` profile are listed in the summary and the report: add them again. So are the profiles whose
  installed plugins (`node_modules`) were not imported.
- Every file is first copied to `data/oso/i/<n>/s/` (staging) and then moved into place;
  `data/oso/i/<n>/report.json` records what happened. The folder names are short so that paths stay within Windows'
  limit. If the import stops (a full disk, a file in use), run the same command again: it continues, and files already
  there are reported as present. Running it twice is safe. A file that cannot be moved aside is left as it is and the
  old copy goes to `c/`.
- The old folder is only read. The import refuses to run while either OS Optics is running (a workbench, or a
  `--headless` run of this version or later), when the folder is this OS Optics' own data folder, and when it is not an
  OS Optics folder.

### With `OSO_DATA_DIR`

If you keep your data elsewhere with `OSO_DATA_DIR`, the new version can use the same folder. At its first start it
replaces the product's files there with its own and moves the old ones to `<OSO_DATA_DIR>/oso/backup/<n>/`; your
files stay as they are, and the start lists what it moved and any plugins you added to the `web` profile. A product
file that is missing is put back at the next start. `oso/managed.json` records the version that did this; an
interrupted update, or one where a file was in use and stayed as it was, is completed at the next start, and nothing
changes while another start or a `--headless` run (of this version or later) uses the folder. The new files are all
copied (staged as `<name>.new-oso`) before any old one moves, and `node_modules` is swapped first; if copying fails (a
full disk) nothing changes, and if a file is in use it and the files after it stay as they are. Either way the start
goes on with the files it has, says so, and the next start tries again. Starts and imports take turns through
`oso/run/data.lock` (a lock left by a crash is removed when its process is gone or after three hours). Delete
`oso/backup/`
once the new version works. You can also give the new version a new, empty `OSO_DATA_DIR` and import the old one with
`--import-data`.

On Windows without long paths, a separate data folder must leave room below it for the deepest file the bundle puts
there and for its backup or staged copy (`oso/backup/<n>/`, `oso/i/<n>/s/`). The launcher works the limit out from
the bundle and refuses a longer folder with `WINDOWS_DATA_PATH_TOO_LONG`, naming both lengths; a short folder such as
`C:\OSO-data` always fits. Your conversations can lie deeper than that (see
[Windows paths](troubleshooting.md#windows-paths)); the import measures them before it copies anything.

### Copying by hand

If you cannot run the import, copy these from the old data folder into the new one before the new version's first
start:

| Path under `data/` | What it holds |
| --- | --- |
| `dsh/.credentials.yaml` | your API keys |
| `dsh/.env` | optional runtime settings |
| `dsh/profiles/web/cordis.patch.yml` | your Models settings |
| `dsh/sessions/`, `dsh/storages/`, `dsh/attachments/` | your workbench sessions |
| `dsh/AGENTS.md`, `agents/AGENTS.md` | your global instructions, if you wrote any |
| `dsh/skills/`, `agents/skills/` | your own skills (leave out `agents/skills/optical-design` unless you changed it) |
| `oso/materials.json` | your standalone native optical materials, if supplied |
| `oso/lens/` | your own lens records and indexes, if you keep any |
| `oso/lan-model-hosts.txt` | LAN model hosts that bypass the proxy |
| `oso/settings.json` | your saved Kit preferences, including design mode and Lens guidance |
| `workspace/` | your designs, runs, deliverables and design tree |

The desktop app keeps your files under its own data folder instead of `data/`: `%LOCALAPPDATA%\OS Optics` (Windows),
`~/Library/Application Support/OS Optics` (macOS) or `$XDG_DATA_HOME/os-optics` (Linux; by default
`~/.local/share/os-optics`). For example, its LAN model hosts are in `oso/lan-model-hosts.txt` there. To bring a
portable folder's files into it, use the import with `--desktop` ([The desktop app](#the-desktop-app)).

Keep the new version's `dsh/profiles/web/package.json`, `pnpm-lock.yaml` and `node_modules`: they belong to the new
workbench. A hand copy of `dsh/storages/` keeps the old workspace paths: in the workbench, use **Choose workspace**
and select the new `data/workspace`.

Versions up to 1.0 gave OS Optics' programs `data/home` as their home folder. Later versions use your own home folder
(see [Workspace layout](workspace.md#home-folder-and-data-folder)), so nothing is kept in `data/home` any more and the
import does not copy it. Copy by hand anything a program kept there that you need, such as `data/home/.opensci/`.

## The desktop app

The desktop app keeps its data in a folder of your user account, never inside the installed program, so an update or
uninstall leaves it alone:

| System | Data folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\OS Optics` |
| macOS | `~/Library/Application Support/OS Optics` |
| Linux | `$XDG_DATA_HOME/os-optics` (normally `~/.local/share/os-optics`) |

To take your work from a portable OS Optics folder into the desktop app, run the import with `--desktop` from the
portable folder of the same or a newer version, with the desktop app closed:

```sh
./OSO-<version>-linux-x64/launch.sh --import-data ./OSO-<old>-linux-x64 --desktop    # macOS: launch.command
C:\OSO\OSO-<version>-win-x64\launch.cmd --import-data C:\OSO\OSO-<old>-win-x64 --desktop
```

It imports into the desktop data folder (`--data-dir DIR` chooses another one) as described above: keys,
conversations, attachments, workspace, design tree, skills and your settings. The keys file stays readable by you
only. It also copies the web workbench's Models settings, default model and default preset into the desktop app's
settings (`dsh/profiles/desktop/cordis.patch.yml`), and takes the design mode as described above. A setting the desktop app already has with another
value stays as it is; the summary names it and the web workbench's value is saved in `oso/i/<n>/c/`. Settings that only
apply to the web workbench, such as where it listens, are not copied.

The portable folder is only read and keeps working: to go back, close the desktop app and start the portable folder.

## Going back

The old folder keeps working until you delete it: stop the new version and start the old one. The import did not
change it. With a shared `OSO_DATA_DIR`, versions from this one on put their own product files back at their start; for
an older version, first move the files under `oso/backup/<n>/` back to their places. The workspace's updated scripts
and instructions do not go back by themselves: copy the old ones from `oso/backup/<n>/workspace/`.

The workspace list needs one more step when you go back to OS Optics 1.2.0 or earlier on the same data folder (the
desktop app's, or a shared `OSO_DATA_DIR`). From this version on, the runtime stores the list in a newer format at
its first start (`dsh/storages/workspace.json`, version 3). 1.2.0 cannot read that format and then shows no
workspaces. Before that first start, the new version keeps a copy of the list in the old format,
`oso/backup/workspace-v2.json`, and says so. Each start that finds the list still in the old format refreshes that
copy, so it always holds the newest list 1.2.0 can read. To go back:

1. Close the new version.
2. Save a separate copy of the version 3 list (`dsh/storages/workspace.json`) for a later upgrade.
3. Copy `oso/backup/workspace-v2.json` over `dsh/storages/workspace.json` in the data folder.
4. Start the old version.

The copy holds the list as it was before the upgrade. Workspaces you added with the new version are not in it, but
their folders and conversations stay where they are. A conversation that you continued in the new version does not
open in 1.2.0, because the new runtime records a change that 1.2.0 does not know; 1.2.0 still lists it, and the new
version opens it again after you upgrade. A data folder that never had a list, or whose list was already in
the newer format, has no copy, and none is needed. Keep this file when you delete `oso/backup/` if you may still go
back. An import never copies it, and it is not part of any bundle.

## Uninstall

1. Stop OS Optics.
2. Copy anything you want to keep: your designs are in `data/workspace/` (or the folder you gave with `--workspace`),
   your keys in `data/dsh/.credentials.yaml`, your skills in `data/dsh/skills/` and `data/agents/skills/`.
3. Delete the OS Optics folder. If you set `OSO_DATA_DIR`, delete that folder too. For the desktop app, uninstall
   it, then delete its data folder ([The desktop app](#the-desktop-app)) if you do not keep your work.

There is no uninstaller and no entry under Windows **Apps** to remove, because nothing was installed. Your browser
may keep the workbench's site data for `127.0.0.1`; clear it in the browser's settings if you like.
