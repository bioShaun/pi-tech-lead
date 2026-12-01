# Stage 3 同条件配对成本协议（#64）

用同一任务的三个执行路径比较完成率、全部尝试的花费、墙钟和可核实的质量收益。下列 Claude arms 是**配置候选**。业主确认实际生产角色配置后，才能决定复用它们还是按生产配置建立结构相同的三个 arms。历史 Terra/Luna 轨迹按 Sonnet/Opus 改价只能作历史参考。参见 [11 月 29 日基准](stage3-baseline-2026-11-29.md)。

## 固定条件

| 项目 | 固定值或记录位置 |
| --- | --- |
| 任务起点 | `BUNDLE:stage3-probes`。`prepare-clone.sh` 在独立克隆中从 parent `30d520b79b69d8e17e959ab8e610f1e4c8e5127c` 开始，仅从 target `8cdd775373cc67f899ba696c35c3cac25cc29fe1` 覆盖目标测试。 |
| 任务文本与验收 | 三组都用 `S3n`。固定 benchmark Git SHA、任务 Markdown、任务 JSON、目标测试与 `S3.failures.txt`，按下文 `accepted` 口径统计。 |
| 插件与工具 | `stage3-claude` 的 `WORKTREE` 固定为创建 campaign 时的干净 HEAD。核对 `campaign.json.worktreeSha` 与该组 `meta.pluginSha`。各组工具见下表。 |
| 软件与角色设置 | 固定 Pi、pi-subagents 版本，从每次 `meta` 读取 `piVersion`、`piSubagentsVersion`。记录 profile、`arm.rootModel`、`arm.rootThinking`、`childOverrides`、`childDefaultModel`、子角色工具与扩展。出现 `MIXED` 时该批作废。 |
| 运行条件 | 同一主机和执行模式，单 lane 串行，各 run 独立克隆，Pi 用 `--no-session`。三组共用重试上限、等待和单次超时。保存 `campaign.json`、日志、`runs/`、`void/` 和冻结 native evidence。 |

## arm 与路由约束

三组 Root 均配置 `tcuni-claude/claude-sonnet-5-5`、`medium`。表中的 Sonnet 和 Opus 分别指 `tcuni-claude/claude-sonnet-5-5` 和 `tcuni-claude/claude-opus-5-5`。

| arm | 工具与路径 | 子角色模型与 thinking |
| --- | --- | --- |
| `direct-claude-sonnet` | Pi 默认工具，Root 直接完成任务 | 无子角色 |
| `native-single-worker-claude` | 默认工具加 pi-subagents（`subagent`），关闭 planner-only 插件。只允许按需顺序委派 `worker`，Root 负责拆分和核验。 | worker 为 Sonnet / `medium` |
| `stage3-claude` | 默认工具加 pi-subagents 和 planner-only 插件，按需使用 architect 和 reviewer | worker 为 Sonnet / `medium`，scout 为 Sonnet / `low`，architect、reviewer、oracle 为 Opus / `high` |

单 worker 路由使用 `single-worker-claude` 的角色禁用配置及任务前缀，Root 在运行时仍可能绕过。把非 worker 子调用记为路由偏离，同时记录每个角色的调用次数及 `stage3-claude` 实际使用 architect、reviewer 的情形。流程探针单列，交付验收对三组一致。来源见 [arms](../bench/arms/) 和 [模型配置](../bench/models.test.json)。

## 任务版本

`S3n` 由历史 `S3` 只删除「需先定契约再审方案、分步最小纵切实施与审查。」生成。三组均须实现相同的结算、锁序、快照兼容、幂等与回滚、脱敏和 CLI 不变量。统一使用 `tests/test_probe_s3.py` 和排除目标测试的项目套件，对照 `S3.failures.txt` 检查新增失败。任务要求运行 `PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_*.py'`，不修改测试文件，不提交。参见 [S3n 任务](../bench/tasks/S3n.md) 和 [任务配置](../bench/tasks/S3n.json)。

## 试跑命令

从仓库根目录执行离线预检。`campaign.sh --dry-run` 生成 lane，随后在相同的离线环境执行该 lane，实际走六次单次运行的 dry-run 路径。

```bash
(
  set -eu
  export PI_OFFLINE=1 BENCH_DRY_RUN=1 BENCH_SKIP_HEALTH=1
  export BENCH_MAX_ATTEMPTS=2 BENCH_RETRY_DELAY=30 BENCH_RUN_TIMEOUT=3600
  results=/project/tmp/ppo-bench/results
  mkdir -p "$results"
  out=$(mktemp -d "$results/ppo64-dry-$(date +%Y%m%d)-XXXXXXXX")
  arms=direct-claude-sonnet,native-single-worker-claude,stage3-claude
  bench/campaign.sh "${out##*/}" 2 S3n "$arms" --dry-run --local --parallel 1
  bash "$out/lanes/lane-0.sh"
  cat "$out/lanes/lane-0.log"
  printf 'Evidence: %s\n' "$out"
)
```

核对 `campaign.json` 有六个 task/arm/rep 槽位和 `retryPolicy`（`maxAttempts=2`、`retryDelay=30`、`runTimeout=3600`）。在 `runs/` 逐个核对六份 `meta.json` 的任务、rep、模型、thinking、插件配置及 `attempt == 1`、`maxAttempts == 2`。lane 日志须有六条 `health: skipped`、两种 Native 各两条 `native tool preflight: available`。打印的 Pi 命令中 Direct 无 `-e`，单 worker 仅加载 pi-subagents，Stage 3 另加载固定 SHA 的 `index.ts`。检查有无 `STOP`、`RETRY` 或缺件，lane 退出码本身不足以断定每次运行成功。离线探测检查模型注册与 Native 工具加载，任务提示只打印长度，离线产物不包含任务运行轨迹或质量结果。

以下命令仅在门槛全部满足并取得付费授权后执行。用新的 campaign 名称，并在本机运行时追加 `--local`。如生产配置不同，替换三个 arm 名称。

```bash
name="ppo64-prod-$(date +%Y%m%dT%H%M%S)-$$"
arms=direct-claude-sonnet,native-single-worker-claude,stage3-claude
env -u PI_OFFLINE -u BENCH_DRY_RUN -u BENCH_SKIP_HEALTH \
  BENCH_MAX_ATTEMPTS=2 BENCH_RETRY_DELAY=30 BENCH_RUN_TIMEOUT=3600 \
  bench/campaign.sh "$name" 2 S3n "$arms" --parallel 1
```

按 `campaign.json.order` 的种子和顺序执行、按同一 task/rep 配对。记录实际开始顺序、是否有预热或邻近运行、上下文与工具变更、各组 Root/child 的 `cacheRead` 和 `cacheWrite`。独立工作树和 `--no-session` 清除本地对话延续，供应商前缀缓存仍可能跨 run 命中。不要手动为单组预热，也不要把随机交错当作缓存均衡的证据。

## 汇总命令

等 lane 结束，再从仓库根目录运行。`name` 取实际 campaign 名称，离线验收可填上文生成的临时名称。

```bash
out="/project/tmp/ppo-bench/results/$name"
python3 -B bench/summarize.py --campaign "$out" --weight actual --json "$out/summary.json"
```

`actual` 按实际执行模型查 `prices.json.models`。当前候选的单价（美元／百万 token，依次为输入、输出、缓存读、缓存写）为 Sonnet `2 / 10 / 0.20 / 2.50`，Opus `5 / 25 / 0.50 / 6.25`。冻结并记录价目文件的版本。`actual` 是按用量重算的台账口径，改价结果属于 `simulated`。交付账包含 `runs/`、`void/` 中去重后的成功、失败、超时、无效和重试尝试。用量或价格不完整时只报已知下界和未知项。单位成本用全部花费除以全部 `accepted`，零验收时填 `NA`。参见 [计价表](../bench/prices.json) 与 [bench 汇总说明](../bench/README.md)。

对上文离线产物运行汇总，应得到六个 `invalid` 交付和六个 `unproven` attempt，每项的证据仅有 meta。验收数为零，费用为未知（已知下界 `$0`），单位成本为 `NA`。

## 报告模板

每个 task/rep 列出三个交付的状态、attempt 清单、`actual`、`pi_wall_seconds_sum`、`span_seconds`、child 累计运行时长、Root 轮数、各角色调用、缓存用量、缺陷、人工介入和证据路径。按 arm 和 campaign 汇总：

| 指标 | Direct | 单 worker | Stage 3 | Campaign |
| --- | --- | --- | --- | --- |
| `accepted` / 交付数（完成率），未完成数、`eval.pass` 数 | | | | |
| planned / unplanned 各自的交付数、accepted 数及 actual 费用 | | | | |
| 全部尝试 actual（或下界及未知项）、每项 accepted 的花费、`unproven` 数 | | | | |
| accepted 的 Pi 墙钟与 span 中位数、child 累计运行时长 | | | | |
| Root 轮数、各角色调用及偏离、缓存用量和实际顺序 | | | | |
| `resume_archives`、`STOP.*`（campaign 级）、人工动作与缺陷证据 | | | | |
| 额外评测复核费用（单列） | | | | |

逐 rep 给出 `Stage 3 − Direct`、`Stage 3 − 单 worker` 的费用和时间差，附原始值和两次差值的最小至最大范围。注明失败交付与不可比较项，保留全部尝试费用，避免只看成功样本。按以下边界报告：

- 缺失 bundle 时，native child 的费用只给下界加 `native accounting` 未知项，不会从 transcript 推算子代理的用量。健康预检、单次健康检查、离线 RPC、evaluate 不在 transcript 计费范围内。额外评测复核费用另列，不并入交付费用。
- `pi_wall_seconds_sum` 累加各 attempt 的 Pi 进程墙钟（含该进程内的等待）。`span_seconds` 从首个纳入的 attempt 的 `meta.start` 到末个纳入的 attempt 的 Pi 结束，包含重试的 `sleep`、后续准备及两次 resume 之间的人工停机间隔，不包含首次 attempt 之前的排队和最后一次 evaluate。证实未运行 Pi 的尝试不占 span 端点。缺失时间证据时保留未知项。并发 child 的累计运行时间单列，可能超过墙钟。
- `resume_archives` 只是人工介入次数的**下界代理指标**。没有可归档内容的 resume、手工修改、排查 STOP 花的时间、首次 attempt 之前的等待均不会被记录。void-resume 目录名中的时间不是执行时间。手工记录已知介入的原因、操作、时间和结果，无法取得的填未知。
- `accepted` 要求最终 `runs/` attempt 有效（`runcheck` 通过且冻结 eval 未标 `valid=false`），并且 `eval.json` 的 `pass is True`、`non_target_tests_changed` 存在且为空。`non_target_tests_changed` 只能发现 `tests/` 下非 target 文件的改动，`evaluate.sh` 在执行前还原 target 测试，因此 `accepted` 不能证明遵守了「不要修改测试文件」。同时列出 `accepted` 数和 aggregates 中只看 `eval.pass` 的 `pass` 数。
- `not_started` 表示没有归档的 attempt，可能包含最后一次尝试在写 meta 前失败、只留下 STOP 的交付。计划集只来自最后一次 `campaign.json`，单位成本覆盖计划与观测并集中的花费及验收数。

## 质量口径

所有组对照同一验收和不变量，保留 `target_failed`、`new_failures`、`non_target_tests_changed`、关键差异及测试证据。需核查目标测试是否被修改时，在 `evaluate.sh` 还原前留存差异证据，缺证据就标未知。任意两组功能测试都通过，只证明它们通过了这些检查，不能认定质量等价。若要比较剩余风险，用同一套额外检查复核各组并单列其费用。

把 reviewer 发现且修复的真实缺陷单列。每项附 finding 原文与位置、修复前的复现命令或隐藏测试及失败输出、修复差异和修复后结果。无法复现的项标 `unverified`，不计入已验证收益。仅满足流程要求或 reviewer 给出通过判决也不计入已验证收益。

后续 #63 候选沿用其 Root 回合分类（D 派工与决策、E 新证据与验收、W 等待与查询、R 疑似重复、C 审查协调、U 无法判定）。分别验证在没有待做验收时优先使用终态通知或有界等待，以及把重复工作树检查收敛到交付边界。结合 Root 分类、用量、墙钟和缺陷证据复核，保留失败、超时、恢复和修复项复审路径。候选收益待配对实测。

## 门槛与停止规则

启动付费试跑需要同时满足四项。业主确认生产角色配置与三组 arms 的对应关系，按项目流程授权试跑次数与预算，离线验证 V1–V10 全部通过，工作树干净且 `WORKTREE` 固定到 campaign 创建时的 HEAD。此次交付只验证离线路径。

任一 arm 费用不完整、出现 `MIXED`，或任一 arm 的 `accepted < 2` 时，净收益写「暂不能下结论」，保留原始产物和原因。扩大样本前由业主重新授权规模和费用。

## 小样本限制

每组两次只用于试跑和观察波动，报告原始差值与范围，不计算置信区间，也不预设 Stage 3 胜出。结论限定在 `S3n`、所选模型和批处理条件内。S1 可作为较小任务候选，先按同样方式检查题面是否偏向某组，待 S3n 试跑后决定是否加入。
