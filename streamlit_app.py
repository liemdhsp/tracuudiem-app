
import time

import streamlit as st

from auth_service import AuthServiceError, SupabaseAuthService
from admin_service import AdminService, AdminServiceError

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

    if not access_token:
        return

    # Làm mới trước khi access token hết hạn 60 giây.
    if isinstance(expires_at, int) and expires_at <= int(time.time()) + 60:
        try:
            new_session = auth_service.refresh_session(refresh_token)
            save_auth_session(new_session)

        except AuthServiceError:
            clear_auth_session()
            st.session_state["auth_notice"] = (
                "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
            )


# --------------------------------------------------
# 5. KHỞI TẠO AUTH SERVICE
# --------------------------------------------------

try:
    auth_service = get_auth_service()
except AuthServiceError as exc:
    st.error(str(exc))
    st.stop()

try:
    admin_service = get_admin_service(auth_service)
except AdminServiceError as exc:
    st.error(str(exc))
    st.stop()

# Xử lý liên kết khôi phục mật khẩu từ email
if "recovery_mode" not in st.session_state:
    st.session_state["recovery_mode"] = False

if "recovery_error" not in st.session_state:
    st.session_state["recovery_error"] = None

token_hash = st.query_params.get("token_hash")
recovery_type = st.query_params.get("type")


if (
    token_hash
    and recovery_type in {"recovery", "invite"}
    and not st.session_state["recovery_mode"]
):
    try:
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

refresh_auth_if_needed(auth_service)
access_token = st.session_state.get("auth_access_token")

if access_token and not st.session_state.get("recovery_mode"):
    try:
        admin_service.verify_active_user(access_token)

    except AdminServiceError as exc:
        clear_auth_session()
        st.session_state["auth_notice"] = str(exc)
        st.rerun()

# --------------------------------------------------
# 6. HIỂN THỊ THÔNG BÁO
# --------------------------------------------------

notice = st.session_state.pop("auth_notice", None)

if notice:
    st.info(notice)


# --------------------------------------------------
# 7. GIAO DIỆN ĐĂNG NHẬP
# --------------------------------------------------

# Giao diện đặt lại mật khẩu
if st.session_state.get("recovery_mode"):
    st.subheader("Đặt lại mật khẩu")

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
                        st.session_state.get("auth_access_token", ""),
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

    st.caption("© THPT Tân Châu")
    st.stop()

access_token = st.session_state.get("auth_access_token")

if not access_token:

    st.subheader("Đăng nhập hệ thống")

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
            with st.spinner("Đang xác thực tài khoản..."):
                session = auth_service.sign_in(email, password)

            save_auth_session(session)

            st.success("Đăng nhập thành công!")
            st.rerun()

        except AuthServiceError as exc:
            st.error(str(exc))

    st.caption("© THPT Tân Châu")
    st.stop()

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
# 8.1. KIỂM TRA QUYỀN QUẢN TRỊ
# --------------------------------------------------

is_admin = False

access_token = st.session_state.get("auth_access_token")

if access_token:
    try:
        admin_service.verify_admin(access_token)
        is_admin = True

    except AdminServiceError:
        is_admin = False

# --------------------------------------------------
# 8.2. GIAO DIỆN QUẢN TRỊ TÀI KHOẢN
# --------------------------------------------------

if is_admin:
    st.divider()

    st.subheader("🔐 QUẢN TRỊ TÀI KHOẢN")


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
                        "Vai trò": user.role,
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

                if st.button(
                    "📧 Gửi email khôi phục mật khẩu",
                    disabled=not confirm_recovery,
                    use_container_width=True,
                ):
                    try:
                        with st.spinner("Đang gửi email khôi phục mật khẩu..."):
                            admin_service.send_recovery_email(
                                access_token,
                                selected_user.user_id,
                            )

                        st.success(
                            f"Đã gửi yêu cầu khôi phục mật khẩu đến "
                            f"{selected_user.email}."
                        )

                        st.session_state[
                            "confirm_password_recovery"
                        ] = False

                    except AdminServiceError as exc:
                        st.error(str(exc))
            else:
                st.warning(
                    "Không có tài khoản đang hoạt động."
                )
        else:
            st.info("Chưa có tài khoản nào trong hệ thống.")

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