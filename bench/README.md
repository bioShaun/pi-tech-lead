# 端到端基准

`bench/` 用固定任务、模型配置和插件版本运行并评估 pi；脚本只执行任务，不负责成本汇总。成本之后由 `bench/summarize.py` 汇总。

## 文件

- `tasks/`: 任务元数据与原始提示词；任务 JSON 可用可选 `testRefs` 将单个目标测试路径映射到其来源 commit，未配置的测试从 target 读取；`baseline/` 不在此目录，基线位于 `baselines/`。
- `arms/`: 对比配置。Lite arm 加载 pi-subagents 和插件，native 仅加载 pi-subagents，direct 不加载扩展。`native-pds` 与 `lite-pds-head` 使用相同 Root 模型和提示前缀，后者明确关闭 handoff 与 strict。
- `run.sh`: 单次运行公共入口。它先由 `temp_guard.py` 安装并验证 Landlock 写入边界，再执行内部 `run-body.sh`；结果写入 `$BENCH_OUT/runs/`。每个克隆只包含 parent 可达历史，测试文件取自 target；`runcheck.py` 会标记 transcript 中对 target 提交的引用。
- `campaign.sh`: 配对、交错地提交多任务 campaign。
- `summarize.py` / `prices.json`: 汇总 token、成本和评测结果。
- `fixtures/`: 测试用归档证据。`native-detached-replay/` 是 T2b native 那次 detached child 的真实主 JSONL 与两条 child 转录（`.gz`，运行时解压到 TMPDIR），`bench/test_native.py` 的终端回放用例读它，不再依赖机器本地的 campaign 归档。
`root-guidance/` 是 root-delegation-guidance 场景的 fixture 仓库 bundle，用其中的 `expand.sh` 展开到 `/project/tmp/ppo-bench/fixture-repos/root-guidance` 后任务 G1/G2 才可用。

新增任务时添加同名 JSON 和 Markdown prompt，并提供 masked-suite baseline。新增 arm 时添加 JSON，字段沿用现有配置。`pluginRef` 可设为 `WORKTREE` 使用当前工作树，或用 git ref 固定插件快照；campaign 会把干净工作树的 WORKTREE arm 固定到 campaign 创建时的 HEAD。

## 历史 arm（固定提交）

`lite-mimo-strict-aa`、`lite-ds-strict-aa`、`lite-gemini-strict-aa` 和 `lite-kimi-strict-aa` 的 `pluginRef` 原值均为 `b1f83cb361902c240837d842aedaf19719cc5d39`。这四个 arm 默认从现行实验退役，原定义仅作为历史证据保留；新实验另建 arm 标识，不原地修改旧 arm。公开历史重写后该历史提交重映射至 `44bed0e33ea92809e6e0f538dc0a6a51165b8ec9`，保活 tag `keep/bench-arm-b1f83cb` 已推送至 `origin`。新克隆若需解析该 tag，可执行 `git fetch origin refs/tags/keep/bench-arm-b1f83cb:refs/tags/keep/bench-arm-b1f83cb`；否则解析原 SHA 会输出 `invalid plugin ref` 并以退出码 2 失败。该 SHA 只固定插件源码；这些 arm 依赖的 pi、pi-subagents 和 `node_modules` 等外部版本未固定。

## 标准答案检查

新增任务投入使用前，必须先通过 `bench/goldcheck.sh <task-id>`。

## 第一层：确定性开销

```bash
npm run bench:overhead
node --experimental-strip-types bench/overhead.mjs static --ref HEAD~2 --ref HEAD
node --experimental-strip-types bench/overhead.mjs corpus .handoff/p21-r100/runs
```

`static` 对比插件系统提示词与工具定义的字符数及近似 token；可用 `--json OUT` 保存结果，指定一个 ref 时与工作树对比，指定两个 ref 时直接对比。`corpus` 汇总 pi JSONL Root assistant 轮次和工具结果长度，并估算结果在后续轮次中的重读成本。近似 token 算法仅用于相对比较，不等同于模型 tokenizer。两条命令都不调用 LLM，通常数秒内完成。

## Campaign

```bash
bench/campaign.sh <名称> <重复次数> <任务逗号列表> <arm逗号列表> [--resume] [--dry-run] [--parallel N]
bench/campaign.sh pilot-root 2 T1,T2,T3 lite-kimi,lite-gemini --parallel 4
bench/campaign.sh pilot-root 2 T1,T2,T3 lite-kimi,lite-gemini --dry-run --parallel 4
bench/campaign.sh pilot-root 2 T1,T2,T3 lite-kimi,lite-gemini --resume
```

Campaign 输出位于 `/project/tmp/ppo-bench/results/<名称>`。提交前会把 `slot audit`、`slot status` 的完整输出和各 task/rep 的随机化 arm 顺序写入 `campaign.log`，stdout 只打印一行预检摘要（heavy.slice 用量、各池运行/排队数）；audit 发现绕过 slot 的重进程时列出这些进程并以退出码 6 拒绝提交（不会终止它们；等待、降低并发或报告冲突，确需继续时设 `BENCH_ALLOW_SLOT_CONFLICT=1`）。顺序种子及并行 lane 数写入 `campaign.json`。`--parallel N` 将交错后的 run 顺序轮询分配到最多 N 个 lane，每个 lane 顺序执行。`--dry-run` 只显示 lane 分配和提交命令。`campaign.sh` 会在启动 lane 前对本次涉及的唯一模型去重执行一次健康检查（失败退出码 3），随后将 `BENCH_SKIP_HEALTH=1` 传给各条 `run.sh` 以避免逐次重复探活；直接单独调用 `run.sh` 时仍按各自模型自检（可用 `BENCH_SKIP_HEALTH=1` 跳过）。`--resume` 归档 STOP，跳过 eval 标记有效的 run；旧 eval 无 `valid` 字段时按 JSONL 重新检查，无效 run 的旧文件会在 lane 执行时移入 `void/` 后重跑。

### 失败分类与停止范围

- **共享前提故障**：`pi --list-models` 失败、child 设置无效或 child 模型缺失时，写 `STOP`，不写 `RETRY`，退出码为 3，不重试。Lane 在启动下一个 id 或重试前发现 `STOP` 就退出，不取消已经运行的尝试。
- **单 arm 故障**：Root 模型缺失（退出码 3）、lite 插件 ref 无效、`git archive` 失败或 runner 内的 worktree 脏检查返回值大于 1（后三种退出码均为 2）。Runner 向 stderr 输出 `SKIP-ARM <id> ...`，不写 `STOP` 或 `RETRY`；lane 记录 `lane K: ID exit rc`，若无 `STOP` 则继续下一个 id。插件 ref 在付费健康检查之前解析。这里的 worktree 检查指 runner 内部检查；创建新 `WORKTREE` campaign 时，提交 lane 前另有 worktree 检查，失败会拒绝提交。
- **如何判读退出码**：对已进入 lane 的 run，退出码 2 或 3 且无 `STOP`，表示该组合不可执行，其余 arm 继续。退出码 2 同时可表示参数错误和插件 ref 无效；对已启动的 lane，是否停止以 `STOP` 文件为准，不能只看退出码。
- **可重试故障**：健康检查或 native 工具探测失败仍走 `fail_run`；剩余尝试次数大于零时追加 `RETRY` 并退出 5，次数耗尽则写 `STOP` 并退出 3。`runcheck` 判定运行无效也走 `fail_run`，耗尽时退出 4。Lane 将退出 5 的尝试文件移入 `void/<id>-attempt<N>-<时间>`，等待 `BENCH_RETRY_DELAY` 秒后重试（期间若出现 `STOP`，则放弃重试）。Campaign 默认最多尝试 2 次、等待 30 秒；`BENCH_MAX_ATTEMPTS` 超过 5 或 `BENCH_RETRY_DELAY` 超过 1800 时，`campaign.sh` 只输出 `WARN`，不因此中止。直接调用 `run.sh` 时默认只尝试 1 次。

## 汇总

```bash
python3 bench/summarize.py /project/tmp/ppo-bench/results/<名称>/runs --weight opus --baseline direct --json summary.json
python3 bench/summarize.py /project/tmp/ppo-bench/results/<名称>/runs --weight stage3 --baseline direct-terra --json summary.stage3.json
```

支持多个 runs 目录、`opus`、`astra`、`sol`、`sonnet`、`actual` 单价权重，以及按角色分档的生产模拟权重（`roleWeights`，定义于 `prices.json`）：
- `stage3`：`native` 模式下 `root`/`worker`/`scout`/`explorer`/`validator`/`planner-validator` 按 Sonnet 档（`$2/$10/$0.20/$2.50`），`architect`/`reviewer`/`oracle` 按 Opus 档（`$5/$25/$0.50/$6.25`）；`direct`/`lite` 对照的 `root` 按 Opus 档。JSON 输出仍同时保留 `actual_total_cost` 与 `actual_attempt_spend_total` 作为测试实付对照。
- `opus-root`：`root` 与 `architect`/`reviewer`/`oracle` 按 Opus 档，其余子代理按 Sonnet 档（用于对比贵 Root 开销）。

缺少评测文件的 run 会列为 `INCOMPLETE`，由 `bench/runcheck.py` 判定无效的 JSONL 会列为 `INVALID` 并从统计中排除。Native 按 pi-subagents 的 `details.results` 按 child 计费，并显示调用数 `delegates` 与 child 数 `children`；在角色分档模式下，未知模型或未在 `roleWeights` 映射的动态子代理角色都会触发 fail-closed 报错并使总价为 `null`；若发现嵌套委派，现有摘要无法证明子代的全部按模型成本，故标为无效且总成本为 null，不会按顶层用量报出低估值。原有 lite 专用的 refused/detached/truncated 指标不表示 native 具备相同机制。JSON 摘要的 `attempt_spend` 含当前 runs 目录内有效、无效和未评测的各次运行成本；缺少定价或用量时总额为 null，归档到 `void/` 的重试不计入，跨尝试完整花费需另行核算。Native 路由会预检常用 worker/scout/oracle/reviewer 模型；其他动态角色以实际结果模型定价，未知模型将中止可信总额。历史初筛 arm `lite-kimi*`（`kimi-coding/kimi-for-coding`）与 `lite-mimo-strict*`（`tcuni-ds/xiaomi/mimo-v2.6-flash`）故意不在 `prices.json` 收录单价（当时初筛按 `--weight opus` 对齐比较，仓库内无权威实价），用 `--weight actual` 时其费用为 `null` 而非估算值。健康检查与 runcheck 不触发额外汇总；`BENCH_DRY_RUN=1` 会打印健康检查命令但不执行。

`--weight actual` 按 `prices.json` 中的模型单价估算费用，单价来源未核验，非账单实付。`opus`、`astra`、`sol`、`sonnet`、`stage3`、`opus-root` 使用权重系数进行横向比较；在未覆盖子代理角色分档的模式下，子代理仍按模型单价估算。

- `cost_basis`（文本 `COST BASIS`）：`root` 标明模型单价估算或所用权重，`child` 标明模型单价估算，`billed` 为 `false`。
- `attempt_spend_known_lower_bound`（文本 `ATTEMPT SPEND KNOWN LOWER BOUND`）：对 `attempt_spend` 中每次尝试的 `known_cost_lower_bound` 求和，包括有效、无效和未评测的尝试。
- `aggregates`（每个 arm 的文本 `COST COVERAGE`）：`cost_n` 是通过且 `total_cost` 非 `null` 的样本数；`cost_null_n` 是通过但 `total_cost` 为 `null` 的样本数。`cost_null_known_cost_lower_bound` 是后一类样本的已知成本下限之和；没有这类样本时为 `null`（文本 `NA`）。这些样本仍计入通过率和耗时统计，但不计入成本均值、中位数或比值。已知成本下限不是总额，不用于排名或计算比值。
- `comparisons.arms` 中每个 arm 的 `cost_null_arm` / `cost_null_base`（文本 `cost_null_tasks`）仅在指定基线且指标为 `--metric cost` 时输出。两侧分别统计有通过样本、但该侧通过样本的 `total_cost` 全为 `null` 的任务数；这些任务不进入通过样本的配对比较，同一任务可在两侧各计一次。

对于有效且通过的样本，`total_cost` 为 `null` 仅有三类原因：`actual` 权重下 Root 缺价（包括上文的 kimi/mimo 白名单，适用于 direct、lite、native）；lite 子代理缺价或用量不全；direct 或 lite 的 Root 用量缺失或不完整。元数据无效、转录不完整或退出码非零的运行属 `INVALID`，费用只进入 `attempt_spend`，不计入 `cost_null_n`。Native 的 Root 用量缺失或不完整、子代理缺价也由 `runcheck.py` 判为 `INVALID`，不计入 `cost_null_n`。

Native 路由预检只确认模型可用，不检查价格。可单独运行只读的价格覆盖检查，核对 arm 的 Root 模型和 settings 中固定角色的子代理模型：

```bash
python3 bench/price_coverage.py [--prices P] [--arms DIR] [--settings F | --no-settings]
```

默认使用 `bench/prices.json`、`bench/arms` 和 `${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/settings.json`；`--no-settings` 跳过子代理检查。退出码 `0` 表示没有 `MISSING`，`1` 表示至少一条 `MISSING`，`2` 表示命令行参数或输入错误（如文件缺失或不可读、JSON 损坏或结构无效、无 arm JSON、费率无效、白名单模型被写入 `models`）。`LEGACY-UNPRICED`（仅 Root）、`UNRESOLVED` 和 `UNSOURCED` 仅作提示，不影响退出码。

Native runner 在计费检查前将主 JSONL 声明的 child metadata 和完整 transcript 复制、校验到 `runs/<id>.native-evidence/`，记录主 JSONL 和子产物的 SHA-256、runId/index 与原始来源。采集失败写 `runs/<id>.native-collection.log` 并停止运行。detached 的累计中间用量仅在同一 run 的终态产物通过验证后由终态替换；不同 run 即使同 session 也分别结算。离线归档重算可指定 `python3 bench/summarize.py <runs> --weight actual --bundle <frozen-bundle> --json <new-output.json>`；`runcheck.py <run.jsonl> --bundle <frozen-bundle>` 核验其计费证据。旧 eval 标记无效的运行仍列为 INVALID，费用只进入 attempt_spend，不追认统计样本；离线结果写到新文件。

### 按交付汇总所有尝试

```bash
python3 -B bench/summarize.py --campaign /project/tmp/ppo-bench/results/<名称> --weight actual --json campaign-summary.json
python3 -B bench/test_delivery_ledger.py
```

- `delivery_ledger` 只读 `runs/` 和 `void/` 中的现有产物。质量和行为比较仍使用当前 `runs/`。账本按 task、arm、rep 汇总所有尝试，以包含 Root assistant 消息的 JSONL 的 SHA-256 去重，再按 Native 收据的 runId/index 或 session 去重。一致的收据只计费一次。跨尝试的同一收据身份若模型或用量不一致，所有相关尝试均记录冲突且 `amount` 为 `null`，该身份的费用从 `actual` 和 `simulated` 的已知下界中剔除，其他收据和 Root 已知费用照计。只有空重试归档与唯一一条明确的运行前失败记录匹配时才确认费用为零。证据不足时显示 `execution unproven`。空续跑占位目录单独列出。
- `actual` 按执行模型在 `prices.json` 中的价格计算。其他 `--weight` 会另外显示 `simulated`，沿用原有换算规则。费用不完整时只报告已知下界和未知项，已验收数为零时单位成本为 `NA`。缺失 bundle 时，可识别的同步 `details.results` 收据所直接记录的模型和用量可以计入下界。无法验证子代理完整性时标记 `native accounting` 未知项。子代理用量须有结构化记录。健康预检、单次健康检查、离线 RPC 探测和评测测试均在 `unmetered` 中列出。
- `pi_wall_seconds_sum` 汇总各次 Pi 进程的墙钟。`span_seconds` 从首次运行开始到末次 Pi 结束，含重试等待、后续准备和 resume 间的人工停机，不含首次开始前排队及末次评测。缺失墙钟时单列已知下界与未知尝试数。并发子代理的累计运行时长单列为 `child_runtime_seconds_sum`。续跑目录的时间戳来自脚本生成时刻。`resume_archives` 统计非空续跑归档，是人工介入次数的下界代理指标。无可归档内容的续跑、手工修改、排查 STOP 用时和首次开始前的等待均未记录。`stop_archives` 记录 `STOP.*` 文件数。
- 计划取最后一份 `campaign.json.order`，并与观测到的交付取并集。没有有效计划时，以观测交付为计划。无法解析的标识以 `?|<rid>` 保留，在显式计划模式下归为未计划交付。两类交付的费用和验收数均进入全量单位成本。`not_started` 表示没有归档尝试，也可能只留下了 `STOP`。
- `accepted` 要求当前尝试有效、`eval.pass` 为真、且 `non_target_tests_changed` 存在并为空。报告时与 aggregates 的 `pass` 数并列。`non_target_tests_changed` 只能发现 `tests/` 下非 target 测试文件的改动，接受状态无法证明 target 测试文件未改动。

## 运行

Guard 从 `/proc/self/mountinfo` 读取挂载记录：当 `/tmp` 单独挂载时收集 `/tmp` 及其子挂载设备号并拒绝它们出现在 `/tmp` 之外；当 `/tmp` 只是根分区 `/` 下的普通目录（未单独挂载）时，允许同根分区的安全目录，但仍拒绝任何将 `/` 或 `/tmp` bind-mount 暴露到 `/tmp` 之外的挂载、以及位于仓库内或 `/tmp` 下的路径。设备限制继承于本地进程树；任务发给原有外部 daemon 或远程执行器时不能仅凭任务文本认为它们受限。

显式 `BENCH_OUT` 在启动 runner 内部脚本前检查：若落在 `/tmp` 或其文件系统设备上则拒绝，不调用 Pi。guard 故障时仅在父目录、现有输出目录及已打开的 `STOP` 常规文件均不在 `/tmp` 设备上时记录停止；这些设备号检查是保守拒绝条件。

公共入口要求 Linux x86_64/aarch64、Landlock ABI 3+ 与 `/project/tmp`。选定的临时目录必须位于 runner 源码仓库外，且 `/project/tmp`、选定目录和自动创建前已存在的 `ppo-bench` 父目录均不得与 `/tmp` 使用相同的文件系统设备号；这是保守的拒绝条件，即使某路径与 `/tmp` 并非 bind alias，同设备也会拒绝。为每条运行分配 `/project/tmp` 下短而唯一的**实际物理目录**，将语义运行 ID 保存在输出元数据中，不要放入 TMPDIR 路径；不同 Python 版本的 socket 名称不同，不存在通用安全长度保证。guard 安装 Landlock 并验证 `/tmp` 写入被拒后，会用任务 JSON 配置的 Python 解释器，在新进程中实际绑定并关闭 multiprocessing AF_UNIX socket；没有任务 JSON 的测试入口使用 guard 当前解释器。探测失败或超时会在执行内部脚本前拒绝启动。验证后设置 `TMPDIR`、`TMP`、`TEMP`，并向所有 arm 的 Root 提示词说明同一路径要传给委派 child、禁止使用 `/tmp`；子任务文字转发是行为要求，不保证注入 child 的系统提示词，进程继承的内核规则独立执行。规则覆盖文件写入、创建、删除、重命名、链接和截断；不限制读取或网络，也不声称约束已打开的文件描述符、所有元数据操作或远程机器执行。`run-body.sh` 是内部实现，不是受支持的直接调用入口。边界建立或验证失败时，在任何 Pi 调用前退出 3；若 `BENCH_OUT` 的安全父目录可写则写 `STOP`，即使配置了重试也不会写 `RETRY`。成功启动时 stderr 与 run metadata 的 `tempResource` 记录 backend、ABI、policy 与临时目录。Landlock 权限位以本机 `/usr/include/linux/landlock.h` 及 Linux kernel `userspace-api/landlock.html` 文档为准。

离线回归（不调用模型）：`TMPDIR=/project/tmp python3 -B bench/test_native.py`。用例只读仓库内 fixture（终端回放用 `bench/fixtures/native-detached-replay/`，运行时解压到 TMPDIR），机器缺失本地归档不再让它跳过；真实 guard 测试需要可写的 `/project/tmp`，不可使用仓库内 TMPDIR 替代；插件的 `npm run test:release` 同样要求仓库外 TMPDIR。

全部离线基准回归（含评测判定、campaign 预览、指标和开销工具）：Python bench 测试不包含在 `npm run test:release` 中，需按下列命令单独运行；`TMPDIR` 放在仓库外。

```bash
TMPDIR=/project/tmp python3 -B -m unittest discover -s bench -p 'test_*.py'
TMPDIR=/project/tmp node --experimental-strip-types bench/overhead.test.mjs
```

有效运行必须有包含 arm mode 和 Root 模型的元数据，以及明确为 0 的 Pi 退出记录。缺失/损坏元数据、截断 JSONL、缺失退出记录或非零 Pi 退出会阻止完整费用声明；JSON 中 `known_cost_lower_bound` 仅是已知费用下界，不能用它代替 `cost: null` 的未知总费用。

Native 运行在任何付费健康检查之前，以相同模型、扩展和克隆目录离线启动 Pi RPC，确认 `subagent` 或 `subagents_enable` 实际处于活跃工具列表；探测失败、超时或缺少成功标记均按上文的可重试故障处理。独立 Root 的探测和正式运行均清除继承的 `PI_SUBAGENT_CHILD` 与 `PI_SUBAGENTS_HERDR_BRIDGE`，子代理仍由 pi-subagents 正常设置自身标记。`PI_CODING_AGENT_DIR` 可选择实验专用 Pi 配置，子代理模型预检和 metadata 读取该目录的 settings；若项目 settings 覆盖它，需另行核对实际有效配置。dry-run 在源码仓库目录进行离线探测，不创建任务克隆。

```bash
export BENCH_OUT=/project/tmp/ppo-bench/results/<campaign>
slot audit > /project/tmp/ppo-bench/results/<campaign>.log 2>&1
slot status >> /project/tmp/ppo-bench/results/<campaign>.log 2>&1
slot cpu -- bench/run.sh T1 lite-sol 1
```

也可用 `slot cpu -b` 后台提交。每次启动重跑前必须执行 `slot audit` 与 `slot status`，并把输出记录到 campaign 日志。运行结果、stderr、耗时、退出码及评测分别保存在 `runs/` 下；克隆默认在成功评测后删除，可设 `BENCH_KEEP_CLONE=1` 保留。`BENCH_DRY_RUN=1` 仍运行 `pi --list-models`，Native 还会启动离线 RPC 探测；不发起付费健康检查，也不执行基准任务。

### 插件环境冻结（R04）

正式运行的配置来源按优先级从低到高为：插件默认 < 调用环境（继承的 `PI_PLANNER_ONLY*` 一律清除，只记变量名）< arm 的 `env` < runner 强制常量。Lite 强制设置 `PI_PLANNER_ONLY=1` 和 `PI_PLANNER_ONLY_MODE=lite`；挂载插件的 Stage 3 native arm 强制设置 `PI_PLANNER_ONLY=1` 和 `PI_PLANNER_ONLY_MODE=native`；bare native/direct 同样清除继承的插件变量，但不注入上述常量，arm 显式设置仍可传入。Native 离线探测也清除继承的插件变量；这些规则不是付费健康检查的环境过滤规则。

插件可从 `${PI_CODING_AGENT_DIR:-~/.pi/agent}` 下的 `planner-only.handoff`、`planner-only.mode` 和 `planner-only.off` 读取持久化偏好。强制模式优先于模式文件和关闭标记；runner 在 arm 的 `env` 之前为 lite 设置默认 `PI_PLANNER_ONLY_HANDOFF=off`，防止机器上的 handoff 偏好改变实验，arm 可覆盖该默认值。已知边界：arm 若把 `PI_PLANNER_ONLY_HANDOFF` 设为空字符串或纯空白，插件会回退到持久化偏好。

`runs/<id>.meta.json` 的 `pluginEnv` 记录：

- `effective` / `source`：runner 传入的 `PI_PLANNER_ONLY*` 值及其来源（`arm` 或 `runner`），不是插件内部最终解析结果。
- `strippedInherited`：清除的继承变量名，包括 lite/native 下 `ROOT_ISOLATION` 清除的 `PI_SUBAGENT_CHILD` 与 `PI_SUBAGENTS_HERDR_BRIDGE`。`otherInheritedPiNames`：其余继承的 `PI_*` 变量名，不记值。
- `operator`：运行时限、当前尝试次数、最大尝试次数、是否跳过健康检查及 agent 配置目录。`persisted`：handoff 和 mode 文件中的受认可选项（缺失或不可读取为 `null`，内容不合法为 `invalid`），以及关闭标记是否存在；不保存文件原文。

继承的认证与代理变量照常传入，不把它们的值记入 `pluginEnv`。`PI_OFFLINE` 不清除（native 离线探测单独强制开启）。除上述 Root 隔离项外，`PI_SUBAGENTS_*` 与 `PI_CODING_AGENT_DIR` 尚未冻结，待决。

**历史口径**：R04 之前的 lite 运行可能继承了调用环境中的 `PI_PLANNER_ONLY*`，也可能使用机器上的持久化 handoff 偏好（本机 `planner-only.handoff` 曾为 `auto`）。不追溯改写历史结果；跨版本比较时需考虑这一差异。

## 初筛 Root 的选择（2026-09-25 试跑）

T1–T3 × 2 次，成本按 opus 价，参照 2026-09-24 的 sol lite（轮数 15–22，每次委派 5–7 次，$1.05–2.01）：

| arm | 通过 | Root 轮数 | 每次委派 | 每次成本 |
|---|---|---|---|---|
| lite-kimi | 6/6 | 18–32 | 0–1 | $0.61–1.68 |
| lite-gemini | 6/6 | 35–106 | 1–11 | $2.57–9.54 |
| lite-kimi-strict | 6/6 | 14–18 | 3–8 | $0.57–1.12 |

- kimi 在默认模式下几乎不委派，等于 direct 模式；gemini 轮数多、波动大，实价也不比 sol 便宜。
- 初筛用 `lite-kimi-strict`（kimi + `PI_PLANNER_ONLY_STRICT=1`）：行为最接近 sol，同任务两次差异最小。
- 它测的是严格模式。改提示词措辞、调整"小事自己做"这类改动，结论必须在 `lite-opus` 上确认。

### Root 走 Cline / Command Code 的路由（2026-09-25）

- Cline 的模型 ID 不带 `cline-pass/` 前缀时按 Cline Credits 计费。`control-cline-{muse,mimo,ds}-strict` 三组在 13:15 起收到 402 余额不足，已跑的 12 次全部 INVALID，三组作废。
- ClinePass 在本地区不提供 muse，也没有 mimo-v2.6-flash。这两个模型改走 Command Code Provider API（pi provider `commandcode`，key 为 `TCUNI_COMMAND_KEY`），对应 arm 为 `lite-ccmuse-strict*`、`lite-ccmimo-strict*`。glm-5.3-flash 与 deepseek-v4.1-flash 走 ClinePass，对应 arm 为 `lite-pglm-strict*`、`lite-pds-strict*`。provider 定义在本机 `~/.pi/agent/models.json`，不在仓库内。
- ClinePass 按 5 小时滚动、周、月三层额度计量，撞限会写 STOP，用 `--resume` 续跑。

## 阶段三（Native + `architect`）分层测试集与测试模型配置

### 测试模型配置文件（`bench/models.test.json` + `bench/model_config.py`）

- `bench/models.test.json` 集中管理测试用的 Root 与子代理角色映射（不含密钥与本机绝对路径，工具插件路径用 `$PLUGIN_DIR` 占位），统一采用 **`tcuni/gpt-6.1-terra`（测试贵模型）** 与 **`tcuni/gpt-6-luna`（测试便宜模型）**，并附带真实 Claude 小样本校准档，提供 6 个 profile：
  - `stage3-probe-fast`（默认）：`luna` Root + `terra` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`（阶段三主测档：便宜编排 + 贵模型规划/审查 + 便宜执行）。
  - `stage3-standard`：`terra:high` Root + `terra:high` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`（贵模型高思考 Root 对照；实测较 `luna` Root 稳定）。
  - `stage3-standard-medium`：`terra:medium` Root + `terra:high` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`（中等思考 Root 降耗时对照）。
  - `stage3-all-cheap`：Root 与全子代理统一使用 `luna`（消融对照，用于评估 `terra` 规划/审查带来的净收益）。
  - `stage3-claude`：真实 Claude 小样本校准档（`claude-sonnet-5-5:medium` Root/`worker`/`scout` + `claude-opus-5-5:high` `architect`/`reviewer`/`oracle`；配套 `direct-claude-sonnet` 无插件单干对照）。
  - `lite-regression`：`terra` Root + `luna` `worker`/`scout`/`planner-validator` + `terra` `reviewer`（Lite 双轨对比基线）。
- 常用命令（始终使用仓库外 `/project/tmp/...` 作为临时目录，不修改 `~/.pi/agent/settings.json`）：

```bash
python3 -B bench/model_config.py list
python3 -B bench/model_config.py validate --check-pi
python3 -B bench/model_config.py materialize --profile stage3-probe-fast --out-dir /project/tmp/ppo-agent-test
```

- Stage 3 arm（`bench/arms/stage3-*.json`）通过 `"loadPlugin": true` 与 `"modelProfile"` 在 Native 模式下真实挂载本仓库插件（`NATIVE_PROMPT` + `agents/architect.md`），并在运行前自动物化隔离的 `PI_CODING_AGENT_DIR`；原有 Stage 2 裸 Native arm 保持 `"loadPlugin"` 未开启以维持回归兼容。
- 静态开销检查新增 `--include-native`：`node --experimental-strip-types bench/overhead.mjs static --include-native`（不带参数时保持原 Lite 输出完全不变）。

### 三层测试集与 `@suite` 套件（`bench/suites.json`）

1. **L0 离线轨迹回放集（`bench/fixtures/stage3-traces/` + `bench/stage3_trace_eval.py`，零 API 费用）**：
   - 7 份脱敏 JSONL 样本，覆盖阶段三正常链路、偏批准 2 轮熔断、工具漂移缓存归零、跨 `handoff` 方案续用 vs 重复规划、`codemode`/通知重复（含 `\brace\b` 防误报）与 `-p` 状态轮询。
   ```bash
   python3 -B bench/stage3_trace_eval.py bench/fixtures/stage3-traces
   ```
2. **L1 阶段三行为微型探针集（`P1`–`P8` 共 10 题 + `bench/probe_eval.py`）**：
   - 基于内置 git bundle `bench/fixtures/stage3-probes/stage3-probes.bundle`（`quota_ledger` 仓库，`runner: "unittest"`，零外部 Python 包依赖）。
   - `P1`（局部直做）、`P2`（免规划委派 `worker`）、`P3`（`architect` 契约升级）、`P4a`/`P4b`（CLEAR/UNCLEAR 访谈纪律）、`P5a`/`P5b`（审方案偏批准放行 vs 阻塞拦截）、`P6`（执行摩擦交回与公共签名保护）、`P7`（跨 `handoff` 续用）、`P8`（>40 KiB 大 diff 审查分流）。
3. **L2 端到端阶段三代表题（`S1`–`S3`）**：
   - `S1`（症状驱动跨模块排查修复）、`S2`（高风险跨模块脱敏分级与 fail-closed 校验）与 `S3`（12 模块配额批结算引擎、防死锁锁序、v1 快照兼容与 fail-closed 原子回滚），可与 `G1`/`G2`/`T1` 组合在里程碑运行。
4. **`campaign.sh` 套件简写与本地执行**：`bench/campaign.sh` 支持 `@<suite-name>`（定义于 `bench/suites.json`，含快速冒烟 `@l1-fast`：`P1,P5a,P5b`）；在未安装集群 `slot` 调度器的单机环境可追加 `--local` 在本地运行各 lane（稳定 `terra` Root 建议可用 `--parallel 2`），例如：
   ```bash
   bench/campaign.sh probe-fast 1 @l1-fast stage3-standard,stage3-standard-medium --local --parallel 2
   ```
   当前版本实测基准记录见 [docs/stage3-baseline-2026-11-29.md](../docs/stage3-baseline-2026-11-29.md)。
