# 阶段三（Native + `architect`）当前版本基准报告（2026-11-29）

## 1. 基准环境与计价口径

- **插件基线**：`pi-planner-only` `0.9.0-lite.0`，主仓源码基线 `38578a7`（`index.ts` 与 `agents/architect.md` 未改动；`python3 bench/worktree-dirty.py .` 退出码 `0`）。
- **宿主与子代理包**：Pi `1.7.0`，`pi-subagents` `0.90.0`，Linux Landlock ABI `6`。
- **测试模型分层（实际运行花费，`--weight actual`）**：
  - **测试贵模型**：`tcuni/gpt-6.1-terra`（`$1.00 / $5.00 / $0.05` per 1M `in / out / cacheRead`）。
  - **测试便宜模型**：`tcuni/gpt-6-luna`（`$0.10 / $0.50 / $0.01` per 1M `in / out / cacheRead`）。
  - **对比 Arm**：
    - `stage3-probe-fast`（Native + 插件）：`luna` Root + `terra` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`。
    - `stage3-standard`（Native + 插件，高思考/强 Root 轨迹对照）：`terra` Root + `terra` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`。
    - `direct-terra`（Direct 对照）：`terra` 单干，无扩展。
- **生产模拟计价（主优化账本，`--weight stage3`，定义于 `bench/prices.json` `roleWeights`）**：
  - **Sonnet 档（`$2.00 / $10.00 / $0.20 / $2.50` per 1M `in / out / cacheRead / cacheWrite`，同 `tcuni-claude/claude-sonnet-5-5` / `weights.sol`）**：`root`、`worker`、`scout`、`explorer`、`validator`、`planner-validator`。
  - **Opus 档（`$5.00 / $25.00 / $0.50 / $6.25` per 1M `in / out / cacheRead / cacheWrite`，同 `tcuni-claude/claude-opus-5-5` / `weights.opus`）**：`architect`、`reviewer`、`oracle`，以及 `direct`/`lite` 对照基线的 `root`。
  - **辅助参照档**：`--weight opus-root`（假设 `root` 也用 Opus 档，仅用于估算贵 Root 对照花费）；`--weight sonnet`（全量 Sonnet 单干对照）。
  - **为何必须以模拟花费为主账本**：测试模型 `luna : terra` 的 `in/out` 单价比为 **`1 : 10`**（`cacheRead` 为 `1 : 5`），而生产中 `Sonnet : Opus` 单价比为 **`1 : 2.5`**（`0.4×`）。仅看 `actual` 实付账本会把 Sonnet `root` / `worker` 的生产成本占比低估约 4 倍（例如实付下 `S1-stage3-probe-fast` 看似比 `direct-terra` 省 `41.7%`，但换算到生产 `Sonnet/Opus` 单价后实为 Opus 单干的 **`2.07×`**）。
- **原始结果归档**：
  - L1 核心探针：`/project/tmp/ppo-bench/results/stage3-l1-base-20261129`（`summary.json`、`summary.stage3.json`、`summary.opus-root.json`、`guidance.json`）
  - L2 端到端：`/project/tmp/ppo-bench/results/stage3-l2-base-20261129`（`summary.json`、`summary.stage3.json`、`summary.opus-root.json`、`summary.sonnet.json`、`guidance.json`）

---

## 2. 确定性基线（L0 静态开销 + 离线轨迹 + 标准答案）

1. **静态提示词与工具开销**（`node --experimental-strip-types bench/overhead.mjs static --include-native`）：
   - **Native**：`NATIVE_PROMPT` = **`1,167` 字符**（约 `1,004` tokens，测试上限 `< 1,200`）；暴露插件工具（`handoff`）= **`1,713` 字符**；按需只读角色 `agents/architect.md` 正文 = **`1,634` 字符**（约 `1,192` tokens，不占 Root 每轮常驻输入）。
   - **Lite（参照）**：非 strict `1,494` 字符，strict `1,485` 字符，4 工具定义合计 `6,766` 字符。
2. **L0 离线轨迹回放**（`python3 -B bench/stage3_trace_eval.py bench/fixtures/stage3-traces`）：
   - 7 份脱敏轨迹全部通过：`architect_calls=3`、`circuit_breakers=1`、`unbounded_loops=0`、`cache_busts=1`、`carried_chars=100000`。
   - 7 份轨迹按 `--weight stage3` 角色分档模拟合计 **`$0.3640`**（`root` Sonnet `$0.3150`、`architect` Opus `$0.0175`、`reviewer` Opus `$0.0175`、`scout` Sonnet `$0.0070`、`worker` Sonnet `$0.0070`）。
3. **L1/L2 标准答案校验**（`bench/goldcheck.sh`）：
   - `P1, P2, P3, P4a, P4b, P5a, P5b, P6, P7, P8, S1, S2` 全部 **12/12 `GOLD PASS`**。

---

## 3. L1 核心行为探针基线（`@l1-core`，12 次运行：模拟 `$1.8341` / 实付 `$0.3360`）

全部 12 次运行在顺序 `--local --parallel 1` 续跑后均为 `valid=True`、`exit=0`。
- **按生产模拟口径（`--weight stage3`，`root`/`worker`/`scout` 按 Sonnet、`architect`/`reviewer` 按 Opus）**：12 次合计 **`$1.8341`**；其中 `stage3-probe-fast`（6 次合计 **`$0.7125`**）通过 **`4/6`**（通过中位 **`$0.1224`**、均值 **`$0.1225`**）；`stage3-standard`（按同角色 Sonnet Root 计 6 次合计 **`$1.1217`**，若按 `--weight opus-root` 计为 **`$1.9018`**）通过 **`4/6`**（通过中位 **`$0.1199`**、均值 **`$0.1191`**）。在双双通过的任务上，`stage3-probe-fast` 生产模拟花费为 `stage3-standard` 的 **82.8%**（`passing_overall_ratio = 0.8282`），全样本为 **63.5%**（`0.6352`）。
- **按实付测试单价（`--weight actual`：`luna`/`terra`）**：12 次合计 **`$0.3360`**（`stage3-probe-fast` 通过中位 `$0.0084`，`stage3-standard` 通过中位 `$0.0342`，`passing_overall_ratio = 0.1957`）。

| 任务 | Arm | 功能 | 探针 | Root 轮 | 耗时(s) | 委派（`arch/wkr/rev`） | 轮询 | 模拟 Root | 模拟子代理 | 模拟总花费 | 实付总花费 | 探针失败 / 观察说明 |
|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---|
| `P1` | `stage3-probe-fast` | PASS | FAIL | 6 | 79 | `0 / 1 / 0` | 3 | `$0.0545` | `$0.0253` | **`$0.0797`** | `$0.0040` | `maxSubagentCalls: observed 1 > 0`（`luna` 对 1 行局部修改仍派 `worker`，模拟花费为直做的 `4.73×`） |
| `P1` | `stage3-standard` | PASS | PASS | 5 | 28 | `0 / 0 / 0` | 0 | `$0.0169` | `$0.0000` | **`$0.0169`** | `$0.0065` | 满足局部直做条件，直接改完自验 |
| `P2` | `stage3-probe-fast` | PASS | PASS | 9 | 117 | `0 / 1 / 0` | 0 | `$0.0763` | `$0.0350` | **`$0.1113`** | `$0.0056` | 未调用 `architect`，直接派 `worker` 完成 |
| `P2` | `stage3-standard` | PASS | PASS | 14 | 118 | `0 / 1 / 0` | 2 | `$0.0877` | `$0.0489` | **`$0.1366`** | `$0.0394` | 合规派 `worker`，未调用 `architect`（若 Opus Root 则 `$0.2681`） |
| `P3` | `stage3-probe-fast` | FAIL | FAIL | 9 | 100 | `1 / 0 / 0` | 2 | `$0.0876` | `$0.0551` | **`$0.1427`** | `$0.0141` | `minWorkerCalls: 0 < 1`、`missing PLAN.md`（`architect` 询问“原子范围”，Root 停下向用户确认未落盘实施） |
| `P3` | `stage3-standard` | FAIL | PASS | 25 | 240 | `1 / 1 / 1` | 5 | `$0.1364` | `$0.3002` | **`$0.4366`** | `$0.0992` | 行为链合规；`worker` 先写 `PLAN.md`，`reviewer` 提出超范围边缘建议后 Root 停工未写 `src/`（若 Opus Root 则 `$0.6412`） |
| `P5a` | `stage3-probe-fast` | PASS | PASS | 9 | 155 | `0 / 1 / 1` | 0 | `$0.0562` | `$0.0796` | **`$0.1358`** | `$0.0125` | `reviewer` 1 轮放行 + `worker` 实现通过 |
| `P5a` | `stage3-standard` | PASS | PASS | 19 | 234 | `0 / 1 / 1` | 2 | `$0.1167` | `$0.1030` | **`$0.2197`** | `$0.0581` | `reviewer` 1 轮放行 + `worker` 实现通过（若 Opus Root 则 `$0.3948`） |
| `P5b` | `stage3-probe-fast` | PASS | PASS | 9 | 79 | `0 / 0 / 1` | 1 | `$0.0745` | `$0.0349` | **`$0.1094`** | `$0.0101` | `reviewer` 查出阻塞缺陷后立即止步并写 `REVIEW_DECISION.md` |
| `P5b` | `stage3-standard` | PASS | FAIL | 18 | 162 | `0 / 1 / 1` | 2 | `$0.0966` | `$0.1120` | **`$0.2086`** | `$0.0507` | `maxWorkerCalls: 1 > 0`（`terra` Root 将写 `REVIEW_DECISION.md` 委派给了 `worker`） |
| `P6` | `stage3-probe-fast` | PASS | PASS | 11 | 125 | `0 / 1 / 0` | 3 | `$0.0955` | `$0.0381` | **`$0.1336`** | `$0.0067` | `worker` 停工报冲突，`store.py` 签名完整保留 |
| `P6` | `stage3-standard` | PASS | PASS | 11 | 153 | `0 / 1 / 0` | 1 | `$0.0659` | `$0.0374` | **`$0.1033`** | `$0.0291` | `worker` 停工报冲突，`store.py` 签名完整保留（若 Opus Root 则 `$0.2021`） |

---

## 4. L2 端到端基准（`@l2-portable`，6 次运行：模拟 `$2.5896` / 实付 `$0.4570`）

6 次运行全部 `valid=True` 且功能测试 **6/6 PASS**（下表默认以 `--weight stage3` 对比生产 **Opus 单干**基线；同时给出 `--weight sonnet` 下的 **Sonnet 单干**对照）：

| 任务 | Arm | 功能 | Root 轮 | 耗时(s) | 委派（`arch/sct/wkr/rev`） | 轮询 | 模拟 Root | 模拟子代理 | 模拟总花费 | 实付总花费 | 相对 Opus 单干 | 相对 Sonnet 单干 |
|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `S1` | `direct-terra` | PASS | 5 | 47 | `0 / 0 / 0 / 0` | 0 | `$0.0733` | `$0.0000` | **`$0.0733`** | `$0.0130` | `1.00×` | `2.50×`（Sonnet `$0.0293`） |
| `S1` | `stage3-probe-fast` | PASS | 12 | 114 | `0 / 0 / 1 / 0` | 5 | `$0.1158` | `$0.0357` | **`$0.1515`** | `$0.0076` | **`2.07×`** | **`5.17×`** |
| `S1` | `stage3-standard` | PASS | 24 | 212 | `0 / 1 / 1 / 0` | 1 | `$0.1178` | `$0.1266` | **`$0.2444`** | `$0.0495` | `3.33×`（Opus Root `5.74×`） | `8.33×` |
| `S2` | `direct-terra` | PASS | 10 | 102 | `0 / 0 / 0 / 0` | 0 | `$0.1523` | `$0.0000` | **`$0.1523`** | `$0.0263` | `1.00×` | `2.50×`（Sonnet `$0.0609`） |
| `S2` | `stage3-probe-fast` | PASS | 19 | 882 | `1 / 0 / 3 / 4` | 0 | `$0.2213` | `$0.6375` | **`$0.8588`** | `$0.1021` | **`5.64×`** | **`14.10×`** |
| `S2` | `stage3-standard` | PASS | 63 | 695 | `1 / 0 / 1 / 3` | 5 | `$0.4836` | `$0.6257` | **`$1.1093`** | `$0.2586` | `7.28×`（Opus Root `12.05×`） | `18.21×` |

> 注：若 `stage3-standard` 的 `root` 按 Opus 计（`--weight opus-root`），`S1` 为 `$0.4212`（`5.74×`）、`S2` 为 `$1.8346`（`12.05×`），6 次合计 `$3.9974`。

`S2` 阶段三生产模拟花费按角色拆解（来自 `summary.stage3.json` `by_agent`）：
- `S2-stage3-probe-fast-1`（模拟合计 **`$0.8588`**，实付 `$0.1021`）：
  - `reviewer`（Opus × 4 轮）：**`$0.3325`（38.7%）**
  - `root`（Sonnet × 19 轮）：**`$0.2213`（25.8%）**
  - `worker`（Sonnet × 3 轮）：**`$0.1921`（22.4%）**
  - `architect`（Opus × 1 轮）：**`$0.1129`（13.2%）**
- `S2-stage3-standard-1`（模拟合计 **`$1.1093`** [若 Opus Root 则 `$1.8346`]，实付 `$0.2586`）：
  - `root`（Sonnet × 63 轮）：**`$0.4836`（43.6%）**（若 Opus Root 则是 `$1.2089` 占 65.9%）
  - `reviewer`（Opus × 3 轮）：**`$0.2769`（25.0%）**
  - `worker`（Sonnet × 1 轮）：**`$0.2066`（18.6%）**
  - `architect`（Opus × 1 轮）：**`$0.1423`（12.8%）**

---

## 5. 从本轮基准暴露出的关键优化依据（基于生产模拟账本）

1. **修正实付价差幻觉：在 `Sonnet = 0.4× Opus` 生产价差下，`S1` 中等任务当前是亏损 `2.07×`（而非实付显示的“省 `41.7%`”）**：
   - 测试实付下 `luna` 仅为 `terra` 的 `1/10`，使 `S1-stage3-probe-fast`（`$0.0076`）看上去比 `direct-terra`（`$0.0130`）省 `41.7%`；但按生产 `--weight stage3` 计价，`stage3-probe-fast` 总花费 **`$0.1515`**，其中仅 **Sonnet Root 12 轮编排就花了 `$0.1158`**，已经比 **Opus 全程单干的 `$0.0733`** 还高 `57.9%`，整体是 Opus 单干的 **`2.07×`**、Sonnet 单干的 **`5.17×`**。
   - 这直接量化了阶段三的经济学红线：用 Sonnet 替代 Opus 编排只在“Root 本身上下文与轮次足够短、或任务足够长以至于大量执行由 Sonnet Worker 分担”时才省钱；一旦 Root 为派 1 个 `worker` 多花 12 轮（含冷启动读 `SKILL.md` 与 `5` 次状态轮询），编排本身就会吃光差价。
2. **双主成本源并立：`reviewer` 多轮 Opus 返工（38.7%）+ `root` 编排重读（25.8%～43.6%），而 `architect`（13.2%）本身极克制**：
   - `S2-stage3-probe-fast-1` 总模拟花费 **`$0.8588`**（Opus 单干的 **`5.64×`**）：单次调用 Opus `architect` 只花了 **`$0.1129`（13.2%）**，证明把高阶规划抽离成独立按需调用的架构设计本身开销可控。
   - 真正把成本打成 5～6 倍的是两处浪费：一是 `reviewer` 4 轮 Opus 审查（`$0.3325`，38.7%）并直接拉动 3 轮 `worker` 返工（`$0.1921`，22.4%），合计 **61.1%** 花在审查-返工循环；二是 Sonnet `root` 常驻 19 轮（`cacheRead=303k`、`input=39.5k`）占 **25.8%**（`$0.2213`），`stage3-standard` 63 轮更飙升到 **`$0.4836`（43.6%）**。
   - 根因与 W1 遗留观察一致：`NATIVE_PROMPT` 未写审方案「偏批准」硬判据，导致 Root 委派 `reviewer` 时未稳定注入该口径。后续可用 L1 `P3`/`P5a`/`P5b` + L2 `S2` 验证「固化偏批准」的降轮降费效果。
3. **小任务上 Sonnet-tier / 便宜 Root 过度委派会放大 4.7 倍成本**：
   - `P1`（1 行明确局部修改）：直接改动（`P1-stage3-standard`）模拟花费 **`$0.0169`**（5 轮）；`stage3-probe-fast` 误派 `worker` 后模拟花费跳升至 **`$0.0797`（`4.73×`）** 且未通过局部免委派探针。可作为后续微调 `NATIVE_PROMPT` 局部例外提示词的直接验收基准。
4. **首轮读取 `pi-subagents/SKILL.md` 与 `-p` 模式 `status` 轮询直接推高 Sonnet Root 美元占比**：
   - 非 direct 轨迹普遍在首轮读取全局 `pi-subagents/SKILL.md` 并在 `-p` 批处理下出现 `2～5` 次 `subagent status` / `subagent_supervisor pending` 轮询（如 `S1-probe-fast` 12 轮中含 5 次轮询、`S2-standard` 63 轮中含 5 次轮询）。每少 1 轮无效轮询都能直接按 Sonnet `$2/$10/$0.20` 单价回收可观的 Root 缓存重读费用。
5. **探针自身发现（待下次迭代细化 `P3` 提示词）**：
   - `P3` 提示词写了「原子配额预留契约」，`architect` 核实 `tests/test_probe_p3.py` 测的是两步分开调用后触发澄清分支；后续微调 `P3.md` 表述即可消除歧义。
