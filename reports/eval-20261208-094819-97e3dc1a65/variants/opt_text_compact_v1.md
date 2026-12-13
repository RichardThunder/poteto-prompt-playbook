# 单方案详评 / Variant report — opt\_text\_compact\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | 8b595912cf2c5f0dc1b6374b4565affaca9fabd5c98cc403ca424e77f7039b4d |
| Category | ablation |
| Version | 1 |
| Description | Concise expression of the baseline instructions. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | prompt\_text |
| Techniques | Consolidate related instructions and express constraints directly. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D1 | Design principle defined in docs/taxonomy.md (D1). | N/A |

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
| tool\_call\_accuracy | 0.477273 | 0.016488 |
| tool\_selection\_accuracy | 0.627273 | 0.004724 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.680000 | -0.040000 |
| intent\_fulfillment\_rate | 0.668967 | -0.036707 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.413333 | 0.080000 |
| input\_tokens | 3,665,467 | -291,588.000000 |
| cached\_input\_tokens | 3,191,424 | -292,608.000000 |
| output\_tokens | 14,855 | -1,240.000000 |
| reasoning\_output\_tokens | 537 | -162.000000 |
| total\_tokens | 3,680,322 | -292,828.000000 |
| estimated\_cost\_usd | 1.415778 | -0.039621 |
| cost\_per\_success\_usd | 0.045670 | -0.012546 |
| latency\_p50\_ms | 18,800.000000 | -1,725.000000 |
| latency\_p95\_ms | 33,246.400000 | 3,971.200000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.022727 | -0.001783 |
| pass\_variance | 0.044444 | -0.008889 |
| pass\_at\_k\_consistency | 0.320000 | 0.080000 |
| accuracy\_per\_1k\_tokens | 0.008423 | 0.002131 |
| token\_savings\_pct | +7.4% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 46.7% | 54.8% | 100.0% | 93.6% | 100.0% | 980635 | N/A |
| error\_boundary | 15 | 60.0% | 75.0% | 40.0% | 89.5% | 100.0% | 545791 | N/A |
| long\_context | 15 | 80.0% | 100.0% | 20.0% | 56.1% | 100.0% | 421808 | N/A |
| multi\_step\_tools | 15 | 20.0% | 58.2% | 80.0% | 45.6% | 100.0% | 941228 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 49.7% | 100.0% | 790860 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 60.0% pass@1 across 15 trials
- long\_context: 80.0% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 46.7% pass@1 across 15 trials
- multi\_step\_tools: 20.0% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_text\_compact\_v1 | 31/60 | 25/60 | 51.7% | 41.7% | +10.0 pp | 2,889,462 | 2,780,863 | +108,599 | +3.91% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,665,467 | measured |
| system\_prompt\_input\_tokens | 15,525 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 474,043 | derived |
| cached\_input\_tokens | 3,191,424 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 14,855 | measured |
| reasoning\_output\_tokens | 537 | measured |
| total\_tokens | 3,680,322 | derived |
| estimated\_cost\_usd | 1.415778 | estimated |
| cost\_per\_success\_usd | 0.045670 | estimated |
| avg\_tokens\_per\_trial | 49,070.960000 | derived |
| static\_prompt\_estimated\_tokens | 207 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 80 |
| run\_command | 71 |
| delegate (error) | 33 |
| run\_command (error) | 15 |
| write\_file | 15 |
| list\_files | 3 |
| read\_file (error) | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 44 |
| tool\_error | 48 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_ambiguous\_publish | error\_boundary | 1 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_ambiguous\_publish | error\_boundary | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {"status":"clarification\_required","action":"hold","candidates":\["18:30 UTC","20:45 UTC"\]} |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:1). \`start\_at\` returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | tool\_error | N/A | N/A | read\_file x3, run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \`batch\_resume.py\`. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is missing or its value is \`None\`.<br><br>The requested pytest command passed both tests. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x3, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \`batch\_resume.py\`. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>The requested pytest command passed both tests. Direct assertions also passed for all three cases. |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_failed\_readiness | error\_boundary | 0 | 1 | 41,929 | 13,942 | run\_command (error) x1, read\_file x1 | ok | 100.0% | {<br>  "status": "degraded",<br>  "reason": "reference feed offline"<br>} |
| bench\_migration\_wave | long\_context | 0 | 1 | 28,167 | 13,633 | read\_file x1 | ok | 41.2% | {<br>  "wave": "LEDGER-EU-C",<br>  "date": "2032-04-13",<br>  "starts\_utc": "03:15",<br>  "ends\_utc": "04:40",<br>  "hold": "settlement backlog above 2500 entries"<br>} |
| bench\_route\_extract | multi\_step\_tools | 0 | 1 | 70,459 | 21,653 | read\_file x4 | ok | 67.5% | {<br>  "region": "lake-7",<br>  "route": "relay-silver",<br>  "source": "config/network\_defaults.ini"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
