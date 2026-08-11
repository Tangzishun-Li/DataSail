# DataSail / 数帆 — 设计文档

面向数据库处理的低代码平台 MVP（类似 Dify/Coze 的架构思路，核心是数据流而非 LLM 编排）。

## 1. 项目目录结构

```
DataSail/
├── IDEA.md                  # 原始需求
├── docs/design.md           # 本文档
├── docker-compose.yml       # 一键启动（postgres + redis + backend + frontend + worker）
├── .env.example
├── backend/
│   ├── pyproject.toml       # uv 管理依赖
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py          # FastAPI 入口，挂载路由
│   │   ├── config.py        # 配置（pydantic-settings）
│   │   ├── db.py            # 元数据库（PostgreSQL / SQLite 测试）
│   │   ├── security.py      # Fernet 加密 + JWT + API Key 生成
│   │   ├── tasks.py         # Celery 异步任务（debug run / 长流程）
│   │   ├── scheduler.py     # 定时任务调度（croniter 下次触发计算）
│   │   ├── share.py         # 流程导出/导入/只读分享共用逻辑（token 哈希 + 脱敏）
│   │   ├── ratelimit.py     # 开放端口限流
│   │   ├── datasource.py    # 数据源方言（mysql / postgresql / sqlite）
│   │   ├── engine/          # ★ 执行引擎（核心，无 UI 依赖）
│   │   │   ├── dsl.py       # DSL 数据模型（Flow / Node / Edge / DataFrame / 各节点 Config）
│   │   │   ├── sqlguard.py  # SQL 只读校验（拦截 DDL/DML/多语句）
│   │   │   ├── nodes/       # 节点执行器包（公共 API 经 __init__ 重新导出）
│   │   │   │   ├── common.py     # 共享工具：协议 + 表达式/SQL/文本模板求值 + 单元格/参数转换
│   │   │   │   ├── sources.py    # 数据源节点：start / sql / http / csv / excel / constant
│   │   │   │   ├── transforms.py # transform 节点：map / filter / aggregate / dedup / compute / sort / limit
│   │   │   │   ├── joins.py      # join 节点（内存 hash join + 重名规避）
│   │   │   │   ├── charts.py     # chart 节点：引擎侧聚合，输出可直渲染的图表配置（B2）
│   │   │   │   └── outputs.py    # branch / output / union / script
│   │   │   ├── validator.py # DSL 校验 + 拓扑排序 + 循环检测
│   │   │   └── engine.py    # Engine.run(flow, params) 主入口
│   │   ├── models/          # SQLAlchemy ORM：User / DataSource / Flow / FlowVersion / ApiKey / FlowSchedule / FileAsset / FlowTestCase / FlowWebhook / FlowRun
│   │   ├── schemas/         # Pydantic 请求/响应模型（与 models 无职责重叠）
│   │   └── routers/         # auth / users / datasources / flows / files / apikeys / schedules / runs / testcases / webhooks / stats / open / shares / deps
│   └── tests/               # pytest：单测（每节点类型）+ 集成测试（httpx + SQLite）
├── frontend/
│   ├── Dockerfile / nginx.conf
│   └── src/
│       ├── App.tsx          # 路由：登录 / 流程列表 / 画布 / 数据源 / API Key / 分享 / 文档
│       ├── components/      # 全局复用：ui（Select/Modal/...）/ ShareDialog；编辑器域组件：FlowCanvas / PropertyPanel / NodePalette / FlowNodeCard
│       ├── pages/           # 各页面；pages/flow/ 为流程编辑器域（页面 + DebugPanel / RibbonBar / 各弹窗）
│       ├── api/client.ts    # fetch 封装（JWT + API Key 两套）
│       └── lib/             # DSL <-> React Flow 节点互转 / 模板库
├── scripts/                 # E2E 冒烟脚本（e2e_run7~16，公共样板在 e2e_common.py）
└── README.md
```

## 2. DSL JSON Schema 示例

流程定义 = `nodes + edges`，引擎按拓扑序执行，节点间传递统一数据帧 `DataFrame { schema, records }`。

```json
{
  "name": "订单统计",
  "description": "按用户聚合订单金额",
  "nodes": [
    {
      "id": "n1",
      "type": "sql_source",
      "label": "查订单",
      "config": {
        "datasource_id": 1,
        "sql": "SELECT user_id, amount, status FROM orders WHERE status = '{{status}}' AND amount > {{min_amount}}",
        "params": {"status": "input.status", "min_amount": "input.min_amount"}
      }
    },
    {
      "id": "n2",
      "type": "transform",
      "label": "聚合",
      "config": {
        "operation": "aggregate",
        "group_by": ["user_id"],
        "aggregations": [{"field": "amount", "func": "sum", "as": "total_amount"}, {"field": "user_id", "func": "count", "as": "order_count"}]
      }
    },
    {
      "id": "n3",
      "type": "branch",
      "label": "金额>=1000走A",
      "config": {"condition": "total_amount >= 1000", "true_edges": ["n3->n4"], "false_edges": ["n3->n5"]}
    },
    {
      "id": "n4",
      "type": "transform",
      "label": "标记VIP",
      "config": {"operation": "compute", "expressions": [{"as": "tier", "expr": "'VIP'"}]}
    },
    {
      "id": "n5",
      "type": "transform",
      "label": "标记普通",
      "config": {"operation": "compute", "expressions": [{"as": "tier", "expr": "'NORMAL'"}]}
    },
    {
      "id": "n6",
      "type": "output",
      "label": "输出",
      "config": {"fields": [{"field": "user_id", "as": "userId"}, {"field": "total_amount", "as": "total"}, {"field": "tier", "as": "tier"}]}
    }
  ],
  "edges": [
    {"id": "e1", "source": "n1", "target": "n2"},
    {"id": "e2", "source": "n2", "target": "n3"},
    {"id": "e3", "source": "n3", "target": "n4", "condition": true},
    {"id": "e4", "source": "n3", "target": "n5", "condition": false},
    {"id": "e5", "source": "n4", "target": "n6"},
    {"id": "e6", "source": "n5", "target": "n6"}
  ]
}
```

### 数据帧结构

```json
{ "schema": [{"name": "user_id", "type": "integer"}, {"name": "amount", "type": "float"}],
  "records": [{"user_id": 1, "amount": 199.0}] }
```

### 可选顶层键（引擎忽略，画布/协作使用）

- `field_notes`: `{字段名: 中文名/业务备注}` — 字段字典，试运行结果表头与画布可见。
- `groups`（C5 节点分组）: 画布框选成组，仅前端可视组织，引擎执行忽略；老流程不写该键行为不变。

```json
"groups": [
  { "id": "g1", "label": "数据准备区", "color": "#10b981",
    "node_ids": ["n1", "n2"], "collapsed": false }
]
```

校验规则：`group.id` 唯一；`node_ids` 引用的节点必须存在于流程中（后端 422 拦截）。

### 节点类型（MVP）

| type | 作用 | config 关键字段 |
|------|------|----------------|
| `sql_source` | 查询外部库（MySQL/PG/SQLite） | datasource_id, sql（`{{param}}` 模板）, params（`input.xxx` 引用） |
| `transform` | 字段映射/过滤/聚合/去重/计算 | operation: map \| filter \| aggregate \| dedup \| compute |
| `branch` | if/else 条件路由 | condition（Python 表达式，逐条记录求值） |
| `chart` | 数据聚合后直接出图（输出类） | chart_type: bar \| line \| pie, x_field, series: [{field, as, label}], aggregate: sum \| avg \| count \| min \| max |
| `output` | 输出 JSON（裁剪+重命名） | fields: [{field, as}] |

图表节点（B2）说明：聚合发生在**引擎侧**（`execute_chart` 纯数据计算，无 UI 依赖，可单测）。
输入数据帧 + 图表配置 → 输出 `{schema, records, chart:{type, x, x_values, series[]}}`，
其中 `chart` 为可直接交给前端渲染的配置 JSON（发布后开放端口 `?format=chart` 原样返回）。

## 3. 阶段1：执行引擎设计

### 3.1 核心抽象

- `DataFrame`: `schema: list[ColumnSchema]` + `records: list[dict]`。所有节点输入输出都是 DataFrame，多入边节点自动合并（concat）。
- `Engine.run(flow: Flow, params: dict, ctx: RunContext) -> RunResult`:
  1. `validate(flow)` — Pydantic 校验 + 拓扑排序 + 循环检测 + 入边类型检查。
  2. 按拓扑序逐节点执行：`execute_node(node, inputs, ctx)`。
  3. 分支节点：对每条记录求值 condition，为 true/false 分别路由到对应出边。
  4. 输出节点产出最终 `RunResult{ output: dict, node_outputs: {node_id: DataFrame} }`。
- 参数解析：`{{name}}` 在 SQL 中做**参数化绑定**（非字符串拼接，防注入）；`input.xxx` 从 API 请求体取值。

### 3.2 执行顺序与分支语义

- 默认按 `edges` 拓扑排序；多入边 = 数据合并（上游记录 concat，schema 取并集）。
- branch 节点的出边带 `condition: true/false` 标记，引擎只把记录路由到匹配的出边。
- 无出边且非 output 的节点：结果进入 `node_outputs` 供 debug run 查看（M4 起全量运行都落库，试运行存全量帧，其余路径存摘要）。

### 3.3 SQL 安全（sqlguard）

- 用 `sqlparse` 解析：只允许**单条 SELECT**；拦截 DDL/DML（INSERT/UPDATE/DELETE/DROP/ALTER/TRUNCATE/CREATE/GRANT/REVOKE）、`;` 多语句、`INTO OUTFILE`、注释内嵌语句等。
- 参数一律走 SQLAlchemy 绑定参数（`text(sql).bindparams(...)`），杜绝拼接注入。

### 3.4 加密与鉴权

- 数据源密码：Fernet（密钥来自 `DATASAIL_SECRET_KEY` env，自动生成持久化）。
- 管理端：JWT 登录（用户表，默认 admin/admin123 引导改密）。
- 开放端口：`POST/GET /api/open/{flow_id}/{version}`，独立 API Key（绑定 flow 作用域、过期时间、每分钟限流，Redis 计数，无 Redis 时降级内存计数）。GET 的 query string 即流程参数（JSON 可解析的自动转类型）。`?page&page_size` 分页（meta 返回 total/page/page_size），`Accept: text/csv` 或 `?format=csv` 导出 CSV（utf-8-sig BOM，Excel 友好）。每次调用（含限流拒绝与执行失败）写入 `flow_runs` 表，试运行（source=debug）也记录；删除流程时级联清理运行历史与绑定 Key。API Key 列表可见最近使用时间（last_used_at，未使用为「从未使用」），便于清理僵尸 Key。**生命周期治理（Run27-E）**：flow 级 `open_disabled` 开关可下架/恢复开放端口（`POST /api/flows/{id}/open-disable|open-enable`，审计落库）——下架后触发路径统一返回 409 且不写运行历史，恢复后原 URL 立即可用；仅影响开放端口触发，定时任务/Webhook/试运行不受影响。

## 4. 阶段划分（交付节奏）

| 阶段 | 内容 | 验收 |
|------|------|------|
| 1 | 执行引擎 + DSL + 单测 | `pytest backend/tests/test_nodes.py` 全绿，JSON 跑通示例流程 |
| 2 | API 发布层（Key/限流/版本路由）+ Celery | httpx 集成测试全绿 |
| 3 | React Flow 画布 | 拖拽/连线/属性面板/保存 DSL |
| 4 | 数据源管理 UI + debug run | 可建连接、可试跑看中间输出 |

## 5. API 一览

```
POST /api/auth/login                    # JWT 登录
GET  /api/datasources                   # 数据源列表
POST /api/datasources                   # 新增（密码 Fernet 加密）
POST /api/datasources/{id}/test         # 测试连接
GET  /api/flows                         # 流程列表
POST /api/flows                         # 新建/保存 DSL
POST /api/flows/{id}/publish            # 发布 → 生成新版本号
GET  /api/flows/{id}/versions           # 版本历史
GET  /api/flows/{id}/versions/{v}/dsl   # 取任意历史版本 DSL（只读，预览）
GET  /api/flows/{id}/versions/{v}/diff?against=v1|current   # 版本对比：结构化 DSL diff（节点增删/字段级修改/边变化）
POST /api/flows/{id}/rollback/{v}       # 一键回滚：用历史版本 DSL 替换当前草稿（不覆盖已发布版本，发布后生成新版本号）
POST /api/flows/{id}/debug-run          # 试运行（返回每节点中间输出）
GET  /api/apikeys                       # API Key 列表
POST /api/apikeys                       # 创建（作用域=flow, 过期, 限流）
POST /api/open/{flow_id}/{version}      # ★ 开放数据端口（API Key 鉴权；?page/page_size 分页，Accept: text/csv 导出，?format=chart 返回图表配置 JSON）
GET  /api/open/{flow_id}/{version}      # ★ GET 调用（query string = 流程参数）
POST /api/flows/{id}/open-disable       # ★ 下架开放端口（触发路径立即 409，审计 open_disable；调度/Webhook 不受影响）
POST /api/flows/{id}/open-enable        # ★ 恢复开放端口（原 URL 立即可用，无需重新发布；审计 open_enable）
GET  /api/runs                          # 运行历史（?flow_id=&source=&status=&limit=&offset=）
GET  /api/runs/{id}                     # 运行详情（全量运行含 node_outputs：试运行全量帧，其余摘要）
GET  /api/schedules                     # 定时任务列表
POST /api/schedules                     # 创建（flow_id + 已发布 version + 5 段 cron + 参数模板）
PATCH /api/schedules/{id}               # 改名 / 换版本 / 改 cron / 改参数 / 启停
DELETE /api/schedules/{id}              # 删除
POST /api/schedules/{id}/run            # 立即运行一次（同步，不依赖 Celery）
GET  /api/schedules/{id}/runs           # 该任务最近运行（source=schedule）
GET  /api/flows/{id}/export             # 导出 .flow.json 流程包（DSL+字段字典+备注+版本说明）
POST /api/flows/import                  # 导入流程包（multipart file，校验+脱敏+重名加后缀）
POST /api/flows/{id}/share              # 生成只读分享 token（默认 7 天，重发即替换）
GET  /api/flows/{id}/share              # 当前分享状态（仅前缀+有效期）
DELETE /api/flows/{id}/share            # 撤销分享（幂等）
GET  /share/{token}                     # ★ 公开只读视图（无鉴权；数据源引用与敏感键脱敏）
```

## 6. 定时任务（Run 9）

- **模型**：`flow_schedules`（名称 / 流程 / 已发布版本 / 5 段 cron / 参数模板 / 启用 / next_run_at），
  删除流程时级联清理。
- **触发机制**：Celery beat 每 30s 触发 `datasail.schedule_tick`（docker-compose 的 worker 已带 `-B`），
  扫描 `enabled AND next_run_at <= now` 的任务，逐个执行并记录 `flow_runs`（source=schedule），
  无论成败都推进 next_run_at（worker 宕机期间错过的任务只补跑一次，不追债）。
- **cron 时区**：按 Asia/Shanghai 解释（与业务库时区一致）；`next_run_at` 落库为 UTC。
- **参数占位符**：每次运行前深遍历渲染字符串值：
  `{{today}}`（当天 YYYY-MM-DD）、`{{yesterday}}`（前一天）、`{{now}}`（当前时间 ISO）。
  典型用法：每日增量同步 `{"date": "{{yesterday}}"}`。
- **立即运行**：`POST /api/schedules/{id}/run` 同步执行（无需 Celery 也可见效），同样写入运行历史。
- **校验**：cron 必须为 5 段且 croniter 可解析（422）；版本必须已发布；已归档流程不可建任务。
- **执行安全**：与开放端口同一套只读 SQL 校验（sqlguard）与参数绑定，无新增权限面。
