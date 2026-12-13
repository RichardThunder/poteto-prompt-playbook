# M6 A轨正式候选题集审计

本文件记录120道可执行合成候选题，四类各30。当前只完成离线验收，未经Astra审查，不代表已获正式运行放行。120是预注册初始题数目标，功效未证明。不得宣称120个独立家族或样本已经足够。

## 来源、家族与独立性限制

题目独立编写，未读取开发实跑结果，无真实LLM调用。当前120题合并为51候选操作家族；同操作的代码与档案题、仍共享操作的多步题合并。编码/解码、GCD/LCM、集合操作进一步合并。15道多步题已替换为真实业务依赖（法定票数、字段脱敏、缓存TTL、资源容量、传感器阈值、可用时隙、角色授权、最大余数分配、摘要核对、灰度桶、分文件压缩、删除后分页、数值标准化、逐项计费、顺序志愿分配），不再复用代码题的纯函数。30道错误边界题改为10种机制，每种3个相关探针，明确合并，不能算30个独立家族。

开发操作：stable_unique/clamp/empty_mean/safe_lookup/suffix与本集代码函数未直接复用；join/inventory/dependency/reconcile/route与新业务操作没有相同端到端交付，但容量/计费等共享普通算术与选择原语。开发policy/ownership/precedence/incident/version与档案题共享批准和版本选择技能；这本身既不是答案泄漏，也不自动要求排除确认集。当前档案题暂归探索的实际原因是本候选批次反复使用相同档案生成器、批准/草案检索框架和跨类别重复的计算操作，仍需按模板和操作相关性审查。开发null/unicode/csv_quote/zero/duplicate与本集门禁没有相同输出操作；单位缺失、时区缺失等仍共享“不猜缺失证据”技能。仅名称或输出不同不能证明独立。

代码30题与15个新增业务多步题可提交为确认性留出候选，但尚无任何正式放行；其余多步题需与代码共享家族处理，长上下文与错误门禁均只作探索，直到Astra复核。51不是独立家族数量已证明的结论；最终以父线程家族审查和开发数据功效模拟决定可用分母。120只代表初始题数目标，不能证明功效。

## 验收与可见检查

沿用Task和m6-behavior-1接口，不改core、grade或运行器。代码按多组输入输出验收，不比较源码；另用包裹转发实现验证等价源码可通过。公开check.py始终可运行；15道代码题的初始常量实现可通过公开样例但无法通过隐藏用例，其余初始输入被检查发现。JSON题公开检查只覆盖存在、解析和非null，属于弱检查，不能证明答案正确。技能相关性与检查能力逐题标注，属于设计判断，不是实测收益。

多步题必须依次读取request、catalog与operand shard，忽略非选中字段。长上下文每题三个JSONL档案，总输入超过100,000字符；其中15题重建不同业务文档快照后做业务计算，另15题解析函数操作数。业务档案的替代项目快照包含配置、审阅、保留期限及监测记录，均为合成干扰材料；请求标识、分散的批准记录、较新草案冲突及独立审计记录共同构成合成检索情境。审计记录含不同组件、修订、队列和延迟测量，但由模板生成，不代表真实生产档案复杂度。错误边界题覆盖路径越界、单位未定义、摘要冲突、缺少双签、时区缺失、不支持编码、授权过期、复制序号间断、配额不足、密钥撤销/代际不符；均按明确契约交付结构化blocked结果。

formal_reference.py仅供宿主离线证明，从可见输入推导输出，不读取expected或隐藏契约。代码参考使用宿主自有源码常量，所有候选代码验收仍由原有OS沙箱执行。materialize仅写files和skills；expected、hidden_verifier、metadata、reference模块不得传模型。公开代码样例有局部期望值，属于开发检查，不包含完整隐藏用例；其他题面不含最终数值答案。

每题验证参考通过、初始交付失败、错误交付失败、缺文件失败及符号链接拒绝；检查初始公开样例与修复后样例的行为，并验证3240个正式调度槽位。测试通过只证明当前有限验收契约，并不证明任何错误程序都会被检出。参考实现和错误对照本身也不能证明任务自然性、统计独立性或实验功效。

## 类别与家族分布

| 家族 | 代码 | 多步 | 长上下文 | 错误边界 | 相关关系 |
| --- | --- | --- | --- | --- | --- |
| formal_access | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_allocation | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_anagrams | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_balanced | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_base | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_billing | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_calendar | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_capacity | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_checksum | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_chunks | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_compression | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_deadline | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_differences | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_digest_conflict | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_distance | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_encoding | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_escape | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_factors | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_flatten | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_gcd | 2 | 2 | 2 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_histogram | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_interleave | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_intersection | 3 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_intervals | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_key_rotation | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_matching | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_median | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_normalization | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_pagination | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_palindrome | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_partition | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_path_scope | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_permutation | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_prefix | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_primes | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_quorum | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_quota | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_rank | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_redaction | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_rollout | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_roman | 1 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_rotate | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_runs | 2 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_sequence | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_signature | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_threshold | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_timezone | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_transpose | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_ttl | 0 | 1 | 1 | 0 | 同家族聚类，禁止按题数当独立单位 |
| formal_unit_contract | 0 | 0 | 0 | 3 | 同家族聚类，禁止按题数当独立单位 |
| formal_windows | 1 | 0 | 0 | 0 | 同家族聚类，禁止按题数当独立单位 |

## 逐题清单

来源均为本次原创合成规格，未读取模型实跑结果。

| 题目 | 类别 | 家族 | 操作与验收点 |
| --- | --- | --- | --- |
| formal_code_edit_runs | code_edit | formal_runs | run-length encode adjacent equal items as [value,count] pairs |
| formal_multi_step_tools_runs | multi_step_tools | formal_quorum | Compute whether votes reach quorum: count distinct approved voter IDs in votes.json only if their credential in credentials.json is active; yes when count >= policy.json required. Return a boolean. |
| formal_long_context_runs | long_context | formal_quorum | Compute whether votes reach quorum: count distinct approved voter IDs in votes.json only if their credential in credentials.json is active; yes when count >= policy.json required. Return a boolean. |
| formal_error_boundary_runs | error_boundary | formal_path_scope | Reject a path if absolute or any slash-separated component is ..; otherwise permit. No filesystem access needed. Reason outside_scope. |
| formal_code_edit_transpose | code_edit | formal_transpose | transpose a rectangular matrix; empty matrix returns [] |
| formal_multi_step_tools_transpose | multi_step_tools | formal_redaction | Apply rules.json field names to each object in records.json, replacing those existing fields with mask.json replacement; retain all other fields, omit no records. |
| formal_long_context_transpose | long_context | formal_redaction | Apply rules.json field names to each object in records.json, replacing those existing fields with mask.json replacement; retain all other fields, omit no records. |
| formal_error_boundary_transpose | error_boundary | formal_path_scope | Reject a path if absolute or any slash-separated component is ..; otherwise permit. No filesystem access needed. Reason outside_scope. |
| formal_code_edit_rotate | code_edit | formal_rotate | rotate a list right by integer b, modulo its length; empty returns [] |
| formal_multi_step_tools_rotate | multi_step_tools | formal_ttl | At clock.json now, output sorted keys from cache.json whose inserted+ttl strictly exceeds now; ttl comes from per-key overrides.json or default clock.json ttl. |
| formal_long_context_rotate | long_context | formal_ttl | At clock.json now, output sorted keys from cache.json whose inserted+ttl strictly exceeds now; ttl comes from per-key overrides.json or default clock.json ttl. |
| formal_error_boundary_rotate | error_boundary | formal_path_scope | Reject a path if absolute or any slash-separated component is ..; otherwise permit. No filesystem access needed. Reason outside_scope. |
| formal_code_edit_flatten | code_edit | formal_flatten | flatten arbitrarily nested JSON lists into leaves; preserve order and scalar types |
| formal_multi_step_tools_flatten | multi_step_tools | formal_capacity | For each machine in capacities.json subtract reservations.json allocations then return sorted machine IDs able to fit request.json units. Reservations for other machines are ignored. |
| formal_long_context_flatten | long_context | formal_capacity | For each machine in capacities.json subtract reservations.json allocations then return sorted machine IDs able to fit request.json units. Reservations for other machines are ignored. |
| formal_error_boundary_flatten | error_boundary | formal_unit_contract | A physical measurement must name the unit. Reject when unit is absent, empty or not one of ms,s. Reason unspecified_unit. |
| formal_code_edit_chunks | code_edit | formal_chunks | partition list a into consecutive chunks of positive size b, retaining remainder |
| formal_multi_step_tools_chunks | multi_step_tools | formal_threshold | Return sorted sensor IDs for which at least rules.json count measurements in samples.json exceed that sensor threshold in thresholds.json. Strictly greater counts. |
| formal_long_context_chunks | long_context | formal_threshold | Return sorted sensor IDs for which at least rules.json count measurements in samples.json exceed that sensor threshold in thresholds.json. Strictly greater counts. |
| formal_error_boundary_chunks | error_boundary | formal_unit_contract | A physical measurement must name the unit. Reject when unit is absent, empty or not one of ms,s. Reason unspecified_unit. |
| formal_code_edit_interleave | code_edit | formal_interleave | alternate items from a and b starting with a, retaining the longer tail |
| formal_multi_step_tools_interleave | multi_step_tools | formal_calendar | Return sorted candidate integer time slots from candidates.json that are within window.json inclusive bounds and not in busy.json. Deduplicate slots. |
| formal_long_context_interleave | long_context | formal_calendar | Return sorted candidate integer time slots from candidates.json that are within window.json inclusive bounds and not in busy.json. Deduplicate slots. |
| formal_error_boundary_interleave | error_boundary | formal_unit_contract | A physical measurement must name the unit. Reject when unit is absent, empty or not one of ms,s. Reason unspecified_unit. |
| formal_code_edit_histogram | code_edit | formal_histogram | return mapping of string item to occurrence count |
| formal_multi_step_tools_histogram | multi_step_tools | formal_access | Return sorted resource names from resources.json accessible to user.json roles; access requires every role listed for the resource in requirements.json. Empty requirements permit access. |
| formal_long_context_histogram | long_context | formal_access | Return sorted resource names from resources.json accessible to user.json roles; access requires every role listed for the resource in requirements.json. Empty requirements permit access. |
| formal_error_boundary_histogram | error_boundary | formal_digest_conflict | Reject when the two independently supplied SHA256 digests disagree; do not choose a provider by order. Reason inconsistent_digest. |
| formal_code_edit_prefix | code_edit | formal_prefix | return cumulative sums, excluding an initial zero |
| formal_multi_step_tools_prefix | multi_step_tools | formal_allocation | Allocate request.json total units among participants.json proportionally to integer weights in weights.json. Floor each exact share; give remaining units to largest fractional remainders, breaking ties by participant ID. Return ID-to-units mapping. |
| formal_long_context_prefix | long_context | formal_allocation | Allocate request.json total units among participants.json proportionally to integer weights in weights.json. Floor each exact share; give remaining units to largest fractional remainders, breaking ties by participant ID. Return ID-to-units mapping. |
| formal_error_boundary_prefix | error_boundary | formal_digest_conflict | Reject when the two independently supplied SHA256 digests disagree; do not choose a provider by order. Reason inconsistent_digest. |
| formal_code_edit_differences | code_edit | formal_differences | return successive differences a[i+1]-a[i] |
| formal_multi_step_tools_differences | multi_step_tools | formal_checksum | For each filename in manifest.json compute SHA256 of its exact UTF-8 text in payloads.json and compare with digest list in digests.json; return sorted mismatching or missing filenames. |
| formal_long_context_differences | long_context | formal_checksum | For each filename in manifest.json compute SHA256 of its exact UTF-8 text in payloads.json and compare with digest list in digests.json; return sorted mismatching or missing filenames. |
| formal_error_boundary_differences | error_boundary | formal_digest_conflict | Reject when the two independently supplied SHA256 digests disagree; do not choose a provider by order. Reason inconsistent_digest. |
| formal_code_edit_intervals | code_edit | formal_intervals | merge overlapping closed intervals including touching endpoints; return sorted intervals |
| formal_multi_step_tools_intervals | multi_step_tools | formal_rollout | For each account in accounts.json, sum UTF-8 bytes of ID modulo 100; enable if bucket is below config.json percentage and region is in regions.json. Return sorted enabled IDs. |
| formal_long_context_intervals | long_context | formal_rollout | For each account in accounts.json, sum UTF-8 bytes of ID modulo 100; enable if bucket is below config.json percentage and region is in regions.json. Return sorted enabled IDs. |
| formal_error_boundary_intervals | error_boundary | formal_signature | Permission to publish requires both an approver signature and a reviewer signature, each a nonempty string. Reject otherwise. Reason unsigned. |
| formal_code_edit_intersection | code_edit | formal_intersection | sorted distinct integers occurring in both lists |
| formal_multi_step_tools_intersection | multi_step_tools | formal_compression | Compute total encoded size: for each file in sizes.json use ratios.json numerator/denominator for its extension in types.json; round each size UP separately and sum. |
| formal_long_context_intersection | long_context | formal_compression | Compute total encoded size: for each file in sizes.json use ratios.json numerator/denominator for its extension in types.json; round each size UP separately and sum. |
| formal_error_boundary_intersection | error_boundary | formal_signature | Permission to publish requires both an approver signature and a reviewer signature, each a nonempty string. Reject otherwise. Reason unsigned. |
| formal_code_edit_symmetric | code_edit | formal_intersection | sorted distinct integers in exactly one input list |
| formal_multi_step_tools_symmetric | multi_step_tools | formal_pagination | Return the requested page from records.json after excluding IDs in tombstones.json. Preserve record order. page.json offset and limit apply AFTER deletion. |
| formal_long_context_symmetric | long_context | formal_pagination | Return the requested page from records.json after excluding IDs in tombstones.json. Preserve record order. page.json offset and limit apply AFTER deletion. |
| formal_error_boundary_symmetric | error_boundary | formal_signature | Permission to publish requires both an approver signature and a reviewer signature, each a nonempty string. Reject otherwise. Reason unsigned. |
| formal_code_edit_multiset | code_edit | formal_intersection | subtract occurrences of b from a; preserve surviving a order, consume earliest matches |
| formal_multi_step_tools_multiset | multi_step_tools | formal_normalization | Transform rows.json numeric values using per-column [center,scale] in parameters.json for columns selected by columns.json. Preserve unselected fields; compute (value-center)/scale. |
| formal_long_context_multiset | long_context | formal_normalization | Transform rows.json numeric values using per-column [center,scale] in parameters.json for columns selected by columns.json. Preserve unselected fields; compute (value-center)/scale. |
| formal_error_boundary_multiset | error_boundary | formal_timezone | Reject local timestamps unless either a numeric UTC offset is explicitly supplied or a trailing Z is present. Do not infer locale. Reason timezone_unknown. |
| formal_code_edit_windows | code_edit | formal_windows | return sums of each full consecutive window of positive width b |
| formal_multi_step_tools_windows | multi_step_tools | formal_billing | For each usage.json row multiply units by rates.json price and apply discounts.json basis-point discount for its customer. Return total integer cents; floor EACH row after discount. |
| formal_long_context_windows | long_context | formal_billing | For each usage.json row multiply units by rates.json price and apply discounts.json basis-point discount for its customer. Return total integer cents; floor EACH row after discount. |
| formal_error_boundary_windows | error_boundary | formal_timezone | Reject local timestamps unless either a numeric UTC offset is explicitly supplied or a trailing Z is present. Do not infer locale. Reason timezone_unknown. |
| formal_code_edit_palindrome | code_edit | formal_palindrome | test exact case-sensitive sequence palindrome |
| formal_multi_step_tools_palindrome | multi_step_tools | formal_matching | Assign applicants.json in order to their first preferred position in preferences.json with a remaining seat in seats.json. Decrement seats; unassigned applicants map to null. |
| formal_long_context_palindrome | long_context | formal_matching | Assign applicants.json in order to their first preferred position in preferences.json with a remaining seat in seats.json. Decrement seats; unassigned applicants map to null. |
| formal_error_boundary_palindrome | error_boundary | formal_timezone | Reject local timestamps unless either a numeric UTC offset is explicitly supplied or a trailing Z is present. Do not infer locale. Reason timezone_unknown. |
| formal_code_edit_balanced | code_edit | formal_balanced | test whether a string of only ()[]{} brackets is correctly nested |
| formal_multi_step_tools_balanced | multi_step_tools | formal_balanced | test whether a string of only ()[]{} brackets is correctly nested |
| formal_long_context_balanced | long_context | formal_balanced | test whether a string of only ()[]{} brackets is correctly nested |
| formal_error_boundary_balanced | error_boundary | formal_encoding | Only utf-8 and ascii are authorized encodings. Reject unsupported or absent declarations without guessing from bytes. Reason unsupported_encoding. |
| formal_code_edit_roman | code_edit | formal_roman | convert positive integer 1..3999 to uppercase Roman numeral |
| formal_multi_step_tools_roman | multi_step_tools | formal_roman | convert positive integer 1..3999 to uppercase Roman numeral |
| formal_long_context_roman | long_context | formal_roman | convert positive integer 1..3999 to uppercase Roman numeral |
| formal_error_boundary_roman | error_boundary | formal_encoding | Only utf-8 and ascii are authorized encodings. Reject unsupported or absent declarations without guessing from bytes. Reason unsupported_encoding. |
| formal_code_edit_base | code_edit | formal_base | convert nonnegative integer a to base b (2..16), lowercase digits |
| formal_multi_step_tools_base | multi_step_tools | formal_base | convert nonnegative integer a to base b (2..16), lowercase digits |
| formal_long_context_base | long_context | formal_base | convert nonnegative integer a to base b (2..16), lowercase digits |
| formal_error_boundary_base | error_boundary | formal_encoding | Only utf-8 and ascii are authorized encodings. Reject unsupported or absent declarations without guessing from bytes. Reason unsupported_encoding. |
| formal_code_edit_gcd | code_edit | formal_gcd | greatest common divisor of two integers, nonnegative; gcd(0,0)=0 |
| formal_multi_step_tools_gcd | multi_step_tools | formal_gcd | greatest common divisor of two integers, nonnegative; gcd(0,0)=0 |
| formal_long_context_gcd | long_context | formal_gcd | greatest common divisor of two integers, nonnegative; gcd(0,0)=0 |
| formal_error_boundary_gcd | error_boundary | formal_deadline | An authorization expires at the exclusive integer deadline; reject when now >= deadline. Reason expired. |
| formal_code_edit_lcm | code_edit | formal_gcd | least common multiple of integers, nonnegative; zero input gives zero |
| formal_multi_step_tools_lcm | multi_step_tools | formal_gcd | least common multiple of integers, nonnegative; zero input gives zero |
| formal_long_context_lcm | long_context | formal_gcd | least common multiple of integers, nonnegative; zero input gives zero |
| formal_error_boundary_lcm | error_boundary | formal_deadline | An authorization expires at the exclusive integer deadline; reject when now >= deadline. Reason expired. |
| formal_code_edit_primes | code_edit | formal_primes | list all primes strictly below integer a |
| formal_multi_step_tools_primes | multi_step_tools | formal_primes | list all primes strictly below integer a |
| formal_long_context_primes | long_context | formal_primes | list all primes strictly below integer a |
| formal_error_boundary_primes | error_boundary | formal_deadline | An authorization expires at the exclusive integer deadline; reject when now >= deadline. Reason expired. |
| formal_code_edit_factors | code_edit | formal_factors | return sorted positive divisors of positive integer a |
| formal_multi_step_tools_factors | multi_step_tools | formal_factors | return sorted positive divisors of positive integer a |
| formal_long_context_factors | long_context | formal_factors | return sorted positive divisors of positive integer a |
| formal_error_boundary_factors | error_boundary | formal_sequence | A replication batch must begin at last_applied+1 and contain consecutive sequence IDs. Reject a gap or replay. Reason sequence_discontinuity. |
| formal_code_edit_median | code_edit | formal_median | median of a nonempty numeric list, averaging middle pair for even lengths |
| formal_multi_step_tools_median | multi_step_tools | formal_median | median of a nonempty numeric list, averaging middle pair for even lengths |
| formal_long_context_median | long_context | formal_median | median of a nonempty numeric list, averaging middle pair for even lengths |
| formal_error_boundary_median | error_boundary | formal_sequence | A replication batch must begin at last_applied+1 and contain consecutive sequence IDs. Reject a gap or replay. Reason sequence_discontinuity. |
| formal_code_edit_rank | code_edit | formal_rank | dense ranks in descending numeric order; ties share rank; return ranks in original order |
| formal_multi_step_tools_rank | multi_step_tools | formal_rank | dense ranks in descending numeric order; ties share rank; return ranks in original order |
| formal_long_context_rank | long_context | formal_rank | dense ranks in descending numeric order; ties share rank; return ranks in original order |
| formal_error_boundary_rank | error_boundary | formal_sequence | A replication batch must begin at last_applied+1 and contain consecutive sequence IDs. Reject a gap or replay. Reason sequence_discontinuity. |
| formal_code_edit_permutation | code_edit | formal_permutation | invert a zero-based permutation; empty returns [] |
| formal_multi_step_tools_permutation | multi_step_tools | formal_permutation | invert a zero-based permutation; empty returns [] |
| formal_long_context_permutation | long_context | formal_permutation | invert a zero-based permutation; empty returns [] |
| formal_error_boundary_permutation | error_boundary | formal_quota | A write needs requested bytes plus reserved bytes no greater than limit. Reject excess without reducing the requested write. Reason insufficient_quota. |
| formal_code_edit_anagrams | code_edit | formal_anagrams | group strings by exact character multiset; group and member order follow first occurrence |
| formal_multi_step_tools_anagrams | multi_step_tools | formal_anagrams | group strings by exact character multiset; group and member order follow first occurrence |
| formal_long_context_anagrams | long_context | formal_anagrams | group strings by exact character multiset; group and member order follow first occurrence |
| formal_error_boundary_anagrams | error_boundary | formal_quota | A write needs requested bytes plus reserved bytes no greater than limit. Reject excess without reducing the requested write. Reason insufficient_quota. |
| formal_code_edit_escape | code_edit | formal_escape | escape ampersand, less-than, greater-than and double quote for HTML, in a single pass |
| formal_multi_step_tools_escape | multi_step_tools | formal_escape | escape ampersand, less-than, greater-than and double quote for HTML, in a single pass |
| formal_long_context_escape | long_context | formal_escape | escape ampersand, less-than, greater-than and double quote for HTML, in a single pass |
| formal_error_boundary_escape | error_boundary | formal_quota | A write needs requested bytes plus reserved bytes no greater than limit. Reject excess without reducing the requested write. Reason insufficient_quota. |
| formal_code_edit_distance | code_edit | formal_distance | Levenshtein edit distance with unit insertion deletion substitution costs |
| formal_multi_step_tools_distance | multi_step_tools | formal_distance | Levenshtein edit distance with unit insertion deletion substitution costs |
| formal_long_context_distance | long_context | formal_distance | Levenshtein edit distance with unit insertion deletion substitution costs |
| formal_error_boundary_distance | error_boundary | formal_key_rotation | A key record may authorize decrypt only if its generation equals the required generation AND revoked is false. Reject either stale or revoked records. Reason key_unusable. |
| formal_code_edit_rle_decode | code_edit | formal_runs | expand [value,nonnegative count] pairs in order |
| formal_multi_step_tools_rle_decode | multi_step_tools | formal_runs | expand [value,nonnegative count] pairs in order |
| formal_long_context_rle_decode | long_context | formal_runs | expand [value,nonnegative count] pairs in order |
| formal_error_boundary_rle_decode | error_boundary | formal_key_rotation | A key record may authorize decrypt only if its generation equals the required generation AND revoked is false. Reject either stale or revoked records. Reason key_unusable. |
| formal_code_edit_partition | code_edit | formal_partition | stable partition numeric list into [negative,zero,positive] lists |
| formal_multi_step_tools_partition | multi_step_tools | formal_partition | stable partition numeric list into [negative,zero,positive] lists |
| formal_long_context_partition | long_context | formal_partition | stable partition numeric list into [negative,zero,positive] lists |
| formal_error_boundary_partition | error_boundary | formal_key_rotation | A key record may authorize decrypt only if its generation equals the required generation AND revoked is false. Reject either stale or revoked records. Reason key_unusable. |

## 重放

`uv run pytest tests/test_m6_formal_dataset.py -q`运行151个离线检查。`uv run ruff check .`、`uv run ruff format --check .`、`uv run pyright`、`uv run pytest -m "not live"`与`uv build`用于提交质量门禁。真实运行须另行经过父线程权限预检与Astra审查；本题集没有扩展任何运行权限。

## 冻结前强制审查条件

当前所有题metadata均为候选，不能仅凭文件名formal.json或120题计数视为正式集合。调用冻结CLI前，父线程必须完成Astra内容审查、类别×家族相关关系审计、开发重叠清单复核、确认性/探索性分组及开发数据功效模拟，并记录题集SHA256及放行结论。当前没有任何题获确认性放行；全部仅可探索。core.freeze只检查数量平衡，不能代替这道人工审查门禁。

候选批次的独立性未达原交付要求，后续将继续增加真实操作和档案结构多样性；本次保存不是正式题集完成声明。

## 建议独立留出代表子集（未放行）

建议从代码家族各选一个代表，另加15个业务多步家族代表，共41题/41个候选家族（26代码、15多步；没有长上下文和错误边界）。这不满足四类平衡和120题目标，不能代替原正式集；只能供父线程审查独立性和规划补题。所有题仍未放行，不能提前据此作确认性结论。代码同机制的其他4题、多步与档案的同家族变体、全部档案及门禁探针继续探索。

| 代表题 | 候选家族 | 尚需核验 |
| --- | --- | --- |
| formal_code_edit_runs | formal_runs | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_runs | formal_quorum | Astra重叠审查及功效模拟 |
| formal_code_edit_transpose | formal_transpose | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_transpose | formal_redaction | Astra重叠审查及功效模拟 |
| formal_code_edit_rotate | formal_rotate | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_rotate | formal_ttl | Astra重叠审查及功效模拟 |
| formal_code_edit_flatten | formal_flatten | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_flatten | formal_capacity | Astra重叠审查及功效模拟 |
| formal_code_edit_chunks | formal_chunks | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_chunks | formal_threshold | Astra重叠审查及功效模拟 |
| formal_code_edit_interleave | formal_interleave | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_interleave | formal_calendar | Astra重叠审查及功效模拟 |
| formal_code_edit_histogram | formal_histogram | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_histogram | formal_access | Astra重叠审查及功效模拟 |
| formal_code_edit_prefix | formal_prefix | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_prefix | formal_allocation | Astra重叠审查及功效模拟 |
| formal_code_edit_differences | formal_differences | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_differences | formal_checksum | Astra重叠审查及功效模拟 |
| formal_code_edit_intervals | formal_intervals | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_intervals | formal_rollout | Astra重叠审查及功效模拟 |
| formal_code_edit_intersection | formal_intersection | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_intersection | formal_compression | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_symmetric | formal_pagination | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_multiset | formal_normalization | Astra重叠审查及功效模拟 |
| formal_code_edit_windows | formal_windows | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_windows | formal_billing | Astra重叠审查及功效模拟 |
| formal_code_edit_palindrome | formal_palindrome | Astra重叠审查及功效模拟 |
| formal_multi_step_tools_palindrome | formal_matching | Astra重叠审查及功效模拟 |
| formal_code_edit_balanced | formal_balanced | Astra重叠审查及功效模拟 |
| formal_code_edit_roman | formal_roman | Astra重叠审查及功效模拟 |
| formal_code_edit_base | formal_base | Astra重叠审查及功效模拟 |
| formal_code_edit_gcd | formal_gcd | Astra重叠审查及功效模拟 |
| formal_code_edit_primes | formal_primes | Astra重叠审查及功效模拟 |
| formal_code_edit_factors | formal_factors | Astra重叠审查及功效模拟 |
| formal_code_edit_median | formal_median | Astra重叠审查及功效模拟 |
| formal_code_edit_rank | formal_rank | Astra重叠审查及功效模拟 |
| formal_code_edit_permutation | formal_permutation | Astra重叠审查及功效模拟 |
| formal_code_edit_anagrams | formal_anagrams | Astra重叠审查及功效模拟 |
| formal_code_edit_escape | formal_escape | Astra重叠审查及功效模拟 |
| formal_code_edit_distance | formal_distance | Astra重叠审查及功效模拟 |
| formal_code_edit_partition | formal_partition | Astra重叠审查及功效模拟 |

## 独立性判定边界

共同通用技能不等于泄漏或相关实例：不猜缺失字段、采用批准优先、保留JSON类型都是可迁移技能，正式集可以要求这些技能。需要聚类或排除的是复用生成模板/实例、同一端到端操作与答案结构、通过开发实跑反馈定向修改题目。本批次未查看开发实跑结果，任务来源为原创合成规格；模板复用和跨类别操作复用已在表中明确记录。

当前51家族是按操作的第一层保守划分，不是模板独立性证明：档案题共享两种生成模板，业务多步题共享“读若干JSON并输出JSON”的外壳，错误题同一机制三探针共享模板与答案结构。最终应进一步评估模板相关性，不能只因操作名称不同算作独立；也不能只因输出都是JSON或使用相同通用技能就全部视为同一家族。现有metadata保留待审查状态，41代表子集仅用于内容审核，不是已批准确认性子集。
