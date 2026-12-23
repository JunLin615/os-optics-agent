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
- **Deployment**: at least three rounds, durations agree, required controls, complete audit, no fatal fault, device memory
  and service events.

A record that is missing, or a call that names no team of the trial, gives `unknown` and never `pass`. So
does a work call that names no `actor`, for the history, handoff and first-view checks. A blank or padded name is refused:
write null for what you do not know.

Some checks compare records with each other:

| Check | Passes when |
| --- | --- |
| `durations_agree` | every request and round of the run lies between its start (`run_start_us`) and its first stop, and the run is no longer than its one process (5 seconds of tolerance) |
| `rounds_complete` | at least three rounds, one after the other, each with an answer that began and ended in it and a tool result that came back in it. Without a tool result the check stays `unknown` |
| `handoff_recovered` | after the handoff (`at_us`) the recipient has every marker and keeps it, at least one of them is new to it, and the giver had answered before. The launcher rehearsal also checks that a resumed session is the same one and a successor's is new |
| `tool_returned` | a tool call that an answer asked for came back as a result in a later request of the same actor. An offered tool is not enough |
| `reviewer_first_view` | the reader answered before its judgement was sealed, and saw none of the withheld markers until then. The seal is `sealed_us`, or the reader's first `judgment` with `stage: initial` in the event stream. If both exist they must agree |
| `question_does_not_stop` | the host replied, the work that was running ended before the first stop, and work went on: an answer that uses a tool, or a numerical job. A last text without work does not count |

`attempts` counts every request. A logical call can have one more attempt after a failure without a result. `queue` is
the time from arrival to admission by the service, `first_response` runs to the first output. With fewer than 20 values
the report lists them all. `identity` shows the requested and the answering model for each purpose, the host's own
auxiliary calls included. The fixture answers under its own name and marks its calls `synthetic`. A trial with such a call
stays synthetic, also after an import.

`host_cpu_us` is the CPU of the launcher and its child processes. It is never charged to the optical allowance, which
only verified receipts can spend. It is null on Windows and for a run that the driver ended.

At the wall limit, or when you stop the driver, it asks each launcher and its process group to end and kills what is left
after 10 seconds. On Windows it ends the process tree at once. The evidence so far is still written.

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

**The current launcher reads no manifest.** The report then shows `manifest_delivery`, `arm_policy`, `call_limit` and the
other controls as `unsupported`. The driver passes the nearest [FAREMA assignment](farema.md#assignments) instead (L0
for `B0`, L1 for `B1`, L2 for `Full`), which does not enforce the arm. With `launch`, `--assignment` replaces it for all
teams. A driver that names the variable gives `unknown`.
If its own events show that it applied the manifest, say so under `controls` in the extra evidence: the tool does not read
that from the events. The headless host also offers no question tool, so
`question_does_not_stop` stays `unknown` there.

## Calibrate a real deployment

Do this only on a deployment you may use. The commands below reach your model service. The order follows the
[Figure 2 protocol v0.4](https://github.com/JunLin615/FAREMA/blob/c6c2d8e08f0a4a5efd7cc50a60eac694e49b867b/experiments/fig2-v0.4/calibration.md).
Finish one model on the whole node before you load the next: first DeepSeek v4.1 Flash, then Qwen-4.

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
   screening opens the next size. Then run only the size you want to adopt for the whole run limit. Warm up, then record at
   least three rounds per team, together and staggered. Do not shorten the history, lower the overlap or drop a slow
   record to make a tier pass.
5. **Import the records.** The driver sees processes, not model calls. Name every device of the deployment.
   All records use one clock, that of the model calls. For each `nvidia-smi` CSV, `--csv-start-us` gives the time of its
   first sample on that clock, negative if the monitor started first. The observer's stream starts at the run's own zero:
   `run_start_us` in the extra evidence says where that is on the clock of the model calls (0 without it).

   ```sh
   python tools/runtime_trials report two-teams --out two-teams.json --calls calls.ndjson --resources gpu.csv --csv-start-us 0 \
     --resources service.ndjson --device gpu-0 --device gpu-1 --observation run-1.json --events run-1.ndjson \
     --extra-evidence evidence.json --run-limit-h 3
   ```

6. **Record the reference cycles.** Plan six for each environment, two for each of the tasks W, C and T. The protocol's
   floor is each task once in each environment. Numerical work belongs to the tool that meters it. This one only reads
   the results. A shorter `--rehearsal` schedule never selects a budget. Record them with the number of teams that you will
   really run, and name the `deployment` and `concurrent_teams` in each row.
7. **Judge.**

   ```sh
   python tools/runtime_trials calibrate --deployment deepseek-v4.1-flash --trial one-team.json --trial two-teams.json \
     --cycles cycles.ndjson --run-limit-h 3 --budget-core-h 6 --repeats 5 --runs-in cluster-node \
     --environment small-server=2 --environment cluster-node/deepseek-v4.1-flash=2
   ```

   `--runs-in` is where this deployment runs. A tier counts only its own cycles from there. `--environment` names every
   planned configuration as `ENVIRONMENT[/DEPLOYMENT][=TEAMS]`, with 2 teams by default. One without enough cycles leaves the
   budget unselected. Cycles of any other configuration are listed as `left_out`: a slow test with an optional third team does
   not lengthen the runs of two.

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

**No tier can pass on the current launcher by itself.** It establishes few of the required controls, so a real trial
reads `failed` until your own evidence shows the others. A complete audit also needs the host CPU, which Windows does not
give.

`stable_teams` is the largest tier that passed, if every smaller one passed or was screened at full size (4 calls and 4 cores
per team). A short screening of one team and a full run of two therefore give two. `limited` means one team only. A failed
trial is not replaced by a better one of the same tier.

KV cache growth is projected only from the last sample to the run limit. What was measured until then is known to have fitted. Growth is what the lowest use gained since the middle third of the record, so a cache that fills once at the start does not count as growing. If it grew until the last third and then stood still, and that growth would not fit a longer run, the result stays `unknown`. After you change a deployment, start a new calibration under a new name.

## Files

Times are integer microseconds on a monotonic clock, that of the model calls unless noted. A null or absent value is unknown, never zero.

| File | One row or document |
| --- | --- |
| `os-optics.model-calls.v1` (NDJSON) | `call_id`, `status` (`ok`, `error`, `dropped`, `cancelled`, `open`) and `arrived_us` are required, and `ended_us` of an `ok` call. Optional: `logical_id`, `attempt`, `team`, `actor`, `purpose` (`work` or `auxiliary`), `requested_model`, `served_model`, `admitted_us`, `first_output_us`, `ended_us`, `finish_reason`, `input_bytes`, `input_cut`, `tools_offered`, `tools_missing` (`[]` when none was missing), `tool_calls` (ids that the answer asked for), `tool_results` (ids whose results the request carried), `markers_visible` (`mk:<team>:<name>`), `synthetic` |
| `os-optics.resource-samples.v1` (NDJSON) | `at_us`, `device` (`gpu-0`, or `host`), and any of `memory_used_bytes`, `memory_total_bytes`, `kv_used_bytes`, `kv_total_bytes`, cumulative `events` of the whole service (`out_of_memory`, `service_restarts`, `kv_evictions`, `kv_recomputes`, `lost_tasks`, `model_fallbacks`) |
| run observation (JSON) | `run_id`, `status`, `first_stop`, `stop_spent_us`, `spent_us`, `wall_us` (up to the first stop), `coverage`, `artifact_refs`, and optionally `stop_evidence.at_us` |
| events (NDJSON) | `run_id`, `source_id`, `at_us`, `actor`, `role`, `action`, `args`, `causes`. Read are `receipt` (total and running work), `signal` (questions to the user and their replies) and the initial `judgment` of a reviewer |
| cycles (NDJSON) | `environment`, `deployment`, `task`, `cycle`, `concurrent_teams`, `core_us`, `wall_us`, `synthetic`, and `recorded`: `false` for a warm-up. `cycle` is unique in its environment, across all numbers of teams |
| extra evidence (JSON) | team (`t1`, …) to `rounds`, `expect`, `handoffs`, `withheld`, `questions`, `controls` and `run_start_us`, as in a rehearsal's `evidence.json`. Rounds need `started_us` and `wall_us`, handoffs `at_us`, questions `asked_us` and `reply_sender` (without any, those of the event stream are used). Every `markers` is a list of `mk:<team>:<name>`, spelt exactly as in the calls. A `withheld` one must appear in some call of the team, or the first view stays `unknown`. The reviewer keeps its `actor` name after the disclosure |

`finish_reason` knows `stop`, `tool_calls`, `function_call`, `end_turn`, `tool_use` and `stop_sequence` as a normal end, and
`length`, `max_tokens` and `max_output_tokens` as a cut. Any other word is unknown.

Teams are named `t1`, `t2` and `t3` in the order of their manifests. `team` in the model calls uses the same names.

`python tools/runtime_trials observe --manifest manifest.json --observation run.json --events events.ndjson` checks one
observation against its receipts. Every execution counts once, by its last cumulative counters.

Model-call records hold no message text. The launcher's own output, session files and workspace do. Keep a trial's
folder private and share only what you have checked.
