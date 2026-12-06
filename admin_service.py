
"""Server-side administration service for the THPT Tan Chau grades app."""

from __future__ import annotations

import hashlib
import httpx
import json
import openpyxl
from collections import Counter

from dataclasses import dataclass
from typing import Any, Mapping
from uuid import UUID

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
        
    @staticmethod
    def _parse_student_excel_date(value: Any) -> str | None:
        """Convert an Excel date or DD/MM/YYYY text to ISO YYYY-MM-DD."""
        from datetime import date, datetime

        if isinstance(value, datetime):
            parsed = value.date()
        elif isinstance(value, date):
            parsed = value
        elif isinstance(value, str):
            raw = value.strip()
            parsed = None
            for date_format in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
                try:
                    parsed = datetime.strptime(raw, date_format).date()
                    break
                except ValueError:
                    continue
            if parsed is None:
                return None
        else:
            return None

        return parsed.isoformat()

    def read_student_excel(self, uploaded_file) -> list[dict[str, Any]]:
        """Read the official student workbook without changing database data."""
        workbook = None
        required_headers = {
            "Mã học sinh": "student_code",
            "Họ tên": "full_name",
            "Ngày sinh": "date_of_birth",
            "Lớp": "class_name",
            "Giới tính": "gender",
        }

        try:
            uploaded_file.seek(0)
            workbook = openpyxl.load_workbook(
                uploaded_file,
                read_only=True,
                data_only=True,
            )
            worksheet = workbook.active
            header_values = next(
                worksheet.iter_rows(min_row=1, max_row=1, values_only=True),
                None,
            )
            if not header_values:
                raise AdminServiceError("Tệp Excel không có dòng tiêu đề.")

            header_map = {
                " ".join(str(value or "").replace("\n", " ").split()): index
                for index, value in enumerate(header_values)
            }
            missing_headers = [
                header for header in required_headers
                if header not in header_map
            ]
            if missing_headers:
                raise AdminServiceError(
                    "Tệp Excel thiếu cột bắt buộc: "
                    + ", ".join(missing_headers)
                    + "."
                )

            students: list[dict[str, Any]] = []
            for row_number, values in enumerate(
                worksheet.iter_rows(min_row=2, values_only=True),
                start=2,
            ):
                if not values or not any(
                    value is not None and str(value).strip()
                    for value in values
                ):
                    continue

                def cell(header: str) -> Any:
                    index = header_map[header]
                    return values[index] if index < len(values) else None

                code_value = cell("Mã học sinh")
                if isinstance(code_value, bool):
                    student_code = ""
                elif isinstance(code_value, int):
                    student_code = str(code_value)
                elif isinstance(code_value, float) and code_value.is_integer():
                    student_code = str(int(code_value))
                else:
                    student_code = str(code_value or "").strip()

                full_name = str(cell("Họ tên") or "").strip()
                class_name = str(cell("Lớp") or "").strip().upper()
                gender_raw = str(cell("Giới tính") or "").strip()
                gender_key = gender_raw.casefold()
                gender = {"nam": "Nam", "nữ": "Nữ"}.get(
                    gender_key,
                    gender_raw,
                )
                dob_iso = self._parse_student_excel_date(cell("Ngày sinh"))

                read_errors = []
                if dob_iso is None:
                    read_errors.append(
                        "Ngày sinh không hợp lệ; cần định dạng DD/MM/YYYY hoặc ô ngày Excel."
                    )

                students.append(
                    {
                        "row_number": row_number,
                        "student_code": student_code,
                        "full_name": full_name,
                        "date_of_birth": dob_iso or "",
                        "class_name": class_name,
                        "gender": gender,
                        "_read_errors": read_errors,
                    }
                )

            if not students:
                raise AdminServiceError("Tệp Excel không có dữ liệu học sinh.")
            return students

        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể đọc tệp Excel danh sách học sinh."
            ) from exc
        finally:
            if workbook is not None:
                workbook.close()

    @staticmethod
    def _student_import_result(
        rows: list[dict[str, Any]],
        global_errors: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a stable preview response for the Streamlit interface."""
        errors_by_row = [row for row in rows if row.get("errors")]
        return {
            "academic_year": "2026-2027",
            "total_rows": len(rows),
            "valid_rows": len(rows) - len(errors_by_row),
            "error_rows": len(errors_by_row),
            "global_errors": list(global_errors or []),
            "can_import": not errors_by_row and not global_errors,
            "rows": rows,
        }

    def validate_student_list(
        self,
        access_token: str,
        students: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Validate student rows and current year/class/student conflicts; no writes."""
        self.verify_admin(access_token)

        if not isinstance(students, list) or not students:
            raise AdminServiceError("Danh sách học sinh không có dữ liệu.")
        if len(students) > 2000:
            raise AdminServiceError("Mỗi lần nhập chỉ hỗ trợ tối đa 2.000 học sinh.")

        from datetime import date, datetime
        import re

        normalized_rows: list[dict[str, Any]] = []
        code_indices: dict[str, list[int]] = {}
        class_pattern = re.compile(r"^(10|11|12)A([1-9]|1[0-5])$")

        for index, source in enumerate(students):
            if not isinstance(source, dict):
                source = {}
            errors = list(source.get("_read_errors") or [])
            row_number = source.get("row_number", index + 2)
            try:
                row_number = int(row_number)
                if row_number < 2:
                    raise ValueError
            except (TypeError, ValueError):
                row_number = index + 2
                errors.append("Số thứ tự dòng Excel không hợp lệ.")

            student_code = str(source.get("student_code") or "").strip()
            full_name = " ".join(str(source.get("full_name") or "").split())
            dob = str(source.get("date_of_birth") or "").strip()
            class_name = str(source.get("class_name") or "").strip().upper()
            gender_raw = str(source.get("gender") or "").strip()
            gender = {"nam": "Nam", "nữ": "Nữ"}.get(
                gender_raw.casefold(), gender_raw
            )

            if not re.fullmatch(r"[0-9]{10}", student_code):
                errors.append("Mã học sinh phải gồm đúng 10 chữ số.")
            else:
                code_indices.setdefault(student_code, []).append(index)

            if not full_name:
                errors.append("Chưa có họ và tên.")
            elif len(full_name) > 150:
                errors.append("Họ tên vượt quá độ dài cho phép.")

            try:
                parsed_dob = datetime.strptime(dob, "%Y-%m-%d").date()
                if parsed_dob < date(1900, 1, 1) or parsed_dob > date.today():
                    errors.append("Ngày sinh nằm ngoài khoảng cho phép.")
            except ValueError:
                errors.append("Ngày sinh không hợp lệ.")

            if not class_pattern.fullmatch(class_name):
                errors.append("Tên lớp không đúng định dạng khối 10, 11 hoặc 12.")

            if gender not in {"Nam", "Nữ"}:
                errors.append("Giới tính chỉ được là Nam hoặc Nữ.")

            normalized_rows.append(
                {
                    "row_number": row_number,
                    "student_code": student_code,
                    "full_name": full_name,
                    "date_of_birth": dob,
                    "class_name": class_name,
                    "gender": gender,
                    "errors": errors,
                    "action": "Chờ đối chiếu Supabase",
                }
            )

        for code, indexes in code_indices.items():
            if len(indexes) > 1:
                for index in indexes:
                    normalized_rows[index]["errors"].append(
                        "Mã học sinh bị trùng trong tệp Excel."
                    )

        all_input_classes = {
            row["class_name"] for row in normalized_rows
            if row["class_name"]
        }
        if len(all_input_classes) != 40:
            global_error = (
                "Danh sách phải bao phủ đủ 40 lớp; hiện có "
                f"{len(all_input_classes)} lớp khác nhau."
            )
            return self._student_import_result(normalized_rows, [global_error])

        if any(row["errors"] for row in normalized_rows):
            return self._student_import_result(normalized_rows)

        # Confirm exactly one active year and that it is 2026-2027.
        try:
            year_response = (
                self.db.table("academic_years")
                .select("id, year_code, display_name")
                .eq("is_active", True)
                .limit(2)
                .execute()
            )
            active_years = year_response.data or []
            if len(active_years) != 1 or active_years[0].get("year_code") != "2026-2027":
                return self._student_import_result(
                    normalized_rows,
                    ["Cơ sở dữ liệu phải có đúng một năm học đang hoạt động là 2026-2027."],
                )
            year_id = str(active_years[0]["id"])

            class_response = (
                self.db.table("classes")
                .select("id, class_name, grade_level, capacity, is_active")
                .eq("academic_year_id", year_id)
                .eq("is_active", True)
                .order("class_name")
                .execute()
            )
            active_classes = class_response.data or []
            if len(active_classes) != 40:
                return self._student_import_result(
                    normalized_rows,
                    [f"Năm học 2026-2027 cần đúng 40 lớp đang hoạt động; hiện có {len(active_classes)} lớp."],
                )

            classes_by_name: dict[str, dict[str, Any]] = {}
            for class_row in active_classes:
                name = str(class_row.get("class_name") or "").strip().upper()
                if name in classes_by_name:
                    return self._student_import_result(
                        normalized_rows,
                        [f"Tên lớp {name} bị trùng trong Supabase."],
                    )
                classes_by_name[name] = class_row

            class_counts = Counter(row["class_name"] for row in normalized_rows)
            missing_classes = sorted(all_input_classes - set(classes_by_name))
            extra_classes = sorted(set(classes_by_name) - all_input_classes)
            if missing_classes or extra_classes:
                details = []
                if missing_classes:
                    details.append("Thiếu lớp trong Supabase: " + ", ".join(missing_classes))
                if extra_classes:
                    details.append("Lớp đang hoạt động không có trong file: " + ", ".join(extra_classes))
                return self._student_import_result(normalized_rows, details)

            for row in normalized_rows:
                class_row = classes_by_name[row["class_name"]]
                expected_grade = int(row["class_name"][:2])
                if int(class_row.get("grade_level") or 0) != expected_grade:
                    row["errors"].append("Khối của lớp trong Supabase không khớp tên lớp.")
                if class_row.get("capacity") is None:
                    row["errors"].append("Lớp chưa được thiết lập sức chứa.")
                row["_class_id"] = str(class_row["id"])

            # Fetch matching student profiles in small IN-lists.
            codes = [row["student_code"] for row in normalized_rows]
            existing_students: dict[str, dict[str, Any]] = {}
            for start in range(0, len(codes), 200):
                code_chunk = codes[start:start + 200]
                response = (
                    self.db.table("students")
                    .select("id, student_code, full_name, date_of_birth, gender, is_active")
                    .in_("student_code", code_chunk)
                    .execute()
                )
                for record in response.data or []:
                    existing_students[str(record.get("student_code"))] = record

            # Fetch enrollment rows for matching existing profiles.
            existing_ids = [str(row["id"]) for row in existing_students.values()]
            enrollments_by_student: dict[str, dict[str, Any]] = {}
            for start in range(0, len(existing_ids), 200):
                id_chunk = existing_ids[start:start + 200]
                response = (
                    self.db.table("student_enrollments")
                    .select("id, student_id, class_id, enrollment_status")
                    .eq("academic_year_id", year_id)
                    .in_("student_id", id_chunk)
                    .execute()
                )
                for enrollment in response.data or []:
                    enrollments_by_student[str(enrollment.get("student_id"))] = enrollment

            # Read all current-year enrollments in pages for accurate class-capacity checks.
            current_year_enrollments: list[dict[str, Any]] = []
            offset = 0
            page_size = 1000
            while True:
                response = (
                    self.db.table("student_enrollments")
                    .select("class_id, enrollment_status")
                    .eq("academic_year_id", year_id)
                    .range(offset, offset + page_size - 1)
                    .execute()
                )
                page = response.data or []
                current_year_enrollments.extend(page)
                if len(page) < page_size:
                    break
                offset += page_size

        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể đối chiếu danh sách học sinh với năm học, lớp và dữ liệu ghi danh trong Supabase."
            ) from exc

        current_counts: dict[str, int] = {str(c["id"]): 0 for c in active_classes}
        for enrollment in current_year_enrollments:
            if enrollment.get("enrollment_status") == "studying":
                class_id = str(enrollment.get("class_id") or "")
                if class_id in current_counts:
                    current_counts[class_id] += 1

        incoming_counts: dict[str, int] = {class_id: 0 for class_id in current_counts}
        existing_student_count = 0
        new_student_count = 0
        existing_enrollment_count = 0
        new_enrollment_count = 0

        for row in normalized_rows:
            code = row["student_code"]
            class_row = classes_by_name[row["class_name"]]
            class_id = str(class_row["id"])
            existing = existing_students.get(code)
            enrollment = enrollments_by_student.get(str(existing.get("id"))) if existing else None

            if existing:
                existing_student_count += 1
                stored_dob = str(existing.get("date_of_birth") or "")[:10]
                if existing.get("is_active") is not True:
                    row["errors"].append("Hồ sơ học sinh đã tồn tại nhưng đang bị vô hiệu hóa.")
                if str(existing.get("full_name") or "").strip() != row["full_name"]:
                    row["errors"].append("Họ tên khác với hồ sơ học sinh đang có trong Supabase.")
                if stored_dob != row["date_of_birth"]:
                    row["errors"].append("Ngày sinh khác với hồ sơ học sinh đang có trong Supabase.")
                stored_gender = existing.get("gender")
                if stored_gender is not None and str(stored_gender) != row["gender"]:
                    row["errors"].append("Giới tính khác với hồ sơ học sinh đang có trong Supabase.")
                if not row["errors"]:
                    row["action"] = "Giữ nguyên hồ sơ hiện có"
            else:
                new_student_count += 1
                row["action"] = "Tạo hồ sơ học sinh mới"

            if enrollment:
                if str(enrollment.get("class_id")) != class_id or enrollment.get("enrollment_status") != "studying":
                    row["errors"].append("Hồ sơ đã có ghi danh năm 2026-2027 nhưng lớp hoặc trạng thái không khớp.")
                else:
                    existing_enrollment_count += 1
                    if not row["errors"]:
                        row["action"] = "Giữ nguyên hồ sơ và ghi danh hiện có"
            else:
                new_enrollment_count += 1
                incoming_counts[class_id] += 1
                if not row["errors"]:
                    row["action"] = (
                        "Tạo ghi danh mới"
                        if existing
                        else "Tạo hồ sơ và ghi danh mới"
                    )

        class_summary = []
        global_errors = []
        for class_name in sorted(classes_by_name, key=lambda value: (int(value[:2]), int(value.split("A", 1)[1]))):
            class_row = classes_by_name[class_name]
            class_id = str(class_row["id"])
            current_count = current_counts[class_id]
            incoming_count = incoming_counts[class_id]
            projected_count = current_count + incoming_count
            capacity = int(class_row["capacity"])
            class_summary.append(
                {
                    "Lớp": class_name,
                    "Số học sinh trong Excel": class_counts.get(class_name, 0),
                    "Đang ghi danh": current_count,
                    "Sẽ ghi danh thêm": incoming_count,
                    "Sĩ số sau nhập": projected_count,
                    "Sức chứa": capacity,
                    "Kết quả": "Đạt" if projected_count <= capacity else "Vượt sức chứa",
                }
            )
            if projected_count > capacity:
                global_errors.append(
                    f"Lớp {class_name} sẽ có {projected_count}/{capacity} học sinh sau nhập, vượt sức chứa."
                )

        result = self._student_import_result(normalized_rows, global_errors)
        result.update(
            {
                "active_classes": len(active_classes),
                "new_students": new_student_count,
                "existing_students": existing_student_count,
                "new_enrollments": new_enrollment_count,
                "existing_enrollments": existing_enrollment_count,
                "class_summary": class_summary,
                "payload_rows": [
                    {
                        "student_code": row["student_code"],
                        "full_name": row["full_name"],
                        "date_of_birth": row["date_of_birth"],
                        "class_name": row["class_name"],
                        "gender": row["gender"],
                    }
                    for row in normalized_rows
                ],
            }
        )
        return result

    def import_students_2026_2027(
        self,
        access_token: str,
        students: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Revalidate and atomically import profiles plus enrollments via the admin-only RPC."""
        actor_id = self.verify_admin(access_token)
        validation = self.validate_student_list(access_token, students)
        if validation.get("can_import") is not True:
            messages = list(validation.get("global_errors") or [])
            for row in validation.get("rows") or []:
                if row.get("errors"):
                    messages.append(
                        f"Dòng {row.get('row_number')}: " + "; ".join(row["errors"])
                    )
            message = " | ".join(messages[:8]) or "Danh sách học sinh chưa đạt kiểm tra."
            raise AdminServiceError(
                "Không thể nhập dữ liệu vì kết quả kiểm tra hiện tại không còn hợp lệ. "
                + message
            )

        try:
            response = self.db.rpc(
                "rpc_import_students_2026_2027",
                {
                    "p_actor_id": actor_id,
                    "p_rows": validation["payload_rows"],
                },
            ).execute()
            payload = self._rpc_object(response.data, "import students 2026-2027")
            if payload.get("success") is not True:
                raise AdminServiceError(
                    "RPC nhập học sinh không xác nhận thành công. Không nên chạy lại cho đến khi đối soát dữ liệu."
                )
            return payload
        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể nhập danh sách học sinh. Giao dịch RPC đã bị từ chối hoặc rollback; "
                "hãy kiểm tra log Supabase và đối soát dữ liệu trước khi thử lại."
            ) from exc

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
            # Đọc lại hồ sơ để xác định UPDATE đã được Supabase
            # thực hiện hay chưa trước khi quyết định rollback Auth.
            try:
                verify_profile_response = (
                    self.db.table("user_profiles")
                    .select("id, full_name, email, phone_number")
                    .eq("id", target_user_id)
                    .limit(1)
                    .execute()
                )
                current_profiles = verify_profile_response.data or []

            except Exception as verify_profile_exc:
                raise AdminServiceError(
                    "Không thể xác minh kết quả cập nhật hồ sơ. "
                    "Chưa thực hiện rollback email Auth để tránh "
                    "làm hai hệ thống không đồng bộ. "
                    "Cần kiểm tra thủ công trước khi thao tác tiếp."
                ) from verify_profile_exc

            if not current_profiles:
                raise AdminServiceError(
                    "Không tìm thấy hồ sơ khi xác minh kết quả cập nhật. "
                    "Cần kiểm tra thủ công; email Auth được giữ nguyên."
                ) from exc

            current_profile = current_profiles[0]

            current_name = str(
                current_profile.get("full_name") or ""
            ).strip()

            current_email = str(
                current_profile.get("email") or ""
            ).strip().lower()

            current_phone = str(
                current_profile.get("phone_number") or ""
            ).strip() or None

            old_name = str(
                target.get("full_name") or ""
            ).strip()

            old_phone = str(
                target.get("phone_number") or ""
            ).strip() or None

            # Kiểm tra UPDATE đã thực sự được commit hay chưa.
            profile_has_new_values = (
                current_name == full_name
                and current_email == email
                and current_phone == (phone_number or None)
            )

            if profile_has_new_values:
                # UPDATE đã thành công nhưng phản hồi có thể bị mất.
                # Không rollback Auth.
                return

            # Chỉ rollback nếu xác nhận hồ sơ vẫn giữ nguyên dữ liệu cũ.
            profile_has_old_values = (
                current_name == old_name
                and current_email == old_email
                and current_phone == old_phone
            )

            if not profile_has_old_values:
                raise AdminServiceError(
                    "Hồ sơ hiện tại không khớp hoàn toàn với dữ liệu "
                    "cũ hoặc dữ liệu mới. Không tự động rollback email Auth. "
                    "Cần kiểm tra thủ công."
                ) from exc

            # Chỉ cần rollback Auth khi email thực sự đã thay đổi.
            if email_changed:
                try:
                    httpx.put(
                        f"{self.url}/auth/v1/admin/users/{target_user_id}",
                        headers=headers,
                        json={
                            "email": old_email,
                            "email_confirm": True,
                        },
                        timeout=self.timeout_seconds,
                    )
                except Exception:
                    # Phản hồi rollback không chắc chắn.
                    # Tiếp tục GET để xác minh trạng thái thực tế.
                    pass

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

                    restored_email = str(
                        auth_data.get("email") or ""
                    ).strip().lower()

                    if restored_email != old_email:
                        raise AdminServiceError(
                            "Không xác minh được email Auth đã khôi phục "
                            "về địa chỉ cũ. Cần kiểm tra thủ công."
                        )

                except AdminServiceError:
                    raise

                except Exception as verify_exc:
                    raise AdminServiceError(
                        "Không thể xác minh email sau khi rollback. "
                        "Cần kiểm tra trạng thái Auth và hồ sơ giáo viên "
                        "thủ công."
                    ) from verify_exc

            # Luôn báo lỗi nếu hồ sơ vẫn giữ nguyên dữ liệu cũ.
            raise AdminServiceError(
                "Cập nhật hồ sơ giáo viên thất bại. "
                + (
                    "Email trong Supabase Auth đã được xác minh "
                    "khôi phục về địa chỉ cũ."
                    if email_changed
                    else "Dữ liệu hồ sơ chưa được cập nhật."
                )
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
            # Đọc lại hồ sơ trước khi quyết định rollback Auth.
            try:
                verify_profile_response = (
                    self.db.table("user_profiles")
                    .select("id, full_name, email, phone_number")
                    .eq("id", target_user_id)
                    .limit(1)
                    .execute()
                )
                current_profiles = verify_profile_response.data or []

            except Exception as verify_profile_exc:
                raise AdminServiceError(
                    "Không thể xác minh kết quả cập nhật hồ sơ. "
                    "Không tự động rollback email Auth để tránh "
                    "làm hai hệ thống không đồng bộ. "
                    "Cần kiểm tra thủ công."
                ) from verify_profile_exc

            if not current_profiles:
                raise AdminServiceError(
                    "Không tìm thấy hồ sơ khi xác minh kết quả cập nhật. "
                    "Email Auth được giữ nguyên; cần kiểm tra thủ công."
                ) from exc

            current_profile = current_profiles[0]

            current_name = str(
                current_profile.get("full_name") or ""
            ).strip()

            current_email = str(
                current_profile.get("email") or ""
            ).strip().lower()

            current_phone = str(
                current_profile.get("phone_number") or ""
            ).strip() or None

            old_name = str(
                target.get("full_name") or ""
            ).strip()

            old_phone = str(
                target.get("phone_number") or ""
            ).strip() or None

            # Nếu hồ sơ đã có đầy đủ dữ liệu mới thì UPDATE
            # thực tế đã thành công, dù phản hồi trước đó bị mất.
            profile_has_new_values = (
                current_name == full_name
                and current_email == email
                and current_phone == (phone_number or None)
            )

            if profile_has_new_values:
                return

            # Chỉ rollback khi xác nhận hồ sơ vẫn giữ nguyên dữ liệu cũ.
            profile_has_old_values = (
                current_name == old_name
                and current_email == old_email
                and current_phone == old_phone
            )

            if not profile_has_old_values:
                raise AdminServiceError(
                    "Hồ sơ hiện tại không khớp hoàn toàn với dữ liệu cũ "
                    "hoặc dữ liệu mới. Không tự động rollback email Auth. "
                    "Cần kiểm tra thủ công."
                ) from exc

            if email_changed:
                # Khôi phục email Auth về địa chỉ cũ.
                try:
                    httpx.put(
                        f"{self.url}/auth/v1/admin/users/{target_user_id}",
                        headers=headers,
                        json={
                            "email": old_email,
                            "email_confirm": True,
                        },
                        timeout=self.timeout_seconds,
                    )
                except Exception:
                    # Phản hồi rollback không xác định.
                    # Sẽ xác minh trạng thái thực tế bằng GET.
                    pass

                # Luôn xác minh email thực tế trong Auth.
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
                            "Không xác minh được email Auth đã khôi phục "
                            "về địa chỉ cũ. Cần kiểm tra thủ công."
                        )

                except AdminServiceError:
                    raise

                except Exception as verify_exc:
                    raise AdminServiceError(
                        "Không thể xác minh trạng thái khôi phục email "
                        "trong Supabase Auth. Cần kiểm tra thủ công."
                    ) from verify_exc

            raise AdminServiceError(
                "Cập nhật hồ sơ giáo viên thất bại. "
                + (
                    "Email trong Supabase Auth đã được xác minh "
                    "khôi phục về địa chỉ cũ."
                    if email_changed
                    else "Dữ liệu hồ sơ chưa được cập nhật."
                )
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

    # --------------------------------------------------
    # TEACHER INVITATION BATCHES (DURABLE / RPC-BASED)
    # --------------------------------------------------

    def _invitation_rpc(self, function_name: str, params: dict[str, Any]) -> Any:
        """Call a privileged invitation RPC and return its JSON payload."""
        try:
            response = self.db.rpc(function_name, params).execute()
            return response.data
        except Exception as exc:
            raise AdminServiceError(
                f"Không thể thực hiện thao tác lưu trạng thái lời mời ({function_name})."
            ) from exc

    @staticmethod
    def _rpc_object(data: Any, operation: str) -> dict[str, Any]:
        if isinstance(data, dict):
            return data
        if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
            return data[0]
        raise AdminServiceError(
            f"Dữ liệu phản hồi từ Supabase không hợp lệ ({operation})."
        )

    def list_teacher_invitation_batches(
        self,
        access_token: str,
        file_hash: str,
    ) -> list[dict[str, Any]]:
        """List all durable import batches that share an exact file hash."""
        actor_id = self.verify_admin(access_token)
        if not isinstance(file_hash, str) or len(file_hash) != 64:
            raise AdminServiceError("Mã SHA-256 của tệp không hợp lệ.")
        data = self._invitation_rpc(
            "rpc_list_teacher_invitation_batches_by_hash",
            {"p_actor_id": actor_id, "p_file_hash": file_hash.lower()},
        )
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise AdminServiceError("Danh sách đợt nhập từ Supabase không đúng định dạng.")
        return data

    def create_teacher_invitation_batch(
        self,
        access_token: str,
        file_hash: str,
        teachers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Persist a batch and its email/row identifiers before sending invitations."""
        actor_id = self.verify_admin(access_token)
        if not isinstance(file_hash, str) or len(file_hash) != 64:
            raise AdminServiceError("Mã SHA-256 của tệp không hợp lệ.")
        if not isinstance(teachers, list) or not teachers:
            raise AdminServiceError("Không có giáo viên hợp lệ để tạo đợt nhập.")

        requests: list[dict[str, Any]] = []
        seen_rows: set[int] = set()
        seen_emails: set[str] = set()
        for index, teacher in enumerate(teachers, start=1):
            if not isinstance(teacher, dict) or teacher.get("is_valid") is not True:
                continue
            email = str(teacher.get("email") or "").strip().lower()
            try:
                row_number = int(teacher.get("row_number") or index + 1)
            except (TypeError, ValueError):
                row_number = index + 1
            if row_number < 2 or not email or "@" not in email or any(c.isspace() for c in email):
                raise AdminServiceError("Dữ liệu dòng/email không hợp lệ khi tạo đợt nhập.")
            if row_number in seen_rows or email in seen_emails:
                raise AdminServiceError("Tệp có số dòng hoặc email bị trùng; không thể tạo đợt nhập.")
            seen_rows.add(row_number)
            seen_emails.add(email)
            requests.append({"row_number": row_number, "email": email})

        if not requests:
            raise AdminServiceError("Không có dòng hợp lệ để tạo đợt nhập.")
        if len(requests) > 500:
            raise AdminServiceError("Mỗi đợt nhập chỉ hỗ trợ tối đa 500 giáo viên.")

        data = self._invitation_rpc(
            "rpc_create_teacher_invitation_batch",
            {
                "p_actor_id": actor_id,
                "p_file_hash": file_hash.lower(),
                "p_requests": requests,
            },
        )
        payload = self._rpc_object(data, "create batch")
        if not payload.get("batch_id"):
            raise AdminServiceError("Supabase không trả về batch_id sau khi tạo đợt nhập.")
        return payload

    def get_teacher_invitation_batch(
        self,
        access_token: str,
        batch_id: str,
    ) -> dict[str, Any]:
        """Read a batch and its persisted request states."""
        actor_id = self.verify_admin(access_token)
        try:
            normalized_batch_id = str(UUID(str(batch_id)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise AdminServiceError("Mã đợt nhập không hợp lệ.") from exc
        data = self._invitation_rpc(
            "rpc_get_teacher_invitation_batch",
            {"p_actor_id": actor_id, "p_batch_id": normalized_batch_id},
        )
        payload = self._rpc_object(data, "get batch")
        if not isinstance(payload.get("batch"), dict) or not isinstance(payload.get("requests"), list):
            raise AdminServiceError("Dữ liệu đợt nhập trong Supabase không đúng định dạng.")
        return payload

    def _find_auth_user_for_invitation(
        self,
        email: str,
        invitation_request_id: str,
    ) -> tuple[str, str | None, dict[str, Any] | None]:
        """Search all Auth pages; distinguish exact match, absence and conflict."""
        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }
        normalized_email = email.strip().lower()
        matched: list[dict[str, Any]] = []
        email_exists = False
        page = 1
        per_page = 1000
        try:
            while True:
                response = httpx.get(
                    f"{self.url}/auth/v1/admin/users",
                    headers=headers,
                    params={"page": page, "per_page": per_page},
                    timeout=self.timeout_seconds,
                )
                response.raise_for_status()
                payload = response.json()
                users = payload.get("users") if isinstance(payload, dict) else None
                if not isinstance(users, list):
                    raise AdminServiceError("Dữ liệu người dùng Auth không đúng định dạng.")
                for user in users:
                    if not isinstance(user, dict):
                        raise AdminServiceError("Một bản ghi Auth không đúng định dạng.")
                    current_email = str(user.get("email") or "").strip().lower()
                    if current_email != normalized_email:
                        continue
                    email_exists = True
                    metadata = user.get("user_metadata")
                    marker = metadata.get("invitation_request_id") if isinstance(metadata, dict) else None
                    if str(marker or "") == invitation_request_id:
                        matched.append(user)
                if len(users) < per_page:
                    break
                page += 1
        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể đối soát email trong Supabase Auth. Trạng thái lời mời chưa được kết luận."
            ) from exc

        if len(matched) == 1:
            try:
                user_id = str(UUID(str(matched[0].get("id"))))
            except (ValueError, TypeError, AttributeError) as exc:
                raise AdminServiceError("Auth trả về ID tài khoản không hợp lệ; cần kiểm tra thủ công.") from exc
            return "found", user_id, matched[0]
        if len(matched) > 1:
            return "conflict", None, None
        if email_exists:
            return "conflict", None, None
        return "absent", None, None

    def _verify_auth_invitation_user(
        self,
        user_id: str,
        email: str,
        invitation_request_id: str,
    ) -> dict[str, Any]:
        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }
        try:
            response = httpx.get(
                f"{self.url}/auth/v1/admin/users/{user_id}",
                headers=headers,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            user = payload.get("user", payload) if isinstance(payload, dict) else None
            if not isinstance(user, dict):
                raise AdminServiceError("Không đọc được dữ liệu tài khoản Auth cần xác minh.")
            verified_id = str(UUID(str(user.get("id"))))
            verified_email = str(user.get("email") or "").strip().lower()
            metadata = user.get("user_metadata")
            marker = metadata.get("invitation_request_id") if isinstance(metadata, dict) else None
            if verified_id != user_id or verified_email != email.lower() or str(marker or "") != invitation_request_id:
                raise AdminServiceError(
                    "Tài khoản Auth không khớp email và mã lời mời đã lưu. Không tạo hồ sơ; cần kiểm tra thủ công."
                )
            return user
        except AdminServiceError:
            raise
        except Exception as exc:
            raise AdminServiceError(
                "Không thể xác minh trực tiếp tài khoản trong Supabase Auth."
            ) from exc

    def _ensure_teacher_profile(
        self,
        *,
        user_id: str,
        full_name: str,
        email: str,
        phone_number: str | None,
        main_subject_id: str,
    ) -> None:
        """Idempotently create/verify the application profile; never delete Auth."""
        expected_email = email.strip().lower()
        columns = "id, full_name, email, phone_number, main_subject_id, role, is_active"
        try:
            by_id = (
                self.db.table("user_profiles")
                .select(columns)
                .eq("id", user_id)
                .limit(1)
                .execute()
            ).data or []
            if by_id:
                profile = by_id[0]
                if str(profile.get("email") or "").strip().lower() != expected_email or profile.get("role") != "teacher":
                    raise AdminServiceError(
                        "ID Auth đã có hồ sơ nhưng email/vai trò không khớp. Cần kiểm tra thủ công."
                    )
                return

            by_email = (
                self.db.table("user_profiles")
                .select(columns)
                .ilike("email", expected_email)
                .limit(1)
                .execute()
            ).data or []
            if by_email:
                raise AdminServiceError(
                    "Email đã có hồ sơ gắn với một Auth ID khác. Không tự động hợp nhất; cần kiểm tra thủ công."
                )

            self.db.table("user_profiles").insert(
                {
                    "id": user_id,
                    "full_name": full_name,
                    "email": expected_email,
                    "phone_number": phone_number or None,
                    "main_subject_id": main_subject_id,
                    "role": "teacher",
                    "is_active": True,
                }
            ).execute()
        except AdminServiceError:
            raise
        except Exception as insert_exc:
            # A timeout/connection error may occur after the insert committed.
            try:
                check = (
                    self.db.table("user_profiles")
                    .select(columns)
                    .eq("id", user_id)
                    .limit(1)
                    .execute()
                ).data or []
                if check:
                    profile = check[0]
                    if str(profile.get("email") or "").strip().lower() == expected_email and profile.get("role") == "teacher":
                        return
            except Exception as check_exc:
                raise AdminServiceError(
                    "Tạo hồ sơ gặp lỗi và không thể xác minh kết quả. Tài khoản Auth được giữ nguyên; hãy tiếp tục đối soát đợt nhập."
                ) from check_exc
            raise AdminServiceError(
                "Không thể tạo hồ sơ giáo viên. Tài khoản Auth được giữ nguyên; hãy tiếp tục đối soát đợt nhập."
            ) from insert_exc

    def _invitation_state_rpc(
        self,
        function_name: str,
        actor_id: str,
        request_id: str,
        lease_token: str | None = None,
        error: str | None = None,
        auth_user_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "p_actor_id": actor_id,
            "p_request_id": request_id,
        }
        if lease_token is not None:
            params["p_lease_token"] = lease_token
        if error is not None:
            params["p_error"] = str(error)[:4000]
        if auth_user_id is not None:
            params["p_auth_user_id"] = auth_user_id
        return self._rpc_object(
            self._invitation_rpc(function_name, params),
            function_name,
        )

    def _claim_teacher_invitation(
        self,
        actor_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        return self._rpc_object(
            self._invitation_rpc(
                "rpc_claim_teacher_invitation_request",
                {
                    "p_actor_id": actor_id,
                    "p_request_id": request_id,
                    "p_lease_seconds": 300,
                },
            ),
            "claim request",
        )

    def _renew_teacher_invitation_lease(
        self,
        actor_id: str,
        request_id: str,
        lease_token: str,
    ) -> None:
        self._rpc_object(
            self._invitation_rpc(
                "rpc_renew_teacher_invitation_lease",
                {
                    "p_actor_id": actor_id,
                    "p_request_id": request_id,
                    "p_lease_token": lease_token,
                    "p_lease_seconds": 300,
                },
            ),
            "renew lease",
        )

    def _process_teacher_invitation_request(
        self,
        *,
        actor_id: str,
        request: dict[str, Any],
        teacher: dict[str, Any],
    ) -> tuple[str, str | None, str]:
        """Reconcile Auth, create/verify profile, and complete one durable request."""
        request_id = str(request.get("id") or "")
        email = str(teacher.get("email") or "").strip().lower()
        invitation_id = str(request.get("invitation_request_id") or "")
        full_name = str(teacher.get("full_name") or "").strip()
        phone = str(teacher.get("phone_number") or "").strip() or None
        subject_id = str(teacher.get("main_subject_id") or "").strip()
        persisted_status = str(request.get("status") or "pending")
        auth_user_id = str(request.get("auth_user_id") or "").strip() or None

        if not request_id or not invitation_id:
            return "failed", None, "Thiếu mã yêu cầu hoặc mã lời mời đã lưu trong Supabase."
        if persisted_status == "completed":
            return "success", auth_user_id, "Yêu cầu đã hoàn tất trước đó; sử dụng kết quả đã lưu."
        if persisted_status == "failed":
            return "failed", None, str(request.get("last_error") or "Yêu cầu đã thất bại; không tự động gửi lại.")

        # An uncertain request is reconciled before it can ever be retried.
        if persisted_status in ("uncertain", "manual_review"):
            try:
                auth_state, found_id, _ = self._find_auth_user_for_invitation(email, invitation_id)
            except AdminServiceError as exc:
                return "uncertain", None, str(exc)
            if auth_state == "found" and found_id:
                try:
                    self._verify_auth_invitation_user(found_id, email, invitation_id)
                    self._invitation_state_rpc(
                        "rpc_resolve_teacher_invitation_auth_created",
                        actor_id,
                        request_id,
                        auth_user_id=found_id,
                    )
                    auth_user_id = found_id
                except AdminServiceError as exc:
                    return "manual_review", None, str(exc)
            elif auth_state == "absent":
                try:
                    self._invitation_state_rpc(
                        "rpc_resolve_teacher_invitation_absent",
                        actor_id,
                        request_id,
                    )
                    persisted_status = "pending"
                except AdminServiceError as exc:
                    return "uncertain", None, str(exc)
            else:
                return "manual_review", None, (
                    "Email đã tồn tại nhưng không khớp mã lời mời của đợt nhập. "
                    "Không gửi lại và không tạo hồ sơ tự động; cần kiểm tra thủ công."
                )

        try:
            claim = self._claim_teacher_invitation(actor_id, request_id)
        except AdminServiceError as exc:
            return "processing", auth_user_id, str(exc)

        if claim.get("claimed") is not True:
            status = str(claim.get("status") or "processing")
            if status == "uncertain":
                # A lease expired before Auth identity was recorded. Reconcile now.
                try:
                    auth_state, found_id, _ = self._find_auth_user_for_invitation(email, invitation_id)
                    if auth_state == "found" and found_id:
                        self._verify_auth_invitation_user(found_id, email, invitation_id)
                        self._invitation_state_rpc(
                            "rpc_resolve_teacher_invitation_auth_created",
                            actor_id,
                            request_id,
                            auth_user_id=found_id,
                        )
                        request = dict(request, status="auth_created", auth_user_id=found_id)
                        return self._process_teacher_invitation_request(
                            actor_id=actor_id, request=request, teacher=teacher
                        )
                    if auth_state == "absent":
                        self._invitation_state_rpc(
                            "rpc_resolve_teacher_invitation_absent",
                            actor_id,
                            request_id,
                        )
                        request = dict(request, status="pending", auth_user_id=None)
                        return self._process_teacher_invitation_request(
                            actor_id=actor_id, request=request, teacher=teacher
                        )
                    return "manual_review", None, "Email Auth không khớp mã lời mời; cần kiểm tra thủ công."
                except AdminServiceError as exc:
                    return "uncertain", None, str(exc)
            if status == "completed":
                return "success", auth_user_id, "Yêu cầu đã được một tiến trình khác hoàn tất."
            return status, auth_user_id, str(claim.get("message") or "Yêu cầu hiện chưa thể xử lý.")

        lease_token = str(claim.get("lease_token") or "")
        if not lease_token:
            return "processing", auth_user_id, "Supabase không trả về lease_token; không thể tiếp tục an toàn."
        auth_user_id = str(claim.get("auth_user_id") or auth_user_id or "").strip() or None

        def mark_auth_and_reclaim(found_user_id: str) -> tuple[str | None, str | None]:
            self._verify_auth_invitation_user(found_user_id, email, invitation_id)
            self._invitation_state_rpc(
                "rpc_mark_teacher_invitation_auth_created",
                actor_id,
                request_id,
                lease_token=lease_token,
                auth_user_id=found_user_id,
            )
            new_claim = self._claim_teacher_invitation(actor_id, request_id)
            if new_claim.get("claimed") is not True:
                return None, str(new_claim.get("message") or new_claim.get("status") or "Không thể claim lại yêu cầu.")
            new_token = str(new_claim.get("lease_token") or "")
            new_auth_id = str(new_claim.get("auth_user_id") or found_user_id)
            if not new_token:
                return None, "Không nhận được lease_token sau khi xác nhận Auth đã tạo."
            return new_token, new_auth_id

        try:
            if auth_user_id:
                self._verify_auth_invitation_user(auth_user_id, email, invitation_id)
            else:
                auth_state, found_id, _ = self._find_auth_user_for_invitation(email, invitation_id)
                if auth_state == "conflict":
                    self._invitation_state_rpc(
                        "rpc_mark_teacher_invitation_manual_review",
                        actor_id,
                        request_id,
                        lease_token=lease_token,
                        error="Email tồn tại trong Auth nhưng không khớp invitation_request_id đã lưu.",
                    )
                    return "manual_review", None, "Email đã tồn tại trong Auth nhưng không khớp mã lời mời. Cần kiểm tra thủ công."
                if auth_state == "found" and found_id:
                    new_token, new_auth_id = mark_auth_and_reclaim(found_id)
                    if not new_token or not new_auth_id:
                        return "processing", found_id, new_auth_id or "Không thể claim lại yêu cầu sau khi xác nhận Auth."
                    lease_token, auth_user_id = new_token, new_auth_id
                else:
                    # Renew immediately before the external side effect.
                    self._renew_teacher_invitation_lease(actor_id, request_id, lease_token)
                    headers = {
                        "apikey": self.service_role_key,
                        "Authorization": f"Bearer {self.service_role_key}",
                        "Content-Type": "application/json",
                    }
                    http_status: int | None = None
                    is_http_error = False
                    try:
                        response = httpx.post(
                            f"{self.url}/auth/v1/invite",
                            params={"redirect_to": "https://tracuudiem-thpttanchau.streamlit.app/"},
                            headers=headers,
                            json={
                                "email": email,
                                "data": {
                                    "full_name": full_name,
                                    "invitation_request_id": invitation_id,
                                },
                            },
                            timeout=self.timeout_seconds,
                        )
                        http_status = response.status_code
                        is_http_error = response.is_error
                    except httpx.RequestError as invite_exc:
                        # The request may have reached Auth. Never blindly repeat it.
                        try:
                            reconcile_state, reconcile_id, _ = self._find_auth_user_for_invitation(email, invitation_id)
                        except AdminServiceError:
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_uncertain",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error="Lỗi kết nối khi gửi lời mời; không thể xác định kết quả Auth.",
                            )
                            return "uncertain", None, "Lỗi kết nối khi gửi lời mời; trạng thái Auth chưa xác định. Hệ thống sẽ không gửi lại tự động."
                        if reconcile_state == "found" and reconcile_id:
                            new_token, new_auth_id = mark_auth_and_reclaim(reconcile_id)
                            if not new_token or not new_auth_id:
                                return "processing", reconcile_id, new_auth_id or "Không thể claim lại yêu cầu."
                            lease_token, auth_user_id = new_token, new_auth_id
                        elif reconcile_state == "absent":
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_uncertain",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error="Lỗi kết nối khi gửi lời mời; cần xác minh Auth trước khi thử lại.",
                            )
                            return "uncertain", None, "Lỗi kết nối và chưa tìm thấy tài khoản Auth. Yêu cầu được giữ ở trạng thái cần đối soát, không tự gửi lại."
                        else:
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_manual_review",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error="Email tồn tại nhưng metadata không khớp sau lỗi kết nối.",
                            )
                            return "manual_review", None, "Email Auth có tồn tại nhưng không khớp mã lời mời; cần kiểm tra thủ công."

                    if not auth_user_id and not is_http_error:
                        # Even a 2xx response is not enough: verify the durable Auth record.
                        reconcile_state, reconcile_id, _ = self._find_auth_user_for_invitation(email, invitation_id)
                        if reconcile_state == "found" and reconcile_id:
                            new_token, new_auth_id = mark_auth_and_reclaim(reconcile_id)
                            if not new_token or not new_auth_id:
                                return "processing", reconcile_id, new_auth_id or "Không thể claim lại yêu cầu."
                            lease_token, auth_user_id = new_token, new_auth_id
                        elif reconcile_state == "conflict":
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_manual_review",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error="Email tồn tại nhưng Auth metadata không khớp phản hồi lời mời.",
                            )
                            return "manual_review", None, "Email Auth không khớp mã lời mời; cần kiểm tra thủ công."
                        else:
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_uncertain",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error="Auth chưa xuất hiện sau phản hồi gửi lời mời thành công.",
                            )
                            return "uncertain", None, "Auth chưa xác nhận được sau khi gửi lời mời; không gửi lại tự động."
                    elif not auth_user_id and is_http_error:
                        # Reconcile first: some Auth errors can be returned after a successful create.
                        reconcile_state, reconcile_id, _ = self._find_auth_user_for_invitation(email, invitation_id)
                        if reconcile_state == "found" and reconcile_id:
                            new_token, new_auth_id = mark_auth_and_reclaim(reconcile_id)
                            if not new_token or not new_auth_id:
                                return "processing", reconcile_id, new_auth_id or "Không thể claim lại yêu cầu."
                            lease_token, auth_user_id = new_token, new_auth_id
                        elif reconcile_state == "conflict":
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_manual_review",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error=f"Auth API trả HTTP {http_status}; email đã tồn tại nhưng không khớp mã lời mời.",
                            )
                            return "manual_review", None, f"Auth API trả HTTP {http_status}; email đang tồn tại nhưng không khớp mã lời mời. Cần kiểm tra thủ công."
                        elif 400 <= http_status < 500:
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_failed",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error=f"Supabase Auth từ chối lời mời (HTTP {http_status}).",
                            )
                            return "failed", None, f"Supabase Auth từ chối lời mời (HTTP {http_status}); không tự động gửi lại."
                        else:
                            self._invitation_state_rpc(
                                "rpc_mark_teacher_invitation_uncertain",
                                actor_id,
                                request_id,
                                lease_token=lease_token,
                                error=f"Supabase Auth trả HTTP {http_status}; cần đối soát trước khi thử lại.",
                            )
                            return "uncertain", None, f"Supabase Auth trả HTTP {http_status}; trạng thái chưa chắc chắn, không tự gửi lại."

            if not auth_user_id:
                return "processing", None, "Đã claim yêu cầu nhưng chưa xác định được Auth user ID."

            # Keep the lease alive before the profile write.
            self._renew_teacher_invitation_lease(actor_id, request_id, lease_token)
            self._ensure_teacher_profile(
                user_id=auth_user_id,
                full_name=full_name,
                email=email,
                phone_number=phone,
                main_subject_id=subject_id,
            )
            self._invitation_state_rpc(
                "rpc_complete_teacher_invitation_request",
                actor_id,
                request_id,
                lease_token=lease_token,
            )
            return "success", auth_user_id, "Đã xác minh Auth, đồng bộ hồ sơ và hoàn tất yêu cầu."

        except AdminServiceError as exc:
            # Keep the claimed request recoverable. Once the lease expires,
            # claim/reconciliation decides whether Auth was created.
            return "processing", auth_user_id, str(exc)
        except Exception:
            return "processing", auth_user_id, (
                "Đã xảy ra lỗi ngoài dự kiến. Yêu cầu vẫn được lưu; sau khi lease hết hạn, "
                "hệ thống sẽ đối soát Auth trước khi xử lý tiếp."
            )

    def create_teacher_account(
        self,
        access_token: str,
        full_name: str,
        email: str,
        phone_number: str | None = None,
        main_subject_id: str | None = None,
    ) -> str:
        """Create or resume one teacher invitation using the durable batch mechanism."""
        self.verify_admin(access_token)
        full_name = str(full_name or "").strip()
        email = str(email or "").strip().lower()
        phone = "".join(c for c in str(phone_number or "") if c.isdigit())
        if len(phone) == 9:
            phone = "0" + phone
        if not full_name:
            raise AdminServiceError("Vui lòng nhập họ và tên giáo viên.")
        if not email or email.count("@") != 1 or any(c.isspace() for c in email):
            raise AdminServiceError("Địa chỉ email không hợp lệ.")
        if phone and (len(phone) != 10 or not phone.startswith("0")):
            raise AdminServiceError("Số điện thoại phải có 10 chữ số và bắt đầu bằng số 0.")
        try:
            subject_id = str(UUID(str(main_subject_id)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise AdminServiceError("Vui lòng chọn môn dạy chính hợp lệ.") from exc

        teacher = {
            "row_number": 2,
            "full_name": full_name,
            "email": email,
            "phone_number": phone,
            "main_subject_id": subject_id,
            "is_valid": True,
        }
        canonical = json.dumps(
            {"email": email, "full_name": full_name, "phone_number": phone, "main_subject_id": subject_id},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        file_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        existing_batches = self.list_teacher_invitation_batches(access_token, file_hash)
        if len(existing_batches) > 1:
            raise AdminServiceError(
                "Có nhiều đợt nhập trùng dữ liệu tài khoản này. Hãy chọn đợt cần tiếp tục trong giao diện nhập Excel hoặc kiểm tra thủ công."
            )
        if existing_batches:
            batch_id = str(existing_batches[0].get("id") or "")
        else:
            created = self.create_teacher_invitation_batch(access_token, file_hash, [teacher])
            batch_id = str(created.get("batch_id") or "")
        results = self.create_teacher_accounts_bulk(
            access_token,
            [teacher],
            file_hash=file_hash,
            batch_id=batch_id,
        )
        if results and results[0].get("status") == "success" and results[0].get("user_id"):
            return str(results[0]["user_id"])
        message = results[0].get("message") if results else "Không nhận được kết quả xử lý."
        raise AdminServiceError(str(message))


    @staticmethod
    def calculate_teacher_import_hash(
        teachers: list[dict[str, Any]],
    ) -> str:
        """Calculate a stable SHA-256 hash from normalized teacher records."""

        if not isinstance(teachers, list) or not teachers:
            raise AdminServiceError(
                "Danh sách giáo viên không có dữ liệu để tính mã SHA-256."
            )

        canonical_rows = []

        for index, item in enumerate(teachers, start=1):
            if not isinstance(item, dict) or item.get("is_valid") is not True:
                continue

            full_name = str(item.get("full_name") or "").strip()
            email = str(item.get("email") or "").strip().lower()

            phone = "".join(
                char
                for char in str(item.get("phone_number") or "")
                if char.isdigit()
            )

            if len(phone) == 9:
                phone = "0" + phone

            try:
                row_number = int(item.get("row_number") or index + 1)
                subject_id = str(UUID(str(item.get("main_subject_id"))))
            except (ValueError, TypeError, AttributeError) as exc:
                raise AdminServiceError(
                    f"Dữ liệu dòng {index + 1} không có số dòng "
                    "hoặc ID môn học hợp lệ."
                ) from exc

            canonical_rows.append(
                {
                    "row_number": row_number,
                    "full_name": full_name,
                    "email": email,
                    "phone_number": phone,
                    "main_subject_id": subject_id,
                }
            )

        if not canonical_rows:
            raise AdminServiceError(
                "Không có giáo viên hợp lệ để tính mã SHA-256."
            )

        serialized = json.dumps(
            canonical_rows,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

        return hashlib.sha256(
            serialized.encode("utf-8")
        ).hexdigest()


    def create_teacher_accounts_bulk(
        self,
        access_token: str,
        teachers: list[dict[str, Any]],
        *,
        file_hash: str | None = None,
        batch_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Create/resume a batch; the database is the source of truth across sessions."""
        actor_id = self.verify_admin(access_token)
        if not isinstance(teachers, list) or not teachers:
            raise AdminServiceError("Danh sách giáo viên không có dữ liệu.")

        active_subjects = self.get_active_subjects()
        active_subject_ids = {subject["id"] for subject in active_subjects.values()}
        normalized_teachers: list[dict[str, Any]] = []
        seen_emails: set[str] = set()
        seen_rows: set[int] = set()
        for index, raw in enumerate(teachers, start=1):
            if not isinstance(raw, dict) or raw.get("is_valid") is not True:
                continue
            teacher = dict(raw)
            teacher["full_name"] = str(raw.get("full_name") or "").strip()
            teacher["email"] = str(raw.get("email") or "").strip().lower()
            phone = "".join(c for c in str(raw.get("phone_number") or "") if c.isdigit())
            if len(phone) == 9:
                phone = "0" + phone
            teacher["phone_number"] = phone
            try:
                teacher["row_number"] = int(raw.get("row_number") or index + 1)
                teacher["main_subject_id"] = str(UUID(str(raw.get("main_subject_id"))))
            except (ValueError, TypeError, AttributeError):
                raise AdminServiceError(f"Dữ liệu dòng {index + 1} không có số dòng hoặc ID môn học hợp lệ.")
            if not teacher["full_name"] or not teacher["email"] or "@" not in teacher["email"]:
                raise AdminServiceError(f"Thiếu họ tên hoặc email hợp lệ ở dòng {teacher['row_number']}.")
            if phone and (
                len(phone) != 10 or not phone.startswith("0")
            ):
                raise AdminServiceError(
                    f"Số điện thoại ở dòng {teacher['row_number']} không hợp lệ."
                )
            if teacher["main_subject_id"] not in active_subject_ids:
                raise AdminServiceError(f"Môn dạy chính ở dòng {teacher['row_number']} không còn hoạt động.")
            if teacher["email"] in seen_emails or teacher["row_number"] in seen_rows:
                raise AdminServiceError("Tệp có email hoặc số dòng bị trùng.")
            seen_emails.add(teacher["email"])
            seen_rows.add(teacher["row_number"])
            normalized_teachers.append(teacher)

        if not normalized_teachers:
            raise AdminServiceError("Không có giáo viên hợp lệ để xử lý.")
        if len(normalized_teachers) > 500:
            raise AdminServiceError("Mỗi đợt nhập chỉ hỗ trợ tối đa 500 giáo viên.")
        calculated_file_hash = self.calculate_teacher_import_hash(
            normalized_teachers
        )
        # Giữ tương thích với các đợt tạo tài khoản riêng lẻ
        # được lưu bằng cấu trúc SHA-256 cũ (không có row_number).
        legacy_single_hash = None

        if (
            len(normalized_teachers) == 1
            and normalized_teachers[0]["row_number"] == 2
        ):
            teacher = normalized_teachers[0]

            legacy_payload = {
                "email": teacher["email"],
                "full_name": teacher["full_name"],
                "phone_number": teacher["phone_number"],
                "main_subject_id": teacher["main_subject_id"],
            }

            legacy_serialized = json.dumps(
                legacy_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )

            legacy_single_hash = hashlib.sha256(
                legacy_serialized.encode("utf-8")
            ).hexdigest()

        accepted_hashes = {calculated_file_hash}

        if legacy_single_hash:
            accepted_hashes.add(legacy_single_hash)

        if file_hash is None:
            file_hash = calculated_file_hash

        elif (
            not isinstance(file_hash, str)
            or file_hash.lower() not in accepted_hashes
        ):
            raise AdminServiceError(
                "Mã SHA-256 không khớp với dữ liệu giáo viên "
                "đang xử lý. Không tiếp tục nhập danh sách."
            )
        else:
            file_hash = file_hash.lower()

        if batch_id:
            persisted = self.get_teacher_invitation_batch(access_token, batch_id)
            if str(persisted["batch"].get("file_hash") or "") != file_hash:
                raise AdminServiceError("Mã SHA-256 không khớp đợt nhập đã chọn; không tiếp tục xử lý.")
        else:
            created = self.create_teacher_invitation_batch(access_token, file_hash, normalized_teachers)
            batch_id = str(created["batch_id"])
            persisted = self.get_teacher_invitation_batch(access_token, batch_id)

        request_map = {
            (int(item.get("row_number")), str(item.get("email") or "").lower()): item
            for item in persisted["requests"]
            if isinstance(item, dict)
        }
        results: list[dict[str, Any]] = []
        for teacher in normalized_teachers:
            key = (teacher["row_number"], teacher["email"])
            request = request_map.get(key)
            if request is None:
                results.append({
                    "row_number": teacher["row_number"],
                    "full_name": teacher["full_name"],
                    "email": teacher["email"],
                    "status": "manual_review",
                    "user_id": None,
                    "message": "Không tìm thấy yêu cầu tương ứng trong đợt nhập đã lưu.",
                })
                continue

            if str(request.get("status")) == "completed":
                user_id = request.get("auth_user_id")

                if user_id:
                    status = "success"
                    message = (
                        "Yêu cầu đã hoàn tất trước đó. "
                        "Không gửi lại email mời."
                    )
                else:
                    status = "skipped"
                    message = (
                        "Yêu cầu đã completed nhưng thiếu auth_user_id. "
                        "Cần kiểm tra thủ công."
                    )
            else:
                status, user_id, message = (
                    self._process_teacher_invitation_request(
                        actor_id=actor_id,
                        request=request,
                        teacher=teacher,
                    )
                )

            results.append({
                "row_number": teacher["row_number"],
                "full_name": teacher["full_name"],
                "email": teacher["email"],
                "status": status,
                "user_id": user_id,
                "message": message,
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

        # Chỉ kiểm tra môn học đang hoạt động. Email đã tồn tại được xử lý
        # trong bước đối soát Auth theo invitation_request_id đã lưu.
        try:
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