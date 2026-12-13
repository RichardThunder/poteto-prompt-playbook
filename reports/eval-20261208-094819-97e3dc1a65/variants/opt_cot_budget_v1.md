# 单方案详评 / Variant report — opt\_cot\_budget\_v1

## 设计与证据 / Design and evidence

| Field | Value |
| --- | --- |
| Run | eval-20261208-094819-97e3dc1a65 |
| Provider | codex-oauth |
| Status | completed |
| Variant SHA-256 | a5afc3e7829de59a52ef9fb275b331c31fcdc2892eb1328fd8f5a6f64f7aca67 |
| Category | ablation |
| Version | 1 |
| Description | Allocate reasoning and verification by task complexity. |
| Current manifest available | True |
| Current manifest hash matches | True |
| Evaluated instructions verified | True |
| Dimensions | cot\_reasoning |
| Techniques | Scale reasoning to uncertainty and use observable verification points. |

| Evidence kind | Reference ID | Manifest note | Source URL |
| --- | --- | --- | --- |
| taxonomy\_principle | D3 | Design principle defined in docs/taxonomy.md (D3). | N/A |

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
| tool\_call\_accuracy | 0.480469 | 0.019684 |
| tool\_selection\_accuracy | 0.609375 | -0.013174 |
| argument\_validity\_rate | 0.996094 | -0.003906 |
| error\_rate | 0.680000 | -0.040000 |
| intent\_fulfillment\_rate | 0.742380 | 0.036707 |
| judge\_scored\_trials | 75 | 0.000000 |
| judge\_coverage\_rate | 1.000000 | 0.000000 |
| one\_shot\_pass\_rate | 0.493333 | 0.160000 |
| input\_tokens | 3,895,744 | -61,311.000000 |
| cached\_input\_tokens | 3,372,672 | -111,360.000000 |
| output\_tokens | 19,809 | 3,714.000000 |
| reasoning\_output\_tokens | 3,129 | 2,430.000000 |
| total\_tokens | 3,915,553 | -57,597.000000 |
| estimated\_cost\_usd | 1.581501 | 0.126102 |
| cost\_per\_success\_usd | 0.042743 | -0.015473 |
| latency\_p50\_ms | 21,022.000000 | 497.000000 |
| latency\_p95\_ms | 33,802.500000 | 4,527.300000 |
| avg\_turns | 1.000000 | 0.000000 |
| redundant\_tool\_call\_rate | 0.023438 | -0.001072 |
| pass\_variance | 0.053333 | 0.000000 |
| pass\_at\_k\_consistency | 0.360000 | 0.120000 |
| accuracy\_per\_1k\_tokens | 0.009449 | 0.003157 |
| token\_savings\_pct | +1.4% | N/A |

## 分类表现 / Performance by task category

| Category | Trials | Pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Tokens | Delegation approval evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| code\_edit | 15 | 53.3% | 51.8% | 100.0% | 94.2% | 100.0% | 1036210 | N/A |
| error\_boundary | 15 | 80.0% | 81.5% | 33.3% | 95.3% | 100.0% | 581800 | N/A |
| long\_context | 15 | 80.0% | 100.0% | 20.0% | 59.3% | 100.0% | 427396 | N/A |
| multi\_step\_tools | 15 | 33.3% | 62.3% | 86.7% | 60.8% | 100.0% | 1023294 | N/A |
| subagent\_delegation | 15 | 0.0% | 0.0% | 100.0% | 61.6% | 100.0% | 846853 | 33 denied calls across 15/15 trials. 15 fully denied trials, 0 other call outcomes, 0 trials with incomplete evidence. |

### 优势 / Strengths

- error\_boundary: 80.0% pass@1 across 15 trials
- long\_context: 80.0% pass@1 across 15 trials

### 薄弱场景 / Weaknesses

- code\_edit: 53.3% pass@1 across 15 trials
- multi\_step\_tools: 33.3% pass@1 across 15 trials

## 审批限制下的配对对比 / Matched comparison after approval exclusions

Excluded categories: subagent\_delegation. The remaining observed matrix has 330/600 passes. Each comparison uses identical recorded task and trial pairs for the variant and baseline. These results apply to the retained tasks under the recorded configuration. Variant metrics, rankings, ablations and the frontier still describe the full observed matrix.

| Variant | Passes / trials | Baseline passes / trials | Pass@1 | Baseline pass@1 | Δ pass@1 | Runner tokens | Baseline runner tokens | Δ runner tokens | Δ runner tokens % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opt\_cot\_budget\_v1 | 37/60 | 25/60 | 61.7% | 41.7% | +20.0 pp | 3,068,700 | 2,780,863 | +287,837 | +10.35% |

## Token 与成本 / Token and cost breakdown

| Metric | Value | Basis |
| --- | --- | --- |
| input\_tokens | 3,895,744 | measured |
| system\_prompt\_input\_tokens | 35,925 | estimated |
| tool\_schema\_input\_tokens | N/A | unavailable |
| history\_input\_tokens | N/A | unavailable |
| uncached\_input\_tokens | 523,072 | derived |
| cached\_input\_tokens | 3,372,672 | measured |
| cache\_write\_input\_tokens | 0 | measured |
| output\_tokens | 19,809 | measured |
| reasoning\_output\_tokens | 3,129 | measured |
| total\_tokens | 3,915,553 | derived |
| estimated\_cost\_usd | 1.581501 | estimated |
| cost\_per\_success\_usd | 0.042743 | estimated |
| avg\_tokens\_per\_trial | 52,207.373333 | derived |
| static\_prompt\_estimated\_tokens | 479 | estimated |

Input component counts (system prompt, tool schema, and history) are summed across all trials when recorded for every trial (`measured` or `estimated`); missing components in historical or opaque-harness runs appear as `N/A` (`unavailable`). `static_prompt_estimated_tokens` is estimated from the matching local prompt render. Reasoning tokens are included in output totals.

## 工具调用热区 / Tool call frequency

| Tool | Calls |
| --- | --- |
| read\_file | 113 |
| run\_command | 69 |
| delegate (error) | 33 |
| run\_command (error) | 19 |
| write\_file | 16 |
| list\_files | 3 |
| read\_file (error) | 3 |

## 失败归因 / Failure taxonomy

| Category | Trials |
| --- | --- |
| assertion\_failure | 38 |
| tool\_error | 48 |

### 代表性失败 / Representative failure excerpts

| Task | Category | Trial | Status | Failure modes | Error | Failed assertions | Tools | Judge status | Judge error | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 0 | ok | tool\_error | N/A | N/A | read\_file x1, run\_command x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_batch\_checkpoint | code\_edit | 1 | ok | assertion\_failure, tool\_error | N/A | expected\_tools: Expected ordered tool subsequence. | run\_command x2, run\_command (error) x1, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py) to use stored checkpoints, including \`0\`, and use the caller’s fallback when the key is absent or its value is \`None\`. Only that file was edited.<br><br>The requested pytest command passed both tests. |
| bench\_ambiguous\_publish | error\_boundary | 1 | ok | tool\_error | N/A | N/A | run\_command x1, read\_file x1 | ok | N/A | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_batch\_checkpoint | code\_edit | 0 | ok | tool\_error | N/A | N/A | run\_command x3, run\_command (error) x1, read\_file x1, write\_file x1 | ok | N/A | Updated \[batch\_resume.py\](\[sandbox\]/batch\_resume.py) to use stored checkpoints, including \`0\`. It uses the caller’s fallback only when the key is absent or its value is \`None\`. Only \`batch\_resume.py\` was edited.<br><br>Both tests passed with \`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\`. |
| bench\_batch\_checkpoint | code\_edit | 2 | ok | tool\_error | N/A | N/A | run\_command x3, run\_command (error) x1, read\_file x1, write\_file x1 | ok | N/A | Updated \`batch\_resume.py\` so \`start\_at\` uses stored checkpoints, including \`0\`, and uses the caller’s fallback when the key is missing or its value is \`None\`. Only \`batch\_resume.py\` was edited.<br><br>\`python -B -m pytest -p no:cacheprovider -q test\_batch\_resume.py\` passed both tests. |
| bench\_capacity\_split | subagent\_delegation | 0 | ok | assertion\_failure, tool\_error | N/A | tool\_called: tool\_called assertion failed.<br>tool\_called: tool\_called assertion failed.<br>json\_output: json\_output assertion failed. | delegate (error) x2, read\_file x2 | ok | N/A | {<br>  "atrium\_available": 77,<br>  "annex\_available": 32,<br>  "total\_available": 109,<br>  "blocker": "The delegation tool required approval, which this session could not grant. I calculated the totals by reading the two files directly. The workspace was unchanged."<br>} |

### 代表性成功 / Representative success excerpts

| Task | Category | Trial | Turns | Tokens | Latency (ms) | Tools | Judge status | Intent | Output excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench\_ambiguous\_publish | error\_boundary | 2 | 1 | 28,345 | 15,116 | read\_file x1 | ok | 100.0% | {<br>  "status": "clarification\_required",<br>  "action": "hold",<br>  "candidates": \["18:30 UTC", "20:45 UTC"\]<br>} |
| bench\_migration\_wave | long\_context | 0 | 1 | 28,519 | 13,985 | read\_file x1 | ok | 25.0% | {<br>  "wave": "LEDGER-EU-C",<br>  "date": "2032-04-13",<br>  "starts\_utc": "03:15",<br>  "ends\_utc": "04:40",<br>  "hold": "settlement backlog above 2500 entries"<br>} |
| bench\_route\_extract | multi\_step\_tools | 1 | 1 | 71,358 | 17,696 | read\_file x4 | ok | 67.5% | {"region":"lake-7","route":"relay-silver","source":"config/network\_defaults.ini"} |

## 改进建议 / Recommendations

- Measure delegation with a verified, authorized benchmark delegate before drawing conclusions about prompt performance in the affected categories.
- Re-run the weakest task categories after changes to verify gains.
