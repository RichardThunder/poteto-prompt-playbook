# M5 历史预算中止与重测

三条历史记录因超过当时的单题 Token 上限而中止。各记录对应的正式评测试验均已完成执行及真实裁判评分。表中的索引从 0 开始，由运行 ID、题目、方案和索引共同定位一条试验回执。

| 原运行 · 索引 | 题目 | 方案 | 原执行用量 | 正式重测运行 · 索引 | 裁判意图分 | 一次通过 |
| --- | --- | --- | ---: | --- | ---: | --- |
| `eval-20261208-084744-2f6935c3bd` · 0 | `bench_dock_restock` | `baseline_standard_v1` | 57,347 | `eval-20261208-094819-97e3dc1a65` · 0 | 0.7375 | 否 |
| `eval-20261208-084744-2f6935c3bd` · 0 | `bench_dock_restock` | `baseline_verbose_v1` | 58,833 | `eval-20261208-094819-97e3dc1a65` · 0 | 0.6500 | 否 |
| `eval-20261208-091038-f792e9d75e` · 0 | `bench_invoice_rounding` | `opt_poteto_high_accuracy_v2` | 134,810 | `eval-20261208-094819-97e3dc1a65` · 0 | 0.8250 | 否 |

逐条核对了题目 ID、题集 SHA-256、方案 SHA-256、执行与裁判模型及计价参数。题集为 `default` v5，执行和裁判均为 `gpt-6.2-sol`。题集及方案哈希见[探索性矩阵元数据](m5-exploratory-matrix.json)。

历史上限分别为 40,000 和 120,000 Token，正式轮启动时的单题上限为 400,000 Token。三条原始中止记录继续保留在 SQLite；正式回执按正式矩阵各计入一次。本表可在忽略目录 `data/raw/m5-formal/` 使用 `python3 data/raw/m5-formal/retries.py` 从 SQLite 重建关联。此前另有一次 `gpt-5.4` 在模型可用性预检被拒绝，未触发试验预算上限。
