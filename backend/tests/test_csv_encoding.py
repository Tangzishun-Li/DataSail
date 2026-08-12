"""Run 38-B：CSV/Excel 文件节点与粘贴 CSV 编码支持（UTF-8 / GBK / GB18030）。

覆盖（对照卡验收）：
1) GBK 字节流 auto 检测成功（中文列不乱码、无 warning）；
2) 显式 gbk 成功；
3) 显式 utf-8 遇 GBK 字节 → 可读错误「文件不是有效的 UTF-8 编码」；
4) auto 全乱码 → 回退 UTF-8 宽松解码 + warning 挂 DataFrame.warning；
5) xlsx 忽略 encoding 参数（行为回归）；
6) 补充：BOM UTF-8、latin-1 兜底、未知编码、DSL 默认值、粘贴字符串不受影响、
   /api/files preview 端点 encoding 参数（显式成功 + 显式失败 400）。
"""
from __future__ import annotations

import io

import pytest

from app.engine.dsl import CsvSourceConfig, ExcelSourceConfig
from app.engine.nodes import execute_csv_source, parse_excel_bytes
from app.engine.nodes.sources import _decode_csv_text

GBK_TEXT = "姓名,城市\n张三,北京\n李四,上海\n"
# 张三=GBK D5C5 / 北京=B1B1BEA9：含 ≥0x80 且第二字节非 0x80-0xBF 的序列，
# 严格 UTF-8 解码必失败 → auto 会落到 GB18030 分支（而非误判 UTF-8）。
GBK_BYTES = GBK_TEXT.encode("gbk")


# ============ _decode_csv_text：探测链 ============

def test_decode_auto_detects_gbk():
    text, warning = _decode_csv_text(GBK_BYTES)
    assert warning is None
    assert text == GBK_TEXT


def test_decode_auto_prefers_bom_utf8():
    raw = b"\xef\xbb\xbf" + GBK_TEXT.encode("utf-8")
    text, warning = _decode_csv_text(raw)
    assert warning is None
    assert text == GBK_TEXT


def test_decode_auto_utf8_plain():
    text, warning = _decode_csv_text(GBK_TEXT.encode("utf-8"))
    assert warning is None
    assert text == GBK_TEXT


def test_decode_auto_fallback_warning_on_garbage():
    # \xc3 期待 UTF-8 续字节但 \x28 不是；GB18030 里 \xc3 是双字节首字节但 \x28 < 0x40 非法
    raw = b"\xc3\x28\xff"
    text, warning = _decode_csv_text(raw)
    assert warning == "编码自动检测失败，已按 UTF-8 宽松解码"
    assert "\ufffd" in text  # 宽松解码产生替换符


def test_decode_explicit_gbk():
    text, warning = _decode_csv_text(GBK_BYTES, "gbk")
    assert warning is None
    assert text == GBK_TEXT


def test_decode_explicit_utf8_on_gbk_raises_readable_error():
    with pytest.raises(RuntimeError, match="文件不是有效的 UTF-8 编码"):
        _decode_csv_text(GBK_BYTES, "utf-8")


def test_decode_explicit_gb18030_on_gbk():
    text, _ = _decode_csv_text(GBK_BYTES, "gb18030")
    assert text == GBK_TEXT


def test_decode_explicit_latin1_never_fails():
    # latin-1 永不失败：用户显式选它时原样透传字节（兜底出口）
    text, warning = _decode_csv_text(b"\xff\xfe", "latin-1")
    assert warning is None
    assert text == "\xff\xfe"


def test_decode_unknown_encoding_raises():
    with pytest.raises(RuntimeError, match="未知编码"):
        _decode_csv_text(GBK_BYTES, "gb2312x")


# ============ parse_excel_bytes：文件节点路径 ============

def test_parse_gbk_csv_auto_detect_success():
    df = parse_excel_bytes(GBK_BYTES, "名单.csv")
    assert df.warning == ""
    assert df.records[0]["姓名"] == "张三"
    assert df.records[1]["城市"] == "上海"


def test_parse_gbk_csv_explicit_gbk():
    df = parse_excel_bytes(GBK_BYTES, "名单.csv", encoding="gbk")
    assert df.warning == ""
    assert df.records[0]["姓名"] == "张三"
    assert df.records[1]["城市"] == "上海"


def test_parse_gbk_csv_explicit_utf8_raises_readable_error():
    with pytest.raises(RuntimeError, match="文件不是有效的 UTF-8 编码"):
        parse_excel_bytes(GBK_BYTES, "名单.csv", encoding="utf-8")


def test_parse_garbage_csv_auto_fallback_warning_on_df():
    df = parse_excel_bytes(b"\xc3\x28\xff", "乱码.csv")
    assert df.warning == "编码自动检测失败，已按 UTF-8 宽松解码"


def test_parse_utf8_csv_unchanged():
    df = parse_excel_bytes(GBK_TEXT.encode("utf-8"), "data.csv")
    assert df.warning == ""
    assert df.records[0]["姓名"] == "张三"


def test_parse_xlsx_ignores_encoding_param():
    """xlsx 为 zip 二进制：显式编码参数被忽略，行为与未传一致。"""
    import openpyxl

    buf = io.BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["姓名", "城市"])
    ws.append(["张三", "北京"])
    wb.save(buf)
    raw = buf.getvalue()

    df = parse_excel_bytes(raw, "数据.xlsx", encoding="gbk")
    assert df.warning == ""
    assert df.records[0]["姓名"] == "张三"
    assert df.records[0]["城市"] == "北京"


# ============ 粘贴 CSV（字符串路径）：encoding 不生效、行为不变 ============

def test_pasted_csv_string_encoding_keeps_behavior():
    df = execute_csv_source(
        CsvSourceConfig(csv_text=GBK_TEXT, delimiter=",", encoding="gbk")
    )
    assert df.records[0]["姓名"] == "张三"
    assert df.warning == ""


def test_dsl_encoding_defaults_auto():
    assert CsvSourceConfig().encoding == "auto"
    assert ExcelSourceConfig().encoding == "auto"


# ============ /api/files preview 端点：encoding 参数 ============

def _make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{tmp_path}/meta.db")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")
    from app import db as db_module

    db_module.configure(f"sqlite:///{tmp_path}/meta.db")
    db_module.init_db()
    from app.main import app

    from fastapi.testclient import TestClient

    return TestClient(app)


def test_preview_endpoint_encoding_param(tmp_path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    r = client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin123"}
    )
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    up = client.post(
        "/api/files",
        files={"file": ("名单.csv", GBK_BYTES, "text/csv")},
        headers=headers,
    )
    assert up.status_code == 201, up.text
    fid = up.json()["id"]

    # auto：上传后自动识别 GBK 成功
    r2 = client.get(f"/api/files/{fid}/preview", headers=headers)
    assert r2.status_code == 200
    body = r2.json()
    assert body["schema"][0]["name"] == "姓名"
    assert body["records"][0]["姓名"] == "张三"

    # 显式 gbk：同样成功
    r3 = client.get(f"/api/files/{fid}/preview?encoding=gbk", headers=headers)
    assert r3.status_code == 200
    assert r3.json()["records"][0]["姓名"] == "张三"

    # 显式 utf-8 遇 GBK → 400 + 可读错误
    r4 = client.get(f"/api/files/{fid}/preview?encoding=utf-8", headers=headers)
    assert r4.status_code == 400, r4.text
    assert "文件不是有效的 UTF-8 编码" in r4.text
