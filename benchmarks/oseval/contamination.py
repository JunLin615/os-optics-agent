"""Non-overlap of the C2 workflow cases with the os-optics-kit worked cases.

The kit ships worked cases (``os_optics_kit/_data/cases/<case>/``: CASE.md, README.md, project.json, expected.json)
and skill pages (``os_optics_kit/_data/skills/**.md``) that an agent can read in its workspace. A C2 case must not
be answerable by copying one of them. Three checks:

- **bench screening** (the task-text rules of os-optics-bench ``tools/case_library.py``; its answer-key rules need a
  gold answer, which a workflow case does not have): against every kit case text
  and skill page, a brief whose word 5-grams overlap a document's by 0.72 or more (share of the smaller set) is a
  near duplicate, by 0.78 or more with digits erased a trivial numeric renaming, and a case whose numeric givens (the
  numbers of its task.json source and requirements that its brief states, two or more) all appear in one document
  repeats its givens;

- **text**: the share of a brief's word 8-grams that also appear in a kit case's CASE.md or README.md (the brief
  must not restate a kit case);
- **numbers**: distinctive numbers (five or more significant digits) of a C2 case (its brief, task.json and input
  files), matched
  against the numbers in the kit case files within a relative 1e-4, and the prescription of any reference Projects
  given and of a start Project among its inputs (surface radii, conics, aspheric coefficients, vertex positions, component
  positions), matched against the
  kit cases' prescriptions. A shared prescription value means the reference reproduces a kit solution. Catalog and
  standard constants (Fraunhofer lines, glass dispersion coefficients, the 45-degree quaternion) are not compared.

    python tools/check_contamination.py [--kit-cases DIR] [--project FILE ...] [--max-text-overlap 0.05]

``--kit-cases`` defaults to the installed os-optics-kit's cases. Prints one JSON line; exit 0 clean, 1 overlap.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

WORD = re.compile(r"[a-z0-9]+(?:[.'][a-z0-9]+)*")
NUMBER = re.compile(r"(?<![\w.])[-+]?\d+\.\d+(?:[eE][-+]?\d+)?")
KIT_TEXT = ("CASE.md", "README.md")
KIT_NUMBERS = ("project.json", "expected.json", "CASE.md", "README.md")
NGRAM = 8
BENCH_TOKEN = re.compile(r"[a-z]+|\d+(?:\.\d+)?", re.I)
BENCH_NUMBER = re.compile(r"(?<![a-z])\d+(?:\.\d+)?(?:e[+-]?\d+)?", re.I)
NEAR_DUPLICATE, NUMERIC_RENAMING = 0.72, 0.78
PRESCRIPTION_KEYS = {"radius_mm", "conic", "aspheric_coefficients", "vertex_z_mm", "position_mm"}
STANDARD = (404.6561, 435.8343, 479.9914, 486.1327, 546.074, 587.5618, 589.2938, 643.8469, 656.2725, 706.5188,
            852.11, 1013.98, 0.7071067811865476)


def _glass_constants() -> tuple[float, ...]:
    """The Sellmeier coefficients of the pinned glasses (``glasses.json``): catalog data, not a case's own numbers."""
    try:
        table = json.loads((Path(__file__).with_name("glasses.json")).read_text(encoding="utf-8"))["glasses"]
    except (OSError, ValueError, KeyError):
        return ()
    return tuple(float(v) for g in table.values() for key in ("b", "c_um2") for v in (g.get("dispersion") or {}).get(key, []))


GLASS_CONSTANTS = _glass_constants()


def kit_cases_dir() -> Path:
    import os_optics_kit

    return Path(os_optics_kit.__file__).resolve().parent / "_data" / "cases"


def ngrams(text: str, n: int = NGRAM) -> set[tuple[str, ...]]:
    words = WORD.findall(text.lower())
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def distinctive(text: str) -> set[float]:
    """Numbers written with five or more significant digits (common values like 632.8 or 25.4 are not distinctive)."""
    found = set()
    for token in NUMBER.findall(text):
        mantissa = token.lower().split("e")[0].lstrip("+-").replace(".", "").lstrip("0")
        if len(mantissa) >= 5:
            value = float(token)
            if value != 0.0 and not any(close(value, c, 1e-6) for c in STANDARD + GLASS_CONSTANTS):
                found.add(value)
    return found


def prescription(node: Any, key: str | None = None) -> set[float]:
    """Distinctive values under the prescription keys of a Project (catalog dispersion data is not a prescription)."""
    found: set[float] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            found |= prescription(v, k if k in PRESCRIPTION_KEYS else key)
    elif isinstance(node, list):
        for v in node:
            found |= prescription(v, key)
    elif key is not None and isinstance(node, (str, int, float)) and not isinstance(node, bool):
        found |= distinctive(f"{float(node)!r}" if isinstance(node, (int, float)) else str(node))
    return found


def project_prescription(path: Path) -> set[float]:
    try:
        return prescription(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def close(a: float, b: float, rel: float = 1e-4) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b))


def bench_ngrams(text: str, size: int = 5, *, erase_digits: bool = False) -> set[tuple[str, ...]]:
    tokens = BENCH_TOKEN.findall(text.lower())
    if erase_digits:
        tokens = ["#" if BENCH_NUMBER.fullmatch(t) else t for t in tokens]
    return set(zip(*(tokens[i:] for i in range(size)))) if len(tokens) >= size else set()


def bench_overlap(a: str, b: str, erase_digits: bool = False) -> float:
    first, second = bench_ngrams(a, erase_digits=erase_digits), bench_ngrams(b, erase_digits=erase_digits)
    return len(first & second) / min(len(first), len(second)) if first and second else 0.0


def numbers_of(text: str) -> set[float]:
    return {float(t) for t in BENCH_NUMBER.findall(text.lower())}


def givens(task: dict[str, Any]) -> set[float]:
    """The numeric givens of a case: every number of its task.json source and requirements."""
    found: set[float] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k != "text":
                    visit(v)
        elif isinstance(node, list):
            for v in node:
                visit(v)
        elif isinstance(node, (int, float)) and not isinstance(node, bool):
            found.add(float(node))
    visit(task.get("source"))
    visit(task.get("requirements"))
    return found


def kit_documents(root: Path) -> dict[str, str]:
    """Every text an agent can read in the kit: each case's CASE.md and README.md, and each skill page."""
    docs = {}
    for case in sorted(p for p in root.iterdir() if p.is_dir()):
        for f in KIT_TEXT:
            if (case / f).is_file():
                docs[f"cases/{case.name}/{f}"] = (case / f).read_text(encoding="utf-8", errors="replace")
    skills = root.parent / "skills"
    if skills.is_dir():
        for page in sorted(skills.rglob("*.md")):
            docs[f"skills/{page.relative_to(skills).as_posix()}"] = page.read_text(encoding="utf-8", errors="replace")
    return docs


def bench_screen(task: dict[str, Any], text: str, documents: dict[str, str]) -> list[str]:
    """The os-optics-bench leakage screen of one case against the kit documents."""
    problems = []
    ours = givens(task) & numbers_of(text)  # the quantities the brief states, not the scorer's settings
    for name, body in documents.items():
        if BENCH_TOKEN.findall(body.lower()) == BENCH_TOKEN.findall(text.lower()):
            problems.append(f"brief duplicates {name}")
        elif bench_overlap(body, text) >= NEAR_DUPLICATE:
            problems.append(f"brief nearly duplicates the wording of {name}")
        elif bench_overlap(body, text, erase_digits=True) >= NUMERIC_RENAMING:
            problems.append(f"brief is a trivial numeric renaming of {name}")
        if len(ours) >= 2 and ours <= numbers_of(body):
            problems.append(f"{name} repeats all {len(ours)} numeric givens of the case")
    return problems


def kit_corpus(root: Path) -> dict[str, dict[str, Any]]:
    corpus = {}
    for case in sorted(p for p in root.iterdir() if p.is_dir() and (p / "CASE.md").is_file()):
        text = "\n".join((case / f).read_text(encoding="utf-8", errors="replace") for f in KIT_TEXT if (case / f).is_file())
        numbers = set()
        for f in KIT_NUMBERS:
            if (case / f).is_file():
                numbers |= distinctive((case / f).read_text(encoding="utf-8", errors="replace"))
        corpus[case.name] = {"ngrams": ngrams(text), "numbers": numbers,
                             "prescription": project_prescription(case / "project.json")}
    corpus["__documents__"] = {"documents": kit_documents(root)}
    return corpus


def shared_numbers(ours: Iterable[float], theirs: set[float]) -> list[float]:
    return sorted({a for a in ours for b in theirs if close(a, b)})


def check_case(task_dir: Path, corpus: dict[str, dict[str, Any]], projects: Iterable[Path] = (),
               max_text_overlap: float = 0.05) -> dict[str, Any]:
    task = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    briefs = {v["brief"] for v in task["variants"].values()}
    text = "\n".join((task_dir / b).read_text(encoding="utf-8") for b in sorted(briefs))
    grams = ngrams(text)
    numbers = distinctive(text) | distinctive((task_dir / "task.json").read_text(encoding="utf-8"))
    ours: set[float] = set()
    for p in projects:
        ours |= project_prescription(Path(p))
    for item in task.get("inputs") or []:  # starting files the agent is given: their numbers, and a start Project's
        path = task_dir / item["path"]     # prescription, must not be a kit case's either
        numbers |= distinctive(path.read_text(encoding="utf-8", errors="replace"))
        if path.suffix == ".json":
            ours |= project_prescription(path)
    problems, worst = [], {"text": (0.0, None), "numbers": []}
    documents = (corpus.get("__documents__") or {}).get("documents") or {}
    problems += bench_screen(task, text, documents)
    worst["bench"] = max(((round(bench_overlap(body, text), 4), name) for name, body in documents.items()),
                         default=(0.0, None))
    for name, kit in corpus.items():
        if name == "__documents__":
            continue
        overlap = len(grams & kit["ngrams"]) / len(grams) if grams else 0.0
        if overlap > worst["text"][0]:
            worst["text"] = (round(overlap, 4), name)
        if overlap > max_text_overlap:
            problems.append(f"brief shares {overlap:.1%} of its word {NGRAM}-grams with kit case {name}")
        for label, values, theirs in (("brief/task", numbers, kit["numbers"]),
                                      ("reference Project", ours, kit["prescription"])):
            hits = shared_numbers(values, theirs)
            if hits:
                worst["numbers"].append({"kit_case": name, "in": label, "values": hits[:10]})
                problems.append(f"{label} shares {len(hits)} distinctive number(s) with kit case {name}: {hits[:5]}")
    return {"case_id": task["case_id"], "ok": not problems, "problems": problems,
            "max_text_overlap": {"share": worst["text"][0], "kit_case": worst["text"][1]},
            "max_bench_overlap": {"share": worst["bench"][0], "document": worst["bench"][1]},
            "kit_documents": len(documents),
            "shared_numbers": worst["numbers"]}


def oseval_cases(benchmarks: Path) -> list[Path]:
    out = []
    for task in sorted(benchmarks.glob("*/task.json")):
        if json.loads(task.read_text(encoding="utf-8")).get("scorer") == "oseval":
            out.append(task.parent)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cases", nargs="*", type=Path, help="case directories (default: every oseval case)")
    parser.add_argument("--kit-cases", type=Path)
    parser.add_argument("--project", type=Path, action="append", default=[],
                        help="CASE_ID=FILE: a reference Project of that case to check for kit prescriptions")
    parser.add_argument("--max-text-overlap", type=float, default=0.05)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    cases = args.cases or oseval_cases(root)
    corpus = kit_corpus(args.kit_cases or kit_cases_dir())
    refs: dict[str, list[Path]] = {}
    for item in map(str, args.project):
        case_id, _, path = item.partition("=")
        refs.setdefault(case_id, []).append(Path(path))
    results = [check_case(c, corpus, refs.get(c.name, []), args.max_text_overlap) for c in cases]
    ok = all(r["ok"] for r in results)
    print(json.dumps({"ok": ok, "kit_cases": len(corpus) - 1, "cases": results}, separators=(",", ":")))
    return 0 if ok else 1
