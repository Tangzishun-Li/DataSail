#!/bin/bash
# DataSail 收集模块 Phase 1 MVP — 看板卡片创建脚本
# 使用方法：bash docs/iterations/run65-form-collection/setup-kanban.sh
# 前提：DataSail 后端已运行，Hermes kanban 可用

set -euo pipefail
cd /Users/litz/codespace/DataSail

TRACK="docs/iterations/run65-form-collection/01-轨道文本.md"
ARCH="docs/iterations/run65-form-collection/00-完整架构设计.md"
BODY_BASE="【工作约定】独立 worktree 分支；只在本分支提交；环境（venv/命令/端口见轨道文本第二节）；验收标准（pytest/tsc/build 全绿）；完成后 kanban_complete，不 block review-required；不创建自动化任务。

【必读轨道】docs/iterations/run65-form-collection/01-轨道文本.md
【架构参考】docs/iterations/run65-form-collection/00-完整架构设计.md"

echo "=========================================="
echo "  DataSail 收集模块 Phase 1 · 开卡"
echo "=========================================="

# ── P1-1: DB Schema（副工程，最先做） ──
echo ""
echo ">>> P1-1: DB Schema"
P1_1=$(hermes kanban create \
  --title "Run65-P1-1 收集模块 DB Schema（forms×form_shares×form_responses×form_files 四表）" \
  --priority 20 \
  --assign default \
  --body "${BODY_BASE}

【背景】数据收集模块需要 4 张新表存储表单定义、分享配置、回复数据、文件记录。参考 docs/iterations/run65-form-collection/00-完整架构设计.md 第四节。

【需求】
1. 新建 backend/app/models/forms.py（Form/FormShare/FormResponse/FormFile ORM 模型）
2. 在 backend/app/models/__init__.py 中 import 新模型
3. 数据库迁移：Alembic 或手动 CREATE TABLE（参考现有 models 的建表方式）
4. Form.definition JSON 字段存表单字段定义
5. FormShare.token_hash 索引（SHA256 token 查找）
6. FormResponse.answers JSON 字段存回复数据
7. 编写 backend/tests/test_form_models.py（CRUD 测试）

【验收】
- pytest 全绿（含新增测试）
- sqlite3 backend/datasail.db '.tables' 可见 forms/form_shares/form_responses/form_files
- 后端启动不报错（/api/health 200）" 2>&1)
echo "$P1_1"
P1_1_ID=$(echo "$P1_1" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_1_ID=$P1_1_ID"

# ── P1-2: 后端 CRUD ──
echo ""
echo ">>> P1-2: 后端 CRUD API"
P1_2=$(hermes kanban create \
  --title "Run65-P1-2 表单 CRUD API（forms 路由 12 个端点）" \
  --priority 15 \
  --assign default \
  --parents "$P1_1_ID" \
  --body "${BODY_BASE}

【阻塞】等 P1-1 DB Schema 完成后才可开工（依赖 ORM 模型）。

【背景】表单管理需要完整 CRUD：创建/读取/更新/删除/发布/关闭/分享。参考轨道文本第四节 API 契约。

【需求】
1. 新建 backend/app/routers/forms.py（12 个端点，见轨道文本 4.1-4.3）
2. 在 backend/app/main.py 注册路由 app.include_router(forms_router)
3. 表单 CRUD：POST/GET/PUT/DELETE /api/forms
4. 状态流转：publish/close/reopen
5. 分享管理：create/list/revoke share
6. 字段校验：definition JSON Schema 校验
7. 回复查询：list/export
8. 编写 backend/tests/test_forms_api.py

【验收】
- curl 创建表单 → 201
- curl 获取表单 → 200 + 完整 definition
- curl 发布 → 200 + status=published
- pytest 全绿" 2>&1)
echo "$P1_2"
P1_2_ID=$(echo "$P1_2" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_2_ID=$P1_2_ID"

# ── P1-3: 表单填写页 ──
echo ""
echo ">>> P1-3: 前端表单填写页"
P1_3=$(hermes kanban create \
  --title "Run65-P1-3 前端表单填写页（公开链接+响应式渲染）" \
  --priority 12 \
  --assign default \
  --parents "$P1_2_ID" \
  --body "${BODY_BASE}

【阻塞】等 P1-2 完成（需要 GET /form/{token} API）。

【背景】用户通过公开链接填写表单，无需登录。页面需响应式适配手机/桌面。

【需求】
1. 新建 frontend/src/pages/FormFillPage.tsx（公开填写页）
2. 路由：/form/:token → FormFillPage
3. JSON→React 组件渲染器（根据 definition.fields 渲染表单）
4. 支持字段类型：text/textarea/number/date/select/multiselect/radio/checkbox/email/rating
5. 表单验证（必填、类型、范围）
6. 提交 → POST /form/{token}/responses
7. 成功/失败反馈
8. 响应式布局（Tailwind）
9. 路由注册：frontend/src/App.tsx

【验收】
- vite build 0 error
- 手动访问 /form/{token} 可见表单
- 填写并提交可成功" 2>&1)
echo "$P1_3"
P1_3_ID=$(echo "$P1_3" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_3_ID=$P1_3_ID"

# ── P1-4: 回复提交 API ──
echo ""
echo ">>> P1-4: 回复提交 API"
P1_4=$(hermes kanban create \
  --title "Run65-P1-4 回复提交 API（校验+存储+文件上传）" \
  --priority 12 \
  --assign default \
  --parents "$P1_1_ID" \
  --body "${BODY_BASE}

【阻塞】等 P1-1 DB Schema 完成后才可开工。

【背景】表单提交的核心端点：校验字段→存储回复→处理文件。参考轨道文本 4.4-4.5。

【需求】
1. 新建 backend/app/routers/form_public.py（公开端点，无需鉴权）
2. GET /form/{token} — 返回表单定义
3. POST /form/{token}/responses — 提交回复（核心）
4. POST /form/{token}/upload — 文件上传
5. GET /form/{token}/status — 表单状态
6. 字段级校验（类型/必填/范围/正则，根据 definition）
7. 文件上传处理（MIME 校验 + 大小限制 + 存储）
8. 速率限制（防刷单）
9. 在 main.py 注册路由
10. 编写 backend/tests/test_form_public.py

【验收】
- curl 获取表单定义 → 200 + 完整 fields
- curl 提交回复 → 201
- curl 提交缺必填字段 → 400 + 明确错误信息
- pytest 全绿" 2>&1)
echo "$P1_4"
P1_4_ID=$(echo "$P1_4" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_4_ID=$P1_4_ID"

# ── P1-5: form_source 引擎节点 ──
echo ""
echo ">>> P1-5: form_source 引擎节点"
P1_5=$(hermes kanban create \
  --title "Run65-P1-5 form_source 引擎节点（DSL+执行器+引擎注册+属性面板）" \
  --priority 15 \
  --assign default \
  --parents "$P1_1_ID" \
  --body "${BODY_BASE}

【阻塞】等 P1-1 DB Schema 完成后才可开工。

【背景】核心能力：表单回复作为数据源节点，和 csv_source/sql_source 同级。参考轨道文本第二节环境事实 + 完整架构设计第八节。

【需求】
1. backend/app/engine/dsl.py：新增 FormSourceConfig + NodeType 追加 form_source
2. backend/app/engine/nodes/sources.py：新增 execute_form_source() 执行器
   - 查询 form_responses（按 mode 过滤：all/recent/since）
   - 展开 answers JSON → 扁平行 DataFrame
   - 支持 fields 投影、metadata 列、filter 表达式
3. backend/app/engine/engine.py：注册 form_source 分支
4. frontend PropertyPanel.tsx：新增 form_source 属性面板（表单选择器+模式+字段选择）
5. 前端节点类型注册（NODE_META 追加 form_source 图标📋）
6. 编写 backend/tests/test_form_source.py（至少 5 个测试用例）

【验收】
- 在画布拖入 form_source 节点 → 属性面板可选表单
- 试运行 form_source → 输出表单回复数据帧
- pytest 全绿
- tsc/vite build 0 error" 2>&1)
echo "$P1_5"
P1_5_ID=$(echo "$P1_5" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_5_ID=$P1_5_ID"

# ── P1-6: 管理页面 ──
echo ""
echo ">>> P1-6: 管理页面"
P1_6=$(hermes kanban create \
  --title "Run65-P1-6 前端管理页（表单列表+回复查看+统计）" \
  --priority 10 \
  --assign default \
  --parents "$P1_2_ID" \
  --body "${BODY_BASE}

【阻塞】等 P1-2 后端 CRUD 完成。

【背景】管理员查看/管理表单和回复的后台页面。参考完整架构设计第九节。

【需求】
1. frontend/src/pages/FormsPage.tsx（表单列表页）
   - 状态筛选（全部/草稿/已发布/已关闭）
   - 搜索
   - 新建按钮
   - 列表：名称/状态/回复数/创建时间/操作
2. frontend/src/pages/FormResponsesPage.tsx（回复查看页）
   - 回复列表表格（分页）
   - 每字段分布统计（柱状图/饼图，可用简单 HTML bar chart）
   - 导出 CSV 按钮
3. 路由注册 + 导航菜单
4. 风格一致：复用现有 UI 组件（Menu, Modal, toast 等）

【验收】
- vite build 0 error
- /forms 可见列表
- /forms/{id}/responses 可见回复" 2>&1)
echo "$P1_6"
P1_6_ID=$(echo "$P1_6" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_6_ID=$P1_6_ID"

# ── P1-7: 分享机制 ──
echo ""
echo ">>> P1-7: 分享机制"
P1_7=$(hermes kanban create \
  --title "Run65-P1-7 分享机制（token+QR码+链接复制）" \
  --priority 8 \
  --assign default \
  --parents "$P1_2_ID" \
  --body "${BODY_BASE}

【阻塞】等 P1-2 后端 CRUD 完成。

【背景】表单发布后生成公开填写链接和 QR 码。复用 FlowShare 的 token 模式。

【需求】
1. 后端：发布时自动生成 token（SHA256 hash + 前 8 位前缀）
2. 前端 FormShareDialog.tsx：分享弹窗
   - 复制填写链接
   - QR 码显示（qrcode 库，纯前端）
   - 分享链接管理（列表/撤销）
3. 后端 API：POST /api/forms/{id}/share, GET /api/forms/{id}/shares, DELETE
4. 嵌入代码：生成 iframe HTML 片段

【验收】
- 发布表单 → 自动生成分享链接
- 复制链接 → 浏览器访问可填写
- QR 码正确显示
- 撤销分享后链接失效" 2>&1)
echo "$P1_7"
P1_7_ID=$(echo "$P1_7" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "P1_7_ID=$P1_7_ID"

# ── INTEG: 收口 ──
echo ""
echo ">>> INTEG: Phase 1 收口"
ALL_IDS="$P1_1_ID $P1_2_ID $P1_3_ID $P1_4_ID $P1_5_ID $P1_6_ID $P1_7_ID"
for id in $ALL_IDS; do
  PARENTS_FLAG="$PARENTS_FLAG --parent $id"
done

INTEG=$(hermes kanban create \
  --title "INTEG Run65 Phase1 收口（7卡合并+全量回归+轨迹日志）" \
  --priority 2 \
  --assign default \
  --parents $ALL_IDS \
  --body "${BODY_BASE}

【阻塞】等全部 7 张执行卡（P1-1~P1-7）完成后才开工。

【背景】Phase 1 MVP 收口：合并全部分支、全量回归、追加轨迹日志。

【需求】
1. 逐个 git merge data/t_<id>-*，冲突当场解决
2. 全量回归：pytest + tsc + vite build + Playwright 冒烟
3. 清理已合并 data/* 分支（本地 + origin）
4. docs/轨迹日志.md 追加 Run65 Phase1 落地结果
5. push main 到 origin
6. 每张执行卡 comment 确认合并状态

【验收】
- pytest 全绿
- tsc/vite build 0 error
- main 分支包含全部 P1-1~P1-7 功能
- 轨迹日志完整记录" 2>&1)
echo "$INTEG"
INTEG_ID=$(echo "$INTEG" | grep -oP 'id["\x27:]+ ?[\x27"]?(\K[a-f0-9]+)' | head -1)
echo "INTEG_ID=$INTEG_ID"

echo ""
echo "=========================================="
echo "  Phase 1 卡片创建完毕"
echo "=========================================="
echo ""
echo "P1-1 DB Schema:    $P1_1_ID"
echo "P1-2 后端 CRUD:    $P1_2_ID"
echo "P1-3 填写页:       $P1_3_ID"
echo "P1-4 回复提交:     $P1_4_ID"
echo "P1-5 form_source:  $P1_5_ID"
echo "P1-6 管理页:       $P1_6_ID"
echo "P1-7 分享机制:     $P1_7_ID"
echo "INTEG:             $INTEG_ID"
echo ""
echo "依赖关系："
echo "  P1-1 → P1-2, P1-4, P1-5"
echo "  P1-2 → P1-3, P1-6, P1-7"
echo "  ALL  → INTEG"
echo ""
echo "下一步：运行 hermes kanban dispatch 开始自动派发"
