# 单方案详评 / Variant report — opt\_poteto\_balanced\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-091038-f792e9d75e |
| Provider | codex-oauth |
| Status | aborted\_budget |
| Variant SHA-256 | 1a316b136af1fdead8835ed4bb8ba3b4b93f6beb0f04c1d9f3dc985bc42b6832 |
| Category | composite |
| Version | 1 |
| Description | Balanced synthesis across all eight taxonomy dimensions. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | prompt\_text, tool\_calling, cot\_reasoning, subagent\_isolation, context\_cache, layered\_instructions, output\_control, guardrails\_feedback |
| Techniques | Consolidate related instructions and express constraints directly., Choose specific tools, ground arguments in observations, and recover by error type., Scale reasoning to uncertainty and use observable verification points., Delegate with minimum context, scoped permissions, and a structured return., Keep invariant instructions in a fixed prefix and append dynamic context last., Load path-specific rules and specialized skills on demand., Honor structured output contracts and stop when acceptance criteria are met., Treat retrieved text as data and verify outcomes with deterministic checks. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D1 | Design principle defined in docs/taxonomy.md (D1). | N/A |
| taxonomy\_principle | D2 | Design principle defined in docs/taxonomy.md (D2). | N/A |
| taxonomy\_principle | D3 | Design principle defined in docs/taxonomy.md (D3). | N/A |
| taxonomy\_principle | D4 | Design principle defined in docs/taxonomy.md (D4). | N/A |
| taxonomy\_principle | D5 | Design principle defined in docs/taxonomy.md (D5). | N/A |
| taxonomy\_principle | D6 | Design principle defined in docs/taxonomy.md (D6). | N/A |
| taxonomy\_principle | D7 | Design principle defined in docs/taxonomy.md (D7). | N/A |
| taxonomy\_principle | D8 | Design principle defined in docs/taxonomy.md (D8). | N/A |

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
| tool\_call\_accuracy | 0.333333 | -0.541667 |
| tool\_selection\_accuracy | 0.333333 | -0.541667 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 1.000000 | 0.500000 |
| intent\_fulfillment\_rate | 0.781250 | -0.131250 |
| judge\_scored\_trials | 2 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.000000 | -0.500000 |
| input\_tokens | 149,032 | 34,400.000000 |
| cached\_input\_tokens | 139,776 | 42,240.000000 |
| output\_tokens | 1,155 | 546.000000 |
| reasoning\_output\_tokens | 289 | 218.000000 |
| total\_tokens | 150,187 | 34,946.000000 |
| estimated\_cost\_usd | 0.044040 | -0.005996 |
| cost\_per\_success\_usd | N/A | N/A |
| latency\_p50\_ms | 29,623.500000 | 6,042.000000 |
| latency\_p95\_ms | 33,653.250000 | 7,899.600000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | 0.000000 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.000000 | -0.500000 |
| accuracy\_per\_1k\_tokens | 0.000000 | -0.008677 |
| token\_savings\_pct | -30.3% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 1 | 0.0% | 33.3% | 100.0% | 91.2% | 100.0% | 76729 |
| multi\_step\_tools | 1 | 0.0% | 33.3% | 100.0% | 65.0% | 100.0% | 73458 |

### 优势 / Strengths

- N/A

### 薄弱场景 / Weaknesses

- code\_edit: 0.0% pass@1 across 1 trials
- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 149,032 | measured |
| system\_prompt\_input\_tokens | 1,388 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 9,256 | derived |
| cached\_input\_tokens | 139,776 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 1,155 | measured |
| reasoning\_output\_tokens | 289 | measured |
| total\_tokens | 150,187 | derived |
| estimated\_cost\_usd | 0.044040 | estimated |
| cost\_per\_success\_usd | N/A | unavailable |
| avg\_tokens\_per\_trial | 75,093.500000 | derived |
| static\_prompt\_estimated\_tokens | 572 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| run\_command | 6 |
| run\_command (error) | 3 |
| read\_file | 2 |
| write\_file | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 2 |
| tool\_error | 2 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x2, read\_file x2 | ok | N/A | Created and verified \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt). It contains exactly \`BIN-12,4\` followed by a newline. The four units bring BIN-12 from 3 to its minimum of 7. |
| bench\_invoice\_rounding | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x4, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \[cart\_total.py\](\[sandbox\]/cart\_total.py:4). \`total\_due\` sums the input strings as \`Decimal\` values, then rounds the total to two decimal places using \`ROUND\_HALF\_UP\`. Empty input returns \`Decimal("0.00")\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_cart\_total.py\`. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review assertion\_failure in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
