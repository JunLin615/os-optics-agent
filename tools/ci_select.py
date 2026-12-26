"""What the ci workflow runs, and whether every job it chose passed (policy: docs/ci.md).

The workflow starts by hand only and then runs the full scope (--event workflow_dispatch). Without --event this prints
the scope that fits the committed changes against --base, to choose checks to run locally.

    python tools/ci_select.py [--base REF] [--event pull_request|workflow_dispatch] [--github-output FILE] [--json]
    python tools/ci_select.py --gate          check the finished jobs ($NEEDS: the workflow's toJSON(needs))

Standard library only: it runs before anything is installed.

Three scopes:

  docs   only prose that no shipped file is built from: the lock and docs checks and the tests that read the
         README and the guides, on Linux, without the engine.
  full   a run started by hand, a change to anything the distribution ships or every test shares (the lock, the bundle
         tool, packaging, the workflows, the test fixtures, ...), a path no rule names, or a change that cannot be
         read: every test on Linux and on Windows.
  normal anything else: every test on Linux; on Windows every test except the long numerical ones, which run there
         too when a file they exercise changed.

Deleted files and both names of a renamed file count as changed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LINUX = "ubuntu-latest"
WINDOWS = "windows-latest"


def _rule(pattern: str) -> re.Pattern:
    return re.compile(rf"^(?:{pattern})$")


# Prose nothing ships or is generated from. The tests that read some of it run in the docs scope (DOCS_TESTS).
DOCS = _rule(r"docs/.*\.md|README\.md")
DOCS_TESTS = ["tests/test_bundle_release.py", "tests/test_launcher_children.py", "tests/test_bundle_lock.py",
              "tests/test_launcher_user_space.py"]

# What the distribution ships or builds from, and what every test shares: Linux and Windows run everything.
FULL = _rule(
    r"versions\.lock\.json|tools/oso_bundle\.py|tools/oso_smoke\.py|packaging/(?!launcher/).*|"
    r"\.github/.*|\.gitattributes|\.gitignore|workspace/requirements\.txt|tests/conftest\.py|tests/fixtures/.*|"
    r"tools/ci_select\.py|tests/test_ci_select\.py|"
    # every archive ships these two (oso_bundle.py copies them into the build)
    r"LICENSE|THIRD_PARTY_NOTICES\.md"
)

# Everything else this repository holds; a path none of these names runs everything (FULL).
KNOWN = _rule(
    r"benchmarks/.*|workspace/.*|templates/.*|packaging/launcher/.*|tools/[\w-]+\.py|tools/runtime_trials/.*|"
    r"tests/test_\w+\.py"
)

# Long numerical tests: on Windows only when a file they exercise (or the test itself) changed. They run the
# engine through the starter scripts and the verifier or scorer; Linux runs them for every change.
LONG = {
    "tests/test_c2_scorer.py": _rule(r"benchmarks/.*|workspace/.*|tools/(?:score_run|audit_trace|check_contamination)\.py"),
    "tests/test_c2_contracts.py": _rule(r"benchmarks/.*|workspace/.*|tools/(?:score_run|audit_trace|check_contamination)\.py"),
    "tests/test_verify.py": _rule(r"benchmarks/.*|workspace/.*"),
    "tests/test_design_binding_scripts.py": _rule(r"benchmarks/.*|workspace/.*"),
    "tests/test_schemas.py": _rule(r"benchmarks/.*|workspace/.*"),
}

TEST_NAME = re.compile(r"^tests/test_\w+\.py$")


def existing_tests(root: Path = REPO) -> list[str]:
    return sorted(f"tests/{p.name}" for p in (root / "tests").glob("test_*.py"))


def plan(files: list[str] | None, tests: list[str], *, event: str = "pull_request", problem: str | None = None) -> dict:
    """The scope and the per-platform test lists for the changed paths (None: they could not be read)."""
    reasons: list[str] = []
    missing = sorted({*LONG, *DOCS_TESTS} - set(tests))
    if event != "pull_request":
        scope = "full"
        reasons.append(f"a {event} run tests everything on both platforms")
    elif files is None or not files:
        scope = "full"
        reasons.append(f"everything: {problem or 'no changed file was found'}")
    elif missing:
        scope = "full"
        reasons.append(f"everything: tools/ci_select.py names tests that do not exist ({', '.join(missing)})")
    else:
        full = [f for f in files if FULL.match(f)]
        unknown = [f for f in files if not FULL.match(f) and not DOCS.match(f) and not KNOWN.match(f)]
        product = [f for f in files if not DOCS.match(f)]
        if full or unknown:
            scope = "full"
            if full:
                reasons.append(f"shipped or shared files: {', '.join(full[:5])}{' ...' if len(full) > 5 else ''}")
            if unknown:
                reasons.append(f"paths no rule names: {', '.join(unknown[:5])}{' ...' if len(unknown) > 5 else ''}")
        elif product:
            scope = "normal"
            reasons.append(f"changed: {', '.join(product[:5])}{' ...' if len(product) > 5 else ''}")
        else:
            scope = "docs"
            reasons.append(f"prose only: {', '.join(files[:5])}{' ...' if len(files) > 5 else ''}")

    windows: list[str] = []
    skipped: list[str] = []
    if scope == "normal":
        for test in tests:
            trigger = LONG.get(test)
            if trigger is None or test in files or any(trigger.match(f) for f in files):
                windows.append(test)
            else:
                skipped.append(test)
    elif scope == "full":
        windows = list(tests)
    oses = [] if scope == "docs" else [LINUX, WINDOWS]
    return {
        "scope": scope,
        "oses": oses,
        # an empty list here means every test; the workflow passes a list only when it is a subset
        "windows_tests": windows if skipped else [],
        "windows_skipped": skipped,
        "docs_tests": list(DOCS_TESTS),
        "reasons": reasons,
    }


def changed_files(base: str, root: Path = REPO, merge: bool = False) -> tuple[list[str] | None, str | None]:
    """The paths of base...HEAD (renames as both names), or why they are unknown. ``merge``: HEAD must be a merge
    commit (CI's pull request checkout), so that its first parent is the base."""
    try:
        if merge:
            parents = subprocess.run(["git", "rev-list", "--parents", "-n", "1", "HEAD"], cwd=root, capture_output=True,
                                     check=True).stdout.split()
            if len(parents) != 3:
                return None, "HEAD is not a merge commit, so its base is unknown"
        out = subprocess.run(["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...HEAD"], cwd=root,
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", b"") or str(error).encode()
        return None, f"git could not compare HEAD with {base} ({detail.decode(errors='replace').strip().splitlines()[0] if detail.strip() else error})"
    return [p for p in out.decode("utf-8", errors="surrogateescape").split("\0") if p], None


def gate(needs: dict) -> list[str]:
    """Why the finished jobs do not add up to a pass (empty: they do)."""
    problems: list[str] = []

    def result(job: str) -> str:
        return ((needs or {}).get(job) or {}).get("result") or "missing"

    if result("plan") != "success":
        return [f"plan: {result('plan')}, so nothing says what had to run"]
    outputs = needs["plan"].get("outputs") or {}
    scope = outputs.get("scope")
    if scope not in ("docs", "normal", "full"):
        return [f"plan: its scope output is {json.dumps(scope)}"]
    expected_test, expected_docs = ("skipped", "success") if scope == "docs" else ("success", "skipped")
    if result("test") != expected_test:
        problems.append(f"test: {result('test')}, expected {expected_test} ({scope} scope)")
    if result("docs") != expected_docs:
        problems.append(f"docs: {result('docs')}, expected {expected_docs} ({scope} scope)")
    git_builds = outputs.get("git_builds")
    # the sources job runs whenever the lock builds from git (its condition is the lock's alone, test_bundle_ci)
    expected_sources = "skipped" if git_builds == "[]" else "success"
    if git_builds is None:
        problems.append("plan: its git_builds output is missing")
    elif result("sources") != expected_sources:
        problems.append(f"sources: {result('sources')}, expected {expected_sources}")
    return problems


def github_output(p: dict) -> str:
    return (f"scope={p['scope']}\noses={json.dumps(p['oses'])}\nwindows_tests={' '.join(p['windows_tests'])}\n"
            f"docs_tests={' '.join(p['docs_tests'])}\n")


def summary(p: dict) -> str:
    lines = [f"### ci plan: {p['scope']} scope", ""]
    if p["scope"] == "docs":
        lines.append(f"- Runs: the lock and docs checks and {', '.join(p['docs_tests'])} on Linux; no engine tests")
    else:
        lines.append("- Runs: every test on Linux")
        lines.append("- Windows: " + ("every test" if not p["windows_tests"] else
                                      f"every test except {', '.join(p['windows_skipped'])} (no file they exercise changed)"))
    lines += ["", "Why:", "", *[f"- {r}" for r in p["reasons"]], ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--event", default="pull_request")
    ap.add_argument("--github-output")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--gate", action="store_true")
    args = ap.parse_args(argv)
    if args.gate:
        problems = gate(json.loads(os.environ.get("NEEDS") or "{}"))
        for problem in problems:
            print(f"::error title=ci::{problem}")
        if not problems:
            print("every job the plan chose passed, and only the others were skipped")
        return 1 if problems else 0
    tests = existing_tests()
    files, problem = (None, None) if args.event != "pull_request" else changed_files(
        args.base, merge=bool(args.github_output))
    if problem:
        print(f"::warning title=ci plan::{problem}; everything runs")
    p = plan(files, tests, event=args.event, problem=problem)
    for name in p["windows_tests"] + p["docs_tests"]:
        if not TEST_NAME.match(name):  # the workflow passes these unquoted, one argument per name
            raise SystemExit(f"tools/ci_select.py: refusing an odd test name {name!r}")
    print(json.dumps(p, indent=1) if args.json else summary(p))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as out:
            out.write(github_output(p))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write(summary(p))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
