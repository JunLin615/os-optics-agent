# FAREMA ablation experiments

The default autonomous mode keeps all components available. The lead chooses when to use them. User-Directed
mode, explicit user decisions, stops, tool permissions and optical evidence rules keep their authority.

## Run one assignment

Use a portable build from this branch's [versions.lock.json](../../versions.lock.json). Older installations may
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
    .\bin\os-optics-kit.cmd mode farema
    if ($LASTEXITCODE) { throw 'Assignment check failed' }
    .\launch.cmd --data-dir $data
} finally {
    $env:OS_OPTICS_FAREMA = $previous
}
```

On Linux or macOS at the portable root, run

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

**Keep the workbench for unattended runs.** Use `launch.cmd --no-browser` or `./launch.sh --no-browser`
to start it without opening a browser. Submit the task through a session. The separate `--headless` profile
does not load the workbench plugin and cannot test its host guards, presets or automatic interventions.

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
  The `source` field distinguishes a shell assignment from the workbench (`DSH_OSO_FAREMA`) from a direct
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
