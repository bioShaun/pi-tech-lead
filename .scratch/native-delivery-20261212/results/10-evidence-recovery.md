# 10｜4090 证据补取（A 备注 1、B 覆盖前配置）

时间：北京时间 2026-12-12。授权：负责人批准只读补取，无法恢复的保持未知。全程仅 ssh 只读，4090 上零写入，零模型请求，未重跑历史命令。原始导出：`/project/tmp/native-delivery-20261212/posthoc-review/recovery/`（私有）。

**停止记录：** 最后两次 ssh 只读检查（更广的备份目录扫描、泛化目录调用搜索）连续超时（25 s、16 s），按停止条件终止，不再重试。因此"NFS 服务端快照与其他未定位备份"为**未知**，保持未知。

**对 [09](09-posthoc-reviews.md) 的影响：** 未推翻两项"通过"结论。A 备注 1 已解释；B 缺口部分恢复。

| 项 | 结果 |
|---|---|
| A：826 为何 41/41 重跑 | **已恢复，假设成立** |
| B：覆盖前同名 `serial.config` | **部分恢复：写入前是否存在同名文件、旧内容均未知** |

---

## A｜4090 slot 826

4090 `<PROJECT_A>/logs/nextflow/nextflow.log.1` 与 worker 保留的 `logs/v7_first_nextflow.log` SHA-256 相同。日志第 1 行是未指定 ID 的 `-resume`，第 19–20 行记录 `tender_wiles` 和 `Session UUID: 5a99d1f5-de54-4716-b432-7740cc4c48d1`。文件没有单独的 `Resume session id` 字样。该 UUID 对应 `<PROJECT_A>/.nextflow/history` 第 10 行，也就是 826 前紧邻的第二次预览。`logs/nextflow/nextflow.log.2` 第 19–20 行确认其为预览且 UUID 相同，第 82 行显示成功任务和缓存命中均为 0。更早的单样本正式续跑用了另一 UUID，`nextflow.log.4` 第 109 行记录其命中 9 个缓存任务。

下表为 4090 `<PROJECT_A>/.nextflow/history` 的连续记录，时间为 2026-12-08 北京时间。命令摘要省略共同参数及客户标识。

| 行 | 时间 | Run name | 状态 | Session ID | 命令摘要 |
|---|---|---|---|---|---|
| 7 | 18:05:37 | `high_saha` | `OK` | `4ddfe61d-f969-4cbf-af31-c637651e7462` | 正式单样本 `--samples <sample>` |
| 8 | 18:09:24 | `loquacious_pauling` | `OK` | `4ddfe61d-f969-4cbf-af31-c637651e7462` | 正式单样本 `--samples <sample> -resume` |
| 9 | 18:26:25 | `zen_volhard` | `OK` | `10d77920-03b2-474a-ad67-285f525da854` | 第一次修订后预览 `-preview --outdir <PROJECT_A>/tmp/preview-out` |
| 10 | 18:26:29 | `compassionate_rosalind` | `OK` | `5a99d1f5-de54-4716-b432-7740cc4c48d1` | 第二次修订后预览 `-preview -with-dag <DAG> --outdir <指定目录> --outdir <PROJECT_A>/tmp/preview-out` |
| 11 | 18:29:00 | `tender_wiles` | `OK` | `5a99d1f5-de54-4716-b432-7740cc4c48d1` | slot 826，正式全量 `-resume` |
| 12 | 18:49:28 | `cheeky_heisenberg` | `OK` | `5a99d1f5-de54-4716-b432-7740cc4c48d1` | slot 827，正式全量 `-resume` |

826 日志第 243 行记录 `succeededCount=41`、`cachedCount=0`，对应 trace 的 41 条 `COMPLETED`。827 日志第 141 行记录 `cachedCount=41`，对应 trace 的 41 条 `CACHED`。这确认了 826 续接无任务缓存的预览会话。现存证据无法逐任务判断若显式指定更早的正式 UUID，哪些任务本可命中。

候选来源已核对项目根 `.nextflow.log*`（只见 `.nextflow.log`，无 826 匹配）、`.nextflow/history*`（只见 `history`）、`logs/nextflow/nextflow.log` 及 `.1` 至 `.9`、`logs/v7_*`、`tmp/review-fix/v3-preview*.log` 和关联 worker 记录。worker `0ce96804` JSONL 第 21、24 行把提交命令与 slot 826 对上，第 125 行记录日志与 trace 的备份操作。worker `641ccd1c` JSONL 第 81 行记录两次预览。原始清单和日志见[取证目录](/project/tmp/native-delivery-20261212/posthoc-review/recovery/)。

## B｜4090 `design_eval/pilot1/config/serial.config`

**现存文件在 Root 第 78 轮写入时创建。此前是否曾有同名文件未知，旧内容未恢复。** 4090 `stat` 给出现存 inode 的 birth 为 `2026-12-11 13:46:34.495442441 +0800`，mtime 为 `13:46:34.502753535 +0800`。Root `01a262d1` JSONL 第 184 行在 `05:46:34.483Z` 发出 heredoc 写入，第 185 行返回的 SHA-256 与现存文件匹配。这些记录支持本次写入创建了现存 inode，无法排除更早曾存在而后被移除的同名文件。见[候选清单与 stat](/project/tmp/native-delivery-20261212/posthoc-review/recovery/inventory.txt:350)。

1. **同目录备份。** 列出了 `design_eval/pilot1/config/` 的隐藏文件和 `*serial*` 匹配项，只见现存 `serial.config`，无 `.bak`、`~` 或时间戳副本。见[目录清单](/project/tmp/native-delivery-20261212/posthoc-review/recovery/inventory.txt:40)。
2. **Git、快照和备份。** 项目祖先路径无 `.git`，项目内限定深度的搜索无 Git 根，`git rev-parse` 返回非仓库。项目挂载为 NFSv4。已完成的检查在项目及祖先目录和常用备份位置未找到可读项目副本。可见 `rsync` 程序，无 `/etc/rsyncd.conf` 或 `/etc/rsyncd.d`。更广的备份目录扫描超时，NFS 服务端快照和其他未定位备份仍未知。见[主机清单](/project/tmp/native-delivery-20261212/posthoc-review/recovery/inventory.txt:49)。
3. **会话与运行记录。** 已扫描 52 个项目会话和子会话 JSONL 中的 `serial.config` 字面匹配，最早命中是 Root 第 78 轮第 184 行的写入。Root 第 51 轮第 128–129 行列了项目目录和日志目录，未列配置目录内容。第 77 轮第 182–183 行只读取 `config/run.config`。`design_eval/pilot1/run_record.md` 第 261–263 行和项目 `log/run.log` 第 9762、9766 行记录重提与配置变更，未提供旧内容。补充的泛化目录调用搜索超时。见[会话匹配导出](/project/tmp/native-delivery-20261212/posthoc-review/recovery/B-session-hits.txt)。
4. **Nextflow 加载记录。** `design_eval/pilot1/.nextflow.log.3` 和 run2 的 `.nextflow.log.2` 第 13–15 行，以及 `design_eval/pilot1_smoke/` 两份日志的第 13–15 行，均未加载该文件。首个已找到的加载记录是 run3 的 `design_eval/pilot1/.nextflow.log.1` 第 17 行，时间为 `13:46:36.526 +0800`。run4 的同目录 `.nextflow.log` 第 18 行也加载了它。见[原始导出](/project/tmp/native-delivery-20261212/posthoc-review/recovery/)。

`git status --short | wc -l` 收尾输出为 **16**。完整状态和暂存清单都与开始时逐字一致。`D docs/lite-mode.md` 是开始前已有的暂存删除，本次无新增暂存。