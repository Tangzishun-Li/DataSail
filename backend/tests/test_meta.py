"""O1 元信息与更新检查接口测试：/api/meta + /api/meta/updates。

覆盖：meta 内容正确（公开无需登录）；未配置 UPDATE_URL → 501；
配置后 mock httpx 返回新版本 / 上游失败 502 / 格式非法 502。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.config import APP_NAME, APP_VERSION
from app.routers import meta as meta_module


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """与 test_api.py 相同的最小客户端（临时 SQLite 元库）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_settings(monkeypatch):
    """每个用例前把 settings 复位到确定状态（config 模块级单例，需显式覆盖）。"""
    monkeypatch.setattr(meta_module.settings, "update_url", "")
    monkeypatch.setattr(meta_module.settings, "environment", "test")


class _FakeResp:
    def __init__(self, payload: dict, status: int = 200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            from httpx import HTTPStatusError

            raise HTTPStatusError("upstream error", request=None, response=self)

    def json(self):
        return self._payload


def test_meta_public_and_content(client):
    """公开接口（无 token）+ 内容正确：name/version 来自 config 单一来源。"""
    r = client.get("/api/meta")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == APP_NAME == "DataSail"
    assert body["version"] == APP_VERSION == "1.4.1"
    assert body["environment"] == "test"


def test_meta_updates_not_configured_501(client):
    """未配置 UPDATE_URL → 501 明确提示，不报错。"""
    r = client.get("/api/meta/updates")
    assert r.status_code == 501
    assert r.json() == {"detail": "未配置更新源（UPDATE_URL）"}


def test_meta_updates_configured_returns_latest(client, monkeypatch):
    """配置 UPDATE_URL 且上游正常 → 透传 latest_version / notes。"""
    monkeypatch.setattr(meta_module.settings, "update_url", "https://example.com/updates.json")
    monkeypatch.setattr(
        "httpx.get", lambda url, timeout: _FakeResp({"latest_version": "0.3.0", "notes": "修复若干问题"})
    )
    r = client.get("/api/meta/updates")
    assert r.status_code == 200
    assert r.json() == {"latest_version": "0.3.0", "notes": "修复若干问题"}


def test_meta_updates_without_notes(client, monkeypatch):
    """上游 JSON 无 notes → 只返回 latest_version。"""
    monkeypatch.setattr(meta_module.settings, "update_url", "https://example.com/updates.json")
    monkeypatch.setattr("httpx.get", lambda url, timeout: _FakeResp({"latest_version": "0.2.0"}))
    r = client.get("/api/meta/updates")
    assert r.status_code == 200
    assert r.json() == {"latest_version": "0.2.0"}


def test_meta_updates_upstream_failure_502(client, monkeypatch):
    """上游网络错误 / 非 2xx → 502 可读提示。"""
    monkeypatch.setattr(meta_module.settings, "update_url", "https://example.com/updates.json")

    # 网络异常（超时/连接失败）
    import httpx

    def boom(url, timeout):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr("httpx.get", boom)
    r = client.get("/api/meta/updates")
    assert r.status_code == 502
    assert "检查更新失败" in r.json()["detail"]

    # 上游 500
    monkeypatch.setattr("httpx.get", lambda url, timeout: _FakeResp({"error": "boom"}, status=500))
    r = client.get("/api/meta/updates")
    assert r.status_code == 502


def test_meta_updates_invalid_payload_502(client, monkeypatch):
    """上游返回缺 latest_version 的 JSON → 502 格式提示。"""
    monkeypatch.setattr(meta_module.settings, "update_url", "https://example.com/updates.json")
    monkeypatch.setattr("httpx.get", lambda url, timeout: _FakeResp({"foo": "bar"}))
    r = client.get("/api/meta/updates")
    assert r.status_code == 502
    assert "latest_version" in r.json()["detail"]


# ---------- J2 更新体验：GitHub Releases API 解析 + 新字段 ----------

GITHUB_URL = "https://api.github.com/repos/example/datasail/releases/latest"


def test_meta_updates_github_releases_parse(client, monkeypatch):
    """UPDATE_URL 指向 GitHub Releases latest API → 自动解析 tag_name/body/assets。"""
    monkeypatch.setattr(meta_module.settings, "update_url", GITHUB_URL)
    monkeypatch.setattr(
        "httpx.get",
        lambda url, timeout: _FakeResp(
            {
                "tag_name": "v1.3.0",
                "name": "v1.3.0",
                "body": "新版本特性：\n- 发现新版本弹窗\n- 一键跳转下载",
                "assets": [
                    {"name": "source.zip", "browser_download_url": "https://github.com/example/datasail/archive/refs/tags/v1.3.0.zip"},
                    {"name": "DataSail_1.3.0.dmg", "browser_download_url": "https://github.com/example/datasail/releases/download/v1.3.0/DataSail_1.3.0.dmg"},
                ],
            }
        ),
    )
    r = client.get("/api/meta/updates")
    assert r.status_code == 200
    body = r.json()
    assert body["latest_version"] == "v1.3.0"
    assert body["release_notes"] == "新版本特性：\n- 发现新版本弹窗\n- 一键跳转下载"
    assert body["download_url"] == "https://github.com/example/datasail/releases/download/v1.3.0/DataSail_1.3.0.dmg"


def test_meta_updates_github_prefers_installer_asset(client, monkeypatch):
    """GitHub assets 乱序 → 优先选安装包扩展名（.exe），而非第一个 asset。"""
    monkeypatch.setattr(meta_module.settings, "update_url", GITHUB_URL)
    monkeypatch.setattr(
        "httpx.get",
        lambda url, timeout: _FakeResp(
            {
                "tag_name": "v1.3.0",
                "body": "fix",
                "assets": [
                    {"name": "checksums.txt", "browser_download_url": "https://x/checksums.txt"},
                    {"name": "DataSail-Setup-1.3.0.exe", "browser_download_url": "https://x/DataSail-Setup-1.3.0.exe"},
                ],
            }
        ),
    )
    body = client.get("/api/meta/updates").json()
    assert body["download_url"] == "https://x/DataSail-Setup-1.3.0.exe"


def test_meta_updates_github_without_assets(client, monkeypatch):
    """GitHub release 无 assets → 响应无 download_url 字段，release_notes 仍在。"""
    monkeypatch.setattr(meta_module.settings, "update_url", GITHUB_URL)
    monkeypatch.setattr("httpx.get", lambda url, timeout: _FakeResp({"tag_name": "v1.3.0", "body": "fix"}))
    body = client.get("/api/meta/updates").json()
    assert body == {"latest_version": "v1.3.0", "release_notes": "fix"}


def test_meta_updates_github_missing_tag_name_502(client, monkeypatch):
    """GitHub 响应缺 tag_name → 502 格式提示（含字段名）。"""
    monkeypatch.setattr(meta_module.settings, "update_url", GITHUB_URL)
    monkeypatch.setattr("httpx.get", lambda url, timeout: _FakeResp({"body": "fix"}))
    r = client.get("/api/meta/updates")
    assert r.status_code == 502
    assert "tag_name" in r.json()["detail"]


def test_meta_updates_plain_json_new_fields_passthrough(client, monkeypatch):
    """自托管 JSON 显式提供 release_notes/download_url → 原样透传（不破坏旧 notes 兼容）。"""
    monkeypatch.setattr(meta_module.settings, "update_url", "https://example.com/updates.json")
    monkeypatch.setattr(
        "httpx.get",
        lambda url, timeout: _FakeResp(
            {
                "latest_version": "0.3.0",
                "notes": "旧字段",
                "release_notes": "新字段说明",
                "download_url": "https://example.com/datasail/DataSail-0.3.0.dmg",
            }
        ),
    )
    body = client.get("/api/meta/updates").json()
    assert body == {
        "latest_version": "0.3.0",
        "notes": "旧字段",
        "release_notes": "新字段说明",
        "download_url": "https://example.com/datasail/DataSail-0.3.0.dmg",
    }
