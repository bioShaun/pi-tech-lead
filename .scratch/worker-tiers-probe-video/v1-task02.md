<!-- 2026-10-05T23:38:11.070Z line 41 role=worker cwd=/project/tmp/tcuni_probe_video id=toolu_01WgNeCYFmcC5iuU9YLCVY3H -->
在 /project/tmp/tcuni_probe_video 用 Manim 制作科普动画「天成未来如何设计液相捕获探针」的后 4 个场景。无配音，靠屏幕字幕讲解，面向育种/科研客户。

环境：
- Manim 0.20.1 已装在 conda 环境里，调用方式 `./env/bin/manim`（不要另装，也不要改 env）。
- 中文字体 "Noto Sans CJK SC"。
- 共享样式在 `style.py`（只读，不要修改）：提供 FONT/BG/PRIMARY/ACCENT/TEXT_C/MUTED/BAD/GRADE/BASE 颜色，以及 zh(), caption(), step_title(n, s), probe(), dna_strand(seq)。场景文件第一行写 `from style import *`。
- 已有的 scenes_a.py 是前 5 个场景，可以参考写法，但不要修改。
- 临时文件不能放 /tmp。不要渲染 -qh/-qk 高清版本。

布局硬性要求（前几个场景出过的问题）：
- 主体内容必须撑满画面中部。Manim 坐标里，主体的包围盒宽度约 10–12 单位，垂直范围约 y∈[-2.6, 2.6]，即标题之下、字幕之上，并且垂直居中。不要把内容缩成一小团挤在上半屏。
- 标签字号不小于 24，标签之间、标签和图形之间不能重叠。

交付物：`scenes_b.py`，包含 4 个 Scene 类。字幕必须逐字使用，用 caption()，同一时刻只显示一条，换下一条时 FadeOut 旧的；每条字幕至少停留 2.5 秒。每个场景结尾把所有元素淡出，留到 BG 背景。

6. S6Annotation（约 14 秒）
   - step_title(4, "功能注释")
   - 画面：一段放大的基因结构示意，横跨画面：内含子用细线，外显子用 3 个较高的 ACCENT 色矩形，两端 UTR 用矮矩形，上方标注"基因"。画面上散布 5 个候选位点（小竖线+圆点）：外显子上 2 个，内含子 2 个，基因间区 1 个。依次给它们挂标签：外显子上的位点标 "高影响"（GRADE[1] 绿）或 "中等影响"（GRADE[2] 蓝），其他标 "低影响"/"非编码"（MUTED）。最后外显子上的两个位点放大并发光，表示优先保留。
   - 字幕 1："为每个位点注释所在基因与功能影响"
   - 字幕 2："落在基因、外显子上、功能影响更强的位点优先保留"

7. S7Selection（约 22 秒）
   - step_title(5, "择优布局")
   - 第一部分：一条很长的染色体横条，上面的候选探针（短竖线）分布很不均匀，有几处扎堆。随后执行"挑选"：扎堆处只保留 1 根，其余变灰淡出，留下的探针在全长上大致均匀分布（用 PRIMARY 色）。另有 2 根带锁标记（小方块+半圆弧）的必选探针（ACCENT 色），全程保留不动。染色体下方显示双向箭头标注"保持合理间距"。
   - 第二部分：染色体缩小上移，下方出现三个嵌套的同心圆角矩形（或同心圆），由内到外分别标注 "10K"、"50K"、"100K"，表示小面板是大面板的子集；旁边小字："升级面板，无需重新设计"。
   - 字幕 1："在预算内择优：全基因组均匀覆盖，探针之间保持合理间距"
   - 字幕 2："客户必选位点全程锁定，不会被替换"
   - 字幕 3："可设计嵌套面板，小面板是大面板的子集，升级无需重做"

8. S8Delivery（约 16 秒）
   - step_title(6, "交付报告")
   - 画面：一个"设计报告"文档卡片从中间展开成 2×2 网格的 4 个小图，全部用 Manim 画示意图，不需要真实数据：
     ① "覆盖密度"：几条横向染色体，上面是颜色深浅不一的小格子；
     ② "GC 分布"：直方图，钟形柱子，PRIMARY 色；
     ③ "功能区分布"：饼图，4 个扇区用 GRADE 色；
     ④ "探针清单"：表格示意，表头加 4 行灰色条。
     每个小图上方配标题文字。
   - 字幕 1："交付完整设计报告与探针清单"
   - 字幕 2："每条探针为何保留、为何淘汰，都有据可查"

9. S9Ending（约 10 秒）
   - 画面：上一幕元素全部消失后，中央先出现一句大字 "好的捕获，从好的探针设计开始"（size 48，白色），停留约 2.5 秒后上移变小；下方出现公司名 "天成未来  TCUNI"（PRIMARY，粗体，size 60）和副标题 "靶向捕获测序 · 为育种加速"（size 30）；最下方小字 "www.tcuni.com    <company-email>    <company-phone>"（MUTED，size 24）。最后整体淡出。
   - 本场景不使用 caption()。

另外写一个 `assemble.sh`，参数为质量档（l 或 h，默认 l）：
- 依次对 scenes_a.py 的 S1Opening S2Principle S3Targets S4Quality S5Specificity，和 scenes_b.py 的 S6Annotation S7Selection S8Delivery S9Ending 执行 `./env/bin/manim -q<档> --disable_caching <file> <Scene>`；
- 再用 ffmpeg concat demuxer 按这个顺序把 9 个 mp4 无重编码拼接成 `output/probe_design_<档>.mp4`。mp4 路径由 manim 的 media/videos/<文件名>/<分辨率帧率>/<Scene>.mp4 决定，l=480p15，h=1080p60。脚本里自动定位，不要写死错误的分辨率目录；
- 用 set -euo pipefail。

验收（这些是脚本产出任务，不需要 TDD）：
1. 逐个低清渲染 4 个新场景，全部无报错；报告每个场景的实际时长（ffprobe）。
2. 每个新场景用 ffmpeg 抽 3 帧（约 25%/60%/95% 时间点）放到 `frames/b/<场景名>_<n>.png`，并用读图工具亲自查看。确认主体撑满中部、没有越界、重叠或乱码；有问题就修好再重渲。
3. 运行 `bash assemble.sh l`，产出 output/probe_design_l.mp4，报告总时长。
4. 报告列出：文件路径、各场景时长、发现并修复了哪些问题、还剩哪些未解决的问题。