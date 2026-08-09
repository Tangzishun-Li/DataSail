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

**快捷脚本**（构建单平台产物；若 desktop/package.json 尚未添加 `build:mac` 等脚本，用下方等价命令，以实际 package.json 为准）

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

**Docker 多架构部署**：Docker 镜像支持 **amd64 / arm64 双架构**（NAS 部署友好），构建与推送步骤见 [docs/build-docker.md](docs/build-docker.md)。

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
| `sql_source` | SQL 查询（参数模板 `{{name}}` 绑定参数，防注入；参数来自开始节点或请求体 `input.xxx`） |
| `http_source` | HTTP 请求：调用外部 REST API（GET/POST/PUT…），URL/请求头/请求体支持 `{{参数}}` 模板，JSON 响应自动转数据帧，`data_path` 点分路径提取 |
| `csv_source` | CSV 数据：粘贴 CSV 文本即成为数据源（无需数据库），支持分隔符/表头配置，单元格自动识别数值类型 |
| `join` | 表连接：按 key 合并两个上游输出（INNER/LEFT），重名字段自动加前缀 |
| `transform` | map / filter / aggregate / dedup / compute / sort（多字段升降序）/ limit（分页截断） |
| `branch` | 条件路由：出边带 `condition: true/false`，逐条记录分流 |
| `constant` | 常量数据：手工录入一组行，供 join/union 使用（支持粘贴 JSON 批量导入） |
| `union` | 集合运算：多路输入合并 / 交集 / 差集 |
| `script` | 脚本计算：逐条表达式顺序求值，后一条可用前一条结果 |
| `output` | JSON 响应：字段裁剪 + 重命名 |

> 注：流程建议使用**一个**输出节点；分支两条路径可汇入同一输出节点。

### 开放数据端口

发布流程后生成独立版本号，URL 永不变化（新版本不影响旧版本）。支持三种调用方式：

```bash
# 1) POST：请求体即流程参数
curl -X POST http://localhost:8080/api/open/1/v1 \
  -H "Authorization: Bearer <Key>" \
  -H "Content-Type: application/json" \
  -d '{"status": "PAID"}'

# 2) GET：query string 即流程参数（JSON 可解析的自动转类型，如 ?ids=["1","2"]）
curl "http://localhost:8080/api/open/1/v1?status=PAID&min_amount=100" \
  -H "Authorization: Bearer <Key>"

# 3) 分页 + CSV 导出（输出为记录列表时）
curl -X POST "http://localhost:8080/api/open/1/v1?page=2&page_size=20" \
  -H "Authorization: Bearer <Key>" -d '{"status": "PAID"}'   # meta 返回 total/page/page_size
curl "http://localhost:8080/api/open/1/v1?status=PAID&format=csv" \
  -H "Authorization: Bearer <Key>" -o orders.csv              # 或 Accept: text/csv
```

**运行历史**：每次开放端口调用与画布试运行都会记录（参数只记名称不记值），
流程编辑器「调用记录」按钮可查看 时间/来源/版本/状态/耗时/行数/错误，限流拒绝与执行失败也入账。

### 定时任务

发布后的流程可配置 cron 周期自动执行（如每日 09:00 同步昨日数据），结果同样写入运行历史：

```bash
# 创建定时任务（5 段 cron，Asia/Shanghai 时区；参数支持占位符）
curl -X POST http://localhost:8080/api/schedules \
  -H "Authorization: Bearer <登录token>" -H "Content-Type: application/json" \
  -d '{
    "name": "每日销量同步",
    "flow_id": 1, "version": "v1",
    "cron": "0 9 * * *",
    "params": {"day": "{{yesterday}}"}
  }'

# 立即运行一次（不等到点，结果入运行历史）
curl -X POST http://localhost:8080/api/schedules/1/run \
  -H "Authorization: Bearer <登录token>"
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

## 项目结构

```
backend/app/
  engine/        # ★ 执行引擎（核心，无 UI 依赖）
    dsl.py       #   DSL 模型 + 数据帧
    sqlguard.py  #   SQL 只读校验
    nodes.py     #   节点执行器（含安全表达式求值）
    validator.py #   拓扑排序 + 循环检测
    engine.py    #   Engine.run 主入口
  routers/       # auth / datasources / flows / apikeys / open / runs（运行历史）/ schedules（定时任务）
  scheduler.py   # 定时任务核心：cron 校验 / next_run_at / 参数占位符渲染 / 到期扫描执行
  tasks.py       # Celery 异步任务 + beat 心跳（每 30s 扫描到期定时任务）
frontend/src/
  components/    # NodePalette / FlowCanvas / PropertyPanel / FlowNodeCard / ui（现代化控件库）
  pages/         # Login / Flows / FlowEditor / DataSources / ApiKeys / Docs（内置文档）
  lib/dsl.ts     # DSL <-> React Flow 互转
  lib/layout.ts  # 分层自动布局（自动化生成流程不重叠）
desktop/         # Tauri 2 桌面客户端壳（加载 frontend 构建产物）
  src-tauri/     # Rust：窗口 + get_api_base/log_msg 命令 + 页面加载诊断
```

详细设计见 [docs/design.md](docs/design.md)。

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

## 进销存验证 Demo

用平台搭建简易进销存（商品/入库/出库 → 库存查询、库存预警、销售汇总），
含真实业务 SQL 的坑位说明（明细表 JOIN 放大问题）。一键运行：

```bash
cd examples/inventory
python3 seed.py              # 生成演示库
python3 setup_demo.py        # 自动搭建 3 个流程 + 发布 + 开放端口调用验证
```

详见 [examples/inventory/README.md](examples/inventory/README.md)。

## 思维链基准 Demo（加长版 18 节点）

「电商经营分析」思维链：订单×商品×用户 → 毛利脚本计算 → 阈值分支 → 双路合并 → TopN，
横跨 6 层，打开时自动分层布局（不重叠、有条理）——验证自动化生成流程的基准：

```bash
cd examples/ecommerce
python3 seed.py              # 生成演示库（20 商品 / 12 用户 / 220 订单）
python3 setup_demo.py        # 搭建 18 节点长链 + 试运行 + 发布 v1/v2 + 开放端口调用
```

对应思维导图见 App 内「文档」页第 6 节。

## 阶段状态

| 阶段 | 内容 | 状态 |
|------|------|------|
| 1 | 执行引擎 + DSL + 单测 | ✅ |
| 2 | API 发布层（Key/限流/版本路由）+ Celery | ✅ |
| 3 | React Flow 画布 | ✅ |
| 4 | 数据源管理 UI + debug run | ✅ |
| 5 | 桌面客户端（Tauri 壳，与 Web 同前端） | ✅ |
| 6 | UI 成熟化（深色主题/去 emoji）+ 新节点（start/join/sort/limit）+ 进销存验证 | ✅ |
| 7 | 操作/UI 优化：现代化下拉、双轨编辑（可视化/JSON）、未保存提醒、流程操作（复制/归档）、内置文档、自动布局、新节点（union/constant/script）、思维链基准 | ✅ |
| 8 | 开放数据端口增强：GET 调用（query 参数自动转类型）、分页（total/page/page_size）、CSV 导出（Accept/format）、运行历史（open/debug 记录 + 编辑器「调用记录」弹窗 + 级联清理） | ✅ |
| 9 | 定时任务：cron 周期执行已发布流程（Celery beat 30s 心跳 + 立即运行 + 暂停/恢复 + 参数占位符 {{today}}/{{yesterday}}/{{now}} + 运行历史 source=schedule + 管理页） | ✅ |
| 10 | 运行监控图表：统计 API（按天运行量/成功率/平均耗时，近 7/30 天；Top 流程调用量/失败数；来源分布 open/debug/schedule；限流次数）+「监控」页（CSS 自绘图表、30s 自动刷新）+ 监控 E2E 冒烟 | ✅ |
| 10 | 多用户权限：用户管理（管理员创建用户/重置密码/禁用/角色，防自锁）、资源归属隔离（数据源/流程/API Key/定时任务/运行历史/统计按 owner 隔离——普通用户仅见自己、管理员全量，越权统一 404）、存量库自动迁移补列 + owner 回填、前端用户管理页 + 登录态提示（顶栏用户名/角色徽标、401 自动登出） | ✅ |
| 11 | 编辑体验大改（12 条反馈逐项落地）：Office/WPS 风格功能区（文件/编辑/运行/视图/数据分类工具条）、沉浸式编辑（画布内隐藏全局 TAB，防误点丢编辑）、撤销/重做（Ctrl/Cmd+Z、Ctrl/Cmd+Shift+Z、Ctrl+Y + 功能区按钮，60 步历史）、触控板手势（双指滑动平移跟手、捏合缩放；鼠标拖拽平移、Ctrl+滚轮缩放）、小地图点击跳转、字段字典（字段名→中文备注，试运行结果表头/画布属性面板/节点编辑三处可见，随 DSL 持久化）、备注点击弹出多行编辑+悬停全文、页面不随侧栏高度滚动（面板各自滚动）、试运行参数说明 tooltip、节点计数浮标去掉冗长操作提示、调用记录验证真实落库 | ✅ |
| 12 | 画布体验大改（分诊 12 项）：新建流程自动带「开始」节点 + 后端允许空 DSL 创建（「至少一个节点」校验推迟到发布/试运行，主路径不再 422）；模板创建（空白/查询→过滤→输出骨架/常量数据演示）+ 空画布引导浮层；复制端口死链修复（统一用运行时 API base，桌面端/版本下拉均复制真实调用地址）；打开长流程不再蚂蚁字（fitView 最小缩放 0.5 + 打开定位「开始」节点 + 视口记忆 localStorage 按流程恢复）；节点卡片显示名（join 显示「订单明细 + 商品目录」、SQL 显示数据源名称，不再泄漏 n4/#5 内部 ID）；试运行中间输出显示节点名+类型色点+行数/字段数，点击「定位」高亮画布节点并居中；浮点噪声格式化（千分位+最多 6 位小数）；节点右键菜单（复制/删除/断开全部连线）；隐藏 React Flow 水印 + 自定义中文缩放控件 + 小地图按节点类型着色；运行前自动保存（试运行/发布前未保存先落库） | ✅ |

二期规划：插件市场、资源分享/分配协作。
