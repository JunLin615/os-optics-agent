"""tools/oso_upgrade.py, the upgrade check from the last published release (#15 release acceptance 3, #1 VM 6): the
release download and its checksum, the skill digest, the scripted stub model that makes the runtime call the skill
tool, how a tool result names the folder a skill came from, and where the distribution workflow runs it (with the
skill-scope test that needs a portable folder)."""
from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

import pytest

from conftest import REPO
from test_bundle_ci import workflow_jobs
from test_launcher_user_data import oso_launcher, write_tree

sys.path.insert(0, str(REPO / "tools"))
import oso_upgrade  # noqa: E402

LOCK = json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))
WORKFLOW = REPO / ".github" / "workflows" / "distribution.yml"


def test_the_sums_file_and_the_archive_name_are_read(tmp_path):
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("ab" * 32 + "  OSO-1.2.0-linux-x64.tar.gz\n" + "cd" * 32 + " *OSO-1.2.0-win-x64.zip\n",
                    encoding="utf-8")
    assert oso_upgrade.sums_entry(sums, "OSO-1.2.0-linux-x64.tar.gz") == "ab" * 32
    assert oso_upgrade.sums_entry(sums, "OSO-1.2.0-win-x64.zip") == "cd" * 32
    assert oso_upgrade.sums_entry(sums, "OSO-1.2.0-darwin-x64.tar.gz") is None
    assert oso_upgrade.archive_target(Path("OSO-1.3.0-rc.1-dev-darwin-arm64.tar.gz")) == "darwin-arm64"
    assert oso_upgrade.archive_target(Path("OSO-1.2.0-win-x64.zip")) == "win-x64"
    with pytest.raises(RuntimeError):
        oso_upgrade.archive_target(Path("OSO-1.2.0.tar.gz"))


def test_the_skill_digest_is_the_launchers(tmp_path):
    write_tree(tmp_path / "skill", {"SKILL.md": "# s\n", "tools/mode.md": "m\n", "a b/中文.md": "x\n"})
    assert oso_upgrade.tree_digest(tmp_path / "skill") == oso_launcher.tree_digest(tmp_path / "skill")


def test_the_release_is_fetched_by_tag_and_refused_when_it_is_a_draft(tmp_path, monkeypatch):
    release = {"draft": False, "published_at": "2026-12-24T04:55:49Z", "assets": [
        {"name": "OSO-1.2.0-linux-x64.tar.gz", "id": 1}, {"name": "OSO-1.2.0-linux-x64.tar.gz.sha256", "id": 2},
        {"name": "OSO-1.2.0-win-x64-setup.exe", "id": 3}, {"name": "SHA256SUMS", "id": 4}]}
    fetched = []

    def download(url, dest, token, accept):
        fetched.append(url.rsplit("/", 1)[1])
        dest.write_text(json.dumps(release) if url.endswith("/tags/v1.2.0") else url, encoding="utf-8")

    monkeypatch.setattr(oso_upgrade, "download", download)
    archive, sums = oso_upgrade.fetch_release("o/r", "v1.2.0", "linux-x64", tmp_path)
    assert (archive.name, sums.name) == ("OSO-1.2.0-linux-x64.tar.gz", "SHA256SUMS") and fetched == ["v1.2.0", "1", "4"]
    with pytest.raises(RuntimeError, match="no single portable archive"):
        oso_upgrade.fetch_release("o/r", "v1.2.0", "darwin-arm64", tmp_path)
    release["draft"] = True
    with pytest.raises(RuntimeError, match="not a published release"):
        oso_upgrade.fetch_release("o/r", "v1.2.0", "linux-x64", tmp_path)


def post(model, body: dict, key: str = "k1") -> str:
    request = urllib.request.Request(model.base_url + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as response:
        return response.read().decode()


def calls(stream: str) -> list[str]:
    return [json.loads(d["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"])["name"]
            for d in (json.loads(line[6:]) for line in stream.splitlines()
                      if line.startswith("data: {") and '"arguments": "{' in line)]


def test_the_scripted_model_calls_the_skill_tool_once_per_named_skill():
    model = oso_upgrade.ScriptedModel()
    tools = [{"type": "function", "function": {"name": "skill"}}]
    task = [{"role": "user", "content": [{"type": "text", "text": "Use my skills. [oso-upgrade-skills:mine,optical-design]"}]},
            {"role": "user", "content": "<system-reminder>the runtime's reminder</system-reminder>"}]
    try:
        first = post(model, {"tools": tools, "messages": task})
        second = post(model, {"tools": tools, "messages": task + [
            {"role": "assistant", "content": None}, {"role": "tool", "content": "Base directory for this skill: /a"}]})
        last = post(model, {"tools": tools, "messages": task + [{"role": "tool", "content": "x"}] * 2})
        plain = post(model, {"tools": tools, "messages": [{"role": "user", "content": "Continue."}]})
        title = post(model, {"messages": task})
        assert calls(first) == ["mine"] and calls(second) == ["optical-design"]
        for stream in (last, plain):
            assert calls(stream) == [] and oso_upgrade.FINAL_TEXT in stream
        assert calls(title) == [] and oso_upgrade.FINAL_TEXT not in title
        assert [r["agent"] for r in model.requests] == [True] * 4 + [False]
        assert model.requests[1]["results"] == ["Base directory for this skill: /a"]
        assert {r["key"] for r in model.requests} == {"k1"}
    finally:
        model.close()


def test_a_tool_result_names_the_folder_the_skill_was_loaded_from(tmp_path):
    folder = tmp_path / "新 data" / "dsh" / "skills" / "mine"
    folder.mkdir(parents=True)
    result = f'<skill_content name="mine">\n<skill_resources>\nBase directory for this skill: {folder}\nResolve ...'
    assert oso_upgrade.skill_base(result) == str(folder)
    assert oso_upgrade.same_path(oso_upgrade.skill_base(result), folder)
    assert not oso_upgrade.same_path(oso_upgrade.skill_base(result), tmp_path)
    assert oso_upgrade.skill_base("no folder") is None and not oso_upgrade.same_path(None, folder)
    assert oso_upgrade.content_text([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]) == "a\nb"


def test_the_coexistence_job_runs_the_upgrade_check_and_the_skill_scope_test():
    job = workflow_jobs(WORKFLOW)["coexistence"]
    assert "sparse-checkout" not in job  # the skill-scope test needs tests/ and packaging/launcher
    assert re.search(r"tools/oso_upgrade\.py --archive \"\$archive\" --old-release published", job)
    assert "GH_TOKEN: ${{ github.token }}" in job
    permissions = job.split("    permissions:", 1)[1].split("    strategy:", 1)[0]
    assert "write" not in permissions
    test = "tests/test_launcher_user_space.py::test_a_portable_folder_loads_skills_in_the_documented_order"
    assert test in job and "OSO_TEST_BUNDLE" in job
    assert re.search(r'grep -Eq "\(\^\| \)1 passed"', job)  # a skipped test fails the step
    for step in ("Upgrade from the published release", "Skill lookup in a portable folder"):
        block = job.split(f"- name: {step}", 1)[1].split("\n      - ", 1)[0]
        assert "if: ${{ !cancelled() }}" in block, step  # also after a failed coexistence check
    jobs = workflow_jobs(WORKFLOW)
    assert "oso_upgrade" not in jobs["draft-release"]


def test_the_published_release_is_one_the_check_can_start_from():
    published = LOCK["product"]["published"]
    assert re.fullmatch(r"v\d+\.\d+\.\d+", published["tag"]) and published["tag"] == "v" + published["version"]
    portable = {a["target"] for a in published["artifacts"] if a["kind"] == "portable"}
    hosts = json.loads((REPO / ".github" / "distribution-hosts.json").read_text(encoding="utf-8"))
    coexist = {t for t, h in hosts["platforms"].items() if h.get("coexist")}
    assert coexist <= portable  # every platform the upgrade check runs on has an older archive to start from


def test_the_kit_of_an_older_windows_folder_is_its_cmd_wrapper(tmp_path, monkeypatch):
    monkeypatch.setattr(oso_upgrade, "WINDOWS", True)
    write_tree(tmp_path / "old", {"bin/os-optics-kit.cmd": "@echo off\n"})
    write_tree(tmp_path / "new", {"bin/os-optics-kit.exe": "", "bin/os-optics-kit.cmd": ""})
    assert oso_upgrade.kit_command(tmp_path / "old") == [str(tmp_path / "old" / "bin" / "os-optics-kit.cmd")]
    assert oso_upgrade.kit_command(tmp_path / "new") == [str(tmp_path / "new" / "bin" / "os-optics-kit.exe")]
    monkeypatch.setattr(oso_upgrade, "WINDOWS", False)
    assert oso_upgrade.kit_command(tmp_path / "new") == [str(tmp_path / "new" / "bin" / "os-optics-kit")]


def test_no_runner_token_reaches_an_os_optics_process(tmp_path, monkeypatch):
    """os-optics-agent#118: the GitHub token the release download uses (and the Actions runtime's) never reaches the
    old or the new bundle's processes."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN"):
        monkeypatch.setenv(name, "ghs_secret")
    monkeypatch.setenv("gh_token", "ghs_secret_lower")
    check = oso_upgrade.Upgrade(tmp_path / "a.tar.gz", tmp_path / "b.tar.gz", None, tmp_path / "w", tmp_path / "o")
    env = check.user_env({"OSO_LANG": "en"})
    assert not [k for k in env if k.upper() in oso_upgrade.RUNNER_SECRETS]
    assert "ghs_secret" not in env.values() and env["OSO_LANG"] == "en"


def _release(tmp_path, name: str, body: bytes = b"archive") -> tuple[Path, Path]:
    archive = tmp_path / name
    archive.write_bytes(body)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{oso_upgrade.oso_coexist.file_sha256(archive)}  {name}\n", encoding="utf-8")
    return archive, sums


def test_the_published_release_must_be_the_locks(tmp_path):
    """os-optics-agent#118: with --old-release published the archive must be one the lock's product.published names
    (and its SHA-256 the lock's); a tag named on the command line need not be in the lock."""
    archive, sums = _release(tmp_path, "OSO-0.0.1-linux-x64.tar.gz")
    loose = oso_upgrade.Upgrade(tmp_path / "new.tar.gz", archive, sums, tmp_path / "w", tmp_path / "o")
    assert loose.check_old_release()
    strict = oso_upgrade.Upgrade(tmp_path / "new.tar.gz", archive, sums, tmp_path / "w", tmp_path / "o",
                                 require_lock=True)
    assert not strict.check_old_release()
    assert "lists no OSO-0.0.1-linux-x64.tar.gz" in str(strict.results[-1]["detail"])
    listed = next(a for a in LOCK["product"]["published"]["artifacts"] if a["kind"] == "portable")
    archive, sums = _release(tmp_path, listed["file"])  # named by the lock, but not its bytes
    strict = oso_upgrade.Upgrade(tmp_path / "new.tar.gz", archive, sums, tmp_path / "w", tmp_path / "o",
                                 require_lock=True)
    assert not strict.check_old_release() and "product.published lists" in str(strict.results[-1]["detail"])


@pytest.mark.parametrize("backup", ["unchanged", "changed", "missing"])
def test_restart_checks_the_exact_imported_workspace_list_before_migration(tmp_path, backup):
    source = tmp_path / "dsh" / "storages" / "workspace.json"
    source.parent.mkdir(parents=True)
    content = '{"unit":{"name":"workspace","version":2},"label":"我的项目"}\r\n'.encode()
    source.write_bytes(content)
    before = oso_upgrade.workspace_v2_sha256(tmp_path)
    copy = tmp_path / "oso" / "backup" / "workspace-v2.json"
    copy.parent.mkdir(parents=True)
    if backup != "missing":
        copy.write_bytes(content if backup == "unchanged" else content.rstrip())
    source.write_text('{"unit":{"name":"workspace","version":3}}', encoding="utf-8")
    problems, evidence = [], {}
    oso_upgrade.check_workspace_backup(tmp_path, before, problems, evidence)
    assert bool(problems) == (backup != "unchanged")
    assert evidence["workspace_v2"]["imported_sha256"] == hashlib.sha256(content).hexdigest()
    assert (evidence["workspace_v2"]["backup_sha256"] == before) == (backup == "unchanged")
    assert "我的项目" not in json.dumps(evidence, ensure_ascii=False)


def test_fresh_import_must_bring_a_v2_list_but_a_used_folder_can_already_be_on_v3(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    for folder, version in [(old, 2), (new, 3)]:
        doc = {"unit": {"name": "workspace", "version": version}}
        write_tree(folder, {"dsh/storages/workspace.json": json.dumps(doc)})
    assert oso_upgrade.workspace_v2_sha256(new) is None
    assert oso_upgrade.workspace_v2_sha256(tmp_path) is None
    problems, evidence = [], {}
    oso_upgrade.check_workspace_backup(new, None, problems, evidence)
    oso_upgrade.check_workspace_backup(new, None, problems, evidence, fresh_from=new)
    assert not problems and not evidence
    oso_upgrade.check_workspace_backup(new, None, problems, evidence, fresh_from=old)
    assert len(problems) == 1 and "fresh import lost" in problems[0]
