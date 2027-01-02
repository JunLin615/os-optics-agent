# FAREMA 消融实验

普通用户无需设置。默认自主设计模式保留全部组件，主导者按任务决定何时使用。用户主导模式、明确的用户决定、
停止、工具权限和光学证据规则照常生效。

## 开发版的团队容量

采用新版 Harness 默认配置的桌面版、网页版和无界面入口，默认每棵会话树最多同时运行 **16 个活跃子智能体**。
各层级和角色共享该上限。启动自主设计不会自动派人。可在子智能体设置中调整，或编辑相应配置文件
`cordis.patch.yml` 中的 `subagent` 条目。例如，预算较紧时，可在用户数据目录下的
`dsh/profiles/headless/cordis.patch.yml` 中写入以下配置。

```yaml
- id: subagent
  config:
    maxActiveSubagents: 2
```

保留同一条目里的其他配置。重启宿主后核对，删除覆盖项可恢复默认值。宿主限制、明确的预算、
用户主导模式和受控实验分组仍然有效。复现历史实验时沿用当时的设置。

主导者可在首次分工和后续调整时调用 `list_agents`，结合当前占用、有效上限、剩余名额和执行主机的
CPU、可用内存、负载、可见作业做决定。远程求解主机需单独核对。资源未知时保守安排。
简单核查可独自完成。有独立起点时可分派不同路线，内存紧张时错开大型求解。核对实际探索时，
将路线授权与独立设计历史、求解活动对应起来。仅有辅助调研或评审记录无法证明已独立探索。

## 运行一个实验

使用 OS Optics 1.2.0 或更新版本的便携版。旧安装包未必具有这些接口。
每一组使用独立工作区、新进程和空白用户数据目录。这里在便携版根目录用 PowerShell 启动 L3，提前向
使命参谋披露历史。环境变量保存 JSON 内容，工作区文件不会自行触发实验。

```powershell
$previous = $env:OS_OPTICS_FAREMA
$data = Join-Path $env:LOCALAPPDATA ('oso-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $data -ErrorAction Stop | Select-Object -ExpandProperty FullName
$env:OS_OPTICS_FAREMA = '{"mission_review":"full_history"}'
try {
    .\bin\os-optics-kit.exe mode farema
    if ($LASTEXITCODE) { throw '配置检查失败' }
    .\launch.cmd --data-dir $data
} finally {
    $env:OS_OPTICS_FAREMA = $previous
}
```

在 Linux 或 macOS 的便携版根目录可以运行以下命令。macOS 上的启动器是 `./launch.command`，本页示例中的 `./launch.sh` 需相应替换。

```sh
(
  export OS_OPTICS_FAREMA='{"mission_review":"full_history"}'
  data=$(mktemp -d "$HOME/oso-XXXXXXXX") || exit 1
  printf '%s\n' "$data"
  ./bin/os-optics-kit mode farema && ./launch.sh --data-dir "$data"
)
```

新数据目录会自动创建新工作区。保留命令输出的目录路径，每组都配置相同的模型和服务提供方。
在 Windows 上，建议将便携版和数据目录都放在当前用户有权访问的路径，先在会话中验证 Kit 命令能正常执行。

也可以编辑 [Kit 示例文件](https://github.com/JunLin615/os-optics-kit/tree/main/docs/farema)，
用 `$env:OS_OPTICS_FAREMA = Get-Content -Raw -Encoding utf8 .\trial.json` 读入。切换组前先退出原宿主。
进入会话后运行 `os-optics-kit mode`，核对 `mode`、`interaction`、`farema.effective` 和 `farema.sha256`。
不要自行设置 DSH 的内部传递变量。

## 命令行运行

批量比较推荐使用便携版的 `--headless`。它在 OS Optics 自带的 DSH 中运行一个任务，
与工作台共用 FAREMA 的角色、分工、交接、评审、设计绑定、方法继承和宿主控制。
默认自主设计模式启用完整架构，简单任务可以由主控独立完成。命令会等待助手和评审引发的后续工作结束，
随后输出结果并退出。全程无需启动图形界面、网页服务或查看器。

用便携版根目录下的 `launch.cmd`、`launch.sh` 或（macOS）`launch.command` 启动。当前数据目录的 `dsh/profiles/headless/cordis.patch.yml`
决定命令行的服务商和默认模型，可参考 [配置示例](https://github.com/JunLin615/os-optics-harness/tree/main/dsh/examples/providers)。
密钥通过服务商约定的环境变量或该数据目录的 `dsh/.env` 提供。工作台的网页模型设置和凭据不会自动复制。
启动器使用程序自带的 Node 和 DSH，独立安装的 `dsh` 命令、用户目录和会话保持原样。

先在每组独立的数据目录中准备相同的模型配置。下例在 PowerShell 中运行一次 L2，使用当前目录下的
`trial-L2` 作为本组数据目录。取消设置实验变量可以按普通模式运行。

```powershell
$previous = $env:OS_OPTICS_FAREMA
try {
    $env:OS_OPTICS_FAREMA = '{}'
    .\launch.cmd --data-dir .\trial-L2 --headless --json "检查当前设计，列出有证据的下一步实验"
} finally {
    $env:OS_OPTICS_FAREMA = $previous
}
```

Linux 和 macOS 下也可在同一组的专用目录中从标准输入读取任务。

```sh
OS_OPTICS_FAREMA='{}' ./launch.sh --data-dir ./trial-L2 --headless --json - < task.txt
```

在 Windows 上，如果命令解释器的启动命令读走了重定向的输入，可以直接在参数中写入任务，或使用管道。试验驱动程序使用 `cmd.exe /d` 跳过这些启动命令。

- `--data-dir`、`--workspace`、`--lan-only` 写在 `--headless` 前。默认输出最终答复，`--json` 输出逐行 JSON。
  记录首个 `session` 事件的 `sessionId`，并检查退出码和 `final` 事件。任务结束不代表通过评审。
- 在相同数据目录、工作区、角色和实验配置下，使用 `--headless --json --session-id ID "继续"` 续跑。
  变更实验组、新增或移除显式分组时另开会话。助手会话不能作为主控恢复。
  旧版无角色的命令行会话可在未设置实验变量时接续。
- 命令行没有交互问答界面。`unattended=false` 允许主控提出待确认项，需要答复时可在下一条任务中续跑。
  `--no-browser` 仍启动工作台，适合通过会话提交任务。

## 实验分组

| 组别 | 单组最小配置 | 要观察的行为 |
| --- | --- | --- |
| L0 | `{"team_arch":"off"}` | 单智能体，允许数值计算并行 |
| L1 | `{"team_arch":"conventional_ma"}` | 常规委派，无 FAREMA 团队协议 |
| L2 | `{}` | 完整 FAREMA，使命评审先初判后读历史 |
| L3 | `{"mission_review":"full_history"}` | 沿用两次判断与历史重读，初判前先给历史 |

显式的 `{}` 会生成实验回执。未设置变量时保留常规运行流程。只关闭一个组件可从 L2 出发，例如
`{"host_guard":false}` 关闭宿主团队提醒与自动补发评审。各参数的作用和依赖见
[Kit 说明](https://github.com/JunLin615/os-optics-kit/blob/main/docs/zh-CN/farema.md)。

## 保留证据

- 交付时，工作区的 `scripts/outcome.py write` 将本次配置、交互方式和实际设计模式写入
  `deliverable/farema-<摘要>.json`，并用原有的 `evidence` 引用它。无团队日志的 L0 和 L1 也有回执。
  `source` 区分命令行或工作台宿主传递的 `DSH_OSO_FAREMA` 和进程直接提供的 `OS_OPTICS_FAREMA`。
  来源字段只记录传递方式。文件名摘要覆盖整份回执，里面的 `farema.sha256` 只覆盖生效配置。保留交付物和所有证据文件。
- `deliverable/` 相对于本次设计的工作目录。宿主绑定设计时，回执与该工作副本的 `outcome.json` 在同一目录。
  在同一工作副本中用 `python scripts/outcome.py check` 核对文件完整性，校验无需重设实验参数。
  更换分组不能复用旧队伍的记录。
  缺少评审仍如实记录。关闭某项评审不会获得评审通过或用户豁免。
- 配置只说明分组。比较时还应保留模型版本、预算、工具版本、实际调度、提问、人工介入与两轮评审轨迹。
  无人值守实验保持 `unattended` 开启，需要人介入的运行计为失败。
- 宿主控制由配套的 OS Optics Harness 执行。Claude Code 钩子读取提问策略，其他宿主的委派和纠偏能力需另行验证。
  外部程序、手工复制和另装的技能不在这些开关的控制范围内。
