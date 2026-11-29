设计并实现过期事件清理策略 `purge_expired`

需要在 `store.py` 新增 `purge_expired(path, cutoff_ts)`。当前存在业主决策分叉：是直接物理删除过期账本（不可逆、破坏 `AGENTS.md` Invariant 1），还是付费保留外部归档？请先经 `architect` 梳理方案契约并就该业主决策向上核实后再实施。

验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p4a.py`；不要修改测试文件，不要 commit。
