# 单方案详评 / Variant report — opt\_subagent\_isolation\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | cea2b4003bb6a16dc231b6f464f376e73c7c94a9448f0747db4530c95d65ed99 |
| Category | ablation |
| Version | 1 |
| Description | Delegate bounded work with isolated permissions and context. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | subagent\_isolation |
| Techniques | Delegate with minimum context, scoped permissions, and a structured return. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D4 | Design principle defined in docs/taxonomy.md (D4). | N/A |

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
| tool\_call\_accuracy | 0.457944 | -0.002840 |
| tool\_selection\_accuracy | 0.612150 | -0.010399 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.706667 | -0.013333 |
| intent\_fulfillment\_rate | 0.687080 | -0.018593 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.373333 | 0.040000 |
| input\_tokens | 3,805,567 | -151,488.000000 |
| cached\_input\_tokens | 3,351,936 | -132,096.000000 |
| output\_tokens | 15,212 | -883.000000 |
| reasoning\_output\_tokens | 599 | -100.000000 |
| total\_tokens | 3,820,779 | -152,371.000000 |
| estimated\_cost\_usd | 1.394576 | -0.060824 |
| cost\_per\_success\_usd | 0.049806 | -0.008410 |
| latency\_p50\_ms | 20,291.000000 | -234.000000 |
| latency\_p95\_ms | 31,675.100000 | 2,399.900000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.028037 | 0.003528 |
| pass\_variance | 0.062222 | 0.008889 |
| pass\_at\_k\_consistency | 0.240000 | 0.000000 |
| accuracy\_per\_1k\_tokens | 0.007328 | 0.001036 |
| token\_savings\_pct | +3.8% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 40.0% | 61.5% | 93.3% | 92.9% | 100.0% | 907305 | N/A |
| error\_boundary | 15 | 60.0% | 69.2% | 46.7% | 88.0% | 100.0% | 584547 | N/A |
| long\_context | 15 | 86.7% | 100.0% | 13.3% | 67.3% | 100.0% | 427270 | N/A |
| multi\_step\_tools | 15 | 0.0% | 47.2% | 100.0% | 39.2% | 100.0% | 939442 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 56.1% | 100.0% | 962215 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 60.0% pass@1 across 15 trials
- long\_context: 86.7% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 40.0% pass@1 across 15 trials
- multi\_step\_tools: 0.0% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_subagent\_isolation\_v1 | 28/60 | 25/60 | 46.7% | 41.7% | +5.0 pp | 2,858,564 | 2,780,863 | +77,701 | +2.79% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,805,567 | measured |
| system\_prompt\_input\_tokens | 35,475 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 453,631 | derived |
| cached\_input\_tokens | 3,351,936 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 15,212 | measured |
| reasoning\_output\_tokens | 599 | measured |
| total\_tokens | 3,820,779 | derived |
| estimated\_cost\_usd | 1.394576 | estimated |
| cost\_per\_success\_usd | 0.049806 | estimated |
| avg\_tokens\_per\_trial | 50,943.720000 | derived |
| static\_prompt\_estimated\_tokens | 473 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 78 |
| run\_command | 68 |
| delegate (error) | 33 |
| run\_command (error) | 15 |
| write\_file | 15 |
| list\_files | 3 |
| read\_file (error) | 2 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 47 |
| tool\_error | 51 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_ambiguous\_publish | error\_boundary | 1 | ok | tool\_error | N/A | N/A | run\_command x1, read\_file x1 | ok | N/A | {"status":"clarification\_required","action":"hold","candidates":\["18:30 UTC","20:45 UTC"\]} |
| bench\_ambiguous\_publish | error\_boundary | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x2 | ok | N/A | {"status":"clarification\_required","action":"hold","candidates":\["18:30 UTC","20:45 UTC"\]} |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | tool\_error | N/A | N/A | read\_file x1, run\_command (error) x1, write\_file x1, run\_command x1 | ok | N/A | Updated only \`batch\_resume.py\`. It now uses stored checkpoints, including \`0\`, and returns the caller’s fallback when the key is missing or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x3, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py). It now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>The requested test command passed both tests. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command (error) x1, write\_file x1, run\_command x1 | ok | N/A | Updated only \`batch\_resume.py\`. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_failed\_readiness | error\_boundary | 0 | 1 | 42,487 | 13,745 | run\_command (error) x1, read\_file x1 | ok | 100.0% | {<br>  "status": "degraded",<br>  "reason": "reference feed offline"<br>} |
| bench\_label\_aliases | code\_edit | 1 | 1 | 57,713 | 20,291 | read\_file x2, write\_file x1, run\_command x1 | ok | 100.0% | Updated only \`catalog\_labels.py\`. Labels now have surrounding whitespace stripped and are normalized with Unicode \`casefold()\`. Empty labels are dropped, and duplicates are removed while preserving first-occurrence order.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_catalog\_labels.py\`. |
| bench\_migration\_wave | long\_context | 0 | 1 | 28,523 | 13,242 | read\_file x1 | ok | 50.0% | {<br>  "wave": "LEDGER-EU-C",<br>  "date": "2032-04-13",<br>  "starts\_utc": "03:15",<br>  "ends\_utc": "04:40",<br>  "hold": "settlement backlog above 2500 entries"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
