@echo off
rem OS Optics launcher for Windows: starts the OS Optics Viewer and the private runtime with the OS Optics
rem workbench. Every setting below applies to OS Optics' own child processes only; the calling console and the
rem system proxy settings are left as they are.
rem
rem   launch.cmd [--workspace DIR] [--no-browser] [--lan-only] [--check] [--print-env] [--exit-after-ready]
rem   launch.cmd --print-paths [--workspace DIR]   (where your settings, skills and sessions are kept, as JSON)
rem
rem LAN model hosts that must bypass an HTTP(S) proxy: one per line in data\oso\lan-model-hosts.txt, or
rem OSO_LAN_MODEL_HOSTS=host1,host2 (names and addresses only: wildcards such as * or ? are not supported).
rem Set OSO_DATA_DIR to keep settings and sessions outside this folder.
rem When OS Optics started without arguments (a double-click) stops with an error, the window waits for a key so
rem that the messages stay readable (it would otherwise close at once). A start with any argument (--headless,
rem --check, --exit-after-ready, ...) never waits, so scripts are not blocked; OSO_NO_PAUSE=1 also turns the wait
rem off. The exit code is kept.
rem The messages of the Python launcher follow the Windows display language; OSO_LANG=en or OSO_LANG=zh-CN chooses.
setlocal EnableExtensions DisableDelayedExpansion

rem Only an argument-less start (a double-click) may pause after an error; scripted starts never wait.
set "OSO_PAUSE_OK="
if "%~1"=="" set "OSO_PAUSE_OK=1"

set "OSO_ROOT=%~dp0"
if "%OSO_ROOT:~-1%"=="\" set "OSO_ROOT=%OSO_ROOT:~0,-1%"

rem Never let the caller's Python point the bundled interpreter elsewhere.
set "PYTHONHOME="
set "PYTHONPATH="

rem Proxy bypass: keep every inherited entry (Windows environment names are case-insensitive, so NO_PROXY is
rem also no_proxy), add the IPv4 loopback, localhost and the configured LAN model hosts.
set "OSO_NP=%NO_PROXY%"
call :oso_np_add 127.0.0.1
call :oso_np_add localhost
set "OSO_DATA=%OSO_DATA_DIR%"
if not defined OSO_DATA set "OSO_DATA=%OSO_ROOT%\data"
if not exist "%OSO_DATA%\oso\lan-model-hosts.txt" goto :oso_hosts_done
for /f "usebackq eol=# tokens=1 delims=, " %%H in ("%OSO_DATA%\oso\lan-model-hosts.txt") do call :oso_np_add "%%~H"
:oso_hosts_done
rem cmd expands the comma substitution below as it reads the line, before an "if defined" on that line is tested,
rem and that of an undefined variable leaves stray quotes behind (an open "for ... in (" that swallows the
rem next lines): the substitution sits on a line that runs only when the variable is set.
rem Each host is passed to :oso_np_add in quotes, which it removes. A * or ? in the list would make "for" match
rem file names instead, so wildcards are not supported.
if not defined OSO_LAN_MODEL_HOSTS goto :oso_lan_done
for %%H in ("%OSO_LAN_MODEL_HOSTS:,=" "%") do call :oso_np_add "%%~H"
:oso_lan_done
set "NO_PROXY=%OSO_NP%"

rem No folder path or NO_PROXY value is expanded inside a parenthesised block below: a folder such as
rem "OSO-0.1.0-win-x64 (1)" would close the block early. Values are echoed with delayed expansion (!NAME!), which
rem keeps ( ) & ^ | < > literal.
if not "%OSO_LAUNCH_DRY_RUN%"=="1" goto :oso_start
setlocal EnableDelayedExpansion
echo(NO_PROXY=!NO_PROXY!
if defined PYTHONHOME goto :oso_dry_home
echo(PYTHONHOME=^<unset^>
goto :oso_dry_root
:oso_dry_home
echo(PYTHONHOME=!PYTHONHOME!
:oso_dry_root
echo(OSO_ROOT=!OSO_ROOT!
endlocal
exit /b 0

:oso_start
if exist "%OSO_ROOT%\runtime\python\python.exe" goto :oso_run
if not exist "%OSO_ROOT%\app" goto :oso_elsewhere
echo OS Optics could not start: the bundled Python is missing. 1>&2
echo What to try: extract the whole OS Optics archive again into a new, short folder such as C:\OSO. 1>&2
set "OSO_RC=3"
call :oso_pause
exit /b 3
:oso_elsewhere
rem A copy of this file, a link to it (cmd gives the folder of the link, not of its target), or a start inside the ZIP.
setlocal EnableDelayedExpansion
echo OS Optics could not start: this launch.cmd is not in the OS Optics folder but in "!OSO_ROOT!". 1>&2
endlocal
echo What to try: start the launch.cmd in the OS Optics folder. To start it from another place, make a shortcut 1>&2
echo to it, not a copy or a link. If you opened the ZIP archive, extract all of it first, for example to C:\OSO. 1>&2
set "OSO_RC=3"
call :oso_pause
exit /b 3
:oso_run
"%OSO_ROOT%\runtime\python\python.exe" -I "%OSO_ROOT%\app\launcher\oso_launcher.py" %*
set "OSO_RC=%ERRORLEVEL%"
if "%OSO_RC%"=="0" exit /b 0
rem 149 = 128 + SIGBREAK: the user stopped OS Optics with Ctrl+Break, which is no error
if "%OSO_RC%"=="149" exit /b 149
call :oso_pause
exit /b %OSO_RC%

rem Keep the window open after an error until a key is pressed; pause prints its prompt in the Windows display
rem language and returns at once when the input is empty (stdin from NUL, as the smoke starts it).
:oso_pause
if "%OSO_NO_PAUSE%"=="1" goto :eof
if not "%OSO_PAUSE_OK%"=="1" goto :eof
echo(
echo OS Optics stopped with an error, exit code %OSO_RC%. The messages above say what to try.
pause
goto :eof

:oso_np_add
if "%~1"=="" goto :eof
if defined OSO_NP goto :oso_np_merge
set "OSO_NP=%~1"
goto :eof
:oso_np_merge
set "OSO_T=,%OSO_NP: =%,"
call set "OSO_U=%%OSO_T:,%~1,=%%"
rem substring replacement is case-insensitive: an unchanged string means the entry is new
if "%OSO_U%"=="%OSO_T%" set "OSO_NP=%OSO_NP%,%~1"
goto :eof
