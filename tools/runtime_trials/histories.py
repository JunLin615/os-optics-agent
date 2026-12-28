"""Prepare isolated siblings at a completed tool result and inspect the next headless request.

From tools/: python -B -m runtime_trials.histories --out NEW_FOLDER [--bundle PORTABLE_FOLDER]
The fixture has no live model, optical job or study material. Only the portable path runs a host.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import assignments, launcher, managed, reviewer
from .joined import HOST_FILE, MANIFEST_ENV
from .mock_model import MODEL_ID, Script, TrialModel, material_marker, script_marker
from .records import (TrialError, clean_folder, is_name, is_token, launch_name, make_manifest, read_json,
                      write_json, write_new)

HISTORY_ENV = "OS_OPTICS_RUN_HISTORY"
SCHEMA = "os-optics.run-history.v1"
CONTEXT = 128_000
BRIEF = f"{script_marker('t1', 'lead')} Inspect the existing measurement and report."
READINGS = [{"quantity": "efl", "unit": "mm", "value": 20.0}]


def validate(history: dict, brief: str) -> list[dict]:
    """Accept one public brief followed by complete groups of calls and matching results, in order."""
    if not isinstance(history, dict) or set(history) != {"schema", "messages"} or history["schema"] != SCHEMA:
        raise TrialError(f"expected {SCHEMA}")
    rows = history["messages"]
    if not is_name(brief) or not isinstance(rows, list) or len(rows) < 3 or rows[0] != {"role": "user", "text": brief}:
        raise TrialError("history must start with the original brief and end with a result")
    seen, index = set(), 1
    while index < len(rows):
        turn = rows[index]
        if not isinstance(turn, dict) or set(turn) - {"role", "text", "calls"} or turn.get("role") != "assistant" or \
                not isinstance(turn.get("text", ""), str) or not isinstance(turn.get("calls"), list) or not turn["calls"]:
            raise TrialError("expected visible assistant text and tool calls")
        index += 1
        for call in turn["calls"]:
            if not isinstance(call, dict) or set(call) != {"id", "name", "arguments"} or not is_token(call["id"]) or \
                    call["id"] in seen or not is_token(call["name"]) or not isinstance(call["arguments"], dict):
                raise TrialError("invalid or repeated tool call")
            seen.add(call["id"])
            result = rows[index] if index < len(rows) else None
            if not isinstance(result, dict) or set(result) - {"role", "id", "name", "text", "is_error"} or \
                    not {"role", "id", "name", "text"} <= set(result) or type(result.get("is_error", False)) is not bool or \
                    result["role"] != "tool" or result["id"] != call["id"] or result["name"] != call["name"] or \
                    not isinstance(result["text"], str):
                raise TrialError("missing or mismatched tool result")
            index += 1
    return rows


def fixture(long: bool) -> dict:
    """Visible history only. The reader's earlier result has no live receipt or authority."""
    messages = [{"role": "user", "text": BRIEF}]
    for index in range(36 if long else 1):
        call = {"id": f"read-{index}", "name": "read", "arguments": {"file_path": "prior.json"}}
        marker = material_marker("t1", f"m{index}", "fixture")
        reading = f"{marker} {json.dumps(READINGS)}"
        messages += [{"role": "assistant", "text": "Inspect the stored observation.", "calls": [call]},
                     {"role": "tool", "id": call["id"], "name": call["name"],
                      "text": reading.ljust(8000, "x") if long else reading}]
    return {"schema": SCHEMA, "messages": messages}


def prepare(run: launcher.Run, *, history: dict, brief: str, readings: list, files: dict[str, str]) -> dict:
    """Seed a fresh run. No session, credentials, ledger, caches or permissions travel with plain public files."""
    rows = validate(history, brief)
    evidence = reviewer.raw_evidence(brief, readings)
    if run.processes or any(run.workspace.iterdir()):
        raise TrialError("history requires an unused workspace and session")
    if any(not is_token(name) or name.lower() == "prior.json" or not isinstance(content, str)
           for name, content in files.items()):
        raise TrialError("use plain file names for the public starting files")
    raw = write_json(run.host / "history.json", history)
    prior = write_json(run.workspace / "prior.json", evidence)
    for name, content in files.items():
        write_new(run.workspace / name, content)
    run.env[HISTORY_ENV] = str(raw)
    cut = {"run_id": run.manifest["run_id"], "budget_us": run.manifest["budget_us"],
           "assignment_sha256": reviewer.digest(run.manifest.get("assignment")),
           "files_sha256": reviewer.digest(files), "prior_sha256": hashlib.sha256(prior.read_bytes()).hexdigest(),
           "history_sha256": hashlib.sha256(raw.read_bytes()).hexdigest(), "messages": len(rows)}
    write_json(run.host / "cut.json", cut)
    return cut


class Observer(TrialModel):
    """Count user turns separately from system instructions at the actual endpoint."""

    def _begin(self, body, run=None):
        call, script, step, fault = super()._begin(body, run)
        call["brief_turns"] = sum(message.get("role") == "user" for message in body["messages"])
        return call, script, step, fault


def trace(cut: dict, stream: dict, calls: list[dict]) -> dict:
    """Link native compaction to the next request by the same actor, keeping endpoint evidence separate."""
    events = stream["all_events"]
    loaded = [e["args"] for e in events if e["action"] == "history-loaded"]
    attached = loaded[0] if len(loaded) == 1 else {}
    ids, digests = attached.get("ids") or [], attached.get("digests") or []
    matched = (attached.get("sha256") == cut["history_sha256"] and
               attached.get("messages") == len(ids) == len(digests) == cut["messages"]) if loaded else None
    sequence = attached.get("seqs") or []
    positions = dict(zip(sequence, ids)) if matched and len(sequence) == len(ids) else {}
    requests, reductions, retries, windows = [], [], [], []
    for event in events:
        args = event["args"]
        if event["action"] == "call-input":
            request = {key: args.get(key) for key in ("call", "purpose", "ids", "digests", "messages")}
            request["actor"] = event.get("actor")
            visible = list(zip(request["ids"] or [], request["digests"] or []))
            request["unchanged_positions"] = [n for n, pair in enumerate(zip(ids, digests), 1)
                                              if pair[0] is not None and pair in visible] if matched and visible else None
            requests.append(request)
            for operation in reductions:
                if operation["actor"] is not None and operation["actor"] == request["actor"] and operation["next_call"] is None:
                    operation["next_call"] = request["call"]
        elif event["action"] == "compaction":
            seqs = args.get("shadowed_seqs")
            reductions.append({"actor": event.get("actor"), "next_call": None,
                               "affected_ids": [positions.get(n) for n in seqs] if isinstance(seqs, list) else None,
                               **{key: args.get(key) for key in ("phase", "failed", "replaced_tokens", "replaced_events")}})
        elif event["action"] == "model-retry":
            retries.append({key: args.get(key) for key in ("retry", "http_status", "code")})
        elif event["action"] == "model-context":
            windows.append(args.get("context_window"))
    observed = [{"call_id": c["call_id"], "messages": c["messages"], "input_bytes": c["input_bytes"],
                 "estimated_input_tokens": max(1, c["input_bytes"] // 4), "user_turns": c["brief_turns"],
                 "visible_markers": [reviewer.digest(m) for m in c["markers_visible"]],
                 "result_digests": c["tool_result_sha256"], "status": c["status"]} for c in calls]
    # The fixture issues no parallel calls. Refuse to align retries or ambiguous histories by position.
    if requests and len(requests) == len(observed) and not retries and len({r["actor"] for r in requests}) == 1:
        for request, inbound in zip(requests, observed):
            request["endpoint_call"] = inbound["call_id"]
    complete = stream["usable"] and stream["closed"] and not stream["problems"]
    compression = any("compression" in s.get("channels", []) for s in (stream.get("header") or {}).get("sources", []))
    summary = any(r["phase"] == "summary" and r["failed"] is False for r in reductions)
    return {"history_loaded": matched, "complete": complete, "context_limit": CONTEXT,
            "seed_ids": ids, "seed_digests": digests, "seed_sequences": sequence, "requests": requests, "outbound": observed,
            "observed_windows": windows, "compaction": reductions,
            "summary_observed": summary if complete and compression or summary else None, "model_retries": retries,
            "no_compaction": not reductions if complete and compression else None, "trigger": None,
            "live_jobs": sum(e["action"] == "job" for e in events) if complete else None}


def _judge(body: bytes) -> dict:
    """Stateless scripted reviewer. It gets only the request that would go to the local model."""
    packet = json.loads(body)["packet"]
    return {"verdict": "unknown", "finding": f"The packet contains {len(packet['readings'])} raw readings."}


def rehearse(out: Path, *, bundle: Path | None = None) -> dict:
    """Two source lengths and two isolated runs each. No bundle means preparation and read-only reviews only."""
    root = clean_folder(out)
    if bundle is not None:
        bundle = bundle.absolute()
        launcher._plain_paths(bundle, root)
        identity = launcher.inspect_bundle(bundle)
        if not launcher.reads_manifest(bundle, HISTORY_ENV) or not (bundle / HOST_FILE).is_file():
            raise TrialError("the portable host needs the managed history loader and run observer")
    else:
        identity = None
    reports = []
    with Observer(dispatched=True) as model:
        model.script("t1", "lead", Script("Observation read."))
        for long in (False, True):
            history = fixture(long)
            for _ in range(2):
                name = launch_name("branch")
                manifest = make_manifest(name, arm="B1", assignment=assignments.assignment("fixed-both"))
                profile = launcher.FIXTURE_PROFILE.format(base_url=model.run_url("t1", name), key=launcher.FIXTURE_KEY,
                                                           model=MODEL_ID, context=CONTEXT)
                plugins = [{"id": "os-optics-run-host", "name": "{bundle_uri}/" + HOST_FILE, "config": {
                    "observation": {"stream": "{events}", "local": "{host}/local.ndjson", "report": "{observation}"}}}]
                run = launcher.Run(bundle or root, clean_folder(root / name), manifest, profile=profile,
                                   env={launcher.FIXTURE_KEY: "fixture"}, manifest_env=MANIFEST_ENV,
                                   host_plugins=plugins if bundle else ())
                cut = prepare(run, history=history, brief=BRIEF, readings=READINGS,
                              files={"project.json": assignments.design(), "example.py": "print(1)\n"})
                # The prior measurements enter the reviewer before the first live computation.
                reviews = reviewer.compare(run.host / "reviews", **read_json(run.workspace / "prior.json"),
                                           history=json.dumps(history), model=MODEL_ID, complete=_judge)
                report = {"cut": cut, "review": reviews, "observed": None}
                if bundle:
                    process = run.start("run", BRIEF)
                    record = managed.read_run(run, "run", model.calls())
                    report["observed"] = trace(cut, record.stream, record.calls)
                    report["observed"].update(exit_code=process["exit_code"], dispatched_tools=len(process["tool_calls"]))
                reports.append(report)
    result = {"schema": "os-optics.history-rehearsal.v1", "synthetic": True, "bundle": identity, "branches": reports}
    write_json(root / "report.json", result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args(argv)
    try:
        result = rehearse(args.out, bundle=args.bundle)
    except (OSError, TrialError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    seen = [row["observed"] for row in result["branches"] if row["observed"]]
    print(json.dumps({"report": str(args.out / "report.json"), "prepared": len(result["branches"]),
                      "loaded": sum(row["history_loaded"] is True for row in seen) if seen else None}))
    return int(any(r["exit_code"] != 0 or r["history_loaded"] is not True or not r["outbound"] or not r["requests"] or
                   r["live_jobs"] != 0 or r["dispatched_tools"] for r in seen))


if __name__ == "__main__":
    raise SystemExit(main())
