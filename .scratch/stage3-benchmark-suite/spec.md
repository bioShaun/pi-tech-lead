# 阶段三测试集与测试模型配置规格说明

日期：2026-11-29
基线：`main` `38578a7`
状态：已完成

## 1. 目标与 §0 准入依据

为阶段三（Native + `architect` 分离规划与编排）后续提示词调优、模型换档评估、上下文降噪与双轨收敛评估提供可复现、低成本、分层的评测依据，同时新增独立且无密钥的测试模型配置文件 `bench/models.test.json`。

- **§0 约束**：所有改动完全位于 `bench/` 与 `.scratch/stage3-benchmark-suite/`，**零修改**插件运行时代码（`index.ts`、`agents/architect.md`、`package.json` `files` 均不变），`NATIVE_PROMPT` 保持 `1,167` 字符，Root 每轮常驻系统提示词增量为 `0`。
- **安全与隔离边界**：测试模型配置不包含密钥或本机绝对路径，通过 `bench/model_config.py materialize` 在 `/project/tmp/...` 临时生成隔离的 `PI_CODING_AGENT_DIR`（仅软链 `models.json`/`auth.json`/`models-store.json`），绝不写入 `/tmp` 或修改 `~/.pi/agent/settings.json`。

## 2. 测试模型配置（`bench/models.test.json` + `bench/model_config.py`）

- 配置模板定义 `tiers`（`expensive: tcuni/gpt-6.1-terra`、`cheap: tcuni/gpt-6-luna`）、`roleTemplates` 与 4 个命名 profile：
  1. `stage3-probe-fast`（默认，阶段三主测档）：`tcuni/gpt-6-luna` Root + `tcuni/gpt-6.1-terra` architect/reviewer/oracle + `luna` worker/scout。
  2. `stage3-standard`（贵模型 Root 对照）：`tcuni/gpt-6.1-terra` Root + `terra` architect/reviewer/oracle + `luna` worker/scout。
  3. `stage3-all-cheap`（全便宜消融对照）：Root 与全子代理统一使用 `tcuni/gpt-6-luna`。
  4. `lite-regression`（Lite 双轨对比基线）：`tcuni/gpt-6.1-terra` Root + `luna` worker/scout/planner-validator + `terra` reviewer。
- `bench/model_config.py` 提供 `list`、`validate`（schema、`tiers` 校验、密钥/绝对路径拦截、`reviewer`/`architect` 工具安全守卫、定价完整检查、`--check-pi` 模型注册核对）和 `materialize`。

## 3. 三层漏斗测试架构

1. **底座补齐（Step 0）**：
   - `bench/run-body.sh` 支持 arm 的 `"loadPlugin": true` 与 `"modelProfile"`，在 Native 模式下真实加载 `pi-planner-only` 插件与 `architect` 角色并保留现有 Stage 2 裸 Native / Lite / Direct 兼容性。
   - `bench/prepare-clone.sh` / `bench/evaluate.sh` / `bench/goldcheck.sh` 支持 `BUNDLE:<name>` 仓库内嵌 fixture 与 `"runner": "unittest"` 零外部依赖 Python 测试。
   - `bench/guidance_metrics.py`、`bench/summarize.py` 与 `bench/overhead.mjs --include-native` 补齐 `architect`、`contact_supervisor`、`handoff`、轮询次数与 Native 静态开销指标。
2. **L0 离线轨迹回放集（`bench/fixtures/stage3-traces/` + `bench/stage3_trace_eval.py`，零模型费用）**：
   - 6 份脱敏 JSONL 样本，覆盖阶段三正常链路、`r6` 审方案偏批准熔断、中途删工具击穿缓存、跨 `handoff` 方案续用 vs 重复规划、`codemode`/通知膨胀（含 `\brace\b` 防误报），以及 `-p` 状态轮询识别。
3. **L1 微型探针集（`P1`–`P8` 共 10 题 + `bench/probe_eval.py`）**：
   - 基于内置 git bundle `bench/fixtures/stage3-probes/stage3-probes.bundle`（`quota_ledger` 多模块 Python 包），检验局部直做、免规划委派、契约升级、CLEAR/UNCLEAR 访谈、审方案偏批准、执行摩擦交回、跨交接续用、大 diff 分流。
4. **L2 端到端成本与质量配对集（`S1`–`S2` + `bench/suites.json`）**：
   - `S1`（症状驱动跨模块修复）与 `S2`（高风险 PII 脱敏与严格参数校验），结合 `G1/G2/T1` 组成里程碑端到端评估套件。

## 4. 验收门禁

- 所有脚本、配置校验、L0 离线分析、L1/L2 `goldcheck.sh`、单测与故障注入测试全部使用 `TMPDIR=/project/tmp/...` 通过，零付费 LLM 调用。
- `TMPDIR=/project/tmp/... npm run test:release:isolated` 通过，且 `python3 bench/worktree-dirty.py .` 退出码为 `0`。
- `bench/prices.json` + `bench/summarize.py` + `bench/stage3_trace_eval.py` 支持按生产角色分档模拟计价（`--weight stage3`：`root`/`worker`/`scout` 按 Sonnet `$2/$10/$0.20/$2.50`，`architect`/`reviewer`/`oracle` 与 `direct` 对照按 Opus `$5/$25/$0.50/$6.25`；并保留 `--weight opus-root` 与 `--weight sonnet` 参照档及 `actual_total_cost` 实付对照）。
- 当前版本实跑基准已生成并归档至 `docs/stage3-baseline-2026-11-29.md`（`@l1-core` 12 次 + `@l2-portable` 6 次，含测试实付花费与 `--weight stage3` 生产模拟花费双口径分析）。
