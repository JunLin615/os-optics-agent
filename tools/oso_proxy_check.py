"""Packaged host behind a proxy (issue #1, clean-VM item 9): the real bundle, its workbench and its Viewer in Chromium
while every proxy setting points at recording proxies.

    python tools/oso_proxy_check.py (--archive OSO-...tar.gz|zip | --bundle DIR) --out DIR [--work DIR] [--headed]

Needs what tools/oso_gui_check.py needs (Playwright for Python and its Chromium); it reuses that check's app, page and
record helpers and runs on its own unpacked copy of the bundle, with the scripted loopback model of
tools/oso_mock_model.py. Two recording proxies (tools/oso_smoke.py RecordingProxy: each request is logged and refused
with 502) stand for the user's proxy:

  process proxy  HTTP_PROXY, HTTPS_PROXY, http_proxy, https_proxy, ALL_PROXY and all_proxy of the launcher's caller,
                 with a pre-existing bypass list (NO_PROXY=corp.example,.intra.example) and a LAN model host in
                 data/oso/lan-model-hosts.txt: what the launcher, the runtime Host, the Viewer and the tools inherit
  browser proxy  Chromium's own proxy setting (--proxy-server, as a system or browser proxy setting gives it), with no
                 bypass list of the check's: a browser's implicit loopback bypass is what is under test. The check
                 never uses Playwright's ``proxy`` launch option, which adds ``<-loopback>`` (proxy loopback too) to
                 the bypass list

Steps, each PASS, FAIL or SKIP with what was expected and what was observed:

  launch        unpack, preseed the mock model, deliver a Kit case, start the launcher (--no-browser) with the process
                proxy; the Viewer runs and the workbench is on 127.0.0.1
  environment   (Linux: /proc) every running child process of the launcher has the merged bypass list (the inherited
                entries first, then 127.0.0.1, localhost and the LAN model host) and still the caller's proxy for
                other destinations; elsewhere SKIP (the smoke's ``environment`` check covers --print-env there)
  browser-proxy the browser really uses the browser proxy: a navigation to an outside name (the check's own control,
                oso-proxy-control.invalid) reaches it; and the recorder sees loopback traffic when a browser is told
                to proxy loopback (a second Chromium with ``--proxy-bypass-list=<-loopback>`` opening the Viewer URL),
                so an empty loopback record below means the traffic went direct
  workbench     the launcher's URL in that browser: the workbench binds a Session, shows one composer, frames the
                launcher's Viewer (connected and authenticated: probe, iframe and bridge challenge), and one brief
                through the composer reaches the mock model on 127.0.0.1 and its final answer is shown
  proxy-log     the verdict over both records: no request for 127.0.0.0/8, localhost or ::1 reached either proxy (the
                workbench host, the Viewer probes and iframe, the Host's model call); the browser made requests to
                the workbench and the Viewer (so there was traffic to route); outside requests: the product's (any
                page of the workbench or the Viewer, or any OS Optics process) are allowed only where the docs name
                them (ALLOWED_OUTSIDE: none in offline mode with a model on this computer, docs/install.md);
                Chromium's own background requests (no page made them) are listed, not failed

Writes <out>/proxy-check.json and <out>/proxy-check.md and the screenshots; no secret (the sign-in link is never
logged: request URLs are kept as their scheme, host and port only). Exit status 0 when no step failed.
"""
from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oso_gui_check as gui  # noqa: E402
import oso_mock_model  # noqa: E402
import oso_smoke  # noqa: E402

#: The bypass entries the caller already has; they must stay first in every child's list.
INHERITED_BYPASS = ("corp.example", ".intra.example")
#: A configured LAN model host (data/oso/lan-model-hosts.txt): it must reach every child's bypass list.
LAN_HOST = "gpu-node.lan"
#: The check's own outside request (the browser-proxy control); never the product's.
CONTROL_HOST = "oso-proxy-control.invalid"
#: Outside hosts the docs allow the product to reach through the proxy in this setup (offline mode, local model, no web
#: tool, no plugin install): none. docs/install.md "Proxies and LAN models" says what goes through a proxy.
ALLOWED_OUTSIDE: tuple[str, ...] = ()
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy")
BRIEF_TAG = "proxied"


# ------------------------------------------------------------------------------------------------- the proxy record

def request_host(line: str) -> tuple[str | None, int | None]:
    """The destination of one recorded proxy request ("METHOD target"): CONNECT host:port, or an absolute URL. A
    request in origin form (``GET /path``: not a proxy request) has no destination of its own: (None, None)."""
    method, _, target = line.partition(" ")
    target = target.strip()
    if method.upper() == "CONNECT":
        host, sep, port = target.rpartition(":")
        if not sep:
            return target.strip("[]").lower() or None, None
        return host.strip("[]").lower() or None, int(port) if port.isdigit() else None
    if "://" not in target:
        return None, None
    try:
        parts = urlsplit(target)
        return (parts.hostname or "").lower() or None, parts.port
    except ValueError:
        return None, None


def is_loopback(host: str | None) -> bool:
    """127.0.0.0/8, ::1 (also IPv4-mapped), localhost and *.localhost; 0.0.0.0 and :: (this computer) too."""
    if not host:
        return False
    host = host.strip("[]").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_unspecified


def classify(lines: list[str], controls: tuple[str, ...] = (CONTROL_HOST,)) -> dict:
    """The recorded requests of one proxy, by destination: loopback, the check's own controls, outside, and requests
    with no destination (origin form). Each entry keeps only its method and host:port, never a path or query."""
    out: dict = {"loopback": [], "control": [], "outside": [], "no_destination": []}
    for line in lines:
        host, port = request_host(line)
        shown_host = f"[{host}]" if host and ":" in host else host
        shown = f"{line.partition(' ')[0]} {shown_host}{':' + str(port) if port else ''}" if host else \
            line.partition(" ")[0]
        if host is None:
            out["no_destination"].append(shown)
        elif is_loopback(host):
            out["loopback"].append(shown)
        elif host in controls:
            out["control"].append(shown)
        else:
            out["outside"].append(shown)
    return out


def host_of(entry: str) -> str:
    """The host of a classified entry ("METHOD host[:port]")."""
    target = entry.partition(" ")[2]
    if target.startswith("["):
        return target[1:].split("]", 1)[0]
    return target.split(":", 1)[0]


def verdict(browser: dict, process: dict, page_hosts: set[str], allowed: tuple[str, ...] = ALLOWED_OUTSIDE) -> dict:
    """Problems and notes over both proxies' classified records. ``page_hosts``: the hosts any page of the browser
    requested (so an outside request a page made is the product's; one no page made is Chromium's own)."""
    problems, notes = [], []
    for name, rec in (("browser", browser), ("process", process)):
        if rec["loopback"]:
            problems.append(f"loopback traffic went through the {name} proxy: {sorted(set(rec['loopback']))[:10]}")
        if rec["no_destination"]:
            problems.append(f"the {name} proxy got requests with no destination (not proxy requests): "
                            f"{rec['no_destination'][:5]}")
    for entry in process["outside"]:
        if host_of(entry) not in allowed:
            problems.append(f"an OS Optics process sent an outside request the docs do not name: {entry}")
    product = [e for e in browser["outside"] if host_of(e) in page_hosts]
    own = [e for e in browser["outside"] if host_of(e) not in page_hosts]
    for entry in product:
        if host_of(entry) not in allowed:
            problems.append(f"a workbench or Viewer page sent an outside request the docs do not name: {entry}")
    if own:
        notes.append(f"Chromium's own background requests (no page made them), not the product's: "
                     f"{sorted(set(own))[:10]}")
    return {"problems": problems, "notes": notes, "product_outside": product + process["outside"],
            "browser_own": own}


# ------------------------------------------------------------------------------------------------- child processes

def bypass_problems(env: dict, proxy_url: str) -> list[str]:
    """What one child's environment gets wrong: the merged bypass list (inherited entries first, then loopback and
    the LAN model host) and the caller's proxy kept for other destinations."""
    problems = []
    entries = [e for e in re.split(r"[,\s]+", env.get("NO_PROXY", "")) if e]
    if entries[:len(INHERITED_BYPASS)] != list(INHERITED_BYPASS):
        problems.append(f"NO_PROXY does not keep the inherited entries first: {env.get('NO_PROXY')!r}")
    for host in ("127.0.0.1", "localhost", LAN_HOST):
        if host not in entries:
            problems.append(f"NO_PROXY lacks {host}: {env.get('NO_PROXY')!r}")
    if sys.platform != "win32" and env.get("no_proxy") != env.get("NO_PROXY"):
        problems.append("no_proxy differs from NO_PROXY")
    for name in ("HTTP_PROXY", "HTTPS_PROXY"):
        if env.get(name) != proxy_url:
            problems.append(f"{name} is {env.get(name)!r}, not the caller's proxy")
    return problems


def descendants(root_pid: int, proc: Path = Path("/proc")) -> list[int]:
    """The pids below ``root_pid`` (Linux /proc), not ``root_pid`` itself."""
    children: dict[int, list[int]] = {}
    for stat in proc.glob("[0-9]*/stat"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            fields = stat.read_text().rsplit(")", 1)[1].split()
            children.setdefault(int(fields[1]), []).append(int(stat.parent.name))
    found, todo = [], list(children.get(root_pid, []))
    while todo:
        pid = todo.pop()
        found.append(pid)
        todo += children.get(pid, [])
    return sorted(found)


def process_env(pid: int, proc: Path = Path("/proc")) -> tuple[str, dict] | None:
    """(command name, initial environment) of one process, or None when it is gone or unreadable."""
    try:
        name = (proc / str(pid) / "comm").read_text().strip()
        raw = (proc / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    env = {}
    for item in raw.split(b"\0"):
        key, sep, value = item.partition(b"=")
        if sep:
            env[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return name, env


# ------------------------------------------------------------------------------------------------- the check

class ProxiedApp(gui.App):
    """The GUI check's app, started and run from a caller whose proxy settings are the process proxy's."""

    def __init__(self, root: Path, scratch: Path, proxy_url: str) -> None:
        super().__init__(root, scratch)
        self.proxy_url = proxy_url

    def base_env(self) -> dict:
        env = super().base_env()
        # This would allow automatic access if the launcher's offline preference were ignored.
        env["OPENSCI_CATALOG_CHECK_INTERVAL"] = "60"
        env.update({name: self.proxy_url for name in PROXY_VARIABLES})
        env["NO_PROXY"] = ",".join(INHERITED_BYPASS)
        if not gui.WINDOWS:
            env["no_proxy"] = env["NO_PROXY"]
        return env


class ProxyRecord(gui.Record):
    """The GUI check's step record, written as proxy-check.json and proxy-check.md."""

    def write(self) -> None:
        doc = {"schema": "os-optics-agent.proxy-check", "schema_version": 1, **self.meta, "steps": self.steps,
               "summary": {k: sum(1 for s in self.steps if s["status"] == k) for k in ("PASS", "FAIL", "SKIP")}}
        text = gui.redact(json.dumps(doc, indent=1, ensure_ascii=False))
        (self.out / "proxy-check.json").write_text(text + "\n", encoding="utf-8")
        build = self.meta.get("build", {})
        lines = [f"# Proxy check (issue #1 item 9): {self.meta.get('bundle')}", "",
                 f"- Build: {build.get('version')}, target {build.get('target')}",
                 f"- Browser: {self.meta.get('browser')}", f"- Result: {doc['summary']}", "",
                 "| Step | Status | Expected | Observed |", "| --- | --- | --- | --- |"]
        for s in self.steps:
            observed = "; ".join(f"{k}: {gui._short(v)}" for k, v in s["observed"].items() if k != "traceback")
            lines.append(f"| {s['id']}: {s['title']} | {s['status']} | {gui._cell(s['expected'])} | "
                         f"{gui._cell(observed)} |")
        (self.out / "proxy-check.md").write_text(gui.redact("\n".join(lines)) + "\n", encoding="utf-8")


def origin_of(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else None


def run_steps(record: ProxyRecord, app: ProxiedApp, mock, pw, args, proxies: dict, state: dict) -> None:
    angle = os.environ.get("OSO_GUI_ANGLE") or "swiftshader"
    headless = not args.headed

    def _launch(s):
        (app.data / "oso").mkdir(parents=True, exist_ok=True)
        (app.data / "oso" / "offline").touch()
        (app.data / "oso" / "lan-model-hosts.txt").write_text(f"{LAN_HOST}\n", encoding="utf-8")
        env = app.tool_env()
        s.check(env.get("OS_OPTICS_OFFLINE_MODE") == "offline" and env.get("OSO_LAN_ONLY") == "1"
                and env.get("OPENSCI_CATALOG_CHECK_INTERVAL") == "0", "offline preference ignored by --print-env")
        app.workspace.mkdir(parents=True)
        gui.prepare_case(app, args.case, s)
        s.observe("profile", app.preseed_model(mock.base_url))
        ready = state["ready"] = app.start()
        s.check(ready.get("lan_only") is True, "offline preference ignored at launch")
        viewer = ready.get("viewer") or {}
        s.observe("launcher", {k: ready.get(k) for k in ("version", "origin")}
                  | {"viewer": {k: viewer.get(k) for k in ("url", "disabled")}})
        s.check(not viewer.get("disabled"), f"the launcher started without the Viewer: {viewer}")
        s.check(str(ready.get("origin", "")).startswith("http://127.0.0.1:"), f"origin {ready.get('origin')}")
        s.check(str(viewer.get("url", "")).startswith("http://127.0.0.1:"), f"Viewer url {viewer.get('url')}")
    record.run("launch", "Start the packaged app from a caller with HTTP(S)_PROXY and ALL_PROXY set",
               "the launcher, started with every proxy variable pointing at the process proxy and NO_PROXY="
               f"{','.join(INHERITED_BYPASS)}, runs the Viewer and the workbench on 127.0.0.1", body=_launch)

    def _environment(s):
        seen = {}
        for pid in descendants(app.proc.pid):
            got = process_env(pid)
            if got is None or not any(k in got[1] for k in ("OSO_ROOT", "DSH_HOME")):
                continue  # gone, or not one of the launcher's own children (no OS Optics environment)
            name, env = got
            seen[f"{name}[{pid}]"] = bypass_problems(env, proxies["process"].url)
            if env.get("OPENSCI_CATALOG_CHECK_INTERVAL") != "0":
                seen[f"{name}[{pid}]"].append("automatic catalog access not disabled")
        s.observe("processes", {k: v or "ok" for k, v in seen.items()})
        s.check(len(seen) >= 2, f"fewer OS Optics child processes than the Host and the Viewer: {list(seen)}")
        for name, problems in seen.items():
            for problem in problems:
                s.check(False, f"{name}: {problem}")
    title = "The running Host, Viewer and tools have the merged bypass list"
    expected = ("every running child of the launcher: NO_PROXY keeps the inherited entries first and adds 127.0.0.1, "
                f"localhost and {LAN_HOST}; HTTP(S)_PROXY still the caller's (Linux, /proc)")
    if sys.platform.startswith("linux"):
        record.run("environment", title, expected, requires=("launch",), body=_environment)
    else:
        record.steps.append({"id": "environment", "title": title, "expected": expected, "screenshots": [],
                             "status": "SKIP", "observed": {"skipped": "running processes are read from /proc "
                             "(Linux); the smoke's environment check covers the launcher's --print-env here"}})

    browser = state["browser"] = pw.chromium.launch(
        headless=headless, args=gui.browser_args(angle) + [f"--proxy-server={proxies['browser'].url}"],
        env={**os.environ, **{name: proxies["browser"].url for name in PROXY_VARIABLES}})
    record.meta["browser"] = f"Chromium {browser.version} (Playwright, headless={headless}), " \
                             f"--proxy-server=<browser proxy>, no bypass list"

    def _browser_proxy(s):
        page = gui.new_context(browser, record).new_page()
        for url in (f"http://{CONTROL_HOST}/", f"https://{CONTROL_HOST}/"):
            with contextlib.suppress(Exception):
                page.goto(url, timeout=15_000)
        page.context.close()
        got = classify(list(proxies["browser"].requests))
        s.observe("control", got["control"])
        s.check(bool(got["control"]), f"the browser sent nothing for {CONTROL_HOST} to its proxy: it does not use it")
        viewer_url = ((state.get("ready") or {}).get("viewer") or {}).get("url")
        if not viewer_url:
            s.check(False, "no Viewer url to open through a proxy that also takes loopback")
            return
        other = pw.chromium.launch(headless=headless, args=gui.browser_args(angle) + [
            f"--proxy-server={proxies['control'].url}", "--proxy-bypass-list=<-loopback>"])
        try:
            p = other.new_page()
            with contextlib.suppress(Exception):
                p.goto(viewer_url, timeout=15_000)
        finally:
            other.close()
        seen = classify(list(proxies["control"].requests))["loopback"]
        s.observe("loopback_when_proxied", seen)
        s.check(bool(seen), "a browser told to proxy loopback (<-loopback>) sent the Viewer URL past the recorder: "
                            "an empty loopback record would prove nothing")
    record.run("browser-proxy", "The browser uses its proxy, and the recorder would see loopback traffic",
               f"a navigation to {CONTROL_HOST} reaches the browser proxy; a second browser with "
               "--proxy-bypass-list=<-loopback> sends the Viewer URL to its proxy", requires=("launch",),
               body=_browser_proxy)

    def _workbench(s):
        ctx = gui.new_context(browser, record)
        requests = state["page_requests"] = []
        ctx.on("request", lambda r: requests.append(origin_of(r.url)))
        page = s.page = ctx.new_page()
        gui.set_pump(page)
        ready = state["ready"]
        wb = gui.Workbench(page, ready["origin"])
        page.goto(ready["url"])
        wb.wait_ready()
        vs = wb.viewer_state()
        s.observe("viewer", vs)
        s.check(vs.get("url") == (ready.get("viewer") or {}).get("url"),
                f"the workbench frames {vs.get('url')}, the launcher started {(ready.get('viewer') or {}).get('url')}")
        live = gui.wait_until(lambda: wb.viewer_frame().evaluate("() => location.origin"), "the Viewer document", 30)
        s.observe("viewer_document_origin", live)
        before = len(mock.requests(tag=BRIEF_TAG))
        wb.submit(f"Design a 2x beam expander for a 780 nm beam. [os-optics-mock-tag:{BRIEF_TAG}]")
        gui.wait_until(lambda: len(mock.requests(tag=BRIEF_TAG)) > before, "the model to receive the brief", 300)
        gui.wait_until(lambda: f"[task {BRIEF_TAG}]" in wb.chat_text(), "the final answer in the conversation", 120)
        s.observe("run_status", gui.wait_until(lambda: wb.run_status() == "finished" and wb.run_status(),
                                               "run status finished", 30))
        s.shot("proxied-workbench", page)
        gui._pause(2)  # the page's last requests (the Viewer's follow-ups) are made before the records are read
    record.run("workbench", "The workbench, its Viewer and one brief behind the proxies",
               "the workbench binds a Session with one composer and frames the launcher's Viewer, connected and "
               "authenticated; one brief reaches the mock model on 127.0.0.1 and its final answer shows",
               requires=("launch",), body=_workbench)

    def _proxy_log(s):
        b, p = classify(list(proxies["browser"].requests)), classify(list(proxies["process"].requests))
        origins = [o for o in state.get("page_requests", []) if o]
        hosts = {urlsplit(o).hostname for o in origins}
        ready = state["ready"]
        workbench = origin_of(ready["origin"])
        viewer = origin_of((ready.get("viewer") or {}).get("url") or "")
        counts = {"workbench": origins.count(workbench), "viewer": origins.count(viewer)}
        s.observe("browser_requests", counts)
        s.observe("browser_proxy", {k: sorted(set(v))[:20] for k, v in b.items()})
        s.observe("process_proxy", {k: sorted(set(v))[:20] for k, v in p.items()})
        s.check(counts["workbench"] > 0 and counts["viewer"] > 0,
                f"the browser made no request to the workbench or the Viewer: {counts}")
        result = verdict(b, p, hosts)
        s.observe("product_outside_requests", result["product_outside"])
        if result["notes"]:
            s.observe("notes", result["notes"])
        for problem in result["problems"]:
            s.check(False, problem)
    record.run("proxy-log", "Nothing for loopback went through a proxy; outside requests only as documented",
               "neither proxy got a request for 127.0.0.0/8, localhost or ::1 (the workbench host, the Viewer probes "
               "and iframe, the Host's model call), while the browser did reach the workbench and the Viewer; the "
               "product sent no outside request the docs do not name", requires=("workbench",), body=_proxy_log)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_proxy_check", description=__doc__.split("\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--bundle", type=Path, help="a built bundle folder (copied first)")
    parser.add_argument("--out", type=Path, required=True, help="the record and screenshots")
    parser.add_argument("--work", type=Path, help="where to unpack (default: a new temporary folder); on Linux and "
                        "macOS its parents must be private to this user (the Viewer's endpoint rule)")
    parser.add_argument("--case", default="beam-expander", help="the Kit case to deliver (default: beam-expander)")
    parser.add_argument("--headed", action="store_true", help="show the browser (local debugging)")
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - only this check needs it

    args.out.mkdir(parents=True, exist_ok=True)
    record = ProxyRecord(args.out, False)
    work = Path(tempfile.mkdtemp(prefix="oso-proxy-", dir=args.work))
    if args.archive:
        root = oso_smoke.unpack(args.archive.resolve(), work)
    else:
        root = work / oso_smoke.RELOCATED_NAME / args.bundle.name
        shutil.copytree(args.bundle, root, symlinks=True)
    scratch = work / "scratch"
    scratch.mkdir()
    proxies = {name: oso_smoke.RecordingProxy() for name in ("process", "browser", "control")}
    app = ProxiedApp(root, scratch, proxies["process"].url)
    record.meta = gui.build_meta(app, args.archive)
    mock = oso_mock_model.MockModel(log_file=args.out / "mock-requests.jsonl")
    print(f"[proxy] bundle at {root}; mock model at {mock.base_url}; process proxy {proxies['process'].url}, "
          f"browser proxy {proxies['browser'].url}", flush=True)
    state: dict = {}
    try:
        with sync_playwright() as pw:
            try:
                run_steps(record, app, mock, pw, args, proxies, state)
            finally:
                with contextlib.suppress(Exception):
                    state["browser"].close()
    finally:
        with contextlib.suppress(Exception):
            record.meta["stop"] = app.stop()
        mock.close()
        for proxy in proxies.values():
            proxy.close()
        record.meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        record.write()
    for step in record.steps:  # the evidence in the job log too (redacted, no sign-in link, no paths of requests)
        observed = {k: v for k, v in step["observed"].items() if k not in ("traceback", "diagnosis")}
        print(f"[proxy] {step['status']:4} {step['id']}: "
              f"{gui.redact(json.dumps(observed, ensure_ascii=False))[:3000]}", flush=True)
    failed = [s["id"] for s in record.steps if s["status"] == "FAIL"]
    print(f"[proxy] {'FAILED: ' + ', '.join(failed) if failed else 'no step failed'}; record in {args.out}",
          flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
