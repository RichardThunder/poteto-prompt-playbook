# M6 受控协作机制实验 v1（预注册）

本协议独立于自然行为 B 轨。旧 200 次试验、提示词和冻结计划不变，诊断不并入。
目标是指定协作流程的端到端交付效果，不能推广为模型自然选择委派的收益。

父模型通过命令显式指定 gpt-6.2-sol，effort 固定 medium；D2/D3 子模型 medium，
D4 子模型 low。所有组题面、文件权限、隐藏验收、父模型、工作区工具相同。
D0 自己完成；D1 必须调用一次确定性文件读取并使用返回内容；D2–D4 必须等待一次
真实只读 worker，核验引用并整合，然后由父模型写入交付。失败后不重试选优。
流程指令来自独立版本模块，哈希随实现冻结，公共提示词独立复制到 controlled-v1。

D2/D3 的 worker instruction 完全相同，均来自公开题面所定义子问题；权限文件相同。
仅强制注入文件不同（完整/必要子集）。工具宿主忽略父模型自拟 instruction，防止
粘贴额外上下文破坏操纵。必要文件由原开发题的可见材料元数据指定。
这验证固定子问题的上下文注入范围，不验证整个原任务和子问题语义范围的变化。
D3/D4 只改变 worker effort。接收的请求参数、实际上下文和输入哈希独立持久化。

先导取原开发集首个适合拆分题，5 组各一次，共 5 个计划槽。单列、不参与后续估计。
最小开发计划取首个适合及首个无需拆分题，各组一次，共 10 槽；这是检验固定流程在
不同拆分价值任务上的机制开发，复用开发题且与先导有重叠，绝非留出或正式 80 题。
不根据先导输出挑题。计划在真实调用之前冻结。本轮 CLI 明确阻止开发矩阵运行，
等待 Astra 独立验收后再升级协议放行，不通过手改冻结计划解除。

主要准确性仍仅看最终隐藏验收，所有组均可通过；不调用工具也可能任务正确。
流程覆盖单独报告：D1 恰一次读取；D2–D4 恰一次真实成功 worker，有独立 usage、
输入哈希及 effort 回执。该覆盖是机器证据，父模型是否实质使用建议仍需盲审 trace。
漏调、审批拒绝、失败保留计划分母；未运行也显式列出。所有尝试用量合计父子，
未知不填零且停止继续支出。原始错误 trace 和进程回执保留，不重跑、不覆盖。

预注册比较 D1-D0、D2-D0、D3-D2、D4-D3。机制先导和 2 题开发不做收益显著性检验。
未来确认性实验仍需独立题集验收和家族级功效验证；沿用原设计的同时区间与双收益
门槛前须另行冻结。A 轨准确率天花板与正式功效仍未解决，本机制实验不能解决它们。

无限 Token/USD 显式开关；共享官方 runner、默认全局并发2、180秒、12回合、深度1、
每父最多2子（本协议要求恰一次）；维持现有权限隔离，不绕过审批。

```bash
uv run python -m playbook.experiments.b_controlled freeze --model gpt-6.2-sol --output reports/m6-b-controlled-v1/pilot.json
uv run python -m playbook.experiments.b_controlled freeze --model gpt-6.2-sol --phase controlled-development --output reports/m6-b-controlled-v1/development.json
PLAYBOOK_M6_UNLIMITED_BUDGET=true PLAYBOOK_MODEL_TOKEN_PRICES='{"gpt-6.2-sol":[2,0.1,10]}' uv run python -m playbook.experiments.b_controlled live --model gpt-6.2-sol --output reports/m6-b-controlled-v1/pilot.json
uv run python -m playbook.experiments.b_controlled report --model gpt-6.2-sol --output reports/m6-b-controlled-v1/pilot.json
```

价格仅延续历史估算配置，不宣称当前官方报价。全部真实调用仅用于上述一次先导。
