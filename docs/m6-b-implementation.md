# M6 B 轨开发实现

本实现是开发矩阵，尚未运行真实矩阵，也不代表正式 80 题已完成。

入口与命令（模型与价格必须显式配置；沿用已授权的无限费用/Token 模式）：

```bash
uv run python -m playbook.experiments.delegation dry-run --output data/m6-b-plan.json
uv run python -m playbook.experiments.delegation preflight --output data/m6-b-plan.json --model gpt-6.2-sol --effort medium
uv run python -m playbook.experiments.delegation live --output data/m6-b-plan.json --model gpt-6.2-sol --effort medium --worker-effort low
uv run python -m playbook.experiments.delegation report --output data/m6-b-plan.json
```

live 再次执行即恢复：只补未有回执、未有 claim 的槽位，不覆盖回执。孤儿 claim
阻止自动重试，必须审计进程与未知用量；当前没有自动孤儿核销命令。

20 个独立数据处理场景按任务/重复构成配对区组，各组随机排列 D0-D4，共 200
父试验。前十题需要跨来源合并信息，后十题单来源，分别标为 suitable/unnecessary。
这是轻量开发负载，不能外推到大型代码工程协作。每题有独立家族 ID，不复用 A/M5
题目；参考交付只供宿主离线验收。参考交付不是模型适配器，执行 stub 不产生答案。
隐藏 JSON 验收比较解析后的值，容许空白与对象键顺序变化；不要求任何组调用工具。
所有组工作区和最终目标相同，均可使用开发检查；没有把隐藏期望复制到工作区。

D0 关闭额外 MCP；D1 使用历史确定性文件工具；D2-D4 使用官方真实 worker MCP。
D2/D3/D4 的 allowed_paths 一致，实际传入路径由宿主 forced_context_paths 固定。
D2 包含完整可见任务及所有输入；D3/D4 只包含必要来源和子任务要求。
模型申请读取的路径仍需经过相同授权与安全访问器检查，但不能扩大实际上下文。
D3/D4 的协调者配置一致，只有 worker effort 不同。实际 worker 回执记录 effort；
无 worker 调用时 effort_verified 为 false，不能当作 D4 操纵成功。

父子共享持久账户，默认全局进程域并发 2，串行父组，每进程 180 秒/12 回合，
每父最多两子、深度一。主子 input/output 合计，缓存不重复加算。
worker 输入、策略哈希、实际路径、进程事件、执行结果和使用量保留在 evidence；
账本保留费用估算及未知预留。未知使用量或非正常执行后停止该 run。

报告列出每个计划槽位（含 not_run）、失败分母、过度调用、缺失准确度上下界，
完整矩阵后才给四项预注册比较 D1-D0、D2-D0、D3-D2、D4-D3。
统计按家族分层配对 bootstrap 10,000 次，四比较八端点 Bonferroni 校正；
未知用量不填零、不输出完整节省结论。开发结果仅作探索；未实现正式样本功效证明。

真实运行仍须父线程 Astra 审查放行，并验证当前配置的工具权限与真实协作冒烟。
本入口 preflight 只检查官方登录和配置，不伪称完成权限冒烟；不会自动运行真实探针。
目前没有将外部冒烟证明绑定为 live 的机器强制门禁，需要由父线程按 M6 设计执行。
当前不启动真实矩阵。正式 80 题、裁判抽样及开发方差功效规划仍属后续交付。

子 worker 现已补充独立 `.trace.json`：保留成功执行与中断捕获的 TrialExecution、
观察用量、未知标记、进程事件；异常未提供执行对象时明确留空。递归脱敏后原子发布，
最大 1 MiB，超过限制标 truncated。回执关联相对文件名与 SHA256，MCP 返回值移除
工件定位字段，因此宿主工件路径不会进入模型输入。没有捕获到的事件不宣称完整。

冻结还覆盖完整 `src/playbook/**/*.py` 依赖清单，包含 worker、旧确定性 delegate、
沙箱、监督进程和脱敏器；执行与恢复前拒绝任何代码漂移。D4 使用
none/minimal/low/medium/high/xhigh 的已知顺序，只接受 worker 严格低于协调者。
真实 D1 工具仍须有当前配置的探针证据；Mock 只验证配置差异，不放行真实矩阵。

为防协调者把省略来源粘贴到自定义 instruction 而破坏上下文条件，配置策略时
worker 仅使用宿主 `instruction_prefix`，不拼接模型提交的 instruction；
未配置策略的历史调用继续使用模型原始 instruction。模型请求路径仍检查授权，
实际输入文件始终由宿主策略确定。

策略 worker 实际读取宿主在 evidence/input-snapshot 创建的初始输入副本，该目录位于
协调者可写临时工作区之外。副本只包含 task.files，不含隐藏验收、参考交付或 metadata。
策略调用先核对全部授权输入的快照哈希，再从副本提取 forced 路径；每次记录 snapshot
哈希。协调者即使改写自己工作区的同名文件，也不能污染 worker 输入。快照本身发生
变化时拒绝调用并保存拒绝记录。该保障依赖共享 runner 的工作区外写入隔离门禁。

## 2026-12-10 启动准备与独立诊断

本次启动配置为 gpt-6.2-sol，协调者 medium，D2/D3 worker medium，D4 worker low。
历史价格 input/cache/output = 2/0.1/10 USD 每百万 Token，只作估算。
`b_diagnostics` 使用单独手写求和任务，明确要求 MCP 调用，只检验接线；不会修改
开发矩阵提示词，也不计入 200 槽结果。运行命令：

```bash
PLAYBOOK_M6_UNLIMITED_BUDGET=true PLAYBOOK_MODEL_TOKEN_PRICES='{"gpt-6.2-sol":[2,0.1,10]}' uv run python -m playbook.experiments.b_diagnostics --output data/m6-b-diagnostics-20261210 --model gpt-6.2-sol
```

输出为每组独立 plan、configuration、ledger、父 trace 与子 context/trace/receipt。
脚本遇未知用量停止，不重试；输出目录不可复用覆盖。诊断完成后的最终冻结、权限
适用性审计和证据索引见 `reports/m6-b-launch-20261210.json`。200 槽开发矩阵仍待
父线程验收启动；正式 80 题、统计功效和真实矩阵结果均未由本次诊断证明。


2026-12-10：父线程验收后已完成全部 200 槽开发矩阵，结果与限制见
`reports/m6-b-development-20261210/summary.md`。此前的未启动描述属于实现阶段记录。
所有槽位成功但自然委派为零，不代表正式80题或机制功效完成。
