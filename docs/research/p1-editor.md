# P1 编辑器调研 · 苹果的 630 元从哪来？

**单路输入输出对照和分组明细已经加入编辑器。** 下面保留调研时的交互草图。实际入口是「试运行 → 节点对照」，见 [已实现的交互和待评审计划](../editor-plan.md)。

## 三款产品怎样呈现中间结果

| 官方文档与界面示例 | 产品已有的做法 | DataSail 的取舍建议 |
| --- | --- | --- |
| [Power Query · 已应用的步骤](https://learn.microsoft.com/zh-cn/power-query/applied-steps) | 点步骤显示该步结果，有设置图标的步骤可重开配置。 | 让画布上的选择同时控制右侧规则和底部表格。保留画布位置，省去再找一次节点的操作。 |
| [KNIME · Node monitor](https://docs.knime.com/ap/latest/analytics_platform_user_guide/#node-monitor) | 底部面板展示节点的中间输出，可按输出端口切换表格。 | 底部只跟随一个选中节点。未选中时显示最终结果，悬停只看缩略预览。 |
| [Alteryx · Results Window](https://help.alteryx.com/designer/current/en/workflows/results-window.html) | 运行后可切换输入和输出端口，结果超限会标明只展示了部分数据。 | 宽屏并排，窄屏切换「输入 / 输出」。明确区分预览行数和实际行数。 |
| [Alteryx · Select Tool](https://help.alteryx.com/designer/current/en/tools/preparation/select-tool.html) | 可搜索字段、调整列类型和名称。 | 将真实列名和类型放到字段选择器中。重命名只改输出列，保留输入列名供核对。 |

## 交互草图

用[门店订单示例](../../examples/quickstart/store-orders.csv)导入销售汇总，先将第 4 行「件数」的「待确认」修正为 60。试运行后选中「按商品汇总」，再点输出中的 **630**。

```text
订单 → 计算销售额 → [按商品汇总] → 销售汇总表      分组  [商品 ▾]
                                                   求和  [销售额 · 数值 ▾]
                                                   命名  [总销售额]

输入 · 来自计算销售额   苹果 2 / 4 行 [清除筛选]     输出 · 2 行
商品    销量    单价    销售额                     商品    总销售额
苹果     120     3.5      420                      苹果       [630]
苹果      60     3.5      210                      香蕉        460
```

按分组键「商品 = 苹果」筛选左表，本轮高亮所选汇总行。下一步可同时高亮求和用的「销售额」列。点「计算销售额」再看 `销量 × 单价`。筛选仅影响当前预览，不改流程、导出或发布内容。若有多个分组字段，须同时匹配全部分组键。

## 采用的方案和后续空间

- **字段选择。** [汇总配置](../../frontend/src/components/PropertyPanel.tsx)可以从上游候选逐个加入分组字段，原来的逗号输入继续可用。聚合列和首末值的排序字段支持输入补全。以后可以继续优化数值列排序和缺列提醒。
- **节点对照。** [试运行面板](../../frontend/src/pages/flow/FlowEditorPage.tsx)保留 JSON 预览、定位和导出，另开[节点对照窗口](../../frontend/src/components/NodeInspector.tsx)。修改规则后对照使用上次运行的流程结构，重新试运行才会更新。
- **数据范围。** [节点输出信息](../../frontend/src/types.ts)区分截断、跳过和空表。只有样本时，筛选只显示可见明细，不用局部数据重算总额。分支标明分流前的整表。多路输入可分别选择查看。分组字段被隐藏时不启用分组明细。
