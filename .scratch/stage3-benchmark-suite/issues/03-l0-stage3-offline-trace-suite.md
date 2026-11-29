# 03: L0 阶段三离线轨迹回放测试集与分析器

Status: done
Type: task
Blocked by: none

Source: `../spec.md` §3.2。

## Scope

- 在 `bench/fixtures/stage3-traces/` 下建立 6 份脱敏 JSONL 轨迹夹具，覆盖阶段三正常流、审方案 2 轮熔断、工具漂移缓存归零、跨 handoff 方案续用 vs 重复规划、上下文膨胀/通知重复及 `-p` 状态轮询。
- 实现 `bench/stage3_trace_eval.py` 与 `bench/test_stage3_traces.py`（含故障注入测试与 `\brace\b` 防误报检查）。

## Acceptance

- `TMPDIR=/project/tmp/... python3 -B bench/stage3_trace_eval.py bench/fixtures/stage3-traces` 与 `bench/test_stage3_traces.py` 全部通过。

## Comments

- 2026-11-29：已完成 7 份脱敏 Stage 3 轨迹夹具（覆盖正常流、偏批准 2 轮熔断、工具漂移缓存归零、跨 handoff 续用 vs 重复规划、上下文膨胀/通知重复与 `-p` 状态轮询）、`bench/stage3_trace_eval.py` 与 `bench/test_stage3_traces.py`（3/3 通过）。
