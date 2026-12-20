"""The Windows batch files of the distribution (launch.cmd, the bin/*.cmd wrappers) and how programs run them,
checked without Windows: a model of cmd.exe's first parsing phase (percent expansion of a whole line before anything
on it runs, the step that breaks scripts in folders named like "OS Optics 光学 (1)"), and the command line the smoke
test hands to cmd.exe.

The model follows the documented batch-file rules (cmd /?, set /?, and the community reference "How does the Windows
Command Interpreter (CMD.EXE) parse scripts?"): %% is a literal %, %0-%9, %~dp0 and %* are the arguments, %NAME% is
removed when NAME is undefined, and %NAME:...% of an undefined NAME loses only "%NAME:" while the scan goes on, which
leaves the rest of the substitution, quotes included, in the line.

The model covers that first phase only, with the script started without arguments (an empty %*; a subroutine's %1 is
one plain host). It does not model the second percent expansion that CALL makes of its line (doubled carets and the
like), FOR's handling of wildcards in its list, or delayed expansion (the scripts keep it off); the subroutine calls
pass their argument in quotes so that CALL's second pass sees it quoted."""
from __future__ import annotations

import ntpath
import re
import sys

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402
import oso_smoke  # noqa: E402

LAUNCH_CMD = REPO / "packaging" / "launcher" / "launch.cmd"
#: A folder a user may extract to: spaces, CJK, a browser's "(1)" and other characters cmd treats specially.
AWKWARD_ROOT = "D:\\a\\_temp\\s\\OS Optics 光学 smoke (1)\\OSO-0.1.0 (x64) & co"
SPECIAL = "()&|<>^"


class CmdSyntaxError(Exception):
    pass


def phase1(line: str, env: dict[str, str], args: list[str]) -> str:
    """cmd.exe's percent expansion of one batch-file line. ``env`` keys are upper case; ``args[0]`` is the script."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c != "%":
            out.append(c)
            i += 1
            continue
        nxt = line[i + 1] if i + 1 < n else ""
        if nxt == "%":
            out.append("%")
            i += 2
        elif nxt == "*":
            out.append(" ".join(args[1:]))
            i += 2
        elif nxt.isdigit():
            out.append(args[int(nxt)] if int(nxt) < len(args) else "")
            i += 2
        elif nxt == "~":
            m = re.match(r"%~([fdpnxsatz]*)(\d)", line[i:])
            if not m:
                raise CmdSyntaxError(f"invalid path operator in {line!r}")
            arg = args[int(m.group(2))].strip('"') if int(m.group(2)) < len(args) else ""
            if "d" in m.group(1) or "p" in m.group(1):
                arg = ntpath.dirname(arg) + "\\"
            out.append(arg)
            i += len(m.group(0))
        else:
            end = line.find("%", i + 1)
            if end == -1:
                i += 1  # a lone % is dropped
                continue
            body = line[i + 1:end]
            if ":" in body:
                name, modifier = body.split(":", 1)
                if name.upper() not in env:
                    i += len(name) + 2  # only "%NAME:" goes; the scan continues after the colon
                    continue
                out.append(modify(env[name.upper()], modifier))
            else:
                out.append(env.get(body.upper(), ""))
            i = end + 1
    return "".join(out)


def modify(value: str, modifier: str) -> str:
    if modifier.startswith("~"):
        numbers = [int(x) for x in modifier[1:].split(",")]
        start = numbers[0]
        value = value[start:] if start >= 0 else value[len(value) + start:]
        if len(numbers) > 1:
            value = value[:numbers[1]] if numbers[1] >= 0 else value[:len(value) + numbers[1]]
        return value
    find, _, repl = modifier.partition("=")
    if find.startswith("*"):
        at = value.lower().find(find[1:].lower())
        return value if at < 0 else repl + value[at + len(find) - 1:]
    return re.sub(re.escape(find), lambda m: repl, value, flags=re.I) if find else value


def unquoted_specials(line: str) -> str:
    """The characters of SPECIAL that cmd's second phase sees outside quotes (not escaped with ^)."""
    out, quoted, escaped = [], False, False
    for c in line:
        if escaped:
            escaped = False
            continue
        if c == '"':
            quoted = not quoted
        elif not quoted and c == "^":
            escaped = True
            out.append(c)
        elif not quoted and c in SPECIAL:
            out.append(c)
    return "".join(out)


def simulate(text: str, env: dict[str, str], script: str, sub_args: list[str]) -> list[tuple[int, str, str]]:
    """Every line as cmd reads it, in file order, under ``env``: (number, source, expanded). Variables set by the
    script (set "NAME=value") are followed in file order; between "if not defined NAME goto :LABEL" and ":LABEL",
    NAME is defined; lines after the first label of a subroutine (":oso_...") see ``sub_args`` as %1."""
    env = {k.upper(): v for k, v in env.items()}
    guards: dict[str, str] = {}  # label -> variable that is defined until it
    in_sub = False
    lines = []
    for number, source in enumerate(text.splitlines(), 1):
        code = source.strip()
        if code.startswith(":"):
            label = code.split()[0].lower()
            for var in [v for lab, v in guards.items() if lab == label]:
                env.pop(var, None)
            guards.pop(label, None)
            in_sub = in_sub or (label.startswith(":oso_np") and "add" in label)
            continue
        args = [script, *sub_args] if in_sub else [script]
        expanded = phase1(source, env, args)
        lines.append((number, source, expanded))
        guard = re.match(r"if not defined (\w+) goto (:\w+)", code, re.I)
        if guard and guard.group(1).upper() not in env:
            env[guard.group(1).upper()] = "a,b"  # set, or the goto skips to the label
            guards[guard.group(2).lower()] = guard.group(1).upper()
        assign = re.match(r'(?:if not defined (\w+) )?set "(\w+)=(.*)"$', expanded.strip(), re.I)
        if assign and not (assign.group(1) and assign.group(1).upper() in env):
            if assign.group(3):
                env[assign.group(2).upper()] = assign.group(3)
            else:
                env.pop(assign.group(2).upper(), None)
    return lines


def problems(text: str, env: dict[str, str], script: str) -> list[str]:
    """Lines whose expansion changes what cmd's second phase sees: an odd number of quotes, or other unquoted
    special characters than the same line with plain values. A % expansion inside a multi-line ( ... ) block is
    refused outright (a ")" in a folder name closes such a block whatever the quotes on that line)."""
    plain_env = {k: re.sub(r"[^A-Za-z0-9.,\\:]", "x", v) for k, v in env.items()}
    plain_script = re.sub(r"[^A-Za-z0-9.\\:]", "x", script)
    sub_args = ["10.9.8.7"]
    found = []
    real = simulate(text, env, script, sub_args)
    plain = simulate(text, plain_env, plain_script, sub_args)
    depth = 0
    for (number, source, expanded), (_n, _s, expanded_plain) in zip(real, plain):
        code = source.strip()
        if code.lower().startswith("rem") or code.lower().startswith("@rem"):
            continue
        if depth and "%" in code.replace("%%", ""):
            found.append(f"line {number}: % expansion inside a ( ... ) block: {source}")
        if not code.lower().startswith("echo"):
            depth += unquoted_specials(expanded_plain).count("(") - unquoted_specials(expanded_plain).count(")")
        if expanded.count('"') % 2:
            found.append(f"line {number}: odd quotes after expansion: {expanded}")
        if unquoted_specials(expanded) != unquoted_specials(expanded_plain):
            found.append(f"line {number}: expansion adds unquoted {SPECIAL} characters: {expanded}")
    if depth:
        found.append(f"unbalanced ( ... ) blocks: depth {depth}")
    return found


#: The environments a user's start may have: nothing set, and everything set to awkward values.
BARE = {"PATH": "C:\\Windows\\system32"}
FULL = BARE | {"NO_PROXY": "corp.example,.intra.example", "OSO_LAN_MODEL_HOSTS": "10.20.30.40,gpu-node",
               "OSO_DATA_DIR": "E:\\OSO data (2) & more", "OS_OPTICS_DATA": "E:\\OSO data (2) & more",
               "OPENSCI_CATALOG_DIR": "E:\\cat (1)", "MPLCONFIGDIR": "E:\\mpl (1)", "MPLBACKEND": "Agg",
               "OPENSCI_CATALOG_CHECK_INTERVAL": "0", "PYTHONHOME": "C:\\py (1)", "OSO_LAUNCH_DRY_RUN": "1"}


@pytest.mark.parametrize("env", [BARE, FULL], ids=["nothing-set", "everything-set"])
def test_launch_cmd_survives_every_environment_and_an_awkward_folder(env):
    text = LAUNCH_CMD.read_text(encoding="utf-8")
    assert problems(text, env, AWKWARD_ROOT + "\\launch.cmd") == []


@pytest.mark.parametrize("env", [BARE, FULL], ids=["nothing-set", "everything-set"])
def test_the_bin_wrappers_survive_every_environment_and_an_awkward_folder(env):
    text = oso_bundle.WINDOWS_WRAPPER.format(name="os-optics-kit", module="os_optics_kit")
    assert problems(text, env, AWKWARD_ROOT + "\\bin\\os-optics-kit.cmd") == []


@pytest.mark.parametrize("env", [BARE, FULL, FULL | {"OS_OPTICS_KIT_LIVE_AUTO": "1"}],
                         ids=["nothing-set", "everything-set", "live-feed"])
def test_the_engines_wrapper_survives_every_environment_and_an_awkward_folder(env):
    text = oso_bundle.wrapper_text("os-optics", "os_optics", windows=True)
    assert problems(text, env, AWKWARD_ROOT + "\\bin\\os-optics.cmd") == []


def test_the_model_catches_the_undefined_substitution_of_run_48900340487():
    """The win-x64 smoke's 'which was unexpected at this time.': "if defined X" on the same line does not stop cmd
    from expanding %X:,=" "% first; with X undefined the line keeps an unclosed quote and "for ... in (", which
    swallowed the next lines up to the ")" of a comment that ends "(!NAME!), which"."""
    old = ('if defined OSO_LAN_MODEL_HOSTS for %%H in ("%OSO_LAN_MODEL_HOSTS:,=" "%") do call :oso_np_add %%~H\n'
           'set "NO_PROXY=%OSO_NP%"\n')
    expanded = phase1(old.splitlines()[0], {}, ["launch.cmd"])
    assert expanded == 'if defined OSO_LAN_MODEL_HOSTS for %H in (",=" "oso_np_add %~H'
    assert any("odd quotes" in p for p in problems(old, BARE, "C:\\OSO\\launch.cmd"))
    assert problems(old, FULL, "C:\\OSO\\launch.cmd") == []  # why the environment check (hosts set) passed


def test_the_model_catches_an_unquoted_folder_and_a_block():
    assert any("adds unquoted" in p for p in problems('set OSO_X=%~dp0\n', BARE, AWKWARD_ROOT + "\\x.cmd"))
    block = 'if exist x (\n  "%~dp0python.exe" -I\n)\n'
    assert any("inside a ( ... ) block" in p for p in problems(block, BARE, "C:\\OSO\\x.cmd"))


def test_the_lan_host_substitution_only_runs_when_the_hosts_are_set():
    lines = LAUNCH_CMD.read_text(encoding="utf-8").splitlines()
    (at,) = [i for i, line in enumerate(lines) if "%OSO_LAN_MODEL_HOSTS:" in line]
    assert re.fullmatch(r"if not defined OSO_LAN_MODEL_HOSTS goto :\w+", lines[at - 1].strip(), re.I)
    assert not lines[at].strip().lower().startswith("if defined")


def test_every_substitution_in_the_batch_files_is_of_a_variable_that_is_set():
    """%NAME:...% is safe only where NAME is certainly defined: set by the script from %~dp0, inside the subroutine
    that is reached with it set, or after an "if not defined NAME goto" guard."""
    wrapper = oso_bundle.WINDOWS_WRAPPER.format(name="x", module="x")
    for text in (LAUNCH_CMD.read_text(encoding="utf-8"), wrapper):
        lines = text.splitlines()
        for i, line in enumerate(lines):
            for name in re.findall(r"(?<!%)%(\w+):", line.replace("%%", "")):
                guarded = re.fullmatch(rf"if not defined {name} goto :\w+", lines[i - 1].strip(), re.I)
                assert guarded or name.upper() in ("OSO_ROOT", "OSO_NP", "OSO_T"), (name, line)


@pytest.mark.parametrize("text", [LAUNCH_CMD.read_text(encoding="utf-8"),
                                  oso_bundle.WINDOWS_WRAPPER.format(name="x", module="x")], ids=["launch", "wrapper"])
def test_batch_files_quote_every_path_and_keep_delayed_expansion_off(text):
    code = [line.strip() for line in text.splitlines() if not line.strip().lower().startswith("rem")]
    assert any(re.fullmatch(r"setlocal EnableExtensions DisableDelayedExpansion", line, re.I) for line in code)
    for line in code:
        for match in re.finditer(r"%(~dp0|OSO_ROOT%|OSO_DATA%|OSO_BIN_ROOT%|OSO_BIN_DATA%)", line):
            before = line[:match.start()]
            assert before.count('"') % 2 == 1, f"unquoted path in: {line}"
        assert "%~" not in line or "%~dp0" in line or "%~1" in line or "%%~" in line, line
    assert not any("%~" in line for line in text.splitlines() if line.strip().lower().startswith("rem"))


# ------------------------------------------------------------------------------------------------- the smoke's command line

def test_the_smoke_runs_batch_files_through_cmd_s():
    line = oso_smoke.windows_command_line(
        [AWKWARD_ROOT + "\\bin\\os-optics-kit.cmd", "cases", "copy", "ideal-lens-focus", "--dest",
         "C:\\Users\\RUNNER~1\\Temp\\kit case\\", ""], "C:\\Windows\\system32\\cmd.exe")
    assert line == ('"C:\\Windows\\system32\\cmd.exe" /d /v:off /s /c ""' + AWKWARD_ROOT + '\\bin\\os-optics-kit.cmd" '
                    'cases copy ideal-lens-focus --dest "C:\\Users\\RUNNER~1\\Temp\\kit case\\\\" """')
    # what cmd runs after /s strips the outer quotes: every special character of the path stays quoted
    inner = line.split(" /d /v:off /s /c ", 1)[1][1:-1]
    assert unquoted_specials(inner) == "" and inner.count('"') % 2 == 0


def test_the_smoke_keeps_delayed_expansion_off_for_an_exclamation_mark():
    """A registry DelayedExpansion=1 would expand !NAME! on the command line even inside quotes; /v:off (before /s /c,
    as cmd /? orders the switches) turns it off for this cmd.exe."""
    line = oso_smoke.windows_command_line(["C:\\OSO!x!\\launch.cmd", "a!b"], "cmd.exe")
    assert line == '"cmd.exe" /d /v:off /s /c ""C:\\OSO!x!\\launch.cmd" "a!b""'
    switches = line.split('"cmd.exe" ', 1)[1].split(' "', 1)[0].split()
    assert switches == ["/d", "/v:off", "/s", "/c"]


def test_launch_cmd_passes_every_lan_host_to_the_subroutine_quoted():
    lines = [line.strip() for line in LAUNCH_CMD.read_text(encoding="utf-8").splitlines()]
    calls = [line for line in lines if line.lower().startswith("for ") and "call :oso_np_add" in line]
    assert len(calls) == 2 and all(line.endswith('call :oso_np_add "%%~H"') for line in calls)
    (sub,) = [i for i, line in enumerate(lines) if line.lower() == ":oso_np_add"]
    assert '"%~1"' in lines[sub + 1]  # the subroutine removes the quotes
    assert any("wildcards" in line and line.lower().startswith("rem") for line in lines)


@pytest.mark.parametrize("arg", ['say "hi"', "50%", "two\nlines"])
def test_the_smoke_refuses_arguments_cmd_would_change(arg):
    with pytest.raises(ValueError):
        oso_smoke.windows_command_line(["C:\\OSO\\launch.cmd", arg])


def test_the_smoke_uses_cmd_s_for_batch_files_only(monkeypatch):
    monkeypatch.setattr(oso_smoke, "WINDOWS", True)
    assert oso_smoke.Smoke.command(["C:\\OSO (1)\\launch.cmd", "--check"]).startswith('"')
    assert " /d /v:off /s /c " in oso_smoke.Smoke.command(["C:\\OSO (1)\\launch.cmd", "--check"])
    assert oso_smoke.Smoke.command(["C:\\OSO (1)\\runtime\\python\\python.exe", "-V"]) == \
        ["C:\\OSO (1)\\runtime\\python\\python.exe", "-V"]
    monkeypatch.setattr(oso_smoke, "WINDOWS", False)
    assert oso_smoke.Smoke.command(["/opt/OSO (1)/launch.sh", "--check"]) == ["/opt/OSO (1)/launch.sh", "--check"]
