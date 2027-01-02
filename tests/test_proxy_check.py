"""The proxy check's own parts that need no browser and no bundle (tools/oso_proxy_check.py, issue #1 item 9): reading
a proxy's record, the verdict, the child-environment rule, the process tree, the proxied caller and the workflow step."""
from __future__ import annotations

import http.client
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import oso_proxy_check as pc  # noqa: E402
import oso_smoke  # noqa: E402


@pytest.mark.parametrize("line, host, port", [
    ("CONNECT 127.0.0.1:443", "127.0.0.1", 443),
    ("CONNECT [::1]:8443", "::1", 8443),
    ("CONNECT Example.COM:443", "example.com", 443),
    ("GET http://localhost:3000/path?token=secret", "localhost", 3000),
    ("POST https://api.example.com/v1/chat", "api.example.com", None),
    ("GET /only/a/path", None, None),
    ("GET http://[::ffff:127.0.0.1]:9/", "::ffff:127.0.0.1", 9),
])
def test_the_destination_of_a_recorded_request(line, host, port):
    assert pc.request_host(line) == (host, port)


@pytest.mark.parametrize("host, loopback", [
    ("127.0.0.1", True), ("127.8.9.10", True), ("::1", True), ("[::1]", True), ("::ffff:127.0.0.1", True),
    ("localhost", True), ("LOCALHOST.", True), ("viewer.localhost", True), ("0.0.0.0", True), ("::", True),
    ("10.0.0.5", False), ("192.168.1.2", False), ("gpu-node.lan", False), ("example.com", False),
    ("localhost.example.com", False), (None, False), ("", False),
])
def test_loopback_is_the_ipv4_and_ipv6_loopback_and_localhost(host, loopback):
    assert pc.is_loopback(host) is loopback


def test_the_record_is_sorted_by_destination_and_keeps_no_path_or_query():
    got = pc.classify(["CONNECT 127.0.0.1:41711", "GET http://localhost:3000/?token=abc", "CONNECT [::1]:443",
                       f"GET http://{pc.CONTROL_HOST}/", f"CONNECT {pc.CONTROL_HOST}:443",
                       "CONNECT fonts.example.com:443", "GET /x"])
    assert got == {"loopback": ["CONNECT 127.0.0.1:41711", "GET localhost:3000", "CONNECT [::1]:443"],
                   "control": [f"GET {pc.CONTROL_HOST}", f"CONNECT {pc.CONTROL_HOST}:443"],
                   "outside": ["CONNECT fonts.example.com:443"], "no_destination": ["GET"]}
    assert "token" not in json.dumps(got)
    assert [pc.host_of(e) for e in got["loopback"]] == ["127.0.0.1", "localhost", "::1"]


def empty() -> dict:
    return {"loopback": [], "control": [], "outside": [], "no_destination": []}


def test_a_clean_record_passes_and_the_browsers_own_requests_are_only_noted():
    browser = empty() | {"control": [f"GET {pc.CONTROL_HOST}"], "outside": ["CONNECT update.example.org:443"]}
    result = pc.verdict(browser, empty(), page_hosts={"127.0.0.1"})
    assert result["problems"] == [] and result["product_outside"] == []
    assert result["browser_own"] == ["CONNECT update.example.org:443"] and "update.example.org" in result["notes"][0]


def test_loopback_through_either_proxy_fails():
    browser = empty() | {"loopback": ["CONNECT 127.0.0.1:5000"]}
    process = empty() | {"loopback": ["POST 127.0.0.1:8080"]}
    problems = pc.verdict(browser, process, page_hosts=set())["problems"]
    assert any("browser proxy" in p and "127.0.0.1:5000" in p for p in problems)
    assert any("process proxy" in p and "127.0.0.1:8080" in p for p in problems)


def test_an_outside_request_of_the_product_fails_unless_the_docs_name_its_host():
    page = empty() | {"outside": ["CONNECT cdn.example.net:443"]}
    process = empty() | {"outside": ["CONNECT registry.example.org:443"]}
    problems = pc.verdict(page, process, page_hosts={"cdn.example.net"})["problems"]
    assert any("workbench or Viewer page" in p and "cdn.example.net" in p for p in problems)
    assert any("OS Optics process" in p and "registry.example.org" in p for p in problems)
    allowed = pc.verdict(page, process, page_hosts={"cdn.example.net"},
                         allowed=("cdn.example.net", "registry.example.org"))
    assert allowed["problems"] == [] and len(allowed["product_outside"]) == 2


def test_offline_mode_allows_no_outside_request_for_the_local_model_scenario():
    assert pc.ALLOWED_OUTSIDE == ()
    text = (REPO / "docs" / "install.md").read_text(encoding="utf-8")
    assert "tools/oso_proxy_check.py" in text and "Offline mode" in text and "oso/offline" in text
    assert "OPENSCI_CATALOG_CHECK_INTERVAL=0" in text and "sends nothing to the internet" not in text
    record = empty() | {"outside": ["CONNECT opensci.example:443"]}
    assert pc.verdict(empty(), record, page_hosts=set())["problems"]


def test_a_request_with_no_destination_fails():
    assert pc.verdict(empty() | {"no_destination": ["GET"]}, empty(), set())["problems"]


def child(no_proxy: str, proxy: str = "http://127.0.0.1:1") -> dict:
    return {"NO_PROXY": no_proxy, "no_proxy": no_proxy, "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy}


def test_a_child_keeps_the_inherited_entries_first_and_adds_loopback_and_the_lan_host():
    good = ",".join([*pc.INHERITED_BYPASS, "127.0.0.1", "localhost", pc.LAN_HOST])
    assert pc.bypass_problems(child(good), "http://127.0.0.1:1") == []
    problems = pc.bypass_problems(child("127.0.0.1,localhost," + ",".join(pc.INHERITED_BYPASS)), "http://127.0.0.1:1")
    assert any("inherited entries first" in p for p in problems) and any(pc.LAN_HOST in p for p in problems)
    lost = pc.bypass_problems(child(good, proxy=""), "http://127.0.0.1:1")
    assert any(p.startswith("HTTP_PROXY") for p in lost) and any(p.startswith("HTTPS_PROXY") for p in lost)


def fake_proc(root: Path, table: dict) -> Path:
    """A /proc with pid -> (ppid, comm, environ dict)."""
    for pid, (ppid, comm, env) in table.items():
        d = root / str(pid)
        d.mkdir(parents=True)
        (d / "stat").write_text(f"{pid} ({comm} with ) space) S {ppid} 1 1 0\n")
        (d / "comm").write_text(comm + "\n")
        (d / "environ").write_bytes(b"\0".join(f"{k}={v}".encode() for k, v in env.items()) + b"\0")
    (root / "self").mkdir()
    return root


def test_the_process_tree_is_read_from_proc(tmp_path):
    proc = fake_proc(tmp_path, {10: (1, "sh", {}), 11: (10, "python3", {"DSH_HOME": "/d"}),
                                12: (11, "node", {"DSH_HOME": "/d", "NO_PROXY": "a=b,c"}),
                                13: (12, "python3", {}), 20: (1, "other", {})})
    assert pc.descendants(10, proc) == [11, 12, 13]
    assert pc.process_env(12, proc) == ("node", {"DSH_HOME": "/d", "NO_PROXY": "a=b,c"})
    assert pc.process_env(99, proc) is None


def test_the_proxied_caller_sets_every_proxy_variable_and_an_inherited_bypass_list(tmp_path):
    root = tmp_path / "bundle"
    root.mkdir()
    (root / "build-info.json").write_text("{}", encoding="utf-8")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = pc.ProxiedApp(root, scratch, "http://127.0.0.1:3128").base_env()
    assert {env[name] for name in pc.PROXY_VARIABLES} == {"http://127.0.0.1:3128"}
    assert env["NO_PROXY"] == ",".join(pc.INHERITED_BYPASS)


def test_the_recording_proxy_logs_what_a_client_sends_it():
    proxy = oso_smoke.RecordingProxy()
    try:
        port = int(proxy.url.rsplit(":", 1)[1])
        for method, target in (("GET", f"http://{pc.CONTROL_HOST}/x?token=1"), ("CONNECT", "127.0.0.1:9")):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(method, target)
            assert conn.getresponse().status == 502
            conn.close()
        got = pc.classify(list(proxy.requests))
    finally:
        proxy.close()
    assert got["control"] == [f"GET {pc.CONTROL_HOST}"] and got["loopback"] == ["CONNECT 127.0.0.1:9"]


def test_the_record_is_written_as_the_proxy_checks(tmp_path):
    record = pc.ProxyRecord(tmp_path, False)
    record.meta = {"bundle": "OSO-x", "build": {"version": "1", "target": "linux-x64"}, "browser": "Chromium"}
    record.run("proxy-log", "t", "e", body=lambda s: s.check(False, "loopback traffic went through it"))
    record.write()
    doc = json.loads((tmp_path / "proxy-check.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "os-optics-agent.proxy-check" and doc["summary"]["FAIL"] == 1
    assert "loopback traffic" in (tmp_path / "proxy-check.md").read_text(encoding="utf-8")
    assert not (tmp_path / "gui-check.json").exists()


def test_the_browser_proxy_is_chromiums_own_setting_never_playwrights_option():
    """Playwright's ``proxy`` launch option adds ``<-loopback>`` to Chromium's bypass list (it proxies loopback), so it
    would make every browser fail; the check passes --proxy-server itself, as a system or browser setting does."""
    source = (REPO / "tools" / "oso_proxy_check.py").read_text(encoding="utf-8")
    launches = re.findall(r"chromium\.launch\((.*?)\)\n", source, re.S)
    assert len(launches) == 2 and all("proxy=" not in call for call in launches)
    assert all("--proxy-server=" in call for call in launches)
    # only the recorder's own control proxies loopback; the browser under test has no bypass list of the check's
    assert ["<-loopback>" in call for call in launches] == [False, True]


def test_the_gui_job_runs_the_proxy_check_and_uploads_its_record():
    text = (REPO / ".github" / "workflows" / "distribution.yml").read_text(encoding="utf-8")
    job = text.split("\n  gui:\n", 1)[1].split("\n  coexistence:\n", 1)[0]
    assert "python tools/oso_proxy_check.py --archive" in job
    assert "name: proxy-${{ matrix.target }}" in job and "path: proxy-evidence" in job
    step = job.split("- name: Proxy check", 1)[1].split("\n      - ", 1)[0]
    assert "!cancelled()" in step and "timeout-minutes:" in step
    draft = text.split("\n  draft-release:\n", 1)[1]
    assert "gui" not in re.search(r"needs: \[([^\]]*)\]", draft).group(1)
