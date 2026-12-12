# Workspace layout

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/workspace.md)

The workspace is the folder the agent works in. On the first start OS Optics copies the starter workspace
(`workspace/` in the OS Optics folder) to `data/workspace`, and uses that folder from then on. On every start the launcher adds the workspace to the
workbench's workspaces before the browser opens, so a first start opens a session in it with the 3D viewer beside it;
later starts open the workspace you used last. Workspaces you added yourself stay as they are.

## Inside the workspace

| Path | What it holds |
| --- | --- |
| `deliverable/project.json` | the delivered design: the editable OS Optics Project with its requirements as targets |
| `deliverable/outcome.json` | the outcome: status (`DELIVERED`, `INFEASIBLE`, `BLOCKED`), every requirement with its value, unit, assessment and reason, the assumptions, the design-tree nodes and the evidence |
| `results/` | the runs of the engine (`results/runs/<name>/`), sweeps, optimization histories, plots and reports |
| `.os-optics/` | the design tree: every accepted design state, with its metrics and evidence; `.os-optics/run/viewer.json` is the 3D viewer's connection record |
| `scripts/` | helper scripts the agent uses (`evaluate.py`, `sweep.py`, `merit.py`, `post.py`, `outcome.py`) |
| `schemas/` | the schema of `outcome.json` |
| `AGENTS.md`, `CLAUDE.md` | the agent's working instructions (generated; edit `templates/workspace-instructions.md` in the os-optics-agent repository) |
| `requirements.txt` | the engine and design-tool versions this workspace was written for |
| `.os-optics-viewer-start.json` | the starter design the 3D viewer shows before the first delivery |

The 3D viewer shows `deliverable/project.json` once it exists, and the starter design before that.

## The OS Optics folder

| Path | What it holds |
| --- | --- |
| `launch.cmd`, `launch.sh`, `launch.command` | the launcher of the platform |
| `bin/` | `os-optics`, `os-optics-kit`, `os-optics-lens` with the bundled Python, for a terminal |
| `workspace/` | the starter workspace (copied, never changed) |
| `data/workspace/` | your workspace |
| `data/dsh/` | workbench settings, keys, sessions |
| `data/oso/logs/` | `viewer.log`, `workbench.log` |
| `data/oso/run/launcher.json` | the running start: address, sign-in link, viewer state |
| `runtime/`, `app/`, `plugins/`, `wheels/` | the bundled Node.js, Python, runtime, workbench plugin and Python packages |
| `SHA256SUMS`, `versions.lock.json`, `build-info.json` | checksums and the exact version of every component |

Full table and details: [docs/install.md](../install.md#folders).

## More than one workspace

`--workspace DIR` starts OS Optics on another folder. The launcher uses that folder as it is, so start each new
workspace as a copy of the starter workspace:

```sh
cp -R OSO-<version>-linux-x64/workspace ~/designs/collimator   # Windows: robocopy workspace D:\designs\collimator /E
./OSO-<version>-linux-x64/launch.sh --workspace ~/designs/collimator
```

One OS Optics folder runs one start at a time; stop it before switching workspaces.

## Opening a delivered design in a terminal

The tools in `bin/` work without the workbench and without a model, for example:

```sh
bin/os-optics-kit summary data/workspace/results/runs/<name>          # Windows: bin\os-optics-kit.cmd ...
bin/os-optics-kit view data/workspace/deliverable/project.json --evaluate
```

`view --evaluate` opens a local, read-only viewer in the browser and evaluates the Project once into a temporary
folder, without changing it. Press Ctrl+C to stop the viewer.
