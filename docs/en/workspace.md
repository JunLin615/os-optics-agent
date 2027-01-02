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
| `deliverable/outcome.json` | the outcome: status (`DELIVERED`, `INFEASIBLE`, `BLOCKED`), every requirement with its value, unit, assessment and reason, the assumptions, the design-tree nodes, the evidence and, apart from them, the independent reviews' status (`review`) |
| `results/` | the runs of the engine (`results/runs/<name>/`), sweeps, optimization histories, plots and reports |
| `.os-optics/` | the design tree: every accepted design state, with its metrics and evidence; `.os-optics/run/viewer.json` is the 3D viewer's connection record; `.os-optics/skills/` holds the project's private skills; `.os-optics/team/` is the design team's record (below) |
| `scripts/` | helper scripts the agent uses (`evaluate.py`, `sweep.py`, `merit.py`, `post.py`, `outcome.py`) |
| `schemas/` | the schema of `outcome.json` |
| `AGENTS.md`, `CLAUDE.md` | the agent's working instructions (generated; edit `templates/workspace-instructions.md` in the os-optics-agent repository) |
| `requirements.txt` | the engine and design-tool versions this workspace was written for |
| `.os-optics-viewer-start.json` | the starter design the 3D viewer shows before the first delivery |

The 3D viewer shows `deliverable/project.json` once it exists, and the starter design before that.

## The workbench

Every conversation opens in the OS Optics workbench: the conversation with the 3D viewer beside it. A new session, a
session picked in the sidebar or in the history, a reload and a restart all land there; there is no separate OS Optics
entry in the sidebar. The view you pick in the workbench header (**Command Center**, the default; **Engineering
View**; **Chat Only**, which closes the viewer) is kept for each workspace.

A project folder you add from the sidebar gets its own 3D viewer by itself while a window shows one of its
conversations in **Command Center** or **Engineering View**; there is nothing to start and no need to go back to the
OS Optics workspace. The pane says "Starting the 3D Viewer for this project…" until it is ready. It keeps that
folder's design tree in `.os-optics/` (the viewer's starter design goes to `.os-optics/run/viewer-home.json`, never
next to your files). At most three projects have a viewer at a time; one stops when no window has shown it for two
minutes, at once when you switch to **Chat Only**, and all of them when OS Optics quits. A whole drive, your home
folder, a folder of OS Optics itself or a folder others can change gets no viewer; the pane says why and what to do.

The viewer's Live page shows the results of the conversation you are in, those of the helpers it started included.
A new conversation shows "Waiting for this design's first visualization" until its first result arrives; it never
shows another conversation's result as its own. Results of other conversations in the same workspace stay reachable
as tabs marked "From another conversation", and one you hold on the stage carries the banner "Reference result, not
this design"; results published outside a conversation (from a terminal, for example) are marked "Not linked to a
conversation". When a conversation continues another one's design, the design becomes its own and the earlier
versions are marked "earlier conversation". With a design tool too old to tell conversations apart, the workbench
header says "Live shows every design in this workspace".

## The OS Optics folder

| Path | What it holds |
| --- | --- |
| `launch.cmd`, `launch.sh`, `launch.command` | the launcher of the platform |
| `bin/` | `os-optics`, `os-optics-kit`, `os-optics-lens` with the bundled Python, for a terminal |
| `workspace/` | the starter workspace (copied, never changed) |
| `data/workspace/` | your workspace |
| `data/dsh/` | workbench settings, keys, sessions; `data/dsh/skills/` holds your own skills |
| `data/agents/skills/` | your own skills too (empty when shipped) |
| `data/oso/logs/` | `viewer.log`, `workbench.log`, `python-caches.log` |
| `data/oso/run/launcher.json` | the running start: address, sign-in link, viewer state |
| `data/oso/run/viewer-requests.json`, `viewer-status.json` | the projects whose 3D viewer the workbench shows, and their viewers' state |
| `app/skills/` | the official skills (`optical-design`), replaced by every new version |
| `runtime/`, `app/`, `plugins/`, `wheels/` | the bundled Node.js, Python, runtime, workbench plugin and Python packages |
| `SHA256SUMS`, `versions.lock.json`, `build-info.json` | checksums and the exact version of every component |

Full table and details: [docs/install.md](../install.md#folders).

## Home folder and data folder

OS Optics' programs see your own home folder (`~`, `%USERPROFILE%`), so the workbench's **Choose workspace** starts
there, a path such as `~/designs/collimator` means your folder, and the agent's terminal uses your own git settings
and fonts. Everything that is OS Optics' own state stays in the data folder, named one by one: the workbench's
settings, keys and conversations (`data/dsh`, `data/agents`), the caches and temporary files, npm's settings, the
design tool's settings and skills. Your own pip settings are not read. A separate DeepSeek Harness installation
(`~/.dsh`, `~/.agents`) is never read as OS Optics' own settings (but see
[a home folder that is a git repository](#a-home-folder-that-is-a-git-repository)), and neither are other agents'
settings: the workbench's "import MCP servers" (Connectors) looks for Claude
Code's and Codex's settings in empty folders of the data folder (`data/oso/foreign`), not in `~/.claude.json` or
`~/.codex`. A `claude` or `codex` command run in the agent's terminal therefore also starts without your settings. Two things are shared with programs outside OS Optics: an OpenSci sign-in token (`~/.opensci/token`), and
on macOS the font cache of the office document preview (`~/Library/Caches/libreoffice-kit`). Versions up to 1.0 used
`data/home` as the home folder instead.

The data folder is `data/` in the OS Optics folder, the folder `OSO_DATA_DIR` names, or, for the desktop app, a
per-user folder outside the installed program (see [Upgrade and uninstall](upgrade-uninstall.md#the-desktop-app)).
Python's compiled code comes with OS Optics, so its commands start fast from the first one and write nothing beside the
program files; Python therefore does not notice an edit of a `.py` file under `runtime/`. After the first start of a
version OS Optics saves Matplotlib's font list (`mpl`) in the background, because the agent's commands may read it but
not write it; deleting that folder is safe, the next start fills it again. After installing a font, restart OS Optics
so that figures can use it.

## Where your files are kept

Every file of yours has one place, either in the data folder (`data/` in the OS Optics folder, the folder
`OSO_DATA_DIR` names, or the desktop app's per-user folder) or in a project folder. The tables give the paths below
those folders. **Owner** says who keeps the file: you, the agent on your behalf (it is yours just the same), or
OS Optics itself. **On upgrade** says what a new version does with it; "imported" means that `--import-data` copies it
from an older data folder ([Upgrade and uninstall](upgrade-uninstall.md)). `launch.sh --print-paths` (`launch.cmd`,
`launch.command`) prints the same table as JSON with every path in full; with `--workspace DIR` it also lists that
project's folders and, for each skill name, the skill that is used there and the ones it hides (only skills whose
`SKILL.md` frontmatter has a `name` and a `description`, as the runtime loads them). It changes nothing.

<!-- user-space -->
In the data folder, shared by every project you open with this OS Optics:

| What | Where, under the data folder | Owner | On upgrade | Read by |
| --- | --- | --- | --- | --- |
| Settings | `dsh/.env`, `dsh/profiles/<profile>/cordis.patch.yml` (Models), `oso/settings.json` (design mode and Lens guidance), `oso/lan-model-hosts.txt`, `oso/lan-only`, `oso/offline` | you | kept, imported | the workbench |
| API keys and sign-ins | `dsh/.credentials.yaml` | you | kept, imported | the workbench |
| Memory | `dsh/AGENTS.md`, `agents/AGENTS.md`: your global instructions, which every session in every project receives | you | kept, imported | the workbench |
| Skills | `dsh/skills/`, `agents/skills/`; `os-optics-kit team skill new --scope user` writes to `dsh/skills/` | you | kept, imported | the workbench |
| Tools | `dsh/skills/<name>/`: a script or program kept in a skill's folder, whose `SKILL.md` says when and how to run it | you | kept, imported | the workbench |
| Workflows | `dsh/skills/<name>/SKILL.md`: a procedure you reuse, written as a skill | you | kept, imported | the workbench |
| Native optical materials | `oso/materials.json` | you | kept, imported | `os-optics-kit` |
| Lens assets | `oso/lens/`: your own lens records and the indexes you build from them with `os-optics-lens`; pass one with `--index` (or `OS_OPTICS_LENS_INDEX` set in that command: a value from the shell that starts OS Optics is not passed on). Create the folder when you first need it | you | kept, imported | `os-optics-lens` |
| Sessions | `dsh/sessions/`, `dsh/storages/`, `dsh/attachments/` | you | kept, imported | the workbench |
| Projects | `workspace/` (the data folder's own workspace), `dsh/storages/workspace.json` (every project folder the workbench has opened; other project folders stay where you keep them) | you | kept, imported | the workbench |
| Design bindings | `oso/designs/bindings.json`: which conversation works on which design | OS Optics | kept; made again after an import | the workbench |
| Logs | `oso/logs/` | OS Optics | kept, not imported | — |
| Backups | `oso/backup/`, `oso/i/`: what a refresh, a retired skill or an import set aside | OS Optics | kept, not imported; delete them once the new version works | — |
| OS Optics' records | `oso/managed.json`, `oso/state.json`, `oso/tree-stores.json`, `oso/workspace-locations.json`, `oso/python-caches.json`: what the data folder received, the workbench's last port, the design trees the launcher created, where the data folder's workspace has been, which Python caches were filled | OS Optics | kept, not imported; OS Optics rewrites them as needed | — |
| Workbench runtime | `dsh/profiles/web/package.json`, `dsh/profiles/web/pnpm-lock.yaml`, `dsh/profiles/web/node_modules/` | OS Optics | replaced; the old copies go to `oso/backup/<n>/` | the workbench |
| Caches and working state | `tmp/`, `mpl/`, `pyc/`, `xdg/`, `appdata/`, `localappdata/`, `oso/run/`, `oso/foreign/`, `opensci/catalog/` | OS Optics | not imported. Back up `opensci/catalog/` to retain downloaded models | — |

In the OS Optics folder, replaced as a whole by every version:

| What | Where, under the OS Optics folder | Owner | On upgrade | Read by |
| --- | --- | --- | --- | --- |
| Official skills | `app/skills/` (`optical-design`) | OS Optics | replaced | the workbench |
| Official lens index | `runtime/` (the index inside the bundled `os-optics-lens`) | OS Optics | replaced | `os-optics-lens` |

In each project folder (a workspace; the folder that holds `.git`, else the folder itself; the rows read by every
agent tool use the folder that holds `.git` even when that is your home folder, see below):

| What | Where, under the project folder | Owner | On upgrade | Read by |
| --- | --- | --- | --- | --- |
| Instructions | `AGENTS.md`, `CLAUDE.md` | OS Optics (your edits stay) | updated only where unchanged, in the data folder's workspace | every agent tool |
| Shared skills | `.dsh/skills/`, `.agents/skills/` | you | kept | every agent tool, a plain DeepSeek Harness included |
| Private skills | `.os-optics/skills/` | the agent, or you | kept | OS Optics only |
| Task skills | `.os-optics/team/skills/`, `.os-optics/designs/<name>/team/skills/` (a design's own) | the agent | kept | `os-optics-kit team` |
| Memory | `.os-optics/team/`, `.os-optics/designs/<name>/team/`: the design team's record (your request word for word, criteria, decisions, routes, reviews, lessons) | the agent | kept | `os-optics-kit team` |
| Tools | `.os-optics/skills/<name>/`: a script kept in a private skill's folder | the agent, or you | kept | OS Optics only |
| Workflows | `.os-optics/skills/<name>/SKILL.md`: a procedure for this project, written as a private skill | the agent, or you | kept | OS Optics only |
| Design tree | `.os-optics/`: every accepted design state with its metrics and evidence | the agent | kept | `os-optics-kit`, the 3D viewer |
| Lens designs | `deliverable/`, `results/` | the agent | kept | — |
| Starter files | `scripts/`, `schemas/`, `requirements.txt` | OS Optics (your edits stay) | updated only where unchanged, in the data folder's workspace | — |
| Viewer state | `.os-optics/run/`, `.os-optics/live/` | OS Optics | made again | the workbench |
<!-- /user-space -->

OS Optics keeps no memory, tool or workflow store of its own beside these. What every session knows is your global
instructions and your skills; what one project has learnt is its design-team record and its private skills. A tool or
a workflow is kept as a skill, so that the agent finds it, reads when to use it and runs it from the skill's folder.

The places are the same for every data folder. With the default portable folder your skills are in
`OSO-<version>-<platform>/data/dsh/skills/`; with `OSO_DATA_DIR=D:\OSO-data` they are in `D:\OSO-data\dsh\skills\`;
in the desktop app in `%LOCALAPPDATA%\OS Optics\dsh\skills\` (macOS: `~/Library/Application Support/OS Optics/dsh/skills/`,
Linux: `~/.local/share/os-optics/dsh/skills/`).

- **Back up** with OS Optics stopped: copy the data folder, leaving out the rows marked "not needed in a backup" if
  you like, and your project folders. To restore, put the copy back as the data folder of the same version, or run
  `--import-data` on it from a newer version.
- **Upgrade**: `--import-data` copies every row marked "imported" and never the product's rows, and the new version
  brings its own official skills, runtime and lens index.
- **Share or export** a private skill (with its tools) with other agent tools: copy `.os-optics/skills/<name>/` to
  `.dsh/skills/<name>/` or `.agents/skills/<name>/` in the project (Claude Code: `.claude/skills/<name>/`). A shared
  copy comes first in OS Optics too. To use one of your skills in a separate DeepSeek Harness, copy it to
  `~/.dsh/skills/` yourself: OS Optics never writes there.
- **A plain DeepSeek Harness** that opens the same project reads its `AGENTS.md`, `.dsh/skills/` and `.agents/skills/`
  and its own `~/.dsh` and `~/.agents`, never `.os-optics/` or the OS Optics data folder. OS Optics reads the
  project's `AGENTS.md` and shared skills too, and never `~/.dsh` or `~/.agents` as its own settings or user skills.

### A home folder that is a git repository

The shared project folder is the nearest folder upwards that holds `.git`. When your home folder is itself a git
repository (some people keep their dotfiles this way) and a project folder in it has no repository of its own, that
shared project folder is your home folder: every agent tool, OS Optics included, then reads `~/AGENTS.md`,
`~/.dsh/skills/` and `~/.agents/skills/` as that project's instructions and shared skills, so a separate DeepSeek
Harness's skills and instructions reach OS Optics' sessions in that project. OS Optics' private folders
(`.os-optics/`) stay with the project itself. A start says so when its workspace is such a folder, and
`--print-paths` lists it under `warnings` and shows the shared rows under `shared_project`. To keep them apart, run
`git init` in the project folder, or keep your projects outside the home repository.

## Skills

A skill is a folder with a `SKILL.md`. OS Optics finds skills in these places, in this order; when two places hold a
skill of the same name, the earlier one is used:

1. the project's shared skills: `.dsh/skills/` and `.agents/skills/` in the workspace (other agent tools read these
   too);
2. the skills of the agent preset in use;
3. your OS Optics skills: `data/dsh/skills/` (`$DSH_HOME/skills`) and `data/agents/skills/` (`$DSH_AGENTS_HOME/skills`);
4. the official OS Optics skills in `app/skills/` (`$DSH_BUNDLED_SKILL_DIR`);
5. the runtime's built-in skills (Office documents and others);
6. the project's private skills: `.os-optics/skills/` in the workspace. They are used only under names that no other
   place uses; a private skill with a taken name is skipped and the skip is logged.

Where to put a skill:

- A skill for one project only: `<workspace>/.os-optics/skills/<name>/SKILL.md`, under a name that no shared, user or
  official skill uses. A plain DeepSeek Harness, or another agent tool, that opens the same folder does not load it.
- A skill for all your projects: `data/dsh/skills/<name>/SKILL.md`. It stays with your data folder and is imported by
  `--import-data` ([Upgrade and uninstall](upgrade-uninstall.md)).
- A skill to share with other agent tools in the project: `.dsh/skills/` or `.agents/skills/` in the workspace. These
  come first, so a skill there with an official skill's name replaces the official one in that project.

Do not edit the official skills in `app/skills/`: a new version replaces them. To change one, copy it to
`data/dsh/skills/` under the same name; each start then says that your copy is used instead of the official one.
Your skills in the data folder are OS Optics' own: a separate DeepSeek Harness installation keeps its skills in
`~/.dsh/skills` and `~/.agents/skills`, which OS Optics never reads or changes.

## Design mode

The **Design mode** setting in the workbench header decides how far the agent organises a design on its own. Your
choice is saved in one place, `data/oso/settings.json`, and kept across restarts and upgrades. If that file cannot be
read, the default (Autonomous) applies and the file is left as it is until you fix or remove it.

| Mode | What the agent does |
| --- | --- |
| **Autonomous** (the default) | New sessions start on the **OS Optics lead** preset, unless you chose another default preset in Settings, with agent teamwork on (below). The agent decides per brief how much organisation it needs: it works alone on a simple brief and, for a long or hard one, organises the design team below, with independent reviews. |
| **User-Directed** | The agent does not adopt the design team on its own; it follows you. New sessions start with agent teamwork off. Every tool, skill and preset, the team presets included, stays available for you to choose. The agent may ask you when a choice is yours. |

In Autonomous mode nobody needs to be at the screen. The agent and every helper it starts settle ordinary ambiguity
themselves, record each assumption and keep going; none of them asks you to confirm, approve or choose. The workbench
enforces this: while the mode is Autonomous, a question tool call from any agent (the lead, a helper, a workflow step
or code it runs) is refused and the agent carries on, and the Claude Code hook in `.claude/hooks/ask_gate.py` does the
same for Claude Code. You can still step in at any time: a message you send reaches the running design, and your
instructions win. A run ends `INFEASIBLE` or `BLOCKED` only with evidence or a missing essential capability, never
for ordinary uncertainty or a failed optimization. A person is still needed for actions only you may authorise (the
agent leaves them undone and names them, such as publishing a case under your GitHub account), for plan mode and
goals you start yourself, and for a question that was already waiting when you switched to Autonomous.

In both modes your explicit decisions win: a starting point, glass, limit or candidate you name, or telling the agent to
stop or change course. What the agent chose on its own, such as a threshold or tolerance you did not give, a ranking or
a shortlist, is marked `assumed` apart from your words (`user`) in its notes, handoffs and final report, so that a
later session never takes it for one of your requirements; it stays open to revision.

The mode applies to sessions started after the change; a running session keeps its preset and its teamwork setting.
A default preset you chose yourself in Settings stays when you switch modes. The mode is the same setting as
`os-optics-kit mode`, so another agent tool working in this workspace reads it too, and `os-optics-kit mode set
user-directed` changes it from a terminal.

## Lens guidance and offline glasses

With only a brief, you can ask for a fresh design at any time. By default, including for existing users, the agent
and its helpers may also suggest or consult the Lens collection. To switch off unsolicited suggestions, searches
and use of Lens data, run `os-optics-kit mode lens off` in a terminal using this installation's `bin/` tools.
Use `os-optics-kit mode lens on` to restore the default behavior. Both save the choice in `data/oso/settings.json`.
For a single launch, set `OS_OPTICS_LENS_GUIDANCE=off` or `on` in the launching shell. Check `lens_guidance` in
`os-optics-kit mode` in that environment.

You can still request a specific Lens lookup or supply a Project or prescription without changing the setting.
The preference leaves design mode, interaction, teamwork, CLI access and sandbox permissions unchanged.

To share glasses across workspaces, save a JSON array of native material records in `data/oso/materials.json`
beside the settings file. See `os-optics-kit skills show materials` for the format and check discovery with
`os-optics-kit materials`. This works offline with either guidance setting, even without a Lens index or product catalog.

## Long designs: the design team

For a long or hard brief, the workbench can work as a small design team: a resident lead keeps your goal and the
strategy, short-lived staff give independent judgements, commanders carry out one route each, and a secretary keeps
the record. The team's record lives in `.os-optics/team/`: your request word for word, the team's criteria and
assumptions kept apart from your requirements, facts kept apart from opinions, the routes tried and stopped, and
the independent reviews. A stopped route records a decision to stop investing, not proof that it cannot work.

- In the Autonomous design mode (above), new sessions start on the **OS Optics lead** preset with **Enable agent
  teamwork** on: the lead and its helpers share a task board. It adds the board's instructions to every request, so
  it costs some tokens; turn it off for a session in its model menu if you prefer. In User-Directed mode, choose the
  lead preset in the workbench's preset menu when you want a team, and turn teamwork on there if you like. The lead's
  helpers start as `os-optics-staff` (read and run commands, with no file-editing tools and no helpers of their own),
  `os-optics-commander` or `os-optics-secretary`; a helper started without a preset gets the lead's. Presets guide
  the team; they are not a security boundary. Other presets work as before. The desktop app shows the team presets'
  names and descriptions in its language; the portable web workbench shows them in English.
- How large the team may grow is set in one place, **Settings -> Subagent**: **Maximum recursion depth** (OS Optics'
  default 3: helpers, their helpers and theirs; 0 turns helpers off for every preset) and the subagent parallelism
  limit (8 helpers at once across the whole team). **Settings -> Agent loop -> Parallel tool calls** (OS Optics'
  default 16) is how many parallel-safe calls one step may run at once, such as reads, web lookups and helper starts;
  commands in the terminal and computations still run one at a time. These numbers are adjustable defaults, not
  rules: change them there, and Reset brings OS Optics' defaults back.
- Nothing is required: a short brief needs no team, and the lead decides when reviews or helpers are worth it. In
  Autonomous mode, the first time the work shows it is long or hard (a second design route, the team's own criteria,
  a target still unmet after optimization, manufacturing work), the workbench asks the lead once to decide how to
  organise it: delegate, commission independent reviews, or continue alone and record why. Your own instructions win.
- Independent optical and mission reviews come from fresh staff, never from the lead itself: a reviewer first judges
  your request and the facts, and reads the team's history only afterwards. The outcome reports them apart from the
  physical results: `deliverable/outcome.json` has a `review` block with its status (`REVIEWED`, `PARTIAL`,
  `UNREVIEWED`, `NOT_REQUIRED` or `WAIVED`) and the unreviewed scope. A review counts only when the team record shows
  that a fresh staff helper of this conversation, with no other work in the record, wrote it, and only for the goal it
  reviewed: after a design change or a change to your requirements, earlier reviews no longer cover the work. A review
  whose brief, inputs or judgement was altered or removed after it was recorded never counts (the Kit reports it as
  `input_state: invalid`). Several conversations can share a workspace: a review counts only for the conversation that
  started it (a restart keeps the conversation), and the outcome names other conversations' reviews, and those whose
  conversation the record does not show, as not counted. A missing review never changes `DELIVERED`, `INFEASIBLE` or
  `BLOCKED`, and the agent never calls unreviewed work reviewed.
- The record and the briefs come from `os-optics-kit team`, so another agent tool that opens the same workspace can
  continue the team's work.

What the team learns stays yours. `os-optics-kit team skill new NAME --scope task|project|user` turns a recorded
lesson into a private skill, with its conditions, evidence and counterexamples: `task` scope in
`.os-optics/team/skills/`, `project` scope in `.os-optics/skills/`, `user` scope in `data/dsh/skills/`, where
every project sees it and `--import-data` carries it to a new version. Private skills are never published.

## More than one workspace

`--workspace DIR` starts OS Optics on another folder. The launcher uses that folder as it is, so start each new
workspace as a copy of the starter workspace:

```sh
cp -R OSO-<version>-linux-x64/workspace ~/designs/collimator   # Windows: robocopy workspace D:\designs\collimator /E
./OSO-<version>-linux-x64/launch.sh --workspace ~/designs/collimator
```

The browser opens the most recent conversation of that workspace, or a new one if it has none. Without `--workspace`
it returns to the conversation it showed last. One OS Optics folder runs one start at a time; if OS Optics is already
running, the same command opens the workspace in the running workbench, and conversations in other tabs stay where
they are.

## Opening a delivered design in a terminal

The tools in `bin/` work without the workbench and without a model, for example:

```sh
bin/os-optics-kit summary data/workspace/results/runs/<name>          # Windows: bin\os-optics-kit.exe ...
bin/os-optics-kit view data/workspace/deliverable/project.json --evaluate
```

`view --evaluate` opens a local, read-only viewer in the browser and evaluates the Project once into a temporary
folder, without changing it. Press Ctrl+C to stop the viewer.

On Windows call the tools by name or as `.exe`: they get your arguments unchanged. The `.cmd` files beside them do the
same work, but Command Prompt reads their arguments a second time and changes line breaks and `& | < > ^ %`. Use a
`.cmd` only when `PYTHONHOME` is set for another Python, which stops the `.exe`.
