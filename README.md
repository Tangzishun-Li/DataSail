# DataSail 数帆

**把反复处理的 Excel、CSV 和数据库查询做成可复用的流程。** 在画布上选列、清洗、计算和汇总，逐步查看每个数字的来处。结果可以下载为 CSV，也可以发布成带 API Key 的接口。

[本机启动](#在本机启动) · [用自己的表格](#跑通示例) · [发布和调用](#发布和调用) · [界面图册](docs/showcase.md) · [翻新计划](#翻新计划) · [参与开发](#参与开发)

**苹果的 630 元是怎么算出来的？** 两家门店交来四笔订单，其中一笔的件数写着「待确认」。核对后在 C4 填入 60，试运行，再点汇总表里的 **630**，左边就能看到对应的两笔明细，420 元和 210 元。

[![导入门店订单，映射字段，修正 C4，打开画布并点 630 查看两笔苹果订单](docs/assets/datasail-import.gif)](docs/assets/datasail-import.mp4)

[查看高清录屏](docs/assets/datasail-import.mp4) · [下载同一份示例订单](https://raw.githubusercontent.com/Tangzishun-Li/DataSail/main/examples/quickstart/store-orders.csv) · [浏览 54 张界面截图](docs/showcase.md) · [查找功能入口](docs/feature-map.md)

## 翻新计划

七月刚开始做 DataSail 时，我加了很多功能。隔了一段时间再打开，连我自己拿到一张订单表，都要想半天从哪里开始。这次翻新让常用操作更容易找到，保留老流程、专业工具和原有入口。

| 阶段 | 这一轮可以用什么 | 接下来要解决的问题 |
| --- | --- | --- |
| **P0 · 处理自己的表格** | 上传或复用文件，映射字段，在原表坐标修正数据，预览、导出或发布 | 明天换一张日报时，先看新旧表头的差异，以及哪些流程会受到影响 |
| **P1 · 看懂每一步** | 六个常用步骤、字段候选、节点输入输出对照、从汇总查看明细、失败节点定位、恢复到草稿 | 把跨节点的错误带回原表，明确子流程版本和旧接口的影响，补齐业务模板 |
| **P2 · 让项目好接手** | 按用户操作整理开发指南，归档旧提案和分支，保留提交历史 | 让每个改动都能说清使用步骤、实际结果和未验证范围 |

[翻新计划原文](docs/renewal-plan.txt) · [编辑器方案与调研](docs/editor-plan.md) · [仓库整理与旧分支恢复](docs/repository-guide.md)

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
- **缺列或数据有误时**，返回映射选择对应列，或直接修改预览指出的单元格。样本展示前 8 条，导入问题每批列出前 50 处。回到已有画布可从 **文件数据 → 调整映射与修正** 继续，后面的计算节点会保留。
- **追溯范围**　单路分组汇总可按完整的分组字段查看同组输入。只拿到样本时会标明范围。分流前的整表和多路输入按上游展示。

![空白工作台同时保留内置示例和导入自己的表格两个入口](docs/assets/first-flow.png)

</details>

## 草稿和已发布版本

| 操作 | 结果 |
| --- | --- |
| 保存草稿或试运行 | 更新当前流程的草稿。试运行会先保存改动 |
| 版本历史 → 恢复到草稿 | 先对比再确认，覆盖当前草稿，保留发布历史。需要保留当前改动时，请先保存并另存为副本 |
| 发布或回滚并发布 | 生成新的发布版本和调用地址。回滚并发布还会覆盖当前草稿 |

**版本固定主流程的定义。** 数据库和文件仍按运行时读取，替换原文件会影响引用它的流程。子流程节点当前读取目标流程的草稿，因此恢复子流程草稿也可能改变父流程的结果。历史版本受保留数限制，清理前请迁移仍使用旧地址的程序和定时任务。[查看版本说明](docs/research/p1-versions.md)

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
