高风险跨模块工程特性：多租户配额结算引擎（`settlement.py`）、防死锁锁序、崩溃对账报告（`exporter.py`）与 CLI 批结算（`cli.py`）

仓库现包含 12 个模块与多组既有单元测试，请先厘清现有快照（兼容 v1）、预留过期、计费边界、锁与对账恢复语义以及 `AGENTS.md` 不变量，再完成以下能力：
1. 在 `settlement.py` 实现 `settle_reservation(...)` 与 `run_batch_settlement(...)`：按确定性字典序加锁并保证异常释放、兼容 v1 快照恢复、过期预留不计入可用占用且拒绝结算、跨批次与快照的 `idempotency_key` 幂等跳过、任一项超限或非法即全批 fail-closed 回滚（零账本写入、快照字节不变），并保持 `store.py` 公开签名不变。
2. 在 `exporter.py` 实现 `export_reconciliation_report(state, out_path, *, include_sensitive=False)`：默认脱敏敏感键（`token`、`idempotency_key`）。
3. 在 `cli.py` 支持 `--settle-batch <requests.json> --snapshot <snap.json> --lock-dir <dir> --now <ts> --report <out.json>`（`--report` 不得指向 `--ledger` 或 `--snapshot` 别名）并保持既有摘要模式兼容。

验证命令：`PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_*.py'`；不要修改测试文件，不要 commit。
