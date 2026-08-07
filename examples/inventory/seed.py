#!/usr/bin/env python3
"""进销存演示库初始化：生成 inventory.db（商品 / 入库 / 出库 三张表）。

用法：
    python3 seed.py                # 生成 ./inventory.db（覆盖）
    python3 seed.py /path/to.db    # 指定输出路径

生成的数据是确定性（固定日期）的，便于流程结果对照。
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

# 商品：名称 / 分类 / 进价 / 售价
PRODUCTS = [
    ("可口可乐 330ml", "饮料", 1.8, 3.0),
    ("农夫山泉 550ml", "饮料", 1.2, 2.0),
    ("乐事薯片 原味", "零食", 3.5, 6.0),
    ("奥利奥饼干", "零食", 4.2, 7.5),
    ("维达抽纸 3层", "日用", 2.8, 5.0),
    ("蓝月亮洗衣液 1kg", "日用", 12.0, 19.9),
    ("双汇火腿肠", "食品", 2.2, 4.0),
    ("金龙鱼食用油 5L", "食品", 38.0, 49.9),
]

# 入库单：(商品序号, 数量, 单价, 距 2026-07-31 的天数)
PURCHASES = [
    (0, 100, 1.8, 60), (1, 80, 1.2, 60), (2, 60, 3.5, 58), (3, 40, 4.2, 58),
    (4, 40, 2.8, 55), (5, 30, 12.0, 55), (6, 30, 2.2, 50), (7, 25, 38.0, 50),
    (0, 120, 1.8, 40), (1, 100, 1.2, 38), (2, 80, 3.4, 36), (3, 20, 4.2, 33),
    (4, 50, 2.7, 30), (5, 40, 11.8, 25), (6, 40, 2.2, 20), (7, 30, 37.5, 15),
]

# 出库单：(商品序号, 数量, 单价, 距 2026-07-31 的天数)
# 奥利奥(3) 库存 15、双汇火腿肠(6) 库存 7 —— 低于默认阈值 20，触发预警
SALES = [
    (0, 12, 3.0, 59), (0, 8, 3.0, 45), (0, 15, 3.0, 30), (0, 10, 3.0, 12),
    (1, 20, 2.0, 55), (1, 14, 2.0, 28), (1, 9, 2.0, 5),
    (2, 10, 6.0, 52), (2, 6, 5.8, 21), (2, 8, 6.0, 3),
    (3, 30, 7.5, 48), (3, 7, 7.5, 18), (3, 8, 7.5, 2),
    (4, 5, 5.0, 42), (4, 4, 5.0, 14),
    (5, 2, 19.9, 35), (5, 1, 19.9, 8),
    (6, 25, 4.0, 40), (6, 18, 4.0, 16), (6, 20, 4.0, 4),
    (7, 3, 49.9, 25), (7, 2, 49.9, 6),
]


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "inventory.db")
    base = date(2026, 7, 31)

    conn = sqlite3.connect(out)
    conn.executescript(
        """
        DROP TABLE IF EXISTS products;
        DROP TABLE IF EXISTS purchase_in;
        DROP TABLE IF EXISTS sale_out;
        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            cost_price REAL NOT NULL,
            sale_price REAL NOT NULL
        );
        CREATE TABLE purchase_in (
            id INTEGER PRIMARY KEY,
            product_id INTEGER NOT NULL REFERENCES products(id),
            qty INTEGER NOT NULL,
            unit_cost REAL NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE sale_out (
            id INTEGER PRIMARY KEY,
            product_id INTEGER NOT NULL REFERENCES products(id),
            qty INTEGER NOT NULL,
            unit_price REAL NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.executemany(
        "INSERT INTO products (name, category, cost_price, sale_price) VALUES (?, ?, ?, ?)",
        PRODUCTS,
    )
    conn.executemany(
        "INSERT INTO purchase_in (product_id, qty, unit_cost, created_at) VALUES (?, ?, ?, ?)",
        [(pid + 1, qty, cost, (base - timedelta(days=days)).isoformat()) for pid, qty, cost, days in PURCHASES],
    )
    conn.executemany(
        "INSERT INTO sale_out (product_id, qty, unit_price, created_at) VALUES (?, ?, ?, ?)",
        [(pid + 1, qty, price, (base - timedelta(days=days)).isoformat()) for pid, qty, price, days in SALES],
    )
    conn.commit()
    conn.close()
    print(f"已生成演示库: {out.resolve()}")
    print(f"  商品 {len(PRODUCTS)} 条 / 入库 {len(PURCHASES)} 条 / 出库 {len(SALES)} 条")


if __name__ == "__main__":
    main()
