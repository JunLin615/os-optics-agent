# Upgrade and uninstall

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/upgrade-uninstall.md)

OS Optics is one portable folder. It installs nothing into the system: no installer, no service, no system-wide
settings. Its processes keep their settings, keys, caches, temporary files and logs under `data/` (or under
`OSO_DATA_DIR`, if you set it).

OS Optics never reads or changes a separate DeepSeek Harness installation: its runtime uses `data/dsh` and
`data/agents`, never `~/.dsh` or `~/.agents`, and starting, upgrading or deleting OS Optics leaves those folders as
they are.

## Your data and the product's files

The data folder holds two kinds of files.

- **Yours.** Everything you create or change: API keys (`dsh/.credentials.yaml`), `dsh/.env`, the Models settings
  (`dsh/profiles/web/cordis.patch.yml`), sessions (`dsh/sessions/`, `dsh/storages/`, `dsh/attachments/`), your global
  instructions (`dsh/AGENTS.md`, `agents/AGENTS.md`), your skills (`dsh/skills/`, `agents/skills/`), other files under
  `dsh/` and `agents/`, `oso/lan-model-hosts.txt`, the workspace (`workspace/`, with its design tree in
  `workspace/.os-optics/`) and the logs. OS Optics never overwrites them.
- **The product's.** The workbench runtime of the `web` profile: `dsh/profiles/web/package.json`, its lockfile
  `pnpm-lock.yaml` and `dsh/profiles/web/node_modules/`. They belong to one version and the next version replaces them.

The official `optical-design` skill is not in the data folder: it ships in `app/skills/` of the OS Optics folder and
comes with every new version. Older versions installed it in `data/agents/skills/optical-design`. A start moves an
unchanged copy from there to `data/oso/backup/<time>/`, so the new version's official skill is used. A copy you
changed stays where it is, and each start says that it is used instead of the official skill.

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
4. Start the new version and check that your models, sessions, skills and workspace are there.
5. Delete the old folder once the new one works.

What the import does:

- A file the new data folder lacks is copied. An identical file is skipped. A default that the new version shipped and
  that you have not changed yet (`dsh/.env`, the Models settings, `oso/lan-model-hosts.txt`) is replaced by yours; the
  default is kept in `data/oso/imports/<time>/replaced/`.
- Any other file that exists and differs is kept as it is, and the old copy is saved as
  `data/oso/imports/<time>/conflicts/<path>`. The summary lists these files. This way the new version's own workspace
  files (`AGENTS.md`, `scripts/`) win over the old ones, and your old copies stay available.
- The product's files, caches, logs and the old official skill (when unchanged) are never imported.
- Every file is first copied to `data/oso/imports/<time>/staging` and then moved into place;
  `data/oso/imports/<time>/report.json` records what happened. If the import stops (a full disk, a file in use), run
  the same command again: it continues, and files already there are reported as present. Running it twice is safe.
- The old folder is only read. The import refuses to run while either OS Optics is running, when the folder is this
  OS Optics' own data folder, and when it is not an OS Optics folder.

### With `OSO_DATA_DIR`

If you keep your data elsewhere with `OSO_DATA_DIR`, the new version can use the same folder. At its first start it
replaces the product's files there with its own and moves the old ones to `<OSO_DATA_DIR>/oso/backup/<time>/`; your
files stay as they are. `oso/managed.json` records the version that did this, and an interrupted update is completed
at the next start. You can also give the new version a new, empty `OSO_DATA_DIR` and import the old one with
`--import-data`.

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
| `oso/lan-model-hosts.txt` | LAN model hosts that bypass the proxy |
| `workspace/` | your designs, runs, deliverables and design tree |

Keep the new version's `dsh/profiles/web/package.json`, `pnpm-lock.yaml` and `node_modules`: they belong to the new
workbench. Neither the import nor this table covers files that a third-party program keeps in `data/home`; copy those
by hand if you need them.

## Going back

The old folder keeps working until you delete it: stop the new version and start the old one. The import did not
change it. With a shared `OSO_DATA_DIR`, versions from this one on put their own product files back at their start; for
an older version, first move the files under `oso/backup/<time>/` back to their places.

## Uninstall

1. Stop OS Optics.
2. Copy anything you want to keep: your designs are in `data/workspace/` (or the folder you gave with `--workspace`),
   your keys in `data/dsh/.credentials.yaml`, your skills in `data/dsh/skills/` and `data/agents/skills/`.
3. Delete the OS Optics folder. If you set `OSO_DATA_DIR`, delete that folder too.

There is no uninstaller and no entry under Windows **Apps** to remove, because nothing was installed. Your browser
may keep the workbench's site data for `127.0.0.1`; clear it in the browser's settings if you like.
