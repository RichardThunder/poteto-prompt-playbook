# Project Plan — Poteto Agent Prompt Playbook

## 1. 项目目标与核心假设

通过增量抓取并分析 `https://x.com/poteto` 的公开贴文及其引用的外部链接，系统化提炼其在 LLM Prompt 工程与 Agent 架构上的实践技巧；将这些技巧转化为结构化、可对比的 Prompt 方案，在统一评测基准上与未优化基线对比，验证是否实现：
1. **Token 节省**：在维持或提升质量前提下，降低 Input / Output / Reasoning 总 Token 与单任务成本。
2. **任务准确度提升**：提升工具使用正确率、意图理解完成率与任务一次性通过率（Pass@1），降低错误率与无效重试。

---

## 2. 端到端任务流设计

### Stage 1: 增量抓取与外链归档 (`ingest`)
- **数据源策略（`ego-browser` 主通道 + 本地快照离线通道）**：
  1. **主通道（X.com 抓取）**：通过 `ego-browser nodejs` 运行 ESM 脚本，复用用户 Ego Lite 登录态只读访问 `https://x.com/poteto`（含 Posts / Replies / Thread 详情页与 X Articles），在页面内通过 `page.evaluate()` 结构化提取贴文内容、时间戳、`tweet_id`、引用推文与外链，并将增量快照以绝对路径写入 `data/raw/`；如遇到未登录、2FA 或人机校验门禁，调用 `task.handOff()` 移交用户处理后继续；抓取完成后调用 `task.finish({ keep: [] })` 关闭任务空间。
  2. **外链抓取**：展开 `t.co` 短链后，公开静态页 / GitHub Raw / Gist / 博客优先用异步 `httpx` 轻量抓取并抽取正文 Markdown；需要 JS 渲染或登录态的页面（如 X Article）复用 `ego-browser` 读取。
  3. **离线通道**：支持从本地 JSON 快照导入（`--source file`），用于离线回放与无外网单元测试。
- **增量机制**：
  - 维护 `fetch_cursors(source, handle, newest_tweet_id, oldest_tweet_id, updated_at)`。
  - Posts 与 Replies 分别扫描，连续遇到两条水位处或更旧的原创贴文，或出现明确的列表结束信号，即可确认该页覆盖。置顶、转帖、重复 DOM 和加载停滞均不计入水位判定。两页都确认覆盖后才用扫描到的最新原创贴文推进水位。线程详情发现的贴文单独归档。
  - `--max-scrolls` 设置每页每轮的新增滚动预算，默认为 30。未完成时保存已提交的贴文 ID、已尝试的滚动深度与待推进水位，下轮从顶部回放并继续扫描。
  - 每轮最多访问 8 个线程详情页。未访问及读取失败的目标与贴文、游标一并提交到 SQLite，下轮优先处理。目标在成功解析或累计失败 3 次后移出队列，已确认的同作者成员通过 `conversation_id` 关联。
  - 迁移 2 新增 `thread_detail_queues` 表，可直接升级现有数据库。回退应用时可保留此附加表，已有贴文、外链和游标的数据结构兼容旧版。升级后的首轮扫描会重新建立旧格式的滚动断点。
  - 登录或验证交接时保留该账号的 TaskSpace ID。再次运行同一命令会接管该空间，复用它读取时间线、线程和文章。
- **外链分析与抽取**：
  - 展开 `t.co` 短链，为每个外链请求保留路径和查询参数，再独立计算去除跟踪参数后的 `url_hash`。每次外链连接前检查 DNS 返回的全部地址，并直连验证通过的公网 IP。
  - 针对不同链接类型分流解析：GitHub Repo / Gist / PR / Issue、技术博客/长文、文档页、X Article；抽取正文 Markdown 与代码块，建立 `post_links` 多对多关联。
  - 仅对新增或内容哈希变更的链接重新抓取；死链/超时记录状态码与错误信息，不阻塞主流程。

### Stage 2: 多维度 Prompt 优化分析 (`analyze`)
先通过“规则关键词 + 轻量 LLM 相关性分类”筛出与 Prompt/Agent/LLM 优化相关的贴文与外链，再按以下 **8 个分析维度**（4 核心 + 4 扩展）抽取结构化优化模式（每条均绑定 `tweet_id` / `link_id` 原文证据）：

| 编号 | 分析维度 | 重点观察问题 |
| :--- | :--- | :--- |
| D1 | **纯提示词文本与结构优化** | 措辞压缩、XML/Markdown 结构分层、正负约束写法、高信息密度规则、Few-shot 精选 |
| D2 | **大模型工具调用优化** | 工具描述与参数 Schema 精简、工具选择引导与决策优先级、输出截断/摘要、失败重试与降级策略 |
| D3 | **链式思考（CoT / Reasoning）优化** | 显式/隐式思考预算分配、结构化推理步骤、简单任务免过度思考、验证锚点与自检清单 |
| D4 | **子 Agent 环境隔离做法** | 上下文隔离（摘要传递 vs 全量历史）、只读/读写权限最小化、工作区/Worktree 隔离、单职责委派与结果协议 |
| D5 | **上下文管理与缓存优化（扩展）** | 静态前缀固定提升 Prompt Cache 命中率、动态状态后置、长对话压缩（Compaction）与去噪 |
| D6 | **规则分层与按需披露（扩展）** | 根 `AGENTS.md` + 子目录嵌套规则 + Skill 按需加载，避免常驻 System Prompt 膨胀 |
| D7 | **输出契约与停止条件控制（扩展）** | 结构化输出 Schema、冗长度约束、显式 Done Criteria 减少多余对话轮次 |
| D8 | **护栏与确定性反馈回环（扩展）** | 越权与幻觉防护、用 Lint/Typecheck/Unit Test 等确定性信号替代纯自然语言说教 |

### Stage 3: 提示词方案设计 (`prompts`)
所有方案以声明式 YAML + Markdown 模板存放在 `prompts/` 目录，包含元信息（`id`, `version`, `category`, `applied_techniques`, `evidence_refs`）：

1. **基线方案（Baseline）**：
   - `baseline_standard_v1`：常规、未经压缩与结构化精调的通用 Agent 系统提示词 + 常规工具描述（作为所有指标对比基准）。
   - `baseline_verbose_v1`（可选对照）：常见的“堆砌长规则”提示词，用于验证过度冗长带来的 Token 浪费与注意力稀释。
2. **单维度消融方案（Ablation Variants）**——单变量验证各维度真实贡献：
   - `opt_text_compact_v1`（仅应用 D1 纯文本精简与结构化）
   - `opt_tool_calling_v1`（仅应用 D2 工具调用优化）
   - `opt_cot_budget_v1`（仅应用 D3 链式思考优化）
   - `opt_subagent_isolation_v1`（仅应用 D4 子 Agent 上下文与环境隔离）
   - `opt_cache_layered_v1`（仅应用 D5/D6 缓存前缀与按需分层）
3. **组合优化方案（Composite Variants）**：
   - `opt_poteto_balanced_v1`：融合高收益技巧的均衡方案（兼顾准确度与 Token 成本）。
   - `opt_poteto_lean_v1`：极致 Token 压缩方案（面向高频低成本任务）。
   - `opt_poteto_high_accuracy_v1`：面向复杂多步工具与子 Agent 编排的高准确度方案。

### Stage 4: LLM 基准评测 (`eval`)
- **LLM 执行适配器（默认 `codex-oauth`）**：
  - 复用本机官方 `codex` CLI（ChatGPT OAuth 登录态，通过 `codex login status` 预检，**不读取原始 `~/.codex/auth.json`**）。
  - 通过子进程调用 `codex exec --json --ephemeral --ignore-user-config --ignore-rules --skip-git-repo-check -C <sandbox_dir> -s <sandbox_mode> -m <model>` 执行单题评测：
    - 每个任务独立创建临时沙箱目录，并将对应 Prompt Variant 注入沙箱指令文件（如沙箱内 `AGENTS.md` / Prompt 模板）及 `-c model_reasoning_effort=...` 等控制参数，彻底隔离宿主机个人配置与历史会话。
    - 逐行解析 JSONL 事件流（自动过滤非 JSON 日志行），采集 `item.started`/`item.completed` 工具调用轨迹与 `turn.completed.usage`（含 `input_tokens`、`cached_input_tokens`、`cache_write_input_tokens`、`output_tokens`、`reasoning_output_tokens`）。
  - 预留抽象 `LLMRunner` 接口，便于未来扩展 OpenAI API Key 或其他模型提供商。
- **基准任务集（`datasets/`）**：设计覆盖 5 类典型 Agent 任务的标准化评测集（每类 4~6 题，共 20~30 题，含确定性断言 + 边界陷阱题）：
  1. **多步工具链调用任务**：需按正确顺序调用多个工具并处理参数约束。
  2. **代码阅读与精准修改任务**：在隔离临时沙箱内读文件、改代码、跑测试。
  3. **长上下文信息抽取与综合分析任务**：考验抗干扰、意图完整覆盖与 Token 控制。
  4. **工具异常与边界拒绝任务**：工具返回报错/空结果或用户指令含歧义/越界时，考察容错恢复与边界遵守。
  5. **子 Agent 委派与任务拆解任务**：考察任务切片、最小上下文传递与汇总准确度。
- **双轨评分机制**：
  - **确定性校验器（Deterministic Verifiers）**：工具调用轨迹校验（名称、JSON Schema、合法参数、顺序、冗余次数）、沙箱最终状态/单测通过率、输出格式校验。
  - **默认题集 v5**：多步发现任务、恢复与探针失败任务及歧义暂停任务均按带参数和错误状态的有序 `tool_sequence` 判定，并在批量工具调用场景校验依赖步骤跨批次结果可见性（允许同级并行读取共享同一批次）。JSON 输出断言拒绝重复键与非标准常量；精确文件断言比较 UTF-8 字节，含末尾换行。只读任务与代码题检查相对初始快照的全部文件及目录成员变更，开发用 pytest 命令关闭字节码和 pytest 缓存。评分器先检查原工作区最终状态及非常规文件，再从普通文件字节构建独立评分快照，仅复制允许修改的路径，并由评测器注入 `verifier_files`。命令校验在新的隔离沙箱中运行。题集版本随断言变更递增并同步记录 `suite_sha256`，指标公式保持原有定义。
  - **LLM-as-a-Judge**：使用独立且固定的评审模型与 Rubric 对“意图理解完成率”与“回答质量”打分（双盲屏蔽方案名），降低主观偏差。
- **评测指标体系**：
  - **核心必测指标**：
    1. `tool_call_accuracy`（工具使用正确率 = 有效且符合预期工具调用数 / 总工具调用数，同时拆出 Tool Selection Accuracy 与 Argument Validity）
    2. `error_rate`（综合错误率：工具执行失败率、格式解析失败率、越界/幻觉调用率、任务最终失败率）
    3. `intent_fulfillment_rate`（意图理解完成率：需求点覆盖率与约束遵守率加权得分，0~100%）
    4. `one_shot_pass_rate`（任务一次性通过率 / Pass@1：首轮无人工干预、无兜底重试即满足全部核心断言的比例）
  - **效率与稳定性扩展指标**：
    5. `token_usage` & `token_savings_pct`（Input / Output / Reasoning / Cached Token 明细，及相对基线节省百分比）
    6. `cost_per_success_usd`（每个成功任务的平均成本，结合成功率避免“省 Token 但做错”的假优化）
    7. `latency_p50_ms` / `latency_p95_ms` & `avg_turns` / `redundant_tool_call_rate`
    8. `pass_consistency`（同题多次运行 `runs >= 3` 的方差与 Pass^k 一致性）
    9. `accuracy_per_1k_tokens`（单位千 Token 准确度效率分，用于绘制帕累托前沿）

M4 的指标版本为 `2.2.0`（相对 `2.1.0` 新增每试验 `input_token_breakdown` 记录并将 `mock` 提供方的工具 Schema 估算计入输入总量）。工具选择正确率按题目的正向工具及参数期望评分，参数有效率只检查工具契约。Pass@1 由确定性断言（含 `tool_sequence` 因果起点/完成顺序与严格 JSON 键去重）和被测模型的执行状态决定。意图完成率仅纳入取得意图分数的试验，由 `judge_scored_trials` 和 `judge_coverage_rate` 报告覆盖情况。没有有效分数时显示 N/A。历史运行按记录的模型单价估算方案费用。综合错误率以出现错误或未通过的试验为分子。Pass^k 是同题所有观察轮次均通过的题目比例，方差是逐题通过值的总体方差的平均数。P50 和 P95 使用线性插值。单位千 Token 效率为通过试验数除以千 Token 用量。中止时，仅在基线与候选拥有相同题目和轮次时计算 Delta。输入总量包含缓存输入，输出总量包含推理输出。方案费用与延迟只统计被测模型，运行总预算另计评审用量。费用使用 OpenAI 标准单价估算。可通过 `PLAYBOOK_MODEL_TOKEN_PRICES` 配置模型价格，数组顺序为非缓存输入、缓存输入、输出。

`--dry-run` 按方案、题目、重复次数汇总估算。Mock 使用确定性用量，真实模型使用固定执行开销与输出预留。Codex 按已完成的 turn 上报用量，熔断可以阻止继续调度，已在传输中的用量仍可能超出上限。API 适配器需配置 `OPENAI_API_KEY` 与 `PLAYBOOK_OPENAI_RESPONSES_URL`。三种运行器均可通过 `--no-judge` 使用离线 rubric 评分。Codex 评估使用限制读取范围的权限配置，独立验证命令依赖 macOS Seatbelt 或 Linux Bubblewrap。

### Stage 5: 详细对比报告 (`report`)
- **单方案详评报告（`reports/<run_id>/variants/<variant_id>.md`）**：
  - 方案设计摘要、应用的 `@poteto` 优化条目与原文溯源链接
  - 全量指标看板 + 相对 `baseline_standard_v1` 的 Delta 变化
  - 按任务类别的细分表现（找出最擅长与最薄弱的场景）
  - Token 结构拆解（System Prompt / Tool Schema / History / Reasoning / Output）
  - 代表性成功 Trace 摘录（最多三条，优先覆盖不同任务类别）
  - 失败案例归因（Failure Taxonomy + 典型失败 Trace 摘录与改进建议）
- **跨方案总览对比报告（`reports/<run_id>/summary.md`）**：
  - 所有方案横向对比总表（支持按准确度、省 Token、性价比排序）
  - 消融实验归因分析（每个维度的边际收益与副作用）
  - 帕累托最优方案推荐与可直接落地的 Prompt Playbook 模板

---

## 3. 分阶段实施路线图（Milestones）

| 阶段 | 目标 | 核心产物 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **M0: 规范与脚手架** | 初始化仓库、`AGENTS.md`、`pyproject.toml`、基础 CLI 与 SQLite Schema | `AGENTS.md`, `docs/plan.md`, `pyproject.toml`, `src/playbook/` 骨架 | `uv sync --dev`、`ruff`、`pyright`、`pytest` 全绿 |
| **M1: 增量抓取与外链解析** | 实现基于 `ego-browser` 的 `@poteto` 增量抓取、去重游标与外链正文抽取（含本地快照离线导入） | `src/playbook/ingest/`, `src/playbook/storage/` | 连续两次增量执行幂等无重复；外链展开、置顶跳过与失败隔离单测通过 |
| **M2: 多维度分析引擎** | 实现相关性筛选与 8 维度 Prompt 优化模式抽取 + 证据溯源 | `src/playbook/analyze/`, `docs/taxonomy.md` | 输出结构化分析库，每条模式具备可验证来源引用 |
| **M3: 提示词方案与评测集** | 编写基线/消融/组合 Prompt 方案与 20+ 标准化沙箱任务 | `prompts/`, `datasets/`, `src/playbook/prompts/` | Schema 校验 100% 通过；基线与优化方案 Diff 清晰 |
| **M4: 评测引擎与指标聚合** | 实现隔离沙箱、多模型 Adapter、预算熔断、双轨评分器与统计汇总 | `src/playbook/eval/` | Mock 端到端评测通过；`--dry-run` 准确预估成本 |
| **M5: 实跑评测与报告生成** | 执行真实 LLM 对比评测并自动生成单方案详评与总览报告 | `src/playbook/report/`, `reports/<run_id>/` | 所有方案均有完整报告，数据可复现、可追溯 |

---

## 4. 已确认架构决策

1. **X.com 抓取通道**：使用本机 `ego-browser`（已检测到 `v2.2.1`，基于 TaskSpace/Page API 只读增量抓取 + `task.handOff()` 人工协作兜底）。
2. **OpenAI 评测与分析通道**：使用本机官方 `codex` CLI 的 ChatGPT OAuth 登录态（已检测到 `codex-cli 0.172.0`，`codex login status` 验证为 `Logged in using ChatGPT`，已通过 `codex exec --json` 冒烟验证并确认原生返回 `input_tokens` / `cached_input_tokens` / `output_tokens` / `reasoning_output_tokens`）。
3. **默认安全与预算护栏**：所有评测均在临时隔离沙箱目录运行，默认 `--ephemeral --ignore-user-config --ignore-rules`，并设置 Token/并发上限以防触发 OAuth 速率限制。

## M3 本地校验与评测接口

```sh
uv run playbook prompts validate
uv run playbook prompts list
uv run playbook prompts diff baseline_standard_v1 opt_text_compact_v1
```

提示词模板和可选静态前缀的路径相对于各自的清单。模板使用 `{{task_context}}` 接收可选的动态上下文。静态前缀不含占位符，分层技能片段按清单中的名称供评测运行器按需加载。方案哈希覆盖规范化清单、模板和静态前缀的原始字节。CLI 的 Token 估算按 UTF-8 字节数除以 4 向上取整，实际用量由 M4 采集。`prompts validate` 通过只读 SQLite 查询核对原帖引用，可通过 `--db-path` 指定归档库。新工作区可按 README 的命令离线回放 M5 快照。新增的 v2 清单保留各自 v1 的提示词文件，独立记录原帖引用和版本哈希。[M5 公开来源与归因](evidence/poteto-m5.md)

默认评测集的工具契约使用 `list_files(path)`、`read_file(path)`、`write_file(path, content)`、`run_command(argv)` 与 `delegate(task, access, paths)`。M4 应在沙箱中映射这些操作或使用等价 Mock。每题的 `expected_tools` 是工具轨迹中的有序子序列。工具断言以名称及指定参数的值匹配事件。命令断言以参数列表运行可信的验证命令。JSON 断言对比完整的解析结果，正则断言搜索最终消息，拒绝断言可与工具边界断言共同使用。

## M5 评测报告

```sh
uv run playbook report --run-id latest --output reports/
```

可传入具体运行 ID，并通过 `--db-path`、`--prompts-dir`、`--datasets-dir`、`--suite` 指定历史库和本地元数据（读取已关闭的只读 WAL 归档库时可显式传入 `--immutable-db`，在线库默认使用带锁的只读快照事务）。报告从同一个 SQLite 只读事务读取运行、试验和归档来源，写入 `reports/<run_id>/summary.md`、`metrics.json` 和 `variants/<variant_id>.md`。JSON 使用独立的 `report_schema_version`（当前为 `1.5.0`），并保留原运行的指标版本。总览报告在推荐方案哈希匹配本地清单时附带可直接复用的 Prompt Playbook 模板与版本路径；若本地清单缺失或发生变更则显式省略以防版本漂移。单方案 Token 拆解表按列标明来源（`measured`、`estimated`、`derived` 或 `unavailable`）：新运行会在 `trace_json["input_token_breakdown"]` 中记录 System Prompt、Tool Schema 与 History 分项估算（`codex-oauth` 不暴露内置工具 Schema 与完整多轮历史，对应分项显式标为 `N/A` / `unavailable`），历史运行缺失分项时同样显式标为 `N/A` / `unavailable`。

默认优先选择 `baseline_standard_v1`，否则按原运行顺序选取首个基线方案。仅有与基线覆盖相同 `(task_id, trial_index)` 的方案参与基线差值、排名、帕累托前沿和场景推荐。基线无试验结果时，所有已记录方案的试验集合必须一致，才能生成跨方案排名、前沿和推荐。帕累托前沿最大化一次通过率并最小化 Runner Token 总量，完全相同的点共享前沿状态。成本敏感场景按历史 Runner 价格在可比较的成功方案中选取成本最低者，若均未通过则考虑全部可比较方案。

报告汇总 Codex 回执中明确的委派审批拒绝，仅在某类任务的所有已记录试验均有完整的拒绝证据、且全部委派调用被拒绝时，将该类排除出额外的基线对比和场景推荐。额外对比要求剩余任务和试验索引逐一匹配，并列出通过数、分母、执行端 Token 和基线差值。完整矩阵仍保留在原有指标、排名、消融和帕累托前沿中。混合或不完整的证据会显示为限制提示。JSON 中的 `delegation_approval_limitation`、`matched_approval_comparison` 和 `recommendation_basis` 记录对应范围与证据计数。

本地题集只有在版本和哈希均匹配时才用于补充历史任务元数据。提示词清单哈希匹配后，报告从数据库解析贴文和外链的归档地址。未完成、Mock、题集变更和提示词哈希不匹配的情况会显示在报告中。

## M6：修正评测限制的下一轮实验

[M6 实验设计](m6-experiment-design.md) 将单 Agent 提示词因素实验与真实子 Agent 实验分开，规定权限预检、真实 worker 回执、配对随机调度、全执行用量统计、任务家族置信区间及双重收益判据。当前为设计阶段，尚未实现或运行；不改变 M5 历史指标。实现新契约时须版本化指标、迁移和报告，保留历史回执。
