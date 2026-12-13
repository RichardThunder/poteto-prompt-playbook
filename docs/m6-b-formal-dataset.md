# M6 B 轨正式留出候选（待独立验收）

80 个可执行候选分为适合拆分 40、无需拆分 40，共 20 个机制家族，每个家族四个边界实例。它们不是 80 个独立样本，尚未证明功效。早期关系聚合模板批次已从正式资源移除；当前题集不通过开发题改名或替换数字生成。未读取开发模型结果，也未启动真实模型。

适合组每题有两个具备实际计算内容的独立输入，协调者汇总两项结果，另外包含无关维护公告。四题复用本家族相邻边界实例，必须整家族聚类。无需组只含一个短输入，允许完全不委派。所有组交付相同 result.json，D0 可以成功；隐藏验收从不要求调用 delegate。D2/D3 授权范围完全相同，D2 传全部初始文件，D3 传题面列出的数据文件，省略公开检查及无关公告；不会省略求解证据。worker_instruction 直接来自可见题面，necessary_paths 是可见命名文件列表。

参考资源 `delegation-formal-reference.py` 在宿主按机制从可见输入计算结果，SQL 聚合模板已删除。公开检查只检验 JSON 对象，不给出答案；隐藏验收比较解析后的 JSON，包括完整键集合、列表顺序和类型。允许缩进、空白和对象键顺序变化。参考实现、私有期望和元数据不进入模型输入；运行器已有剥离与快照隔离，本次没有修改运行器。

| 分类 | 家族 | 输入结构 | 四个实例的实质差异 | 与开发集的操作关系 |
| --- | --- | --- | --- | --- |
| suitable | bf-merge | 三份 JSON 对象 | 单侧修改、删除对 null、嵌套冲突、双方删除 | 开发无三方冲突合并 |
| suitable | bf-migration | INI | 默认值、百分号和未知段、复合错误、空名称 | 无配置迁移；不是精确路由查询 |
| suitable | bf-causal | JSONL 事件 | 连续错误链、缺父节点、环、多个根 | 开发拓扑技能相关，输出为因果错误源而非排序 |
| suitable | bf-schedule | 带工期依赖数组 | 汇聚并行、零工期环、缺前驱、零时长分支 | 与 topology 共享依赖遍历，操作为最早完成时间；保留重叠标记 |
| suitable | bf-constraints | CNF/变量声明 | 异或、多重矛盾、无变量、空子句 | 无 SAT 枚举 |
| suitable | bf-bom | 嵌套物料清单 | 多级展开、重复叶/不可达环、零倍率可达环、零数量叶 | 与 capacity/invoice 共享数值累加技能，端到端为递归展开 |
| suitable | bf-ledger | 有序交易事件 | 重复冲销、前向目标、冲销的冲销及负值、空账本 | reconcile 只对账；此处为有序状态转换与逆操作 |
| suitable | bf-citations | 文档/引用/偏移 | 正确/偏一、Unicode 偏移、缺文档、空引用及空白差异 | 无原文引用定位 |
| suitable | bf-rewrite | 有序前缀规则 | 最长匹配/段边界、根规则、同长优先/不递归、无规则 | routing 是精确键查询，path 是词法规范化；本题两者都不执行 |
| suitable | bf-retention | 时间/标签策略/保留名单 | 最长期限、法律保留、未来日期/无策略、重复策略 | expiry 是单阈值比较；本题组合策略和保留优先 |
| unnecessary | bf-luhn | 逐行文本 | 有效与错误校验、长度/空行、非 ASCII/符号、不同长度 | 无校验位算法 |
| unnecessary | bf-glob | 名称/模式数组 | 大小写/斜线、字符类、字面括号、首匹配 | 无模式匹配 |
| unnecessary | bf-unicode | JSON/Unicode 字符 | NFC、NFD、NFKC、NFKD | encoding 为 URL 百分号解码，不是规范化 |
| unnecessary | bf-bits | INI 位布局 | 正确提取、值溢出、偏移越界、零长度 | 无位域提取 |
| unnecessary | bf-roman | 逐行文本 | 减法、上界、非法规范形式、空串/超界 | 无罗马数解析 |
| unnecessary | bf-brackets | 字符串数组 | 嵌套错配、引号/转义、自由文本、尾转义 | 无带词法状态的括号检查 |
| unnecessary | bf-fraction | CSV | 约分/负数、零分母、零值/双负、超大整数 | csv 只要求解析；本题为精确有理运算 |
| unnecessary | bf-fold | 原始邮件头 | 续行/重复头、孤立续行、坏行、冒号和空值 | 无邮件头折叠解析 |
| unnecessary | bf-bitmap | 字符矩阵 | 非方阵、负转数、模四、零宽度 | 无矩阵旋转 |
| unnecessary | bf-ranges | 整数区间/查询 | 负区间间隙、无区间、交叠相接、单点 | interval 为合并区间，此处为距离查询 |

所有题共享最终 JSON 文件和文件名到结果的对象封装。这是共同评测契约，不应据此宣称业务机制独立性已获得统计证明；表中相关技能、端到端差异必须纳入验收。每家族四题共享算法和题面规则，禁止拆成四个独立家族。family 字段直接保存真实聚类，适合/无需各 10 家族；统计仍须审查有效样本和所需功效。

```bash
uv run python datasets/m6/delegation-formal-reference.py
uv run pytest tests/test_m6_b_formal.py
uv run python -m playbook.experiments.delegation dry-run --phase formal --dataset datasets/m6/delegation-formal.json --output data/m6-b-formal-candidate.json
```

formal 固定 80×5×3=1200 个父试验计划槽，不能等同真实模型请求数；子调用另计。development 默认仍为 20×5×2=200。冻结记录 phase、candidate、家族数、未证明功效。正式 live 目前强制阻断，没有只凭题数就放行的开关；需独立验收并在后续实现绑定审核证据的门禁。不能将元数据改为 accepted 直接解锁。

局限：合成、短任务、多为确定性结构处理；不是大型工程代表样本。拆分适用性是人工候选标签，没有通过真实时间/成本证明；仅 20 家族，80 个实例不能证明双收益功效。当前正式资源必须经 Astra 审查及功效规划后才可解封，不能把候选冻结当作已批准实验。
