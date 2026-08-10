"""应用元信息 + 更新检查（O1）：公开接口，无需登录。

- GET /api/meta         → {name, version, environment}：版本号唯一来源（后端 config.py）
- GET /api/meta/updates → 配置了 UPDATE_URL 时拉取 {latest_version, notes?, release_notes?, download_url?}；
                          未配置返回 501，上游异常返回 502。

更新源两种格式（按 UPDATE_URL 自动识别）：
1. GitHub Releases API（https://api.github.com/repos/{owner}/{repo}/releases/latest）：
   自动解析 tag_name → latest_version、body → release_notes、
   assets 里优先安装包（.dmg/.exe/.msi/.appimage/.deb/.rpm）的 browser_download_url → download_url。
2. 自托管 JSON（{latest_version, notes?, release_notes?, download_url?}）：原样透传可选字段。
"""
from __future__ import annotations

import re

import httpx
from fastapi import APIRouter, HTTPException

from ..config import APP_NAME, APP_VERSION, settings

router = APIRouter(prefix="/api/meta", tags=["meta"])

# GitHub Releases latest API 的规范路径：https://api.github.com/repos/{owner}/{repo}/releases/latest
_GITHUB_RELEASES_RE = re.compile(r"^https?://api\.github\.com/repos/[^/]+/[^/]+/releases/latest$")
# 安装包扩展名（download_url 优先选这类 asset；无匹配时回退第一个可下载 asset）
_INSTALLER_RE = re.compile(r"\.(dmg|exe|msi|appimage|deb|rpm)$", re.IGNORECASE)


def _is_github_releases_api(url: str) -> bool:
    """UPDATE_URL 是否指向 GitHub Releases latest API。"""
    return bool(_GITHUB_RELEASES_RE.match(url))


def _github_download_url(assets: list) -> str | None:
    """从 GitHub release assets 挑下载链接：优先安装包扩展名，其次第一个可下载项。"""
    fallback: str | None = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        url = asset.get("browser_download_url")
        if not url:
            continue
        if fallback is None:
            fallback = url
        if _INSTALLER_RE.search(str(asset.get("name", ""))):
            return url
    return fallback


def parse_update(data: dict, url: str) -> dict:
    """解析更新源响应 → 统一响应结构。

    GitHub Releases API：tag_name/body/assets 映射；普通 JSON：latest_version 必填，
    notes / release_notes / download_url 可选透传。格式非法抛 ValueError（调用方转 502）。
    """
    if _is_github_releases_api(url):
        latest = data.get("tag_name")
        if not latest:
            raise ValueError("缺少 tag_name")
        result: dict = {"latest_version": str(latest)}
        if data.get("body"):
            result["release_notes"] = str(data["body"])
        download_url = _github_download_url(data.get("assets") or [])
        if download_url:
            result["download_url"] = download_url
        return result
    latest = data.get("latest_version")
    if not latest:
        raise ValueError("缺少 latest_version")
    result = {"latest_version": str(latest)}
    for key in ("notes", "release_notes", "download_url"):
        if data.get(key):
            result[key] = str(data[key])
    return result


@router.get("")
def meta() -> dict:
    """应用元信息：前端「关于」弹窗与版本展示统一从这里读。"""
    return {"name": APP_NAME, "version": APP_VERSION, "environment": settings.environment}


@router.get("/updates")
def check_updates() -> dict:
    """检查更新：GET UPDATE_URL（httpx 超时 3s），响应按 URL 形态解析（见 parse_update）。

    未配置更新源 → 501；上游不可达/格式非法 → 502（均带可读 detail）。
    """
    if not settings.update_url:
        raise HTTPException(status_code=501, detail="未配置更新源（UPDATE_URL）")
    try:
        resp = httpx.get(settings.update_url, timeout=3.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # 网络错误 / 非 2xx / JSON 解析失败
        raise HTTPException(status_code=502, detail=f"检查更新失败：{exc}") from exc
    try:
        return parse_update(data, settings.update_url)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=f"更新源返回格式无效（{exc}）") from exc
