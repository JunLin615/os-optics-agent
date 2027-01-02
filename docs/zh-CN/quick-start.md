# 快速入门

[OS Optics Agent](../../README.md) · [English](../en/quick-start.md) · 简体中文

OS Optics Agent 是在你自己电脑上运行的光学设计智能体。你用一段简短的设计需求描述想要的光学系统，智能体使用内置的光学引擎和
设计工具完成设计和验证，交付可编辑的工程文件及其证据；如果指标无法实现，它会说明原因。本页带你从下载走到第一个设计。完整的
安装说明见[完整安装说明](install.md)。

## 1. 下载并校验

从[最新发布版本](https://github.com/JunLin615/os-optics-agent/releases/latest)下载对应平台的压缩包（下表列出了每个压缩包）及其 `.sha256` 文件。发布页面底部的 **Assets** 部分列出了各个文件，点击文件名即可下载。解压前先校验：
Linux 用 `sha256sum -c`，macOS 用 `shasum -a 256 -c`，Windows 在 PowerShell 中用 `Get-FileHash`。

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

## 2. 解压

把压缩包解压到属于你自己的文件夹，无需安装系统组件。OS Optics 默认按需检查目录并下载获授权的三维模型。
首次启动就需要离线的用户请提前创建空文件 `data/oso/offline`，详见[离线模式](install.md#目录访问与离线模式)。

- **Windows：** 解压到较短的文件夹，例如 `C:\OSO\`；路径过长时启动器会给出上限。开启长路径对 Windows 的“全部解压缩”无效。
- **Linux：** `tar -xzf OSO-<version>-linux-x64.tar.gz`
- **macOS：** 在“终端”中运行 `tar -xzf OSO-<version>-darwin-arm64.tar.gz`，或在“访达”中打开压缩包。

## 3. 启动

| 平台 | 启动方式 |
| --- | --- |
| Windows | 双击 `launch.cmd`（SmartScreen 可能提示：点 **更多信息 -> 仍要运行**） |
| Linux | `./OSO-<version>-linux-x64/launch.sh` |
| macOS | 打开 `launch.command`（首次：按住 Control 点按 -> **打开**，见 [Gatekeeper](install.md#macos-and-gatekeeper)） |

控制台窗口会逐行显示 OS Optics 正在做的事：

```
-> 正在检查本机环境（IPv4 回环地址 127.0.0.1）……
-> 正在准备数据文件夹：.../data
-> 正在启动 3D 查看器……
-> 正在启动工作台（首次启动可能需要约一分钟）……
-> 正在浏览器中打开工作台……
```

随后工作台会在浏览器中打开：对话旁边是 3D 查看器。每个对话都在工作台中打开（见 [工作区结构](workspace.md#工作台)）。
使用期间请保持控制台窗口打开：关闭它或在其中按 Ctrl+C 都会停止
OS Optics。如果出现问题，窗口会说明发生了什么、可以尝试什么（在 Windows 上窗口会保持打开，直到你按任意键）；见
[故障排除](troubleshooting.md)。

提示信息跟随系统语言（英文或简体中文）。如需指定，在启动前设置 `OSO_LANG=en` 或 `OSO_LANG=zh-CN`。这个变量只用于便携包：
桌面应用自己的提示信息（启动错误、导入及撤销导入的结果）跟随在应用“设置”中选择的语言，更改后从下一次启动起生效；在别处设置的
`OSO_LANG` 不会改变它们。

桌面应用会显示欢迎窗口，直到你点过一次 **开始使用**；之后的启动直接打开工作台。

## 4. 连接模型

OS Optics 需要一个大语言模型。在工作台中打开 **Settings -> Models（设置 -> 模型）**，添加以下任意一种：

- DeepSeek API 密钥；
- 内置列表中的第三方模型服务商及其 API 密钥；
- 自定义模型 API：本机（例如 Ollama 或 vLLM）或局域网中的模型服务。

各种情况的详细说明见 [模型配置](models.md)。

## 5. 提交设计需求

在工作台中输入或粘贴一段光学设计需求并发送。写清光源（波长、光束尺寸）、系统必须达到的指标（带数值和容差）以及限制条件
（透镜数量、长度、通光孔径、玻璃）。可直接粘贴的示例见 [示例](examples.md)。

之后智能体会独立工作直到结束：它不会提问，也不需要任何人批准。需求中没有规定的选择，它会自行决定并记录为假设。工作期间，
它会在对话中用你的语言写简短的进展说明：发现了什么、下一步做什么。查看器的 Live 页面只显示本对话的结果；第一个结果出来之前，
它显示正在等待本设计的首次可视化。

## 6. 查看结果

每次运行以三种结果之一结束：

| 结果 | 含义 |
| --- | --- |
| `DELIVERED`（已交付） | 设计在引擎的当前计算结果中满足全部指标 |
| `INFEASIBLE`（不可行） | 物理规律或需求本身的限制使某项指标无法实现；保留最佳设计 |
| `BLOCKED`（受阻） | 缺少完成工作所需的能力；保留目前最佳设计 |

文件位于工作区（默认是 OS Optics 文件夹中的 `data/workspace`）：可编辑的设计在 `deliverable/project.json`，包含每项
指标数值的结果在 `deliverable/outcome.json`，计算结果、图表和报告在 `results/` 下。3D 查看器会显示交付的设计。见
[工作区结构](workspace.md)。

如果工作以团队方式组织或尝试了多条设计路线，结果还会说明独立的光学评审和使命审查覆盖了哪些内容（`outcome.json` 中的
`review`：`REVIEWED`、`PARTIAL`、`UNREVIEWED` 等），与上面的物理结果分开。没有评审覆盖的部分会列为未评审范围，绝不会当作
已评审，也不会改变结果本身。

`DELIVERED` 表示设计已按引擎的模型验证，并不等于可直接投产的认证：动手制造前请阅读 [已知限制](limitations.md)。

## 7. 停止

在控制台窗口中按 Ctrl+C，或关闭窗口。OS Optics 已在同一文件夹运行时再次启动，只会重新打开工作台。

## 更多

- [模型配置](models.md) · [示例](examples.md) · [故障排除](troubleshooting.md)
- [升级与卸载](upgrade-uninstall.md) · [已知限制](limitations.md) · [工作区结构](workspace.md)
- [光学术语表](glossary.md) · [完整安装说明](install.md)
