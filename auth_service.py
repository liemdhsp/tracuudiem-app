
"""Supabase Auth service for the THPT Tan Chau grades application.

This module handles email/password sign-in, token refresh and sign-out.
It does not use the service-role key.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import httpx


class AuthServiceError(RuntimeError):
    """A safe, user-displayable authentication error."""


@dataclass(frozen=True)
class AuthSession:
    access_token: str
    refresh_token: str
    user_id: str
    email: str | None
    expires_at: int | None


class SupabaseAuthService:
    def __init__(
        self,
        *,
        supabase_url: str,
        anon_key: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        if (
            not isinstance(supabase_url, str)
            or not supabase_url.strip()
            or not isinstance(anon_key, str)
            or not anon_key.strip()
        ):
            raise AuthServiceError(
                "Thiếu hoặc sai cấu hình SUPABASE_URL "
                "hoặc SUPABASE_ANON_KEY trong Streamlit secrets."
            )
    
        self.url = supabase_url.strip().rstrip("/")
        self.anon_key = anon_key.strip()
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_streamlit_secrets(
        cls,
        secrets: Mapping[str, Any],
    ) -> "SupabaseAuthService":
        supabase_url = secrets.get("SUPABASE_URL")
        anon_key = secrets.get("SUPABASE_ANON_KEY")
    
        if (
            not isinstance(supabase_url, str)
            or not supabase_url.strip()
            or not isinstance(anon_key, str)
            or not anon_key.strip()
        ):
            raise AuthServiceError(
                "Thiếu hoặc sai cấu hình SUPABASE_URL "
                "hoặc SUPABASE_ANON_KEY trong Streamlit secrets."
            )
    
        return cls(
            supabase_url=supabase_url.strip(),
            anon_key=anon_key.strip(),
        )

    def _headers(self, access_token: str | None = None) -> dict[str, str]:
        headers = {
            "apikey": self.anon_key,
            "Content-Type": "application/json",
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        return headers

    @staticmethod
    def _parse_session(data: Mapping[str, Any]) -> AuthSession:
        user = data.get("user") or {}
        access_token = data.get("access_token")
        refresh_token = data.get("refresh_token")
        user_id = user.get("id")

        if not all(
            isinstance(value, str) and value.strip()
            for value in (access_token, refresh_token, user_id)
        ):
            raise AuthServiceError(
                "Supabase Auth không trả về phiên đăng nhập hợp lệ."
            )

        expires_at = data.get("expires_at")
        return AuthSession(
            access_token=access_token,
            refresh_token=refresh_token,
            user_id=user_id,
            email=user.get("email"),
            expires_at=(
                expires_at
                if isinstance(expires_at, int) and not isinstance(expires_at, bool)
                else None
            ),
        )

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            return "Không thể xác thực với Supabase Auth."

        code = str(data.get("error_code") or data.get("code") or "")
        message = str(data.get("msg") or data.get("message") or "").lower()

        if code in {"invalid_credentials", "invalid_grant"}:
            return "Email hoặc mật khẩu không chính xác."
        if code == "email_not_confirmed":
            return "Email tài khoản chưa được xác nhận."
        if "rate limit" in message or "too many requests" in message:
            return "Bạn đã thử đăng nhập quá nhiều lần. Vui lòng thử lại sau."

        return "Đăng nhập không thành công. Vui lòng kiểm tra thông tin và thử lại."

    def sign_in(self, email: str, password: str) -> AuthSession:
        email = email.strip() if isinstance(email, str) else ""

        if not email or not password:
            raise AuthServiceError("Vui lòng nhập email và mật khẩu.")

        try:
            response = httpx.post(
                f"{self.url}/auth/v1/token",
                params={"grant_type": "password"},
                headers=self._headers(),
                json={"email": email, "password": password},
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AuthServiceError(self._error_message(response))

            return self._parse_session(response.json())

        except AuthServiceError:
            raise
        except httpx.TimeoutException as exc:
            raise AuthServiceError(
                "Kết nối Supabase quá thời gian chờ. Vui lòng thử lại."
            ) from exc
        except Exception as exc:
            raise AuthServiceError(
                "Không thể kết nối Supabase Auth. Vui lòng thử lại."
            ) from exc

    def refresh_session(self, refresh_token: str) -> AuthSession:
        if not isinstance(refresh_token, str) or not refresh_token.strip():
            raise AuthServiceError(
                "Không tìm thấy refresh token. Vui lòng đăng nhập lại."
            )

        try:
            response = httpx.post(
                f"{self.url}/auth/v1/token",
                params={"grant_type": "refresh_token"},
                headers=self._headers(),
                json={"refresh_token": refresh_token.strip()},
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AuthServiceError(
                    "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
                )

            return self._parse_session(response.json())

        except AuthServiceError:
            raise
        except Exception as exc:
            raise AuthServiceError(
                "Không thể làm mới phiên đăng nhập. Vui lòng đăng nhập lại."
            ) from exc

    def send_password_recovery(self, email: str) -> None:
        email = email.strip() if isinstance(email, str) else ""

        if not email:
            raise AuthServiceError("Vui lòng nhập email.")

        try:
            response = httpx.post(
                f"{self.url}/auth/v1/recover",
                params={
                    "redirect_to": (
                        "https://tracuudiem-thpttanchau.streamlit.app/"
                    )
                },
                headers=self._headers(),
                json={"email": email},
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AuthServiceError(
                    "Không thể gửi email khôi phục mật khẩu. "
                    "Vui lòng thử lại sau."
                )

        except AuthServiceError:
            raise
        except Exception as exc:
            raise AuthServiceError(
                "Không thể kết nối Supabase để gửi email khôi phục."
            ) from exc


    def verify_recovery_token(
        self,
        token_hash: str,
        token_type: str = "recovery",
    ) -> AuthSession:
        if not isinstance(token_hash, str) or not token_hash.strip():
            raise AuthServiceError("Mã xác thực không hợp lệ.")

        if token_type not in {"recovery", "invite"}:
            raise AuthServiceError("Loại liên kết xác thực không hợp lệ.")

        try:
            response = httpx.post(
                f"{self.url}/auth/v1/verify",
                headers=self._headers(),
                json={
                    "token_hash": token_hash.strip(),
                    "type": token_type,
                },
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AuthServiceError(
                    "Liên kết xác thực không hợp lệ hoặc đã hết hạn. "
                    "Vui lòng yêu cầu gửi liên kết mới."
                )

            return self._parse_session(response.json())

        except AuthServiceError:
            raise
        except Exception as exc:
            raise AuthServiceError(
                "Không thể xác minh liên kết xác thực với Supabase."
            ) from exc

    def update_password(
        self,
        access_token: str,
        new_password: str,
    ) -> None:
        if not isinstance(access_token, str) or not access_token.strip():
            raise AuthServiceError(
                "Phiên khôi phục không hợp lệ. Vui lòng thực hiện lại."
            )

        if not isinstance(new_password, str) or len(new_password) < 8:
            raise AuthServiceError(
                "Mật khẩu mới phải có ít nhất 8 ký tự."
            )

        try:
            response = httpx.put(
                f"{self.url}/auth/v1/user",
                headers=self._headers(access_token.strip()),
                json={"password": new_password},
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AuthServiceError(
                    "Không thể cập nhật mật khẩu. "
                    "Vui lòng kiểm tra lại phiên xác thực."
                )

        except AuthServiceError:
            raise
        except Exception as exc:
            raise AuthServiceError(
                "Không thể kết nối Supabase để cập nhật mật khẩu."
            ) from exc

    def sign_out(self, access_token: str) -> None:
        if not isinstance(access_token, str) or not access_token.strip():
            raise AuthServiceError(
                "Không tìm thấy access token để đăng xuất trên Supabase."
            )

        try:
            response = httpx.post(
                f"{self.url}/auth/v1/logout",
                params={"scope": "local"},
                headers=self._headers(access_token.strip()),
                timeout=self.timeout_seconds,
            )

            if response.is_error:
                raise AuthServiceError(
                    "Không thể kết thúc phiên trên Supabase Auth."
                )

        except AuthServiceError:
            raise
        except Exception as exc:
            raise AuthServiceError(
                "Không thể kết nối Supabase để đăng xuất."
            ) from exc
