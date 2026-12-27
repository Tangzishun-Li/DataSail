# Run16 代码一致性复查报告（R1 · audit-run16-code）

- 复查范围：`git log da40b7c..main`（Run16 增量，280 文件 / +32,412 行，含 Run16 十三卡 + Run16b 七卡 + Run16c 四卡 + UI Wave 0/1 + 审计批次并入）
- 复查维度：命名一致性 / 错误处理一致性（422 友好、不裸奔 500、detail 结构）/ 响应结构一致性 / 注释语言（中文惯例）/ 测试组织（pytest）/ 重复实现（与既有 nodes.py/dsl.py/runner.py 复用而非复制）
- 对照基准：Run15 A1 审计（t_5536f374，commit 882d6bd）结论 + A5（共享实现收敛）结论
- 复查时间：2026-08-10（Run16 合并后 main = dd35cae）
- 结论：**P0 = 0 条**（未发现阻断性/功能性缺陷；460 pytest 全绿 + 29 项综合冒烟全过的增量上，本次审出问题全部为一致性/命名/收敛类）；**P1 = 6 条（已全部就地修复）**；**P2 = 8 条（仅列清单）**。

---

## P0（必须修）：0 条

无。原因：复查未发现会导致功能错误、安全缺口或行为不一致的缺陷。Run16 合并本身已在 INTEG（t_5309b981）修复 9 处合并缺陷并全量回归，本次审出的问题均为风格/命名/收敛类，不构成 P0。

---

## P1（应修，已就地修复 6 条，commit 见 git log「audit-run16」）

| # | 位置 | 问题 | 修复 |
|---|---|---|---|
| 1 | `backend/app/engine/engine.py:14-19` | 合并残留：`.nodes` 导入块中 `execute_output/execute_script/execute_sql_source/execute_start/execute_transform/execute_union` 出现两次（含中间空行），系 merge 冲突解决时双份保留。Python 可容忍但属明显合并痕迹。 | 去重合并为一个导入块，补回唯一需要的 `execute_output`。 |
| 2 | `backend/app/schemas/__init__.py:31-32,44-45` | **A1 复发**：Run16 新增 `UserOut.nickname/email`、`MePatch` 使用 `Optional[str]`，而同文件其余字段（含 A1 亲手改过的相邻行）已是 `X | None`——正是 A1 修复过的「文件内两种写法混用」。 | 改为 `str | None`；同时移除不再被引用的 `Optional` 导入。 |
| 3 | `backend/app/routers/deps.py:94` | **A1 复发**：新函数 `resolve_open_caller` 内 `import hashlib`，而模块顶部第 4 行已导入（A1 曾专门把 `resolve_api_key` 的局部导入提到顶部，新代码又写回局部）。 | 删除函数内冗余导入。 |
| 4 | `backend/app/routers/flows.py:278` | **A1 复发**：新增 `diff_flow_version` 在函数体内 `from ..engine.diff import diff_dsl`（A1 约定「模块内 import 置顶」）。 | 提到模块顶部导入区。 |
| 5 | `backend/app/routers/flows.py:347-350` | 重复实现：`debug_run` 内联重写「裸 list / {records} 两种形状取行数」逻辑，而同批次已收敛出 `runner.row_count`（webhooks.py / scheduler.py 均在使用），同文件顶部已 import runner 三件套却未含它。 | 改调 `runner.row_count`（import 补上），删除内联 4 行。 |
| 6 | `backend/app/routers/apikeys.py:56` | **A1 命名复发**：PATCH 处理函数名 `update_key`——A1 明确统一为 `patch_api_key`（与 users/flows/schedules 的 patch_* 对齐）；Run16 分支合并时把旧名带回来了。 | 改名 `patch_api_key`（路由不变；`?enabled=` 与 body 双模式为既有测试文档化的兼容设计，保留）。 |

---

## P2（建议，仅列清单，不改动）

| # | 位置 | 问题 | 建议修法 |
|---|---|---|---|
| 1 | `backend/app/routers/open.py:219` / `backend/app/routers/testcases.py:30` / `backend/app/runlog.py:26` / `backend/app/runner.py:96` | **重复实现（同类 4 处）**：`_extract_records` 三份拷贝 + `runner.row_count` 第四份变体，都是「裸 list 或 {records, ...} 提取记录」同一语义。A5 的收敛方向（runner 统一）没走完。 | `runner.py` 导出 `extract_records(output) -> list | None`，open/testcases/runlog 复用；`row_count` 基于它实现。 |
| 2 | `backend/app/routers/deps.py:57-61, 86-90` | `resolve_api_key` 与 `resolve_open_caller` 的 token 提取（Bearer 前缀 / X-API-Key 兜底 / 空值 401）5 行完全重复。 | 抽私有 `_extract_token(authorization, x_api_key) -> str`，两函数共用。 |
| 3 | `backend/app/engine/nodes/charts.py:53` | 函数内 `import json`（无必要的惰性导入，json 是标准库零成本）。 | 提到模块顶部。 |
| 4 | `frontend/src/pages/FlowsPage.tsx:114,289-290,464-466` | 复制反馈仍用本地 `msg` state + `setTimeout` 4s 清除（存量代码在 UI 重绘中保留），与 A4 全局 toast、A1 error+notice 双状态结论不一致。 | 改用 `toast.success('已复制 …')`，删除 msg state。 |
| 5 | `frontend/src/pages/SharePage.tsx:120,269-272` | 同上：`copiedMsg` 内联反馈。 | 统一 toast。 |
| 6 | `backend/app/routers/me.py:57` | `change_password` 返回 `{"ok": True}`，而 `datasources.py:151` 的同类写操作返回 `{"ok": True, "message": ...}`，响应形状不统一。 | 定义统一 `WriteResult(BaseModel)`（ok + 可选 message），两处共用。 |
| 7 | `backend/app/engine/dsl.py:147-156,466,480-512` | 存量 `Optional[X]` 混用（Run16 新增行未引入，A1 当时也未覆盖该文件）——与全仓 `X | None` 风格不一致。 | 后续批次顺带统一（改动面小但属存量，非本次增量）。 |
| 8 | `frontend/src/pages/MonitorPage.tsx:724` | `.catch(() => {})` 静默吞错（流程名映射属装饰性加载，可接受），但无法发现接口退化。 | 可降级为 console.warn 或复用全局错误提示（可选）。 |

---

## 与 Run15 A1（t_5536f374）结论对照：复发情况

| A1 结论 | Run16 状态 | 说明 |
|---|---|---|
| 非分页列表接口返回裸数组；分页接口保留 {items,total} | ✅ 未复发 | runs / audit-logs 均为 {items,total} 分页；schedules/flows 等裸数组 |
| apikeys 路由统一 `list_api_keys/create_api_key/patch_api_key/delete_api_key`；PATCH 走 body | ⚠️ 复发 1 处 | `update_key` 旧名随 Run16 分支合并回归（P1-6 已修）；`?enabled=` 双模式为测试文档化的兼容设计，保留 |
| schemas `Optional[X]` → `X | None` | ⚠️ 复发 1 处 | Run16 新增 MePatch/UserOut 字段（P1-2 已修） |
| 模块内 import 置顶 | ⚠️ 复发 2 处 | deps.py 局部 hashlib（P1-3）、flows.py 局部 diff_dsl（P1-4），均已修 |
| 前端 error+notice / 全局 toast 闭环 | ✅ 未复发 | Run16 新页面（Settings/Monitor/ApiKeys 预警条等）全走 toast.error/success；仅 2 处存量内联 msg 遗留（P2-4/5） |
| A5 共享实现（runner.build_flow_model/build_engine/record_run） | ✅ 保持良好 | webhooks/scheduler/open/flows 全部收敛到 runner；仅 debug_run 内联行数统计一处漏网（P1-5 已修） |
| A7 安全（API Key 随账号禁用、sqlguard 只读校验等） | ✅ 保留 | open.py `_check_key_valid`、deps `resolve_api_key` 均含归属账号校验；login_guard（W9）为新增加固 |

**复发根因**：Run16 大量功能分支基于 A1 之前的旧基线开发，merge 时功能代码覆盖了审计结论（apikeys 改名、Optional 风格、局部 import）。建议后续批次约定：**新功能分支开工前先 rebase 到最新 main**，并在 PR 描述中勾选「命名/错误处理/响应结构」自检项。

## Run16 新增代码亮点（未发现问题、值得保持的惯例）

- 错误处理：ai.py（501/502/422 友好 detail、上游响应截断 200 字符）、meta.py（501/502 可读 detail）、me.py（409 邮箱冲突/422 格式）——无裸 500、detail 均为中文可读字符串。
- 命名：`open_api_post/open_api_get/openapi_doc`、`patch_datasource/test_datasource`、`list_audit_logs` 等与既有约定一致。
- 注释：全部中文，模块 docstring 说明「做什么 + 为什么 + 边界」，与既有惯例一致。
- 测试：每模块独立 `test_*.py` + 中文模块 docstring 列出覆盖点；conftest 增加 `_clean_login_guard` autouse 夹具防测试间污染（W9 全局状态隔离，做法正确）。
- 收敛：nodes.py 拆包后 `nodes/__init__.py` 保持公共 API 等价；cache/diff/run_snapshot 均为独立纯模块，无 IO 副作用便于测试。

## 验证

- 修复后：`env -u PYTHONPATH .venv/bin/python3 -m pytest` 全量通过（460 passed，与合并基线一致）。
- 修复均为局部重构（导入去重/移动、改名、删内联拷贝），无行为变更。
