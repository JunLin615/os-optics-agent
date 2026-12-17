"""Generate the workspace instruction files (AGENTS.md, CLAUDE.md) from one source and check them (contract C7).

    python tools/render_instructions.py           write every output listed in templates/hosts.json
    python tools/render_instructions.py --check   exit 1 when an output drifted from the source or breaks a limit

The source is Markdown. A block between ``<!-- host: a,b -->`` and ``<!-- /host -->`` is kept only in the outputs
whose host list names one of its hosts; every other line is shared. Prints one JSON line.

Limits (``templates/hosts.json``, each with its ``*_basis``): ``max_bytes`` is the host's measured instruction limit;
``max_lines`` is a looser review budget that keeps the file short, not a host limit.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "templates" / "hosts.json"
OPEN = re.compile(r"^<!--\s*host:\s*([a-z0-9_,\s-]+?)\s*-->\s*$")
CLOSE = re.compile(r"^<!--\s*/host\s*-->\s*$")
HEADER = "<!-- Generated from {source} by tools/render_instructions.py for {hosts}. Edit the source, not this file. -->"


class TemplateError(ValueError):
    pass


def render(source: str, hosts: list[str], source_name: str) -> str:
    out: list[str] = [HEADER.format(source=source_name, hosts=", ".join(hosts))]
    keep: bool | None = None
    for number, line in enumerate(source.splitlines(), start=1):
        opened = OPEN.match(line)
        if opened:
            if keep is not None:
                raise TemplateError(f"line {number}: nested host block")
            names = {name.strip() for name in opened.group(1).split(",") if name.strip()}
            keep = bool(names & set(hosts))
            continue
        if CLOSE.match(line):
            if keep is None:
                raise TemplateError(f"line {number}: host block closed without opening")
            keep = None
            continue
        if "<!--" in line and "host" in line:
            raise TemplateError(f"line {number}: malformed host marker")
        if keep is False:
            continue
        out.append(line)
    if keep is not None:
        raise TemplateError("unclosed host block")
    return "\n".join(out).rstrip("\n") + "\n"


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
    source_path = ROOT / config["source"]
    source = source_path.read_text(encoding="utf-8")
    report = {"status": "OK", "outputs": []}
    for output in config["outputs"]:
        target = ROOT / output["path"]
        try:
            text = render(source, output["hosts"], config["source"])
        except TemplateError as exc:
            print(json.dumps({"status": "ERROR", "error": str(exc)}))
            return 4
        entry = {"path": output["path"], "lines": text.count("\n"), "bytes": len(text.encode("utf-8"))}
        problems = limits(text, config)
        if args.check:
            # a Windows checkout may turn LF into CRLF; .gitattributes pins LF, and the comparison ignores it either way
            current = target.read_bytes().decode("utf-8").replace("\r\n", "\n") if target.exists() else None
            if current != text:
                problems.append("drifted from the source (run tools/render_instructions.py)")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
        if problems:
            entry["problems"] = problems
            report["status"] = "FAIL"
        report["outputs"].append(entry)
    print(json.dumps(report, separators=(",", ":")))
    return 0 if report["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
