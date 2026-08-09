// 内置官方文档：快速开始 / 数据源 / 节点参考 / DSL 双轨 / API 调用 / API Key / 思维链示例
// 左侧固定侧边目录（滚动高亮），窄屏降级为顶部横向胶囊
import { useEffect, useState } from 'react'

const S = {
  code: 'rounded-md border border-[#333338] bg-[#232327] px-1.5 py-0.5 font-mono text-[11px] text-[#86efac]',
  pre: 'overflow-x-auto rounded-md border border-[#333338] bg-[#151517] p-3 font-mono text-[11px] leading-relaxed text-[#a1a1aa]',
  h2: 'mb-2 mt-8 scroll-mt-28 text-[15px] font-bold text-[#e4e4e7]',
  p: 'mb-2 text-[13px] leading-relaxed text-[#a1a1aa]',
}

const SECTIONS = [
  { id: 'sec-quick', no: '01', title: '快速开始', sub: '5 分钟跑通第一个数据端口' },
<<<<<<< HEAD
  { id: 'sec-templates', no: '02', title: '流程模板库', sub: '8 个场景模板 · 一键新建' },
  { id: 'sec-datasource', no: '03', title: '数据源', sub: 'MySQL / PostgreSQL / SQLite' },
  { id: 'sec-nodes', no: '04', title: '节点参考', sub: '9 种节点 · 傻瓜式 + 专业式' },
  { id: 'sec-api', no: '05', title: '发布与开放 API', sub: '版本迭代 · curl 调用 · 错误码' },
  { id: 'sec-apikey', no: '06', title: 'API Key', sub: '作用域 · 过期 · 限流' },
  { id: 'sec-benchmark', no: '07', title: '思维链基准', sub: '18 节点电商经营分析' },
  { id: 'sec-interact', no: '08', title: '编辑体验', sub: '功能区 · 撤销重做 · 手势 · 字段字典' },
  { id: 'sec-share', no: '09', title: '导入导出与分享', sub: '跨环境迁移 · 只读链接' },
=======
  { id: 'sec-datasource', no: '02', title: '数据源', sub: 'MySQL / PostgreSQL / SQLite' },
  { id: 'sec-nodes', no: '03', title: '节点参考', sub: '10 种节点 · 傻瓜式 + 专业式' },
  { id: 'sec-api', no: '04', title: '发布与开放 API', sub: '版本迭代 · curl 调用 · 错误码' },
  { id: 'sec-apikey', no: '05', title: 'API Key', sub: '作用域 · 过期 · 限流' },
  { id: 'sec-benchmark', no: '06', title: '思维链基准', sub: '18 节点电商经营分析' },
  { id: 'sec-interact', no: '07', title: '编辑体验', sub: '功能区 · 撤销重做 · 手势 · 字段字典' },
  { id: 'sec-share', no: '08', title: '导入导出与分享', sub: '跨环境迁移 · 只读链接' },
>>>>>>> data/t_2733bd79-e2-row_number-rank-lag
  { id: 'sec-faq', no: '09', title: '常见问题', sub: '布局 / 保存 / 管理' },
]

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="card mb-3 p-4">
      <div className="mb-2 text-[13px] font-semibold text-[#e4e4e7]">{title}</div>
      <div className="text-[13px] leading-relaxed text-[#a1a1aa]">{children}</div>
    </div>
  )
}

function MindNode({ label, sub, color = '#3b82f6' }: { label: string; sub?: string; color?: string }) {
  return (
    <div className="relative rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5">
      <div className="flex items-center gap-1.5 whitespace-nowrap text-[12px] font-medium text-[#e4e4e7]">
        <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: color }} />
        {label}
      </div>
      {sub && <div className="mt-0.5 whitespace-nowrap text-[10px] text-[#6f6f78]">{sub}</div>}
    </div>
  )
}

/* 思维链思维导图：CSS 树（每层缩进 + 连接线），横排展开 */
function MindMap({ root, children }: { root: React.ReactNode; children: React.ReactNode[] }) {
  return (
    <div className="overflow-x-auto rounded-md border border-[#333338] bg-[#18181b] p-5">
      <div className="flex w-max items-start">
        <div className="flex flex-col items-center justify-center pr-4">{root}</div>
        <div className="space-y-3 border-l-2 border-[#3a3a41] pl-4">
          {children.map((c, i) => (
            <div key={i} className="flex items-start gap-3">
              <div className="mt-3 h-px w-3 bg-[#3a3a41]" />
              <div className="space-y-1.5">{c}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

/* 侧边目录：滚动高亮 + 点击平滑滚动（HashRouter 下不能用 <a href="#">，会触发路由跳转） */
function TocSidebar({ active }: { active: string }) {
  const jump = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  return (
    <aside className="sticky top-6 hidden w-56 shrink-0 lg:block">
      <div className="rounded-lg border border-[#333338] bg-[#1c1c1f] p-3">
        <div className="mb-2 px-1 text-[11px] font-semibold tracking-[0.12em] text-[#6f6f78]">本页目录</div>
        <nav className="space-y-0.5">
          {SECTIONS.map((s) => {
            const isActive = active === s.id
            return (
              <button
                key={s.id}
                type="button"
                onClick={() => jump(s.id)}
                className={`flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-all duration-150 ${
                  isActive ? 'bg-[#3b82f6]/12 text-[#93c5fd]' : 'text-[#a1a1aa] hover:bg-white/[0.04] hover:text-[#e4e4e7]'
                }`}
              >
                <span className={`mt-px font-mono text-[10px] ${isActive ? 'text-[#3b82f6]' : 'text-[#6f6f78]'}`}>{s.no}</span>
                <span className="min-w-0">
                  <span className="block truncate text-[12px] font-medium">{s.title}</span>
                  <span className={`block truncate text-[10px] ${isActive ? 'text-[#6f6f78]' : 'text-[#6f6f78]/80'}`}>{s.sub}</span>
                </span>
              </button>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}

export default function DocsPage() {
  const [active, setActive] = useState(SECTIONS[0].id)

  // 滚动监听：当前视口内的章节高亮
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            setActive(e.target.id)
            break
          }
        }
      },
      { rootMargin: '-20% 0px -60% 0px' },
    )
    for (const s of SECTIONS) {
      const el = document.getElementById(s.id)
      if (el) observer.observe(el)
    }
    return () => observer.disconnect()
  }, [])

  const jump = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })

  return (
    <div className="mx-auto flex max-w-6xl items-start gap-8 px-6 py-6">
      <TocSidebar active={active} />
      <div className="min-w-0 max-w-4xl flex-1">
        <h1 className="text-lg font-bold text-[#e4e4e7]">官方文档</h1>
        <p className="mt-0.5 text-xs text-[#6f6f78]">从数据源到开放 API 的完整指南 · 本页内置，无需联网</p>

        {/* 窄屏顶部目录（横向胶囊） */}
        <div className="mt-3 flex gap-1 overflow-x-auto pb-1 lg:hidden">
          {SECTIONS.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => jump(s.id)}
              className={`shrink-0 rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                active === s.id
                  ? 'border-[#3b82f6]/50 bg-[#3b82f6]/15 text-[#93c5fd]'
                  : 'border-[#333338] bg-[#1c1c1f] text-[#a1a1aa] hover:text-[#e4e4e7]'
              }`}
            >
              {s.no} {s.title}
            </button>
          ))}
        </div>

        {/* 快速开始 */}
        <h2 id="sec-quick" className={S.h2}>1. 快速开始（5 分钟跑通第一个数据端口）</h2>
        <Card title="完整链路">
          <ol className="list-decimal space-y-1 pl-4">
            <li>「数据源」页新增连接（MySQL / PostgreSQL / SQLite），点「测试连接」确认可用。</li>
            <li>「流程」页新建流程，从左侧节点库拖入节点：<span className={S.code}>数据查询</span>（写 SQL）→ <span className={S.code}>数据转换</span>（过滤/聚合）→ <span className={S.code}>输出</span>。</li>
            <li>工具栏点「试运行」查看每个节点的中间输出（debug run）。</li>
            <li>点「发布」生成版本号（v1），并在「API Key」页创建 Key。</li>
            <li>调用开放端口：<span className={S.code}>POST /api/open/&#123;flow_id&#125;/v1</span>，请求头带 Key，请求体即流程参数。</li>
          </ol>
        </Card>
        <Card title="编辑两种模式（傻瓜式 + 专业式）">
          编辑器右上角可切换 <b className="text-[#93c5fd]">可视化 / JSON</b>：
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>可视化</b>：拖节点、连线、属性面板填表单——低代码配置。</li>
            <li><b>JSON</b>：直接编辑 DSL（nodes + edges），可粘贴、批量改、版本化复用；「应用」后自动整理布局。</li>
          </ul>
          两种模式保存的是同一份 DSL，后端保存/执行时做同一套校验，都能跑通。
        </Card>

        {/* 流程模板库 */}
        <h2 id="sec-templates" className={S.h2}>2. 流程模板库（场景一键新建）</h2>
        <Card title="内置 8 个场景模板 + 2 个上手模板">
          <p className={S.p}>
            空画布不知从哪下手？「流程」页右上角点 <b className="text-[#93c5fd]">从模板新建</b>，或在空画布中央点
            <b className="text-[#93c5fd]"> 从场景模板新建</b>，按分类挑选完整流程（含开始参数、SQL 骨架、输出字段与字段字典）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-[13px] leading-relaxed text-[#d4d4d8]">
            <li><b className="text-[#e4e4e7]">销售分析</b>：销售日报（按日汇总）/ 销售汇总（按月+分页）/ 商品 TopN / 订单毛利（成本×数量→毛利率）</li>
            <li><b className="text-[#e4e4e7]">库存管理</b>：库存查询（按分类过滤）/ 库存预警（阈值条件分支双路合并）</li>
            <li><b className="text-[#e4e4e7]">用户分析</b>：用户留存（两月对比 → 留存/新客/未活跃分层）</li>
            <li><b className="text-[#e4e4e7]">对账稽核</b>：数据对账（入库/出库数量金额核对，标记账面异常）</li>
            <li><b className="text-[#e4e4e7]">快速上手</b>：通用查询骨架 / 常量数据演示（无需数据源即可试跑）</li>
          </ul>
        </Card>
        <Card title="数据源绑定与字段匹配">
          <p className={S.p}>
            场景模板的 SQL 节点使用占位数据源，创建时需下拉选择一个数据源（自动替换所有 SQL 节点的
            <span className={S.code}>datasource_id</span>）；还没有数据源时弹窗会给出明确提示并可先跳过、创建后手动配置。
          </p>
          <p className={S.p}>
            模板卡片标注了依赖表（如 <span className={S.code}>orders、products</span>）。若你的库表名/字段与模板不同，
            创建后直接在 SQL 节点中修改即可；每个模板自带字段字典（字段名 → 中文名/业务说明），试运行结果表头与属性面板都会显示。
          </p>
        </Card>

        {/* 数据源 */}
        <h2 id="sec-datasource" className={S.h2}>3. 数据源</h2>
        <Card title="支持的数据库">
          <p className={S.p}>MySQL、PostgreSQL、SQLite。连接密码用 Fernet 加密落库，列表页永不回显。</p>
          <p className={S.p}>
            SQLite 场景（快速体验）：填写 <span className={S.code}>options.path</span>（容器内路径，如 <span className={S.code}>/data/app.db</span>）；
            Docker 部署时挂载卷即可。演示数据可用 <span className={S.code}>examples/inventory/seed.py</span> 生成。
          </p>
        </Card>
        <Card title="只读安全">
          所有 SQL 节点强制只读：保存与执行时解析 SQL，拦截 DDL/DML（INSERT/UPDATE/DELETE/DROP/ALTER 等），
          参数一律用 <span className={S.code}>&#123;&#123;参数名&#125;&#125;</span> 绑定占位符（防注入），参数值来自请求体或「开始」节点。
        </Card>

        {/* 节点参考 */}
<<<<<<< HEAD
        <h2 id="sec-nodes" className={S.h2}>4. 节点参考（10 种）</h2>
=======
        <h2 id="sec-nodes" className={S.h2}>3. 节点参考（10 种）</h2>
>>>>>>> data/t_2733bd79-e2-row_number-rank-lag
        <div className="grid gap-3 sm:grid-cols-2">
          <Card title="开始">
            声明请求参数（名称/类型/必填/默认值/说明）。试运行与开放 API 的表单都由它自动生成；
            参数可直接被 SQL 模板与表达式引用。
          </Card>
          <Card title="数据查询">
            SQL 只读查询，<span className={S.code}>&#123;&#123;name&#125;&#125;</span> 绑定参数（防注入），
            可配置参数映射 <span className={S.code}>{"{ \"status\": \"input.status\" }"}</span>。
            <br />
            <span className="text-[#a1a1aa]">表结构辅助：选中数据源后自动加载「表结构」树（表 → 字段/类型/主键/行数），
            点击字段插入光标处，点 <span className={S.code}>SELECT</span> 一键生成 <span className={S.code}>SELECT * FROM 表</span> 模板。</span>
          </Card>
          <Card title="常量数据">
            手工录入一组数据（字段 + 行），常用于字典表、阈值档位、固定配置，可被连接/集合节点引用。
          </Card>
          <Card title="表连接">
            按 key 合并两个上游输出：内连接 / 左连接；右侧字段可加前缀，重名字段自动加 r_。
          </Card>
          <Card title="集合运算">
            多路输入合并：并集 union（不去重）/ 交集 intersect / 差集 except（以第一路输入为准）。
          </Card>
          <Card title="数据转换">
            七种操作：过滤 / 字段映射 / 聚合 / 去重 / 字段计算 / 排序 / 分页。
          </Card>
          <Card title="脚本计算">
            专业模式：逐条表达式顺序求值，后一条可用前一条的结果（如先算 gross 再算 tax）。
            表达式走 AST 白名单沙箱，禁属性访问与方法调用，与 filter/compute 同一安全模型。
          </Card>
          <Card title="条件分支">
            if/else 路由：连两条出边并在连线属性中分别设「是」「否」。
          </Card>
<<<<<<< HEAD
          <Card title="图表">
            数据处理完直接在画布里出图（对标 DataEase/Tableau 的「数据即视图」）：
            配置图表类型（柱状/折线/饼图）、X 轴分组字段、数值系列（可多系列）与聚合方式
            （求和/平均/计数/最小/最大）。聚合发生在引擎侧（纯数据计算，无 UI 依赖），
            试运行后图表节点卡片下方与结果面板直接渲染图表；发布后开放端口
            <span className={S.code}>?format=chart</span> 返回同样的图表配置 JSON，前端可复用渲染。
=======
          <Card title="窗口函数">
            over() 分区排序：row_number 编号 / rank、dense_rank 排名（并列跳号或不跳号）/
            lag、lead 取前后行（环比）。分区内排序后计算，输出保持原行序并追加一列，
            可配合「数据转换 · 分页」做分组 TopN。
>>>>>>> data/t_2733bd79-e2-row_number-rank-lag
          </Card>
          <Card title="输出">
            最终 JSON 响应：字段裁剪与重命名（空数组 = 全部字段）。
          </Card>
        </div>

        {/* 发布与 API */}
        <h2 id="sec-api" className={S.h2}>5. 发布与开放 API</h2>
        <Card title="版本自然迭代">
          <p className={S.p}>
            每次点「发布」自动迭代版本号：v1 → v2 → v3…，旧版本 URL 永久可用，互不影响（版本隔离）。
            流程卡片与编辑器顶部的绿色徽标显示当前最新版本。
          </p>
        </Card>
        <Card title="调用示例（curl）">
          <pre className={S.pre}>{`# 1) 创建 Key 后得到：ds_live_xxxxxxxxxx
# 2) POST 调用（请求体 = 流程参数）：
curl -X POST http://127.0.0.1:8000/api/open/1/v1 \\\\
  -H "Authorization: Bearer ***" \\\\
  -H "Content-Type: application/json" \\\\
  -d '{"status": "PAID", "min_amount": 100}'

# 3) GET 调用（query string = 流程参数，JSON 可解析的自动转类型）：
curl "http://127.0.0.1:8000/api/open/1/v1?status=PAID&min_amount=100"
# 数组/数字/布尔：?ids=["1","2"]&top_n=10&active=true

# 响应：{"records": [...], "count": N}`}</pre>
        </Card>
        <Card title="OpenAPI 文档与在线调试台">
          <p className={S.p}>
            每个已发布版本自动生成 OpenAPI 3.0 文档（参数 schema 来自开始节点声明，示例值来自参数默认值，
            响应 schema 来自输出节点字段），可直接导入 Postman / 生成 SDK：
          </p>
          <pre className={S.pre}>{`# OpenAPI 文档（API Key 或登录态均可访问，不占限流额度）：
curl http://127.0.0.1:8000/api/open/1/v1/openapi.json \\
  -H "Authorization: Bearer <API Key>"`}</pre>
          <p className={S.p}>
            不想写 curl？「API Key」页每行 Key 有「调试」按钮（或顶部「打开调试台」）：
            参数表单由 openapi.json 自动生成并预填默认值，一键真实调用开放端口，展示
            状态 / 耗时 / 行数 / 响应 JSON，可复制 curl；留空 Key 则用当前登录态调用，下方附调用历史。
          </p>
        </Card>
        <Card title="分页与 CSV 导出">
          <p className={S.p}>
            输出为记录列表时，请求可带 <span className={S.code}>?page=2&amp;page_size=10</span> 分页取数，
            响应 <span className={S.code}>meta</span> 会返回 <span className={S.code}>total / page / page_size</span>，
            当页 <span className={S.code}>count</span> 为实际返回条数。不带分页参数时行为与旧版完全一致。
          </p>
          <pre className={S.pre}>{`# 分页（POST/GET 均可）：
curl -X POST "http://127.0.0.1:8000/api/open/1/v1?page=2&page_size=20" \\
  -H "Authorization: Bearer ***" -d '{"status": "PAID"}'
# → meta: {"total": 137, "page": 2, "page_size": 20}

# CSV 导出（表头 = 输出字段，Excel 可直接打开）：
curl "http://127.0.0.1:8000/api/open/1/v1?status=PAID&format=csv" \\
  -H "Authorization: Bearer ***" -o orders.csv
# 或用请求头：-H "Accept: text/csv"`}</pre>
        </Card>
        <Card title="图表导出（?format=chart）">
          <p className={S.p}>
            流程最终输出为「图表」节点时，请求带 <span className={S.code}>?format=chart</span>
            （POST/GET 均可），响应 <span className={S.code}>result</span> 为图表配置 JSON：
            类型 / X 轴值与系列数值均已按配置聚合好，前端拿到即可直接渲染（如 ECharts），无需再算。
          </p>
          <pre className={S.pre}>{`# 图表配置 JSON（聚合结果，可直接喂给前端图表库）：
curl "http://127.0.0.1:8000/api/open/1/v1?format=chart" \\
  -H "Authorization: Bearer ***"

# → result: {
#     "type": "bar",
#     "x": "city",
#     "x_values": ["Beijing", "Shanghai"],
#     "series": [{"field": "total", "label": "销售额", "values": [2230.0, 300.0]}]
#   }`}</pre>
        </Card>
        <Card title="运行历史（监控）">
          <p className={S.p}>
            每次开放端口调用与画布「试运行」都会写入运行历史（参数只记名称不记值），
            在流程编辑器工具栏点「调用记录」即可查看：时间 / 来源 / 版本 / 状态 / 耗时 / 行数 / 错误，
            限流拒绝与执行失败也会记录，方便排查线上问题。
          </p>
          <p className={S.p}>
            每条成功记录可点「与上次对比」查看两次运行结果的差异：新增（绿）/ 删除（红）/ 修改（黄）逐行高亮，
            顶部汇总「+N / -N / 改 N 行」，用于数据对账与监控数据变化（如昨日销量 vs 今日）；
            结果超过 1 万行或缺少结果快照（失败/限流运行）时仅提供行数与列统计变化汇总。
          </p>
        </Card>
        <Card title="错误码">
          <ul className="list-disc space-y-0.5 pl-4">
            <li><span className={S.code}>401</span> Key 无效或已过期</li>
            <li><span className={S.code}>403</span> Key 作用域不包含该流程</li>
            <li><span className={S.code}>404</span> 流程或版本不存在</li>
            <li><span className={S.code}>429</span> 超过每分钟限流</li>
            <li><span className={S.code}>422</span> 参数校验失败 / SQL 非只读</li>
          </ul>
        </Card>

        {/* API Key */}
        <h2 id="sec-apikey" className={S.h2}>6. API Key</h2>
        <Card title="与登录态完全隔离">
          <p className={S.p}>
            Key 与账号系统独立：调用方不需要账号，只拿 Key 就能调你的数据端口。
            Key 支持：作用域（绑定单个流程）、过期时间、每分钟限流、启停控制。
            Key 明文仅创建时显示一次，库中只存 sha256 哈希。
          </p>
          <p className={S.p}>
            请求头格式：<span className={S.code}>Authorization: Bearer ds_live_xxx</span>（与登录 JWT 同字段，后端按 Key 前缀分流）。
          </p>
        </Card>

        {/* 思维链示例 */}
        <h2 id="sec-benchmark" className={S.h2}>7. 基准验证：加长版数据库思维链（思维导图）</h2>
        <p className={S.p}>
          用一条横跨 6 层、18 节点的「电商经营分析」思维链验证平台能力。节点按依赖分层自动布局，
          任何一层都不重叠——这正是自然语言自动生成流程时要求的「有条理」。
        </p>
        <MindMap
          root={<MindNode label="电商经营分析" sub="思维链根节点" color="#a78bfa" />}
          children={[
            <div key="a">
              <MindNode label="订单明细" sub="数据查询 · 订单表" color="#3b82f6" />
              <MindNode label="按状态过滤" sub="transform · filter" color="#22c55e" />
              <MindNode label="订单月度聚合" sub="transform · aggregate" color="#22c55e" />
            </div>,
            <div key="b">
              <MindNode label="商品目录" sub="数据查询 · 商品表" color="#3b82f6" />
              <MindNode label="类目映射" sub="transform · map" color="#22c55e" />
              <MindNode label="订单 × 商品" sub="join · 商品维度" color="#06b6d4" />
            </div>,
            <div key="c">
              <MindNode label="用户画像" sub="数据查询 · 用户表" color="#3b82f6" />
              <MindNode label="高价值用户" sub="transform · filter" color="#22c55e" />
              <MindNode label="订单 × 用户" sub="join · 用户维度" color="#06b6d4" />
              <MindNode label="毛利与折扣计算" sub="script · 顺序求值" color="#84cc16" />
            </div>,
            <div key="d">
              <MindNode label="销售额分层" sub="transform · aggregate" color="#22c55e" />
              <MindNode label="≥ 阈值？" sub="branch · 条件路由" color="#f59e0b" />
            </div>,
            <div key="e">
              <MindNode label="重点商品清单" sub="是 分支" color="#10b981" />
              <MindNode label="潜力商品清单" sub="否 分支" color="#ef4444" />
              <MindNode label="合并两路" sub="union · 集合运算" color="#14b8a6" />
            </div>,
            <div key="f">
              <MindNode label="按销售额排序" sub="transform · sort" color="#22c55e" />
              <MindNode label="Top N 输出" sub="output · JSON 响应" color="#a78bfa" />
            </div>,
          ]}
        />
        <Card title="用平台搭建该思维链">
          <p className={S.p}>
            1. 建 3 个数据源查询节点（订单 / 商品 / 用户表），各接过滤、聚合、映射。<br />
            2. 两个 join 节点按配置引用上游（订单×商品、订单×用户）。<br />
            3. script 节点顺序计算毛利、折扣后金额；branch 按销售额阈值分「重点/潜力」。<br />
            4. union 合并两路 → sort 排序 → output 输出。<br />
            5. 试运行验证每个节点中间输出 → 发布 v1 → 建 Key 开放给业务方调用。
          </p>
          <p className="mt-1 text-xs text-[#6f6f78]">
            一键示例：<span className={S.code}>examples/ecommerce/seed.py</span>（建表+数据）→ <span className={S.code}>examples/ecommerce/setup_demo.py</span>（建流程+发布+建 Key）
          </p>
        </Card>

        {/* 编辑体验（Run 10：功能区 / 撤销重做 / 手势 / 字段字典） */}
        <h2 id="sec-interact" className={S.h2}>8. 编辑体验</h2>
        <Card title="功能区：工具分类摆放（Office/WPS 风格）">
          <p className={S.p}>
            编辑器顶部按「文件 / 编辑 / 运行 / 视图 / 数据」分类摆放工具，不再把所有按钮堆在一行：
            <span className={S.code}>文件</span>＝保存 / 另存为副本 / 导出 JSON / 归档 / 删除；
            <span className={S.code}>编辑</span>＝撤销 / 重做 / 自动整理 / 删除选中；
            <span className={S.code}>运行</span>＝试运行 / 发布 / 调用记录 / 定时任务；
            <span className={S.code}>视图</span>＝可视化/JSON 模式切换与节点库、属性面板、小地图开关；
            <span className={S.code}>数据</span>＝字段字典 / 数据源管理。
            进入编辑器后顶部导航标签自动隐藏（沉浸式编辑），返回列表或切换页面仍有未保存提醒。
          </p>
        </Card>
        <Card title="撤销 / 重做">
          <p className={S.p}>
            <span className={S.code}>Ctrl/Cmd+Z</span> 撤销、<span className={S.code}>Ctrl/Cmd+Shift+Z</span>（或
            <span className={S.code}>Ctrl/Cmd+Y</span>）重做，也可在「编辑」功能区点按钮。添加节点、连线、
            拖动位置、删除、属性修改均可撤销（最多 60 步）。
          </p>
        </Card>
        <Card title="画布手势（触控板 / 鼠标）">
          <p className={S.p}>
            触控板：<strong className="text-[#e4e4e7]">双指上下左右滑动</strong>＝平移画布（跟手），
            <strong className="text-[#e4e4e7]">双指捏合</strong>＝缩放；
            鼠标：<strong className="text-[#e4e4e7]">按住左键拖动</strong>＝平移，<strong className="text-[#e4e4e7]">Ctrl+滚轮</strong>＝缩放。
            点击右下角<b className="text-[#e4e4e7]">小地图</b>任意位置可直接跳转到对应区域。
          </p>
        </Card>
        <Card title="字段字典（字段太多不糊涂）">
          <p className={S.p}>
            在「数据」功能区打开<b className="text-[#e4e4e7]">字段字典</b>，给每个字段登记中文名/业务含义（如
            <span className={S.code}>order_id</span> → 订单ID）。登记后三处可见：试运行结果<b className="text-[#e4e4e7]">表头</b>直接显示中文名（原文小字在下）、
            画布<b className="text-[#e4e4e7]">属性面板</b>显示当前节点用到的字段备注、节点编辑时底部有「字段字典」入口。
            字典随流程 DSL 一起保存，发布版本同样携带。
          </p>
        </Card>
        <Card title="备注与多行文本">
          <p className={S.p}>
            流程备注栏：鼠标<b className="text-[#e4e4e7]">悬停</b>查看全文，<b className="text-[#e4e4e7]">点击</b>弹出多行编辑框，不占用画布空间。
          </p>
        </Card>

        {/* 导入导出与分享 */}
        <h2 id="sec-share" className={S.h2}>9. 导入导出与分享</h2>
        <Card title="导出 / 导入（跨环境迁移）">
          <p className={S.p}>
            流程列表卡片菜单或编辑器「文件」功能区点<b className="text-[#e4e4e7]">导出</b>，下载 <span className={S.code}>.flow.json</span>
            流程包：内含完整 DSL、<b className="text-[#e4e4e7]">字段字典</b>、<b className="text-[#e4e4e7]">备注</b>与<b className="text-[#e4e4e7]">版本说明</b>。
            在目标环境（如生产服务器）点<b className="text-[#e4e4e7]">导入</b>即可创建新流程：名称冲突自动加后缀，
            数据源引用若目标环境不可见会自动置空（导入后重新选择即可），DSL 完整性在导入时重新校验。
          </p>
        </Card>
        <Card title="只读分享链接（团队复用）">
          <p className={S.p}>
            编辑器「文件」功能区或列表菜单点<b className="text-[#e4e4e7]">分享链接</b>，生成一个<b className="text-[#e4e4e7]">只读</b>链接：
            任何人打开都能查看流程结构（数据源引用与敏感配置自动隐藏），默认 <b className="text-[#e4e4e7]">7 天</b>有效，
            可随时撤销或重新生成（旧链接立即失效）。对方登录后可在分享页点「复制为我的流程」一键导入。
          </p>
        </Card>

        {/* 常见问题 */}
        <h2 id="sec-faq" className={S.h2}>10. 常见问题</h2>
        <Card title="Q：节点位置乱/重叠怎么办？">
          <p className={S.p}>
            打开流程时自动检测重叠并整理；也可点画布右上角「自动整理」按拓扑分层排布（同级节点纵向排布、
            超高自动并排折行，任何节点不重叠）。JSON 导入或加载无坐标的流程时同样会自动整理。
          </p>
        </Card>
        <Card title="Q：没保存就离开会丢吗？">
          <p className={S.p}>不会无声丢失：有未保存修改时，返回/切换页面/关闭窗口都会弹确认提醒。</p>
        </Card>
        <Card title="Q：流程很多怎么管理？">
          <p className={S.p}>流程卡右上角菜单：复制为副本 / 重命名 / 归档 / 删除；筛选支持全部 / 已发布 / 草稿 / 归档。</p>
        </Card>
      </div>
    </div>
  )
}
