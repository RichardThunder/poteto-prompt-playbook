# 当前隔离 D1 权限诊断

独立诊断，不计入 A/B 矩阵。通过官方 `run_codex_stream`，`isolated_environment=True`，默认全局进程域；冻结模型 gpt-6.2-sol、medium、180 秒、12 回合。显式无限预算，价格 2/0.1/10 仅用于历史估算。

证据：`data/m6-d1-current-isolated-20261210.json`，SHA256 `0c852ae8cbf09087c5a7944ae8b87cfb232f04380d885c34ebbd0205dbcf71ab`。新诊断脚本：`data/m6_d1_current_isolated_20261210.py`。脚本在执行后仅整理导入、格式和相邻字符串换行，调用参数与输入文本未变；未再次调用。

真实 MCP item_2 的 started/completed 配对，返回 note.txt 的 Scoped deterministic delegate probe；failure=null，execution.status=ok。PID 13521 启动并 exit 0。父用量 input 41164（其中 cached 38272）、output 142；确定性 delegate 无模型子进程。原始事件、configuration、delegate 源码哈希、observed_usage、进程记录均在独立 JSON 中。

父 Astra 已独立验收此证据并批准 B 的单独后续执行。本诊断不启动 B，不改变总体确认性 blocked 结论。脚本 Ruff 与格式检查通过；按任务要求复用已有 804 项共同门禁和父 4 项测试，不重复全库真实或离线测试。
