# 单方案详评 / Variant report — opt\_poteto\_high\_accuracy\_v2

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-091038-f792e9d75e |
| Provider | codex-oauth |
| Status | aborted\_budget |
| Variant SHA-256 | 3760966c592119b51437ccffd321f7750b9ad2a8ca48afb2789db6e82963b132 |
| Category | composite |
| Version | 2 |
| Description | Evidence checkpoints for complex tool and delegation workflows. |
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
| ingested\_tweet | 2110498629307990461 | i like the flexibility of skills since you can omit or invoke on demand! | [https://x.com/poteto/status/2110498629307990461](https://x.com/poteto/status/2110498629307990461) |
| ingested\_tweet | 2130101150418346219 | having deterministic checks ensures a standard quality across every builder - even designers and PMs contributing code | [https://x.com/poteto/status/2130101150418346219](https://x.com/poteto/status/2130101150418346219) |
| ingested\_tweet | 2123208699309347294 | there's also a /correct skill you can try that's a shortcut to make your agent reflect on its mistakes and then build the deterministic checks for you | [https://x.com/poteto/status/2123208699309347294](https://x.com/poteto/status/2123208699309347294) |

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
| trials\_ok | 1 | -1.000000 |
| tool\_call\_accuracy | 0.571429 | -0.303571 |
| tool\_selection\_accuracy | 0.571429 | -0.303571 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 1.000000 | 0.500000 |
| intent\_fulfillment\_rate | 0.650000 | -0.175000 |
| judge\_scored\_trials | 1 | -1.000000 |
| judge\_coverage\_rate | 0.500000 | -0.500000 |
| one\_shot\_pass\_rate | 0.000000 | -0.500000 |
| input\_tokens | 222,755 | 108,123.000000 |
| cached\_input\_tokens | 200,704 | 103,168.000000 |
| output\_tokens | 3,518 | 2,909.000000 |
| reasoning\_output\_tokens | 1,746 | 1,675.000000 |
| total\_tokens | 226,273 | 111,032.000000 |
| estimated\_cost\_usd | 0.099352 | 0.049317 |
| cost\_per\_success\_usd | N/A | N/A |
| latency\_p50\_ms | 53,899.000000 | 30,317.500000 |
| latency\_p95\_ms | 73,137.400000 | 47,383.750000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.142857 | 0.142857 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.000000 | -0.500000 |
| accuracy\_per\_1k\_tokens | 0.000000 | -0.008677 |
| token\_savings\_pct | -96.3% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 1 | 0.0% | 69.2% | 100.0% | N/A | 0.0% | 134810 |
| multi\_step\_tools | 1 | 0.0% | 37.5% | 100.0% | 65.0% | 100.0% | 91463 |

### 优势 / Strengths

- N/A

### 薄弱场景 / Weaknesses

- code\_edit: 0.0% pass@1 across 1 trials
- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 222,755 | measured |
| system\_prompt\_input\_tokens | 1,500 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 22,051 | derived |
| cached\_input\_tokens | 200,704 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 3,518 | measured |
| reasoning\_output\_tokens | 1,746 | measured |
| total\_tokens | 226,273 | derived |
| estimated\_cost\_usd | 0.099352 | estimated |
| cost\_per\_success\_usd | N/A | unavailable |
| avg\_tokens\_per\_trial | 113,136.500000 | derived |
| static\_prompt\_estimated\_tokens | 628 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 9 |
| run\_command | 8 |
| write\_file | 2 |
| list\_files | 1 |
| run\_command (error) | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 1 |
| budget\_aborted | 1 |
| tool\_error | 2 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | read\_file x4, run\_command x3, list\_files x1 | ok | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) and verified it contains only \`BIN-12,4\` followed by a newline. The 4 units bring BIN-12 from 3 to its minimum of 7. |
| bench\_invoice\_rounding | code\_edit | 0 | budget\_aborted | tool\_error, budget\_aborted | Evaluation token or cost budget exceeded. | N/A | run\_command x5, read\_file x5, write\_file x2, run\_command (error) x1 | skipped | N/A | Updated only \[cart\_total.py\](\[sandbox\]/cart\_total.py). \`total\_due\` sums the inputs as \`Decimal\` values with enough precision to avoid intermediate rounding, then rounds the total half up to two decimal places.<br><br>The requested pytest command passed both tests. Three additional precision checks also passed. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review tool\_error in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
