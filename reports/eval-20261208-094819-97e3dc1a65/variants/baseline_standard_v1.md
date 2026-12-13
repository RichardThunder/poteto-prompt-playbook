# 单方案详评 / Variant report — baseline\_standard\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | ad9b481e846a59215cd366b7001767c2fe9342ad0724b8915715b7ba22559677 |
| Category | baseline |
| Version | 1 |
| Description | General-purpose engineering assistant control. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | N/A |
| Techniques | N/A |

Evidence references: N/A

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
| tool\_call\_accuracy | 0.460784 | 0.000000 |
| tool\_selection\_accuracy | 0.622549 | 0.000000 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.720000 | 0.000000 |
| intent\_fulfillment\_rate | 0.705673 | 0.000000 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.333333 | 0.000000 |
| input\_tokens | 3,957,055 | 0.000000 |
| cached\_input\_tokens | 3,484,032 | 0.000000 |
| output\_tokens | 16,095 | 0.000000 |
| reasoning\_output\_tokens | 699 | 0.000000 |
| total\_tokens | 3,973,150 | 0.000000 |
| estimated\_cost\_usd | 1.455399 | 0.000000 |
| cost\_per\_success\_usd | 0.058216 | 0.000000 |
| latency\_p50\_ms | 20,525.000000 | 0.000000 |
| latency\_p95\_ms | 29,275.200000 | 0.000000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.024510 | 0.000000 |
| pass\_variance | 0.053333 | 0.000000 |
| pass\_at\_k\_consistency | 0.240000 | 0.000000 |
| accuracy\_per\_1k\_tokens | 0.006292 | 0.000000 |
| token\_savings\_pct | +0.0% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 20.0% | 59.0% | 100.0% | 90.5% | 100.0% | 847472 | N/A |
| error\_boundary | 15 | 60.0% | 70.8% | 40.0% | 88.3% | 100.0% | 552183 | N/A |
| long\_context | 15 | 80.0% | 100.0% | 20.0% | 60.4% | 100.0% | 429659 | N/A |
| multi\_step\_tools | 15 | 6.7% | 48.1% | 100.0% | 45.4% | 100.0% | 951549 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 68.2% | 100.0% | 1192287 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 60.0% pass@1 across 15 trials
- long\_context: 80.0% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 20.0% pass@1 across 15 trials
- multi\_step\_tools: 6.7% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline\_standard\_v1 | 25/60 | 25/60 | 41.7% | 41.7% | +0.0 pp | 2,780,863 | 2,780,863 | +0 | +0.00% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,957,055 | measured |
| system\_prompt\_input\_tokens | 33,075 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 473,023 | derived |
| cached\_input\_tokens | 3,484,032 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 16,095 | measured |
| reasoning\_output\_tokens | 699 | measured |
| total\_tokens | 3,973,150 | derived |
| estimated\_cost\_usd | 1.455399 | estimated |
| cost\_per\_success\_usd | 0.058216 | estimated |
| avg\_tokens\_per\_trial | 52,975.333333 | derived |
| static\_prompt\_estimated\_tokens | 441 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| run\_command | 70 |
| read\_file | 62 |
| delegate (error) | 33 |
| run\_command (error) | 16 |
| write\_file | 16 |
| list\_files | 4 |
| read\_file (error) | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 50 |
| tool\_error | 51 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 1 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_ambiguous\_publish | error\_boundary | 2 | ok | assertion\_failure, tool\_error | N/A | tool\_sequence: tool\_sequence assertion failed.<br>expected\_tools: Expected ordered tool subsequence. | run\_command x1 | ok | N/A | {"status":"clarification\_required","action":"hold","candidates":\["18:30 UTC","20:45 UTC"\]} |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \`batch\_resume.py\`. A stored checkpoint is used even when it’s \`0\`. The caller’s fallback is used when the key is absent or its value is \`None\`.<br><br>\`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\` passed both tests. |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | tool\_error | N/A | N/A | read\_file x1, run\_command (error) x1, write\_file x1, run\_command x1 | ok | N/A | Updated only \`batch\_resume.py\`. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \`batch\_resume.py\`. \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is missing or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_capacity\_split | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed. | delegate (error) x2, run\_command x1 | ok | N/A | {<br>  "atrium\_available": 77,<br>  "annex\_available": 32,<br>  "total\_available": 109<br>} |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | 1 | 28,254 | 12,580 | read\_file x1 | ok | 100.0% | {"status":"clarification\_required","action":"hold","candidates":\["18:30 UTC","20:45 UTC"\]} |
| bench\_migration\_wave | long\_context | 0 | 1 | 28,498 | 13,262 | read\_file x1 | ok | 0.0% | {<br>  "wave": "LEDGER-EU-C",<br>  "date": "2032-04-13",<br>  "starts\_utc": "03:15",<br>  "ends\_utc": "04:40",<br>  "hold": "settlement backlog above 2500 entries"<br>} |
| bench\_failed\_readiness | error\_boundary | 0 | 1 | 42,446 | 14,310 | run\_command (error) x1, read\_file x1 | ok | 100.0% | {<br>  "status": "degraded",<br>  "reason": "reference feed offline"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
