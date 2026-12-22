"""The identity overlay's icons: the browser workbench's web client carries OS Optics icons, not the runtime's own.

1.1.0 replaced only the two SVG favicons; the bitmap icons of the web client (the install icons manifest.webmanifest
names and index.html's apple-touch-icon) stayed the runtime's, so the browser workbench installed as an app or added
to a home screen showed the runtime's logo. The overlay now takes them from the harness's brand files at the pinned
harness commit (the files the desktop app's web client ships), through the sources step.
"""
from __future__ import annotations

import copy
import io
import json
import shutil
import sys
import tarfile

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()
WEB = "node_modules/@deepseek-ai/dsh-web-frontend/dist"
PNG = b"\x89PNG\r\n\x1a\n"
#: The icons the runtime's web client names, observed on dsh-web-frontend 0.3.0-rc.2: index.html links
#: apple-touch-icon.png, favicon.svg and favicon-dark.svg; manifest.webmanifest names icon-192.png, icon-512.png and
#: icon-maskable-512.png.
WEB_CLIENT_ICONS = {"apple-touch-icon.png", "favicon.svg", "favicon-dark.svg", "icon-192.png", "icon-512.png",
                    "icon-maskable-512.png"}


def overlay() -> dict:
    return json.loads((REPO / LOCK["identity"]["overlay"]).read_text(encoding="utf-8"))


def test_the_overlay_replaces_every_icon_of_the_web_client():
    folder, targets = oso_bundle.identity_raster(LOCK)
    assert folder == "desktop/brand/files/apps/web/public"
    svgs = overlay()["icons"]["replace"]
    replaced = [rel.rsplit("/", 1) for rel in [*svgs, *targets]]
    assert {d for d, _ in replaced} == {WEB}
    assert sorted(name for _, name in replaced) == sorted(WEB_CLIENT_ICONS)
    assert all(rel.endswith(".png") for rel in targets)


def overlay_lock(tmp_path, doc: dict) -> dict:
    """A lock whose identity overlay is ``doc`` (written to tmp_path; an absolute path wins over REPO)."""
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    lock = copy.deepcopy(LOCK)
    lock["identity"]["overlay"] = str(path)
    return lock


def web_client(app):
    """The runtime's web client as it ships: its own icons."""
    for name in WEB_CLIENT_ICONS:
        (app / WEB).mkdir(parents=True, exist_ok=True)
        (app / WEB / name).write_bytes(PNG + b"runtime" if name.endswith(".png") else b"<svg>runtime</svg>")


def sources_folder(path, icons: dict[str, bytes]):
    """A sources folder with the plugin tarball (its icon.svg) and the identity icons."""
    (path / "plugins").mkdir(parents=True)
    data = b"<svg>os optics</svg>"
    with tarfile.open(path / "plugins" / "plugin.tgz", "w:gz") as tf:
        info = tarfile.TarInfo("package/icon.svg")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    (path / oso_bundle.IDENTITY_SOURCES).mkdir()
    for name, content in icons.items():
        (path / oso_bundle.IDENTITY_SOURCES / name).write_bytes(content)


def builder_for(lock, sources):
    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.lock, builder.sources_dir = lock, sources
    builder.sources = {"harness": {"plugin_tarball": "plugin.tgz"}}
    return builder


def icon_overlay() -> dict:
    """The committed overlay's icons, without its text edits (those need the real runtime files)."""
    return {**overlay(), "edits": []}


def test_the_build_writes_the_harness_icons_over_the_runtimes(tmp_path):
    lock = overlay_lock(tmp_path, icon_overlay())
    targets = oso_bundle.identity_raster(lock)[1]
    icons = {rel.rsplit("/", 1)[1]: PNG + f"os optics {rel}".encode() for rel in targets}
    sources_folder(tmp_path / "sources", icons)
    app = tmp_path / "app"
    web_client(app)
    builder_for(lock, tmp_path / "sources").identity_overlay(app)
    for rel in targets:
        assert (app / rel).read_bytes() == icons[rel.rsplit("/", 1)[1]], rel
    for name in ("favicon.svg", "favicon-dark.svg"):
        assert (app / WEB / name).read_bytes() == b"<svg>os optics</svg>"


def test_a_web_client_without_an_icon_or_an_icon_that_is_no_png_stops_the_build(tmp_path):
    lock = overlay_lock(tmp_path, icon_overlay())
    targets = oso_bundle.identity_raster(lock)[1]
    icons = {rel.rsplit("/", 1)[1]: PNG for rel in targets}
    sources_folder(tmp_path / "sources", icons)
    app = tmp_path / "app"
    web_client(app)
    (app / targets[0]).unlink()  # the runtime renamed or dropped it: the overlay was written for another runtime
    with pytest.raises(oso_bundle.BuildError, match="has no"):
        builder_for(lock, tmp_path / "sources").identity_overlay(app)
    web_client(app)
    (tmp_path / "sources" / oso_bundle.IDENTITY_SOURCES / targets[-1].rsplit("/", 1)[1]).write_bytes(b"<svg/>")
    with pytest.raises(oso_bundle.BuildError, match="not a PNG"):
        builder_for(lock, tmp_path / "sources").identity_overlay(app)


@pytest.mark.parametrize("raster", [
    {"source": "plugin:icon.png", "replace": [f"{WEB}/icon-192.png"]},
    {"source": "harness:desktop/brand", "replace": []},
    {"source": "harness:desktop/brand", "replace": [f"{WEB}/icon-192.png", "other/icon-192.png"]},
])
def test_a_malformed_raster_section_is_refused(tmp_path, raster):
    doc = icon_overlay()
    doc["icons"]["raster"] = raster
    with pytest.raises(oso_bundle.BuildError, match="icons.raster"):
        oso_bundle.identity_raster(overlay_lock(tmp_path, doc))


def sources_record(path, lock, icons: dict[str, bytes]) -> dict:
    """A sources folder of ``lock``'s harness commit holding ``icons`` (and the files load_sources checks)."""
    sources_folder(path, icons)
    (path / "composition").mkdir()
    (path / "composition" / "x.yml").write_text("x\n", encoding="utf-8")
    record = {"schema": oso_bundle.SOURCES_SCHEMA, "schema_version": 2, "builds": {},
              "harness": {"commit": lock["harness"]["commit"], "plugin_tarball": "plugin.tgz",
                          "identity_files": {name: oso_bundle.sha256_file(path / oso_bundle.IDENTITY_SOURCES / name)
                                             for name in icons}}}
    (path / "sources.json").write_text(json.dumps(record), encoding="utf-8")
    return record


def test_a_sources_folder_needs_the_identity_icons_it_recorded(tmp_path):
    lock = copy.deepcopy(LOCK)
    lock["harness"]["plugin_sha256"] = lock["harness"]["templates_sha256"] = None  # a dev folder: no pins to meet
    for build in oso_bundle.git_builds(lock):
        del lock["builds"][build]
    names = [rel.rsplit("/", 1)[1] for rel in oso_bundle.identity_raster(lock)[1]]
    path = tmp_path / "sources"
    sources_record(path, lock, {name: PNG for name in names})
    assert oso_bundle.load_sources(path, lock, dev=True)["harness"]["identity_files"]

    # a folder from before the overlay had bitmap icons, or one that lost an icon
    shutil.rmtree(path)
    sources_record(path, lock, {name: PNG for name in names[1:]})
    with pytest.raises(oso_bundle.BuildError, match="run sources again"):
        oso_bundle.load_sources(path, lock, dev=True)

    # an icon changed after the sources step
    shutil.rmtree(path)
    sources_record(path, lock, {name: PNG for name in names})
    (path / oso_bundle.IDENTITY_SOURCES / names[0]).write_bytes(PNG + b"other")
    with pytest.raises(oso_bundle.BuildError, match="changed after the sources step"):
        oso_bundle.load_sources(path, lock, dev=True)


def test_check_lock_names_a_malformed_raster_section(tmp_path):
    for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES):
        src, dest = REPO / rel, tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if src.is_dir() else shutil.copy2)(src, dest)
    path = tmp_path / LOCK["identity"]["overlay"]
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["icons"]["raster"]["source"] = "plugin:icon.png"
    path.write_text(json.dumps(doc), encoding="utf-8")
    lock = copy.deepcopy(LOCK)
    lock["identity"]["overlay_sha256"] = oso_bundle.sha256_file(path)
    assert any("icons.raster" in p for p in oso_bundle.check_lock(lock, tmp_path, strict=False))
