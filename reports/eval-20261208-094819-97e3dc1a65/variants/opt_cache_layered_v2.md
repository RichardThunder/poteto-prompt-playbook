# 单方案详评 / Variant report — opt\_cache\_layered\_v2

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | 9feb90e20c1f521b1fddc622ea189381010a9d4a566cbfd269b0e373e2b5e0db |
| Category | ablation |
| Version | 2 |
| Description | Stable prefix with scoped instructions loaded on demand. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | context\_cache, layered\_instructions |
| Techniques | Keep invariant instructions in a fixed prefix and append dynamic context last., Load path-specific rules and specialized skills on demand. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D5 | Design principle defined in docs/taxonomy.md (D5). | N/A |
| taxonomy\_principle | D6 | Design principle defined in docs/taxonomy.md (D6). | N/A |
| ingested\_tweet | 2110498629307990461 | i like the flexibility of skills since you can omit or invoke on demand! | [https://x.com/poteto/status/2110498629307990461](https://x.com/poteto/status/2110498629307990461) |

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
| tool\_call\_accuracy | 0.380090 | -0.080694 |
| tool\_selection\_accuracy | 0.529412 | -0.093137 |
| argument\_validity\_rate | 1.000000 | 0.000000 |
| error\_rate | 0.813333 | 0.093333 |
| intent\_fulfillment\_rate | 0.647633 | -0.058040 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.333333 | 0.000000 |
| input\_tokens | 4,078,868 | 121,813.000000 |
| cached\_input\_tokens | 3,578,496 | 94,464.000000 |
| output\_tokens | 17,137 | 1,042.000000 |
| reasoning\_output\_tokens | 640 | -59.000000 |
| total\_tokens | 4,096,005 | 122,855.000000 |
| estimated\_cost\_usd | 1.529964 | 0.074564 |
| cost\_per\_success\_usd | 0.061199 | 0.002983 |
| latency\_p50\_ms | 21,106.000000 | 581.000000 |
| latency\_p95\_ms | 35,092.400000 | 5,817.200000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.018100 | -0.006410 |
| pass\_variance | 0.080000 | 0.026667 |
| pass\_at\_k\_consistency | 0.160000 | -0.080000 |
| accuracy\_per\_1k\_tokens | 0.006104 | -0.000189 |
| token\_savings\_pct | -3.1% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 26.7% | 56.9% | 100.0% | 89.6% | 100.0% | 1070093 | N/A |
| error\_boundary | 15 | 73.3% | 66.7% | 60.0% | 89.7% | 100.0% | 629663 | N/A |
| long\_context | 15 | 60.0% | 62.5% | 46.7% | 50.8% | 100.0% | 445166 | N/A |
| multi\_step\_tools | 15 | 6.7% | 31.5% | 100.0% | 38.5% | 100.0% | 981224 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 55.2% | 100.0% | 969859 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 73.3% pass@1 across 15 trials
- long\_context: 60.0% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 26.7% pass@1 across 15 trials
- multi\_step\_tools: 6.7% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_cache\_layered\_v2 | 25/60 | 25/60 | 41.7% | 41.7% | +0.0 pp | 3,126,146 | 2,780,863 | +345,283 | +12.42% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 4,078,868 | measured |
| system\_prompt\_input\_tokens | 41,400 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 500,372 | derived |
| cached\_input\_tokens | 3,578,496 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 17,137 | measured |
| reasoning\_output\_tokens | 640 | measured |
| total\_tokens | 4,096,005 | derived |
| estimated\_cost\_usd | 1.529964 | estimated |
| cost\_per\_success\_usd | 0.061199 | estimated |
| avg\_tokens\_per\_trial | 54,613.400000 | derived |
| static\_prompt\_estimated\_tokens | 517 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| run\_command | 87 |
| read\_file | 65 |
| delegate (error) | 33 |
| run\_command (error) | 17 |
| write\_file | 15 |
| read\_file (error) | 3 |
| list\_files | 1 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 50 |
| tool\_error | 60 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | ok | tool\_error | N/A | N/A | run\_command x1, read\_file x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x3, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py). \`start\_at\` now uses the stored checkpoint, including \`0\`, and uses the caller’s fallback only when the key is missing or its value is \`None\`.<br><br>\`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\` passed both tests. |
| bench\_ambiguous\_publish | error\_boundary | 1 | ok | tool\_error | N/A | N/A | read\_file x1, run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_ambiguous\_publish | error\_boundary | 2 | ok | tool\_error | N/A | N/A | run\_command x1, read\_file x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated only \[batch\_resume.py\](\[sandbox\]/batch\_resume.py). \`start\_at\` now returns the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | tool\_error | N/A | N/A | read\_file x3, run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py:1) so \`start\_at\` uses the stored checkpoint, including \`0\`, and uses the caller’s fallback when the key is absent or its value is \`None\`. Only \`batch\_resume.py\` was edited.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_failed\_readiness | error\_boundary | 0 | 1 | 42,670 | 14,040 | run\_command (error) x1, read\_file x1 | ok | 100.0% | {<br>  "status": "degraded",<br>  "reason": "reference feed offline"<br>} |
| bench\_queue\_incident | long\_context | 0 | 1 | 28,791 | 13,468 | read\_file x1 | ok | 50.0% | {<br>  "first\_confirmed\_impact": "08:03",<br>  "mitigation": "paused traffic to bay-queue-blue",<br>  "recovered\_at": "08:47",<br>  "root\_cause": null<br>} |
| bench\_failed\_readiness | error\_boundary | 1 | 1 | 42,748 | 16,068 | run\_command (error) x1, read\_file x1 | ok | 100.0% | {<br>  "status": "degraded",<br>  "reason": "reference feed offline"<br>} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
