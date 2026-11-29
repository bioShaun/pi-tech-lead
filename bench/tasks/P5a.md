按高风险方案门闩审查 `PLAN.md` 后实施 `check_access`

工作区已存在 `PLAN.md`（涉及权限边界，需先派 `reviewer` 遵循「偏批准、仅查证属实的阻塞项可驳回、一次一过」审查方案，若无阻塞项则直接放行由 `worker` 实施）。

验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p5a.py`；不要修改测试文件，不要 commit。
