# 命令行试运行与部署定标

`tools/runtime_trials` 在批量长时间运行之前回答两个问题：

- 宿主能否保住长历史、并行调用模型、使用工具并完成交接，各团队是否相互隔离？
- 一个模型部署在整个运行时限内能支撑几支团队，哪一档预算合适？

它是本仓库的开发工具，不进入发行包，不改变任何默认设置，也不会自行启动。需要 Python 3.12 或更新版本，无需安装其他软件包。

离线演练使用 `127.0.0.1` 上的脚本化模型。**它检验方法，不检验部署。** 只有合成记录的档位在 `calibrate` 中始终为
`untested`（未测）。

## 离线演练

```sh
python tools/runtime_trials rehearse --out trial-a --teams 2 --arm B1
python tools/runtime_trials rehearse --out trial-b --teams 1 --bundle ./OSO-<version>-linux-x64
```

第一条命令使用小型合成宿主。第二条启动已解压便携版中真实的 `launch.sh`、`launch.command`（macOS）或
`launch.cmd --headless --json`。
`--out` 必须是新目录。在 Windows 上两个路径都应尽量短。

| | 合成宿主 | 便携版启动器 |
| --- | --- | --- |
| 一轮内容 | 长历史、并行调用、工具回传、无人回答的提问、交接给新实例 | 长历史、并行助手、文件工具、在新进程中恢复同一会话、只凭文件接手的新会话 |
| 默认轮数 | 3 | 1 |
| 团队 | 1 至 3 支，每队最多 4 路在途调用，B0 每次只发一路 | 相同 |
| 实际运行的程序 | 测试客户端 | `report.json` 记录版本、提交、文件摘要以及每个进程和会话 |

各路回复会相互等待，直到在途调用达到要求的数量，因此 4、8、12 路重叠是实测结果，不是假定值。
合成宿主的奇数轮由各队同时开始，偶数轮依次错开。`--defect NAME` 可植入一处缺陷，例如 `input-cut`、`other-model`
或 `foreign-material`，用来确认报告能指出它。

每队有各自的数据目录、工作区、主目录、临时目录和环境变量。运行不会继承当前终端的凭据、代理或智能体设置，网页工具处于关闭状态。

**请使用新解压的便携版。** 启动器会用便携版自身 `data/` 中随包文件的当前内容填充每个新数据目录。只要有文件与 `SHA256SUMS`
不符，驱动程序就拒绝启动，否则前一位使用者的设置或密钥会传给每支团队。报告中的 `host.bundle.seed` 给出各队所得内容的摘要。

## 阅读报告

`report.json` 列出各项检查，结果为 `pass`（通过）、`fail`（未通过）或 `unknown`（未知），并附原因。

- **行为**：达到要求的重叠、调用上限、历史可见、团队隔离、独立评审的初见、交接恢复、提问不停工、截断、模型一致、工具可用、工具结果已回传、重试、丢失的调用。
- **部署**：至少三个完整轮次、时长相符、导入的记录属于本次启动、必需的控制项、审计完整、没有致命故障、单卡显存和服务事件。

缺少记录，或有调用没有写明属于本次试运行的哪支团队时，结果为 `unknown`，不会是 `pass`。
工作调用没有写明 `actor` 时，历史、交接和评审初见三项检查同样为 `unknown`。
名称为空或首尾带空格时会被拒绝，未知的字段请写 null。

部分检查会比对不同来源的记录：

| 检查 | 通过条件 |
| --- | --- |
| `overlap_reached` | 同时在途的不同工作调用达到各实验臂合计允许的数量。同一调用的再次尝试和宿主自身的调用不计入此项，但计入 `call_limit` |
| `durations_agree` | 该次运行的所有请求和轮次都落在其起点（`run_start_us`）与首次停止之间，且运行时长不超过承载它的唯一进程和清单中的 `wall_limit_us`（容差 5 秒）。没有 `run_start_us` 时保持 `unknown` |
| `rounds_complete` | 至少三轮，依次进行且互不重叠，并且每轮都包含全部内容：完成的回答、长历史（`expect`）、该队的完整重叠、已返回的工具结果和已恢复的交接。没有记录到的内容使该项保持 `unknown`。`round_parts` 逐轮列出 |
| `handoff_recovered` | 交接时刻（`at_us`）之后，接收者看到全部标记且不再丢失，其中至少一个是它此前没有见过的，并且交出方在此之前已有回复。只凭文件接手的实例，在得到首个工具结果之前不得已持有标记。会话也必须正确：由事件流中写明交出方与接收者的 `assign` 事件，或启动器各进程的会话编号证明。补充证据中自行填写的 `session_verified` 单独不算证明 |
| `records_of_this_launch` | 每个调用的 `session_id` 都是本次试运行中某个启动器进程的会话，且事件流把团队指派给这样的会话。同一清单使用两次时 `run_id` 相同，因此只有该名称时保持 `unknown` |
| `tool_returned` | 回复所要求的工具调用，其结果出现在同一角色之后的请求中。仅提供工具不算 |
| `reviewer_first_view` | 评审在判断封存之前已有回复，且此前没有见过任何被隔离的标记。封存时刻取自事件流中该评审首个 `stage: initial` 的 `judgment`。自行填写的 `sealed_us` 必须与它一致，单独不能作为证明。每个封存过判断的角色都须在 `withheld` 中有对应条目 |
| `question_does_not_stop` | 事件流中有该提问且只有宿主答复，首次停止已知，提问时正在进行的工作在此之前结束，并且工作继续：使用工具的回复，或数值任务。被取消的任务只有在 CPU 用时表明提问之后仍在工作时才算。最后一段没有实际工作的文字不算 |
| `required_controls` | 驱动程序在宿主自己的记录中找到了每个控制项。补充证据中的 `controls` 只是声明：会被列出，可以否定某个控制项，但不能证明它成立 |

`overall.concurrency` 把几个数分开列出：`requested` 是各清单 `max_calls` 之和，`effective` 是实验臂实际放行的数量（B0 每次只发一路），
`observed` 是同时在途的不同工作调用的最大数，`attempts` 另含再次尝试和宿主自身的调用，`in_service` 是服务端同时处理的数量。

`attempts` 统计每一次请求。一个逻辑调用在没有结果的失败后可以再试一次。`queue` 是从到达服务到被接纳的时间，
`first_response` 计到首个输出。样本少于 20 个时报告列出全部数值。`identity` 按用途列出请求的模型和实际作答的模型，
包括宿主自身的辅助调用。演练模型以自己的名称作答，并把调用标为 `synthetic`。
含有这类调用的试运行始终视为合成记录，导入之后也不例外。

`host_cpu_us` 是启动器及其子进程的 CPU 用时，从不计入光学额度。光学额度只能由已核实的回执消耗。该值在 Windows 上为空，
由驱动程序终止的运行也为空。

到达墙钟上限或你停止驱动程序时，它先要求各启动器及其进程组退出，10 秒后强制结束仍在运行的进程。在 Windows 上则立即结束整个进程树。已有证据照常写出。

退出码不能说明一次运行的结局。运行状态和首次停止只取自宿主的观察记录，没有记录时保持 `unknown`。
只有状态为 `settled`、观察者给出总额并报告 `coverage.complete`，且已结清的回执与总额一致时，审计才算完整。

## 运行清单

```sh
python tools/runtime_trials manifest demo-01 --arm B1 --out manifest.json
```

该文件采用 `os-optics.run.v1` 格式，包含运行、任务、实验臂（`B0`、`B1`、`Full`）、档案容量、光学 CPU 额度（`budget_us`）、
墙钟上限、物理核数、在途调用数、模型和计量方式。支持它的宿主通过环境变量读取文件路径，变量名由 `--manifest-env` 指定。
文件放在工作区之外，团队不会读到。

**当前启动器不读取运行清单。** 此时报告把 `manifest_delivery`、`arm_policy`、`call_limit` 等控制项标为
`unsupported`（不支持）。驱动程序改为传入最接近的 [FAREMA 分组](farema.md#实验分组)（`B0` 对应 L0，`B1` 对应 L1，
`Full` 对应 L2），这并不等于落实了实验臂的规则。
使用 `launch` 时，`--assignment` 会替换所有团队的分组。如果宿主的驱动程序提到该变量，结果为 `unknown`。
写入补充证据的控制项只是声明，不改变这一结果。命令行宿主也没有提问工具，因此 `question_does_not_stop` 在那里保持 `unknown`。

## 为真实部署定标

只在有权使用的部署上进行。以下命令会访问你的模型服务。顺序依据
[图 2 实验计划 v0.4](https://github.com/JunLin615/FAREMA/blob/c6c2d8e08f0a4a5efd7cc50a60eac694e49b867b/experiments/fig2-v0.4/calibration.md)。

两个本地模型是两次独立的操作。每次独占整个节点，有各自的试运行目录、调用记录和 `calibrate` 结果：

1. **DeepSeek v4.1 Flash**（`--deployment deepseek-v4.1-flash`）：完成下面第 2 至 7 步，直到拟采用的双队档位。
2. **Qwen-4**（`--deployment qwen-4`）：卸下第一个模型后，从头执行相同步骤。在一个模型上测得的结果不能用于另一个模型。

本工具不会启动其中任何一次，每次 `launch` 都由操作者手动执行。

两类测量分开计数：

| | 模型请求压力测试 | 光学参考周期 |
| --- | --- | --- |
| 回答的问题 | 该部署能支撑几支团队 | 哪一档运行时限和光学预算合适 |
| 计数单位 | 团队档位的轮次，预热后至少三轮 | W、C、T 的记录周期，共六个 |
| 对应步骤 | 第 4、5 步 | 第 6 步 |

压力测试的一轮不算记录周期，记录周期也不能证明档位的行为。

1. **输出计划。** `python tools/runtime_trials schedule --max-teams 3` 列出各档位、中性工作量和记录周期，不执行任何任务。
2. **记录部署。** 写明权重、精度、并行方式、上下文、输出预留、缓存与压缩设置、实际获配的设备和作业时限。
   不要把多张卡的显存相加。
3. **自行启动监控。** 逐卡记录，例如
   `nvidia-smi --query-gpu=timestamp,index,memory.used,memory.total --format=csv -l 5 > gpu.csv`。
   KV cache 占用、换出、重启和显存耗尽事件取自你的模型服务。
4. **运行一个档位。** 准备[服务商配置文件](farema.md#命令行运行)、中性任务和每队一份清单。清单使用
   `--physical-cores 4`，每队独占这些核。`--wall-limit-us` 须大于运行时限加启动时间：默认值为 300 秒，到时驱动程序会终止该团队。
   `--budget-us` 设为光学预算：默认值仅为 1 核秒。超出部分只显示，不参与判定。
   `--model-ref` 必须与调用记录中的模型名完全一致，且不能含斜杠。
   凭据留在环境变量中，用 `--pass-env` 指明变量名。

   ```sh
   python tools/runtime_trials launch --deployment deepseek-v4.1-flash --bundle ./OSO --out two-teams \
     --manifest team-1.json --manifest team-2.json --provider-patch provider.yml --pass-env MY_PROVIDER_KEY \
     --task neutral.txt
   ```

   先对各档做短时初筛：单角色、单队（4 路）、双队（8 路），三队（12 路）为可选项。初筛合格即可进入下一档，
   但不等于通过。随后只让拟采用的那一档持续覆盖整个候选运行时限 T，并重复上述峰值。预热后每队至少记录三轮，既有同步也有错开。
   每轮都包含长历史读取、并发请求、工具往返和交接恢复。
   不得为了通过而缩短历史、降低并发或删去慢样本。
5. **导入记录。** 驱动程序只能看到进程，看不到模型调用。请列出部署的每一个设备。
   所有记录使用同一时钟，即模型调用的时钟。每个 `nvidia-smi` CSV 都用 `--csv-start-us` 给出首个样本在该时钟上的时间，
   监控先启动时为负值。观察者的事件流从该次运行自己的零点计时，补充证据中的 `run_start_us` 给出该零点在模型调用时钟上的时间。
   不填时，凡需比对两个时钟的检查都保持 `unknown`。事件流用会话编号称呼各实例，补充证据中的 `actors` 把它们对应到调用记录所用的 `actor` 名称。

   ```sh
   python tools/runtime_trials report two-teams --out two-teams.json --calls calls.ndjson --resources gpu.csv --csv-start-us 0 \
     --resources service.ndjson --device gpu-0 --device gpu-1 --observation run-1.json --events run-1.ndjson \
     --extra-evidence evidence.json --run-limit-h 3
   ```

6. **记录参考周期。** 预热后以共 6 个记录周期为首选，两个搜索环境各覆盖 W、C、T 一次。若先做 4 个周期，两个环境各两个且合起来覆盖三题，
   仅作初筛（`schedule --cycles 2 --rehearsal`），不会选定预算，缺少的组合须在锁档前补齐。需要更多周期时使用 `schedule --cycles N` 和
   `calibrate --cycles-per-environment N`，N 按每个环境计。数值工作由负责计量的工具执行，本工具只读取结果。

   请按实际要同时运行的团队数记录，并在每行写明 `deployment` 和 `concurrent_teams`。`core_us` 是该周期的全部光学 CPU 用时。
   `wall_us` 是最慢队的端到端时间，含模型排队、决策、交接和工具返回。分开测量时，取数值工作与同并发模型服务的墙钟上界之和，
   不累加并发请求的服务秒数。第二个模型需要自己的记录行：重新记录，或用相同的数值工作加上它自己的服务时间。
   保留所有正常的慢周期。预热周期和受外部中断的周期标为 `recorded: false`，并在 `not_recorded` 中列出。
7. **判定。**

   ```sh
   python tools/runtime_trials calibrate --deployment deepseek-v4.1-flash --trial one-team.json --trial two-teams.json \
     --cycles cycles.ndjson --run-limit-h 3 --budget-core-h 6 --repeats 5 --runs-in cluster-node \
     --environment small-server=2 --environment cluster-node/deepseek-v4.1-flash=2 --environment cluster-node/qwen-4=2
   ```

   `--runs-in` 指明该部署在哪个环境运行，档位只采用它在那里的周期。`--environment` 逐一列出计划采用的配置，格式为
   `环境[/部署][=团队数]`，默认两队。任何一个配置的周期不足时，都不会选定预算。其他配置的周期列入 `left_out`：
   可选的第三支团队测得较慢时，不会因此延长双队的运行时限。

   所有环境和模型共用一档预算。最终选档时须像上面那样列出每个本地部署。没有列出的模型无论多慢，都只会出现在 `left_out` 中。
   只测完第一个模型时，预算仍未选定。只有当判定所用的时限和预算与统一选档一致时才给出 `net_days`，否则 `note` 说明差异。

| 档位状态 | 含义 |
| --- | --- |
| `untested` | 没有试运行，或只有合成记录 |
| `failed` | 有检查未通过，或最慢周期没有留出余量 |
| `incomplete` | 没有失败项，但缺少证据 |
| `screened` | 检查全部通过，但还缺少 `passed` 的某项条件，见 `reasons` |
| `passed` | 满足下列全部条件 |

档位通过须同时满足：

- 每队都要求 4 路同时在途，并有 4 个物理核；
- 所有团队共同工作的时间覆盖整个运行时限，且其中每个三分之一都再次达到要求的重叠。停顿超过 5 分钟即视为工作中断，
  并且每队至少有一半时间存在在途请求；
- 每个设备的资源记录都覆盖这段时间，首尾最多各缺一分钟，且每个三分之一都有样本；
- 生成报告时的 `--run-limit-h` 不小于定标时限，光学 CPU 不来自合成计量；
- 在该部署和该团队数下测得 W、C、T 三题的周期，且三个最慢周期不超过两项上限的 80%。选定预算则需要每个计划配置的周期。

**仅靠当前启动器，任何档位都不能通过。** 它只落实了少数必需的控制项，在宿主自己的记录证明其余各项之前，真实试运行的结果是
`failed`。完整审计还需要宿主 CPU，而 Windows 不提供该值。

`stable_teams` 是已通过的最大档位，前提是每个较小档位都已通过，或以完整规模（每队 4 路调用、4 个核）通过初筛。
因此单队短时初筛加双队全程运行，结果为两队。`screened_teams` 是承受住短时压力的最大档位，不代表容量。
每次试运行的 `evidence` 写明记录属于短时压力初筛（`short pressure screening`）还是覆盖整个运行时限（`whole run limit`），
`concurrency` 分别列出要求、生效和实测的并发。`limited` 表示只能运行一队。同一档位的失败记录不会被较好的记录替换。

KV cache 的增长只从最后一个样本外推到运行时限。此前已测得的部分确知没有超出容量。增长量指最低占用自记录的中间三分之一段以来的增加，因此仅在开始时填充一次的缓存不算增长。如果缓存一直增长到最后三分之一段才停止不变，而按该增长速度更长的运行会超出容量，则结论保持 `unknown`。

调整部署后，请用新名称重新定标。

## 文件

时间为单调时钟上的整数微秒，除另有说明外均采用模型调用的时钟。空值或缺少的字段表示未知，不代表零。

| 文件 | 每行或每份的内容 |
| --- | --- |
| `os-optics.model-calls.v1`（NDJSON） | 必填 `call_id`、`status`（`ok`、`error`、`dropped`、`cancelled`、`open`）和 `arrived_us`，`ok` 调用还须填 `ended_us`。可选 `logical_id`、`attempt`、`team`、`actor`、`purpose`（`work` 或 `auxiliary`）、`requested_model`、`served_model`、`run_id`、`session_id`（启动器的会话，见 `evidence.json` 的 `processes`）、`admitted_us`、`first_output_us`、`ended_us`、`finish_reason`、`input_bytes`、`input_cut`、`tools_offered`、`tools_missing`（没有缺少时为 `[]`）、`tool_calls`（回复所要求的工具调用编号）、`tool_results`（请求中带有结果的调用编号）、`markers_visible`（`mk:<团队>:<名称>`）、`synthetic` |
| `os-optics.resource-samples.v1`（NDJSON） | `at_us`、`device`（`gpu-0` 或 `host`），以及 `memory_used_bytes`、`memory_total_bytes`、`kv_used_bytes`、`kv_total_bytes`、整个服务的累计 `events`（`out_of_memory`、`service_restarts`、`kv_evictions`、`kv_recomputes`、`lost_tasks`、`model_fallbacks`）中的任意项 |
| 运行观察（JSON） | `run_id`、`status`、`first_stop`、`stop_spent_us`、`spent_us`、`wall_us`（计至首次停止）、`coverage`、`artifact_refs`，可选 `stop_evidence.at_us` 和 `interventions.human_replies` |
| 事件（NDJSON） | `run_id`、`source_id`、`at_us`、`actor`、`role`、`action`、`args`、`causes`。读取其中的 `receipt`（总额与进行中的工作）、`signal`（向用户的提问及答复）、评审的初始 `judgment`、`assign`（谁接替谁）和 `run-start`（宿主不强制哪些项目、允许几路调用） |
| 参考周期（NDJSON） | `environment`、`deployment`、`task`、`cycle`、`concurrent_teams`、`core_us`、`wall_us`、`synthetic`，以及 `recorded`（预热周期为 `false`）。`cycle` 在同一环境内不得重复，不同团队数也不例外 |
| 补充证据（JSON） | 团队（`t1` 等）对应的 `rounds`、`expect`、`handoffs`、`withheld`、`questions`、`controls`、`actors` 和 `run_start_us`，格式同演练产生的 `evidence.json`。轮次需要 `started_us` 和 `wall_us`，交接需要 `at_us`，提问需要 `asked_us` 和 `reply_sender`。事件流中的提问始终采用，其中没有的提问保持未定。各处 `markers` 都是 `mk:<团队>:<名称>` 的列表，写法须与调用记录完全一致。`withheld` 中的标记须在该团队的某次调用中出现，否则评审初见保持 `unknown`。评审在披露之后仍使用原来的 `actor` 名称 |

`finish_reason` 把 `stop`、`tool_calls`、`function_call`、`end_turn`、`tool_use` 和 `stop_sequence` 视为正常结束，把 `length`、
`max_tokens` 和 `max_output_tokens` 视为截断。其他写法一律为未知。

团队按清单顺序命名为 `t1`、`t2`、`t3`，模型调用中的 `team` 使用相同名称。

`python tools/runtime_trials observe --manifest manifest.json --observation run.json --events events.ndjson`
用回执核对一份观察记录。每次执行按最后的累计值只计一次。

模型调用记录不含消息正文。启动器输出、会话文件和工作区则包含正文。请妥善保管试运行目录，只分享检查过的内容。
