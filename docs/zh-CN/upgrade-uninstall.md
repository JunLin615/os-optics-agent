# 升级与卸载

[OS Optics Agent](../../README.md) · [English](../en/upgrade-uninstall.md) · 简体中文

OS Optics 是一个便携文件夹，不会向系统安装任何东西：没有安装程序、没有服务、没有系统级设置。它的进程把设置、密钥、缓存、
临时文件和日志都保存在 `data/` 下（如果设置了 `OSO_DATA_DIR`，则在该文件夹下）。

OS Optics 不会读取或修改独立安装的 DeepSeek Harness：它的运行时只使用 `data/dsh` 和 `data/agents`，从不使用 `~/.dsh` 或
`~/.agents`；启动、升级或删除 OS Optics 都不会改动这些文件夹。

## 你的数据与产品文件

数据文件夹中有两类文件。

- **属于你的。** 你创建或修改的一切：API 密钥（`dsh/.credentials.yaml`）、`dsh/.env`、“模型”设置
  （`dsh/profiles/web/cordis.patch.yml`）、会话（`dsh/sessions/`、`dsh/storages/`、`dsh/attachments/`）、全局指令
  （`dsh/AGENTS.md`、`agents/AGENTS.md`）、你的技能（`dsh/skills/`、`agents/skills/`）、`dsh/` 和 `agents/` 下的其他文件、
  `oso/lan-model-hosts.txt`、工作区（`workspace/`，其设计树在 `workspace/.os-optics/`）以及日志。OS Optics 从不覆盖它们。
- **属于产品的。** `web` 配置的工作台运行时：`dsh/profiles/web/package.json`、锁定文件 `pnpm-lock.yaml` 和
  `dsh/profiles/web/node_modules/`。它们属于某一个版本，由下一个版本替换。

官方的 `optical-design` 技能不在数据文件夹中：它随 OS Optics 文件夹的 `app/skills/` 提供，并随每个新版本更新。旧版本把它
安装在 `data/agents/skills/optical-design`。启动时，如果那里的副本未被修改，会被移到 `data/oso/backup/<时间>/`，从而使用新版本的
官方技能。你修改过的副本会保留在原处，每次启动都会提示：正在使用它而不是官方技能。

## 升级

1. 停止 OS Optics（在其控制台窗口按 Ctrl+C，或关闭窗口）。
2. 把新版本解压到旧版本旁边，例如 `C:\OSO\OSO-<new>-win-x64` 与 `C:\OSO\OSO-<old>-win-x64` 并列。解压前先校验 `.sha256`。
3. 从旧版本导入你的数据（在新版本首次启动之前或之后均可）：

   ```sh
   ./OSO-<new>-linux-x64/launch.sh --import-data ./OSO-<old>-linux-x64        # macOS：launch.command
   C:\OSO\OSO-<new>-win-x64\launch.cmd --import-data C:\OSO\OSO-<old>-win-x64
   ```

   `--import-data` 接受旧版 OS Optics 文件夹、它的 `data` 文件夹，或旧版本用作 `OSO_DATA_DIR` 的文件夹。它把属于你的文件
   （见上文）复制到新的数据文件夹，打印简短的摘要后退出，不会启动工作台。
4. 启动新版本，确认模型、会话、技能和工作区都在。
5. 新版本工作正常后，删除旧文件夹。

导入的规则：

- 新数据文件夹中没有的文件会被复制；完全相同的文件会跳过。新版本自带、你尚未修改的默认文件（`dsh/.env`、“模型”设置、
  `oso/lan-model-hosts.txt`）会被你的文件替换，默认文件保存在 `data/oso/imports/<时间>/replaced/`。
- 其他已存在且内容不同的文件保持不变，旧副本保存为 `data/oso/imports/<时间>/conflicts/<路径>`，摘要会列出这些文件。这样，
  新版本自带的工作区文件（`AGENTS.md`、`scripts/`）优先，而你的旧副本仍然可用。
- 产品文件、缓存、日志以及未修改的旧版官方技能永远不会被导入。
- 每个文件先复制到 `data/oso/imports/<时间>/staging`，再移到目标位置；`data/oso/imports/<时间>/report.json` 记录导入过程。
  如果导入中途停止（磁盘已满、文件被占用），再次运行同样的命令即可：它会继续，已存在的文件会报告为已存在。重复运行是安全的。
- 旧文件夹只会被读取。以下情况导入会拒绝执行：任一 OS Optics 正在运行；指定的文件夹就是本 OS Optics 自己的数据文件夹；
  指定的文件夹不是 OS Optics 文件夹。

### 使用 `OSO_DATA_DIR` 时

如果用 `OSO_DATA_DIR` 把数据放在别处，新版本可以继续使用同一个文件夹。新版本首次启动时，会用自己的产品文件替换其中的
产品文件，并把旧的移到 `<OSO_DATA_DIR>/oso/backup/<时间>/`；你的文件保持不变。`oso/managed.json` 记录执行替换的版本，
中断的更新会在下次启动时完成。你也可以为新版本指定一个新的空 `OSO_DATA_DIR`，再用 `--import-data` 导入旧的文件夹。

### 手动复制

如果无法运行导入，请在新版本首次启动之前，把以下内容从旧的数据文件夹复制到新的数据文件夹：

| `data/` 下的路径 | 内容 |
| --- | --- |
| `dsh/.credentials.yaml` | 你的 API 密钥 |
| `dsh/.env` | 可选的运行时设置 |
| `dsh/profiles/web/cordis.patch.yml` | 你的模型设置 |
| `dsh/sessions/`、`dsh/storages/`、`dsh/attachments/` | 你的工作台会话 |
| `dsh/AGENTS.md`、`agents/AGENTS.md` | 你的全局指令（如果写过） |
| `dsh/skills/`、`agents/skills/` | 你自己的技能（除非修改过，否则不要复制 `agents/skills/optical-design`） |
| `oso/lan-model-hosts.txt` | 需要绕过代理的局域网模型主机 |
| `workspace/` | 你的设计、计算结果、交付物和设计树 |

保留新版本自带的 `dsh/profiles/web/package.json`、`pnpm-lock.yaml` 和 `node_modules`：它们属于新版工作台。第三方程序保存在
`data/home` 中的文件不在导入和上表范围内，如有需要请手动复制。

## 回退

在删除旧文件夹之前，它仍然可以使用：停止新版本，启动旧版本即可。导入不会改动旧文件夹。使用共享的 `OSO_DATA_DIR` 时，从本版本
起的各版本会在启动时换回自己的产品文件；如要回退到更早的版本，请先把 `oso/backup/<时间>/` 下的文件移回原处。

## 卸载

1. 停止 OS Optics。
2. 复制需要保留的内容：设计在 `data/workspace/`（或你用 `--workspace` 指定的文件夹），密钥在 `data/dsh/.credentials.yaml`，
   技能在 `data/dsh/skills/` 和 `data/agents/skills/`。
3. 删除 OS Optics 文件夹。如果设置了 `OSO_DATA_DIR`，也删除该文件夹。

由于没有安装任何东西，所以没有卸载程序，Windows 的 **应用** 列表中也没有需要删除的条目。浏览器可能保留了 `127.0.0.1` 上工作台
的网站数据，如需要可在浏览器设置中清除。
