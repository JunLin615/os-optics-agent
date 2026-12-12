# 工作区结构

[OS Optics Agent](../../README.md) · [English](../en/workspace.md) · 简体中文

工作区是智能体工作的文件夹。首次启动时，OS Optics 会把初始工作区（OS Optics 文件夹中的 `workspace/`）复制到
`data/workspace`，之后一直使用该文件夹。每次启动时，启动器会在浏览器打开前把该工作区加入工作台的工作区列表，
因此首次启动会在其中打开一个会话，旁边显示 3D 查看器；之后的启动会打开你上次使用的工作区。你自己添加的工作区保持不变。

## 工作区里有什么

| 路径 | 内容 |
| --- | --- |
| `deliverable/project.json` | 交付的设计：可编辑的 OS Optics 工程，指标以目标的形式写在其中 |
| `deliverable/outcome.json` | 结果：状态（`DELIVERED`、`INFEASIBLE`、`BLOCKED`），每项指标的数值、单位、评估和原因，假设，设计树节点和证据 |
| `results/` | 引擎的计算结果（`results/runs/<name>/`）、参数扫描、优化历史、图表和报告 |
| `.os-optics/` | 设计树：每个被采纳的设计状态及其指标和证据；`.os-optics/run/viewer.json` 是 3D 查看器的连接记录 |
| `scripts/` | 智能体使用的辅助脚本（`evaluate.py`、`sweep.py`、`merit.py`、`post.py`、`outcome.py`） |
| `schemas/` | `outcome.json` 的格式定义 |
| `AGENTS.md`、`CLAUDE.md` | 智能体的工作说明（自动生成；请修改 os-optics-agent 仓库中的 `templates/workspace-instructions.md`） |
| `requirements.txt` | 该工作区对应的引擎和设计工具版本 |
| `.os-optics-viewer-start.json` | 首次交付之前 3D 查看器显示的初始设计 |

`deliverable/project.json` 生成后，3D 查看器会显示它；在此之前显示初始设计。

## OS Optics 文件夹

| 路径 | 内容 |
| --- | --- |
| `launch.cmd`、`launch.sh`、`launch.command` | 各平台的启动器 |
| `bin/` | 使用内置 Python 的 `os-optics`、`os-optics-kit`、`os-optics-lens`，供终端使用 |
| `workspace/` | 初始工作区（只复制，不修改） |
| `data/workspace/` | 你的工作区 |
| `data/dsh/` | 工作台设置、密钥、会话 |
| `data/oso/logs/` | `viewer.log`、`workbench.log` |
| `data/oso/run/launcher.json` | 正在运行的实例：地址、登录链接、查看器状态 |
| `runtime/`、`app/`、`plugins/`、`wheels/` | 内置的 Node.js、Python、运行时、工作台插件和 Python 包 |
| `SHA256SUMS`、`versions.lock.json`、`build-info.json` | 校验和以及每个组件的确切版本 |

完整表格和细节见 [docs/install.md](../install.md#folders)（英文）。

## 多个工作区

`--workspace DIR` 让 OS Optics 使用另一个文件夹。启动器会直接使用该文件夹，所以每个新工作区都应从初始工作区复制而来：

```sh
cp -R OSO-<version>-linux-x64/workspace ~/designs/collimator   # Windows：robocopy workspace D:\designs\collimator /E
./OSO-<version>-linux-x64/launch.sh --workspace ~/designs/collimator
```

一个 OS Optics 文件夹同时只运行一个实例；切换工作区前请先停止。

## 在终端中打开交付的设计

`bin/` 中的工具不需要工作台和模型也能使用，例如：

```sh
bin/os-optics-kit summary data/workspace/results/runs/<name>          # Windows：bin\os-optics-kit.cmd ...
bin/os-optics-kit view data/workspace/deliverable/project.json --evaluate
```

`view --evaluate` 会在浏览器中打开一个本地只读查看器，并把工程计算一次到临时文件夹，不会修改工程文件。按 Ctrl+C 停止查看器。
