# Upgrade and uninstall

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/upgrade-uninstall.md)

OS Optics is one portable folder. It installs nothing into the system: no installer, no service, no system-wide
settings. Its processes keep their settings, keys, caches, temporary files and logs under `data/` (or under
`OSO_DATA_DIR`, if you set it).

## Upgrade

1. Stop OS Optics (Ctrl+C in its console window, or close the window).
2. Extract the new version beside the old one, for example `C:\OSO\OSO-<new>-win-x64` next to
   `C:\OSO\OSO-<old>-win-x64`. Check its `.sha256` first.
3. Before the first start of the new version, copy these from the old `data/` folder into the new `data/` folder:

   | Path under `data/` | What it holds |
   | --- | --- |
   | `dsh/.credentials.yaml` | your API keys |
   | `dsh/.env` | optional runtime settings |
   | `dsh/profiles/web/cordis.patch.yml` | your Models settings |
   | `dsh/sessions/`, `dsh/storages/` | your workbench sessions |
   | `oso/lan-model-hosts.txt` | LAN model hosts that bypass the proxy |
   | `workspace/` | your designs, runs and deliverables |

   Keep the new version's `dsh/profiles/web/package.json` and `node_modules`: they belong to the new workbench.
4. Start the new version and check that your models, sessions and workspace are there.
5. Delete the old folder once the new one works.

If you keep your data elsewhere with `OSO_DATA_DIR`: a start copies into that folder only the files it does not hold
yet, so the workbench files the old version put there would stay. Give the new version a new, empty `OSO_DATA_DIR`
and copy the items of the table into it before its first start.

## Uninstall

1. Stop OS Optics.
2. Copy anything you want to keep: your designs are in `data/workspace/` (or the folder you gave with `--workspace`),
   your keys in `data/dsh/.credentials.yaml`.
3. Delete the OS Optics folder. If you set `OSO_DATA_DIR`, delete that folder too.

There is no uninstaller and no entry under Windows **Apps** to remove, because nothing was installed. Your browser
may keep the workbench's site data for `127.0.0.1`; clear it in the browser's settings if you like.
