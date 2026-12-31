"""Vai trò và bảng quyền (NT-2). Đây là nơi duy nhất quyết định vai trò nào được làm gì.

Route kiểm tra theo TÊN QUYỀN (require_perm trong services/auth.py), không theo vai trò,
nên đổi phân quyền chỉ cần sửa bảng ROLE_PERMISSIONS ở đây. Giao diện không giữ bản sao:
server trả danh sách quyền của tài khoản qua /api/auth/me.
"""

# ---------- Vai trò (theo mục 2 của SRS) ----------
ROLE_ADMIN = "admin"        # Quản trị hệ thống (Super Admin)
ROLE_INFRA = "infra"        # Quản trị hạ tầng (IT Infrastructure / System Admin)
ROLE_MANAGER = "manager"    # Quản lý tài sản (Asset / Procurement Manager)
ROLE_HELPDESK = "helpdesk"  # Helpdesk / Service Desk Agent
ROLE_AUDITOR = "auditor"    # Kiểm toán: xem được mọi thứ, không sửa gì
ROLE_ENDUSER = "enduser"    # Nhân viên: chỉ thấy tài sản mình đang giữ

ROLE_LABELS = {
    ROLE_ADMIN: "Quản trị hệ thống",
    ROLE_INFRA: "Quản trị hạ tầng",
    ROLE_MANAGER: "Quản lý tài sản",
    ROLE_HELPDESK: "Helpdesk",
    ROLE_AUDITOR: "Kiểm toán",
    ROLE_ENDUSER: "Nhân viên",
}
ROLES = list(ROLE_LABELS)
# Vai trò được chọn khi tự đăng ký. Admin chỉ do admin khác cấp.
SELF_REGISTER_ROLES = [r for r in ROLES if r != ROLE_ADMIN]

# ---------- Quyền ----------
VIEW_ALL = "asset.view_all"
ASSET_WRITE = "asset.write"
ASSET_STATUS = "asset.status"
ASSET_CUSTODY = "asset.custody"
EMPLOYEE_MANAGE = "employee.manage"
CATALOG_MANAGE = "catalog.manage"
USER_MANAGE = "user.manage"
# Module 1, phần quét qua agent
AGENT_MANAGE = "agent.manage"
AGENT_LINK = "agent.link"
# Module 1, phần quét không cần agent. Thông tin xác thực là quyền nhạy cảm nên tách riêng khỏi
# quyền quản lý mục tiêu và phiên quét. SCAN_VIEW và SCAN_MANAGE dùng cho mục tiêu, lịch và danh sách
# loại trừ (NV-1.1.2, routes/scan_targets.py) và cho phiên quét (NV-1.1.3, routes/scan_runs.py).
SCAN_CREDENTIAL_MANAGE = "scan.credential.manage"
SCAN_VIEW = "scan.view"
SCAN_MANAGE = "scan.manage"
# Module 3: danh sách phần mềm được phép và bị cấm (NV-3.1.5). Xem danh sách và các máy vi phạm
# thì theo VIEW_ALL; người có quyền này còn nhận thông báo về phần mềm bị cấm.
SOFTWARE_POLICY_MANAGE = "software.policy.manage"
# Hai quyền nhạy cảm của các module sau. Khai báo sẵn để tách riêng ngay từ đầu;
# chưa có chức năng nào dùng tới.
REMOTE_SCRIPT_RUN = "remote.script.run"
REPORT_SQL_QUERY = "report.sql.query"

PERMISSIONS = {
    VIEW_ALL: "Xem mọi tài sản, lịch sử, nhân viên, vị trí, danh mục",
    ASSET_WRITE: "Thêm và sửa tài sản",
    ASSET_STATUS: "Đổi trạng thái tài sản, kể cả thanh lý",
    ASSET_CUSTODY: "Cấp phát và thu hồi tài sản",
    EMPLOYEE_MANAGE: "Thêm và sửa nhân viên",
    CATALOG_MANAGE: "Thêm và sửa danh mục, vị trí",
    USER_MANAGE: "Duyệt, khóa, đổi vai trò và nối tài khoản với nhân viên",
    AGENT_MANAGE: "Cấp và thu hồi mã kết nạp, thu hồi agent",
    AGENT_LINK: "Gắn máy do agent báo cáo hoặc do quét mạng phát hiện vào tài sản có sẵn, bỏ gắn",
    SCAN_CREDENTIAL_MANAGE: "Xem, thêm, sửa, xóa và thử thông tin xác thực dùng để quét",
    SCAN_VIEW: "Xem mục tiêu quét, phiên quét và kết quả",
    SCAN_MANAGE: "Thêm và sửa mục tiêu quét, danh sách loại trừ; chạy và dừng phiên quét",
    SOFTWARE_POLICY_MANAGE: "Phân loại phần mềm được phép, bị cấm; nhận thông báo khi máy có phần mềm bị cấm",
    REMOTE_SCRIPT_RUN: "Chạy script từ xa",
    REPORT_SQL_QUERY: "Viết truy vấn SQL trực tiếp",
}

# Vai trò không có trong bảng (hoặc giá trị lạ trong database) thì không có quyền nào.
# Tài khoản không có VIEW_ALL chỉ thấy tài sản đang giao cho hồ sơ nhân viên của mình.
ROLE_PERMISSIONS = {
    ROLE_ADMIN: set(PERMISSIONS),
    ROLE_INFRA: {VIEW_ALL, AGENT_MANAGE, AGENT_LINK,
                 SCAN_CREDENTIAL_MANAGE, SCAN_VIEW, SCAN_MANAGE, SOFTWARE_POLICY_MANAGE,
                 REMOTE_SCRIPT_RUN, REPORT_SQL_QUERY},
    # SRS giao việc nhập kho và thanh lý cho Quản lý tài sản (CC-7 đã chốt). Tạo tài sản từ
    # một máy do agent báo cáo cũng là "thêm tài sản" nên dùng ASSET_WRITE, không có quyền riêng.
    ROLE_MANAGER: {VIEW_ALL, ASSET_WRITE, ASSET_STATUS, ASSET_CUSTODY, EMPLOYEE_MANAGE, AGENT_LINK},
    ROLE_HELPDESK: {VIEW_ALL},
    ROLE_AUDITOR: {VIEW_ALL, SCAN_VIEW},
    ROLE_ENDUSER: set(),
}


def permissions_of(role: str) -> list[str]:
    """Danh sách quyền của một vai trò, theo đúng thứ tự khai báo trong PERMISSIONS."""
    granted = ROLE_PERMISSIONS.get(role, set())
    return [p for p in PERMISSIONS if p in granted]


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())
