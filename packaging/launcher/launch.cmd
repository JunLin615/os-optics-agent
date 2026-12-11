@echo off
rem OS Optics launcher for Windows: starts the OS Optics Viewer, then the private runtime with the OS Optics
rem workbench. Every setting below applies to OS Optics' own child processes only; the calling console and the
rem system proxy settings are left as they are.
rem
rem   launch.cmd [--workspace DIR] [--no-browser] [--lan-only] [--check] [--print-env] [--exit-after-ready]
rem
rem LAN model hosts that must bypass an HTTP(S) proxy: one per line in data\oso\lan-model-hosts.txt, or
rem OSO_LAN_MODEL_HOSTS=host1,host2. Set OSO_DATA_DIR to keep settings and sessions outside this folder.
setlocal EnableExtensions DisableDelayedExpansion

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
if exist "%OSO_DATA%\oso\lan-model-hosts.txt" (
    for /f "usebackq eol=# tokens=1 delims=, " %%H in ("%OSO_DATA%\oso\lan-model-hosts.txt") do call :oso_np_add %%H
)
if defined OSO_LAN_MODEL_HOSTS for %%H in ("%OSO_LAN_MODEL_HOSTS:,=" "%") do call :oso_np_add %%~H
set "NO_PROXY=%OSO_NP%"

if "%OSO_LAUNCH_DRY_RUN%"=="1" (
    echo NO_PROXY=%NO_PROXY%
    if defined PYTHONHOME (echo PYTHONHOME=%PYTHONHOME%) else (echo PYTHONHOME=^<unset^>)
    echo OSO_ROOT=%OSO_ROOT%
    exit /b 0
)

if not exist "%OSO_ROOT%\runtime\python\python.exe" (
    echo OS Optics could not start: the bundled Python is missing; extract the whole OS Optics archive again. 1>&2
    exit /b 3
)
"%OSO_ROOT%\runtime\python\python.exe" -I "%OSO_ROOT%\app\launcher\oso_launcher.py" %*
exit /b %ERRORLEVEL%

:oso_np_add
if "%~1"=="" goto :eof
if not defined OSO_NP (
    set "OSO_NP=%~1"
    goto :eof
)
set "OSO_T=,%OSO_NP: =%,"
call set "OSO_U=%%OSO_T:,%~1,=%%"
rem substring replacement is case-insensitive: an unchanged string means the entry is new
if "%OSO_U%"=="%OSO_T%" set "OSO_NP=%OSO_NP%,%~1"
goto :eof
