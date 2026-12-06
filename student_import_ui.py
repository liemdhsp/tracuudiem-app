"""Streamlit UI for importing the official 2026-2027 student list."""

from __future__ import annotations

import hashlib
from typing import Any

import streamlit as st

from admin_service import AdminServiceError


def render_student_import_admin(
    admin_service: Any,
    access_token: str,
) -> None:
    """Render the admin-only student import workflow inside the admin area."""

    with st.expander(
        "📥 NHẬP DANH SÁCH HỌC SINH NĂM HỌC 2026–2027",
        expanded=False,
    ):
        st.write(
            "Tải danh sách Excel chính thức để kiểm tra hồ sơ học sinh, "
            "đối chiếu 40 lớp và xem trước số bản ghi sẽ được thêm. "
            "Dữ liệu chỉ được ghi vào Supabase sau khi quản trị viên xác nhận."
        )
        st.info(
            "Hệ thống giữ nguyên hồ sơ học sinh đã tồn tại nếu mã, họ tên và ngày sinh khớp; "
            "không ghi đè dữ liệu cá nhân. Hồ sơ và ghi danh được ghi trong một giao dịch RPC."
        )

        uploaded_file = st.file_uploader(
            "Chọn tệp Excel danh sách học sinh",
            type=["xlsx"],
            key="student_2026_2027_excel_upload",
        )

        if uploaded_file is None:
            st.caption("Chưa chọn tệp Excel.")
            return

        file_bytes = uploaded_file.getvalue()
        file_hash = hashlib.sha256(file_bytes).hexdigest()
        preview_state_key = "student_import_2026_2027_preview"
        hash_state_key = "student_import_2026_2027_file_hash"
        result_state_key = "student_import_2026_2027_result"

        if st.session_state.get(hash_state_key) != file_hash:
            st.session_state[hash_state_key] = file_hash
            st.session_state.pop(preview_state_key, None)
            st.session_state.pop(result_state_key, None)

        if st.button(
            "🔍 KIỂM TRA TỆP VÀ XEM TRƯỚC DỮ LIỆU",
            key="validate_student_2026_2027_file",
            use_container_width=True,
        ):
            try:
                with st.spinner("Đang đọc Excel và đối chiếu với Supabase..."):
                    uploaded_file.seek(0)
                    source_rows = admin_service.read_student_excel(uploaded_file)
                    preview = admin_service.validate_student_list(
                        access_token,
                        source_rows,
                    )
                st.session_state[preview_state_key] = preview
                st.session_state.pop(result_state_key, None)
                st.success(
                    f"Đã đọc {preview.get('total_rows', 0):,} dòng học sinh "
                    "và hoàn tất bước kiểm tra trước nhập."
                )
            except AdminServiceError as exc:
                st.error(str(exc))
            except Exception:
                st.error(
                    "Không thể kiểm tra tệp học sinh. Chưa có dữ liệu nào được ghi vào Supabase."
                )

        preview = st.session_state.get(preview_state_key)
        if not isinstance(preview, dict):
            return

        st.divider()
        st.markdown("### 📊 KẾT QUẢ KIỂM TRA")
        metric_columns = st.columns(4)
        metric_columns[0].metric(
            "Tổng số học sinh",
            f"{int(preview.get('total_rows', 0)):,}",
        )
        metric_columns[1].metric(
            "Dòng hợp lệ",
            f"{int(preview.get('valid_rows', 0)):,}",
        )
        metric_columns[2].metric(
            "Dòng có lỗi",
            f"{int(preview.get('error_rows', 0)):,}",
        )
        metric_columns[3].metric(
            "Lớp đã đối chiếu",
            f"{int(preview.get('active_classes', 0)):,}/40",
        )

        for message in preview.get("global_errors") or []:
            st.error(str(message))

        invalid_rows = [
            row for row in preview.get("rows", [])
            if row.get("errors")
        ]
        if invalid_rows:
            st.warning(
                f"Có {len(invalid_rows)} dòng cần xử lý. "
                "Hệ thống chưa cho phép nhập dữ liệu khi còn lỗi."
            )
            st.dataframe(
                [
                    {
                        "Dòng Excel": row.get("row_number"),
                        "Mã học sinh": row.get("student_code"),
                        "Họ tên": row.get("full_name"),
                        "Lớp": row.get("class_name"),
                        "Lỗi": "; ".join(row.get("errors") or []),
                    }
                    for row in invalid_rows
                ],
                use_container_width=True,
                hide_index=True,
            )

        class_summary = preview.get("class_summary") or []
        if class_summary:
            st.markdown("### 🏫 ĐỐI CHIẾU SĨ SỐ 40 LỚP")
            st.dataframe(
                class_summary,
                use_container_width=True,
                hide_index=True,
            )

        all_rows = preview.get("rows") or []
        if all_rows:
            st.markdown("### 👥 XEM TRƯỚC DANH SÁCH HỌC SINH")
            st.caption("Hiển thị 30 dòng đầu; toàn bộ danh sách đã được kiểm tra.")
            st.dataframe(
                [
                    {
                        "Dòng Excel": row.get("row_number"),
                        "Mã học sinh": row.get("student_code"),
                        "Họ tên": row.get("full_name"),
                        "Ngày sinh": row.get("date_of_birth"),
                        "Lớp": row.get("class_name"),
                        "Giới tính": row.get("gender"),
                        "Thao tác": row.get("action"),
                    }
                    for row in all_rows[:30]
                ],
                use_container_width=True,
                hide_index=True,
            )

        if preview.get("can_import") is not True:
            st.warning(
                "Chưa đủ điều kiện nhập. Hãy sửa dữ liệu Excel hoặc xử lý các xung đột "
                "được liệt kê, sau đó tải lại và kiểm tra tệp."
            )
            return

        st.divider()
        st.markdown("### 🧾 SỐ LƯỢNG DỰ KIẾN SAU KHI NHẬP")
        counts = st.columns(4)
        counts[0].metric("Hồ sơ mới", f"{int(preview.get('new_students', 0)):,}")
        counts[1].metric("Hồ sơ giữ nguyên", f"{int(preview.get('existing_students', 0)):,}")
        counts[2].metric("Ghi danh mới", f"{int(preview.get('new_enrollments', 0)):,}")
        counts[3].metric("Ghi danh giữ nguyên", f"{int(preview.get('existing_enrollments', 0)):,}")

        saved_result = st.session_state.get(result_state_key)
        if isinstance(saved_result, dict) and saved_result.get("success") is True:
            st.success("Đợt nhập đã được Supabase xác nhận hoàn tất.")
            result_columns = st.columns(4)
            result_columns[0].metric("Tổng dòng", saved_result.get("total_rows", 0))
            result_columns[1].metric("Hồ sơ mới", saved_result.get("inserted_students", 0))
            result_columns[2].metric("Hồ sơ đã có", saved_result.get("existing_students", 0))
            result_columns[3].metric("Ghi danh mới", saved_result.get("inserted_enrollments", 0))
            st.info(
                "Không chạy lại thao tác trên cùng phiên tải tệp này. "
                "Có thể đối soát lại số lượng trong Supabase bằng các câu SQL kiểm tra."
            )
            return

        confirmation_key = f"confirm_student_import_2026_2027_{file_hash}"
        confirmed = st.checkbox(
            "Tôi đã kiểm tra danh sách, sĩ số 40 lớp và đồng ý nhập dữ liệu học sinh "
            "vào năm học 2026–2027.",
            key=confirmation_key,
        )

        if st.button(
            "🚀 XÁC NHẬN NHẬP  HỌC SINH VÀ GHI DANH",
            key=f"execute_student_import_2026_2027_{file_hash}",
            type="primary",
            use_container_width=True,
            disabled=not confirmed,
        ):
            try:
                with st.spinner(
                    "Đang kiểm tra lại dữ liệu và thực hiện giao dịch nhập học sinh..."
                ):
                    result = admin_service.import_students_2026_2027(
                        access_token,
                        preview.get("payload_rows") or [],
                    )
                st.session_state[result_state_key] = result
                st.success("Supabase đã xác nhận nhập học sinh và ghi danh thành công.")
                st.rerun()
            except AdminServiceError as exc:
                st.error(str(exc))
                st.warning(
                    "Nếu thông báo có đề cập lỗi kết nối hoặc trạng thái chưa xác định, "
                    "hãy đối soát dữ liệu trong Supabase trước khi thử lại."
                )
            except Exception:
                st.error(
                    "Có lỗi ngoài dự kiến khi nhập dữ liệu. Hãy đối soát bảng students "
                    "và student_enrollments trước khi thực hiện lại."
                )
