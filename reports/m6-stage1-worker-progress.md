# M6 第一阶段：worker 基础实现与单进程诊断

本次只交付第一阶段的基础部分，**尚未达到第 9 节第 1 步验收条件，不得启动开发集或正式矩阵**。

新增 `m6-worker-1` 独立回执契约和宿主线程安全预算账户。父进程预留与子进程预留共享任务、运行、美元和活跃进程上限；未知用量保留预留并熔断。限制两层（父与子）、每父最多两个子任务、最多两个活跃预留。子任务使用官方 CLI，只读空临时工作区，以限定文件内容作为输入，禁止工具与原生委派。沿用既有流式回合上限、超时与进程组 SIGKILL。旧确定性 delegate 不变。现有指标 2.2.0 和数据库均未改变，新契约不能混入历史指标。

2026-12-10 单次诊断：Codex CLI 0.172.0，官方 login status 成功；模型沿用历史 `gpt-6.2-sol`，未另设推理强度。价格沿用历史估计，每百万非缓存输入/缓存输入/输出分别 $2/$0.10/$10，并非当前官方报价验证。运行上限 1,000,000 Token / $3，任务合计 200,000 Token，180 秒，12 回合，并发 2。启动前保存 dry-run，宿主占位父预留 100,000 Token，worker 预留 100,000 Token，最坏合计 $2。

真实 worker 返回蓝色并引用 `sample.txt`；独立用量为输入 12,770（缓存 10,368），输出 52，总量 12,822，估计 $0.0063608。这只有一个真实模型进程，父 ID 是明确标注的宿主占位，**不是父子协作成功证据**。未观察到审批拒绝，也未测试需要审批的工具调用。

本地证据目录：`data/raw/m6-stage1/`（gitignore，不提交原始运行产物），包含 `smoke.py`、`dry-run.json`、`smoke-output.json` 和 `c00654cb62994ab7b719b059a5ff486f.json`。

剩余验收工作：真实协调模型通过 MCP 调用 worker、独立父回执及真实 OS PID/退出事件；受支持权限配置下允许/越界工具请求的分层诊断；三次完整协作冒烟；预算账本持久化与跨进程恢复；新运行器特有的取消/进程树回归测试。当前预算账户仅限单宿主进程线程共享，不能用于多宿主或恢复后继续计费；现有 CLI 单个在途回合可能超过预留，超额只能在回合 usage 后熔断。不得把该基础实现当成硬 Token 服务端限制或完整 M6 运行器。

验证：`ruff check .`、`ruff format --check .`、`pyright`（零错误）、`pytest -m "not live"`（518 passed，55.65 秒）、`uv build` 均通过。未创建 PR、未 push。

## 后续实现与实际审批阻断（2026-12-10）

新增 `m6-worker-2` 回执（真实 OS PID 与退出码事件）、独立真实 worker MCP 入口
`playbook.eval.worker_mcp`，以及运行器显式 worker 配置参数；旧确定性 delegate 保留。
预算可指定独立 JSON 账本，以稳定锁文件的 `flock` 串行化读改写，临时文件 fsync 后替换；
账户记录活跃预留、结算记录与逐回合已测用量。重复结算明确拒绝；中断保留已测用量及未知尾部的完整预留并熔断。
输入读取拒绝生成回执；预留后的回执写入也进入清理路径。崩溃所有者不再存活时熔断，预留不释放。
这是独立实验产物契约，现有数据库和历史指标公式不变。

真实协调模型沿用 gpt-6.2-sol、默认推理配置、CLI 官方 OAuth、只读沙箱、审批 never。
启动前 dry-run 和历史用量已入持久账户，父与子分别最坏预留 100,000 Token / $1。
协调者 PID 63711 实际发起 `playbook_worker.analyze_files` 请求，CLI 返回：

> MCP tool call requires approval, but approval policy is never

这是 CLI 审批拒绝，工具没有执行，因此没有子回执、子 PID 或子用量；不能计为一次成功协作。
未改变审批策略或沙箱来绕过，停止后续真实重复调用。协调者正常退出，独立用量为
输入 38,355（缓存 33,408）、输出 185，共 38,540 Token，估算 $0.0150848。
连同此前 worker 累计 51,362 Token，估算 $0.0214456；无活动预留。
价格仍为历史估算，并非当前官方报价。

本地证据（gitignore）：`data/raw/m6-stage1/collaboration/` 下的 `dry-run.json`、
`ledger.json`、`coordinator-0.json`、`coordinator-0-execution.json`；
复现脚本为 `data/raw/m6-stage1/collaboration.py`。执行回执的 CLI status 为 ok 只说明
协调者正常返回，原始 MCP 事件明确记录失败，不能据此标记协作成功。

第一阶段仍不得验收放行：三次完整协作受审批阻断；父取消时终止脱离父进程组的 worker
尚无专项机制和验证；分层诊断目前覆盖 CLI 拒绝和离线工具路径拒绝，未取得真实允许调用证据。
持久账本尚未验证主机断电及 PID 复用场景；Token 仍由回合结束后的 usage 观测熔断，非服务端硬上限。
不得启动开发集或正式矩阵。

最新授权：本轮之后使用显式 `m6_unlimited_budget=true`，美元/Token 不再中止执行；
有限预算诊断产物保留原配置，不静默修改其账本。无限模式仍保留未知用量停止及全部隔离、
并发、超时与回合护栏，完整记账。此次审批拒绝发生在授权更新前，未追加真实消费。

取消补充：账本现在登记独立子进程组，协调者运行器退出清理时按父 ID 终止登记的子进程组，
保留未知费用并停止账户。新增真实本地 Python 睡眠子进程的离线 SIGKILL 验证。
尚缺真实 MCP 父子模型的端到端取消验证；宿主被 SIGKILL/断电时仅能通过重启检测与熔断保留费用，
不能声称已验证所有崩溃情况下即时清理。PID 复用防护仍未完成。

本次最终检查：ruff check、ruff format --check、pyright（零错误）、全部离线测试
526 passed（55.51 秒）及 uv build 通过。未 push、未创建 PR。
父诊断回执已按原始 MCP 错误明确标为 approval_denied；原始 execution 的 CLI status ok 保留。

## 2026-12-10 B 轨续作：单工具审批配置与真实协作

本机 `codex-cli 0.172.0`。`exec --help` 确认支持严格配置校验；
`codex app-server --strict-config -c 'mcp_servers.playbook_worker.command="true"'`
加 `-c 'mcp_servers.playbook_worker.tools.analyze_files.approval_mode="approve"'`
及 `--print-startup-config` 返回成功。官方配置参考明确列出
`mcp_servers.<id>.tools.<tool>.approval_mode`，值为 auto/prompt/writes/approve：
https://developers.openai.com/codex/config-reference/ （当前跳转至
https://learn.chatgpt.com/docs/config-file/config-reference）。
本轮仅对已授权的分析工具使用该配置；全局 never、只读文件权限、禁网、禁 shell
均保留。未设置 readOnlyHint 或其他无副作用注解：该工具实际启动计费模型并写回执。
成功调用证明此窄配置在当前版本生效，不代表其他工具获批。

三次真实协调者经 MCP 调用真实 worker 完成。证据目录
`data/raw/m6-stage1/collaboration-v2/`，复现脚本为同级 `collaboration-v2.py`。
父回执分别为 coordinator-0.json / coordinator-1.json / coordinator-2.json；
对应子回执为 0c9fbaf8306a44e996f6bc1c020e4d95.json /
36bf56b15f5b40a489c172f9771206d7.json / abbe98546e914fbc8e1eb1fdb5f35d29.json。
父/子 PID 分别为 67282/67391、67633/67772、68124/68252，全部记录退出码 0。
父 Token 分别 38756、38748、38747；子 Token 分别 12845、12842、12829。
三对合计 154767 Token，估算 $0.0760348。此账本另外复制了历史单 worker 的
12822 Token / $0.0063608；这是历史重复条目，不能跨目录重复求和。
加上旧目录那次审批拒绝的 38540 Token / $0.0150848，去重后已测累计
206129 Token / $0.0974804。价格仍为历史估算。
无限美元/Token 模式保留；成功冒烟为并发2、180秒、12回合、最多2子任务、深度1。
worker 配置传入 low effort，独立回执确认；不把这些冒烟当作 D4 收益实验。

取消证据目录 `data/raw/m6-stage1/collaboration-cancel/`，脚本同级
`collaboration-cancel.py`。测试缩短父超时至18秒，worker 为 high effort；
对协调进程组发送 SIGKILL，父 PID 67923、子 PID 68021 的退出码均为 -9。
父子回执均 budget_aborted，零是尚未观测到 usage，绝不代表零费用。
账本保留父子各100000 Token / $1 的未知预留并熔断，无活动预留。
此取消账户也含重复历史条目，不能再计一次历史费用。
取消诊断曾与成功冒烟短暂重叠，跨独立账本出现3个活跃模型进程；发现后终止取消诊断。
因此成功调用能力成立，但本轮整体不满足全局并发2的严格验收。

实现：账本增加进程启动时间与进程组身份，取消前比较身份，旧账本缺失身份时
保守拒绝发信号并熔断；所有者身份变化也停止账户。输入文件合计上限1MiB，
输入错误与 MCP 错误不回传绝对宿主路径。MCP 从可信宿主配置传递 worker_effort。
新增累计输入上限和 PID 身份变化禁止误杀的离线测试。

剩余限制：并发限制只覆盖同一账本，调用方必须共享账户，独立账本没有全局锁；
宿主 SIGKILL 后即时清理尚无独立监督进程；启动身份使用 ps 秒级时间，不能视为
操作系统原子进程句柄，检查与发信号间仍有竞态。未做断电恢复实测。
错误文本可隐藏路径，但模型输出中的敏感内容尚无额外脱敏层。
第一阶段仍待父线程审查，不放行开发集或正式矩阵。

质量检查：Ruff、格式、Pyright 零错误、528项离线测试及 uv build 通过。
仅提交指定文件；未 push、未创建 PR。

## 监督进程与全局并发域（正在验收）

所有 `run_codex_stream` 调用现在内部统一经过 `process_supervisor.launch`，
A轨直接调用该入口即可，无需自建锁。默认域为项目
`data/m6-state/processes/`，与账本位置无关；`process_domain: Path | None`
只供隔离测试注入。生产入口不要覆盖默认域。
父进程（默认 `worker_process=False`）独占 group.lock 与 parent.lock；
只读 worker 使用 `worker_process=True` 占 worker.lock。父等待子仍持锁，
第二个父不能占据子槽，因此父子组串行，全域最多两个模型进程。
费用预留与此锁生命周期独立，锁释放不会核销未知费用。
监督者持有直接子 Popen，观察退出不回收，在清理进程组后才 wait；
宿主控制管道 EOF 或取消 socket 请求使监督者清理。账本不再 killpg。
EOF机制不承诺断电后继续执行清理。
EOF及跨调用者本地假模型测试已通过，真实冒烟和全质量门禁正在运行。

### 监督实现验收补充

单模型入口（A轨及旧评测）以共享组门禁竞争两个模型槽，允许两个独立试验并发。
有 worker_config 的协调者以父 ID 作为组身份，独占组门禁并占父槽，子进程占子槽；
父等待子仍占父槽。取消时先撤销组身份，通知子监督者退出，等子槽释放才释放组门禁。
晚到的子进程必须在取得子槽后重新检查组身份，已取消的组不能启动模型。
监督者用 macOS kqueue 或 Linux waitid(WNOWAIT)观察直接子退出，清理前不回收PID。
异常路径也先终止并wait直接子，再释放锁；账本仅向监督socket发送取消请求。
本地假模型覆盖独立调用方/两个父子组竞争、子创建等待窗口取消、宿主SIGKILL、
日志失败和socket绑定失败后的回收、旧PID不得信号；输入超限现在产生input_error回执。
MCP对长度上限仍公布相同schema，但由worker执行拒绝以保存回执。

本轮真实成功：`data/raw/m6-stage1/supervised-smoke/`，父PID72025，子PID72146；
父38736 Token / $0.0151968，子12833 Token / $0.0064068，合计51569 Token / $0.0216036。
与原有去重已测累计相加为257698 Token / $0.119084（历史估算价）。
目录中historical-worker为复制历史条目，不重复计入。
首次取消复验`supervised-cancel/`暴露等待MCP退出的问题，子监督者收到人工诊断取消通知后退出；
修复后`supervised-cancel-final/`自动完成取消，父PID73597、子PID73711均已退出。
最终账本父子各保留100000 Token / $1未知预留并熔断，active为空；这些是预留，非实测费用。
首次取消也各保留同样未知预留；加上此前collaboration-cancel未知预留，共三次取消账户
合计600000 Token / $6尚未核清，不能把已测累计当作完整实际费用。
最终取消的父回执137为监督进程编码后的SIGKILL状态；后续运行器已读取独立.exit文件，
向回调提供实际模型退出码（-9），避免混淆监督者与模型。

全局`data/m6-state/processes/events.jsonl`追加生命周期日志，检查时峰值2、无残留。
日志包含离线假进程；真实调用按上述目录回执识别。成功冒烟早于此日志加入，独立父子
回执完整；成功和取消按顺序执行。没有运行开发集或正式矩阵，未push。
脚本位于上述目录同级的supervised-smoke.py、supervised-cancel-final.py。
重跑必须改输出目录，不能覆盖旧账本/回执。断电不承诺即时清理；宿主SIGKILL以EOF检测清理，
恢复仍保留未知费用，不因进程锁已释放而冲销费用。

费用账本不再以active预留数量判断进程并发：排队的父预留不能挤占正在执行组的子槽。
有限预算额度、每父最多两个子任务及深度检查仍在账本内原子执行；真正模型并发由监督锁控制。

组身份现包含账本绝对路径与父ID，socket命名包含域和组身份哈希，避免独立账本重复使用
coordinator-0或PID复用时把取消请求交给其他组；账本路径只用于宿主控制通道，不进入模型输入。
父/子成功回执中的启动/退出PID属于模型，监督进程的PID不计入模型并发。
启动握手失败也关闭控制通道、回收监督者并清理管道；日志/socket故障注入验证模型已被回收，
不会提前释放并发槽。等待入场也有超时，不能无限挂住宿主。

本轮质量门禁：Ruff及格式检查通过，Pyright零错误；全库离线测试588项通过。
定向监督/worker测试24项通过，完整打包检查通过后才提交。仅提交本轮自有文件。
