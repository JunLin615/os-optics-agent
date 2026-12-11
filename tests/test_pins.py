"""versions.lock.json, workspace/requirements.txt and the installed packages agree."""
import json
import re
from importlib.metadata import version

from conftest import REPO


def lock():
    return json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))


def requirements():
    return dict(re.findall(r"^([a-z0-9-]+)==(\S+)$", (REPO / "workspace" / "requirements.txt").read_text(), re.M))


def test_requirements_match_the_lock():
    pins = requirements()
    wheels = lock()["wheels"]
    assert set(pins) == {"os-optics", "os-optics-kit"}
    assert pins == {name: wheels[name] for name in pins}


def test_installed_versions_are_the_pins():
    for name in requirements():
        pinned = lock()["wheels"][name]
        installed = version(name).split("+")[0]  # the distribution may carry a git build of the pinned kit
        assert installed == pinned, f"{name} {version(name)} is installed, the lock pins {pinned}"
