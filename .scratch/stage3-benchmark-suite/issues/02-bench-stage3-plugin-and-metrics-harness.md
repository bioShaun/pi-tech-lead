# 02: 升级 bench Stage 3 插件挂载、Bundle 运行与指标统计底座

Status: done
Type: task
Blocked by: 01

Source: `../spec.md` §3.1。

## Scope

- 更新 `bench/native_tool_probe.js` 与 `bench/run-body.sh` 支持 `"loadPlugin": true` 与 `"modelProfile"`，同时保持原有 Stage 2 裸 Native / Lite / Direct 兼容性。
- 更新 `bench/prepare-clone.sh`、`bench/evaluate.sh` 与 `bench/goldcheck.sh` 支持 `BUNDLE:<name>` 与 `"runner": "unittest"`。
- 更新 `bench/guidance_metrics.py`、`bench/summarize.py` 与 `bench/overhead.mjs`（`--include-native`），新增 `bench/test_stage3_harness.py` 并扩展 `bench/test_guidance_metrics.py`、`bench/overhead.test.mjs`。

## Acceptance

- `bench/test_stage3_harness.py`、`bench/test_guidance_metrics.py`、`bench/test_lite_launch.py`、`bench/overhead.test.mjs` 全绿。
- `BENCH_DRY_RUN=1` 下 `run-body.sh` 对 `stage3-probe-fast` 正确输出 `-e pi-subagents -e index.ts` 并通过离线 Native 工具探测。

## Comments

- 2026-11-29：已完成 `native_tool_probe.js`、`run-body.sh`、`prepare-clone.sh`、`evaluate.sh`、`goldcheck.sh`、`guidance_metrics.py`、`summarize.py` 与 `overhead.mjs`（`--include-native`）；26 项 Python 离线单测与 4 项 `overhead.test.mjs` 全部通过。
