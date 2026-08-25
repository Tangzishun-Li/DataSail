# DataSail 数帆

> 面向数据库处理的低代码平台：连接外部数据库，在 React Flow 画布上编排数据流，一键发布为带鉴权的 REST API。
> 支持 **Web / 桌面端(Tauri) / 手机端(RN)** 三端同一后端，组织级多用户协作。

[![版本](https://img.shields.io/badge/version-1.5.0-blue)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-yellow.svg)](https://www.python.org/)
[![Node 22+](https://img.shields.io/badge/Node-22+-brightgreen.svg)](https://nodejs.org/)

<p align="center">
  <img src="docs/assets/canvas-flow-editor.png" width="720" alt="React Flow 流程画布">
</p>

<p align="center">
  <img src="docs/assets/orgspace.png" width="720" alt="组织空间"> &nbsp;
  <img src="docs/assets/monitor.png" width="720" alt="运维监控"> &nbsp;
  <img src="docs/assets/forms.png" width="720" alt="收集模块">
</p>

## 功能速览

| 分类 | 核心能力 |
|------|---------|
| **画布编排** | React Flow 可视化画布（深色主题、自动分层布局、60 步撤销/重做）；试运行实时回显；流程模板库 + 导入导出；测试用例集一键回归 |
| **数据接入** | MySQL / PostgreSQL / SQLite；CSV / Excel 上传；HTTP 请求节点；粘贴 CSV 即用 |
| **数据处理** | SQL 查询（绑定参数防注入 + TTL 缓存）；transform / join / union / branch / script / chart |
| **开放端口** | 一键发布为 REST API（版本不可变）；API Key 独立鉴权 + 限流；Webhook 公开触发；运行历史全量记录 |
| **运维监控** | 按天运行量 / 成功率 / 耗时趋势；Top 流程；来源分布；30s 自动刷新 |
| **定时任务** | 5 段 cron（Asia/Shanghai）；`{{today}}/{{yesterday}}/{{now}}` 占位符；暂停/恢复/立即运行 |
| **组织空间** | 创建组织 + 四角色体系（owner/admin/editor/viewer）；成员管理 + 邀请链接/二维码；改动记录全量留痕 |
| **收集模块** | 表单模板市场 / 一键克隆 / 使用统计 / 回收站；表单填写/审批/部门统计/外部映射 |
| **桌面端** | Tauri 2 桌面客户端（macOS/Windows/Linux）；后端自愈 + 代理劫持修复；自动拉起后端 |
| **安全设计** | SQL 只读校验；JWT 登录 + 多用户隔离；API Key 作用域 + 限流；Fernet 密码加密；AST 表达式沙箱 |

## 快速开始

### Docker Compose（推荐）

```bash
cp .env.example .env
docker compose up --build
# 前端: http://localhost:8080  默认账号 admin / admin123
```

### 本地开发

```bash
# 后端（Python 3.12）
cd backend && uv venv .venv --python 3.12 && uv pip install -e .
uv run uvicorn app.main:app --reload --port 8000

# 前端（Node 22+）
cd frontend && npm install && npm run dev
# → http://localhost:5173  /api 代理到 8000
```

### 桌面客户端

```bash
bash scripts/build-desktop.sh          # macOS / Linux
scripts/build-desktop.ps1              # Windows (PowerShell)
```

详见 [多平台构建文档](docs/build-desktop.md)（前置条件 / 手动构建 / 快捷脚本 / Docker 多架构）。

## 架构

<p align="center"><img src="docs/assets/architecture.svg" width="720" alt="DataSail 架构图"></p>

## 开发验证

```bash
cd backend && env -u PYTHONPATH .venv/bin/python -m pytest   # 后端测试
cd frontend && npx tsc -b && npx vite build                   # 类型检查 + 构建
```

验收三层：后端 pytest 全绿 → 前端 tsc + vite build 通过 → Playwright 无头冒烟（0 JS error）。
截图脚本：`env -u PYTHONPATH .venv/bin/python scripts/screenshot_readme.py`（自动登录+截 4 张图）。

## 文档

| 文档 | 说明 |
|------|------|
| [CHANGELOG.md](CHANGELOG.md) | 变更记录（v1.5.0 含双 1.4.0 公案） |
| [docs/versioning.md](docs/versioning.md) | 版本规范（单一来源约定） |
| [docs/roadmap.md](docs/roadmap.md) | 路线图 |
| [docs/design.md](docs/design.md) | 详细设计 |
| [docs/build-desktop.md](docs/build-desktop.md) | 多平台桌面构建 |
| [examples/inventory/README.md](examples/inventory/README.md) | 进销存验证 Demo |

---

开源许可：[MIT](LICENSE)
