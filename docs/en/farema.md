# FAREMA ablation experiments

The default autonomous mode keeps all components available. The lead chooses when to use them. User-Directed
mode, explicit user decisions, stops, tool permissions and optical evidence rules keep their authority.

## Team capacity in development builds

In builds with the new Harness defaults, desktop, web and headless sessions allow **16 active
subagents per root session** by default. All levels and roles share the limit. Starting an autonomous
task creates no helpers automatically. To change the limit, use Subagent settings or edit the
`subagent` entry in the relevant profile's `cordis.patch.yml`. For example, in
`dsh/profiles/headless/cordis.patch.yml` under the data directory, a smaller budget can use

```yaml
- id: subagent
  config:
    maxActiveSubagents: 2
```

Keep any other fields in the same entry. Restart the host to check the change. Remove the override
to restore the default. Host constraints, explicit budgets, User-Directed mode and trial assignments
still apply. Keep the original settings when reproducing a recorded trial.

The lead can use `list_agents` before delegating and again as work changes. Compare running, limit
and remaining slots with the execution host's CPU, available memory, load and visible jobs. Check
remote solvers separately. Treat unknown capacity conservatively. A simple check may need no help.
For independent starting designs, the lead can assign routes separately and stagger costly solves
when memory is tight. To see which routes ran, compare delegations with separate design histories
and solver activity. A research note or a review alone does not establish an independent design run.

## Run one assignment

Use a portable archive of OS Optics 1.2.0 or newer. Older installations may
lack these controls. Give each run a fresh workspace, a new host process and a clean data directory. The example
starts L3, giving mission reviewers history before their first judgement. Set the variable to the JSON contents.
No workspace file activates a trial on its own.

In PowerShell at the portable root, run

```powershell
$previous = $env:OS_OPTICS_FAREMA
$data = Join-Path $env:LOCALAPPDATA ('oso-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $data -ErrorAction Stop | Select-Object -ExpandProperty FullName
$env:OS_OPTICS_FAREMA = '{"mission_review":"full_history"}'
try {
    .\bin\os-optics-kit.exe mode farema
    if ($LASTEXITCODE) { throw 'Assignment check failed' }
    .\launch.cmd --data-dir $data
} finally {
    $env:OS_OPTICS_FAREMA = $previous
}
```

On Linux or macOS at the portable root, run the commands below. On macOS the launcher is `./launch.command`,
not `./launch.sh`, here and in the later examples.

```sh
(
  export OS_OPTICS_FAREMA='{"mission_review":"full_history"}'
  data=$(mktemp -d "$HOME/oso-XXXXXXXX") || exit 1
  printf '%s\n' "$data"
  ./bin/os-optics-kit mode farema && ./launch.sh --data-dir "$data"
)
```

Using a new data directory creates a new starter workspace. Keep the printed path for later checks and
configure the same provider and model for each run.
On Windows, keep the portable build and data in folders accessible to the current user. Verify that the session can
run the Kit command.

You can also edit a [Kit example](https://github.com/JunLin615/os-optics-kit/tree/main/docs/farema) and use
`$env:OS_OPTICS_FAREMA = Get-Content -Raw -Encoding utf8 .\trial.json`. Exit the old host before switching.
In the session run `os-optics-kit mode` to inspect `mode`, `interaction`, `farema.effective` and `farema.sha256`.
Leave the internal DSH environment to the host.

## Run directly from the command line

Use the portable launcher's `--headless` for batch comparisons. It runs one task inside
the private OS Optics DSH runtime. It shares role assignments, delegation, handoffs,
reviews, design binding, method inheritance and host controls with the workbench.
Autonomous mode enables full FAREMA by default. The lead can handle simple requests alone.
The driver waits for helpers and review follow-ups, prints the answer and exits without
starting a workbench, HTTP server or Viewer.

Run `launch.cmd`, `launch.sh` or, on macOS, `launch.command` from the portable root. Configure the same provider and model
in each trial's own data directory using `dsh/profiles/headless/cordis.patch.yml`.
See the [provider examples](https://github.com/JunLin615/os-optics-harness/tree/main/dsh/examples/providers).
Supply credentials through the provider's environment variable or that directory's `dsh/.env`.
Web settings and stored keys are separate. The launcher runs the bundled Node and DSH
and leaves the standalone `dsh` command, user directories and sessions untouched.

This PowerShell example uses a prepared data directory for L2. Unset the variable for an ordinary run.

```powershell
$previous = $env:OS_OPTICS_FAREMA
try {
    $env:OS_OPTICS_FAREMA = '{}'
    .\launch.cmd --data-dir .\trial-L2 --headless --json "Inspect the design and propose the next experiment"
} finally {
    $env:OS_OPTICS_FAREMA = $previous
}
```

On Linux or macOS, a run can also read the task from stdin.

```sh
OS_OPTICS_FAREMA='{}' ./launch.sh --data-dir ./trial-L2 --headless --json - < task.txt
```

On Windows, if command interpreter startup commands consume redirected input, pass the task inline or use a pipe. The trial driver starts `cmd.exe /d` to skip those commands.

- Place `--data-dir`, `--workspace` and `--lan-only` before `--headless`. Output is the final answer by
  default. With `--json` it is newline-delimited JSON. Save the opening `session` event's `sessionId`
  and check the exit code and `final` event. A completed turn does not certify a review.
- To continue use `--headless --json --session-id ID "Continue"` with the same data directory,
  workspace, role and assignment. Start a new session when changing arms or adding or removing
  an explicit assignment. Child sessions cannot be resumed as leads. Legacy CLI sessions without a
  preset can resume outside trials.
- The CLI has no interactive question UI. With `unattended=false`, a lead may return open questions
  for a follow-up invocation. Use `--no-browser` to start a workbench and submit tasks through a session.

## Assignments

| Arm | Minimal JSON | Expected behaviour |
| --- | --- | --- |
| L0 | `{"team_arch":"off"}` | One agent with parallel numerical work |
| L1 | `{"team_arch":"conventional_ma"}` | Ordinary delegation without the FAREMA protocol |
| L2 | `{}` | Full FAREMA with history after the first mission judgement |
| L3 | `{"mission_review":"full_history"}` | Same two judgements and history reread, with history visible from the start |

An explicit `{}` records the default assignment. An unset variable keeps normal operation. To ablate one
component, start with L2 and change one field. For example, `{"host_guard":false}` turns off automatic team
notices and corrective reviews. The [Kit guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/farema.md)
describes each control and the dependencies between them.

## Keep the evidence

- The workspace's `scripts/outcome.py write` records the assignment, interaction and design mode in
  `deliverable/farema-<digest>.json` and links it in the existing `evidence` list, even without a team in L0 or L1.
  The `source` field distinguishes a CLI or workbench shell assignment (`DSH_OSO_FAREMA`) from a direct
  process assignment (`OS_OPTICS_FAREMA`). It records transport only.
  The filename hashes the whole receipt. The embedded `farema.sha256` hashes the effective assignment only.
  Keep all evidence files with the outcome.
- Paths under `deliverable/` start at the working folder. For a bound design, find the receipt next to that
  working copy's `outcome.json`. Run `python scripts/outcome.py check` in the same working copy to verify the
  file. The check works without the experiment variable. Use a fresh team journal for each assignment.
  A missing review stays visible. Disabling it grants neither coverage nor a waiver.
- A receipt records assignment. Archive the model, budget, tool versions, actual dispatches, questions,
  interventions and review stages separately. Keep `unattended` on for unattended comparisons and count runs
  needing human intervention as failures.
- The matching OS Optics Harness implements host controls. The Claude Code hook follows the question policy.
  Verify delegation and corrective behaviour separately on other hosts. Arbitrary external programs, manual
  copying and independently installed skills remain outside the controls.
