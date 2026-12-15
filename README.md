# os-optics-agent

OS Optics is a standalone optical design agent. This repository owns its customer distribution, installer and launcher, workspace starter and workflow evaluations. The distribution bundles a private, pinned runtime and coexists with a separate DeepSeek Harness installation.

Connect a supported third-party API or local/LAN model through OS Optics settings. Once a model is configured or provisioned, submit an optical design brief and review the delivered project and evidence or a terminal outcome explaining the blocker. A running task requires zero human input between submission and delivery.

## Download

OS Optics 1.0.0, the current release. Click a file name to start the download ([`SHA256SUMS`](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/SHA256SUMS) covers all four archives):

| Platform | Download | Checksum |
| --- | --- | --- |
| Windows x64 | [OSO-1.0.0-win-x64.zip](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-win-x64.zip) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-win-x64.zip.sha256) |
| Linux x86_64 | [OSO-1.0.0-linux-x64.tar.gz](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-linux-x64.tar.gz) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-linux-x64.tar.gz.sha256) |
| macOS, Apple silicon | [OSO-1.0.0-darwin-arm64.tar.gz](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-darwin-arm64.tar.gz) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-darwin-arm64.tar.gz.sha256) |
| macOS, Intel | [OSO-1.0.0-darwin-x64.tar.gz](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-darwin-x64.tar.gz) | [.sha256](https://github.com/JunLin615/os-optics-agent/releases/download/v1.0.0/OSO-1.0.0-darwin-x64.tar.gz.sha256) |

Newer versions appear on the [latest release](https://github.com/JunLin615/os-optics-agent/releases/latest) page; its downloadable files are listed under **Assets** at the bottom of that page.

## Install

Download the archive for your platform (above) and check it against its `.sha256` file, extract it to a folder you own and start `launch.cmd` (Windows),
`launch.sh` (Linux) or `launch.command` (macOS). Windows: keep the folder path at most 60 characters (for example
`C:\OSO\`) unless long paths are enabled. Linux needs glibc 2.28 or newer. macOS needs 13.5 or newer; the first
start clears the download quarantine (see Gatekeeper in the guide). The workbench and the Viewer need IPv4 loopback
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
| Optics glossary | [glossary](docs/en/glossary.md) | [光学术语表](docs/zh-CN/glossary.md) |
| Full installation guide | [install](docs/install.md) | [完整安装说明](docs/zh-CN/install.md) |

The v1.0 user-experience work is tracked in [docs/v1-ux-checklist.md](docs/v1-ux-checklist.md).
The workbench header's **Design mode** (Autonomous by default, or User-Directed; [workspace layout](docs/en/workspace.md#design-mode)) decides whether the agent adopts the design team on its own.
Long designs can run as a design team (lead, staff, commanders, secretaries; [workspace layout](docs/en/workspace.md#long-designs-the-design-team)), following the
[issue 12](https://github.com/JunLin615/os-optics-agent/issues/12) constitution; implementation notes proposing
changes to it are kept apart in [docs/issue-12-constitution-proposals.md](docs/issue-12-constitution-proposals.md).

## Development

- [Independent installation and release](https://github.com/JunLin615/os-optics-agent/issues/1)
- [Workspace starter](https://github.com/JunLin615/os-optics-agent/issues/2) and [workflow evaluations](https://github.com/JunLin615/os-optics-agent/issues/3)
- [v1 roadmap](https://github.com/JunLin615/os-optics-agent/issues/4) and [parallel Harness development brief](https://github.com/JunLin615/os-optics-harness/blob/main/docs/v1-development-brief.md)

## Layout

| Path | What it holds |
| --- | --- |
| `workspace/` | the starter workspace an agent works in: `AGENTS.md`, `CLAUDE.md`, helper scripts, outcome schema |
| `templates/`, `tools/` | the one source of the workspace instructions and the renderer with its drift check; `tools/score_run.py`, `audit_trace.py` and `check_contamination.py` |
| `benchmarks/` | workflow evaluation cases (briefs and `task.json`), the deterministic scorers, the trace auditor and the bench record writer; see [`benchmarks/README.md`](benchmarks/README.md) |
| `versions.lock.json` | every pinned input: the engine, kit, lens, catalog, runtime, Node.js, Python and harness versions and hashes (C9) |
| `packaging/`, `tools/oso_bundle.py`, `tools/oso_smoke.py`, `tools/oso_gui_check.py` | the standalone distribution: app lockfile, constraints, launchers, identity overlay, the build, its offline smoke test and its packaged-GUI check ([docs/install.md](docs/install.md)) |
| `tests/` | CI tests against the pinned engine and kit (`python -m pytest`) |

The distribution combines the [optical engine](https://github.com/JunLin615/os-optics), [design tools and Viewer](https://github.com/JunLin615/os-optics-kit), [starting prescriptions](https://github.com/JunLin615/os-optics-lens), and [internal integration layer](https://github.com/JunLin615/os-optics-harness).

## License

MIT ([LICENSE](LICENSE)). The standalone distribution also contains third-party software under its own licenses,
listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and shipped in every archive.

---

本仓负责 OS Optics 光学智能体的独立安装与发布、工作区模板和工作流评测。用户配置模型后提交设计需求，任务自主运行至结果交付。
中文文档：[快速入门](docs/zh-CN/quick-start.md) · [完整安装说明](docs/zh-CN/install.md) · [模型配置](docs/zh-CN/models.md) · [示例](docs/zh-CN/examples.md) · [故障排除](docs/zh-CN/troubleshooting.md)。
