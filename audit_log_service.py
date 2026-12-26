from __future__ import annotations

from datetime import datetime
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

    
    def get_filter_options(self) -> dict[str, list[dict[str, Any]]]:
        """Lấy danh sách người thao tác và lô nhập cho bộ lọc."""

        try:
            response = self.db.rpc(
                "rpc_get_audit_log_filter_options",
                {},
            ).execute()

            data = response.data

            if not isinstance(data, dict):
                raise AuditLogServiceError(
                    "Dữ liệu bộ lọc nhật ký không hợp lệ."
                )

            actors = data.get("actors", [])
            batches = data.get("batches", [])

            if not isinstance(actors, list) or not isinstance(batches, list):
                raise AuditLogServiceError(
                    "Danh sách bộ lọc nhật ký không hợp lệ."
                )

            return {
                "actors": actors,
                "batches": batches,
            }

        except AuditLogServiceError:
            raise
        except Exception as exc:
            raise AuditLogServiceError(
                "Không thể tải danh sách bộ lọc nhật ký."
            ) from exc
    
    def get_change_logs(
        self,
        *,
        start_at: str | None = None,
        end_at: str | None = None,
        changed_by: str | None = None,
        operation: str | None = None,
        import_batch_id: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> list[dict[str, Any]]:
        """Đọc nhật ký thay đổi, có bộ lọc và phân trang."""

        if page < 1:
            raise AuditLogServiceError(
                "Số trang phải lớn hơn hoặc bằng 1."
            )

        if not 1 <= page_size <= 200:
            raise AuditLogServiceError(
                "Số dòng mỗi trang phải từ 1 đến 200."
            )

        if operation and operation not in {
            "insert",
            "update",
            "delete",
        }:
            raise AuditLogServiceError(
                "Thao tác lọc nhật ký không hợp lệ."
            )


        try:
            start_time = (
                datetime.fromisoformat(
                    start_at.replace("Z", "+00:00")
                )
                if start_at
                else None
            )

            end_time = (
                datetime.fromisoformat(
                    end_at.replace("Z", "+00:00")
                )
                if end_at
                else None
            )

            if start_time is not None and start_time.utcoffset() is None:
                raise AuditLogServiceError(
                    "Thời điểm bắt đầu phải có múi giờ."
                )

            if end_time is not None and end_time.utcoffset() is None:
                raise AuditLogServiceError(
                    "Thời điểm kết thúc phải có múi giờ."
                )

            if (
                start_time is not None
                and end_time is not None
                and start_time > end_time
            ):
                raise AuditLogServiceError(
                    "Thời điểm bắt đầu không được lớn hơn "
                    "thời điểm kết thúc."
                )

        except ValueError as exc:
            raise AuditLogServiceError(
                "Định dạng thời gian không hợp lệ. "
                "Vui lòng sử dụng ISO 8601."
            ) from exc

        
        start = (page - 1) * page_size
        end = start + page_size - 1

        try:
            query = (
                self.db
                .from_("data_change_logs")
                .select(
                    "id, entity_table, entity_id, operation, "
                    "old_data, new_data, changed_by, "
                    "import_batch_id, change_source, "
                    "change_reason, changed_at"
                )
            )

            if start_at:
                query = query.gte("changed_at", start_at)

            if end_at:
                query = query.lte("changed_at", end_at)

            if changed_by:
                query = query.eq("changed_by", changed_by)

            if operation:
                query = query.eq("operation", operation)

            if import_batch_id:
                query = query.eq(
                    "import_batch_id",
                    import_batch_id,
                )

            response = (
                query
                .order("changed_at", desc=True)
                .range(start, end)
                .execute()
            )

            return response.data or []

        except Exception as exc:
            raise AuditLogServiceError(
                "Không thể tải nhật ký thay đổi."
            ) from exc
