"""Theo dõi phần mềm trên tài sản: lịch sử cài / gỡ, danh sách được phép và bị cấm (NV-3.1.5).

`on_sync` được `inventory._sync_software` gọi ở mỗi lần danh sách phần mềm của một tài sản được
đưa về đúng báo cáo mới, với phần chênh lệch đã tính sẵn. Nó làm hai việc, trong cùng transaction
với báo cáo đó và không commit:
- ghi lịch sử (asset_software_change) khi bên gọi nói đây là một lần kiểm kê LẶP LẠI của cùng
  nguồn (`track=True`) và cả danh sách trước lẫn danh sách sau đều không rỗng;
- sinh một thông báo khi có tên phần mềm BỊ CẤM vừa xuất hiện trên máy (kể cả ở lần kiểm kê đầu).

Vì sao có ba điều kiện của lịch sử:
- Lần kiểm kê đầu tiên của một máy, lần gắn agent / thiết bị quét vào tài sản, và lần bỏ gắn
  không phải là cài hay gỡ: không ghi, nếu không mỗi máy mới sinh hàng nghìn dòng "cài".
- Agent không thu được phần mềm thì gửi danh sách rỗng. Coi đó là "gỡ sạch" sẽ ghi hàng nghìn
  dòng "gỡ" sai, nên danh sách rỗng ở một trong hai phía thì không ghi gì.
- "Cùng nguồn" xét theo dữ liệu, không chỉ theo việc nguồn đã gắn từ trước: một tài sản có thể
  gắn cả agent lẫn thiết bị quét, agent ghi còn quét mạng thì không. Agent rời đi (bị thu hồi),
  lần quét sâu kế tiếp chép danh sách của thiết bị đè lên danh sách agent để lại; chỗ khác nhau
  đó là khác nhau giữa hai nguồn. Vì vậy quét mạng chỉ truyền `track=True` khi danh sách đang
  nằm trên tài sản đúng là danh sách của chính thiết bị ở lần quét trước (cổng `same_source`
  trong `inventory._sync_software`).

Tên phần mềm so không phân biệt hoa thường (casefold ở Python, lower() ở SQL) và phân loại áp
cho mọi phiên bản. Tên là tên máy báo về: chưa có danh mục chuẩn hóa (NV-3.1.1).

Hai phép so đó không trùng nhau hoàn toàn. Trên MySQL (collation mặc định utf8mb4_0900_ai_ci)
phép so trong SQL còn bỏ qua dấu: cấm "Bo go" thì máy cài "Bộ gõ" cũng nằm trong danh sách máy vi
phạm. Phép so ở Python (chỉ dùng lúc sinh thông báo, khi các dòng mới chưa được ghi xuống
database) thì có phân biệt dấu, nên trường hợp đó không có thông báo. Danh sách máy vi phạm và
`banned_on` đều hỏi database, nên hai chỗ đó luôn khớp nhau; thông báo chỉ là tín hiệu đi kèm.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    NOTIFY_BANNED_FOUND, POLICY_BANNED, SOFTWARE_INSTALL, SOFTWARE_REMOVE, Asset, AssetSoftware,
    AssetSoftwareChange, SoftwarePolicy,
)
from . import notifications

Item = tuple[str, str]  # (tên, phiên bản)


def banned_keys(db: Session) -> set[str]:
    """Tên (đã casefold) của mọi phần mềm đang bị cấm."""
    return {name.casefold() for name in db.scalars(
        select(SoftwarePolicy.name).where(SoftwarePolicy.policy == POLICY_BANNED))}


def banned_on(db: Session, asset: Asset) -> list[str]:
    """Tên các phần mềm bị cấm đang cài trên một tài sản (đúng như máy báo), theo thứ tự chữ cái.
    Cùng phép so với danh sách máy vi phạm của routes/software.py."""
    banned = select(func.lower(SoftwarePolicy.name)).where(SoftwarePolicy.policy == POLICY_BANNED)
    return sorted(set(db.scalars(select(AssetSoftware.name).where(
        AssetSoftware.asset_id == asset.id, func.lower(AssetSoftware.name).in_(banned)))))


def find_policy(db: Session, name: str) -> SoftwarePolicy | None:
    return db.scalar(select(SoftwarePolicy).where(func.lower(SoftwarePolicy.name) == name.lower()).limit(1))


def describe(items: list[Item]) -> str:
    return ", ".join(f"{name} {version}".strip() for name, version in items)


def on_sync(db: Session, asset: Asset, *, before: list[Item], added: list[Item], removed: list[Item],
            at: datetime, track: bool) -> None:
    """Xem mô tả ở đầu tệp. `before` là danh sách trước lần đồng bộ, `added` / `removed` là phần
    chênh lệch; danh sách sau = before - removed + added."""
    if not added and not removed:
        return
    after_empty = len(before) - len(removed) + len(added) == 0
    if track and before and not after_empty:
        db.add_all(AssetSoftwareChange(asset_id=asset.id, name=name, version=version,
                                       action=SOFTWARE_INSTALL, detected_at=at) for name, version in added)
        db.add_all(AssetSoftwareChange(asset_id=asset.id, name=name, version=version,
                                       action=SOFTWARE_REMOVE, detected_at=at) for name, version in removed)
    if not added:
        return
    # Chỉ báo khi TÊN đó vừa xuất hiện: đổi phiên bản của một phần mềm bị cấm đã có trên máy
    # không sinh thông báo mới
    had = {name.casefold() for name, _ in before}
    fresh = [(name, version) for name, version in added if name.casefold() not in had]
    if not fresh:
        return
    banned = banned_keys(db)
    found = [item for item in fresh if item[0].casefold() in banned]
    if found:
        notifications.add(db, kind=NOTIFY_BANNED_FOUND, at=at, asset=asset,
                          message=f"Máy {asset.asset_tag} ({asset.name}) có phần mềm bị cấm: {describe(found)}.")


def forget(db: Session, asset: Asset) -> None:
    """Xóa lịch sử phần mềm của một tài sản. Dùng khi bỏ một lần gắn nhầm: các dòng đó mô tả một
    máy khác."""
    for row in db.scalars(select(AssetSoftwareChange).where(AssetSoftwareChange.asset_id == asset.id)):
        db.delete(row)
