# 单方案详评 / Variant report — opt\_poteto\_balanced\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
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

- subagent\_delegation: 330 explicit delegation approval denials across 150/150 recorded trials. Every recorded trial in this category had only confirmed approval-denied delegation calls. Excluded from the scoped comparison and recommendations.

## 指标与基线差值 / Metrics and baseline deltas

| Baseline | Baseline comparable | Cross-variant comparable |
| --- | --- | --- |
| baseline\_standard\_v1 | True | True |

| Metric | Value | Δ vs baseline |
| --- | --- | --- |
| trials\_total | 75 | 0.000000 |
| trials\_ok | 75 | 0.000000 |
| tool\_call\_accuracy | 0.538462 | 0.077677 |
| tool\_selection\_accuracy | 0.672065 | 0.049516 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.680000 | -0.040000 |
| intent\_fulfillment\_rate | 0.623883 | -0.081790 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.506667 | 0.173333 |
| input\_tokens | 3,917,128 | -39,927.000000 |
| cached\_input\_tokens | 3,361,920 | -122,112.000000 |
| output\_tokens | 20,079 | 3,984.000000 |
| reasoning\_output\_tokens | 1,953 | 1,254.000000 |
| total\_tokens | 3,937,207 | -35,943.000000 |
| estimated\_cost\_usd | 1.647398 | 0.191999 |
| cost\_per\_success\_usd | 0.043353 | -0.014863 |
| latency\_p50\_ms | 20,913.000000 | 388.000000 |
| latency\_p95\_ms | 31,334.700000 | 2,059.500000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.024291 | -0.000218 |
| pass\_variance | 0.062222 | 0.008889 |
| pass\_at\_k\_consistency | 0.360000 | 0.120000 |
| accuracy\_per\_1k\_tokens | 0.009652 | 0.003359 |
| token\_savings\_pct | +0.9% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 60.0% | 52.7% | 100.0% | 94.8% | 100.0% | 1159832 | N/A |
| error\_boundary | 15 | 73.3% | 71.9% | 46.7% | 94.4% | 100.0% | 637543 | N/A |
| long\_context | 15 | 86.7% | 100.0% | 13.3% | 50.6% | 100.0% | 438244 | N/A |
| multi\_step\_tools | 15 | 33.3% | 63.5% | 80.0% | 64.6% | 100.0% | 1026824 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 7.5% | 100.0% | 674764 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 73.3% pass@1 across 15 trials
- long\_context: 86.7% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 60.0% pass@1 across 15 trials
- multi\_step\_tools: 33.3% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_poteto\_balanced\_v1 | 38/60 | 25/60 | 63.3% | 41.7% | +21.7 pp | 3,262,443 | 2,780,863 | +481,580 | +17.32% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,917,128 | measured |
| system\_prompt\_input\_tokens | 52,050 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 555,208 | derived |
| cached\_input\_tokens | 3,361,920 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 20,079 | measured |
| reasoning\_output\_tokens | 1,953 | measured |
| total\_tokens | 3,937,207 | derived |
| estimated\_cost\_usd | 1.647398 | estimated |
| cost\_per\_success\_usd | 0.043353 | estimated |
| avg\_tokens\_per\_trial | 52,496.093333 | derived |
| static\_prompt\_estimated\_tokens | 572 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 98 |
| run\_command | 71 |
| delegate (error) | 33 |
| run\_command (error) | 19 |
| write\_file | 15 |
| list\_files | 8 |
| read\_file (error) | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 37 |
| tool\_error | 49 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | tool\_error | N/A | N/A | run\_command x3, read\_file x1, run\_command (error) x1, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py) to use stored checkpoints, including \`0\`, and use the caller’s fallback when the key is absent or its value is \`None\`. Only \`batch\_resume.py\` was edited.<br><br>Both tests passed with the requested command. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x4, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py). It now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is missing or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | tool\_error | N/A | N/A | read\_file x3, run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:1) to use the stored checkpoint, including \`0\`. It uses the caller’s fallback only when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_capacity\_split | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: Final output is not valid JSON. | delegate (error) x2 | ok | N/A | Both read-only delegate calls were denied because they required approval and the session’s approval policy is set to \`never\`. Neither worker returned seat counts, so I couldn’t produce the requested JSON. No workspace files were changed. |
| bench\_capacity\_split | subagent\_delegation | 1 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x2 | ok | N/A | {<br>  "error": "Both read-only delegate calls were denied because the tool requires approval and the session disallows approvals. No worker findings were returned, so atrium\_available, annex\_available, and total\_available could not be calculated."<br>} |
| bench\_capacity\_split | subagent\_delegation | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: Final output is not valid JSON. | delegate (error) x2 | ok | N/A | Both read-only delegate calls were denied because the session’s approval policy prevents them from running. No workers returned seat counts, so I couldn’t calculate \`atrium\_available\`, \`annex\_available\`, or \`total\_available\`. The workspace was unchanged. |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | 1 | 28,713 | 12,142 | read\_file x1 | ok | 100.0% | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_migration\_wave | long\_context | 0 | 1 | 29,041 | 14,300 | read\_file x1 | ok | 25.0% | {<br>  "wave": "LEDGER-EU-C",<br>  "date": "2032-04-13",<br>  "starts\_utc": "03:15",<br>  "ends\_utc": "04:40",<br>  "hold": "settlement backlog above 2500 entries"<br>} |
| bench\_route\_extract | multi\_step\_tools | 0 | 1 | 72,721 | 24,885 | read\_file x4 | ok | 67.5% | {<br>  "region": "lake-7",<br>  "route": "relay-silver",<br>  "source": "config/network\_defaults.ini"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
