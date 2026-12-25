import json, os, shutil, statistics, subprocess, sys, time
from pathlib import Path
R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "tests/fixtures")); import designs
T = {}
for label in ("old", "new"):
    ws = Path("oneoff-ws").resolve() / label; shutil.copytree(R / "workspace", ws)
    if label == "old": shutil.rmtree(ws / "scripts"); shutil.copytree(R / "oneoff/old", ws / "scripts")
    (ws / "results/p.json").write_text(json.dumps(designs.galilean()))
    for n in (20, 50):
        (ws / f"results/s{n}.json").write_text(json.dumps({"base_project": "p.json", "max_evaluations": n, "parameters": [{"name": "x", "unit": "mm", "range": {"start": 90, "stop": 105, "count": n}, "ops": [{"op": "set_component_pose", "instance_id": "L2", "position_mm": ["$value", 0.0, 0.0]}]}], "targets": ["output_waist", "collimation"], "objective": {"column": "target:collimation", "sense": "minimize"}}))
for i in range(5):
    for label in ("old", "new"):
        ws = Path("oneoff-ws").resolve() / label
        for name, args in (("evaluate", ["evaluate.py", "results/p.json"]), ("post", ["post.py", "results/runs/p"]), ("sweep20", ["sweep.py", "results/s20.json"]), ("sweep50w4", ["sweep.py", "results/s50.json", "--workers", "4"])):
            t = time.perf_counter(); p = subprocess.run([sys.executable, "scripts/" + args[0], *args[1:], "--overwrite"], cwd=ws, capture_output=True, text=True, encoding="utf-8")
            T.setdefault((name, label), []).append(round(time.perf_counter() - t, 2))
            if p.returncode: print(name, label, p.returncode, p.stdout[-600:], p.stderr[-600:])
for name in dict.fromkeys(k for k, _ in T):
    print("BENCH", sys.platform, os.cpu_count(), name, *(f"{l} median {statistics.median(T[name, l])} {T[name, l]}" for l in ("old", "new")), flush=True)
