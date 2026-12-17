"""Live history from a MOVED copy of an older folder (prd15 wave 3, EVMIG3 observation, FX3LAU item 2).

After importing a moved copy of the v1.0.0 folder whose earlier place is gone, the Live seat "Older live (v1)" showed
"replaced" (已被替换) instead of 1/1, while the same import from the folder in its own place shows 1/1. This proves
that the import maps the channel and the design correctly and copies the records unchanged, and that the state is
the Kit's own rule for an attempt whose run directory is gone (live/registry.py run_binding: "replaced" when the
directory no longer holds the manifest the attempt's end record names; the record names the run directory by its
absolute path where it ran). The moved older folder shows the same state on its own, without any import.

Needs the real v1.0.0 Live records (OSO_TEST_OLDER_V1: an unpacked OSO-1.0.0-linux-x64 folder, only read) and the
Kit source (OSO_TEST_KIT_SRC: its tools/ folder) for the Kit's rule; skipped, saying why, without them."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from test_launcher_import_request import desktop_start, make_bundle, no_viewer, oso_launcher, request  # noqa: F401

OLDER_V1 = os.environ.get("OSO_TEST_OLDER_V1")
KIT_SRC = os.environ.get("OSO_TEST_KIT_SRC")
DESIGN = "older-live"


def kit_binding():
    if not KIT_SRC:
        pytest.skip("OSO_TEST_KIT_SRC names no Kit source (its tools/ folder)")
    sys.path.insert(0, KIT_SRC)
    try:
        from os_optics_kit.live import registry  # noqa: PLC0415
    finally:
        sys.path.remove(KIT_SRC)

    def binding(design: Path) -> str:
        """What the Kit's Live page makes of the design's first attempt: run_binding, the rule of `live case` and
        the viewer (hub._Attempt.binding, with the run directory the attempt records)."""
        doc = json.loads((design / "attempts" / "1.json").read_text(encoding="utf-8"))
        end = json.loads((design / "attempts" / "end-1.json").read_text(encoding="utf-8"))
        return registry.run_binding(end, doc.get("run_dir") or end.get("run_dir"), *registry.bound_digests(doc))
    return binding


def older_with_live(root: Path) -> tuple[Path, Path]:
    """An OS Optics 1.0 folder at ``root`` with the real v1.0.0 Live design ``older-live`` and the run it recorded,
    as that folder's own Kit wrote them had it run there: the records' paths name ``root``, and the design is in the
    Kit's user-cache channel of the Project folder (its key). Returns (the folder's data, the design's channel
    folder)."""
    if not OLDER_V1:
        pytest.skip("OSO_TEST_OLDER_V1 names no unpacked OS Optics 1.0.0 portable folder")
    real = Path(OLDER_V1) / "data"
    [design_src] = list((real / "xdg" / "cache" / "os-optics-kit" / "live").glob(f"*/designs/{DESIGN}"))
    first = json.loads((design_src / "attempts" / "1.json").read_text(encoding="utf-8"))
    run_src = Path(first["run_dir"])
    assert run_src.is_relative_to(real / "workspace"), run_src
    make_bundle(root, "1.0.0")
    bundle = oso_launcher.Bundle(root)
    bundle.prepare_data()
    bundle.default_workspace()
    data = bundle.data
    run = data / run_src.relative_to(real)
    shutil.copytree(run_src, run)  # copy2: the manifest keeps its time, part of the identity the end record names
    project = data / Path(first["project"]).relative_to(real)
    project.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(first["project"], project)
    key = oso_launcher.kit_channel_key(str(project.parent), False)
    design = data / "xdg" / "cache" / "os-optics-kit" / "live" / key / "designs" / DESIGN
    for path in sorted(design_src.rglob("*")):
        if path.is_dir() or path.name.endswith(".lock"):
            continue
        target = design / path.relative_to(design_src)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text(encoding="utf-8").replace(str(real), str(data)), encoding="utf-8")
    return data, design


def import_live(tmp_path: Path, source: Path) -> tuple[Path, dict]:
    """Import ``source`` in-app into a desktop folder; (the imported design, the report)."""
    root = make_bundle(tmp_path / "Programs" / "OS Optics", "1.1.0")
    new = oso_launcher.Bundle(root, tmp_path / "用户 数据" / "OS Optics", shell="desktop")
    new.prepare_data()
    new.default_workspace()
    request(new.data, action="import", source=str(source))
    done = desktop_start(new)["import"]
    assert done["state"] == "done", done
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    return new.data / oso_launcher.LIVE_DESIGNS_REL / DESIGN, report


def records(design: Path) -> dict[str, bytes]:
    return {p.relative_to(design).as_posix(): p.read_bytes() for p in sorted(design.rglob("*"))
            if p.is_file() and not p.name.endswith(".lock")}


def test_a_moved_copys_live_design_is_imported_as_it_is_and_the_kit_reads_its_gone_run_as_replaced(tmp_path,
                                                                                                    no_viewer):
    binding = kit_binding()
    place = tmp_path / "earlier place" / "OSO-1.0.0-linux-x64"
    data, design = older_with_live(place)
    assert binding(design) == "own"  # in its own place: 1/1

    # the same import from the folder in its own place: the design comes across and the Kit shows its result
    in_place, report = import_live(tmp_path / "from-place", place)
    assert DESIGN in report["live"]["added"] and records(in_place) == records(design)
    assert binding(in_place) == "own"

    # the folder moved, its earlier place gone
    moved = tmp_path / "moved" / "OSO-1.0.0-linux-x64"
    moved.parent.mkdir()
    os.rename(place, moved)
    moved_design = moved / design.relative_to(place)
    assert binding(moved_design) == "replaced"  # the older folder itself, without any import

    imported, report = import_live(tmp_path / "from-moved", moved)
    # the channel and design are mapped as from the folder in its own place: the design is in this workspace's
    # channel under its name, with its records exactly as the moved folder has them (they name where it ran)
    assert DESIGN in report["live"]["added"] and records(imported) == records(moved_design)
    assert binding(imported) == binding(moved_design) == "replaced"
    # the run itself came across with the workspace: the result is there to open, just not where the record says
    run = json.loads((imported / "attempts" / "1.json").read_text(encoding="utf-8"))["run_dir"]
    copied = imported.parents[4] / Path(run).relative_to(place / "data")
    assert (copied / "manifest.json").is_file() and not Path(run).exists()
