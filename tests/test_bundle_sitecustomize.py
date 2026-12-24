"""The bundled Python's sitecustomize (packaging/python/sitecustomize.py): on Windows, temporary folders that inherit
their parent's access, so a script in the app's sandbox can write into what tempfile.mkdtemp and TemporaryDirectory
make (Python 3.12.4+ gives such a folder an access list of its own, which the sandbox's inherited grant never
reaches); elsewhere nothing changes. Also the build step that ships it and the smoke check that proves it."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402
import oso_smoke  # noqa: E402

SOURCE = REPO / "packaging" / "python" / "sitecustomize.py"
LOCK = oso_bundle.load_lock()
WINDOWS = sys.platform == "win32"


def load_customization():
    """The file as a module of another name (its top-level install only acts on Windows, and only once per process:
    the helpers are what these tests call)."""
    spec = importlib.util.spec_from_file_location("oso_sitecustomize_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fresh_tempfile():
    """A private copy of the standard library's tempfile module (patching it leaves this process's tempfile alone)."""
    spec = importlib.util.find_spec("tempfile")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def python(code: str, *, customize: bool = True, flags=(), env: dict | None = None):
    """Run ``code`` in a new interpreter; ``customize`` puts the sitecustomize on sys.path ahead of any other."""
    environ = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "OSO_PYTHON_TEMPFILE_INHERIT", "OPENBLAS_NUM_THREADS")}
    if customize:
        environ["PYTHONPATH"] = str(SOURCE.parent)
    environ.update(env or {})
    out = subprocess.run([sys.executable, *flags, "-c", code], capture_output=True, text=True, env=environ,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_openblas_gets_one_thread_unless_the_environment_names_a_count():
    """Every platform: OpenBLAS reserves a buffer per thread in each copy numpy and scipy load (about 0.8 GB of commit
    per process on a 12-thread machine); one thread is the default, a count already set wins, -s -P keep it, and
    without the customization nothing is set."""
    code = "import json, os\nprint(json.dumps(os.environ.get('OPENBLAS_NUM_THREADS')))\n"
    assert python(code) == "1"
    assert python(code, flags=["-s", "-P"]) == "1"
    assert python(code, env={"OPENBLAS_NUM_THREADS": "4"}) == "4"
    assert python(code, customize=False) is None


def test_the_smoke_probe_folder_takes_a_file_and_inherits_on_windows():
    """The python-tempdir smoke probe, with the customization: the folder takes a file and on Windows its access list
    is not protected (it inherits). Without it, Python 3.12.4+ on Windows protects the list (the defect)."""
    doc = python(oso_smoke.TEMPDIR_PROBE)
    assert doc["wrote"] is True
    assert doc["inherit"] is WINDOWS
    assert doc["protected"] is (False if WINDOWS else None)
    plain = python(oso_smoke.TEMPDIR_PROBE, customize=False)
    assert plain["inherit"] is False
    if WINDOWS and sys.version_info >= (3, 12, 4):
        assert plain["protected"] is True, "CPython's own mkdtemp no longer protects the folder: is the patch needed?"


@pytest.mark.skipif(not WINDOWS, reason="the patch acts on Windows only")
def test_tempfile_is_patched_lazily_at_first_import_and_the_hook_leaves():
    doc = python("import sys\n"
                 "before = 'tempfile' in sys.modules\n"
                 "hooked = any(getattr(f, '__name__', '') == '_TempfileHook' for f in sys.meta_path)\n"
                 "from tempfile import mkdtemp, TemporaryDirectory\n"
                 "import tempfile, json\n"
                 "after = any(getattr(f, '__name__', '') == '_TempfileHook' for f in sys.meta_path)\n"
                 "print(json.dumps([before, hooked, after, getattr(mkdtemp, '__oso_inherit__', False),\n"
                 "                  tempfile.mkdtemp is mkdtemp, tempfile.mkdtemp.__wrapped__.__module__]))\n")
    assert doc == [False, True, False, True, True, "tempfile"]


def test_looking_for_tempfile_before_its_import_keeps_the_hook():
    """find_spec, and running a private copy of the module, before the first import: the import is still patched, and
    only then the hook leaves. The hook is put in by hand where the customization does not install it (not Windows)."""
    doc = python("import importlib.util, json, sys, sitecustomize\n"
                 "hook = sitecustomize._TempfileHook\n"
                 "assert 'tempfile' not in sys.modules\n"
                 "if hook not in sys.meta_path:\n"
                 "    sitecustomize._install()\n"
                 "spec = importlib.util.find_spec('tempfile')\n"
                 "found = [spec.name, hook in sys.meta_path]\n"
                 "spec.loader.exec_module(importlib.util.module_from_spec(spec))\n"
                 "copied = hook in sys.meta_path\n"
                 "import tempfile\n"
                 "print(json.dumps([*found, copied, tempfile.mkdtemp.__oso_inherit__, hook in sys.meta_path]))\n")
    assert doc == ["tempfile", True, True, True, False]


@pytest.mark.skipif(not WINDOWS, reason="the patch acts on Windows only")
def test_a_wrapper_launch_keeps_it():
    """The wrappers' -s -P (no user site, no script folder on sys.path) still import sitecustomize: only -S skips it.
    The built bundle's own -I and -s -P launches, with the file in the standard library folder, are the smoke's
    python-tempdir check and the build's BundleBuilder.sitecustomize."""
    doc = python("import json, sys, tempfile\n"
                 "print(json.dumps([sys.flags.no_site, getattr(tempfile.mkdtemp, '__oso_inherit__', False)]))\n",
                 flags=["-s", "-P"])
    assert doc == [0, True]


@pytest.mark.skipif(not WINDOWS, reason="the patch acts on Windows only")
def test_the_switch_turns_the_patch_off():
    doc = python("import json, tempfile\nprint(json.dumps(getattr(tempfile.mkdtemp, '__oso_inherit__', False)))\n",
                 env={"OSO_PYTHON_TEMPFILE_INHERIT": "0"})
    assert doc is False


@pytest.mark.skipif(WINDOWS, reason="POSIX keeps CPython's own tempfile")
def test_posix_keeps_cpythons_private_folders():
    doc = python("import json, os, stat, tempfile\n"
                 "d = tempfile.mkdtemp()\n"
                 "print(json.dumps([getattr(tempfile.mkdtemp, '__oso_inherit__', False), stat.S_IMODE(os.stat(d).st_mode)]))\n"
                 "os.rmdir(d)\n")
    assert doc == [False, 0o700]


def test_the_inheriting_mkdtemp_is_cpythons_apart_from_the_mode(tmp_path, monkeypatch):
    """The patched function on a private tempfile copy (any platform): str and bytes arguments, prefix, suffix and
    dir, an absolute path, the audit event, another name when one is taken, FileExistsError when none is free,
    TemporaryDirectory made by it and removed at its end."""
    custom, tf = load_customization(), fresh_tempfile()
    original = tf.mkdtemp
    custom._patch(tf)
    assert tf.mkdtemp is not original and tf.mkdtemp.__oso_inherit__ and tf.mkdtemp.__wrapped__ is original
    assert tf.mkdtemp.__doc__ == original.__doc__
    custom._patch(tf)  # idempotent
    assert tf.mkdtemp.__wrapped__ is original

    audits = []
    monkeypatch.setattr(sys, "audit", lambda event, *args: audits.append((event, *args)))
    made = tf.mkdtemp(suffix=".s", prefix="p-", dir=str(tmp_path))
    assert os.path.isdir(made) and os.path.isabs(made) and os.path.dirname(made) == str(tmp_path)
    name = os.path.basename(made)
    assert name.startswith("p-") and name.endswith(".s")
    assert audits == [("tempfile.mkdtemp", made)]
    raw = tf.mkdtemp(prefix=b"b-", dir=os.fsencode(tmp_path))
    assert isinstance(raw, bytes) and os.path.basename(raw).startswith(b"b-")

    # a taken name: the next candidate
    (tmp_path / "p-taken").mkdir()
    names = iter(["taken", "free"])
    monkeypatch.setattr(tf, "_get_candidate_names", lambda: names)
    assert os.path.basename(tf.mkdtemp(prefix="p-", dir=str(tmp_path))) == "p-free"
    # no free name at all
    monkeypatch.setattr(tf, "TMP_MAX", 3)
    monkeypatch.setattr(tf, "_get_candidate_names", lambda: iter(["taken"] * 3))
    with pytest.raises(FileExistsError):
        tf.mkdtemp(prefix="p-", dir=str(tmp_path))
    monkeypatch.undo()

    with tf.TemporaryDirectory(dir=str(tmp_path)) as folder:
        (tmp_path / folder / "f.txt").write_text("x", encoding="utf-8")
        assert os.path.basename(folder).startswith(tf.gettempprefix())
    assert not os.path.exists(folder)


def test_an_unknown_tempfile_is_left_alone():
    custom = load_customization()
    odd = SimpleNamespace(mkdtemp=lambda *a: "x")
    before = odd.mkdtemp
    custom._patch(odd)
    assert odd.mkdtemp is before


def builder_for(tmp_path, windows, monkeypatch, answer):
    builder = oso_bundle.BundleBuilder.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.work, builder.windows, builder.lock, builder.computed = \
        tmp_path / "OSO", tmp_path / "work", windows, LOCK, {}
    builder.work.mkdir()
    builder.runtimes = SimpleNamespace(python=tmp_path / "python")
    stdlib = builder.stdlib()
    stdlib.mkdir(parents=True)
    (stdlib / "tempfile.py").write_text("", encoding="utf-8")
    calls = []

    def run(argv, *, env=None, capture=False, **kw):
        calls.append(argv)
        where = str(stdlib / oso_bundle.SITECUSTOMIZE) if answer[0] is None else answer[0]
        return SimpleNamespace(stdout=json.dumps([where, answer[1]]) + "\n", returncode=0)

    monkeypatch.setattr(oso_bundle, "run", run)
    return builder, stdlib, calls


@pytest.mark.parametrize("windows", [True, False])
def test_the_build_puts_it_in_the_standard_library_and_checks_a_wrapper_launch(tmp_path, monkeypatch, windows):
    builder, stdlib, calls = builder_for(tmp_path, windows, monkeypatch, (None, windows))
    minor = ".".join(LOCK["python"]["version"].split(".")[:2])
    assert stdlib == builder.stage / ("runtime/python/Lib" if windows else f"runtime/python/lib/python{minor}")
    builder.sitecustomize()
    shipped = stdlib / oso_bundle.SITECUSTOMIZE
    assert shipped.read_bytes() == SOURCE.read_bytes()
    assert calls[0][1:3] == ["-s", "-P"]  # the wrappers' flags
    assert builder.computed["sitecustomize"] == {"path": shipped.relative_to(builder.stage).as_posix(),
                                                 "sha256": oso_bundle.sha256_file(SOURCE), "tempfile_inherit": windows}
    with pytest.raises(oso_bundle.BuildError, match="already has"):
        builder.sitecustomize()


@pytest.mark.parametrize("answer", [("elsewhere/sitecustomize.py", True), (None, False)])
def test_the_build_refuses_a_launch_that_does_not_load_it(tmp_path, monkeypatch, answer):
    builder, _, _ = builder_for(tmp_path, True, monkeypatch, answer)
    with pytest.raises(oso_bundle.BuildError, match="-s -P launch"):
        builder.sitecustomize()


@pytest.mark.parametrize("target", sorted(oso_bundle.TARGETS))
def test_the_layout_requires_it(tmp_path, target):
    from test_bundle_layout import fake_bundle

    root = fake_bundle(tmp_path / f"OSO-0.1.0-{target}", target)
    version = LOCK["harness"]["plugin"]["version"]
    assert oso_bundle.layout_problems(root, target, version, LOCK) == []
    rel = f"{oso_bundle.stdlib_rel(target == 'win-x64', LOCK['python']['version'])}/{oso_bundle.SITECUSTOMIZE}"
    (root / rel).unlink()
    assert f"missing {rel}" in oso_bundle.layout_problems(root, target, version, LOCK)
    assert any("sitecustomize.py" in p for p in oso_bundle.layout_problems(root, target, version))


def test_the_smoke_runs_the_tempdir_check_after_the_python_stack():
    assert oso_smoke.CHECKS.index("python-tempdir") == oso_smoke.CHECKS.index("python-stack") + 1
    assert callable(oso_smoke.Smoke.check_python_tempdir)


def test_the_smoke_check_fails_a_windows_python_without_it(tmp_path):
    """check_python_tempdir over a Python without the customization (this one, under -I and -s -P): PASS on POSIX, FAIL
    on Windows (a 3.12.4+ folder is protected there, an older one is not patched)."""
    smoke = oso_smoke.Smoke.__new__(oso_smoke.Smoke)
    smoke.python, smoke.scratch, smoke.netns, smoke.results = sys.executable, tmp_path, None, []
    smoke.check_python_tempdir()
    (result,) = smoke.results
    assert result["check"] == "python-tempdir"
    assert sorted(result["detail"]) == ["-I", "-s -P"]
    assert result["status"] == ("FAIL" if WINDOWS else "PASS")
    for doc in result["detail"].values():
        assert doc["wrote"] is True and doc["inherit"] is False


@pytest.mark.parametrize("saved_is_writable", [False, True])
def test_a_saved_font_list_is_used_from_a_folder_that_can_only_be_read(tmp_path, saved_is_writable):
    """Matplotlib takes a new temporary folder when MPLCONFIGDIR cannot be written (the agent's sandbox on Linux): the
    saved list is there before its font manager looks for one. A stand-in for Matplotlib decides as the real one."""
    saved, own, package = tmp_path / "saved", tmp_path / "own", tmp_path / "lib" / "matplotlib"
    for folder in (saved, own, package):
        folder.mkdir(parents=True)
    (saved / "fontlist-v9.json").write_text("[1]", encoding="utf-8")
    chosen = saved if saved_is_writable else own
    (package / "__init__.py").write_text(f"import os\nos.environ['MPLCONFIGDIR'] = {str(chosen)!r}\n"
                                         f"def get_cachedir():\n    return {str(chosen)!r}\n", encoding="utf-8")
    (package / "font_manager.py").write_text(
        f"import os\nfound = os.path.exists(os.path.join({str(chosen)!r}, 'fontlist-v9.json'))\n", encoding="utf-8")
    code = (f"import json, sys\nsys.path.insert(0, {str(package.parent)!r})\nfrom matplotlib import font_manager\n"
            "print(json.dumps(font_manager.found))\n")
    assert python(code, env={"MPLCONFIGDIR": str(saved)}) is True
    if not saved_is_writable:
        (own / "fontlist-v9.json").unlink()
        assert python(code, env={"MPLCONFIGDIR": str(saved)}, customize=False) is False
        assert python(code, env={"MPLCONFIGDIR": str(tmp_path / "missing")}) is False  # never an error
