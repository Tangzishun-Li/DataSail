# DataSail 数帆

面向数据库处理的低代码平台 MVP（类似 Dify/Coze 的架构思路，核心是**数据流**而非 LLM 编排）：

1. **连接外部数据库** — MySQL / PostgreSQL / SQLite（密码 Fernet 加密存储）
2. **可视化流程编排** — React Flow 画布：查询 → 过滤 → 聚合 → 转换 → 输出
3. **一键发布为 REST API** — 独立 API Key 鉴权、作用域、过期、限流、版本管理

## 快速开始

### 方式一：Docker Compose（推荐）

```bash
cp .env.example .env
docker compose up --build
# 前端: http://localhost:8080  （默认账号 admin / admin123）
```

### 方式二：本地开发

后端（Python 3.12）：

```bash
cd backend
uv venv .venv --python 3.12
uv pip install -e .
uv run uvicorn app.main:app --reload --port 8000
# 测试: uv run pytest
```

前端（Node 22+）：

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173，/api 代理到 8000
```

## 核心概念

### DSL：流程 = nodes + edges

```json
{
  "nodes": [
    {"id": "n1", "type": "sql_source", "config": {
      "datasource_id": 1,
      "sql": "SELECT user_id, amount FROM orders WHERE status = '{{status}}'",
      "params": {"status": "input.status"}
    }},
    {"id": "n2", "type": "transform", "config": {
      "operation": "filter", "rules": [{"expr": "amount >= 100"}]
    }},
    {"id": "n3", "type": "output", "config": {
      "fields": [{"field": "user_id", "as": "userId"}]
    }}
  ],
  "edges": [
    {"id": "e1", "source": "n1", "target": "n2"},
    {"id": "e2", "source": "n2", "target": "n3"}
  ]
}
```

引擎按拓扑序逐节点执行，节点间传递统一数据帧 `{schema, records}`。SQL 参数 `{{name}}` 一律走绑定参数，杜绝注入。

### 节点类型

| 类型 | 作用 |
|------|------|
| `sql_source` | SQL 查询（参数模板，参数来自 API 请求体 `input.xxx`） |
| `transform` | map（字段映射/重命名/转型）/ filter / aggregate（分组聚合）/ dedup / compute（字段计算） |
| `branch` | 条件路由：出边带 `condition: true/false`，逐条记录分流 |
| `output` | JSON 响应：字段裁剪 + 重命名 |

### 开放数据端口

发布流程后生成独立版本号，URL 永不变化（新版本不影响旧版本）：

```bash
curl -X POST http://localhost:8080/api/open/1/v1 \
  -H "Authorization: Bearer ds_xxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{"status": "PAID"}'
```

## 安全设计

- **SQL 只读**：sqlparse 解析，只允许单条 SELECT，拦截 DDL/DML/多语句/危险函数，保存与执行双重校验
- **API Key 独立体系**：与登录态隔离；支持绑定流程（作用域）、过期时间、每分钟限流（Redis 计数，无 Redis 降级内存）
- **连接信息加密**：数据库密码 Fernet 加密落库
- **表达式沙箱**：transform/branch 的表达式走 AST 白名单求值，禁止属性访问/任意调用

## 项目结构

```
backend/app/
  engine/        # ★ 执行引擎（核心，无 UI 依赖）
    dsl.py       #   DSL 模型 + 数据帧
    sqlguard.py  #   SQL 只读校验
    nodes.py     #   节点执行器（含安全表达式求值）
    validator.py #   拓扑排序 + 循环检测
    engine.py    #   Engine.run 主入口
  routers/       # auth / datasources / flows / apikeys / open
  tasks.py       # Celery 异步任务
frontend/src/
  components/    # NodePalette / FlowCanvas / PropertyPanel / FlowNodeCard
  pages/         # Login / Flows / FlowEditor / DataSources / ApiKeys
  lib/dsl.ts     # DSL <-> React Flow 互转
```

详细设计见 [docs/design.md](docs/design.md)。

## 测试

```bash
cd backend
uv run pytest          # 54 个测试
```

- 引擎单测：每个节点类型 + 分支路由 + 参数注入 + SQL 注入防护
- 集成测试：SQLite 模拟外部库 + httpx 测试客户端，覆盖 登录→数据源→流程→发布→Key→开放端口 全链路

## 阶段状态

| 阶段 | 内容 | 状态 |
|------|------|------|
| 1 | 执行引擎 + DSL + 单测 | ✅ |
| 2 | API 发布层（Key/限流/版本路由）+ Celery | ✅ |
| 3 | React Flow 画布 | ✅ |
| 4 | 数据源管理 UI + debug run | ✅ |

二期规划：多用户权限、运行监控、插件市场、定时任务。
