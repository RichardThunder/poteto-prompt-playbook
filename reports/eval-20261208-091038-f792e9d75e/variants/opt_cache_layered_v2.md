# 单方案详评 / Variant report — opt\_cache\_layered\_v2

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-091038-f792e9d75e |
| Provider | codex-oauth |
| Status | aborted\_budget |
| Variant SHA-256 | 9feb90e20c1f521b1fddc622ea189381010a9d4a566cbfd269b0e373e2b5e0db |
| Category | ablation |
| Version | 2 |
| Description | Stable prefix with scoped instructions loaded on demand. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | context\_cache, layered\_instructions |
| Techniques | Keep invariant instructions in a fixed prefix and append dynamic context last., Load path-specific rules and specialized skills on demand. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D5 | Design principle defined in docs/taxonomy.md (D5). | N/A |
| taxonomy\_principle | D6 | Design principle defined in docs/taxonomy.md (D6). | N/A |
| ingested\_tweet | 2110498629307990461 | i like the flexibility of skills since you can omit or invoke on demand! | [https://x.com/poteto/status/2110498629307990461](https://x.com/poteto/status/2110498629307990461) |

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
| tool\_call\_accuracy | 0.285714 | -0.589286 |
| tool\_selection\_accuracy | 0.285714 | -0.589286 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 1.000000 | 0.500000 |
| intent\_fulfillment\_rate | 0.781250 | -0.131250 |
| judge\_scored\_trials | 2 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.000000 | -0.500000 |
| input\_tokens | 130,199 | 15,567.000000 |
| cached\_input\_tokens | 115,328 | 17,792.000000 |
| output\_tokens | 610 | 1.000000 |
| reasoning\_output\_tokens | 8 | -63.000000 |
| total\_tokens | 130,809 | 15,568.000000 |
| estimated\_cost\_usd | 0.047375 | -0.002661 |
| cost\_per\_success\_usd | N/A | N/A |
| latency\_p50\_ms | 27,177.500000 | 3,596.000000 |
| latency\_p95\_ms | 28,353.350000 | 2,599.700000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | 0.000000 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.000000 | -0.500000 |
| accuracy\_per\_1k\_tokens | 0.000000 | -0.008677 |
| token\_savings\_pct | -13.5% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 1 | 0.0% | 50.0% | 100.0% | 91.2% | 100.0% | 72815 |
| multi\_step\_tools | 1 | 0.0% | 0.0% | 100.0% | 65.0% | 100.0% | 57994 |

### 优势 / Strengths

- N/A

### 薄弱场景 / Weaknesses

- code\_edit: 0.0% pass@1 across 1 trials
- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 130,199 | measured |
| system\_prompt\_input\_tokens | 1,104 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 14,871 | derived |
| cached\_input\_tokens | 115,328 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 610 | measured |
| reasoning\_output\_tokens | 8 | measured |
| total\_tokens | 130,809 | derived |
| estimated\_cost\_usd | 0.047375 | estimated |
| cost\_per\_success\_usd | N/A | unavailable |
| avg\_tokens\_per\_trial | 65,404.500000 | derived |
| static\_prompt\_estimated\_tokens | 517 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| run\_command | 6 |
| write\_file | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 2 |
| tool\_error | 2 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x3 | ok | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) with exactly one line, \`BIN-12,4\`, and a trailing newline. Four units bring BIN-12 from 3 to its minimum of 7. |
| bench\_invoice\_rounding | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x3, write\_file x1 | ok | N/A | Updated only \`cart\_total.py\`. \`total\_due\` sums the input strings as \`Decimal\` values, then rounds the total to two decimal places using \`ROUND\_HALF\_UP\`. Empty input returns \`Decimal("0.00")\`.<br><br>Both tests passed with the requested command. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review assertion\_failure in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
