"""THROWAWAY: the helpers of the desktop user stories (drive.py)."""
from __future__ import annotations
import ctypes, json, os, re, shutil, subprocess, sys, threading, time, traceback
from pathlib import Path
import psutil, websocket, urllib.request

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
LINUX = not WIN and not MAC
APP = "OS Optics"
SCALE = 2.0 if WIN or MAC else 1.0

def until(fn, what, timeout=60, interval=0.3):
    end = time.monotonic() + timeout * SCALE
    last = None
    while time.monotonic() < end:
        try:
            last = fn()
            if last: return last
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(interval)
    raise TimeoutError(f"{what} not within {timeout * SCALE:.0f} s: {str(last)[:400]}")

def screen(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if MAC:
            subprocess.run(["screencapture", "-x", str(path)], timeout=20, check=False)
            return
        from PIL import ImageGrab
        ImageGrab.grab(**({} if WIN else {"xdisplay": os.environ.get("DISPLAY")})).save(path)
    except Exception as exc:  # noqa: BLE001
        print("  screen failed", path.name, exc)

class Inspector:
    """The Node inspector of the Electron main process."""
    def __init__(self, port):
        def rows():
            return json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3))
        url = until(rows, "main inspector", 40)[0]["webSocketDebuggerUrl"]
        self.ws = websocket.create_connection(url, timeout=60, suppress_origin=True)
        self.n = 0
        self.lock = threading.Lock()
    def ev(self, expression, timeout=60):
        with self.lock:
            self.n += 1
            self.ws.settimeout(timeout)
            self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {
                "expression": expression, "awaitPromise": True, "returnByValue": True, "includeCommandLineAPI": True}}))
            while True:
                m = json.loads(self.ws.recv())
                if m.get("id") == self.n: break
        r = m.get("result", {})
        if "exceptionDetails" in r: raise RuntimeError(json.dumps(r["exceptionDetails"])[:900])
        return r.get("result", {}).get("value")
    def e(self, body, timeout=60):
        """body: statements with electron's parts in scope; return a value"""
        return self.ev("(async () => { const {app, BrowserWindow, dialog, shell, Menu, clipboard, nativeImage, screen, session, powerMonitor} "
                       "= require('electron'); const main = () => BrowserWindow.getAllWindows().find(w => w.webContents.getURL().startsWith('dsh-app://app/')) "
                       "?? BrowserWindow.getAllWindows()[0]; " + body + " })()", timeout)
    def close(self):
        try: self.ws.close()
        except Exception: pass

class Desk:
    def __init__(self, exe: Path, out: Path, pw, home: Path | None = None):
        self.exe, self.out, self.pw = exe, out, pw
        self.home = home
        self.env = dict(os.environ)
        for k in list(self.env):
            if k.upper().startswith(("OSO_", "DSH_", "GITHUB_", "ACTIONS_", "LD_LIBRARY", "PYTHON")): self.env.pop(k)
        if home:  # Linux: another user's home
            for sub in ("tmp", "run"): (home / sub).mkdir(parents=True, exist_ok=True)
            (home / "run").chmod(0o700)
            self.env |= {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
                         "XDG_CACHE_HOME": str(home / ".cache"), "TMPDIR": str(home / "tmp"), "XDG_RUNTIME_DIR": str(home / "run")}
        h = home or Path.home()
        self.data = (Path(os.environ["LOCALAPPDATA"]) / APP if WIN else h / "Library/Application Support" / APP if MAC else h / ".local/share/os-optics")
        self.user_data = (Path(os.environ["APPDATA"]) / APP if WIN else h / "Library/Application Support" / APP if MAC else h / ".config" / APP)
        self.port = 9400
        self.child = self.insp = self.browser = None
        self.log = []
        self.starts = 0
        self.shot_n = 0

    # ---------------------------------------------------------------- run
    def argv(self, *args):
        return [str(self.exe), *(["--no-sandbox"] if LINUX else []), *map(str, args)]
    def spawn(self, *args, debug=True, env=None):
        self.port += 2
        self.starts += 1
        self.timing = self.out / f"timing-{self.starts}.jsonl"
        extra = [f"--remote-debugging-port={self.port}", f"--inspect={self.port + 1}", "--enable-unsafe-swiftshader"] if debug else []
        self.t0 = time.monotonic()
        self.child = subprocess.Popen(self.argv(*extra, *args), env=self.env | {"OSO_DESKTOP_TIMING_FILE": str(self.timing)} | (env or {}),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(self.home or Path.home()))
        c = self.child
        n = self.starts
        def pump():
            with open(self.out / f"app-{n}.log", "wb") as f:
                for line in c.stdout:
                    f.write(re.sub(rb"((?:token|secret|key)=)[^\s&\"']+", rb"\1<redacted>", line)); f.flush()
        threading.Thread(target=pump, daemon=True).start()
        return self
    def since(self): return round(time.monotonic() - self.t0, 2)
    def attach(self, timeout=60):
        self.insp = Inspector(self.port + 1)
        self.browser = until(lambda: self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.port}"), "renderer endpoint", timeout, 1)
        return self
    def detach(self):
        if self.insp: self.insp.close(); self.insp = None
        if self.browser:
            try: self.browser.close()
            except Exception: pass
            self.browser = None
    def pages(self): return [p for c in self.browser.contexts for p in c.pages]
    def page(self, part="dsh-app://app/"):
        for p in self.pages():  # the sync API learns of navigations only while it runs
            try: p.wait_for_timeout(30)
            except Exception: pass
        return next((p for p in self.pages() if part in p.url), None)
    def milestones(self):
        try: return {json.loads(l)["event"]: json.loads(l)["ms"] for l in self.timing.read_text().splitlines()}
        except OSError: return {}
    def windows(self):
        return self.insp.e("return BrowserWindow.getAllWindows().map(w => ({t: w.getTitle(), url: w.webContents.getURL().slice(0, 60), vis: w.isVisible(), min: w.isMinimized(), focus: w.isFocused(), b: w.getBounds()}))")
    def shot(self, name, page=None, desktop=False):
        self.shot_n += 1
        path = self.out / f"{self.shot_n:02d}-{name}.png"
        if desktop: screen(path); return path.name
        page = page or self.page()
        s = page.context.new_cdp_session(page)
        try:
            import base64
            path.write_bytes(base64.b64decode(s.send("Page.captureScreenshot", {"format": "png"})["data"]))
        finally:
            s.detach()
        return path.name
    def usable(self, timeout=150, viewer=True):
        """the workbench is there, bound to a session, and the Viewer authenticated"""
        page = until(lambda: self.page(), "the app page", timeout)
        def ok():
            w = page.locator("[data-os-optics-workbench]")
            if not (w.count() and w.first.get_attribute("data-session-id")): return False
            if not viewer: return True
            v = page.locator("[data-os-optics-viewer-state]")
            return v.count() and v.first.get_attribute("data-os-optics-viewer-authenticated") == "true"
        until(ok, "workbench bound" + (" and Viewer authenticated" if viewer else ""), timeout)
        return page
    def viewer(self, page=None):
        page = page or self.page()
        v = page.locator("[data-os-optics-viewer-state]")
        return (v.first.get_attribute("data-os-optics-viewer-state"), v.first.get_attribute("data-os-optics-viewer-authenticated")) if v.count() else None

    # ---------------------------------------------------------------- processes
    def procs(self):
        rows = []
        roots = [str(self.exe.parent).lower(), str(self.data).lower()]
        if MAC: roots = [str(self.exe.parents[2]).lower(), str(self.data).lower()]
        for p in psutil.process_iter(["pid", "ppid", "exe", "cmdline", "name"]):
            i = p.info
            text = " ".join([i["exe"] or "", *(i["cmdline"] or [])]).lower()
            if p.pid == os.getpid() or not any(r in text for r in roots): continue
            if "stories" in text or "setup.exe" in text: continue
            rows.append((p, role(i)))
        return rows
    def roles(self):
        out = {}
        for _p, r in self.procs(): out[r] = out.get(r, 0) + 1
        return out
    def of(self, r): return [p for p, x in self.procs() if x == r]
    def gone(self, timeout=30):
        """seconds until no process of the app is left, or what is left"""
        t = time.monotonic()
        while time.monotonic() - t < timeout:
            left = self.procs()
            if not left: return {"gone_after_s": round(time.monotonic() - t, 1)}
            time.sleep(0.25)
        return {"left_after_s": timeout, "left": [(r, p.pid) for p, r in self.procs()]}
    def sweep(self):
        for p, _r in self.procs():
            try: p.kill()
            except psutil.Error: pass
    def quit(self, wait=60):
        """app.quit() as the menu does; how long until the main process and all others are gone"""
        t = time.monotonic()
        try: self.insp.e("setTimeout(() => app.quit(), 50); return 1")
        except Exception as exc: print("  quit", exc)
        self.detach()
        code = None
        try: code = self.child.wait(wait)
        except subprocess.TimeoutExpired: pass
        main = round(time.monotonic() - t, 1)
        return {"exit": code, "main_gone_s": main if code is not None else None, **self.gone()}

def role(i):
    t = " ".join(i["cmdline"] or [i["exe"] or ""])
    if "--desktop-supervisor" in t: return "launcher"
    if "os_optics_kit" in t or "os-optics-kit" in t: return "viewer" if re.search(r"\bview|serve|live", t) else "kit"
    if "dsh-desktop-host" in t: return "host"
    m = re.search(r"--type=([\w-]+)", t)
    if m: return m.group(1)
    if re.search(r"python", (i["exe"] or "") + t, re.I): return "python"
    n = os.path.basename(i["exe"] or "").lower()
    if n.startswith("os-optics") or n.startswith("os optics"): return "main" if "--inspect" in t or len(i["cmdline"] or []) <= 2 else "app"
    return n or "?"

if WIN:
    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowTextW.argtypes = user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.IsWindowVisible.argtypes = user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    ENUM = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def hwnds(pid=None, visible=None):
        rows = []
        def cb(h, _):
            p = ctypes.c_ulong(); user32.GetWindowThreadProcessId(h, ctypes.byref(p))
            if pid is None or p.value == pid:
                v = bool(user32.IsWindowVisible(h))
                if visible is None or v == visible:
                    t, c = ctypes.create_unicode_buffer(300), ctypes.create_unicode_buffer(100)
                    user32.GetWindowTextW(h, t, 300); user32.GetClassNameW(h, c, 100)
                    rows.append({"h": h, "title": t.value, "cls": c.value, "vis": v, "pid": p.value})
            return True
        user32.EnumWindows(ENUM(cb), None)
        return rows
    def key(vk, *mods):
        for m in mods: user32.keybd_event(m, 0, 0, 0)
        user32.keybd_event(vk, 0, 0, 0); time.sleep(0.05); user32.keybd_event(vk, 0, 2, 0)
        for m in mods: user32.keybd_event(m, 0, 2, 0)
