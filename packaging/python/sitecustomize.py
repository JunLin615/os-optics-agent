"""OS Optics: the bundled Python's start-up customization (site.py imports it on every launch that does not use -S;
the bundle puts it in the standard library folder, so -s, -P, -I and the venvs made from this Python load it too).

Windows only: temporary folders a sandboxed process can write into. Python 3.12.4 and later give a folder that
``os.mkdir(path, 0o700)`` makes on Windows an access list of its own (full control for its owner, SYSTEM and
Administrators, nothing inherited), and ``tempfile.mkdtemp`` makes every folder that way, ``TemporaryDirectory``
included. The app's Windows sandbox (the ACL runner of the workspace-write mode) grants its writes as an inherited
entry of the workspace and of its temporary folder, so a script run there could make such a folder but write nothing
in it. Here ``tempfile.mkdtemp`` makes the folder with a plain ``os.mkdir`` under the same random name, so it inherits
the access of the folder it lies in, as on every Python before 3.12.4 (whose 0700 meant nothing on Windows); the rest
is CPython's own code. ``tempfile`` is patched when it is first imported, so a program that never uses it pays nothing.
Known limit: ``importlib.reload(tempfile)`` brings CPython's own ``mkdtemp`` back.
Elsewhere the tempfile patch is not installed. ``OSO_PYTHON_TEMPFILE_INHERIT=0`` turns the patch off.

Every platform: one OpenBLAS thread by default. OpenBLAS reserves a buffer for each thread it may use, in every copy
loaded (numpy's and scipy's wheels each ship one), so on a 12-thread machine an Engine or Kit process, a design script
or the Viewer held about 0.8 GB of committed memory, almost none of it used; a few conversations with helpers then
exhausted a 16 GB machine's commit and the desktop host died out of memory (kit#216 trial, 2026-12-21). With one
thread a process holds about 0.1 GB, and the Engine's work is as fast (a field-points run: 35-37 s either way, same
results): its arrays are small and its parallelism is processes (study workers), not BLAS threads. An
``OPENBLAS_NUM_THREADS`` already set wins.

Every platform: Matplotlib's saved font list is used from a folder this process may only read. The launcher saves the
list in ``MPLCONFIGDIR``, outside the agent's sandbox. Where the sandbox mounts that folder read-only (Linux,
bubblewrap), Matplotlib turns to a new temporary folder instead and would list the fonts again for each command that
plots; the saved list is copied into that folder first.
"""

import sys


def _inheriting_mkdtemp(tempfile, original):
    """``tempfile.mkdtemp`` (CPython 3.12's code) whose ``os.mkdir`` gives no mode: the folder inherits its access."""
    import errno
    import os

    def mkdtemp(suffix=None, prefix=None, dir=None):
        prefix, suffix, dir, output_type = tempfile._sanitize_params(prefix, suffix, dir)
        names = tempfile._get_candidate_names()
        if output_type is bytes:
            names = map(os.fsencode, names)
        for _ in range(tempfile.TMP_MAX):
            name = next(names)
            file = os.path.join(dir, prefix + name + suffix)
            sys.audit("tempfile.mkdtemp", file)
            try:
                os.mkdir(file)  # no 0o700: on Windows that mode is an access list that drops the inherited grants
            except FileExistsError:
                continue
            except PermissionError:
                # Windows raises this when a folder of the chosen name already exists.
                if os.name == "nt" and os.path.isdir(dir) and os.access(dir, os.W_OK):
                    continue
                raise
            return os.path.abspath(file)
        raise FileExistsError(errno.EEXIST, "No usable temporary directory name found")

    mkdtemp.__doc__ = original.__doc__
    mkdtemp.__wrapped__ = original
    mkdtemp.__oso_inherit__ = True
    return mkdtemp


def _patch(tempfile):
    """Replace ``tempfile.mkdtemp`` (``TemporaryDirectory`` calls the module's name, so it follows)."""
    original = getattr(tempfile, "mkdtemp", None)
    if original is None or getattr(original, "__oso_inherit__", False):
        return
    if not all(hasattr(tempfile, name) for name in ("_sanitize_params", "_get_candidate_names", "TMP_MAX")):
        return  # another tempfile than the one this was written for: leave it alone
    tempfile.mkdtemp = _inheriting_mkdtemp(tempfile, original)


class _TempfileHook:
    """A meta path finder that only waits for ``tempfile``: it finds the module with the finders after it, and patches
    the module as soon as its code has run, before any importer sees it. It leaves ``sys.meta_path`` once the module of
    ``sys.modules`` is patched, so a mere ``importlib.util.find_spec("tempfile")`` keeps it waiting."""

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name != "tempfile":
            return None
        for finder in [other for other in sys.meta_path if other is not cls]:
            find = getattr(finder, "find_spec", None)
            spec = find(name, path, target) if find is not None else None
            if spec is not None:
                break
        else:
            return None
        loader = spec.loader
        run = getattr(loader, "exec_module", None)
        if run is None:
            return spec

        def exec_module(module):
            run(module)
            try:
                _patch(module)
                if sys.modules.get(name) is module:
                    sys.meta_path.remove(cls)
            except Exception:  # never cost an import
                pass

        try:
            loader.exec_module = exec_module  # this file's loader instance only
        except Exception:
            pass
        return spec


def _install():
    import os

    if os.environ.get("OSO_PYTHON_TEMPFILE_INHERIT", "") == "0":
        return
    loaded = sys.modules.get("tempfile")
    if loaded is not None:
        _patch(loaded)
    else:
        sys.meta_path.insert(0, _TempfileHook)


def _blas_threads():
    """One OpenBLAS thread unless the environment names a count (read when numpy or scipy first loads OpenBLAS)."""
    import os

    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


class _FontListHook:
    """A meta path finder that only waits for ``matplotlib.font_manager``, which reads the font list when it is
    imported: by then Matplotlib has chosen its cache folder. It finds nothing itself, and stays in ``sys.meta_path``:
    leaving during the search would make that search skip the next finder."""

    def __init__(self, saved):
        self.saved = saved

    def find_spec(self, name, path=None, target=None):
        if name == "matplotlib.font_manager":
            try:
                self.copy(sys.modules["matplotlib"].get_cachedir())
            except Exception:  # without the list Matplotlib makes its own
                pass
        return None

    def copy(self, folder):
        import os
        import shutil

        if os.path.realpath(folder) == os.path.realpath(self.saved):
            return
        for name in os.listdir(self.saved):
            if name.startswith("fontlist-") and name.endswith(".json"):
                shutil.copyfile(os.path.join(self.saved, name), os.path.join(folder, name))


def _font_list():
    import os

    if os.environ.get("MPLCONFIGDIR"):  # read now: Matplotlib replaces it when it turns to a temporary folder
        sys.meta_path.insert(0, _FontListHook(os.environ["MPLCONFIGDIR"]))


for _step in (_blas_threads, _font_list):
    try:
        _step()
    except Exception:  # a start-up customization never stops Python from starting
        pass

if sys.platform == "win32":
    try:
        _install()
    except Exception:  # a start-up customization never stops Python from starting
        pass
