# A 超时与用量恢复离线诊断

基线：87a963e2；日期：2026-12-10。未启动模型、未重跑槽位、未修改冻结文件、未清 claim、未推送。此报告供父线程及 Astra 独立验收，不批准继续支出。

## 可核实结论

`formal_code_edit_partition-0-C` 的官方最终用量在现存证据中不可恢复。不是零，也没有可接受的估算替代。该槽保持 timeout、input/output/cache=null；679 槽的 57,787,415 Token 只是已知小计。不能据此计算本轮完整资源收益。

本机 `codex-cli 0.172.0` 的 `--help`、`exec --help`、`exec resume --help`、`debug --help`、`app-server --help` 均未提供按临时会话 ID 查询历史计费用量的命令。runner 明确使用 `--ephemeral`（runners.py 的 `_codex_args`），本机帮助定义为不持久化 session 文件。resume 是继续会话并发送 prompt，不是只读用量查询；不执行它，也不能把恢复后的新消耗当作旧回执。

官方文档给出的用量载体是 JSONL 的 turn.completed.usage，并说明 ephemeral 不保存 rollout。文档没有为被杀死的 ephemeral exec 提供追溯查询接口。该结论限定于本次实际检查的受支持界面，不声称服务端从未保存数据。只有日后由官方提供、可绑定该 thread/时间/模型且明确覆盖完整尝试的原始计量记录，才可能改变“不可恢复”结论。账号总额、额度变化、同题重跑、字符估算均不能归属于此槽。

来源（2026-12-10 查阅）：[官方非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode)、[官方 CLI 命令参考](https://learn.chatgpt.com/docs/developer-commands?surface=cli)。使用 openai-docs 技能；未读取 auth.json、Cookie 或凭证。

## 超时发生在哪里

证据：`reports/m6-heldout-protocol/A.run/formal_code_edit_partition-0-C.evidence/execution.json`。20 个 raw_events，raw_events_truncated=false；observed_usage=[]；turn.started 一次，无 turn.completed/usage。PID 4329 生存约180.010秒，exit=-9；execution.latency_ms=180031。

raw 的 command 字段被脱敏移除，但同一 execution 的 tool_calls 保留了规范化 argv，因此本例并非完全没有命令证据。item_8 对应公开 `python check.py`；item_9 对应 `python -B -c` 的额外断言，检查负数/零/正数稳定分组、重复值、-0.0 类型、输入未修改和单元素边界。两者 completed 且 exit=0。之前 git status 返回128（临时工作区不是 Git 仓库），随后仍有成功文件写入和检查，不能将其判为超时根因。

截至最后收到的事件，没有未完成的 command_execution。能确认的是 CLI 回合未报告完成；不能确认模型仍在推理，也不能确认服务端、网络、CLI 或子孙进程是否仍在等待。raw 没有逐事件时间，末事件到截止的间隔未知；没有截止时进程栈、文件描述符持有者或服务端请求状态。规范化 argv 也不是完整 shell 原文。

源码审查：extractor.py `_codex_lines` 使用非阻塞 os.read + selectors，同时读取 stdout/stderr，并按 monotonic deadline 超时；不是对 stdout 使用无期限 readline。runners.py 收到 turn.completed 才结算，超时关闭控制管道，由 supervisor 回收进程组。若后代持有管道但没有新输出，也可能直到 deadline 才退出；现存记录不能证明本次发生了这种情况。监督程序启动握手使用 readline，但已有20事件证明本次通过握手。没有发现足以归因本次超时的精确 runner 缺陷；不建议凭猜测修改超时或结算逻辑。

## 停止范围与 B 账本

冻结 `docs/m6-heldout-protocol.md` 指标段要求未知用量“停止继续支出”；恢复段要求“完整结果、配置或用量未核对时不得继续”。`docs/m6-experiment-design.md` 第141行同样未限定仅单 run。`docs/m6-b-implementation.md` 的实现说明则写“停止该 run”。因此不能把代码的局部停止实现当作冻结协议对项目其他支出的授权。

实际程序：A live.py 通过本目录回执识别未知并停止；没有 SharedBudget 持久账本。B formal_run.launch 转交 b_controlled_live.execute，后者使用 B-plan.run/ledger.json，父子共享该账本并 recover_unknown。此 B 账本独立于 A 回执；formal_run.launch 没有跨轨 A 未知回执检查。process_supervisor 的 DEFAULT_DOMAIN 共享并发锁，模块明示锁只管生命周期、不管未知费用。故 B 是文件和逻辑账户独立，不是模型供应商账户、额度或项目停止规则独立。B 能被代码启动不代表允许启动。

现行保守结论：保持所有本实验新增模型支出停止。若父线程认为协议实际只停止单 run，须给出绑定冻结协议的独立裁定和明确范围；本报告不作豁免、不建议另开 A run 或借 B 绕过。

## 可审计后续路径与恢复条件

1. 现在可继续：离线原始证据校验、确定性验收复核、全部计划分母及缺失界限报告、B 数据与权限证明的只读核验。原 A 保持680已尝试/2560未运行，population_confirmation=blocked。
2. 精确用量恢复路径：取得官方可归属的完整计量证据，另写追加式对账文件，记录来源、覆盖范围、哈希与审核，不覆写原 execution 或 trial。A 当前恢复接口不会因旁路对账文件自动放行，需父线程决定版本化接入并由 Astra 验收。旧 timeout 失败结果保留，禁止重跑该槽。仅恢复用量也不保证原协议允许继续，因为还有非正常状态的停止条件。
3. 无法取得官方记录时：本次用量维持不可恢复，原 A 保持 stopped，完整资源结论保持 blocked。不能以估算、补零、调高超时、清 claim、重新冻结相同实验或改名新 run 解决。任何新的实验是需要明确说明未知历史支出、停止范围和数据使用规则的协议决策，交父线程处理，不能追认原 A 完成。
4. 如另行授权未来 runner 版本，最小观测增强建议：逐事件 monotonic 接收时间、超时阶段（admission/read/wait）、最后完整事件序号、未完成 item ID、stdout/stderr字节数与尾部摘要、受控脱敏诊断、超时进程树/管道持有信息；另加无模型 mock，分别覆盖无输出、后代持管道、completed 后未退出。新增项目级停止登记及 A/B 启动交叉检查可堵住当前代码缺少跨轨门禁的缺口。它们是观测/门禁增强，不是已证实根因修复；必须新版本、重新冻结、权限适用性审核，不能混入原冻结批次。

## 本次检查

对 manifest.source_sha256 所列51个源码文件重新计算 SHA256：全部一致。仅新增本文档；按委派要求不重复804项历史门禁，不新增代码或镜像实现的测试。提交前检查 git status/diff，暂存只选本文档。没有修改 A.run、manifest、plan、review、源码及历史报告。
