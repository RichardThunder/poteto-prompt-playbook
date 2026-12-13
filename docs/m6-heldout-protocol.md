# M6 完整固定题集协议 v1

本轮准备 A 120×9×3=3240 和 B 80×5×3=1200 个父试验，不启动真实调用。
这是固定题集配对描述实验。原正式确认性目标仍未完成；总体双收益和非劣决策均为
blocked。重复运行不能增加独立题数。旧近似区间不参与本入口的成功或推荐判断。

A 保留原九方案、题集、提示词和三次重复。B 新阶段名为 controlled-fixed-heldout-v1，
使用全部80题，不使用两题十槽或41题子集。沿用已验证受控流程，不能解释为自然委派。
D2/D3 同 worker instruction 和文件权限，仅强制注入上下文不同；D4 仅降低子 effort。
父 medium、子 medium/low，官方隔离 runner；全局并发2、180秒、12回合、深度1。
费用和Token无限开关须显式设置。价格配置只是估算，不是当前报价声明。

## 数据验收与适用结论

manifest 中保存每题参考解、原始错误、错误输出、缺失输出的实际验收结果，以及家族
成员清单、类别分布、开发ID/家族/题面/文件包重叠检查。A为51个操作家族，B为20个
机制家族，不能称120/80独立样本。既有逐题测试另含等价代码、symlink、公开检查和
独立手算B机制对照；本模块不修改题目与验收器。

判定：现有集合适合作为预先固定的合成题集描述评估，不能作为随机抽样总体留出集。
A跨类别复用操作，档案与业务题共享外壳，错误题复用同机制探针；B每机制四变体。
开发集与正式集无相同任务ID或完整输入包并不证明语义独立；相同JSON交付、批准优先、
证据定位等通用技能允许复用。候选来源及生成模板见原数据验证文档；不能据名称不同
推定独立。未发现本轮参考解验收失配不等于人工穷尽证明；父线程需审查固定集合后放行。
模型只收到题面与公开工作区，不发送expected、隐藏验收、reference或完整metadata。
B仅由宿主使用necessary_paths和worker_instruction控制实验；不直接发送其余metadata。

## 固定指标

A八个方案对基线B；B D1-D0、D2-D0、D3-D2、D4-D3。类别等权、类别内题目等权、
每题三次重复配对。主要描述量为最终语义验收通过率差和算术平均Token比。
报告所有失败类别、未运行槽、流程覆盖、父子用量、缓存输入和原始trace。
所有计划槽均在分母中；失败不删除，未运行给准确率最好/最坏界限。任何未知父子用量
不填零，停止继续支出且阻断资源结论。资源包含所有父子尝试，禁止只选成功试验。
原双收益点门槛准确率增益≥.05、资源比≤.90及原区间/配对资源检验要求不变；NI
边界仍为.02。当前入口不计算获认证总体区间，所有总体决策保持blocked。
延迟、流程依从、过度委派和effort回执是次要描述，不能替代最终交付验收。

## 冻结、启动与恢复

```bash
uv run python -m playbook.experiments.formal_run --model gpt-6.2-sol --output reports/m6-heldout-protocol
uv run python -m playbook.experiments.formal_run --report A --output reports/m6-heldout-protocol
uv run python -m playbook.experiments.formal_run --report B --output reports/m6-heldout-protocol
```

冻结独占发布，不覆盖；重冻结使用新目录。manifest记录源码、数据、提示词哈希。
独立审查记录须为m6-fixed-heldout-review-1，绑定manifest文件SHA256，设置
approved_fixed_task_execution=true、population_confirmation="blocked"。
这表示人工审核意见，不是身份认证；本轮不生成批准记录。

放行后分别运行（同命令恢复），必须提供当前配置完全匹配的permission_smoke证明：

```bash
PLAYBOOK_M6_UNLIMITED_BUDGET=true uv run python -m playbook.experiments.formal_run --launch A --output reports/m6-heldout-protocol --review REVIEW.json --permission-proof PROOF.json
PLAYBOOK_M6_UNLIMITED_BUDGET=true uv run python -m playbook.experiments.formal_run --launch B --output reports/m6-heldout-protocol --review REVIEW.json --permission-proof PROOF.json
```

同时设置已审核PLAYBOOK_MODEL_TOKEN_PRICES；启动比较官方CLI、模型、环境和实现配置。
A使用原原子claim/回执与reconcile接口。B使用独占claim和回执；孤儿claim会拒绝覆盖，
须人工核对进程和用量后保留失败，不删除重跑。完整结果、配置或用量未核对时不得继续。
B新增接受记录版本，仅适用于新阶段，旧先导/开发协议不变。禁止绕过门禁手改计划。

权限证明适用性必须按当前configuration逐字段比较；旧证明不能因曾通过就自动复用。
当前manifest记录待核对状态；启动前若源文件/CLI/价格/环境变化则拒绝，重新冻结和审核。
本轮无真实LLM调用；题集确认性不足、总体抽样设计与可靠区间仍为后续必要工作。

本轮只读配置核对结果见 permission-applicability.json：现有A OS权限证明的完整配置
与当前配置一致；旧D1证明的implementation字段不一致，因此不能直接复用为当前B
证明。B启动还要求review绑定d1_permission_evidence和d1_permission_sha256，验证其
configuration完全一致、failure为空、execution.status为ok。父线程需核查其中真实
工具调用证据；本轮按授权不重发任何权限探针真实调用。此缺口不妨碍冻结完整80题。

A的T/S/V平均主效应与二、三阶交互按原三因素编码从八组配对均值计算，作为次要描述；
C单独相对B。旧statistics报告若另行生成，只能作为历史近似敏感性附录，不得覆盖本
入口blocked决策。裁判与确定性验收不一致、错误类型与人工盲审建议使用情况仍需在
真实结果产生后汇总；当前pending报告不虚构这些尚未发生的观测。
