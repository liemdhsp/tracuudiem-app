
"""Server-side administration service for the THPT Tan Chau grades app."""

from __future__ import annotations

import httpx
import openpyxl

from dataclasses import dataclass
from typing import Any, Mapping
from uuid import UUID, uuid4

from postgrest import SyncPostgrestClient

from auth_service import AuthServiceError, SupabaseAuthService


class AdminServiceError(RuntimeError):
    """Raised when an administrative operation is not allowed or fails."""


@dataclass(frozen=True)
class ManagedUser:
    user_id: str
    full_name: str
    email: str
    phone_number: str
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
        self.service_role_key = service_role_key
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

    def verify_active_user(self, access_token: str) -> str:
        """Verify the Auth identity and require an active user profile."""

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
                "Không thể xác minh trạng thái tài khoản. "
                "Vui lòng thử đăng nhập lại."
            ) from exc

        profiles = result.data or []

        if not profiles:
            raise AdminServiceError(
                "Tài khoản chưa có hồ sơ trong hệ thống."
            )

        profile = profiles[0]

        if profile.get("is_active") is not True:
            raise AdminServiceError(
                "Tài khoản đã bị vô hiệu hóa. "
                "Vui lòng liên hệ quản trị viên."
            )

        if profile.get("role") not in ("admin", "teacher"):
            raise AdminServiceError(
                "Tài khoản không có quyền truy cập hệ thống."
            )

        return user_id
        
    def list_users(self, access_token: str) -> list[ManagedUser]:
        """Return user profiles only after verifying admin permission."""

        self.verify_admin(access_token)

        try:
            response = (
                self.db.table("user_profiles")
                .select("id, full_name, email, phone_number, role, is_active")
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
                    phone_number=str(row.get("phone_number") or ""),
                    role=str(row.get("role") or ""),
                    is_active=row.get("is_active") is True,
                )
            )

        return users

    def get_auth_user_emails(self) -> set[str]:
        """Return all email addresses registered in Supabase Auth."""

        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }

        emails: set[str] = set()
        page = 1
        per_page = 1000

        try:
            while True:
                response = httpx.get(
                    f"{self.url}/auth/v1/admin/users",
                    headers=headers,
                    params={
                        "page": page,
                        "per_page": per_page,
                    },
                    timeout=self.timeout_seconds,
                )
                response.raise_for_status()

                data = response.json()

                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("users"), list)
                ):
                    raise AdminServiceError(
                        "Dữ liệu trả về từ Supabase Auth không hợp lệ."
                    )

                auth_users = data["users"]

                for user in auth_users:
                    email = str(user.get("email") or "").strip().lower()

                    if email:
                        emails.add(email)

                if len(auth_users) < per_page:
                    break

                page += 1

            return emails

        except Exception as exc:
            raise AdminServiceError(
                "Không thể kiểm tra danh sách tài khoản Supabase Auth."
            ) from exc

    def get_existing_teacher_emails(self) -> set[str]:
        """Return all emails already used in Auth or application profiles."""

        try:
            profile_emails: set[str] = set()

            page_size = 500
            start = 0

            while True:
                profile_response = (
                    self.db.table("user_profiles")
                    .select("email")
                    .range(start, start + page_size - 1)
                    .execute()
                )

                rows = profile_response.data or []

                for row in rows:
                    email = str(
                        row.get("email") or ""
                    ).strip().lower()

                    if email:
                        profile_emails.add(email)

                if len(rows) < page_size:
                    break

                start += page_size

            auth_emails = self.get_auth_user_emails()

            return profile_emails | auth_emails

        except AdminServiceError:
            raise

        except Exception as exc:
            raise AdminServiceError(
                "Không thể kiểm tra email đã tồn tại trong hệ thống."
            ) from exc
        
    def update_teacher_status(
        self,
        access_token: str,
        target_user_id: str,
        is_active: bool,
    ) -> None:
        """Activate or deactivate a teacher account."""

        actor_id = self.verify_admin(access_token)

        if not isinstance(target_user_id, str) or not target_user_id.strip():
            raise AdminServiceError(
                "Tài khoản cần cập nhật không hợp lệ."
            )

        if not isinstance(is_active, bool):
            raise AdminServiceError(
                "Trạng thái tài khoản không hợp lệ."
            )

        target_user_id = target_user_id.strip()

        if target_user_id == actor_id:
            raise AdminServiceError(
                "Không thể thay đổi trạng thái tài khoản đang đăng nhập."
            )

        try:
            result = (
                self.db.table("user_profiles")
                .select("id, role, is_active")
                .eq("id", target_user_id)
                .limit(1)
                .execute()
            )

            profiles = result.data or []

            if not profiles:
                raise AdminServiceError(
                    "Không tìm thấy tài khoản cần cập nhật."
                )

            profile = profiles[0]

            if profile.get("role") != "teacher":
                raise AdminServiceError(
                    "Chức năng này chỉ áp dụng cho tài khoản giáo viên."
                )

            current_status = profile.get("is_active")

            if current_status is is_active:
                return

            update_response = (
                self.db.table("user_profiles")
                .update({"is_active": is_active})
                .eq("id", target_user_id)
                .select("id")
                .execute()
            )

            if not update_response.data:
                raise AdminServiceError(
                    "Không tìm thấy tài khoản giáo viên sau khi cập nhật."
                )

        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể cập nhật trạng thái tài khoản giáo viên."
            ) from exc

    def update_teacher_info(
        self,
        access_token: str,
        target_user_id: str,
        full_name: str,
        email: str,
        phone_number: str,
    ) -> None:
        
        """Update a teacher's profile and Auth email."""

        actor_id = self.verify_admin(access_token)

        target_user_id = (
            target_user_id.strip()
            if isinstance(target_user_id, str)
            else ""
        )

        if target_user_id == actor_id:
            raise AdminServiceError(
                "Không thể chỉnh sửa thông tin tài khoản đang đăng nhập."
            )

        full_name = (
            full_name.strip()
            if isinstance(full_name, str)
            else ""
        )
        email = (
            email.strip().lower()
            if isinstance(email, str)
            else ""
        )

        # Chuẩn hóa và kiểm tra số điện thoại.
        phone_number = (
            "".join(
                char for char in phone_number
                if char.isdigit()
            )
            if isinstance(phone_number, str)
            else ""
        )

        if phone_number and (
            len(phone_number) != 10
            or not phone_number.startswith("0")
        ):
            raise AdminServiceError(
                "Số điện thoại phải có 10 chữ số và bắt đầu bằng số 0."
            )

        if not target_user_id:
            raise AdminServiceError("Tài khoản giáo viên không hợp lệ.")

        if not full_name:
            raise AdminServiceError("Vui lòng nhập họ và tên giáo viên.")

        if (
            not email
            or "@" not in email
            or any(char.isspace() for char in email)
        ):
            raise AdminServiceError("Địa chỉ email không hợp lệ.")

        try:
            target_response = (
                self.db.table("user_profiles")
                .select("id, full_name, email, role, phone_number")
                .eq("id", target_user_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise AdminServiceError(
                "Không thể kiểm tra tài khoản giáo viên."
            ) from exc

        if not target_response.data:
            raise AdminServiceError("Không tìm thấy tài khoản giáo viên.")

        target = target_response.data[0]

        if target.get("role") != "teacher":
            raise AdminServiceError(
                "Chỉ được chỉnh sửa tài khoản giáo viên."
            )

        old_email = str(target.get("email") or "").strip().lower()

        if not old_email and email:
            raise AdminServiceError(
                "Email hiện tại của giáo viên không hợp lệ. "
                "Không thể thực hiện thay đổi email."
            )

        try:
            existing = (
                self.db.table("user_profiles")
                .select("id")
                .ilike("email", email)
                .neq("id", target_user_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise AdminServiceError(
                "Không thể kiểm tra email tài khoản."
            ) from exc

        if existing.data:
            raise AdminServiceError(
                "Email này đã được sử dụng bởi tài khoản khác."
            )

        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }

        email_changed = email != old_email

        # Kiểm tra email mới có tồn tại trong Supabase Auth hay không.
        if email_changed:
            auth_emails = self.get_auth_user_emails()

            if email in auth_emails:
                raise AdminServiceError(
                    "Email này đã được sử dụng trong Supabase Auth."
                )

        # Cập nhật email trong Supabase Auth trước.
        if email_changed:
            try:
                response = httpx.put(
                    f"{self.url}/auth/v1/admin/users/{target_user_id}",
                    headers=headers,
                    json={
                        "email": email,
                        "email_confirm": True,
                    },
                    timeout=self.timeout_seconds,
                )

                if response.is_error:
                    raise AdminServiceError(
                        "Supabase Auth từ chối cập nhật email. "
                        "Vui lòng kiểm tra email mới và quyền quản trị."
                    )

            except httpx.RequestError as exc:
                # Lỗi kết nối: chưa biết Auth đã cập nhật hay chưa.
                try:
                    verify_response = httpx.get(
                        f"{self.url}/auth/v1/admin/users/{target_user_id}",
                        headers=headers,
                        timeout=self.timeout_seconds,
                    )
                    verify_response.raise_for_status()

                    auth_data = verify_response.json()

                    if isinstance(auth_data, dict) and isinstance(
                        auth_data.get("user"), dict
                    ):
                        auth_data = auth_data["user"]

                    if not isinstance(auth_data, dict):
                        raise AdminServiceError(
                            "Không thể xác minh trạng thái email "
                            "trong Supabase Auth."
                        )

                    auth_email = str(
                        auth_data.get("email") or ""
                    ).strip().lower()

                    if not auth_email:
                        raise AdminServiceError(
                            "Không xác định được email trong Supabase Auth."
                        )

                    if auth_email == old_email:
                        raise AdminServiceError(
                            "Supabase Auth vẫn giữ email cũ. "
                            "Yêu cầu cập nhật email chưa được xác nhận."
                        )

                    if auth_email != email:
                        raise AdminServiceError(
                            "Email trong Supabase Auth không khớp "
                            "với email yêu cầu. Cần kiểm tra lại."
                        )

                    # Email mới đã được xác nhận trong Auth.
                    # Tiếp tục cập nhật user_profiles bên dưới.

                except AdminServiceError:
                    raise

                except Exception as verify_exc:
                    raise AdminServiceError(
                        "Không thể xác minh trạng thái cập nhật email "
                        "trong Supabase Auth. Vui lòng kiểm tra lại "
                        "trước khi thực hiện thao tác tiếp theo."
                    ) from verify_exc

            except AdminServiceError:
                raise

            except Exception as exc:
                raise AdminServiceError(
                    "Không thể cập nhật email trong Supabase Auth."
                ) from exc

        # Cập nhật hồ sơ ứng dụng.
        try:
            profile_response = (
                self.db.table("user_profiles")
                .update(
                    {
                        "full_name": full_name,
                        "email": email,
                        "phone_number": phone_number or None,
                    }
                )
                .eq("id", target_user_id)
                .select("id")
                .execute()
            )

            if not profile_response.data:
                raise AdminServiceError(
                    "Không tìm thấy hồ sơ giáo viên sau khi thực hiện cập nhật."
                )

        except Exception as exc:
            # Nếu cập nhật hồ sơ thất bại, thử khôi phục email Auth.
            if email_changed:
                rollback_error = None

                try:
                    rollback_response = httpx.put(
                        f"{self.url}/auth/v1/admin/users/{target_user_id}",
                        headers=headers,
                        json={
                            "email": old_email,
                            "email_confirm": True,
                        },
                        timeout=self.timeout_seconds,
                    )

                    if rollback_response.is_error:
                        rollback_error = (
                            f"HTTP {rollback_response.status_code}"
                        )

                except Exception as rollback_exc:
                    rollback_error = str(rollback_exc)

                # Luôn kiểm tra email thực tế trong Supabase Auth.
                try:
                    verify_response = httpx.get(
                        f"{self.url}/auth/v1/admin/users/{target_user_id}",
                        headers=headers,
                        timeout=self.timeout_seconds,
                    )
                    verify_response.raise_for_status()

                    auth_data = verify_response.json()

                    if isinstance(auth_data, dict) and isinstance(
                        auth_data.get("user"), dict
                    ):
                        auth_data = auth_data["user"]

                    if not isinstance(auth_data, dict):
                        raise AdminServiceError(
                            "Dữ liệu xác minh Supabase Auth không hợp lệ."
                        )

                    restored_email = str(
                        auth_data.get("email") or ""
                    ).strip().lower()

                    if restored_email != old_email:
                        raise AdminServiceError(
                            "Email trong Supabase Auth chưa được khôi phục "
                            "về email cũ. Cần kiểm tra lại hai hệ thống."
                        )

                    # Email cũ đã được xác minh trong Auth.

                except AdminServiceError:
                    raise

                except Exception as verify_exc:
                    raise AdminServiceError(
                        "Không thể xác minh trạng thái khôi phục email "
                        "trong Supabase Auth. Cần kiểm tra lại hai hệ thống."
                    ) from verify_exc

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

    def create_teacher_account(
        self,
        access_token: str,
        full_name: str,
        email: str,
        phone_number: str | None = None,
        main_subject_id: str | None = None,
    ) -> str:
        """Create one teacher account after verifying admin permission."""

        self.verify_admin(access_token)

        if not isinstance(email, str) or not email.strip():
            raise AdminServiceError(
                "Vui lòng nhập địa chỉ email giáo viên."
            )
    
        normalized_email = (
            email.strip().lower()
            if isinstance(email, str)
            else ""
        )

        try:
            auth_emails = self.get_auth_user_emails()
        except AdminServiceError:
            raise

        if normalized_email in auth_emails:
            raise AdminServiceError(
                "Email này đã tồn tại trong Supabase Auth."
            )
 
        return self._create_teacher_account(
            access_token=access_token,
            full_name=full_name,
            email=email,
            phone_number=phone_number,
            main_subject_id=main_subject_id,
        )


    def _create_teacher_account(
        self,
        access_token: str,
        full_name: str,
        email: str,
        main_subject_id: str,
        phone_number: str | None = None,
    ) -> str:
        """Create a teacher account and send an invitation email."""

        full_name = (
            full_name.strip()
            if isinstance(full_name, str)
            else ""
        )
        email = (
            email.strip().lower()
            if isinstance(email, str)
            else ""
        )

        # Chuẩn hóa và kiểm tra số điện thoại.
        phone_number = (
            "".join(
                char for char in phone_number
                if char.isdigit()
            )
            if isinstance(phone_number, str)
            else ""
        )

        if phone_number and (
            len(phone_number) != 10
            or not phone_number.startswith("0")
        ):
            raise AdminServiceError(
                "Số điện thoại phải có 10 chữ số và bắt đầu bằng số 0."
            )

        if not full_name:
            raise AdminServiceError("Vui lòng nhập họ và tên giáo viên.")

        # Kiểm tra ID môn dạy chính.
        try:
            main_subject_id = str(UUID(str(main_subject_id).strip()))
        except (ValueError, TypeError, AttributeError):
            raise AdminServiceError(
                "ID môn dạy chính không hợp lệ."
            )
        
        if (
            not email
            or "@" not in email
            or any(char.isspace() for char in email)
        ):
            raise AdminServiceError("Địa chỉ email không hợp lệ.")

        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }

        invitation_request_id = str(uuid4())


        # Hàm đối soát tài khoản Auth theo email và mã lời mời.
        def find_invited_auth_user() -> str:
            page = 1
            per_page = 1000
            matched_user_ids = []
            email_exists = False

            while True:
                verify_response = httpx.get(
                    f"{self.url}/auth/v1/admin/users",
                    headers=headers,
                    params={
                        "page": page,
                        "per_page": per_page,
                    },
                    timeout=self.timeout_seconds,
                )
                verify_response.raise_for_status()

                verify_data = verify_response.json()

                if (
                    not isinstance(verify_data, dict)
                    or not isinstance(verify_data.get("users"), list)
                ):
                    raise AdminServiceError(
                        "Không thể xác minh dữ liệu tài khoản "
                        "trong Supabase Auth."
                    )

                auth_users = verify_data["users"]

                for auth_user in auth_users:
                    if not isinstance(auth_user, dict):
                        raise AdminServiceError(
                            "Dữ liệu tài khoản Supabase Auth "
                            "không đúng định dạng."
                        )

                    auth_email = (
                        str(auth_user.get("email") or "")
                        .strip()
                        .lower()
                    )

                    if auth_email != email:
                        continue

                    email_exists = True

                    user_metadata = auth_user.get("user_metadata")
                    auth_invitation_id = (
                        user_metadata.get("invitation_request_id")
                        if isinstance(user_metadata, dict)
                        else None
                    )

                    if auth_invitation_id != invitation_request_id:
                        continue

                    try:
                        matched_id = str(
                            UUID(str(auth_user.get("id")).strip())
                        )
                    except (
                        ValueError,
                        TypeError,
                        AttributeError,
                    ):
                        raise AdminServiceError(
                            "Tìm thấy tài khoản theo email và mã lời mời "
                            "nhưng ID không hợp lệ. Cần kiểm tra thủ công."
                        )

                    matched_user_ids.append(matched_id)

                if len(auth_users) < per_page:
                    break

                page += 1

            if len(matched_user_ids) == 1:
                return matched_user_ids[0]

            if len(matched_user_ids) > 1:
                raise AdminServiceError(
                    "Tìm thấy nhiều tài khoản khớp email và mã lời mời "
                    "trong Supabase Auth. Cần kiểm tra thủ công."
                )

            if email_exists:
                raise AdminServiceError(
                    "Email đã tồn tại trong Supabase Auth nhưng không "
                    "khớp mã lời mời hiện tại. Không tiếp tục tạo hồ sơ "
                    "hoặc gửi lời mời lại. Cần kiểm tra thủ công."
                )

            raise AdminServiceError(
                "Không tìm thấy tài khoản khớp email và mã lời mời "
                "trong Supabase Auth. Chưa thể xác nhận tài khoản "
                "đã được tạo hay chưa."
            )

        # Kiểm tra email đã tồn tại trong hồ sơ ứng dụng.
        try:
            existing = (
                self.db.table("user_profiles")
                .select("id")
                .ilike("email", email)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise AdminServiceError(
                "Không thể kiểm tra email tài khoản."
            ) from exc

        if existing.data:
            raise AdminServiceError(
                "Email này đã có tài khoản trong hệ thống."
            )

        # Gửi lời mời và tạo tài khoản trong Supabase Auth.
        try:
            response = httpx.post(
                f"{self.url}/auth/v1/invite",
                params={
                    "redirect_to": (
                        "https://tracuudiem-thpttanchau.streamlit.app/"
                    )
                },
                headers=headers,
                json={
                    "email": email,
                    "data": {
                        "full_name": full_name,
                        "invitation_request_id": invitation_request_id,
                    },
                },
                timeout=self.timeout_seconds,
            )

            # Ghi nhận trạng thái HTTP để đối soát sau khi đọc phản hồi.
            invitation_http_error = response.is_error
            invitation_http_status = response.status_code
            

            # Đọc user_id từ phản hồi tạo tài khoản.
            user_id = None

            try:
                auth_data = response.json()

                if isinstance(auth_data, dict):
                    user_data = auth_data.get("user")
                    candidate_id = auth_data.get("id")

                    if not candidate_id and isinstance(user_data, dict):
                        candidate_id = user_data.get("id")

                    try:
                        user_id = str(UUID(str(candidate_id).strip()))
                    except (ValueError, TypeError, AttributeError):
                        user_id = None

            except ValueError:
                user_id = None

            # Nếu API trả HTTP error, luôn đối soát Auth
            # bằng email và mã định danh của lần gửi lời mời.
            if invitation_http_error:
                try:
                    user_id = find_invited_auth_user()

                except AdminServiceError as verify_exc:
                    raise AdminServiceError(
                        f"Supabase Auth trả HTTP "
                        f"{invitation_http_status} khi gửi lời mời. "
                        "Không thể xác nhận tài khoản được tạo "
                        "bởi lần gửi hiện tại. "
                        f"Chi tiết đối soát: {verify_exc}"
                    ) from verify_exc

                except Exception as verify_exc:
                    raise AdminServiceError(
                        f"Supabase Auth trả HTTP "
                        f"{invitation_http_status} khi gửi lời mời "
                        "và không thể đối soát tài khoản. "
                        "Cần kiểm tra thủ công trước khi thử lại."
                    ) from verify_exc

            # Nếu API không lỗi nhưng không trả user_id hợp lệ,
            # đối soát tài khoản theo email và mã lời mời.
            elif not user_id:
                try:
                    user_id = find_invited_auth_user()

                except AdminServiceError:
                    raise

                except Exception as verify_exc:
                    raise AdminServiceError(
                        "Không thể đối soát tài khoản vừa tạo "
                        "trong Supabase Auth. Cần kiểm tra thủ công."
                    ) from verify_exc


            # Luôn xác minh tài khoản bằng user_id, kể cả khi
            # API gửi lời mời đã trả về ID hợp lệ.
            try:
                verify_response = httpx.get(
                    f"{self.url}/auth/v1/admin/users/{user_id}",
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
                verify_response.raise_for_status()

                verify_data = verify_response.json()

                if not isinstance(verify_data, dict):
                    raise AdminServiceError(
                        "Dữ liệu xác minh tài khoản Supabase Auth "
                        "không đúng định dạng."
                    )

                auth_user = verify_data.get("user")

                if not isinstance(auth_user, dict):
                    auth_user = verify_data

                if not isinstance(auth_user, dict):
                    raise AdminServiceError(
                        "Không tìm thấy dữ liệu tài khoản trong "
                        "phản hồi xác minh Supabase Auth."
                    )

                try:
                    verified_user_id = str(
                        UUID(str(auth_user.get("id")).strip())
                    )
                except (ValueError, TypeError, AttributeError):
                    raise AdminServiceError(
                        "ID tài khoản xác minh từ Supabase Auth "
                        "không hợp lệ."
                    )

                verified_email = (
                    str(auth_user.get("email") or "")
                    .strip()
                    .lower()
                )

                user_metadata = auth_user.get("user_metadata")
                verified_invitation_id = (
                    user_metadata.get("invitation_request_id")
                    if isinstance(user_metadata, dict)
                    else None
                )

                if (
                    verified_user_id != user_id
                    or verified_email != email
                    or verified_invitation_id != invitation_request_id
                ):
                    raise AdminServiceError(
                        "Thông tin tài khoản Supabase Auth không khớp "
                        "với lần gửi lời mời hiện tại. "
                        "Không tiếp tục tạo hồ sơ giáo viên. "
                        "Cần kiểm tra thủ công."
                    )

            except AdminServiceError:
                raise

            except Exception as verify_exc:
                raise AdminServiceError(
                    "Không thể xác minh tài khoản theo ID trong "
                    "Supabase Auth. Không tiếp tục tạo hồ sơ giáo viên. "
                    "Cần kiểm tra thủ công."
                ) from verify_exc

        except httpx.RequestError as exc:
            # Lỗi kết nối: chưa xác định được kết quả gửi lời mời.
            # Đối soát bằng email và mã định danh của lần gửi hiện tại.
            try:
                find_invited_auth_user()

            except AdminServiceError as verify_exc:
                raise AdminServiceError(
                    "Gửi lời mời gặp lỗi kết nối và không thể xác định "
                    "chắc chắn trạng thái tài khoản trong Supabase Auth. "
                    "Không thử gửi lại tự động. Cần kiểm tra thủ công."
                ) from verify_exc

            except Exception as verify_exc:
                raise AdminServiceError(
                    "Gửi lời mời gặp lỗi kết nối và không thể đối soát "
                    "tài khoản trong Supabase Auth. "
                    "Không thử gửi lại tự động. Cần kiểm tra thủ công."
                ) from verify_exc

            else:
                raise AdminServiceError(
                    "Đã tìm thấy tài khoản Auth khớp với lần gửi lời mời "
                    "hiện tại sau khi xảy ra lỗi kết nối. "
                    "Không thể xác nhận email mời đã được gửi thành công. "
                    "Không tiếp tục tạo hồ sơ giáo viên. "
                    "Cần kiểm tra trạng thái lời mời thủ công."
                ) from exc

        except AdminServiceError:
            raise

        except Exception as exc:
            raise AdminServiceError(
                "Không thể tạo tài khoản hoặc gửi email mời."
            ) from exc

        # Không tạo hồ sơ nếu API gửi lời mời trả HTTP error,
        # dù tài khoản Auth đã được xác minh thành công.
        if invitation_http_error:
            raise AdminServiceError(
                f"Tài khoản đã được xác minh trong Supabase Auth "
                f"nhưng API gửi lời mời trả HTTP "
                f"{invitation_http_status}. "
                "Không thể xác nhận email mời đã được gửi thành công. "
                "Không tự động tạo hồ sơ giáo viên hoặc gửi lại lời mời. "
                "Cần kiểm tra và xử lý thủ công."
            )
        
        # Tạo hồ sơ giáo viên tương ứng trong user_profiles.
        try:
            self.db.table("user_profiles").insert(
                {
                    "id": user_id,
                    "full_name": full_name,
                    "email": email,
                    "phone_number": phone_number or None,
                    "main_subject_id": main_subject_id or None,
                    "role": "teacher",
                    "is_active": True,
                }
            ).execute()


        except Exception as exc:
            # Kiểm tra hồ sơ có thực sự được tạo trong database hay không.
            try:
                profile_check = (
                    self.db.table("user_profiles")
                    .select("id")
                    .eq("id", user_id)
                    .limit(1)
                    .execute()
                )

            except Exception as check_exc:
                raise AdminServiceError(
                    "Tạo hồ sơ giáo viên gặp lỗi và không thể xác minh "
                    "hồ sơ trong user_profiles. "
                    "Không xóa tài khoản Auth để tránh mất đồng bộ dữ liệu. "
                    "Cần kiểm tra thủ công trước khi thử lại."
                ) from check_exc

            # Nếu hồ sơ đã tồn tại, tuyệt đối không xóa tài khoản Auth.
            if profile_check.data:
                raise AdminServiceError(
                    "Hồ sơ giáo viên đã tồn tại trong user_profiles "
                    "nhưng ứng dụng nhận được lỗi khi tạo hồ sơ. "
                    "Không xóa tài khoản Auth. "
                    "Cần kiểm tra và đối soát dữ liệu thủ công."
                ) from exc

            # Chỉ xóa tài khoản Auth khi đã xác minh hồ sơ chưa tồn tại.
            try:
                delete_response = httpx.delete(
                    f"{self.url}/auth/v1/admin/users/{user_id}",
                    headers=headers,
                    timeout=self.timeout_seconds,
                )

                delete_response.raise_for_status()

            except Exception:
                # Không kết luận đã xóa; tiếp tục xác minh trạng thái thực tế.
                # Trạng thái cuối cùng sẽ được xác định bằng API GET bên dưới.
                pass

            # Xác minh tài khoản Auth sau khi thử xóa.
            try:
                verify_response = httpx.get(
                    f"{self.url}/auth/v1/admin/users/{user_id}",
                    headers=headers,
                    timeout=self.timeout_seconds,
                )

                if verify_response.status_code == 404:
                    raise AdminServiceError(
                        "Không thể tạo hồ sơ giáo viên. "
                        "Tài khoản Auth đã được xác minh là đã xóa. "
                        "Lưu ý: Email mời có thể đã được gửi và không thể thu hồi."
                    ) from exc

                if verify_response.is_success:
                    raise AdminServiceError(
                        "Tạo hồ sơ giáo viên thất bại và tài khoản Auth "
                        "vẫn còn tồn tại. Cần kiểm tra thủ công. "
                        "Email mời có thể đã được gửi và không thể thu hồi."
                    ) from exc

                raise AdminServiceError(
                    "Không thể xác minh tài khoản đã được xóa khỏi "
                    "Supabase Auth. Cần kiểm tra thủ công trước khi thử lại."
                ) from exc

            except AdminServiceError:
                raise

            except Exception as verify_exc:
                raise AdminServiceError(
                    "Tạo hồ sơ giáo viên thất bại và không thể xác minh "
                    "trạng thái tài khoản Auth. "
                    "Cần kiểm tra thủ công trước khi thử lại."
                ) from verify_exc
            
        return str(user_id)

    def create_teacher_accounts_bulk(
        self,
        access_token: str,
        teachers: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Create teacher accounts in bulk with duplicate protection."""

        # Xác minh quyền quản trị trước khi xử lý.
        self.verify_admin(access_token)

        if not isinstance(teachers, list) or not teachers:
            raise AdminServiceError(
                "Danh sách giáo viên không có dữ liệu."
            )

        # Kiểm tra email và danh sách môn học trước khi xử lý.
        # Nếu không tải được dữ liệu, dừng toàn bộ quy trình.
        existing_emails = self.get_existing_teacher_emails()
        active_subjects = self.get_active_subjects()

        active_subject_ids = {
            subject["id"]
            for subject in active_subjects.values()
        }

        results: list[dict[str, Any]] = []
        processed_emails: set[str] = set()

        for index, teacher in enumerate(teachers, start=1):
            row_number = index + 1

            if not isinstance(teacher, dict):
                results.append({
                    "row_number": row_number,
                    "full_name": "",
                    "email": "",
                    "status": "failed",
                    "user_id": None,
                    "message": "Dữ liệu giáo viên không hợp lệ.",
                })
                continue

            full_name = str(
                teacher.get("full_name") or ""
            ).strip()

            email = str(
                teacher.get("email") or ""
            ).strip().lower()

            phone_number = "".join(
                char
                for char in str(
                    teacher.get("phone_number") or ""
                )
                if char.isdigit()
            )

            if len(phone_number) == 9:
                phone_number = "0" + phone_number

            main_subject_id = str(
                teacher.get("main_subject_id") or ""
            ).strip()

            try:
                row_number = int(
                    teacher.get("row_number") or row_number
                )

                if row_number < 2:
                    raise ValueError

            except (TypeError, ValueError):
                row_number = index + 1

            # Chỉ tiếp nhận dữ liệu đã được kiểm tra hợp lệ.
            if teacher.get("is_valid") is not True:
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": (
                        "Giáo viên chưa vượt qua kiểm tra dữ liệu."
                    ),
                })
                continue

            # Kiểm tra các trường bắt buộc.
            if not all((
                full_name,
                email,
                phone_number,
                main_subject_id,
            )):
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": "Thiếu thông tin bắt buộc.",
                })
                continue

            # Kiểm tra định dạng số điện thoại sau chuẩn hóa.
            if phone_number and (
                len(phone_number) != 10
                or not phone_number.startswith("0")
            ):
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": (
                        "Số điện thoại phải có 10 chữ số "
                        "và bắt đầu bằng số 0."
                    ),
                })
                continue

            # Kiểm tra UUID của môn dạy chính.
            try:
                normalized_subject_id = str(
                    UUID(main_subject_id)
                )
            except (ValueError, TypeError, AttributeError):
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": "ID môn dạy chính không hợp lệ.",
                })
                continue

            # Kiểm tra môn học có đang hoạt động hay không.
            if normalized_subject_id not in active_subject_ids:
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": (
                        "Môn dạy chính không tồn tại hoặc đã ngừng hoạt động."
                    ),
                })
                continue

            main_subject_id = normalized_subject_id
            
            # Kiểm tra email trùng trong cùng danh sách.
            if email in processed_emails:
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "skipped",
                    "user_id": None,
                    "message": "Email bị trùng trong danh sách.",
                })
                continue

            processed_emails.add(email)

            # Bỏ qua email đã tồn tại trong Auth hoặc user_profiles.
            if email in existing_emails:
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "skipped",
                    "user_id": None,
                    "message": (
                        "Email đã tồn tại trong hệ thống. "
                        "Không tạo tài khoản mới."
                    ),
                })
                continue

            try:
                user_id = self._create_teacher_account(
                    access_token=access_token,
                    full_name=full_name,
                    email=email,
                    phone_number=phone_number,
                    main_subject_id=main_subject_id,
                )

                # Cập nhật ngay danh sách email đã xử lý thành công.
                existing_emails.add(email)

                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "success",
                    "user_id": user_id,
                    "message": (
                        "Tạo tài khoản và gửi email mời thành công."
                    ),
                })

            except AdminServiceError as exc:
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": str(exc),
                })

            except Exception:
                results.append({
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "status": "failed",
                    "user_id": None,
                    "message": "Đã xảy ra lỗi không xác định.",
                })

        return results
    
    def read_teacher_excel(
        self,
        uploaded_file,
    ) -> list[dict[str, str]]:
        """Read teacher data from an Excel file."""

        workbook = None

        try:
            workbook = openpyxl.load_workbook(
                uploaded_file,
                read_only=True,
                data_only=True,
            )

            worksheet = workbook.active
            teachers = []

            for row_number, row in enumerate(
                worksheet.iter_rows(
                    min_row=2,
                    values_only=True,
                ),
                start=2,
            ):
                if not row or not any(
                    value is not None for value in row
                ):
                    continue

                if len(row) < 5:
                    teachers.append(
                        {
                            "row_number": str(row_number),
                            "full_name": "",
                            "email": "",
                            "phone_number": "",
                            "main_subject": "",
                        }
                    )
                    continue

                _, full_name, email, phone_number, main_subject = row[:5]

                if not any(
                    value is not None
                    for value in (
                        full_name,
                        email,
                        phone_number,
                        main_subject,
                    )
                ):
                    continue

                # Chuẩn hóa số điện thoại, không đọc hoặc lưu CCCD.
                if phone_number is None:
                    phone_text = ""
                elif isinstance(phone_number, (int, float)):
                    phone_text = str(int(phone_number))
                else:
                    phone_text = str(phone_number).strip()

                teachers.append(
                    {
                        "row_number": str(row_number),
                        "full_name": str(full_name or "").strip(),
                        "email": str(email or "").strip().lower(),
                        "phone_number": phone_text,
                        "main_subject": str(main_subject or "").strip(),
                    }
                )

            return teachers

        except Exception as exc:
            raise AdminServiceError(
                "Không thể đọc tệp Excel danh sách giáo viên."
            ) from exc

        finally:
            if workbook is not None:
                workbook.close()
        
    def get_active_subjects(self) -> dict[str, dict[str, str]]:
        """Return active subjects indexed by normalized subject name."""

        try:
            response = (
                self.db.table("subjects")
                .select("id, subject_code, subject_name")
                .eq("is_active", True)
                .execute()
            )

            subjects = {}

            for subject in response.data or []:
                subject_name = self.normalize_subject_name(
                    subject.get("subject_name") or ""
                )

                if subject_name:
                    if subject_name in subjects:
                        raise AdminServiceError(
                            f"Phát hiện môn học bị trùng tên: "
                            f"{subject['subject_name']}."
                        )

                    subjects[subject_name] = {
                        "id": str(subject["id"]),
                        "subject_code": str(subject["subject_code"]),
                        "subject_name": str(subject["subject_name"]),
                    }

            return subjects

        except AdminServiceError:
            raise

        except Exception as exc:
            raise AdminServiceError(
                "Không thể tải danh sách môn học."
            ) from exc
        
    @staticmethod
    def normalize_subject_name(subject_name: str) -> str:
        """Normalize subject names for matching."""

        return " ".join(
            str(subject_name or "")
            .strip()
            .casefold()
            .split()
        )
    
    @staticmethod
    def get_subject_aliases() -> dict[str, str]:
        """Map normalized Excel subject names to Supabase subject codes."""

        aliases = {
            "ngữ văn": "NGUVAN",
            "văn": "NGUVAN",
            "toán": "TOAN",
            "tiếng anh": "TIENGANH",
            "anh": "TIENGANH",
            "lịch sử": "LICHSU",
            "địa lí": "DIALI",
            "địa lý": "DIALI",
            "giáo dục kinh tế và pháp luật": "GDKTPL",
            "gdktpl": "GDKTPL",
            "giáo dục quốc phòng và an ninh": "GDQPAN",
            "gdqp-an": "GDQPAN",
            "giáo dục thể chất": "GDTC",
            "gd thể chất": "GDTC",
            "hoạt động trải nghiệm, hướng nghiệp": "HDTN",
            "hđtn": "HDTN",
            "giáo dục địa phương": "GDDP",
            "gddp": "GDDP",
            "vật lí": "VATLI",
            "vật lý": "VATLI",
            "hóa học": "HOAHOC",
            "sinh học": "SINHHOC",
            "tin học": "TINHOC",
            "công nghệ": "CONGNGHE",
        }

        return {
            AdminService.normalize_subject_name(name): code
            for name, code in aliases.items()
        }
    
    def validate_teacher_list(
        self,
        access_token: str,
        teachers: list[dict[str, str]],
    ) -> list[dict[str, Any]]:
        """Validate teacher records without creating accounts."""

        self.verify_admin(access_token)

        if not isinstance(teachers, list) or not teachers:
            raise AdminServiceError(
                "Danh sách giáo viên không có dữ liệu."
            )

        # Lấy email đã tồn tại trong hồ sơ ứng dụng và Supabase Auth.
        try:
            existing_emails = self.get_existing_teacher_emails()

            active_subjects = self.get_active_subjects()

        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể tải dữ liệu để kiểm tra danh sách giáo viên."
            ) from exc

        aliases = self.get_subject_aliases()

        # Chuẩn hóa email và xác định các email trùng trong Excel.
        email_rows: dict[str, list[int]] = {}

        for index, teacher in enumerate(teachers):
            if not isinstance(teacher, dict):
                continue

            email = str(
                teacher.get("email") or ""
            ).strip().lower()

            if email:
                email_rows.setdefault(email, []).append(index)

        results = []

        for index, teacher in enumerate(teachers):
            if not isinstance(teacher, dict):
                results.append(
                    {
                        "row_number": index + 2,
                        "full_name": "",
                        "email": "",
                        "phone_number": "",
                        "main_subject": "",
                        "main_subject_id": None,
                        "subject_code": None,
                        "errors": [
                            "Dữ liệu dòng này không đúng định dạng."
                        ],
                        "is_valid": False,
                    }
                )
                continue

            errors = []

            full_name = str(
                teacher.get("full_name") or ""
            ).strip()

            try:
                row_number = int(
                    teacher.get("row_number") or index + 2
                )
                if row_number < 2:
                    raise ValueError
            except (TypeError, ValueError):
                row_number = index + 2

            email = str(
                teacher.get("email") or ""
            ).strip().lower()

            phone_number = "".join(
                char for char in str(
                    teacher.get("phone_number") or ""
                )
                if char.isdigit()
            )

            main_subject = self.normalize_subject_name(
                teacher.get("main_subject") or ""
            )

            # Kiểm tra họ tên.
            if not full_name:
                errors.append("Chưa có họ và tên.")

            # Kiểm tra email.
            if (
                not email
                or len(email) > 254
                or email.count("@") != 1
                or any(char.isspace() for char in email)
            ):
                errors.append("Email không hợp lệ.")
            else:
                local_part, domain = email.rsplit("@", 1)

                if (
                    not local_part
                    or len(local_part) > 64
                    or not domain
                    or "." not in domain
                    or domain.startswith(".")
                    or domain.endswith(".")
                    or ".." in email
                ):
                    errors.append("Email không hợp lệ.")
                else:
                    if len(email_rows.get(email, [])) > 1:
                        errors.append(
                            "Email bị trùng trong tệp Excel."
                        )

                    if email in existing_emails:
                        errors.append(
                            "Email đã tồn tại trong hệ thống hoặc Supabase Auth."
                        )

            # Kiểm tra và chuẩn hóa số điện thoại.
            if len(phone_number) == 9:
                phone_number = "0" + phone_number

            if (
                len(phone_number) != 10
                or not phone_number.startswith("0")
            ):
                errors.append(
                    "Số điện thoại phải có 10 chữ số "
                    "và bắt đầu bằng số 0."
                )
            elif not phone_number.isdigit():
                errors.append(
                    "Số điện thoại chỉ được chứa chữ số."
                )

            # Kiểm tra môn dạy chính.
            subject_code = aliases.get(main_subject)

            subject = next(
                (
                    item
                    for item in active_subjects.values()
                    if item["subject_code"] == subject_code
                ),
                None,
            )

            if not subject:
                errors.append(
                    "Môn dạy chính không hợp lệ hoặc không còn hoạt động."
                )

            results.append(
                {
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "phone_number": phone_number,
                    "main_subject": (
                        subject["subject_name"]
                        if subject
                        else str(teacher.get("main_subject") or "").strip()
                    ),
                    "main_subject_id": (
                        subject["id"] if subject else None
                    ),
                    "subject_code": (
                        subject["subject_code"] if subject else None
                    ),
                    "errors": errors,
                    "is_valid": len(errors) == 0,
                }
            )

        return results