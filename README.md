# DataSail 数帆

**把反复处理的 Excel、CSV 和数据库查询做成可复用的流程。** 在画布上选列、清洗、计算和汇总，逐步查看每个数字的来处。结果可以下载为 CSV，也可以发布成带 API Key 的接口。

[本机启动](#在本机启动) · [第一次汇总](#跑通示例) · [库存补货](#生成门店补货清单) · [查错与批量修正](#查错与批量修正) · [第二天换表](#第二天换一张表) · [发布和调用](#发布和调用) · [界面图册](docs/showcase.md) · [翻新计划](#翻新计划) · [参与开发](#参与开发)

**苹果的 630 元是怎么算出来的？** 两家门店交来四笔订单，其中一笔的件数写着「待确认」。核对后在 C4 填入 60，试运行，再点汇总表里的 **630**，左边就能看到对应的两笔明细，420 元和 210 元。

[![导入门店订单，映射字段，修正 C4，打开画布并点 630 查看两笔苹果订单](docs/assets/datasail-import.gif)](docs/assets/datasail-import.mp4)

[首次导入实录](docs/assets/datasail-import.mp4) · [次日换表实录](docs/assets/datasail-reuse.mp4) · [定位错误实录](docs/assets/datasail-repair.mp4) · [门店补货实录](docs/assets/datasail-inventory.mp4) · [下载首日订单](https://raw.githubusercontent.com/Tangzishun-Li/DataSail/main/examples/quickstart/store-orders.csv) · [浏览 90 张界面截图](docs/showcase.md) · [查找功能入口](docs/feature-map.md)

**先动手试试。** 下载完整仓库后，用浏览器打开 `website/index.html`，切换两天的订单、改销量、点商品看明细，或调整补货线、导出门店清单。点 **产品文档** 进入 [14 章图文指南](docs/showcase.md#项目介绍与图文指南)。这两页都能离线使用，演示只在浏览器里计算。

## 翻新计划

七月刚开始做 DataSail 时，我加了很多功能。隔了一段时间再打开，连我自己拿到一张订单表，都要想半天从哪里开始。这次翻新让常用操作更容易找到，保留老流程、专业工具和原有入口。

| 阶段 | 这一轮可以用什么 | 接下来要解决的问题 |
| --- | --- | --- |
| **P0 · 处理自己的表格** | 选列、改名、映射、试运行和导出。按原值批量修正，预览再确认。从失败节点回到原表。换表前能查看上层流程、定时任务和接口。可从库存表生成补货清单 | 在分组有上千条明细时，继续按原表版本和分组键查找来源 |
| **P1 · 看懂每一步** | 在同一面板查看参数、输入、输出和报错。从汇总看明细，从监控回到出错位置。子流程可固定版本，发布前核对变更、关联任务和待清理版本 | 把库存缺口和门店填报的采购需求按门店、货号对照，保留人工确认 |
| **P1 · 长流程与多任务** | 按需读取历史状态与可导出行数。批量重跑先核对版本，定时任务按触发时间认领 | 进一步减少大表和长历史的重复读取，跟踪不同数据库上的实际耗时 |
| **P2 · 让项目好接手** | 用操作实录和图文指南说明产品，按用户任务整理开发入口。归档旧提案和分支，保留提交历史 | 持续更新示例、图册和升级说明 |

[翻新计划原文](docs/renewal-plan.txt) · [编辑器方案与调研](docs/editor-plan.md) · [仓库整理与旧分支恢复](docs/repository-guide.md) · [数据库索引与升级](docs/database-indexes.md)

## 在本机启动

准备 Git、Node.js 22.18 或更新版本、npm 和 [uv](https://docs.astral.sh/uv/)。uv 会准备 Python 3.12 和后端依赖。已有源码时，直接在仓库根目录从 `npm ci` 开始。

```sh
git clone https://github.com/Tangzishun-Li/DataSail.git
cd DataSail
npm ci --prefix frontend
npm run build --prefix frontend
uv run --directory backend --locked --python 3.12 uvicorn app.preview:app --host 127.0.0.1 --port 8000
```

打开 [本机工作台](http://127.0.0.1:8000/)。全新数据库的默认账号是 `admin`，初始密码是 `admin123`。首次登录按提示修改密码。已有数据库继续使用原来的账号和密码。

在顶栏点书本图标，或直接打开 [本机图文指南](http://127.0.0.1:8000/guide/index.html#quickstart)。按 `Ctrl+K` 或 `/` 搜索操作，点截图可放大。指南也可从源码目录 `frontend/public/guide/index.html` 直接打开。

本地预览使用 SQLite，网页和 API 共用一个端口。跑示例无需外部数据库、Redis 或 AI 服务。按 `Ctrl+C` 停止，再次启动只需运行最后一条命令。前端有改动时先重新构建。

<details>
<summary>Windows 便携版、团队部署与数据备份</summary>

- **Windows**　已有 `DataSail-…-windows-x64-portable.zip` 时，把整个压缩包解压到可写目录，双击 `Run-DataSail.cmd`。保留启动窗口，结束时按 `Ctrl+C`。便携版自带后端，桌面安装版需要连接独立后端。可按 [Windows 构建指南](docs/build-windows.md) 自行打包。
- **团队部署**　默认配置只适合本机体验。给团队部署或启用定时调度时，请先阅读 [Docker 部署和旧版本迁移说明](docs/build-docker.md)。
- **数据备份**　先停止服务。源码版请一并备份 `backend/datasail.db`、`backend/.secret_key`、`backend/.encryption_key` 和 `backend/uploads/`（如有）。便携版备份整个 `data` 目录。

</details>

## 跑通示例

1. **选择文件。** 在工作台或流程页点 **导入 Excel / CSV**，选择 [store-orders.csv](examples/quickstart/store-orders.csv)。用 Excel 时先选工作表。已经上传的文件可以从 **文件资产 → 生成流程** 复用。
2. **选择销售汇总。** 核对「品名 → 商品」「件数 → 销量」「成交价 → 单价」。若只想整理列，选 **自由选列**，保留所需字段，自己改名并指定类型。
3. **修正 C4。** 点 **预览数据**。示例中第 4 行「件数」是「待确认」，核实后填 `60`，点 **应用修正**，再点 **创建并打开**。修正随流程保存，原文件不变。
4. **查看销售额。** 在画布点 **试运行 → 节点对照**，选择「按商品汇总」。点 **630** 查看苹果明细，再点 **显示全部输入** 看四笔订单。关闭对照后，点 **下载 CSV** 即可取走这次结果。

![流程画布显示文件数据、计算销售额、按商品汇总、输出结果与两行试运行结果](docs/assets/canvas-flow-editor.png)

| 商品 | 湖滨店 | 南山店 | 总销售额 |
| --- | ---: | ---: | ---: |
| 苹果 | 120 × 3.5 = 420 | 60 × 3.5 = 210 | **630** |
| 香蕉 | 80 × 2 = 160 | 150 × 2 = 300 | **460** |

![点击苹果的 630 元，左表只显示两笔对应的输入明细，右表保留两种商品的汇总](docs/assets/tour/order-detail.png)

<details>
<summary>直接体验内置示例、导入规则与错误处理</summary>

- **没有文件时**，在空白工作台点 **创建 CSV 示例**。有项目时，打开 **流程 → 从模板新建**，选「CSV 快速分析」。内置示例已经填好四笔订单。把首笔苹果销量从 `120` 改成 `100`，重新运行后，苹果销售额应变成 **560**。数据库场景见 [进销存示例](examples/inventory/README.md)。
- **文件要求**　支持 `.csv`、`.xlsx` 和 `.xlsm`，单个文件上限 10 MB。第一个非空行用作表头，跳过空行。映射最多选择 512 列。Excel 工作表超过 5 万条数据时请先拆分。订单编号等要保留前导零的列建议选文本。
- **缺列或数据有误时**，返回映射选择对应列，或直接修改预览指出的单元格。样本展示前 8 条，问题清单每页 20 处，可翻页或筛选。回到已有画布可从 **文件数据 → 调整映射与修正** 继续，后面的计算节点会保留。
- **追溯范围**　单路分组汇总可按完整的分组字段查看同组输入。只拿到样本时会标明范围。分流前的整表和多路输入按上游展示。

![空白工作台同时保留内置示例和导入自己的表格两个入口](docs/assets/first-flow.png)

</details>

## 生成门店补货清单

1. 在工作台点 **导入 Excel / CSV → 使用库存样表**，或上传自己的库存表，选择 **库存预警**。
2. 指定商品和当前库存。两家店卖同一种商品时，保留门店和 SKU。将补货线设为 **20**。
3. 点 **预览数据**。六条记录中有三条低于补货线，南山店香蕉差 15 件，湖滨店甜橙差 12 件、苹果差 8 件，共 **35 件**。
4. 点 **创建并打开 → 试运行**。流程按行计算缺口，筛掉库存充足的商品，再按缺口降序排列。以后可以换表复用，补货线保留在「计算补货量」节点里。

[![两家门店的补货预览，按缺口降序列出原表第 6、4、2 行](docs/assets/tour/inventory-preview.png)](docs/assets/datasail-inventory.mp4)

[下载库存样表](https://raw.githubusercontent.com/Tangzishun-Li/DataSail/main/examples/quickstart/store-inventory.csv) · [看 16 秒动图](docs/assets/datasail-inventory.gif) · [查看五个节点和结果](docs/assets/tour/inventory-flow.png) · [进销存数据库示例](examples/inventory/README.md)

## 查错与批量修正

**排序后的第 1 条报错，为什么改 C4？** [零销量订单](examples/quickstart/store-orders-zero.csv)中，南山店的苹果在原表第 4 行。销量选数字、升序排列后，零销量变成了第一条输入。计算 `120 / 销量` 时，打开失败节点的 **相关单元格 → 查看原表**，就能看到 C4 同行的门店和品名。示例中核实为 60 件，修正并重新运行后，单件成本为 **2 元**。若销量确实为零，应调整计算规则。

[![计算失败后，回到原表核对 C4 并重新试运行](docs/assets/tour/error-location.png)](docs/assets/datasail-repair.mp4)

**几十条相同的错误，先看会改哪些。** 导入 [多处异常订单](examples/quickstart/store-orders-issues.csv)，选 **销售汇总 → 映射字段 → 预览数据**。可下载全部或筛选后各页的问题清单。点 **批量修正**，将单价的原值限定为「未标价」，填入 `3.5`。预览只命中苹果 **D2、D4**，甜橙 D6 的「待确认」会留下。先确认这一批，核实后再单独填 D6。可撤销整批或逐格修正，源文件保持原样。

[查看批量修正前后](docs/showcase.md#原表定位与批量修正) · [看 19 秒修正动图](docs/assets/datasail-repair.gif) · [查看节点输入与输出](docs/editor-plan.md)

试运行会沿可追溯的计算、筛选、排序、合并等步骤查找原表。多格参与时最多列出 12 个相关位置。旧记录、数据库查询或脚本生成的数据可能只能定位到节点。修正前会核对文件和映射，变动后需重新预览。

## 第二天换一张表

第二天的表把「件数」改成「实销件数」，还调换了单价和数量的位置。沿用昨天的计算和分组，只需重新确认一个字段。

1. 在 **工作台 → 可换表** 找到昨天的流程，点 **换表复用**，选 [次日订单 CSV](https://raw.githubusercontent.com/Tangzishun-Li/DataSail/main/examples/quickstart/store-orders-next.csv)。有多个文件节点时先选一个。
2. 看 **换表影响**。「品名」和「成交价」继续沿用，原先 D 列的成交价自动对应到 C 列。在 **映射字段** 中把「销量」指定为 **D · 实销件数**。昨天在 C4 填的 60 不会带到今天。
3. 点 **预览数据 → 应用到节点 → 试运行**。5 笔订单汇总为苹果 **700**、香蕉 **474**、甜橙 **88**，合计 **1,262 元**。可以继续查看明细或下载 CSV。

[![换表前对照旧表和次日订单，保留两个映射，明确指出待指定的销量](docs/assets/tour/replace-sheet.png)](docs/assets/datasail-reuse.mp4)

**如果原表还在被别的流程使用**，在 **文件资产** 点引用数量，查看可见的直接引用、上层流程、定时任务和 API 地址。点 **替换** 选同格式文件，可以先看工作表和表头差异。只想修改一个流程时，选 **另存为新文件 → 在草稿中换文件**，录屏用 Excel 演示了这条路径。[看换表动图](docs/assets/datasail-reuse.gif) · [看上层流程](docs/assets/tour/file-impact.png) · [查看关联任务](docs/assets/tour/file-schedule.png)

## 草稿和已发布版本

| 操作 | 结果 |
| --- | --- |
| 保存草稿或试运行 | 更新当前流程的草稿。试运行会先保存改动 |
| 换表复用 → 应用到节点 | 只改选中节点的文件配置，保存整份草稿，包括其他待保存改动。原文件仍保留，不自动发布 |
| 文件资产 → 覆盖原文件 | 沿用文件编号，所有引用它的草稿和已发布版本都会读到新内容。请先核对可见的影响范围，再在流程里预览数据质量 |
| 版本历史 → 恢复到草稿 | 先对比再确认，覆盖当前草稿，保留发布历史。需要保留当前改动时，请先保存并另存为副本 |
| 发布或回滚并发布 | 生成新的发布版本和调用地址。回滚并发布还会覆盖当前草稿 |

**两个人同时改一份草稿时**，编辑器会在保存和发布时核对打开的版本。遇到「草稿已变更」，先保留本页，再点 **查看最新** 对照两份内容，避免刷新丢掉尚未保存的修改。

**子流程可以跟随草稿，也可以固定版本。** 例如采购日报固定使用「门店补货 v1」，即使把补货草稿的规则从 20 改成 25，日报仍用 20。旧节点默认跟随草稿。固定只作用于该层流程定义，数据库和共用文件仍在运行时读取。

**发布前核对一次影响。** 发布和回滚都能查看节点、可确定的输出字段、关联任务与待清理版本。最近 50 版是默认保留范围，仍被固定引用或待重试投递使用的旧版本会额外保留。清理后无法继续使用对应地址。

**怎样判断旧接口能否停用？** 打开 **[版本历史 → 接口调用](docs/assets/tour/version-usage.png)**，选择近 7、30 或 90 天，查看各版本的调用次数、成功次数和最近一条记录。清理前请联系调用方迁移。低频调用或已清理的历史可能查不到。

[![发布采购日报 v2 时，新增门店字段，早报任务仍用 v1](docs/assets/tour/publish-review.png)](docs/research/p1-versions.md)

## 发布和调用

1. 在流程中点 **发布**，确认后复制页面显示的调用地址。第一次发布通常以 `/api/open/流程编号/v1` 结尾。调用地址中的版本号指向这次发布的主流程定义。
2. 返回主界面，进入 **API Key**，填写名称，在 **单个流程** 下选中刚才的流程，点击 **创建 Key**。立即保存这次显示的密钥。
3. 把实际调用地址和密钥放入当前终端的 `FLOW_URL`、`FLOW_KEY` 环境变量，然后任选一种方式调用。不要把密钥写入仓库或截图。

```sh
# Bash
curl -fsS -H "X-API-Key: $FLOW_KEY" -H "Content-Type: application/json" -d '{}' "$FLOW_URL"
curl -fsS -H "X-API-Key: $FLOW_KEY" "$FLOW_URL?format=csv" -o sales.csv
```

```powershell
# PowerShell
$headers = @{ 'X-API-Key' = $env:FLOW_KEY }
$result = Invoke-RestMethod -Uri $env:FLOW_URL -Method Post -Headers $headers -ContentType 'application/json' -Body '{}'
$result.result.records
Invoke-WebRequest -Uri "$($env:FLOW_URL)?format=csv" -Headers $headers -OutFile sales.csv
```

使用相同版本、输入和数据时，可用 `result.records` 与 `sales.csv` 对照试运行结果。打开 **监控 → 最近运行**，点一条「开放端口」记录就能检查当次输出、来源和耗时。窗口较窄时，从 **全部导航** 进入监控。

![监控中的试运行和开放接口调用记录](docs/assets/monitor.png)

## 找到一次运行

在工作台点最近的一次运行，直接查看参数、结果和各节点输出。在 **监控** 选择起止日期，最多连续 90 天，按上海时间包含首尾两天。总览、运行历史和 CSV 导出使用同一段时间。点流程名、来源或失败节点可查看相关记录，历史列表里的筛选只影响列表和导出。

[![监控页面选择连续三天，运行趋势和失败分析随总览更新](docs/assets/tour/monitor-window.png)](docs/assets/tour/run-details.png)

**下载时看行数。** 历史结果超过 10,000 行时通常只保存前 100 行。导出按钮会标出可用行数，预览文件名带 `_preview`。列表导出的是运行记录，详情导出的是那一次运行的结果。

**重跑时看版本。** 优先使用原发布版。原版缺失或从草稿运行的记录会改用当前发布版。批量重跑会先列出可用版本。写入和通知可能再次发生，先核对再确认。

## 表单与团队协作

<details>
<summary>收集门店补货需求</summary>

在「收集」中创建并发布表单。打开回复页，展开「统计图表」，可以按商品、补货量和送达时段检查门店提交的数据，也可以导出 CSV。

![门店补货登记已收到四条回复，展示门店、商品、数量和时段统计](docs/assets/forms.png)

</details>

<details>
<summary>和同事共享流程及表单</summary>

在顶栏切换组织，再从「全部导航 → 总览」查看资源和最近改动。列表中也会保留自己可见的个人资源。

![青禾果蔬组织的资源总览和最近创建的门店日报、补货表单](docs/assets/orgspace.png)

</details>

## 参与开发

一个改动围绕一个能演示的用户问题。先从 [贡献指南](CONTRIBUTING.md) 和 [开发约定](AGENTS.md) 开始。

| 我想做什么 | 入口 |
| --- | --- |
| 按页面找代码、启动开发服务 | [开发指南](docs/development.md) · [脚本导航](scripts/README.md) |
| 构建 Windows 便携包、EXE 或 MSI | [Windows 构建](docs/build-windows.md) · [桌面构建](docs/build-desktop.md) |
| 更新截图或制作项目介绍 | [图册与取景方法](docs/showcase.md) · [静态介绍页](website/README.md) |
| 查早期设计、版本或分支 | [资料归档](docs/archive/README.md) · [仓库指南](docs/repository-guide.md) · [版本记录](CHANGELOG.md) · [版本约定](docs/versioning.md) |

[MIT 许可证](LICENSE)
