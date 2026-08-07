#!/usr/bin/env python3
"""生成电商演示库 ecommerce.db：products / users / orders 三表，用于思维链基准验证。"""
from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

random.seed(42)
DB = Path(__file__).parent / "ecommerce.db"

PRODUCTS = [
    ("华为 Mate 60 Pro", "手机", 4999, 6999),
    ("iPhone 15 Pro", "手机", 5999, 7999),
    ("小米 14", "手机", 3299, 3999),
    ("OPPO Find X7", "手机", 3499, 4299),
    ("vivo X100", "手机", 3299, 3999),
    ("MacBook Air M3", "笔记本", 6499, 8999),
    ("联想拯救者 Y7000P", "笔记本", 5999, 7299),
    ("华为 MateBook 14", "笔记本", 4799, 5699),
    ("iPad Air 6", "平板", 3499, 4799),
    ("小米平板 6 Pro", "平板", 1899, 2499),
    ("索尼 WH-1000XM5", "耳机", 1699, 2499),
    ("AirPods Pro 2", "耳机", 1399, 1899),
    ("华为 FreeBuds Pro 3", "耳机", 1099, 1499),
    ("罗技 MX Master 3S", "外设", 499, 699),
    ("机械键盘 K87", "外设", 199, 329),
    ("4K 显示器 27寸", "显示器", 1299, 1799),
    ("小米电视 S75", "家电", 2999, 3999),
    ("戴森 V12 吸尘器", "家电", 2299, 3399),
    ("美的变频空调", "家电", 1999, 2699),
    ("海尔 508L 冰箱", "家电", 2999, 3999),
]

USERS = [
    ("张三", True, "上海"), ("李四", False, "北京"), ("王五", True, "广州"), ("赵六", False, "深圳"),
    ("钱七", True, "杭州"), ("孙八", False, "成都"), ("周九", True, "武汉"), ("吴十", False, "南京"),
    ("郑一", True, "西安"), ("陈二", False, "重庆"), ("林三", True, "苏州"), ("何四", False, "长沙"),
]


def main() -> None:
    if DB.exists():
        DB.unlink()
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            cost_price REAL NOT NULL,
            sale_price REAL NOT NULL
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            vip INTEGER NOT NULL DEFAULT 0,
            city TEXT NOT NULL
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            product_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            qty INTEGER NOT NULL,
            amount REAL NOT NULL,
            status TEXT NOT NULL,
            order_month TEXT NOT NULL,
            order_date TEXT NOT NULL,
            FOREIGN KEY (product_id) REFERENCES products(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        """
    )
    cur.executemany("INSERT INTO products(name, category, cost_price, sale_price) VALUES (?,?,?,?)", PRODUCTS)
    cur.executemany("INSERT INTO users(name, vip, city) VALUES (?,?,?)", USERS)

    months = ["2026-01", "2026-02"]
    rows = []
    oid = 1
    for month in months:
        year, mon = map(int, month.split("-"))
        for _ in range(110):
            pid = random.randint(1, len(PRODUCTS))
            uid = random.randint(1, len(USERS))
            qty = random.randint(1, 5)
            sale = PRODUCTS[pid - 1][3]
            amount = round(sale * qty * random.choice([0.88, 0.9, 0.95, 1.0]), 2)
            status = random.choices(["PAID", "PAID", "PAID", "PENDING", "CANCELLED"], weights=[45, 30, 15, 5, 5])[0]
            day = random.randint(1, 28)
            rows.append((oid, pid, uid, qty, amount, status, month, f"{year}-{mon:02d}-{day:02d}"))
            oid += 1
    cur.executemany(
        "INSERT INTO orders(id, product_id, user_id, qty, amount, status, order_month, order_date) VALUES (?,?,?,?,?,?,?,?)",
        rows,
    )
    cur.execute("CREATE INDEX idx_orders_month ON orders(order_month)")
    cur.execute("CREATE INDEX idx_orders_status ON orders(status)")
    conn.commit()
    conn.close()
    print(f"[ok] 生成 {DB}：{len(PRODUCTS)} 商品 / {len(USERS)} 用户 / {len(rows)} 订单")


if __name__ == "__main__":
    main()
