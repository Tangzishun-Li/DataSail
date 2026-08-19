# DataSail 表单/问卷数据收集系统 — 技术架构分析

> 基于对 DataSail 现有代码架构的深入分析（FastAPI + React + Tauri + SQLite），提供完整的表单数据收集模块技术方案。

---

## 一、核心功能模块设计

### 1.1 表单构建器（Form Builder）

**拖拽式编辑器**：在 React 前端实现画布式表单编辑器，复用 DataSail 已有的画布交互模式（拖拽、连线、属性面板）。

**支持的字段类型**：

| 字段类型 | 说明 | 配置项 |
|---------|------|--------|
| `text` | 单行/多行文本 | placeholder, max_length, pattern (正则) |
| `number` | 数字输入 | min, max, step, precision |
| `date` / `datetime` | 日期/时间选择 | min_date, max_date, format |
| `select` | 单选下拉 | options: [{label, value}], searchable |
| `multiselect` | 多选 | options, min_select, max_select |
| `radio` | 单选按钮组 | options |
| `checkbox` | 复选框组 | options, min_check, max_check |
| `file` | 文件上传 | accept (MIME), max_size_mb, max_files |
| `rating` | 评分 | min, max, step |
| `section` | 分节标题（非输入） | title, description |
| `divider` | 分隔线 | — |

**表单定义格式**（JSON Schema DSL）：

```json
{
  "form_id": "survey_2024_q1",
  "title": "客户满意度调查",
  "description": "请花2分钟填写...",
  "fields": [
    {
      "id": "f1",
      "type": "text",
      "label": "您的姓名",
      "required": true,
      "placeholder": "请输入姓名",
      "max_length": 50
    },
    {
      "id": "f2",
      "type": "select",
      "label": "满意度评分",
      "required": true,
      "options": [
        {"label": "非常满意", "value": "5"},
        {"label": "满意", "value": "4"},
        {"label": "一般", "value": "3"},
        {"label": "不满意", "value": "2"},
        {"label": "非常不满意", "value": "1"}
      ]
    },
    {
      "id": "f3",
      "type": "file",
      "label": "上传凭证",
      "accept": ["image/*", "application/pdf"],
      "max_size_mb": 10,
      "max_files": 3
    }
  ],
  "settings": {
    "submit_text": "提交",
    "success_message": "感谢您的填写！",
    "allow_anonymous": true,
    "require_login": false,
    "max_responses": 0,
    "deadline": null
  }
}
```

### 1.2 表单生命周期

```
  draft → published → closed
                ↓
            expired (自动，deadline 到期)
```

| 状态 | 说明 | 可执行操作 |
|------|------|-----------|
| `draft` | 草稿，不可填写 | 编辑、删除、发布 |
| `published` | 已发布，可填写 | 查看回复、暂停、关闭 |
| `closed` | 手动关闭 | 查看回复、重新打开、归档 |
| `expired` | 自动过期 | 查看回复、重新发布 |

### 1.3 表单分享机制

复用 DataSail 已有的 `FlowShare` 模式（token 哈希存储、过期时间、访问码保护）：

- **公开链接**：`/form/{token}` — 任何人可填写
- **QR 码**：前端生成二维码（qrcode.js），指向公开链接
- **嵌入 iframe**：`<iframe src="/form/{token}/embed"></iframe>` — 适配第三方网站
- **访问码保护**：可选，防止未授权访问
- **密码保护**：复用 FlowShare 的 password_hash 机制

### 1.4 回复收集与存储

**实时回复查看**：WebSocket 推送新回复到管理端，类似 DataSail 已有的流程运行状态推送。

**回复统计**：自动计算每个字段的分布（文本字段词频、选择字段占比、文件上传列表等）。

---

## 二、数据库 Schema 设计（SQLite）

基于 DataSail 现有的 SQLAlchemy ORM 模式（参考 `models/__init__.py` 中的 `Flow`、`FlowShare`、`FlowWebhook` 模型）：

### 2.1 核心表

```python
class Form(Base):
    """表单定义表 — 每个表单一行"""
    __tablename__ = "forms"
    
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))          # 表单名称
    title: Mapped[str] = mapped_column(String(256))         # 显示标题
    description: Mapped[str] = mapped_column(Text, default="")
    definition: Mapped[dict] = mapped_column(JSON)           # 完整表单定义 JSON
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft/published/closed/expired
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # 表单设置
    owner_id: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    
    # 关联
    share: Mapped["FormShare | None"] = relationship(...)
    responses: Mapped[list["FormResponse"]] = relationship(...)
    linked_flow_id: Mapped[int | None] = mapped_column(ForeignKey("flows.id"), nullable=True)


class FormShare(Base):
    """表单分享配置 — 复用 FlowShare 的 token 哈希+过期+访问码模式"""
    __tablename__ = "form_shares"
    
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("forms.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    access_code_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_by: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    view_count: Mapped[int] = mapped_column(Integer, default=0)


class FormResponse(Base):
    """表单回复 — 每次提交一行"""
    __tablename__ = "form_responses"
    
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("forms.id"), index=True)
    share_token: Mapped[str | None] = mapped_column(String(128), nullable=True)  # 从哪个分享链接进来
    respondent_ip: Mapped[str] = mapped_column(String(64), default="")
    respondent_info: Mapped[dict] = mapped_column(JSON, default=dict)  # 可选的用户标识
    answers: Mapped[dict] = mapped_column(JSON)          # {field_id: value}
    files: Mapped[dict] = mapped_column(JSON, default=dict)  # {field_id: [file_paths]}
    status: Mapped[str] = mapped_column(String(16), default="submitted")  # submitted/processed/error
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    
    form: Mapped[Form] = relationship(back_populates="responses")


class FormFile(Base):
    """表单文件上传记录 — 文件上传字段的文件元数据"""
    __tablename__ = "form_files"
    
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    response_id: Mapped[int] = mapped_column(ForeignKey("form_responses.id"), index=True)
    field_id: Mapped[str] = mapped_column(String(64))
    original_name: Mapped[str] = mapped_column(String(256))
    stored_path: Mapped[str] = mapped_column(String(512))  # 内部存储路径
    mime_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
```

### 2.2 设计要点

- **回复存储为 JSON**：`answers` 字段用 JSON 存储，避免为每个表单动态建表。SQLite 的 JSON 函数足以做聚合查询。
- **文件上传**：复用 DataSail 已有的文件存储机制（`/files` 端点），`FormFile` 记录元数据。
- **链接到流程**：`Form.linked_flow_id` 建立表单与数据流的绑定关系。

---

## 三、form_source 节点 — 画布集成

### 3.1 新节点类型：`form_source`

这是整个方案的核心——将表单回复作为数据源节点，就像现有的 `csv_source`、`sql_source` 一样。

**DSL 定义**（在 `dsl.py` 中新增）：

```python
NodeType = Literal[
    "start", "sql_source", "join", "transform", "branch", "output",
    "union", "constant", "script", "http_source", "csv_source",
    "excel_source", "note", "chart", "validate", "window", "subflow",
    "notify",
    "form_source",  # ★ 新增：表单数据源
]

class FormSourceConfig(BaseModel):
    """表单数据源节点配置 — 从表单回复中读取数据"""
    form_id: int                                   # 关联的表单 ID
    mode: Literal["all", "recent", "since"] = "all"  # 读取模式
    # all: 全部回复
    # recent: 最近 N 条（配合 limit）
    # since: 指定时间之后的回复（配合 since_timestamp 参数化）
    limit: int = Field(default=10000, ge=0)         # 最大行数
    fields: list[str] = Field(default_factory=list)  # 选择输出字段（空=全部）
    include_metadata: bool = Field(default=True)     # 是否包含 _submitted_at, _ip 等元数据列
    filter: str = ""                                 # 可选过滤表达式（Python，逐行求值）
```

**执行器**（在 `nodes/sources.py` 中新增）：

```python
def execute_form_source(
    cfg: FormSourceConfig,
    form_provider: FormProvider,  # 注入表单数据访问接口
    params: dict[str, Any] = {},
    cancel_check: Callable[[], bool] | None = None,
) -> DataFrame:
    """
    表单数据源执行器：
    1. 从 FormProvider 获取表单回复数据
    2. 按 mode 过滤（all/recent/since）
    3. 按 fields 投影（选择输出列）
    4. 应用 filter 表达式
    5. 返回 DataFrame（与 csv_source 等一致的数据帧）
    """
    form = form_provider.get_form(cfg.form_id)
    if not form:
        raise ValueError(f"表单不存在: {cfg.form_id}")
    
    responses = form_provider.get_responses(
        form_id=cfg.form_id,
        mode=cfg.mode,
        limit=cfg.limit,
        since=params.get("since_timestamp"),
    )
    
    # 将 answers JSON 展开为扁平行
    records = []
    for resp in responses:
        row = {}
        # 展开每个字段的回答
        for field_id, value in resp.answers.items():
            row[field_id] = value
        # 添加元数据列
        if cfg.include_metadata:
            row["_submitted_at"] = resp.created_at.isoformat()
            row["_response_id"] = resp.id
            row["_ip"] = resp.respondent_ip
        records.append(row)
    
    # 字段投影
    if cfg.fields:
        records = [{k: r.get(k) for k in cfg.fields} for r in records]
    
    # 过滤表达式
    if cfg.filter:
        records = [r for r in records if eval(cfg.filter, {"__builtins__": {}}, r)]
    
    return DataFrame.from_records(records)
```

### 3.2 引擎注册

在 `engine.py` 的主执行循环中添加分支：

```python
elif node.type == "form_source":
    effective_params = param_ctx if param_ctx else params
    out = execute_form_source(
        FormSourceConfig(**node.config),
        self.form_provider,  # 新注入的提供者
        effective_params,
    )
```

### 3.3 画布交互

- **节点图标**：📋 表单图标，与 csv_source（📄）、sql_source（🗄️）区分
- **属性面板**：表单选择器（下拉选择已发布的表单）、读取模式配置、字段选择
- **预览**：点击节点可预览表单回复的前 N 行数据（类似 sql_source 的预览功能）

---

## 四、数据流转架构

### 4.1 实时 vs 批量数据摄入

| 模式 | 实现方式 | 适用场景 |
|------|---------|---------|
| **实时** | 新回复提交时触发 Webhook → 自动执行关联流程 | 需要即时处理（通知、校验、入库） |
| **批量** | 定时调度（FlowSchedule）周期性执行 form_source 节点 | 日报、周报、批量分析 |
| **手动** | 用户在画布点击「运行」按钮 | 一次性分析、调试 |

**实时触发流程**：

```
用户提交表单
    ↓
POST /api/forms/{form_id}/responses
    ↓
保存回复到 form_responses 表
    ↓
检查 linked_flow_id 是否存在
    ↓
如果存在 → 触发关联流程运行（携带回复数据作为参数）
```

### 4.2 与现有流程系统的集成点

**零拷贝设计**：表单回复 → `form_source` 节点 → 直接流入 transform/output，无需中间导出/导入步骤。

```
[表单回复] → form_source → [transform: 清洗/聚合] → [output: 导出/存储]
                                    ↓
                              [join: 与 SQL 数据关联]
                                    ↓
                              [branch: 条件路由]
                                    ↓
                           [notify: 推送通知]
```

### 4.3 表单回复作为流程参数

`form_source` 节点支持参数化：

```python
# 用 start 节点参数控制读取范围
{
  "id": "form_input",
  "type": "form_source",
  "config": {
    "form_id": 1,
    "mode": "since",           # 读取指定时间之后的回复
    "fields": ["name", "score", "feedback"],
    "include_metadata": true
  }
}
```

用户可以通过 Webhook 或 API 传入 `since_timestamp` 参数，实现增量处理。

---

## 五、API 设计

### 5.1 表单管理 API（REST）

```
POST   /api/forms                    # 创建表单
GET    /api/forms                    # 列表（分页、筛选）
GET    /api/forms/{id}               # 详情（含字段定义）
PUT    /api/forms/{id}               # 更新表单定义
DELETE /api/forms/{id}               # 删除（软删除）

POST   /api/forms/{id}/publish       # 发布
POST   /api/forms/{id}/close         # 关闭
POST   /api/forms/{id}/reopen        # 重新打开

GET    /api/forms/{id}/responses     # 查看回复列表（分页）
GET    /api/forms/{id}/responses/stats  # 回复统计
DELETE /api/forms/{id}/responses/{rid}  # 删除单条回复

POST   /api/forms/{id}/share         # 创建分享链接
GET    /api/forms/{id}/share         # 查看分享配置
DELETE /api/forms/{id}/share         # 撤销分享

POST   /api/forms/{id}/link-flow     # 绑定数据流程
DELETE /api/forms/{id}/link-flow     # 解绑

POST   /api/forms/{id}/export        # 导出回复（CSV/Excel/JSON）
```

### 5.2 表单填写 API（公开，无需鉴权）

```
GET    /form/{token}                 # 获取表单定义（渲染页面）
POST   /form/{token}/responses       # 提交回复
GET    /form/{token}/status          # 表单状态（已过期？已关闭？）
```

### 5.3 回复提交流程

```python
@router.post("/form/{token}/responses")
async def submit_response(token: str, request: Request):
    # 1. 验证 token（哈希匹配）
    # 2. 检查表单状态（published）
    # 3. 检查过期时间
    # 4. 检查最大回复数
    # 5. 校验回答数据（字段类型、必填、范围）
    # 6. 处理文件上传（如果有）
    # 7. 保存回复
    # 8. 触发关联流程（如果有 linked_flow_id）
    # 9. 返回成功/失败
```

---

## 六、前端架构

### 6.1 新增页面

| 页面 | 路径 | 说明 |
|------|------|------|
| 表单列表 | `/forms` | 管理所有表单，状态筛选 |
| 表单编辑器 | `/forms/{id}/edit` | 拖拽构建表单 |
| 回复查看 | `/forms/{id}/responses` | 实时查看回复、统计图表 |
| 表单填写 | `/form/{token}` | 公开填写页面（无需登录） |
| 嵌入页面 | `/form/{token}/embed` | 精简版填写页面（适配 iframe） |

### 6.2 表单编辑器组件

```
<FormEditor>
  <FieldPalette />        ← 左侧字段类型面板（拖拽源）
  <FormCanvas />          ← 中间画布（拖拽放置、排序）
  <PropertyPanel />       ← 右侧属性面板（配置选中字段）
</FormEditor>
```

### 6.3 技术选型

- **拖拽库**：`@dnd-kit/core`（轻量、React 18 兼容）
- **表单渲染**：自研轻量渲染器（JSON → React 组件），避免引入 formily/Formily 等重型库
- **文件上传**：复用 DataSail 已有的 `/files` 端点 + 拖拽上传组件
- **QR 码生成**：`qrcode` 库（纯前端，无需服务端）

---

## 七、竞品差异化分析

### 7.1 与独立表单工具的对比

| 维度 | 独立表单工具（Google Forms / 问卷星） | DataSail 表单模块 |
|------|--------------------------------------|-------------------|
| 数据导出 | 手动导出 CSV → 手动导入数据平台 | **零拷贝**：回复直接流入数据流 |
| 数据清洗 | 无内置，需第三方工具 | **内置 transform 节点**：自动清洗 |
| 与其他数据源关联 | 需手动 JOIN（Excel/SQL） | **原生 join 节点**：表单数据与数据库实时关联 |
| 自动化处理 | 需 Zapier/n8n 等外部工具 | **内置流程引擎**：条件路由、聚合、通知一体化 |
| 定时分析 | 无（需手动操作） | **定时调度**：自动周期性分析表单数据 |
| 数据可视化 | 基础图表 | **chart 节点**：丰富可视化 + 开放端口 API |

### 7.2 核心价值主张

> **"从收集到分析，零摩擦"**
> 
> 用户不需要：收集数据 → 导出 CSV → 导入数据平台 → 清洗 → 分析
> 
> 只需要：创建表单 → 分享 → 收集 → 数据自动流入流水线

### 7.3 独特场景

1. **客户反馈实时处理**：表单回复 → transform（情感分析）→ branch（正面/负面）→ notify（通知客服）
2. **进销存数据补录**：门店员工通过表单录入线下销售 → form_source → 与线上订单 join → 统一报表
3. **质量巡检**：巡检员手机填写表单 → 实时触发流程 → 超标自动告警
4. **问卷数据分析**：表单收集 → transform（聚合统计）→ chart（可视化）→ output（导出报告）

---

## 八、实现路线图

### Phase 1：MVP（2-3 周）

| 任务 | 工作量 | 说明 |
|------|--------|------|
| 数据库模型（Form/FormShare/FormResponse） | 2天 | 参考 Flow/FlowShare 模式 |
| 表单 CRUD API | 2天 | 后端路由 |
| 表单填写页面（纯前端渲染） | 3天 | JSON → React 组件 |
| 回复提交 API + 校验 | 2天 | 含文件上传 |
| form_source 引擎节点 | 2天 | dsl.py + sources.py + engine.py |
| 表单管理页面（列表+编辑） | 3天 | 前端页面 |
| 回复查看页面 | 2天 | 列表 + 基础统计 |

### Phase 2：增强（2 周）

| 任务 | 说明 |
|------|------|
| 拖拽式表单编辑器 | 完整的表单构建体验 |
| 实时回复推送（WebSocket） | 管理端实时看到新回复 |
| 表单与流程绑定 UI | 画布中配置 form_source 节点 |
| 分享链接 + QR 码 | 完整分享体验 |
| 回复导出（CSV/Excel） | 数据导出功能 |

### Phase 3：高级特性（持续迭代）

| 任务 | 说明 |
|------|------|
| 表单模板 | 预设模板（满意度调查、报名表、反馈表） |
| 条件逻辑 | 根据前序回答动态显示/隐藏字段 |
| 多语言支持 | 表单内容国际化 |
| 回复分析仪表盘 | 内置图表统计 |
| Webhook 回调 | 新回复时通知外部系统 |

---

## 九、技术风险与缓解

| 风险 | 缓解措施 |
|------|---------|
| SQLite JSON 查询性能 | 回复量大时建议 form_source 定期导出到独立表；或迁移到 PostgreSQL |
| 文件上传存储压力 | 复用现有 `/files` 端点的存储策略，限制文件大小和数量 |
| 表单定义 JSON 复杂度 | 使用 JSON Schema 校验，前端编辑器保证生成合法 JSON |
| 表单填写的并发 | SQLite WAL 模式 + 应用层乐观锁（回复数检查） |
| 安全性（XSS/注入） | 表单定义 JSON 白名单校验，回复内容转义渲染 |

---

## 十、总结

DataSail 的表单数据收集模块的核心差异化在于：**表单回复直接成为数据管道的一等公民**。通过新增 `form_source` 节点类型，表单数据与 SQL 数据、CSV 文件、API 数据在同一套可视化流水线中无缝流转，用户无需经历「收集 → 导出 → 导入 → 清洗 → 分析」的繁琐流程。

技术实现上，充分复用 DataSail 现有的架构模式（ORM 模型、token 分享、引擎节点注册、属性面板），新增代码量可控，且与现有系统高度一致。
