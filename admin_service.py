
"""Server-side administration service for the THPT Tan Chau grades app."""

from __future__ import annotations

import httpx
import openpyxl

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
                auth_users = (
                    data.get("users", [])
                    if isinstance(data, dict)
                    else []
                )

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

            self.db.table("user_profiles").update(
                {"is_active": is_active}
            ).eq("id", target_user_id).execute()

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
                        "Không thể cập nhật email trong Supabase Auth. "
                        "Email có thể đã được sử dụng."
                    )

            except AdminServiceError:
                raise
            except Exception as exc:
                raise AdminServiceError(
                    "Không thể kết nối Supabase Auth để cập nhật email."
                ) from exc

        # Cập nhật hồ sơ ứng dụng.
        try:
            (
                self.db.table("user_profiles")
                .update(
                    {
                        "full_name": full_name,
                        "email": email,
                        "phone_number": phone_number or None,
                    }
                )
                .eq("id", target_user_id)
                .execute()
            )

        except Exception as exc:
            # Nếu cập nhật hồ sơ thất bại, thử khôi phục email Auth.
            if email_changed:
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
                    rollback_response.raise_for_status()
                except Exception as rollback_exc:
                    raise AdminServiceError(
                        "Không cập nhật được hồ sơ giáo viên và không thể "
                        "khôi phục email trong Supabase Auth. "
                        "Cần kiểm tra lại hai hệ thống."
                    ) from rollback_exc

            raise AdminServiceError(
                "Không thể cập nhật hồ sơ giáo viên."
            ) from exc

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
        """Create a teacher account and send an invitation email."""

        self.verify_admin(access_token)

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
                    "data": {"full_name": full_name},
                },
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AdminServiceError(
                    "Không thể tạo tài khoản hoặc gửi lời mời. "
                    "Email có thể đã được sử dụng."
                )

            auth_data = response.json()
            user_id = auth_data.get("id")

            if not user_id and isinstance(auth_data.get("user"), dict):
                user_id = auth_data["user"].get("id")

            if not user_id:
                raise AdminServiceError(
                    "Supabase không trả về ID tài khoản vừa tạo."
                )

        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể tạo tài khoản hoặc gửi email mời."
            ) from exc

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
                    "role": "teacher",
                    "is_active": True,
                }
            ).execute()

        except Exception as exc:
            # Nếu tạo hồ sơ thất bại, thử xóa tài khoản Auth vừa tạo.
            try:
                cleanup_response = httpx.delete(
                    f"{self.url}/auth/v1/admin/users/{user_id}",
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
                cleanup_response.raise_for_status()
            except Exception as cleanup_exc:
                raise AdminServiceError(
                    "Tạo tài khoản Auth thành công nhưng không tạo được "
                    "hồ sơ giáo viên và cũng không thể tự động xóa tài khoản. "
                    "Cần kiểm tra Supabase Auth và user_profiles."
                ) from cleanup_exc

            raise AdminServiceError(
                "Không thể tạo hồ sơ giáo viên. "
                "Tài khoản Auth vừa tạo đã được hoàn tác."
            ) from exc

        return str(user_id)
    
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
                subject_name = str(
                    subject.get("subject_name") or ""
                ).strip().casefold()

                if subject_name:
                    subjects[subject_name] = {
                        "id": str(subject["id"]),
                        "subject_code": str(subject["subject_code"]),
                        "subject_name": str(subject["subject_name"]),
                    }

            return subjects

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
            profile_response = (
                self.db.table("user_profiles")
                .select("email")
                .execute()
            )

            profile_emails = {
                str(row.get("email") or "").strip().lower()
                for row in profile_response.data or []
                if row.get("email")
            }

            auth_emails = self.get_auth_user_emails()

            existing_emails = profile_emails | auth_emails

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
            email = str(teacher.get("email") or "").strip().lower()

            if email:
                email_rows.setdefault(email, []).append(index)

        results = []

        for index, teacher in enumerate(teachers):
            errors = []

            full_name = str(
                teacher.get("full_name") or ""
            ).strip()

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
                or "@" not in email
                or "." not in email.rsplit("@", 1)[-1]
                or any(char.isspace() for char in email)
            ):
                errors.append("Email không hợp lệ.")
            else:
                if len(email_rows.get(email, [])) > 1:
                    errors.append("Email bị trùng trong tệp Excel.")

                if email in existing_emails:
                    errors.append(
                        "Email đã tồn tại trong hệ thống hoặc Supabase Auth."
                    )

            # Chuẩn hóa số điện thoại bị mất số 0 đầu trong Excel.
            if len(phone_number) == 9:
                phone_number = "0" + phone_number

            if (
                len(phone_number) != 10
                or not phone_number.startswith("0")
            ):
                errors.append(
                    "Số điện thoại phải có 10 chữ số và bắt đầu bằng số 0."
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
                    "row_number": int(teacher.get("row_number") or index + 2),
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