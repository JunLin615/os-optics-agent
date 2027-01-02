"""The launcher's messages for people: English or Simplified Chinese by the system locale (OSO_LANG overrides), the
same keys and placeholders in both languages, startup progress lines for real steps only, and startup errors that say
what went wrong and what to try before the technical detail. Exit codes and machine-readable output do not change."""
from __future__ import annotations

import importlib.util
import json
import re
import string
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_messages", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
LaunchError = oso_launcher.LaunchError

NO_SYSTEM = lambda: None  # noqa: E731  (a system that reports no display language)


@pytest.fixture(autouse=True)
def fresh_language(monkeypatch):
    """main() keeps the language of its start in the module; every test starts without one."""
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", None)


# ------------------------------------------------------------------------------------------------- locale detection

@pytest.mark.parametrize("value, language", [
    ("zh_CN.UTF-8", "zh-CN"), ("zh_CN", "zh-CN"), ("zh-CN", "zh-CN"), ("zh", "zh-CN"), ("zh_TW.Big5", "zh-CN"),
    ("zh-Hans-CN", "zh-CN"), ("zh_SG.GB2312", "zh-CN"), ("ZH_cn.utf8", "zh-CN"), ("zh_CN:en_US:en", "zh-CN"),
    ("zh_CN.UTF-8@pinyin", "zh-CN"), ("en_US.UTF-8", "en"), ("en", "en"), ("de_DE", "en"), ("ja_JP.UTF-8", "en"),
    ("zhx", "en"), ("C", None), ("C.UTF-8", None), ("POSIX", None), ("", None), (None, None), ("  ", None),
])
def test_locale_names_map_to_the_two_message_languages(value, language):
    assert oso_launcher.normalize_language(value) == language


@pytest.mark.parametrize("environ, language", [
    ({}, "en"),
    ({"LANG": "zh_CN.UTF-8"}, "zh-CN"),
    ({"LANG": "en_US.UTF-8"}, "en"),
    ({"LANG": "zh_CN.UTF-8", "LC_ALL": "en_US.UTF-8"}, "en"),  # LC_ALL wins over LANG
    ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "zh_CN.UTF-8"}, "zh-CN"),
    ({"LANG": "zh_CN.UTF-8", "LC_ALL": "C"}, "zh-CN"),  # C names no language: the next variable decides
    ({"LANGUAGE": "zh_CN:en", "LANG": "en_US.UTF-8"}, "zh-CN"),
    ({"OSO_LANG": "en", "LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8"}, "en"),  # the override wins
    ({"OSO_LANG": "zh-CN", "LANG": "en_US.UTF-8"}, "zh-CN"),
    ({"OSO_LANG": "", "LANG": "zh_CN.UTF-8"}, "zh-CN"),  # an empty override is no override
])
def test_the_first_locale_variable_that_names_a_language_decides(environ, language):
    assert oso_launcher.detect_language(environ, NO_SYSTEM) == language


def test_the_system_language_is_asked_only_when_no_variable_decides():
    asked = []

    def system():
        asked.append(1)
        return "zh-Hans-CN"

    assert oso_launcher.detect_language({"LANG": "en_US.UTF-8"}, system) == "en" and asked == []
    assert oso_launcher.detect_language({"LANG": "C.UTF-8"}, system) == "zh-CN" and asked == [1]
    assert oso_launcher.detect_language({}, lambda: "en-US") == "en"


def test_a_failing_system_query_falls_back_to_english():
    def broken():
        raise OSError("no display language")

    assert oso_launcher.detect_language({}, broken) == "en"
    assert oso_launcher.detect_language({}, NO_SYSTEM) == "en"


@pytest.mark.parametrize("langid, language", [
    (0x0804, "zh-CN"), (0x0404, "zh-CN"), (0x0C04, "zh-CN"), (0x1004, "zh-CN"), (0x1404, "zh-CN"),
    (0x0409, "en"), (0x0809, "en"), (0x0407, "en"), (0x0411, "en"),
])
def test_windows_display_languages(langid, language):
    assert oso_launcher.windows_language(langid) == language


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_headless_trial_start_keeps_the_output_streams_clean(monkeypatch, capsys, language):
    # A pytest directory named after the test can exceed the launcher limit on Windows.
    with tempfile.TemporaryDirectory(prefix="fa") as root:
        monkeypatch.setenv("OSO_ROOT", root)
        monkeypatch.delenv("OSO_DATA_DIR", raising=False)
        monkeypatch.setenv("OSO_LANG", language)
        monkeypatch.delenv("OS_OPTICS_FAREMA", raising=False)
        monkeypatch.setattr(oso_launcher, "headless", lambda bundle, args, rest: 0)
        assert oso_launcher.main(["--headless", "--json"]) == 0
        assert not capsys.readouterr().err
        monkeypatch.setenv("OS_OPTICS_FAREMA", "{}")
        assert oso_launcher.main(["--headless", "--json"]) == 0
        record = capsys.readouterr()
        assert not record.out
        assert not record.err


def test_main_uses_the_override(monkeypatch, capsys):
    monkeypatch.setenv("OSO_LANG", "zh-CN")
    monkeypatch.setattr(oso_launcher, "launch", lambda bundle, args: oso_launcher.say("stop_hint") or 0)
    assert oso_launcher.main(["--no-browser"]) == 0
    assert capsys.readouterr().out == "按 Ctrl+C 停止 OS Optics。\n"
    monkeypatch.setenv("OSO_LANG", "en")
    assert oso_launcher.main(["--no-browser"]) == 0
    assert capsys.readouterr().out == "Press Ctrl+C to stop OS Optics.\n"


# ------------------------------------------------------------------------------------------------- message tables

def placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field}


def test_both_languages_have_the_same_messages_and_placeholders():
    en, zh = oso_launcher.MESSAGES["en"], oso_launcher.MESSAGES["zh-CN"]
    assert set(oso_launcher.MESSAGES) == set(oso_launcher.LANGUAGES)
    assert set(en) == set(zh)
    for key in en:
        assert placeholders(en[key]) == placeholders(zh[key]), key
        assert zh[key] != en[key] or not re.search(r"[A-Za-z]{4}", en[key]), f"{key} is not translated"
        assert re.search(r"[一-鿿]", zh[key]), f"{key} has no Chinese text"


def test_every_error_code_the_launcher_raises_has_plain_words():
    source = (LAUNCHER_DIR / "oso_launcher.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'LaunchError\(\s*"([A-Z0-9_]+)"', source)) | {"WORKBENCH_PORT_BUSY", "WORKBENCH_FAILED"}
    assert codes >= {"IPV4_LOOPBACK_UNAVAILABLE", "WINDOWS_PATH_TOO_LONG", "TREE_STORE", "VIEWER_DESCRIPTOR"}
    for code in sorted(codes):
        assert oso_launcher.error_texts(code) != ("UNKNOWN.what", "UNKNOWN.hint"), code
    # the Kit's own Viewer errors (EMBED_*, VIEW_*) and anything new get a reading too
    assert oso_launcher.error_texts("EMBED_BIND_FAILED") == ("EMBED.what", "EMBED.hint")
    assert oso_launcher.error_texts("VIEW_INPUT") == ("VIEWER.what", "VIEWER.hint")
    assert oso_launcher.error_texts("SOMETHING_NEW") == ("UNKNOWN.what", "UNKNOWN.hint")


def test_a_message_falls_back_to_english_for_an_unknown_language():
    assert oso_launcher.message("stop_hint", "fr") == "Press Ctrl+C to stop OS Optics."
    assert oso_launcher.message("stop_hint", "zh-CN") == "按 Ctrl+C 停止 OS Optics。"


# ------------------------------------------------------------------------------------------------- errors

@pytest.mark.parametrize("language", oso_launcher.LANGUAGES)
def test_an_error_says_what_and_what_to_try_before_the_technical_detail(language, tmp_path):
    text = oso_launcher.error_report("IPV4_LOOPBACK_UNAVAILABLE", "IPv4 loopback (127.0.0.1) is not available",
                                     "[Errno 99] Cannot assign requested address", tmp_path, language)
    lines = text.splitlines()
    assert len(lines) == 5
    headline, hint, technical, logs, details = lines
    if language == "en":
        assert headline.startswith("OS Optics could not start: this computer does not offer")
        assert hint.startswith("What to try: check that IPv4 is enabled")
        assert technical == "Technical details [IPV4_LOOPBACK_UNAVAILABLE]: IPv4 loopback (127.0.0.1) is not available"
    else:
        assert headline.startswith("OS Optics 无法启动：本机无法使用 IPv4 回环地址")
        assert hint.startswith("可以尝试：")
        assert technical == "技术细节 [IPV4_LOOPBACK_UNAVAILABLE]：IPv4 loopback (127.0.0.1) is not available"
    assert str(tmp_path) in logs and details == "[Errno 99] Cannot assign requested address"


@pytest.mark.parametrize("code", [17, None, 3.5, ["EMBED_X"]])
def test_an_error_code_that_is_not_a_string_cannot_break_the_report(code):
    # a Viewer error code comes from the Kit's JSON
    text = oso_launcher.error_report(code, "the Viewer stopped", language="en")
    assert f"[{code}]" in text and text.startswith("OS Optics could not start:")
    assert oso_launcher.error_texts(code) == ("UNKNOWN.what", "UNKNOWN.hint")


def test_the_hint_names_this_platforms_launcher():
    text = oso_launcher.error_report("WORKBENCH_FAILED", "the runtime did not start", language="en")
    assert f'{oso_launcher.launcher_command()} --check' in text
    assert oso_launcher.launcher_command() in ("launch.cmd", "launch.sh", "launch.command")


def test_the_desktop_apps_hint_names_the_whole_command(monkeypatch, capsys, tmp_path):
    """The app's program folder is not one a person opens, and a check without --desktop would read the data folder of
    a portable installation there."""
    monkeypatch.setattr(oso_launcher, "_desktop_root", None)  # put back after the test
    monkeypatch.setenv("OSO_ROOT", str(tmp_path / "app"))
    monkeypatch.setenv("OSO_LANG", "en")

    def fail(bundle, args):
        raise oso_launcher.LaunchError("WORKBENCH_FAILED", "the runtime did not start")

    monkeypatch.setattr(oso_launcher, "launch", fail)
    assert oso_launcher.main(["--desktop", "--data-dir", str(tmp_path / "data")]) == 3
    name = oso_launcher._launch_script()
    assert f'run "{(tmp_path / "app").resolve() / name}" --desktop --check to verify' in capsys.readouterr().err
    assert oso_launcher.main(["--data-dir", str(tmp_path / "data")]) == 3
    assert f"run {name} --check to verify" in capsys.readouterr().err


@pytest.mark.parametrize("language, words", [("en", "could not start"), ("zh-CN", "无法启动")])
def test_main_reports_a_startup_error_in_plain_words_and_keeps_exit_code_3(monkeypatch, capsys, tmp_path, language,
                                                                          words):
    monkeypatch.setenv("OSO_LANG", language)
    monkeypatch.setenv("OSO_ROOT", str(tmp_path))
    (tmp_path / "data" / "oso" / "logs").mkdir(parents=True)

    def fail(bundle, args):
        raise LaunchError("TREE_STORE", "could not create the design-tree store of the workspace /w", "Traceback ...")

    monkeypatch.setattr(oso_launcher, "launch", fail)
    assert oso_launcher.main([]) == 3
    out = capsys.readouterr()
    assert out.out == ""
    lines = out.err.splitlines()
    assert words in lines[0] and "[TREE_STORE]" in lines[2] and "could not create the design-tree store" in lines[2]
    assert lines[3].endswith(str(tmp_path / "data" / "oso" / "logs")) and lines[4] == "Traceback ..."


def test_an_os_error_is_reported_with_the_exit_code_of_a_traceback(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("OSO_ROOT", str(tmp_path))

    def fail(bundle, args):
        raise PermissionError(13, "Permission denied", str(tmp_path / "data"))

    monkeypatch.setattr(oso_launcher, "launch", fail)
    assert oso_launcher.main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("OS Optics could not start: a file or folder could not be read or written.")
    assert "Technical details [OS_ERROR]: PermissionError: [Errno 13] Permission denied" in err
    assert "Traceback (most recent call last)" in err and "in fail" in err  # no logs folder: printed


def test_an_os_errors_stack_trace_goes_to_the_launcher_log(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("OSO_ROOT", str(tmp_path))
    logs = tmp_path / "data" / "oso" / "logs"
    logs.mkdir(parents=True)

    def fail(bundle, args):
        raise PermissionError(13, "Permission denied", str(tmp_path / "data"))

    monkeypatch.setattr(oso_launcher, "launch", fail)
    assert oso_launcher.main([]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 4 and lines[3].endswith(str(logs))
    log = (logs / "launcher.log").read_text(encoding="utf-8")
    assert "Traceback (most recent call last)" in log and "in fail" in log and "PermissionError" in log


@pytest.mark.parametrize("command", [[], ["--headless", "task"], ["--import-data", "old"], ["--desktop-supervisor"]],
                         ids=["start", "headless", "import", "desktop"])
def test_a_data_folder_that_cannot_be_written_is_named(monkeypatch, capsys, tmp_path, command):
    """Its drive is away, or it is not the user's: here a file stands where its parent folder should be."""
    monkeypatch.setattr(oso_launcher, "_desktop_root", None)
    monkeypatch.setenv("OSO_ROOT", str(tmp_path / "app"))
    monkeypatch.setenv("OSO_LANG", "en")
    (tmp_path / "drive").write_text("not a folder")
    data = tmp_path / "drive" / "我的 data"
    assert oso_launcher.main(["--data-dir", str(data), *command]) == 3
    out = capsys.readouterr()
    assert f"the data folder {data.resolve()} cannot be written." in out.err and "[DATA_FOLDER]" in out.err
    assert "Traceback" not in out.err
    if "--desktop-supervisor" in command:
        assert "DATA_FOLDER" in out.out


def test_a_missing_program_points_to_the_installation_check(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("OSO_ROOT", str(tmp_path))

    def fail(bundle, args):
        raise FileNotFoundError(2, "No such file or directory", str(tmp_path / "runtime" / "python3"))

    monkeypatch.setattr(oso_launcher, "launch", fail)
    assert oso_launcher.main([]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "OS Optics could not start: a file that OS Optics needs is missing."
    assert f'{oso_launcher.launcher_command()} --check' in lines[1]
    assert lines[2].startswith("Technical details [MISSING_FILE]: FileNotFoundError: [Errno 2]")


def test_machine_readable_commands_print_no_progress_lines(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("OSO_ROOT", str(tmp_path))
    monkeypatch.setenv("OSO_LANG", "zh-CN")
    assert oso_launcher.main(["--print-env"]) == 0
    assert json.loads(capsys.readouterr().out)["OS_OPTICS_PRODUCT"] == "OS Optics"
    assert oso_launcher.main(["--check"]) == 1  # no SHA256SUMS in this folder
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "DAMAGED" and doc["problems"] == ["SHA256SUMS is missing"]


# ------------------------------------------------------------------------------------------------- progress lines

class _Proc:
    pid = 4242
    returncode = 0

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


def _fake_start(monkeypatch, tmp_path, *, viewer_info=None, busy=0):
    calls = []
    starts = iter([True] * busy + [False])

    def viewer(bundle, workspace, origin, env, target_of=None, on_spawn=None):
        calls.append("viewer")
        return None, viewer_info or {"url": "http://127.0.0.1:41001/"}

    def workbench(bundle, workspace, port, env, *, lan_only):
        calls.append("workbench")
        return types.SimpleNamespace(proc=_Proc(), stop=lambda grace=8.0: None)

    def ready(child, port):
        if next(starts):
            raise LaunchError("WORKBENCH_PORT_BUSY", "busy")
        return "http://127.0.0.1:41000/?token=t"

    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: calls.append("loopback"))
    monkeypatch.setattr(oso_launcher, "start_viewer", viewer)
    monkeypatch.setattr(oso_launcher, "start_workbench", workbench)
    monkeypatch.setattr(oso_launcher, "workbench_url", ready)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state: 41000)
    monkeypatch.setattr(oso_launcher, "probe_workbench", lambda url: {"status": 200, "title": "OS Optics"})
    return oso_launcher.Bundle(tmp_path), calls


def _args(tmp_path, **flags):
    return types.SimpleNamespace(**({"workspace": str(tmp_path / "ws"), "no_browser": True, "lan_only": False,
                                     "exit_after_ready": False} | flags))


@pytest.mark.parametrize("mode", ["online", "offline", "managed"])
def test_web_and_viewer_agree_on_catalog_and_lan_overrides(monkeypatch, tmp_path, capsys, mode):
    bundle, _ = _fake_start(monkeypatch, tmp_path)
    monkeypatch.delenv("OSO_LAN_ONLY", raising=False)
    monkeypatch.setenv("OPENSCI_CATALOG_CHECK_INTERVAL", "120")
    if mode == "offline":
        (bundle.data / "oso").mkdir(parents=True, exist_ok=True)
        (bundle.data / "oso" / "offline").touch()
    workbench, viewer = oso_launcher.start_workbench, oso_launcher.start_viewer
    seen = []

    def web(bundle, workspace, port, env, *, lan_only):
        assert lan_only == (mode != "online")
        seen.append(env)
        return workbench(bundle, workspace, port, env, lan_only=lan_only)

    def view(bundle, workspace, origin, env, target_of, on_spawn):
        seen.append(env)
        return viewer(bundle, workspace, origin, env, target_of, on_spawn)

    monkeypatch.setattr(oso_launcher, "start_workbench", web)
    monkeypatch.setattr(oso_launcher, "start_viewer", view)
    args = _args(tmp_path, exit_after_ready=True, lan_only=mode == "managed")
    assert oso_launcher.launch(bundle, args) == 0
    assert len(seen) == 2
    for env in seen:
        assert env["OS_OPTICS_OFFLINE_MODE"] == mode
        assert env["OPENSCI_CATALOG_CHECK_INTERVAL"] == ("120" if mode == "online" else "0")
    line = capsys.readouterr().out.splitlines()[-1]
    assert json.loads(line.removeprefix("OSO_READY "))["lan_only"] == (mode != "online")


def test_progress_lines_name_the_real_steps_in_order(monkeypatch, tmp_path, capsys):
    bundle, calls = _fake_start(monkeypatch, tmp_path)
    assert oso_launcher.launch(bundle, _args(tmp_path, exit_after_ready=True)) == 0
    out = capsys.readouterr().out.splitlines()
    steps = [line for line in out if line.startswith("-> ")]
    assert steps == ["-> Checking this computer (IPv4 loopback 127.0.0.1)...",
                     f"-> Preparing the data folder: {bundle.data}",
                     "-> Starting the 3D viewer...",
                     "-> Starting the workbench (the first start can take a minute)..."]
    assert calls == ["loopback", "workbench", "viewer"]
    assert not any("%" in line for line in steps)  # no invented percentages
    assert out[-2] == f"OS Optics : workbench http://127.0.0.1:41000/ (Viewer http://127.0.0.1:41001/); workspace " \
                      f"{(tmp_path / 'ws').resolve()}"  # unchanged in English (no version in this bundle)
    assert out[-1].startswith("OSO_READY ")  # the machine-readable line is unchanged and last


def test_a_port_retry_and_the_browser_are_progress_steps_too(monkeypatch, tmp_path, capsys):
    bundle, calls = _fake_start(monkeypatch, tmp_path, busy=1)
    opened = []
    monkeypatch.setitem(sys.modules, "webbrowser", types.SimpleNamespace(open=lambda url: opened.append(url) or True))
    assert oso_launcher.launch(bundle, _args(tmp_path, no_browser=False)) == 0
    steps = [line for line in capsys.readouterr().out.splitlines() if line.startswith("-> ")]
    viewer = "-> Starting the 3D viewer..."
    workbench = "-> Starting the workbench (the first start can take a minute)..."
    retry = "-> The workbench port was taken; trying another port..."
    assert steps[2:] == [viewer, workbench, retry, viewer, workbench, "-> Opening the workbench in your browser..."]
    assert opened == ["http://127.0.0.1:41000/?token=t"]


def test_a_workbench_that_ends_by_itself_is_said(monkeypatch, tmp_path, capsys):
    bundle, _calls = _fake_start(monkeypatch, tmp_path)
    monkeypatch.setattr(_Proc, "returncode", 7)
    assert oso_launcher.launch(bundle, _args(tmp_path)) == 7
    err = capsys.readouterr().err
    assert "The workbench stopped by itself (exit code 7)" in err and "workbench.log" in err


def test_progress_and_ready_lines_in_chinese(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", "zh-CN")
    bundle, _calls = _fake_start(monkeypatch, tmp_path, viewer_info={"disabled": "EMBED_ENDPOINT_UNPROTECTED",
                                                                     "reason": "r", "folder": None})
    assert oso_launcher.launch(bundle, _args(tmp_path, exit_after_ready=True)) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "-> 正在检查本机环境（IPv4 回环地址 127.0.0.1）……"
    assert "（3D 查看器已关闭）" in out[-2] and "工作台 http://127.0.0.1:41000/" in out[-2]
    ready = json.loads(out[-1][len("OSO_READY "):])
    assert ready["viewer"]["disabled"] == "EMBED_ENDPOINT_UNPROTECTED" and ready["product"] == "OS Optics"


def test_the_viewer_off_warning_in_chinese_names_the_folder_and_keeps_the_code():
    info = {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "folder": "/home",
            "reason": "the parent folder /home belongs to another user"}
    text = oso_launcher.viewer_off_warning(info, None, "zh-CN")
    assert "上级文件夹 /home 属于其他用户" in text and text.endswith("[EMBED_ENDPOINT_UNPROTECTED]")
    assert "\n" not in text and "其余功能均可正常使用" in text
    shared = info | {"reason": "the parent folder /home can be changed by other users"}
    assert "上级文件夹 /home 可被其他用户修改" in oso_launcher.viewer_off_warning(shared, None, "zh-CN")
    assert oso_launcher.viewer_off_warning(info, None, "en").startswith("OS Optics: the 3D viewer is off")


# ------------------------------------------------------------------------------------------------- the shell launcher

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell launcher")
@pytest.mark.parametrize("environ, chinese", [
    ({"LANG": "zh_CN.UTF-8"}, True), ({"LANG": "en_US.UTF-8"}, False), ({"LANG": "C"}, False),
    ({"LANG": "en_US.UTF-8", "OSO_LANG": "zh-CN"}, True), ({"LC_ALL": "zh_CN.UTF-8", "OSO_LANG": "en"}, False)])
def test_launch_sh_reports_a_missing_python_in_the_users_language_with_exit_3(tmp_path, environ, chinese):
    import shutil
    if not shutil.which("sh"):
        pytest.skip("no sh")
    shutil.copy2(LAUNCHER_DIR / "launch.sh", tmp_path / "launch.sh")
    out = subprocess.run(["sh", str(tmp_path / "launch.sh")], env={"PATH": "/usr/bin:/bin", **environ},
                         capture_output=True)
    err = out.stderr.decode("utf-8")
    assert out.returncode == 3 and out.stdout == b""
    if chinese:
        assert err.startswith("OS Optics 无法启动：找不到内置的 Python") and "\n可以尝试：" in err
    else:
        assert err.startswith("OS Optics could not start: the bundled Python is missing") and "\nWhat to try: " in err


def test_launch_cmd_pauses_only_after_an_error_and_keeps_the_exit_code():
    lines = [line.strip() for line in (LAUNCHER_DIR / "launch.cmd").read_text(encoding="utf-8").splitlines()]
    run = next(i for i, line in enumerate(lines) if "oso_launcher.py" in line and not line.lower().startswith("rem"))
    assert lines[run + 1] == 'set "OSO_RC=%ERRORLEVEL%"'
    assert lines[run + 2] == 'if "%OSO_RC%"=="0" exit /b 0'
    rest = [line for line in lines[run + 3:] if not line.lower().startswith("rem")]
    assert rest[:3] == ['if "%OSO_RC%"=="149" exit /b 149', "call :oso_pause", "exit /b %OSO_RC%"]
    sub = lines.index(":oso_pause")
    body = lines[sub + 1:lines.index("goto :eof", sub) + 1]
    assert body[0] == 'if "%OSO_NO_PAUSE%"=="1" goto :eof' and "pause" in body
    # only an argument-less start (a double-click) waits; --headless, --check and every other scripted start never do
    assert body[1] == 'if not "%OSO_PAUSE_OK%"=="1" goto :eof'
    assert body.index(body[1]) < body.index("pause")
    gate = lines.index('if "%~1"=="" set "OSO_PAUSE_OK=1"')
    assert lines[gate - 1] == 'set "OSO_PAUSE_OK="'  # an inherited value cannot turn the wait on
    first_call = next(i for i, line in enumerate(lines) if line.lower().startswith("call "))
    assert gate < first_call and gate < run
    # the missing-Python stop pauses too, then exits 3
    missing = next(i for i, line in enumerate(lines) if "bundled Python is missing" in line)
    assert lines[missing + 2:missing + 5] == ['set "OSO_RC=3"', "call :oso_pause", "exit /b 3"]
