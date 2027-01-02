"""OS Optics on Windows: the program inside ``bin\\os-optics.exe``, ``bin\\os-optics-kit.exe`` and ``bin\\os-optics-lens.exe``.

Each of them is a small launcher with this file appended (tools/oso_bundle.py tool_exe, which adds the last line: the
call of ``run`` with the tool's module). The launcher starts ``runtime\\python\\python.exe -X utf8 -s -P <the .exe> <arguments>``
and passes the caller's arguments on as they were typed; cmd.exe, which reads the ``%*`` of the ``.cmd`` wrappers again
and changes ``& | < > ^ %`` and line breaks, takes no part. The rest of what the ``.cmd`` wrappers do is done here:
the bundled Python alone, and the folder's data unless the caller named other.

One difference: Python reads ``PYTHONHOME`` before any code runs, so a ``PYTHONHOME`` of another Python stops the
``.exe`` (as it stops every program of that kind). The workbench never passes one on; the ``.cmd`` files clear it.
"""

import os
import sys

LIVE_FEED_ENV = "OS_OPTICS_KIT_LIVE_AUTO"
LIVE_FEED_MODULE = "os_optics_kit.live.auto"


def defaults(root, data):
    """The variables a tool gets where the caller set none (or an empty one)."""
    return {
        "OPENSCI_CATALOG_DIR": os.path.join(data, "opensci", "catalog"),
        "OPENSCI_CATALOG_CHECK_INTERVAL": "3600",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": os.path.join(data, "mpl"),
        "OPENBLAS_NUM_THREADS": "1",
        "OS_OPTICS_USER_SKILLS": os.path.join(data, "dsh", "skills"),
        "OS_OPTICS_USER_SETTINGS": os.path.join(data, "oso", "settings.json"),
    }


def default_data(environ, root):
    """The folder's data; inside the installed desktop app (``resources\\payload`` beside ``app.asar``) the app's
    per-user data, the same folder as oso_launcher.default_desktop_data; with ``OSO_DATA_DIR``, the data folder the
    launcher made there."""
    if environ.get("LOCALAPPDATA") and os.path.exists(os.path.join(os.path.dirname(root), "app.asar")):
        return os.path.join(environ["LOCALAPPDATA"], "OS Optics")
    chosen = environ.get("OSO_DATA_DIR")
    if chosen and any(os.path.exists(os.path.join(chosen, *rel)) for rel in (
            ("opensci", "catalog"), ("oso", "lan-only"), ("oso", "offline"))):
        return chosen
    return os.path.join(root, "data")


def prepare(environ, root):
    """Give ``environ`` what the ``.cmd`` wrapper gives it."""
    for name in ("PYTHONHOME", "PYTHONPATH"):
        environ.pop(name, None)
    data = environ.get("OS_OPTICS_DATA") or default_data(environ, root)
    for name, value in defaults(root, data).items():
        if not environ.get(name):
            environ[name] = value
    # Like oso_launcher.apply_network_settings, including when invoked by hand before the first launch.
    interval = environ["OPENSCI_CATALOG_CHECK_INTERVAL"]
    if (environ.get("OSO_LAN_ONLY") == "1" or any(os.path.exists(os.path.join(data, "oso", name))
                                                 for name in ("lan-only", "offline"))
            or not (interval.isascii() and interval.isdecimal() and len(interval) <= 9)):
        environ["OPENSCI_CATALOG_CHECK_INTERVAL"] = "0"
    environ["PYTHONNOUSERSITE"] = "1"


def import_path(entries, exe, foreign, root):
    """``sys.path`` as ``-s -P -m`` has it: without the .exe, which Python puts first, and without the folders of the
    caller's PYTHONPATH (``foreign``; an empty entry there is the working folder), unless they are the bundled Python's."""
    def key(path):
        return os.path.normcase(os.path.abspath(path))
    inside = key(os.path.join(root, "runtime")) + os.sep
    dropped = {key(path) for path in foreign.split(os.pathsep)} if foreign else set()
    return [path for path in entries
            if key(path) != key(exe) and (key(path) not in dropped or key(path).startswith(inside))]


def chosen_module(module, environ, root):
    """The Engine's command line goes to the Kit's live feed where the launcher asks for it and the Kit has it."""
    feed = os.path.join(root, "runtime", "python", "Lib", "site-packages", "os_optics_kit", "live", "auto.py")
    return LIVE_FEED_MODULE if module == "os_optics" and environ.get(LIVE_FEED_ENV) and os.path.isfile(feed) else module


def run(module):
    exe = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(exe))
    sys.path[:] = import_path(sys.path, exe, os.environ.get("PYTHONPATH", ""), root)
    prepare(os.environ, root)
    import runpy  # noqa: PLC0415 (after sys.path is the bundle's)
    runpy.run_module(chosen_module(module, os.environ, root), run_name="__main__", alter_sys=True)
