"""Vẽ sơ đồ ERD kiểu MySQL Workbench từ Base.metadata của ITAM.

Ra hai tệp cạnh tệp này: SoDoERD.svg (chỉ sơ đồ, chèn được vào báo cáo) và SoDoERD.html (trang
xem, dựng từ gen_erd_template.html). Chạy ở thư mục gốc repo bằng python của server/.venv:

    server/.venv/bin/python docs/gen_erd.py        (Windows: server\\.venv\\Scripts\\python docs\\gen_erd.py)

Danh sách bảng, cột, kiểu và khóa ngoại lấy từ các model; vị trí bảng (LAYOUT) và đường nối
(ROUTES) đặt tay để sơ đồ không có đường cắt nhau. Thêm bảng hay khóa ngoại thì script dừng và
chỉ ra phần còn thiếu.
"""
import datetime
import html
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent
REPO = DOCS.parent
sys.path.insert(0, str(REPO / "server"))

from sqlalchemy import UniqueConstraint  # noqa: E402
from sqlalchemy.dialects import mysql  # noqa: E402

from app import models  # noqa: E402,F401
from app.database import Base  # noqa: E402

E = html.escape
DIALECT = mysql.dialect()
W, HEAD, ROW, FOOT = 240, 26, 18, 22
COL = {"A": 40, "B": 340, "C": 640, "D": 940, "E": 1240, "F": 1540}
CANVAS_W, CANVAS_H = 1820, 900
FONT = "'Segoe UI', Tahoma, Helvetica, Arial, sans-serif"

# Nhóm bảng → màu thanh tiêu đề (Workbench cho đặt màu riêng từng bảng)
GROUPS = {
    "core": ("#98BFDA", "Tài sản, danh mục, nhân viên"),
    "new": ("#F5A25D", "Mới: bảng đang sử dụng"),
    "account": ("#C3B1E1", "Tài khoản đăng nhập"),
    "agent": ("#9FD3B0", "Quét qua agent (Module 1)"),
}
LAYOUT = {  # bảng: (cột, y, nhóm)
    "manufacturer": ("A", 40, "core"),
    "category": ("A", 150, "core"),
    "asset_model": ("B", 60, "core"),
    "asset_software": ("B", 520, "agent"),
    "asset": ("C", 60, "core"),
    "agent": ("C", 520, "agent"),
    "asset_assignment": ("D", 60, "new"),
    "location": ("D", 264, "core"),
    "custody_log": ("D", 414, "core"),
    "enrollment_code": ("D", 690, "agent"),
    "employee": ("E", 150, "core"),
    "user": ("E", 360, "account"),
    "user_session": ("F", 396, "account"),
}

# Ý nghĩa từng khóa ngoại, đọc từ phía bảng con
MEANING = {
    ("asset_model", "manufacturer_id"): "Model thuộc một hãng; hai hãng có thể trùng tên model.",
    ("asset_model", "category_id"): "Biết model là biết danh mục; model có thể chưa phân loại.",
    ("asset", "model_id"): "Tài sản thuộc một model (hãng và danh mục đi theo model).",
    ("asset_assignment", "asset_id"): "Tài sản đang được sử dụng có đúng một dòng; thu hồi thì xóa dòng.",
    ("asset_assignment", "employee_id"): "Nhân viên đang giữ tài sản (hoặc trống nếu giao cho vị trí).",
    ("asset_assignment", "location_id"): "Vị trí đang đặt tài sản (hoặc trống nếu giao cho nhân viên).",
    ("custody_log", "asset_id"): "Mỗi thao tác trên tài sản ghi một dòng nhật ký.",
    ("custody_log", "employee_id"): "Nhân viên được cấp phát hoặc vừa trả trong lần đó.",
    ("custody_log", "location_id"): "Vị trí được cấp phát hoặc vừa trả trong lần đó.",
    ("custody_log", "actor_id"): "Tài khoản đã thực hiện thao tác.",
    ("user", "employee_id"): "Tài khoản nối với hồ sơ nhân viên; mỗi nhân viên tối đa một tài khoản.",
    ("user_session", "user_id"): "Phiên đăng nhập của một tài khoản.",
    ("enrollment_code", "created_by_id"): "Tài khoản đã tạo mã kết nạp.",
    ("agent", "enrollment_code_id"): "Agent kết nạp bằng mã nào.",
    ("agent", "asset_id"): "Agent gắn với tài sản; mỗi tài sản tối đa một agent.",
    ("asset_software", "asset_id"): "Phần mềm đang cài trên tài sản, theo báo cáo gần nhất.",
}


def col_type(c):
    t = c.type.compile(dialect=DIALECT)
    return "INT" if t == "INTEGER" else t


def unique_cols(t):
    single = {list(u.columns)[0].name for u in t.constraints
              if isinstance(u, UniqueConstraint) and len(u.columns) == 1}
    return {c.name for c in t.columns if c.unique} | single


class Box:
    def __init__(self, table):
        self.t = table
        col, self.y, self.group = LAYOUT[table.name]
        self.x = COL[col]
        self.cols = list(table.columns)
        self.h = HEAD + ROW * len(self.cols) + FOOT
        self.uq = unique_cols(table)

    @property
    def r(self):
        return self.x + W

    @property
    def b(self):
        return self.y + self.h

    def row_y(self, name):
        i = [c.name for c in self.cols].index(name)
        return self.y + HEAD + ROW * i + ROW / 2


tables = Base.metadata.tables
assert set(tables) == set(LAYOUT), f"Thêm/bớt vị trí trong LAYOUT cho: {set(tables) ^ set(LAYOUT)}"
boxes = {n: Box(t) for n, t in tables.items()}
B = boxes

# Đường nối: danh sách điểm từ đầu bảng con tới đầu bảng cha, đi theo trục (như Workbench)
ROUTES = {
    ("asset_model", "manufacturer_id"): [(B["asset_model"].x, 92), (B["manufacturer"].r, 92)],
    ("asset_model", "category_id"): [(B["asset_model"].x, 166), (B["category"].r, 166)],
    ("asset", "model_id"): [(B["asset"].x, 120), (B["asset_model"].r, 120)],
    ("asset_software", "asset_id"): [(B["asset_software"].r, 570), (610, 570), (610, 400), (B["asset"].x, 400)],
    ("agent", "asset_id"): [(760, B["agent"].y), (760, B["asset"].b)],
    ("asset_assignment", "asset_id"): [(B["asset_assignment"].x, 110), (B["asset"].r, 110)],
    ("custody_log", "asset_id"): [(B["custody_log"].x, 470), (910, 470), (910, 404), (B["asset"].r, 404)],
    ("asset_assignment", "location_id"): [(1060, B["asset_assignment"].b), (1060, B["location"].y)],
    ("custody_log", "location_id"): [(1060, B["custody_log"].y), (1060, B["location"].b)],
    ("asset_assignment", "employee_id"): [(B["asset_assignment"].r, 174), (B["employee"].x, 174)],
    ("custody_log", "employee_id"): [(B["custody_log"].r, 440), (1210, 440), (1210, 264), (B["employee"].x, 264)],
    ("custody_log", "actor_id"): [(B["custody_log"].r, 500), (B["user"].x, 500)],
    ("user", "employee_id"): [(1360, B["user"].y), (1360, B["employee"].b)],
    ("user_session", "user_id"): [(B["user_session"].x, 456), (B["user"].r, 456)],
    ("enrollment_code", "created_by_id"): [(B["enrollment_code"].r, 724), (1360, 724), (1360, B["user"].b)],
    ("agent", "enrollment_code_id"): [(B["agent"].r, 760), (B["enrollment_code"].x, 760)],
}


class Rel:
    def __init__(self, child, fk):
        self.child, self.col = child, fk.parent.name
        self.parent = fk.column.table.name
        c = tables[child].c[self.col]
        self.nullable = c.nullable
        self.unique = self.col in unique_cols(tables[child])
        self.pts = ROUTES.get((child, self.col))

    @property
    def parent_card(self):
        return "0..1" if self.nullable else "1"

    @property
    def child_card(self):
        return "0..1" if self.unique else "0..N"

    @property
    def title(self):
        return f"{self.child}.{self.col} → {self.parent}.id ({self.parent_card} : {self.child_card})"


rels = [Rel(t.name, fk) for t in Base.metadata.sorted_tables for fk in t.foreign_keys]
missing = {(r.child, r.col) for r in rels} ^ set(ROUTES)
assert not missing, f"Thêm/bớt đường nối trong ROUTES cho: {missing}"


# ---------- vẽ ----------

def key_icon(x, y):
    return (f'<g transform="translate({x},{y})" stroke="#8a6a00" stroke-width="0.8" fill="#F2C318">'
            f'<circle cx="-3" cy="0" r="3"/><path d="M0 -1.1h6.5v2.2h-1.2v1.8h-1.4v-1.8H0z"/></g>')


def diamond(x, y, fill, stroke):
    return f'<path d="M{x} {y-4.2}L{x+4.2} {y}L{x} {y+4.2}L{x-4.2} {y}Z" fill="{fill}" stroke="{stroke}" stroke-width="1"/>'


BLUE, RED = ("#4F86D0", "#2B5C9E"), ("#D9534F", "#A3302C")


def table_svg(bx):
    color = GROUPS[bx.group][0]
    fks = {fk.parent.name for fk in bx.t.foreign_keys}
    out = [f'<g class="tbl" data-t="{bx.t.name}">',
           f'<rect x="{bx.x+3}" y="{bx.y+3}" width="{W}" height="{bx.h}" rx="3" fill="#000" opacity="0.10"/>',
           f'<rect class="box" x="{bx.x}" y="{bx.y}" width="{W}" height="{bx.h}" rx="3" fill="#fff" stroke="#7d8a96" stroke-width="1"/>',
           f'<path d="M{bx.x} {bx.y+HEAD}V{bx.y+3}a3 3 0 0 1 3 -3H{bx.r-3}a3 3 0 0 1 3 3V{bx.y+HEAD}Z" fill="{color}" stroke="#7d8a96" stroke-width="1"/>',
           # biểu tượng bảng và mũi tên thu gọn như Workbench
           f'<g transform="translate({bx.x+9},{bx.y+8})" fill="#fff" stroke="#3d4b57" stroke-width="0.8">'
           f'<rect width="12" height="10"/><path d="M0 3.3h12M0 6.6h12M4 0v10" fill="none"/></g>',
           f'<text x="{bx.x+27}" y="{bx.y+17.5}" font-size="12.5" font-weight="700" fill="#14212b">{E(bx.t.name)}</text>',
           f'<path d="M{bx.r-17} {bx.y+11}l4 4.5l4 -4.5" fill="none" stroke="#3d4b57" stroke-width="1.3"/>']
    for i, c in enumerate(bx.cols):
        cy = bx.y + HEAD + ROW * i + ROW / 2
        ix = bx.x + 14
        if c.primary_key:
            icon = key_icon(ix + 1, cy)
        elif c.name in fks:
            icon = diamond(ix, cy, RED[0] if not c.nullable else "#fff", RED[1])
        else:
            icon = diamond(ix, cy, BLUE[0] if not c.nullable else "#fff", BLUE[1])
        uq = '<tspan fill="#9a7b2e" font-size="9.5" font-weight="700"> UQ</tspan>' if c.name in bx.uq else ""
        out.append(f'<g class="col" data-c="{c.name}"><rect x="{bx.x+1}" y="{cy-ROW/2}" width="{W-2}" height="{ROW}" fill="transparent"/>'
                   f'{icon}<text x="{bx.x+26}" y="{cy+4}" font-size="11.5" fill="#1d2a33">{E(c.name)} '
                   f'<tspan fill="#6c7780">{E(col_type(c))}</tspan>{uq}</text></g>')
    fy = bx.b - FOOT
    out.append(f'<path d="M{bx.x} {fy}H{bx.r}" stroke="#c9d1d8"/>'
               f'<path d="M{bx.x+12} {fy+7}l4 4l-4 4" fill="none" stroke="#7d8a96" stroke-width="1.2"/>'
               f'<text x="{bx.x+22}" y="{fy+15}" font-size="10.5" fill="#6c7780">Indexes</text></g>')
    return "\n".join(out)


def end_marks(p, q, card, side):
    """Ký hiệu chân chim ở đầu p (điểm nằm trên cạnh bảng), q là điểm kế tiếp trên đường."""
    dx, dy = q[0] - p[0], q[1] - p[1]
    n = (dx * dx + dy * dy) ** 0.5
    ux, uy = dx / n, dy / n          # hướng đi ra khỏi bảng
    vx, vy = -uy, ux                 # vuông góc
    at = lambda d, s=0: (p[0] + ux * d + vx * s, p[1] + uy * d + vy * s)  # noqa: E731
    parts = []

    def bar(d):
        a, b = at(d, -6), at(d, 6)
        parts.append(f'<path d="M{a[0]:.1f} {a[1]:.1f}L{b[0]:.1f} {b[1]:.1f}"/>')

    def circle(d):
        c = at(d)
        parts.append(f'<circle cx="{c[0]:.1f}" cy="{c[1]:.1f}" r="4" fill="#fff"/>')

    def crow():
        tip = at(13)
        for s in (-7, 0, 7):
            a = at(0, s)
            parts.append(f'<path d="M{tip[0]:.1f} {tip[1]:.1f}L{a[0]:.1f} {a[1]:.1f}"/>')

    if card == "1":
        bar(7); bar(13)
    elif card == "0..1":
        bar(7); circle(19)
    elif card == "0..N":
        crow(); circle(19)
    return "".join(parts)


def rel_svg(r):
    pts = r.pts
    d = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
    marks = end_marks(pts[0], pts[1], r.child_card, "child") + end_marks(pts[-1], pts[-2], r.parent_card, "parent")
    return (f'<g class="rel" data-a="{r.child}" data-b="{r.parent}" data-c="{r.col}" fill="none" stroke="#4a5560" stroke-width="1.2">'
            f'<title>{E(r.title)}</title>'
            f'<path class="hit" d="{d}" stroke="transparent" stroke-width="10"/>'
            f'<path class="line" d="{d}" stroke-dasharray="6 4"/>{marks}</g>')


def legend_svg():
    x, y = COL["F"], 40
    w = W
    rows = []
    yy = y + 40
    for key, (color, label) in GROUPS.items():
        rows.append(f'<rect x="{x+14}" y="{yy-9}" width="22" height="12" rx="2" fill="{color}" stroke="#7d8a96"/>'
                    f'<text x="{x+44}" y="{yy+1}" font-size="11">{E(label)}</text>')
        yy += 20
    yy += 6
    icons = [
        (key_icon(x + 25, yy), "Khóa chính (PK)"),
        (diamond(x + 24, yy + 20, *BLUE), "Cột NOT NULL"),
        (diamond(x + 24, yy + 40, "#fff", BLUE[1]), "Cột cho phép NULL"),
        (diamond(x + 24, yy + 60, *RED), "Khóa ngoại NOT NULL"),
        (diamond(x + 24, yy + 80, "#fff", RED[1]), "Khóa ngoại cho phép NULL"),
    ]
    for i, (icon, label) in enumerate(icons):
        rows.append(f'{icon}<text x="{x+44}" y="{yy+20*i+4}" font-size="11">{E(label)}</text>')
    yy += 100
    rows.append(f'<text x="{x+14}" y="{yy+4}" font-size="9.5" font-weight="700" fill="#9a7b2e">UQ</text>'
                f'<text x="{x+44}" y="{yy+4}" font-size="11">Cột unique</text>')
    yy += 24
    for i, (card, label) in enumerate([("1", "Đúng một"), ("0..1", "Không hoặc một"), ("0..N", "Không hoặc nhiều")]):
        ly = yy + 20 * i
        p, q = (x + 52, ly), (x + 14, ly)
        rows.append(f'<g fill="none" stroke="#4a5560" stroke-width="1.2"><path d="M{q[0]} {ly}H{p[0]}" stroke-dasharray="6 4"/>'
                    f'{end_marks(p, q, card, "")}</g><text x="{x+60}" y="{ly+4}" font-size="11">{E(label)}</text>')
    yy += 60
    rows.append(f'<text x="{x+14}" y="{yy+4}" font-size="11" fill="#4a5560">Nét đứt: quan hệ không định danh</text>')
    h = yy + 18 - y
    return (f'<g class="legend"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="#fff" stroke="#7d8a96"/>'
            f'<text x="{x+14}" y="{y+20}" font-size="12.5" font-weight="700">Ký hiệu</text>' + "".join(rows) + "</g>")


def grid():
    return ('<defs><pattern id="g" width="20" height="20" patternUnits="userSpaceOnUse">'
            '<path d="M20 0H0V20" fill="none" stroke="#e9eef2" stroke-width="1"/></pattern></defs>'
            f'<rect width="{CANVAS_W}" height="{CANVAS_H}" fill="#fbfcfd"/><rect width="{CANVAS_W}" height="{CANVAS_H}" fill="url(#g)"/>')


def svg(standalone):
    ns = ' xmlns="http://www.w3.org/2000/svg"' if standalone else ""
    label = ("Sơ đồ ERD của ITAM: 13 bảng, 16 khóa ngoại. Bảng asset_assignment (đang sử dụng) nối tài sản "
             "với nhân viên hoặc vị trí đang giữ; bảng asset không còn cột người giữ.")
    body = [grid(), legend_svg()]
    body += [rel_svg(r) for r in rels]
    body += [table_svg(b) for b in boxes.values()]
    return (f'<svg{ns} id="erd" viewBox="0 0 {CANVAS_W} {CANVAS_H}" width="{CANVAS_W}" height="{CANVAS_H}" '
            f'role="img" aria-label="{E(label)}" font-family="{FONT}" fill="#1d2a33">'
            + "\n".join(body) + "</svg>")


def rel_rows():
    order = sorted(rels, key=lambda r: (r.parent != "asset", r.child != "asset_assignment", r.child, r.col))
    out = []
    for r in order:
        new = ' class="new"' if r.child == "asset_assignment" else ""
        out.append(f'<tr{new} data-a="{r.child}" data-b="{r.parent}" data-c="{r.col}"><td><code>{E(r.child)}.<wbr>{E(r.col)}</code></td>'
                   f'<td><code>{E(r.parent)}.<wbr>id</code></td><td class="card">{r.parent_card} : {r.child_card}</td>'
                   f'<td>{E(MEANING.get((r.child, r.col), ""))}</td></tr>')
    return "\n".join(out)


TEMPLATE = (DOCS / "gen_erd_template.html").read_text(encoding="utf-8")
page = (TEMPLATE.replace("{{SVG}}", svg(False)).replace("{{RELS}}", rel_rows())
        .replace("{{NT}}", str(len(tables))).replace("{{NR}}", str(len(rels)))
        .replace("{{DATE}}", datetime.date.today().strftime("%d/%m/%Y")))
(DOCS / "SoDoERD.html").write_text(page, encoding="utf-8")
(DOCS / "SoDoERD.svg").write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + svg(True), encoding="utf-8")
print("ok", len(tables), "bảng", len(rels), "quan hệ")
