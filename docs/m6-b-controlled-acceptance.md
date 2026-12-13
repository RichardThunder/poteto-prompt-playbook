# 受控机制 v1 开发放行

父线程独立核查 f6f7126 的五槽先导、三个真实 worker 的进程、上下文、effort、
usage 与 63 个工件哈希后，明确授权执行原定两题十槽开发计划。

新增 `accept` 接口绑定新冻结计划 SHA256、原开发计划及先导工件 SHA256。
接受记录版本为 m6-b-controlled-acceptance-1。live 在任何支出前验证记录及全部
引用工件；仍验证当前代码、依赖和配置。原计划与先导不修改。该记录表达操作者
明确放行，不是密码学身份认证，也不能代替人工核查语义。

```bash
uv run python -m playbook.experiments.b_controlled freeze --model gpt-6.2-sol --phase controlled-development --output reports/m6-b-controlled-development-v1/development.json
uv run python -m playbook.experiments.b_controlled accept --model gpt-6.2-sol --output reports/m6-b-controlled-development-v1/development.json --pilot reports/m6-b-controlled-v1/pilot.json --previous reports/m6-b-controlled-v1/development.json
PLAYBOOK_M6_UNLIMITED_BUDGET=true PLAYBOOK_MODEL_TOKEN_PRICES='{"gpt-6.2-sol":[2,0.1,10]}' uv run python -m playbook.experiments.b_controlled live --model gpt-6.2-sol --output reports/m6-b-controlled-development-v1/development.json
```

可复用接口为 freeze/accept/live/report、policy/workflow/compliance：分别冻结、
关联审核证据、受门禁执行、保留全部分母报告、定义操纵及独立流程覆盖。
后续正式研究需新协议、独立任务和接受记录，不能将本两题结果外推为正式80题。
尚待解决：任务难度与准确率天花板、家族级功效、建议实质使用的盲审标准、
自然委派策略与强制流程的可推广性。价格仅历史估算；Token统计不是当前计费凭据。
