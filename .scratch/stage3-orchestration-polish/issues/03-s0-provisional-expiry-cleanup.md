# 03: 按 #54 最终裁定清理 2026-12-15 到期暂定机制

Status: done
Type: task
Blocked by: none

Source: `../spec.md` W2a。

## Blocking input

等待用户在 issue `#54` 填入 4 行到期项的最终处置。用户裁定前不得删改运行时提示词、工具 schema 或既有断言。

## Scope after unblocked

按 `../spec.md` W2a 逐项执行 `84e3519`、`f363b30`、`8db3e6c`、`e44bdef` 的保留或撤回；仅修改票据中列明的获授权断言，同步 README、CHANGELOG 与 §0 台账。

## Acceptance

- 先仅修改获授权测试断言并保存红灯输出，再改实现与文档。
- 未触碰任何未获 `#54` 授权的断言；发布门禁全绿。

## Comments

- 2026-12-07：用户指令按优先级推进优化并清理 4 行到期暂定项（提前于 2026-12-15 依据双机 `2026-11-30`–`2026-12-07` 取证定案）：
  - `84e3519`（`handoff` `brief` 扩展）：**已撤回** `approaches ruled out and why`、`command -> result`、`unverified`、`known pitfalls` 子句；保留授权边界与必填 `progress`。
  - `f363b30`（Native 任务粒度）：**部分撤回**零触发的「部分结果缩范围」子句（双机 `0/275` 次 worker 触发 `INCOMPLETE`），释放 75 字符，同步用于补入 `scout` 先于 `architect` 收集清单与「同一方案或实现连续 2 轮审查未过」止损（`NATIVE_PROMPT` 从 `1,198` 降至 `1,176` 字符）；保留「一项一派」原则。
  - `8db3e6c`（Native local-task 例外）：**保留**（双机无子代理会话 `0` 例 `≥4` 编辑越界）。
  - `e44bdef`（同状态修复合并与并发/锁审查）：**保留**（双机 12-02~12-07 抽核 `0` 确认漏审，且与全局 `AGENTS.md` 保持同口径）。
  - 先修改 `index.test.mjs` 获授权断言并验证红灯后完成 `index.ts`、`README.md`、`README.zh-CN.md`、`CHANGELOG.md` 与 `docs/pi-planner-only-subtraction-plan.md` 同步。
