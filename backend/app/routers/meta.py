"""应用元信息 + 更新检查（O1）：公开接口，无需登录。

- GET /api/meta         → {name, version, environment}：版本号唯一来源（后端 config.py）
- GET /api/meta/updates → 配置了 UPDATE_URL 时拉取 {latest_version, notes?}；
                          未配置返回 501，上游异常返回 502。
"""
from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException

from ..config import APP_NAME, APP_VERSION, settings

router = APIRouter(prefix="/api/meta", tags=["meta"])


@router.get("")
def meta() -> dict:
    """应用元信息：前端「关于」弹窗与版本展示统一从这里读。"""
    return {"name": APP_NAME, "version": APP_VERSION, "environment": settings.environment}


@router.get("/updates")
def check_updates() -> dict:
    """检查更新：GET UPDATE_URL 指向的 JSON（{latest_version, notes?}），httpx 超时 3s。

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
    latest = data.get("latest_version")
    if not latest:
        raise HTTPException(status_code=502, detail="更新源返回格式无效（缺少 latest_version）")
    result: dict = {"latest_version": str(latest)}
    if data.get("notes"):
        result["notes"] = str(data["notes"])
    return result
