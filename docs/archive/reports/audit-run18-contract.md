# Run 18 前后端契约一致性审查（types.ts ↔ 后端 schemas ↔ client.ts）

- 日期：2026-08-10
- 范围：`frontend/src/types.ts`（428 行手写类型）↔ `backend/app/routers/*.py`（18 个路由模块，schemas 内联）↔ `frontend/src/api/client.ts`（48 个唯一路径模板）
- 方法：① 逐路由读源码枚举端点与响应形状（含分页/meta）；② 用 FastAPI OpenAPI 生成后端路由全集，与 client.ts 提取的全部路径模板做双向比对；③ 17 个真实请求（TestClient + 临时 SQLite）抽查 14 组端点响应与类型逐字段对照；④ `tsc -b` + `vite build` 验证。
- 结论：**端点路径双向无缺口、类型无 P0 破坏性不匹配**；发现 7 处类型漂移/重复声明已就地修复（本分支提交），4 项遗留仅记录（见文末归属）。

---

## 一、端点覆盖双向比对

### ① 前端调用但后端不存在：0 条
client.ts 全部 48 个唯一路径模板逐一命中后端 OpenAPI 路由（含 `?archived`、`?enabled=` 等 query 变体），无幽灵路径。

### ② 后端存在但前端未接入：0 条功能缺口
未在 client.ts 中直接引用的路径仅两类，均**有真实消费方，属设计使然**：

| 路径 | 消费方式 | 说明 |
|---|---|---|
| `GET /api/open/{flow_id}/{version}`（POST/GET/HEAD） | `openApiUrl()` 拼接 + DocsPage/调试台/复制调用地址 | 对外数据端口，站内用登录态直连 |
| `POST /api/webhook/{token}` | 仅展示 URL（webhookApi.create/info） | 无鉴权公开触发端点，不设前端方法 |
| `GET /share/{token}` | SharePage.tsx:125 原生 fetch | 公开只读分享视图 |
| `GET /api/health` | DashboardPage.tsx:181 原生 fetch | 存活探针 |
| `GET /api/flows/{id}/export`、`GET /api/files/{id}/preview`、`GET /api/runs/{id}/diff`、`GET /api/stats/overview`、`GET /api/schedules/{id}/runs`、`GET /api/admin/audit-logs`、`GET /api/notifications`、`GET /api/flows/{id}/versions/{v}/diff` | client.ts 模板串（含 `?`/`${}`，正则漏检） | 逐一人工核对均有对应方法 |

### 后端路由全集（61 条归一化路径，OpenAPI 生成）
auth(4) / me(2) / users(2) / datasources(6) / files(3) / flows(15) / webhooks(2) / apikeys(2) / runs(3) / notifications(4) / schedules(4) / stats(1) / admin·audit(1) / ai(2) / meta(2) / open(2) / share(1) / testcases(4) / health(1)。

---

## 二、差异清单（类型层）

### 已就地修复（本分支 commit，tsc -b 全绿 + vite build 通过）

| # | 端点/类型名 | 差异 | 影响 | 建议 | 修复归属 |
|---|---|---|---|---|---|
| 1 | `NodeOutputFrame`（types.ts） | **同一接口重复声明两次**：L122-129（W1 截断/W8 mock 标记）与 L158-162（E3 cached）。TS 声明合并恰好合成后端实际形状（debug-run 的 node_outputs 每项含 `schema/records/cached/_truncated/warning/mocked`），编译不报错但源码误导 | 无运行时问题；维护者易改错半边 | 合并为单接口并逐字段注释 | ✅ 本次已修 |
| 2 | `ApiKeyItem`（types.ts） | 缺 `created_at`（后端 `ApiKeyOut` 恒返回，apikeys.py:174） | 前端拿不到创建时间（页面当前未用，无功能影响） | 补字段 | ✅ 本次已修 |
| 3 | `FlowRun.flow_name`（types.ts） | 注释「流程已删时为 null」，后端 runs.py:28 实际返回 `""`（flow 删除后 join 取空串）；另列表行附带 `api_key_id` 但类型缺失 | 类型与注释双重误导（null 分支永不发生） | 类型改 `string` + 注释修正；补 `api_key_id?: number \| null` | ✅ 本次已修 |
| 4 | `DslDiffEdge`（types.ts） | `source/target` 声明为必填，但后端 diff.py 对 **modified 边只返回 `{id, before, after}`**（无 source/target），仅 added/removed 边带 | 类型比实际形状严格；前端 EdgeRow 靠 `edge.before && edge.after` 分支规避，逻辑正确但类型说谎 | source/target 改可选 + 注释说明双形状 | ✅ 本次已修（VersionHistoryModal cond 签名同步放宽） |
| 5 | `Flow` 接口缺失（types.ts） | 无 FlowOut 对应类型；flowApi.list/get/create/update/patch/star/duplicate 全部返回 `any` | 契约裸奔，字段拼错无编译期拦截 | 新增 `Flow` 接口（FlowOut 8 字段对齐）并类型化相关方法；getDsl 一并类型化为 `FlowDSL` | ✅ 本次已修 |
| 6 | `FileAsset` 接口缺失（types.ts） | filesApi.upload/list 内联类型缺 `content_type/created_at` | 上传返回的 content_type 拿不到 | 新增 `FileAsset` 接口并替换内联类型 | ✅ 本次已修 |
| 7 | runsApi 返回类型缺失 | list/get/diff 返回 `any`；MonitorPage/FlowEditorPage 靠 `as FlowRun[]` 强转 | 契约裸奔 | 类型化：`{items,total}` / `FlowRun` / `RunDiff`；apiKeyApi.list → `ApiKeyItem[]` | ✅ 本次已修 |

### 遗留清单（仅记录，不重构；供后续卡引用）

| # | 端点/类型名 | 差异 | 影响 | 建议 | 修复归属 |
|---|---|---|---|---|---|
| 8 | `backend/app/engine/dsl.py:10-18` NodeType | Literal 成员重复：`excel_source`/`note` 各出现 3 次，`validate`/`window` 各 2 次（Run11/13 合入残留，Python Literal 自动去重） | 行为无害；源码误导 + 未来新增节点类型时易漏改 | 删除重复行，保留 16 个唯一成员；与前端 `NodeType` 集合对照（当前两集合完全一致 ✓） | 后续 R4 一致性卡（后端清理） |
| 9 | `FlowsPage.tsx:38-46` `FlowItem` | 页面局部接口与 FlowOut 重复，且缺 `owner_id` | 两处维护易漂移 | 改为 `import type { Flow }` 复用（Flow 已含全部字段，含 owner_id） | 后续 UI 一致性卡（P2 重构） |
| 10 | `client.ts` `MeInfo` | 缺 `is_active`/`created_at`（authApi.me 返回含 is_active） | 登录态本地缓存刻意精简（注释已说明）；顶栏角色展示不受影响 | 可选补全 is_active | P3，无卡也可不做 |
| 11 | `ScheduleItem.owner_id` | 仅 GET 列表返回 owner_id；POST/PATCH 走 `ScheduleOut`（schemas 无 owner_id） | 类型声明为可选，兼容两种响应，无影响 | 维持现状 | 无 |
| 12 | `FlowRun.error: string` | 后端 record_run 恒写 `error or ""`，实际永不 null | 类型已是最宽正确形态 | 维持现状 | 无 |

---

## 三、抽查实录（真实请求 vs 类型）

环境：TestClient + 临时 SQLite 元库（DATASAIL_DATABASE_URL 覆盖），admin 登录 → 建流程（constant→output + field_notes + groups）→ 发布 v1。17 个请求全部 2xx，响应与类型逐字段对照：

| 端点 | 对照类型 | 结果 |
|---|---|---|
| `POST /api/flows` / `GET /api/flows` | `Flow`（FlowOut） | ✅ 8 字段全对齐（含 starred/owner_id/updated_at） |
| `POST /api/flows/1/publish` | 内联 `{flow_id, version, url}` | ✅ 与 client 调用方使用一致 |
| `GET /api/flows/1/versions` | `[{version, created_at}]` | ✅ |
| `GET /api/flows/1/versions/v1/diff?against=current` | `DslDiffResult` | ✅ summary/nodes/edges 六类键齐 |
| `POST /api/flows/1/debug-run` | `DebugResult` | ✅ output{records,count} / outputs / node_outputs（含 cached/_truncated/warning/mocked 六字段）/ node_status / node_errors / node_durations |
| `GET /api/runs?limit=5` + `GET /api/runs/1` | `FlowRun`（列表+详情） | ✅ items{flow_name, api_key_id, has_snapshot...} / 详情含 params、output、started_at、request_params_masked、output_preview、has_detail（本次补 api_key_id 后全对齐） |
| `GET /api/stats/overview?days=7` | `StatsOverview` | ✅ days/window_start/window_end/summary/daily/top_flows/sources（success_rate 为 number） |
| `POST /api/schedules` + `GET /api/schedules` | `ScheduleItem` | ✅ 全字段对齐（列表含 owner_id；next_run_at null 兼容） |
| `GET /api/notifications/unread-count` | `{count}` | ✅ |
| `GET /api/apikeys` | `ApiKeyItem[]` | ✅ 空列表形状兼容（本次补 created_at） |
| `GET /api/admin/audit-logs?page=1&page_size=5` | `{items,total,page,page_size}` + `AuditLogItem` | ✅ detail/ip/username 全对齐 |
| `GET /api/meta` / `GET /api/users` / `GET /api/files` | `AppMeta` / `User` / `FileAsset` | ✅ |

另核验形状：`TableColumn/TableSchema`（datasource.py list_table_structure 四键 + row_count 兼容 null）、`chart` 输出 `{type,x,x_values,series[{field,label,values}]}`（charts.py:113-122 与 DebugResult.output.chart 一致）、`RunDiff`（runlog.py compute_diff/summarize_diff 的 summary 十键含 col_changed/full/key 与类型一致）、`StartParam`、`ScheduleRun`、`NodeType` 前后端 16 个成员集合一致。

---

## 四、验证手段

- 前端：`cd frontend && npx tsc -b` 全绿（修复前已绿——重复接口靠声明合并掩盖；修复后依旧全绿且类型更准确）+ `npm run build`（vite build）通过。
- 后端：未改动任何后端代码；抽查脚本基于 venv python + `env -u PYTHONPATH`。
- 审计脚本（临时，不入库）：`/tmp/datasail_audit_spotcheck.py`（17 请求抽查）、`/tmp/datasail_route_check.py`（OpenAPI 路由双向比对）。

## 五、结论

前后端契约整体健康：**路径层零缺口、形状层零破坏**。本轮 7 处差异全部是「类型滞后于后端演进」（Run11-Run17 功能新增未同步回 types.ts）与「合并残留重复」，已全部就地修复。遗留 2 项有实际价值的清理（后端 NodeType Literal 去重、FlowsPage.FlowItem 复用 Flow）建议并入后续 R4 一致性卡。
