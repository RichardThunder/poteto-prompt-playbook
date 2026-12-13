# M5 公开来源与提示词归因

2026 年 12 月 8 日，通过 ego-browser 在 X 搜索 `@poteto` 的公开贴文，并在对应永久链接逐条核对作者路径、发布时间及正文。仓库内的 JSON 保存七条入选贴文的可见正文和链接。采样集中在与评测方案相关的机制，快照标记为部分覆盖。[可离线回放的快照](poteto-m5.json)

## 已纳入方案报告的证据

- **D6 按需调用技能。** 原帖说 “i like the flexibility of skills since you can omit or invoke on demand!” 这支持 `opt_cache_layered_v2` 和 `opt_poteto_high_accuracy_v2` 按当前任务选用技能。固定缓存前缀、目录规则和优先级沿用项目的分类原则。[原帖](https://x.com/poteto/status/2110498629307990461)
- **D8 用确定性检查统一交付质量。** 原帖说 “having deterministic checks ensures a standard quality across every builder - even designers and PMs contributing code”。`opt_poteto_high_accuracy_v2` 据此引用可运行的确定性检查。[原帖](https://x.com/poteto/status/2130101150418346219)
- **D8 从失败中建立检查。** 作者描述 `/correct` 会让 Agent “reflect on its mistakes and then build the deterministic checks for you”。`opt_poteto_high_accuracy_v2` 的这一引用对应出现失败后检查原因并复验的做法。[原帖](https://x.com/poteto/status/2123208699309347294)

## 原文记录的其他做法

- **D1 保留精简的判断性指令。** 作者在审核提示词中写道 “Irreducible judgment call (candidate to keep, only if concise)”，并建议用盲测消融评估保留文本的价值。这条建议针对指令取舍。[原帖](https://x.com/poteto/status/2128595523787431957)
- **D3 按角色配置推理。** 作者说 “i usually use higher reasoning for the coordinator agent and fast and efficient subagents for writing code”。这描述协调者与执行者之间的配置。[原帖](https://x.com/poteto/status/2093803749794042237)
- **评测规则和技能的贡献。** 作者建议 “create your own suite of evals” 来检查仓库内规则、技能和文档对 Agent 表现的影响。[原帖](https://x.com/poteto/status/2130080052738203742)
- **D8 把可机械判定的规则交给 Lint。** 贴文给出 “ask your agent to turn it into a lint rule” 的建议并链接到 pstack。外链文档列出的处理方式包括 “Offer the cheapest in-scope type, runtime, test, or CI lint.” 外链摘录来自已核对的 GitHub 修订版。[原帖](https://x.com/poteto/status/2123898792487576021) · [pstack 技能文档](https://github.com/cursor/plugins/blob/2f87c854fe3e2fcda44ca86b46ede35aad3c46b7/pstack/skills/no-comments/SKILL.md)

两份 v2 清单只添加上述三条直接关联的原帖引用，并复用 v1 模板、前缀与评测配置。报告从 SQLite 解析原帖 URL，并从对应版本的清单读取摘录。评测时可显式选择所需版本，避免 `--variants all` 将同一套指令的两个版本纳入同一轮评测。
