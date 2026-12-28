# Headless trials and deployment calibration

`tools/runtime_trials` answers two questions before a batch of long runs:

- Does a host keep long histories, call the model in parallel, use its tools and hand work over, with separate teams?
- How many teams does one model deployment carry for the whole run limit, and which budget fits?

It is a development tool in this repository. It is not part of a release, changes no default and starts nothing by
itself. It needs Python 3.12 or newer and no packages.

A rehearsal uses a scripted model on `127.0.0.1`. **It tests the method, not a deployment.** `calibrate` keeps a tier
that has only synthetic trials as `untested`.

## Rehearse offline

```sh
python tools/runtime_trials rehearse --out trial-a --teams 2 --arm B1
python tools/runtime_trials rehearse --out trial-b --teams 1 --bundle ./OSO-<version>-linux-x64
```

The first command uses a small synthetic host. The second starts the real `launch.sh`, `launch.command` (macOS) or
`launch.cmd --headless --json` of an extracted portable folder. `--out` must be a new folder. On Windows keep both paths
short.

| | Synthetic host | Portable launcher |
| --- | --- | --- |
| One round | long history, parallel calls, tool return, unanswered question, handoff to a fresh instance | long history, parallel helpers, file tools, the same session in a new process, a new session with only the files |
| Default rounds | 3 | 1 |
| Teams | 1 to 3, each with at most 4 calls in flight. B0 makes one at a time | the same |
| What ran | a test client | the version, commit and file digests in `report.json`, with every process and session |

Replies wait for each other until the requested number of calls is in flight, so 4, 8 or 12 is observed and not assumed.
In the synthetic host the teams start odd rounds together and even rounds one after the other. `--defect NAME` plants
one defect, such as `input-cut`, `other-model` or `foreign-material`, to show that the report names it.

Each team has its own data folder, workspace, home, temporary folder and environment. A run inherits no credential,
proxy or agent setting from your shell, and the web tools are off.

**Use a freshly extracted portable folder.** Its launcher fills each new data folder from the shipped files in its own
`data/`, with whatever they hold now. If one differs from `SHA256SUMS`, the driver refuses to start, because the settings or
keys of an earlier user would reach every team. `host.bundle.seed` in the report gives the digest of what the teams got.

## Read the report

`report.json` lists named checks. Each one is `pass`, `fail` or `unknown`, with the reason.

- **Behaviour**: overlap reached, call limit, history visible, teams isolated, first view of an isolated reviewer, handoff
  recovered, question does not stop, truncation, one model, tools offered, tool result returned, retries, lost calls.
- **Deployment**: at least three complete rounds, durations agree, imported records belong to this launch, required controls,
  complete audit, no fatal fault, device memory and service events.

A record that is missing, or a call that names no team of the trial, gives `unknown` and never `pass`. So
does a work call that names no `actor`, for the history, handoff and first-view checks. A blank or padded name is refused:
write null for what you do not know.

Some checks compare records with each other:

| Check | Passes when |
| --- | --- |
| `overlap_reached` | as many different work calls were open at once as the arm allows all teams together. A second attempt of a call and the host's own calls do not count here, but they do count for `call_limit` |
| `durations_agree` | every request and round of the run lies between its start (`run_start_us`) and its first stop, and the run is no longer than its one process and its own `wall_limit_us` (5 seconds of tolerance). Without `run_start_us` it stays `unknown` |
| `rounds_complete` | at least three rounds, one after the other, and each one holds everything: a finished answer, a long history (`expect`), the full overlap of the team, a tool result that came back and a recovered handoff. What was not recorded leaves the check `unknown`. `round_parts` lists it for each round |
| `handoff_recovered` | after the handoff (`at_us`) the recipient has every marker and keeps it, at least one of them is new to it, and the giver had answered before. A successor that gets only the files must not hold a marker before its first tool result. The session must be the right one: an `assign` event names giver and recipient, or the session ids of the launcher's processes show it. A `session_verified` that you write into the extra evidence proves nothing alone |
| `records_of_this_launch` | the `session_id` of each call is that of a launcher process in this trial, and the event stream assigns the team to such a session. A manifest that was used twice gives the same `run_id`, so that name alone leaves the check `unknown` |
| `tool_returned` | a tool call that an answer asked for came back as a result in a later request of the same actor. An offered tool is not enough |
| `reviewer_first_view` | the reader answered before its judgement was sealed, and saw none of the withheld markers until then. The seal is the reader's first `judgment` with `stage: initial` in the event stream. A `sealed_us` that you write down must agree with it and proves nothing alone. Everyone who sealed a judgement needs an entry under `withheld` |
| `question_does_not_stop` | the event stream holds the question and only the host replied, the first stop is known, the work that was running ended before it, and work went on: an answer that uses a tool, or a numerical job. A cancelled job counts only if its CPU shows that it worked on after the question. A last text without work does not count |
| `required_controls` | the driver found each control in the host's own records. `controls` in the extra evidence are claims: they are listed, can take a control away, and never establish one |

`overall.concurrency` keeps the numbers apart: `requested` is the sum of `max_calls` in the manifests, `effective` what the
arms let through (B0 makes one call at a time), `observed` the most different work calls that were open at once, `attempts`
the same with repeated attempts and the host's own calls, and `in_service` what the service worked on at once.

`attempts` counts every request. A logical call can have one more attempt after a failure without a result. `queue` is
the time from arrival to admission by the service, `first_response` runs to the first output. With fewer than 20 values
the report lists them all. `identity` shows the requested and the answering model for each purpose, the host's own
auxiliary calls included. The fixture answers under its own name and marks its calls `synthetic`. A trial with such a call
stays synthetic, also after an import.

`host_cpu_us` is the CPU of the launcher and its child processes. It is never charged to the optical allowance, which
only verified receipts can spend. It is null on Windows and for a run that the driver ended.

At the wall limit, or when you stop the driver, it asks each launcher and its process group to end and kills what is left
after 10 seconds. On Windows it ends the process tree at once. The evidence so far is still written.
Nobody looks on Windows for programs that a launcher left running, so `host_processes_ended` stays `unknown` there and the
behaviour is at best `incomplete`.

An exit code proves nothing about a run. Its status and first stop come from the host's observation record. Without one
they stay `unknown`. The audit is complete only for a `settled` run whose observer reports a total and
`coverage.complete`, with reconciled receipts that match the total.

## The run manifest

```sh
python tools/runtime_trials manifest demo-01 --arm B1 --out manifest.json
```

The file is an `os-optics.run.v1` document: run, task, arm (`B0`, `B1`, `Full`), portfolio capacity, optical CPU
(`budget_us`), elapsed limit, physical cores, calls in flight, model and meter. A host that supports it takes the path
through an environment variable that you name with `--manifest-env`. The file lies beside the workspace, where the team
does not read it.

**A launcher whose headless driver does not name the variable reads no manifest.** The report then shows
`manifest_delivery`, `arm_policy`, `call_limit` and the other controls as `unsupported`, and the driver passes the nearest
[FAREMA assignment](farema.md#assignments) (L0 for `B0`, L1 for `B1`, L2 for `Full`), which does not enforce the arm.

### Rehearse a host that reads the manifest

```sh
python tools/runtime_trials rehearse --out trial-c --teams 2 --arm B1 --rounds 3 --bundle ./OSO-<version>-linux-x64 \
  --manifest-env OS_OPTICS_RUN_MANIFEST --host-plugins rows.json
```

Every round is a run of its own: a new launcher process, session, workspace, model address and `run_id`. Nothing is
resumed. A stream, report or call of another run or team is never read as evidence of this one.
Time, first stop and costs are judged for each run by its own records, and the worst run counts for its team.

| Arm | What the scripted team does |
| --- | --- |
| all | reads a long history, asks the user a question while other work is pending, and tries operations that the host must refuse |
| `B0` | one designer makes one call at a time |
| `B1` | the lead gives tasks to three fixed posts, gives one post a second task and puts a successor on another with a written handoff. A new post must be refused |
| `Full` | the same with one post added and dissolved, and one review whose reader must not see the lead's view before its first judgement |

`rows.json` holds the plugins that the host loads for this trial. Without one that writes the event stream, most controls
stay `unknown`. The words in braces stand for the values of each run: `{run_id}`, `{manifest}`, `{host}` (a new folder
beside the workspace), `{events}`, `{observation}`, `{workspace}`, `{bundle}` and `{bundle_uri}`. A path inside the workspace is
refused, because the team could change what is there.

```json
[{"id": "os-optics-run-host", "name": "{bundle_uri}/app/composition/os-optics-run-host.mjs",
  "config": {"observation": {"stream": "{events}", "local": "{host}/local.ndjson", "report": "{observation}"}}}]
```

`--meter host --numerical-job '["program", "argument"]'` also lets the team run a metered job. That needs a plugin with a
numerical provider.

The controls come from the records of the run, not from what the host claims:

| Control | `observed` needs |
| --- | --- |
| `manifest_delivery` | the first event names this run with the arm, model and limits of the manifest |
| `arm_policy`, `fixed_posts` | only the posts of the arm got instances, each forbidden operation was attempted and refused, and nothing came of it: no helper called the model and no file exists |
| `call_limit`, `serial_inference` | the model saw the limit reached and never exceeded, and as many calls as passed the host |
| `question_handling` | the requests carry the neutral reply of the host, and work went on |
| `reviewer_isolation` | the reader's requests, in order: nothing withheld up to the sealed judgement, and the withheld part after it |
| `run_observer` | a complete stream with as many events as the host reports |
| `optical_cpu_meter` | verified and reconciled receipts of the host's meter for every job, with the host's own total |

A missing record gives `unknown`, a contradiction `violated`. `exclusive_cores` stays `unsupported`, because nothing measures
it, so `required_controls` cannot pass yet. `host.runs` in the report has the reasons for each run. It keeps three numbers apart: the
calls in flight that the manifest requests, the limit that the host applies, and the overlap that was observed. It does
the same for the requested model, the route of each call and the model that answered. Auxiliary calls, such as a
compaction, have their own purpose there.

`launch` takes `--host-plugins` too and reports the same controls. What needs the model's own record stays `unknown` until
you import it. If you pass `--assignment` for `Full` to such a host, set `host_guard` to `false`, or it refuses the run.

### Rehearse the whole path

```sh
cd tools
python -B -m runtime_trials.joined --bundle ../OSO-<version>-linux-x64 --arm Full --engine-revision "$ENGINE_SHA" --out trial-d
```

`ENGINE_SHA` is the full commit of the release tag of the folder's Engine: for OS Optics 1.2.0 the tag `v0.19.0` of
[os-optics](https://github.com/JunLin615/os-optics), `e3a0f7dc13b72c06d41ee3602e4062ba37318d71`. A published wheel does not record
it. A folder with an Engine built from git names its commit, and the option can be left out.

One managed team edits a public lens twice, measures each design with a metered Engine job, selects two of them, drops the start
lens and closes its delivery. The runtime's own host plugin meters the jobs and keeps the Kit's ledger. The cleared designs
then go to an evaluator in a folder of its own, outside the trial's folder, so that no path names the arm. On Linux with
bubblewrap it has separate namespaces and sees nothing of the search. The last step joins its readings to the designs at 0, 50 and 100% of the CPU budget.

`report.json` says under `steps` what was real. The optics, the CPU time, the runtime and the evaluation are. The model is a
script, and the budget is a multiple of one measurement on your machine. The evaluation uses a reduced profile and
**qualifies no design, sampling or deployment**. CPU limits hold at the `local` boundary: the host measures and applies them, and
nothing contains a job that wants to escape. It takes a few minutes and needs a portable folder whose `app/composition`
has `os-optics-run-host.mjs`.

`python -B -m runtime_trials.design_work` runs the same numerical path without a runtime: a fixed plan takes the place of the team.

### Check a division of work and the cost of each job

A run manifest can put a team together choice by choice. Its optional `assignment` states the roster (`single`, `fixed` or
`flexible`), who executes (`owner` or `posts`), the independent `reviews` that may be asked for, and whether there is a
`secretary` who keeps the record. `arm` then only has to fit the roster: `B0`, `B1` or `Full`. Manifests without it work as before.

```sh
cd tools
python -B -m runtime_trials.assignments --bundle ../OSO-<version>-linux-x64 --play fixed-both --out trial-e
```

| `--play` | What the scripted run shows |
| --- | --- |
| `single` | one designer edits and measures, and nothing optional runs |
| `fixed` | the lead is refused a script, a design edit, a computation and a helper. The executor does the work, and the lead selects its design |
| `fixed-reviews`, `fixed-records`, `fixed-both` | the same with both reviews, with the secretary, and with both |
| `flexible` | as `fixed-both`, but the same move of a task is allowed there and refused in the others |
| `jobs` | a nominal measurement overlaps a tolerance evaluation with two workers. The design changes under the same file name and is evaluated again. A stored result is read, one program mixes two kinds of work, and one job is cancelled |

`report.json` lists every check with what was seen: `true`, `false`, or `null` when no record shows it. Each job has the post and
task that asked, the tool call, the words of the command that started, the digests of its design files, its status and
its CPU time. The sum must equal the receipts, the host's total and the observer's.
A review counts when each of its stages was delivered and judged, and the mission reviewer got the team's ranking only after
its first judgement.

What the records do not show stays open:

- Each execution has its own dispatch, instance, user and system counters. Its total includes its children. A receipt's
  `exclusive_us` can partition that total. Missing, ambiguous or invalid parts remain under `unattributed_us`.
  A tolerance run only shows a separate nominal cost with an explicit measurement.
- `launched` says which command started, not why. Whether work was optional is for you to decide.
- The runtime checks assignments before a tool starts. Check the installed ledger's support separately.
  A command filter alone cannot establish process isolation.

## Start at a completed tool result

From the repository root, prepare a synthetic fixture, then optionally exercise a portable build with the managed history
loader and observer. Use a new output directory each time.

```sh
cd tools
python -B -m runtime_trials.histories --out trial-f
python -B -m runtime_trials.histories --out trial-g --bundle ../OSO-<version>-linux-x64
```

The first command prepares two siblings for each length (3 and 73 messages) and runs two read-only review conditions per
sibling. It reports `observed: null`. Each sibling has a fresh profile, workspace, home, cache and manifest. Public files and
the synthetic prior readings are copied independently. A private cut records their digests and remaining allowance.
Only explicitly approved public files and visible history belong in `histories.prepare`. Keep the run folder private.

The second command also launches a new process and session per sibling against the loopback script. It passes a private
`os-optics.run-history.v1` file via `OS_OPTICS_RUN_HISTORY`. The original brief has to match the single user message.
Assistant calls need matching tool results in order. No historical job is dispatched. The fixture asks for no live computation.
These controls apply only to this driver. Ordinary headless runs and the assignment plays start as before.

`report.json` separates the seed, the runtime's message IDs and digests, and what the endpoint saw, including marker
digests and estimated input tokens (UTF-8 bytes divided by four). An unambiguous ordered request can be matched to
`endpoint_call`. Check `compaction`, `summary_observed` and `model_retries` separately. Pruning can change content while
keeping the same ID. A missing compression channel leaves `no_compaction` unknown. Trigger thresholds, enforcement of
the remaining allowance, model quality and isolation against arbitrary programs require separate evidence.

### Read-only review

`reviewer.compare` calls a trusted, stateless local adapter with serialized bytes and no tools. The staged first packet
contains the approved brief and typed numeric readings only. The other condition also receives the history. The driver
writes a sealed first judgment before sending the same evidence and history plus each reader's own judgment in round
two. `reviewer.verify` checks order and digests. Only receipts enter the report. The example uses a script, and sends
nothing back to either team. The adapter must supply fresh contexts and keep access to project data disabled.

### Observe Claude Code requests

For a controlled unattended run only, set `OS_OPTICS_ASK_RECORDS` to an existing, private absolute directory outside
the workspace. The starter's question hook records each transmission and refuses with `User unavailable.`. The Stop
hook records the final text separately when supplied. Group retransmissions by session and tool call if both IDs exist.
No single request or final offer establishes that the team stopped. Missing records mean unknown coverage. Check
permissions and hooks first. Raw records contain user-facing text and must stay private. Unset the variable to restore
ordinary guidance. Explicit interactive settings continue to allow questions.

## Calibrate a real deployment

Do this only on a deployment you may use. The commands below reach your model service. The order follows the
[Figure 2 protocol v0.4](https://github.com/JunLin615/FAREMA/blob/c6c2d8e08f0a4a5efd7cc50a60eac694e49b867b/experiments/fig2-v0.4/calibration.md).

The two local models are two separate operator runs. Each has the whole node, its own trial folders, call records and
`calibrate` result:

1. **DeepSeek v4.1 Flash** (`--deployment deepseek-v4.1-flash`): steps 2 to 7 below, up to the two teams to adopt.
2. **Qwen-4** (`--deployment qwen-4`): unload the first model, then the same steps from the beginning. Nothing measured on
   one model counts for the other.

This tool starts neither of them. An operator starts each `launch` by hand.

Two kinds of measurement are counted apart:

| | Model pressure trials | Optical reference cycles |
| --- | --- | --- |
| Question | how many teams does the deployment carry? | which run limit and optical budget fit? |
| Unit | rounds of a team tier, at least three after the warm-up | recorded cycles of W, C and T, six in total |
| Steps | 4 and 5 | 6 |

A round under pressure is never a recorded cycle, and a cycle is no evidence for a tier's behaviour.

1. **Print the plan.** `python tools/runtime_trials schedule --max-teams 3` lists the tiers, the neutral workload and the
   cycles. It runs nothing.
2. **Record the deployment.** Note the weights, precision, parallelism, context, reserved output, cache and compaction
   settings, the devices you were given and the job limit. Do not add up the memory of several cards.
3. **Start the monitors yourself.** Record each device, for example with
   `nvidia-smi --query-gpu=timestamp,index,memory.used,memory.total --format=csv -l 5 > gpu.csv`. Take KV cache use,
   evictions, restarts and out-of-memory events from your service.
4. **Run a tier.** Prepare a [provider file](farema.md#run-directly-from-the-command-line), a neutral task and one
   manifest per team with `--physical-cores 4`, on cores of its own. Set `--wall-limit-us` above the run limit plus the
   start-up time: its default is 300 seconds, and the driver ends a team there. Set `--budget-us` to the optical
   budget: its default is one core-second. Spend above it is shown, not judged. `--model-ref` must equal the model name in the call
   records exactly, and cannot contain a slash. Keep credentials in the environment and name them with
   `--pass-env`.

   ```sh
   python tools/runtime_trials launch --deployment deepseek-v4.1-flash --bundle ./OSO --out two-teams \
     --manifest team-1.json --manifest team-2.json --provider-patch provider.yml --pass-env MY_PROVIDER_KEY \
     --task neutral.txt
   ```

   First screen each size briefly: one role, one team (4 calls), two teams (8) and, as an option, three (12). A good
   screening opens the next size and is no qualification. Then run only the size you want to adopt for the whole run limit T,
   with the peaks repeated. Warm up, then record at least three rounds per team, together and staggered. Each round reads the
   long history, calls in parallel, uses a tool and hands over. Do not shorten the history, lower the overlap or drop a slow
   record to make a tier pass.
5. **Import the records.** The driver sees processes, not model calls. Name every device of the deployment.
   All records use one clock, that of the model calls. For each `nvidia-smi` CSV, `--csv-start-us` gives the time of its
   first sample on that clock, negative if the monitor started first. The observer's stream starts at the run's own zero:
   `run_start_us` in the extra evidence says where that is on the clock of the model calls. Without it, whatever compares the
   two stays `unknown`. The stream names instances by their session. `actors` in the extra evidence gives each of them the
   `actor` name that your call records use.

   ```sh
   python tools/runtime_trials report two-teams --out two-teams.json --calls calls.ndjson --resources gpu.csv --csv-start-us 0 \
     --resources service.ndjson --device gpu-0 --device gpu-1 --observation run-1.json --events run-1.ndjson \
     --extra-evidence evidence.json --run-limit-h 3
   ```

6. **Record the reference cycles.** After a warm-up, the protocol's first choice is six recorded cycles in total: each of
   the two search environments covers W, C and T once. Four cycles, two in each environment that together cover the three
   tasks, are only a preliminary screening (`schedule --cycles 2 --rehearsal`). They never select a budget: add the missing
   combinations before you fix it. More cycles are possible with `schedule --cycles N` and `calibrate --cycles-per-environment N`,
   where N counts per environment. Numerical work belongs to the tool that meters it. This one only reads the results.

   Record them with the number of teams that you will really run, and name the `deployment` and `concurrent_teams` in each
   row. `core_us` is all optical CPU of the cycle, taken from the meter of a managed run. The same command started by hand can
   cost much less: in one test a measurement took 5.1 s of CPU as a team's job and 2.9 s outside, because Python had to
   compile its modules on every start ([#57](https://github.com/JunLin615/os-optics-agent/issues/57)). `wall_us` is the end-to-end time of the slowest team, with model queueing,
   decisions, handoff and tool returns. If you measured the parts separately, add the upper bounds of the numerical work and
   of the model service under the same concurrency. Do not add up the seconds of requests that overlapped. The second model
   needs rows of its own: recorded again, or the same numerical work plus its own service time. Keep every normal slow cycle.
   Mark a warm-up, or a cycle that something outside interrupted, with `recorded: false`. `not_recorded` lists them.
7. **Judge.**

   ```sh
   python tools/runtime_trials calibrate --deployment deepseek-v4.1-flash --trial one-team.json --trial two-teams.json \
     --cycles cycles.ndjson --run-limit-h 3 --budget-core-h 6 --repeats 5 --runs-in cluster-node \
     --environment small-server=2 --environment cluster-node/deepseek-v4.1-flash=2 --environment cluster-node/qwen-4=2
   ```

   `--runs-in` is where this deployment runs. A tier counts only its own cycles from there. `--environment` names every
   planned configuration as `ENVIRONMENT[/DEPLOYMENT][=TEAMS]`, with 2 teams by default. One without enough cycles leaves the
   budget unselected. Cycles of any other configuration are listed as `left_out`: a slow test with an optional third team does
   not lengthen the runs of two.

   One budget holds for every environment and model. Name every local deployment for the final choice, as above. A model that
   you leave out appears only in `left_out`, however slow it is. After the first model alone the budget is still open.
   `net_days` is given only when the judged limit and budget are the uniform choice. Otherwise `note` says what differs.

| Tier status | Meaning |
| --- | --- |
| `untested` | no trial, or only synthetic ones |
| `failed` | a check failed, or the slowest cycle leaves no reserve |
| `incomplete` | nothing failed, but evidence is missing |
| `screened` | every check passed, but a condition of `passed` is missing. `reasons` names it |
| `passed` | every condition below holds |

A tier passes when:

- every team asked for 4 calls at once and had 4 physical cores;
- all teams were at work together for the whole run limit, and the full overlap came back in each third of that time. A pause
  of more than 5 minutes ends the time at work, and each team had a request open for at least half of it;
- the resource record covers that time on every device, except at most one minute at its start or end, with samples in
  each third;
- the report was built with at least the same `--run-limit-h`, and no optical CPU came from a synthetic meter;
- cycles of W, C and T were measured on this deployment with this number of teams, and three of the slowest fit in 80% of
  both limits. The budget needs them from every planned configuration.

**No tier can pass on a launcher by itself.** Without the manifest it establishes few of the required controls. With it,
`exclusive_cores` is still not measured. A real trial therefore reads `failed` until the host's own records show every control. A complete audit also needs the host CPU, which Windows does not
give.

`stable_teams` is the largest tier that passed, if every smaller one passed or was screened at full size (4 calls and 4 cores
per team). A short screening of one team and a full run of two therefore give two.
`screened_teams` is the largest tier that carried the pressure of a short trial. It is no capacity. For each trial `evidence`
says whether the record is a `short pressure screening` or covers the `whole run limit`, and `concurrency` what was requested,
effective and observed. `limited` means one team only. A failed
trial is not replaced by a better one of the same tier.

KV cache growth is projected only from the last sample to the run limit. What was measured until then is known to have fitted. Growth is what the lowest use gained since the middle third of the record, so a cache that fills once at the start does not count as growing. If it grew until the last third and then stood still, and that growth would not fit a longer run, the result stays `unknown`. After you change a deployment, start a new calibration under a new name.

## Files

Times are integer microseconds on a monotonic clock, that of the model calls unless noted. A null or absent value is unknown, never zero.

| File | One row or document |
| --- | --- |
| `os-optics.model-calls.v1` (NDJSON) | `call_id`, `status` (`ok`, `error`, `dropped`, `cancelled`, `open`) and `arrived_us` are required, and `ended_us` of an `ok` call. Optional: `logical_id`, `attempt`, `team`, `actor`, `purpose` (`work` or `auxiliary`), `requested_model`, `served_model`, `run_id`, `session_id` (the launcher's session, `processes` in `evidence.json`), `admitted_us`, `first_output_us`, `ended_us`, `finish_reason`, `input_bytes`, `input_cut`, `tools_offered`, `tools_missing` (`[]` when none was missing), `tool_calls` (ids that the answer asked for), `tool_results` (ids whose results the request carried), `markers_visible` (`mk:<team>:<name>`), `synthetic` |
| `os-optics.resource-samples.v1` (NDJSON) | `at_us`, `device` (`gpu-0`, or `host`), and any of `memory_used_bytes`, `memory_total_bytes`, `kv_used_bytes`, `kv_total_bytes`, cumulative `events` of the whole service (`out_of_memory`, `service_restarts`, `kv_evictions`, `kv_recomputes`, `lost_tasks`, `model_fallbacks`) |
| run observation (JSON) | `run_id`, `status`, `first_stop`, `stop_spent_us`, `spent_us`, `wall_us` (up to the first stop), `coverage`, `artifact_refs`, and optionally `stop_evidence.at_us` and `interventions.human_replies` |
| events (NDJSON) | `run_id`, `source_id`, `at_us`, `actor`, `role`, `action`, `args`, `causes`. Read are `receipt` (total and running work), `signal` (questions to the user and their replies), the initial `judgment` of a reviewer, `assign` (who took over from whom) and `run-start` (what the host does not enforce, and how many calls it allows) |
| cycles (NDJSON) | `environment`, `deployment`, `task`, `cycle`, `concurrent_teams`, `core_us`, `wall_us`, `synthetic`, and `recorded`: `false` for a warm-up. `cycle` is unique in its environment, across all numbers of teams |
| extra evidence (JSON) | team (`t1`, …) to `rounds`, `expect`, `handoffs`, `withheld`, `questions`, `controls`, `actors` and `run_start_us`, as in a rehearsal's `evidence.json`. Rounds need `started_us` and `wall_us`, handoffs `at_us`, questions `asked_us` and `reply_sender`. The questions of the event stream are always used, and one that it does not hold stays open. Every `markers` is a list of `mk:<team>:<name>`, spelt exactly as in the calls. A `withheld` one must appear in some call of the team, or the first view stays `unknown`. The reviewer keeps its `actor` name after the disclosure |

`finish_reason` knows `stop`, `tool_calls`, `function_call`, `end_turn`, `tool_use` and `stop_sequence` as a normal end, and
`length`, `max_tokens` and `max_output_tokens` as a cut. Any other word is unknown.

Teams are named `t1`, `t2` and `t3` in the order of their manifests. `team` in the model calls uses the same names.

`python tools/runtime_trials observe --manifest manifest.json --observation run.json --events events.ndjson` checks one
observation against its receipts. Every execution counts once, by its last cumulative counters.

Model-call records hold no message text. The launcher's own output, session files and workspace do. Keep a trial's
folder private and share only what you have checked.
