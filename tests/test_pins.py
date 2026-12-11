"""versions.lock.json, workspace/requirements.txt and the installed packages agree."""
import json
import re
from importlib.metadata import version

from conftest import REPO


def lock():
    return json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))


def test_requirements_match_the_lock():
    pins = dict(re.findall(r"^([a-z0-9-]+)==(\S+)$", (REPO / "workspace" / "requirements.txt").read_text(), re.M))
    wheels = lock()["wheels"]
    assert pins == wheels


def test_installed_versions_are_the_pins():
    for name, pinned in lock()["wheels"].items():
        assert version(name) == pinned, f"{name} {version(name)} is installed, the lock pins {pinned}"
