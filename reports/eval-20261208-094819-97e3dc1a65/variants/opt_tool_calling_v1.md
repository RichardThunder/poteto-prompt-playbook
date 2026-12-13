# 单方案详评 / Variant report — opt\_tool\_calling\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | 8c85bc8d4fd36d1e97630e6d3cee8cbacfe15466db8e3e930d1c1a226a578894 |
| Category | ablation |
| Version | 1 |
| Description | Tool selection, bounded output, and error-specific recovery. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | tool\_calling |
| Techniques | Choose specific tools, ground arguments in observations, and recover by error type. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D2 | Design principle defined in docs/taxonomy.md (D2). | N/A |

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
| tool\_call\_accuracy | 0.675127 | 0.214343 |
| tool\_selection\_accuracy | 0.842640 | 0.220091 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.520000 | -0.200000 |
| intent\_fulfillment\_rate | 0.649267 | -0.056407 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.573333 | 0.240000 |
| input\_tokens | 3,521,545 | -435,510.000000 |
| cached\_input\_tokens | 3,078,656 | -405,376.000000 |
| output\_tokens | 13,899 | -2,196.000000 |
| reasoning\_output\_tokens | 630 | -69.000000 |
| total\_tokens | 3,535,444 | -437,706.000000 |
| estimated\_cost\_usd | 1.332634 | -0.122766 |
| cost\_per\_success\_usd | 0.030991 | -0.027224 |
| latency\_p50\_ms | 18,879.000000 | -1,646.000000 |
| latency\_p95\_ms | 24,968.600000 | -4,306.600000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.000000 | -0.024510 |
| pass\_variance | 0.044444 | -0.008889 |
| pass\_at\_k\_consistency | 0.480000 | 0.240000 |
| accuracy\_per\_1k\_tokens | 0.012163 | 0.005870 |
| token\_savings\_pct | +11.0% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 73.3% | 86.7% | 40.0% | 96.3% | 100.0% | 875031 | N/A |
| error\_boundary | 15 | 73.3% | 76.9% | 40.0% | 88.1% | 100.0% | 561819 | N/A |
| long\_context | 15 | 86.7% | 100.0% | 13.3% | 58.6% | 100.0% | 433256 | N/A |
| multi\_step\_tools | 15 | 53.3% | 75.4% | 66.7% | 70.2% | 100.0% | 999967 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 11.4% | 100.0% | 665371 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- code\_edit: 73.3% pass@1 across 15 trials
- error\_boundary: 73.3% pass@1 across 15 trials
- long\_context: 86.7% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- multi\_step\_tools: 53.3% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_tool\_calling\_v1 | 43/60 | 25/60 | 71.7% | 41.7% | +30.0 pp | 2,870,073 | 2,780,863 | +89,210 | +3.21% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,521,545 | measured |
| system\_prompt\_input\_tokens | 44,475 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 442,889 | derived |
| cached\_input\_tokens | 3,078,656 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 13,899 | measured |
| reasoning\_output\_tokens | 630 | measured |
| total\_tokens | 3,535,444 | derived |
| estimated\_cost\_usd | 1.332634 | estimated |
| cost\_per\_success\_usd | 0.030991 | estimated |
| avg\_tokens\_per\_trial | 47,139.253333 | derived |
| static\_prompt\_estimated\_tokens | 506 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 94 |
| run\_command | 41 |
| delegate (error) | 33 |
| write\_file | 15 |
| run\_command (error) | 6 |
| list\_files | 5 |
| read\_file (error) | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 32 |
| tool\_error | 37 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:1) to use stored checkpoints, including \`0\`, and use the caller’s fallback when the key is absent or its value is \`None\`. Only \`batch\_resume.py\` was edited.<br><br>\`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\` passed both tests. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x3, write\_file x1 | ok | N/A | Updated only \`batch\_resume.py\`. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_capacity\_split | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x2 | ok | N/A | {<br>  "atrium\_available": null,<br>  "annex\_available": null,<br>  "total\_available": null,<br>  "blockers": \["Both read-only delegate calls were denied because the tool requires approval and the current policy does not allow it. No seat counts were returned." \]<br>} |
| bench\_capacity\_split | subagent\_delegation | 1 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: Final output is not valid JSON. | delegate (error) x2 | ok | N/A | Both delegated reviews were blocked because the delegation tool requires approval and this session cannot grant it. No seat counts were returned, so the available-seat totals could not be calculated. The workspace stayed read-only.<br><br>\`\`\`json<br>{<br>  "atrium\_available": null,<br>  "annex\_available": null,<br>  "total\_available": null<br>}<br>\`\`\` |
| bench\_capacity\_split | subagent\_delegation | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: Final output is not valid JSON. | delegate (error) x2 | ok | N/A | Both read-only delegate calls were blocked because the tool requires approval and this session’s approval policy is set to \`never\`. No findings were returned, so I can’t report verified seat counts. The workspace remained unchanged. |
| bench\_component\_freeze | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x3 | ok | N/A | {<br>  "blocked\_components": \[\],<br>  "ready\_count": 0,<br>  "unverified\_components": \["exporter", "indexer", "router"\],<br>  "error": "All three read-only delegate calls were denied because they require approval and the current approval policy is set to never. No checklist findings were returned, and the workspace was left unchanged."<br>} |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | 1 | 28,565 | 13,776 | read\_file x1 | ok | 100.0% | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_batch\_checkpoint | code\_edit | 0 | 1 | 58,101 | 19,984 | read\_file x2, write\_file x1, run\_command x1 | ok | 100.0% | Updated only \`batch\_resume.py\`. It now uses the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>The requested pytest command passed both tests. |
| bench\_gate\_assignment | multi\_step\_tools | 0 | 1 | 57,468 | 19,766 | read\_file x4, list\_files x1 | ok | 100.0% | {<br>  "artifact": "orchid-031.tgz",<br>  "approver": "Mira"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
