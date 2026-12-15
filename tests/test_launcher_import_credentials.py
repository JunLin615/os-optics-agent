"""--import-data and the runtime credentials file: a desktop start writes its own browser-session grant into
dsh/.credentials.yaml, so the older folder's API-key references merge by name instead of the whole file becoming a
conflict."""
from __future__ import annotations

import os
import stat
from pathlib import Path

from test_launcher_user_data import oso_launcher, read, run_import, write_tree, new_bundle, old_bundle  # noqa: F401

TARGET = ("version: 1\nrecords:\n  client-connection/browser-session:\n    kind: grant\n    payload:\n"
          "      version: 1\n      secret: desktop-grant\n")
INCOMING = ("version: 1\nrecords:\n  client-connection/browser-session:\n    kind: grant\n    payload:\n"
            "      version: 1\n      secret: web-grant\nrefs:\n  LAB_GATEWAY_API_KEY: sk-dummy-web\n")


def test_an_api_key_reference_is_added_to_the_desktop_credentials(new_bundle, old_bundle):
    write_tree(old_bundle / "data", {"dsh/.credentials.yaml": INCOMING})
    data = new_bundle / "data"
    write_tree(data, {"dsh/.credentials.yaml": TARGET})
    report = run_import(new_bundle, old_bundle)
    text = read(data / "dsh/.credentials.yaml")
    assert "LAB_GATEWAY_API_KEY: sk-dummy-web" in text  # the key the imported default model needs
    assert "secret: desktop-grant" in text and "web-grant" not in text  # this installation's grant stays
    assert "dsh/.credentials.yaml" not in report["conflicts"]
    assert report["credentials"] == {"path": "dsh/.credentials.yaml", "added_refs": ["LAB_GATEWAY_API_KEY"],
                                     "kept_refs": []}
    if os.name == "posix":
        assert stat.S_IMODE((data / "dsh/.credentials.yaml").stat().st_mode) == 0o600
    assert "sk-dummy-web" not in read(Path(report["report"]))  # names only in the report


def test_a_reference_with_another_value_keeps_this_folders_value_and_the_older_file(new_bundle, old_bundle):
    write_tree(old_bundle / "data", {"dsh/.credentials.yaml": INCOMING + "  OTHER_KEY: b\n"})
    data = new_bundle / "data"
    write_tree(data, {"dsh/.credentials.yaml": TARGET + "refs:\n  LAB_GATEWAY_API_KEY: sk-desktop\n"})
    report = run_import(new_bundle, old_bundle)
    text = read(data / "dsh/.credentials.yaml")
    assert "LAB_GATEWAY_API_KEY: sk-desktop" in text and "OTHER_KEY: b" in text
    assert report["credentials"]["kept_refs"] == ["LAB_GATEWAY_API_KEY"]
    assert "dsh/.credentials.yaml" in report["conflicts"]
    assert read(Path(report["conflicts_folder"]) / "dsh" / ".credentials.yaml") == INCOMING + "  OTHER_KEY: b\n"


def test_an_unknown_layout_is_still_a_whole_file_conflict():
    assert oso_launcher.merge_credentials("keys: newer\n", INCOMING) is None
    assert oso_launcher.merge_credentials(TARGET, "version: 1\nrefs:\n  K: |\n    multi\n") is None


def test_a_repeated_import_with_nothing_new_is_not_a_conflict(new_bundle, old_bundle):
    write_tree(old_bundle / "data", {"dsh/.credentials.yaml": INCOMING})
    data = new_bundle / "data"
    merged_once = TARGET + "refs:\n  LAB_GATEWAY_API_KEY: sk-dummy-web\n"
    write_tree(data, {"dsh/.credentials.yaml": merged_once})
    report = run_import(new_bundle, old_bundle)
    assert read(data / "dsh/.credentials.yaml") == merged_once  # untouched
    assert "dsh/.credentials.yaml" not in report["conflicts"]
    assert report["credentials"] == {"path": "dsh/.credentials.yaml", "added_refs": [], "kept_refs": []}
