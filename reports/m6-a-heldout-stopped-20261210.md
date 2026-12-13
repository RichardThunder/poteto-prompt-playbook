# A 固定题集执行终态：partial/stopped

本轮按批准的 3240 槽启动，因第 680 槽超时且用量未知而停止。主命令 exit 0 只表示入口正常返回，不代表矩阵成功或完成。未清除 claim，未重跑，未启动 B；总体确认性 population_confirmation 仍为 blocked。

状态：667 success、12 task_failure、1 timeout、2560 not_run。全部 3240 槽的逐槽状态、失败回执、证据哈希和检查结果见 `data/m6-a-heldout-terminal-audit-20261210.json`；冻结入口生成的八项比较和缺失最好/最坏界限见 `data/m6-a-heldout-terminal-description-20261210.json`。所有比较资源比均为 null，不能据部分结果推荐方案。

停止槽：`formal_code_edit_partition-0-C`。模型 PID 4329 在约 180.01 秒后 exit -9；默认域 `4329.exit` 同为 -9。原始 trace 有 20 个事件，未截断；末事件为 item_9 command_execution completed、exit_code=0，之前为同调用 started（in_progress）。没有 turn.completed 或任何可核实的 usage 事件，observed_usage 为空。执行模型中的零值用量是未收到回执时的默认字段，不能视为实际零消耗；原始 trial 回执 input/output/cache 均为 null，保持原样。

679 条已知用量回执小计：input 57,305,179（包含 cached input 51,798,016）、output 482,236，合计 57,787,415 Token。缓存是 input 的子集，没有再次相加。该小计不包含超时槽的未知消耗，不能当作本轮总量或节省结论。A 无子模型调用，无 LLM Judge 调用；语义验收为确定性检查。D1 独立诊断用量单列在其报告中，不并入 A。

680 个 claim 均有对应回执，没有孤儿 claim。已落盘 680 条 execution 均有启动与退出事件；679 条已知用量与回执完全一致；原始事件和工具 trace 未截断。全部冻结源码哈希无漂移。监督程序已回收，系统进程快照未发现 A 启动命令或 process_supervisor 存活；默认域 parent/worker/group 三把锁均可非阻塞获取，active-group 不存在。active-worker 留有旧标记 91238，它不是活跃锁或当前进程证据，未删除。

原始现场仍在 `reports/m6-heldout-protocol/A.run/`，没有改写。另保存完整压缩档 `data/m6-a-heldout-stopped-20261210.tar.gz`，SHA256 `5d0f6ec27f5eb7757ef54ae8730d3d3f8e26991d86ffa83a48c6c0a0e5bdf7fa`；档内文件可逐个对照审计 JSON 的 file_sha256。审计 JSON SHA256 `4e520fe3e219b671052c636dd5337c533366867013e715ba86b7e114a84ba67a`。

启动配置：gpt-6.2-sol、medium；显式无限 Token/USD 预算；历史价格 2/0.1/10 只作估算；默认全局并发域上限 2，冻结 A 入口逐槽串行；每进程 180 秒、12 回合；官方隔离 runner。A-review、manifest、configuration、plan 和原始运行证据保持不变。

检查：审计脚本 Ruff 与格式检查通过，独立诊断已提交 ec881a11。按本任务要求复用既有 804 项共同门禁及父 4 项测试，不重复全库测试。没有修改冻结运行代码；未知用量尚未对账，后续真实运行保持停止。
