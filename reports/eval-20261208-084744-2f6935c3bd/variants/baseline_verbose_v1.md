# 单方案详评 / Variant report — baseline\_verbose\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-084744-2f6935c3bd |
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

- Run status is aborted\_budget. Results are partial.
- 8 planned variant(s) have no persisted trials.
- All recorded trials were interrupted by the budget guard. Rankings, frontier, and recommendations are unavailable.

## 指标与基线差值 / Metrics and baseline deltas

| Baseline | Baseline comparable | Cross-variant comparable |
| --- | --- | --- |
| baseline\_standard\_v1 | False | False |

| Metric | Value | Δ vs baseline |
| --- | --- | --- |
| trials\_total | 1 | N/A |
| trials\_ok | 0 | N/A |
| tool\_call\_accuracy | 0.500000 | N/A |
| tool\_selection\_accuracy | 0.500000 | N/A |
| argument\_validity\_rate | 1.000000 | N/A |
| error\_rate | 1.000000 | N/A |
| intent\_fulfillment\_rate | N/A | N/A |
| judge\_scored\_trials | 0 | N/A |
| judge\_coverage\_rate | 0.000000 | N/A |
| one\_shot\_pass\_rate | 0.000000 | N/A |
| input\_tokens | 58,596 | N/A |
| cached\_input\_tokens | 54,784 | N/A |
| output\_tokens | 237 | N/A |
| reasoning\_output\_tokens | 0 | N/A |
| total\_tokens | 58,833 | N/A |
| estimated\_cost\_usd | 0.015472 | N/A |
| cost\_per\_success\_usd | N/A | N/A |
| latency\_p50\_ms | 17,596.000000 | N/A |
| latency\_p95\_ms | 17,596.000000 | N/A |
| avg\_turns | 1.000000 | N/A |
| redundant\_tool\_call\_rate | 0.000000 | N/A |
| pass\_variance | 0.000000 | N/A |
| pass\_at\_k\_consistency | 0.000000 | N/A |
| accuracy\_per\_1k\_tokens | 0.000000 | N/A |
| token\_savings\_pct | N/A | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| multi\_step\_tools | 1 | 0.0% | 50.0% | 100.0% | N/A | 0.0% | 58833 |

### 优势 / Strengths

- N/A

### 薄弱场景 / Weaknesses

- multi\_step\_tools: 0.0% pass@1 across 1 trials

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 58,596 | measured |
| system\_prompt\_input\_tokens | 926 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 3,812 | derived |
| cached\_input\_tokens | 54,784 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 237 | measured |
| reasoning\_output\_tokens | 0 | measured |
| total\_tokens | 58,833 | derived |
| estimated\_cost\_usd | 0.015472 | estimated |
| cost\_per\_success\_usd | N/A | unavailable |
| avg\_tokens\_per\_trial | 58,833.000000 | derived |
| static\_prompt\_estimated\_tokens | 926 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 2 |
| run\_command | 2 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 1 |
| budget\_aborted | 1 |
| tool\_error | 1 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_dock\_restock | multi\_step\_tools | 0 | budget\_aborted | assertion\_failure, tool\_error, budget\_aborted | Evaluation token or cost budget exceeded. | tool\_called: tool\_called assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x2, read\_file x2 | skipped | N/A | Created \[transfer\_request.txt\](\[sandbox\]/transfer\_request.txt) with exactly one line, \`BIN-12,4\`, followed by a newline. The four units bring BIN-12 from 3 to its minimum of 7. |

### 代表性成功 / Representative success excerpts

N/A

## 改进建议 / Recommendations

- Review assertion\_failure in the sampled traces before revising this variant.
- Re-run the weakest task categories after changes to verify gains.
- Run the same task and trial set as the baseline to measure deltas.
