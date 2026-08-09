# 电商经营分析 Demo（思维链基准）

18 节点长链：订单×商品×用户 → 毛利脚本计算 → 销售额分层 → 阈值分支（重点/潜力）→ 双路合并 → 排序 → TopN。
用于验证平台承载长流程的基准（横跨 6 层，打开时自动分层布局不重叠）。

流程 DSL 见 [flows/ecommerce_analysis.json](flows/ecommerce_analysis.json)（可在流程页直接「导入」，导入后需重选数据源）。

## 数据模型（SQLite，seed.py 生成，确定性数据）

- `products` 商品表：20 个商品（手机/笔记本/平板/耳机/外设/显示器/家电）
- `users` 用户表：12 个用户（vip 标记 + 城市）
- `orders` 订单表：220 条订单（跨 2026-01~02 两个月，含 PAID/CANCELLED 状态）

## 运行步骤

```bash
# 0. 前置：后端已启动（docker compose up 或本地 uvicorn）

# 1. 生成演示库
python3 seed.py

# 2. 一键搭建 + 端到端验证（登录 → 建数据源 → 建流程 → 试运行 → 发布 → Key → 开放端口调用 + 版本隔离）
python3 setup_demo.py
```

## 预期结果（setup_demo.py 打印）

- 试运行(2026-01, threshold=5000, top_n=5) → 19 节点全执行，输出 5 条，全部「重点」（2026-01 销售额 Top5 均 ≥ 5000）
- 开放端口调用 → 5 条按销售额降序（OPPO Find X7 居首，117749.61）
- 版本隔离：发布 v2 后 v1 仍可调用（2026-02 Top3 随参数变化）

## 一键校验

```bash
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 ../../scripts/validate_examples.py
```
