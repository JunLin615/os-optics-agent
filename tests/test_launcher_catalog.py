"""Exercise the packaged network policy with the actual engine and a loopback-only catalog mirror."""
from __future__ import annotations

import hashlib
import json
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from test_launcher_env import oso_launcher

pytest.importorskip("os_optics", reason="the engine is installed in the package test job")
from os_optics._vendor.shared_contracts.display_geometry import DISPLAY_GLB_GENERATOR  # noqa: E402
from os_optics.catalog import service  # noqa: E402
from os_optics.catalog.display_geometry import open_display_catalog  # noqa: E402
from os_optics.viewer.display_geometry import StaticDisplay  # noqa: E402

VERSION, MECHANICAL_SHA = "m1.123456789abc", "a" * 64
CATALOG = "/api/v1/catalog"
INDEX = f"{CATALOG}/display-geometry/{VERSION}.json?schema_version=2.0"


def triangle():
    """One synthetic triangle, following os-optics/tests/test_display_geometry_sync.py (MIT)."""
    binary = struct.pack("<9f3I", 0, 0, 0, .001, 0, 0, 0, .001, 0, 0, 1, 2)
    document = json.dumps({
        "asset": {"version": "2.0", "generator": DISPLAY_GLB_GENERATOR},
        "nodes": [{"mesh": 0, "name": "display"}],
        "meshes": [{"name": "display", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36},
                        {"buffer": 0, "byteOffset": 36, "byteLength": 12}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                       "min": [0, 0, 0], "max": [.001, .001, 0]},
                      {"bufferView": 1, "componentType": 5125, "count": 3, "type": "SCALAR"}],
    }).encode()
    document += b" " * (-len(document) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(document) + len(binary), len(document), b"JSON")
            + document + struct.pack("<I4s", len(binary), b"BIN\x00") + binary)


def part(sku, data):
    asset = {"fidelity": "F1_PARAMETRIC", "opensci_sku": sku, "lod": 0, "size_bytes": len(data),
             "sha256": hashlib.sha256(data).hexdigest(), "triangle_count": 1, "bounds_min_mm": [0, 0, 0],
             "bounds_max_mm": [1, 1, 0], "deviation_mm": None, "cacheable": True}
    return {"opensci_sku": sku, "bodies": [{"body_key": "base", "assets": [asset]}]}


@pytest.fixture
def mirror(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    connect = socket.socket.connect

    def local_only(client, address):
        assert address[0] == "127.0.0.1", "unexpected non-loopback connection"
        return connect(client, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    requests, replies = [], {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            status, content = replies.get(self.path, (404, b""))
            self.send_response(status)
            self.send_header("Content-Type", "model/gltf-binary" if self.path.endswith(".glb") else "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("ETag", f'"{hashlib.sha256(content).hexdigest()}"')
            self.end_headers()
            self.wfile.write(content)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        try:
            yield {"OPENSCI_CATALOG_URL": f"http://127.0.0.1:{server.server_port}"}, requests, replies
        finally:
            server.shutdown()
            thread.join(timeout=5)


def display(env, *, explicit=False):
    return open_display_catalog(environ=env, mechanical_version=VERSION, mechanical_sha256=MECHANICAL_SHA,
                                automatic=not explicit, fetch=explicit)


def test_catalog_checks_and_display_downloads_share_the_same_policy(tmp_path, mirror):
    origin, requests, replies = mirror
    bundle = oso_launcher.Bundle(tmp_path)
    for overrides in ({"OSO_LAN_ONLY": "1"}, {"OPENSCI_CATALOG_CHECK_INTERVAL": "0"},
                      {"OPENSCI_CATALOG_CHECK_INTERVAL": "invalid"}):
        env = bundle.environment(origin | overrides)
        service.refresh_catalogs(environ=env)
        assert display(env).catalog is None and not requests

    env = bundle.environment(origin)
    service.refresh_catalogs(environ=env)
    assert set(requests) == {CATALOG, CATALOG + "/mechanical"}
    requests.clear()
    blob = triangle()
    blob_path = f"{CATALOG}/display-geometry/blobs/{hashlib.sha256(blob).hexdigest()}.glb"
    replies[blob_path] = (200, blob)
    replies[INDEX] = (200, json.dumps({
        "schema": "opensci.display_geometry.catalog", "schema_version": "2.0", "usage": "customer_cache",
        "mechanical_version": VERSION, "mechanical_sha256": MECHANICAL_SHA,
        "parts": [part("OS-SYNTHETIC-A", blob), part("OS-SYNTHETIC-B", blob[:-12] + struct.pack("<3I", 1, 2, 0))],
    }).encode())
    online = display(env)
    first, missing = [p.bodies[0].assets[0] for p in online.catalog.parts]
    assert requests == [INDEX]  # opening the index does not download every model
    assert online.read(first) == blob
    assert display(env).read(first) == blob
    assert requests == [INDEX, blob_path]

    marker = bundle.data / "oso" / "offline"
    marker.parent.mkdir(parents=True)
    marker.touch()
    offline = bundle.environment(origin | {"OPENSCI_CATALOG_CHECK_INTERVAL": "30"}, shell="desktop")
    requests.clear()
    service.refresh_catalogs(environ=offline)
    assert display(offline).read(first) == blob
    assert not requests

    # An explicit refresh can still reach a mirror. Withdrawal blocks new downloads while retaining delivered
    # customer-cache bytes, including after a restart and for stale handles from before the withdrawal (#141).
    replies[INDEX] = (410, b"")
    withdrawn = display(offline, explicit=True)
    upgraded = oso_launcher.Bundle(tmp_path / "next", data=bundle.data)
    for source in (withdrawn, online, display(upgraded.environment(origin))):
        assert source.read(first) == blob
        with pytest.raises(OSError):
            source.read(missing)
        meshes, facts = StaticDisplay(source, (VERSION, MECHANICAL_SHA)).select(first.opensci_sku)
        assert meshes and facts["display_sha256"] == first.sha256
    assert requests == [INDEX]
    assert Path(offline["OPENSCI_CATALOG_DIR"]) == bundle.data / "opensci" / "catalog"
