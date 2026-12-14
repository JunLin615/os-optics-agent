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
  `oso/lan-model-hosts.txt`、你的设计模式（`oso/settings.json`）、工作区（`workspace/`，其设计树在 `workspace/.os-optics/`）以及日志。OS Optics 从不覆盖它们。
- **属于产品的。** `web` 配置的工作台运行时：`dsh/profiles/web/package.json`、锁定文件 `pnpm-lock.yaml` 和
  `dsh/profiles/web/node_modules/`。它们属于某一个版本，由下一个版本替换。你自己添加到 `web` 配置的插件也保存在这些文件中，
  因此不会被带到新版本：新版本替换这些文件时会列出它们，导入时也会列出。升级后请重新添加这些插件。你自己创建的配置属于你：
  导入会复制它的插件列表（`package.json`、`pnpm-lock.yaml`），但不复制已安装的插件（`node_modules`），请在新版本中重新安装。

官方的 `optical-design` 技能不在数据文件夹中：它随 OS Optics 文件夹的 `app/skills/` 提供，并随每个新版本更新。旧版本把它
安装在 `data/agents/skills/optical-design`。启动时，如果那里的副本未被修改，会被移到 `data/oso/backup/<n>/`（`<n>` 是一个
编号），从而使用新版本的官方技能。你修改过的副本会保留在原处，每次启动都会提示：正在使用它而不是官方技能；你的其他同名技能
（包括单个 `<name>.md` 文件或链接的文件夹）也会这样提示。如果未修改的副本无法移走（文件被占用），它会完整地保留在原处，启动时
会给出提示，下次启动时再次尝试；另一个实例或 `--headless` 运行正在使用数据文件夹时也是如此。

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
5. 新版本工作正常后，删除旧文件夹。不再需要时，也可以删除 `data/oso/backup/`（被替换的产品文件和移走的旧版官方技能）和
   `data/oso/i/`（导入文件夹，见下文）。

导入的规则：

- 新数据文件夹中没有的文件会被复制；完全相同的文件会跳过。
- 新版本自带、你尚未修改的默认文件（`dsh/.env`、“模型”设置、`oso/lan-model-hosts.txt`）会被你的文件替换，默认文件保存在
  `data/oso/i/<n>/r/`。旧文件如果仍是旧版本自己未修改的默认文件（从旧版 OS Optics 文件夹导入时可以判断，其 `SHA256SUMS` 列出了它自带的文件，包括起始工作区的
  `AGENTS.md` 和 `scripts/`），则不会导入，因此旧的默认文件永远不会替换较新的默认文件；
  摘要会列出这些文件。`oso/lan-model-hosts.txt` 只有在其中至少列出一个主机时才会替换新的默认文件。
- 其他已存在且内容不同的文件保持不变，旧副本保存为 `data/oso/i/<n>/c/<路径>`，摘要会列出这些文件。这样，新版本自带的工作区
  文件优先：如果你修改过工作区的 `AGENTS.md` 或 `scripts/`，修改后的副本在 `c/` 中，不再生效；请与新文件比较，把需要的内容
  复制回来。
- 设计树（`workspace/.os-optics/`：设计树存储、其事件和项目私有技能）作为一个整体导入，从不逐个文件合并。新工作区还没有设计树，
  或只有首次启动创建的空设计树时，旧设计树会被完整地放到位（空设计树移到 `r/`）。新工作区的设计树已经包含工作内容时，它保持
  不变，旧设计树被完整地保存在 `data/oso/i/<n>/c/workspace/.os-optics/`，摘要会说明这一点。查看器的运行时文件夹
  `.os-optics/run/` 永远不会被导入。设计树被视为空，是指它与启动器创建时完全相同，或其中只有 `VERSION` 文件和不含设计节点的
  SQLite 数据库（启动器不借助 Kit 读取：`nodes` 表为空，或没有任何行）；存储格式由 Kit 决定，其他情况都视为包含工作内容，而被替换的
  空设计树无论如何都保存在 `r/` 中。
- 链接和联接点永远不会被跟随或导入，本身是链接的设计树也不会；摘要（以及报告）会列出它们，你可以手动复制它们指向的内容。
  Windows 上只是看起来像链接的文件夹（例如 OneDrive 按需文件或重复数据删除的文件夹）会作为普通文件夹导入。
- SQLite 的附属文件（`*-wal`、`*-shm`、`*-journal`）永远不会被导入。日志中仍有数据的数据库未正常关闭，不会被导入（对设计树而言
  是整个设计树），摘要会列出它。请启动一次旧版本并将其停止，然后重新导入。
- 产品文件、缓存、日志以及未修改的旧版官方技能永远不会被导入。你添加到旧版 `web` 配置的插件会在摘要和报告中列出：请重新添加。
  已安装插件（`node_modules`）未被导入的配置也会列出。
- 每个文件先复制到 `data/oso/i/<n>/s/`（暂存），再移到目标位置；`data/oso/i/<n>/report.json` 记录导入过程。这些文件夹名称很短，
  以使路径不超出 Windows 的限制。如果导入中途停止（磁盘已满、文件被占用），再次运行同样的命令即可：它会继续，已存在的文件会
  报告为已存在。重复运行是安全的。无法移走的文件保持原样，旧副本放入 `c/`。
- 旧文件夹只会被读取。以下情况导入会拒绝执行：任一 OS Optics 正在运行（工作台，或本版本及以后版本的 `--headless` 运行）；指定的文件夹就是本
  OS Optics 自己的数据文件夹；指定的文件夹不是 OS Optics 文件夹。

### 使用 `OSO_DATA_DIR` 时

如果用 `OSO_DATA_DIR` 把数据放在别处，新版本可以继续使用同一个文件夹。新版本首次启动时，会用自己的产品文件替换其中的
产品文件，并把旧的移到 `<OSO_DATA_DIR>/oso/backup/<n>/`；你的文件保持不变，启动时会列出移走的文件以及你添加到 `web` 配置的
插件。缺失的产品文件会在下次启动时补回。`oso/managed.json` 记录执行替换的版本；中断的更新，或因文件被占用而保持原样的更新，
会在下次启动时完成；另一个实例或（本版本及以后版本的）`--headless` 运行正在使用该文件夹时不会做任何改动。所有新文件都会先复制好
（暂存为 `<名称>.new-oso`），然后才移走旧文件，且最先替换 `node_modules`；如果复制失败（磁盘已满），不做任何改动；如果某个文件被
占用，它和它之后的文件保持原样。无论哪种情况，启动都会使用现有文件继续进行并给出提示，下次启动时再次尝试。各次启动和导入通过
`oso/run/data.lock` 依次进行（崩溃留下的锁在其进程已不存在或超过三小时后会被移除）。新版本工作正常后可删除 `oso/backup/`。
你也可以为新版本指定一个新的空 `OSO_DATA_DIR`，再用 `--import-data` 导入旧的文件夹。

在 Windows 上，除非已开启长路径支持，`OSO_DATA_DIR` 的路径最多 50 个字符（例如 `C:\OSO-data`）：比 OS Optics 文件夹自带的
`data` 文件夹允许的长度短 15 个字符，为最深的产品文件的备份（`oso/backup/<n>/`）和暂存副本留出空间。路径过长时启动器会以
`WINDOWS_DATA_PATH_TOO_LONG` 拒绝启动。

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
| `oso/settings.json` | 你的设计模式（自主设计或用户主导），如果你修改过 |
| `workspace/` | 你的设计、计算结果、交付物和设计树 |

保留新版本自带的 `dsh/profiles/web/package.json`、`pnpm-lock.yaml` 和 `node_modules`：它们属于新版工作台。第三方程序保存在
`data/home` 中的文件不在导入和上表范围内，如有需要请手动复制。

## 回退

在删除旧文件夹之前，它仍然可以使用：停止新版本，启动旧版本即可。导入不会改动旧文件夹。使用共享的 `OSO_DATA_DIR` 时，从本版本
起的各版本会在启动时换回自己的产品文件；如要回退到更早的版本，请先把 `oso/backup/<n>/` 下的文件移回原处。

## 卸载

1. 停止 OS Optics。
2. 复制需要保留的内容：设计在 `data/workspace/`（或你用 `--workspace` 指定的文件夹），密钥在 `data/dsh/.credentials.yaml`，
   技能在 `data/dsh/skills/` 和 `data/agents/skills/`。
3. 删除 OS Optics 文件夹。如果设置了 `OSO_DATA_DIR`，也删除该文件夹。

由于没有安装任何东西，所以没有卸载程序，Windows 的 **应用** 列表中也没有需要删除的条目。浏览器可能保留了 `127.0.0.1` 上工作台
的网站数据，如需要可在浏览器设置中清除。
