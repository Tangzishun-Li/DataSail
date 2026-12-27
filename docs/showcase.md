# DataSail 界面图册

从门店订单开始，沿着导入、修正、汇总和发布看一遍 DataSail。所有画面均取自本地运行的 Web 版，账号、门店和订单均为虚构。点任一缩略图可以打开原图。

[查看录屏 MP4](assets/datasail-import.mp4) · [查看动图 GIF](assets/datasail-import.gif) · [下载示例表格](../examples/quickstart/store-orders.csv) · [使用说明](../README.md)

![从上传 Excel 到点击苹果汇总值查看两笔销售明细的实际操作](assets/datasail-import.gif)

## 取景目录

[开始工作（7）](#开始工作) · [把自己的订单送进画布（5）](#把自己的订单送进画布) · [在画布上追到明细（7）](#在画布上追到明细) · [发布与运行（4）](#发布与运行) · [收集门店补货需求（8）](#收集门店补货需求) · [审批、归档与集成（8）](#审批归档与集成) · [团队、帮助与管理（10）](#团队帮助与管理) · [手机宽度的网页（5）](#手机宽度的网页)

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

[数据源 · 打开原图](assets/tour/sources.png)

## 把自己的订单送进画布

示例文件来自两家虚构门店。选择「销售汇总」后，品名、件数、成交价分别对应商品、销量、单价。C4 的「待确认」需要人工核对，演示中填入 60。

| 选择表格 | 确认工作表和处理方式 |
| --- | --- |
| [![选择表格](assets/tour/file-picker.png)](assets/tour/file-picker.png) | [![确认工作表和处理方式](assets/tour/import-sheet.png)](assets/tour/import-sheet.png) |

| 映射字段 | 定位并修正 C4 |
| --- | --- |
| [![映射字段](assets/tour/import-mapping.png)](assets/tour/import-mapping.png) | [![定位并修正 C4](assets/tour/import-fix.png)](assets/tour/import-fix.png) |

[检查修正后的订单 · 打开原图](assets/tour/import-preview.png)

## 在画布上追到明细

四笔订单经过计算和汇总，变成两条结果。进入「节点对照」查看每一步，点击 630 只显示同组的两笔苹果销售明细。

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

## 发布与运行

版本历史保留恢复和立即发布两条路径。外部程序使用 API Key 请求已发布版本，监控可以定位一次具体调用。

| 创建调用密钥 | 定时任务 |
| --- | --- |
| [![创建调用密钥](assets/tour/apikeys.png)](assets/tour/apikeys.png) | [![定时任务](assets/tour/schedules.png)](assets/tour/schedules.png) |

| 运行监控 | 调用详情 |
| --- | --- |
| [![运行监控](assets/monitor.png)](assets/monitor.png) | [![调用详情](assets/tour/run-details.png)](assets/tour/run-details.png) |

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

网页原图共 54 张。桌面宽度 49 张，分辨率 2040 × 1215。手机宽度 5 张，分辨率 585 × 1245。录屏约 21 秒，MP4 保留 1360 × 810 画面，GIF 适合放在仓库首页。网站首图可用 [流程结果](assets/canvas-flow-editor.png) 或 [分组明细](assets/tour/order-detail.png)。

## 重新取景

使用本次构建的 `frontend/dist`。在仓库根目录准备录制环境，以下命令使用后端已锁定的 `screenshots` 依赖组。

```sh
npm run build --prefix frontend
uv run --directory backend --locked --python 3.12 --group screenshots playwright install chromium
uv run --directory backend --locked --python 3.12 --group screenshots python ../scripts/capture_showcase.py
```

[录制脚本](../scripts/capture_showcase.py) 在临时目录启动只监听本机的后端，用虚构的演示账号和 [订单 CSV](../examples/quickstart/store-orders.csv) 生成工作簿。截图和 WebM 默认输出到 `.build.local/showcase/`。只录导入与节点对照可以加 `--clip-only`。切换到演示工作台后才开始录屏，登录和创建密钥不进入视频。

需要 MP4 和 GIF 时，使用本机已有的 FFmpeg，在输出目录执行以下命令。

```sh
ffmpeg -ss 0.55 -i datasail-import.webm -an -map_metadata -1 -c:v libx264 -crf 16 -pix_fmt yuv420p -movflags +faststart datasail-import.mp4
ffmpeg -ss 0.55 -i datasail-import.webm -an -vf "fps=3,scale=1100:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=160:reserve_transparent=1[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" -loop 0 datasail-import.gif
```

公开前逐张查看画面和录屏，排除个人数据、地址中的分享令牌和密钥。只复制选定的 PNG、GIF、MP4 和 WebM 到 `docs/assets/`。介绍页优先播放 MP4，也可播放 WebM。不要打包临时工作区。
