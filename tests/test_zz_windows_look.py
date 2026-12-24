"""Temporary: what a hosted Windows says about links to launch.cmd and about the credentials file's permissions."""
import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from conftest import REPO


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_look(tmp_path):
    def run(*argv, **env):
        out = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, env=os.environ | env)
        return f"$ {' '.join(map(str, argv))} -> {out.returncode}\n" + (out.stdout + out.stderr).decode("mbcs", "replace")

    said = [run("whoami", "/priv"), run("reg", "query", r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock")]
    root, places = tmp_path / "OS Optics (1) & co", tmp_path / "links"
    root.mkdir()
    places.mkdir()
    script = root / "launch.cmd"
    script.write_bytes((REPO / "packaging/launcher/launch.cmd").read_bytes())
    for name, target in (("absolute.cmd", script), ("relative.cmd", Path("..") / root.name / "launch.cmd")):
        try:
            os.symlink(target, places / name)
        except OSError as exc:
            said.append(f"symlink {name}: {exc}")
            continue
        said.append(run("cmd", "/d", "/c", str(places / name), OSO_LAUNCH_DRY_RUN="1"))
        said.append(run("cmd", "/d", "/c", str(places / name)))
        said.append(run("cmd", "/d", "/c", "dir", "/al", str(places / name)))
    # a standard user (no administrator): may it make a file link?
    said.append(run("runas", "/trustlevel:0x20000", f'cmd /c mklink "{places}\\basic.cmd" "{script}" > "{places}\\basic.txt" 2>&1'))
    import time
    time.sleep(5)
    said.append(f"basic user: {(places / 'basic.txt').read_text(errors='replace') if (places / 'basic.txt').exists() else 'no answer'} "
                f"{(places / 'basic.cmd').exists()}")
    for base in ("C:\\", "D:\\", os.environ["LOCALAPPDATA"]):
        folder = Path(base) / "oso-look" / "dsh"
        try:
            folder.mkdir(parents=True)
            fd = os.open(folder / ".credentials.yaml", os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
            said.append(run("icacls", str(folder / ".credentials.yaml")))
        except OSError as exc:
            said.append(f"{base}: {exc}")
    warnings.warn("LOOK\n" + "\n".join(said))
