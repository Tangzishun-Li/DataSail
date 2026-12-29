# P1 · 从报错回到可修改的位置

用户点开一条错误，应该能知道哪个节点失败、哪部分数据有问题、在哪里修改。**能确认原表坐标时才定位单元格。** 缺列时打开映射，汇总后先看分组和上游数据。

## 用门店订单说明

[示例订单](../../examples/quickstart/store-orders.csv)的「件数」映射为「销量」后，原表 C4 的「待确认」无法转成数字。当前导入预览并排展示 **C4 · 件数 → 销量 · 需要数字**，保留原值、填写修正值和返回调整映射三个入口。

假设人工核对后把 C4 改为 60，按[销售汇总规则](../../frontend/src/components/import/Mapping.tsx)，苹果销售额应为 `120 × 3.5 + 60 × 3.5 = 630`。这笔金额来自原表第 2、4 行。点击「苹果」时应先看参与计算的明细。仅凭结果排在第一行，无法推出它来自原表哪一行。

## 三个设计依据

| 官方资料 | 对 DataSail 的启发 |
| --- | --- |
| [Power Query 区分步骤错误和单元格错误，支持按列保留含错行](https://learn.microsoft.com/en-us/power-query/dealing-with-errors) | 缺列时引导重新选列。类型错误时聚焦问题值。可增加「只看问题」视图，切换视图不改变流程数据。 |
| [DuckDB 的 CSV 错误表按问题记录文件、行、列和错误类型，同一行可有多条错误](https://duckdb.org/docs/2.0/data/csv/reading_faulty_csv_files#reject-errors) | 统计「几处问题」时按单元格计数。用来源、行号和列位置区分问题，重名表头也能定位。 |
| [Power Query 分组时可保留组内所有行，预览可能只展示部分明细](https://learn.microsoft.com/en-us/power-query/group-by) | 汇总结果先显示分组键，明细标明是否完整。只有样本时提供「查看上游预览」，避免承诺能看到全部来源。 |

## 现有能力和边界

- **导入预览能定位单元格。** [解析器](../../backend/app/engine/nodes/file_import.py)用 `row` 表示从 1 开始的原表行号，`index` 表示从 0 开始的原列位置。CSV 含引号内换行时取该记录的起始行。预览取前 8 条数据，[修正列表](../../frontend/src/components/import/Preview.tsx)每页 20 处。按字段、类型和原值筛选后，清单下载与批量预览的范围覆盖所有匹配页。
- **试运行能返回原表位置。** [引擎](../../backend/app/engine/engine.py)通过[试运行接口](../../backend/app/routers/flows.py)在失败节点的 `node_outputs[id].issue` 返回可确认的输入序号、字段和源坐标。缺少输出表的失败节点也可带位置。引擎内部的[来源关系](../../backend/app/engine/lineage.py)只在试运行时启用，业务结果和导出文件不会增加内部列。
- **修改映射可保留下游节点。** [流程编辑器](../../frontend/src/pages/flow/FlowEditorPage.tsx)可以定位失败的映射文件节点，再从[属性面板](../../frontend/src/components/PropertyPanel.tsx)进入「调整映射与修正」。修正保存在流程里，原文件不变。文件内容、工作表或 CSV 编码变化时，[映射规则](../../backend/app/engine/nodes/file_import.py)会拦截旧修正，要求重新确认。

## 从失败节点查到原表

1. **已实现节点定位。** 按 `node_status` 中的 `error` 列出失败节点，显示节点名、`node_errors` 原文和「定位节点」。失败节点可能没有输出。没有节点信息时保留流程报错，取消和跳过单独展示。保留文件修正入口，多输入节点按上游名称分别查看，标出示例数据与截断提示。
2. **按来源定位。** 用[零销量订单](../../examples/quickstart/store-orders-zero.csv)按销量升序，再计算 `120 / 销量`。节点输入第 1 条对应文件 C4，界面同时显示两种位置。点「查看原表」时重新读取有权访问的文件，核对文件版本、工作表和列名，返回同一行的相邻字段。若文件已换，先重新预览。
3. **多步和多来源。** 筛选和排序保留原行映射，连接区分左右表，分组和计算按实际参与的字段反查。每个错误最多列出 12 个相关位置，遍历到达上限会提示来源不完整。数据库、任意脚本、常量以及旧记录可能缺少对应关系，这时只展示可确认的节点和输入。详见[原表定位实录](../assets/datasail-repair.mp4)。
