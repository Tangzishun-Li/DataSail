# DataSail 数帆

> **官网**：[website/index.html](website/index.html)（本地预览：`python3 -m http.server` 后访问 `http://localhost:8000`）

面向数据库处理的低代码平台：连接外部数据库，在 React Flow 画布上编排数据流，一键发布为带鉴权的 REST API（类 Dify/Coze 架构思路，核心是**数据流**而非 LLM 编排）。

- 官网：`website/index.html`（随 Run16 落地）
- 源码：[https://github.com/Tangzishun-Li/DataSail](https://github.com/Tangzishun-Li/DataSail)
- 状态：开发迭代中 · 构建 ✅（pytest / tsc / vite build / Playwright 冒烟）· 版本 v1.1.0（版本号单一来源：backend/app/config.py `APP_VERSION`，统一版本口径见 docs/versioning.md）

## 功能矩阵

| 分类 | 已有功能 |
|------|---------|
| **画布编排** | React Flow 可视化画布（深色主题、小地图按节点类型着色、自定义中文缩放控件、触控板手势平移/捏合、鼠标拖拽 + Ctrl 滚轮缩放）；自动分层布局（零重叠、长层折行、按实际渲染尺寸自愈） |
| | 双轨编辑：可视化 / JSON 模式互转；撤销/重做 60 步；未保存提醒；试运行/发布前自动保存 |
| | 流程模板库：空白骨架 / 查询→过滤→输出 / 常量数据演示 + 15 套场景模板（模板选择器） |
| | 节点分组 + 批量操作（框选成组、组内整体移动、复制/删除/对齐）；节点右键菜单（复制/删除/断开全部连线） |
| | 字段字典（字段名→中文备注，随 DSL 持久化）、节点备注多行编辑、试运行中间输出（节点名/行数/字段数 + 画布定位）、调用记录弹窗 |
| | 流程管理：复制 / 归档 / 导入导出 / 只读分享（全局管理弹窗：剩余天数倒计时 + 即将过期高亮 + 一键撤销）/ 版本对比与回滚 / 测试用例集（保存参数与期望输出，一键回归逐行 diff）；流程星标收藏（starred 字段 + 列表置顶排序） |
| | 发布前体检面板：试运行/发布前静态校验（孤立节点/缺参/未连线），错误/警告分级 +「未发现问题 ✓」态（便签节点豁免） |
| | 节点搜索定位：Ctrl/Cmd+F 按名称/类型/数据源过滤，↑↓ 选择 + Enter 居中高亮 |
| | 编辑防抖自动保存：dirty 后 9s 静默落库，失败保持 dirty 并 10s 重试 |
| | 快捷键速查面板：「?」键唤起，内容与代码实际快捷键一一对应 |
| **数据接入** | 数据源管理：MySQL / PostgreSQL / SQLite（密码 Fernet 加密落库）；数据源标签治理（tags 字段，存量库自动补列；列表 chips / 筛选条 + 画布下拉标签展示） |
| | 数据源健康状态：连接测试结果落库（last_tested_at / last_test_ok）+ 列表三态徽标（绿/红/灰） |
| | 文件数据源：CSV / Excel 上传（多 sheet、单元格类型自动识别、属性面板预览） |
| | HTTP 请求节点：调用外部 REST API（URL/请求头/请求体 `{{参数}}` 模板、JSON 自动转数据帧、`data_path` 点分路径提取） |
| | CSV 粘贴即用（无需数据库）；常量数据节点（粘贴 JSON 批量导入） |
| **数据处理** | SQL 查询：`{{name}}` 绑定参数防注入 + sqlparse 只读校验（拦截 DDL/DML/多语句/危险函数）；SQL 节点支持 TTL 结果缓存（相同参数组合在缓存有效期秒内复用，定时/开放端口高频调用不再重复压库） |
| | transform：map / filter / aggregate / dedup / compute / sort / limit |
| | join（INNER/LEFT，重名字段自动加前缀；跨库 JOIN 识别：面板提示左右数据源来源 + 冲突列 `_2` 序号防覆盖）；union（合并/交集/差集）；branch 条件路由（true/false 出边逐条分流） |
| | script 脚本计算（逐条表达式顺序求值，AST 白名单沙箱）；chart 图表节点（引擎聚合 + ECharts 渲染） |
| **开放端口** | 一键发布为 REST API：`/api/open/{flow_id}/{version}`，版本号不可变（新版本不影响旧版本） |
| | API Key 独立鉴权体系：绑定流程作用域、过期时间、每分钟限流（Redis 计数，无 Redis 降级内存）；使用审计（last_used_at 落库 + 列表「最近使用」列，僵尸 Key 一眼可见） |
| | POST / GET / HEAD 三种调用方式；query 参数自动转类型；分页（total/page/page_size）；CSV 导出（`format=csv` 或 `Accept: text/csv`）；流式输出（`?stream=1` 大结果集 chunked 边算边发，超行数上限截断 + meta 提示） |
| | Webhook 公开触发（token 即密钥，运行最新已发布版本）；投递保障（失败指数退避重试 1s/5s/30s + 投递日志 + 全败站内通知 1h 去重）；运行历史入账（open/debug/schedule/webhook 来源，参数只记名称不记值） |
| **运维监控** | 监控页：按天运行量/成功率/平均耗时（近 7/30 天/自定义时间范围）、Top 流程调用量/失败数、来源分布、限流次数；SSE 事件实时刷新（运行完成/失败即时更新，连接断开自动降级 30s 轮询兜底） |
| | 定时任务：5 段 cron（Asia/Shanghai）、Celery beat 每 30s 扫描到期任务、`{{today}}/{{yesterday}}/{{now}}` 占位符、暂停/恢复/立即运行 |
| | 站内通知中心：顶栏铃铛 + 未读红点 + 右侧抽屉列表（定时任务失败重试耗尽、API Key 即将过期/已过期/用量接近上限、Webhook 投递全败 1h 去重），SSE 推送红点即时出现 |
| | 工作台首页（登录默认落地页）：流程/数据源/API Key 数量 + 今日运行次数统计卡、最近运行动态、快捷新建流程 |
| | 运行历史管理：单条删除 / 批量清理（保留最近 N 条，默认 100，二次确认）；运行详情一键导出结果 CSV / JSON（CSV UTF-8 BOM 中文不乱码，JSON `{records, meta}`，超 1 万行截断 + 提示） |
| | 前端请求层健壮性：统一错误分类 toast（500 / 超时 / 502 / 断网）+ GET 自动重试（幂等请求精确 +2，POST 不重试） |
| | 多用户与权限：JWT 登录、资源归属隔离（普通用户仅见自己，越权统一 404）、管理员用户管理（创建/重置密码/禁用，防自锁） |
| | 内置文档页（操作手册 + 思维导图） |
| **桌面端** | Tauri 2 桌面客户端（macOS）：与 Web 版完全同源前端，一键脚本自动拉起后端 |
| | 后端地址三档解析：环境变量 `DATASAIL_API_BASE` → 配置文件 `api_base` → 默认本机 |

## 架构

```text
┌───────────────┐   REST/JSON    ┌─────────────────┐     DSL      ┌──────────────────┐
│  React Flow    │ ────────────▶ │     FastAPI      │ ───────────▶ │  引擎 DSL 执行器    │
│  画布前端       │ ◀──────────── │ （JWT/Key 鉴权、   │ ◀─────────── │ （拓扑排序逐节点执行） │
└───────────────┘               │  限流、版本路由）   │             └──────────────────┘
                                └─────────────────┘                        │
                                        │ ▲                       执行/读取  │
                               SQLAlchemy│ │                                ▼
                                        ▼ │              ┌──────────────────────────┐
                                 SQLite 元数据库            │ 数据源：MySQL/PG/SQLite、    │
                               （流程/Key/运行记录）          │ CSV/Excel/HTTP/常量         │
                                                           │ 执行器：定时任务/Webhook     │
                                                           └──────────────────────────┘
```

- **前端（React Flow 画布）**：可视化编排流程，DSL 与画布双向转换，试运行结果实时回显。
- **后端（FastAPI）**：REST 接口、登录态与 API Key 双重鉴权、限流、版本路由；SQLite 存元数据（流程/Key/运行记录）。
- **引擎（DSL 执行器）**：`nodes + edges` 经拓扑排序逐节点执行，节点间传递统一数据帧 `{schema, records}`；SQL 参数一律走绑定参数，杜绝注入。
- **数据源与执行器**：引擎只面向统一接口读写外部数据（数据库/文件/HTTP），并可由定时任务、Webhook 或开放端口触发。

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

### 方式三：桌面客户端（Tauri）

同一前端打包为桌面 App（Tauri 2，webview 加载 React 构建产物，与 Web 版完全同源），支持 **macOS / Windows / Linux** 三大平台：

**多平台构建总览**

| 平台 | 产物 | 构建环境 |
|------|------|----------|
| macOS | `.app` / `.dmg` | 本机构建（Apple Silicon / Intel 均可） |
| Windows | `.msi` / `.exe`（NSIS） | 需 Windows 机器或虚拟机 |
| Linux | `.deb` / `.AppImage` / `.rpm` | 需 Linux 机器 |

**一键脚本**（推荐）

```bash
bash scripts/build-desktop.sh   # macOS / Linux
scripts/build-desktop.ps1       # Windows（PowerShell 运行）
bash scripts/build-all.sh       # 桌面端 + Docker 镜像全部构建
```

**手动构建**

```bash
cd desktop
npm install
npm run tauri build    # 发布：默认构建 tauri.conf.json 配置的所有平台 targets
npm run tauri dev      # 开发模式：自动起 vite dev server + 应用窗口
```

**快捷脚本**（构建单平台产物，desktop/package.json 已内置）

```bash
cd desktop
npm run build:mac      # macOS：.app + .dmg
npm run build:win      # Windows：.msi + .exe（NSIS）
npm run build:linux    # Linux：.deb + .AppImage + .rpm

# 等价手动命令：npx tauri build --bundles <目标>
npx tauri build --bundles app,dmg           # macOS
npx tauri build --bundles msi,nsis          # Windows
npx tauri build --bundles deb,appimage,rpm  # Linux
```

**各平台前置条件**（均需 Rust 工具链 rustup/cargo + Node 22+）

- **macOS**：Xcode Command Line Tools（`xcode-select --install`）
- **Windows**：Microsoft C++ Build Tools（勾选「使用 C++ 的桌面开发」工作负载）；不需要 WebKit——Tauri 2 在 Windows 使用系统自带的 WebView2。详细步骤见 [docs/build-windows.md](docs/build-windows.md)
- **Linux**：WebKitGTK 4.1 等系统依赖（libwebkit2gtk-4.1-dev / libgtk-3-dev / librsvg2-dev 等），发行版差异详见 [docs/build-linux.md](docs/build-linux.md)

**桌面端启动器**（自动拉起后端 + 打开 App，日常使用只需这一条）

```bash
bash scripts/open-desktop.sh    # macOS / Linux（自动识别平台）
scripts/open-desktop.ps1        # Windows（PowerShell）
```

`scripts/open-desktop.sh` 会先检查 `http://127.0.0.1:8000/api/health`，后端未运行时自动用 `backend/.venv` 启动，再打开对应平台的 App。macOS 构建后也可以直接把 `desktop/src-tauri/target/release/bundle/macos/DataSail.app` 拖到「应用程序」或桌面双击使用。

**Docker 多架构部署**：Docker 镜像支持 **amd64 / arm64 双架构**（NAS 部署友好），用 [scripts/build-docker.sh](scripts/build-docker.sh) 本地构建（`bash scripts/build-docker.sh --arm64` 构建 arm64，`--push` 多架构推送，可用 `REGISTRY` 环境变量覆盖镜像仓库），完整多架构 / QEMU / 飞牛 NAS 部署说明见 [docs/build-docker.md](docs/build-docker.md)。

> **本项目不依赖 CI/CD**：仓库中没有 GitHub Actions 等任何自动化流水线，全部产物由**本地脚本**构建（用户要求，规避 GitHub Actions 免费额度限流）；构建、发布、部署均在本机手动执行。

桌面 App 的后端地址解析优先级：

1. 环境变量 `DATASAIL_API_BASE`（如 `http://192.168.1.10:8000`）
2. 配置文件 `<app_config_dir>/config.json` 的 `api_base` 字段（macOS 为 `~/Library/Application Support/com.datasail.desktop/config.json`）
3. 默认 `http://127.0.0.1:8000`（本机后端）

后端跑在本机或远端（NAS/服务器）均可；桌面端与 Web 端共用全部 API。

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
| `start` | 开始：声明请求参数（名称/类型/必填/默认值），默认值自动注入 SQL 与表达式，试运行自动生成参数表单 |
| `sql_source` | SQL 查询（参数模板 `{{name}}` 绑定参数，防注入；参数来自开始节点或请求体 `input.xxx`）。可开「示例数据」模式：不连库按字段字典生成 N 行确定性假数据（种子=流程+节点，可复现），无库环境也能跑通流程 |
| `http_source` | HTTP 请求：调用外部 REST API（GET/POST/PUT…），URL/请求头/请求体支持 `{{参数}}` 模板，JSON 响应自动转数据帧，`data_path` 点分路径提取 |
| `csv_source` | CSV 数据：粘贴 CSV 文本即成为数据源（无需数据库），支持分隔符/表头配置，单元格自动识别数值类型 |
| `excel_source` | Excel 数据：上传的 .xlsx 文件即成为数据源（多 sheet、类型自动识别） |
| `join` | 表连接：按 key 合并两个上游输出（INNER/LEFT），重名字段自动加前缀 |
| `transform` | map / filter / aggregate / dedup / compute / sort（多字段升降序）/ limit（分页截断） |
| `branch` | 条件路由：出边带 `condition: true/false`，逐条记录分流 |
| `constant` | 常量数据：手工录入一组行，供 join/union 使用（支持粘贴 JSON 批量导入） |
| `union` | 集合运算：多路输入合并 / 交集 / 差集 |
| `script` | 脚本计算：逐条表达式顺序求值，后一条可用前一条结果 |
| `chart` | 图表：引擎聚合 + ECharts 渲染（柱/线/饼），可与数据输出并存 |
| `output` | JSON 响应：字段裁剪 + 重命名 |

> 注：流程建议使用**一个**输出节点；分支两条路径可汇入同一输出节点。

### 开放数据端口

发布流程后生成独立版本号，URL 永不变化（新版本不影响旧版本）。支持三种调用方式：

```bash
# 1) POST：请求体即流程参数
curl -X POST http://localhost:8080/api/open/1/v1 \
  -H "Authorization: Bearer ***" \
  -H "Content-Type: application/json" \
  -d '{"status": "PAID"}'

# 2) GET：query string 即流程参数（JSON 可解析的自动转类型，如 ?ids=["1","2"]）
curl "http://localhost:8080/api/open/1/v1?status=PAID&min_amount=100" \
  -H "Authorization: Bearer ***"

# 3) 分页 + CSV 导出（输出为记录列表时）
curl -X POST "http://localhost:8080/api/open/1/v1?page=2&page_size=20" \
  -H "Authorization: Bearer ***" -d '{"status": "PAID"}'   # meta 返回 total/page/page_size
curl "http://localhost:8080/api/open/1/v1?status=PAID&format=csv" \
  -H "Authorization: Bearer ***" -o orders.csv              # 或 Accept: text/csv
```

**运行历史**：每次开放端口调用与画布试运行都会记录（参数只记名称不记值），
流程编辑器「调用记录」按钮可查看 时间/来源/版本/状态/耗时/行数/错误，限流拒绝与执行失败也入账。

### 定时任务

发布后的流程可配置 cron 周期自动执行（如每日 09:00 同步昨日数据），结果同样写入运行历史：

```bash
# 创建定时任务（5 段 cron，Asia/Shanghai 时区；参数支持占位符）
curl -X POST http://localhost:8080/api/schedules \
  -H "Authorization: Bearer ***" -H "Content-Type: application/json" \
  -d '{
    "name": "每日销量同步",
    "flow_id": 1, "version": "v1",
    "cron": "0 9 * * *",
    "params": {"day": "{{yesterday}}"}
  }'

# 立即运行一次（不等到点，结果入运行历史）
curl -X POST http://localhost:8080/api/schedules/1/run \
  -H "Authorization: Bearer ***"
```

- 触发机制：Celery beat 每 30s 扫描到期任务（`docker compose` 的 worker 已内置 beat；任务支持暂停/恢复）
- 占位符：`{{today}}` / `{{yesterday}}` / `{{now}}` 每次运行前替换（日期口径 Asia/Shanghai），适合增量同步
- 页面：顶部导航「定时任务」— 新建/编辑（cron 快捷预设 + 参数渲染预览）/ 立即运行 / 最近运行 / 暂停 / 删除

## 安全设计

- **SQL 只读**：sqlparse 解析，只允许单条 SELECT，拦截 DDL/DML/多语句/危险函数，保存与执行双重校验
- **多用户隔离**：JWT 登录（禁用账号登录/旧 token 立即失效）；数据源/流程/API Key/定时任务/运行历史/统计均带 owner，普通用户仅可见自己创建的资源（越权统一 404），管理员全量；仅管理员可管理用户（不可自降权/自禁用）
- **API Key 独立体系**：与登录态隔离；支持绑定流程（作用域）、过期时间、每分钟限流（Redis 计数，无 Redis 降级内存）
- **连接信息加密**：数据库密码 Fernet 加密落库
- **表达式沙箱**：transform/branch 的表达式走 AST 白名单求值，禁止属性访问/任意调用

## 文档区

| 文档 | 说明 |
|------|------|
| [docs/design.md](docs/design.md) | 详细设计（已就位） |
| [examples/inventory/README.md](examples/inventory/README.md) | 进销存验证 Demo 说明（已就位） |
| [CHANGELOG.md](CHANGELOG.md) | 变更记录（已就位） |
| [docs/versioning.md](docs/versioning.md) | 版本规范（已就位） |
| [docs/roadmap.md](docs/roadmap.md) | 路线图（含特大级展望，已就位） |
| [docs/update.md](docs/update.md) | 更新说明（已就位） |
| [docs/轨迹日志.md](docs/轨迹日志.md) | 每轮迭代轨迹（发现 → 决策 → 落地） |

## 开发约定

```bash
# 后端测试（注意：需去掉全局 PYTHONPATH，避免撞到其他 venv 的依赖）
cd backend && env -u PYTHONPATH .venv/bin/python -m pytest

# 前端类型检查 + 构建
cd frontend && npx tsc --noEmit && npx vite build

# Playwright 冒烟（真实浏览器全链路，脚本在 scripts/e2e_run*.py，需先启动前后端）
env -u PYTHONPATH .venv/bin/python scripts/e2e_run14.py

# 前端本地开发（vite 8 默认只绑 ::1，需显式指定 127.0.0.1 供 Playwright 连接）
cd frontend && npm run dev -- --host 127.0.0.1
```

验收三层：后端 pytest 全绿 → 前端 tsc + vite build 通过 → Playwright 无头冒烟（0 JS error）。

## 项目结构

```
backend/app/
  engine/        # ★ 执行引擎（核心，无 UI 依赖）
    dsl.py       #   DSL 模型 + 数据帧
    sqlguard.py  #   SQL 只读校验
    nodes.py     #   节点执行器（含安全表达式求值）
    validator.py #   拓扑排序 + 循环检测
    engine.py    #   Engine.run 主入口
  routers/       # auth / datasources / flows / apikeys / open / runs（运行历史）/ schedules（定时任务）/ shares / webhooks / stats / testcases
  scheduler.py   # 定时任务核心：cron 校验 / next_run_at / 参数占位符渲染 / 到期扫描执行
  tasks.py       # Celery 异步任务 + beat 心跳（每 30s 扫描到期定时任务）
frontend/src/
  components/    # NodePalette / FlowCanvas / PropertyPanel / FlowNodeCard / ui（现代化控件库）
  pages/         # Login / Flows / FlowEditor / DataSources / ApiKeys / Docs / Monitor / Schedules / Share / Users
  lib/dsl.ts     # DSL <-> React Flow 互转
  lib/layout.ts  # 分层自动布局（自动化生成流程不重叠）
desktop/         # Tauri 2 桌面客户端壳（加载 frontend 构建产物）
  src-tauri/     # Rust：窗口 + get_api_base/log_msg 命令 + 页面加载诊断
```

## 测试

```bash
cd backend
uv run pytest          # 99 个测试
cd frontend
npm run test:layout    # 布局回归：真实 19 节点链零重叠 / 折行 / 高低混排 / 幂等
```

- 引擎单测：每个节点类型（start/join/sort/limit/union/constant/script）+ 分支路由 + 参数注入 + SQL 注入防护
- 定时任务单测：cron 校验/下次触发计算/占位符渲染/创建/启停/立即运行/到期扫描执行/级联删除
- 集成测试：SQLite 模拟外部库 + httpx 测试客户端，覆盖 登录→数据源→流程→发布→Key→开放端口 全链路
- 前端：`npx tsc --noEmit` + `npx vite build`；Playwright 无头冒烟（双轨编辑/未保存提醒/归档/文档/自动布局，0 JS error）
- 布局保证：节点按拓扑分层排布，列宽/行高用「上一节点实际尺寸 + 间距」累计，任何高低宽窄组合都不重叠；
  长层（>6 同级节点）自动并排折行；打开/JSON 应用/自动整理后还会按**实际渲染尺寸**自愈一次（长 SQL 等撑宽卡片也不会叠）

## 示例流程（新用户第一站）

`examples/` 下每个示例目录是一套自包含的真实业务 Demo：`seed.py` 生成确定性演示库（SQLite），
`flows/*.json` 是可导入平台的流程包（DSL 与当前引擎 schema 对齐，全部经过校验），
`setup_demo.py` 一键搭建 + 端到端验证（登录 → 建数据源 → 建流程 → 试运行 → 发布 → API Key → 开放端口调用）。

| 目录 | 流程包 | 场景 | 覆盖能力 | 前置条件 |
|------|--------|------|----------|----------|
| `examples/inventory` | `flows/stock_query.json` | 进销存-库存查询 | 开始节点参数、SQL 查询、字段计算、表达式过滤（引用参数）、字段裁剪输出 | 需数据源（导入后重选） |
| `examples/inventory` | `flows/stock_alert.json` | 进销存-库存预警 | 参数默认值、条件分支（是/否出边）、双路径合并到单一输出 | 需数据源（导入后重选） |
| `examples/inventory` | `flows/sales_summary.json` | 进销存-销售汇总 | 参数进 SQL 绑定（LIMIT/OFFSET 分页）、排序节点 | 需数据源（导入后重选） |
| `examples/ecommerce` | `flows/ecommerce_analysis.json` | 电商经营分析（18 节点思维链） | 多路 SQL + join ×2 + script 脚本计算 + aggregate + branch 分支 + union 合并 + limit TopN，自动分层布局 | 需数据源（导入后重选） |

### 方式一：导入即用（推荐，零代码）

1. 先准备数据：`cd examples/<目录> && python3 seed.py`（生成 `*.db` 演示库，确定性数据）
2. 登录平台 → 「数据源」页新建 SQLite 数据源，路径选上一步生成的 `*.db`（如 `examples/inventory/inventory.db`）
3. 「流程」页点右上角 **导入** 按钮，选择 `flows/*.json`（任选其一，可多选分次导入）
4. 导入后打开流程：sql_source 节点数据源引用会自动置空（新环境无此引用），在节点属性面板**重新选择**刚建的数据源
5. 点 **试运行** 即可看到结果（流程包内置 `example_run.params` 建议参数，见下表核对行数）

> 流程包即「导出」按钮产物的同构格式（`{name, description, dsl}`），导入时走完整校验 + 敏感字段脱敏；
> 导入后与手搭流程完全一致，可编辑、发布、开放端口调用。

### 方式二：脚本全链路验证（含发布/Key/开放端口）

```bash
cd examples/inventory          # 或 examples/ecommerce
python3 seed.py                # 生成演示库
python3 setup_demo.py          # 登录→建数据源→建流程→试运行→发布→建 Key→开放端口调用→错误 Key 401/越权 403
```

- **进销存验证**：用平台搭建简易进销存（商品/入库/出库 → 库存查询、库存预警、销售汇总），
  含真实业务 SQL 的坑位说明（明细表 JOIN 放大问题）
- **思维链基准（加长版 18 节点）**：「电商经营分析」思维链：订单×商品×用户 → 毛利脚本计算 → 阈值分支 → 双路合并 → TopN，
  横跨 6 层，打开时自动分层布局（不重叠、有条理）——验证自动化生成流程的基准

各示例的预期结果与业务坑位说明见 [examples/inventory/README.md](examples/inventory/README.md) 与 [examples/ecommerce/README.md](examples/ecommerce/README.md)。

### 一键校验全部示例（CI 可复用）

```bash
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/validate_examples.py
```

对 `examples/**/*.json` 逐个：pydantic 解析（schema 兼容）→ validator 拓扑校验 → 引擎真实试运行
（数据源占位符 `datasource_id=-1` 自动映射到示例自带 SQLite 库），并断言 `example_run.expect.min_rows` 行数达标。
新增/修改示例后跑一遍即可防止「示例悄悄过期」。

---

开源许可：[MIT](LICENSE)（如需要更换协议请直接改 LICENSE 文件）。
