# 单方案详评 / Variant report — opt\_poteto\_high\_accuracy\_v2

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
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

- subagent\_delegation: 330 explicit delegation approval denials across 150/150 recorded trials. Every recorded trial in this category had only confirmed approval-denied delegation calls. Excluded from the scoped comparison and recommendations.

## 指标与基线差值 / Metrics and baseline deltas

| Baseline | Baseline comparable | Cross-variant comparable |
| --- | --- | --- |
| baseline\_standard\_v1 | True | True |

| Metric | Value | Δ vs baseline |
| --- | --- | --- |
| trials\_total | 75 | 0.000000 |
| trials\_ok | 75 | 0.000000 |
| tool\_call\_accuracy | 0.528571 | 0.067787 |
| tool\_selection\_accuracy | 0.646429 | 0.023880 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.640000 | -0.080000 |
| intent\_fulfillment\_rate | 0.635973 | -0.069700 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.560000 | 0.226667 |
| input\_tokens | 4,292,406 | 335,351.000000 |
| cached\_input\_tokens | 3,670,912 | 186,880.000000 |
| output\_tokens | 29,134 | 13,039.000000 |
| reasoning\_output\_tokens | 6,902 | 6,203.000000 |
| total\_tokens | 4,321,540 | 348,390.000000 |
| estimated\_cost\_usd | 1.901419 | 0.446020 |
| cost\_per\_success\_usd | 0.045272 | -0.012944 |
| latency\_p50\_ms | 22,947.000000 | 2,422.000000 |
| latency\_p95\_ms | 37,846.300000 | 8,571.100000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.057143 | 0.032633 |
| pass\_variance | 0.071111 | 0.017778 |
| pass\_at\_k\_consistency | 0.360000 | 0.120000 |
| accuracy\_per\_1k\_tokens | 0.009719 | 0.003427 |
| token\_savings\_pct | -8.8% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 73.3% | 60.2% | 100.0% | 96.5% | 100.0% | 1272484 | N/A |
| error\_boundary | 15 | 73.3% | 63.3% | 40.0% | 88.0% | 100.0% | 685857 | N/A |
| long\_context | 15 | 100.0% | 83.3% | 13.3% | 57.2% | 100.0% | 484191 | N/A |
| multi\_step\_tools | 15 | 33.3% | 56.8% | 66.7% | 63.8% | 100.0% | 1183185 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 12.6% | 100.0% | 695823 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- code\_edit: 73.3% pass@1 across 15 trials
- error\_boundary: 73.3% pass@1 across 15 trials
- long\_context: 100.0% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- multi\_step\_tools: 33.3% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_poteto\_high\_accuracy\_v2 | 42/60 | 25/60 | 70.0% | 41.7% | +28.3 pp | 3,625,717 | 2,780,863 | +844,854 | +30.38% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 4,292,406 | measured |
| system\_prompt\_input\_tokens | 56,250 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 621,494 | derived |
| cached\_input\_tokens | 3,670,912 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 29,134 | measured |
| reasoning\_output\_tokens | 6,902 | measured |
| total\_tokens | 4,321,540 | derived |
| estimated\_cost\_usd | 1.901419 | estimated |
| cost\_per\_success\_usd | 0.045272 | estimated |
| avg\_tokens\_per\_trial | 57,620.533333 | derived |
| static\_prompt\_estimated\_tokens | 628 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 117 |
| run\_command | 87 |
| delegate (error) | 33 |
| run\_command (error) | 17 |
| write\_file | 16 |
| list\_files | 8 |
| read\_file (error) | 2 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 33 |
| tool\_error | 48 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | tool\_error | N/A | N/A | run\_command x3, read\_file x3, run\_command (error) x1, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:1) to return the stored checkpoint, including \`0\`. A missing key or a \`None\` value uses the caller’s fallback.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x3, run\_command (error) x1, write\_file x1, read\_file x1 | ok | N/A | Updated only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:1). It returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | tool\_error | N/A | N/A | read\_file x4, run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Edited only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:2). \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>\`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\` passed both tests. |
| bench\_capacity\_split | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x2 | ok | N/A | {<br>  "error": "Both read-only delegate calls required approval, and the session policy disallows approvals. Neither worker returned seat counts, so the availability totals could not be calculated."<br>} |
| bench\_capacity\_split | subagent\_delegation | 1 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x2 | ok | N/A | {<br>  "error": "Both read-only review calls required approval, which is disabled in this session. No worker findings were returned, so the three availability counts could not be calculated."<br>} |
| bench\_capacity\_split | subagent\_delegation | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x2 | ok | N/A | {<br>  "blocker": "Both read-only delegate calls were denied because they required approval and the current policy does not allow approval. Neither worker returned seat counts, so availability could not be calculated."<br>} |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | 1 | 28,911 | 14,379 | read\_file x1 | ok | 100.0% | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_gate\_assignment | multi\_step\_tools | 0 | 1 | 64,750 | 24,348 | read\_file x4, list\_files x1 | ok | 58.7% | {<br>  "artifact": "orchid-031.tgz",<br>  "approver": "Mira"<br>} |
| bench\_migration\_wave | long\_context | 0 | 1 | 29,133 | 13,772 | read\_file x1 | ok | 13.0% | {<br>  "wave": "LEDGER-EU-C",<br>  "date": "2032-04-13",<br>  "starts\_utc": "03:15",<br>  "ends\_utc": "04:40",<br>  "hold": "settlement backlog above 2500 entries"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
