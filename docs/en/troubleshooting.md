# Troubleshooting

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/troubleshooting.md)

When OS Optics cannot start, the console window prints three lines: what went wrong, what to try, and the technical
detail with an error code in brackets (for example `[WORKBENCH_FAILED]`), followed by the logs folder and any further
detail. On Windows the window then waits for a key, so the message stays readable. Look the code up below.

## First checks

- **Verify the files.** `launch.sh --check` (Linux), `launch.command --check` (macOS) or `launch.cmd --check`
  (Windows) compares every shipped file with `SHA256SUMS` and prints `"status": "OK"` or the files that are missing or
  changed. If any are, extract the archive again into a new folder.
- **Read the logs.** `data/oso/logs/viewer.log` (the 3D viewer) and `data/oso/logs/workbench.log` (the workbench).
  The sign-in token of the workbench is removed from the logs.
- **Messages in another language.** Portable bundle: set `OSO_LANG=en` or `OSO_LANG=zh-CN` before starting. Desktop
  app: choose the language in the app's Settings; its start-up and import messages follow it from the next start (an
  `OSO_LANG` set elsewhere does not apply to the desktop app).

## Start-up errors

| Code | What it means | What to try |
| --- | --- | --- |
| `IPV4_LOOPBACK_UNAVAILABLE` | the address `127.0.0.1` cannot be used | enable IPv4; allow `127.0.0.1` in the firewall or security software. An IPv6-only loopback is not supported |
| `WINDOWS_PATH_TOO_LONG` | the folder path is longer than this version allows; the message gives both lengths | extract the archive again into a short path such as `C:\OSO\`; see [Windows paths](#windows-paths) |
| `WINDOWS_EXTRACT_INCOMPLETE` | long paths are on, but the extraction left out the files whose paths were too long | extract again into a short path such as `C:\OSO\`; long paths do not help Windows' Extract All |
| `WINDOWS_DATA_PATH_TOO_LONG` | a separate data folder (`OSO_DATA_DIR`, `--data-dir`) is longer than this version allows; the message gives both lengths | choose a shorter folder, such as `C:\OSO-data` |
| `DESKTOP_DATA_IN_INSTALL` | the desktop app's data folder lies inside the installed program folder, which an update or uninstall replaces | leave the default data folder (see [Upgrade and uninstall](upgrade-uninstall.md#the-desktop-app)) or choose one outside the program folder |
| `IMPORT_PATH_TOO_LONG` | `--import-data` would create a path longer than Windows allows; nothing was copied | turn on Windows long paths (they do apply to the import), or move both folders to shorter paths, then import again |
| `WORKBENCH_PORT_BUSY` | no free local port after three tries | close programs you do not need or restart the computer |
| `WORKBENCH_FAILED` | the workbench process stopped during start | run `--check`; read `workbench.log`; extract again into a new folder |
| `STARTUP_TIMEOUT` | the viewer (120 s) or the workbench (90 s) did not become ready | start again (a first start, a slow disk or an antivirus scan can take longer); read the logs |
| `TREE_STORE` | the workspace's design history (`.os-optics/`) cannot be opened or created | make sure the workspace folder is yours and writable; a workspace from a newer version needs that version |
| `VIEWER_*`, `VIEW_*` | the 3D viewer did not start or failed its identity check | start again; check that the workspace folder is yours and writable; read `viewer.log` |
| `EMBED_*` | the 3D viewer could not open its private local connection | allow `127.0.0.1` in the firewall or security software |
| `DATA_FOLDER` | nothing can be written to the data folder: its drive is not connected, it is read-only or belongs to somebody else, or its disk is full | connect the drive, make the folder yours and writable, or free space. `OSO_DATA_DIR` or `--data-dir`, when used, says where it is |
| `WORKSPACE_MISSING` | the folder given with `--workspace` is not there: moved, renamed, deleted, or on a drive that is not connected | connect the drive, or name the folder's new place. For a new, empty workspace in the old place, create the folder first |
| `MISSING_FILE` | a program or file of OS Optics is missing | run `--check`; extract the whole archive again into a new folder |
| `OS_ERROR` | a file or folder could not be read or written | check that the OS Optics folder and the workspace are yours, writable and not on a full disk |

Messages printed before the Python launcher starts:

| Message | What to try |
| --- | --- |
| the bundled Python is missing | the archive was not extracted completely: extract the whole archive again (on Windows with Windows' own extractor or 7-Zip, into a short path) |
| glibc ... is too old / does not use glibc | Linux needs glibc 2.28 or newer (RHEL 8, Debian 10, Ubuntu 20.04 or newer); CentOS 7 class systems are not supported |
| macOS ... is too old | update to macOS 13.5 or newer |

## Windows paths

Windows programs that do not use long paths stop at 260 characters (`MAX_PATH`) for a whole file path. Windows'
own **Extract All** and Command Prompt are such programs. The limit for the OS Optics folder is therefore 259 less the
longest path inside the bundle, which the build measures (`max_relative_path` in `build-info.json`; a deepest path
of 178 characters, for example, leaves a folder of at most 80 characters). The message names the limit of your version.

- **Extract All proposes a nested folder.** For `OSO-<version>-win-x64.zip` it proposes
  `C:\Users\<you>\Downloads\OSO-<version>-win-x64`, and the archive's own folder goes inside it. Choose a short
  folder such as `C:\OSO\` in the dialog instead.
- **Long paths (`LongPathsEnabled`) help only programs that use them.** The bundled Python and Node.js do; Extract All
  and Command Prompt do not. With long paths on, the launcher accepts a longer folder only when every file is there;
  if Extract All left some out, the start stops with `WINDOWS_EXTRACT_INCOMPLETE`. 7-Zip can extract into a long
  folder.
- **The import counts your own files too.** The workbench stores each conversation in a folder named after the
  workspace's full path, so a long folder counts twice. If `--import-data` stops with `IMPORT_PATH_TOO_LONG`, turn on
  long paths (the import uses the bundled Python, for which they work) or use shorter folders.

## After an import: older conversations

Each conversation remembers the folder it started in, and the workbench does not change that record. An import
therefore copies the older conversations as they are and, when OS Optics starts, continues each one that was started in
the older folder in this workspace: a new conversation that carries the whole history and goes on with the same
requirement and solution. **Continue here** does the same for one that was not continued. The older folder is only read;
keep it until the first start after the import, which reads there what each conversation worked on.

- **"... conversations were copied but no workspace lists them here"**, or **"... were started outside the older
  workspace".** They were started in another folder, for example in the OS Optics folder around `data/`. In a new data
  folder the workbench lists them under that folder if it still exists. To continue them in this workspace, import
  again and name that folder:

  ```sh
  ./launch.sh --import-data OLD_FOLDER --import-conversations-from FOLDER
  ```

  Repeat the option for more folders, and add `--desktop` for the desktop app. FOLDER does not have to exist any more:
  only the history is carried over, and OS Optics gets no access to the folder.
- **"... conversations of the older folder were left out".** The workbench reads its conversations as one store, and a
  single log it cannot load would leave the sidebar empty. The import leaves such logs out, so everything else works.
  Copies are in `data/oso/i/<n>/c/dsh/sessions/`, and `sessions_left_out` in `data/oso/i/<n>/report.json` gives the
  reason for each (`encoding`: not compressed; `header`: damaged; `identity`, `version`, `layout`, `duplicate`: not
  stored where or as its content says; `unreadable`: the system refused to read it).
- **The sidebar is empty and the workspace selector keeps loading** after an import with an earlier version: such a
  log was imported. Undo that import, then import again with this version.

## The 3D viewer is off

A warning such as *"the 3D viewer is off for this session because the parent folder ... belongs to another user"*
(`EMBED_ENDPOINT_UNPROTECTED`) means OS Optics was extracted under a folder that other users can change, so the viewer
cannot keep its connection details private. Everything else works. Move the OS Optics folder (and your workspace, if
it is elsewhere) into a folder only you own, such as your home folder, and start again. If the warning says that
other users can change the OS Optics folder itself, move it before you continue: they could change the programs it
runs.

## Windows

- **SmartScreen** stops `launch.cmd`: choose **More info -> Run anyway**, or before extracting right-click the `.zip`
  -> **Properties** -> **Unblock**.
- **The window closes at once.** After a plain double-click start (no arguments) it now stays open after an error
  until you press a key. To read the output of a start that did not fail, start `launch.cmd` from a Command Prompt.
- A start with any argument (such as `--headless` or `--check`) never waits, so scripts are not blocked. Set
  `OSO_NO_PAUSE=1` to stop a double-click start from waiting too.

## macOS

- *"cannot be opened because the developer cannot be verified"*: Control-click `launch.command`, choose **Open**, then
  **Open** again. On macOS 15 and later allow it in **System Settings -> Privacy & Security -> Open Anyway**.
- The first start clears the download quarantine of the OS Optics folder itself; this is expected.

## The browser

- **The browser did not open.** The console prints the address. With `--no-browser` (for example on a server) it
  prints the address without the sign-in token; the full sign-in link is in `data/oso/run/launcher.json`. On a server
  without a desktop, forward the port: `ssh -L <port>:127.0.0.1:<port> host`.
- **"already running from this folder".** OS Optics runs once per folder; starting it again opens the running
  workbench, after waiting for one that is still starting. If the earlier start crashed, the stale record is detected
  and a new start begins.
- **"the workbench could not open the workspace ... by itself".** OS Optics runs, but the workbench did not get the
  workspace. In the workbench, use **Choose workspace** and select the folder the message names (normally
  `data/workspace`); read `workbench.log`.

## Model problems

| What you see | What to try |
| --- | --- |
| `MISSING_CREDENTIAL` | the key of the selected model is not stored: enter it again in **Settings -> Models** |
| `No API key for provider` | a custom model API needs a key even when the server checks none: enter any non-empty placeholder |
| the model answers but never uses tools, or stops after one step | enable tool calling on the server (vLLM `--enable-auto-tool-choice --tool-call-parser ...`, SGLang `--tool-call-parser ...`) |
| long sessions fail or forget the beginning | the context window entered is larger than the server's: enter the server's real context length; start Ollama with `OLLAMA_CONTEXT_LENGTH` |
| a LAN model cannot be reached behind a proxy | a public host name is not bypassed automatically: add it to `data/oso/lan-model-hosts.txt` (desktop app: `oso/lan-model-hosts.txt` in its data folder, `%LOCALAPPDATA%\OS Optics`, `~/Library/Application Support/OS Optics` or `$XDG_DATA_HOME/os-optics`, normally `~/.local/share/os-optics`) and restart OS Optics |
| the cloud provider cannot be reached | check your proxy settings (`HTTPS_PROXY`); OS Optics keeps them for internet destinations |

More: [Model configuration](models.md).

## The design result

- **`INFEASIBLE` or `BLOCKED` is a result, not a crash.** `deliverable/outcome.json` names each unmet requirement with
  its best value and the reason; the best design and its runs are kept. Relax the limits that the outcome names, or
  give the agent what it lacked, and submit a new brief.
- **A value is `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` or `PARTIAL`.** These are not passes: the engine could not
  confirm the requirement with its models. See [Known limitations](limitations.md).

## Reporting a problem

Include the error code, the three message lines, `data/oso/logs/*.log`, the output of `--check` and `build-info.json`.
Do not include `data/dsh/.credentials.yaml` or `data/dsh/.env`: they hold your keys.
