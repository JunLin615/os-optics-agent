"""The packaged-GUI check's language switches, clean-up between steps, rendered layout and frame log
(tools/oso_gui_check.py). The pages are small stand-ins; the real workbench is driven by the check on a built bundle.
Tests that need a browser are skipped where Playwright and its Chromium are not installed."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import oso_gui_check as gui  # noqa: E402


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(gui, "TIME_SCALE", 1.0)
    monkeypatch.setattr(gui, "_PUMP", [])


def shows(lang: str, **changes) -> dict:
    return {"html_lang": gui.VIEWER_LOCALE[lang], "host_locale": lang, "dialog": True, "heading": lang,
            "selector": lang, **changes}


# ------------------------------------------------------------------------------------------- judging what was seen

def test_a_language_counts_only_when_dialog_selector_and_host_locale_agree():
    assert gui.language_problems(shows("zh"), "zh") == []
    assert len(gui.language_problems(shows("en"), "zh")) == 4
    for part, other in (("html_lang", "en"), ("host_locale", None), ("heading", "en"), ("selector", None)):
        assert len(gui.language_problems(shows("zh", **{part: other}), "zh")) == 1
    # a closed dialog has no heading and no selector to disagree with
    assert gui.language_problems(shows("en", dialog=False, heading=None, selector=None), "en") == []


def test_a_language_that_flickers_is_not_settled_and_its_states_are_kept(monkeypatch):
    monkeypatch.setattr(gui, "LANGUAGE_STABLE_S", 0.4)
    w = gui.Workbench(None, "http://127.0.0.1:1")
    states = [shows("en"), shows("zh"), shows("en")]
    w.language_state = lambda: states.pop(0) if states else shows("zh")
    trail: list = []
    assert w.settle_language("zh", trail, 5) == shows("zh")
    assert [t["selector"] for t in trail] == ["en", "zh", "en", "zh"]

    w.language_state = lambda: shows("zh", host_locale="en")
    with pytest.raises(gui.CheckFailed, match="did not settle in 中文: the host locale is 'en'"):
        w.settle_language("zh", timeout=0.5)


def test_a_flip_back_on_the_way_is_found_with_its_timings():
    trail = [dict(shows("en"), at_s=0.0), dict(shows("zh"), at_s=0.2), dict(shows("en"), at_s=0.6),
             dict(shows("zh"), at_s=6.3)]
    assert gui.shown_at(trail, "zh") == 0.2 and gui.shown_at(trail[:1], "zh") is None
    (flip,) = gui.flip_backs(trail, "zh")
    assert flip["left_at_s"] == 0.6 and flip["back_at_s"] == 6.3 and flip["showed"]["selector"] == "en"
    # the old language before the new one first showed is the switch itself, not a flip back
    assert gui.flip_backs(trail[:2], "zh") == []
    assert gui.flip_backs(trail[:3], "zh")[0]["back_at_s"] is None


class FakeTime:
    """time.monotonic for the waits, advanced by their pauses: a page's timeline without real sleeping."""
    def __init__(self, monkeypatch):
        self.now = 1000.0
        monkeypatch.setattr(gui.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(gui, "_pause", self.pause)

    def pause(self, seconds):
        self.now += seconds


def timeline(clock, *parts):
    """A language_state that shows each (state, until) part until ``until`` seconds after it was made."""
    start = clock.now

    def state():
        for st, until in parts:
            if clock.now - start < until:
                return st
        return parts[-1][0]
    return state


def test_a_reversion_that_comes_back_by_itself_is_a_warning_with_its_timings(monkeypatch, tmp_path):
    clock = FakeTime(monkeypatch)
    w = gui.Workbench(None, "http://127.0.0.1:1", "zh")
    w.language_state = timeline(clock, (shows("en"), 5.0), (shows("zh"), 1e9))
    entry = {"from": "zh", "to": "zh", "settled": False, "trail": []}
    back = w._await_return(entry, shows("en"))
    assert back == shows("zh") and "reverted" not in entry
    rev = entry["transient_reversion"]
    assert rev["seen"] == shows("en") and 4.9 <= rev["back_after_s"] <= 5.3
    w.switches.append(dict(entry, settled=True))
    record = gui.Record(tmp_path, log_screenshots=False)
    record.run("first-run", "t", "e", lambda s: gui.note_switches(s, w))
    step = record.steps[0]
    assert step["status"] == "PASS" and "problems" not in step["observed"]
    (warning,) = step["observed"]["warnings"]
    assert "had left 中文 by itself" in warning and "came back to it" in warning and "os-optics-harness#166" in warning


def test_a_reversion_that_does_not_come_back_fails_with_its_evidence(monkeypatch, tmp_path):
    clock = FakeTime(monkeypatch)
    monkeypatch.setattr(gui, "LANGUAGE_RETURN_S", 3.0)
    w = gui.Workbench(None, "http://127.0.0.1:1", "zh")
    w.language_state = timeline(clock, (shows("en"), 1e9))
    entry = {"from": "zh", "to": "zh", "settled": False, "trail": []}
    assert w._await_return(entry, shows("en")) == shows("en")
    assert "transient_reversion" not in entry and entry["reversion_trail"][0]["selector"] == "en"
    assert "did not come back to 中文 within 3 s" in entry["reverted"]
    w.switches.append(entry)
    record = gui.Record(tmp_path, log_screenshots=False)
    record.run("first-run", "t", "e", lambda s: gui.note_switches(s, w))
    (problem,) = record.steps[0]["observed"]["problems"]
    assert record.steps[0]["status"] == "FAIL" and "was left in 中文 and now shows something else" in problem


def test_a_settled_language_on_the_wrong_side_still_fails(monkeypatch):
    clock = FakeTime(monkeypatch)
    w = gui.Workbench(None, "http://127.0.0.1:1")
    # shows the choice, flips back, and stays in the old language: never settled in the new one
    w.language_state = timeline(clock, (shows("zh"), 0.5), (shows("en"), 1e9))
    trail: list = []
    with pytest.raises(gui.CheckFailed, match="did not settle in 中文"):
        w.settle_language("zh", trail, 10)
    assert [t["selector"] for t in trail] == ["zh", "en"]


def test_the_write_to_the_profile_is_awaited_and_timed(monkeypatch):
    clock = FakeTime(monkeypatch)
    w = gui.Workbench(None, "http://127.0.0.1:1")
    kept = {"dsh/cordis.patch.yml": {"locale": ["- id: locale", "locale: en"]}}
    written = {"dsh/cordis.patch.yml": {"locale": ["- id: locale", "locale: zh-CN"]}}
    w.language_state = timeline(clock, (shows("zh"), 0.4), (shows("en"), 2.0), (shows("zh"), 1e9))
    w.stored = timeline(clock, (kept, 2.0), (written, 1e9))
    entry = {"from": "en", "to": "zh", "trail": []}
    w._await_store(entry, "zh", clock.now, kept)
    assert 1.9 <= entry["stored_after_s"] <= 2.3 and "store_not_seen" not in entry
    assert [t["selector"] for t in entry["trail"]] == ["zh", "en", "zh"]  # what the page showed meanwhile
    assert gui.flip_backs(entry["trail"], "zh")[0]["left_at_s"] >= 0.4

    monkeypatch.setattr(gui, "LANGUAGE_STORE_S", 1.0)
    w.stored = lambda: kept
    entry = {"from": "en", "to": "zh", "trail": []}
    w._await_store(entry, "zh", clock.now, kept)
    assert entry["store_not_seen"]["stored"] == ["en"] and "stored_after_s" not in entry
    (warning,) = gui.switch_warnings(entry)
    assert "did not hold 中文" in warning


def test_the_stored_languages_are_read_from_the_locale_entries():
    assert gui.stored_languages({"a": {"locale": ["- id: locale", "config:", "locale: 'zh-CN'"]},
                                 "b": {"locale": ["- id: locale", "locale: en"], "ui-theme": ["preference: dark"]}}) \
        == ["zh", "en"]
    assert gui.stored_languages({}) == [] and gui.stored_languages({"a": {"locale": ["- id: locale"]}}) == []


def test_the_settings_files_are_read_in_place(tmp_path):
    class App:
        data = tmp_path
    patch = tmp_path / "dsh" / "profiles" / "web" / "cordis.patch.yml"
    patch.parent.mkdir(parents=True)
    patch.write_text("- id: ui-theme\n  config:\n    preference: dark\n- id: locale\n  config:\n    locale: zh-CN\n",
                     encoding="utf-8")
    assert gui.read_shared(patch).startswith("- id: ui-theme")
    stored = gui.stored_settings(App)
    assert gui.stored_languages(stored) == ["zh"] and gui.persisted_prefs(App, "zh", "dark")


def test_warnings_are_kept_in_the_record_and_its_summary(tmp_path):
    record = gui.Record(tmp_path, log_screenshots=False)
    record.run("brand", "t", "e", lambda s: (s.warn("came back after 5.0 s"), s.warn("came back after 5.0 s")))
    record.write()
    doc = json.loads((tmp_path / "gui-check.json").read_text(encoding="utf-8"))
    assert doc["steps"][0]["status"] == "PASS" and doc["summary"] == {"PASS": 1, "FAIL": 0, "SKIP": 0, "KNOWN": 0}
    assert doc["warnings"] == {"brand": ["came back after 5.0 s"]}
    assert "## Warnings (seen, not failed)" in (tmp_path / "gui-check.md").read_text(encoding="utf-8")


def test_every_first_run_appearance_is_judged_by_its_own_title():
    en = {"heading": "Welcome to OS Optics", "text": "Welcome to OS Optics Design"}
    zh = {"heading": "欢迎使用 OS Optics", "text": "欢迎使用 OS Optics 与 AI 助手"}
    looks = {f"{lang}-{theme}": {"before_screenshot": seen, "after_screenshot": seen}
             for lang, theme in gui.LOOKS for seen in [en if lang == "en" else zh]}
    assert gui.start_view_problems(looks) == []
    # the second Chinese appearance alone, and only after its screenshot, reads English
    looks["zh-dark"] = {"before_screenshot": zh, "after_screenshot": en}
    (problem,) = gui.start_view_problems(looks)
    assert problem.startswith("zh-dark: after its screenshot") and "Welcome to OS Optics" in problem
    looks["zh-dark"] = {"before_screenshot": {"heading": "", "text": ""}, "after_screenshot": zh}
    assert len(gui.start_view_problems(looks)) == 1


def test_the_team_menu_is_judged_with_the_language_displayed_when_it_was_read():
    menu = {"text": "Agent teamwork\nOn", "state": "On", "set_language": "en",
            "displayed": {"html_lang": "en", "host_locale": "en"}}
    assert gui.team_menu_problems(menu) == []
    assert gui.team_menu_problems(dict(menu, text="Agent teamwork\nOff", state="Off")) == [
        "the model menu shows Agent teamwork 'Off', not 'On'"]
    chinese = dict(menu, text="智能体团队协作\n开启", state="开启")
    (row,) = gui.team_menu_problems(chinese)  # the row alone is in the wrong language: teamwork is on all the same
    assert "is not in English" in row
    page = gui.team_menu_problems(dict(chinese, displayed={"html_lang": "zh-CN", "host_locale": "zh"}))
    assert len(page) == 3 and "the host locale is 'zh'" in page[1]


def test_the_rendered_layout_is_read_from_what_is_on_screen():
    on, off = {"w": 200, "h": 100, "hidden": False}, {"w": 0, "h": 0, "hidden": True}
    center = {"layout": "presentation", "diagButton": off, "activityChart": on}
    bench = {"layout": "workspace", "diagButton": on, "activityChart": off, "diagExpanded": "false"}
    assert gui.rendered_layout_problems(center, "presentation") == []
    assert gui.rendered_layout_problems(bench, "workspace") == []
    assert gui.rendered_layout_problems(dict(bench, activityChart=on, diagExpanded="true"), "workspace") == []
    # named one way and drawn the other
    assert len(gui.rendered_layout_problems(dict(bench, layout="presentation"), "presentation")) == 2
    assert len(gui.rendered_layout_problems(dict(center, layout="workspace"), "workspace")) == 2
    assert len(gui.rendered_layout_problems(bench, "presentation")) == 3
    assert gui.rendered_layout_problems(None, "presentation")


# ------------------------------------------------------------------------------------------- after a step

def test_the_page_is_put_back_after_every_step_and_the_next_one_runs(tmp_path):
    record = gui.Record(tmp_path, log_screenshots=False)
    calls: list = []
    record.guard = lambda: lambda step, failed: calls.append((step.entry["id"], failed))

    def slow(step):
        raise gui.CheckFailed("the page did not settle")
    record.run("brand", "t", "e", slow)
    record.run("workbench", "t", "e", lambda s: None)
    assert calls == [("brand", True), ("workbench", False)]
    assert [s["status"] for s in record.steps] == ["FAIL", "PASS"]


def test_a_page_that_cannot_be_put_back_fails_its_step(tmp_path):
    record = gui.Record(tmp_path, log_screenshots=False)

    def restore(step, failed):
        raise gui.CheckFailed("the Settings dialog is still open")
    record.guard = lambda: restore
    record.run("prefs", "t", "e", lambda s: None)
    assert record.steps[0]["status"] == "FAIL"
    assert "still open" in record.steps[0]["observed"]["problems"][0]


# ------------------------------------------------------------------------------------------- in Chromium

#: A stand-in for the workbench: Settings with a Language menu that applies a choice after ``delay`` ms, a composer the
#: open dialog covers, and the diagnostics text the check reads.
PAGE = """<!doctype html><html lang="en"><body data-os-optics-workbench>
<button id="open"></button><textarea id="composer"></textarea>
<div id="dlg" role="dialog" data-shortcut-modal="settings" hidden
     style="position:fixed;inset:0;background:#fff"><button id="general"></button><p id="heading"></p>
<button id="sel" aria-haspopup="menu"></button>
<div id="menu" role="menu" hidden><button role="menuitemradio">English</button><button role="menuitemradio">中文</button></div>
<button id="light"></button><button id="dark"></button></div>
<script>
const T = %s, NAMES = {en: 'English', zh: '中文'}, $ = id => document.getElementById(id);
let lang = 'en', theme = 'light'; window.delay = 0;
function draw() { document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
  $('open').textContent = T[lang].settings; $('general').textContent = T[lang].general;
  $('heading').textContent = T[lang].language; $('sel').textContent = NAMES[lang];
  for (const t of ['light', 'dark']) { $(t).textContent = T[lang][t]; $(t).setAttribute('aria-pressed', t === theme); } }
window.setLang = l => { lang = l; draw(); };
$('open').onclick = () => { $('dlg').hidden = false; };
$('sel').onclick = () => { $('menu').hidden = false; };
for (const b of document.querySelectorAll('#menu button')) b.onclick = () => { $('menu').hidden = true;
  setTimeout(() => setLang(b.textContent === '中文' ? 'zh' : 'en'), window.delay); };
for (const t of ['light', 'dark']) $(t).onclick = () => { theme = t; draw(); };
addEventListener('keydown', e => { if (e.key !== 'Escape') return;
  if (!$('menu').hidden) $('menu').hidden = true; else $('dlg').hidden = true; });
window.__OS_OPTICS_WORKBENCH__ = {diagnostics: () => `Host locale: ${lang}\\nTheme: ${theme}`};
draw();
</script></body></html>""" % json.dumps(gui.LABELS, ensure_ascii=False)


@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"no Chromium for Playwright: {str(exc).splitlines()[0]}")
        yield browser
        browser.close()


@pytest.fixture
def bench(chromium, monkeypatch):
    monkeypatch.setattr(gui, "LANGUAGE_STABLE_S", 0.3)
    monkeypatch.setattr(gui, "LANGUAGE_RETURN_S", 1.0)
    page = chromium.new_page()
    page.set_default_timeout(2000)
    page.set_content(PAGE)
    gui.set_pump(page)
    yield gui.Workbench(page, "http://127.0.0.1:1")
    page.close()


def test_a_slow_switch_settles_and_its_way_is_recorded(bench):
    bench.page.evaluate("() => { window.delay = 700 }")
    bench.set_prefs("zh", "dark")
    assert bench.lang == "zh" and bench.displayed_language() == "zh"
    assert not bench.page.locator("#dlg").is_visible()
    (switch,) = bench.switches
    assert switch["settled"] and [t["selector"] for t in switch["trail"]] == ["en", "zh"]


def test_a_switch_past_its_deadline_fails_once_and_leaves_a_usable_page(bench, monkeypatch):
    monkeypatch.setattr(gui, "LANGUAGE_SWITCH_S", 0.5)
    bench.page.evaluate("() => { window.delay = 1500 }")
    with pytest.raises(gui.CheckFailed, match="did not settle in 中文"):
        bench.set_prefs("zh", "dark")
    assert bench.lang == "en" and bench.page.locator("#dlg").is_visible()
    # the late switch lands before or during the clean-up: the page still ends in English, with Settings closed
    monkeypatch.setattr(gui, "LANGUAGE_SWITCH_S", 10.0)
    bench.page.evaluate("() => { window.delay = 0 }")
    time.sleep(1.2)
    put = bench.put_back("en", "light")
    assert put == {"language": "en", "theme": "light", "switch_was_pending": True}
    bench.page.locator("#composer").click()  # nothing covers it
    assert not any(s.get("reverted") for s in bench.switches)  # its own late switch is no reversion


def test_a_language_the_page_left_by_itself_fails_the_step(bench, tmp_path):
    bench.set_prefs("zh", "light")
    bench.page.evaluate("() => setLang('en')")
    bench.set_prefs("zh", "light")
    record = gui.Record(tmp_path, log_screenshots=False)
    record.run("prefs", "t", "e", lambda s: gui.note_switches(s, bench))
    (problem,) = record.steps[0]["observed"]["problems"]
    assert "was left in 中文 and now shows something else" in problem and "'en'" in problem


def test_a_language_the_page_leaves_and_comes_back_to_is_a_warning(bench, tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "LANGUAGE_RETURN_S", 5.0)
    bench.set_prefs("zh", "light")
    bench.page.evaluate("() => { setLang('en'); setTimeout(() => setLang('zh'), 1500) }")
    bench.set_prefs("zh", "dark")
    record = gui.Record(tmp_path, log_screenshots=False)
    record.run("prefs", "t", "e", lambda s: gui.note_switches(s, bench))
    step = record.steps[0]
    assert step["status"] == "PASS" and bench.lang == "zh"
    (warning,) = step["observed"]["warnings"]
    assert "had left 中文 by itself" in warning


def test_escape_closes_an_open_menu_and_then_settings(bench):
    bench.open_settings()
    bench.page.locator("#sel").click()
    bench.close_settings()
    assert not bench.page.locator("#dlg").is_visible() and not bench.page.locator("#menu").is_visible()


def test_the_frame_log_sees_a_frame_that_is_gone_again_at_once(chromium):
    page = chromium.new_page()
    page.add_init_script(gui.FRAME_LOG_JS)
    page.goto("data:text/html,<p>page</p>")
    page.evaluate("""() => { for (const [name, keep] of [['data-os-optics-viewer-frame', false],
        ['data-os-optics-probe', false], ['title', true]]) { const box = document.createElement('div');
        const f = document.createElement('iframe'); f.setAttribute(name, ''); box.append(f); document.body.append(box);
        if (!keep) box.remove(); } }""")
    assert gui.frame_counts(page.evaluate("() => window.__osGuiFrames")) == {"viewer": 1, "probe": 1, "other": 1}
    page.close()
