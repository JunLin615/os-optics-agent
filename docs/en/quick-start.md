# Quick Start

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/quick-start.md)

OS Optics Agent is an optical design agent that runs on your computer. You describe the optical system you need in a
short brief; the agent designs it with the bundled optical engine and design tools, verifies it and delivers an
editable Project with its evidence, or explains why the requirements cannot be met. This page takes you from the
download to the first design. The full installation guide is [docs/install.md](../install.md).

## 1. Download and check

Download the archive for your platform (the table below names each one) from the [latest release](https://github.com/JunLin615/os-optics-agent/releases/latest) and its `.sha256` file. On the release page, the files are listed under **Assets** at the bottom; click a file name to download it. Check the archive
before extracting it: `sha256sum -c` (Linux), `shasum -a 256 -c` (macOS) or `Get-FileHash` in PowerShell (Windows).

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

## 2. Extract

Extract the archive into a folder that belongs to you. The bundled runtime needs no system-wide install.
OS Optics checks catalogs and retrieves permitted 3D models on demand. For an offline first run, create
`data/oso/offline` as an empty file before launching. See [Offline mode](../install.md#catalog-access-and-offline-mode).

- **Windows:** extract into a short folder such as `C:\OSO\`; the launcher names the limit if the path is too long.
  Long paths do not help Windows' Extract All.
- **Linux:** `tar -xzf OSO-<version>-linux-x64.tar.gz`
- **macOS:** `tar -xzf OSO-<version>-darwin-arm64.tar.gz` in Terminal, or open the archive in Finder.

## 3. Start

| Platform | Start |
| --- | --- |
| Windows | double-click `launch.cmd` (SmartScreen may ask: **More info -> Run anyway**) |
| Linux | `./OSO-<version>-linux-x64/launch.sh` |
| macOS | open `launch.command` (the first time: Control-click -> **Open**, see [Gatekeeper](../install.md#macos-and-gatekeeper)) |

The console window shows what OS Optics is doing, one line per step:

```
-> Checking this computer (IPv4 loopback 127.0.0.1)...
-> Preparing the data folder: .../data
-> Starting the 3D viewer...
-> Starting the workbench (the first start can take a minute)...
-> Opening the workbench in your browser...
```

The workbench then opens in your browser: the conversation with the 3D viewer beside it. Every conversation opens
there ([Workspace layout](workspace.md#the-workbench)). Keep the console window open
while you work: closing it, or pressing Ctrl+C in it, stops OS Optics. If something goes wrong, the window says what
happened and what to try (on Windows it stays open until you press a key); see
[Troubleshooting](troubleshooting.md).

The messages follow your system language (English or Simplified Chinese). To choose, set `OSO_LANG=en` or
`OSO_LANG=zh-CN` before starting. That variable is for the portable bundle: the desktop app's own messages (start-up
errors, the results of an import and its undo) follow the language chosen in the app's Settings, from the next start
after a change, and an `OSO_LANG` set elsewhere does not change them.

The desktop app shows its welcome window until you press **Get started** once; later starts open the workbench
directly.

## 4. Connect a model

OS Optics needs a language model. In the workbench open **Settings -> Models** and add one of:

- a DeepSeek API key,
- a third-party model provider from the built-in list, with its API key,
- a custom model API: a model server on this computer (for example Ollama or vLLM) or on your local network.

Details for each case: [Model configuration](models.md).

## 5. Submit a brief

Type or paste an optical design brief into the workbench and send it. State the source (wavelength, beam size), what
the system must achieve with numbers and tolerances, and the limits (number of lenses, length, apertures, glasses).
Ready-to-paste briefs are in [Examples](examples.md).

The agent then works on its own until it finishes: it never asks a question, and nobody needs to approve anything.
Where the brief leaves a choice open, it decides and records the choice as an assumption. While it works it writes
short progress updates in the conversation, in your language: what it found and what it does next. The viewer's Live
page shows this conversation's results only; until the first one arrives it says it is waiting for this design's
first visualization.

## 6. Review the result

The run ends with one of three outcomes:

| Outcome | Meaning |
| --- | --- |
| `DELIVERED` | the design meets every requirement in a current run of the engine |
| `INFEASIBLE` | physics or the brief's own limits rule out a requirement; the best design is kept |
| `BLOCKED` | a capability the work needs is missing; the best design so far is kept |

The files are in the workspace (by default `data/workspace` inside the OS Optics folder): the editable design in
`deliverable/project.json`, the outcome with every requirement's value in `deliverable/outcome.json`, and the runs,
plots and reports under `results/`. The 3D viewer shows the delivered design. See [Workspace layout](workspace.md).

When the work was organised as a team or tried several design routes, the outcome also says whether independent
optical and mission reviews covered it (`review` in `outcome.json`: `REVIEWED`, `PARTIAL`, `UNREVIEWED`, ...), apart
from the physical results above. A part that no review covered is named as unreviewed scope, never passed off as
reviewed, and never changes the outcome itself.

A `DELIVERED` design is verified against the engine's models, not certified for manufacture: read
[Known limitations](limitations.md) before you build it.

## 7. Stop

Press Ctrl+C in the console window, or close it. Starting `launch` again while OS Optics runs from the same folder
only opens the workbench again.

## More

- [Model configuration](models.md) · [Examples](examples.md) · [Troubleshooting](troubleshooting.md)
- [Upgrade and uninstall](upgrade-uninstall.md) · [Known limitations](limitations.md) · [Workspace layout](workspace.md)
- [Optics glossary](glossary.md) · [Full installation guide](../install.md)
