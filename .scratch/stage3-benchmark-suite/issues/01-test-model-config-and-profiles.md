# 01: 测试模型配置文件与隔离物化器

Status: done
Type: task
Blocked by: none

Source: `../spec.md` §2。

## Scope

- 补齐 `bench/prices.json` 中现有已配置模型的官方/本地单价（严格与 `test_native.py` 遗留未定价白名单互斥）。
- 新增 `bench/models.test.json`（5 个覆盖快速探针、标准阶段三、轻量压测、Lite 回归与本地模型的 profile）。
- 新增 `bench/model_config.py`（`list` / `validate` / `materialize`）及 Stage 3 `bench/arms/*.json`。
- 新增 `bench/test_model_config.py` 含故障注入测试与离线 Pi RPC `architect` 发现验证。

## Acceptance

- `TMPDIR=/project/tmp/... python3 -B bench/model_config.py validate --check-pi` 通过。
- `TMPDIR=/project/tmp/... python3 -B -m unittest bench/test_model_config.py` 通过。

## Comments

- 2026-11-29：已完成 `bench/prices.json` 补齐、`bench/models.test.json`、`bench/model_config.py`、Stage 3/回归 arm 及 `bench/test_model_config.py`。`validate --check-pi`、`test_model_config.py`（5/5，含离线 Pi RPC 发现 `architect`）及 `test_arm_root_models_are_priced_or_explicit_legacy_unpriced` 全部通过。
- 2026-11-29（按用户要求收敛测试模型分层）：已将 `bench/models.test.json` 与 `bench/arms/*` 统一收敛为 `tcuni/gpt-6.1-terra`（测试贵模型）与 `tcuni/gpt-6-luna`（测试便宜模型）双档（4 个 profile：`stage3-probe-fast`、`stage3-standard`、`stage3-all-cheap`、`lite-regression`；6 个 arm：`stage3-probe-fast`、`stage3-standard`、`stage3-all-cheap`、`lite-terra-luna`、`direct-terra`、`direct-luna`），并补充 `tiers` 校验与测试断言。
