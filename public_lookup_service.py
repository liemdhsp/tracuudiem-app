
"""Public student grade lookup service for THPT Tan Chau.

This service is independent of Supabase Auth and AdminService.
All database access is performed server-side through a restricted RPC.
The service-role key must never be exposed to the browser.
"""

from __future__ import annotations
from datetime import date, datetime
from typing import Any, Mapping

import httpx


RPC_NAME = "rpc_public_lookup_student_results"

VALID_STATUSES = {
    "success",
    "invalid_credentials",
    "rate_limited",
}


class PublicLookupServiceError(RuntimeError):
    """Safe, user-displayable public lookup error."""


class PublicLookupService:
    """Calls the public student lookup RPC using server-side credentials."""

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

    def lookup_student(
        self,
        student_code: str,
        date_of_birth: date | str,
    ) -> dict[str, Any]:
        """Look up a student's results for the active academic year."""

        normalized_code = self._normalize_student_code(
            student_code
        )
        normalized_dob = self._normalize_date_of_birth(
            date_of_birth
        )

        endpoint = (
            f"{self.url}/rest/v1/rpc/{RPC_NAME}"
        )

        headers = {
            "apikey": self.service_role_key,
            "Authorization": (
                f"Bearer {self.service_role_key}"
            ),
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        payload = {
            "p_student_code": normalized_code,
            "p_date_of_birth": normalized_dob,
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

        if status == "success":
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

        return result