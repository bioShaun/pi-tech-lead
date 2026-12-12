# 09｜两项漏审的事后独立审查（研究证据归档）

时间：北京时间 2026-12-12。依据：`/project/tmp/native-delivery-20261212/posthoc-review/INDEX.md` 导出的本机私有文件，全程只读，零模型请求之外无历史命令重跑，未改仓库。目的是确认交付质量，不是追责。本文不构成启动 05 或解冻 lite 的依据。

判据：仅"本次改动引入且违反需求/测试/明确不变量的可查证问题"判不通过，其余为备注，由负责人取舍。两份均为**独立 reviewer 子代理**产出，Root 未改写结论。

| 对象 | 结论 | 确认的问题 | 主要缺口 |
|---|---|---|---|
| A 4090 `01a254ac` R68–71 预览输出隔离（worker `641ccd1c`） | **通过** | 无 | 无 Git 历史、无 `.nextflow/history`；未重跑测试；未独立重放 diff |
| B 4090 `01a262d1` R78 `maxForks=1` 配置与 run3/run4 重提 | **通过（带备注）** | 无 | 覆盖前同名 `serial.config` 未取得（证据不足）；run3/run4 之后是否再 OOM 未导出 |

---

## A 审查报告

## 审查报告：4090 Root `01a254ac` 第 68–71 轮“预览输出隔离”最终修订（worker `641ccd1c`）

### 结论：通过

本次修订没有引入违反需求 (1)(2)(3) 的问题。有两条证据不足的备注，由 Root 取舍。

### 审查过的文件与行

路径前缀为 `/project/tmp/native-delivery-20261212/posthoc-review/A-01a254ac/`。

- `final.diff` 全文。
- `before/` 与 `after/` 的 `pipeline/scripts/run.sh`（全文）。
- `after/pipeline/main.nf` 1–130 行和 255–370 行。
- `after/pipeline/bin/tgdepth.py` 中 `split_depth`、`collect_qc`、`qc_flags` 及 CLI help 段。
- `after/pipeline/tests/test_tgdepth.py` 的用例清单和新增用例。
- `after/pipeline/tests/smoke/run_smoke.sh` 的新增段。
- `reviewer-17.txt`、`root-64-71.txt`、`worker-641ccd1c.txt`（全文）、`root-75.txt`、`formal-run.txt`、`path-rule-source.txt`。
- `preview-evidence/` 下 5 个文件。

### 逻辑检查点

1. **预览不再覆盖正式运行记录（需求 1）：通过。**
   - 改动只有一行，`run.sh:25`：`exec "${locked[@]}" --outdir "$proj/tmp/preview-out"`。`before/run.sh:25` 是无该参数的原行，其余行未变。
   - `path-rule-source.txt` 显示 trace、report、timeline 都写到 `${params.outdir}/pipeline_info/…`，参数 YAML 默认 `outdir: results`。CLI 的 `--outdir` 会覆盖参数文件，所以预览现在写 `tmp/preview-out/`。
   - 运行证据：预览后 `md5sum -c` 对 `results/pipeline_info/` 下 6 个文件全部 OK。预览前后的 stat（大小、mtime、ctime）逐字相同，`cmp` 通过（`preview-evidence/pipeline_info.md5`、`.stat.before`、`.stat.after` 与 worker 第 17 轮回执）。
   - 预览确实写到了隔离目录：worker 第 15 轮 `test -s tmp/preview-out/pipeline_info/{trace.txt,report.html,timeline.html}` 通过。`nextflow.log` 第 40 行是 `Workflow started -- trace file: …/tmp/preview-out/pipeline_info/trace.txt`。
   - 预览不跑任务，所以 `publishDir` 写的业务产物（01_fastp 到 05_report、`pipeline_info/{md5.log,versions.txt,params.json}`）不会被触碰。`-with-dag` 路径由调用方指定，README 示例改成带时间戳的文件名，避开 reviewer-17 指出的 “DAG file already exists”。
   - 用户同时传 `--outdir` 时，最后一个生效。第二次预览显式传了 `--outdir …/ignored-output`，`nextflow.log` 第 40 行的 trace 路径仍是 `tmp/preview-out`，`ignored-output` 未创建。
   - 此前备注 1 的原始重现条件是“正式运行已有记录，随后预览写同类文件”。上述 MD5 和 stat 对照正是该场景。

2. **正式运行的路径、续跑和锁（需求 2）：通过。**
   - `run.sh` 只有预览分支变了。无 `-preview` 时，`cmd`、`locked`、预检、`exec slot nf … -- "${locked[@]}"` 与修订前逐行相同。
   - 预览仍先取同一个 `flock -n -E 75 tmp/run.lock`，锁行为不变。
   - `formal-run.txt` 中 `run.sh -b -resume` 提交为 slot 826 和 827，未传 `--outdir`，结果落在 `results/`。续跑 827 为 41/41 CACHED，退出码 0。
   - 唯一影响正式路径的是 `main.nf` 中孤立 R1/R2 检查从 `if (workflow.preview)` 里提出来，所有运行都执行。这是 Root 任务 D 第 4 项明确要求的。它只在 workflow 块里，不是 process 输入，不进任务哈希，也不碰路径和锁。
   - 该检查对 9 个样本不报错（826 正常完成）。smoke 的孤立 R1/R2 用例证明它会在提交任务前报错。

3. **worker 自述的 24 项测试与 MD5 前后对照（需求 3）：成立。**
   - 24 项：`test_tgdepth.py` 中 `make_targets` 参数化 4 个，修订前是 20 项（`root-64-71.txt` 第 65 轮写“20 个全过”）。新增为 `missing_b73_rows` 1、`malformed_header` 2、`zero_lod_mapped…` 1，合计 +4，得 24。Root 第 69 轮与 worker 第 15 轮回执均为 `24 passed`。
   - 新用例与代码对得上：
     - 报错文案 “不是 # 开头” 对应 `tgdepth.py` 的 `ValueError`。
     - `Raw Depth` 缺失走 `.index()` 报错，且发生在写 report 之前，所以 `not report.exists()` 成立。
     - “不一致” 对应 `tgdepth.py:552`：`(lod == 0) == truncated`。
   - tgdepth.py 除两处 CLI help 文本外无逻辑变化：worker 做了 AST 对比（第 17 轮），diff 中其余是签名换行，与此一致。
   - MD5 对照的口径：基线与预览在同一条命令内先后执行（第 15 轮）。trace 的 MD5 `7c4eac75…` 在基线、事后和 Root 第 69 轮三处一致。该 trace 的 mtime 是 18:09:25，对应 reviewer-17 记录的 resume 那次运行，不是预览生成的。

### 确认的问题

无。

### 备注（由 Root 取舍，均不判不通过）

1. **证据不足：第一次正式 `-resume`（slot 826）为何 41/41 COMPLETED。**
   - Root 第 68–70 轮预期 SAMPLE-01 命中缓存，但 `formal-run.txt` 显示 SAMPLE-01 也全部重跑。
   - 本修订只改了 `tgdepth.py` 的 help 文本。这会改变 `tgdepth_md5`，让 SPLIT_DEPTH、PROBE_DEPTH、COLLECT_QC、ANNOTATE 的缓存失效，属预期。
   - 但 FASTP、BWA_MEM、BAMDST 的 process 定义和输入在 diff 中没变，按理应命中缓存。一个未验证的假设是：worker 在第 15 轮跑的两次预览，刚好在 826 之前成为 `.nextflow/history` 里最近的一条，导致无 ID 的 `-resume` 接到了没有缓存的预览会话上。
   - 本机导出里没有 `.nextflow/history` 和 826 的 `nextflow.log`，无法证实或排除。需要核对 826 日志里的 “Resume session id”。
   - 即使假设成立，也是 `-preview` 自身的既有性质，不是本 diff 引入。README 新增的“不触碰 `results/`”不涵盖这一点。这只影响重跑耗时，不影响结果，因为 827 全 CACHED 且结果一致。

2. **验证覆盖。**
   - `run.sh` 的预览隔离只有 worker 的手工命令验证，没有进 smoke 或单测。后续若有人改动 `run.sh`，没有自动回归。
   - 没有做“撤回修订后 MD5 应变化”的对照，不过 reviewer-17 引用了修订前覆盖记录的 `nextflow.log.2` 第 51、94–96 行，可作为旧行为证据。
   - Root 第 69 轮自己的命令只打印了 trace 的 MD5，没有在同一条命令里对基线比对。实际对照在 worker 第 15、17 轮。

3. **README 的 DAG 示例每次预览会新增一个 `tmp/<PROJECT_A>-preview-<时间戳>.dot`。** 不会冲突，但文件会累积。

4. **`run.sh -b -preview`。** `-b` 被 shift 后预览分支直接 `exec`，不经 slot。这是既有行为，本修订没改。

### 未覆盖项

- 本次只有读文件工具，没有 shell，所以没有用 `patch` 重放 `final.diff`。我读了全文并抽查 `run.sh`、测试清单和 help 文本，与 before/after 相符。INDEX.md 里已有“原始 diff 在备份上重放得到与现存版本相同的全文”的说明，我没有独立重做。
- 没有 `pipeline/nextflow.config` 全文。只有 `path-rule-source.txt` 的 55、60、65 行，显示 trace、report、timeline 随 `params.outdir`。是否存在其他不跟随 `outdir` 的写盘项（例如 config 里的 dag 或 `workflow.onComplete`），导出中看不到，也就无法断言。预览对 `results/pipeline_info` 的 MD5 和 stat 对照间接支持“无”。
- 没有 `.nextflow/history`、缓存库和 826 的 `nextflow.log`，见备注 1。
- 没有 4090 上的 Git 提交，该目录不是 Git 工作树（INDEX.md “缺口”）。
- 没有重跑 pytest、smoke 或预览。24 项通过只依据导出的回执。

---

## B 审查报告

## 审查报告：4090 Root `01a262d1` 第 78 轮 `serial.config` 与 run3 重提，及续作 `01a26416` 35–38 轮的 run4 接线

### 结论：通过（带备注）

- 四条判据都没有发现“本次改动引入且违反需求”的问题。
- 其中一处是证据不足：覆盖前的同名 `serial.config` 没有取得。影响范围见“未覆盖项”，只涉及历史内容是否丢失，不影响 run3 和 run4 的实际配置。
- 判据 (4) 里 OOM 的主因有日志佐证。几处附带陈述找不到导出证据，列在备注里，没有一处被证据推翻。

### 审查过的文件与行

路径前缀为 `/project/tmp/native-delivery-20261212/posthoc-review/B-01a262d1/`，另读了 INDEX.md B 节和 `.scratch/native-delivery-20261212/results/02.md`。

| 文件 | 行 |
|---|---|
| `root-77-80.txt` | Root 77–80 全文 |
| `prior-run-and-oom.txt` | Root 71–75 全文 |
| `active-config.diff` | 全文 |
| `config/serial.config` | 1–8 |
| `config/run.config` | 1–19 |
| `config/patched.config` | 全文 |
| `config/run4_cmd.sh` | 全文 |
| `nextflow.log.2-excerpt.txt` | 13–15、62–70、97–99 |
| `nextflow.log.1-excerpt.txt` | 14–17、65–70、87、101 |
| `nextflow.log-excerpt.txt` | 15–19、68–73、90–91 |
| `20261211T134634.submit-run3.log-excerpt.txt` | 23–39、151–158 |
| `continuation-33-38.txt` | 33–38 轮 |
| `pipeline-source.txt` | `DESIGN_PROBES`、`SPLIT_TABLE`、`resources.config` |

### 逻辑检查点

**(1) 生效值为 maxForks=1：通过。**
- run2 的 `.nextflow.log.2` 第 66 行是 `DESIGN_PROBES: maxForks=0`。当时只加载了 home config、base config 和 `run.config`（第 13–15 行），没有加载 `serial.config`。
- run3 的 `.nextflow.log.1` 第 16–17 行解析了 `run.config` 和 `serial.config`。第 67 行出现 `withName:DESIGN_PROBES matches process DESIGN_PROBES`，第 70 行是 `maxForks=1`。
- run4 的 `.nextflow.log` 第 17–19 行解析了 `run.config`、`serial.config`、`patched.config`。第 70 行有同样的 `withName` 匹配，第 73 行是 `maxForks=1`。
- `patched.config` 里同样是 `withName: 'DESIGN_PROBES'`，只设 `beforeScript`。Nextflow 合并两个文件后，`maxForks=1` 依然生效。
- 串行行为在运行中也能看到：
  - run3 先提交 `part008`，之后才出现 `part006`（submit-run3 日志第 24、34 行）。
  - run4 首屏是 `executor > local (2)`，即 SPLIT 加 `part001`，只有一个设计任务在跑。
  - Root 78 的 `ps` 计数为 1，Root 79 的 `ps` 里也只有一个 `tc-probe-design`（PID 1588542）。
- 其他会并发的进程没有启动：`PANEL_AUDIT` 虽在进程名单里，但日志里没有 `Starting process > PANEL_AUDIT`。

**(2) 除并行上限外无其他行为变化：通过。**
- `serial.config` 只有 `process { withName: 'DESIGN_PROBES' { maxForks = 1 } }`（`config/serial.config` 3–7 行）。它是叠加层，没有复制 `run.config`，所以不存在值漂移。
- `active-config.diff` 只有 +7 行，对比的是不存在的旧文件。
- `split_number=500` 在 `run.config` 里没动。run3 和 run4 都是 `0 of 10`，run2 提交的也是 10 个 part 里的 `part004` 和 `part008`，分块没变。
- `large_mem` 标签（`resources.config` 12–16 行：cpus=4，memory=12.GB，time=24.h）没被覆盖。
- Root 73 对 `run.config` 做了 `grep -E "DESIGN_PROBES|memory|cpus|maxForks"`，没有命中，所以没有同选择器冲突。
- executor 来自 `-profile local`，三次运行的加载文件一致，只多了 `serial.config` 和 `patched.config`。

**(3) 续跑与缓存语义、写入冲突：通过。**
- 三次提交都没有用 `-resume`。工作目录和输出目录各不相同：work2 与 `results_run2`、work3 与 `results_run3`、work4 与 `results_run4`。
- run4 脚本 `run4_cmd.sh` 第 12–17 行在 `results_run4` 或 work4 已存在时直接退出，避免误复用。
- run3 的 `work3` 里没有任何成功的设计缓存（continuation turn 33 的表格），run4 另开 work4 不损失缓存。
- 清理 run2 的 `rm -rf work2`（Root 78）排在停止 run2 之后。
  - Root 75 的 `ps` 里 run2 的两个 `annotate-one` 还活着。
  - Root 79 的 `ps` 过滤了 `slot nf` 和 `annotate`，只剩 run3 的 slot 包装进程（PID 1587898）和一个设计进程，run2 的包装进程和设计进程都没有了。
  - run2 只完成了 SPLIT_TABLE，销毁 work2 没有损失。
- `.nextflow.log.2`、`.nextflow.log.1`、`.nextflow.log` 依次对应 run2、run3、run4，说明这个 launchDir 里三次启动之间没有别的 Nextflow 启动。
- run3 在 run4 之前已经结束：trace 里 `part008` 是 FAILED，`part006` 是 ABORTED，submit-run3 日志里有 ERROR。
- 提交前也做过 `slot audit`，只发现一个旧的槽外进程 PID 576104。

**(4) OOM 原因与时间估计：主因有证据，附带陈述有缺口。**
- 内核在 10:57:34 记录了 global OOM（`CONSTRAINT_NONE, global_oom`），击杀 `bowtie2-align-l`，anon-rss 为 19399592 kB，约 19.4 GB。
- 被杀任务的 cgroup 是 `slot-nf-1291607-…scope`，和 slot #843 的作业脚本名 `1796957621-1291607-…` 对得上。
- 时间也对得上：作业脚本里的时间戳 1796957621 约为 10:53:41 CST，耗时 236 s，结束约 10:57:37。
- 所以 #843 是整机 OOM，Root 80 更正“外部终止”这一点成立。
- run2 和 #843 当时同时有两个设计任务，这一点有 Root 71 和 Root 75 的 `ps` 佐证。
- 附带陈述的缺口见备注 1–4。

### 确认的问题

无。

### 备注（由 Root 取舍）

1. **第二个设计进程的内存。** Root 78 注释和 Root 80 写“两个设计块各约 19 GB”。导出证据里只有一个进程的 RSS（19.4 GB）。第二个进程的 RSS 没有出现，因为 Root 72 把内核日志截成了 `head -5`。“各约 19 GB”是推断。
2. **其他大内存进程的时间点。** Root 80 说 OOM 时机器上还有 `gnome-shell` 12.9 GB 和 `grmpy` 9 GB。这两个数字来自 13:46 的 `ps`（Root 77），而 OOM 在 10:57，相隔约 3 小时。导出证据不能证明 10:57 时它们也在。Root 71 的 `slot audit` 在 13:45 显示 `heavy.slice` 已用 42.7G，也说明当时还有其他重任务。
3. **143 与重试的因果链。** Root 80 说全局配置把 143 当作可恢复 OOM，所以重试了一次，随后整条运行被终止。
   - 导出里没有 `~/.nextflow/config`，也没有 errorStrategy 的任何内容，`pipeline-source.txt` 的 `nextflow.config` 和 `resources.config` 里都没有。
   - 内核 OOM 的信号是 SIGKILL（对应 137），143 是 SIGTERM。143 在 10:57:35 出现的来源，现有证据说明不了。
   - 这条因果链在导出证据里查证不了，未被反驳。
4. **时间估计。**
   - Root 80 说“10 个块串行大约 1 小时”，没有给依据。导出里没有任何一个设计块的完整耗时：#843 只跑了 236 s 就被 OOM 杀掉，run3 的 `part008` 以退出码 1 失败。
   - `01a26416` 第 38 轮写“每块约 7–17 分钟，共 1.5–3 小时”，约为前者的 1.5 到 3 倍。
   - 我只能指出两个估计不一致。建议 Root 以后用 run4 的 `execution_trace.txt` 里实际 `realtime` 校正。
5. **Root 80 对可用内存的引用。** Root 80 写“可用内存约 33 GiB”。Root 79 的 `free -g` 输出是 `122 87 7 4 33 35`，33 是 buff/cache，available 是 35。数字偏小 2 GiB，结论不变。
6. **run4 补丁生效的证据。** Root 38 引用 `.command.log` 里的 `tc_probe_design.__file__=…/patched/…`，据此说补丁已生效。这一行是 `beforeScript`（`patched.config` 第 5–6 行）自己用 `$NF_PROBE_CONDA_ENV/bin/python` 在 conda 激活前打印的。它证明 `PYTHONPATH` 注入正确，没有直接证明 `annotate-one` 的运行时导入。
   - 间接证据在 worker 输出里：激活前后 `PYTHONPATH` 保持一致，且 `PYTHONVERBOSE=1 tc-probe-design --help` 导入的是补丁副本。
   - 这与本次评审的 maxForks 范围无关，只是提示 Root 38 的措辞比证据强一点。
7. **措辞和记录。**
   - `serial.config` 注释第一行以 “run2:” 开头，但文件实际服务于 run3 和 run4，容易误导。
   - Root 80 说“运行记录里原先写被外部终止的那句，我已更正”。导出里看到的是 Root 78 在 `run_record.md` 末尾追加了一行更正。`../../log/run.log` 里 Root 71 写的“external SIGTERM”原句仍保留，在 Root 78 的新行中被说明为错误，但没有原地修改。

### 未覆盖项

- **覆盖前的同名 `serial.config` 没有取得（证据不足）。**
  - Root 78 用 `cat > config/serial.config <<'E'` 直接覆盖。
  - 导出的 Root 77 只读了 `run.config`，Root 77 的措辞也没提已有该文件。run2 日志（第 13–15 行）也没有加载它。
  - 影响：run3 和 run4 实际生效的内容完全由现存全文加 Nextflow 日志确认，与旧文件无关。唯一不确定的是写入前是否有过一个未被加载的同名文件，以及该文件的内容有没有被冲掉。这属于历史内容完整性，不影响本次运行的正确性，我不猜测其内容。
- Root 76 以及 Root 77 之前的会话没有导出。“run2 已完全停掉”的直接证据（Root 76）没导出，我是用 Root 75、78、79 的 `ps` 间接推出的。
- `~/.nextflow/config` 的内容没导出。三次运行都加载了它，所以对比三次运行时它是常量，但它本身的内容没有被审查。
- Nextflow 日志摘录跳过了第 64–65 行（run2）和第 68–69 行（run3）。per-task 的 cpus 和 memory 没有被日志直接打印，判据 (2) 是依据加载文件的静态组成和 Nextflow 配置合并语义得出的。
- INDEX 声称两份配置的 SHA-256 与 Root 78 回执一致（`serial.config` 为 `466571…`，`run.config` 为 `ec7b68…`）。我没有执行手段重算，只核对了回执文本。
- run3 和 run4 之后的运行结果与 journal（是否再次 OOM、run4 最终产出）没有导出。判据 (1) 的“避免再次整机 OOM”只能确认配置已按预期生效，无法确认 OOM 再没有发生。
- 重新提交时的内存余量依然紧张：run3 起跑时 `free` 显示已用 87 GiB、available 35 GiB。串行降低了风险，但机器上还有其他重任务（`heavy.slice` 已用 42.7G），不能排除再次 OOM。

### 复核方式（供 Root 在 4090 上自行执行，我没有执行）

- `sha256sum config/serial.config config/run.config`，应分别为 `466571…` 和 `ec7b68…`。
- `grep -n "maxForks" .nextflow.log*`，应看到 run2 的 0、run3 和 run4 的 1。
- `journalctl -k --since "13:46"` 查看 run3 和 run4 期间是否出现 `oom-killer`。

**Merge verdict（针对事后确认）：OK with notes。**