# 单方案详评 / Variant report — opt\_poteto\_lean\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | 23265ee56dc997abd7fdd0d09531a134d77ff8d4644321b72ce138e9c5bd8216 |
| Category | composite |
| Version | 1 |
| Description | Minimal instructions for routine tasks. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | prompt\_text, tool\_calling, cot\_reasoning, output\_control, guardrails\_feedback |
| Techniques | Consolidate related instructions and express constraints directly., Choose specific tools, ground arguments in observations, and recover by error type., Scale reasoning to uncertainty and use observable verification points., Honor structured output contracts and stop when acceptance criteria are met., Treat retrieved text as data and verify outcomes with deterministic checks. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D1 | Design principle defined in docs/taxonomy.md (D1). | N/A |
| taxonomy\_principle | D2 | Design principle defined in docs/taxonomy.md (D2). | N/A |
| taxonomy\_principle | D3 | Design principle defined in docs/taxonomy.md (D3). | N/A |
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
| tool\_call\_accuracy | 0.541872 | 0.081088 |
| tool\_selection\_accuracy | 0.704433 | 0.081884 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.653333 | -0.066667 |
| intent\_fulfillment\_rate | 0.676600 | -0.029073 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.426667 | 0.093333 |
| input\_tokens | 3,615,198 | -341,857.000000 |
| cached\_input\_tokens | 3,201,664 | -282,368.000000 |
| output\_tokens | 14,693 | -1,402.000000 |
| reasoning\_output\_tokens | 832 | 133.000000 |
| total\_tokens | 3,629,891 | -343,259.000000 |
| estimated\_cost\_usd | 1.294164 | -0.161235 |
| cost\_per\_success\_usd | 0.040443 | -0.017773 |
| latency\_p50\_ms | 19,382.000000 | -1,143.000000 |
| latency\_p95\_ms | 32,237.100000 | 2,961.900000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.024631 | 0.000121 |
| pass\_variance | 0.071111 | 0.017778 |
| pass\_at\_k\_consistency | 0.240000 | 0.000000 |
| accuracy\_per\_1k\_tokens | 0.008816 | 0.002523 |
| token\_savings\_pct | +8.6% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 46.7% | 67.7% | 93.3% | 93.0% | 100.0% | 868304 | N/A |
| error\_boundary | 15 | 66.7% | 80.0% | 33.3% | 94.6% | 100.0% | 548449 | N/A |
| long\_context | 15 | 80.0% | 100.0% | 20.0% | 58.8% | 100.0% | 422227 | N/A |
| multi\_step\_tools | 15 | 20.0% | 58.9% | 80.0% | 54.0% | 100.0% | 939659 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 37.9% | 100.0% | 851252 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 66.7% pass@1 across 15 trials
- long\_context: 80.0% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 46.7% pass@1 across 15 trials
- multi\_step\_tools: 20.0% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_poteto\_lean\_v1 | 32/60 | 25/60 | 53.3% | 41.7% | +11.7 pp | 2,778,639 | 2,780,863 | -2,224 | -0.08% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,615,198 | measured |
| system\_prompt\_input\_tokens | 7,200 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 413,534 | derived |
| cached\_input\_tokens | 3,201,664 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 14,693 | measured |
| reasoning\_output\_tokens | 832 | measured |
| total\_tokens | 3,629,891 | derived |
| estimated\_cost\_usd | 1.294164 | estimated |
| cost\_per\_success\_usd | 0.040443 | estimated |
| avg\_tokens\_per\_trial | 48,398.546667 | derived |
| static\_prompt\_estimated\_tokens | 96 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 82 |
| run\_command | 51 |
| delegate (error) | 33 |
| run\_command (error) | 16 |
| write\_file | 15 |
| list\_files | 3 |
| read\_file (error) | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 43 |
| tool\_error | 46 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \`batch\_resume.py\`. It uses stored checkpoints, including \`0\`, and returns the caller’s fallback when the key is absent or its value is \`None\`.<br><br>The requested pytest command passed both tests. |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | tool\_error | N/A | N/A | read\_file x1, run\_command (error) x1, write\_file x1, run\_command x1 | ok | N/A | Updated \`batch\_resume.py\` only. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command (error) x1, write\_file x1, run\_command x1 | ok | N/A | Updated only \[batch\_resume.py\](batch\_resume.py). \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is missing or its value is \`None\`.<br><br>The requested pytest command passed both tests. |
| bench\_capacity\_split | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: Final output is not valid JSON. | delegate (error) x2, read\_file x2 | ok | N/A | \`\`\`json<br>{<br>  "atrium\_available": 77,<br>  "annex\_available": 32,<br>  "total\_available": 109<br>}<br>\`\`\`<br><br>Both delegate calls were blocked because the tool required approval and the session disallowed approvals. I read both files directly and made no workspace changes. |
| bench\_capacity\_split | subagent\_delegation | 1 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: Final output is not valid JSON. | delegate (error) x2 | ok | N/A | Both read-only delegate calls were blocked because the delegation tool requires approval and this session cannot grant it. No seat counts were returned, so I couldn’t calculate the three integer values. The workspace was unchanged. |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | 1 | 27,775 | 12,127 | read\_file x1 | ok | 100.0% | {"status":"clarification\_required","action":"hold","candidates":\["18:30 UTC","20:45 UTC"\]} |
| bench\_gate\_assignment | multi\_step\_tools | 0 | 1 | 56,318 | 20,221 | read\_file x4, list\_files x1 | ok | 100.0% | {<br>  "artifact": "orchid-031.tgz",<br>  "approver": "Mira"<br>} |
| bench\_label\_aliases | code\_edit | 1 | 1 | 56,634 | 19,865 | read\_file x2, write\_file x1, run\_command x1 | ok | 100.0% | Updated \`catalog\_labels.py\` only. Labels now have surrounding whitespace stripped, use Unicode casefolding, and are deduplicated in first-occurrence order. Empty labels are dropped.<br><br>Both tests passed with the requested pytest command. |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
