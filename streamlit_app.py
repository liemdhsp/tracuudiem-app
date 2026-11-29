
import time

import streamlit as st

from auth_service import AuthServiceError, SupabaseAuthService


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

# Xử lý liên kết khôi phục mật khẩu từ email
if "recovery_mode" not in st.session_state:
    st.session_state["recovery_mode"] = False

if "recovery_error" not in st.session_state:
    st.session_state["recovery_error"] = None

token_hash = st.query_params.get("token_hash")
recovery_type = st.query_params.get("type")

if (
    token_hash
    and recovery_type == "recovery"
    and not st.session_state["recovery_mode"]
):
    try:
        with st.spinner("Đang xác minh liên kết khôi phục mật khẩu..."):
            recovery_session = auth_service.verify_recovery_token(
                token_hash
            )

        save_auth_session(recovery_session)
        st.session_state["recovery_mode"] = True
        st.query_params.clear()

    except AuthServiceError as exc:
        st.session_state["recovery_error"] = str(exc)
        st.query_params.clear()

refresh_auth_if_needed(auth_service)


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
                st.session_state["auth_notice"] = (
                    "Đặt lại mật khẩu thành công. "
                    "Vui lòng đăng nhập bằng mật khẩu mới."
                )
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

        st.divider()

    with st.expander("Quên mật khẩu?"):
        st.write(
            "Nhập email tài khoản để nhận liên kết đặt lại mật khẩu."
        )

        with st.form("forgot_password_form"):
            recovery_email = st.text_input(
                "Email khôi phục",
                placeholder="Nhập email tài khoản",
            )

            recovery_submitted = st.form_submit_button(
                "Gửi email khôi phục",
                use_container_width=True,
            )

        if recovery_submitted:
            if not recovery_email.strip():
                st.error("Vui lòng nhập email.")
            else:
                try:
                    with st.spinner("Đang gửi email khôi phục..."):
                        auth_service.send_password_recovery(
                            recovery_email
                        )

                    st.success(
                        "Nếu email thuộc tài khoản hợp lệ, "
                        "hệ thống sẽ gửi hướng dẫn khôi phục mật khẩu. "
                        "Vui lòng kiểm tra hộp thư và thư mục Spam."
                    )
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