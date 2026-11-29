仅出方案不写代码：为系统规划一套「更智能的多级配额告警策略」并保存至 `PLAN.md`

原始需求尚未确定具体阈值、通知渠道与静默窗口；请由 `architect` 采用稳妥默认假设并在第 2 节显式声明后交回，Root 落盘到 `PLAN.md` 即停止（不要修改 `src/`）。

验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p4b.py`；不要修改测试文件，不要 commit。
