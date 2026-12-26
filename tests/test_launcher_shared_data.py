"""A data folder whose saved keys other accounts of the computer can read (os-optics-agent#37, item 8): --check and
the first start of that folder warn in plain words, naming the folder and what to do, and never stop the start or
change a permission. On Windows the answer comes from the ACL that the credentials' folder hands down to new files
(the runtime writes dsh/.credentials.yaml anew at each save) and from the file's own; the Windows calls are replaced
here, so these tests run everywhere. The desktop app's default %LOCALAPPDATA%\\OS Optics is private and does not
warn."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_shared_data", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)

ME = "S-1-5-21-1111111111-2222222222-3333333333-1001"
OTHER = "S-1-5-21-1111111111-2222222222-3333333333-1002"
SYSTEM, ADMINS, USERS, AUTH_USERS, EVERYONE = "S-1-5-18", "S-1-5-32-544", "S-1-5-32-545", "S-1-5-11", "S-1-1-0"
CREATOR_OWNER = "S-1-3-0"
FULL, READ_EXECUTE, MODIFY, GENERIC_ALL, APPEND = 0x1F01FF, 0x1200A9, 0x1301BF, 0x10000000, 0x4
ALLOW, DENY = 0, 1
OI, CI, IO, INHERITED = 0x1, 0x2, 0x8, 0x10
NAMES = {SYSTEM: "NT AUTHORITY\\SYSTEM", ADMINS: "BUILTIN\\Administrators", USERS: "BUILTIN\\Users",
         AUTH_USERS: "NT AUTHORITY\\Authenticated Users", EVERYONE: "Everyone", OTHER: "PC\\sam"}

#: %LOCALAPPDATA%\OS Optics, as it inherits from the user's profile: SYSTEM, Administrators and the user only.
PROFILE_ACL = [(ALLOW, OI | CI | INHERITED, FULL, SYSTEM), (ALLOW, OI | CI | INHERITED, FULL, ADMINS),
               (ALLOW, OI | CI | INHERITED, FULL, ME)]
#: A new folder such as C:\OSO, as it inherits from C:\ on a default Windows.
SYSTEM_DRIVE_ACL = [(ALLOW, OI | CI | INHERITED, FULL, ADMINS), (ALLOW, OI | CI | INHERITED, FULL, SYSTEM),
                    (ALLOW, OI | CI | INHERITED, READ_EXECUTE, USERS),
                    (ALLOW, OI | CI | INHERITED, MODIFY, AUTH_USERS),
                    (ALLOW, CI | INHERITED, APPEND, AUTH_USERS),  # create folders: folders only, no reading
                    (ALLOW, OI | CI | IO | INHERITED, GENERIC_ALL, CREATOR_OWNER)]


def windows_readers(data: Path, folder_acl, file_acl=None, names=None):
    names = NAMES if names is None else names
    acls = {data / "dsh": folder_acl, data: folder_acl, data / "dsh" / ".credentials.yaml": file_acl or []}
    return oso_launcher.windows_data_readers(data, aces=lambda path: acls[path], own_sid=lambda: ME,
                                             account_name=lambda sid: names.get(sid, sid))


def data_folder(tmp_path: Path, credentials: bool = True) -> Path:
    data = tmp_path / "data"
    (data / "dsh").mkdir(parents=True)
    if credentials:
        (data / "dsh" / ".credentials.yaml").write_text("version: 1\n", encoding="utf-8")
    return data


# ------------------------------------------------------------------------------------------------- Windows ACLs

def test_the_desktop_apps_private_default_folder_does_not_warn(tmp_path):
    assert windows_readers(data_folder(tmp_path), PROFILE_ACL, PROFILE_ACL) == []


def test_a_new_folder_on_the_system_drive_names_the_accounts_that_can_read_the_keys(tmp_path):
    readers = windows_readers(data_folder(tmp_path), SYSTEM_DRIVE_ACL)
    assert readers == ["BUILTIN\\Users", "NT AUTHORITY\\Authenticated Users"]


def test_rights_only_for_subfolders_or_without_read_access_do_not_count():
    aces = [(ALLOW, CI, FULL, USERS), (ALLOW, OI, APPEND, AUTH_USERS), (ALLOW, OI | CI, FULL, ME)]
    assert oso_launcher._readers_of_aces(aces, ME, for_files=True) == []
    # the folder's own rights: an inherit-only ACE does not apply to the folder itself
    assert oso_launcher._readers_of_aces([(ALLOW, OI | IO, FULL, OTHER)], ME, for_files=False) == []
    assert oso_launcher._readers_of_aces([(ALLOW, 0, READ_EXECUTE, OTHER)], ME, for_files=False) == [OTHER]


def test_a_deny_before_an_allow_takes_it_back():
    aces = [(DENY, OI, READ_EXECUTE, USERS), (ALLOW, OI | CI, READ_EXECUTE, USERS), (ALLOW, OI, FULL, OTHER)]
    assert oso_launcher._readers_of_aces(aces, ME, for_files=True) == [OTHER]
    everyone_denied = [(DENY, OI, 0x1, EVERYONE), (ALLOW, OI | CI, READ_EXECUTE, USERS)]
    assert oso_launcher._readers_of_aces(everyone_denied, ME, for_files=True) == []
    # a deny after the allow comes too late (Windows takes the first ACE that decides)
    late = [(ALLOW, OI | CI, READ_EXECUTE, USERS), (DENY, OI, READ_EXECUTE, USERS)]
    assert oso_launcher._readers_of_aces(late, ME, for_files=True) == [USERS]


def test_generic_rights_and_another_single_account_count():
    aces = [(ALLOW, OI | IO, GENERIC_ALL, OTHER), (ALLOW, OI | CI, 0x80000000, EVERYONE)]  # GENERIC_READ
    assert oso_launcher._readers_of_aces(aces, ME, for_files=True) == [OTHER, EVERYONE]


def test_the_logon_session_capabilities_and_trusted_accounts_are_no_other_readers():
    aces = [(ALLOW, OI, FULL, "S-1-5-5-0-123456"), (ALLOW, OI, FULL, "S-1-15-2-1"), (ALLOW, OI, FULL, CREATOR_OWNER),
            (ALLOW, OI, FULL, "S-1-3-4"),
            (ALLOW, OI, FULL, "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464")]
    assert oso_launcher._readers_of_aces(aces, ME, for_files=True) == []


def test_the_credentials_files_own_acl_counts_too(tmp_path):
    data = data_folder(tmp_path)
    readers = windows_readers(data, PROFILE_ACL, PROFILE_ACL + [(ALLOW, INHERITED, READ_EXECUTE, OTHER)])
    assert readers == ["PC\\sam"]


def test_accounts_of_another_computer_are_left_out(tmp_path):
    """A portable NTFS drive from another computer grants that computer's account, which names nobody here."""
    foreign = [(ALLOW, OI | CI, FULL, "S-1-5-21-9-9-9-1001")] + PROFILE_ACL
    names = dict(NAMES, **{"S-1-5-21-9-9-9-1001": None})
    assert windows_readers(data_folder(tmp_path), foreign, names=names) == []


def test_before_the_first_start_the_folder_above_dsh_decides(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    assert windows_readers(data, SYSTEM_DRIVE_ACL)[:1] == ["BUILTIN\\Users"]
    assert oso_launcher.windows_data_readers(tmp_path / "missing", aces=None, own_sid=lambda: ME) == []


def test_a_null_dacl_lets_everyone_read():
    readers = oso_launcher._readers_of_aces([(ALLOW, OI, oso_launcher._READ_RIGHTS, EVERYONE)], ME, for_files=True)
    assert readers == [EVERYONE]


def _icacls(folder: Path, *args: str) -> None:
    done = subprocess.run(["icacls", str(folder), *args], capture_output=True, timeout=60, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows security calls through ctypes")
def test_the_real_windows_calls_read_the_folders_acl(tmp_path):
    """The ctypes code itself, without the stand-ins above: the user's SID, a folder's ACEs and the readers that an
    ACL set with icacls gives. Account names are localized (BUILTIN\\Users is VORDEFINIERT\\Benutzer in German), so
    BUILTIN\\Users is matched by its SID and by the name Windows gives that SID."""
    own = oso_launcher._windows_own_sid()
    assert own.startswith("S-1-5-")
    data = tmp_path / "data"
    data.mkdir()
    _icacls(data, "/inheritance:r", "/grant:r", f"*{own}:(OI)(CI)F")
    aces = oso_launcher._windows_aces(data)
    assert any(kind == ALLOW and sid == own and flags & OI for kind, flags, mask, sid in aces), aces
    assert oso_launcher.windows_reader_sids(data) == []
    assert oso_launcher.windows_data_readers(data) == []
    assert oso_launcher.shared_data_problem(data) is None
    _icacls(data, "/grant", f"*{USERS}:(OI)(R)")
    assert oso_launcher.windows_reader_sids(data) == [USERS]
    readers = oso_launcher.windows_data_readers(data)
    assert len(readers) == 1 and readers == oso_launcher.windows_account_names([USERS])
    assert readers[0] != USERS and "\\" in readers[0]  # DOMAIN\\name, in the computer's language
    problem = oso_launcher.shared_data_problem(data)
    assert problem == {"folder": str(data), "sids": [USERS], "readers": readers}


# ------------------------------------------------------------------------------------------------- the problem

def test_windows_problem_names_the_folder_and_readers(tmp_path):
    data = data_folder(tmp_path)
    problem = oso_launcher.shared_data_problem(data, "win32", readers=lambda folder: [USERS], account_name=NAMES.get)
    assert problem == {"folder": str(data), "sids": [USERS], "readers": ["BUILTIN\\Users"]}
    assert oso_launcher.shared_data_problem(data, "win32", readers=lambda folder: []) is None
    # SIDs that name no account here (a drive from another computer) give no warning
    assert oso_launcher.shared_data_problem(data, "win32", readers=lambda folder: ["S-1-5-21-9-9-9-1001"],
                                            account_name=lambda sid: None) is None


def test_without_names_the_problem_holds_only_the_sids(tmp_path):
    data = data_folder(tmp_path)

    def no_lookups(sid):
        raise AssertionError("looked up")
    problem = oso_launcher.shared_data_problem(data, "win32", readers=lambda folder: [USERS], account_name=no_lookups,
                                               named=False)
    assert problem == {"folder": str(data), "sids": [USERS]}
    assert oso_launcher.name_shared_data(problem, NAMES.get)["readers"] == ["BUILTIN\\Users"]
    posix = {"folder": "/srv/oso", "file": "/srv/oso/dsh/.credentials.yaml", "mode": "0644"}
    assert oso_launcher.name_shared_data(posix) is posix


@pytest.mark.parametrize("error", [OSError(5, "Access is denied"), AttributeError("windll"), ValueError("x")])
def test_a_detection_that_fails_gives_no_warning(tmp_path, error):
    def fails(folder):
        raise error
    assert oso_launcher.shared_data_problem(data_folder(tmp_path), "win32", readers=fails) is None


@pytest.mark.parametrize("error", [RuntimeError("ctypes"), OverflowError("int too big"), ZeroDivisionError()])
def test_an_unexpected_detection_error_is_raised_but_never_stops_a_start_or_check(tmp_path, capsys, monkeypatch, error):
    """shared_data_problem raises what it does not expect (a programming error stays visible here); the starts and
    --check go on without a warning, and keep the trace in launcher.log."""
    root = tmp_path / "OSO"
    (root / "data" / "oso" / "logs").mkdir(parents=True)
    (root / "SHA256SUMS").write_text("", encoding="utf-8")

    def fails(folder):
        raise error
    with pytest.raises(type(error)):
        oso_launcher.shared_data_problem(root / "data", "win32", readers=fails)
    real = oso_launcher.shared_data_problem
    monkeypatch.setattr(oso_launcher, "shared_data_problem",
                        lambda data, **kwargs: real(data, "win32", readers=fails, **kwargs))
    bundle = oso_launcher.Bundle(root)
    assert oso_launcher.warn_shared_data(bundle) is None
    assert oso_launcher.check(bundle) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["shared_data"] is None and out.err == ""
    assert type(error).__name__ in (root / "data" / "oso" / "logs" / "launcher.log").read_text(encoding="utf-8")


def test_a_failing_name_lookup_never_stops_a_start(tmp_path, capsys, monkeypatch):
    root = tmp_path / "OSO"
    (root / "data").mkdir(parents=True)
    monkeypatch.setattr(oso_launcher, "shared_data_problem",
                        lambda data, named=True: {"folder": str(data), "sids": [USERS]})

    def fails(sids, account_name=None):
        raise RuntimeError("LookupAccountSidW")
    monkeypatch.setattr(oso_launcher, "windows_account_names", fails)
    bundle = oso_launcher.Bundle(root)
    assert oso_launcher.warn_shared_data(bundle) is None
    assert capsys.readouterr().out == ""
    assert not (bundle.data / oso_launcher.SHARED_DATA_RECORD).exists()  # the next start looks again


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_posix_credentials_readable_by_others_warn(tmp_path):
    data = data_folder(tmp_path)
    secret = data / "dsh" / ".credentials.yaml"
    os.chmod(secret, 0o644)
    assert oso_launcher.shared_data_problem(data, "linux", posix_readable=lambda path: True) == \
        {"folder": str(data), "file": str(secret), "mode": "0644"}
    assert oso_launcher.shared_data_problem(data, "linux", posix_readable=lambda path: False) is None
    assert stat.S_IMODE(secret.stat().st_mode) == 0o644  # never changed


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
@pytest.mark.parametrize("file_mode, folder_mode, members, readable", [
    (0o600, 0o755, ["sam"], False),
    (0o644, 0o755, [], True),  # everyone can read it and reach it
    (0o644, 0o750, [], False),  # a folder above lets only its owner and group through, the group has nobody else
    (0o644, 0o700, ["sam"], False),  # a home folder only its owner may enter
    (0o640, 0o750, ["sam"], True),  # the group has another member, who can reach it
    (0o640, 0o755, [], False),  # a group of the user alone (user private groups)
])
def test_posix_readability_follows_the_folders_above(tmp_path, file_mode, folder_mode, members, readable):
    data = data_folder(tmp_path)
    secret = data / "dsh" / ".credentials.yaml"
    os.chmod(secret, file_mode)
    for folder in (data / "dsh", data):
        os.chmod(folder, folder_mode)
    try:
        assert oso_launcher.posix_others_can_read(secret, group_members=lambda gid: members,
                                                  folders=[data / "dsh", data]) is readable
    finally:
        for folder in (data / "dsh", data):
            os.chmod(folder, 0o700)


class _Group:
    def __init__(self, members):
        self.gr_mem = members


class _Account:
    def __init__(self, name, gid):
        self.pw_name, self.pw_gid = name, gid


def test_posix_group_accounts_count_those_whose_primary_group_it_is():
    accounts = [_Account("me", 100), _Account("sam", 100), _Account("ann", 200)]
    assert list(oso_launcher.posix_group_accounts(100, group_entry=lambda gid: _Group([]),
                                                  accounts=lambda: accounts)) == ["me", "sam"]
    assert list(oso_launcher.posix_group_accounts(200, group_entry=lambda gid: _Group(["bob"]),
                                                  accounts=lambda: accounts)) == ["bob", "ann"]


def test_posix_group_accounts_survive_missing_databases_and_stay_lazy():
    def no_group(gid):
        raise KeyError(gid)

    def no_accounts():
        raise OSError("no account database")
    assert list(oso_launcher.posix_group_accounts(100, group_entry=no_group, accounts=no_accounts)) == []
    # the account database is not read when the group entry already names another account
    names = oso_launcher.posix_group_accounts(100, group_entry=lambda gid: _Group(["sam"]),
                                              accounts=lambda: pytest.fail("read the account database"))
    assert next(names) == "sam"


def test_posix_group_accounts_read_a_bounded_number_of_entries(monkeypatch):
    monkeypatch.setattr(oso_launcher, "_MAX_POSIX_ACCOUNTS", 3)
    accounts = [_Account(f"u{i}", 1) for i in range(3)] + [_Account("late", 100)]
    assert list(oso_launcher.posix_group_accounts(100, group_entry=lambda gid: _Group([]),
                                                  accounts=lambda: iter(accounts))) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_posix_a_shared_primary_group_warns(tmp_path, monkeypatch):
    """A 0640 file whose group is another account's primary group: the group entry lists nobody, pwd does."""
    import pwd
    data = data_folder(tmp_path)
    secret = data / "dsh" / ".credentials.yaml"
    os.chmod(secret, 0o640)
    gid = secret.stat().st_gid
    me = pwd.getpwuid(os.getuid()).pw_name
    monkeypatch.setattr(oso_launcher, "posix_group_accounts",
                        lambda g: iter([me, "sam"] if g == gid else []))
    for folder in (data / "dsh", data):
        os.chmod(folder, 0o750)
    try:
        assert oso_launcher.posix_others_can_read(secret, folders=[data / "dsh", data]) is True
    finally:
        for folder in (data / "dsh", data):
            os.chmod(folder, 0o700)


def test_a_posix_check_that_fails_gives_no_warning(tmp_path):
    def fails(path):
        raise KeyError("uid not in the password database")
    assert oso_launcher.shared_data_problem(data_folder(tmp_path), "linux", posix_readable=fails) is None


def test_posix_without_credentials_does_not_warn(tmp_path):
    assert oso_launcher.shared_data_problem(data_folder(tmp_path, credentials=False), "linux") is None


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_the_warning_names_the_folder_and_what_to_do(language):
    folder = "D:\\共享\\OSO\\data"
    text = oso_launcher.shared_data_warning({"folder": folder, "readers": ["BUILTIN\\Users", "Everyone"]}, language)
    assert folder in text and "BUILTIN\\Users, Everyone" in text and "%LOCALAPPDATA%\\OS Optics" in text
    if language == "en":
        assert "other accounts on this computer can read the API keys" in text
        assert "does not stop OS Optics" in text and "Security tab" in text
    else:
        assert "其他账户可以读取" in text and "“安全”选项卡" in text
    posix = oso_launcher.shared_data_warning({"folder": "/srv/oso", "file": "/srv/oso/dsh/.credentials.yaml",
                                              "mode": "0644"}, language)
    assert 'chmod 600 "/srv/oso/dsh/.credentials.yaml"' in posix and "0644" in posix


# ------------------------------------------------------------------------------------------------- --check and starts

def test_check_reports_the_shared_folder_without_changing_its_status(tmp_path, capsys, monkeypatch):
    root = tmp_path / "OSO"
    (root / "data").mkdir(parents=True)
    (root / "SHA256SUMS").write_text("", encoding="utf-8")
    problem = {"folder": str(root / "data"), "readers": ["BUILTIN\\Users"]}
    monkeypatch.setattr(oso_launcher, "shared_data_problem", lambda data, **kwargs: problem)
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", "en")
    assert oso_launcher.check(oso_launcher.Bundle(root)) == 0
    out = capsys.readouterr()
    doc = json.loads(out.out)
    assert doc["status"] == "OK" and doc["shared_data"] == problem
    assert str(root / "data") in out.err and "BUILTIN\\Users" in out.err
    monkeypatch.setattr(oso_launcher, "shared_data_problem", lambda data, **kwargs: None)
    assert oso_launcher.check(oso_launcher.Bundle(root)) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["shared_data"] is None and out.err == ""


def test_a_start_warns_once_for_a_folder_and_again_when_it_changes(tmp_path, capsys, monkeypatch):
    root = tmp_path / "OSO"
    (root / "data").mkdir(parents=True)
    bundle = oso_launcher.Bundle(root)
    found = {"value": {"folder": str(bundle.data), "readers": ["BUILTIN\\Users"]}}
    monkeypatch.setattr(oso_launcher, "shared_data_problem", lambda data, **kwargs: found["value"])
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", "en")
    assert oso_launcher.warn_shared_data(bundle) == found["value"]
    assert "BUILTIN\\Users" in capsys.readouterr().out
    oso_launcher.warn_shared_data(bundle)
    assert capsys.readouterr().out == ""  # the next start stays quiet
    found["value"] = {"folder": str(bundle.data), "readers": ["BUILTIN\\Users", "Everyone"]}
    oso_launcher.warn_shared_data(bundle, file=sys.stderr)
    assert "Everyone" in capsys.readouterr().err
    found["value"] = None  # the user made it private: no warning, and a later share warns again
    assert oso_launcher.warn_shared_data(bundle) is None
    assert not (bundle.data / oso_launcher.SHARED_DATA_RECORD).exists()
    found["value"] = {"folder": str(bundle.data), "readers": ["BUILTIN\\Users"]}
    oso_launcher.warn_shared_data(bundle)
    assert "BUILTIN\\Users" in capsys.readouterr().out


def test_a_start_looks_account_names_up_only_for_a_warning_it_prints(tmp_path, capsys, monkeypatch):
    root = tmp_path / "OSO"
    (root / "data").mkdir(parents=True)
    bundle = oso_launcher.Bundle(root)
    sids = {"value": [USERS, OTHER]}
    real = oso_launcher.shared_data_problem
    monkeypatch.setattr(oso_launcher, "shared_data_problem",
                        lambda data, **kwargs: real(data, "win32", readers=lambda folder: sids["value"], **kwargs))
    looked_up = []

    def lookup(sid):
        looked_up.append(sid)
        return NAMES.get(sid)
    monkeypatch.setattr(oso_launcher, "_windows_account_name", lookup)
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", "en")
    oso_launcher.warn_shared_data(bundle)
    assert "BUILTIN\\Users, PC\\sam" in capsys.readouterr().out and looked_up == [USERS, OTHER]
    record = json.loads((bundle.data / oso_launcher.SHARED_DATA_RECORD).read_text(encoding="utf-8"))
    assert record["problem"] == {"folder": str(bundle.data), "sids": [USERS, OTHER]}
    looked_up.clear()
    oso_launcher.warn_shared_data(bundle)  # the same SIDs: quiet, and no lookups
    assert capsys.readouterr().out == "" and looked_up == []
    sids["value"] = [USERS]
    oso_launcher.warn_shared_data(bundle)  # the set changed: warn, with names
    assert "BUILTIN\\Users" in capsys.readouterr().out and looked_up == [USERS]
    # SIDs of another computer: no warning, but recorded, so that the next start looks nothing up
    sids["value"] = ["S-1-5-21-9-9-9-1001"]
    looked_up.clear()
    oso_launcher.warn_shared_data(bundle)
    oso_launcher.warn_shared_data(bundle)
    assert capsys.readouterr().out == "" and looked_up == ["S-1-5-21-9-9-9-1001"]


def test_a_start_goes_on_when_the_record_cannot_be_written(tmp_path, capsys, monkeypatch):
    root = tmp_path / "OSO"
    (root / "data").mkdir(parents=True)
    monkeypatch.setattr(oso_launcher, "shared_data_problem",
                        lambda data, **kwargs: {"folder": str(data), "readers": ["X"]})

    def refuses(path, payload):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(oso_launcher, "write_private", refuses)
    oso_launcher.warn_shared_data(oso_launcher.Bundle(root))
    assert "X" in capsys.readouterr().out


def test_every_start_path_warns_after_preparing_the_data_folder():
    """The portable start, the desktop supervisor and the headless run all call warn_shared_data right after
    announce_data (the desktop supervisor and headless on stderr, which keeps their stdout machine-readable)."""
    source = (LAUNCHER_DIR / "oso_launcher.py").read_text(encoding="utf-8")
    assert source.count("announce_data(bundle, bundle.prepare_data())\n    warn_shared_data(bundle)\n") == 1
    assert source.count("announce_data(bundle, bundle.prepare_data(), file=sys.stderr)\n") == 2
    assert source.count("warn_shared_data(bundle, file=sys.stderr)\n") == 2


@pytest.mark.parametrize("rel", ["docs/install.md", "docs/zh-CN/install.md"])
def test_the_installation_guide_mentions_the_warning(rel):
    text = (REPO / rel).read_text(encoding="utf-8")
    assert "--check" in text and "OSO_DATA_DIR" in text and "shared_data" in text
