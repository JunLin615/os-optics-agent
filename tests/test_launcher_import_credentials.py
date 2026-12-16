"""--import-data and the runtime credentials file: a desktop start writes its own browser-session grant into
dsh/.credentials.yaml, so the older folder's API-key references and credential records (provider sign-ins and keys
saved in Models) merge by name instead of the whole file becoming a conflict; this installation's own records stay."""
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
                                     "identical_refs": [], "kept_refs": [], "added_records": [],
                                     "identical_records": [], "kept_records": [],
                                     "installation_records": ["client-connection/browser-session"]}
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
    assert report["credentials"]["added_refs"] == report["credentials"]["added_records"] == []
    assert report["credentials"]["kept_refs"] == report["credentials"]["kept_records"] == []


# The older folder's own records as the runtime writes them: provider sign-ins (llm-pi-ai grant), a key saved in
# Models (llm-pi-ai api-key), and the installation's signing keys and device-login journal, which are not the user's.
SIGN_INS = ("  llm-pi-ai/anthropic:\n    kind: grant\n    payload:\n      refresh: rt-dummy\n      access: at-dummy\n"
            "      expires: 1765900000000\n  llm-pi-ai/openai:\n    kind: api-key\n    key: sk-dummy-record\n")
INSTALLATION = ("  client-remote-connection/browser-session:\n    kind: grant\n    payload:\n      version: 1\n"
                "      secret: web-remote\n  host-authentication-token/device-credentials-0a1b:\n    kind: grant\n"
                "    payload:\n      version: 1\n      credentials: {}\n")
OLDER = ("version: 1\nrecords:\n  client-connection/browser-session:\n    kind: grant\n    payload:\n"
         "      version: 1\n      secret: web-grant\n" + SIGN_INS + INSTALLATION)


def records_of(text: str) -> dict[str, str]:
    """{record key: its lines} of a credentials file in the runtime's layout."""
    records, key = {}, None
    for line in text.split("records:\n", 1)[1].split("\nrefs:", 1)[0].splitlines():
        if not line.startswith("    "):
            key = line.strip().rstrip(":")
            records[key] = ""
        else:
            records[key] += line + "\n"
    return records


def test_the_older_folders_sign_ins_and_saved_keys_are_imported(new_bundle, old_bundle):
    write_tree(old_bundle / "data", {"dsh/.credentials.yaml": OLDER})
    data = new_bundle / "data"
    write_tree(data, {"dsh/.credentials.yaml": TARGET})
    report = run_import(new_bundle, old_bundle)
    text = read(data / "dsh/.credentials.yaml")
    assert records_of(text) == records_of(TARGET) | {key: value for key, value in records_of(OLDER).items()
                                                     if key.startswith("llm-pi-ai/")}
    assert SIGN_INS in text  # each record as the older file holds it
    assert "web-grant" not in text and "web-remote" not in text  # this installation's records stay its own
    assert report["credentials"] == {"path": "dsh/.credentials.yaml", "added_refs": [], "identical_refs": [],
                                     "kept_refs": [], "identical_records": [],
                                     "added_records": ["llm-pi-ai/anthropic", "llm-pi-ai/openai"], "kept_records": [],
                                     "installation_records": ["client-connection/browser-session",
                                                              "client-remote-connection/browser-session",
                                                              "host-authentication-token/device-credentials-0a1b"]}
    assert "dsh/.credentials.yaml" in report["copied"] and "dsh/.credentials.yaml" not in report["conflicts"]
    if os.name == "posix":
        assert stat.S_IMODE((data / "dsh/.credentials.yaml").stat().st_mode) == 0o600
    assert not any(secret in read(Path(report["report"])) for secret in ("rt-dummy", "at-dummy", "sk-dummy-record"))

    again = run_import(new_bundle, old_bundle)  # a repeated import: everything is already here
    assert read(data / "dsh/.credentials.yaml") == text and again["credentials"]["added_records"] == []
    assert again["credentials"]["identical_records"] == ["llm-pi-ai/anthropic", "llm-pi-ai/openai"]
    assert "dsh/.credentials.yaml" not in again["conflicts"] + again["copied"]


def test_a_sign_in_this_folder_has_too_keeps_its_value_and_the_older_file(new_bundle, old_bundle):
    write_tree(old_bundle / "data", {"dsh/.credentials.yaml": OLDER})
    data = new_bundle / "data"
    mine = TARGET + "  llm-pi-ai/anthropic:\n    kind: grant\n    payload:\n      refresh: rt-desktop\n"
    write_tree(data, {"dsh/.credentials.yaml": mine})
    report = run_import(new_bundle, old_bundle)
    text = read(data / "dsh/.credentials.yaml")
    assert "refresh: rt-desktop" in text and "rt-dummy" not in text and "key: sk-dummy-record" in text
    assert report["credentials"]["kept_records"] == ["llm-pi-ai/anthropic"]
    assert report["credentials"]["added_records"] == ["llm-pi-ai/openai"]
    assert "dsh/.credentials.yaml" in report["conflicts"]
    assert read(Path(report["conflicts_folder"]) / "dsh" / ".credentials.yaml") == OLDER

    again = run_import(new_bundle, old_bundle)  # the differing copy is already kept: not a new conflict
    assert "dsh/.credentials.yaml" in again["already_kept_conflicts"]
    assert "dsh/.credentials.yaml" not in again["conflicts"]


def test_a_record_this_text_merge_cannot_read_line_by_line_makes_the_file_a_whole_conflict():
    record = "version: 1\nrecords:\n  llm-pi-ai/x:\n    kind: grant\n    payload:\n"
    for unread in (record + "      note: |\n        first\n\n        # second\n",  # a block scalar
                   record + "      note: \"first\n\n        second\"\n",  # a blank line inside a value
                   record + "      note: \"first\n        # second\"\n",  # content that looks like a comment
                   record + "      a: 1\n  llm-pi-ai/x:\n    kind: api-key\n",  # a repeated key
                   record + "      a: 1\n  Not-A-Key:\n    kind: api-key\n"):  # outside the runtime's key grammar
        assert oso_launcher.merge_credentials(TARGET, unread) is None
        assert oso_launcher.merge_credentials(unread, TARGET) is None
    readable = record + "      a: 1\n\n  # a note between records\n  llm-pi-ai/y: {kind: api-key, key: k}\n"
    assert oso_launcher.merge_credentials(TARGET, readable)["added_records"] == ["llm-pi-ai/x", "llm-pi-ai/y"]
