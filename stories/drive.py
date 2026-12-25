"""THROWAWAY: a user's day with the packaged desktop app, on this computer.

    python stories/drive.py --app DIR --out DIR [--old SETUP] [--only a,b]
"""
from __future__ import annotations
import argparse, base64, json, os, re, shutil, subprocess, sys, time, traceback
from pathlib import Path
import psutil
sys.path.insert(0, str(Path(__file__).resolve().parent)); sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from desk import *  # noqa: F403
from desk import Desk, WIN, MAC, LINUX, until, screen, APP
import oso_mock_model, oso_gui_check
from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--app", type=Path, required=True); ap.add_argument("--out", type=Path, required=True)
ap.add_argument("--old", type=Path); ap.add_argument("--only", default="all"); ap.add_argument("--home", type=Path)
A = ap.parse_args()
A.app, A.out = A.app.resolve(), A.out.resolve(); A.old = A.old and A.old.resolve()
A.out.mkdir(parents=True, exist_ok=True)
for s in (sys.stdout, sys.stderr): s.reconfigure(encoding="utf-8", errors="replace")
RESULT = {}
STORIES = []
def story(name):
    def deco(fn): STORIES.append((name, fn)); return fn
    return deco

def install(folder: Path) -> tuple[Path, dict]:
    t = time.monotonic()
    if WIN:
        setup = next(folder.glob("*-setup.exe"))
        code = subprocess.run([str(setup), "/S"], timeout=900).returncode
        root = Path(os.environ["LOCALAPPDATA"]) / "Programs" / APP
        exe = root / "os-optics.exe"
        if not exe.exists(): print("  installed:", [p.name for p in root.glob("*")][:40] if root.exists() else "no folder"); exe = next(root.glob("*ptics*.exe"))
        return exe, {"exit": code, "s": round(time.monotonic() - t, 1)}
    if MAC:
        dmg = next(folder.glob("*.dmg"))
        out = subprocess.run(["hdiutil", "attach", "-nobrowse", str(dmg)], capture_output=True, text=True, timeout=300).stdout
        mount = Path(re.search(r"/Volumes/.*$", out, re.M).group(0))
        items = [p.name for p in mount.iterdir()]
        app = Path("/Applications") / f"{APP}.app"
        subprocess.run(["ditto", str(mount / f"{APP}.app"), str(app)], check=True, timeout=600)
        subprocess.run(["hdiutil", "detach", str(mount)], capture_output=True)
        return next((app / "Contents/MacOS").iterdir()), {"dmg": items, "s": round(time.monotonic() - t, 1)}
    img = next(folder.glob("*.AppImage")); img.chmod(0o755)
    work = A.out.parent / "linux-app"; work.mkdir(parents=True, exist_ok=True)
    if not (work / "squashfs-root").exists():
        subprocess.run([str(img), "--appimage-extract"], cwd=work, stdout=subprocess.DEVNULL, check=True, timeout=600)
    (work / "squashfs-root/chrome-sandbox").unlink(missing_ok=True)
    return work / "squashfs-root/os-optics", {"s": round(time.monotonic() - t, 1)}

def preseed(d: Desk, mock, lang=None):
    f = d.data / "dsh/profiles/desktop/cordis.patch.yml"
    before = f.read_text(encoding="utf-8") if f.is_file() else ""
    body = re.sub(r"^\s*\[\]\s*$", "", before, flags=re.M).rstrip()
    if "os-optics-mock" not in before:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text((body + "\n" if body else "") + oso_gui_check.PROVIDER_PATCH.format(provider="os-optics-mock", key_env="OSO_GUI_MOCK_API_KEY",
                     base_url=mock.base_url, welcome=oso_gui_check.WELCOME_NOTICE_VERSION), encoding="utf-8")
        with open(d.data / "dsh/.env", "a", encoding="utf-8") as h: h.write("OSO_GUI_MOCK_API_KEY=mock-not-a-secret\n")
    return before.strip()[:600]

STUB = """globalThis.__boxes = globalThis.__boxes ?? []; globalThis.__answer = %s;
if (!globalThis.__realBox) { globalThis.__realBox = dialog.showMessageBox.bind(dialog);
 dialog.showMessageBox = async (...a) => { const o = a.at(-1); globalThis.__boxes.push({title: o.title, message: o.message, detail: o.detail, buttons: o.buttons, at: Date.now()});
  const n = globalThis.__answer; if (n === null) return new Promise(() => {}); return {response: n, checkboxChecked: false} } }
return 1"""
def stub_boxes(d, answer="0"): d.insp.e(STUB % answer)
def boxes(d): return d.insp.e("return (globalThis.__boxes ?? []).splice(0)")

def ask(d, text):
    page = d.page()
    c = page.locator("[data-os-optics-chat] [data-composer-input]").first
    c.click(); page.keyboard.insert_text(text); page.keyboard.press("Enter")
def chat(d):
    l = d.page().locator("[data-os-optics-chat]")
    return l.first.inner_text() if l.count() else ""

def start(d, *args, **kw):
    d.spawn(*args, **kw).attach(); d.usable(); return d.since()

# ------------------------------------------------------------------------------------------------ stories
@story("first-start")
def first_start(d, mock, r):
    d.spawn()
    for at in (0.7, 2, 4, 8):
        time.sleep(max(0, at - d.since())); d.shot(f"first-{at}s", desktop=True)
    d.attach(180)
    w = until(lambda: d.page("welcome"), "welcome", 240)
    w.wait_for_selector("#get-started"); r["welcome_s"] = d.since(); d.shot("welcome", desktop=True)
    w.click("#get-started"); t = time.monotonic()
    d.usable(); r["get_started_to_usable_s"] = round(time.monotonic() - t, 1); r["usable_s"] = d.since()
    time.sleep(3); d.shot("first-workbench"); d.shot("first-workbench", desktop=True)
    r["windows"] = d.windows(); r["milestones"] = d.milestones(); r["roles"] = d.roles()
    r["paths"] = d.insp.e("return {userData: app.getPath('userData'), logs: app.getPath('logs'), downloads: app.getPath('downloads'), locale: app.getLocale(), langs: app.getPreferredSystemLanguages(), dsh: process.env.DSH_HOME, disp: screen.getAllDisplays().map(x => [x.size, x.scaleFactor])}")
    r["quit"] = d.quit(); r["profile_before"] = preseed(d, mock)

@story("warm-start")
def warm(d, mock, r):
    r["usable_s"] = start(d); r["milestones"] = d.milestones(); time.sleep(2); d.shot("warm-workbench")

@story("second-start")
def second(d, mock, r):
    before = d.roles()
    folder = d.data.parent / "oso story folder"; folder.mkdir(exist_ok=True)
    file = folder / "说明 note.txt"; file.write_text("a note", encoding="utf-8")
    for name, prep, args in (("minimized", "main().minimize()", []), ("plain", "main().hide()", []), ("workspace", "main().hide()", ["--workspace", str(folder)]),
                             ("file", "main().hide()", [str(file)]), ("folder", "main().hide()", [str(folder)])):
        d.insp.e(prep + "; return 1"); time.sleep(1)
        t = time.monotonic()
        p = subprocess.Popen(d.argv(*args), env=d.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out, _ = p.communicate(timeout=60)
        took = round(time.monotonic() - t, 2); time.sleep(1)
        r[name] = {"exit": p.returncode, "s": took, "out": out.decode("utf-8", "replace")[-300:], "windows": [(w["vis"], w["min"], w["focus"]) for w in d.windows()]}
    r["roles_same"] = [before, d.roles()]
    r["workspaces"] = d.page().evaluate("() => [...document.querySelectorAll('[data-row-key^=\"workspace:\"]')].map(e => e.innerText.slice(0,60))")
    r["last_error"] = (d.out / f"app-{d.starts}.log").read_text(errors="replace")[-500:]

def confirm_overlay(d):
    return d.insp.e("""const out = []; for (const w of require('electron').webContents.getAllWebContents()) { const u = w.getURL(); if (u.startsWith('dsh-app://app/') || w.getType() !== 'window' && !/dialog|update|file:|data:/.test(u)) { out.push([w.getType(), u.slice(0, 60)]); continue }
        out.push([w.getType(), u.slice(-60), await w.executeJavaScript("(() => { const b = [...document.querySelectorAll('button')].filter(x => x.offsetParent && !x.disabled); const t = document.body.innerText.slice(0, 200); if (b.length) b.at(-1).click(); return [t, b.map(x => x.innerText)] })()").catch(e => String(e))]) } return out""")

@story("close-reopen")
def close_reopen(d, mock, r):
    d.insp.e("main().close(); return 1"); time.sleep(2)
    r["windows_after_close"] = d.windows(); d.shot("after-close", desktop=True)
    if WIN: r["notice"] = confirm_overlay(d); time.sleep(2); r["windows_after_ok"] = d.windows(); d.shot("after-confirm", desktop=True)
    r["roles_hidden"] = d.roles()
    t = time.monotonic()
    p = subprocess.Popen(d.argv(), env=d.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); p.wait(60)
    until(lambda: any(w["vis"] for w in d.windows()), "window back", 20); r["back_s"] = round(time.monotonic() - t, 2)
    d.insp.e("main().close(); return 1"); time.sleep(1); r["second_close"] = d.windows()
    if MAC: d.insp.e("app.emit('activate', {}, false); return 1")
    elif WIN: subprocess.Popen(d.argv(), env=d.env).wait(60)
    else: d.insp.e("main().show(); return 1")
    time.sleep(1); r["reopened"] = d.windows(); r["viewer"] = d.viewer(); d.shot("reopened")

@story("design-turn")
def design(d, mock, r):
    r['data'] = str(d.data)
    mock.script_tools("d1", [(oso_gui_check.AGENT_SHELL_TOOLS, {"description": "Copy a case", "command": "os-optics-kit cases copy expansion-focus --dest cases", "timeoutMs": 300000}),
        (oso_gui_check.AGENT_SHELL_TOOLS, {"description": "Run the design", "command": "os-optics project run cases/expansion-focus/project.json --progress json --out-dir results/runs/r1", "timeoutMs": 600000})])
    ask(d, "Design a beam expander for 1064 nm. [os-optics-mock-tag:d1]"); t = time.monotonic()
    until(lambda: "[task d1]" in chat(d), "the answer", 240, 1); r["turn_s"] = round(time.monotonic() - t, 1)
    r["results"] = [x[-500:] for x in (mock.requests(classification="final", tag="d1")[-1].get("step_results") or [])]
    time.sleep(8); d.shot("design-done"); r["viewer"] = d.viewer()

@story("save-files")
def save_files(d, mock, r):
    d.insp.e("""globalThis.__saves = []; session.defaultSession.on('will-download', (e, item) => { const row = {name: item.getFilename(), mime: item.getMimeType(), path: item.getSavePath(), opts: item.getSaveDialogOptions(), at: Date.now()};
        globalThis.__saves.push(row); item.once('done', (_e, s) => { row.state = s; row.saved = item.getSavePath() }) }); return 1""")
    page = d.page()
    save = """([name, mime, data]) => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))], {type: mime})); a.download = name; document.body.append(a); a.click(); a.remove() }"""
    files = [("bench 光路.png", "image/png"), ("trace.csv", "text/csv"), ("evidence.zip", "application/zip")]
    if WIN:  # without Playwright: its connection takes the downloads over
        d.quit(); d.spawn(); d.insp = __import__("desk").Inspector(d.port + 1); until(lambda: "app-mounted" in d.milestones(), "mounted", 60); time.sleep(3)
        d.insp.e("""globalThis.__saves = []; session.defaultSession.on('will-download', (e, item) => { const row = {name: item.getFilename()}; globalThis.__saves.push(row); item.once('done', (_e, s) => { row.state = s; row.saved = item.getSavePath() }) }); return 1""")
        for name, mime in files:
            d.insp.e(f"main().show(); main().focus(); await main().webContents.executeJavaScript({json.dumps('(' + save + ')(' + json.dumps([name, mime, base64.b64encode(b'x' * 2000).decode()]) + ')')}, true); return 1"); time.sleep(4)
            d.shot("save-" + name.split(".")[-1], desktop=True)
            from desk import hwnds, key, user32
            dlg = [h for h in hwnds(d.child.pid, True) if h["cls"] == "#32770"]
            r.setdefault("dialogs", []).append([h["title"] for h in dlg])
            if dlg: user32.SetForegroundWindow(dlg[0]["h"]); time.sleep(0.5); key(0x0D); time.sleep(2.5)
    else:
        target = d.out / "saved"; target.mkdir(exist_ok=True)
        d.insp.e(f"session.defaultSession.on('will-download', (e, item) => item.setSavePath({json.dumps(str(target))} + '/' + item.getFilename())); return 1")
        for name, mime in files: page.evaluate(save, [name, mime, base64.b64encode(b"x" * 2000).decode()]); time.sleep(1.5)
    r["saves"] = d.insp.e("return globalThis.__saves")
    if WIN: d.quit(); start(d)

@story("viewer-save")
def viewer_save(d, mock, r):
    page = d.page()
    fr = [f for f in page.frames if f.url.startswith("http://127.0.0.1")]
    r["frames"] = [f.url.split("?")[0][:90] for f in fr]
    r["buttons"] = {f.url.split("?")[0][-40:]: f.evaluate("() => [...document.querySelectorAll('button,a')].filter(b => b.offsetParent).map(b => (b.getAttribute('aria-label') || b.innerText || b.title).trim().slice(0,40)).filter(Boolean).slice(0,60)") for f in fr}

@story("links")
def links(d, mock, r):
    d.insp.e("globalThis.__opened = []; shell.openExternal = async u => { globalThis.__opened.push(u) }; return 1")
    page = d.page()
    page.evaluate("() => { window.open('https://example.com/a'); const a = document.createElement('a'); a.href = 'https://example.com/b'; a.target = '_blank'; document.body.append(a); a.click(); a.remove(); const b = document.createElement('a'); b.href = 'https://example.com/c'; document.body.append(b); b.click(); b.remove() }")
    for f in page.frames[1:]:
        if f.url.startswith("http://127.0.0.1"):
            try: f.evaluate("() => { window.open('https://example.com/viewer'); }")
            except Exception as exc: r["viewer_open"] = str(exc)[:200]
            break
    time.sleep(1.5); r["opened"] = d.insp.e("return globalThis.__opened"); r["still_here"] = [page.url, d.viewer()]
    d.detach(); d.attach(); d.usable()

@story("copy-paste")
def copy_paste(d, mock, r):
    page = d.page(); mod = "Meta" if MAC else "Control"
    d.insp.e("main().show(); main().focus(); await clipboard.writeText('粘贴 paste 1064 nm'); return 1")
    c = page.locator("[data-os-optics-chat] [data-composer-input]").first; c.click()
    d.insp.e("main().webContents.paste(); return 1"); time.sleep(1)
    r["pasted"] = c.evaluate("e => e.value ?? e.innerText")
    d.insp.e("main().webContents.selectAll(); return 1"); d.insp.e("await clipboard.writeText('-'); main().webContents.copy(); return 1"); time.sleep(.5)
    r["copied"] = d.insp.e("return await clipboard.readText()")
    if WIN:
        from desk import key, user32, hwnds
        h = [x for x in hwnds(d.child.pid, True) if x["cls"].startswith("Chrome_WidgetWin")]
        if h: user32.SetForegroundWindow(h[0]["h"])
        time.sleep(.5); c.click(); key(0x41, 0x11); time.sleep(.3); key(0x58, 0x11); time.sleep(.5); r["ctrl_x_left"] = c.evaluate("e => e.value ?? e.innerText")
        key(0x56, 0x11); time.sleep(.6); r["ctrl_v"] = c.evaluate("e => e.value ?? e.innerText"); d.shot("typed", desktop=True)
    page.keyboard.press(f"{mod}+a"); page.keyboard.press("Backspace"); time.sleep(.3)
    d.insp.e("await clipboard.writeText('-'); return 1")
    btn = page.locator("[data-os-optics-chat] button[aria-label*='opy']")
    r["copy_buttons"] = btn.count()
    if btn.count():
        btn.last.click(force=True); time.sleep(.7); r["copied_message"] = (d.insp.e("return await clipboard.readText()") or "")[:200]

@story("drop-file")
def drop(d, mock, r):
    page = d.page(); f = d.data.parent / "oso story folder" / "数据 data.csv"; f.parent.mkdir(exist_ok=True); f.write_text("wavelength,power\n1064,1\n", encoding="utf-8")
    b = page.locator("[data-os-optics-chat] [data-composer-input]").first.bounding_box(); s = page.context.new_cdp_session(page)
    data = {"items": [], "files": [str(f)], "dragOperationsMask": 1}
    x, y = b["x"] + 40, b["y"] + b["height"] / 2
    for kind in ("dragEnter", "dragOver"): s.send("Input.dispatchDragEvent", {"type": kind, "x": x, "y": y, "data": data}); time.sleep(.4)
    d.shot("drop-over"); s.send("Input.dispatchDragEvent", {"type": "drop", "x": x, "y": y, "data": data}); time.sleep(2.5); d.shot("dropped")
    r["chat"] = page.locator("[data-os-optics-chat]").first.inner_text()[-400:]
    vf = page.locator("[data-os-optics-viewer-frame]").first.bounding_box()
    if vf:
        x, y = vf["x"] + vf["width"] / 2, vf["y"] + vf["height"] / 2
        for kind in ("dragEnter", "dragOver", "drop"): s.send("Input.dispatchDragEvent", {"type": kind, "x": x, "y": y, "data": data}); time.sleep(.4)
        time.sleep(1.5); r["after_viewer_drop"] = [page.url, d.viewer(), [f.url[:80] for f in page.frames]]; d.shot("dropped-viewer")

@story("small-screen")
def small(d, mock, r):
    old = d.insp.e("const w = main(); const b = w.getBounds(); w.unmaximize(); w.setBounds({x: 0, y: 0, width: 1366, height: 728}); return b"); time.sleep(2); d.shot("1366x728")
    fit = "() => ({w: innerWidth, h: innerHeight, sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight, view: document.querySelector('[data-os-optics-workbench]')?.getAttribute('data-os-optics-view'), viewer: document.querySelector('[data-os-optics-viewer-frame]')?.getBoundingClientRect().toJSON(), composer: document.querySelector('[data-composer-input]')?.getBoundingClientRect().toJSON()})"
    r["1366"] = d.page().evaluate(fit)
    d.insp.e("main().setBounds({x: 0, y: 0, width: 911, height: 600}); return 1"); time.sleep(2); d.shot("911x600-as-150pct"); r["150pct"] = d.page().evaluate(fit)
    d.insp.e("main().setBounds({x: 0, y: 0, width: 1366, height: 728}); main().webContents.setZoomFactor(1.5); return 1"); time.sleep(2); d.shot("zoom-150"); r["zoom150"] = d.page().evaluate(fit)
    d.insp.e(f"main().webContents.setZoomFactor(1); main().setBounds({json.dumps(old)}); return 1")
    keys = "() => window.devicePixelRatio"; a = d.page().evaluate(keys)
    mod = "meta" if MAC else "control"
    d.insp.e(f"main().focus(); for (const t of ['keyDown', 'keyUp']) main().webContents.sendInputEvent({{type: t, keyCode: '=', modifiers: ['{mod}']}}); return 1"); time.sleep(1); b = d.page().evaluate(keys)
    d.insp.e(f"for (const t of ['keyDown', 'keyUp']) main().webContents.sendInputEvent({{type: t, keyCode: '0', modifiers: ['{mod}']}}); return 1"); time.sleep(1); r["ctrl_plus"] = [a, b, d.page().evaluate(keys)]

@story("viewer-killed")
def viewer_killed(d, mock, r):
    r["before"] = d.roles(); v = d.of("viewer"); [p.kill() for p in v]; t = time.monotonic(); time.sleep(2); d.shot("viewer-killed"); r["state_2s"] = d.viewer()
    until(lambda: d.of("viewer") and d.viewer()[1] != "true" or time.monotonic() - t > 4, "lost", 30)
    try: until(lambda: d.viewer() and d.viewer()[1] == "true" and d.of("viewer"), "Viewer back", 60); r["back_s"] = round(time.monotonic() - t, 1)
    except TimeoutError as exc: r["back"] = str(exc)
    d.shot("viewer-back"); r["after"] = d.roles()

@story("launcher-killed")
def launcher_killed(d, mock, r):
    r["before"] = d.roles(); [p.kill() for p in d.of("launcher")]; t = time.monotonic(); time.sleep(3); r["roles_3s"] = d.roles(); r["state_3s"] = d.viewer()
    time.sleep(12); r["state_15s"] = d.viewer(); r["roles_15s"] = d.roles(); d.shot("launcher-killed")
    for p in d.of("viewer"): p.kill()
    try: until(lambda: d.viewer() and d.viewer()[1] == "true" and d.of("viewer"), "Viewer back", 40); r["back_s"] = round(time.monotonic() - t, 1)
    except TimeoutError as exc: r["back"] = str(exc)[:200]
    d.shot("launcher-killed-late"); r["end"] = [d.viewer(), d.roles()]; r["text"] = d.page().locator("[data-os-optics-workbench]").first.inner_text()[:700]
    r["log"] = "\n".join((x := d.logs() / "supervisor.log").read_text(errors="replace").splitlines()[-6:]) if (d.logs() / "supervisor.log").exists() else None
    r["quit"] = d.quit(); start(d); r["after_restart"] = [d.viewer(), d.roles()]

@story("sleep-wake")
def sleep_wake(d, mock, r):
    ps = [p for p, _ in d.procs()]
    for p in ps:
        try: p.suspend()
        except psutil.Error: pass
    time.sleep(75)
    for p in reversed(ps):
        try: p.resume()
        except psutil.Error: pass
    t = time.monotonic()
    states = []
    while time.monotonic() - t < 25:
        s = d.viewer()
        if not states or states[-1][1] != s: states.append([round(time.monotonic() - t, 1), s])
        time.sleep(.25)
    r["states"] = states; d.shot("woken"); r["roles"] = d.roles()
    ask(d, "After the sleep. [os-optics-mock-tag:wake]"); until(lambda: "[task wake]" in chat(d), "the answer after the sleep", 60); r["turn"] = "ok"

@story("close-in-turn")
def close_in_turn(d, mock, r):
    ask(d, "Hold this one. [os-optics-mock-tag:hold1] [oso-gui-hold]")
    until(lambda: mock.requests(classification="final", tag="hold1"), "the turn held", 60); time.sleep(1); d.shot("running")
    d.insp.e("main().close(); return 1"); time.sleep(1.5); r["after_close"] = [d.windows(), d.roles()]
    stub_boxes(d, "1")  # Cancel
    d.insp.e("app.quit(); return 1"); time.sleep(3); r["asked"] = boxes(d); r["still"] = d.windows()
    if WIN:  # the real box once
        d.insp.e("dialog.showMessageBox = globalThis.__realBox; app.quit(); return 1"); time.sleep(3); d.shot("quit-question", desktop=True)
        from desk import hwnds, key, user32
        dlg = [h for h in hwnds(d.child.pid, True) if h["cls"] == "#32770"]; r["native"] = [h["title"] for h in dlg]
        t = time.monotonic()
        if dlg: user32.SetForegroundWindow(dlg[0]["h"]); time.sleep(.4); key(0x0D)
        d.detach()
        try: d.child.wait(40); r["quit"] = {"exit": d.child.returncode, "s": round(time.monotonic() - t, 1), **d.gone()}
        except subprocess.TimeoutExpired: r["quit"] = "did not end"; d.shot("quit-stuck", desktop=True); d.sweep()
    else:
        stub_boxes(d, "0"); r["quit"] = d.quit()
    mock.release("hold1")
    start(d); time.sleep(3); d.shot("after-interrupted"); r["chat"] = chat(d)[-900:]

@story("quit-start-at-once")
def quit_start(d, mock, r):
    """The user quits and at once starts the app again (twice, the impatient one)."""
    for gap in (0.2, 0.6, 1.0):
        d.insp.e("setTimeout(() => app.quit(), 50); return 1"); t = time.monotonic(); first = d.child; d.detach(); time.sleep(gap); row = r[f"gap {gap}"] = {}
        seconds = [subprocess.Popen(d.argv(), env=d.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(2)]
        try: first.wait(30); row["first_exit_s"] = round(time.monotonic() - t, 1)
        except subprocess.TimeoutExpired: row["first"] = "still runs"
        try: until(lambda: d.of("viewer") and d.of("host"), "the app again", 25); row["again_s"] = round(time.monotonic() - t, 1)
        except TimeoutError: row["again"] = "NO"
        time.sleep(5); row["seconds"] = [x.poll() for x in seconds]; row["roles_after"] = d.roles(); d.shot("quit-start", desktop=True)
        d.sweep(); time.sleep(2); [x.poll() for x in seconds]; start(d)

@story("end-session")
def end_session(d, mock, r):
    ask(d, "Hold again. [os-optics-mock-tag:hold2] [oso-gui-hold]"); until(lambda: mock.requests(classification="final", tag="hold2"), "the turn held", 60)
    stub_boxes(d, "null"); pid = d.child.pid; t = time.monotonic()
    if WIN:
        import ctypes
        from desk import hwnds, user32
        res = ctypes.c_size_t(); rows = []
        for h in hwnds(pid):
            ok = user32.SendMessageTimeoutW(h["h"], 0x11, None, None, 2, 5000, ctypes.byref(res)); q = res.value if ok else "timeout"
            rows.append([h["cls"][:30], h["vis"], q])
        r["query"] = rows; r["query_s"] = round(time.monotonic() - t, 2)
        for h in hwnds(pid): user32.SendMessageTimeoutW(h["h"], 0x16, ctypes.c_void_p(1), None, 2, 5000, ctypes.byref(res))
        r["end_s"] = round(time.monotonic() - t, 2)
    else:
        os.kill(pid, 15)
    time.sleep(5); r["roles_5s"] = d.roles()
    try: r["asked"] = boxes(d)
    except Exception as exc: r["inspector"] = str(exc)[:80]
    d.detach()
    try: r["exit"] = [d.child.wait(12), round(time.monotonic() - t, 1)]
    except subprocess.TimeoutExpired: r["exit"] = "still runs"; d.child.kill()
    r["gone"] = d.gone(20); d.sweep(); mock.release("hold2"); start(d); r["chat"] = chat(d)[-500:]

@story("main-killed")
def main_killed(d, mock, r):
    r["before"] = d.roles(); d.child.kill(); d.detach(); r["gone"] = d.gone(30); d.shot("main-killed", desktop=True)
    r["restart_s"] = start(d); r["viewer"] = d.viewer(); d.sweep() if not d.of("host") else None

@story("host-killed")
def host_killed(d, mock, r):
    stub_boxes(d, "null"); r["before"] = d.roles(); [p.kill() for p in d.of("host")]; time.sleep(5)
    r["asked"] = boxes(d); r["windows"] = d.windows(); r["roles"] = d.roles(); d.shot("host-killed")
    if WIN: d.insp.e("dialog.showMessageBox = globalThis.__realBox; return 1")
    pid = d.child.pid; d.detach(); d.child.kill(); r["gone"] = d.gone(30); d.sweep(); start(d)

@story("host-killed-restart")
def host_killed_restart(d, mock, r):
    stub_boxes(d, "1"); t = time.monotonic(); [p.kill() for p in d.of("host")]; old = d.child; d.detach()
    try: old.wait(40); r["old_exit"] = [old.returncode, round(time.monotonic() - t, 1)]
    except subprocess.TimeoutExpired: r["old"] = "still runs"
    try: until(lambda: d.of("host") and d.of("viewer"), "the app again", 60); r["again_s"] = round(time.monotonic() - t, 1); time.sleep(8)
    except TimeoutError as exc: r["again"] = str(exc)[:200]
    d.shot("host-killed-restarted", desktop=True); r["roles"] = d.roles(); d.sweep(); time.sleep(2); start(d)

@story("renderer-killed")
def renderer_killed(d, mock, r):
    stub_boxes(d, "null"); pid = d.insp.e("return main().webContents.getOSProcessId()"); psutil.Process(pid).kill(); time.sleep(4); r["asked"] = boxes(d); r["windows"] = d.windows(); r["roles"] = d.roles()
    d.shot("renderer-killed", desktop=True); d.detach(); d.child.kill(); d.gone(20); d.sweep(); start(d)

@story("uninstall")
def uninstall(d, mock, r):
    r["quit"] = d.quit()
    if not WIN: return
    r["uninstall"] = remove(d); r["data_kept"] = [p.name for p in d.data.iterdir()] if d.data.exists() else "gone"; r["user_data"] = d.user_data.exists()

def remove(d):
    root = d.exe.parent; un = next(root.glob("*ninstall*.exe")); t = time.monotonic()
    code = subprocess.run([str(un), "/S"], timeout=600).returncode
    while root.exists() and time.monotonic() - t < 400: time.sleep(1)
    time.sleep(3)
    return {"exit": code, "s": round(time.monotonic() - t, 1), "left": [str(p.relative_to(root)) for p in list(root.rglob("*"))[:20]] if root.exists() else "gone"}

@story("quit-in-start")
def quit_in_start(d, mock, r):
    """Closed during the start, and at once started again."""
    r["quit"] = d.quit(); d.spawn(); until(lambda: "login-shell-read" in d.milestones(), "the launcher begins", 40, .05)
    d.insp = __import__("desk").Inspector(d.port + 1); d.insp.e("setTimeout(() => app.quit(), 20); return 1"); t = time.monotonic(); first = d.child; d.detach(); time.sleep(.3)
    second = subprocess.Popen(d.argv(), env=d.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    r["at"] = d.milestones()
    try: r["second_exit"] = [second.wait(20), round(time.monotonic() - t, 1)]
    except subprocess.TimeoutExpired: r["second"] = "runs"
    try: first.wait(30); r["first_exit_s"] = round(time.monotonic() - t, 1)
    except subprocess.TimeoutExpired: r["first"] = "still runs"
    time.sleep(15); r["roles_after"] = d.roles(); d.shot("quit-in-start", desktop=True); d.sweep(); time.sleep(2); start(d)

@story("no-network")
def no_network(d, mock, r):
    if not WIN: return
    r["quit"] = d.quit(); progs = [p for p in d.exe.parent.rglob("*.exe") if p.name.lower() in (d.exe.name.lower(), "python.exe", "node.exe", "pythonw.exe")]
    for i, p in enumerate(progs): subprocess.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name=oso-story-{i}", "dir=out", "action=block", f"program={p}", "remoteip=1.0.0.0-126.255.255.255,128.0.0.0-223.255.255.255"], capture_output=True)
    try:
        r["programs"] = len(progs); r["usable_s"] = start(d); r["fetch"] = d.insp.e("try { return (await require('electron').net.fetch('https://example.com')).status } catch (e) { return String(e) }")
        ask(d, "Offline. [os-optics-mock-tag:off]"); until(lambda: "[task off]" in chat(d), "the offline answer", 60); r["turn"] = "ok"; r["viewer"] = d.viewer(); d.shot("offline")
    finally:
        for i in range(len(progs)): subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name=oso-story-{i}"], capture_output=True)

@story("upgrade")
def upgrade(d, mock, r):
    """The released 1.2.0 with a conversation, then this build over it: while it runs, then closed; killed while the first start refreshes."""
    if not WIN or not A.old: return
    if d.insp: d.quit()
    r["remove"] = remove(d); shutil.rmtree(d.data, ignore_errors=True); shutil.rmtree(d.user_data, ignore_errors=True)
    exe, r["old"] = install(A.old); r["old_version"] = version(exe)
    d.spawn().attach(180); w = until(lambda: d.page("welcome"), "welcome", 240); w.wait_for_selector("#get-started"); w.click("#get-started"); d.usable(); d.quit(); preseed(d, mock); start(d)
    ask(d, "Before the upgrade. [os-optics-mock-tag:old]"); until(lambda: "[task old]" in chat(d), "the old answer", 90); d.shot("old-app")
    setup = next(A.app.glob("*-setup.exe")); t = time.monotonic()
    r["while_running"] = [subprocess.run([str(setup), "/S"], timeout=900).returncode, round(time.monotonic() - t, 1), d.roles(), d.viewer()]
    r["quit"] = d.quit(); _, r["new"] = install(A.app); r["new_version"] = version(exe); r["children"] = [p.name for p in d.data.iterdir()]
    d.spawn(); until(lambda: "login-shell-read" in d.milestones(), "the launcher begins", 60, .02); time.sleep(.5); r["killed_at"] = d.milestones(); r["killed"] = d.roles(); d.sweep(); time.sleep(3)
    r["usable_s"] = start(d); r["milestones"] = d.milestones(); time.sleep(3); d.shot("upgraded"); r["chat"] = chat(d)[-400:]
    r["left"] = [str(p.relative_to(d.data)) for p in d.data.glob("oso/run/*")] + [p.name for p in d.data.iterdir()]
    ask(d, "After the upgrade. [os-optics-mock-tag:new]"); until(lambda: "[task new]" in chat(d), "the new answer", 90); r["turn"] = "ok"; r["log"] = (d.logs() / "supervisor.log").read_text(errors="replace")[-2500:]

def version(exe): return json.loads((exe.parent / "resources/payload/build-info.json").read_text(encoding="utf-8")).get("version"), exe.stat().st_mtime

@story("chinese-user")
def chinese_user(d, mock, r):
    """Everything (program, data, profile) below a Chinese user folder."""
    if not WIN: return
    if d.insp: d.quit()
    home = Path("C:/Users/张伟"); local, roam = home / "AppData/Local", home / "AppData/Roaming"
    for p in (local / "Temp", roam, home / "Documents", home / "Downloads"): p.mkdir(parents=True, exist_ok=True)
    root = local / "Programs" / APP; t = time.monotonic(); setup = next(A.app.glob("*-setup.exe"))
    code = subprocess.run(f'"{setup}" /S /D={str(root)}', timeout=900).returncode; r["install"] = [code, round(time.monotonic() - t, 1), [p.name for p in root.glob("*.exe")]]
    d.exe = next(p for p in root.glob("OS*.exe")); d.data, d.user_data = local / APP, roam / APP
    d.env |= {"USERPROFILE": str(home), "HOMEPATH": "\\Users\\张伟", "HOMEDRIVE": "C:", "LOCALAPPDATA": str(local), "APPDATA": str(roam), "TEMP": str(local / "Temp"), "TMP": str(local / "Temp")}
    was = d.argv; d.argv = lambda *a: was(f"--user-data-dir={d.user_data}", *a)
    d.spawn().attach(180); w = until(lambda: d.page("welcome"), "welcome", 240); w.wait_for_selector("#get-started"); w.click("#get-started"); d.usable(); r["usable_s"] = d.since()
    r["paths"] = d.insp.e("return [app.getPath('userData'), process.env.DSH_HOME, app.getPath('logs')]"); d.quit(); preseed(d, mock); start(d); design(d, mock, r)
    r["quit"] = d.quit()

def main():
    STORIES.sort(key=lambda x: x[0] in ("uninstall", "upgrade", "chinese-user"))
    pick = None if A.only == "all" else set(A.only.split(","))
    mock = oso_mock_model.MockModel()
    exe, how = install(A.app); RESULT["install"] = {"exe": str(exe), **how}; print("installed", RESULT["install"], flush=True)
    with sync_playwright() as pw:
        d = Desk(exe, A.out, pw, A.home); d.logs = lambda: Path(RESULT.get("first-start", {}).get("paths", {}).get("logs") or d.user_data / "logs")
        if pick is not None and "first-start" not in pick: STORIES.insert(0, ("prepare", lambda d, m, r: (r.update(usable=prepare(d, m)))))
        for name, fn in STORIES:
            if pick is not None and name not in pick and name != "prepare": continue
            r = RESULT[name] = {}; t = time.monotonic(); print(f"=== {name}", flush=True)
            try:
                if name not in ("first-start", "warm-start", "prepare") and (d.insp is None or d.child.poll() is not None): d.sweep(); time.sleep(1); start(d); r["restarted_for_story"] = True
                fn(d, mock, r)
            except Exception as exc:  # noqa: BLE001
                r["FAILED"] = traceback.format_exc()[-1500:]
                d.shot(f"FAILED-{name}", desktop=True)
                try: d.shot(f"FAILED-{name}-page")
                except Exception: pass
                try: d.detach()
                except Exception: pass
            r["_s"] = round(time.monotonic() - t, 1)
            print(json.dumps(r, ensure_ascii=False, indent=1, default=str)[:6000], flush=True)
            (A.out / "result.json").write_text(json.dumps(RESULT, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        try: d.detach()
        except Exception: pass
        d.sweep()
        for src in {d.logs(), d.user_data / "logs"}:
            if src.exists(): shutil.copytree(src, A.out / "logs", dirs_exist_ok=True)
    mock.close()

def prepare(d, mock):
    d.spawn().attach(180)
    w = until(lambda: d.page("welcome") or d.page(), "a page", 240)
    if "welcome" in w.url: w.wait_for_selector("#get-started"); w.click("#get-started")
    else:
        w = until(lambda: d.page("welcome"), "welcome", 120); w.wait_for_selector("#get-started"); w.click("#get-started")
    d.usable(); d.quit(); preseed(d, mock); return start(d)

if __name__ == "__main__": main()
