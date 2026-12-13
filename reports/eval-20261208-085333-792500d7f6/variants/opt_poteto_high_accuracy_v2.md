# 单方案详评 / Variant report — opt\_poteto\_high\_accuracy\_v2

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-085333-792500d7f6 |
| Provider | codex-oauth |
| Status | completed |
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

None.

## 指标与基线差值 / Metrics and baseline deltas

| Baseline | Baseline comparable | Cross-variant comparable |
| --- | --- | --- |
| baseline\_standard\_v1 | True | True |

| Metric | Value | Δ vs baseline |
| --- | --- | --- |
| trials\_total | 1 | 0.000000 |
| trials\_ok | 1 | 0.000000 |
| tool\_call\_accuracy | 0.428571 | -0.071429 |
| tool\_selection\_accuracy | 0.428571 | -0.071429 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 1.000000 | 0.000000 |
| intent\_fulfillment\_rate | 0.650000 | 0.000000 |
| judge\_scored\_trials | 1 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.000000 | 0.000000 |
| input\_tokens | 74,907 | 17,871.000000 |
| cached\_input\_tokens | 65,664 | 12,160.000000 |
| output\_tokens | 603 | 359.000000 |
| reasoning\_output\_tokens | 0 | 0.000000 |
| total\_tokens | 75,510 | 18,230.000000 |
| estimated\_cost\_usd | 0.031082 | 0.016228 |
| cost\_per\_success\_usd | N/A | N/A |
| latency\_p50\_ms | 29,045.000000 | 6,336.000000 |
| latency\_p95\_ms | 29,045.000000 | 6,336.000000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | 0.000000 |
| pass\_variance | 0.000000 | 0.000000 |
| pass\_at\_k\_consistency | 0.000000 | 0.000000 |
| accuracy\_per\_1k\_tokens | 0.000000 | 0.000000 |
| token\_savings\_pct | -31.8% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| multi\_step\_tools | 1 | 0.0% | 42.9% | 100.0% | 65.0% | 100.0% | 75510 |

### 优势 / Strengths

- N/A

### 薄弱场景 / Weaknesses

- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 74,907 | measured |
| system\_prompt\_input\_tokens | 750 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 9,243 | derived |
| cached\_input\_tokens | 65,664 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 603 | measured |
| reasoning\_output\_tokens | 0 | measured |
| total\_tokens | 75,510 | derived |
| estimated\_cost\_usd | 0.031082 | estimated |
| cost\_per\_success\_usd | N/A | unavailable |
| avg\_tokens\_per\_trial | 75,510.000000 | derived |
| static\_prompt\_estimated\_tokens | 628 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 4 |
| run\_command | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 1 |
| tool\_error | 1 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | read\_file x4, run\_command x3 | ok | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) with \`BIN-12,4\` and verified the trailing newline. The 4 units bring BIN-12 from 3 to its minimum of 7. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review assertion\_failure in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
