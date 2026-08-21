"""表单数据同步服务（Run65 Phase 7-5）。

核心函数 sync_form_responses(form_id, db)：
1. 读取 FormSyncConfig（目标平台 + 配置 + 上次同步时间）
2. 查询新回复（created_at > last_synced_at）
3. 根据平台选择同步器推送
4. 更新 last_synced_at + 写同步日志

每个平台同步器独立类，实现 sync(records) -> SyncResult。
"""
from __future__ import annotations

import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..models import FormResponse, _now
from ..models.form_sync import FormSyncConfig, FormSyncLog

logger = logging.getLogger(__name__)

UTC = timezone.utc


@dataclass
class SyncResult:
    """同步结果。"""
    success: bool
    record_count: int = 0
    error: str | None = None
    duration_ms: int = 0


class BasePlatformSyncer(ABC):
    """平台同步器基类。"""

    @abstractmethod
    def sync(
        self,
        records: list[dict],
        config_json: dict,
        field_mapping: dict[str, str],
    ) -> SyncResult:
        ...


class FeishuSyncer(BasePlatformSyncer):
    """飞书多维表格同步器。

    API: POST /open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create
    """

    def sync(
        self,
        records: list[dict],
        config_json: dict,
        field_mapping: dict[str, str],
    ) -> SyncResult:
        if not records:
            return SyncResult(success=True, record_count=0)

        app_token = config_json.get("app_token", "")
        table_id = config_json.get("table_id", "")
        app_id = config_json.get("app_id", "")
        app_secret = config_json.get("app_secret", "")

        if not all([app_token, table_id, app_id, app_secret]):
            return SyncResult(success=False, error="飞书配置不完整：缺少 app_token/table_id/app_id/app_secret")

        t0 = time.monotonic()
        try:
            # 获取 tenant_access_token
            token_resp = httpx.post(
                "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                json={"app_id": app_id, "app_secret": app_secret},
                timeout=10.0,
            )
            token_resp.raise_for_status()
            token_data = token_resp.json()
            if token_data.get("code") != 0:
                return SyncResult(success=False, error=f"获取飞书 token 失败: {token_data.get('msg', '')}")
            access_token = token_data["tenant_access_token"]

            # 构建记录
            feishu_records = []
            for rec in records:
                fields = {}
                for ds_field, col_name in field_mapping.items():
                    val = rec.get(ds_field, "")
                    if isinstance(val, (list, dict)):
                        val = json.dumps(val, ensure_ascii=False)
                    fields[col_name] = val
                feishu_records.append({"fields": fields})

            # 批量创建（飞书 API 单次最多 500 条）
            total_created = 0
            for i in range(0, len(feishu_records), 500):
                batch = feishu_records[i : i + 500]
                resp = httpx.post(
                    f"https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create",
                    json={"records": batch},
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=30.0,
                )
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") != 0:
                    return SyncResult(success=False, error=f"飞书写入失败: {data.get('msg', '')}")
                total_created += len(batch)

            duration = int((time.monotonic() - t0) * 1000)
            return SyncResult(success=True, record_count=total_created, duration_ms=duration)
        except Exception as e:
            duration = int((time.monotonic() - t0) * 1000)
            return SyncResult(success=False, error=str(e)[:500], duration_ms=duration)


class AirtableSyncer(BasePlatformSyncer):
    """Airtable 同步器。

    API: POST https://api.airtable.com/v0/{base_id}/{table_id}
    """

    def sync(
        self,
        records: list[dict],
        config_json: dict,
        field_mapping: dict[str, str],
    ) -> SyncResult:
        if not records:
            return SyncResult(success=True, record_count=0)

        api_key = config_json.get("api_key", "")
        base_id = config_json.get("base_id", "")
        table_id = config_json.get("table_id", "")

        if not all([api_key, base_id, table_id]):
            return SyncResult(success=False, error="Airtable 配置不完整：缺少 api_key/base_id/table_id")

        t0 = time.monotonic()
        try:
            airtable_records = []
            for rec in records:
                fields = {}
                for ds_field, col_name in field_mapping.items():
                    val = rec.get(ds_field, "")
                    if isinstance(val, (list, dict)):
                        val = json.dumps(val, ensure_ascii=False)
                    fields[col_name] = str(val) if val is not None else ""
                airtable_records.append({"fields": fields})

            total_created = 0
            for i in range(0, len(airtable_records), 10):
                batch = airtable_records[i : i + 10]
                resp = httpx.post(
                    f"https://api.airtable.com/v0/{base_id}/{table_id}",
                    json={"records": batch},
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    timeout=30.0,
                )
                resp.raise_for_status()
                data = resp.json()
                total_created += len(data.get("records", []))

            duration = int((time.monotonic() - t0) * 1000)
            return SyncResult(success=True, record_count=total_created, duration_ms=duration)
        except Exception as e:
            duration = int((time.monotonic() - t0) * 1000)
            return SyncResult(success=False, error=str(e)[:500], duration_ms=duration)


class GoogleSheetsSyncer(BasePlatformSyncer):
    """Google Sheets 同步器。

    API: POST https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/{range}:append
    """

    def sync(
        self,
        records: list[dict],
        config_json: dict,
        field_mapping: dict[str, str],
    ) -> SyncResult:
        if not records:
            return SyncResult(success=True, record_count=0)

        service_account_json = config_json.get("service_account_json", "")
        spreadsheet_id = config_json.get("spreadsheet_id", "")
        sheet_name = config_json.get("sheet_name", "Sheet1")

        if not all([service_account_json, spreadsheet_id]):
            return SyncResult(success=False, error="Google Sheets 配置不完整：缺少 service_account_json/spreadsheet_id")

        t0 = time.monotonic()
        try:
            import jwt

            sa_info = json.loads(service_account_json) if isinstance(service_account_json, str) else service_account_json
            now = int(time.time())
            payload = {
                "iss": sa_info["client_email"],
                "scope": "https://www.googleapis.com/auth/spreadsheets",
                "aud": "https://oauth2.googleapis.com/token",
                "iat": now,
                "exp": now + 3600,
            }
            signed_jwt = jwt.encode(payload, sa_info["private_key"], algorithm="RS256")

            token_resp = httpx.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": signed_jwt,
                },
                timeout=10.0,
            )
            token_resp.raise_for_status()
            access_token = token_resp.json()["access_token"]

            # 构建行数据
            header = [field_mapping.get(ds_field, ds_field) for ds_field in field_mapping]
            rows = [header]
            for rec in records:
                row = [str(rec.get(ds_field, "")) for ds_field in field_mapping]
                rows.append(row)

            resp = httpx.post(
                f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/{sheet_name}:append",
                params={"valueInputOption": "USER_ENTERED"},
                json={"values": rows},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                timeout=30.0,
            )
            resp.raise_for_status()

            duration = int((time.monotonic() - t0) * 1000)
            return SyncResult(success=True, record_count=len(records), duration_ms=duration)
        except Exception as e:
            duration = int((time.monotonic() - t0) * 1000)
            return SyncResult(success=False, error=str(e)[:500], duration_ms=duration)


# ── 同步器注册表 ──

SYNCERS: dict[str, BasePlatformSyncer] = {
    "feishu": FeishuSyncer(),
    "airtable": AirtableSyncer(),
    "google_sheets": GoogleSheetsSyncer(),
}


def get_syncer(platform: str) -> BasePlatformSyncer | None:
    """根据平台名获取同步器。"""
    return SYNCERS.get(platform)


def sync_form_responses(form_id: int, db: Session) -> SyncResult:
    """核心同步函数：查询新回复 → 推送到外部平台 → 写日志。"""
    config = db.query(FormSyncConfig).filter(FormSyncConfig.form_id == form_id).first()
    if not config or not config.enabled:
        return SyncResult(success=True, record_count=0, error="未配置同步或已停用")

    # 查询新回复
    query = db.query(FormResponse).filter(FormResponse.form_id == form_id)
    if config.last_synced_at:
        query = query.filter(FormResponse.created_at > config.last_synced_at)
    responses = query.order_by(FormResponse.created_at).all()

    if not responses:
        config.last_synced_at = _now()
        config.updated_at = _now()
        db.commit()
        return SyncResult(success=True, record_count=0)

    syncer = get_syncer(config.platform)
    if not syncer:
        result = SyncResult(success=False, error=f"不支持的平台: {config.platform}")
    else:
        records = [r.answers for r in responses if isinstance(r.answers, dict)]
        result = syncer.sync(records, config.config_json, config.field_mapping)

    config.last_synced_at = _now()
    config.last_sync_status = "success" if result.success else "failed"
    config.last_sync_count = result.record_count
    config.last_sync_error = result.error
    config.updated_at = _now()

    log = FormSyncLog(
        sync_config_id=config.id,
        status="success" if result.success else "failed",
        record_count=result.record_count,
        error_message=result.error,
        duration_ms=result.duration_ms,
    )
    db.add(log)

    # 保留最近 50 条日志
    old_logs = (
        db.query(FormSyncLog)
        .filter(FormSyncLog.sync_config_id == config.id)
        .order_by(FormSyncLog.created_at.desc())
        .offset(50)
        .all()
    )
    for old in old_logs:
        db.delete(old)

    db.commit()
    logger.info(
        "form sync completed form_id=%s platform=%s status=%s count=%s duration_ms=%s",
        form_id, config.platform, result.success, result.record_count, result.duration_ms,
    )
    return result
