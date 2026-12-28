import time
from datetime import date, datetime, time as dt_time
from datetime import timezone, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from student_import_ui import render_student_import_admin
from auth_service import AuthServiceError, SupabaseAuthService
from admin_service import AdminService, AdminServiceError
from audit_log_service import AuditLogService, AuditLogServiceError
from public_lookup_service import (
    PublicLookupService,
    PublicLookupServiceError,
)

# --------------------------------------------------
# 1. CẤU HÌNH GIAO DIỆN
# --------------------------------------------------

st.set_page_config(
    page_title="Tra cứu điểm THPT Tân Châu",
    page_icon="🎓",
    layout="centered",
)

st.title("🎓 HỆ THỐNG TRA CỨU ĐIỂM")
st.caption("TRƯỜNG THPT TÂN CHÂU")


# --------------------------------------------------
# 2. QUẢN LÝ PHIÊN ĐĂNG NHẬP
# --------------------------------------------------

AUTH_KEYS = (
    "auth_access_token",
    "auth_refresh_token",
    "auth_user_id",
    "auth_email",
    "auth_expires_at",
)


def clear_auth_session():
    """Xóa thông tin phiên đăng nhập trong Streamlit."""
    for key in AUTH_KEYS:
        st.session_state.pop(key, None)


def save_auth_session(session):
    """Lưu thông tin phiên đăng nhập."""
    st.session_state["auth_access_token"] = session.access_token
    st.session_state["auth_refresh_token"] = session.refresh_token
    st.session_state["auth_user_id"] = session.user_id
    st.session_state["auth_email"] = session.email
    st.session_state["auth_expires_at"] = session.expires_at


def get_auth_service():
    """Khởi tạo Supabase Auth từ Streamlit Secrets."""
    try:
        return SupabaseAuthService.from_streamlit_secrets(st.secrets)
    except AuthServiceError:
        raise
    except Exception as exc:
        raise AuthServiceError(
            "Không thể đọc cấu hình Supabase từ Streamlit Secrets."
        ) from exc

def get_admin_service(auth_service):
    """Khởi tạo dịch vụ quản trị từ Streamlit Secrets."""
    try:
        return AdminService.from_streamlit_secrets(
            st.secrets,
            auth_service,
        )
    except AdminServiceError:
        raise
    except Exception as exc:
        raise AdminServiceError(
            "Không thể khởi tạo dịch vụ quản trị."
        ) from exc

def get_audit_log_service(access_token):
    """Khởi tạo dịch vụ đọc nhật ký thay đổi."""
    try:
        return AuditLogService.from_streamlit_secrets(
            st.secrets,
            access_token,
        )
    except AuditLogServiceError:
        raise
    except Exception as exc:
        raise AuditLogServiceError(
            "Không thể khởi tạo dịch vụ nhật ký thay đổi."
        ) from exc

def get_public_lookup_service():
    """Khởi tạo dịch vụ tra cứu điểm công khai."""
    try:
        return PublicLookupService.from_streamlit_secrets(
            st.secrets
        )
    except PublicLookupServiceError:
        raise
    except Exception as exc:
        raise PublicLookupServiceError(
            "Không thể khởi tạo dịch vụ tra cứu điểm."
        ) from exc


def render_student_summary(summary, title):
    """Hiển thị kết quả tổng kết do RPC trả về."""
    st.markdown(f"### {title}")

    if not summary:
        st.info("Chưa có dữ liệu tổng kết.")
        return

    columns = st.columns(5)

    metrics = [
        ("Điểm trung bình", "overall_average"),
        ("Kết quả học tập", "learning_result"),
        ("Kết quả rèn luyện", "conduct_result"),
        ("Vắng có phép", "absences_excused"),
        ("Vắng không phép", "absences_unexcused"),
    ]

    for column, (label, key) in zip(columns, metrics):
        value = summary.get(key)
        column.metric(
            label,
            value if value is not None else "—",
        )


def render_public_lookup_result(result):
    """Hiển thị kết quả tra cứu điểm học sinh."""

    student = result.get("student") or {}
    academic_year = result.get("academic_year") or {}

    st.success("Tra cứu thông tin học sinh thành công.")

    st.markdown("### THÔNG TIN HỌC SINH")

    col1, col2 = st.columns(2)

    col1.write(
        f"**Họ và tên:** "
        f"{student.get('full_name') or '—'}"
    )

    col2.write(
        f"**Lớp:** "
        f"{student.get('class_name') or '—'}"
    )

    st.write(
        f"**Năm học:** "
        f"{academic_year.get('display_name') or '—'}"
    )

    # --------------------------------------------------
    # TỔNG KẾT CẢ NĂM
    # --------------------------------------------------

    summaries = result.get("summaries") or []

    annual_summary = next(
        (
            item for item in summaries
            if item.get("period_type") == "annual"
        ),
        None,
    )

    render_student_summary(
        annual_summary,
        "TỔNG KẾT CẢ NĂM",
    )

    st.divider()

    # --------------------------------------------------
    # CHỌN HỌC KỲ
    # --------------------------------------------------

    semesters = result.get("semesters") or []

    semester_options = [
        item for item in semesters
        if isinstance(item, dict)
        and item.get("semester_no") is not None
    ]

    semester_options.sort(
        key=lambda item: int(item["semester_no"])
    )

    selected_semester_no = None
    selected_semester_label = None

    if semester_options:
        semester_labels = {
            int(item["semester_no"]): item.get(
                "semester_name",
                f"Học kỳ {item['semester_no']}",
            )
            for item in semester_options
        }

        selected_semester_no = st.radio(
            "Chọn học kỳ",
            options=list(semester_labels.keys()),
            format_func=lambda value: semester_labels[value],
            horizontal=True,
            key="public_lookup_selected_semester",
        )

        selected_semester_label = semester_labels[
            selected_semester_no
        ]

    else:
        st.info(
            "Năm học này chưa có dữ liệu học kỳ được thiết lập."
        )

    # --------------------------------------------------
    # TỔNG KẾT HỌC KỲ
    # --------------------------------------------------

    if selected_semester_no is not None:
        semester_summary = next(
            (
                item for item in summaries
                if item.get("period_type") == "semester"
                and item.get("semester_no") is not None
                and int(item["semester_no"]) == selected_semester_no
            ),
            None,
        )

        render_student_summary(
            semester_summary,
            f"TỔNG KẾT {selected_semester_label.upper()}",
        )

        st.divider()

    # --------------------------------------------------
    # KẾT QUẢ CÁC MÔN HỌC
    # --------------------------------------------------

    st.markdown("### KẾT QUẢ HỌC TẬP CÁC MÔN")

    subjects = result.get("subjects") or []

    subject_has_data = False

    for subject in subjects:
        subject_name = (
            subject.get("subject_name") or "Chưa xác định"
        )

        components = subject.get("components") or []
        grades = subject.get("grades") or []

        semester_grades = [
            grade for grade in grades
            if selected_semester_no is not None
            and grade.get("period_type") == "semester"
            and grade.get("semester_no") is not None
            and int(grade["semester_no"]) == selected_semester_no
        ]

        rows = []

        if semester_grades:
            subject_has_data = True

            for grade in semester_grades:
                rows.append(
                    {
                        "Thành phần đánh giá": (
                            grade.get("component_name")
                            or grade.get("component_code")
                            or "—"
                        ),
                        "Loại đánh giá": (
                            grade.get("component_type") or "—"
                        ),
                        "Điểm": (
                            grade.get("score")
                            if grade.get("score") is not None
                            else "—"
                        ),
                    }
                )

        else:
            for component in components:
                rows.append(
                    {
                        "Thành phần đánh giá": (
                            component.get("component_name")
                            or component.get("component_code")
                            or "—"
                        ),
                        "Loại đánh giá": (
                            component.get("component_type") or "—"
                        ),
                        "Điểm": "—",
                    }
                )

        with st.expander(subject_name, expanded=False):
            if rows:
                st.dataframe(
                    rows,
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("Chưa có dữ liệu đánh giá môn học.")

    if not subjects:
        st.info(
            "Chưa có danh sách môn học được cấu hình "
            "cho năm học này."
        )

    elif not subject_has_data:
        st.info(
            "Chưa có điểm học kỳ được cập nhật "
            "cho các môn học."
        )

    # --------------------------------------------------
    # NHẬN XÉT, ĐÁNH GIÁ MÔN HỌC
    # --------------------------------------------------

    comments = result.get("subject_comments") or []

    semester_comments = [
        item for item in comments
        if selected_semester_no is not None
        and item.get("semester_no") is not None
        and int(item["semester_no"]) == selected_semester_no
    ]

    st.divider()
    st.markdown("### NHẬN XÉT, ĐÁNH GIÁ MÔN HỌC")

    if semester_comments:
        st.dataframe(
            [
                {
                    "Môn học": item.get("subject_name") or "—",
                    "Lần đánh giá": (
                        item.get("assessment_code") or "—"
                    ),
                    "Kết quả": item.get("result") or "—",
                    "Nhận xét": item.get("note") or "—",
                }
                for item in semester_comments
            ],
            use_container_width=True,
            hide_index=True,
        )

    elif selected_semester_no is not None:
        st.info(
            "Chưa có nhận xét, đánh giá môn học "
            "trong học kỳ này."
        )

    else:
        st.info(
            "Chưa có dữ liệu học kỳ để hiển thị "
            "nhận xét, đánh giá môn học."
        )

    # --------------------------------------------------
    # ĐIỂM TỔNG KẾT MÔN CẢ NĂM (NẾU CÓ)
    # --------------------------------------------------

    annual_grade_rows = []

    for subject in subjects:
        for grade in subject.get("grades") or []:
            if grade.get("period_type") == "annual":
                annual_grade_rows.append(
                    {
                        "Môn học": (
                            subject.get("subject_name") or "—"
                        ),
                        "Thành phần đánh giá": (
                            grade.get("component_name")
                            or grade.get("component_code")
                            or "—"
                        ),
                        "Điểm": (
                            grade.get("score")
                            if grade.get("score") is not None
                            else "—"
                        ),
                    }
                )

    st.divider()
    st.markdown("### ĐIỂM TỔNG KẾT MÔN CẢ NĂM")

    if annual_grade_rows:
        st.dataframe(
            annual_grade_rows,
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info(
            "Chưa có điểm tổng kết môn cả năm được cập nhật."
        )

# --------------------------------------------------
# 3. KHỞI TẠO TRẠNG THÁI
# --------------------------------------------------

if "auth_access_token" not in st.session_state:
    st.session_state["auth_access_token"] = None

if "auth_notice" not in st.session_state:
    st.session_state["auth_notice"] = None


# --------------------------------------------------
# 4. LÀM MỚI PHIÊN KHI GẦN HẾT HẠN
# --------------------------------------------------

def refresh_auth_if_needed(auth_service):
    access_token = st.session_state.get("auth_access_token")
    refresh_token = st.session_state.get("auth_refresh_token")
    expires_at = st.session_state.get("auth_expires_at")

    if not isinstance(access_token, str) or not access_token.strip():
        clear_auth_session()
        return

    # Không có expires_at: giữ phiên để verify_active_user kiểm tra.
    if expires_at is None:
        return

    # Không chấp nhận Boolean hoặc dữ liệu thời hạn sai kiểu.
    if not isinstance(expires_at, int) or isinstance(expires_at, bool):
        clear_auth_session()
        st.session_state["auth_notice"] = (
            "Thông tin thời hạn phiên không hợp lệ. Vui lòng đăng nhập lại."
        )
        return

    # Chỉ refresh khi access token sắp hết hạn.
    if expires_at <= int(time.time()) + 60:

        if not isinstance(refresh_token, str) or not refresh_token.strip():
            clear_auth_session()
            st.session_state["auth_notice"] = (
                "Không tìm thấy thông tin làm mới phiên. Vui lòng đăng nhập lại."
            )
            return

        try:
            new_session = auth_service.refresh_session(refresh_token)
            save_auth_session(new_session)

        except AuthServiceError:
            clear_auth_session()
            st.session_state["auth_notice"] = (
                "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
            )



# --------------------------------------------------
# 5. TRA CỨU ĐIỂM CÔNG KHAI
# --------------------------------------------------

if "public_lookup_result" not in st.session_state:
    st.session_state["public_lookup_result"] = None

if "public_lookup_message" not in st.session_state:
    st.session_state["public_lookup_message"] = None

if "public_lookup_student" not in st.session_state:
    st.session_state["public_lookup_student"] = None

if "public_lookup_academic_years" not in st.session_state:
    st.session_state["public_lookup_academic_years"] = []

if "public_lookup_student_code" not in st.session_state:
    st.session_state["public_lookup_student_code"] = None

if "public_lookup_date_of_birth" not in st.session_state:
    st.session_state["public_lookup_date_of_birth"] = None

if "public_lookup_result_year_id" not in st.session_state:
    st.session_state["public_lookup_result_year_id"] = None


st.subheader("🔎 TRA CỨU KẾT QUẢ HỌC TẬP")

st.write(
    "Nhập mã học sinh và ngày sinh để tra cứu thông tin "
    "học tập và kết quả các năm học đã được lưu trong hệ thống."
)

# --------------------------------------------------
# BƯỚC 1. XÁC THỰC HỌC SINH VÀ LẤY DANH SÁCH NĂM HỌC
# --------------------------------------------------

with st.form("public_lookup_form"):
    student_code = st.text_input(
        "Mã học sinh",
        placeholder="Nhập mã học sinh",
    )

    date_of_birth = st.date_input(
        "Ngày sinh",
        value=None,
        min_value=date(1900, 1, 1),
        max_value=date.today(),
        format="DD/MM/YYYY",
    )

    submitted_lookup = st.form_submit_button(
        "🔍 TRA CỨU HỌC SINH",
        use_container_width=True,
        type="primary",
    )

if submitted_lookup:
    # Xóa toàn bộ dữ liệu tra cứu trước đó.
    st.session_state["public_lookup_result"] = None
    st.session_state["public_lookup_message"] = None
    st.session_state["public_lookup_student"] = None
    st.session_state["public_lookup_academic_years"] = []
    st.session_state["public_lookup_student_code"] = None
    st.session_state["public_lookup_date_of_birth"] = None
    st.session_state["public_lookup_result_year_id"] = None

    # Xóa lựa chọn năm học cũ.
    st.session_state.pop(
        "public_lookup_selected_year_id",
        None,
    )

    st.session_state.pop(
        "public_lookup_selected_semester",
        None,
    )

    if not student_code or not student_code.strip():
        st.session_state["public_lookup_message"] = (
            "Vui lòng nhập mã học sinh."
        )

    elif date_of_birth is None:
        st.session_state["public_lookup_message"] = (
            "Vui lòng chọn ngày sinh."
        )

    else:
        try:
            public_lookup_service = get_public_lookup_service()

            with st.spinner(
                "Đang xác thực thông tin và tìm kiếm các năm học..."
            ):
                years_result = (
                    public_lookup_service.lookup_student_academic_years(
                        student_code,
                        date_of_birth,
                    )
                )

            years_status = years_result.get("status")

            if years_status == "success":
                student_info = years_result.get("student") or {}
                academic_years = (
                    years_result.get("academic_years") or []
                )

                # Chỉ giữ những năm học có mã định danh hợp lệ.
                academic_years = [
                    item for item in academic_years
                    if isinstance(item, dict)
                    and item.get("id")
                ]

                st.session_state["public_lookup_student"] = (
                    student_info
                )

                st.session_state["public_lookup_academic_years"] = (
                    academic_years
                )

                st.session_state["public_lookup_student_code"] = (
                    student_code.strip()
                )

                st.session_state["public_lookup_date_of_birth"] = (
                    date_of_birth
                )

                if not academic_years:
                    st.session_state["public_lookup_student"] = None
                    st.session_state["public_lookup_student_code"] = None
                    st.session_state["public_lookup_date_of_birth"] = None

                    st.session_state["public_lookup_message"] = (
                        "Thông tin học sinh hợp lệ nhưng chưa tìm thấy "
                        "năm học có hồ sơ trong hệ thống."
                    )

            elif years_status == "invalid_credentials":
                st.session_state["public_lookup_message"] = (
                    "Không tìm thấy thông tin học sinh phù hợp. "
                    "Vui lòng kiểm tra lại mã học sinh và ngày sinh."
                )

            elif years_status == "rate_limited":
                st.session_state["public_lookup_message"] = (
                    "Bạn đã thực hiện quá số lượt tra cứu cho phép. "
                    "Vui lòng chờ trước khi thử lại."
                )

            else:
                st.session_state["public_lookup_message"] = (
                    "Không thể xác định kết quả xác thực. "
                    "Vui lòng thử lại sau."
                )

        except PublicLookupServiceError as exc:
            st.session_state["public_lookup_message"] = str(exc)

        except Exception:
            st.session_state["public_lookup_message"] = (
                "Đã xảy ra lỗi trong quá trình tra cứu. "
                "Vui lòng thử lại sau."
            )


# --------------------------------------------------
# HIỂN THỊ THÔNG BÁO XÁC THỰC
# --------------------------------------------------

lookup_message = st.session_state.get(
    "public_lookup_message"
)

if lookup_message:
    st.error(lookup_message)


# --------------------------------------------------
# BƯỚC 2. HIỂN THỊ THÔNG TIN HỌC SINH VÀ CHỌN NĂM HỌC
# --------------------------------------------------

lookup_student = st.session_state.get(
    "public_lookup_student"
)

academic_years = st.session_state.get(
    "public_lookup_academic_years"
) or []

if lookup_student and academic_years:

    st.success(
        "Xác thực thông tin học sinh thành công. "
        "Vui lòng chọn năm học cần tra cứu."
    )

    st.markdown("### THÔNG TIN HỌC SINH")

    col1, col2 = st.columns(2)

    col1.write(
        f"**Họ và tên:** "
        f"{lookup_student.get('full_name') or '—'}"
    )

    col2.write(
        f"**Mã học sinh:** "
        f"{st.session_state.get('public_lookup_student_code') or '—'}"
    )

    st.divider()

    # Tạo danh sách năm học theo ID.
    year_by_id = {
        str(item["id"]): item
        for item in academic_years
        if isinstance(item, dict) and item.get("id")
    }

    year_ids = list(year_by_id.keys())

    if not year_ids:
        st.warning(
            "Không tìm thấy mã năm học hợp lệ."
        )
    else:
        selected_year_id = st.selectbox(
            "Chọn năm học cần tra cứu",
            options=year_ids,
            format_func=lambda year_id: (
                year_by_id[year_id].get("display_name")
                or year_by_id[year_id].get("year_code")
                or year_id
            ),
            key="public_lookup_selected_year_id",
        )

        # --------------------------------------------------
        # BƯỚC 3. TRA CỨU KẾT QUẢ CỦA NĂM HỌC ĐƯỢC CHỌN
        # --------------------------------------------------
    
        if st.button(
            "📊 XEM KẾT QUẢ HỌC TẬP",
            type="primary",
            use_container_width=True,
            key="public_lookup_submit_selected_year",
        ):
            st.session_state["public_lookup_result"] = None
            st.session_state["public_lookup_result_year_id"] = None
            st.session_state["public_lookup_message"] = None
    
            try:
                public_lookup_service = get_public_lookup_service()
    
                with st.spinner(
                    "Đang tải kết quả học tập của năm học được chọn..."
                ):
                    lookup_result = (
                        public_lookup_service.lookup_student(
                            st.session_state["public_lookup_student_code"],
                            st.session_state["public_lookup_date_of_birth"],
                            selected_year_id,
                        )
                    )
    
                result_status = lookup_result.get("status")
    
                if result_status == "success":
                    st.session_state["public_lookup_result"] = (
                        lookup_result
                    )
    
                    st.session_state["public_lookup_result_year_id"] = (
                        selected_year_id
                    )
    
                elif result_status == "invalid_credentials":
                    st.session_state["public_lookup_message"] = (
                        "Không thể xác thực thông tin học sinh. "
                        "Vui lòng thực hiện tra cứu lại."
                    )
    
                elif result_status == "rate_limited":
                    st.session_state["public_lookup_message"] = (
                        "Bạn đã thực hiện quá số lượt tra cứu cho phép. "
                        "Vui lòng chờ trước khi thử lại."
                    )
    
                else:
                    st.session_state["public_lookup_message"] = (
                        "Không thể tải kết quả học tập. "
                        "Vui lòng thử lại sau."
                    )
    
            except PublicLookupServiceError as exc:
                st.session_state["public_lookup_message"] = str(exc)
    
            except Exception:
                st.session_state["public_lookup_message"] = (
                    "Đã xảy ra lỗi trong quá trình tải kết quả học tập. "
                    "Vui lòng thử lại sau."
                )
    
            st.rerun()


# --------------------------------------------------
# HIỂN THỊ KẾT QUẢ NĂM HỌC ĐÃ CHỌN
# --------------------------------------------------

lookup_result = st.session_state.get(
    "public_lookup_result"
)

result_year_id = st.session_state.get(
    "public_lookup_result_year_id"
)

selected_year_id = st.session_state.get(
    "public_lookup_selected_year_id"
)

if lookup_result and result_year_id == selected_year_id:

    lookup_status = lookup_result.get("status")

    if lookup_status == "success":
        render_public_lookup_result(lookup_result)

    elif lookup_status == "invalid_credentials":
        st.error(
            "Không tìm thấy thông tin học sinh phù hợp."
        )

    elif lookup_status == "rate_limited":
        st.warning(
            "Bạn đã thực hiện quá số lượt tra cứu cho phép. "
            "Vui lòng chờ trước khi thử lại."
        )

    else:
        st.error(
            "Không thể xác định kết quả tra cứu. "
            "Vui lòng thử lại sau."
        )

elif lookup_result and selected_year_id:
    st.info(
        "Bạn đã chọn năm học khác với kết quả đang hiển thị. "
        "Hãy nhấn 'XEM KẾT QUẢ HỌC TẬP' để tải dữ liệu năm học mới."
    )

st.caption("© THPT Tân Châu")

st.divider()

# --------------------------------------------------
# 6. XỬ LÝ LIÊN KẾT KHÔI PHỤC MẬT KHẨU / MỜI TÀI KHOẢN
# --------------------------------------------------

if "recovery_mode" not in st.session_state:
    st.session_state["recovery_mode"] = False

if "recovery_error" not in st.session_state:
    st.session_state["recovery_error"] = None

token_hash = st.query_params.get("token_hash")
recovery_type = st.query_params.get("type")

auth_service = None

# Xác minh token khi người dùng mở liên kết từ email.
if (
    token_hash
    and recovery_type in {"recovery", "invite"}
    and not st.session_state["recovery_mode"]
):
    try:
        auth_service = get_auth_service()

        action_text = (
            "xác minh lời mời tài khoản..."
            if recovery_type == "invite"
            else "xác minh liên kết khôi phục mật khẩu..."
        )

        with st.spinner(f"Đang {action_text}"):
            recovery_session = auth_service.verify_recovery_token(
                token_hash,
                token_type=recovery_type,
            )

        save_auth_session(recovery_session)

        st.session_state["recovery_mode"] = True
        st.session_state["recovery_type"] = recovery_type

        st.query_params.clear()

    except AuthServiceError as exc:
        st.session_state["recovery_error"] = str(exc)
        st.query_params.clear()

# Giao diện đặt lại mật khẩu.
if st.session_state.get("recovery_mode"):

    st.subheader("🔐 ĐẶT LẠI MẬT KHẨU")

    if auth_service is None:
        try:
            auth_service = get_auth_service()
        except AuthServiceError as exc:
            st.error(str(exc))
            st.stop()

    with st.form("reset_password_form"):
        new_password = st.text_input(
            "Mật khẩu mới",
            type="password",
            placeholder="Nhập mật khẩu mới (ít nhất 8 ký tự)",
        )

        confirm_password = st.text_input(
            "Xác nhận mật khẩu mới",
            type="password",
            placeholder="Nhập lại mật khẩu mới",
        )

        submitted = st.form_submit_button(
            "Cập nhật mật khẩu",
            use_container_width=True,
            type="primary",
        )

    if st.session_state.get("recovery_error"):
        st.error(st.session_state.pop("recovery_error"))

    if submitted:
        if len(new_password) < 8:
            st.error("Mật khẩu mới phải có ít nhất 8 ký tự.")

        elif new_password != confirm_password:
            st.error("Mật khẩu xác nhận không khớp.")

        else:
            try:
                with st.spinner("Đang cập nhật mật khẩu..."):
                    auth_service.update_password(
                        st.session_state.get(
                            "auth_access_token",
                            "",
                        ),
                        new_password,
                    )

                clear_auth_session()
                st.session_state["recovery_mode"] = False

                if st.session_state.get("recovery_type") == "invite":
                    st.session_state["auth_notice"] = (
                        "Kích hoạt tài khoản thành công. "
                        "Vui lòng đăng nhập bằng mật khẩu vừa thiết lập."
                    )
                else:
                    st.session_state["auth_notice"] = (
                        "Đặt lại mật khẩu thành công. "
                        "Vui lòng đăng nhập bằng mật khẩu mới."
                    )

                st.session_state.pop("recovery_type", None)

                st.rerun()

            except AuthServiceError as exc:
                st.error(str(exc))

    st.stop()

# Hiển thị lỗi xác minh liên kết nếu có.
if st.session_state.get("recovery_error"):
    st.error(st.session_state.pop("recovery_error"))

# --------------------------------------------------
# 7. ĐĂNG NHẬP GIÁO VIÊN / QUẢN TRỊ VIÊN
# --------------------------------------------------

access_token = st.session_state.get("auth_access_token")

# Chỉ khởi tạo AuthService khi đã có phiên đăng nhập.
if access_token:
    try:
        auth_service = get_auth_service()

    except AuthServiceError as exc:
        st.error(str(exc))
        st.stop()

    refresh_auth_if_needed(auth_service)

    # Token có thể đã bị xóa nếu làm mới phiên thất bại.
    access_token = st.session_state.get("auth_access_token")

if not access_token:

    st.subheader("🔐 KHU VỰC GIÁO VIÊN VÀ QUẢN TRỊ VIÊN")

    notice = st.session_state.pop("auth_notice", None)

    if notice:
        st.info(notice)

    with st.expander(
        "ĐĂNG NHẬP HỆ THỐNG",
        expanded=False,
    ):
        with st.form("login_form"):
            email = st.text_input(
                "Email",
                placeholder="Nhập email tài khoản",
            )

            password = st.text_input(
                "Mật khẩu",
                type="password",
                placeholder="Nhập mật khẩu",
            )

            submitted = st.form_submit_button(
                "Đăng nhập",
                use_container_width=True,
                type="primary",
            )

        if submitted:
            try:
                # Chỉ khởi tạo AuthService khi người dùng đăng nhập.
                if auth_service is None:
                    auth_service = get_auth_service()

                with st.spinner("Đang xác thực tài khoản..."):
                    session = auth_service.sign_in(
                        email,
                        password,
                    )

                save_auth_session(session)

                st.success("Đăng nhập thành công!")
                st.rerun()

            except AuthServiceError as exc:
                st.error(str(exc))

    st.stop()

# --------------------------------------------------
# 7.1. KHỞI TẠO DỊCH VỤ QUẢN TRỊ SAU ĐĂNG NHẬP
# --------------------------------------------------

notice = st.session_state.pop("auth_notice", None)

if notice:
    st.info(notice)

try:
    admin_service = get_admin_service(auth_service)

except AdminServiceError as exc:
    st.error(str(exc))
    st.stop()

# Kiểm tra tài khoản còn hoạt động.
try:
    admin_service.verify_active_user(access_token)

except AdminServiceError as exc:
    clear_auth_session()

    st.session_state["auth_notice"] = str(exc)
    st.rerun()


# --------------------------------------------------
# 8. GIAO DIỆN SAU ĐĂNG NHẬP
# --------------------------------------------------

st.success("Bạn đã đăng nhập thành công.")

email = st.session_state.get("auth_email") or "Chưa xác định"

st.write(f"**Tài khoản:** {email}")

st.write(
    "Chào mừng bạn đến với Hệ thống tra cứu điểm "
    "Trường THPT Tân Châu."
)

st.info(
    "Phiên bản hiện tại đang hoàn thiện chức năng xác thực. "
    "Các chức năng tra cứu điểm và quản lý dữ liệu sẽ được "
    "tích hợp ở các bước tiếp theo."
)


# --------------------------------------------------
# 8.1. KIỂM TRA QUYỀN QUẢN TRỊ VÀ GIÁO VIÊN
# --------------------------------------------------

is_admin = False
is_teacher_user = False

access_token = st.session_state.get("auth_access_token")

if access_token:
    try:
        admin_service.verify_admin(access_token)
        is_admin = True

    except AdminServiceError:
        is_admin = False

    try:
        is_teacher_user = admin_service.is_active_teacher(
            access_token
        )

    except AdminServiceError as exc:
        if not is_admin:
            st.error(
                f"Không thể xác minh quyền truy cập: {exc}"
            )


# --------------------------------------------------
# 8.2. GIAO DIỆN QUẢN TRỊ TÀI KHOẢN
# --------------------------------------------------

if is_admin:
    # NHẬP DANH SÁCH HỌC SINH NĂM HỌC 2026–2027
    render_student_import_admin(admin_service, access_token)

    # --------------------------------------------------
    # NHẬT KÝ THAY ĐỔI - CHỈ ADMIN
    # --------------------------------------------------

    with st.expander("🔎 NHẬT KÝ THAY ĐỔI", expanded=False):

        audit_service = get_audit_log_service(access_token)

        # Múi giờ hiển thị và lọc: Việt Nam (UTC+7).
        audit_tz = ZoneInfo("Asia/Ho_Chi_Minh")

        # --------------------------------------------------
        # 1. TẢI DANH SÁCH TÙY CHỌN CHO BỘ LỌC
        # --------------------------------------------------

        
        if "audit_filter_options" not in st.session_state:
            try:
                st.session_state["audit_filter_options"] = (
                    audit_service.get_filter_options()
                )
                st.session_state["audit_filter_options_error"] = None

            except AuditLogServiceError as exc:
                st.session_state["audit_filter_options_error"] = str(exc)

        # Cho phép thử tải lại ngay cả khi lần tải đầu tiên thất bại.
        if st.button(
            "🔄 Làm mới danh sách bộ lọc",
            key="audit_refresh_filter_options",
        ):
            try:
                st.session_state["audit_filter_options"] = (
                    audit_service.get_filter_options()
                )
                st.session_state["audit_filter_options_error"] = None

            except AuditLogServiceError as exc:
                st.session_state["audit_filter_options_error"] = str(exc)

            st.rerun()

        if st.session_state.get("audit_filter_options_error"):
            st.error(
                "Không thể tải danh sách bộ lọc nhật ký: "
                + st.session_state["audit_filter_options_error"]
            )

        else:
            filter_options = st.session_state["audit_filter_options"]

            actors = filter_options.get("actors", [])
            batches = filter_options.get("batches", [])

            actor_map = {
                str(item["id"]): item.get(
                    "full_name", "Không xác định"
                )
                for item in actors
                if item.get("id")
            }

            batch_map = {
                str(item["id"]): item.get(
                    "batch_code", "Không xác định"
                )
                for item in batches
                if item.get("id")
            }
    
            # --------------------------------------------------
            # 2. BỘ LỌC
            # --------------------------------------------------
    
            actor_options = [""] + list(actor_map.keys())
            batch_options = [""] + list(batch_map.keys())
    
            with st.form("audit_log_filter_form"):
    
                filter_col1, filter_col2 = st.columns(2)
    
                with filter_col1:
                    start_date = st.date_input(
                        "Từ ngày",
                        value=None,
                        format="DD/MM/YYYY",
                        key="audit_start_date",
                    )
    
                    selected_actor = st.selectbox(
                        "Người thao tác",
                        options=actor_options,
                        format_func=lambda value: (
                            "Tất cả người thao tác"
                            if not value
                            else actor_map.get(value, "Không xác định")
                        ),
                        key="audit_actor",
                    )
    
                with filter_col2:
                    end_date = st.date_input(
                        "Đến ngày",
                        value=None,
                        format="DD/MM/YYYY",
                        key="audit_end_date",
                    )
    
                    selected_operation = st.selectbox(
                        "Thao tác",
                        options=["", "insert", "update", "delete"],
                        format_func=lambda value: {
                            "": "Tất cả thao tác",
                            "insert": "Thêm",
                            "update": "Sửa",
                            "delete": "Xóa",
                        }.get(value, value),
                        key="audit_operation",
                    )
    
                selected_batch = st.selectbox(
                    "Lô nhập dữ liệu",
                    options=batch_options,
                    format_func=lambda value: (
                        "Tất cả lô nhập"
                        if not value
                        else batch_map.get(value, "Không xác định")
                    ),
                    key="audit_batch",
                )
    
                submitted = st.form_submit_button(
                    "🔍 TRA CỨU",
                    type="primary",
                    use_container_width=True,
                )
    
            # --------------------------------------------------
            # 3. GHI NHẬN ĐIỀU KIỆN TRA CỨU
            # --------------------------------------------------
    
            if submitted:
                if (
                    start_date is not None
                    and end_date is not None
                    and start_date > end_date
                ):
                    st.session_state["audit_logs"] = []
                    st.session_state["audit_has_next"] = False
                    st.session_state["audit_search_requested"] = False
                    st.session_state["audit_error"] = (
                        "Ngày bắt đầu không được lớn hơn ngày kết thúc."
                    )
                    st.session_state["audit_has_searched"] = True
                    st.session_state.pop("audit_selected_log", None)
                else:
                    st.session_state["audit_filters"] = {
                        "start_date": start_date,
                        "end_date": end_date,
                        "changed_by": selected_actor or None,
                        "operation": selected_operation or None,
                        "import_batch_id": selected_batch or None,
                    }

                    st.session_state["audit_page"] = 1
                    st.session_state["audit_search_requested"] = True
                    st.session_state["audit_error"] = None
                    st.session_state.pop("audit_selected_log", None)
    
            # --------------------------------------------------
            # 4. PHÂN TRANG
            # --------------------------------------------------
    
            current_page = st.session_state.get("audit_page", 1)
    
            previous_clicked = False
            next_clicked = False
    
            if st.session_state.get("audit_has_searched", False):
    
                page_col1, page_col2, page_col3 = st.columns(
                    [1, 2, 1]
                )
    
                with page_col1:
                    previous_clicked = st.button(
                        "← Trang trước",
                        disabled=current_page <= 1,
                        key="audit_previous_page",
                    )
    
                with page_col3:
                    next_clicked = st.button(
                        "Trang sau →",
                        disabled=not st.session_state.get(
                            "audit_has_next", False
                        ),
                        key="audit_next_page",
                    )
    
            if previous_clicked:
                st.session_state["audit_page"] = max(
                    1,
                    current_page - 1,
                )
                st.session_state["audit_search_requested"] = True
    
            if next_clicked:
                st.session_state["audit_page"] = current_page + 1
                st.session_state["audit_search_requested"] = True

            current_page = st.session_state.get("audit_page", 1)

            if st.session_state.get("audit_has_searched", False):
                st.caption(f"Trang hiện tại: {current_page}")
    
            # --------------------------------------------------
            # 5. THỰC HIỆN TRUY VẤN KHI ADMIN YÊU CẦU
            # --------------------------------------------------
    
            if st.session_state.pop(
                "audit_search_requested", False
            ):
    
                filters = st.session_state.get("audit_filters", {})
    
                start_at = None
                end_at = None
    
                if filters.get("start_date"):
                    start_at = datetime.combine(
                        filters["start_date"],
                        dt_time.min,
                        tzinfo=audit_tz,
                    ).isoformat()
    
                if filters.get("end_date"):
                    end_at = datetime.combine(
                        filters["end_date"],
                        dt_time.max,
                        tzinfo=audit_tz,
                    ).isoformat()
    
                try:
                    # Lấy 51 dòng để xác định còn trang tiếp theo hay không.
                    result = audit_service.get_change_logs(
                        start_at=start_at,
                        end_at=end_at,
                        changed_by=filters.get("changed_by"),
                        operation=filters.get("operation"),
                        import_batch_id=filters.get("import_batch_id"),
                        page=st.session_state.get("audit_page", 1),
                        page_size=51,
                    )
    
                    st.session_state["audit_logs"] = result[:50]
                    st.session_state["audit_has_next"] = (
                        len(result) > 50
                    )
                    st.session_state["audit_has_searched"] = True
                    st.session_state["audit_error"] = None
    
                except AuditLogServiceError as exc:
                    st.session_state["audit_logs"] = []
                    st.session_state["audit_has_next"] = False
                    st.session_state["audit_error"] = str(exc)
                    st.session_state["audit_has_searched"] = True
                    st.session_state.pop("audit_selected_log", None)
    
            # --------------------------------------------------
            # 6. HIỂN THỊ KẾT QUẢ
            # --------------------------------------------------
    
            if st.session_state.get("audit_error"):
                st.error(st.session_state["audit_error"])
    
            elif st.session_state.get("audit_has_searched"):
    
                logs = st.session_state.get("audit_logs", [])
    
                if not logs:
                    st.info("Không tìm thấy nhật ký phù hợp.")
    
                else:
                    st.caption(
                        f"Hiển thị {len(logs)} bản ghi trên trang "
                        f"{st.session_state.get('audit_page', 1)}."
                    )
    
                    entity_labels = {
                        "grades": "Điểm",
                        "student_period_summaries": "Tổng kết học kỳ",
                        "subject_comment_assessments": "Nhận xét đánh giá",
                    }
    
                    operation_labels = {
                        "insert": "Thêm",
                        "update": "Sửa",
                        "delete": "Xóa",
                    }
    
                    display_rows = []
                    detail_labels = {}
    
                    for log in logs:
    
                        log_id = str(log.get("id", ""))
    
                        changed_at = log.get("changed_at")
    
                        if changed_at:
                            changed_at_local = (
                                datetime.fromisoformat(
                                    changed_at.replace("Z", "+00:00")
                                )
                                .astimezone(audit_tz)
                                .strftime("%d/%m/%Y %H:%M:%S")
                            )
                        else:
                            changed_at_local = ""
    
                        actor_id = str(log.get("changed_by") or "")
                        batch_id = str(
                            log.get("import_batch_id") or ""
                        )
    
                        actor_name = actor_map.get(
                            actor_id,
                            "Không xác định",
                        )
    
                        batch_code = batch_map.get(
                            batch_id,
                            "Thao tác thủ công"
                            if not batch_id
                            else "Không xác định",
                        )
    
                        entity_name = entity_labels.get(
                            log.get("entity_table"),
                            log.get("entity_table", ""),
                        )
    
                        operation_name = operation_labels.get(
                            log.get("operation"),
                            log.get("operation", ""),
                        )
    
                        display_rows.append({
                            "Thời gian": changed_at_local,
                            "Người thao tác": actor_name,
                            "Đối tượng": entity_name,
                            "Mã bản ghi": log.get("entity_id", ""),
                            "Thao tác": operation_name,
                            "Nguồn": log.get("change_source", ""),
                            "Lô nhập": batch_code,
                        })
    
                        detail_labels[log_id] = (
                            f"{changed_at_local} | "
                            f"{actor_name} | "
                            f"{entity_name} | "
                            f"{operation_name}"
                        )
    
                    st.dataframe(
                        display_rows,
                        use_container_width=True,
                        hide_index=True,
                    )
    
                    # --------------------------------------------------
                    # 7. XEM CHI TIẾT DỮ LIỆU TRƯỚC VÀ SAU
                    # --------------------------------------------------
    
                    log_ids = [
                        str(log.get("id", ""))
                        for log in logs
                        if log.get("id")
                    ]
    
                    log_map = {
                        str(log.get("id")): log
                        for log in logs
                        if log.get("id")
                    }
    
                    if log_ids:
    
                        selected_log_id = st.selectbox(
                            "Chọn bản ghi để xem chi tiết",
                            options=log_ids,
                            format_func=lambda value: detail_labels.get(
                                value,
                                value,
                            ),
                            key=f"audit_selected_log_page_{current_page}",
                        )
    
                        selected_log = log_map[selected_log_id]
    
                        st.markdown("**Thông tin thay đổi**")
    
                        info_col1, info_col2 = st.columns(2)
    
                        with info_col1:
                            st.write(
                                "**Người thao tác:**",
                                actor_map.get(
                                    str(selected_log.get("changed_by") or ""),
                                    "Không xác định",
                                ),
                            )
    
                            st.write(
                                "**Nguồn thay đổi:**",
                                selected_log.get("change_source") or "",
                            )
    
                        with info_col2:
                            st.write(
                                "**Lý do thay đổi:**",
                                selected_log.get("change_reason")
                                or "Không có",
                            )
    
                            st.write(
                                "**Mã lô nhập:**",
                                batch_map.get(
                                    str(
                                        selected_log.get(
                                            "import_batch_id"
                                        ) or ""
                                    ),
                                    "Thao tác thủ công",
                                ),
                            )
    
                        old_col, new_col = st.columns(2)
    
                        with old_col:
                            st.markdown("**Dữ liệu trước thay đổi**")
                            st.json(
                                selected_log.get("old_data"),
                                expanded=False,
                            )
    
                        with new_col:
                            st.markdown("**Dữ liệu sau thay đổi**")
                            st.json(
                                selected_log.get("new_data"),
                                expanded=False,
                            )
    
    st.divider()
    st.subheader("🔐 QUẢN TRỊ TÀI KHOẢN")


    # --------------------------------------------------
    # QUẢN LÝ PHÂN CÔNG GIÁO VIÊN CHỦ NHIỆM
    # --------------------------------------------------

    with st.expander("🏫 QUẢN LÝ PHÂN CÔNG GIÁO VIÊN CHỦ NHIỆM", expanded=True):
        st.caption(
            "Quản lý giáo viên chủ nhiệm theo lớp trong năm học đang hoạt động. "
            "Chức năng hỗ trợ phân công, thay đổi và gỡ giáo viên chủ nhiệm."
        )

        try:
            homeroom_data = admin_service.get_homeroom_assignment_data(
                access_token
            )

            homeroom_year = homeroom_data.get("academic_year")
            homeroom_classes = homeroom_data.get("classes", [])
            homeroom_teachers = homeroom_data.get("active_teachers", [])

            if not homeroom_year:
                st.warning("Chưa có năm học đang hoạt động.")
            else:
                homeroom_teacher_by_id = {
                    str(item["id"]): item
                    for item in homeroom_data.get("teachers", [])
                }

                homeroom_class_by_id = {
                    str(item["id"]): item
                    for item in homeroom_classes
                }

                active_homeroom_teacher_ids = [
                    str(item["id"])
                    for item in homeroom_teachers
                ]

                homeroom_class_ids = [
                    str(item["id"])
                    for item in homeroom_classes
                ]

                assigned_homeroom_classes = [
                    item
                    for item in homeroom_classes
                    if item.get("homeroom_teacher_id")
                ]

                unassigned_homeroom_classes = [
                    item
                    for item in homeroom_classes
                    if not item.get("homeroom_teacher_id")
                ]

                st.info(
                    f"Năm học: **{homeroom_year.get('display_name') or homeroom_year.get('year_code')}**"
                    f" | {len(homeroom_classes)} lớp đang hoạt động"
                    f" | {len(homeroom_teachers)} giáo viên đang hoạt động"
                )

                metric1, metric2, metric3 = st.columns(3)
                metric1.metric(
                    "Tổng số lớp",
                    len(homeroom_classes),
                )
                metric2.metric(
                    "Đã phân công GVCN",
                    len(assigned_homeroom_classes),
                )
                metric3.metric(
                    "Chưa có GVCN",
                    len(unassigned_homeroom_classes),
                )

                tab_homeroom_assign, tab_homeroom_remove, tab_homeroom_current = st.tabs([
                    "➕ Phân công / Thay đổi GVCN",
                    "⏹️ Gỡ phân công GVCN",
                    "📋 Danh sách GVCN",
                ])

                # --------------------------------------------------
                # TAB 1: PHÂN CÔNG / THAY ĐỔI GVCN
                # --------------------------------------------------

                with tab_homeroom_assign:
                    st.markdown("#### Phân công hoặc thay đổi giáo viên chủ nhiệm")

                    with st.form("homeroom_teacher_assignment_form"):
                        selected_homeroom_class = st.selectbox(
                            "Lớp",
                            options=homeroom_class_ids,
                            format_func=lambda value: (
                                f"{homeroom_class_by_id[value].get('class_name')} "
                                f"(Khối {homeroom_class_by_id[value].get('grade_level')})"
                            ),
                            disabled=not homeroom_class_ids,
                        )

                        selected_homeroom_teacher = st.selectbox(
                            "Giáo viên chủ nhiệm",
                            options=active_homeroom_teacher_ids,
                            format_func=lambda value: (
                                f"{homeroom_teacher_by_id[value].get('full_name') or 'Chưa có họ tên'} "
                                f"— {homeroom_teacher_by_id[value].get('email') or 'Không có email'}"
                            ),
                            disabled=not active_homeroom_teacher_ids,
                        )

                        confirm_homeroom_assignment = st.checkbox(
                            "Tôi xác nhận thông tin phân công hoặc thay đổi GVCN đã chọn."
                        )

                        submit_homeroom_assignment = st.form_submit_button(
                            "💾 Lưu phân công GVCN",
                            type="primary",
                            use_container_width=True,
                            disabled=not (
                                homeroom_class_ids
                                and active_homeroom_teacher_ids
                            ),
                        )

                    if submit_homeroom_assignment:
                        if not confirm_homeroom_assignment:
                            st.warning(
                                "Vui lòng xác nhận trước khi lưu phân công."
                            )
                        else:
                            try:
                                selected_class_item = homeroom_class_by_id[
                                    selected_homeroom_class
                                ]

                                current_teacher_id = selected_class_item.get(
                                    "homeroom_teacher_id"
                                )

                                if current_teacher_id:
                                    if str(current_teacher_id) == str(
                                        selected_homeroom_teacher
                                    ):
                                        st.warning(
                                            "Giáo viên được chọn hiện đang là GVCN của lớp này."
                                        )
                                    else:
                                        action = "change"
                                        success_message = (
                                            "Đã thay đổi giáo viên chủ nhiệm thành công."
                                        )
                                else:
                                    action = "assign"
                                    success_message = (
                                        "Đã phân công giáo viên chủ nhiệm thành công."
                                    )

                                if (
                                    not current_teacher_id
                                    or str(current_teacher_id)
                                    != str(selected_homeroom_teacher)
                                ):
                                    with st.spinner(
                                        "Đang cập nhật phân công GVCN..."
                                    ):
                                        result = (
                                            admin_service.manage_homeroom_teacher_assignment(
                                                access_token,
                                                action=action,
                                                teacher_id=selected_homeroom_teacher,
                                                class_id=selected_homeroom_class,
                                            )
                                        )

                                    st.success(
                                        result.get("message") or success_message
                                    )
                                    st.rerun()

                            except AdminServiceError as exc:
                                st.error(str(exc))

                # --------------------------------------------------
                # TAB 2: GỠ PHÂN CÔNG GVCN
                # --------------------------------------------------

                with tab_homeroom_remove:
                    st.markdown("#### Gỡ giáo viên chủ nhiệm khỏi lớp")

                    assigned_class_ids = [
                        str(item["id"])
                        for item in assigned_homeroom_classes
                    ]

                    if assigned_class_ids:
                        selected_remove_class = st.selectbox(
                            "Chọn lớp cần gỡ GVCN",
                            options=assigned_class_ids,
                            format_func=lambda value: (
                                f"{homeroom_class_by_id[value].get('class_name')} "
                                f"— "
                                f"{homeroom_class_by_id[value].get('homeroom_teacher') or 'Không rõ giáo viên'}"
                            ),
                            key="remove_homeroom_class_choice",
                        )

                        selected_remove_class_item = homeroom_class_by_id[
                            selected_remove_class
                        ]

                        st.warning(
                            f"GVCN hiện tại: "
                            f"**{selected_remove_class_item.get('homeroom_teacher') or 'Không rõ'}**"
                            f" | Lớp: "
                            f"**{selected_remove_class_item.get('class_name')}**"
                        )

                        confirm_remove_homeroom = st.checkbox(
                            "Tôi xác nhận gỡ phân công GVCN khỏi lớp đã chọn.",
                            key="confirm_remove_homeroom_teacher",
                        )

                        def remove_homeroom_teacher():
                            try:
                                with st.spinner("Đang gỡ phân công GVCN..."):
                                    result = admin_service.manage_homeroom_teacher_assignment(
                                        access_token,
                                        action="remove",
                                        teacher_id=None,
                                        class_id=st.session_state[
                                            "remove_homeroom_class_choice"
                                        ],
                                    )

                                st.session_state["homeroom_remove_message"] = (
                                    result.get("message")
                                    or "Đã gỡ phân công GVCN thành công."
                                )

                                st.session_state["confirm_remove_homeroom_teacher"] = False

                            except AdminServiceError as exc:
                                st.session_state["homeroom_remove_error"] = str(exc)
                        st.button(
                            "⏹️ Gỡ phân công GVCN",
                            type="primary",
                            disabled=not confirm_remove_homeroom,
                            use_container_width=True,
                            key="remove_homeroom_teacher_button",
                            on_click=remove_homeroom_teacher,
                        )
                        if st.session_state.get("homeroom_remove_message"):
                            st.success(
                                st.session_state.pop("homeroom_remove_message")
                            )

                        if st.session_state.get("homeroom_remove_error"):
                            st.error(
                                st.session_state.pop("homeroom_remove_error")
                            )
                    else:
                        st.info(
                            "Chưa có lớp nào được phân công giáo viên chủ nhiệm."
                        )

                # --------------------------------------------------
                # TAB 3: DANH SÁCH GVCN
                # --------------------------------------------------

                with tab_homeroom_current:
                    st.markdown("#### Danh sách giáo viên chủ nhiệm theo lớp")

                    homeroom_display_rows = []

                    for item in homeroom_classes:
                        teacher_id = item.get("homeroom_teacher_id")
                        teacher = homeroom_teacher_by_id.get(
                            str(teacher_id),
                            {},
                        )

                        homeroom_display_rows.append({
                            "Lớp": item.get("class_name", ""),
                            "Khối": item.get("grade_level", ""),
                            "Giáo viên chủ nhiệm": (
                                teacher.get("full_name")
                                or "Chưa phân công"
                            ),
                            "Email": teacher.get("email") or "",
                            "Trạng thái": (
                                "Đã phân công"
                                if teacher_id
                                else "Chưa phân công"
                            ),
                        })

                    if homeroom_display_rows:
                        st.dataframe(
                            homeroom_display_rows,
                            use_container_width=True,
                            hide_index=True,
                        )

                        st.caption(
                            f"Tổng {len(homeroom_display_rows)} lớp; "
                            f"{len(assigned_homeroom_classes)} lớp đã phân công; "
                            f"{len(unassigned_homeroom_classes)} lớp chưa phân công."
                        )
                    else:
                        st.info(
                            "Năm học này chưa có lớp đang hoạt động."
                        )

        except AdminServiceError as exc:
            st.error(str(exc))

    # --------------------------------------------------
    # QUẢN LÝ PHÂN CÔNG GIÁO VIÊN BỘ MÔN
    # --------------------------------------------------

    with st.expander("🧑‍🏫 QUẢN LÝ PHÂN CÔNG GIÁO VIÊN BỘ MÔN", expanded=True):
        st.caption(
            "Phân công giáo viên theo lớp và môn học trong năm học đang hoạt động. "
            "Chức năng này chỉ quản lý giáo viên bộ môn; không thay đổi giáo viên chủ nhiệm."
        )
        try:
            assignment_data = admin_service.get_teacher_assignment_data(access_token)
            assignment_year = assignment_data["academic_year"]
            assignment_classes = assignment_data["classes"]
            all_assignment_teachers = assignment_data["teachers"]
            assignment_teachers = assignment_data["active_teachers"]
            assignment_subjects = assignment_data["subjects"]
            assignment_rows = [
                item for item in assignment_data["assignments"]
                if item.get("assignment_role") == "subject_teacher"
            ]

            st.info(
                f"Năm học: **{assignment_year.get('display_name') or assignment_year.get('year_code')}** "
                f"| {len(assignment_classes)} lớp đang hoạt động "
                f"| {len(assignment_teachers)} giáo viên đang hoạt động "
                f"| {len(assignment_subjects)} môn học đang hoạt động"
            )

            teacher_by_id = {str(x["id"]): x for x in all_assignment_teachers}
            class_by_id = {str(x["id"]): x for x in assignment_classes}
            subject_by_id = {str(x["id"]): x for x in assignment_subjects}
            class_ids = [str(x["id"]) for x in assignment_classes]
            teacher_ids = [str(x["id"]) for x in assignment_teachers]
            subject_ids = [str(x["id"]) for x in assignment_subjects]

            tab_manual, tab_excel, tab_current = st.tabs([
                "➕ Phân công từng giáo viên",
                "📥 Phân công từ Excel",
                "📋 Danh sách phân công",
            ])

            with tab_manual:
                st.markdown("#### Tạo hoặc kích hoạt phân công")
                with st.form("teacher_subject_assignment_form"):
                    selected_assignment_teacher = st.selectbox(
                        "Giáo viên",
                        options=teacher_ids,
                        format_func=lambda value: (
                            f"{teacher_by_id[value].get('full_name') or 'Chưa có họ tên'} "
                            f"— {teacher_by_id[value].get('email')}"
                        ),
                        disabled=not teacher_ids,
                    )
                    selected_assignment_class = st.selectbox(
                        "Lớp",
                        options=class_ids,
                        format_func=lambda value: (
                            f"{class_by_id[value].get('class_name')} "
                            f"(Khối {class_by_id[value].get('grade_level')})"
                        ),
                        disabled=not class_ids,
                    )
                    selected_assignment_subject = st.selectbox(
                        "Môn học",
                        options=subject_ids,
                        format_func=lambda value: (
                            f"{subject_by_id[value].get('subject_name')} "
                            f"({subject_by_id[value].get('subject_code')})"
                        ),
                        disabled=not subject_ids,
                    )
                    submit_assignment = st.form_submit_button(
                        "💾 Lưu phân công",
                        type="primary",
                        use_container_width=True,
                        disabled=not (teacher_ids and class_ids and subject_ids),
                    )
                if submit_assignment:
                    try:
                        with st.spinner("Đang kiểm tra và lưu phân công..."):
                            result = admin_service.manage_teacher_subject_assignment(
                                access_token,
                                action="assign",
                                teacher_id=selected_assignment_teacher,
                                class_id=selected_assignment_class,
                                subject_id=selected_assignment_subject,
                            )
                        st.success(result.get("message") or "Đã cập nhật phân công.")
                        st.rerun()
                    except AdminServiceError as exc:
                        st.error(str(exc))

                active_assignments = [
                    item for item in assignment_rows
                    if item.get("is_active") is True
                ]
                st.divider()
                st.markdown("#### Ngừng một phân công đang hoạt động")
                assignment_options = [str(x["id"]) for x in active_assignments]
                active_by_id = {str(x["id"]): x for x in active_assignments}
                if assignment_options:
                    selected_deactivate_id = st.selectbox(
                        "Chọn phân công cần ngừng",
                        options=assignment_options,
                        format_func=lambda value: (
                            f"{teacher_by_id.get(str(active_by_id[value].get('teacher_id')), {}).get('full_name', 'Không rõ giáo viên')} | "
                            f"{class_by_id.get(str(active_by_id[value].get('class_id')), {}).get('class_name', 'Không rõ lớp')} | "
                            f"{subject_by_id.get(str(active_by_id[value].get('subject_id')), {}).get('subject_name', 'Không rõ môn')}"
                        ),
                        key="deactivate_subject_assignment_choice",
                    )
                    selected_deactivate = active_by_id[selected_deactivate_id]
                    # Mỗi phân công có một trạng thái xác nhận riêng.
                    confirm_key = (
                        f"confirm_deactivate_subject_assignment_{selected_deactivate_id}"
                    )

                    # Tự động bỏ xác nhận khi chuyển sang phân công khác.
                    previous_selection_key = "previous_deactivate_subject_assignment_id"

                    if st.session_state.get(previous_selection_key) != selected_deactivate_id:
                        st.session_state[confirm_key] = False
                        st.session_state[previous_selection_key] = selected_deactivate_id

                    confirm_deactivate = st.checkbox(
                        "Tôi xác nhận ngừng phân công đã chọn.",
                        key=confirm_key,
                    )
                    if st.button(
                        "⏹️ Ngừng phân công",
                        disabled=not confirm_deactivate,
                        use_container_width=True,
                        key="deactivate_subject_assignment_button",
                    ):
                        try:
                            with st.spinner("Đang ngừng phân công..."):
                                result = admin_service.manage_teacher_subject_assignment(
                                    access_token,
                                    action="deactivate",
                                    teacher_id=str(selected_deactivate["teacher_id"]),
                                    class_id=str(selected_deactivate["class_id"]),
                                    subject_id=str(selected_deactivate["subject_id"]),
                                )
                            st.success(result.get("message") or "Đã ngừng phân công.")
                            # Đặt lại lựa chọn trước đó để tránh giữ xác nhận cũ.
                            st.session_state[previous_selection_key] = None
                            st.rerun()
                        except AdminServiceError as exc:
                            st.error(str(exc))
                else:
                    st.info("Năm học này chưa có phân công giáo viên bộ môn đang hoạt động.")

            with tab_excel:
                st.markdown("#### Cấu trúc tệp Excel")
                st.write(
                    "Tệp gồm đúng ba cột dữ liệu: **Email giáo viên**, **Lớp**, **Mã môn**. "
                    "Mỗi dòng tương ứng một phân công. Ví dụ mã môn: TOAN, NGUVAN, TIENGANH, TINHOC."
                )
                from io import BytesIO
                import openpyxl
                template_buffer = BytesIO()
                template_workbook = openpyxl.Workbook()
                template_sheet = template_workbook.active
                template_sheet.title = "PhanCong"
                template_sheet.append(["Email giáo viên", "Lớp", "Mã môn"])
                template_sheet.append(["giaovien@truong.edu.vn", "10A1", "TOAN"])
                template_sheet.append(["giaovien@truong.edu.vn", "10A2", "TOAN"])
                template_workbook.save(template_buffer)
                template_workbook.close()
                st.download_button(
                    "⬇️ Tải tệp Excel mẫu",
                    data=template_buffer.getvalue(),
                    file_name="Mau_phan_cong_giao_vien.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                )

                uploaded_assignment_file = st.file_uploader(
                    "Chọn tệp Excel phân công giáo viên",
                    type=["xlsx"],
                    key="teacher_assignment_excel_upload",
                )
                if uploaded_assignment_file is not None:
                    import hashlib
                    assignment_file_hash = hashlib.sha256(
                        uploaded_assignment_file.getvalue()
                    ).hexdigest()
                    previous_hash = st.session_state.get("teacher_assignment_file_hash")
                    if assignment_file_hash != previous_hash:
                        st.session_state["teacher_assignment_file_hash"] = assignment_file_hash
                        st.session_state.pop("teacher_assignment_validation", None)
                        st.session_state.pop("teacher_assignment_validation_hash", None)

                    if st.button(
                        "🔍 Kiểm tra và xem trước phân công",
                        key="validate_teacher_assignment_excel",
                        use_container_width=True,
                    ):
                        # Xóa kết quả xem trước cũ trước mỗi lần kiểm tra mới.
                        previous_validation_hash = st.session_state.get(
                            "teacher_assignment_validation_hash"
                        )

                        st.session_state.pop(
                            "teacher_assignment_validation", None
                        )
                        st.session_state.pop(
                            "teacher_assignment_validation_hash", None
                        )

                        if previous_validation_hash:
                            st.session_state.pop(
                                f"confirm_teacher_assignment_bulk_{previous_validation_hash}",
                                None,
                            )
                        try:
                            with st.spinner("Đang đọc Excel và đối chiếu dữ liệu Supabase..."):
                                uploaded_assignment_file.seek(0)
                                raw_assignment_rows = admin_service.read_teacher_assignment_excel(
                                    uploaded_assignment_file
                                )
                                validation = admin_service.validate_teacher_assignment_rows(
                                    access_token,
                                    academic_year_id=str(assignment_year["id"]),
                                    rows=raw_assignment_rows,
                                )
                            st.session_state[f"confirm_teacher_assignment_bulk_{assignment_file_hash}"] = False
                            st.session_state["teacher_assignment_validation"] = validation
                            st.session_state["teacher_assignment_validation_hash"] = assignment_file_hash
                        except AdminServiceError as exc:
                            st.error(str(exc))
                else:
                    # Xóa trạng thái xem trước khi người dùng bỏ tệp Excel.
                    previous_file_hash = st.session_state.pop(
                        "teacher_assignment_file_hash",
                        None,
                    )
                    previous_validation_hash = st.session_state.pop(
                        "teacher_assignment_validation_hash",
                        None,
                    )

                    st.session_state.pop(
                        "teacher_assignment_validation",
                        None,
                    )

                    # Xóa trạng thái xác nhận của các bản xem trước cũ.
                    for stale_hash in (
                        previous_file_hash,
                        previous_validation_hash,
                    ):
                        if isinstance(stale_hash, str) and stale_hash:
                            st.session_state.pop(
                                f"confirm_teacher_assignment_bulk_{stale_hash}",
                                None,
                            )

                validation = st.session_state.get("teacher_assignment_validation")
                validation_hash = st.session_state.get("teacher_assignment_validation_hash")

                current_file_hash = st.session_state.get("teacher_assignment_file_hash")
                current_year_id = str(assignment_year.get("id") or "")

                validation_year = (
                    validation.get("academic_year")
                    if isinstance(validation, dict)
                    else None
                )
                validation_year_id = (
                    str(validation_year.get("id") or "")
                    if isinstance(validation_year, dict)
                    else ""
                )

                # Hủy kết quả xem trước nếu năm học đã thay đổi.
                if (
                    validation
                    and validation_hash == current_file_hash
                    and validation_year_id != current_year_id
                ):
                    st.warning(
                        "Năm học đã thay đổi kể từ khi kiểm tra tệp Excel. "
                        "Kết quả xem trước cũ đã bị hủy. Hãy kiểm tra lại tệp trước khi xác nhận."
                    )
                    st.session_state.pop("teacher_assignment_validation", None)
                    st.session_state.pop("teacher_assignment_validation_hash", None)
                    st.session_state.pop(
                        f"confirm_teacher_assignment_bulk_{validation_hash}",
                        None,
                    )
                    validation = None

                if (
                    validation
                    and validation_hash == current_file_hash
                    and validation_year_id == current_year_id
                ):
                    m1, m2, m3 = st.columns(3)
                    m1.metric("Tổng dòng", validation["total_rows"])
                    m2.metric("Hợp lệ", validation["valid_rows"])
                    m3.metric("Có lỗi", validation["error_rows"])
                    st.dataframe(
                        [
                            {
                                "Dòng Excel": item["row_number"],
                                "Email giáo viên": item["teacher_email"],
                                "Họ tên": item["teacher_name"],
                                "Lớp": item["class_name"],
                                "Mã môn": item["subject_code"],
                                "Môn học": item["subject_name"],
                                "Kết quả": item["status"],
                                "Lỗi": "; ".join(item["errors"]),
                            }
                            for item in validation["rows"]
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )
                    if validation["can_commit"]:
                        st.success("Tất cả dòng đều hợp lệ. Chưa có dữ liệu nào được ghi.")
                        confirm_bulk_assignment = st.checkbox(
                            f"Tôi xác nhận thực hiện {validation['valid_rows']} phân công cho năm học {assignment_year.get('year_code')}.",
                            key=f"confirm_teacher_assignment_bulk_{validation_hash}",
                        )
                        if st.button(
                            "🚀 XÁC NHẬN PHÂN CÔNG HÀNG LOẠT",
                            type="primary",
                            disabled=not confirm_bulk_assignment,
                            use_container_width=True,
                            key=f"commit_teacher_assignment_bulk_{validation_hash}",
                        ):
                            try:
                                with st.spinner("Đang thực hiện phân công trong một giao dịch..."):
                                    result = admin_service.commit_teacher_assignment_rows(
                                        access_token,
                                        academic_year_id=str(assignment_year["id"]),
                                        assignments=validation["payload"],
                                    )
                                st.session_state.pop("teacher_assignment_validation", None)
                                st.session_state.pop("teacher_assignment_validation_hash", None)
                                st.success(
                                    f"Đã xử lý {result.get('total_rows', validation['valid_rows'])} dòng phân công thành công."
                                )
                                st.rerun()
                            except AdminServiceError as exc:
                                st.error(str(exc))
                    else:
                        st.warning(
                            "Còn dòng lỗi nên hệ thống không cho phép ghi dữ liệu. "
                            "Hãy sửa tệp Excel rồi tải lên và kiểm tra lại."
                        )

            with tab_current:
                st.markdown("#### Phân công giáo viên bộ môn trong năm học")
                display_rows = []
                for item in assignment_rows:
                    teacher = teacher_by_id.get(str(item.get("teacher_id")), {})
                    class_item = class_by_id.get(str(item.get("class_id")), {})
                    subject_item = subject_by_id.get(str(item.get("subject_id")), {})
                    display_rows.append({
                        "Giáo viên": teacher.get("full_name") or teacher.get("email") or "Không rõ",
                        "Email": teacher.get("email", ""),
                        "Lớp": class_item.get("class_name", "Không rõ"),
                        "Môn học": subject_item.get("subject_name", "Không rõ"),
                        "Mã môn": subject_item.get("subject_code", ""),
                        "Vai trò": item.get("assignment_role"),
                        "Trạng thái": "Đang hoạt động" if item.get("is_active") is True else "Đã ngừng",
                    })
                if display_rows:
                    st.dataframe(display_rows, use_container_width=True, hide_index=True)
                    st.caption(
                        f"Tổng {len(display_rows)} bản ghi; "
                        f"{sum(1 for x in display_rows if x['Trạng thái'] == 'Đang hoạt động')} đang hoạt động."
                    )
                else:
                    st.info("Chưa có bản ghi phân công giáo viên bộ môn trong năm học này.")

        except AdminServiceError as exc:
            st.error(str(exc))




    with st.expander("➕ TẠO TÀI KHOẢN GIÁO VIÊN"):
        try:
            active_subjects = admin_service.get_active_subjects()

            subject_options = sorted(
                [
                    subject["subject_name"]
                    for subject in active_subjects.values()
                ],
                key=str.casefold,
            )

        except AdminServiceError as exc:
            active_subjects = {}
            subject_options = []
            st.error(
                f"Không thể tải danh sách môn học: {exc}"
            )

        if not subject_options:
            st.warning(
                "Không có môn học đang hoạt động. "
                "Không thể tạo tài khoản giáo viên."
            )
        else:
            subject_id_by_name = {
                subject["subject_name"]: subject["id"]
                for subject in active_subjects.values()
            }

            with st.form("create_teacher_account_form"):
                new_teacher_name = st.text_input(
                    "Họ và tên giáo viên",
                    placeholder="Nhập họ và tên",
                )

                new_teacher_email = st.text_input(
                    "Địa chỉ email",
                    placeholder="Nhập email của giáo viên",
                )

                new_teacher_phone = st.text_input(
                    "Số điện thoại",
                    placeholder="Nhập số điện thoại (không bắt buộc)",
                )

                selected_subject_name = st.selectbox(
                    "Môn giảng dạy chính",
                    options=subject_options,
                    index=None,
                    placeholder="Chọn môn giảng dạy chính",
                )

                submitted_create_teacher = st.form_submit_button(
                    "Tạo tài khoản và gửi email mời",
                    use_container_width=True,
                )

            if submitted_create_teacher:
                if not selected_subject_name:
                    st.error("Vui lòng chọn môn giảng dạy chính.")
                else:
                    try:
                        with st.spinner(
                            "Đang tạo tài khoản và gửi email mời..."
                        ):
                            admin_service.create_teacher_account(
                                access_token,
                                new_teacher_name,
                                new_teacher_email,
                                phone_number=new_teacher_phone,
                                main_subject_id=subject_id_by_name[
                                    selected_subject_name
                                ],
                            )

                        st.success(
                            "Đã tạo tài khoản giáo viên và gửi email mời thành công."
                        )
                        st.rerun()

                    except AdminServiceError as exc:
                        st.error(str(exc))

    # --------------------------------------------------
    # NHẬP DANH SÁCH GIÁO VIÊN TỪ EXCEL
    # --------------------------------------------------

    with st.expander("📥 NHẬP DANH SÁCH GIÁO VIÊN TỪ EXCEL"):
        if "teacher_import_confirmed" not in st.session_state:
            st.session_state["teacher_import_confirmed"] = False

        if "teacher_import_execution_results" not in st.session_state:
            st.session_state["teacher_import_execution_results"] = None
        if "teacher_import_execute_requested" not in st.session_state:
            st.session_state["teacher_import_execute_requested"] = False

        if "teacher_import_results" not in st.session_state:
            st.session_state["teacher_import_results"] = None
        st.write(
            "Tải tệp Excel danh sách giáo viên lên để kiểm tra "
            "thông tin trước khi tạo tài khoản."
        )

        st.info(
            "Hệ thống chỉ sử dụng họ tên, email, số điện thoại "
            "và môn dạy chính. Cột CCCD sẽ không được lưu."
        )

        uploaded_teacher_file = st.file_uploader(
            "Chọn tệp Excel danh sách giáo viên",
            type=["xlsx"],
            key="teacher_excel_upload",
        )

        if uploaded_teacher_file is not None:
            import hashlib

            current_file_hash = hashlib.sha256(
                uploaded_teacher_file.getvalue()
            ).hexdigest()

            previous_file_hash = st.session_state.get(
                "teacher_import_file_hash"
            )

            if current_file_hash != previous_file_hash:
                st.session_state["teacher_import_file_hash"] = current_file_hash
                st.session_state["teacher_import_confirmed"] = False
                st.session_state["teacher_import_results"] = None
                st.session_state["teacher_import_execution_results"] = None
                st.session_state["teacher_import_execute_requested"] = False
                st.session_state.pop(
                    "teacher_import_selected_batch_id",
                    None,
                )
                st.session_state.pop(
                    "teacher_import_last_selected_batch_id",
                    None,
                )

        if uploaded_teacher_file is not None:
            st.caption(
                "Tệp đã được tải lên. Chưa có tài khoản nào được tạo "
                "và chưa có email mời nào được gửi."
            )

            if st.button(
                "🔍 Kiểm tra danh sách giáo viên",
                key="validate_teacher_excel",
                use_container_width=True,
            ):
                st.session_state["teacher_import_confirmed"] = False
                st.session_state["teacher_import_execution_results"] = None
                st.session_state["teacher_import_results"] = None
                st.session_state.pop(
                    "teacher_import_selected_batch_id",
                    None,
                )
                st.session_state.pop(
                    "teacher_import_last_selected_batch_id",
                    None,
                )
                try:
                    with st.spinner(
                        "Đang đọc và kiểm tra danh sách giáo viên..."
                    ):
                        uploaded_teacher_file.seek(0)

                        teachers = admin_service.read_teacher_excel(
                            uploaded_teacher_file
                        )

                        validation_results = (
                            admin_service.validate_teacher_list(
                                access_token,
                                teachers,
                            )
                        )

                    st.session_state["teacher_import_results"] = (
                        validation_results
                    )

                    st.success(
                        "Đã kiểm tra danh sách giáo viên."
                    )

                except AdminServiceError as exc:
                    st.error(str(exc))
        validation_results = st.session_state.get(
            "teacher_import_results"
        )

        if validation_results is not None:
            total = len(validation_results)

            valid_count = sum(
                1 for item in validation_results
                if item["is_valid"]
            )

            invalid_count = total - valid_count


            # Tính mã SHA-256 từ dữ liệu giáo viên đã chuẩn hóa.
            import_hash = None
            matching_batches = []
            batch_lookup_ok = False

            if total > 0 and invalid_count == 0:
                try:
                    import_hash = (
                        admin_service.calculate_teacher_import_hash(
                            validation_results
                        )
                    )

                    # Tìm các đợt nhập đã lưu trên Supabase.
                    matching_batches = (
                        admin_service.list_teacher_invitation_batches(
                            access_token,
                            import_hash,
                        )
                    )
                    batch_lookup_ok = True

                except AdminServiceError as exc:
                    st.error(
                        f"Không thể tìm các đợt nhập đã lưu: {exc}"
                    )

            col1, col2, col3 = st.columns(3)

            col1.metric("Tổng số giáo viên", total)
            col2.metric("Hợp lệ", valid_count)
            col3.metric("Không hợp lệ", invalid_count)

            st.markdown("### 📋 Kết quả kiểm tra")

            st.dataframe(
                [
                    {
                        "Dòng Excel": item["row_number"],
                        "Họ và tên": item["full_name"],
                        "Email": item["email"],
                        "Số điện thoại": item["phone_number"],
                        "Môn dạy chính": item["main_subject"],
                        "Trạng thái": (
                            "Hợp lệ"
                            if item["is_valid"]
                            else "Không hợp lệ"
                        ),
                        "Lý do": "; ".join(item["errors"]),
                    }
                    for item in validation_results
                ],
                use_container_width=True,
                hide_index=True,
            )
            if invalid_count:
                st.warning(
                    f"Có {invalid_count} giáo viên cần kiểm tra "
                    "hoặc chỉnh sửa dữ liệu Excel."
                )

            elif not batch_lookup_ok or not import_hash:
                st.error(
                    "Không thể xác định các đợt nhập đã lưu. "
                    "Chưa cho phép tạo tài khoản để tránh tạo đợt trùng."
                )

            else:
                st.success(
                    "Tất cả giáo viên đều có dữ liệu hợp lệ."
                )

                st.markdown("### 👥 XEM TRƯỚC DANH SÁCH GIÁO VIÊN")

                preview_data = [
                    {
                        "STT": index + 1,
                        "Họ và tên": item["full_name"],
                        "Email": item["email"],
                        "Số điện thoại": item["phone_number"],
                        "Môn dạy chính": item["main_subject"],
                    }
                    for index, item in enumerate(validation_results)
                    if item["is_valid"]
                ]

                st.dataframe(
                    preview_data,
                    use_container_width=True,
                    hide_index=True,
                    height=500,
                )

                # Tạo danh sách các đợt nhập đã lưu.
                batch_by_id = {
                    str(batch["id"]): batch
                    for batch in matching_batches
                    if batch.get("id")
                }

                if batch_by_id:
                    batch_options = (
                        ["__select__", "__new__"]
                        + list(batch_by_id.keys())
                    )
                else:
                    batch_options = ["__new__"]

                def format_batch_option(batch_id):
                    if batch_id == "__select__":
                        return "— Chọn đợt nhập cần xử lý —"

                    if batch_id == "__new__":
                        return "➕ TẠO ĐỢT NHẬP MỚI"

                    batch = batch_by_id[batch_id]

                    return (
                        f"{batch.get('status', 'unknown')} | "
                        f"{batch.get('created_at', '')} | "
                        f"{batch_id}"
                    )

                st.markdown("### 📁 CHỌN ĐỢT NHẬP")

                selected_batch_id = st.selectbox(
                    "Đợt nhập giáo viên",
                    options=batch_options,
                    index=0,
                    format_func=format_batch_option,
                    key="teacher_import_selected_batch_id",
                )

                # Khi thay đổi đợt, phải xác nhận lại.
                previous_selection = st.session_state.get(
                    "teacher_import_last_selected_batch_id"
                )

                if previous_selection != selected_batch_id:
                    st.session_state[
                        "teacher_import_confirmed"
                    ] = False

                    st.session_state[
                        "teacher_import_execute_requested"
                    ] = False

                    st.session_state[
                        "teacher_import_execution_results"
                    ] = None

                    st.session_state[
                        "teacher_import_last_selected_batch_id"
                    ] = selected_batch_id

                selected_batch_status = None
                selected_batch_loaded = True
                persisted_results = None

                # Đọc thông tin đợt cũ từ Supabase.
                if selected_batch_id not in (
                    "__select__",
                    "__new__",
                ):
                    try:
                        persisted = (
                            admin_service.get_teacher_invitation_batch(
                                access_token,
                                selected_batch_id,
                            )
                        )

                        batch_info = persisted["batch"]
                        persisted_requests = persisted["requests"]

                        selected_batch_status = str(
                            batch_info.get("status") or ""
                        )

                        st.info(
                            f"Mã đợt: {selected_batch_id}\n\n"
                            f"Trạng thái: {selected_batch_status}\n\n"
                            f"Tổng số dòng: "
                            f"{batch_info.get('total_rows', 0)}"
                        )

                        request_map = {}

                        for request in persisted_requests:
                            try:
                                key = (
                                    int(request.get("row_number")),
                                    str(
                                        request.get("email") or ""
                                    ).strip().lower(),
                                )
                            except (TypeError, ValueError):
                                continue

                            request_map[key] = request

                        # Hiển thị trạng thái đã lưu của từng yêu cầu.
                        st.markdown("#### Trạng thái yêu cầu đã lưu")

                        st.dataframe(
                            [
                                {
                                    "Dòng Excel": request.get(
                                        "row_number"
                                    ),
                                    "Email": request.get("email"),
                                    "Trạng thái": request.get("status"),
                                    "Số lần xử lý": request.get(
                                        "attempt_count"
                                    ),
                                    "Lỗi gần nhất": request.get(
                                        "last_error"
                                    ),
                                }
                                for request in persisted_requests
                            ],
                            use_container_width=True,
                            hide_index=True,
                        )

                        if selected_batch_status == "completed":
                            persisted_results = []

                            for teacher in validation_results:
                                if not teacher.get("is_valid"):
                                    continue

                                key = (
                                    int(teacher["row_number"]),
                                    str(teacher["email"]).strip().lower(),
                                )

                                request = request_map.get(key)

                                if request is None:
                                    result_status = "skipped"
                                    user_id = None
                                    message = (
                                        "Không tìm thấy yêu cầu trong "
                                        "đợt nhập đã lưu."
                                    )

                                elif (
                                    request.get("status") == "completed"
                                    and request.get("auth_user_id")
                                ):
                                    result_status = "success"
                                    user_id = request["auth_user_id"]
                                    message = (
                                        "Đã hoàn tất trước đó. "
                                        "Không gửi lại email mời."
                                    )

                                elif request.get("status") == "failed":
                                    result_status = "failed"
                                    user_id = request.get("auth_user_id")
                                    message = (
                                        request.get("last_error")
                                        or "Yêu cầu đã thất bại."
                                    )

                                else:
                                    result_status = "skipped"
                                    user_id = request.get("auth_user_id")
                                    message = (
                                        "Đợt được đánh dấu completed nhưng "
                                        "yêu cầu cần được kiểm tra thủ công. "
                                        "Không gửi lại email."
                                    )

                                persisted_results.append(
                                    {
                                        "row_number": teacher["row_number"],
                                        "full_name": teacher["full_name"],
                                        "email": teacher["email"],
                                        "status": result_status,
                                        "user_id": user_id,
                                        "message": message,
                                    }
                                )

                    except AdminServiceError as exc:
                        selected_batch_loaded = False
                        st.error(
                            f"Không thể đọc đợt nhập đã chọn: {exc}"
                        )

                # Không cho phép xử lý lại đợt completed.
                if selected_batch_status == "completed":
                    st.success(
                        "Đợt nhập này đã hoàn tất. "
                        "Hệ thống chỉ hiển thị kết quả đã lưu, "
                        "không tạo lại tài khoản và không gửi lại email."
                    )

                    st.session_state[
                        "teacher_import_execute_requested"
                    ] = False

                    results_to_display = persisted_results

                elif selected_batch_id == "__select__":
                    st.info(
                        "Vui lòng chọn một đợt nhập cũ hoặc chọn "
                        "TẠO ĐỢT NHẬP MỚI."
                    )

                    results_to_display = None

                elif not selected_batch_loaded:
                    results_to_display = None

                else:
                    results_to_display = st.session_state.get(
                        "teacher_import_execution_results"
                    )

                    if results_to_display is None:
                        st.warning(
                            "Khi xác nhận, hệ thống sẽ xử lý các yêu cầu "
                            "của đợt nhập đã chọn. Các yêu cầu đã hoàn tất "
                            "sẽ không được gửi lại email."
                        )

                        st.checkbox(
                            "Tôi đã kiểm tra danh sách và đồng ý "
                            "tạo hoặc tiếp tục xử lý tài khoản, "
                            "gửi email mời cho các yêu cầu cần xử lý.",
                            key="teacher_import_confirmed",
                        )

                        if st.button(
                            "🚀 XÁC NHẬN TÀI KHOẢN VÀ GỬI EMAIL MỜI",
                            key="execute_teacher_bulk_import",
                            type="primary",
                            use_container_width=True,
                            disabled=not st.session_state[
                                "teacher_import_confirmed"
                            ],
                        ):
                            st.session_state[
                                "teacher_import_execute_requested"
                            ] = True
                            st.rerun()

                        if st.session_state.get(
                            "teacher_import_execute_requested"
                        ):
                            st.session_state[
                                "teacher_import_execute_requested"
                            ] = False

                            try:
                                selected_batch_arg = (
                                    None
                                    if selected_batch_id == "__new__"
                                    else selected_batch_id
                                )

                                with st.spinner(
                                    "Đang xử lý đợt nhập giáo viên. "
                                    "Vui lòng chờ..."
                                ):
                                    execution_results = (
                                        admin_service.create_teacher_accounts_bulk(
                                            access_token,
                                            validation_results,
                                            file_hash=import_hash,
                                            batch_id=selected_batch_arg,
                                        )
                                    )

                                st.session_state[
                                    "teacher_import_execution_results"
                                ] = execution_results

                                st.success(
                                    "Đã hoàn tất quá trình xử lý yêu cầu."
                                )

                                st.rerun()

                            except AdminServiceError as exc:
                                st.error(str(exc))

                            except Exception:
                                st.error(
                                    "Đã xảy ra lỗi ngoài dự kiến. "
                                    "Yêu cầu có thể đã được lưu trên Supabase. "
                                    "Hãy kiểm tra lại đợt nhập trước khi "
                                    "thực hiện thao tác tiếp theo."
                                )
                # Đối soát Auth riêng biệt, không gửi email mời.
                st.divider()
                st.warning(
                    "Chế độ này chỉ kiểm tra tài khoản Supabase Auth "
                    "của đợt nhập đã tồn tại. Hệ thống không gửi email "
                    "mời và không tạo đợt nhập mới."
                )

                # Xác nhận riêng cho từng batch.
                reconcile_confirm_key = (
                    f"teacher_import_reconcile_confirmed_{selected_batch_id}"
                )

                st.checkbox(
                    "Tôi xác nhận chỉ thực hiện đối soát Auth, "
                    "không gửi email mời.",
                    key=reconcile_confirm_key,
                )

                if st.button(
                    "🔎 ĐỐI SOÁT AUTH – KHÔNG GỬI EMAIL MỜI",
                    key="reconcile_teacher_bulk_import",
                    use_container_width=True,
                    disabled=(
                        selected_batch_id in ("__new__", "__select__")
                        or selected_batch_status == "completed"
                        or not selected_batch_loaded
                        or not st.session_state.get(
                            reconcile_confirm_key, False
                        )
                    ),
                ):
                    st.session_state[
                        "teacher_import_reconcile_execute_requested"
                    ] = True
                    st.rerun()

                if st.session_state.get(
                    "teacher_import_reconcile_execute_requested"
                ):
                    st.session_state[
                        "teacher_import_reconcile_execute_requested"
                    ] = False

                    try:
                        if selected_batch_id in ("__new__", "__select__"):
                            raise AdminServiceError(
                                "Chế độ đối soát chỉ áp dụng cho "
                                "đợt nhập đã tồn tại."
                            )

                        with st.spinner(
                            "Đang đối soát tài khoản Supabase Auth. "
                            "Không gửi email mời..."
                        ):
                            execution_results = (
                                admin_service.create_teacher_accounts_bulk(
                                    access_token,
                                    validation_results,
                                    file_hash=import_hash,
                                    batch_id=selected_batch_id,
                                    reconcile_only=True,
                                )
                            )

                        st.session_state[
                            "teacher_import_execution_results"
                        ] = execution_results

                        st.success(
                            "Đã hoàn tất lượt đối soát Auth. "
                            "Không gửi email mời."
                        )
                        st.rerun()

                    except AdminServiceError as exc:
                        st.error(str(exc))

                    except Exception as exc:
                        st.error(
                            "Đã xảy ra lỗi trong quá trình đối soát. "
                            "Chi tiết kỹ thuật được hiển thị bên dưới."
                        )
                        st.exception(exc)
                # Hiển thị kết quả xử lý hoặc kết quả đã lưu.
                if results_to_display is not None:
                    st.divider()

                    st.markdown("### 📊 KẾT QUẢ TẠO TÀI KHOẢN")

                    success_count = sum(
                        1
                        for item in results_to_display
                        if item["status"] == "success"
                    )

                    failed_count = sum(
                        1
                        for item in results_to_display
                        if item["status"] == "failed"
                    )

                    skipped_count = (
                        len(results_to_display)
                        - success_count
                        - failed_count
                    )

                    col1, col2, col3 = st.columns(3)

                    col1.metric("Thành công", success_count)
                    col2.metric("Thất bại", failed_count)
                    col3.metric("Cần bỏ qua/kiểm tra", skipped_count)

                    st.dataframe(
                        [
                            {
                                "Dòng Excel": item["row_number"],
                                "Họ và tên": item["full_name"],
                                "Email": item["email"],
                                "Trạng thái": {
                                    "success": "Thành công",
                                    "failed": "Thất bại",
                                    "skipped": "Đã bỏ qua / Kiểm tra",
                                }.get(
                                    item["status"],
                                    item["status"],
                                ),
                                "Thông báo": item["message"],
                            }
                            for item in results_to_display
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )
    try:
        users = admin_service.list_users(access_token)


        if users:
            st.write(f"**Tổng số tài khoản:** {len(users)}")
            st.dataframe(
                [
                    {
                        "Họ và tên": user.full_name,
                        "Email": user.email,
                        "Số điện thoại": user.phone_number,
                        "Vai trò": (
                            "Quản trị viên kiêm giáo viên"
                            if user.role == "admin"
                            and getattr(user, "is_teacher", False)
                            else "Quản trị viên"
                            if user.role == "admin"
                            else "Giáo viên"
                            if user.role == "teacher"
                            else user.role
                        ),
                        "Trạng thái": (
                            "Đang hoạt động"
                            if user.is_active
                            else "Đã vô hiệu hóa"
                        ),
                    }
                    for user in users
                ],
                use_container_width=True,
                hide_index=True,
            )
            
            st.markdown("### 🔄 Thay đổi trạng thái tài khoản giáo viên")
            teacher_users = [
                user for user in users
                if user.role == "teacher"
            ]

            if teacher_users:
                selected_status_user = st.selectbox(
                    "Chọn giáo viên:",
                    options=teacher_users,
                    format_func=lambda user: (
                        f"{user.full_name or user.email} "
                        f"({user.email}) - "
                        f"{'Đang hoạt động' if user.is_active else 'Đã vô hiệu hóa'}"
                    ),
                    key="status_target_user",
                )

                new_status = not selected_status_user.is_active

                status_text = (
                    "kích hoạt"
                    if new_status
                    else "vô hiệu hóa"
                )

                st.info(
                    f"Tài khoản được chọn hiện đang "
                    f"{'hoạt động' if selected_status_user.is_active else 'bị vô hiệu hóa'}. "
                    f"Thao tác tiếp theo sẽ {status_text} tài khoản này."
                )

                confirm_status_change = st.checkbox(
                    f"Tôi xác nhận {status_text} tài khoản "
                    f"{selected_status_user.email}.",
                    key="confirm_teacher_status_change",
                )

                if st.button(
                    "Cập nhật trạng thái tài khoản",
                    disabled=not confirm_status_change,
                    use_container_width=True,
                ):
                    try:
                        with st.spinner("Đang cập nhật trạng thái tài khoản..."):
                            admin_service.update_teacher_status(
                                access_token,
                                selected_status_user.user_id,
                                new_status,
                            )

                        st.session_state[
                            "confirm_teacher_status_change"
                        ] = False

                        st.success(
                            f"Đã {status_text} tài khoản "
                            f"{selected_status_user.email} thành công."
                        )

                        st.rerun()

                    except AdminServiceError as exc:
                        st.error(str(exc))
            else:
                st.info("Chưa có tài khoản giáo viên nào.")

            # --------------------------------------------------
            # CHỈNH SỬA THÔNG TIN GIÁO VIÊN
            # --------------------------------------------------

            st.markdown("### ✏️ Chỉnh sửa thông tin giáo viên")
            
            if st.session_state.get("teacher_info_updated"):
                st.success(
                    st.session_state.pop("teacher_info_updated")
                )

            if teacher_users:
                selected_edit_user = st.selectbox(
                    "Chọn giáo viên cần chỉnh sửa:",
                    options=teacher_users,
                    format_func=lambda user: (
                        f"{user.full_name or user.email} ({user.email})"
                    ),
                    key="edit_target_user",
                )

                with st.form("edit_teacher_info_form"):
                    edit_full_name = st.text_input(
                        "Họ và tên:",
                        value=selected_edit_user.full_name,
                    )

                    edit_email = st.text_input(
                        "Email:",
                        value=selected_edit_user.email,
                    )

                    edit_phone_number = st.text_input(
                        "Số điện thoại:",
                        value=selected_edit_user.phone_number,
                    )

                    submitted_edit = st.form_submit_button(
                        "💾 Lưu thông tin giáo viên",
                        use_container_width=True,
                    )

                if submitted_edit:
                    try:
                        with st.spinner("Đang cập nhật thông tin giáo viên..."):
                            admin_service.update_teacher_info(
                                access_token,
                                selected_edit_user.user_id,
                                edit_full_name,
                                edit_email,
                                edit_phone_number,
                            )

                        st.session_state["teacher_info_updated"] = (
                            "Đã cập nhật thông tin giáo viên thành công."
                        )

                        st.rerun()

                    except AdminServiceError as exc:
                        st.error(str(exc))

            def send_password_recovery():
                selected_user = st.session_state.get(
                    "recovery_target_user"
                )

                if selected_user is None:
                    st.session_state["password_recovery_error"] = (
                        "Vui lòng chọn tài khoản cần khôi phục mật khẩu."
                    )
                    return

                try:
                    with st.spinner("Đang gửi email khôi phục mật khẩu..."):
                        admin_service.send_recovery_email(
                            access_token,
                            selected_user.user_id,
                        )

                    st.session_state["password_recovery_message"] = (
                        f"Đã gửi yêu cầu khôi phục mật khẩu đến "
                        f"{selected_user.email}."
                    )
                    st.session_state["confirm_password_recovery"] = False

                except AdminServiceError as exc:
                    st.session_state["password_recovery_error"] = str(exc)
            
            active_users = [            
                user for user in users
                if user.is_active
            ]

            if active_users:
                selected_user = st.selectbox(
                    "Chọn tài khoản cần khôi phục mật khẩu:",
                    options=active_users,
                    format_func=lambda user: (
                        f"{user.full_name or user.email} "
                        f"({user.email})"
                    ),
                    key="recovery_target_user",
                )
                st.warning(
                    "Hệ thống sẽ gửi email khôi phục mật khẩu đến "
                    "địa chỉ email của tài khoản được chọn."
                )

                confirm_recovery = st.checkbox(
                    "Tôi xác nhận gửi email khôi phục mật khẩu "
                    "cho tài khoản này.",
                    key="confirm_password_recovery",
                )

                st.button(
                    "📧 Gửi email khôi phục mật khẩu",
                    disabled=not confirm_recovery,
                    use_container_width=True,
                    on_click=send_password_recovery,
                )

                if st.session_state.get("password_recovery_message"):
                    st.success(
                        st.session_state.pop("password_recovery_message")
                    )

                if st.session_state.get("password_recovery_error"):
                    st.error(
                        st.session_state.pop("password_recovery_error")
                    )
            else:
                st.warning(
                    "Không có tài khoản đang hoạt động."
                )
        else:
            st.info("Chưa có tài khoản nào trong hệ thống.")

    except AdminServiceError as exc:
        st.error(str(exc))

# --------------------------------------------------
# 8.3. GIAO DIỆN GIÁO VIÊN
# --------------------------------------------------

if is_teacher_user:
    st.divider()
    st.subheader("👨‍🏫 KHÔNG GIAN GIÁO VIÊN")

    st.caption(
        "Xem các lớp được phân công giảng dạy hoặc chủ nhiệm "
        "và danh sách học sinh thuộc các lớp đó."
    )

    try:
        # Lấy danh sách năm học đang hoạt động.
        academic_years = (
            admin_service.get_active_academic_years_for_teacher(
                access_token
            )
        )

        if not academic_years:
            st.warning("Hiện chưa có năm học đang hoạt động.")

        else:
            year_by_id = {
                str(year["id"]): year
                for year in academic_years
                if year.get("id")
            }

            year_ids = list(year_by_id.keys())

            selected_year_id = st.selectbox(
                "Chọn năm học",
                options=year_ids,
                format_func=lambda year_id: (
                    year_by_id[year_id].get("display_name")
                    or year_by_id[year_id].get("year_code")
                    or year_id
                ),
                key="teacher_roster_academic_year",
            )

            # Lấy danh sách lớp và học sinh theo quyền được phân công.
            with st.spinner("Đang tải danh sách lớp và học sinh..."):
                roster_data = (
                    admin_service.get_teacher_class_roster(
                        access_token,
                        selected_year_id,
                    )
                )

            classes = roster_data.get("classes", [])

            st.info(
                f"Năm học: **{roster_data.get('academic_year_name') or roster_data.get('academic_year_code')}**"
                f" | Số lớp được phân công: **{len(classes)}**"
            )

            if not classes:
                st.warning(
                    "Bạn chưa có phân công chủ nhiệm hoặc giảng dạy "
                    "trong năm học này."
                )

            else:
                class_by_id = {
                    str(item["class_id"]): item
                    for item in classes
                    if item.get("class_id")
                }

                class_ids = list(class_by_id.keys())

                selected_class_id = st.selectbox(
                    "Chọn lớp",
                    options=class_ids,
                    format_func=lambda class_id: (
                        class_by_id[class_id].get("class_name")
                        or class_id
                    ),
                    key=f"teacher_roster_class_{selected_year_id}",
                )

                selected_class = class_by_id[selected_class_id]
                students = selected_class.get("students", [])

                metric1, metric2, metric3 = st.columns(3)

                metric1.metric(
                    "Lớp",
                    selected_class.get("class_name", ""),
                )

                metric2.metric(
                    "Khối",
                    selected_class.get("grade_level", ""),
                )

                metric3.metric(
                    "Số học sinh",
                    selected_class.get("student_count", len(students)),
                )

                st.markdown("### 📋 DANH SÁCH HỌC SINH")

                if students:
                    st.dataframe(
                        [
                            {
                                "STT": index + 1,
                                "Mã học sinh": student["student_code"],
                                "Họ và tên": student["full_name"],
                            }
                            for index, student in enumerate(students)
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("Lớp hiện chưa có học sinh đang theo học.")

    except AdminServiceError as exc:
        st.error(str(exc))
        
# --------------------------------------------------
# 9. ĐĂNG XUẤT
# --------------------------------------------------

if st.button(
    "Đăng xuất",
    use_container_width=True,
):
    try:
        auth_service.sign_out(
            st.session_state.get("auth_access_token", "")
        )
        clear_auth_session()
        st.session_state["auth_notice"] = "Bạn đã đăng xuất thành công."
        st.rerun()

    except AuthServiceError as exc:
        # Luôn xóa phiên cục bộ ngay cả khi Supabase báo lỗi.
        clear_auth_session()
        st.session_state["auth_notice"] = (
            "Đã xóa phiên trên ứng dụng. "
            "Supabase chưa xác nhận đăng xuất: " + str(exc)
        )
        st.rerun()
