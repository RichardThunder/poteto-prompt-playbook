# 跨方案对比 / Run summary — eval-20261208-084744-2f6935c3bd

## 运行信息 / Run metadata

| Field | Value |
| --- | --- |
| Provider | codex-oauth |
| Model | gpt-6.2-sol |
| Judge | gpt-6.2-sol |
| Status | aborted\_budget |
| Suite | default |
| Suite version | 5 |
| Suite SHA-256 | f9533ef7aa6df0956f91e926e44393a07339ee4443e36b647f4eac6c8caaa0bf |
| Metrics schema | 2.2.0 |
| Report schema | 1.4.0 |
| Generated at | 2026-12-08T08:51:44.734401+00:00 |
| Trials per task | 3 |
| Baseline | baseline\_standard\_v1 |
| Recorded total tokens | 116180 |
| Persisted runner tokens | 116180 |
| Persisted judge tokens | 0 |
| Recorded run cost (USD) | 0.030389 |

## 注意事项 / Warnings

- Run status is aborted\_budget. Results are partial.
- 8 planned variant(s) have no persisted trials.
- All recorded trials were interrupted by the budget guard. Rankings, frontier, and recommendations are unavailable.

## 总览 / Variant comparison

| Variant | Trials | Pass@1 | Δ pass@1 | Tool accuracy | Error rate | Intent | Judge coverage | Runner tokens | Token savings | Runner USD | Passes / 1k tokens | Comparable | On frontier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline\_standard\_v1 | 1 | 0.0% | N/A | 50.0% | 100.0% | N/A | 0.0% | 57347 | N/A | 0.014916 | 0.000000 | False | N/A |
| baseline\_verbose\_v1 | 1 | 0.0% | N/A | 50.0% | 100.0% | N/A | 0.0% | 58833 | N/A | 0.015472 | 0.000000 | False | N/A |

- [baseline_standard_v1](variants/baseline_standard_v1.md)
- [baseline_verbose_v1](variants/baseline_verbose_v1.md)

## 排名 / Rankings

| Metric | Descending order |
| --- | --- |
| one\_shot\_pass\_rate | N/A |
| token\_savings\_pct | N/A |
| accuracy\_per\_1k\_tokens | N/A |

## 消融边际影响 / Ablation marginal impact

N/A

## 帕累托前沿 / Pareto frontier

The frontier maximizes observed pass@1 and minimizes runner tokens. Identical points share frontier status.

N/A

## 场景选型 / Scenario recommendations

N/A

## 可复用提示词模板 / Reusable Prompt Playbook template

N/A
