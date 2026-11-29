# 05: L2 端到端阶段三任务（S1–S2）、套件注册表与文档同步

Status: done
Type: task
Blocked by: 04

Source: `../spec.md` §3.4。

## Scope

- 添加 `S1`、`S2` 端到端阶段三任务配置、提示词与基线文件，并通过 `bench/goldcheck.sh`。
- 新增 `bench/suites.json` 并让 `bench/campaign.sh` 支持 `@<suite-name>` 展开。
- 更新 `bench/README.md`，说明测试模型配置、三层测试集与运行方式。

## Acceptance

- `S1`、`S2` `goldcheck.sh` 通过；`campaign.sh --dry-run` 正确展开 `@l1-core`；发布隔离门禁与 `worktree-dirty.py` 通过。

## Comments

- 2026-11-29：已完成 `S1`/`S2` 端到端任务配置及 `goldcheck.sh` 校验、`bench/suites.json`、`bench/campaign.sh` `@suite` 展开及测试，以及 `bench/README.md` 文档同步。
