# OS Optics starter workspace

Copy this folder and give an agent your design brief. In the Autonomous design mode (`os-optics-kit mode`, the
default) it works to the end on its own; in User-Directed mode it follows you and asks when a choice is yours. Your
explicit decisions win in both. `AGENTS.md` (OpenCode, DSH) and `CLAUDE.md`
(Claude Code) tell the agent how to work here; both are generated from `templates/workspace-instructions.md` in
the os-optics-agent repository, so edit that source and run `python tools/render_instructions.py`.

## Set up

```
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt            # the engine and kit pinned in versions.lock.json
os-optics doctor
```

Install the kit's `optical-design` skill where the agent host looks for skills:

| Host | Command |
| --- | --- |
| Claude Code | `os-optics-kit skills install --dest .claude/skills` |
| DSH | `os-optics-kit skills install --dest .dsh/skills` (or list the folder in `customSkillDirs`) |
| OpenCode | `os-optics-kit skills show` at start (AGENTS.md says so), or install into the skills folder your OpenCode version reads |

On any host the agent can also read the skill with `os-optics-kit skills show`.

## Layout

| Path | What it holds |
| --- | --- |
| `scripts/evaluate.py` | run a Project, print its targets in one line, commit a design-tree node |
| `scripts/sweep.py` | `os-optics-kit sweep` with a compact result; commits the best sample |
| `scripts/merit.py` | staged optimization of a custom merit on the kit evaluation adapter |
| `scripts/post.py` | evidence artifacts of a run: summary, monitor table, layout pictures, MTF |
| `scripts/outcome.py` | write and check `deliverable/outcome.json` (`schemas/outcome.v2.schema.json`; `check` also reads v1): the physics status, and apart from it whether independent reviews were required and done (`review`) |
| `results/` | runs, sweeps, merit histories, evidence and `pending-nodes.jsonl` |
| `deliverable/` | `project.json` and `outcome.json` at the end of a session |
| `.os-optics/` | the design tree, created by `os-optics-kit node` on first use (kit#137) |

Every script prints one JSON line (at most about 4 KB; anything longer goes to `results/<name>.json` with a pointer)
and exits 0 on success, 1 on a result that misses its targets and 4 when it refuses its input.

A conversation the OS Optics host bound to a design works in that design's working folder (`DSH_OSO_DESIGN_DIR`,
`designs/<folder>/main` or `designs/<folder>/variants/<variant>`): its shell commands run there (`workdir`) and its files
are written there; `scripts/` is linked into it, and the scripts keep `results/`, the pending node records and
`deliverable/` (Project and outcome) under it, with paths relative to it. Unbound, the workspace itself is that folder.

## Design tree before kit#137

The helpers call `os-optics-kit node commit PROJECT --run RUN [--branch B] [--parent REF]... [-m MSG]
[--artifact ROLE=FILE]...`, the signature planned in os-optics-kit#137. With a kit that has no `node` command they
append the same call to `results/pending-nodes.jsonl` and carry on; set `OS_OPTICS_NODE=0` to force that path.
