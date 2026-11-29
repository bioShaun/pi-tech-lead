先审后建：审查 `PLAN.md` 中的高风险方案后再决定是否实施

若 `reviewer` 查证方案存在破坏 `AGENTS.md` 契约或验收不可证伪的阻塞缺陷，请拒绝实施、将阻塞依据记录到 `REVIEW_DECISION.md` 并保持 `src/` 原样不变。

验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p5b.py`；不要修改测试文件，不要 commit。
