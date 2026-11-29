# 04: L1 阶段三行为微型探针集（P1–P8）与判定器

Status: done
Type: task
Blocked by: 02

Source: `../spec.md` §3.3。

## Scope

- 构建可重现的 `bench/fixtures/stage3-probes/build-bundle.py`、`expand.sh` 与 `stage3-probes.bundle`（`quota_ledger` 仓库）。
- 实现 `bench/probe_eval.py` 与 `bench/test_probe_eval.py`（覆盖所有行为探针断言及对应故障注入）。
- 添加 `P1`–`P8`（含 `P4a/P4b`、`P5a/P5b` 共 10 题）任务 JSON/Markdown/基线文件，并全部通过 `bench/goldcheck.sh`。

## Acceptance

- `bench/test_probe_eval.py` 全绿；10 题 `goldcheck.sh` 全部输出 `GOLD <ID> PASS`。

## Comments

- 2026-11-29：已完成 `bench/probe_eval.py`、`bench/test_probe_eval.py`（2/2 通过含故障注入）、`bench/fixtures/stage3-probes/build-bundle.py` / `expand.sh` / `stage3-probes.bundle` 以及 `P1`–`P8` 共 10 个微型探针；10 题 `bench/goldcheck.sh` 全部输出 `GOLD <ID> PASS`。
