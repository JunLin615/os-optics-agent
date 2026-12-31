# 模型配置

[OS Optics Agent](../../README.md) · [English](../en/models.md) · 简体中文

OS Optics 没有自带模型，也不需要 OS Optics 账号。你在工作台的 **Settings -> Models（设置 -> 模型）** 中连接模型；设置和
密钥保存在 OS Optics 文件夹的 `data/` 中。本页介绍内置工作台支持的方式。自定义接口的逐字段说明以及 vLLM、Ollama、SGLang
的示例文件，见 harness 仓库的指南
[Model access and LAN integration](https://github.com/JunLin615/os-optics-harness/blob/main/docs/model-access.md)（英文）。

## 云端 API

在 **Settings -> Models** 中：

- **DeepSeek：** 在 DeepSeek 卡片上填写 DeepSeek API 密钥。
- **其他服务商：** **Add model provider -> Third-party model provider（添加模型服务商 -> 第三方模型服务商）**，从内置
  列表中选择服务商并填写 API 密钥。
- **服务商的兼容接口或公司网关：** **Add model provider -> Custom model API（自定义模型 API）**（见下文）。

然后在模型选择器中选定模型。OS Optics 不提供 DeepSeek 账号登录，使用的是 API 密钥。

## 自定义模型 API：本机或局域网模型服务

**Add model provider -> Custom model API** 需要填写：

| 字段 | 填写内容 |
| --- | --- |
| Provider ID | 一个简短且固定的名称，例如 `lan-vllm`；会话和设置都会引用它，以后不要改名（需要时新建一个） |
| Base URL | 服务的 OpenAI 兼容地址，例如 `http://127.0.0.1:11434/v1`（本机 Ollama）或 `http://192.168.1.20:8000/v1`（另一台电脑上的 vLLM） |
| Protocol（协议） | vLLM、Ollama、SGLang 选 OpenAI Chat Completions |
| API key | 服务的密钥；如果服务不校验密钥，**填任意非空占位符**（例如 `unused`）：没有密钥的自定义模型会在发出请求前被拒绝 |
| Models | 服务提供的模型名（例如 `Qwen/Qwen3-32B`，或 Ollama 标签 `qwen3:32b`）；**Fetch available models** 会向服务查询模型列表 |

为每个模型填写服务实际支持的上下文长度，并设置输出上限。填写的上下文长度大于服务实际值，会导致较长的设计会话失败或被悄悄
截断。Ollama 的默认上下文很小：启动时用 `OLLAMA_CONTEXT_LENGTH`（或 Modelfile 中的 `num_ctx`）设置为不小于你填写的值。

设计智能体会频繁调用工具，所以服务必须支持工具调用：vLLM 需 `--enable-auto-tool-choice --tool-call-parser ...`，
SGLang 需 `--tool-call-parser ...`，解析器要与模型系列匹配。部分设置（`compat`、请求头、超时）只能在设置文件
`data/dsh/profiles/web/cordis.patch.yml` 中修改，写法见上面的 harness 指南。

### 本机

把 Base URL 指向 `127.0.0.1`（或 `localhost`）。OS Optics 从不通过代理访问 `127.0.0.1` 和 `localhost`。

### 局域网

把 Base URL 指向服务的地址或主机名。如果电脑使用 HTTP(S) 代理，OS Optics 会在保留你其他代理设置的同时，为它自己的进程把
以下主机加入代理例外列表（`NO_PROXY`）：

- 在 **Settings -> Models** 中保存的自定义接口里的私有地址（`10.x`、`172.16-31.x`、`192.168.x`、链路本地地址）和
  非公网主机名（`gpu-node`、`*.local`、`*.lan`、`*.internal`）；
- `data/oso/lan-model-hosts.txt` 中列出的每个主机（每行一个，`#` 开始注释）；桌面应用使用其数据文件夹中的
  `oso/lan-model-hosts.txt`；
- 环境变量 `OSO_LAN_MODEL_HOSTS=host1,host2` 中的主机（仅限便携包）。

公网主机名不会被自动加入，因为代理可能是访问它的唯一途径：如需绕过代理，请写入 `lan-model-hosts.txt`。Windows 上该列表
不支持通配符（`*`、`?`）。修改列表后请重启 OS Optics。

桌面应用不读取环境变量 `OSO_LAN_MODEL_HOSTS` 和 `OSO_LAN_ONLY`（它启动时不继承任何 `OSO_*` 变量）；这两个变量仅用于便携包。
在桌面应用中，请把主机写入 `oso/lan-model-hosts.txt`，并用空文件 `oso/lan-only` 开启仅局域网模式，两者都位于桌面应用的
数据文件夹：`%LOCALAPPDATA%\OS Optics`（Windows）、`~/Library/Application Support/OS Optics`（macOS）或
`$XDG_DATA_HOME/os-optics`（Linux；默认 `~/.local/share/os-optics`）。

## 仅局域网部署

对于不得访问互联网的电脑，用 `--lan-only` 启动（`launch.sh --lan-only`、`launch.cmd --lan-only`），或创建一个空文件
`data/oso/lan-only`，或设置 `OSO_LAN_ONLY=1`（仅限便携包）。在桌面应用中，请在其数据文件夹（见上文）中创建空文件
`oso/lan-only` 并重启应用。此时：

- 智能体不会获得网页搜索和网页抓取工具。
- 启动器和内置工具强制设置 `OPENSCI_CATALOG_CHECK_INTERVAL=0`。即使原先设置了正数间隔，引擎也只使用本地目录和缓存的展示模型，
  跳过自动检查和下载。手动执行 `os-optics catalog sync` 或 `os-optics view plan --fetch-display` 仍可访问网络。
- DeepSeek 云端线路不会注册。请在 **Custom model API** 中添加本机或局域网模型（在首次启动前或刚启动后完成，因为首次启动的
  DeepSeek 密钥步骤不适用）。

仅局域网模式移除了网页工具，但智能体在终端中运行的命令并不受网络限制。如果不允许任何连接离开本机，请用防火墙规则或没有互联网
路由的网络来保证。见 [已知限制](limitations.md)。

## 密钥和设置保存在哪里

| 文件 | 内容 |
| --- | --- |
| `data/dsh/.credentials.yaml` | 在 **Settings -> Models** 中填写的 API 密钥 |
| `data/dsh/profiles/web/cordis.patch.yml` | 你的服务商、自定义接口和默认模型 |
| `data/dsh/profiles/headless/cordis.patch.yml` | [命令行](farema.md)专用的服务商、接口和默认模型 |
| `data/dsh/.env` | 可选的 `NAME=value` 行，例如无界面模式（`launch --headless`）使用的密钥 |
| `data/oso/lan-model-hosts.txt` | 需要绕过代理的额外主机 |

设置了 `OSO_DATA_DIR` 时，这些文件位于该文件夹而不是 `data/` 中。升级时 `--import-data` 会把它们带到新版本（见 [升级与卸载](upgrade-uninstall.md)），
并妥善保管：其中包含你的密钥。

## 模型没有响应时

见 [故障排除：模型问题](troubleshooting.md#模型问题)。
