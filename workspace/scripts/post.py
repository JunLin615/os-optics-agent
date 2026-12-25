"""Evidence artifacts of one saved run: summary, monitor table, layout pictures and optional MTF.

    python scripts/post.py RUN [--name NAME] [--views iso,top] [--section] [--mtf PLANE]... [--overwrite]

Writes results/post/NAME/ (default NAME: the run directory's name):
  summary.json       the kit summary of the run (targets, outcome, identity)
  monitors.json      per observation plane: status, power and quantity state, read by the engine
  snapshot/          headless layout pictures from 'os-optics view --snapshot' (PNG, scene_summary.json, legend.md)
  mtf-PLANE/         'os-optics-kit mtf' table and JSON of an imaging analysis at PLANE (imaging designs);
                     figures too when matplotlib is installed (pip install "os-optics-kit[plot]")
  manifest.json      every file written here with its role and SHA-256

A run of a Project with configurations: summary.json and monitors.json hold every configuration, and the pictures and
the MTF of each are in a folder with its name.

Prints one JSON line with an 'artifacts' list of ROLE=FILE pairs, ready for evaluate.py --artifact or
'os-optics-kit node commit --artifact'. Nothing here opens a browser or prints bulky data.
Exit: 0 every requested artifact written, 1 some artifact failed (named in 'failed'), 4 refused.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (RESULTS, ScriptError, compact_summary, emit, engine_step, fail, fresh_dir, kit_step, rel,  # noqa: E402
                     run_summary)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def role_of(name: str, path: Path, taken: dict[str, Path]) -> str:
    """The artifact role of ``path``: ``name`` in the characters the design tree takes (1-64 of a-z, 0-9, ``_.-``), with
    the file's type, then a number, where another file has that role."""
    def fit(text: str, end: str = "") -> str:
        return re.sub(r"[^a-z0-9_.-]+", "-", text.lower())[:64 - len(end)] + end
    role = fit(name)
    if role in taken:
        role = fit(name, f"-{path.suffix[1:].lower()}")
    number = 2
    while role in taken:
        role, number = fit(name, f"-{number}"), number + 1
    return role


def parts_of(run: Path) -> dict[str, Path]:
    """The folders that hold the results of ``run``, by configuration id ("" for a Project without configurations)."""
    entries = json.loads((run / "manifest.json").read_text(encoding="utf-8")).get("configurations")
    if not isinstance(entries, list) or not (run / "configurations").is_dir():
        return {"": run}
    return {e["configuration_id"]: run / e["directory"] for e in entries}


def monitors(parts: dict[str, Path], out: Path) -> Path:
    table = []
    for cid, run in parts.items():
        log = out / (f"monitors-{cid}.log" if cid else "monitors.log")
        code, data, _ = engine_step("results", "monitors", run, log=log)
        if code != 0 or not isinstance(data, list):
            reason = data.get("error") if isinstance(data, dict) else None  # the Engine's refusal, on stdout
            raise ScriptError("MONITORS_FAILED", "os-optics results monitors failed", reason=reason, log=rel(log))
        table += [{**({"configuration_id": cid} if cid else {}), "id": m.get("observation_id"),
                   "status": m.get("status"), "quantity_state": m.get("quantity_state"), "issue_codes": m.get("issue_codes"),
                   "origin_mm": (m.get("plane") or {}).get("origin_mm")} for m in data]
    path = out / "monitors.json"
    path.write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--name")
    parser.add_argument("--views", default="iso,top", help="comma-separated snapshot views (os-optics view --views)")
    parser.add_argument("--section", action="store_true", help="also draw the true-scale section of every element")
    parser.add_argument("--mtf", action="append", default=[], metavar="PLANE", help="MTF at an image plane")
    parser.add_argument("--no-snapshot", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        run = args.run.resolve()
        if not (run / "manifest.json").is_file():
            raise ScriptError("RUN_NOT_FOUND", f"{rel(run)} is not a saved run directory")
        out = fresh_dir(RESULTS / "post" / (args.name or run.name), args.overwrite)
        out.mkdir(parents=True, exist_ok=True)
        code, summary, _ = run_summary(run, log=out / "summary.log")
        if not isinstance(summary, dict):
            raise ScriptError("SUMMARY_FAILED", "os-optics-kit summary failed", log=rel(out / "summary.log"))
        (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
        parts = parts_of(run)
        failed = [{"artifact": cid, "reason": "the Engine could not run this configuration"}
                  for cid, part in parts.items() if not (part / "manifest.json").is_file()]
        parts = {cid: part for cid, part in parts.items() if (part / "manifest.json").is_file()}
        roles: dict[str, Path] = {"summary": out / "summary.json", "monitors": monitors(parts, out)}
        mtf: dict[str, dict] = {}
        for cid, part in parts.items():
            home, name = (out / part.name, f"{cid}-") if cid else (out, "")
            home.mkdir(exist_ok=True)
            if not args.no_snapshot:
                cmd = ["view", str(part), "--no-browser", "--snapshot", str(home / "snapshot"), "--views", args.views]
                if args.section:
                    cmd += ["--section", "ALL"]
                code, _, _ = engine_step(*cmd, log=home / "snapshot.log")
                pngs = sorted((home / "snapshot").glob("*.png")) if code == 0 else []
                for png in pngs:
                    roles[role_of(f"{name}layout-{png.stem}", png, roles)] = png
                if not pngs:
                    failed.append({"artifact": f"{name}snapshot", "log": rel(home / "snapshot.log")})
            for plane in args.mtf:
                target, label = home / f"mtf-{plane}", f"{cid}/{plane}" if cid else plane
                # figures need os-optics-kit[plot]
                extra = [] if importlib.util.find_spec("matplotlib") else ["--no-figures"]
                code, data, _ = kit_step("mtf", part, "--monitor", plane, "--out", target, *extra,
                                         log=home / f"mtf-{plane}.log")
                files = sorted(p for p in target.glob("*") if p.is_file()) if target.is_dir() else []
                counts = data.get("counts", {}) if isinstance(data, dict) else {}
                mtf[label] = {"exit": code, **{k: counts[k] for k in ("usable_curves", "declined_curves",
                                                                      "not_converged_curves") if k in counts}}
                for path in files:
                    roles[role_of(f"{name}mtf-{plane}-{path.stem}", path, roles)] = path
                if not files:
                    failed.append({"artifact": f"{name}mtf-{plane}", "log": rel(home / f"mtf-{plane}.log")})
        manifest = {"schema": "os-optics-agent.post-manifest", "schema_version": 1, "run": rel(run),
                    "files": [{"role": role, "path": rel(path), "sha256": sha256(path), "bytes": path.stat().st_size}
                              for role, path in roles.items()]}
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        brief = compact_summary(summary)
    except ScriptError as exc:
        return fail(exc)
    emit({"status": "DONE" if not failed else "PARTIAL", "out": rel(out), "run": rel(run),
          "requirement_outcome": brief["requirement_outcome"], "targets": brief["targets"],
          "artifacts": [f"{role}={rel(path)}" for role, path in roles.items()], "mtf": mtf, "failed": failed},
         overflow_name=f"post-{args.name or run.name}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
