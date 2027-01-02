# 工作区结构

[OS Optics Agent](../../README.md) · [English](../en/workspace.md) · 简体中文

工作区是智能体工作的文件夹。首次启动时，OS Optics 会把初始工作区（OS Optics 文件夹中的 `workspace/`）复制到
`data/workspace`，之后一直使用该文件夹。每次启动时，启动器会在浏览器打开前把该工作区加入工作台的工作区列表，
因此首次启动会在其中打开一个会话，旁边显示 3D 查看器；之后的启动会打开你上次使用的工作区。你自己添加的工作区保持不变。

## 工作区里有什么

| 路径 | 内容 |
| --- | --- |
| `deliverable/project.json` | 交付的设计：可编辑的 OS Optics 工程，指标以目标的形式写在其中 |
| `deliverable/outcome.json` | 结果：状态（`DELIVERED`、`INFEASIBLE`、`BLOCKED`），每项指标的数值、单位、评估和原因，假设，设计树节点和证据，以及与这些分开记录的独立评审状态（`review`） |
| `results/` | 引擎的计算结果（`results/runs/<name>/`）、参数扫描、优化历史、图表和报告 |
| `.os-optics/` | 设计树：每个被采纳的设计状态及其指标和证据；`.os-optics/run/viewer.json` 是 3D 查看器的连接记录；`.os-optics/skills/` 存放项目私有技能；`.os-optics/team/` 是设计团队的记录（见下文） |
| `scripts/` | 智能体使用的辅助脚本（`evaluate.py`、`sweep.py`、`merit.py`、`post.py`、`outcome.py`） |
| `schemas/` | `outcome.json` 的格式定义 |
| `AGENTS.md`、`CLAUDE.md` | 智能体的工作说明（自动生成；请修改 os-optics-agent 仓库中的 `templates/workspace-instructions.md`） |
| `requirements.txt` | 该工作区对应的引擎和设计工具版本 |
| `.os-optics-viewer-start.json` | 首次交付之前 3D 查看器显示的初始设计 |

`deliverable/project.json` 生成后，3D 查看器会显示它；在此之前显示初始设计。

## 工作台

每个对话都在 OS Optics 工作台中打开：对话旁边是 3D 查看器。新建会话、在侧边栏或历史记录中选择会话、刷新页面和重新启动，
都会回到工作台；侧边栏中没有单独的 OS Optics 入口。你在工作台顶部选择的视图（默认的 **指挥中心**、**工程视图**、关闭查看器的
**纯对话**）按工作区分别保存。

你从侧边栏添加的项目文件夹，在窗口以 **指挥中心** 或 **工程视图** 显示它的对话时，会自动获得自己的 3D 查看器；无需手动启动，也
无需回到 OS Optics 工作区。查看器就绪之前，窗格显示“正在为此项目启动 3D 查看器…”。它把该文件夹的设计树保存在 `.os-optics/`
中（查看器的初始设计放在 `.os-optics/run/viewer-home.json`，不会放在你的文件旁边）。同一时间最多三个项目有查看器；两分钟内没有
窗口显示某个项目时它的查看器会停止，切换到 **纯对话** 时立即停止，退出 OS Optics 时全部停止。整个磁盘、你的主文件夹、OS Optics
自身的文件夹或可被其他用户更改的文件夹不会获得查看器；窗格会说明原因和处理方法。

查看器的 Live 页面只显示你所在对话的结果，包括该对话启动的子智能体的结果。新对话在第一个结果出来之前显示“正在等待本设计的
首次可视化”，绝不会把其他对话的结果当作自己的。同一工作区中其他对话的结果仍可通过标签页查看，并注明来自其他对话；你把其中
一个固定在舞台上时，会一直显示它只是参考结果、不是本设计；不属于任何对话的结果（例如在终端中发布的）会注明未关联到对话。
一个对话接着另一个对话的设计继续工作时，该设计归属当前对话，之前的版本注明来自较早的对话。如果设计工具版本较旧、无法区分
对话，工作台顶部会提示 Live 显示的是该工作区中的全部设计。

## OS Optics 文件夹

| 路径 | 内容 |
| --- | --- |
| `launch.cmd`、`launch.sh`、`launch.command` | 各平台的启动器 |
| `bin/` | 使用内置 Python 的 `os-optics`、`os-optics-kit`、`os-optics-lens`，供终端使用 |
| `workspace/` | 初始工作区（只复制，不修改） |
| `data/workspace/` | 你的工作区 |
| `data/dsh/` | 工作台设置、密钥、会话；`data/dsh/skills/` 存放你自己的技能 |
| `data/agents/skills/` | 同样存放你自己的技能（随附时为空） |
| `data/oso/logs/` | `viewer.log`、`workbench.log`、`python-caches.log` |
| `data/oso/run/launcher.json` | 正在运行的实例：地址、登录链接、查看器状态 |
| `data/oso/run/viewer-requests.json`、`viewer-status.json` | 工作台正在显示 3D 查看器的项目，以及这些查看器的状态 |
| `app/skills/` | 官方技能（`optical-design`），每个新版本都会替换 |
| `runtime/`、`app/`、`plugins/`、`wheels/` | 内置的 Node.js、Python、运行时、工作台插件和 Python 包 |
| `SHA256SUMS`、`versions.lock.json`、`build-info.json` | 校验和以及每个组件的确切版本 |

完整表格和细节见[完整安装说明](install.md#folders)。

## 主文件夹与数据文件夹

OS Optics 的各程序看到的是你自己的主文件夹（`~`、`%USERPROFILE%`）：工作台的“选择工作区”从那里开始，`~/designs/collimator`
这样的路径指的是你的文件夹，智能体的终端使用你自己的 git 设置和字体。所有属于 OS Optics 自身的状态都逐项指定在数据文件夹中：工作台的
设置、密钥和对话（`data/dsh`、`data/agents`）、缓存和临时文件、npm 的设置、设计工具的设置和技能；不读取你自己的 pip 设置。独立安装的
DeepSeek Harness（`~/.dsh`、`~/.agents`）从不被当作 OS Optics 自己的设置读取（例外见[主文件夹本身是 git 仓库时](#主文件夹本身是-git-仓库时)），
其他智能体工具的设置也不读取：工作台的“导入 MCP 服务器”（连接器）在数据文件夹
中的空文件夹（`data/oso/foreign`）里查找 Claude Code 和 Codex 的设置，而不是 `~/.claude.json` 或 `~/.codex`；因此在智能体终端里运行的
`claude` 或 `codex` 命令同样不带你的设置启动。有两项与 OS Optics 之外的程序共用：OpenSci 登录令牌（`~/.opensci/token`），以及
macOS 上办公文档预览的字体缓存（`~/Library/Caches/libreoffice-kit`）。1.0 及更早版本则以 `data/home` 作为主文件夹。

数据文件夹是 OS Optics 文件夹中的 `data/`、`OSO_DATA_DIR` 指定的文件夹，或者对桌面应用而言，已安装程序之外的一个按用户区分的文件夹
（见[升级与卸载](upgrade-uninstall.md#桌面应用)）。
Python 的编译代码随 OS Optics 一起提供，因此命令从第一次运行起就能快速启动，也不会在程序文件旁写入任何内容；相应地，修改 `runtime/`
下的 `.py` 文件不会被 Python 察觉。每个版本首次启动后，OS Optics 会在后台保存 Matplotlib 的字体列表（`mpl`），因为智能体的命令
只能读取它，不能写入；删除这个文件夹是安全的，下次启动会重新填好。安装新字体后请重新启动 OS Optics，图形才能使用它。

## 你的文件保存在哪里

你的每个文件都有唯一的位置：要么在数据文件夹中（OS Optics 文件夹中的 `data/`、`OSO_DATA_DIR` 指定的文件夹，或桌面应用按用户区分的
文件夹），要么在项目文件夹中。下表给出的是相对于这些文件夹的路径。**归属**说明由谁维护该文件：你、智能体代你维护（它同样属于你），或
OS Optics 本身。**升级时**说明新版本如何处理它；“导入”指 `--import-data` 会从旧的数据文件夹复制它（见[升级与卸载](upgrade-uninstall.md)）。
`launch.sh --print-paths`（`launch.cmd`、`launch.command`）以 JSON 输出同一张表，并给出每个完整路径；加上 `--workspace DIR` 时还会列出
该项目的文件夹，以及每个技能名称在该项目中实际使用的技能和被它遮蔽的同名技能（只列出 `SKILL.md` 前置元数据含 `name` 和
`description` 的技能，与运行时的加载规则一致）。该命令不做任何修改。

<!-- user-space -->
数据文件夹中，由你用这套 OS Optics 打开的所有项目共用：

| 内容 | 位置（数据文件夹下） | 归属 | 升级时 | 读取方 |
| --- | --- | --- | --- | --- |
| 设置 | `dsh/.env`、`dsh/profiles/<profile>/cordis.patch.yml`（模型）、`oso/settings.json`（设计模式和 Lens 引导）、`oso/lan-model-hosts.txt`、`oso/lan-only`、`oso/offline` | 你 | 保留，导入 | 工作台 |
| API 密钥与登录信息 | `dsh/.credentials.yaml` | 你 | 保留，导入 | 工作台 |
| 记忆 | `dsh/AGENTS.md`、`agents/AGENTS.md`：你的全局指令，每个项目的每个会话都会收到 | 你 | 保留，导入 | 工作台 |
| 技能 | `dsh/skills/`、`agents/skills/`；`os-optics-kit team skill new --scope user` 写入 `dsh/skills/` | 你 | 保留，导入 | 工作台 |
| 工具 | `dsh/skills/<name>/`：放在技能文件夹中的脚本或程序，由其 `SKILL.md` 说明何时以及如何运行 | 你 | 保留，导入 | 工作台 |
| 工作流 | `dsh/skills/<name>/SKILL.md`：你反复使用的流程，以技能的形式编写 | 你 | 保留，导入 | 工作台 |
| 原生光学材料 | `oso/materials.json` | 你 | 保留，导入 | `os-optics-kit` |
| 镜头资产 | `oso/lens/`：你自己的镜头记录，以及用 `os-optics-lens` 由它们构建的索引；用 `--index`（或在该命令中设置的 `OS_OPTICS_LENS_INDEX`；启动 OS Optics 的 shell 中的值不会传下去）指定使用哪个。第一次需要时自行创建该文件夹 | 你 | 保留，导入 | `os-optics-lens` |
| 会话 | `dsh/sessions/`、`dsh/storages/`、`dsh/attachments/` | 你 | 保留，导入 | 工作台 |
| 项目 | `workspace/`（数据文件夹自带的工作区）、`dsh/storages/workspace.json`（工作台打开过的所有项目文件夹；其他项目文件夹仍在你存放的位置） | 你 | 保留，导入 | 工作台 |
| 设计绑定 | `oso/designs/bindings.json`：哪个对话在处理哪个设计 | OS Optics | 保留；导入后重新生成 | 工作台 |
| 日志 | `oso/logs/` | OS Optics | 保留，不导入 | — |
| 备份 | `oso/backup/`、`oso/i/`：刷新、退役技能或导入时移到一旁的内容 | OS Optics | 保留，不导入；新版本正常工作后可删除 | — |
| OS Optics 的记录 | `oso/managed.json`、`oso/state.json`、`oso/tree-stores.json`、`oso/workspace-locations.json`、`oso/python-caches.json`：数据文件夹收到的内容、工作台上次使用的端口、启动器创建的设计树、数据文件夹工作区到过的位置、已填充的 Python 缓存 | OS Optics | 保留，不导入；OS Optics 按需重写 | — |
| 工作台运行时 | `dsh/profiles/web/package.json`、`dsh/profiles/web/pnpm-lock.yaml`、`dsh/profiles/web/node_modules/` | OS Optics | 替换；旧副本移到 `oso/backup/<n>/` | 工作台 |
| 缓存与运行状态 | `tmp/`、`mpl/`、`pyc/`、`xdg/`、`appdata/`、`localappdata/`、`oso/run/`、`oso/foreign/`、`opensci/catalog/` | OS Optics | 不导入。请备份 `opensci/catalog/` 以保留已下载模型 | — |

OS Optics 文件夹中，每个新版本整体替换：

| 内容 | 位置（OS Optics 文件夹下） | 归属 | 升级时 | 读取方 |
| --- | --- | --- | --- | --- |
| 官方技能 | `app/skills/`（`optical-design`） | OS Optics | 替换 | 工作台 |
| 官方镜头索引 | `runtime/`（随包 `os-optics-lens` 中的索引） | OS Optics | 替换 | `os-optics-lens` |

每个项目文件夹中（即工作区；含有 `.git` 的那一级文件夹，否则就是该文件夹本身；所有智能体工具都读取的那几行使用含有 `.git` 的文件夹，
即使它是你的主文件夹，见下文）：

| 内容 | 位置（项目文件夹下） | 归属 | 升级时 | 读取方 |
| --- | --- | --- | --- | --- |
| 指令 | `AGENTS.md`、`CLAUDE.md` | OS Optics（你的修改会保留） | 仅在数据文件夹的工作区中、且未修改时更新 | 所有智能体工具 |
| 共享技能 | `.dsh/skills/`、`.agents/skills/` | 你 | 保留 | 所有智能体工具，包括普通的 DeepSeek Harness |
| 私有技能 | `.os-optics/skills/` | 智能体或你 | 保留 | 仅 OS Optics |
| 任务技能 | `.os-optics/team/skills/`、`.os-optics/designs/<name>/team/skills/`（某个设计自己的） | 智能体 | 保留 | `os-optics-kit team` |
| 记忆 | `.os-optics/team/`、`.os-optics/designs/<name>/team/`：设计团队的记录（你的原始请求、准则、决定、路线、评审、经验） | 智能体 | 保留 | `os-optics-kit team` |
| 工具 | `.os-optics/skills/<name>/`：放在私有技能文件夹中的脚本 | 智能体或你 | 保留 | 仅 OS Optics |
| 工作流 | `.os-optics/skills/<name>/SKILL.md`：本项目的流程，以私有技能的形式编写 | 智能体或你 | 保留 | 仅 OS Optics |
| 设计树 | `.os-optics/`：每个被采纳的设计状态及其指标和证据 | 智能体 | 保留 | `os-optics-kit`、3D 查看器 |
| 镜头设计 | `deliverable/`、`results/` | 智能体 | 保留 | — |
| 起始文件 | `scripts/`、`schemas/`、`requirements.txt` | OS Optics（你的修改会保留） | 仅在数据文件夹的工作区中、且未修改时更新 | — |
| 查看器状态 | `.os-optics/run/`、`.os-optics/live/` | OS Optics | 按需重建 | 工作台 |
<!-- /user-space -->

除此之外，OS Optics 没有单独的记忆、工具或工作流存储。每个会话都知道的是你的全局指令和你的技能；一个项目积累的经验是它的设计团队
记录和私有技能。工具和工作流以技能的形式保存，这样智能体能找到它、读到何时使用，并从技能文件夹中运行它。

这些位置对每个数据文件夹都相同。使用默认的便携文件夹时，你的技能在 `OSO-<version>-<platform>/data/dsh/skills/`；设置
`OSO_DATA_DIR=D:\OSO-data` 时在 `D:\OSO-data\dsh\skills\`；桌面应用中在 `%LOCALAPPDATA%\OS Optics\dsh\skills\`（macOS：
`~/Library/Application Support/OS Optics/dsh/skills/`，Linux：`~/.local/share/os-optics/dsh/skills/`）。

- **备份**：先停止 OS Optics，再复制数据文件夹（可以略去标为“备份时不需要”的各行）以及你的项目文件夹。恢复时，把副本放回作为同一版本的
  数据文件夹，或在更新的版本中对它运行 `--import-data`。
- **升级**：`--import-data` 会复制所有标为“导入”的行，从不复制属于产品的行；新版本自带其官方技能、运行时和镜头索引。
- **共享或导出**私有技能（连同其工具）给其他智能体工具：把 `.os-optics/skills/<name>/` 复制到项目中的 `.dsh/skills/<name>/` 或
  `.agents/skills/<name>/`（Claude Code：`.claude/skills/<name>/`）。共享副本在 OS Optics 中同样排在最前面。若要在独立安装的
  DeepSeek Harness 中使用你的某个技能，请自行把它复制到 `~/.dsh/skills/`：OS Optics 从不写入那里。
- **普通的 DeepSeek Harness** 打开同一项目时，读取项目的 `AGENTS.md`、`.dsh/skills/` 和 `.agents/skills/` 以及它自己的
  `~/.dsh` 和 `~/.agents`，从不读取 `.os-optics/` 或 OS Optics 的数据文件夹。OS Optics 同样读取项目的 `AGENTS.md` 和共享技能，
  但从不把 `~/.dsh` 或 `~/.agents` 当作自己的设置或用户技能读取。

### 主文件夹本身是 git 仓库时

共享的项目文件夹是向上最近的含有 `.git` 的文件夹。如果你的主文件夹本身是 git 仓库（有些人用这种方式管理配置文件），而其中某个项目文件夹
没有自己的仓库，那么该项目的共享项目文件夹就是你的主文件夹：包括 OS Optics 在内的每个智能体工具都会把 `~/AGENTS.md`、`~/.dsh/skills/`
和 `~/.agents/skills/` 当作该项目的指令和共享技能读取，因此独立安装的 DeepSeek Harness 的技能和指令会进入 OS Optics 在该项目中的会话。
OS Optics 的私有文件夹（`.os-optics/`）仍留在项目本身。工作区属于这种情况时，启动会给出提示；`--print-paths` 会在 `warnings` 中列出，
并在 `shared_project` 中给出共享行所用的文件夹。要把两者分开，请在项目文件夹中运行 `git init`，或把项目放在主文件夹仓库之外。

## 技能

技能是一个含有 `SKILL.md` 的文件夹。OS Optics 按以下顺序查找技能；两个位置有同名技能时，使用排在前面的：

1. 项目共享技能：工作区中的 `.dsh/skills/` 和 `.agents/skills/`（其他智能体工具也会读取）；
2. 当前智能体预设自带的技能；
3. 你的 OS Optics 技能：`data/dsh/skills/`（`$DSH_HOME/skills`）和 `data/agents/skills/`（`$DSH_AGENTS_HOME/skills`）；
4. `app/skills/` 中的 OS Optics 官方技能（`$DSH_BUNDLED_SKILL_DIR`）；
5. 运行时的内置技能（Office 文档等）；
6. 项目私有技能：工作区中的 `.os-optics/skills/`。只有在其他位置都没有使用该名称时才会使用；名称已被占用的私有技能会被跳过，
   并记录在日志中。

技能放在哪里：

- 只用于一个项目的技能：`<工作区>/.os-optics/skills/<name>/SKILL.md`，名称不得与任何共享技能、用户技能或官方技能相同。普通的
  DeepSeek Harness 或其他智能体工具打开同一文件夹时不会加载它。
- 用于你所有项目的技能：`data/dsh/skills/<name>/SKILL.md`。它随你的数据文件夹保存，`--import-data` 会导入它（见
  [升级与卸载](upgrade-uninstall.md)）。
- 要与项目中其他智能体工具共享的技能：工作区中的 `.dsh/skills/` 或 `.agents/skills/`。它们排在最前面，因此其中与官方技能
  同名的技能会在该项目中替代官方技能。

不要修改 `app/skills/` 中的官方技能：新版本会替换它们。如需修改，请把它以同样的名称复制到 `data/dsh/skills/`；之后每次启动
都会提示正在使用你的副本而不是官方技能。数据文件夹中的技能只属于 OS Optics：独立安装的 DeepSeek Harness 把技能保存在
`~/.dsh/skills` 和 `~/.agents/skills`，OS Optics 从不读取或修改它们。

## 设计模式

工作台顶部的 **设计模式** 设置决定智能体在多大程度上自行组织设计工作。你的选择只保存在一个地方：`data/oso/settings.json`，
重启和升级后依然有效。如果该文件无法读取，则使用默认的自主设计，文件保持原样，直到你修复或删除它。

| 模式 | 智能体的做法 |
| --- | --- |
| **自主设计**（默认） | 新会话使用 OS Optics 主智能体预设 `os-optics-lead`（除非你在设置中选择了其他默认预设），并开启智能体团队协作（见下文）。智能体按每个任务自行决定需要多少组织：简单的任务独立完成；长期或困难的任务组织下文的设计团队，并进行独立评审。 |
| **用户主导** | 智能体不会自行采用设计团队，而是听从你的安排。新会话不开启智能体团队协作。所有工具、技能和预设（包括团队预设）都可以照常由你选择使用。智能体在需要由你决定时可以询问你。 |

在自主设计模式下，无需有人守在屏幕前。智能体及其启动的每个助手会自行解决一般性的歧义，记录每项假设并继续工作；它们不会请你确认、批准或选择。工作台在运行时强制执行这一点：模式为自主设计时，任何智能体（主导者、助手、工作流步骤或其运行的代码）调用提问工具都会被拒绝，智能体随后继续工作；Claude Code 则由 `.claude/hooks/ask_gate.py` 钩子执行同样的规则。你仍可随时介入：你发送的消息会到达正在运行的设计，并以你的指示为准。只有在有证据或缺少不可替代的关键能力时，运行才会以 `INFEASIBLE` 或 `BLOCKED` 结束，一般的不确定性或优化未成功不构成理由。以下情况仍需要人：只有你能授权的操作（智能体不会执行，并在结果中列出，例如以你的 GitHub 账户发布案例）、你自己启动的计划模式和目标，以及切换到自主设计之前已在等待回答的问题。

两种模式下都以你明确作出的决定为准：你指定的起点、玻璃、限值或候选方案，或者让智能体停止或改变方向。智能体自行选定的内容，
例如你没有给出的阈值或公差、排名或候选清单，会在它的笔记、交接和最终报告中标为 `assumed`，与你的原话（`user`）分开，
因此之后的会话不会把它当成你的需求；这些内容始终可以修订。

模式对修改之后新建的会话生效；正在运行的会话保持原来的预设和团队协作设置。你自己在设置中选择的默认预设在切换模式时保持不变。
设计模式与 `os-optics-kit mode` 是同一个设置，因此在这个工作区中工作的其他智能体工具也会读取它；在终端中运行
`os-optics-kit mode set user-directed` 也能修改。

## Lens 引导与离线玻璃库

只有设计需求时，你随时可以要求从零开始设计。默认情况下，智能体及其助手也可以主动推荐或查询 Lens 镜头库，
已有用户同样默认开启。要关闭主动推荐、检索和使用 Lens 数据，请在终端中用本安装目录 `bin/` 下的工具运行
`os-optics-kit mode lens off`。运行 `os-optics-kit mode lens on` 可恢复默认行为。两条命令都会将选择保存到
`data/oso/settings.json`。如需仅在本次启动时覆盖设置，在启动程序的 shell 中设置
`OS_OPTICS_LENS_GUIDANCE=off` 或 `on`。在同一环境中运行 `os-optics-kit mode` 查看 `lens_guidance`。

关闭后仍可明确要求查询一次 Lens，或提供自己的 Project 或处方，原设置保持不变。
此偏好不影响设计模式、交互、团队协作、命令行工具和沙箱权限。

要在各工作区共用原生玻璃库，将原生材料记录以 JSON 数组形式保存到设置文件旁的 `data/oso/materials.json` 即可。
运行 `os-optics-kit skills show materials` 查看文件格式，用 `os-optics-kit materials` 检查是否识别。
无论是否开启 Lens 引导，即使没有 Lens 索引和产品目录，也可以离线使用。

## 长任务：设计团队

对于长期或困难的设计任务，工作台可以像一个小型设计团队那样工作：常驻的主智能体（lead）掌握你的目标和战略，临时参谋（staff）
给出独立判断，战术指挥官（commander）各自执行一条路线，智能秘书（secretary）整理记录。团队记录保存在 `.os-optics/team/`：你的原始
需求（逐字保存）、与你的需求分开保存的团队评价标准和假设、与观点分开保存的事实、尝试过和停止的路线，以及独立评审。停止一条
路线只表示决定不再投入，并不证明它不可行。

- 在自主设计模式（见上文）下，新会话使用主智能体预设 `os-optics-lead`，并打开 **开启智能体团队协作** 开关：主智能体和它的
  子智能体共用一个任务板。任务板的说明会加入每次请求，因此会多消耗一些 token；如不需要，可在该会话的模型菜单中关闭。在用户
  主导模式下，需要团队时可在工作台的预设菜单中选择主智能体预设，也可以在那里开启团队协作。主智能体的子智能体以
  `os-optics-staff`（参谋：可以读取和运行命令，没有文件编辑工具，也不能再启动子智能体）、`os-optics-commander`（战术指挥官）
  或 `os-optics-secretary`（智能秘书）启动；未指定预设的子智能体沿用主智能体的预设。预设用于引导团队分工，不是安全边界。
  其他预设不受影响。桌面应用以应用的语言显示团队预设的名称和说明（中文为 OS Optics 主智能体、参谋、战术指挥官、智能秘书）；
  便携版的网页工作台显示英文名称。
- 团队规模只在一处设置：**设置 -> 子智能体** 中的 **最大递归深度**（OS Optics 默认 3：子智能体、它们的子智能体以及再下一层；
  设为 0 则所有预设都不能启动子智能体）和 **子智能体并行数量上限**（整个团队同时最多 8 个子智能体）。**设置 -> Agent 循环 ->
  并行工具调用数**（OS Optics 默认 16）是同一步内最多同时运行的可并行调用数，例如读取文件、网页查询和启动子智能体；终端命令和
  计算仍逐个运行。这些数值是可调整的默认值，不是规则：可在那里修改，重置即恢复 OS Optics 的默认值。
- 这些都不是必需的：简短的任务不需要团队，是否值得评审或启动子智能体由主智能体决定。在自主设计模式下，当工作首次显示出长期或
  困难的迹象（出现第二条设计路线、团队自定的评价标准、优化后仍未达到的指标、制造相关的工作）时，工作台会提醒主智能体一次，请它
  当即决定如何组织：委派、安排独立评审，或继续独立完成并记录理由。以你的指示为准。
- 独立的光学评审和使命审查由新启动的参谋完成，绝不由主智能体自己完成：评审者先根据你的需求和客观事实作出判断，之后才查阅团队
  的历史。结果与物理结果分开报告：`deliverable/outcome.json` 中的 `review` 部分给出评审状态（`REVIEWED`、`PARTIAL`、
  `UNREVIEWED`、`NOT_REQUIRED` 或 `WAIVED`）和未评审的范围。只有当团队记录表明评审由本对话中新启动、且在记录中没有做过其他
  工作的参谋完成时，评审才算数，而且只覆盖它所评审的目标：设计改动或你的需求变更之后，先前的评审不再覆盖这些工作。
  简报、输入或评审结论在记录之后被改动或缺失的评审一律不算数（Kit 将其报告为 `input_state: invalid`）。
  多个对话可以共用一个工作区：评审只对启动它的对话算数（重启后仍是同一对话），交付结果会把其他对话的评审，以及记录中
  看不出所属对话的评审，列为不计入。缺少评审不会改变 `DELIVERED`、`INFEASIBLE` 或 `BLOCKED`，智能体也绝不会把未评审的
  工作说成已评审。
- 记录和简报由 `os-optics-kit team` 生成，因此打开同一工作区的其他智能体工具也能继续团队的工作。

团队学到的东西归你所有。`os-optics-kit team skill new NAME --scope task|project|user` 把记录下来的经验变成私有技能，并附上
适用条件、证据和反例：`task` 级保存在 `.os-optics/team/skills/`，`project` 级保存在 `.os-optics/skills/`，`user` 级保存在
`data/dsh/skills/`，所有项目都能看到，`--import-data` 会把它带到新版本。私有技能永远不会被公开发布。

## 多个工作区

`--workspace DIR` 让 OS Optics 使用另一个文件夹。启动器会直接使用该文件夹，所以每个新工作区都应从初始工作区复制而来：

```sh
cp -R OSO-<version>-linux-x64/workspace ~/designs/collimator   # Windows：robocopy workspace D:\designs\collimator /E
./OSO-<version>-linux-x64/launch.sh --workspace ~/designs/collimator
```

浏览器会打开该工作区最近的对话；还没有对话时会新建一个。不带 `--workspace` 启动时，浏览器回到上次显示的对话。一个 OS Optics
文件夹同时只运行一个实例；如果 OS Optics 已在运行，同样的命令会在正在运行的工作台中打开该工作区，其他标签页中的对话保持不变。

## 在终端中打开交付的设计

`bin/` 中的工具不需要工作台和模型也能使用，例如：

```sh
bin/os-optics-kit summary data/workspace/results/runs/<name>          # Windows：bin\os-optics-kit.exe ...
bin/os-optics-kit view data/workspace/deliverable/project.json --evaluate
```

`view --evaluate` 会在浏览器中打开一个本地只读查看器，并把工程计算一次到临时文件夹，不会修改工程文件。按 Ctrl+C 停止查看器。

在 Windows 上请直接用工具名或 `.exe` 调用：参数会原样传给工具。旁边的 `.cmd` 文件功能相同，但命令提示符会再次解析它们的参数，
改变换行和 `& | < > ^ %`。只有为其他 Python 设置了 `PYTHONHOME`（它会使 `.exe` 无法启动）时才需要使用 `.cmd`。
