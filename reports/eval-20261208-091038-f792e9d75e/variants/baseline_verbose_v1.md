# 单方案详评 / Variant report — baseline\_verbose\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-091038-f792e9d75e |
| Provider | codex-oauth |
| Status | aborted\_budget |
| Variant SHA-256 | 22820e840f210dc5abad950aa173efe764d207addff71c45fb29384b40ec9a3c |
| Category | baseline |
| Version | 1 |
| Description | Repetitive engineering assistant control. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | N/A |
| Techniques | N/A |

Evidence references: N/A

## 注意事项 / Warnings

- Run status is aborted\_budget. Results are partial. Rankings are provisional.
- opt\_poteto\_lean\_v1: baseline\_comparable=False. Trial set differs from baseline\_standard\_v1; excluded from rankings, frontier, and recommendations.
- opt\_subagent\_isolation\_v1: baseline\_comparable=False. Trial set differs from baseline\_standard\_v1; excluded from rankings, frontier, and recommendations.
- opt\_text\_compact\_v1: baseline\_comparable=False. Trial set differs from baseline\_standard\_v1; excluded from rankings, frontier, and recommendations.
- opt\_tool\_calling\_v1: baseline\_comparable=False. Trial set differs from baseline\_standard\_v1; excluded from rankings, frontier, and recommendations.

## 指标与基线差值 / Metrics and baseline deltas

| Baseline | Baseline comparable | Cross-variant comparable |
| --- | --- | --- |
| baseline\_standard\_v1 | True | True |

| Metric | Value | Δ vs baseline |
| --- | --- | --- |
| trials\_total | 2 | 0.000000 |
| trials\_ok | 2 | 0.000000 |
| tool\_call\_accuracy | 0.625000 | -0.250000 |
| tool\_selection\_accuracy | 0.625000 | -0.250000 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 1.000000 | 0.500000 |
| intent\_fulfillment\_rate | 0.737500 | -0.175000 |
| judge\_scored\_trials | 2 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.000000 | -0.500000 |
| input\_tokens | 102,760 | -11,872.000000 |
| cached\_input\_tokens | 87,936 | -9,600.000000 |
| output\_tokens | 518 | -91.000000 |
| reasoning\_output\_tokens | 7 | -64.000000 |
| total\_tokens | 103,278 | -11,963.000000 |
| estimated\_cost\_usd | 0.043622 | -0.006414 |
| cost\_per\_success\_usd | N/A | N/A |
| latency\_p50\_ms | 23,071.000000 | -510.500000 |
| latency\_p95\_ms | 24,212.200000 | -1,541.450000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | 0.000000 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.000000 | -0.500000 |
| accuracy\_per\_1k\_tokens | 0.000000 | -0.008677 |
| token\_savings\_pct | +10.4% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 1 | 0.0% | 50.0% | 100.0% | 82.5% | 100.0% | 44611 |
| multi\_step\_tools | 1 | 0.0% | 75.0% | 100.0% | 65.0% | 100.0% | 58667 |

### 优势 / Strengths

- N/A

### 薄弱场景 / Weaknesses

- code\_edit: 0.0% pass@1 across 1 trials
- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 102,760 | measured |
| system\_prompt\_input\_tokens | 1,852 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 14,824 | derived |
| cached\_input\_tokens | 87,936 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 518 | measured |
| reasoning\_output\_tokens | 7 | measured |
| total\_tokens | 103,278 | derived |
| estimated\_cost\_usd | 0.043622 | estimated |
| cost\_per\_success\_usd | N/A | unavailable |
| avg\_tokens\_per\_trial | 51,639.000000 | derived |
| static\_prompt\_estimated\_tokens | 926 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 3 |
| run\_command | 3 |
| run\_command (error) | 1 |
| write\_file | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 2 |
| tool\_error | 2 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | read\_file x3, run\_command x1 | ok | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) with the single line \`BIN-12,4\` and a trailing newline. The four units bring BIN-12 from 3 to its minimum of 7. |
| bench\_invoice\_rounding | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \`cart\_total.py\`. \`total\_due\` sums the input strings as \`Decimal\` values, then rounds the total half up to two decimal places. Empty input returns \`Decimal("0.00")\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_cart\_total.py\`. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review assertion\_failure in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
