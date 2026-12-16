# 已知限制

[OS Optics Agent](../../README.md) · [English](../en/limitations.md) · 简体中文

## “已交付”意味着什么

- **按模型验证，而非认证。** `DELIVERED` 表示用内置光学引擎对交付的工程做当前计算时，每一项声明的指标都被评估为 `MET`
  （满足）。引擎只覆盖它所建模的内容：光线追迹、高斯光束传播以及给定的玻璃数据。它不能证明可制造性、机械装配、镀膜、杂散光、
  热效应、激光损伤或其他超出这些模型的方面。动手制造前，请像对待任何设计一样审阅设计及其证据并加以复核。
- **只检查声明过的指标。** 没写进需求的指标，或智能体无法表达为工程目标的指标，都不会被验证。请把所有重要的数值写进需求。
- **并非所有评估都算通过。** `INDETERMINATE`、`UNKNOWN`、`OUT_OF_MODEL` 和 `PARTIAL` 表示引擎无法确认该指标。结果中会列出
  它们，不会把它们当作通过。
- **假设是选择，不是事实。** 需求中没有规定的内容（玻璃、间距、公差），智能体会选定一个值并记录在 `deliverable/outcome.json`
  中。请核对这些假设。
- **结果取决于模型。** 真正的设计工作需要支持工具调用、上下文足够大的强模型；小型本地模型可能提前停止、以 `BLOCKED` 结束，或
  给出较弱的设计。

## 平台与启动

<!-- oso-release:limitations begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
- 提供便携版压缩包的平台：Windows x64（Windows 10 或更新版本）；Linux x86_64（glibc 2.28 或更新版本）；macOS，Apple 芯片（macOS 13.5 或更新版本）；macOS，Intel（macOS 13.5 或更新版本）。暂不提供：Linux aarch64（麒麟、统信 UOS）。
- OS Optics 以网页工作台的形式在浏览器中运行，没有单独的桌面窗口。
<!-- oso-release:limitations end -->
- 工作台和 3D 查看器需要 IPv4 回环地址 `127.0.0.1`；不支持仅有 IPv6 回环的环境。
- macOS 版本未经过公证，Windows 启动器未签名：Gatekeeper 和 SmartScreen 会询问一次。
- Windows 上请解压到较短的文件夹，例如 `C:\OSO\`：每个版本都有文件夹路径长度上限（启动器的提示会给出），开启长路径也不能为 Windows 自带的“全部解压缩”放宽该上限（见 [故障排除](troubleshooting.md#windows-路径)）。
- 当某个上级文件夹可被其他用户修改时，OS Optics 会在没有 3D 查看器的情况下启动（见 [故障排除](troubleshooting.md#3d-查看器已关闭)）。

## 语言与外观

- 启动器提示、本文档和智能体的回答提供英文和简体中文。
<!-- oso-release:appearance begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
- 工作台内的 3D 查看器页面跟随工作台的语言（英文或简体中文）和浅色/深色外观，Live 页面的 3D 舞台和经典页面的 3D 场景也随之切换。保存和导出的图形始终保持其文档外观，不随主题变化。
<!-- oso-release:appearance end -->

## 模型与网络

- **测试连接**（在“开始”视图和 **Settings -> Models** 中的每个提供方上）只检查模型能否应答，不检查模型能否很好地处理
  OS Optics 的工具调用，这只有真实的设计运行才能体现。
- 自定义模型 API 即使服务不校验密钥，也需要填写非空密钥。
- 仅局域网模式会移除网页搜索和抓取，但智能体在终端中运行的命令不受网络限制：如需严格断网，请使用防火墙规则或没有互联网路由的
  网络。
- 真实的 vLLM、Ollama、SGLang 和网关服务、它们的工具调用与推理解析器，以及在真实隔离网络中的行为，需要在各自部署中测试，
  本版本的自动化测试并不覆盖。

## 工作区

- 一个 OS Optics 文件夹同时只运行一个实例。
- `--workspace DIR` 会直接使用 `DIR`：请先把初始工作区复制到新文件夹（见 [工作区结构](workspace.md#多个工作区)）。
