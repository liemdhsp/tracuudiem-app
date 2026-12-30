"""Backend-only Excel import service for the THPT Tan Chau grades application.

This module deliberately contains no Streamlit page/session assumptions. The
existing app must pass the verified user's Supabase access token to the service.
All writes are performed through the database RPCs; service-role credentials
must remain server-side in Streamlit secrets.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import math
import re
import unicodedata
from typing import Any, BinaryIO, Mapping, Sequence

import httpx
from openpyxl import load_workbook
from postgrest import SyncPostgrestClient


MAX_ROWS_PER_BATCH = 500
ALLOWED_RESULT_VALUES = {"Tốt", "Khá", "Đạt", "Chưa đạt"}
SUMMARY_FIELDS = (
    "overall_average",
    "absences_excused",
    "absences_unexcused",
    "learning_result",
    "conduct_result",
    "note",
)


class ImportServiceError(RuntimeError):
    """A safe, user-displayable import workflow error."""


@dataclass(frozen=True)
class Actor:
    user_id: str
    role: str


@dataclass(frozen=True)
class ImportContext:
    import_type: str  # grades | summaries | subject_comments
    academic_year_id: str
    semester_id: str | None = None  # None means annual import
    class_id: str | None = None    # None means multi-class; Admin only in RPC
    subject_id: str | None = None  # required for grades; must be None for summaries

    def validate(self) -> None:
        if self.import_type not in {"grades", "summaries", "subject_comments"}:
            raise ImportServiceError("Loại nhập chỉ được là grades, summaries hoặc subject_comments.")
        if not self.academic_year_id:
            raise ImportServiceError("Chưa chọn năm học.")
        if self.import_type == "grades" and not self.subject_id:
            raise ImportServiceError("Nhập điểm môn học phải chọn môn học.")
        if self.import_type == "summaries" and self.subject_id is not None:
            raise ImportServiceError("Nhập tổng kết không được truyền subject_id.")
        if self.import_type == "subject_comments":
            if not self.class_id:
                raise ImportServiceError("Nhập nhận xét môn học phải chọn lớp.")
            if not self.subject_id:
                raise ImportServiceError("Nhập nhận xét môn học phải chọn môn học.")
            if not self.semester_id:
                raise ImportServiceError("Nhập nhận xét môn học phải chọn học kỳ.")


@dataclass
class ParsedRow:
    row_number: int
    raw_data: dict[str, Any]
    normalized_data: dict[str, Any]
    prevalidation_errors: list[str]

    def to_stage_payload(self) -> dict[str, Any]:
        return {
            "row_number": self.row_number,
            "raw_data": self.raw_data,
            "normalized_data": self.normalized_data,
            "prevalidation_errors": self.prevalidation_errors,
        }


@dataclass
class ParsedWorkbook:
    filename: str
    file_sha256: str
    sheet_name: str
    header_row: int
    rows: list[ParsedRow]
    warnings: list[str]


@dataclass
class ImportRun:
    actor: Actor
    batch_id: str
    batch_code: str | None
    batch_status: str
    total_rows: int
    valid_rows: int
    error_rows: int
    skipped_rows: int
    validation_response: dict[str, Any]


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _json_value(value: Any) -> Any:
    """Convert an openpyxl cell value to JSON-compatible data."""
    if value is None:
        return None
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _normalise_header(value: Any) -> str:
    text = str(value or "").strip().casefold()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("đ", "d")
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


HEADER_ALIASES: dict[str, set[str]] = {
    "student_code": {
        "student_code", "ma_hoc_sinh", "ma_hs", "ma_hoc_sinh_student_code",
    },
    "full_name": {
        "full_name", "ho_va_ten", "ho_ten", "ten_hoc_sinh",
    },
    "overall_average": {
        "overall_average", "diem_trung_binh", "diem_trung_binh_chung", "dtb",
    },
    "absences_excused": {
        "absences_excused", "so_buoi_nghi_co_phep", "nghi_co_phep", "vang_co_phep",
    },
    "absences_unexcused": {
        "absences_unexcused", "so_buoi_nghi_khong_phep", "nghi_khong_phep", "vang_khong_phep",
    },
    "learning_result": {
        "learning_result", "ket_qua_hoc_tap", "hoc_luc",
    },
    "conduct_result": {
        "conduct_result", "ket_qua_ren_luyen", "hanh_kiem",
    },
    "note": {"note", "ghi_chu"},
    "TX1": {"tx1"},
    "TX2": {"tx2"},
    "GK": {"gk"},
    "CK": {"ck"},
}

SUBJECT_COMMENT_CODES = ("TX1", "TX2", "GK", "CK")
SUBJECT_COMMENT_IGNORED_HEADERS = {
    "tx3", "tx4", "tx5", "dtbmhk1", "diem_trung_binh_mon_hoc_ky_1",
}


def _resolve_header(value: Any) -> str | None:
    key = _normalise_header(value)
    for canonical, aliases in HEADER_ALIASES.items():
        if key in aliases:
            return canonical
    return None


def _student_code(cell_value: Any, number_format: str | None) -> str | None:
    """Keep student codes as text and respect simple Excel zero-padding masks."""
    if _is_blank(cell_value):
        return None
    if isinstance(cell_value, str):
        return cell_value.strip()
    if isinstance(cell_value, bool):
        return str(cell_value)
    if isinstance(cell_value, (int, float)):
        if isinstance(cell_value, float) and not cell_value.is_integer():
            return format(cell_value, ".15g")
        number = int(cell_value)
        fmt = (number_format or "").split(";")[0].strip()
        if fmt and re.fullmatch(r"0+", fmt):
            return str(number).zfill(len(fmt))
        return str(number)
    return str(cell_value).strip()


def _numeric_or_original(value: Any) -> Any:
    """Convert numeric Excel text to JSON number; leave malformed text for DB validation."""
    if _is_blank(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return _json_value(value)
    if isinstance(value, Decimal):
        return _json_value(value)
    if isinstance(value, str):
        raw = value.strip()
        # Accept a decimal comma when there is no decimal point and only one comma.
        comma_is_decimal = (raw.count(",") == 1 and "." not in raw and len(raw.rsplit(",", 1)[1]) in {1, 2})
        candidate = raw.replace(",", ".") if comma_is_decimal else raw
        try:
            number = Decimal(candidate)
            if not number.is_finite():
                return value
            return int(number) if number == number.to_integral_value() else float(number)
        except InvalidOperation:
            return value
    return value


def parse_excel(
    uploaded_file: Any,
    *,
    import_type: str,
    sheet_name: str | None = None,
    header_row: int = 1,
) -> ParsedWorkbook:
    """Read one worksheet and normalize it to the agreed staging JSON contract."""
    if import_type not in {"grades", "summaries", "subject_comments"}:
        raise ImportServiceError("Loại nhập không hợp lệ.")
    if not isinstance(header_row, int) or header_row < 1:
        raise ImportServiceError("Dòng tiêu đề Excel phải từ 1 trở lên.")

    filename = str(getattr(uploaded_file, "name", "import.xlsx"))
    file_bytes = uploaded_file.getvalue() if hasattr(uploaded_file, "getvalue") else uploaded_file.read()
    if not file_bytes:
        raise ImportServiceError("Tệp Excel không có dữ liệu.")
    digest = sha256(file_bytes).hexdigest()

    try:
        workbook = load_workbook(
            filename=__import__("io").BytesIO(file_bytes),
            read_only=True,
            data_only=True,
        )
    except Exception as exc:
        raise ImportServiceError(f"Không đọc được tệp Excel: {exc}") from exc

    if sheet_name is None:
        worksheet = workbook.active
    elif sheet_name in workbook.sheetnames:
        worksheet = workbook[sheet_name]
    else:
        workbook.close()
        raise ImportServiceError(f"Không tìm thấy worksheet '{sheet_name}'.")

    if header_row > worksheet.max_row:
        workbook.close()
        raise ImportServiceError("Dòng tiêu đề vượt quá số dòng của worksheet.")

    header_cells = next(
        worksheet.iter_rows(min_row=header_row, max_row=header_row),
        (),
    )
    headers = [str(cell.value).strip() if cell.value is not None else "" for cell in header_cells]
    while headers and headers[-1] == "":
        headers.pop()
    if not headers:
        workbook.close()
        raise ImportServiceError("Không tìm thấy tiêu đề cột trong worksheet.")

    duplicate_headers = [h for i, h in enumerate(headers) if h and h in headers[:i]]
    if duplicate_headers:
        workbook.close()
        raise ImportServiceError(
            "Tiêu đề cột bị trùng sau khi loại khoảng trắng: " + ", ".join(sorted(set(duplicate_headers))[:10])
        )

    if import_type == "grades":
        resolved = [_resolve_header(h) for h in headers]
        student_positions = [i for i, h in enumerate(resolved) if h == "student_code"]
        name_positions = [i for i, h in enumerate(resolved) if h == "full_name"]
        if len(student_positions) > 1 or len(name_positions) > 1:
            workbook.close()
            raise ImportServiceError("Có nhiều cột cùng ánh xạ đến mã học sinh hoặc họ và tên.")
        student_idx = student_positions[0] if student_positions else None
        name_idx = name_positions[0] if name_positions else None
        if student_idx is None:
            workbook.close()
            raise ImportServiceError("Thiếu cột Mã học sinh (student_code).")
        score_columns = [i for i, h in enumerate(headers) if i not in {student_idx, name_idx}]
        if not score_columns:
            workbook.close()
            raise ImportServiceError("Không có cột điểm nào. Tên cột điểm phải là component_code đã khai báo trong cấu hình môn học.")
    elif import_type == "summaries":
        resolved = [_resolve_header(h) for h in headers]
        student_idx = next((i for i, h in enumerate(resolved) if h == "student_code"), None)
        if student_idx is None:
            workbook.close()
            raise ImportServiceError("Thiếu cột Mã học sinh (student_code).")
        known = [h for h in resolved if h is not None]
        duplicated_targets = [h for i, h in enumerate(known) if h in known[:i]]
        if duplicated_targets:
            workbook.close()
            raise ImportServiceError(
                "Nhiều cột cùng ánh xạ đến một trường: " + ", ".join(sorted(set(duplicated_targets)))
            )
    else:
        resolved = [_resolve_header(h) for h in headers]
        student_positions = [i for i, h in enumerate(resolved) if h == "student_code"]
        name_positions = [i for i, h in enumerate(resolved) if h == "full_name"]
        if len(student_positions) > 1 or len(name_positions) > 1:
            workbook.close()
            raise ImportServiceError("Có nhiều cột cùng ánh xạ đến mã học sinh hoặc họ và tên.")
        student_idx = student_positions[0] if student_positions else None
        name_idx = name_positions[0] if name_positions else None
        if student_idx is None:
            workbook.close()
            raise ImportServiceError("Thiếu cột Mã học sinh (student_code).")
        comment_positions = {code: [i for i, h in enumerate(resolved) if h == code] for code in SUBJECT_COMMENT_CODES}
        duplicated_codes = [code for code, positions in comment_positions.items() if len(positions) > 1]
        if duplicated_codes:
            workbook.close()
            raise ImportServiceError("Có nhiều cột cùng ánh xạ đến mã đánh giá: " + ", ".join(duplicated_codes))
        if not any(comment_positions.values()):
            workbook.close()
            raise ImportServiceError("Thiếu ít nhất một cột nhận xét trong TX1, TX2, GK, CK.")

    parsed_rows: list[ParsedRow] = []
    warnings: list[str] = []
    for cells in worksheet.iter_rows(min_row=header_row + 1):
        values = [cell.value for cell in cells[:len(headers)]]
        if all(_is_blank(v) for v in values):
            continue

        raw: dict[str, Any] = {}
        for idx, header in enumerate(headers):
            key = header if header else f"__blank_header_{idx + 1}"
            cell = cells[idx] if idx < len(cells) else None
            raw[key] = _json_value(values[idx] if idx < len(values) else None)

        errors: list[str] = []
        if import_type == "grades":
            code_cell = cells[student_idx]
            code = _student_code(values[student_idx], code_cell.number_format)
            name = None
            if name_idx is not None:
                name_value = values[name_idx]
                name = name_value.strip() if isinstance(name_value, str) else _json_value(name_value)
            scores: dict[str, Any] = {}
            for idx in score_columns:
                component_code = headers[idx].strip()
                value = values[idx] if idx < len(values) else None
                if _is_blank(value):
                    continue  # blank grade cells are not submitted and never clear an existing grade
                if not component_code:
                    errors.append(f"Cột điểm tại vị trí {idx + 1} không có component_code.")
                    continue
                scores[component_code] = _numeric_or_original(value)
            normalized = {
                "student_code": code,
                "full_name": name,
                "scores": scores,
            }
            if isinstance(values[student_idx], (int, float)) and not re.fullmatch(
                r"0+", (code_cell.number_format or "").split(";")[0].strip()
            ):
                warnings.append(
                    "Có mã học sinh được lưu dạng số trong Excel; nếu mã có số 0 ở đầu, hãy lưu cột mã học sinh dưới dạng Text hoặc dùng định dạng số 0 (ví dụ 00000)."
                )
        elif import_type == "summaries":
            normalized = {"student_code": _student_code(values[student_idx], cells[student_idx].number_format)}
            for idx, header in enumerate(headers):
                if idx == student_idx:
                    continue
                field = resolved[idx]
                value = values[idx] if idx < len(values) else None
                if field is None:
                    if not _is_blank(value):
                        errors.append(f"Cột '{header}' không thuộc mẫu nhập tổng kết được hỗ trợ.")
                    continue
                if field == "full_name":
                    normalized[field] = value.strip() if isinstance(value, str) else _json_value(value)
                elif field in {"overall_average", "absences_excused", "absences_unexcused"}:
                    normalized[field] = _numeric_or_original(value)
                else:
                    normalized[field] = _json_value(value)
            # Preserve all recognized fields, including blank cells as null. The RPC treats
            # null/empty/whitespace as skip/no-update; it does not clear existing values.
            for field in SUMMARY_FIELDS:
                normalized.setdefault(field, None)
        else:
            code_cell = cells[student_idx]
            name = None
            if name_idx is not None:
                name_value = values[name_idx]
                name = name_value.strip() if isinstance(name_value, str) else _json_value(name_value)
            results: dict[str, Any] = {code: None for code in SUBJECT_COMMENT_CODES}
            for idx, header in enumerate(headers):
                if idx in {student_idx, name_idx}:
                    continue
                field = resolved[idx]
                value = values[idx] if idx < len(values) else None
                normalized_header = _normalise_header(header)
                if field in SUBJECT_COMMENT_CODES:
                    if _is_blank(value):
                        results[field] = None
                        continue
                    if isinstance(value, str):
                        raw_result = value.strip()
                        folded = raw_result.casefold()
                        if folded == "đ":
                            results[field] = "Đạt"
                        elif folded == "cđ":
                            results[field] = "Chưa đạt"
                        elif folded == "đạt":
                            results[field] = "Đạt"
                        elif folded == "chưa đạt":
                            results[field] = "Chưa đạt"
                        else:
                            # Preserve invalid text so the database validation can report it.
                            results[field] = raw_result
                    else:
                        # Preserve non-text values for explicit validation by the RPC.
                        results[field] = _json_value(value)
                elif normalized_header in SUBJECT_COMMENT_IGNORED_HEADERS:
                    # TX3, TX4, TX5 and ĐTBmhk1 are deliberately ignored.
                    continue
                elif not _is_blank(value):
                    errors.append(f"Cột '{header}' không thuộc mẫu nhập nhận xét môn học được hỗ trợ.")
            normalized = {
                "student_code": _student_code(values[student_idx], code_cell.number_format),
                "full_name": name,
                "results": results,
            }
            if isinstance(values[student_idx], (int, float)) and not re.fullmatch(
                r"0+", (code_cell.number_format or "").split(";")[0].strip()
            ):
                warnings.append(
                    "Có mã học sinh được lưu dạng số trong Excel; nếu mã có số 0 ở đầu, hãy lưu cột mã học sinh dưới dạng Text hoặc dùng định dạng số 0 (ví dụ 00000)."
                )

        parsed_rows.append(
            ParsedRow(
                row_number=cells[0].row,
                raw_data=raw,
                normalized_data=normalized,
                prevalidation_errors=errors,
            )
        )

    workbook.close()
    if not parsed_rows:
        raise ImportServiceError("Không có dòng dữ liệu học sinh trong worksheet.")
    if len(parsed_rows) > MAX_ROWS_PER_BATCH:
        raise ImportServiceError(
            f"Tệp có {len(parsed_rows)} dòng dữ liệu; mỗi lô hiện hỗ trợ tối đa {MAX_ROWS_PER_BATCH} dòng theo RPC rpc_stage_import_rows. Hãy chia tệp thành nhiều lô."
        )
    # Avoid repeating the same warning for every row.
    warnings = list(dict.fromkeys(warnings))
    return ParsedWorkbook(
        filename=filename,
        file_sha256=digest,
        sheet_name=worksheet.title,
        header_row=header_row,
        rows=parsed_rows,
        warnings=warnings,
    )


class GradeImportService:
    """Coordinates Supabase Auth verification and the atomic import RPC workflow."""

    def __init__(
        self,
        *,
        supabase_url: str,
        anon_key: str,
        service_role_key: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not supabase_url or not anon_key or not service_role_key:
            raise ImportServiceError("Thiếu SUPABASE_URL, SUPABASE_ANON_KEY hoặc SUPABASE_SERVICE_ROLE_KEY trong Streamlit secrets.")
        self.url = supabase_url.rstrip("/")
        self.anon_key = anon_key
        self.service_role_key = service_role_key
        self.timeout_seconds = timeout_seconds
        self.db = SyncPostgrestClient(
            f"{self.url}/rest/v1",
            headers={
                "apikey": self.service_role_key,
                "Authorization": f"Bearer {self.service_role_key}",
            },
            timeout=self.timeout_seconds,
        )
        
    @classmethod
    def from_streamlit_secrets(cls, secrets: Mapping[str, Any]) -> "GradeImportService":
        return cls(
            supabase_url=str(secrets.get("SUPABASE_URL", "")),
            anon_key=str(secrets.get("SUPABASE_ANON_KEY", "")),
            service_role_key=str(secrets.get("SUPABASE_SERVICE_ROLE_KEY", "")),
        )

    def verify_actor(self, access_token: str) -> Actor:
        if not access_token or not isinstance(access_token, str):
            raise ImportServiceError("Phiên đăng nhập không có access token hợp lệ. Vui lòng đăng nhập lại.")
        try:
            response = httpx.get(
                f"{self.url}/auth/v1/user",
                headers={
                    "apikey": self.anon_key,
                    "Authorization": f"Bearer {access_token}",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            auth_user = response.json()
            user_id = str(auth_user.get("id", "")).strip()
            if not user_id:
                raise ImportServiceError("Supabase Auth không trả về ID người dùng hợp lệ.")
        except ImportServiceError:
            raise
        except Exception as exc:
            raise ImportServiceError("Không xác thực được phiên đăng nhập với Supabase Auth. Vui lòng đăng nhập lại.") from exc

        try:
            profile_response = (
                self.db.table("user_profiles")
                .select("id, role, is_active, is_teacher")
                .eq("id", user_id)
                .limit(1)
                .execute()
            )
            profiles = profile_response.data or []

        except Exception as exc:
            raise ImportServiceError(
                "Không thể kiểm tra hồ sơ và quyền tài khoản trong user_profiles."
            ) from exc

        if not profiles:
            raise ImportServiceError(
                "Tài khoản chưa có hồ sơ trong user_profiles."
            )

        profile = profiles[0]

        if profile.get("is_active") is not True:
            raise ImportServiceError("Tài khoản đã bị vô hiệu hóa.")

        role = str(profile.get("role") or "")

        is_admin = role == "admin"
        is_teacher = (
            role == "teacher"
            or profile.get("is_teacher") is True
        )

        if not is_admin and not is_teacher:
            raise ImportServiceError(
                "Tài khoản không có quyền sử dụng chức năng nhập dữ liệu."
            )

        actor_role = "admin" if is_admin else "teacher"

        return Actor(
            user_id=user_id,
            role=actor_role,
        )

    @staticmethod
    def _rpc_data(response: Any, rpc_name: str, *, allow_success_false: bool = False) -> Any:
        data = getattr(response, "data", None)
        if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
            data = data[0]
        if isinstance(data, dict) and data.get("success") is False and not allow_success_false:
            raise ImportServiceError(str(data.get("message") or data.get("error") or f"RPC {rpc_name} trả về success=false."))
        if data is None:
            raise ImportServiceError(f"RPC {rpc_name} không trả về dữ liệu.")
        return data

    def _rpc(self, name: str, params: dict[str, Any], *, allow_success_false: bool = False) -> Any:
        try:
            return self._rpc_data(
                self.db.rpc(name, params).execute(),
                name,
                allow_success_false=allow_success_false,
            )
        except ImportServiceError:
            raise
        except Exception as exc:
            # Do not include request headers, secrets, or raw tokens in displayed errors.
            raise ImportServiceError(f"Gọi {name} thất bại. Kiểm tra lỗi RPC trong log máy chủ.") from exc

    def create_stage_validate(
        self,
        *,
        access_token: str,
        context: ImportContext,
        workbook: ParsedWorkbook,
        metadata: Mapping[str, Any] | None = None,
    ) -> ImportRun:
        context.validate()
        actor = self.verify_actor(access_token)
        batch_payload = {
            "p_actor_id": actor.user_id,
            "p_import_type": context.import_type,
            "p_academic_year_id": context.academic_year_id,
            "p_semester_id": context.semester_id,
            "p_class_id": context.class_id,
            "p_subject_id": context.subject_id,
            "p_source_filename": workbook.filename[:255],
            "p_file_sha256": workbook.file_sha256,
            "p_metadata": {
                "client": "streamlit",
                "worksheet": workbook.sheet_name,
                "header_row": workbook.header_row,
                "parsed_rows": len(workbook.rows),
                **dict(metadata or {}),
            },
        }
        created = self._rpc("rpc_create_import_batch", batch_payload)
        batch_id = created.get("batch_id") or created.get("id") if isinstance(created, dict) else None
        if not batch_id:
            raise ImportServiceError("RPC rpc_create_import_batch không trả về batch_id.")
        batch_code = created.get("batch_code") if isinstance(created, dict) else None

        # One atomic staging call, respecting the database's 1..500 rows per request.
        self._rpc(
            "rpc_stage_import_rows",
            {
                "p_actor_id": actor.user_id,
                "p_batch_id": str(batch_id),
                "p_rows": [row.to_stage_payload() for row in workbook.rows],
            },
        )
        validate_rpc = (
            "rpc_validate_subject_comment_batch"
            if context.import_type == "subject_comments"
            else "rpc_validate_import_batch"
        )
        validated = self._rpc(
            validate_rpc,
            {"p_actor_id": actor.user_id, "p_batch_id": str(batch_id)},
            allow_success_false=(context.import_type == "subject_comments"),
        )
        if not isinstance(validated, dict):
            raise ImportServiceError("RPC rpc_validate_import_batch trả về cấu trúc không hợp lệ.")
        return ImportRun(
            actor=actor,
            batch_id=str(batch_id),
            batch_code=str(batch_code) if batch_code else None,
            batch_status=str(validated.get("batch_status") or validated.get("status") or "unknown"),
            total_rows=int(validated.get("total_rows", len(workbook.rows)) or 0),
            valid_rows=int(validated.get("valid_rows", 0) or 0),
            error_rows=int(validated.get("error_rows", 0) or 0),
            skipped_rows=int(validated.get("skipped_rows", 0) or 0),
            validation_response=validated,
        )

    def get_batch_rows(self, *, access_token: str, batch_id: str) -> list[dict[str, Any]]:
        actor = self.verify_actor(access_token)
        allowed = self._rpc(
            "actor_can_access_import_batch",
            {"p_actor_id": actor.user_id, "p_batch_id": batch_id},
        )
        if allowed is not True:
            raise ImportServiceError("Tài khoản không được phép xem lô nhập này.")
        try:
            response = (
                self.db.table("import_batch_rows")
                .select("row_number, student_code, validation_status, validation_errors")
                .eq("batch_id", batch_id)
                .order("row_number")
                .execute()
            )
            return response.data or []
        except Exception as exc:
            raise ImportServiceError("Không thể tải danh sách lỗi của lô nhập.") from exc

    def commit(
        self,
        *,
        access_token: str,
        batch_id: str,
        change_reason: str | None = None,
        import_type: str,
    ) -> dict[str, Any]:
        actor = self.verify_actor(access_token)
        if import_type not in {"grades", "summaries", "subject_comments"}:
            raise ImportServiceError("Loại nhập không hợp lệ khi commit.")
        commit_rpc = "rpc_commit_subject_comment_batch" if import_type == "subject_comments" else "rpc_commit_import_batch"
        result = self._rpc(
            commit_rpc,
            {
                "p_actor_id": actor.user_id,
                "p_batch_id": batch_id,
                "p_change_reason": change_reason,
            },
        )
        if not isinstance(result, dict):
            raise ImportServiceError("RPC commit trả về cấu trúc không hợp lệ.")
        return result

    def rollback(
        self,
        *,
        access_token: str,
        batch_id: str,
        rollback_reason: str,
        import_type: str,
    ) -> dict[str, Any]:
        if not rollback_reason or not rollback_reason.strip():
            raise ImportServiceError("Phải nhập lý do hoàn tác.")
        actor = self.verify_actor(access_token)
        if import_type not in {"grades", "summaries", "subject_comments"}:
            raise ImportServiceError("Loại nhập không hợp lệ khi rollback.")
        rollback_rpc = "rpc_rollback_subject_comment_batch" if import_type == "subject_comments" else "rpc_rollback_import_batch"
        result = self._rpc(
            rollback_rpc,
            {
                "p_actor_id": actor.user_id,
                "p_batch_id": batch_id,
                "p_rollback_reason": rollback_reason.strip(),
            },
        )
        if not isinstance(result, dict):
            raise ImportServiceError("RPC rollback trả về cấu trúc không hợp lệ.")
        return result


def get_access_token_from_streamlit_session(session_state: Mapping[str, Any]) -> str:
    """Adapter helper. Change the key to the exact key used by the existing login module."""
    for key in ("supabase_access_token", "access_token", "session_access_token"):
        value = session_state.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise ImportServiceError(
        "Không tìm thấy access token trong st.session_state. Hãy nối hàm này với đúng khóa phiên đăng nhập của ứng dụng hiện tại."
    )
