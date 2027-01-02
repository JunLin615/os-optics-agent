# 升级与卸载

[OS Optics Agent](../../README.md) · [English](../en/upgrade-uninstall.md) · 简体中文

OS Optics 是一个便携文件夹，不会向系统安装任何东西：没有安装程序、没有服务、没有系统级设置。它的进程把设置、密钥、缓存、
临时文件和日志都保存在 `data/` 下（如果设置了 `OSO_DATA_DIR`，则在该文件夹下）。桌面应用则保存在当前用户的文件夹中（见
[桌面应用](#桌面应用)）。

OS Optics 不会读取或修改独立安装的 DeepSeek Harness：它的运行时只使用 `data/dsh` 和 `data/agents`，从不使用 `~/.dsh` 或
`~/.agents`；启动、升级或删除 OS Optics 都不会改动这些文件夹。

## 离线部署升级前的准备

新版默认按需检查目录并下载获授权的三维模型，即使使用的是本地模型。已有的 `oso/lan-only` 部署会继续保持离线。
如果原来依赖旧版的默认行为，请在启动新版之前，在目标数据文件夹中创建空文件 `oso/offline`。
详见[离线模式](install.md#目录访问与离线模式)。

请保留原数据文件夹，包括 `opensci/catalog/`，这样才能继续使用校验通过且可能已下架的模型。
向全新文件夹导入设置会带上离线偏好，但不会复制目录缓存。替换前请备份原文件夹。

## 你的数据与产品文件

数据文件夹中有两类文件。包括项目文件夹在内的每个位置、其归属以及升级时的处理方式，见[你的文件保存在哪里](workspace.md#你的文件保存在哪里)
（`launch.sh --print-paths` 会输出这些信息）。

- **属于你的。** 你创建或修改的一切：API 密钥（`dsh/.credentials.yaml`）、`dsh/.env`、“模型”设置
  （`dsh/profiles/web/cordis.patch.yml`）、会话（`dsh/sessions/`、`dsh/storages/`、`dsh/attachments/`）、全局指令
  （`dsh/AGENTS.md`、`agents/AGENTS.md`）、你的技能（`dsh/skills/`、`agents/skills/`）、`dsh/` 和 `agents/` 下的其他文件、你的镜头资产（`oso/lens/`）、
  原生材料库（`oso/materials.json`）、`oso/lan-model-hosts.txt`、`oso/lan-only`、`oso/offline`、你的 Kit 设置（`oso/settings.json`）、工作区（`workspace/`，其设计树在 `workspace/.os-optics/`）以及日志。除下文所述未修改的起始工作区文件外，OS Optics 从不覆盖它们。
- **属于产品的。** `web` 配置的工作台运行时：`dsh/profiles/web/package.json`、锁定文件 `pnpm-lock.yaml` 和
  `dsh/profiles/web/node_modules/`。它们属于某一个版本，由下一个版本替换。你自己添加到 `web` 配置的插件也保存在这些文件中，
  因此不会被带到新版本：新版本替换这些文件时会列出它们，导入时也会列出。升级后请重新添加这些插件。你自己创建的配置属于你：
  导入会复制它的插件列表（`package.json`、`pnpm-lock.yaml`），但不复制已安装的插件（`node_modules`），请在新版本中重新安装。

`workspace/` 中来自起始工作区的文件（`AGENTS.md`、`CLAUDE.md`、`README.md`、`requirements.txt`、`.gitignore`、`.claude/`、
`scripts/` 和 `schemas/`）与某一版本的 Engine 和 Kit 配套。新版本启动时，如果数据文件夹中的这些文件较旧，会更新其中仍与
OS Optics 放入时完全相同的文件，并把旧文件保存到 `oso/backup/<n>/workspace/`；启动时会列出它们。你修改或删除过的文件保持原样。
如果你修改过 `scripts/_common.py`，整个 `scripts/` 都保持不变，也不会加入新脚本，因为其他脚本依赖它。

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
4. 启动新版本，确认模型、技能和工作区都在。
   如果新版本的 Engine 不同，3D 查看器会把旧版本的结果显示为“非当前”，不绘制它的光束，也不把它的目标计为已达到。运行及其记录
   都会保留；重新计算该设计即可再次看到。
5. 新版本工作正常、且仍需要的对话都已在其中继续后（见[较早的对话](troubleshooting.md#导入之后较早的对话)），删除旧文件夹。不再需要时，也可以删除 `data/oso/backup/`（被替换的
   产品文件和移走的旧版官方技能，以及[回退](#回退)所需的工作区列表副本）和 `data/oso/i/`（导入文件夹，见下文）。

导入的规则：

- 新数据文件夹中没有的文件会被复制；完全相同的文件会跳过。
- 新版本自带、你尚未修改的默认文件（`dsh/.env`、“模型”设置、`oso/lan-model-hosts.txt`）会被你的文件替换，默认文件保存在
  `data/oso/i/<n>/r/`。旧文件如果仍是旧版本自己未修改的默认文件（从旧版 OS Optics 文件夹导入时可以判断，其 `SHA256SUMS` 列出了它自带的文件，包括起始工作区的
  `AGENTS.md` 和 `scripts/`；仅从数据文件夹导入时，起始工作区的文件也能判断），则不会导入，因此旧的默认文件永远不会替换较新的默认文件；
  摘要会列出这些文件。`oso/lan-model-hosts.txt` 只有在其中至少列出一个主机时才会替换新的默认文件。
- 其他已存在且内容不同的文件保持不变，旧副本保存为 `data/oso/i/<n>/c/<路径>`，摘要会列出这些文件。这样，新版本自带的工作区
  文件优先：如果你修改过工作区的 `AGENTS.md` 或 `scripts/`，修改后的副本在 `c/` 中，不再生效；请与新文件比较，把需要的内容
  复制回来。
- 密钥文件（`dsh/.credentials.yaml`）按名称合并，因为每次启动都会把自己的浏览器登录密钥写入其中：旧文件夹中保存、而新文件夹
  没有的 API 密钥和模型登录会被添加；新文件夹自己的登录密钥保持不变。某个密钥或登录在两边都有但值不同时，保留新文件夹的值，
  旧文件保存在 `c/` 中，报告会列出它的名称（只有名称，从不包含值）。
- 设计模式（自主设计或用户主导）只保存在一个地方：`oso/settings.json`。早期版本还把它保存在工作台的设置中；只保存在那里的
  用户主导选择会被移入 `oso/settings.json` 一次（在本版本首次启动时，或由导入完成）。导入把设计模式作为一个决定处理：自己选择过
  设计模式的文件夹（它的 `oso/settings.json` 中有设计模式，或该文件无法读取）保留自己的，不采用旧文件夹的；从未选择过的文件夹
  （无论是否启动过）采用旧文件夹运行时的模式。旧 `oso/settings.json` 中新文件没有的其他条目会被添加；新文件已有但值不同的条目
  保持不变，旧文件保存在 `c/` 中。摘要和报告（`design_mode`）会说明生效的是哪种模式，此后只由 `oso/settings.json` 决定；撤销
  导入会把该文件恢复原样。
- 工作台的工作区列表（`dsh/storages/workspace.json`）用完整路径记录工作区。导入会把旧列表合并到新列表中，并把旧文件夹的工作区
  （无论它在哪里，包括移动之前的位置）改为新的 `data/workspace`；之后指向同一文件夹的条目合并为一条，保留其全部对话。数据文件夹
  之外的工作区（`--workspace`）保持原路径。本版本无法识别格式的列表会作为普通文件导入，摘要会请你重新选择工作区。启动器创建的
  设计树记录（`oso/tree-stores.json`）以同样方式更新。
- 设计树（`workspace/.os-optics/`：设计树存储、其事件和项目私有技能）作为一个整体导入，从不逐个文件合并。新工作区还没有设计树，
  或只有首次启动创建的空设计树时，旧设计树会被完整地放到位（空设计树移到 `r/`）。新工作区的设计树已经包含工作内容时，它保持
  不变，旧设计树被完整地保存在 `data/oso/i/<n>/c/workspace/.os-optics/`，摘要会说明这一点。查看器的运行时文件夹
  `.os-optics/run/` 永远不会被导入。Live 历史按设计逐个加入新工作区自己的 Live 历史（`.os-optics/live/designs/`，原有内容保留）：
  包括旧工作区的通道，以及 OS Optics 1.0 在旧数据文件夹的缓存中（`xdg/cache/os-optics-kit/live/`，Windows 上为
  `localappdata/os-optics-kit/live/`）为旧工作区及其中的文件夹保存的通道，旧文件夹移动之前的也包括在内（如果某个通道的
  `data/workspace` 文件夹在别处仍然存在，它属于那个文件夹，不会加入）。新工作区已有同名但运行记录不同的设计时，保留新工作区的，
  旧的保存在 `c/` 中；旧工作区的两个文件夹各有一个同名设计时，加入最后修改的那个，另一个保存在 `c/` 中；旧工作区以外文件夹的
  Live 历史留在旧文件夹中。摘要会逐一列出这些情况。这些记录
  按原样复制，其中用运行文件夹在旧文件夹中的完整路径指明运行结果；Live 页面会在 `data/workspace/` 下相同的相对路径找到它。设计树被视为空，是指它与启动器创建时完全相同，或其中只有 `VERSION` 文件和不含设计节点的
  SQLite 数据库（启动器不借助 Kit 读取：`nodes` 表为空，或没有任何行）；存储格式由 Kit 决定，其他情况都视为包含工作内容，而被替换的
  空设计树无论如何都保存在 `r/` 中。
- 链接和联接点永远不会被跟随或导入，本身是链接的设计树也不会；摘要（以及报告）会列出它们，你可以手动复制它们指向的内容。
  工作台自己从设计文件夹指向 `scripts/` 和 `schemas/` 的链接不会列出：继续处理该设计时会重新创建。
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

在未开启长路径的 Windows 上，单独的数据文件夹下面必须为安装包放入的最深文件及其备份或暂存副本（`oso/backup/<n>/`、
`oso/i/<n>/s/`）留出空间。启动器根据安装包算出上限，路径过长时以 `WINDOWS_DATA_PATH_TOO_LONG` 拒绝启动，并给出两个长度；
`C:\OSO-data` 这样的短文件夹总能满足。你的对话可能位于更深的位置（见 [Windows 路径](troubleshooting.md#windows-路径)）；导入会在
复制任何文件之前先检查它们。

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
| `oso/materials.json` | 你的独立原生光学材料库（如果有） |
| `oso/lens/` | 你自己的镜头记录和索引（如果有） |
| `oso/lan-model-hosts.txt` | 需要绕过代理的局域网模型主机 |
| `oso/settings.json` | 你保存的 Kit 偏好，包括设计模式和 Lens 引导 |
| `workspace/` | 你的设计、计算结果、交付物和设计树 |

桌面应用把这些文件保存在它自己的数据文件夹中，而不是 `data/`：`%LOCALAPPDATA%\OS Optics`（Windows）、
`~/Library/Application Support/OS Optics`（macOS）或 `$XDG_DATA_HOME/os-optics`（Linux；默认 `~/.local/share/os-optics`）。
例如，桌面应用的局域网模型主机列表就是那里的 `oso/lan-model-hosts.txt`。要把便携文件夹中的文件带入桌面应用，请使用带
`--desktop` 的导入（见[桌面应用](#桌面应用)）。

保留新版本自带的 `dsh/profiles/web/package.json`、`pnpm-lock.yaml` 和 `node_modules`：它们属于新版工作台。手动复制的
`dsh/storages/` 仍记录旧的工作区路径：请在工作台中用“选择工作区”选择新的 `data/workspace`。

1.0 及更早版本把 `data/home` 作为 OS Optics 各程序的主文件夹。之后的版本使用你自己的主文件夹（见
[工作区结构](workspace.md#主文件夹与数据文件夹)），`data/home` 中不再保存任何内容，导入也不会复制它。程序保存在其中、你仍需要的
内容（例如 `data/home/.opensci/`）请手动复制。

## 桌面应用

桌面应用把数据保存在当前用户账户的文件夹中，从不放在已安装的程序内，因此更新或卸载不会影响它：

| 系统 | 数据文件夹 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\OS Optics` |
| macOS | `~/Library/Application Support/OS Optics` |
| Linux | `$XDG_DATA_HOME/os-optics`（通常为 `~/.local/share/os-optics`） |

要把便携版 OS Optics 文件夹中的工作带到桌面应用，请先关闭桌面应用，然后从同一版本或更新版本的便携文件夹运行带 `--desktop` 的导入：

```sh
./OSO-<version>-linux-x64/launch.sh --import-data ./OSO-<old>-linux-x64 --desktop    # macOS：launch.command
C:\OSO\OSO-<version>-win-x64\launch.cmd --import-data C:\OSO\OSO-<old>-win-x64 --desktop
```

它按上文的规则导入到桌面数据文件夹（`--data-dir DIR` 可指定其他文件夹）：密钥、对话、附件、工作区、设计树、技能和你的设置。
密钥文件仍只有你自己可读。它还会把网页工作台的模型设置、默认模型和默认预设复制到桌面应用的设置
（`dsh/profiles/desktop/cordis.patch.yml`），设计模式按上文的规则处理。桌面应用中已有且取值不同的设置保持不变；摘要会列出它，网页工作台的取值保存在
`oso/i/<n>/c/`。只适用于网页工作台的设置（例如它的监听地址）不会复制。

便携文件夹只会被读取，仍可继续使用：要回退，关闭桌面应用并启动便携文件夹即可。

## 回退

在删除旧文件夹之前，它仍然可以使用：停止新版本，启动旧版本即可。导入不会改动旧文件夹。使用共享的 `OSO_DATA_DIR` 时，从本版本
起的各版本会在启动时换回自己的产品文件；如要回退到更早的版本，请先把 `oso/backup/<n>/` 下的文件移回原处。工作区中已更新的脚本和说明
不会自动换回：请从 `oso/backup/<n>/workspace/` 复制旧文件。

在同一个数据文件夹（桌面应用的数据文件夹，或共享的 `OSO_DATA_DIR`）上回退到 OS Optics 1.2.0 或更早版本时，工作区列表还需要多做
一步。从本版本起，运行时在首次启动时会把列表（`dsh/storages/workspace.json`）改存为较新的格式（版本 3）。1.2.0 读不了这种格式，
于是显示不出任何工作区。在首次启动之前，新版本会把旧格式的列表另存一份为 `oso/backup/workspace-v2.json`，并给出提示；之后每次
启动时若列表仍是旧格式，都会更新这份副本，因此它总是 1.2.0 能读取的最新列表。回退步骤：

1. 关闭新版本。
2. 将版本 3 的列表（`dsh/storages/workspace.json`）另存一份，供以后再次升级时使用。
3. 在数据文件夹中，用 `oso/backup/workspace-v2.json` 覆盖 `dsh/storages/workspace.json`。
4. 启动旧版本。

这份副本保存的是升级前的列表：在新版本中添加的工作区不在其中，但它们的文件夹和对话仍在原处。在新版本中继续过的对话在 1.2.0
中打不开，因为新运行时会记录一项 1.2.0 不认识的变更；1.2.0 仍会列出这些对话，升级回新版本后即可再次打开。从未有过列表、或列表已是较新格式的
数据文件夹没有这份副本，也不需要。如果以后仍可能回退，删除 `oso/backup/` 时请保留这个文件。导入从不复制它，任何安装包中也没有它。

## 卸载

1. 停止 OS Optics。
2. 复制需要保留的内容：设计在 `data/workspace/`（或你用 `--workspace` 指定的文件夹），密钥在 `data/dsh/.credentials.yaml`，
   技能在 `data/dsh/skills/` 和 `data/agents/skills/`。
3. 删除 OS Optics 文件夹。如果设置了 `OSO_DATA_DIR`，也删除该文件夹。对于桌面应用，先卸载它；如不保留工作内容，再删除它的
   数据文件夹（见[桌面应用](#桌面应用)）。

由于没有安装任何东西，所以没有卸载程序，Windows 的 **应用** 列表中也没有需要删除的条目。浏览器可能保留了 `127.0.0.1` 上工作台
的网站数据，如需要可在浏览器设置中清除。
