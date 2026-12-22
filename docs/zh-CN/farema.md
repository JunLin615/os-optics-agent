# FAREMA 消融实验

普通用户无需设置。默认自主设计模式保留全部组件，主导者按任务决定何时使用。用户主导模式、明确的用户决定、
停止、工具权限和光学证据规则照常生效。

## 运行一个实验

使用按本分支 [versions.lock.json](../../versions.lock.json) 构建的便携版。旧安装包未必具有这些接口。
每一组使用独立工作区、新进程和空白用户数据目录。这里在便携版根目录用 PowerShell 启动 L3，提前向
使命参谋披露历史。环境变量保存 JSON 内容，工作区文件不会自行触发实验。

```powershell
$previous = $env:OS_OPTICS_FAREMA
$data = Join-Path $env:LOCALAPPDATA ('oso-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $data -ErrorAction Stop | Select-Object -ExpandProperty FullName
$env:OS_OPTICS_FAREMA = '{"mission_review":"full_history"}'
try {
    .\bin\os-optics-kit.cmd mode farema
    if ($LASTEXITCODE) { throw '配置检查失败' }
    .\launch.cmd --data-dir $data
} finally {
    $env:OS_OPTICS_FAREMA = $previous
}
```

在 Linux 或 macOS 的便携版根目录可以运行以下命令。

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

**无人值守时使用工作台。** 若不想自动打开浏览器，请用 `launch.cmd --no-browser` 或
`./launch.sh --no-browser`。这会启动工作台，任务仍须通过会话提交。单独的 `--headless` 配置
不加载工作台插件，不能用它验证宿主拦截、角色预设和自动纠偏。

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
  `source` 区分工作台传递的 `DSH_OSO_FAREMA` 和进程直接提供的 `OS_OPTICS_FAREMA`。
  来源字段只记录传递方式。文件名摘要覆盖整份回执，里面的 `farema.sha256` 只覆盖生效配置。保留交付物和所有证据文件。
- `deliverable/` 相对于本次设计的工作目录。工作台绑定设计时，回执与该工作副本的 `outcome.json` 在同一目录。
  在同一工作副本中用 `python scripts/outcome.py check` 核对文件完整性，校验无需重设实验参数。
  更换分组不能复用旧队伍的记录。
  缺少评审仍如实记录。关闭某项评审不会获得评审通过或用户豁免。
- 配置只说明分组。比较时还应保留模型版本、预算、工具版本、实际调度、提问、人工介入与两轮评审轨迹。
  无人值守实验保持 `unattended` 开启，需要人介入的运行计为失败。
- 宿主控制由配套的 OS Optics Harness 执行。Claude Code 钩子读取提问策略，其他宿主的委派和纠偏能力需另行验证。
  外部程序、手工复制和另装的技能不在这些开关的控制范围内。
