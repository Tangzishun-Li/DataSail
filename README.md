# DataSail 数帆

**在画布上处理表格和数据库查询结果，把每天重复的计算保存成流程。** 你可以逐步核对数据，再把结果发布为带 API Key 的接口，让报表或其他程序直接取数。

[在本机启动](#在本机启动) · [跑通示例](#跑通示例) · [发布和调用](#发布和调用) · [翻新计划](#翻新计划) · [参与开发](#参与开发)

比如，门店每天收到一张订单表，想知道每种商品卖了多少钱。下面这条流程读取四行 CSV，用销量乘以单价，再按商品汇总。最后只剩两行，苹果 **630 元**，香蕉 **460 元**。

![CSV 快速分析的四个节点均已运行成功，右侧显示两行销售额和各节点输出](docs/assets/canvas-flow-editor.png)

## 翻新计划

早期开发 DataSail 时，我加了很多功能，也写了很多测试。隔了一段时间再打开，连我自己都得想一想，手里有张订单表，该从哪里开始？

这次翻新先从重写 README 开始。我用同一份订单重新走了一遍从登录到调用 API 的过程，重拍了文中的五张截图，也给空白工作台加了一个能直接运行的例子。接下来，希望第一次打开 DataSail 的人也能用自己的表格完成这件事。

| 方向 | 进度 | 怎样算好用 |
| --- | --- | --- |
| **P0 · 用自己的 Excel 或 CSV 做完一次分析** | 下一步，待规划 | 选文件、映射列、在画布上处理、预览，再导出或发布 API。缺列或某一行填错时，能找到问题，修好接着跑。 |
| **P1 · 让流程编辑器更好懂** | 规划中 | 更容易找到节点、配置字段、核对每一步的输入输出。能看清草稿和已发布版本的区别，也能从业务模板开始。 |
| **P2 · 让每次改动都能复现** | 已开始执行 | 一个 PR 解决一个能演示的用户问题，写清操作步骤、实际结果和未验证范围。 |

[翻新计划全文与验收示例](docs/renewal-plan.txt) · [开发指南](docs/development.md) · [PR 模板](.github/pull_request_template.md)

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

1. 在空白的个人工作台点击 **创建 CSV 示例**。如果已有项目，打开 **流程 → 从模板新建**，搜索 `CSV`，选 **CSV 快速分析**，填一个流程名，点 **创建并打开**。
2. 在画布上点 **运行 → 试运行**。右侧应显示「成功」，输出 2 行。查看「计算销售额」和「按商品汇总」的中间输出，就能看到四行订单怎样变成两行汇总。
3. 试着把「CSV 数据」中第一行苹果的销量从 `120` 改成 `100`，再运行一次。苹果应变成 **560**，香蕉仍是 **460**。改回 `120` 后再做下方的发布练习。

![空白工作台展示四行示例订单，可直接创建草稿，也可连接自己的数据](docs/assets/first-flow.png)

| 商品 | 销售额怎么算 | 结果 |
| --- | --- | ---: |
| 苹果 | (120 + 60) × 3.5 | 630 |
| 香蕉 | (80 + 150) × 2 | 460 |

现在就想换成自己的订单？点「CSV 数据」，粘贴带表头的 CSV 文本。保留表头 `商品,销量,单价` 就能复用后面的计算。列名不同，记得手动调整「计算销售额」和「按商品汇总」。需要从数据库读数时，可以接着看 [进销存示例](examples/inventory/README.md)。

## 发布和调用

1. 在流程中点 **发布**，确认后复制页面显示的调用地址。第一次发布通常以 `/api/open/流程编号/v1` 结尾。后续编辑草稿不会改写已经发布的版本。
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

JSON 的 `result.records` 和下载的 `sales.csv` 应与试运行一致。打开 **监控 → 最近运行**，点一条「开放端口」记录就能检查当次输出、来源和耗时。窗口较窄时，从 **全部导航** 进入监控。

![监控里的一次试运行和两次接口调用，均返回两行](docs/assets/monitor.png)

## 表单与团队协作

<details>
<summary>收集门店补货需求</summary>

在「收集」中创建并发布表单。打开回复页，展开「统计图表」，可以按商品、补货量和送达时段检查门店提交的数据，也可以导出 CSV。

![门店补货登记已收到三条回复，展示门店、商品、数量和时段统计](docs/assets/forms.png)

</details>

<details>
<summary>和同事共享流程及表单</summary>

在顶栏切换组织，再从「全部导航 → 总览」查看资源和最近改动。列表中也会保留自己可见的个人资源。

![青禾果蔬组织的资源总览和最近创建的门店日报、补货表单](docs/assets/orgspace.png)

</details>

## 参与开发

**一个 PR 解决一个能演示的用户问题。** 例如，修复表单回复重复计数时，先打开有 3 条回复的表单，再提交 1 条，确认列表、统计图和刷新后的结果都是 4 条。[贡献指南](CONTRIBUTING.md) 给出了一份完整的 PR 描述示例。

- [开发指南](docs/development.md) 从使用场景定位代码、启动开发服务、重拍截图和验收改动。
- [Windows 构建指南](docs/build-windows.md) 介绍如何生成和验收便携包、EXE 和 MSI。
- [版本记录](CHANGELOG.md) 和 [版本约定](docs/versioning.md) 用于核对旧版本。仓库里的历史安装包可能早于当前源码。

[MIT 许可证](LICENSE)
