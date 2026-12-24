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
name = os.environ["COMPUTERNAME"]
share = rf"\\{name}\C$" + "\\" + root.name
start("local", root / "launch.cmd")
start("share", share + r"\launch.cmd", cwd=share)
start("share again", share + r"\launch.cmd")
start("share, headless check", share + r"\launch.cmd", args="--check")
subprocess.run(["net", "use", "Z:", rf"\\{name}\C$"])
start("mapped drive", rf"Z:\{root.name}\launch.cmd")
start("local data, program on the share", share + r"\launch.cmd", OSO_DATA_DIR=r"C:\oso data (2) & more")
start("local program, workspace on the share", root / "launch.cmd", args=rf'--exit-after-ready --workspace "\\{name}\C$\my work (1)"')
logs()
