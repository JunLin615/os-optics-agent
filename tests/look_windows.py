"""Temporary: the released Windows bundle with this branch's launcher, started from awkward places."""
import os, shutil, subprocess, sys, time
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
root = Path(r"C:\OS Optics 光学 (1) & co")
[inner] = Path(r"C:\x").glob("OSO-*")
shutil.move(str(inner), str(root))
here = Path(__file__).resolve().parents[1]
shutil.copy2(here / "packaging/launcher/oso_launcher.py", root / "app/launcher/oso_launcher.py")
shutil.copy2(here / "packaging/launcher/launch.cmd", root / "launch.cmd")
env = {k: v for k, v in os.environ.items() if not k.upper().startswith("OSO_")} | {"OSO_LANG": "en"}
def start(name, script, *more, cwd=None, args="--exit-after-ready", **extra):
    print(f"=== {name}: {script}", flush=True)
    t = time.monotonic()
    try:
        out = subprocess.run(f'cmd /d /v:off /s /c ""{script}" {args}"', cwd=cwd, env=env | extra, capture_output=True,
                             stdin=subprocess.DEVNULL, timeout=300)
        text = (out.stdout + b"\n--stderr\n" + out.stderr).decode("utf-8", "replace")
        print(f"exit {out.returncode} after {time.monotonic() - t:.1f} s\n{text[-5000:]}", flush=True)
    except subprocess.TimeoutExpired as exc:
        print("TIMEOUT", exc.stdout, exc.stderr, flush=True)
def logs():
    for log in (root / "data/oso/logs").glob("*.log"):
        print("--- log", log.name, "\n", log.read_text("utf-8", "replace")[-3000:], flush=True)
share = r"\\localhost\C$" + "\\" + root.name
start("local", root / "launch.cmd", cwd=root)
start("local again", root / "launch.cmd", cwd=root)
start("share", share + r"\launch.cmd", cwd=share)
logs()
subprocess.run(["net", "use", "Z:", r"\\localhost\C$"])
start("mapped drive", rf"Z:\{root.name}\launch.cmd")
start("local data, program on the share", share + r"\launch.cmd", OSO_DATA_DIR=r"C:\oso data (2) & more")
logs()
os.makedirs(r"C:\d", exist_ok=True)
os.symlink(root / "launch.cmd", r"C:\d\link.cmd")
start("link", r"C:\d\link.cmd")
prof = here / "tests/look_prof.py"
for _ in range(3):
    print("=== profile", flush=True)
    out = subprocess.run([str(root / "runtime/python/python.exe"), "-I", str(prof), str(root / "app/launcher/oso_launcher.py"),
                          str(root), str(root / "data")], env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    print("\n".join(l for l in (out.stdout + out.stderr).decode("utf-8", "replace").splitlines() if " took " in l or "rror" in l))
