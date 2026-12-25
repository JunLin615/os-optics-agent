# 故障排除

[OS Optics Agent](../../README.md) · [English](../en/troubleshooting.md) · 简体中文

OS Optics 无法启动时，控制台窗口会输出三行：出了什么问题、可以尝试什么，以及带方括号错误代码的技术细节（例如
`[WORKBENCH_FAILED]`），之后是日志文件夹和更多细节。在 Windows 上窗口随后会等待按键，方便阅读。请按错误代码在下表中查找。

## 先做这些检查

- **校验文件。** `launch.sh --check`（Linux）、`launch.command --check`（macOS）或 `launch.cmd --check`（Windows）会把
  每个随附文件与 `SHA256SUMS` 比对，输出 `"status": "OK"` 或缺失、被修改的文件。如有问题，请把压缩包重新解压到新文件夹。
- **查看日志。** `data/oso/logs/viewer.log`（3D 查看器）和 `data/oso/logs/workbench.log`（工作台）。日志中已去除工作台的
  登录令牌。
- **想换一种语言显示提示。** 便携包：启动前设置 `OSO_LANG=en` 或 `OSO_LANG=zh-CN`。桌面应用：在应用的“设置”中选择语言，
  启动和导入的提示信息从下一次启动起跟随它（在别处设置的 `OSO_LANG` 对桌面应用不起作用）。

## 启动错误

| 代码 | 含义 | 可以尝试 |
| --- | --- | --- |
| `IPV4_LOOPBACK_UNAVAILABLE` | 无法使用地址 `127.0.0.1` | 启用 IPv4；在防火墙或安全软件中放行 `127.0.0.1`。不支持仅有 IPv6 回环的环境 |
| `WINDOWS_PATH_TOO_LONG` | 文件夹路径超过本版本允许的长度；提示中给出了两个长度 | 把压缩包重新解压到较短的路径，例如 `C:\OSO\`；见 [Windows 路径](#windows-路径) |
| `WINDOWS_EXTRACT_INCOMPLETE` | 已开启长路径，但解压时漏掉了路径过长的文件 | 重新解压到较短的路径，例如 `C:\OSO\`；长路径对 Windows 的“全部解压缩”无效 |
| `WINDOWS_DATA_PATH_TOO_LONG` | 单独的数据文件夹（`OSO_DATA_DIR`、`--data-dir`）超过本版本允许的长度；提示中给出了两个长度 | 改用较短的文件夹，例如 `C:\OSO-data` |
| `DESKTOP_DATA_IN_INSTALL` | 桌面应用的数据文件夹位于已安装的程序文件夹内，而更新或卸载会替换该文件夹 | 使用默认的数据文件夹（见[升级与卸载](upgrade-uninstall.md#桌面应用)），或选择程序文件夹之外的文件夹 |
| `IMPORT_PATH_TOO_LONG` | `--import-data` 将产生超过 Windows 限制的路径；没有复制任何文件 | 开启 Windows 长路径（对导入有效），或把两个文件夹都移到较短的路径，然后重新导入 |
| `WORKBENCH_PORT_BUSY` | 尝试三次后仍没有空闲的本地端口 | 关闭不需要的程序或重启电脑 |
| `WORKBENCH_FAILED` | 工作台进程在启动过程中退出 | 运行 `--check`；查看 `workbench.log`；重新解压到新文件夹 |
| `STARTUP_TIMEOUT` | 3D 查看器（120 秒）或工作台（90 秒）未能就绪 | 重新启动（首次启动、磁盘较慢或杀毒扫描都会变慢）；查看日志 |
| `TREE_STORE` | 无法打开或创建工作区的设计历史（`.os-optics/`） | 确认工作区文件夹属于你且可写；来自更新版本的工作区需要用该版本打开 |
| `VIEWER_*`、`VIEW_*` | 3D 查看器没有启动或未通过身份校验 | 重新启动；确认工作区文件夹属于你且可写；查看 `viewer.log` |
| `EMBED_*` | 3D 查看器无法建立私有本地连接 | 在防火墙或安全软件中放行 `127.0.0.1` |
| `DATA_FOLDER` | 数据文件夹无法写入：它所在的磁盘没有连接、它是只读的或属于别人，或者磁盘已满 | 连接磁盘，确认该文件夹属于你且可写，或释放空间。如果使用了 `OSO_DATA_DIR` 或 `--data-dir`，它的位置由该设置决定 |
| `WORKSPACE_MISSING` | `--workspace` 指定的文件夹不存在：已移动、重命名、删除，或位于尚未连接的磁盘上 | 连接磁盘，或指定文件夹的新位置。如果要在原处新建一个空工作区，请先创建该文件夹 |
| `MISSING_FILE` | 缺少 OS Optics 的某个程序或文件 | 运行 `--check`；把完整的压缩包重新解压到新文件夹 |
| `OS_ERROR` | 无法读取或写入某个文件或文件夹 | 确认 OS Optics 文件夹和工作区属于你、可写，且磁盘未满 |

Python 启动器运行之前就可能出现的提示：

| 提示 | 可以尝试 |
| --- | --- |
| 找不到内置的 Python | 压缩包没有完整解压：重新完整解压（Windows 上用系统自带解压工具或 7-Zip，解压到较短路径） |
| glibc 版本过旧 / 不使用 glibc | Linux 需要 glibc 2.28 或更新版本（RHEL 8、Debian 10、Ubuntu 20.04 或更新版本）；不支持 CentOS 7 一类系统 |
| macOS 版本过旧 | 升级到 macOS 13.5 或更新版本 |

## Windows 路径

不使用长路径的 Windows 程序在整个文件路径达到 260 个字符（`MAX_PATH`）时停止工作，Windows 自带的“全部解压缩”和命令提示符
都属于此类。因此 OS Optics 文件夹的上限是 259 减去安装包内最长的路径；该长度由构建时测得（`build-info.json` 中的
`max_relative_path`；例如最长路径为 178 个字符时，文件夹路径最多 80 个字符）。提示会给出你所用版本的上限。

- **“全部解压缩”会建议一个嵌套的文件夹。** 对 `OSO-<version>-win-x64.zip`，它建议 `C:\Users\<你>\Downloads\OSO-<version>-win-x64`，
  压缩包自带的文件夹会放在其中。请在对话框中改选较短的文件夹，例如 `C:\OSO\`。
- **长路径（`LongPathsEnabled`）只对使用它的程序有效。** 随附的 Python 和 Node.js 会使用；“全部解压缩”和命令提示符不会。开启长路径后，
  启动器只有在所有文件都存在时才接受较长的文件夹；如果“全部解压缩”漏掉了文件，启动会以 `WINDOWS_EXTRACT_INCOMPLETE` 停止。
  7-Zip 可以解压到较长的文件夹。
- **导入也会计算你自己的文件。** 工作台把每个对话保存在以工作区完整路径命名的文件夹中，因此较长的文件夹路径会被计算两次。如果
  `--import-data` 以 `IMPORT_PATH_TOO_LONG` 停止，请开启长路径（导入使用随附的 Python，长路径对它有效），或改用较短的文件夹。

## 导入之后：较早的对话

每个对话都记得它开始时所在的文件夹，工作台不会修改这项记录。因此，导入会原样复制较早的对话，并在 OS Optics 启动时把在旧文件夹中
开始的每个对话在本工作区中继续为一个带有完整历史的新对话，并接着处理同一个需求和方案。
尚未继续的对话可以用**在这里继续**继续。旧文件夹只会被读取；请把它保留到导入后的首次启动，那时会从中读取每个对话所处理的需求。

- **“有 ... 个对话已复制，但这里没有工作区列出它们”**，或**“有 ... 个对话是在旧工作区之外开始的”。** 它们是在其他文件夹中开始的，例如
  `data/` 外层的 OS Optics 文件夹。在新的数据文件夹中，如果该文件夹仍然存在，工作台会在它下面列出这些对话。如需在本工作区继续它们，
  请重新导入并指定该文件夹：

  ```sh
  ./launch.sh --import-data OLD_FOLDER --import-conversations-from FOLDER
  ```

  多个文件夹可重复使用该选项；桌面应用请加上 `--desktop`。FOLDER 不必仍然存在：只会带入对话历史，OS Optics 不会获得对该文件夹的
  访问权限。
- **“旧文件夹中有 ... 个对话未放入”。** 工作台把所有对话作为一个整体读取，只要有一个日志无法加载，侧边栏就会是空的。导入会跳过这样
  的日志，其余内容可正常使用。副本保存在 `data/oso/i/<n>/c/dsh/sessions/`，`data/oso/i/<n>/report.json` 的
  `sessions_left_out` 给出每个对话的原因（`encoding`：未压缩；`header`：已损坏；`identity`、`version`、`layout`、`duplicate`：
  存放位置或形式与内容不符；`unreadable`：系统拒绝读取）。
- 用较早的版本导入后，**侧边栏为空、工作区选择器一直加载**：说明导入了这样的日志。请撤销那次导入，再用本版本重新导入。

## 3D 查看器已关闭

类似“本次会话的 3D 查看器已关闭，因为上级文件夹 ... 属于其他用户”的警告（`EMBED_ENDPOINT_UNPROTECTED`）表示 OS Optics
解压在其他用户可以修改的文件夹下，查看器无法保证连接信息不被他人读取。其余功能均可正常使用。请把 OS Optics 文件夹（以及位于
别处的工作区）移到只属于你的文件夹中（例如你的主文件夹）并重新启动。如果警告说其他用户能修改 OS Optics 文件夹本身，请先移动
再继续使用：他们可能篡改它运行的程序。

## Windows

- **SmartScreen 拦截 `launch.cmd`：** 选择 **更多信息 -> 仍要运行**；或在解压前右键 `.zip` -> **属性** -> **解除锁定**。
- **窗口一闪而过。** 现在直接双击（不带参数）启动时，出错后窗口会保持打开，直到你按任意键。若想查看未出错的启动输出，请在“命令提示符”中运行 `launch.cmd`。
- 带任何参数启动（例如 `--headless` 或 `--check`）时出错后不会等待，不会阻塞脚本。设置 `OSO_NO_PAUSE=1` 可让双击启动也不再等待。

## macOS

- 提示“无法打开，因为无法验证开发者”：按住 Control 点按 `launch.command`，选择 **打开**，再点 **打开**。macOS 15 及以后
  在 **系统设置 -> 隐私与安全性 -> 仍要打开** 中允许。
- 首次启动会清除 OS Optics 文件夹自身的下载隔离标记，这是正常的。

## 浏览器

- **浏览器没有自动打开。** 控制台会输出地址。使用 `--no-browser`（例如在服务器上）时，输出的地址不含登录令牌；完整登录链接见
  `data/oso/run/launcher.json`。在没有桌面的服务器上，请转发端口：`ssh -L <port>:127.0.0.1:<port> host`。
- **提示“已经在从此文件夹运行”。** 每个文件夹同时只运行一个 OS Optics；再次启动会打开正在运行的工作台（若其仍在启动，会先等待）。
  如果上次启动异常退出，过期记录会被识别，并重新启动。
- **提示“工作台未能自动打开工作区”。** OS Optics 仍在运行，但工作台没有拿到该工作区。请在工作台中通过 **选择工作区** 选择提示中的
  文件夹（通常是 `data/workspace`）；查看 `workbench.log`。

## 模型问题

| 现象 | 可以尝试 |
| --- | --- |
| `MISSING_CREDENTIAL` | 所选模型的密钥未保存：在 **Settings -> Models** 中重新填写 |
| `No API key for provider` | 自定义模型 API 即使服务不校验也需要密钥：填写任意非空占位符 |
| 模型能回答但从不调用工具，或一步后就停止 | 在服务端开启工具调用（vLLM `--enable-auto-tool-choice --tool-call-parser ...`，SGLang `--tool-call-parser ...`） |
| 长会话失败或“忘记”开头内容 | 填写的上下文长度大于服务实际值：改为服务的真实上下文长度；Ollama 用 `OLLAMA_CONTEXT_LENGTH` 启动 |
| 有代理时连不上局域网模型 | 公网主机名不会自动绕过代理：把它加入 `data/oso/lan-model-hosts.txt`（桌面应用：其数据文件夹中的 `oso/lan-model-hosts.txt`，即 `%LOCALAPPDATA%\OS Optics`、`~/Library/Application Support/OS Optics` 或 `$XDG_DATA_HOME/os-optics`，通常为 `~/.local/share/os-optics`）并重启 OS Optics |
| 连不上云端服务商 | 检查代理设置（`HTTPS_PROXY`）；OS Optics 对互联网地址保留你的代理设置 |

更多内容见 [模型配置](models.md)。

## 设计结果

- **`INFEASIBLE` 或 `BLOCKED` 是结果，不是崩溃。** `deliverable/outcome.json` 会列出每项未满足的指标、其最佳数值和原因；
  最佳设计及其计算结果都会保留。放宽结果中指出的限制，或补上智能体缺少的条件，然后提交新的需求。
- **某个数值为 `INDETERMINATE`、`UNKNOWN`、`OUT_OF_MODEL` 或 `PARTIAL`。** 这些都不算通过：引擎无法用其模型确认该指标。
  见 [已知限制](limitations.md)。

## 报告问题

请附上错误代码、那三行提示、`data/oso/logs/*.log`、`--check` 的输出和 `build-info.json`。不要附上
`data/dsh/.credentials.yaml` 或 `data/dsh/.env`：其中有你的密钥。
