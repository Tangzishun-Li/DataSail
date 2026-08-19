# Run63 + Run64 归档索引

> 归档时间：2026-08-19
> 说明：Run63 和 Run64 是引擎功能扩展轮次，已全部合入 main (769e6c3)。

## Run63（5 卡 + INTEG）

| 卡 | 功能 | 分支 |
|---|------|------|
| A | transform rolling 窗口聚合（moving_avg/moving_sum/count） | data/t_7b1c9383 |
| B | 聚合新增 product（分组内连乘） | data/t_5b73520b |
| C | 校验新增 positive/negative | data/t_5f1665b5 |
| D | 窗口新增 percent_rank | data/t_a5f07661 |
| E | transform 新增 reindex（分组重编号） | data/t_c7ac542b |
| INTEG | 五卡合并收口 | data/t_16acafec |

## Run64（5 卡 + INTEG）

| 卡 | 功能 | 分支 |
|---|------|------|
| A | transform 新增 split_rows（分列展开） | data/t_88e8f786 |
| B | 聚合新增 mode/skew/kurtosis | data/t_e424927c |
| C | 窗口新增 ntile/first_value/last_value | data/t_86e984dd |
| D | 校验新增 date/ip_address/credit_card | data/t_3e8606d3 |
| E | 表达式新增 concat/reverse/clamp/title/map_value | data/t_a1f5a3a6 |
| INTEG | 五卡合并收口 | data/t_e82d753e |

## 合并记录

- main: bfe6e45 → 769e6c3（fast-forward）
- 测试：1721 passed，1 failed（Run58 遗留 webhook_daily_trend），1 skipped
- 分支清理：45 个 data/* + 5 个 wt/* 分支已删除，42 个 worktree 已清理
- Stash：2 个已 drop
