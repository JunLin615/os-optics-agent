"""Write or check deliverable/outcome.json, the terminal outcome of a design session.

Relative paths (arguments and the paths recorded in the outcome) are relative to the data root: the working folder of
a bound design's working copy (DSH_OSO_DESIGN_DIR), else the workspace. The outcome is written to the data root's
deliverable/ folder, so every design and working copy keeps its own.

    python scripts/outcome.py write --status DELIVERED|INFEASIBLE|BLOCKED --summary TEXT --run RUN
                                    [--project deliverable/project.json] [--reason TARGET=TEXT]...
                                    [--requirement JSON]... [--assumption TEXT]... [--node ID[@BRANCH]]...
                                    [--evidence PATH]... [--blocker TEXT] [--review-waived SOURCE]
                                    [--out deliverable/outcome.json]
    python scripts/outcome.py check [deliverable/outcome.json]

'write' reads the run's targets (value, unit, assessment) as the requirements, adds --requirement entries for
brief requirements no target measures ({"id": .., "value": .., "unit": .., "assessment": .., "reason": ..}),
lists committed nodes (--node) and the nodes still pending kit#137 (results/pending-nodes.jsonl), and records the
engine and catalog of the run. Every RUN given is evidence; the first is the run of the delivered Project.
A target whose id starts with 'assumed_' is the agent's working choice (a threshold it picked to steer a search), not
a requirement: it is listed under the assumptions with its value and assessment, never as a requirement.
It refuses an outcome that does not hold together:
  DELIVERED   the Project's hash equals the first run's, every requirement is MET or NOT_APPLICABLE, and the
              delivered Project carries no 'assumed_' target (remove it and rerun)
  INFEASIBLE  at least one requirement is UNMET or INDETERMINATE, each with a reason
  BLOCKED     --blocker names the missing capability

It also records 'review': whether independent reviews were required (a design team record exists, the design tree
has more than one branch (unbound: counted over every requirement's tree), or the host saw substantive design work:
DSH_OSO_REVIEW_EXPECTED=1), which optical and mission reviews `os-optics-kit team status` shows, and the scope
nobody reviewed independently:
  REVIEWED      a final optical review and mission review that the kit reports independent, with no design commit
                that changed the Project (below) and no change of the mandate (a requirement, user change,
                constraint or criterion) after they started,
                of the delivered scope: when the kit records what a review started on (its basis: branch, node and
                project hash), a review of another project version than the first run's never counts
  PARTIAL       some of that is missing or stale; unreviewed_scope says what
  UNREVIEWED    no independent final review at all
  NOT_REQUIRED  none of the reasons above
  WAIVED        the user decided against reviews: --review-waived SOURCE (with a team record, the id of the
                user-change or constraint entry that records the decision)
A review counts only when the kit reports the evidence for it: a kit that does not report both the design commits
and the mandate changes since each review started never gives REVIEWED (unreviewed_scope says the record lacks it).
A review whose brief, inputs or judgement the kit finds altered or missing (input_state: invalid) never counts either.
A design commit changes the reviewed design only when it changes the Project: where the kit reports
project_changes_since_start (the commits after the review whose Project hash differs from its basis project_hash), a
review covers the design while that is 0, so records-only commits (notes, evidence, a re-commit of the same Project)
never make it stale, and also when it reports head_is_reviewed_project (a change after the review was undone); where the kit reports no such count (absent or null), every design commit does, as before.
Under an agent host that names this conversation (DSH_OSO_ROOT_SESSION_ID, else DSH_SESSION_ID; recorded as
'conversation') a review counts only when the kit reports this conversation as the root of the agent that started it:
another conversation's review in a shared workspace, or one whose starter's conversation is unknown, is named in
unreviewed_scope and never counted. Without such a host every review of the workspace counts, as before.
Under a design binding (DSH_OSO_DESIGN_ID, the Kit's design_scope) the team record is the design's own
(.os-optics/designs/<id>/team), a review counts when the kit reports it started for that design (by any conversation
of it: a deliberate continuation keeps its reviews) on this working copy's branch (the variant, or the baseline) at a
recorded node whose project hash is the first run's; a review of another variant or branch, one recorded before review
scopes (no basis), one of another project version, or one followed by design commits or a mandate change stays listed
and is named in unreviewed_scope. The outcome records 'design' (and 'variant'); the workspace-wide record is unscoped
history, never read.
The review status never changes the physics status above, and nothing else here reads it as a pass.
Schema: schemas/outcome.v2.schema.json ('check' also reads v1 outcomes, whose review is unknown). Prints one JSON
line. Exit: 0 written/valid, 1 check found problems, 4 refused.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DATA_ROOT, DESIGN_ID, PENDING_NODES, WORKSPACE, ScriptError, emit, fail, kit,  # noqa: E402
                     node_available, project_hash, rel, require_binding, run_summary)

STATUSES = ("DELIVERED", "INFEASIBLE", "BLOCKED")
ASSESSMENTS = ("MET", "UNMET", "INDETERMINATE", "NOT_APPLICABLE", "NOT_EVALUATED")
WORKING_CHOICE = "assumed_"  # id prefix of a target the agent chose to steer a search (never a user requirement)
FIELDS = ("schema", "schema_version", "status", "summary", "project", "runs", "requirements", "assumptions",
          "nodes", "evidence", "engine", "catalog")
SCHEMA_VERSION = 2  # v2 = v1 + "review"; check still reads v1
REVIEW_STATUSES = ("REVIEWED", "PARTIAL", "UNREVIEWED", "NOT_REQUIRED", "WAIVED")
REVIEW_KINDS = ("optical", "mission")
#: set to 1 by the OS Optics host once it saw substantive design work in this conversation (routes, criteria,
#: optimisation, manufacturing trade-offs); other hosts may set it too
REVIEW_EXPECTED_ENV = "DSH_OSO_REVIEW_EXPECTED"
TEAM_JOURNAL = WORKSPACE / ".os-optics" / "team" / "journal.jsonl"  # unbound: the workspace-wide team record
#: the agent host's names for this conversation, first found wins: the conversation's root session (set for every
#: agent of it, the root lead included), else the calling agent's own session (a host that names only that)
CONVERSATION_ENV = ("DSH_OSO_ROOT_SESSION_ID", "DSH_SESSION_ID")
ACTOR_FIELDS = ("session", "root", "preset", "context", "name", "design", "variant")  # what a row keeps of an actor
BASIS_FIELDS = ("branch", "node", "project_hash")  # what a review started on (team review start, round 9)
#: the design commits after a review whose Project hash differs from its basis project_hash (null: unknown)
PROJECT_CHANGES = "project_changes_since_start"
#: whether the newest version is the reviewed Project, also after a change that was undone (null: unknown)
RESTORED = "head_is_reviewed_project"
#: whether a review's brief, inputs and judgements are still the recorded ones ("invalid": they are not)
INPUT_STATE = "input_state"
#: how messages name the data root
FOLDER = "the working folder" if DATA_ROOT != WORKSPACE else "the workspace"


def resolve(path: str | Path) -> Path:
    """``path``; a relative one from the data root (a bound working copy's folder, else the workspace)."""
    path = Path(path)
    return path if path.is_absolute() else DATA_ROOT / path


def confined(path: Any) -> bool:
    """True for a relative path that stays inside the data root (the verifier reads nothing else)."""
    return isinstance(path, str) and bool(path) and not Path(path).is_absolute() and ".." not in Path(path).parts \
        and ":" not in path


def trial_assignment() -> dict[str, Any] | None:
    """Only the active Kit supplies a trial. Do not archive environment strings or the user's settings path."""
    if "OS_OPTICS_FAREMA" not in os.environ and "DSH_OSO_FAREMA" not in os.environ:
        return None
    code, report, _ = kit("mode")
    trial = report.get("farema") if isinstance(report, dict) else None
    if (code or not isinstance(trial, dict) or report.get("status") != "COMPLETED"
            or report.get("mode") not in ("autonomous", "user-directed")
            or report.get("interaction") not in ("interactive", "unattended")
            or trial.get("schema") != "os-optics.farema.v1"
            or not isinstance(trial.get("requested"), dict) or not isinstance(trial.get("effective"), dict)
            or trial.get("sha256") != hashlib.sha256(json.dumps(
                trial["effective"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()):
        raise ScriptError("FAREMA_UNCONFIRMED", "check the active assignment with os-optics-kit mode farema")
    # Environment provenance is useful even without a team. It does not attest which tools actually ran.
    source = "DSH_OSO_FAREMA" if "DSH_OSO_FAREMA" in os.environ else "OS_OPTICS_FAREMA"
    return {"farema": trial, "mode": report["mode"], "interaction": report["interaction"], "source": source}


def record_assignment(assignment: dict[str, Any]) -> str:
    """Keep outcome v2 portable. Its evidence links to this exact record even when no team was created."""
    data = (json.dumps(assignment, sort_keys=True, indent=1) + "\n").encode()
    name = f"deliverable/farema-{hashlib.sha256(data).hexdigest()}.json"
    path = resolve(name)
    try:
        if path.is_symlink() or not path.resolve().is_relative_to(DATA_ROOT.resolve()):
            raise ScriptError("FAREMA_EVIDENCE", "the experiment record must stay in the working folder")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            if not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
                raise ScriptError("FAREMA_EVIDENCE", f"refusing to replace a different file at {name}") from None
    except OSError as exc:
        raise ScriptError("FAREMA_EVIDENCE", f"could not save {name}: {exc}") from exc
    return name


def intact_assignment(name: str) -> bool:
    path = resolve(name)
    try:
        if (path.is_symlink() or not path.resolve().is_relative_to(DATA_ROOT.resolve())
                or not path.is_file() or path.stat().st_size > 16384):
            return False
        return path.stem == "farema-" + hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return False


def working_choice(target_id: Any) -> bool:
    """True for the id of an agent-chosen target; a configuration run names it `<configuration>/<id>`."""
    return isinstance(target_id, str) and target_id.rsplit("/", 1)[-1].startswith(WORKING_CHOICE)


def problems_of(doc: dict[str, Any]) -> list[str]:
    """Structural and consistency problems of an outcome document (empty when it holds together)."""
    version = doc.get("schema_version")
    found = [f"missing field {name}" for name in FIELDS + (("review",) if version == SCHEMA_VERSION else ())
             if name not in doc]
    if found:
        return found
    if doc["schema"] != "os-optics-agent.outcome" or version not in (1, SCHEMA_VERSION):
        found.append(f"schema must be os-optics-agent.outcome, schema_version {SCHEMA_VERSION} (or 1)")
    if version == SCHEMA_VERSION:
        first = doc["runs"][0] if isinstance(doc["runs"], list) and doc["runs"] and isinstance(doc["runs"][0], dict) \
            else {}
        found += review_problems(doc["review"], variant=doc.get("variant"), run_hash=first.get("project_hash"))
    elif "review" in doc:
        found.append("a schema_version 1 outcome has no review block")
    for name in ("design", "variant"):
        if name in doc and not (isinstance(doc[name], str) and DESIGN_ID.fullmatch(doc[name])):
            found.append(f"{name}, when present, names the design (or variant) the outcome was written for")
    if "variant" in doc and "design" not in doc:
        found.append("a variant outcome names its design")
    review = doc.get("review") if isinstance(doc.get("review"), dict) else {}
    if version == SCHEMA_VERSION and ("design" in doc or "design" in review) \
            and review.get("design") != doc.get("design"):
        # A design-bound outcome is judged by its design's reviews: a missing review.design would fall back to the
        # conversation rule and let another design's reviews of the same conversation count.
        found.append("review.design differs from the outcome's design" if "design" in review else
                     "a design-bound outcome's review block names its design (review.design)")
    status = doc["status"]
    if status not in STATUSES:
        found.append(f"status must be one of {STATUSES}")
    if not isinstance(doc["summary"], str) or not doc["summary"].strip():
        found.append("summary is empty")
    for name in ("requirements", "runs", "evidence", "assumptions", "nodes"):
        if not isinstance(doc[name], list):
            found.append(f"{name} must be a list")
    reqs = doc["requirements"] if isinstance(doc["requirements"], list) else []
    for req in reqs:
        if not isinstance(req, dict) or not req.get("id"):
            found.append("requirement without an id")
        elif req.get("assessment") not in ASSESSMENTS:
            found.append(f"requirement {req['id']}: assessment must be one of {ASSESSMENTS}")
        if isinstance(req, dict) and (working_choice(req.get("id")) or working_choice(req.get("target"))):
            found.append(f"requirement {req.get('id')}: an '{WORKING_CHOICE}' target is a working choice, "
                         "not a requirement")
    for path in doc["evidence"] if isinstance(doc["evidence"], list) else []:
        if not confined(path):
            found.append(f"evidence {path!r}: give a path inside {FOLDER}, relative to it")
        elif not resolve(path).exists():
            found.append(f"evidence {path} does not exist")
        elif re.fullmatch(r"deliverable/farema-[0-9a-f]{64}\.json", path) and not intact_assignment(path):
            found.append(f"FAREMA assignment {path} changed or cannot be read")
    runs = [r for r in doc["runs"] if isinstance(r, dict)] if isinstance(doc["runs"], list) else []
    if isinstance(doc["runs"], list) and len(runs) != len(doc["runs"]):
        found.append("each run must be an object")
    for run in runs:
        if not confined(run.get("path")) or not (resolve(run["path"]) / "manifest.json").is_file():
            found.append(f"run {run.get('path')} is not a saved run")
    reqs = [r for r in reqs if isinstance(r, dict)]
    if status == "DELIVERED":
        project = doc["project"] if isinstance(doc["project"], dict) else {}
        if not confined(project.get("path")) or not resolve(project["path"]).is_file():
            found.append("DELIVERED needs the delivered Project file")
        elif not runs:
            found.append("DELIVERED needs a run of the delivered Project")
        elif not project.get("hash") or project.get("hash") != runs[0].get("project_hash"):
            found.append("the first run is not a run of the delivered Project (content hashes differ); rerun it")
        elif project_hash(resolve(project["path"])) != project["hash"]:
            found.append("the delivered Project changed after this outcome was written; rerun it and write again")
        open_reqs = [r.get("id") for r in reqs if r.get("assessment") not in ("MET", "NOT_APPLICABLE")]
        if open_reqs:
            found.append(f"DELIVERED with requirements not MET: {open_reqs}")
        if not reqs:
            found.append("DELIVERED with no requirements")
    elif status == "INFEASIBLE":
        unmet = [r for r in reqs if r.get("assessment") in ("UNMET", "INDETERMINATE")]
        if not unmet:
            found.append("INFEASIBLE names no UNMET or INDETERMINATE requirement")
        found += [f"requirement {r.get('id')}: give the reason it cannot be met" for r in unmet
                  if not str(r.get("reason") or "").strip()]
    elif status == "BLOCKED" and not str(doc.get("blocker") or "").strip():
        found.append("BLOCKED needs --blocker naming the missing capability")
    return found


def review_problems(review: Any, *, variant: Any = None, run_hash: Any = None) -> list[str]:
    """Whether a review block holds together (the physics status is checked apart from it, never through it);
    ``variant`` and ``run_hash``: the outcome's variant and the project hash of its first run (the delivered scope)."""
    if not isinstance(review, dict):
        return ["review must be an object"]
    found = []
    status = review.get("status")
    if status not in REVIEW_STATUSES:
        return [f"review.status must be one of {REVIEW_STATUSES}"]
    for name in ("required_because", "reviews", "unreviewed_scope"):
        if not isinstance(review.get(name), list):
            found.append(f"review.{name} must be a list")
    if found:
        return found
    reviews = [r for r in review["reviews"] if isinstance(r, dict)]
    if len(reviews) != len(review["reviews"]):
        found.append("each review must be an object")
    waiver = review.get("waiver_source")
    if status == "WAIVED":
        if not isinstance(waiver, str) or not waiver.strip():
            found.append("review WAIVED needs the source of the user's decision")
    elif waiver is not None:
        found.append("review.waiver_source is only for WAIVED")
    if status == "NOT_REQUIRED" and review["required_because"]:
        found.append("review NOT_REQUIRED, yet it names reasons it is required")
    if status in ("PARTIAL", "UNREVIEWED") and not review["unreviewed_scope"]:
        found.append(f"review {status} must name the unreviewed scope")
    here = review.get("conversation")
    if "conversation" in review and not (isinstance(here, str) and here):
        found.append("review.conversation, when present, is the id of the conversation the outcome was written for")
    design = review.get("design")
    if "design" in review and not (isinstance(design, str) and DESIGN_ID.fullmatch(design)):
        found.append("review.design, when present, is the id of the design the outcome was written for")
        design = None
    if status == "REVIEWED":
        if review["unreviewed_scope"]:
            found.append("review REVIEWED, yet it names unreviewed scope")
        for kind in REVIEW_KINDS:
            claimed = [r for r in reviews
                       if r.get("kind") == kind and r.get("stage") == "final" and r.get("independent") is True
                       and evidenced(r) and design_changes(r) == 0 and r["mandate_changes_since_start"] == 0
                       and applies(r, here, design) and scope_gap(r, design, variant, run_hash) is None]
            if not any(intact(r) for r in claimed):
                where = (", started for design " + design if isinstance(design, str) else
                         ", started in conversation " + here if isinstance(here, str) else "")
                found.append(f"review REVIEWED needs a final, independent {kind} review of the delivered scope with "
                             "no design commit changing the Project and no mandate change after it started" + where
                             + "".join("; " + altered(r) for r in claimed))
    return found


def conversation() -> str | None:
    """The conversation this outcome is written for, as the agent host names it (``CONVERSATION_ENV``); None when no
    host names one (generic kit or CLI use)."""
    for variable in CONVERSATION_ENV:
        value = os.environ.get(variable)
        if isinstance(value, str) and value.strip():
            return value.strip()[:200]  # the kit keeps an attested id the same way (stripped, at most 200 characters)
    return None


def applies(row: dict[str, Any], here: Any, design: Any = None) -> bool:
    """Whether a review row may count. Bound to ``design``: only a row whose starter the kit attested with that design
    (any conversation of the design: a continuation keeps its reviews). Else for conversation ``here``: any row when
    no conversation is named, else only a row whose starter the kit attested with that conversation as its root. A
    starter without an attested root is unknown provenance, never matched by its session: the reviews of every
    conversation share one workspace."""
    starter = row.get("started_by")
    if isinstance(design, str):
        return isinstance(starter, dict) and starter.get("design") == design
    if not isinstance(here, str):
        return True
    return isinstance(starter, dict) and starter.get("root") == here


def scope_gap(row: dict[str, Any], design: Any, variant: Any, run_hash: Any) -> str | None:
    """Why a review row does not cover the delivered scope, or None. Bound to ``design``: the kit must report its basis
    (the branch and node it started on and that node's project hash) on this working copy's branch (``variant``,
    None: the baseline) and of the delivered run's project (``run_hash``). Unbound: only a reported project hash other
    than the run's excludes it (records without a basis keep the rules they were written under)."""
    basis = row.get("basis") if isinstance(row.get("basis"), dict) else None
    name = f"{row.get('kind')} review {row.get('id')}"
    stated = (basis or {}).get("project_hash")
    if not isinstance(design, str):
        if isinstance(stated, str) and isinstance(run_hash, str) and stated != run_hash:
            return f"{name} reviewed another project version ({stated[:12]}), not the delivered run's ({run_hash[:12]})"
        return None
    if basis is None:
        return f"{name} was recorded before review scopes (no basis: which branch and project version it reviewed)"
    branch = basis.get("branch") if isinstance(basis.get("branch"), str) else None
    copy = ('variant ' + variant) if isinstance(variant, str) else 'the baseline'
    if branch != (variant if isinstance(variant, str) else None):
        return f"{name} reviewed {('variant ' + branch) if branch else 'the baseline'}, not {copy}"
    if not isinstance(basis.get("node"), str):
        return (f"{name} started before {copy} had a committed version (commit it, then a new review can cover "
                "it)")
    if not isinstance(run_hash, str):
        return f"{name}: no run of the delivered Project to compare the reviewed project version with"
    if stated != run_hash:
        return (f"{name} reviewed another project version ({str(stated)[:12]}), not the delivered run's "
                f"({run_hash[:12]})")
    return None


def team_journal(bound: dict[str, Any] | None) -> Path:
    """The team journal this outcome reads: the bound design's own (``.os-optics/designs/<id>/team``), else the
    workspace-wide one."""
    if bound is None:
        return TEAM_JOURNAL
    return WORKSPACE / ".os-optics" / "designs" / bound["design"] / "team" / "journal.jsonl"


def team_status(design: str | None = None) -> dict[str, Any] | None:
    """``os-optics-kit team status`` of this workspace, or None when there is no readable team record. Bound to
    ``design``, only the Kit's answer for that design's own record counts (a Kit that does not name the design it
    read may have read the workspace-wide record, which is never the design's)."""
    code, out, err = kit("team", "status", "--workspace", WORKSPACE)
    if code and re.search(r'"code"\s*:\s*"FAREMA_PROFILE_MISMATCH"', err or ""):
        raise ScriptError("FAREMA_PROFILE_MISMATCH", "restore the trial that owns this team journal")
    if not (code == 0 and isinstance(out, dict) and out.get("status") == "COMPLETED"):
        return None
    return out if design is None or out.get("design") == design else None


def requirement_trees() -> list[str | None]:
    """The trees of an unbound workspace that hold nodes (``requirement list``): every requirement's id, then ``none``
    for the workspace-wide tree of earlier kits. ``[None]`` (the Kit's own choice: the current requirement) when the
    Kit lists none or cannot list them."""
    code, out, _ = kit("requirement", "list", "--workspace", WORKSPACE)
    if code != 0 or not isinstance(out, dict) or not isinstance(out.get("requirements"), list):
        return [None]
    trees: list[str | None] = sorted(str(r["id"]) for r in out["requirements"]
                                     if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("nodes"))
    if isinstance(out.get("history"), dict) and out["history"].get("nodes"):
        trees.append("none")
    return trees or [None]


def design_branches(bound: dict[str, Any] | None = None) -> set[str]:
    """The design tree's branches (``node log --all``) and those of nodes still pending kit#137. Bound to a design
    (``bound``), the Kit reads that design's tree; otherwise every requirement's tree of the workspace is read
    (requirement_trees), and with more than one a branch is named ``<requirement>/<branch>``."""
    names: set[str] = set()
    if node_available():
        trees = [None] if (bound or {}).get("design") else requirement_trees()
        for tree in trees:
            args = ["node", "log", "--all", "--workspace", WORKSPACE]
            if tree is not None:
                args += ["--requirement", tree]
            code, out, _ = kit(*args)
            if code == 0 and isinstance(out, dict):
                for node in out.get("nodes") or []:
                    names.update(r if len(trees) == 1 else f"{tree}/{r}" for r in (node.get("refs") or [])
                                 if isinstance(r, str) and r != "HEAD")
    names.update(n["branch"] for n in pending_nodes() if isinstance(n.get("branch"), str) and n["branch"])
    return names


def review_rows(status: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The team's reviews as the kit reports them; a kit without ``observations.reviews`` gives only the last
    review of each kind, whose writer is unknown (independent null)."""
    observations = (status or {}).get("observations") or {}
    rows = observations.get("reviews")
    if isinstance(rows, list):
        keep = ("id", "kind", "stage", "independent", "started_by", "reviewer", "problems", "commits_since_start",
                "mandate_changes_since_start", "mandate_changes", "basis", PROJECT_CHANGES, RESTORED, INPUT_STATE)
        optional = ("basis", PROJECT_CHANGES, RESTORED, INPUT_STATE)  # kept only when the kit reports them (older kits do not)
        out = [{k: r.get(k) for k in keep if k not in optional or k in r} for r in rows
               if isinstance(r, dict) and r.get("kind") in REVIEW_KINDS]
        for row in out:
            # the commits after it that changed the Project (round 10 kit); anything but a count: unknown (null)
            if PROJECT_CHANGES in row and not counted(row[PROJECT_CHANGES]):
                row[PROJECT_CHANGES] = None
            if RESTORED in row and not isinstance(row[RESTORED], bool):
                row[RESTORED] = None
            if INPUT_STATE in row and not isinstance(row[INPUT_STATE], str):
                row[INPUT_STATE] = None
            ids = row["mandate_changes"]
            row["mandate_changes"] = [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else None
            # who started it and who wrote it, as the kit attested them: which conversation a review belongs to is
            # part of the delivery record, not only of the team record
            for name in ("started_by", "reviewer"):
                who = row[name]
                row[name] = ({k: who[k] for k in ACTOR_FIELDS if isinstance(who.get(k), str)}
                             if isinstance(who, dict) else None)
            # what it started on (branch, node, project hash), as the kit reports it; null: recorded before scopes
            if "basis" not in row:  # a kit that does not report it (before round 9)
                continue
            basis = row["basis"]
            row["basis"] = ({k: basis.get(k) if isinstance(basis.get(k), str) else None for k in BASIS_FIELDS}
                            if isinstance(basis, dict) else None)
        return out
    out = []
    for kind, last in (observations.get("last_review") or {}).items():
        if isinstance(last, dict) and kind in REVIEW_KINDS:
            since = (observations.get("commits_since_review") or {}).get(kind)
            out.append({"id": last.get("id"), "kind": kind, "stage": last.get("stage"), "independent": None,
                        "started_by": None, "reviewer": None, "problems": ["unattested"], "commits_since_start": since,
                        "mandate_changes_since_start": None, "mandate_changes": None})
    return out


def waiver_source(source: str, journal: bool) -> str:
    """The user's decision against reviews: with a team record, the id of its user-change or constraint entry."""
    source = source.strip()
    if not source:
        raise ScriptError("REVIEW_WAIVER_INVALID", "--review-waived needs where the user decided it")
    if not journal:
        return source
    code, out, _ = kit("team", "ledger", "list", "--kind", "user-change", "--kind", "constraint",
                       "--workspace", WORKSPACE)
    entries = (out or {}).get("entries") if code == 0 and isinstance(out, dict) else None
    entry = next((e for e in entries or [] if isinstance(e, dict) and e.get("id") == source), None)
    if entry is None:
        raise ScriptError("REVIEW_WAIVER_UNRECORDED", "with a team record, --review-waived takes the id of the "
                          "user-change or constraint entry that records the user's decision: record it with "
                          "'os-optics-kit team ledger add user-change TEXT --source WHERE', then pass its id",
                          source=source)
    return f"{entry['id']}: {entry.get('text')}"[:300]


def counted(value: Any) -> bool:
    """Whether ``value`` is a count the kit reported (a non-negative integer, never a bool)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def evidenced(review: dict[str, Any]) -> bool:
    """Whether the kit reported how many design commits and mandate changes followed the start of ``review`` (a kit
    without these facts cannot show that the review covers the delivered design and the current mandate)."""
    return all(counted(review.get(k)) for k in ("commits_since_start", "mandate_changes_since_start"))


def intact(review: dict[str, Any]) -> bool:
    """Whether the kit still finds the brief, inputs and judgements of ``review`` as they were recorded. A kit that does
    not report input_state is read as before; later changes of the source files ("changed") are no damage."""
    return review.get(INPUT_STATE) != "invalid"


def altered(review: dict[str, Any]) -> str:
    """How messages name a review that is not ``intact``."""
    return (f"{review['kind']} review {review.get('id')}: its brief, inputs or a judgement changed after they were "
            f"recorded (os-optics-kit team review audit {review.get('id')}); not counted")


def design_changes(review: dict[str, Any]) -> int:
    """How many design commits after the start of an ``evidenced`` review changed what it reviewed: the kit's
    project_changes_since_start (commits whose Project hash differs from the review's basis) when it reports a count,
    else every design commit (commits_since_start), as kits without that count are read. None when the newest version is
    the reviewed Project again."""
    changes = review.get(PROJECT_CHANGES)
    if not counted(changes):
        return review["commits_since_start"]
    return 0 if review.get(RESTORED) is True else changes


_FROM_ENV: Any = object()


def review_block(waived: str | None, bound: Any = _FROM_ENV, run_hash: str | None = None,
                 *, assignment: dict[str, Any] | None = None) -> dict[str, Any]:
    """The review block of a new outcome (module docstring); ``bound``: the design binding (default: the
    environment's, ``require_binding``); ``run_hash``: the project hash of the delivered run (the first run), the
    project version a current review must have started on."""
    if bound is _FROM_ENV:
        bound = require_binding()
    path = team_journal(bound)
    journal = path.is_file()
    status = team_status((bound or {}).get("design")) if journal else None
    if assignment and journal and (status or {}).get("farema") != assignment["farema"]:
        raise ScriptError("FAREMA_UNCONFIRMED", "the team record did not confirm this assignment")
    because = []
    if journal:
        because.append(f"a design team record exists ({path.parent.relative_to(WORKSPACE).as_posix()})")
    branches = design_branches(bound)
    if len(branches) > 1:
        shown = sorted(branches)
        because.append(f"{len(shown)} design branches: {', '.join(shown[:8])}" + (" ..." if len(shown) > 8 else ""))
    if os.environ.get(REVIEW_EXPECTED_ENV) == "1":
        because.append("the host saw substantive design work in this conversation (routes, criteria, "
                       "optimisation or manufacturing trade-offs)")
    reviews = review_rows(status)
    here = conversation()
    design = (bound or {}).get("design")
    variant = (bound or {}).get("variant")
    block: dict[str, Any] = {"status": "NOT_REQUIRED", "required_because": because, "reviews": reviews,
                             "unreviewed_scope": [], "waiver_source": None}
    if here is not None:  # absent: no host named a conversation, and every review of the workspace may count
        block["conversation"] = here
    if design is not None:  # bound: the design's reviews count, whichever of its conversations started them
        block["design"] = design
    if waived is not None:
        block.update(status="WAIVED", waiver_source=waiver_source(waived, journal))
        return block
    if not because:
        block["required_because"] = []
        return block
    scope, covered, stale = [], 0, 0
    if journal and status is None:
        scope.append("the team record could not be read (os-optics-kit team status failed)")
    for kind in REVIEW_KINDS:
        everyone = [r for r in reviews if r["kind"] == kind]
        mine = [r for r in everyone if applies(r, here, design)]
        good = [r for r in mine if r.get("stage") == "final" and r.get("independent") is True
                and intact(r) and evidenced(r)]
        # of the delivered scope: this working copy's branch and the delivered run's project version
        gaps = {id(r): scope_gap(r, design, variant, run_hash) for r in good}
        current = [r for r in good if gaps[id(r)] is None]
        # covered while no design commit after it changed the Project it reviewed (records-only commits do not)
        if any(design_changes(r) == 0 and r["mandate_changes_since_start"] == 0 for r in current):
            covered += 1
            continue
        if current:
            fresh = min(current, key=lambda r: (design_changes(r) + r["mandate_changes_since_start"],
                                                r["mandate_changes_since_start"]))
            later, changed = design_changes(fresh), fresh["mandate_changes_since_start"]
            if later and counted(fresh.get(PROJECT_CHANGES)):
                scope.append(f"{later} design commit(s) changing the Project after {kind} review {fresh['id']}")
            elif later:
                scope.append(f"{later} design commit(s) after {kind} review {fresh['id']}")
            if changed:
                ids = [i for i in fresh.get("mandate_changes") or [] if isinstance(i, str)]
                scope.append(f"the mandate changed after {kind} review {fresh['id']} ({changed} requirement, "
                             "user change, constraint or criterion" + (f": {', '.join(ids[:8])}" if ids else "") + ")")
            stale += 1
            continue
        # a final, independent review of another scope (another variant or branch, no recorded basis, another
        # project version) stays listed and is named here; it never stands in for a review of the delivered scope
        for r in good:
            scope.append(f"{gaps[id(r)]}; not counted")
        # another conversation's review never stands in for this one's (a shared workspace holds both); said only
        # where this conversation lacks the review, so its own reviews still give REVIEWED
        for r in (r for r in everyone if not applies(r, here, design)):
            if design is not None:
                other = (r.get("started_by") or {}).get("design")
                scope.append(f"{kind} review {r['id']} belongs to another design ({other}); not counted" if other
                             else f"{kind} review {r['id']} was started for an unknown design; not counted")
                continue
            root = (r.get("started_by") or {}).get("root")
            scope.append(f"{kind} review {r['id']} belongs to another conversation ({root}); not counted" if root
                         else f"{kind} review {r['id']} was started by an unknown conversation; not counted")
        if not everyone:
            scope.append(f"no {kind} review")
        for r in mine:
            if any(r is g for g in good):
                continue  # named above with the scope it reviewed
            if not intact(r):
                scope.append(altered(r))
            elif r.get("stage") != "final":
                scope.append(f"{kind} review {r['id']} not finished ({r.get('stage')})")
            elif r.get("independent") is False:
                scope.append(f"{kind} review {r['id']} not independent ({', '.join(r.get('problems') or [])})")
            elif r.get("independent") is True:
                scope.append(f"{kind} review {r['id']}: the team record lacks the evidence that it covers this "
                             "design and mandate (no count of design commits and mandate changes since it started; "
                             "a newer os-optics-kit reports them)")
            else:
                scope.append(f"{kind} review {r['id']}: the record lacks the evidence of who wrote it "
                             f"({', '.join(r.get('problems') or ['unattested'])})")
    block["status"] = "REVIEWED" if not scope else "PARTIAL" if covered or stale else "UNREVIEWED"
    block["unreviewed_scope"] = scope
    return block


def run_record(run: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    code, summary, err = run_summary(run)
    if not isinstance(summary, dict):
        raise ScriptError("SUMMARY_FAILED", f"os-optics-kit summary {rel(run)} failed", stderr=err)
    identity = summary.get("identity") or {}
    record = {"path": rel(run), "project_hash": identity.get("project_hash"),
              "result_hash": identity.get("result_hash"), "requirement_outcome": summary.get("requirement_outcome")}
    return record, summary


def pending_nodes() -> list[dict[str, Any]]:
    if not PENDING_NODES.is_file():
        return []
    nodes = []
    for line in PENDING_NODES.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        nodes.append({"id": None, "branch": item.get("branch"), "status": "PENDING_KIT_NODE",
                      "project_hash": item.get("project_hash")})
    return nodes


def write(args: argparse.Namespace) -> int:
    bound = require_binding()
    runs, summaries = [], []
    for run in args.run:
        record, summary = run_record(resolve(run).resolve())
        runs.append(record)
        summaries.append(summary)
    malformed = [item for item in args.reason if "=" not in item or not item.split("=", 1)[0].strip()]
    if malformed:
        raise ScriptError("BAD_ARGUMENT", f"--reason takes ID=TEXT; got {malformed[0]!r}")
    reasons = dict(item.split("=", 1) for item in args.reason)
    requirements, working = [], []
    if summaries:
        for target in summaries[0].get("targets") or []:
            tid = target.get("id")
            if working_choice(tid):
                working.append(target)
                continue
            requirements.append({"id": tid, "target": tid, "value": target.get("value"), "unit": target.get("unit"),
                                 "assessment": target.get("assessment"), "reason": reasons.pop(tid, None)})
    if working and args.status == "DELIVERED":
        raise ScriptError("WORKING_CHOICE_DELIVERED", "the delivered Project carries agent-chosen targets; remove them "
                          "from it and rerun it before delivering", targets=[t.get("id") for t in working])
    unit = lambda t: f" {t['unit']}" if t.get("unit") else ""  # noqa: E731
    assumptions = [f"working choice {t.get('id')} (agent-chosen, not a requirement): value {t.get('value')}{unit(t)}, "
                   f"{t.get('assessment')} in {runs[0]['path']}" for t in working] + list(args.assumption)
    for text in args.requirement:
        try:
            item = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ScriptError("REQUIREMENT_INVALID", f"--requirement is not JSON: {exc}") from exc
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ScriptError("REQUIREMENT_INVALID", "--requirement takes a JSON object with a string id")
        item.setdefault("value", None)
        item.setdefault("unit", None)
        item.setdefault("reason", reasons.pop(item.get("id"), None))
        requirements.append(item)
    if reasons:
        raise ScriptError("REASON_UNMATCHED", f"--reason names no requirement: {sorted(reasons)}")
    nodes = [{"id": ref.split("@", 1)[0], "branch": ref.split("@", 1)[1] if "@" in ref else None,
              "status": "COMMITTED"} for ref in args.node] + pending_nodes()
    project = None
    if args.project:
        path = resolve(args.project)
        project = {"path": rel(path), "hash": project_hash(path) if path.is_file() else None}
    identity = (summaries[0].get("identity") or {}) if summaries else {}
    assignment = trial_assignment()
    review = review_block(args.review_waived, bound, runs[0]["project_hash"] if runs else None, assignment=assignment)
    doc = {"schema": "os-optics-agent.outcome", "schema_version": SCHEMA_VERSION, "status": args.status,
           "summary": args.summary, "project": project, "runs": runs, "requirements": requirements,
           "assumptions": assumptions, "nodes": nodes,
           "evidence": [r["path"] for r in runs] + [rel(resolve(p)) for p in args.evidence],
           "engine": {"version": identity.get("engine_version"), "build_id": identity.get("engine_build_id")},
           "catalog": identity.get("catalog_version"), "blocker": args.blocker, "review": review}
    if bound is not None:
        doc["design"] = bound["design"]
        if bound.get("variant"):
            doc["variant"] = bound["variant"]
    found = problems_of(doc)
    if found:
        raise ScriptError("OUTCOME_INCONSISTENT", "the outcome does not hold together", problems=found)
    out = resolve(args.out)
    if assignment:
        name = record_assignment(assignment)
        if out.resolve() == resolve(name).resolve():
            raise ScriptError("FAREMA_EVIDENCE", "give the outcome and the assignment different paths")
        if name not in doc["evidence"]:
            doc["evidence"].append(name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    emit({"status": "WRITTEN", "out": rel(out), "outcome": args.status,
          "requirements": {r["id"]: r["assessment"] for r in requirements}, "nodes": len(nodes),
          "review": review["status"], "unreviewed_scope": review["unreviewed_scope"][:6],
          **({"farema_sha256": assignment["farema"]["sha256"]} if assignment else {})})
    return 0


def check(args: argparse.Namespace) -> int:
    path = resolve(args.file)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScriptError("OUTCOME_UNREADABLE", f"{rel(path)}: {exc}") from exc
    found = problems_of(doc) if isinstance(doc, dict) else ["not a JSON object"]
    review = doc.get("review") if isinstance(doc, dict) else None
    emit({"status": "VALID" if not found else "INVALID", "file": rel(path),
          "outcome": doc.get("status") if isinstance(doc, dict) else None,
          "review": review.get("status") if isinstance(review, dict) else "UNKNOWN", "problems": found})
    return 0 if not found else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write")
    w.add_argument("--status", required=True, choices=STATUSES)
    w.add_argument("--summary", required=True)
    w.add_argument("--run", action="append", default=[], help="saved run; the first backs the requirements")
    w.add_argument("--project", default="deliverable/project.json")
    w.add_argument("--reason", action="append", default=[], metavar="ID=TEXT")
    w.add_argument("--requirement", action="append", default=[], metavar="JSON")
    w.add_argument("--assumption", action="append", default=[])
    w.add_argument("--node", action="append", default=[], metavar="ID[@BRANCH]")
    w.add_argument("--evidence", action="append", default=[])
    w.add_argument("--blocker")
    w.add_argument("--review-waived", metavar="SOURCE",
                   help="the user decided against independent reviews: with a team record, the id of the ledger "
                        "entry that records it")
    w.add_argument("--out", default="deliverable/outcome.json")
    c = sub.add_parser("check")
    c.add_argument("file", nargs="?", default="deliverable/outcome.json")
    args = parser.parse_args(argv)
    try:
        return write(args) if args.command == "write" else check(args)
    except ScriptError as exc:
        return fail(exc)


if __name__ == "__main__":
    sys.exit(main())
