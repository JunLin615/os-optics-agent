# os-optics-agent

OS Optics is a standalone optical design agent. This repository owns its customer distribution, installer and launcher, workspace starter and workflow evaluations. The distribution bundles a private, pinned runtime and coexists with a separate DeepSeek Harness installation.

Connect a supported third-party API or local/LAN model through OS Optics settings. Once a model is configured or provisioned, submit an optical design brief and review the delivered project and evidence or a terminal outcome explaining the blocker. A running task requires zero human input between submission and delivery.

## Download

<!-- oso-release:downloads begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
OS Optics 1.3.0. Click a file name to start the download ([`SHA256SUMS`](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/SHA256SUMS) covers every file of the release):

| Platform | Minimum | Download | Checksum |
| --- | --- | --- | --- |
| Windows x64 | Windows 10 or newer | [OSO-1.3.0-win-x64.zip](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-win-x64.zip) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-win-x64.zip.sha256) |
| Linux x86_64 | glibc 2.28 or newer | [OSO-1.3.0-linux-x64.tar.gz](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-linux-x64.tar.gz) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-linux-x64.tar.gz.sha256) |
| macOS, Apple silicon | macOS 13.5 or newer | [OSO-1.3.0-darwin-arm64.tar.gz](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-darwin-arm64.tar.gz) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-darwin-arm64.tar.gz.sha256) |
| macOS, Intel | macOS 13.5 or newer | [OSO-1.3.0-darwin-x64.tar.gz](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-darwin-x64.tar.gz) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-darwin-x64.tar.gz.sha256) |
| Windows x64, desktop app | Windows 10 or newer | [OSO-1.3.0-win-x64-setup.exe](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-win-x64-setup.exe) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.3.0/OSO-1.3.0-win-x64-setup.exe.sha256) |
<!-- oso-release:downloads end -->

The OpenSci website offers the latest stable release. For earlier versions, open [GitHub Releases](https://github.com/JunLin615/os-optics-agent/releases), choose a version and expand **Assets**.

## Install

Download the archive for your platform (above), check it against its `.sha256` file, extract it to a folder you own
and start `launch.cmd` (Windows),
`launch.sh` (Linux) or `launch.command` (macOS). Windows: extract into a short folder such as `C:\OSO\`. Each
version measures its deepest file, and the launcher names the longest folder path that version accepts. Turning on Windows long paths does not help Windows' own Extract All. The minimum system of each platform is in the table above. On macOS the
first start clears the download quarantine (see Gatekeeper in the guide). The workbench and the Viewer need IPv4 loopback
(`127.0.0.1`). Details, proxies and LAN models, upgrades and the folder layout: [docs/install.md](docs/install.md).

## Documentation

| | English | 简体中文 |
| --- | --- | --- |
| Quick Start | [quick-start](docs/en/quick-start.md) | [快速入门](docs/zh-CN/quick-start.md) |
| Model configuration (cloud, local, LAN) | [models](docs/en/models.md) | [模型配置](docs/zh-CN/models.md) |
| Example briefs and cases | [examples](docs/en/examples.md) | [示例](docs/zh-CN/examples.md) |
| Troubleshooting | [troubleshooting](docs/en/troubleshooting.md) | [故障排除](docs/zh-CN/troubleshooting.md) |
| Upgrade and uninstall | [upgrade-uninstall](docs/en/upgrade-uninstall.md) | [升级与卸载](docs/zh-CN/upgrade-uninstall.md) |
| Known limitations | [limitations](docs/en/limitations.md) | [已知限制](docs/zh-CN/limitations.md) |
| Workspace layout | [workspace](docs/en/workspace.md) | [工作区结构](docs/zh-CN/workspace.md) |
| Command line and FAREMA | [Run `--headless` and configure ablations](docs/en/farema.md) | [命令行运行与消融实验](docs/zh-CN/farema.md) |
| Headless trials (development) | [runtime-trials](docs/en/runtime-trials.md) | [试运行与部署定标](docs/zh-CN/runtime-trials.md) |
| Optics glossary | [glossary](docs/en/glossary.md) | [光学术语表](docs/zh-CN/glossary.md) |
| Full installation guide | [install](docs/install.md) | [完整安装说明](docs/zh-CN/install.md) |

The v1.0 user-experience work is tracked in [docs/v1-ux-checklist.md](docs/v1-ux-checklist.md).
The workbench header's **Design mode** (Autonomous by default, or User-Directed; [workspace layout](docs/en/workspace.md#design-mode)), saved once in the data folder's `oso/settings.json`, decides whether the agent adopts the design team on its own:
new Autonomous sessions start on the OS Optics lead preset with agent teamwork on, which you can turn off per session.
Long designs can run as a design team (lead, staff, commanders, secretaries; [workspace layout](docs/en/workspace.md#long-designs-the-design-team)), following the
[issue 12](https://github.com/JunLin615/os-optics-agent/issues/12) constitution; implementation notes proposing
changes to it are kept apart in [docs/issue-12-constitution-proposals.md](docs/issue-12-constitution-proposals.md).

## Development

- [Independent installation and release](https://github.com/JunLin615/os-optics-agent/issues/1)
- [Workspace starter](https://github.com/JunLin615/os-optics-agent/issues/2) and [workflow evaluations](https://github.com/JunLin615/os-optics-agent/issues/3)
- [v1 roadmap](https://github.com/JunLin615/os-optics-agent/issues/4) and [parallel Harness development brief](https://github.com/JunLin615/os-optics-harness/blob/main/docs/v1-development-brief.md)
- [CI on demand](docs/ci.md): no check starts by itself on a pull request or merge; how to start a run by hand and preview a smaller selection.

Versions and releases have one source, `versions.lock.json`; `python tools/oso_bundle.py check-lock` names every
place that disagrees with it.

- **Move a pin** (runtime, Node.js, Python, engine, kit, lens, catalog) in every file that states it (app manifest and
  lockfile, constraints and requirements, identity overlay), then `python tools/oso_bundle.py notices --write` (the
  versions and package lists of `THIRD_PARTY_NOTICES.md`; a new Python package also needs its PyPI licence filled in)
  and `python tools/oso_bundle.py lock-refresh --repo-files --write` (add `--wheels` after a Python package change).
- **Change what a release ships:** edit `release.portable` or `release.desktop` (platforms whose status is
  `available`). `python tools/oso_bundle.py plan` prints the CI matrices it gives with
  `.github/distribution-hosts.json` (the runners; edit that file, not the lock), and `python tools/oso_bundle.py docs
  --write` rewrites the download and platform tables of this README and the guides.
- A tag `v<product.version>` builds, smoke-tests and drafts exactly that selection; the draft fails when an artifact
  is missing. `product.version` is the candidate; the download table above comes from `product.published`, the last
  published release, and check-lock requires the candidate to be newer. The release commit runs
  `python tools/oso_bundle.py lock-refresh --mark-released --write` (a re-pin never marks its skill released).
- **Engine and Kit from git** (`builds` in the lock): `python tools/oso_bundle.py sources --engine-repo ... --kit-repo
  ...` builds the pinned commits into wheels with fixed versions (`<version>+git.<commit>`) and SHA-256s; a wheel built
  another way is refused. Deleting `builds.<name>` and running `lock-refresh --wheels`, `notices --write` and
  `docs --write` returns to the published wheel ([docs/install.md](docs/install.md#engine-and-kit-built-from-git)).
- **Develop against sibling sources:** `python tools/oso_sources.py` selects commits or local checkouts of the engine,
  Kit, Lens, LC and Harness once and builds and installs them without the lock; development needs no re-pin here
  ([docs/install.md](docs/install.md#working-from-sibling-sources)).
- **Current mains together:** `python tools/oso_mains.py --work <new folder>` builds, smoke-tests and tests the
  distribution from the current `main` of the engine, Kit, Lens and Harness in a copy, without touching the lock
  ([docs/install.md](docs/install.md#checking-the-current-mains-together)).
- **Desktop candidates:** a dev dispatch with `desktop_candidates` builds unsigned Windows or macOS apps as workflow
  artifacts, never released.
- **Desktop apps** (`release.desktop`; Linux desktop is not a release target): each is built on its own OS by
  os-optics-harness `desktop/scripts/build.mjs` (at the lock's `harness.commit`) from a fresh extract of the
  smoke-tested portable archive, unsigned and never with `--interim-payload`. `python tools/oso_bundle.py
  desktop-record` and the draft refuse an app whose `desktop-build-info.json` is interim, is from another payload
  version, target or lock, has unverified payload files, or (Windows) does not fit the profile-name path budget; the
  Windows limit goes into the job summary, `release-manifest.json` and the notes.

## Layout

| Path | What it holds |
| --- | --- |
| `workspace/` | the starter workspace an agent works in: `AGENTS.md`, `CLAUDE.md`, helper scripts, outcome schema |
| `templates/`, `tools/` | the one source of the workspace instructions and the renderer with its drift check; `tools/score_run.py`, `audit_trace.py` and `check_contamination.py` |
| `benchmarks/` | workflow evaluation cases (briefs and `task.json`), the deterministic scorers, the trace auditor and the bench record writer; see [`benchmarks/README.md`](benchmarks/README.md) |
| `versions.lock.json` | every pinned input: the engine, kit, lens, catalog, runtime, Node.js, Python and harness versions and hashes (C9); the platforms the build knows (status, minimum system) and the release selection |
| `.github/distribution-hosts.json` | the CI runners of each platform's build, smoke test, packaged-GUI check and desktop build |
| `packaging/`, `tools/oso_bundle.py`, `tools/oso_smoke.py`, `tools/oso_gui_check.py`, `tools/oso_coexist.py` | the standalone distribution: app lockfile, constraints, launchers, identity overlay, the build, its offline smoke test, its packaged-GUI check and its coexistence check with a separate DSH ([docs/install.md](docs/install.md)) |
| `tests/` | CI tests against the pinned engine and kit (`python -m pytest`) |

The distribution combines the [optical engine](https://github.com/JunLin615/os-optics), [design tools and Viewer](https://github.com/JunLin615/os-optics-kit), [starting prescriptions](https://github.com/JunLin615/os-optics-lens), and [internal integration layer](https://github.com/JunLin615/os-optics-harness).

## License

MIT ([LICENSE](LICENSE)). The standalone distribution also contains third-party software under its own licenses,
listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and shipped in every archive.

---

本仓负责 OS Optics 光学智能体的独立安装与发布、工作区模板和工作流评测。用户配置模型后提交设计需求，任务自主运行至结果交付。
中文文档：[快速入门](docs/zh-CN/quick-start.md) · [完整安装说明](docs/zh-CN/install.md) · [模型配置](docs/zh-CN/models.md) · [示例](docs/zh-CN/examples.md) · [故障排除](docs/zh-CN/troubleshooting.md)。
