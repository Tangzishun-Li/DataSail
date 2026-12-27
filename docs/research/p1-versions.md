# P1 版本调研 · 恢复一个旧版本，谁会受到影响？

**[版本历史](../../frontend/src/components/VersionHistoryModal.tsx)已同时提供「恢复到草稿」和「回滚并发布」。** 前者可以在确认前查看草稿差异，后者立即生成新版本。下面的发布影响预览和子流程版本绑定仍待评审。[返回编辑器方案](../editor-plan.md)

## 两个可借鉴的做法

- n8n 在编辑时自动保存草稿，生产执行使用已发布版本。发布按钮会区分已同步、存在待发布改动等状态。[n8n 保存与发布](https://docs.n8n.io/workflows/publish/)
- Power Automate 的解决方案云端流允许用户先查看历史版本，确认后将其恢复为新草稿。[Microsoft 版本恢复说明](https://learn.microsoft.com/en-us/power-automate/drafts-versioning#version-restore)

## 目标体验与后续规划

假设日报最近发布到 v2，店长想找回 v1 的计算规则。

1. **看清现状。** 顶栏显示「草稿已保存 · 有待发布改动 · 最近发布 v2」。保存状态只反映本地修改是否写入服务端，待发布状态取决于草稿与 v2 的内容差异。首次发布前显示「尚未发布」。
2. **预览并恢复。** 从历史记录选 v1，按「当前草稿 → v1」展示即将被覆盖的规则和输出列。等自动保存结束后再确认。读取 v1 的流程定义，保留当前名称、说明和标签，走普通草稿保存。若保存失败，保留原编辑内容并提示重试。成功后标记旧结果已过期，最近发布仍为 v2。
3. **决定是否发布。** 试运行后可以直接导出。选择发布时，按「v2 → 当前草稿」展示变更、受影响的引用和即将清理的版本。确认后返回 v3 的新地址，可复制给调用方。保留下来的 v1、v2 地址继续运行各自的定义。

现有[版本对比接口](../../backend/app/routers/flows.py)可支持两个方向。恢复预览用 `versions/v1/diff?against=current`，发布预览用 `versions/current/diff?against=v2`。这里的 `current` 表示已保存的草稿，`current_version` 表示最近发布的版本号。

## 旧地址和兼容边界

| 场景 | 当前行为与建议 |
| --- | --- |
| 已有调用方 | [开放接口](../../backend/app/routers/open.py)按 `/api/open/{flow_id}/{version}` 精确查找版本。保留原地址、访问控制和停用状态，缺失版本返回 404，禁止自动跳到新版。 |
| 旧版回滚 | 保留 [`POST /api/flows/{id}/rollback/{version}`](../../backend/app/routers/flows.py) 的立即发布和审计语义。界面保留独立操作按钮。「恢复到草稿」只读取历史定义并[保存草稿](../../backend/app/routers/flows.py)，不调用该接口。 |
| 数据和子流程 | 版本固定主流程定义。运行时仍会[读取数据源和文件](../../backend/app/runner.py)，数据变化或文件缺失会影响结果。[子流程节点](../../backend/app/engine/engine.py)还会读取[目标流程当前草稿](../../backend/app/runner.py)。恢复确认已提示这一影响，后续可让新发布的父流程显式绑定子流程版本。旧版保留原行为，迁移时单独确认。 |
| 历史保留 | [每条流程默认保留最近 50 版，最少可设为 10 版](../../backend/app/settings_store.py)。[发布和回滚发布都会清理超限旧版](../../backend/app/routers/flows.py)。默认设置下首次发布 v51 会清理 v1，旧地址失效，绑定 v1 的[定时任务](../../backend/app/scheduler.py)也会失败。建议服务端在确认前列出将清理的版本、地址及关联任务，允许取消并先迁移。外部调用方未必能全部识别。 |
