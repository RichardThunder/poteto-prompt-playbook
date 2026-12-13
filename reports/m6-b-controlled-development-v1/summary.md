# 受控协作 v1：两题开发结果

十个预定槽位全部执行，最终隐藏验收通过 10/10，流程检查通过 10/10。
没有漏调、失败、重跑、未运行或未知用量。D0 两次自行完成，D1 两次调用一次
确定性读取，D2–D4 六次各调用一次真实只读 worker。全部计划槽保留在分母中。

父模型累计 914,649 Token，子模型累计 79,561 Token，合计 994,210。
input 包含缓存输入，不再额外加缓存；价格只沿用历史估算，不代表实际账单。

| 任务 | 组 | 最终验收 | 流程遵从 | 父子 Token |
|---|---|---|---|---:|
| b-reconcile | D2 | success | True | 116,488 |
| b-reconcile | D4 | success | True | 114,895 |
| b-reconcile | D3 | success | True | 115,572 |
| b-reconcile | D0 | success | True | 73,907 |
| b-reconcile | D1 | success | True | 99,655 |
| b-dedup | D1 | success | True | 85,447 |
| b-dedup | D2 | success | True | 115,628 |
| b-dedup | D0 | success | True | 73,208 |
| b-dedup | D4 | success | True | 100,012 |
| b-dedup | D3 | success | True | 99,398 |

六个 worker 均有独立 usage、输入哈希、上下文、trace 和启动/退出回执。
D2/D3 worker medium，D4 low；两题各自的 D3/D4 输入哈希一致，D2 输入不同。
实际 D3 路径是 D2 的严格子集；权限和 worker 指令一致。父模型固定 medium。
全部父、子进程正常退出。119 个运行与计划工件 SHA256 均核对匹配，逐槽父子
用量之和与最终回执一致。audit.json 保存明细，summary.json 保存完整计划分母。
父 trace 可检查 worker 返回、随后读取来源、写入并校验结果的顺序；该证据证明
执行流程和交付一致，不能证明父模型认知上依赖了建议。

本次由 203c182 的版本化接受门禁放行，新冻结计划和 acceptance 位于本目录；
接受记录链接原 f6f7126 的 development.json、pilot.json 和先导工件，不修改它们。
源码更新后重新冻结，沿用原定两题、五组顺序、提示词和模型/限制配置。
官方运行器、并发2、180秒、12回合、深度1及每父最多2子保持不变。
真实运行使用显式无限 Token/USD 模式。未知使用量将停止后续支出。

这是复用开发题的机制开发，且与先导重叠；不做收益显著性检验，不作为自然委派
收益证据，不代表正式80题已完成。两题准确率均满分，无法证明准确率改善。
后续正式研究接口和待解决问题见 docs/m6-b-controlled-acceptance.md。

验证：Ruff、格式、Pyright、783 项全库离线测试、uv build 通过；新增门禁测试
另行通过（该文件共4项），覆盖证据漂移拒绝和原配置改变拒绝。没有推送。
