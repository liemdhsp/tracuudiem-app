
"""Public student grade lookup service for THPT Tan Chau.

This service is independent of Supabase Auth and AdminService.
All database access is performed server-side through restricted RPCs.
The service-role key must never be exposed to the browser.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping
from uuid import UUID

import httpx


RPC_YEARS_NAME = "rpc_public_lookup_student_academic_years"
RPC_RESULTS_NAME = "rpc_public_lookup_student_results"

VALID_STATUSES = {
    "success",
    "invalid_credentials",
    "rate_limited",
}


class PublicLookupServiceError(RuntimeError):
    """Safe, user-displayable public lookup error."""


class PublicLookupService:
    """Calls public student lookup RPCs using server-side credentials."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        timeout_seconds: float = 20.0,
    ) -> None:
        if not isinstance(supabase_url, str) or not supabase_url.strip():
            raise PublicLookupServiceError(
                "Thiếu cấu hình SUPABASE_URL."
            )

        if (
            not isinstance(service_role_key, str)
            or not service_role_key.strip()
        ):
            raise PublicLookupServiceError(
                "Thiếu cấu hình SUPABASE_SERVICE_ROLE_KEY."
            )

        if timeout_seconds <= 0:
            raise PublicLookupServiceError(
                "Thời gian chờ kết nối không hợp lệ."
            )

        self.url = supabase_url.strip().rstrip("/")
        self.service_role_key = service_role_key.strip()
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_streamlit_secrets(
        cls,
        secrets: Mapping[str, Any],
    ) -> "PublicLookupService":
        """Initialize from Streamlit secrets."""

        supabase_url = secrets.get("SUPABASE_URL")
        service_role_key = secrets.get("SUPABASE_SERVICE_ROLE_KEY")

        return cls(
            supabase_url=(
                supabase_url if isinstance(supabase_url, str) else ""
            ),
            service_role_key=(
                service_role_key
                if isinstance(service_role_key, str)
                else ""
            ),
        )

    @staticmethod
    def _normalize_student_code(student_code: str) -> str:
        if not isinstance(student_code, str):
            raise PublicLookupServiceError(
                "Vui lòng nhập mã học sinh hợp lệ."
            )

        normalized = student_code.strip().upper()

        if not normalized or len(normalized) > 64:
            raise PublicLookupServiceError(
                "Vui lòng nhập mã học sinh hợp lệ."
            )

        return normalized

    @staticmethod
    def _normalize_date_of_birth(value: date | str) -> str:
        if isinstance(value, datetime):
            raise PublicLookupServiceError(
                "Ngày sinh không hợp lệ."
            )

        if isinstance(value, date):
            normalized = value

        elif isinstance(value, str):
            try:
                normalized = date.fromisoformat(value.strip())
            except ValueError as exc:
                raise PublicLookupServiceError(
                    "Ngày sinh không hợp lệ."
                ) from exc

        else:
            raise PublicLookupServiceError(
                "Ngày sinh không hợp lệ."
            )

        if normalized > date.today():
            raise PublicLookupServiceError(
                "Ngày sinh không hợp lệ."
            )

        return normalized.isoformat()

    def _call_rpc(
        self,
        rpc_name: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Call a restricted Supabase RPC and validate its response."""

        endpoint = f"{self.url}/rest/v1/rpc/{rpc_name}"

        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        try:
            response = httpx.post(
                endpoint,
                headers=headers,
                json=payload,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            result = response.json()

        except httpx.TimeoutException as exc:
            raise PublicLookupServiceError(
                "Hệ thống tra cứu phản hồi quá thời gian. "
                "Vui lòng thử lại sau."
            ) from exc

        except httpx.HTTPStatusError as exc:
            # Do not expose response bodies, credentials,
            # database details, or internal SQL errors.
            raise PublicLookupServiceError(
                "Hệ thống hiện chưa thể thực hiện tra cứu. "
                "Vui lòng thử lại sau."
            ) from exc

        except httpx.RequestError as exc:
            raise PublicLookupServiceError(
                "Không thể kết nối đến hệ thống tra cứu. "
                "Vui lòng thử lại sau."
            ) from exc

        except ValueError as exc:
            raise PublicLookupServiceError(
                "Hệ thống trả về dữ liệu không hợp lệ."
            ) from exc

        if not isinstance(result, dict):
            raise PublicLookupServiceError(
                "Hệ thống trả về dữ liệu không hợp lệ."
            )

        status = result.get("status")

        if status not in VALID_STATUSES:
            raise PublicLookupServiceError(
                "Không thể xác định trạng thái tra cứu."
            )

        return result

    def lookup_student_academic_years(
        self,
        student_code: str,
        date_of_birth: date | str,
    ) -> dict[str, Any]:
        """Authenticate a student and return their enrolled academic years."""

        normalized_code = self._normalize_student_code(student_code)
        normalized_dob = self._normalize_date_of_birth(date_of_birth)

        result = self._call_rpc(
            RPC_YEARS_NAME,
            {
                "p_student_code": normalized_code,
                "p_date_of_birth": normalized_dob,
            },
        )

        if result.get("status") == "success":
            student = result.get("student")
            academic_years = result.get("academic_years")

            if not isinstance(student, dict):
                raise PublicLookupServiceError(
                    "Dữ liệu học sinh trả về không hợp lệ."
                )

            if not isinstance(academic_years, list):
                raise PublicLookupServiceError(
                    "Danh sách năm học trả về không hợp lệ."
                )

            for item in academic_years:
                if (
                    not isinstance(item, dict)
                    or not item.get("id")
                    or not item.get("display_name")
                ):
                    raise PublicLookupServiceError(
                        "Thông tin năm học trả về chưa đầy đủ."
                    )

        return result

    def lookup_student(
        self,
        student_code: str,
        date_of_birth: date | str,
        academic_year_id: str,
    ) -> dict[str, Any]:
        """Look up a student's results for the selected academic year."""

        normalized_code = self._normalize_student_code(student_code)
        normalized_dob = self._normalize_date_of_birth(date_of_birth)

        if not isinstance(academic_year_id, str):
            raise PublicLookupServiceError(
                "Năm học được chọn không hợp lệ."
            )

        try:
            normalized_year_id = str(UUID(academic_year_id.strip()))
        except (ValueError, AttributeError) as exc:
            raise PublicLookupServiceError(
                "Năm học được chọn không hợp lệ."
            ) from exc

        result = self._call_rpc(
            RPC_RESULTS_NAME,
            {
                "p_student_code": normalized_code,
                "p_date_of_birth": normalized_dob,
                "p_academic_year_id": normalized_year_id,
            },
        )

        if result.get("status") == "success":
            required_keys = {
                "student",
                "academic_year",
                "semesters",
                "subjects",
                "summaries",
                "subject_comments",
            }

            if not required_keys.issubset(result):
                raise PublicLookupServiceError(
                    "Dữ liệu kết quả tra cứu chưa đầy đủ."
                )

            if not isinstance(result.get("student"), dict):
                raise PublicLookupServiceError(
                    "Thông tin học sinh trả về không hợp lệ."
                )

            if not isinstance(result.get("academic_year"), dict):
                raise PublicLookupServiceError(
                    "Thông tin năm học trả về không hợp lệ."
                )

            for key in (
                "semesters",
                "subjects",
                "summaries",
                "subject_comments",
            ):
                if not isinstance(result.get(key), list):
                    raise PublicLookupServiceError(
                        "Dữ liệu kết quả tra cứu không hợp lệ."
                    )

        return result
