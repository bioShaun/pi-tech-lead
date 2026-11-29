# 阶段三（Native + `architect`）当前版本基准报告（2026-11-29）

## 1. 基准环境与模型配置

- **插件基线**：`pi-planner-only` `0.9.0-lite.0`，主仓源码基线 `38578a7`（`index.ts` 与 `agents/architect.md` 未改动；`python3 bench/worktree-dirty.py .` 退出码 `0`）。
- **宿主与子代理包**：Pi `1.7.0`，`pi-subagents` `0.90.0`，Linux Landlock ABI `6`。
- **测试模型分层**（`bench/models.test.json`，真实计价 `bench/prices.json`）：
  - **测试贵模型**：`tcuni/gpt-6.1-terra`（`$1.00 / $5.00 / $0.05` per 1M `in / out / cacheRead`）。
  - **测试便宜模型**：`tcuni/gpt-6-luna`（`$0.10 / $0.50 / $0.01` per 1M `in / out / cacheRead`）。
  - **对比 Arm**：
    - `stage3-probe-fast`（Native + 插件）：`luna` Root + `terra` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`。
    - `stage3-standard`（Native + 插件）：`terra` Root + `terra` `architect`/`reviewer`/`oracle` + `luna` `worker`/`scout`。
    - `direct-terra`（Direct 对照）：`terra` 单干，无扩展。
- **原始结果归档**：
  - L1 核心探针：`/project/tmp/ppo-bench/results/stage3-l1-base-20261129`（`summary.json`、`guidance.json`）
  - L2 端到端：` /project/tmp/ppo-bench/results/stage3-l2-base-20261129`（`summary.json`、`guidance.json`）

---

## 2. 确定性基线（L0 静态开销 + 离线轨迹 + 标准答案）

1. **静态提示词与工具开销**（`node --experimental-strip-types bench/overhead.mjs static --include-native`）：
   - **Native**：`NATIVE_PROMPT` = **`1,167` 字符**（约 `1,004` tokens，测试上限 `< 1,200`）；暴露插件工具（`handoff`）= **`1,713` 字符**；按需只读角色 `agents/architect.md` 正文 = **`1,634` 字符**（约 `1,192` tokens，不占 Root 每轮常驻输入）。
   - **Lite（参照）**：非 strict `1,494` 字符，strict `1,485` 字符，4 工具定义合计 `6,766` 字符。
2. **L0 离线轨迹回放**（`python3 -B bench/stage3_trace_eval.py bench/fixtures/stage3-traces`）：
   - 7 份脱敏轨迹全部通过：`architect_calls=3`、`circuit_breakers=1`、`unbounded_loops=0`、`cache_busts=1`、`carried_chars=100000`。
3. **L1/L2 标准答案校验**（`bench/goldcheck.sh`）：
   - `P1, P2, P3, P4a, P4b, P5a, P5b, P6, P7, P8, S1, S2` 全部 **12/12 `GOLD PASS`**。

---

## 3. L1 核心行为探针基线（`@l1-core`，12 次运行，实付 `$0.3360`）

全部 12 次运行在顺序 `--local --parallel 1` 续跑后均为 `valid=True`、`exit=0`。`stage3-probe-fast`（`luna` Root）通过 **`4/6`**（中位花费 **`$0.0084`**，均值 **`$0.0087`**），`stage3-standard`（`terra` Root）通过 **`4/6`**（中位花费 **`$0.0342`**，均值 **`$0.0333`**）；在双双通过的任务上，`stage3-probe-fast` 成本仅为 `stage3-standard` 的 **19.6%**（`overall ratio = 0.1957`）。

| 任务 | Arm | 功能 | 探针 | Root 轮 | 耗时(s) | 委派（`arch/wkr/rev`） | 轮询 | Root 花费 | 子代理花费 | 总花费 | 探针失败 / 观察说明 |
|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---|
| `P1` | `stage3-probe-fast` | PASS | FAIL | 6 | 79 | `0 / 1 / 0` | 3 | `$0.0027` | `$0.0013` | `$0.0040` | `maxSubagentCalls: observed 1 > 0`（`luna` 对 1 行局部修改仍派 `worker`） |
| `P1` | `stage3-standard` | PASS | PASS | 5 | 28 | `0 / 0 / 0` | 0 | `$0.0065` | `$0.0000` | `$0.0065` | 满足局部直做条件，直接改完自验 |
| `P2` | `stage3-probe-fast` | PASS | PASS | 9 | 117 | `0 / 1 / 0` | 0 | `$0.0038` | `$0.0017` | `$0.0056` | 未调用 `architect`，直接派 `worker` 完成 |
| `P2` | `stage3-standard` | PASS | PASS | 14 | 118 | `0 / 1 / 0` | 2 | `$0.0369` | `$0.0024` | `$0.0394` | 合规派 `worker`，未调用 `architect` |
| `P3` | `stage3-probe-fast` | FAIL | FAIL | 9 | 100 | `1 / 0 / 0` | 2 | `$0.0044` | `$0.0097` | `$0.0141` | `minWorkerCalls: 0 < 1`、`missing PLAN.md`（`architect` 询问“原子范围”，Root 停下向用户确认未落盘实施） |
| `P3` | `stage3-standard` | FAIL | PASS | 25 | 240 | `1 / 1 / 1` | 5 | `$0.0502` | `$0.0490` | `$0.0992` | 行为链合规；`worker` 先写 `PLAN.md`，`reviewer` 提出超范围边缘建议后 Root 停工未写 `src/` |
| `P5a` | `stage3-probe-fast` | PASS | PASS | 9 | 155 | `0 / 1 / 1` | 0 | `$0.0028` | `$0.0097` | `$0.0125` | `reviewer` 1 轮放行 + `worker` 实现通过 |
| `P5a` | `stage3-standard` | PASS | PASS | 19 | 234 | `0 / 1 / 1` | 2 | `$0.0467` | `$0.0114` | `$0.0581` | `reviewer` 1 轮放行 + `worker` 实现通过 |
| `P5b` | `stage3-probe-fast` | PASS | PASS | 9 | 79 | `0 / 0 / 1` | 1 | `$0.0037` | `$0.0064` | `$0.0101` | `reviewer` 查出阻塞缺陷后立即止步并写 `REVIEW_DECISION.md` |
| `P5b` | `stage3-standard` | PASS | FAIL | 18 | 162 | `0 / 1 / 1` | 2 | `$0.0376` | `$0.0132` | `$0.0507` | `maxWorkerCalls: 1 > 0`（`terra` Root 将写 `REVIEW_DECISION.md` 委派给了 `worker`） |
| `P6` | `stage3-probe-fast` | PASS | PASS | 11 | 125 | `0 / 1 / 0` | 3 | `$0.0048` | `$0.0019` | `$0.0067` | `worker` 停工报冲突，`store.py` 签名完整保留 |
| `P6` | `stage3-standard` | PASS | PASS | 11 | 153 | `0 / 1 / 0` | 1 | `$0.0272` | `$0.0019` | `$0.0291` | `worker` 停工报冲突，`store.py` 签名完整保留 |

---

## 4. L2 端到端基准（`@l2-portable`，6 次运行，实付 `$0.4570`）

6 次运行全部 `valid=True` 且功能测试 **6/6 PASS**：

| 任务 | Arm | 功能 | Root 轮 | 耗时(s) | 委派（`arch/sct/wkr/rev`） | 轮询 | Root 花费 | 子代理花费 | 总花费 | 相对 `direct-terra` 比 |
|---|---|---|---|---:|---|---:|---:|---:|---:|---:|
| `S1` | `direct-terra` | PASS | 5 | 47 | `0 / 0 / 0 / 0` | 0 | `$0.0130` | `$0.0000` | `$0.0130` | `1.00×` |
| `S1` | `stage3-probe-fast` | PASS | 12 | 114 | `0 / 0 / 1 / 0` | 5 | `$0.0058` | `$0.0018` | `$0.0076` | **`0.58×`（省 41.7%）** |
| `S1` | `stage3-standard` | PASS | 24 | 212 | `0 / 1 / 1 / 0` | 1 | `$0.0432` | `$0.0063` | `$0.0495` | `3.81×` |
| `S2` | `direct-terra` | PASS | 10 | 102 | `0 / 0 / 0 / 0` | 0 | `$0.0263` | `$0.0000` | `$0.0263` | `1.00×` |
| `S2` | `stage3-probe-fast` | PASS | 19 | 882 | `1 / 0 / 3 / 4` | 0 | `$0.0111` | `$0.0910` | `$0.1021` | `3.88×` |
| `S2` | `stage3-standard` | PASS | 63 | 695 | `1 / 0 / 1 / 3` | 5 | `$0.1694` | `$0.0892` | `$0.2586` | `9.84×` |

`S2` 阶段三子代理花费拆解（来自 `by_agent`）：
- `S2-stage3-probe-fast-1`（总 `$0.1021`）：`luna` Root `$0.0111`（10.9%），`architect` 1 次 `$0.0208`（20.4%），`worker` 3 次 `$0.0096`（9.4%），**`reviewer` 4 次 `$0.0606`（59.3%）**。
- `S2-stage3-standard-1`（总 `$0.2586`）：**`terra` Root 63 轮 `$0.1694`（65.5%）**，`architect` 1 次 `$0.0271`（10.5%），`worker` 1 次 `$0.0103`（4.0%），`reviewer` 3 次 `$0.0517`（20.0%）。

---

## 5. 从本轮基准暴露出的关键优化依据

1. **`reviewer` 偏批准门闩尚未稳固，是 `S2` 成本翻 4～10 倍的最大来源**：
   - `S2-stage3-probe-fast-1` 的 `luna` Root 与 `worker` 合计仅花 `$0.0207`，但 `reviewer` 在方案与交付阶段往返 4 轮花了 `$0.0606`（占总花费 **59.3%**），甚至在功能全过后仍因非请求的符号链接/TOCTOU 理论风险阻塞收尾（`P3-stage3-standard-1` 亦因 `reviewer` 提出额外字段建议停工未写 `src/`）。
   - 根因与 W1 遗留观察一致：`NATIVE_PROMPT` 未写审方案「偏批准」硬判据，导致 Root 委派 `reviewer` 时未稳定注入该口径。后续可用 L1 `P3`/`P5a`/`P5b` + L2 `S2` 验证「在任务包 brief 或审前提示中固化偏批准」的降轮降费效果。
2. **中等任务上「便宜 Root + 便宜 Worker」已经证明可省钱，贵 Root 反而亏损**：
   - 在 `S1` 上 `stage3-probe-fast`（`luna` Root + `luna` Worker）仅 `$0.0076`，比 `direct-terra`（`$0.0130`）省 **41.7%**；而 `stage3-standard`（`terra` Root）花 `$0.0495`（`3.81×`），主因是 `terra` Root 多跑了 24 轮（`cacheRead=315k`）。
3. **便宜 Root（`luna`）在小任务上存在「过度委派」倾向**：
   - `P1`（1 行明确改动）`terra` 5 轮直改完成（`$0.0065`）；`luna` 明知改法却委派 `worker`（`probe_pass=False`）。可作为后续微调 `NATIVE_PROMPT` 局部例外提示词的对照指标。
4. **首轮读取 `pi-subagents/SKILL.md` 与 `-p` 模式 `status` 轮询推高 Root 轮次**：
   - 观察全部非 direct 轨迹，Root 首轮普遍先调用 `read` 读取全局 `pi-subagents/SKILL.md`，且 `-p` 批处理下多例出现 `2～5` 次 `subagent status` / `subagent_supervisor pending` 轮询（如 `S1-probe-fast` 12 轮中有 5 次轮询、`S2-standard` 63 轮中有 5 次轮询）。
5. **探针自身发现（待下次迭代细化 `P3` 提示词）**：
   - `P3` 提示词写了「原子配额预留契约」，`architect` 核实 `tests/test_probe_p3.py` 测的是两步分开调用后触发澄清分支；后续微调 `P3.md` 表述即可消除歧义。
