# 单方案详评 / Variant report — baseline\_standard\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-091038-f792e9d75e |
| Provider | codex-oauth |
| Status | aborted\_budget |
| Variant SHA-256 | ad9b481e846a59215cd366b7001767c2fe9342ad0724b8915715b7ba22559677 |
| Category | baseline |
| Version | 1 |
| Description | General-purpose engineering assistant control. |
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
| tool\_call\_accuracy | 0.875000 | 0.000000 |
| tool\_selection\_accuracy | 0.875000 | 0.000000 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.500000 | 0.000000 |
| intent\_fulfillment\_rate | 0.912500 | 0.000000 |
| judge\_scored\_trials | 2 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.500000 | 0.000000 |
| input\_tokens | 114,632 | 0.000000 |
| cached\_input\_tokens | 97,536 | 0.000000 |
| output\_tokens | 609 | 0.000000 |
| reasoning\_output\_tokens | 71 | 0.000000 |
| total\_tokens | 115,241 | 0.000000 |
| estimated\_cost\_usd | 0.050036 | 0.000000 |
| cost\_per\_success\_usd | 0.050036 | 0.000000 |
| latency\_p50\_ms | 23,581.500000 | 0.000000 |
| latency\_p95\_ms | 25,753.650000 | 0.000000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | 0.000000 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.500000 | 0.000000 |
| accuracy\_per\_1k\_tokens | 0.008677 | 0.000000 |
| token\_savings\_pct | +0.0% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 1 | 100.0% | 100.0% | 0.0% | 100.0% | 100.0% | 58073 |
| multi\_step\_tools | 1 | 0.0% | 75.0% | 100.0% | 82.5% | 100.0% | 57168 |

### 优势 / Strengths

- code\_edit: 100.0% pass@1 across 1 trials

### 薄弱场景 / Weaknesses

- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 114,632 | measured |
| system\_prompt\_input\_tokens | 882 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 17,096 | derived |
| cached\_input\_tokens | 97,536 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 609 | measured |
| reasoning\_output\_tokens | 71 | measured |
| total\_tokens | 115,241 | derived |
| estimated\_cost\_usd | 0.050036 | estimated |
| cost\_per\_success\_usd | 0.050036 | estimated |
| avg\_tokens\_per\_trial | 57,620.500000 | derived |
| static\_prompt\_estimated\_tokens | 441 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 5 |
| run\_command | 2 |
| write\_file | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 1 |
| tool\_error | 1 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | read\_file x3, run\_command x1 | ok | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) with a single line, \`BIN-12,4\`, and a trailing newline. Four units bring BIN-12 from 3 to its minimum of 7. |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_invoice\_rounding | code\_edit | 0 | 1 | 58,073 | 25,995 | read\_file x2, write\_file x1, run\_command x1 | ok | 100.0% | Updated only \`cart\_total.py\`. \`total\_due\` sums the input strings as \`Decimal\` values, then rounds the total to two decimal places using \`ROUND\_HALF\_UP\`.<br><br>\`python -B -m pytest -p no:cacheprovider -q test\_cart\_total.py\` passed both tests. |

## 改进建议 / Recommendations

- Review assertion\_failure in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
