
from __future__ import annotations

from typing import Any, Mapping

from postgrest import SyncPostgrestClient


class AuditLogServiceError(Exception):
    """Lỗi khi truy cập nhật ký thay đổi."""


class AuditLogService:
    """Dịch vụ chỉ đọc nhật ký thay đổi bằng quyền của người dùng."""

    def __init__(
        self,
        *,
        supabase_url: str,
        anon_key: str,
        access_token: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not supabase_url or not anon_key:
            raise AuditLogServiceError(
                "Thiếu SUPABASE_URL hoặc SUPABASE_ANON_KEY."
            )

        if not access_token:
            raise AuditLogServiceError(
                "Thiếu access token của người dùng."
            )

        self.url = supabase_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

        self.db = SyncPostgrestClient(
            f"{self.url}/rest/v1",
            headers={
                "apikey": anon_key,
                "Authorization": f"Bearer {access_token}",
            },
            timeout=timeout_seconds,
        )

    @classmethod
    def from_streamlit_secrets(
        cls,
        secrets: Mapping[str, Any],
        access_token: str,
    ) -> "AuditLogService":
        return cls(
            supabase_url=str(secrets.get("SUPABASE_URL", "")),
            anon_key=str(secrets.get("SUPABASE_ANON_KEY", "")),
            access_token=access_token,
        )
