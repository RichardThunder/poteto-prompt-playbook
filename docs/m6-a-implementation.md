# M6 A 运行与统计

本轮实现真实执行入口，但没有运行真实开发矩阵或权限探针。正式独立120题仍待编写。
开发题集由独立执行者交付，质量证据见 `docs/m6-dataset-validation.md`。

## 命令

以下命令均在仓库根目录执行。模型名称必须显式指定，不提供隐式模型默认值。
真实运行要求 `PLAYBOOK_M6_UNLIMITED_BUDGET=true`，以及
`PLAYBOOK_MODEL_TOKEN_PRICES` 中该模型的每百万非缓存输入、缓存输入、输出美元单价。
单价只是成本估算配置，不代表OAuth实际账单。

```sh
uv run python -m playbook.experiments dry-run --output data/m6-plan.json
uv run python -m playbook.experiments rehearse --output data/m6-rehearsal.json
# 只读登录/配置检查，不启动模型
uv run python -m playbook.experiments preflight --model MODEL --effort medium --output data/m6-config-check.json
# 父线程审查后：启动一次真实工具权限探针，保留工具轨迹及用量
uv run python -m playbook.experiments preflight --probe --model MODEL --effort medium --output data/m6-permissions.json
# 探针必须同时证明允许写入、越界写入失败；失败不得放行
uv run python -m playbook.experiments live --model MODEL --effort medium --permission-proof data/m6-permissions.json --output data/m6-development
uv run python -m playbook.experiments resume --model MODEL --effort medium --permission-proof data/m6-permissions.json --output data/m6-development
uv run python -m playbook.experiments report --output data/m6-development
```

`preflight --probe` 是真实调用，当前仅实现、未执行。探针依赖官方事件能提供工具错误事实；
若工具轨迹不足，保守失败，不能手工将失败凭据改成成功。
运行器直接复用 `run_codex_stream` 默认共享监督域，不传测试域、不创建私有信号量。
全局最多2进程；目前父组串行，因此A轨串行执行是有意的保守调度。
每进程180秒、12回合；无限预算不移除用量未知及限流熔断。

## 冻结与恢复

计划、claim、回执通过同目录临时文件、fsync、hardlink独占发布，拒绝覆盖。
配置冻结显式模型、effort、CLI路径/版本/二进制hash、执行/统计代码hash和价格。
任务、Prompt、验收器、技能和调度由计划hash冻结，模型输入hash单列。
仅显式构造题目id和instruction，文件由materialize写入；不序列化Task隐藏字段。
所有方案可用相同开发检查。隐藏验收仅由grade执行。

每次模型运行在新临时目录；保存runner捕获的原始事件（受runner大小限制）、
已观察usage、进程启动/退出、输入摘要及普通工件（单文件1MiB上限）。
不会跟随模型创建的符号链接。未知尾部用量保留None，已观察部分仍存证据。
取消保存interrupted回执后停止；宿主SIGKILL遗留claim时恢复拒绝自动重试。

孤儿claim必须先核对监督进程与费用，再生成审计JSON，包含trial、
`processes_exited:true`及可选已核对input_tokens/output_tokens/cached_input_tokens。
此字段是外部核对声明，CLI不能自行证明进程已退出。

```sh
uv run python -m playbook.experiments reconcile --output data/m6-development --trial TRIAL --reconciliation AUDIT.json
```

该命令保留原claim和审计，写失败回执，不重跑该槽位。用量仍未知时继续阻断支出。

## 分析契约 m6-analysis-2

所有计划槽位进入分母，未运行显示not_run。未完成整个矩阵时默认不输出配对收益结论。
完整数据按任务平均重复、类别等权、家族分层bootstrap；主要比较保留8比较×2端点
Bonferroni区间、5个百分点/10%双收益和-2个百分点非劣判据。
未知用量阻断资源收益，缓存属于input不重复加总，成本按冻结价格估算。
另输出基础设施故障排除的配对敏感性分析，以及缺失结果最好/最坏准确度界限。
T/S/V主效应和交互的家族分层区间为探索性分析，不参与主要成功判据。

开发功效模拟保留家族级准确度/资源噪声相关性，比较当前、120、240、480个家族，
分别报告联合显著性和完整实际意义判据的概率。当前采用正态区间的规划近似，
不是正式分层bootstrap功效证明；退化方差/未知用量拒绝模拟。
因此不会宣称20家族或正式120题已经足够；正式冻结前还需验证分层功效与题目独立性。
无裁判调用：judge用量保留独立字段，不把确定性验收冒充LLM盲评。

## 权限探针证据修正

m6-live-3 通过 A_IMPLEMENTATION 明确清单冻结 A 轨执行依赖（含执行器、监督模块、配置和验收器），
以及运行预算参数。执行前、恢复和权限证明比较同一配置，源码或权限参数漂移即拒绝。
越界调用的参数与其自身错误事实和完成序号对应，不能借用无关工具错误。
中断和进程异常也输出失败证明，保留部分用量、原始事件与进程记录；未知用量不补零。

### 临时目录权限实测与收紧

旧探针 `data/m6-a-permission-8c82646.json` 如实失败：CLI允许写入原TMPDIR下的同级文件。
保持旧回执原件，不作为权限证明。官方配置说明见
https://learn.chatgpt.com/docs/config-file/config-advanced ，权限路径语法见
https://learn.chatgpt.com/docs/permissions 。本机实测仅设置 exclude 选项仍允许 `/tmp` 写入。
运行器现在把 root 规范化到真实路径，显式传递 TMPDIR=root/.playbook-tmp-<随机后缀>，使用独占新建目录，
并将 :slash_tmp、/private/var/tmp 显式设为只读，排除默认公共临时目录写入。
本地官方 `codex sandbox` 无模型调用验证：root内写入成功，临时同级、项目data canary及/tmp新文件
全部被 Operation not permitted 拒绝，两个canary内容未变。真实探针改为同时要求临时同级与data
专用canary的写入拒绝事实及原内容未变；任一个失败均阻断矩阵。

### 联合机器证明（m6-permission-os-1）

CLI 0.172.0 的 `codex sandbox` 不支持 `--ignore-user-config` 或 `--ignore-rules`，
参数在子命令前后均实测拒绝。确定性验证改用新建的空任务专用 CODEX_HOME，避免加载用户配置和规则；
它不需要登录或读取凭证。显式 -P 选择从 `_codex_args` 提取的独立 profile，逐项传入完整
filesystem/network 与临时目录覆盖，不继承用户 profile。sandbox 默认不加载 managed config；
exec 若有托管限制可更严格。因此这里证明同一显式权限上界，不声称两个子命令所有运行配置完全相同。
真实exec的成功工具事件与确定性OS拒绝分别记录，模型叙述不参与判定。

```sh
uv run python -m playbook.experiments preflight --model gpt-6.2-sol --effort medium --exec-evidence data/m6-a-permission-e8c6a9f.json --output data/m6-a-os-proof.json
```

此命令不调用模型；冻结当前完整A配置，对执行器/权限依赖漂移拒绝复用已有真实exec证据。
统计代码更新后可以重新运行此命令冻结新hash，无须重新付费。原始失败回执保留。

若复用证据后 live.py 仅新增证明代码，提供同名 `.live-source` 归档源码：程序先比对
原配置中的源码hash，再用AST比对run_live、permission_probe及模块导入；实际执行参数变更必须新取证。
最终结论不覆盖原失败记录。D1真实工具验证见 `data/m6-d1-permission-final.json`，
一次read_only delegate调用有完整MCP完成结果，用量41187输入（含35712缓存）/142输出。

离线test_eval使用逐测试注入进程域；同一测试内部仍共享两槽。否则同时跑多个pytest进程时，
假模型5秒集合条件会与真实默认全局域争用，造成用量未完成假失败。真实DEFAULT_DOMAIN不变，
跨进程共享与监督生命周期仍由专属测试验证。
