# DataSail 界面图册

从门店订单开始，沿着导入、修正、汇总和发布看一遍 DataSail。所有画面均取自本地运行的 Web 版，账号、门店和订单均为虚构。点任一缩略图可以打开原图。

[首日导入 MP4](assets/datasail-import.mp4) · [次日换表 MP4](assets/datasail-reuse.mp4) · [定位错误 MP4](assets/datasail-repair.mp4) · [库存预警 MP4](assets/datasail-inventory.mp4) · [首日订单](../examples/quickstart/store-orders.csv) · [次日订单](../examples/quickstart/store-orders-next.csv) · [使用说明](../README.md)

![从上传 Excel 到点击苹果汇总值查看两笔销售明细的实际操作](assets/datasail-import.gif)

## 取景目录

[项目介绍与图文指南（5）](#项目介绍与图文指南) · [门店补货与采购日报（12）](#门店补货与采购日报) · [开始工作（8）](#开始工作) · [把自己的订单送进画布（5）](#把自己的订单送进画布) · [原表定位与批量修正（7）](#原表定位与批量修正) · [在画布上追到明细（9）](#在画布上追到明细) · [第二天换表（8）](#第二天换表) · [发布与运行（5）](#发布与运行) · [收集门店补货需求（8）](#收集门店补货需求) · [审批、归档与集成（8）](#审批归档与集成) · [团队、帮助与管理（10）](#团队帮助与管理) · [手机宽度的网页（5）](#手机宽度的网页)

## 项目介绍与图文指南

从介绍页的苹果销售额展开两笔订单。把首笔苹果从 120 件调到 100 件，苹果合计就从 630 变为 560 元。切到次日或重置后可以继续试。点 **产品文档** 进入 14 章图文指南，搜索「原表」，切换排序，观察行号与单元格地址。

[![项目介绍页可编辑销量、查看分组和导出汇总](assets/tour/showcase.png)](assets/tour/showcase.png)

| 入门步骤与截图 | 全文搜索 |
| --- | --- |
| [![用第一张订单表算销售额](assets/tour/guide.png)](assets/tour/guide.png) | [![按关键词查找操作](assets/tour/guide-search.png)](assets/tour/guide-search.png) |

| 排序前后对照 | 手机宽度的指南 |
| --- | --- |
| [![深色模式下从报错定位原表](assets/tour/guide-trace.png)](assets/tour/guide-trace.png) | [打开手机版原图](assets/tour/mobile-guide.png) |

源码和素材包里均可用浏览器打开 [指南首页](../frontend/public/guide/index.html)。服务启动后也可点击工作台顶栏的书本图标。

## 门店补货与采购日报

下载[库存样表](../examples/quickstart/store-inventory.csv)，或在文件选择窗口点「使用库存样表」。保留门店和 SKU，指定商品和当前库存，补货线设为 20。两家店的三条缺口合计 35 件。

[![库存预警操作实录，从选择样表到运行五个节点](assets/datasail-inventory.gif)](assets/datasail-inventory.mp4)

| 可交互的介绍页 | 补货教程 · [手机版](assets/tour/mobile-inventory.png) |
| --- | --- |
| [![按门店切换和导出](assets/tour/showcase-inventory.png)](assets/tour/showcase-inventory.png) | [![图文指南中的补货练习](assets/tour/guide-inventory.png)](assets/tour/guide-inventory.png) |

| 选择处理方式 | 原表映射与补货线 |
| --- | --- |
| [![读取六条库存](assets/tour/inventory-sheet.png)](assets/tour/inventory-sheet.png) | [![保留门店和 SKU](assets/tour/inventory-map.png)](assets/tour/inventory-map.png) |

| 预览缺口与原行号 | 生成流程并运行 |
| --- | --- |
| [![补货量分别为 15、12、8](assets/tour/inventory-preview.png)](assets/tour/inventory-preview.png) | [![五个节点和三行补货数据](assets/tour/inventory-flow.png)](assets/tour/inventory-flow.png) |

把「门店补货」发布为 v1，供「采购日报」引用。日报的草稿比 v1 多输出一列门店，早报任务仍绑定日报 v1。在文件详情里还可以看出替换库存表会影响哪一层。演示里的定时任务保持暂停。

| 日报固定补货规则 v1 | 发布前核对变化 |
| --- | --- |
| [![引用版本](assets/tour/subflow-version.png)](assets/tour/subflow-version.png) | [![新增门店字段，展示任务和子流程版本](assets/tour/publish-review.png)](assets/tour/publish-review.png) |

| 从库存表追到日报 | 找到关联的定时任务 |
| --- | --- |
| [![上层流程及其版本](assets/tour/file-impact.png)](assets/tour/file-impact.png) | [![采购早报使用日报 v1](assets/tour/file-schedule.png)](assets/tour/file-schedule.png) |

[![采购日报 v1、v2 的开放接口调用记录和最近一次运行](assets/tour/version-usage.png)](assets/tour/version-usage.png)

打开「版本历史 → 接口调用」。图中的两个版本都还有成功记录，清理旧版本前需要先确认旧地址的使用方。

## 开始工作

从空白工作台创建流程，也能在已有空间继续工作。

| 登录 | 空白工作台 |
| --- | --- |
| [![登录](assets/tour/login.png)](assets/tour/login.png) | [![空白工作台](assets/first-flow.png)](assets/first-flow.png) |

| 工作台概览 | 全部导航 |
| --- | --- |
| [![工作台概览](assets/tour/dashboard.png)](assets/tour/dashboard.png) | [![全部导航](assets/tour/navigation.png)](assets/tour/navigation.png) |

| 文件资产 | 流程列表 |
| --- | --- |
| [![文件资产](assets/tour/files.png)](assets/tour/files.png) | [![流程列表](assets/tour/flows.png)](assets/tour/flows.png) |

| 数据源 | 用搜索定位操作 |
| --- | --- |
| [![数据源](assets/tour/sources.png)](assets/tour/sources.png) | [![搜索换表复用](assets/tour/search.png)](assets/tour/search.png) |

## 把自己的订单送进画布

示例文件来自两家虚构门店。选择「销售汇总」后，品名、件数、成交价分别对应商品、销量、单价。C4 的「待确认」需要人工核对，演示中填入 60。

| 选择表格 | 确认工作表和处理方式 |
| --- | --- |
| [![选择表格](assets/tour/file-picker.png)](assets/tour/file-picker.png) | [![确认工作表和处理方式](assets/tour/import-sheet.png)](assets/tour/import-sheet.png) |

| 映射字段 | 定位并修正 C4 |
| --- | --- |
| [![映射字段](assets/tour/import-mapping.png)](assets/tour/import-mapping.png) | [![定位并修正 C4](assets/tour/import-fix.png)](assets/tour/import-fix.png) |

[检查修正后的订单 · 打开原图](assets/tour/import-preview.png)

## 原表定位与批量修正

[零销量订单](../examples/quickstart/store-orders-zero.csv)按销量升序后，计算节点收到的第一笔是南山店的苹果。分摊固定的 120 元费用时遇到了零。核对原表 C4 后将件数修正为 60，再次试运行，四笔订单均有结果。可从保留了位置的运行记录回到对应节点。[看 19 秒实录](assets/datasail-repair.mp4) · [下载动图](assets/datasail-repair.gif)

| 计算失败，找到 C4 | 核对同一行的门店和品名 |
| --- | --- |
| [![计算单件成本时除数为零](assets/tour/error-location.png)](assets/tour/error-location.png) | [![在原表核对 C4 并修正](assets/tour/error-recovery.png)](assets/tour/error-recovery.png) |

| 重新运行，单件成本 2 元 | 从历史记录查看位置 |
| --- | --- |
| [![重新计算得到四行输出](assets/tour/error-result.png)](assets/tour/error-result.png) | [![查看试运行中保留的错误来源](assets/tour/run-location.png)](assets/tour/run-location.png) |

[多处异常订单](../examples/quickstart/store-orders-issues.csv)中，苹果 D2、D4 都写着「未标价」。批量修正时把原值限定为「未标价」，确认前先核对两处预览。甜橙 D6 单独留待核实。

| 下载问题清单 | 预览两笔改动 | 撤销或继续 |
| --- | --- | --- |
| [![三个单价待核实](assets/tour/batch-list.png)](assets/tour/batch-list.png) | [![只修正两笔苹果单价](assets/tour/batch-review.png)](assets/tour/batch-review.png) | [![D6 仍待核实](assets/tour/batch-applied.png)](assets/tour/batch-applied.png) |

## 在画布上追到明细

四笔订单经过计算和汇总，变成两条结果。进入「节点对照」查看每一步，点击 630 只显示同组的两笔苹果销售明细。

| 查看计算参数 | 查看输出字段与下游 |
| --- | --- |
| [![编辑计算单件成本的规则](assets/tour/editor-params.png)](assets/tour/editor-params.png) | [![计算输出的四个字段与下游节点](assets/tour/editor-output.png)](assets/tour/editor-output.png) |

| 完整画布与节点库 | 搜索按列分组 |
| --- | --- |
| [![完整画布与节点库](assets/tour/canvas.png)](assets/tour/canvas.png) | [![搜索按列分组](assets/tour/palette.png)](assets/tour/palette.png) |

| 试运行结果 | 输入与输出对照 |
| --- | --- |
| [![试运行结果](assets/canvas-flow-editor.png)](assets/canvas-flow-editor.png) | [![输入与输出对照](assets/tour/node-inspector.png)](assets/tour/node-inspector.png) |

| 苹果销售明细 | 版本历史 |
| --- | --- |
| [![苹果销售明细](assets/tour/order-detail.png)](assets/tour/order-detail.png) | [![版本历史](assets/tour/versions.png)](assets/tour/versions.png) |

[恢复到草稿前的确认 · 打开原图](assets/tour/restore-draft.png)

## 第二天换表

昨天的表已经给发布版本使用。今天的表换了列顺序，还把「件数」改成了「实销件数」。从文件资产先看有哪些引用，选 **另存为新文件**，在指定流程的草稿中换表。仍保留原文件和发布版本的主流程定义。[观看完整操作](assets/datasail-reuse.mp4) · [下载动图](assets/datasail-reuse.gif)

| 切换工作表，查看原行号 | 核对草稿与发布版本的直接引用 |
| --- | --- |
| [![原始销售明细](assets/tour/file-preview.png)](assets/tour/file-preview.png) | [![草稿和 v1 都引用这张表](assets/tour/file-refs.png)](assets/tour/file-refs.png) |

| 先核对替换影响 | 另存一份，进入指定草稿 |
| --- | --- |
| [![原表和次日表的差异](assets/tour/replace-file.png)](assets/tour/replace-file.png) | [![另存后选择流程](assets/tour/save-copy.png)](assets/tour/save-copy.png) |

| 沿用两列，标出待指定的销量 | 把销量指向实销件数 |
| --- | --- |
| [![换表影响与列位置变化](assets/tour/replace-sheet.png)](assets/tour/replace-sheet.png) | [![补齐销量的对应关系](assets/tour/replace-mapping.png)](assets/tour/replace-mapping.png) |

| 核对五笔订单 | 试运行得到三种商品的销售额 |
| --- | --- |
| [![次日源表预览](assets/tour/replace-preview.png)](assets/tour/replace-preview.png) | [![苹果 700 元、香蕉 474 元、甜橙 88 元](assets/tour/replace-result.png)](assets/tour/replace-result.png) |

## 发布与运行

版本历史保留恢复和立即发布两条路径。外部程序使用 API Key 请求已发布版本，监控可以定位一次具体调用。

| 创建调用密钥 | 定时任务 |
| --- | --- |
| [![创建调用密钥](assets/tour/apikeys.png)](assets/tour/apikeys.png) | [![定时任务](assets/tour/schedules.png)](assets/tour/schedules.png) |

| 运行监控 | 调用详情 |
| --- | --- |
| [![运行监控](assets/monitor.png)](assets/monitor.png) | [![调用详情](assets/tour/run-details.png)](assets/tour/run-details.png) |

[自定义日期与图表联动 · 打开原图](assets/tour/monitor-window.png)　按上海时间选择起止日期，运行历史和导出也会使用这个范围。各张图表可以单独切换到近 7 天或 30 天。

## 收集门店补货需求

在表单中选择商品和送达时段。四家演示门店提交回复后，团队可以查看单条内容与汇总统计。

| 表单管理 | 表单编辑器 |
| --- | --- |
| [![表单管理](assets/tour/forms-list.png)](assets/tour/forms-list.png) | [![表单编辑器](assets/tour/form-builder.png)](assets/tour/form-builder.png) |

| 公开填写页 | 回复与统计图表 |
| --- | --- |
| [![公开填写页](assets/tour/form-fill.png)](assets/tour/form-fill.png) | [![回复与统计图表](assets/forms.png)](assets/forms.png) |

| 表单分析 | 使用统计 |
| --- | --- |
| [![表单分析](assets/tour/form-analytics.png)](assets/tour/form-analytics.png) | [![使用统计](assets/tour/form-usage.png)](assets/tour/form-usage.png) |

| 部门统计 | 表单模板市场 |
| --- | --- |
| [![部门统计](assets/tour/form-departments.png)](assets/tour/form-departments.png) | [![表单模板市场](assets/tour/templates-market.png)](assets/tour/templates-market.png) |

## 审批、归档与集成

部分页面展示首次配置时的空白状态，外部平台的接入页面只展示配置过程。

| 审批流配置 | 审批队列 |
| --- | --- |
| [![审批流配置](assets/tour/form-approval.png)](assets/tour/form-approval.png) | [![审批队列](assets/tour/approvals.png)](assets/tour/approvals.png) |

| 表单归档 | 表单审计记录 |
| --- | --- |
| [![表单归档](assets/tour/form-archive.png)](assets/tour/form-archive.png) | [![表单审计记录](assets/tour/form-audit-logs.png)](assets/tour/form-audit-logs.png) |

| Webhook 配置 | 外部表单映射 |
| --- | --- |
| [![Webhook 配置](assets/tour/form-webhooks.png)](assets/tour/form-webhooks.png) | [![外部表单映射](assets/tour/external-mappings.png)](assets/tour/external-mappings.png) |

| 表单调用密钥 | 表单 OpenAPI 文档 |
| --- | --- |
| [![表单调用密钥](assets/tour/form-apikeys.png)](assets/tour/form-apikeys.png) | [![表单 OpenAPI 文档](assets/tour/form-openapi.png)](assets/tour/form-openapi.png) |

## 团队、帮助与管理

组织共享、成员、使用说明和系统设置沿用各自的权限范围。这些素材来自隔离的演示账号。

| 我的组织 | 组织资源总览 |
| --- | --- |
| [![我的组织](assets/tour/orgs.png)](assets/tour/orgs.png) | [![组织资源总览](assets/orgspace.png)](assets/orgspace.png) |

| 组织成员 | 改动记录 |
| --- | --- |
| [![组织成员](assets/tour/org-members.png)](assets/tour/org-members.png) | [![改动记录](assets/tour/org-changes.png)](assets/tour/org-changes.png) |

| 个人设置 | 内置文档 |
| --- | --- |
| [![个人设置](assets/tour/settings.png)](assets/tour/settings.png) | [![内置文档](assets/tour/docs.png)](assets/tour/docs.png) |

| 铁律片段库 | 用户管理 |
| --- | --- |
| [![铁律片段库](assets/tour/iron-docs.png)](assets/tour/iron-docs.png) | [![用户管理](assets/tour/users.png)](assets/tour/users.png) |

| 系统审计 | 企业单点登录 |
| --- | --- |
| [![系统审计](assets/tour/audit-logs.png)](assets/tour/audit-logs.png) | [![企业单点登录](assets/tour/sso-config.png)](assets/tour/sso-config.png) |

## 手机宽度的网页

在 390 × 830 的浏览器窗口记录以下页面。原生移动端使用独立代码。

| 工作台 | 文件资产 | 表单管理 |
| --- | --- | --- |
| [![工作台](assets/tour/mobile-dashboard.png)](assets/tour/mobile-dashboard.png) | [![文件资产](assets/tour/mobile-files.png)](assets/tour/mobile-files.png) | [![表单管理](assets/tour/mobile-forms.png)](assets/tour/mobile-forms.png) |

| 填写补货单 | 监控 |
| --- | --- |
| [![填写补货单](assets/tour/mobile-form.png)](assets/tour/mobile-form.png) | [![监控](assets/tour/mobile-monitor.png)](assets/tour/mobile-monitor.png) |

## 素材规格

图册共 90 张 PNG，含 74 张桌面页面、7 张手机宽度页面和 9 张窗口特写。首次导入、次日换表各约 22 秒，原表定位约 19 秒，库存预警约 16 秒。MP4 保留 1360 × 810 画面，GIF 适合嵌入项目介绍。产品指南另用 33 张 WebP，步骤图聚焦可下载的 CSV，工作簿实录展示 Excel 选表。

## 重新取景

使用本次构建的 `frontend/dist`。在仓库根目录准备录制环境，以下命令使用后端已锁定的 `screenshots` 依赖组。

```sh
npm run build --prefix frontend
uv run --directory backend --locked --python 3.12 --group screenshots playwright install chromium
uv run --directory backend --locked --python 3.12 --group screenshots python ../scripts/capture_showcase.py
uv run --directory backend --locked --python 3.12 --group screenshots python ../scripts/capture_reuse.py --with-import-clip
uv run --directory backend --locked --python 3.12 --group screenshots python ../scripts/capture_guide.py --scenes first batch repair history
uv run --directory backend --locked --python 3.12 --group screenshots python ../scripts/capture_daily.py
```

[录制脚本](../scripts/capture_showcase.py) 在临时目录启动只监听本机的后端，用虚构的演示账号和 [订单 CSV](../examples/quickstart/store-orders.csv) 生成工作簿。截图和 WebM 默认输出到 `.build.local/showcase/`。只录导入与节点对照可以加 `--clip-only`。切换到演示工作台后才开始录屏，登录和创建密钥不进入视频。

[换表脚本](../scripts/capture_reuse.py) 把虚构的次日订单写成第二份工作簿，演示另存、重新指定销量、预览和试运行。原始视频与截图写入 `.build.local/reuse-media/`。加 `--gallery-only` 可只更新页面截图。重新剪辑时按当次视频的实际时间去掉开头空帧和加载等待。

[库存和版本取景](../scripts/capture_daily.py) 使用库存样表生成实际流程，再在临时库里创建引用它的采购日报和暂停的早报任务。图解中的两条调用记录来自该演示账号分别读取 v1、v2 的采购清单。素材在 `.build.local/daily-product/`，选取新的 PNG 前请核对画面。加 `--pages-only` 可以单独拍摄介绍页和图文指南。

[指南取景](../scripts/capture_guide.py) 使用公开的多处异常和零销量订单，原图及录屏放在 `.build.local/guide-product/`。先把选定的公开原图复制到 `docs/assets/` 或 `docs/assets/tour/`，再用支持 WebP 的 FFmpeg 更新指南。最后只重拍静态指南和介绍页。

```sh
python scripts/prepare_guide.py --panels .build.local/guide-product/panels
uv run --directory backend --locked --python 3.12 --group screenshots python ../scripts/capture_guide.py --scenes guide
```

需要 MP4 和 GIF 时，使用本机已有的 FFmpeg，在输出目录执行以下命令。

```sh
ffmpeg -ss 0.55 -i datasail-import.webm -an -map_metadata -1 -c:v libx264 -crf 16 -pix_fmt yuv420p -movflags +faststart datasail-import.mp4
ffmpeg -ss 0.55 -i datasail-import.webm -an -vf "fps=3,scale=1100:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=160:reserve_transparent=1[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" -loop 0 datasail-import.gif
```

公开前逐张查看画面和录屏，排除个人数据、地址中的分享令牌和密钥。只复制选定的 PNG、GIF、MP4 和 WebM 到 `docs/assets/`。介绍页优先播放 MP4，也可播放 WebM。不要打包临时工作区。
