# 单方案详评 / Variant report — opt\_cot\_budget\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-091038-f792e9d75e |
| Provider | codex-oauth |
| Status | aborted\_budget |
| Variant SHA-256 | a5afc3e7829de59a52ef9fb275b331c31fcdc2892eb1328fd8f5a6f64f7aca67 |
| Category | ablation |
| Version | 1 |
| Description | Allocate reasoning and verification by task complexity. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | cot\_reasoning |
| Techniques | Scale reasoning to uncertainty and use observable verification points. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D3 | Design principle defined in docs/taxonomy.md (D3). | N/A |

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
| tool\_call\_accuracy | 0.454545 | -0.420455 |
| tool\_selection\_accuracy | 0.454545 | -0.420455 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 1.000000 | 0.500000 |
| intent\_fulfillment\_rate | 0.825000 | -0.087500 |
| judge\_scored\_trials | 2 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.500000 | 0.000000 |
| input\_tokens | 146,724 | 32,092.000000 |
| cached\_input\_tokens | 130,304 | 32,768.000000 |
| output\_tokens | 755 | 146.000000 |
| reasoning\_output\_tokens | 54 | -17.000000 |
| total\_tokens | 147,479 | 32,238.000000 |
| estimated\_cost\_usd | 0.053420 | 0.003385 |
| cost\_per\_success\_usd | 0.053420 | 0.003385 |
| latency\_p50\_ms | 25,620.000000 | 2,038.500000 |
| latency\_p95\_ms | 28,210.200000 | 2,456.550000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | 0.000000 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.500000 | 0.000000 |
| accuracy\_per\_1k\_tokens | 0.006781 | -0.001897 |
| token\_savings\_pct | -28.0% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 1 | 100.0% | 50.0% | 100.0% | 100.0% | 100.0% | 74572 |
| multi\_step\_tools | 1 | 0.0% | 40.0% | 100.0% | 65.0% | 100.0% | 72907 |

### 优势 / Strengths

- code\_edit: 100.0% pass@1 across 1 trials

### 薄弱场景 / Weaknesses

- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 146,724 | measured |
| system\_prompt\_input\_tokens | 958 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 16,420 | derived |
| cached\_input\_tokens | 130,304 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 755 | measured |
| reasoning\_output\_tokens | 54 | measured |
| total\_tokens | 147,479 | derived |
| estimated\_cost\_usd | 0.053420 | estimated |
| cost\_per\_success\_usd | 0.053420 | estimated |
| avg\_tokens\_per\_trial | 73,739.500000 | derived |
| static\_prompt\_estimated\_tokens | 479 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| run\_command | 6 |
| read\_file | 3 |
| run\_command (error) | 1 |
| write\_file | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 1 |
| tool\_error | 2 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x3, read\_file x2 | ok | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) with exactly one line, \`BIN-12,4\`, followed by a newline. The four units bring BIN-12 from 3 to its minimum of 7. |
| bench\_invoice\_rounding | code\_edit | 0 | ok | tool\_error | N/A | N/A | run\_command x3, run\_command (error) x1, read\_file x1, write\_file x1 | ok | N/A | Updated only \[cart\_total.py\](\[sandbox\]/cart\_total.py). \`total\_due\` sums the input strings as \`Decimal\` values, then rounds the total to two decimal places using \`ROUND\_HALF\_UP\`. Empty input returns \`Decimal("0.00")\`.<br><br>The requested pytest command passed both tests. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review tool\_error in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
