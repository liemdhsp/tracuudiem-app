
"""Server-side administration service for the THPT Tan Chau grades app."""

from __future__ import annotations

import httpx

from dataclasses import dataclass
from typing import Any, Mapping

from postgrest import SyncPostgrestClient

from auth_service import AuthServiceError, SupabaseAuthService


class AdminServiceError(RuntimeError):
    """Raised when an administrative operation is not allowed or fails."""


@dataclass(frozen=True)
class ManagedUser:
    user_id: str
    full_name: str
    email: str
    role: str
    is_active: bool


class AdminService:
    """Performs server-side admin authorization and account management."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        auth_service: SupabaseAuthService,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not supabase_url or not service_role_key:
            raise AdminServiceError(
                "Thiếu cấu hình Supabase dành cho quản trị viên."
            )

        self.url = supabase_url.rstrip("/")
        self.auth_service = auth_service
        self.timeout_seconds = timeout_seconds
        self.db = SyncPostgrestClient(
            f"{self.url}/rest/v1",
            headers={
                "apikey": service_role_key,
                "Authorization": f"Bearer {service_role_key}",
            },
            timeout=timeout_seconds,
        )

    @classmethod
    def from_streamlit_secrets(
        cls,
        secrets: Mapping[str, Any],
        auth_service: SupabaseAuthService,
    ) -> "AdminService":
        return cls(
            supabase_url=str(secrets.get("SUPABASE_URL", "")),
            service_role_key=str(
                secrets.get("SUPABASE_SERVICE_ROLE_KEY", "")
            ),
            auth_service=auth_service,
        )

    def verify_admin(self, access_token: str) -> str:
        """Verify the Auth identity and require an active admin profile."""

        if not isinstance(access_token, str) or not access_token.strip():
            raise AdminServiceError(
                "Phiên đăng nhập không hợp lệ. Vui lòng đăng nhập lại."
            )

        try:
            actor_headers = {
                "apikey": self.auth_service.anon_key,
                "Authorization": f"Bearer {access_token.strip()}",
                "Content-Type": "application/json",
            }

            response = httpx.get(
                f"{self.url}/auth/v1/user",
                headers=actor_headers,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            auth_user = response.json()
            user_id = str(auth_user.get("id", "")).strip()

            if not user_id:
                raise AdminServiceError(
                    "Không xác định được tài khoản đang đăng nhập."
                )

            result = (
                self.db.table("user_profiles")
                .select("id, role, is_active")
                .eq("id", user_id)
                .limit(1)
                .execute()
            )

        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể xác minh quyền quản trị. "
                "Vui lòng đăng nhập lại hoặc thử sau."
            ) from exc

        profiles = result.data or []

        if not profiles:
            raise AdminServiceError(
                "Tài khoản chưa có hồ sơ trong hệ thống."
            )

        profile = profiles[0]

        if profile.get("is_active") is not True:
            raise AdminServiceError(
                "Tài khoản đã bị vô hiệu hóa."
            )

        if profile.get("role") != "admin":
            raise AdminServiceError(
                "Bạn không có quyền thực hiện chức năng quản trị."
            )

        return user_id

    def list_users(self, access_token: str) -> list[ManagedUser]:
        """Return user profiles only after verifying admin permission."""

        self.verify_admin(access_token)

        try:
            response = (
                self.db.table("user_profiles")
                .select("id, full_name, email, role, is_active")
                .order("full_name")
                .execute()
            )
        except Exception as exc:
            raise AdminServiceError(
                "Không thể tải danh sách tài khoản."
            ) from exc

        users: list[ManagedUser] = []

        for row in response.data or []:
            email = str(row.get("email") or "").strip()

            if not email:
                continue

            users.append(
                ManagedUser(
                    user_id=str(row.get("id") or ""),
                    full_name=str(row.get("full_name") or ""),
                    email=email,
                    role=str(row.get("role") or ""),
                    is_active=row.get("is_active") is True,
                )
            )

        return users

    def send_recovery_email(
        self,
        access_token: str,
        target_user_id: str,
    ) -> None:
        """Send recovery email to a database-verified target account."""

        self.verify_admin(access_token)

        target_user_id = (
            target_user_id.strip()
            if isinstance(target_user_id, str)
            else ""
        )

        if not target_user_id:
            raise AdminServiceError(
                "Vui lòng chọn tài khoản cần khôi phục mật khẩu."
            )

        try:
            response = (
                self.db.table("user_profiles")
                .select("id, email, is_active")
                .eq("id", target_user_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise AdminServiceError(
                "Không thể xác minh tài khoản cần khôi phục."
            ) from exc

        targets = response.data or []

        if not targets:
            raise AdminServiceError(
                "Không tìm thấy tài khoản được chọn."
            )

        target = targets[0]

        if target.get("is_active") is not True:
            raise AdminServiceError(
                "Không thể gửi email cho tài khoản đã bị vô hiệu hóa."
            )

        email = str(target.get("email") or "").strip()

        if not email:
            raise AdminServiceError(
                "Tài khoản này chưa có địa chỉ email."
            )

        try:
            self.auth_service.send_password_recovery(email)
        except AuthServiceError as exc:
            raise AdminServiceError(str(exc)) from exc
        except Exception as exc:
            raise AdminServiceError(
                "Đã xảy ra lỗi khi gửi email khôi phục mật khẩu."
            ) from exc