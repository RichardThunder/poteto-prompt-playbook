# 受控协作 v1 验证

质量门禁：ruff check、ruff format --check、pyright 全通过；783 项离线测试通过；
uv build 成功。新增三项测试覆盖相同指令/权限及上下文子集、开发启动门禁、
完整计划分母、任务成功但流程漏调及重复/失败 worker 的独立判定。

pilot.json 和 development.json 在任何先导调用前冻结。仅 pilot 执行，development
的 10 个计划槽没有启动。运行工件保存在 pilot.run/，包含独立父子 trace、worker
上下文回执、进程退出及共享账本。该目录属于本轮新产物，旧 B 报告和数据未改。

原自然行为矩阵不能验证委派机制，本先导也不提供准确率/Token 收益证据；其作用
仅是检验机制覆盖和配置操纵。流程机器标志不能证明建议被实质使用，需审查父 trace。
