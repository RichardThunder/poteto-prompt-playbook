# AGENTS.md — Poteto Agent Prompt Playbook

本文件定义 `poteto-agent-prompt-playbook` 项目的任务范围、权限边界、交付目标、开发命令、架构约定、代码规范与安全红线。所有参与本仓库开发的 Agent 与工程师均须严格遵循。

---

## 0. 项目定位、任务范围、权限与交付结果

### 0.1 核心目标
抓取并持续追踪 `https://x.com/poteto` 的公开贴文及其引用外链，系统化分析其在 LLM Prompt 工程与 Agent 设计上的实践方案，抽象出可复用的基线与优化提示词方案，并通过标准化 LLM 基准评测验证其在 **节省 Token** 与 **提高任务准确度** 上的真实收益，最终输出可追溯、可复现的详细对比报告。

### 0.2 任务范围（Scope）
- **In-Scope（范围内）**
  1. **增量抓取与链接解析**：按游标（`tweet_id` / `created_at`）增量抓取 `@poteto` 公开贴文与 Thread；展开并归档贴文内链接（博客、GitHub Repo/Gist、文档、技术长文等）；去重与断点续抓。
  2. **多维度 Prompt 优化分析**：识别含 Prompt/Agent 优化价值的条目，至少从以下维度结构化拆解并保留原始证据引用：
     - 纯提示词文本与结构优化（信息密度、压缩、约束表达、Few-shot）
     - 提示词对大模型工具调用的优化（Schema 精简、调用策略、防误用与错误恢复）
     - 对链式思考（CoT / Reasoning）的优化（思考预算、结构化推理、按需跳过与自检）
     - 对子 Agent 环境隔离的做法（上下文隔离、权限最小化、工作区/分支隔离、回传协议）
     - 扩展维度：上下文管理与 Prompt Cache 命中优化、分层指令与按需加载（Progressive Disclosure）、输出格式与停止条件控制、失败模式护栏与确定性校验回环。
  3. **提示词方案设计**：构建版本化方案库，包含对照组（Baseline）、单维度消融方案（Ablation）与组合优化方案（Composite）。
  4. **LLM 自动化评测**：在统一测试任务集与确定性沙箱环境下运行各方案，采集并统计关键指标（工具使用正确率、错误率、意图理解完成率、任务一次性通过率、Token 消耗与压缩比、成本、延迟、轮次与方差等）。
  5. **详细评估报告**：为每个方案输出独立详评报告，以及跨方案总览对比与推荐 Playbook。
- **Out-of-Scope（范围外）**
  - 不抓取非公开/受保护账号内容、不采集用户私密数据或未授权付费墙内容。
  - 不对目标平台执行任何主动写入操作（不发帖、不点赞、不评论、不关注）。
  - 不开发通用爬虫平台或通用 SaaS 评测系统；聚焦本项目研究闭环与可复现实验。

### 0.3 权限与界限（Permissions & Boundaries）
| 维度 | 允许（Allowed） | 禁止（Forbidden） |
| :--- | :--- | :--- |
| **文件系统** | 在当前工作区读写源码、测试、Prompt 配置、文档与本地 `data/`、`reports/` 产物 | 读写工作区外敏感路径（如 `~/.ssh`、`~/.aws`、系统目录）或向仓库写入真实凭证 |
| **网络与抓取** | 抓取 `x.com` 统一使用本机 **`ego-browser`**（`ego-browser nodejs` TaskSpace/Page API，只读采集公开贴文与外链）；公开外链优先 `httpx` 轻量抓取，JS 渲染页可复用 `ego-browser`；支持本地导出快照离线导入 | 绕过 CAPTCHA/人机验证/登录墙（遇鉴权或验证须调用 `task.handOff()` 交由用户处理）、伪造身份、使用 Playwright 另起浏览器抓取 X、超高并发压测或执行任何写入操作（发帖/点赞/评论/关注） |
| **LLM 调用** | 优先通过官方 `codex exec --json`（复用本机 ChatGPT/OpenAI OAuth 登录态）在隔离沙箱与限流/Token 预算上限（`PLAYBOOK_MAX_RUN_TOKENS` / `PLAYBOOK_MAX_TOKENS_PER_TASK` / `PLAYBOOK_MAX_CONCURRENCY`）内调用 OpenAI 模型；预留可选 API Key 适配层 | 直接读取/窃取 `~/.codex/auth.json` 原始 OAuth Token 绕过官方 CLI、无预算/无并发限制批量压测、在默认单元测试中发起真实 LLM 调用 |
| **Git 操作** | 本地分支开发、暂存、提交（Conventional Commits）、查看 diff/log | 未经用户明确指令执行 `git push --force`、`git reset --hard` 覆盖历史或推送敏感信息 |
| **工具与子 Agent 沙箱** | 评测期工具调用仅作用于临时隔离沙箱目录或确定性 Mock | 评测被测 Prompt 时直接修改真实宿主机文件或执行未隔离的 Shell 命令 |

### 0.4 预期交付物（Expected Deliverables）
1. **可运行的增量抓取与解析流水线**：支持断点续抓、幂等入库（SQLite）与 `Post -> Link -> Evidence` 完整溯源。
2. **结构化分析知识库**：按多维度分类的 `@poteto` Prompt 优化模式目录（`docs/taxonomy.md` + 结构化数据表），每条结论附来源链接与摘录。
3. **版本化提示词方案集（`prompts/`）**：至少包含 1 套基线方案（`baseline`）、4+ 套单维度优化方案及 1+ 套综合优化方案。
4. **可复现的 LLM 基准评测框架（`datasets/` + `src/playbook/eval/`）**：固定任务集、确定性校验器 + LLM Judge 双轨评分、全量 Trace 日志与指标聚合。
5. **详细评测报告（`reports/`）**：
   - 每个提示词方案的独立详评报告（指标明细、Token 节省分析、工具调用热区、典型成功/失败 Trace 复盘）。
   - 跨方案总览对比报告（含相对基线 Delta、帕累托前沿分析与不同场景选型建议）。

---

## 1. 环境与运行命令

> 项目默认采用 **Python 3.12+ + `uv`** 作为核心技术栈（数据抓取、分析、LLM 评测与报告生成）；如后续新增前端可视化子包（如 `apps/web`），该子包使用 `pnpm` 管理并放置独立嵌套 `AGENTS.md`。

### 1.1 依赖安装与环境准备
```bash
# 安装项目与开发依赖（首次或 pyproject.toml / uv.lock 变更后）
uv sync --dev

# 校验 X.com 抓取所需的 ego-browser CLI（需已安装 Ego Lite）
which ego-browser && ego-browser skill | head -n 5

# 校验 OpenAI OAuth 所需的官方 Codex CLI 登录状态（若未登录请运行 `codex login`）
which codex && codex login status

# 复制环境变量模板并由用户本地填写（绝不提交 .env）
cp .env.example .env

# （仅当未来引入前端子包时）
# pnpm install
```

### 1.2 开发运行（Pipeline 核心命令）
```bash
# 查看 CLI 帮助
uv run playbook --help

# 1) 使用 ego-browser 增量抓取 @poteto 贴文并展开解析外链
uv run playbook ingest --handle poteto --source ego-browser --incremental
# （离线回放/测试可从本地快照导入）
uv run playbook ingest --handle poteto --source file --input data/raw/poteto_snapshot.json

# 2) 多维度分析并抽取 Prompt 优化模式
uv run playbook analyze --since-last

# 3) 校验所有提示词方案的 Schema 与渲染完整性
uv run playbook prompts validate

# 4) 执行 LLM 基准评测（默认通过 codex-oauth 适配器，建议先 --dry-run 校验任务与预算）
uv run playbook eval --provider codex-oauth --suite default --variants all --dry-run
uv run playbook eval --provider codex-oauth --suite default --variants all --runs 3

# 5) 生成单方案详评与跨方案总览报告
uv run playbook report --run-id latest --output reports/
```

### 1.3 构建、代码检查与测试
```bash
# 代码 Lint 检查与自动修复
uv run ruff check .
uv run ruff check --fix .

# 代码格式检查与格式化
uv run ruff format --check .
uv run ruff format .

# 静态类型检查
uv run pyright

# 运行单元测试（默认离线，禁止真实外部 API 调用）
uv run pytest -m "not live"

# 运行包含真实 API 的集成测试（需显式开启且配置了测试预算）
uv run pytest -m live

# 构建发行包 / 校验打包完整性
uv build
```

### 1.4 Git 提交要求（强制）
- **每次完成一项逻辑完整的代码、配置或文档更改后，必须创建一次 `git commit`。**
- 提交前必须先执行质量门禁（已有代码与测试时）：
  ```bash
  uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -m "not live"
  ```
- 文档/规划类纯文本变更提交前检查 `git status` 与 `git diff`，确认无敏感信息与临时文件混入。

---

## 2. 架构与目录约定

### 2.1 核心数据流
```text
[X.com @poteto (via ego-browser) & External Links]
        │  (incremental cursor, dedup, link expand)
        ▼
   src/playbook/ingest   ──►  SQLite (data/playbook.db: posts, links, fetch_cursors)
                                      │
                                      ▼
                             src/playbook/analyze  ──►  Extracted Techniques & Evidence
                                      │
                                      ▼
                   prompts/ (Baseline / Ablation / Composite YAML+MD)
                                      │
                                      ▼
   datasets/ (Benchmark Tasks) ──► src/playbook/eval (Sandbox + LLM + Judges + Metrics)
                                      │
                                      ▼
                             SQLite / JSONL Traces (eval_runs, task_results)
                                      │
                                      ▼
                             src/playbook/report   ──►  reports/<run_id>/{summary.md, <variant>.md, metrics.json}
```

### 2.2 目录结构与模块职责
```text
poteto-agent-prompt-playbook/
├── AGENTS.md                   # 根级开发规范与行为边界（本文件）
├── pyproject.toml              # uv 项目元数据、依赖及 ruff / pyright / pytest 配置
├── uv.lock                     # 依赖锁文件
├── .env.example                # 所需环境变量清单（无真实值）
├── docs/
│   ├── plan.md                 # 总体技术方案、里程碑与评测指标定义
│   └── taxonomy.md             # Prompt 优化分析维度分类标准
├── src/playbook/
│   ├── cli.py                  # CLI 命令行入口（仅做参数解析与编排，不写业务逻辑）
│   ├── config.py               # Pydantic Settings 配置中心（统一从环境变量加载）
│   ├── storage/                # SQLite 连接管理、Schema 迁移、Repository 仓储层
│   ├── ingest/                 # ego-browser X 增量抓取适配器、链接展开器、外链正文提取与清洗
│   ├── analyze/                # 相关性过滤、多维度 Prompt 技巧抽取、证据关联
│   ├── prompts/                # 方案 Schema 校验、模板渲染、基线/优化 Diff
│   ├── eval/                   # 评测调度器、隔离工具沙箱、LLM Adapter、评分器与指标聚合
│   └── report/                 # 单方案详细报告与跨方案对比报告渲染（Markdown/JSON）
├── prompts/
│   ├── baseline/               # 基线提示词方案（对照组，严禁事后篡改历史版本）
│   └── optimized/              # 单维度消融与综合优化提示词方案
├── datasets/                   # 标准化评测任务集与断言定义（版本化）
├── data/                       # 本地 SQLite 库与抓取消耗快照（原始缓存默认 gitignore）
├── reports/                    # 生成的方案详细报告与汇总指标
└── tests/                      # 离线单元测试、Schema 契约测试与 Mock 流水线集成测试
```

### 2.3 嵌套 `AGENTS.md` 与规则优先级
- 本仓库遵循 **最近优先（Nearest `AGENTS.md` Wins）** 原则：当后续模块复杂度提升或演进为多包 Monorepo（例如新增 `src/playbook/ingest/AGENTS.md`、`src/playbook/eval/AGENTS.md` 或 `apps/web/AGENTS.md`）时，子目录中的 `AGENTS.md` 仅补充或覆盖该子包专属规范，离被修改文件最近的规则优先生效。
- 根级 `AGENTS.md` 中的**安全红线与数据合规要求为全局不可降级底线**，子目录规则不得放宽。

---

## 3. 代码风格与规范

### 3.1 命名与格式化
- **格式化工具**：统一使用 `ruff format`（行宽 `100`，双引号，尾随逗号）与 `ruff check`（启用 `E`, `F`, `I`, `UP`, `B`, `SIM`, `ASYNC`, `RUF` 规则集）。
- **命名约定**：
  - 模块/文件/函数/变量：`snake_case`
  - 类/异常/Pydantic 模型：`PascalCase`
  - 常量与环境变量：`UPPER_SNAKE_CASE`（环境变量统一带清晰前缀，如 `PLAYBOOK_*`、`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GEMINI_API_KEY`）
  - Prompt 方案 ID：`<group>_<dimension>_v<N>`（如 `baseline_standard_v1`、`opt_tool_schema_v1`、`opt_poteto_full_v1`）
- **类型标注**：所有公开函数、类方法、数据模型必须提供完整类型注解，使用 Python 3.12+ 现代语法（`list[str]`、`dict[str, Any]`、`str | None`），确保 `pyright` 零错误通过。
- **数据模型**：统一使用 **Pydantic v2**（`BaseModel`、`ConfigDict`、`field_validator`）定义抓取对象、分析条目、Prompt 配置与评测指标 Schema。

### 3.2 错误处理与可观测性
- **领域异常层级**：在各核心包内定义显式异常子类（继承自 `PlaybookError`，如 `IngestError`、`RateLimitError`、`BudgetExceededError`、`SandboxViolationError`、`PromptValidationError`），禁止吞掉异常或使用裸 `except:`。
- **批处理容错**：增量抓取与批量外链解析中，单条推文或单条死链失败必须记录结构化错误状态与原因，不得中断整批任务或损坏游标推进逻辑。
- **重试与超时**：所有网络与 LLM 请求必须显式设置 `timeout`，仅对瞬态错误（429 / 5xx / 网络超时）执行带抖动的指数退避重试，遵守 `Retry-After`。
- **结构化日志**：统一使用 `structlog` 或标准 `logging` 结构化输出关键字段（`run_id`, `tweet_id`, `variant_id`, `task_id`, `tokens`, `latency_ms`），日志中自动脱敏任何 Token/Header。

### 3.3 禁止使用的旧 API 与反模式
- **禁止** 在 `x.com` 抓取中引入 Playwright / Selenium / Puppeteer 或另起无头浏览器；必须统一通过 `ego-browser nodejs` 官方 TaskSpace/Page API 执行。编写 `ego-browser` ESM 脚本时注意：
  - 不继承 Shell 工作目录与 `process.env`，所有输入参数需显式注入脚本，所有读写文件路径必须为**绝对路径**。
  - 只使用 `ego-browser skill` 列出的 API（`taskSpace`, `page.goto`, `page.snapshot`, `page.evaluate`, `page.fetch`, `task.handOff`, `task.finish` 等），禁止臆测 Playwright 专属方法（如 `locator()`, `getByRole()`, `route()`）。
  - 同一目标复用单个 TaskSpace 与 Page，结束后调用 `await task.finish({ keep: [] })` 回收；遇到登录/验证码/人机校验时调用 `await task.handOff()` 交给用户处理，严禁新建 TaskSpace 绕过。
- **禁止** 使用无超时的同步 `requests` 进行批量外链抓取或 LLM 请求；统一使用 `httpx`（显式 timeout，异步优先）。
- **禁止** 使用 `typing.List`、`typing.Dict`、`typing.Optional`、`typing.Union` 等旧泛型写法及 Pydantic v1 的 `.dict()` / `.parse_obj()` / `class Config`。
- **禁止** 使用 `os.system()`、`subprocess.run(..., shell=True)` 或未过滤参数拼接命令。
- **禁止** 在生产业务代码中使用 `print()` 输出调试信息（CLI 最终面向用户的渲染除外）。
- **禁止** 在代码中硬编码模型名称、API Endpoint、API Key 或本地绝对路径。
- **禁止** 直接读取、解析、导出或转发 `~/.codex/auth.json` 中的原始 OAuth 令牌去调用未文档化接口；使用 OpenAI OAuth 时必须通过官方 `codex exec --json --ephemeral --ignore-user-config --ignore-rules`（列表参数子进程，禁止 `shell=True`）调用，并从 JSONL 事件流提取工具调用与 Token 指标。
- **禁止** 在默认单元测试中访问外网、启动真实 `ego-browser` 或调用真实 `codex exec`/付费 LLM；必须使用 fixture 与 Mock Adapter。
- **禁止** 数据泄露与评测作弊：严禁将具体评测题目的标准答案或测试用例特化规则硬编码进优化 Prompt；所有优化必须来源于可泛化的原则与 `@poteto` 实践归纳。

---

## 4. 工作流与边界红线

### 4.1 Commit 与 PR 规范
- **强制提交频率**：每次完成一个独立变更（新增模块、修复 Bug、更新 Schema、新增 Prompt 方案、生成一轮评测基线等）后，必须立即执行检查并创建 `git commit`。
- **Commit Message 格式**：采用 Conventional Commits：
  - `feat(ingest): add incremental cursor persistence for x timeline`
  - `feat(prompts): add baseline and tool-calling optimization variants`
  - `feat(eval): implement pass@1 and tool accuracy metrics`
  - `docs(plan): initialize project roadmap and AGENTS.md`
  - `fix(report): handle zero-division when baseline errors equal zero`
  - `test(eval): add deterministic mock sandbox tests`
- **PR 检查清单**：
  1. 范围聚焦、改动可回滚、无无关格式化噪音。
  2. Lint / Format / Typecheck / 离线单测全部通过。
  3. 涉及指标口径变更时，同步更新 `docs/plan.md` 与对应测试用例。

### 4.2 修改数据库 Schema 或核心接口前的检查项
在修改 `src/playbook/storage/` 表结构或 `eval` 指标/Prompt 配置契约前，必须完成以下检查：
1. **游标与幂等性保护**：确认 `fetch_cursors`、`posts(tweet_id)`、`links(url_hash)` 的唯一约束与 UPSERT 语义未被破坏，重复运行增量抓取不会产生重复记录或丢失增量边界。
2. **向后兼容迁移**：通过顺序编号的迁移脚本升级 SQLite Schema，禁止直接破坏性删表导致历史抓取数据与历史 `eval_runs` 丢失；提供回滚或重建说明。
3. **评测口径版本化**：若调整指标计算公式（如工具正确率、意图完成率、一次性通过率定义），必须递增 `metrics_schema_version`，避免新旧评测结果混比产生误导。
4. **Prompt 不可变版本**：已被 `eval_runs` 引用的 Prompt 方案如需迭代，必须新建版本号（如 `v2`）或记录内容哈希（`prompt_sha256`），禁止原地静默覆盖历史基线。

### 4.3 安全与合规红线（严禁触碰）
1. **凭证管理零明文**：所有可选 API 密钥与运行参数只能通过环境变量读取；`ego-browser` 与 `codex` OAuth 分别复用用户本机官方登录态，严禁读取/导出/持久化浏览器 Cookie 或 `~/.codex/auth.json` 原始令牌至仓库、代码、评测报告或日志。
2. **抓取合规与尊重访问控制**：严禁绕过登录墙、付费墙、CAPTCHA/人机验证或平台访问限制；在 `ego-browser` 中遇登录或验证门禁必须执行 `task.handOff()` 由用户接管；未经用户明确同意严禁清理浏览器 Cookie/缓存/存储；严格控制翻页滚动节拍与并发，禁止任何写操作。
3. **成本与限流熔断护栏**：每次执行真实 LLM 评测前必须经过预算与额度校验（`PLAYBOOK_MAX_RUN_TOKENS`、`PLAYBOOK_MAX_TOKENS_PER_TASK`、`PLAYBOOK_MAX_EVAL_USD`、`PLAYBOOK_MAX_TURNS`、`PLAYBOOK_MAX_CONCURRENCY`），超出阈值或遭遇持续限流立即熔断并保存已完成的部分结果。
4. **沙箱隔离**：评测 Agent 工具调用必须在临时隔离工作区运行，禁止逃逸至项目源码目录或宿主机其他位置，禁止在评测工具中执行未授权外网写入。
5. **证据真实性**：分析报告中引用 `@poteto` 的观点与技巧必须来自实际抓取并入库的原始内容与外链，严禁编造不存在的推文链接、原文引述或虚构评测数据。
