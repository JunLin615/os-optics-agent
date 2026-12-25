"""Generate the workspace instruction files (AGENTS.md, CLAUDE.md) from one source and check them (contract C7).

    python tools/render_instructions.py           write every output listed in templates/hosts.json
    python tools/render_instructions.py --check   exit 1 when an output drifted from the source or breaks a limit

Every output is the source below one header line, byte for byte the same: DSH reads AGENTS.md and CLAUDE.md, and leaves
the second out of the prompt only when it equals the first. Prints one JSON line.

Limits (``templates/hosts.json``, each with its ``*_basis``): ``max_bytes`` is the host's measured instruction limit;
``max_lines`` is a looser review budget that keeps the file short, not a host limit.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "templates" / "hosts.json"
HEADER = "<!-- Generated from {source} by tools/render_instructions.py. Edit the source, not this file. -->"


def render(source: str, source_name: str) -> str:
    return "\n".join([HEADER.format(source=source_name), *source.splitlines()]).rstrip("\n") + "\n"


def limits(text: str, config: dict) -> list[str]:
    problems = []
    lines = text.count("\n")
    size = len(text.encode("utf-8"))
    if size > config["max_bytes"]:
        problems.append(f"{size} bytes > {config['max_bytes']} (the host's instruction limit)")
    if lines > config["max_lines"]:
        problems.append(f"{lines} lines > {config['max_lines']} (the review budget: move detail into the skill pages "
                        "or raise max_lines in templates/hosts.json with its reason)")
    if "\r" in text:
        problems.append("CR line endings")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="check only; write nothing")
    args = parser.parse_args(argv)
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    text = render((ROOT / config["source"]).read_text(encoding="utf-8"), config["source"])
    problems = limits(text, config)
    report = {"status": "OK", "outputs": []}
    for output in config["outputs"]:
        target = ROOT / output["path"]
        entry = {"path": output["path"], "lines": text.count("\n"), "bytes": len(text.encode("utf-8"))}
        drift = []
        if args.check:
            # a Windows checkout may turn LF into CRLF; .gitattributes pins LF, and the comparison ignores it either way
            current = target.read_bytes().decode("utf-8").replace("\r\n", "\n") if target.exists() else None
            if current != text:
                drift.append("drifted from the source (run tools/render_instructions.py)")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
        if problems or drift:
            entry["problems"] = problems + drift
            report["status"] = "FAIL"
        report["outputs"].append(entry)
    print(json.dumps(report, separators=(",", ":")))
    return 0 if report["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
