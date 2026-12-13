# Poteto Agent Prompt Playbook

增量抓取并分析 [`@poteto`](https://x.com/poteto) 的公开贴文与引用外链，系统化提炼 LLM Prompt 与 Agent 优化方案（纯提示词、工具调用、链式思考、子 Agent 隔离及上下文/缓存优化），构建基线与消融/组合提示词方案库，并通过 OpenAI（官方 Codex CLI OAuth）自动化基准评测验证 **Token 节省** 与 **任务准确度提升**，输出可追溯、可复现的详细对比报告。

**研究博客** · [Poteto 提示词，真的有效吗？](docs/blog/index.html)　下载仓库后用浏览器直接打开 `docs/blog/index.html`，可离线切换提示词片段、比较两种统计范围下的通过率和 Token 消耗。

## 快速开始

```bash
# 1. 安装依赖
uv sync --dev

# 2. 检查本机工具依赖（ego-browser 与 Codex OAuth）
which ego-browser && ego-browser skill | head -n 5
which codex && codex login status

# 3. 查看 CLI 命令
uv run playbook --help

# 4. 运行质量门禁与离线单测
# 离线测试使用本机 Node.js 执行模拟浏览器脚本
uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -m "not live"
```

## 增量抓取与快照回放

```bash
uv run playbook ingest --source ego-browser --handle poteto --incremental
uv run playbook ingest --source file --input data/raw/poteto_snapshot.json --skip-links
```

本地快照使用 `{"handle":"poteto","posts":[...]}` 或贴文数组。每条贴文需要
`tweet_id`、`url` 和 `text`，可携带时间、会话、引用和链接字段。两个来源各自维护游标，
贴文和外链在同一个 SQLite 库中去重。

`--skip-links` 只入库链接引用，后续运行会抓取待处理链接。`--refresh-links` 会重新抓取已归档链接。
如果增量扫描在到达上一轮水位前达到采集上限，已抓取的数据仍会入库，游标会保留原水位。
如果是 `--max-posts` 触发上限，可提高该值后继续。

在新工作区校验 M5 提示词前，可离线导入已核验的公开贴文。回放会保留采集水位。

```bash
uv run playbook ingest --source file --handle poteto --full --skip-links --input docs/evidence/poteto-m5.json
uv run playbook prompts validate
```

## 文档索引
- 开发规范、权限边界与工作流：[AGENTS.md](AGENTS.md)
- 总体技术方案与里程碑：[docs/plan.md](docs/plan.md)
- M5 公开来源与提示词归因：[docs/evidence/poteto-m5.md](docs/evidence/poteto-m5.md)

## 公开版本说明

本仓库包含项目源码、离线测试、提示词、评测题集、研究博客与评测报告。首次公开发布使用独立的 Git 历史。报告中的历史提交号对应实验时使用的开发版本。运行现场、原始回执归档和含本机路径的部分清单仅保留在本地，依赖这些文件的历史回放需要自行准备相应数据。
