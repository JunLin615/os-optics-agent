"""The workspace scripts under a design binding: the binding read from the host's environment (the Kit's
design_scope names and grammar), every output of a bound working copy (results, runs, pending node records, the
deliverable) under its own working folder (``DSH_OSO_DESIGN_DIR``, round 9), and every finished run offered to the Live
channel through the Kit's ``live.adopt`` module, best effort: a kit without it, a failure or a timeout never fails a
script."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import c2_designs
import designs
from conftest import REPO, script, write_project

BINDING = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
           "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
DESIGN = "d-0123456789ab"
OTHER = "d-ba9876543210"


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


def _folder(ws: Path, name: str, variant: str | None = None) -> Path:
    """A working folder as the host lays it out (``designs/<folder>/main`` or ``.../variants/<variant>``)."""
    folder = ws / "designs" / name / ("variants/" + variant if variant else "main")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_the_data_root_is_the_bindings_working_folder(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    mod = _common(ws, monkeypatch)
    assert (mod.DATA_ROOT, mod.RESULTS) == (ws, ws / "results")  # unbound: the workspace, as before
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", DESIGN)
    mod = _common(ws, monkeypatch)
    assert mod.DATA_ROOT == ws  # a host that predates working folders: the workspace
    folder = _folder(ws, "expander-0123")
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
    monkeypatch.setenv("DSH_OSO_DESIGN_DIR", str(folder))
    mod = _common(ws, monkeypatch)
    assert (mod.DATA_ROOT, mod.RESULTS, mod.PENDING_NODES) == (
        folder, folder / "results", folder / "results" / "pending-nodes.jsonl")
    assert mod.require_binding()["dir"] == folder.as_posix()
    # a variant is just another working folder: no results/variants/<variant> anywhere
    wide = _folder(ws, "expander-0123", "wide")
    monkeypatch.setenv("DSH_OSO_DESIGN_VARIANT", "wide")
    monkeypatch.setenv("DSH_OSO_DESIGN_DIR", str(wide))
    mod = _common(ws, monkeypatch)
    assert mod.RESULTS == wide / "results"
    assert mod.rel(wide / "results" / "runs" / "p") == "results/runs/p"  # relative to the folder it works in
    assert mod.rel(ws / "brief.md") == (ws / "brief.md").as_posix()  # outside it: absolute, never ambiguous


@pytest.mark.parametrize("where", ["relative", "outside-bound-workspace", "outside-this-workspace"])
def test_a_working_folder_outside_the_workspace_is_refused_and_writes_nothing(tmp_path, monkeypatch, where):
    ws = tmp_path / "ws"
    stray = tmp_path / "elsewhere" / "main"
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", DESIGN)
    if where != "outside-this-workspace":
        monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
    monkeypatch.setenv("DSH_OSO_DESIGN_DIR", "designs/x/main" if where == "relative" else str(stray))
    mod = _common(ws, monkeypatch)  # importing never fails: the refusal comes as the script's JSON line
    assert mod.DATA_ROOT == ws
    for call in (mod.require_binding, lambda: mod.fresh_dir(mod.RESULTS / "runs" / "x", False)):
        with pytest.raises(mod.ScriptError) as refused:
            call()
        assert refused.value.code == "DESIGN_ID_INVALID" and refused.value.details["variable"] == "DSH_OSO_DESIGN_DIR"
    assert not (ws / "results").exists() and not stray.exists()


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
    folder = _folder(ws, "p-0123", "v1")
    monkeypatch.setenv("DSH_OSO_DESIGN_DIR", str(folder))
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
    assert call["env"]["DSH_OSO_DESIGN_DIR"] == str(folder)
    assert call["env"]["DSH_OSO_ROOT_SESSION_ID"] == "conv-a"
    assert Path(call["cwd"]).resolve() == ws.resolve()
    assert run_dir == folder / "results" / "runs" / "p"
    # quiet: the Kit's answer goes to the run's log, never into the script's result
    assert "live" not in json.dumps(result)
    log = mod.log_of(run_dir).read_text(encoding="utf-8")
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
    assert '"status":"SKIPPED"' in mod.log_of(run_dir).read_text(encoding="utf-8")


def test_runs_whose_names_differ_after_a_dot_keep_their_own_logs(tmp_path, monkeypatch):
    mod = _common(tmp_path / "ws", monkeypatch)
    _runnable(mod, monkeypatch, exit_code=3)
    project = write_project(tmp_path / "ws", {"name": "p"}, "results/p.json")
    for name in ("f2.8", "f2.5", "f2"):
        mod.run_project(project, mod.RESULTS / "runs" / name)
    assert sorted(p.name for p in (mod.RESULTS / "runs").glob("*.log")) == ["f2.5.log", "f2.8.log", "f2.log"]


STEP = """
    import os, sys
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    if word == "die":
        os.write(2, b"gone")
        os._exit(7)
    if word == "stray":
        os.write(1, b"not an answer\\n")
        os.write(2, b"from a worker\\n")
    if word == "raise":
        raise ValueError("no")
    print(os.getpid(), os.getcwd(), sys.argv[1:], repr(sys.stdin.read()), "\\u00e9")
    print("quiet", file=sys.stderr)
    sys.exit({"two": 2, "words": "a reason"}.get(word))
"""


def test_kit_steps_answer_as_processes_of_their_own(tmp_path, monkeypatch):
    """Steps share one process and still give the exit code, output, folder and arguments of ``python -m``; a step
    that ends the process is reported, and the next one runs in a new process."""
    (tmp_path / "fake").mkdir()
    (tmp_path / "fake" / "a_step.py").write_text(textwrap.dedent(STEP), encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fake"))
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    mod = _common(tmp_path / "ws", monkeypatch)
    (tmp_path / "elsewhere").mkdir()
    pids = []
    for args, cwd in ((["镜 头"], tmp_path / "elsewhere"), (["two"], None), (["words"], None), (["stray"], None),
                      (["raise"], None), (["die"], None), ([], None)):
        step = mod.KIT_STEPS.run("a_step", args, cwd=cwd)
        alone = subprocess.run([sys.executable, "-m", "a_step", *args], cwd=cwd, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, encoding="utf-8")
        assert step.returncode == alone.returncode, args
        assert step.stdout.split()[1:] == alone.stdout.replace("not an answer\n", "").split()[1:], args
        assert step.stderr.splitlines()[-1:] == alone.stderr.splitlines()[-1:], args
        assert ("from a worker" in step.stderr) == ("from a worker" in alone.stderr) == (args == ["stray"]), args
        assert "\r" not in step.stdout + step.stderr, args  # Windows line ends are translated, as subprocess.run does
        pids += step.stdout.split()[:1]
    assert len(set(pids[:-1])) == 1 and pids[-1] != pids[0]
    proc = mod.KIT_STEPS.proc
    mod.KIT_STEPS.close()
    assert proc.returncode == 0


@pytest.mark.skipif(os.name == "nt", reason="sends SIGINT")
def test_ctrl_c_lets_a_step_clean_up(tmp_path):
    """Ctrl-C reaches the helper as well: a step that is writing removes its staged files before the helper ends."""
    staged = tmp_path / "staged"
    (tmp_path / "a_step.py").write_text(textwrap.dedent(f"""
        import pathlib, time
        staged = pathlib.Path({str(staged)!r})
        try:
            staged.write_text("")
            time.sleep(60)
        finally:
            time.sleep(0.05)
            staged.unlink()
        """), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-c", "import _common; _common.KIT_STEPS.run('a_step', [])"],
                            cwd=tmp_path, stderr=subprocess.PIPE, start_new_session=True,
                            env={**os.environ, "PYTHONPATH": str(REPO / "workspace" / "scripts")})
    deadline = time.monotonic() + 60
    while not staged.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert staged.exists()
    os.killpg(proc.pid, signal.SIGINT)
    proc.communicate(timeout=60)
    assert proc.returncode != 0 and not staged.exists()


@pytest.mark.skipif(os.name == "nt", reason="sends SIGINT")
@pytest.mark.parametrize("command", [["evaluate.py", "results/p.json"], ["sweep.py", "results/s.json", "--workers", "2"]])
def test_an_interrupted_script_leaves_no_process(workspace, command):
    """Ctrl-C while the Engine runs and the helper loads, or while a sweep's workers run: the script ends, and every
    process it started with it."""
    write_project(workspace, designs.galilean(), "results/p.json")
    write_project(workspace, {"base_project": "p.json", "max_evaluations": 500, "parameters": [
        {"name": "x", "unit": "mm", "range": {"start": 97, "stop": 99, "count": 500}, "ops": [
            {"op": "set_component_pose", "instance_id": "L2", "position_mm": ["$value", 0.0, 0.0]}]}]}, "results/s.json")
    proc = subprocess.Popen([sys.executable, f"scripts/{command[0]}", *command[1:]], cwd=workspace,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    with pytest.raises(subprocess.TimeoutExpired):
        proc.communicate(timeout=0.5)
    deadline = time.monotonic() + 60
    while command[0] == "sweep.py" and time.monotonic() < deadline and not list(workspace.glob("results/sweeps/s/samples/*/run")):
        time.sleep(0.02)
    os.killpg(proc.pid, signal.SIGINT)
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode != 0 and out == b""
    with pytest.raises(ProcessLookupError):  # nothing of its session is left
        os.killpg(proc.pid, 0)


def test_evaluate_in_a_variant_with_the_installed_kit(workspace):
    """End to end with the pinned Engine and Kit: a variant's run lands in its own working folder, and a Kit without
    ``live.adopt`` (or one that skips it) leaves the script's result as before."""
    folder = _folder(workspace, "p-0123", "v1")
    write_project(folder, designs.galilean(), "p.json")
    code, out, text = script(workspace, "evaluate.py", folder / "p.json", "--no-commit",
                             env_extra={"DSH_OSO_DESIGN_ID": DESIGN, "DSH_OSO_DESIGN_VARIANT": "v1",
                                        "DSH_OSO_DESIGN_WORKSPACE": str(workspace), "DSH_OSO_DESIGN_DIR": str(folder)})
    assert code == 0, text
    assert out["run"] == "results/runs/p" and out["status"] == "PASS"
    assert (folder / "results" / "runs" / "p" / "manifest.json").is_file()
    assert not (workspace / "results" / "runs").exists() and not (workspace / "results" / "variants").exists()
    assert "--- live publication ---" in (folder / "results" / "runs" / "p.log").read_text(encoding="utf-8")


def test_a_bound_evaluate_commits_the_evidence_of_its_own_folder(workspace):
    """The kit runs in the workspace, but an artifact file is named from the working folder, as post.py prints it."""
    folder = _folder(workspace, "p-0123")
    write_project(folder, designs.galilean(), "p.json")
    write_project(folder, {"note": "evidence"}, "results/post/p/note.json")
    code, out, text = script(workspace, "evaluate.py", folder / "p.json", "--artifact",
                             "note=results/post/p/note.json",
                             env_extra={"OS_OPTICS_NODE": "1", "DSH_OSO_DESIGN_ID": DESIGN,
                                        "DSH_OSO_DESIGN_WORKSPACE": str(workspace), "DSH_OSO_DESIGN_DIR": str(folder)})
    assert code == 0 and out["node"]["status"] == "COMMITTED", text


def test_evaluate_commits_a_project_with_configurations(workspace):
    write_project(workspace, c2_designs.zoom(), "zoom.json")
    code, out, text = script(workspace, "evaluate.py", "zoom.json", env_extra={"OS_OPTICS_NODE": "1"})
    assert code == 0 and out["status"] == "PASS" and out["node"]["status"] == "COMMITTED", text
    assert sorted(out["targets"]) == ["m2/waist_m2", "m3/waist_m3", "m4/waist_m4"]
    metrics = json.loads((workspace / "results/runs/zoom.metrics.json").read_text(encoding="utf-8"))["metrics"]
    assert {m["id"]: m["value"] for m in metrics} == {k: t["value"] for k, t in out["targets"].items()}
    code, out, text = script(workspace, "post.py", "results/runs/zoom", "--views", "iso", "--mtf", "output")
    assert code == 0 and out["status"] == "DONE" and sorted(out["mtf"]) == ["m2/output", "m3/output", "m4/output"], text
    roles = dict(item.split("=", 1) for item in out["artifacts"])
    assert {"summary", "monitors", *(f"{c}-layout-iso" for c in ("m2", "m3", "m4"))} <= set(roles)
    assert len({(workspace / path).read_bytes() for role, path in roles.items() if role.endswith("-layout-iso")}) == 3
    rows = json.loads((workspace / roles["monitors"]).read_text(encoding="utf-8"))
    assert [(row["configuration_id"], row["id"]) for row in rows] == [(c, "output") for c in ("m2", "m3", "m4")]


def test_a_configuration_that_did_not_run_is_an_error_not_a_pass(workspace):
    zoom = c2_designs.zoom()
    # two lenses in one place: the Engine refuses this configuration and runs the other two
    zoom["configurations"][1]["component_poses"][0]["nominal_pose"] = c2_designs.pose(20.0)
    write_project(workspace, zoom, "zoom.json")
    code, out, text = script(workspace, "evaluate.py", "zoom.json", env_extra={"OS_OPTICS_NODE": "1"})
    assert code == 1 and out["status"] == out["requirement_outcome"] == "ERROR" and "node" not in out, text
    assert out["execution"] == "FAILED" and "overlap" in out["not_run"]["m3"]
    code, out, text = script(workspace, "post.py", "results/runs/zoom", "--no-snapshot")
    assert code == 1 and out["status"] == "PARTIAL" and [f["artifact"] for f in out["failed"]] == ["m3"], text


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


# --- independent working folders end to end (round 9: no shared last-writer-wins location) --------------------------

def _env(ws: Path, design: str, folder: Path, variant: str | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in BINDING}
    env.update({"OS_OPTICS_NODE": "0", "PYTHONIOENCODING": "utf-8", "DSH_OSO_DESIGN_ID": design,
                "DSH_OSO_DESIGN_WORKSPACE": str(ws), "DSH_OSO_DESIGN_DIR": str(folder)})
    if variant:
        env["DSH_OSO_DESIGN_VARIANT"] = variant
    return env


def _start(folder: Path, env: dict, name: str, *args) -> subprocess.Popen:
    """A workspace script run as a bound agent runs it: in its working folder, through the linked ``scripts/``."""
    return subprocess.Popen([sys.executable, f"scripts/{name}", *map(str, args)], cwd=folder, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")


def _finish(proc: subprocess.Popen) -> tuple[int, dict]:
    out, err = proc.communicate(timeout=600)
    lines = out.splitlines()
    assert len(lines) == 1, (out[-1500:], err[-1500:])
    return proc.returncode, json.loads(lines[0])


def test_designs_and_variants_of_one_workspace_never_share_an_output(workspace):
    """Designs A and B and their variants of the same name (``wide``), all running a Project of the same file name
    (``p.json``) as simultaneous processes, each in its own working folder: their runs, pending node records and
    default outcomes stay apart, an earlier outcome stays byte-identical when another is written, a fresh process with
    the same binding reopens its own folder, and the workspace's existing unscoped files are untouched."""
    unscoped = {workspace / "results" / "runs" / "p" / "manifest.json": "{\"legacy\": true}\n",
                workspace / "deliverable" / "outcome.json": "{\"legacy\": \"outcome\"}\n",
                workspace / "deliverable" / "project.json": "{\"legacy\": \"project\"}\n"}
    for path, text in unscoped.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    copies = {(DESIGN, None): 1.0e-4, (OTHER, None): 2.0e-4, (DESIGN, "wide"): 3.0e-4, (OTHER, "wide"): 4.0e-4}
    folders, envs = {}, {}
    for (design, variant), divergence in copies.items():
        folder = _folder(workspace, f"expander-{design[-4:]}", variant)
        (folder / "scripts").symlink_to(workspace / "scripts", target_is_directory=True)  # the host's link
        write_project(folder, designs.galilean(divergence_max=divergence), "p.json")
        folders[design, variant], envs[design, variant] = folder, _env(workspace, design, folder, variant)
    # every working copy runs its p.json at once, committing a node (pending: OS_OPTICS_NODE=0)
    procs = {key: _start(folders[key], envs[key], "evaluate.py", "p.json", "--branch", key[1] or "main")
             for key in copies}
    for key, proc in procs.items():
        code, out = _finish(proc)
        assert code == 0 and out["run"] == "results/runs/p" and out["status"] == "PASS", (key, out)
        assert out["node"]["pending"] == "results/pending-nodes.jsonl"
    hashes = set()
    for key, folder in folders.items():
        assert (folder / "results" / "runs" / "p" / "manifest.json").is_file(), key
        (pending,) = _records(folder / "results" / "pending-nodes.jsonl")  # its own record only
        assert pending["project"] == "p.json" and pending["branch"] == (key[1] or "main")
        hashes.add(pending["project_hash"])
    assert len(hashes) == 4
    # each writes its outcome with the default --out, one after another; earlier ones stay byte-identical
    written = {}
    for key in copies:
        code, out = _finish(_start(folders[key], envs[key], "outcome.py", "write", "--status", "DELIVERED",
                                   "--summary", f"{key}", "--project", "p.json", "--run", "results/runs/p"))
        assert code == 0 and out["out"] == "deliverable/outcome.json", (key, out)
        written[key] = (folders[key] / "deliverable" / "outcome.json").read_bytes()
        for earlier, data in written.items():
            assert (folders[earlier] / "deliverable" / "outcome.json").read_bytes() == data, earlier
    for (design, variant), data in written.items():
        doc = json.loads(data)
        assert doc["design"] == design and doc.get("variant") == variant
        assert doc["project"]["path"] == "p.json" and doc["runs"][0]["path"] == "results/runs/p"
        assert doc["review"]["design"] == design
    # reopen: a fresh process with the same binding finds its own folder (its outcome checks, its run name is taken)
    key = (OTHER, "wide")
    code, out = _finish(_start(folders[key], envs[key], "outcome.py", "check"))
    assert code == 0 and out["status"] == "VALID", out
    code, out = _finish(_start(folders[key], envs[key], "evaluate.py", "p.json", "--no-commit"))
    assert code == 4 and out["error"]["code"] == "OUTPUT_EXISTS"
    # nothing landed in the workspace's own outputs; its unscoped files are as they were
    assert sorted(p.name for p in (workspace / "results" / "runs").iterdir()) == ["p"]
    assert not (workspace / "results" / "variants").exists()
    assert not (workspace / "results" / "pending-nodes.jsonl").exists()
    for path, text in unscoped.items():
        assert path.read_text(encoding="utf-8") == text, path
