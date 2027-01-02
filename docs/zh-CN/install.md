# 安装 OS Optics（独立发行版）

[OS Optics Agent](../../README.md) · [English](../install.md) · 简体中文

第一次使用？请先阅读[快速入门](quick-start.md) · [Quick Start (English)](../en/quick-start.md)。

OS Optics 按平台各发布一个文件夹 `OSO-<version>-<target>`，所需的一切都在其中：私有的 Node.js 和 Python、内置的运行时、
光学引擎、设计工具和 3D 查看器（Viewer）、初始光学设计（prescription）、optical-design 技能以及预先同步的光学元件目录。
无需安装系统组件或另行下载运行时，可与其他 Python、Node.js 或 DeepSeek Harness 安装共存。
压缩包从[最新发布版本](https://github.com/JunLin615/os-optics-agent/releases/latest)下载。发布页面底部的 **Assets** 部分列出了各个文件，点击文件名即可下载。

<!-- oso-release:platforms begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
| 压缩包 | 平台 | 最低要求 |
| --- | --- | --- |
| `OSO-<version>-win-x64.zip` | Windows x64 | Windows 10 或更新版本 |
| `OSO-<version>-linux-x64.tar.gz` | Linux x86_64 | glibc 2.28（RHEL/Rocky/Alma 8、Debian 10、Ubuntu 20.04）或更新版本 |
| `OSO-<version>-darwin-arm64.tar.gz` | macOS，Apple 芯片 | macOS 13.5 或更新版本 |
| `OSO-<version>-darwin-x64.tar.gz` | macOS，Intel | macOS 13.5 或更新版本 |
| `OSO-<version>-win-x64-setup.exe` | Windows x64，桌面应用 | Windows 10 或更新版本 |

暂不提供：Linux aarch64（麒麟、统信 UOS）。
<!-- oso-release:platforms end -->

每个压缩包旁边都有一个 `.sha256` 文件；解压前请先校验
（`sha256sum -c`、`shasum -a 256 -c`，或 PowerShell 中的 `Get-FileHash`）。

<a id="requirements-on-every-platform"></a>
## 所有平台的要求

- **IPv4 回环地址。** 工作台和 3D 查看器只监听 `127.0.0.1`。无法使用 `127.0.0.1` 的机器（只有 IPv6 回环，或防火墙阻止
  回环连接）无法运行 v1 工作台：启动器会停止，并给出 `IPV4_LOOPBACK_UNAVAILABLE` 或指明问题的 `EMBED_*` 错误。
- **私有文件夹。** 解压到属于你自己的文件夹，例如你的主文件夹或 `C:\OSO`。在 Windows 上，这台电脑的其他账户
  可以读取 `C:\OSO` 这样的新文件夹，包括其中 `data` 文件夹里的 API 密钥；多人共用的电脑请使用你的用户配置文件夹中的文件夹。
  这样的数据文件夹第一次启动时，以及每次运行 `--check` 时，都会警告其他账户可以读取保存的密钥，指出文件夹和账户，并说明
  怎么做（见下文 `OSO_DATA_DIR`）；OS Optics 仍会启动，也不会更改任何权限。
  在 Linux 和 macOS 上，3D 查看器把它的私有端点
  保存在工作区中；如果某个上级文件夹属于其他用户，或在没有粘滞位（sticky bit）的情况下可被其他用户写入，查看器会拒绝启动
  （`EMBED_ENDPOINT_UNPROTECTED`）。这时 OS Optics 会在不带嵌入式 3D 查看器的情况下启动：启动器输出一条指明该文件夹的警告，
  在 `data/oso/run/launcher.json` 中记录 `"viewer": {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "reason": ..., "folder": ...}`，
  工作台也会显示该工作区没有运行查看器。把 OS Optics 文件夹（以及工作区）移到只属于你的文件夹中再重新启动，即可打开查看器。
  其他查看器错误仍会使启动停止，但不会停止已在运行的 OS Optics：它会继续运行，并自动重试启动查看器。
- **一个模型。** 在工作台的 **设置 -> 模型**（Settings -> Models）中添加服务商、API 密钥或局域网模型端点。

<a id="windows"></a>
## Windows

1. 把 `.zip` 解压到较短的文件夹，例如 `C:\OSO\`（在“全部解压缩”对话框中，把建议的 `...\Downloads\OSO-<version>-win-x64`
   换成它）。Windows 自带的工具对整条路径的长度限制为 260 个字符，而每个版本都会测量其文件的最大深度（`build-info.json`
   中的 `max_relative_path`）。文件夹过长时会以 `WINDOWS_PATH_TOO_LONG` 拒绝启动，并给出你的文件夹长度和该版本的
   上限。开启长路径支持（`LongPathsEnabled`）对“全部解压缩”无效；若已开启而解压漏掉了文件，启动会以
   `WINDOWS_EXTRACT_INCOMPLETE` 停止。7-Zip 可以解压到较长的文件夹。
2. 双击 `launch.cmd`。控制台窗口显示进度；工作台会在浏览器中打开。
3. SmartScreen 可能会对来自互联网的 `launch.cmd` 发出警告：选择 **更多信息 -> 仍要运行**；或者在解压之前先解除压缩包的
   锁定（右键单击 `.zip` -> **属性** -> **解除锁定**）。

<a id="linux"></a>
## Linux

```sh
tar -xzf OSO-<version>-linux-x64.tar.gz
./OSO-<version>-linux-x64/launch.sh
```

`launch.sh` 会先检查 glibc 版本，低于上表中的最低要求时停止（不支持 CentOS 7 一类的系统）。无图形界面的服务器：加上 `--no-browser`，
然后通过 SSH 隧道打开输出的地址（`ssh -L <port>:127.0.0.1:<port> host`）；完整的登录链接在 `data/oso/run/launcher.json` 中。

<a id="macos-and-gatekeeper"></a>
## macOS 与 Gatekeeper

```sh
tar -xzf OSO-<version>-darwin-arm64.tar.gz     # 或在“访达”中打开压缩包
open OSO-<version>-darwin-arm64/launch.command
```

本发行版没有经过公证（notarization）。Gatekeeper 会把下载的压缩包视为已隔离（quarantine）：

- 在“终端”中用 `tar` 解压不会给文件加上隔离标记；从“访达”打开 `launch.command` 时仍可能要求确认。如果 macOS 提示
  “无法打开，因为无法验证开发者”，请按住 Control 点按（或右键点按）`launch.command`，选择 **打开**，然后再次选择 **打开**。
  在 macOS 15 及更新版本上，请在 **系统设置 -> 隐私与安全性 -> 仍要打开** 中允许它。
- `launch.command` 首次启动时会移除其所在文件夹的隔离属性（`xattr -dr com.apple.quarantine`），这样内置运行时的二进制文件
  就不会被逐个拦截。构建过程中修改过的每个二进制文件都做了临时（ad-hoc）签名；其余文件保留原供应商的签名。

<a id="proxies-and-lan-models"></a>
## 代理与局域网模型

OS Optics 对互联网目标沿用你的代理设置，从不修改调用它的 shell 或系统设置。对于它自己的进程，它会在你已有的
`NO_PROXY`/`no_proxy` 条目之后添加：

- `127.0.0.1` 和 `localhost`（3D 查看器和工作台绝不能经过代理），以及
- 局域网模型主机：在 **设置 -> 模型** 中保存的自定义端点里的私有地址和非公开名称（`gpu-node`、`*.local`、`*.lan`、
  `*.internal`），`data/oso/lan-model-hosts.txt` 中每行一个的主机，以及 `OSO_LAN_MODEL_HOSTS=host1,host2`
  （仅限便携包）。

公开域名从不会被自动添加，因为代理可能是访问它的唯一途径：如果它必须绕过代理，请把它写进 `lan-model-hosts.txt`。
修改该列表后请重新启动 OS Optics。

浏览器工作台和 3D 查看器都使用 `127.0.0.1`。请保留浏览器默认的回环地址代理绕过设置。
远程模型、目录服务以及你使用的网页工具和软件包仍可通过代理访问网络。

只有便携包读取 `OSO_LAN_MODEL_HOSTS` 和 `OSO_LAN_ONLY`；桌面应用启动时不继承任何 `OSO_*` 变量。在桌面应用中，请把主机写入
`oso/lan-model-hosts.txt`，并创建空文件 `oso/lan-only` 开启仅局域网模式，两者都位于桌面应用的数据文件夹：
`%LOCALAPPDATA%\OS Optics`（Windows）、`~/Library/Application Support/OS Optics`（macOS）或
`$XDG_DATA_HOME/os-optics`（Linux；默认 `~/.local/share/os-optics`）。

## 目录访问与离线模式

**新安装或升级后**，即使用的是本地模型，默认也会在使用目录时检查 OpenSci 官网的光学和机械目录，
通常每小时检查一次。引擎可按需获取缺失的目录版本、检查三维模型索引并下载获授权的三维模型。
目录请求会携带目录版本或文件摘要，服务端可看到 IP 地址等常规连接信息。请求中不包含项目文件或聊天记录。
模型服务商的请求另行处理。

- **设置 → 网络 → 离线模式** 会停止自动检查目录和下载三维模型，关闭网页搜索、抓取和默认的 DeepSeek 云端线路。
  请使用本机或局域网模型。更改设置后，完全退出并重新启动 OS Optics。
- 如需从第一次启动起就离线，请事先在数据文件夹中创建空文件 `oso/offline`（默认便携包为 `data/oso/offline`）。
  离线开关控制该文件。如果已有 `oso/lan-only`、启动时指定了 `--lan-only`，或便携包设置了 `OSO_LAN_ONLY=1`，
  则强制执行上述限制，设置中的开关锁定。
- 如果只想关闭目录及三维模型的自动访问，设置 `OPENSCI_CATALOG_CHECK_INTERVAL=0`。正值表示检查间隔的秒数，
  最多填九位半角数字。未设置或留空时使用 3600，格式无效时停止自动访问。离线模式优先于正值。
- `OPENSCI_CATALOG_URL` 可指向内网镜像。主动执行 `os-optics catalog sync` 或 `os-optics view … --fetch-display`
  等命令仍会请求配置的服务。终端、自定义端点和插件也能自行联网。严格隔离请使用系统或网关的网络访问控制。

离线时可以继续使用内置目录和校验通过的缓存。升级时请保留数据文件夹，包括 `opensci/catalog/`。
已经下载并允许本地留存的模型在服务端下架后仍可使用，之前没有下载的模型无法凭旧索引再获取。

<a id="folders"></a>
## 文件夹

| 路径 | 内容 |
| --- | --- |
| `launch.cmd`、`launch.sh`、`launch.command` | 对应平台的启动器 |
| `runtime/` | 私有的 Node.js 和 Python |
| `app/` | 运行时（`node_modules`）、它的 OS Optics 组合配置、启动器和官方技能（`app/skills`） |
| `bin/` | 使用内置 Python 的 `os-optics`、`os-optics-kit`、`os-optics-lens`（供终端使用） |
| `plugins/` | OS Optics 工作台插件 |
| `wheels/` | 本版本的 Python 包，用于离线修复 |
| `workspace/` | 初始工作区；首次启动时会复制到 `data/workspace` |
| `data/` | 所有会变化的内容：设置、密钥、会话、你的技能、元件目录、日志（`data/oso/logs`） |
| `SHA256SUMS`、`versions.lock.json`、`build-info.json` | 校验和以及每个组件的确切版本 |
| `LICENSE`、`THIRD_PARTY_NOTICES.md` | OS Optics 的许可证（MIT）及所含第三方软件的许可证 |

设置 `OSO_DATA_DIR` 可以把 `data/` 放到别处。`launch.sh --check`（或 `launch.cmd --check`）会对照 `SHA256SUMS` 校验每个
随附文件，包括 `data/dsh/profiles/*/node_modules` 下已安装的工作台插件代码。

保存的 API 密钥和服务商登录信息位于 `data/dsh/.credentials.yaml`。在 Windows 上，便携文件夹或 `OSO_DATA_DIR` 文件夹沿用
其所在文件夹的权限，因此在共享驱动器上或 `C:\OSO` 这样的新文件夹中，这台电脑的其他账户可以读取它们；桌面应用默认的
`%LOCALAPPDATA%\OS Optics` 是私有的。当其他账户可以读取密钥时，数据文件夹第一次启动时会打印一条警告，指出文件夹和
账户；`--check` 每次都会在 stderr 上打印这条警告，并在其 JSON 中记为 `"shared_data"`（密钥私有时为 `null`），状态仍为
`OK`。在 Linux 和 macOS 上，这指的是：所有人都可以读取该文件并能进入其上的每一层文件夹；或者其所属组可以读取它、该组中
还有另一个账户（列在组中，或以该组为主组），并且其上的每一层文件夹都允许该组（或所有人）进入。只有你自己能进入的主文件夹
会让该文件保持私密。文件夹或可读取的账户发生变化时会再次警告。OS Optics 从不自行
更改权限，以便有意由两个账户共用的文件夹，或在第二台电脑上使用的驱动器继续可用。要让密钥保持私密，请把数据文件夹放在你
自己的用户配置文件夹中，或在该文件夹“属性”的“安全”选项卡中去掉其他账户的读取权限（Linux 和 macOS：
`chmod 600 data/dsh/.credentials.yaml`）。

每个 OS Optics 进程都保留你自己的主文件夹（`HOME`，Windows 上为 `USERPROFILE`），因此“选择工作区”、`~` 和智能体终端都能
访问你的文件。OS Optics 自身的状态逐项指定在 `data/` 中：`DSH_HOME=data/dsh`、`DSH_AGENTS_HOME=data/agents`、
`DSH_BUNDLED_SKILL_DIR=app/skills`（官方技能，在项目技能和你自己的技能之后查找）、`TMPDIR`（以及 `TEMP`/`TMP`）`=data/tmp`、
`XDG_DATA_HOME`/`XDG_CACHE_HOME`/`XDG_CONFIG_HOME`/`XDG_STATE_HOME=data/xdg/...`、npm 的用户配置
（`data/xdg/config/npmrc`）、`CLAUDE_CONFIG_DIR`/`CODEX_HOME`/`KIMI_CODE_HOME=data/oso/foreign/...`（为空，工作台的“导入 MCP 服务器”因此
不会读取 Claude Code、Codex 或 Kimi Code 的设置；你主动导入时，它仍可读取主文件夹下 Antigravity 和 ZCode 的设置），以及 Windows 上的 `APPDATA=data/appdata`、`LOCALAPPDATA=data/localappdata`。因此
运行时的插件管理器（pnpm）从不写入独立安装的 DeepSeek Harness 的文件夹，也从不读取 `~/.dsh`/`~/.agents`。有两项与
OS Optics 之外的程序共用：OpenSci 登录令牌（`~/.opensci/token`），以及 macOS 上办公文档预览的字体缓存。Python
的编译代码随软件包一起提供（`__pycache__`）。1.0 及更早版本以 `data/home` 作为主文件夹。

另一份 DSH 安装也可能通过环境变量进行配置。因此启动器会丢弃所有继承来的 `DSH_*`、`npm_config_*` / `NPM_CONFIG_*` 和
`PNPM_*` 变量（不区分大小写），只设置它自己的 `DSH_HOME`、`DSH_AGENTS_HOME`、`DSH_BUNDLED_SKILL_DIR` 和遥测相关的值。其他变量（例如调用方的代理
设置）会保留。

3D 查看器把它的端点描述文件发布在 `<workspace>/.os-optics/run/viewer.json`，这是工作台读取它的唯一位置。当工作区还没有
设计树存储（`<workspace>/.os-optics/VERSION`）时，启动器会用 Kit 自己的 API 创建一个，并在 Kit 支持时以
`--tree <workspace>` 启动查看器。不支持 `--tree` 的 Kit 会把描述文件发布在最近的、含有存储的文件夹中，因此已交付的
`deliverable/project.json` 仍会显示；启动器在每次启动时都会检查描述文件的位置。启动器传入工作台的确切来源
（`--parent-origin http://127.0.0.1:<port>`，绝不使用 `:*` 通配符），并拒绝这样的查看器：其描述文件允许其他任何来源、
提供的设计树不是该工作区的（`tree_root`，使用 `--tree` 时），或者没有通过 Kit 的经身份验证的（HMAC）健康检查。随后工作台
会在显示查看器页面或向它发送消息之前，用 bridge v1 质询（`/api/embed/proof`）亲自验证该页面；冒烟测试的 `viewer-embed`
检查会在一次正在运行的启动上验证这条路径。

关闭运行 `launch.sh` 或 `launch.command` 的“终端”窗口（SIGHUP）、`kill`（SIGTERM）以及 Ctrl+C 都会停止 3D 查看器和
工作台，它们各自运行在自己的会话中。在 Windows 上，Ctrl+C、Ctrl+Break 和关闭控制台窗口的效果相同。如果启动器
本身被强行终止，Windows 会让这两者随之结束；在 Linux 和 macOS 上，同一数据文件夹的下一次启动会先停止它们。
headless 任务也会随启动器以同样方式结束。若要在服务器上关闭终端后让 OS Optics 继续运行，请用 `nohup` 启动。

这些路径有意与 harness 契约的 `paths` 部分不同（`app/composition/launcher-environment.json`，
`DSH_HOME=home/.os-optics/runtime`）：那一部分描述的是由安装程序选择每用户数据目录的方式，而本便携式发行版遵循
os-optics-agent#1 的文件夹布局（`data/dsh`、`data/agents`），构建时会把工作台插件预先安装到其中（官方技能随 `app/skills` 提供，os-optics-agent#15）。启动器应用契约中的
`set`、`unset` 和叠加顺序，但不应用其 `paths`；两种布局都把运行时状态放在用户自己的主文件夹之外。

<a id="upgrading"></a>
## 升级

把新版本解压到旧版本旁边，然后运行一次 `launch.sh --import-data <旧版 OS Optics 文件夹>`（或 `launch.cmd`、
`launch.command`）：它把你的密钥、设置、会话、技能、全局指令、镜头资产（`oso/lens/`）、局域网主机列表和工作区复制到新的数据文件夹，从不复制产品自己的
运行时文件；内容不同的文件保持不变（旧副本放在 `data/oso/i/<n>/c/`；设计树作为一个整体导入），并且可以安全地重复运行。共享的
`OSO_DATA_DIR` 不需要导入：新版本启动时会替换其中由产品管理的文件（`dsh/profiles/web/package.json`、`pnpm-lock.yaml`、
`node_modules`），并把旧文件移到 `oso/backup/<n>/`。新版本运行正常后再删除旧文件夹和 `oso/backup/`。详细说明和手动复制清单见
[升级与卸载](upgrade-uninstall.md)。

<a id="start-options"></a>
## 启动选项

```
launch.sh [--workspace DIR] [--no-browser] [--lan-only]
launch.sh --check | --print-env | --exit-after-ready
launch.sh --print-paths [--workspace DIR]
launch.sh [--data-dir DIR] [--workspace DIR] [--lan-only] --headless [--json] [--session-id ID] TASK
launch.sh --import-data OLD_FOLDER [--import-conversations-from FOLDER]
```

在便携版根目录用 `./launch.sh --headless "任务"` 或 `.\launch.cmd --headless "任务"` 直接提交一次任务。
自主模式默认支持完整 [FAREMA 和消融实验](farema.md)。传入 `-` 可读标准输入。
OS Optics 使用内置运行时和单独的 [命令行模型配置](models.md)。

`--print-paths` 以 JSON 输出你的各类文件（设置、密钥、记忆、技能、工具、工作流、镜头资产、会话、项目、日志）保存在哪里、归属于谁、
升级时如何处理；加上 `--workspace` 时还会列出该项目的文件夹以及每个技能名称在其中实际加载的技能。该命令不做任何修改（见
[你的文件保存在哪里](workspace.md#你的文件保存在哪里)）。

`--lan-only`（或文件 `data/oso/lan-only`）会强制开启[离线模式](#目录访问与离线模式)。`--exit-after-ready` 启动 3D 查看器和工作台，验证
两者后退出；发布用的冒烟测试会使用它。

启动器的提示信息跟随系统语言，为英文或简体中文；可用 `OSO_LANG=en` 或 `OSO_LANG=zh-CN` 指定（便携包）。在桌面应用中，提示信息
改为跟随应用的语言：应用启动启动器时不继承任何 `OSO_*` 变量，并把在其“设置”中选择的语言作为 `OSO_LANG` 传给启动器，因此启动
错误以及导入和撤销导入的结果从更改后的下一次启动起使用该语言；在登录环境中设置的 `OSO_LANG` 不会改变它们。机器可读的输出（`--check`、
`--print-env`、`--print-paths`、`OSO_READY`、`data/oso/run/launcher.json`）和退出码在两种语言下相同。出错后，普通双击启动的 `launch.cmd`
（不带参数）会等待按键，让窗口保持可读；带任何参数的启动（`--headless`、`--check`、`--exit-after-ready`……）从不等待，
以免阻塞脚本，设置 `OSO_NO_PAUSE=1` 也会关闭等待。各错误代码的含义见：[故障排除](troubleshooting.md)。

<a id="building-the-distribution"></a>
## 构建发行版

运行时使用 `npm ci --ignore-scripts` 安装；之后构建过程只对 `packaging/app/package.json` 在 `allowScripts` 中允许的包
（`name@version: true`）运行 `npm rebuild`。对于带有安装脚本却没有 `allowScripts` 条目（true 或 false）的锁定文件，
`check-lock` 会拒绝。

参见 `tools/oso_bundle.py`（每项输入都固定在 `versions.lock.json` 中；任何不一致都会使构建拒绝执行）和 `tools/oso_smoke.py`；
`.github/workflows/distribution.yml` 在各目标平台上原生构建并对其进行冒烟测试。

<!-- oso-release:gui-hosts begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
`gui` 作业对以下平台的发行包运行 `tools/oso_gui_check.py`：Windows x64；Linux x86_64；macOS，Apple 芯片（即 `.github/distribution-hosts.json` 中有 `gui` 主机的已选平台）。
<!-- oso-release:gui-hosts end -->

该检查在全新的工作区上用脚本化的
模拟模型启动打包好的应用，在 Chromium 中操作工作台和内嵌的 3D 查看器，并上传截图和测试记录（`gui-check.json`、
`gui-check.md`）。其中包括：未配置模型的首次运行（“开始”视图自动打开，并在中英文下随浅色/深色切换）；工作台界面中没有 DeepSeek Harness 品牌，
“设置 -> 通用设置”中没有 DeepSeek 会话日志上传和聊天导入（禁用的文字和鱼形标志从发行包内的运行时读取，重新固定版本后会重新读取）；
以及由智能体自己的 shell 工具启动的实时运行，已打开的查看器无需重启即须显示它（检查本身不设置实时通道）。
同一作业还会用 `tools/oso_proxy_check.py` 在离线模式下启动本机模拟模型和工作台，检查产品没有向外网发送请求，且回环请求绕过代理。
如只想对之前某次运行构建的发行包重新运行这项检查（仅修改了检查本身时），请以
`gui_bundles_from_run=<run id>` 触发该工作流；重新固定版本后，普通的触发会重新构建发行包并对其运行这项检查。

`coexistence` 作业对 Linux x86_64、Windows x64 和 macOS Apple 芯片的发行包运行 `tools/oso_coexist.py`（即
`.github/distribution-hosts.json` 中有 `coexist` 主机的平台）。它用 npm 把锁定的 `@deepseek-ai/dsh` 安装到单独的文件夹，
为其准备自己的 `~/.dsh` 和 `~/.agents`（模型设置、虚构的密钥、私有 Skill、全局指令），并让它在自己的端口上持续运行。
在它旁边，以同一用户安装、启动、重启 OS Optics，运行一个无界面任务，用 `--import-data` 导入到第二个文件夹，然后删除。
若独立安装的任何文件发生变化（它空闲时自身的改动单独列出）、任一运行时把对方的密钥或 Skill 发给模型，
或 OS Optics 的日志、输出或报告中出现对方的密钥，检查即失败。随后同一作业运行 `tools/oso_upgrade.py`：下载同一平台
最近一次已发布版本（`versions.lock.json` 的 `product.published`）的便携压缩包，按该版本的 `SHA256SUMS` 校验，为其准备
用户数据（带脚本的 Skill、全局指令、模型设置、虚构的密钥、一个会话和用随包 Kit 创建的设计树），再用 `--import-data`
导入：一次从默认数据目录，一次从 `OSO_DATA_DIR` 导入到名称含空格和中文的新目录（其中包括一处冲突和一次中途停止后
重新执行的导入）。重启后，新版运行时必须加载并调用用户的 Skill 和新版官方 Skill、继续原有会话，其 Kit 必须列出设计树；
重复导入不得改动任何文件。最后运行需要真实便携文件夹的 Skill 作用域测试（`tests/test_launcher_user_space.py`，
`OSO_TEST_BUNDLE`）。记录为工作流产物 `coexist-<target>`。
如只想重新运行这项检查，请以 `coexistence_bundles_from_run=<run id>` 触发。开发构建的触发可用 `targets`
只构建部分平台（例如 `linux-x64,win-x64`）；标签和 release_grade 运行始终构建全部平台。

```sh
python tools/oso_bundle.py check-lock [--strict]
python tools/oso_bundle.py sources --out sources --engine-repo <os-optics 克隆> --kit-repo <os-optics-kit 克隆>
python tools/oso_bundle.py lock-refresh --wheels --engine-wheel sources/<引擎 wheel> --kit-wheel sources/<Kit wheel> --write
python tools/oso_bundle.py build --target linux-x64 [--dev] --sources sources [--catalog-file FILE | --no-catalog]
python tools/oso_smoke.py --archive dist/OSO-<version>-linux-x64.tar.gz
```

### 一起检查各仓库当前的 main

```sh
python tools/oso_mains.py --work <新文件夹>
```

这项开发检查用引擎、Kit、Lens 和 Harness 当前的 `main` 构建发行包，对它运行冒烟测试，并在其中的包上运行本仓库的测试。
它在本仓库的副本（包括本地改动）中工作，从不修改 `versions.lock.json`，因此其结果不是发布的输入。

- 提交取自各仓库实时的 `main`。`--engine-commit`、`--kit-commit`、`--lens-commit` 和 `--harness-commit` 可改测其他
  提交；`--engine-repo` 等选项只指定用于复制提交的本地克隆。`--sources` 使用 `tools/oso_sources.py select` 或先前报告中选定的
  四个提交。
- 文件夹中的 `mains-report.json` 记录各提交、每个步骤及其结果，以及发行包的 Python 从何处导入每个包。这些包的每个文件都会
  与由提交构建的 wheel 比较，源文件还会与提交本身比较，因为仅凭版本号无法区分 `main` 与上一个发布版本。
- 这项检查只覆盖运行它的平台，包括该平台的 Python wheel；`--all-platforms` 解析所有平台的 wheel，可发现其他平台上未满足的
  依赖。发布构建会拒绝只按一个平台解析的 wheel 表。
  在 Windows 上，需要真实 Kit、Harness 插件或发行包的测试会被跳过。
  这项检查不打包归档文件。
- 引擎版本超出 `engine_range` 或 Kit 自身声明的范围不算失败：副本会随之调整范围，报告在 `release_ranges` 下列出发布时需要
  改动的范围。
- 如果失败原因是需要其他版本的运行时、Node.js、Python 或第三方依赖，请先在本仓库中修改。

### 从 git 构建的引擎和 Kit

`versions.lock.json` 中 `builds` 下的包（`os-optics`、`os-optics-kit`、`os-optics-lens`）不使用 PyPI 上发布的 wheel，而是安装由固定提交构建的
wheel：其版本为发布版本加上本地部分 `+git.<commit>`（例如 `0.17.0+git.9509256`），其 SHA-256 固定在
`builds.<name>.sha256` 中。从 git 构建的包都不在 `packaging/constraints.txt` 中固定（从 git 构建 Lens 时，请删除其中的
`os-optics-lens` 行）；wheel 自身的依赖必须解析到固定的版本。

- **生成这些 wheel 的受支持方式**是 `sources` 命令：在 `.github/workflows/distribution.yml` 的 Linux `sources` 作业中运行，
  或在本地用 `--engine-repo`、`--kit-repo` 和 `--lens-repo`（包含固定提交的克隆）运行。它用 `git archive` 导出该提交，并覆盖
  `core.autocrlf`、`core.eol` 和属性设置；按字节写入版本文件中的本地版本；并在不隔离构建环境的情况下，用
  `packaging/build-constraints.txt` 中固定的构建后端构建。同一提交在任何机器上都得到同一个 wheel。
- **用其他方式构建的 wheel**（例如在 Windows 检出中用 `pip wheel` 构建，Git 可能把行尾改为 CRLF）字节不同，因而
  SHA-256 也不同：构建、`lock-refresh` 和冒烟测试都会拒绝它。请使用 `sources` 生成的 wheel，或重新运行 `sources`；
  不要把哈希重新固定到在其之外构建的 wheel。
- **检查：**构建会拒绝 SHA-256、名称或版本与锁定文件不符的 wheel；发行包以 `--require-hashes` 安装每个 Python 包；
  冒烟测试把已安装的引擎、Kit 和 Lens 版本以及 `bin/os-optics`、`bin/os-optics-kit` 的 `--version` 与锁定文件逐字比较，
  并把已安装的引擎查看器资源与随附的引擎 wheel 比较（`engine-assets`）。`build-info.json` 记录资源摘要。
- **从发布的 wheel 改为首个 git 构建：**没有 `builds.<name>` 的锁定文件不含构建后端的哈希。请先加入该条目，然后在 `sources` 之前运行
  `python tools/oso_bundle.py lock-refresh --wheels --only-backend --write`。
- **改回发布的 wheel：**删除 `builds.<name>`（做法见 `builds.note`），然后运行
  `python tools/oso_bundle.py lock-refresh --wheels [--engine-wheel W] [--kit-wheel W] [--lens-wheel W] --write`（每个
  仍从 git 构建的包给出一个 wheel；对于 Lens，还要恢复它在 `packaging/constraints.txt` 中的行并运行
  `lock-refresh --repo-files --write`）、`python tools/oso_bundle.py notices --write` 和 `python tools/oso_bundle.py docs --write`：
  `wheels.<name>` 的 PyPI 哈希行恢复，check-lock 通过，构建按固定哈希安装发布的 wheel。生成的限制说明依据锁定文件安装的
  引擎：git 构建声明了 `builds.os-optics.viewer_theme` 时依据该项，否则依据发布版本 `wheels.os-optics`。os-optics 0.18.0
  及以后的版本为经典页面的 3D 场景设置主题（`tools/oso_bundle.py` 中的 `ENGINE_VIEWER_THEME_SINCE`）；0.17.0 及更早的版本下，
  限制说明写明该场景保持其自身背景。
- **与发布的引擎有何不同**见 `builds.os-optics.note`。对固定的构建在全部 Kit 案例上实测：结果和指标相同（两者下
  `os-optics-kit cases verify --all` 均一致）；运行记录的差别在于引擎版本和构建标识，以及调制器元件上 git 构建给出的
  模型保真度。换一个提交需要重新比较。
- **CI：**ci 工作流测试同一提交的发行包所随附的包。设置了 `builds.<name>` 时，其 `sources` 作业与分发工作流完全相同地
  构建固定的 wheel（`tools/oso_bundle.py sources`），测试作业用 `packaging/constraints.txt` 安装它们，然后运行
  `oso_bundle.check_tested_packages`：除非被测的引擎和 Kit 正是发行包随附的（git 构建的本地版本和锁定文件中的 wheel），
  它会在任何测试运行之前使作业失败。没有 git 构建时，`sources` 作业被跳过，测试作业安装发布的 wheel。锁定文件有 git 构建
  而 `sources` 作业失败或被跳过时，测试作业会失败，绝不会在其他包上通过。
- **固定的提交必须已推送：**每次构建都从锁定文件指定的仓库获取 `builds.<name>.commit`（以及 `harness.commit`）。只存在于
  本地克隆中的提交无法从那里获取，因此在它被推送、或锁定文件重新固定到已推送的提交之前，CI 的 `sources` 作业和测试作业
  都会失败（消息会说明该提交必须推送）。本地构建可以使用包含该提交的克隆（`--engine-repo`、`--kit-repo`、
  `--lens-repo`、`--harness-repo`）。其他获取失败（网络、代理、访问权限）会附上 git 自身的消息报告，并不表示固定的提交有误。

### 版本、技能历史与桌面候选版

- `product.version` 是正在构建的候选版本；`product.published` 是最近一次已发布的版本（其标签、文件、校验和与最低系统要求）。
  README 的下载表由 `product.published` 生成，因此候选版本不会链接到尚不存在的文件；check-lock 要求候选版本高于已发布版本。
  某个版本发布后，把 `product.published` 设为该版本并运行 `docs --write`。
- `skill.released_history_sha256` 只列出已发布版本的技能摘要；`skill.unreleased_history_sha256` 列出已安装的工作区可能
  仍带有的早期候选摘要。重新固定版本不会把其技能标记为已发布：请在发布提交上运行
  `python tools/oso_bundle.py lock-refresh --mark-released --write`。标签构建（`check-lock --version v<version>`）、发布级的
  检查或构建（`check-lock --strict`、不带 `--dev` 的构建）和草稿发布会拒绝未标记为已发布的技能；开发构建不受此限。
- **验证安装后的 Windows 应用**。在分支上运行 `gh workflow run distribution.yml --ref <branch> -f targets=win-x64 -f desktop_smoke=true`。
  全平台发布演练时将 `-f targets=win-x64` 替换为 `-f release_grade=true`。Windows 运行器安装本次构建中已校验的安装包，
  用锁定的 Harness 版本执行行为冒烟测试。结果与安装包分别上传，结果产物名为 `desktop-smoke-evidence-win-x64-<attempt>`。
  这项可选检查需要在分支上重新构建 Windows 桌面应用，不适用于旧产物或标签。
- **未签名的桌面候选版**（Windows 或 macOS）：以开发运行（关闭 `release_grade`）触发工作流，并设置 `desktop_candidates`
  （例如 `win-x64,darwin-arm64`；可选项为有桌面条目和桌面主机、且未被 `release.desktop` 选中的平台）。它们由相同的
  harness 打包步骤（包括其工具链预检）从开发版便携压缩包（`OSO-<version>-dev-<target>...`）构建，作为工作流产物
  `candidate-desktop-<target>` 上传，从不加入草稿或发布；发布选择保持不变。`desktop-record --candidate` 会拒绝
  发布级的载荷。
