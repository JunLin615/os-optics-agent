"""The workspace scripts under a design binding (round 8): the binding read from the host's environment (the Kit's
design_scope names and grammar), a variant's results in its own folder, and every finished run offered to the Live
channel through the Kit's ``live.adopt`` module, best effort: a kit without it, a failure or a timeout never fails a
script."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

import designs
from conftest import REPO, script, write_project

BINDING = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
           "DSH_OSO_DESIGN_SOURCE")
DESIGN = "d-0123456789ab"


@pytest.fixture(autouse=True)
def _unbound(monkeypatch):
    """The suite may itself run in an agent host's shell: every test starts unbound."""
    for variable in (*BINDING, "DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID"):
        monkeypatch.delenv(variable, raising=False)


def _common(ws: Path, monkeypatch):
    """_common of a copied workspace, imported fresh (it reads the binding when it loads)."""
    if not (ws / "scripts").is_dir():
        shutil.copytree(REPO / "workspace" / "scripts", ws / "scripts")
    monkeypatch.syspath_prepend(str(ws / "scripts"))
    monkeypatch.delitem(sys.modules, "_common", raising=False)
    spec = importlib.util.spec_from_file_location("_common", ws / "scripts" / "_common.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_binding_follows_the_kits_names_and_grammar(tmp_path, monkeypatch):
    mod = _common(tmp_path / "ws", monkeypatch)
    assert mod.binding({}) is None
    assert mod.binding({"DSH_OSO_DESIGN_ID": "  ", "DSH_OSO_DESIGN_VARIANT": "v1"}) is None  # no id: unbound
    ws = str((tmp_path / "ws").resolve())
    assert mod.binding({"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_WORKSPACE": ws, "DSH_OSO_DESIGN_VARIANT": "v2",
                        "DSH_OSO_DESIGN_BASE": "abc123", "DSH_OSO_DESIGN_SOURCE": "d-ffffffffffff@0a1b2c3d"}) == {
        "design": DESIGN, "workspace": ws, "variant": "v2", "base": "abc123", "source": "d-ffffffffffff@0a1b2c3d"}
    for bad in ({"DSH_OSO_DESIGN_ID": "Design A"}, {"DSH_OSO_DESIGN_ID": "../x"},
                {"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_VARIANT": "Main/x"},
                {"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_WORKSPACE": "relative/ws"},
                {"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_SOURCE": "d-1@nothex"}):
        with pytest.raises(mod.ScriptError) as refused:
            mod.binding(bad)
        assert refused.value.code == "DESIGN_ID_INVALID"


def test_a_variants_results_stay_in_its_own_folder(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    assert _common(ws, monkeypatch).RESULTS == ws / "results"
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", DESIGN)
    mod = _common(ws, monkeypatch)
    assert mod.RESULTS == ws / "results"  # a design without a variant: the workspace's results
    monkeypatch.setenv("DSH_OSO_DESIGN_VARIANT", "wide-field")
    mod = _common(ws, monkeypatch)
    assert mod.RESULTS == ws / "results" / "variants" / "wide-field"
    assert mod.PENDING_NODES.parent == mod.RESULTS
    assert mod.require_binding()["variant"] == "wide-field"


def test_a_malformed_binding_writes_nothing(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", "Not An Id")
    mod = _common(ws, monkeypatch)  # importing never fails: the refusal comes as the script's JSON line
    with pytest.raises(mod.ScriptError) as refused:
        mod.fresh_dir(mod.RESULTS / "runs" / "x", False)
    assert refused.value.code == "DESIGN_ID_INVALID"
    assert not (ws / "results").exists()


# --- publication of a finished run (live.adopt) ----------------------------------------------------------------------

FAKE_ADOPT = """
    import json, os, sys
    record = os.environ["FAKE_ADOPT_RECORD"]
    with open(record, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(),
                             "env": {k: v for k, v in os.environ.items() if k.startswith("DSH_")}}) + "\\n")
    mode = os.environ.get("FAKE_ADOPT_MODE", "published")
    if mode == "crash":
        raise SystemExit("adopt exploded")
    if mode == "hang":
        import time
        time.sleep(30)
    print(json.dumps({"status": "PUBLISHED", "case": "p-1a2b3c", "attempt": 1}))
"""


def _fake_kit_adopt(root: Path) -> Path:
    """A package ``os_optics_kit.live.adopt`` that records how it was called (only the publication subprocess sees it:
    the rest of the script runs in-process against fakes)."""
    package = root / "os_optics_kit"
    (package / "live").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "live" / "__init__.py").write_text("", encoding="utf-8")
    (package / "live" / "adopt.py").write_text(textwrap.dedent(FAKE_ADOPT), encoding="utf-8")
    return root


def _runnable(mod, monkeypatch, *, exit_code=0, manifest=True):
    """run_project's engine and summary replaced (no Engine needed); returns the engine calls."""
    calls = []

    def engine(*args, log=None, **kw):
        calls.append(args)
        run_dir = Path(args[args.index("--out-dir") + 1])
        if manifest:
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "manifest.json").write_text("{}", encoding="utf-8")
        if log is not None:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("engine output\n", encoding="utf-8")
        return exit_code, None, ""

    monkeypatch.setattr(mod, "engine", engine)
    monkeypatch.setattr(mod, "run_summary", lambda run_dir, **kw: (0, {
        "status": "PASS", "requirement_outcome": "PASS", "outcome": {"execution": {"outcome": "COMPLETED"}},
        "targets": [], "identity": {}}, ""))
    return calls


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def test_a_finished_run_is_offered_to_the_live_channel_with_the_binding(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    record = tmp_path / "adopt-calls.jsonl"
    monkeypatch.setenv("PYTHONPATH", str(_fake_kit_adopt(tmp_path / "fake")))
    monkeypatch.setenv("FAKE_ADOPT_RECORD", str(record))
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", DESIGN)
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
    monkeypatch.setenv("DSH_OSO_DESIGN_VARIANT", "v1")
    monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", "conv-a")
    mod = _common(ws, monkeypatch)
    _runnable(mod, monkeypatch)
    project = write_project(ws, {"name": "p"}, "deliverable/p.json")
    run_dir = mod.RESULTS / "runs" / "p"
    result = mod.run_project(project, run_dir)
    assert result["status"] == "PASS"
    (call,) = _records(record)
    # the Kit's internal entry point: RUN_DIR --project P, nothing else (it decides eligibility and provenance)
    assert call["argv"] == [str(run_dir), "--project", str(project)]
    assert call["env"]["DSH_OSO_DESIGN_ID"] == DESIGN and call["env"]["DSH_OSO_DESIGN_VARIANT"] == "v1"
    assert call["env"]["DSH_OSO_ROOT_SESSION_ID"] == "conv-a"
    assert Path(call["cwd"]).resolve() == ws.resolve()
    assert run_dir == ws / "results" / "variants" / "v1" / "runs" / "p"
    # quiet: the Kit's answer goes to the run's log, never into the script's result
    assert "live" not in json.dumps(result)
    log = run_dir.with_suffix(".log").read_text(encoding="utf-8")
    assert log.startswith("engine output") and '"status":"PUBLISHED"' in log


@pytest.mark.parametrize("exit_code", [1, 2])
def test_a_completed_run_with_unmet_targets_is_offered_too(tmp_path, monkeypatch, exit_code):
    record = tmp_path / "adopt-calls.jsonl"
    monkeypatch.setenv("PYTHONPATH", str(_fake_kit_adopt(tmp_path / "fake")))
    monkeypatch.setenv("FAKE_ADOPT_RECORD", str(record))
    mod = _common(tmp_path / "ws", monkeypatch)
    _runnable(mod, monkeypatch, exit_code=exit_code)
    project = write_project(tmp_path / "ws", {"name": "p"}, "results/p.json")
    mod.run_project(project, mod.RESULTS / "runs" / "p")
    assert len(_records(record)) == 1


def test_a_run_that_did_not_complete_is_never_offered(tmp_path, monkeypatch):
    record = tmp_path / "adopt-calls.jsonl"
    monkeypatch.setenv("PYTHONPATH", str(_fake_kit_adopt(tmp_path / "fake")))
    monkeypatch.setenv("FAKE_ADOPT_RECORD", str(record))
    mod = _common(tmp_path / "ws", monkeypatch)
    project = write_project(tmp_path / "ws", {"name": "p"}, "results/p.json")
    _runnable(mod, monkeypatch, exit_code=3)  # the calculation did not complete (a manifest of a stopped run)
    mod.run_project(project, mod.RESULTS / "runs" / "p")
    _runnable(mod, monkeypatch, exit_code=0, manifest=False)
    with pytest.raises(mod.ScriptError):
        mod.run_project(project, mod.RESULTS / "runs" / "q")
    assert _records(record) == []


@pytest.mark.parametrize("mode", ["crash", "hang", "absent"])
def test_publication_never_fails_the_script(tmp_path, monkeypatch, mode):
    record = tmp_path / "adopt-calls.jsonl"
    if mode == "absent":  # an older Kit: a package without live.adopt
        package = tmp_path / "fake" / "os_optics_kit"
        (package / "live").mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "live" / "__init__.py").write_text("", encoding="utf-8")
        monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fake"))
    else:
        monkeypatch.setenv("PYTHONPATH", str(_fake_kit_adopt(tmp_path / "fake")))
    monkeypatch.setenv("FAKE_ADOPT_RECORD", str(record))
    monkeypatch.setenv("FAKE_ADOPT_MODE", mode)
    mod = _common(tmp_path / "ws", monkeypatch)
    monkeypatch.setattr(mod, "ADOPT_TIMEOUT_S", 2)
    _runnable(mod, monkeypatch)
    project = write_project(tmp_path / "ws", {"name": "p"}, "results/p.json")
    run_dir = mod.RESULTS / "runs" / "p"
    assert mod.run_project(project, run_dir)["status"] == "PASS"
    answer = mod.publish_run(run_dir, project)
    assert answer["status"] == "SKIPPED" and answer["reason"]
    assert '"status":"SKIPPED"' in run_dir.with_suffix(".log").read_text(encoding="utf-8")


def test_evaluate_in_a_variant_with_the_installed_kit(workspace):
    """End to end with the pinned Engine and Kit: a variant's run lands in its own folder, and a Kit without
    ``live.adopt`` (or one that skips it) leaves the script's result as before."""
    write_project(workspace, designs.galilean(), "results/p.json")
    code, out, text = script(workspace, "evaluate.py", "results/p.json", "--no-commit",
                             env_extra={"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_VARIANT": "v1",
                                        "DSH_OSO_DESIGN_WORKSPACE": str(workspace)})
    assert code == 0, text
    assert out["run"] == "results/variants/v1/runs/p" and out["status"] == "PASS"
    assert (workspace / "results" / "variants" / "v1" / "runs" / "p" / "manifest.json").is_file()
    assert not (workspace / "results" / "runs").exists()
    assert "--- live publication ---" in (workspace / "results" / "variants" / "v1" / "runs" / "p.log").read_text(
        encoding="utf-8")


def test_evaluate_refuses_a_malformed_binding(workspace):
    write_project(workspace, designs.galilean(), "results/p.json")
    code, out, _ = script(workspace, "evaluate.py", "results/p.json", env_extra={"DSH_OSO_DESIGN_ID": "Bad Id"})
    assert code == 4 and out["error"]["code"] == "DESIGN_ID_INVALID"
    assert not (workspace / "results" / "runs").exists()


def test_a_binding_to_another_workspace_is_refused_and_writes_nothing(tmp_path, monkeypatch):
    """Design A lives in W1; W2's scripts run under that binding. As the Kit's DESIGN_WORKSPACE_MISMATCH: no results,
    no pending or committed node and no outcome in W2, and nothing written into W1's design."""
    w1, w2 = tmp_path / "w1", tmp_path / "w2"
    (w1 / ".os-optics" / "designs" / DESIGN / "team").mkdir(parents=True)
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", DESIGN)
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(w1))
    mod = _common(w2, monkeypatch)  # importing never fails: the refusal comes as the script's JSON line
    for call in (mod.require_binding, lambda: mod.fresh_dir(mod.RESULTS / "runs" / "x", False)):
        with pytest.raises(mod.ScriptError) as refused:
            call()
        assert refused.value.code == "DESIGN_WORKSPACE_MISMATCH"
        assert refused.value.details["workspace"] == str(w1)
    assert not (w2 / "results").exists()
    # the same folder spelled another way is the binding's own workspace
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(w2 / "scripts" / ".."))
    assert _common(w2, monkeypatch).require_binding()["design"] == DESIGN


def test_evaluate_refuses_a_binding_to_another_workspace(workspace, tmp_path):
    other = tmp_path / "other-workspace"
    other.mkdir()
    write_project(workspace, designs.galilean(), "results/p.json")
    code, out, _ = script(workspace, "evaluate.py", "results/p.json",
                          env_extra={"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_WORKSPACE": str(other)})
    assert code == 4 and out["error"]["code"] == "DESIGN_WORKSPACE_MISMATCH"
    assert not (workspace / "results" / "runs").exists()
    assert not (other / ".os-optics").exists()
