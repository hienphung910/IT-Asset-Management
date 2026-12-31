// Các màn thật: HTML + JavaScript thuần, gọi API của FastAPI.
// Khung trang (thanh bên, thanh trên) và điều hướng nằm ở core.js; tệp này đăng ký từng màn với nó
// bằng M.real() (xem bảng routes gần cuối tệp) và vẽ nội dung vào #app.
// Ngôn ngữ hình ảnh: mã tài sản = băng nhãn vàng, trạng thái = đèn LED, tem in = nhãn thật.

// ===================== Hằng số =====================
const STATUS = {
  ready: "Sẵn sàng cấp phát",
  deployed: "Đang sử dụng",
  maintenance: "Đang sửa chữa",
  broken: "Hỏng / Chờ thanh lý",
  archived: "Đã thanh lý",
};
// Vùng nội dung của màn thật. core.js vẽ lại khung trang mỗi lần đổi trang, nên phần tử này được lấy lại
// trước mỗi lần vẽ (M.hooks.open và requireLogin).
let $app = null;

// ===================== Tài khoản & quyền =====================
// Nhãn vai trò, cùng thứ tự và nội dung với ROLE_LABELS trong app/permissions.py
const ROLES = {
  admin: "Quản trị hệ thống", infra: "Quản trị hạ tầng", manager: "Quản lý tài sản",
  helpdesk: "Helpdesk", auditor: "Kiểm toán", enduser: "Nhân viên",
};
// Vai trò chọn được khi tự đăng ký (không có admin), mặc định là ít quyền nhất
const SIGNUP_ROLES = ["enduser", "auditor", "manager", "infra", "helpdesk"];
// Trạng thái tài khoản: [màu đèn, nhãn]
const USER_STATUS = {
  active: ["ready", "Đang hoạt động"],
  pending: ["maintenance", "Chờ duyệt"],
  disabled: ["archived", "Đã khóa"],
};
let me = null;  // tài khoản đang đăng nhập, kèm danh sách quyền do server trả về
// Tên quyền lấy từ app/permissions.py (ví dụ "asset.write"). Giao diện không giữ bảng quyền
// riêng: chỉ hỏi server đã cấp quyền nào, để ẩn/hiện nút. Server mới là nơi chặn thật.
const can = perm => !!me && me.permissions.includes(perm);
const seesAll = () => can("asset.view_all");  // false = vai trò Nhân viên, chỉ thấy máy của mình

// Chỉ giữ vài icon thật sự giúp nhận biết (tìm kiếm, vị trí)
const ICONS = {
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  pin: '<path d="M20 10c0 5-5.5 10.2-7.4 11.8a1 1 0 0 1-1.2 0C9.5 20.2 4 15 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
};
function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
}

// ===================== Tiện ích =====================
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

const pad2 = n => String(n).padStart(2, "0");
function fmtDate(s) {
  if (!s) return "Chưa rõ";
  const d = new Date(s);
  return isNaN(d) ? s : d.toLocaleString("vi-VN");
}
function fmtLogTime(s) {
  const d = new Date(s);
  if (isNaN(d)) return esc(s ?? "");
  return `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}/${d.getFullYear()}<br>${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function led(status) {
  return `<span class="led s-${esc(status)}">${esc(STATUS[status] || status)}</span>`;
}

function initials(name) {
  const words = String(name || "").trim().split(/\s+/);
  if (!words[0]) return "?";
  return (words[0][0] + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
}

function holder(a) {
  if (a.assigned_employee) {
    const e = a.assigned_employee;
    const inner = `<span class="tile">${esc(initials(e.full_name))}</span><span class="holder-name">${esc(e.full_name)}</span>`;
    return seesAll() ? `<a class="holder" href="#/employees/${e.id}">${inner}</a>` : `<span class="holder">${inner}</span>`;
  }
  if (a.assigned_location) {
    return `<span class="holder"><span class="tile">${icon("pin")}</span>${esc(a.assigned_location.name)}</span>`;
  }
  return `<span class="muted">Chưa giao</span>`;
}

function subline(a) {
  return [a.category?.name, [a.manufacturer, a.model].filter(Boolean).join(" ")].filter(Boolean).join(" · ");
}

function statusOptions(list, selected) {
  return list
    .map(s => `<option value="${s}" ${s === selected ? "selected" : ""}>${STATUS[s]}</option>`)
    .join("");
}

function emptyRow(colspan, text) {
  return `<tr><td colspan="${colspan}" class="wrap"><div class="empty">${esc(text)}</div></td></tr>`;
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function bindRowLinks(scope) {
  scope.onclick = e => {
    const tr = e.target.closest("tr[data-href]");
    if (tr && !e.target.closest("a, button")) location.hash = tr.dataset.href;
  };
}

let toastTimer;
function toast(message, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = "toast" + (isError ? " error" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), isError ? 5000 : 2500);
}
// Lỗi "chưa đăng nhập" đã được xử lý bằng cách hiện màn đăng nhập, không cần báo thêm
const showError = err => { if (!err.authRequired) toast(err.message, true); };

// Chép chữ vào bộ nhớ tạm, trả về true nếu chép được. navigator.clipboard chỉ có trên https và
// localhost; khi mở giao diện bằng IP LAN (lúc cài agent từ máy khác) phải dùng execCommand("copy").
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch { /* thử cách bên dưới */ }
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}

// Lỗi kiểm tra dữ liệu từ server (tiếng Anh) → câu tiếng Việt dễ hiểu
const FIELD_LABELS = {
  name: "Tên", asset_tag: "Mã tài sản", serial_number: "Serial", manufacturer: "Hãng sản xuất",
  model: "Model", category_id: "Danh mục", code: "Mã NV", full_name: "Họ tên", email: "Email",
  department: "Phòng ban", status: "Trạng thái", note: "Ghi chú", notes: "Ghi chú",
  employee_id: "Hồ sơ nhân viên",
  username: "Tên đăng nhập", password: "Mật khẩu", role: "Vai trò",
  current_password: "Mật khẩu hiện tại", new_password: "Mật khẩu mới",
  kind: "Loại", private_key: "Khóa riêng", passphrase: "Passphrase", community: "Chuỗi community",
  auth_protocol: "Thuật toán xác thực", auth_password: "Mật khẩu xác thực",
  priv_protocol: "Mã hóa", priv_password: "Mật khẩu mã hóa",
  addresses: "Địa chỉ", address: "Địa chỉ", credential_ids: "Bộ thông tin xác thực",
  schedule_kind: "Kiểu lịch", run_at: "Thời điểm chạy", starts_at: "Thời điểm bắt đầu",
  every_minutes: "Chu kỳ lặp", weekly: "Lịch theo tuần", enabled: "Trạng thái bật / tắt",
  policy: "Phân loại",
  host: "Máy cần thử", ssh_host_key: "Khóa máy chủ SSH", fingerprint: "Dấu vân tay của khóa",
};
// Agent (Module 1). MATCHED_BY: máy được gắn với tài sản nhờ đâu (Agent.matched_by phía server)
const MATCHED_BY = {
  serial: "Tự khớp theo serial", bios_uuid: "Tự khớp theo BIOS UUID", mac: "Tự khớp theo địa chỉ MAC",
  hostname: "Tự khớp theo tên máy", manual: "Gắn bằng tay", created: "Tài sản tạo từ máy này",
};
const PLATFORMS = { linux: "Linux", windows: "Windows", macos: "macOS" };
// Tên ô nhập của một lỗi Pydantic: phần tử là chữ cuối cùng của loc. Lỗi của một phần tử trong danh sách
// có loc kết thúc bằng số thứ tự (["body", "addresses", 2]); lấy nguyên số đó thì form.elements[2] sẽ
// đánh dấu nhầm một ô không liên quan.
const errorField = e => [...(e.loc || [])].reverse().find(x => typeof x === "string");
function validationMessage(e) {
  const field = FIELD_LABELS[errorField(e)] || "";
  switch (e.type) {
    case "missing":
    case "string_type": return field ? `Chưa nhập ${field}.` : "Còn thiếu thông tin bắt buộc.";
    case "string_too_long": return `${field} dài quá ${e.ctx?.max_length} ký tự.`;
    case "literal_error": return `${field || "Giá trị"} không hợp lệ.`;
    case "value_error": return e.msg.replace(/^Value error, /, "");
    default: return field ? `${field} không hợp lệ.` : "Dữ liệu gửi lên không hợp lệ.";
  }
}

async function api(path, { method = "GET", body } = {}) {
  let res;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("Không kết nối được máy chủ. Kiểm tra server còn chạy rồi thử lại.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    let message = `Máy chủ báo lỗi ${res.status}. Thử lại sau ít phút.`;
    let fieldErrors = [];
    const d = data?.detail;
    if (typeof d === "string") message = d;
    else if (Array.isArray(d)) {
      fieldErrors = d.map(e => ({ field: errorField(e), message: validationMessage(e) }));
      message = [...new Set(fieldErrors.map(f => f.message))].join(" ");
    } else if (d && d.message) {
      message = d.message;
      if (d.field) fieldErrors = [{ field: d.field, message: d.message }];
    }
    const err = new Error(message);
    err.fieldErrors = fieldErrors;
    if (res.status === 401) {  // chưa đăng nhập, phiên hết hạn hoặc tài khoản vừa bị khóa
      err.authRequired = true;
      requireLogin();
    }
    throw err;
  }
  return data;
}

// ===================== Báo lỗi ngay tại ô nhập =====================
// Cùng quy tắc với server (app/schemas.py)
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/;
const emailRule = v => EMAIL_RE.test(v) ? null : "Email không hợp lệ. Nhập theo dạng ten@congty.vn.";
// Họ tên: chỉ chữ cái (có dấu), khoảng trắng và ' - . (server tự gộp khoảng trắng thừa)
const fullNameRule = v => /^[\p{L}\p{M} '.-]+$/u.test(v.normalize("NFC")) ? null : "Họ tên không được chứa số hoặc ký tự đặc biệt.";
const usernameRule = v => /^[a-z0-9._-]{3,50}$/.test(v.toLowerCase()) ? null : "Tên đăng nhập dài 3-50 ký tự, chỉ gồm chữ không dấu, số và các dấu . _ -";
const passwordRule = v => v.length >= 8 ? null : "Mật khẩu cần ít nhất 8 ký tự.";

function markInvalid(input, message, focus) {
  input.setAttribute("aria-invalid", "true");
  let hint = input.parentElement.querySelector(".field-error");
  if (!hint) {
    hint = document.createElement("small");
    hint.className = "field-error";
    hint.id = `${input.id}-error`;
    input.after(hint);
    input.setAttribute("aria-describedby", hint.id);
  }
  hint.textContent = message;
  if (focus) {
    input.focus();
    input.select?.();
  }
}

function clearFieldError(input) {
  input.removeAttribute("aria-invalid");
  input.removeAttribute("aria-describedby");
  input.parentElement.querySelector(".field-error")?.remove();
}

// Gắn vào form: gõ lại vào ô nào thì bỏ báo lỗi của ô đó
function watchFieldErrors(form) {
  form.addEventListener("input", e => {
    if (e.target.getAttribute?.("aria-invalid")) clearFieldError(e.target);
  });
}

// Kiểm tra trước khi gửi: ô bắt buộc + hàm validate riêng của từng ô
function checkFields(form, rules) {
  form.querySelectorAll("[aria-invalid]").forEach(clearFieldError);
  let ok = true;
  for (const r of rules) {
    const input = form.elements[r.name];
    const value = (input?.value || "").trim();
    const message = (r.required && !value) ? `Chưa nhập ${r.label}.` : (value && r.validate ? r.validate(value) : null);
    if (message) {
      markInvalid(input, message, ok);
      ok = false;
    }
  }
  return ok;
}

// Lỗi từ server có tên ô thì đánh dấu ô đó, không có thì hiện thông báo góc màn hình
function showFormError(form, err) {
  let shown = false;
  for (const fe of err.fieldErrors || []) {
    const input = form.elements[fe.field];
    if (!input || !input.tagName) continue;
    markInvalid(input, fe.message, !shown);
    shown = true;
  }
  if (!shown) showError(err);
}

// ===================== Tài sản: danh sách =====================
const listState = { q: "", status: "", page: 1 };
const PAGE_SIZE = 20;
let listRequest = 0;

async function viewAssetList() {
  $app.innerHTML = `
    <div class="page-head">
      <h1>${seesAll() ? "Tài sản" : "Tài sản của tôi"}</h1>
      ${can("asset.write") ? `<a class="btn btn-primary" href="#/assets/new">+ Thêm tài sản</a>` : ""}
    </div>
    <section class="panel fleet" id="fleet" aria-label="Tổng quan theo trạng thái" ${seesAll() ? "" : "hidden"}></section>
    <section class="panel table-panel">
      <form id="filter" class="toolbar" role="search">
        <label class="search">${icon("search")}
          <input name="q" id="asset-q" placeholder="Tìm theo mã, tên, serial, hãng, model hoặc người giữ" value="${esc(listState.q)}" aria-label="Tìm tài sản">
        </label>
      </form>
      <div class="table-scroll"><table>
        <thead><tr>
          <th>Mã tài sản</th><th>Tài sản</th><th>Serial</th><th>Trạng thái</th><th>Đang giao cho</th>
        </tr></thead>
        <tbody id="asset-rows"></tbody>
      </table></div>
      <div class="table-foot" id="asset-foot"></div>
    </section>`;

  const form = $app.querySelector("#filter");
  let timer;
  const apply = () => {
    listState.q = form.q.value.trim();
    listState.page = 1;
    refreshAssets().catch(showError);
  };
  form.onsubmit = e => { e.preventDefault(); apply(); };
  form.q.oninput = () => { clearTimeout(timer); timer = setTimeout(apply, 300); };
  bindRowLinks($app.querySelector("#asset-rows"));
  $app.querySelector("#fleet").onclick = e => {
    const btn = e.target.closest("[data-status]");
    if (!btn) return;
    const s = btn.dataset.status;
    listState.status = listState.status === s ? "" : s;
    listState.page = 1;
    refreshAssets().catch(showError);
  };
  await refreshAssets();
}

function renderFleet(s) {
  const keys = Object.keys(STATUS);
  const filtered = listState.status;
  return `
    <div class="fleet-top">
      <div class="fleet-total mono">${s.total}<small>tài sản đang quản lý</small></div>
      ${filtered ? `<button type="button" class="linklike" data-status="${filtered}">Bỏ lọc, xem tất cả</button>` : ""}
    </div>
    <div class="bar" role="img" aria-label="Tỉ lệ tài sản theo trạng thái">
      ${keys.filter(k => s[k] > 0).map(k => `<span class="s-${k}" style="flex-grow:${s[k]}" title="${STATUS[k]}: ${s[k]}"></span>`).join("")}
    </div>
    <div class="legend">
      ${keys.map(k => `
        <button type="button" data-status="${k}" class="${filtered === k ? "active" : ""}" aria-pressed="${filtered === k}">
          ${led(k)}<span class="num">${s[k]}</span>
        </button>`).join("")}
    </div>`;
}

async function refreshAssets() {
  const req = ++listRequest;
  const params = new URLSearchParams({ page: listState.page, size: PAGE_SIZE });
  if (listState.q) params.set("q", listState.q);
  if (listState.status) params.set("status", listState.status);
  const [data, s] = await Promise.all([api("/assets?" + params), api("/assets/stats")]);
  if (req !== listRequest || !document.getElementById("asset-rows")) return; // đã có yêu cầu mới hơn

  if (seesAll()) document.getElementById("fleet").innerHTML = renderFleet(s);

  const hasFilter = listState.q || listState.status;
  document.getElementById("asset-rows").innerHTML = data.items.map(a => `
    <tr class="clickable" data-href="#/assets/${a.id}">
      <td><a class="tape" href="#/assets/${a.id}">${esc(a.asset_tag)}</a></td>
      <td class="wrap"><div class="cell-name">${esc(a.name)}</div>${subline(a) ? `<div class="cell-sub">${esc(subline(a))}</div>` : ""}</td>
      <td class="mono muted">${a.serial_number ? esc(a.serial_number) : "Chưa có"}</td>
      <td>${led(a.status)}</td>
      <td>${holder(a)}</td>
    </tr>`).join("") ||
    emptyRow(5, hasFilter ? "Không có tài sản nào khớp bộ lọc."
      : can("asset.write") ? 'Chưa có tài sản nào. Bấm "+ Thêm tài sản" để nhập thiết bị đầu tiên.'
      : seesAll() ? "Chưa có tài sản nào."
      : me.employee ? "Bạn chưa được giao tài sản nào."
      : "Tài khoản của bạn chưa được nối với hồ sơ nhân viên nên chưa có tài sản để hiện. Hãy nhờ quản trị hệ thống nối giúp.");

  const pages = Math.max(1, Math.ceil(data.total / data.size));
  const from = data.total ? (data.page - 1) * data.size + 1 : 0;
  const to = (data.page - 1) * data.size + data.items.length;
  const foot = document.getElementById("asset-foot");
  foot.innerHTML = `
    <span>Hiển thị ${from}-${to} trong ${data.total}</span>
    <div class="pager">
      <button class="btn btn-sm" id="prev" ${data.page <= 1 ? "disabled" : ""}>Trang trước</button>
      <span>Trang ${data.page}/${pages}</span>
      <button class="btn btn-sm" id="next" ${data.page >= pages ? "disabled" : ""}>Trang sau</button>
    </div>`;
  foot.querySelector("#prev").onclick = () => { listState.page--; refreshAssets().catch(showError); };
  foot.querySelector("#next").onclick = () => { listState.page++; refreshAssets().catch(showError); };
}

// ===================== Tài sản: thêm / sửa =====================
async function viewAssetForm(id) {
  const [categories, models, asset] = await Promise.all([
    api("/categories"),
    api("/asset-models"),  // các model đã có kèm hãng, dùng để gợi ý
    id ? api(`/assets/${id}`) : null,
  ]);
  const makers = [...new Set(models.map(m => m.manufacturer.name))];
  const sameText = (x, y) => x.trim().toLowerCase() === y.trim().toLowerCase();
  const a = asset || {};
  const field = (name, label, attrs = "") =>
    `<label for="f-${name}"><span>${label}</span><input id="f-${name}" name="${name}" value="${esc(a[name] ?? "")}" ${attrs}></label>`;
  const backHref = id ? `#/assets/${id}` : "#/assets";

  $app.innerHTML = `
    <div>
      <a class="back" href="${backHref}">← ${id ? esc(a.asset_tag) : "Tài sản"}</a>
      <h1>${id ? "Sửa thông tin tài sản" : "Thêm tài sản"}</h1>
    </div>
    <form id="asset-form" class="panel" novalidate>
      <div class="form-grid">
        ${field("name", 'Tên tài sản <span class="req">*</span>', 'required maxlength="200" placeholder="VD: Laptop Dell Latitude 5420"')}
        ${field("asset_tag", "Mã tài sản", `maxlength="50" placeholder="${id ? "Để trống thì giữ mã hiện tại" : "Để trống thì hệ thống tự tạo, ví dụ TS-000001"}"`)}
        ${field("manufacturer", "Hãng sản xuất", 'maxlength="100" placeholder="VD: Dell" list="dl-makers" autocomplete="off"')}
        ${field("model", "Model", 'maxlength="100" placeholder="VD: Latitude 5420" list="dl-models" autocomplete="off"')}
        <datalist id="dl-makers">${makers.map(n => `<option value="${esc(n)}"></option>`).join("")}</datalist>
        <datalist id="dl-models"></datalist>
        <label for="f-category"><span>Danh mục</span>
          <select id="f-category" name="category_id">
            <option value="">Chọn danh mục</option>
            ${categories.map(c => `<option value="${c.id}" ${c.id === a.category_id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}
          </select>
          <small class="field-hint" id="category-hint"></small>
        </label>
        ${field("serial_number", "Serial", 'maxlength="100"')}
        <label class="full" for="f-notes"><span>Ghi chú</span><textarea id="f-notes" name="notes">${esc(a.notes ?? "")}</textarea></label>
      </div>
      <div class="form-actions">
        <button class="btn btn-primary">${id ? "Lưu thay đổi" : "Thêm tài sản"}</button>
        <a class="btn" href="${backHref}">Hủy</a>
      </div>
    </form>`;

  const form = $app.querySelector("#asset-form");
  watchFieldErrors(form);

  // Gợi ý model: đã gõ một hãng có sẵn thì chỉ gợi ý model của hãng đó
  const fillModelHints = () => {
    const maker = form.manufacturer.value;
    const ofMaker = models.filter(m => sameText(m.manufacturer.name, maker));
    $app.querySelector("#dl-models").innerHTML = (ofMaker.length ? ofMaker : models)
      .map(m => `<option value="${esc(m.name)}">${esc(m.manufacturer.name)}</option>`).join("");
  };
  fillModelHints();

  // Danh mục thuộc về model, không thuộc từng tài sản: ô Danh mục đi theo hãng + model đang nhập
  const knownModel = () => models.find(m =>
    sameText(m.manufacturer.name, form.manufacturer.value) && sameText(m.name, form.model.value));
  const categorySelect = form.category_id;
  const categoryHint = $app.querySelector("#category-hint");
  let lastKnownId;  // undefined = lần chạy đầu, giữ giá trị form đã điền sẵn
  const syncCategory = () => {
    const maker = form.manufacturer.value.trim(), model = form.model.value.trim();
    const known = knownModel();
    const knownId = known?.id ?? null;
    categorySelect.disabled = !(maker && model);
    if (categorySelect.disabled) categorySelect.value = "";
    // Vừa khớp sang một model đã có (hoặc rời khỏi nó) thì lấy danh mục của model đó;
    // đang gõ một model mới thì giữ lựa chọn của người dùng
    else if (lastKnownId !== undefined && knownId !== lastKnownId) categorySelect.value = known?.category_id ?? "";
    lastKnownId = knownId;
    clearFieldError(categorySelect);
    categoryHint.textContent = categorySelect.disabled ? "Danh mục đi theo model. Nhập hãng và model trước."
      : known?.category ? `Model này đang thuộc danh mục ${known.category.name}. Đổi ở đây là đổi cho mọi tài sản cùng model.`
      : "Danh mục chọn ở đây áp dụng cho mọi tài sản cùng model.";
  };
  syncCategory();

  form.manufacturer.addEventListener("input", () => { fillModelHints(); syncCategory(); });
  form.model.addEventListener("input", syncCategory);
  // Chọn một model đã có mà chưa nhập hãng thì điền hãng giúp (khi model đó chỉ thuộc một hãng)
  form.model.addEventListener("change", () => {
    const found = models.filter(m => sameText(m.name, form.model.value));
    if (found.length === 1 && !form.manufacturer.value.trim()) {
      form.manufacturer.value = found[0].manufacturer.name;
      clearFieldError(form.manufacturer);
      fillModelHints();
    }
    syncCategory();
  });

  form.onsubmit = async e => {
    e.preventDefault();
    if (!checkFields(form, [{ name: "name", label: "Tên tài sản", required: true }])) return;
    // Cùng quy tắc với server (_resolve_model): hãng chỉ lưu được thông qua model
    const maker = form.manufacturer.value.trim(), model = form.model.value.trim();
    if (!maker !== !model) {
      markInvalid(maker ? form.model : form.manufacturer,
        "Hãng sản xuất và model đi cùng nhau: nhập cả hai hoặc để trống cả hai.", true);
      return;
    }
    const body = formData(form);
    body.category_id = body.category_id ? Number(body.category_id) : null;
    // Đổi danh mục của một model đã có là đổi cho mọi tài sản cùng model, nên hỏi lại
    const known = knownModel();
    if (known?.category_id && body.category_id && body.category_id !== known.category_id) {
      const next = categories.find(c => c.id === body.category_id);
      if (!confirm(`Đổi danh mục của model ${known.manufacturer.name} ${known.name} từ "${known.category.name}" sang "${next.name}"? Thay đổi áp dụng cho mọi tài sản cùng model.`)) return;
    }
    try {
      const saved = await api(id ? `/assets/${id}` : "/assets", { method: id ? "PUT" : "POST", body });
      toast(id ? "Đã lưu thay đổi" : `Đã thêm ${saved.asset_tag}`);
      location.hash = `#/assets/${saved.id}`;
    } catch (err) {
      showFormError(form, err);
    }
  };
}

// ===================== Tài sản: chi tiết + cấp phát / thu hồi =====================
function statusChangeForm(a) {
  const options = ["ready", "maintenance", "broken", "archived"].filter(s => s !== a.status);
  return `
    <form data-action="status" class="inline-form">
      <label for="act-status"><span>Đổi trạng thái</span><select id="act-status" name="status">${statusOptions(options)}</select></label>
      <label for="act-status-note"><span>Ghi chú</span><input id="act-status-note" name="note" placeholder="Không bắt buộc"></label>
      <button class="btn">Đổi trạng thái</button>
    </form>`;
}

// Chỉ hiện thao tác mà vai trò đang đăng nhập được làm. Trả về "" nếu không có gì để hiện.
function actionPanel(a, employees, locations) {
  const canCustody = can("asset.custody");  // cấp phát, thu hồi
  const canStatus = can("asset.status");    // đổi trạng thái, thanh lý
  if (!canCustody && !canStatus) return "";
  if (a.status === "archived") {
    return `<p class="note-hint">Tài sản đã thanh lý, không còn thao tác nào.</p>`;
  }
  if (a.status === "deployed") {
    if (!canCustody) return "";
    return `
      <form data-action="checkin" class="inline-form">
        <label for="act-checkin"><span>Trạng thái sau khi thu hồi</span>
          <select id="act-checkin" name="status">${statusOptions(["ready", "maintenance", "broken"])}</select>
        </label>
        <label for="act-checkin-note"><span>Ghi chú</span><input id="act-checkin-note" name="note" placeholder="VD: Nhân viên nghỉ việc"></label>
        <button class="btn btn-primary">Thu hồi</button>
      </form>`;
  }
  if (a.status !== "ready") {
    return canStatus ? statusChangeForm(a)
      : `<p class="note-hint">Tài sản đang ở trạng thái ${esc(STATUS[a.status])} nên chưa cấp phát được. Tài khoản của bạn không có quyền đổi trạng thái.</p>`;
  }

  let checkout = "";
  if (canCustody) {
    checkout = (!employees.length && !locations.length)
      ? `<p class="note-hint">Chưa có nhân viên hay vị trí nào để cấp phát.
           <a href="#/employees">Thêm nhân viên</a>${can("catalog.manage") ? ` hoặc <a href="#/locations">thêm vị trí</a>` : ""} trước.</p>`
      : `
      <form data-action="checkout" class="inline-form">
        <label for="act-target"><span>Cấp phát cho</span>
          <select id="act-target" name="target" required>
            <option value="">Chọn nhân viên hoặc vị trí</option>
            ${employees.length ? `<optgroup label="Nhân viên">
              ${employees.map(e => `<option value="e:${e.id}">${esc(e.full_name)} (${esc(e.code)})</option>`).join("")}
            </optgroup>` : ""}
            ${locations.length ? `<optgroup label="Vị trí">
              ${locations.map(l => `<option value="l:${l.id}">${esc(l.name)}</option>`).join("")}
            </optgroup>` : ""}
          </select>
        </label>
        <label for="act-target-note"><span>Ghi chú</span><input id="act-target-note" name="note" placeholder="Không bắt buộc"></label>
        <button class="btn btn-primary">Cấp phát</button>
      </form>`;
  }
  return [checkout, canStatus ? statusChangeForm(a) : ""].filter(Boolean).join(`<hr class="divider">`);
}

function logItem(h) {
  const who = h.employee ? h.employee.full_name : h.location ? h.location.name : "";
  const title = {
    create: "Thêm tài sản",
    update: "Cập nhật thông tin",
    checkout: who ? `Cấp phát cho ${who}` : "Cấp phát",
    checkin: who ? `Thu hồi từ ${who}` : "Thu hồi",
    status: "Đổi trạng thái",
    agent_link: "Gắn với máy do agent báo cáo",
    agent_unlink: "Bỏ gắn agent",
    scan_link: "Gắn với thiết bị do quét mạng phát hiện",
    scan_unlink: "Bỏ gắn thiết bị quét",
  }[h.action] || h.action;
  const statuses = h.to_status
    ? `<div class="log-status">${h.from_status ? `${led(h.from_status)}<span aria-hidden="true">→</span>` : ""}${led(h.to_status)}</div>`
    : "";
  return `
    <li>
      <time datetime="${esc(h.created_at)}">${fmtLogTime(h.created_at)}</time>
      <div>
        <div class="log-title">${esc(title)}</div>
        ${statuses}
        ${h.note && h.action !== "update" ? `<div class="log-note">${esc(h.note)}</div>` : ""}
        <div class="log-actor">Thực hiện bởi ${h.actor ? `${esc(h.actor.full_name)} (${esc(h.actor.username)})` : "không rõ"}</div>
      </div>
    </li>`;
}

// Cấu hình máy do agent báo cáo. Dùng chung cho hồ sơ kỹ thuật của tài sản và trang Agent.
// m: hostname, os_name, os_version, ip_address; hw: cùng dạng cột asset.hardware.
function machineInfo(m, hw) {
  hw = hw || {};
  const row = (label, html) => html ? `<dt>${label}</dt><dd>${html}</dd>` : "";
  const list = items => items.length ? `<ul>${items.map(i => `<li>${i}</li>`).join("")}</ul>` : "";
  const gb = mb => `${Math.round(mb / 102.4) / 10} GB`;
  const cpu = [hw.cpu_model, hw.cpu_cores ? `${hw.cpu_cores} nhân` : "", hw.cpu_threads ? `${hw.cpu_threads} luồng` : ""].filter(Boolean);
  const disks = (hw.disks || []).map(d => esc([
    d.model || d.name, d.size_gb ? `${d.size_gb} GB` : "", (d.kind || "").toUpperCase(),
  ].filter(Boolean).join(" · ")));
  const nics = (hw.nics || []).map(n =>
    `${esc(n.name || "Card mạng")} <span class="mono muted">${esc(n.mac || "")}</span>${n.ipv4?.length ? ` · <span class="mono">${esc(n.ipv4.join(", "))}</span>` : ""}`);
  const reported = [hw.manufacturer, hw.model].filter(Boolean).join(" ");
  return `
      <dl class="info">
        ${row("Tên máy", m.hostname ? `<span class="mono">${esc(m.hostname)}</span>` : "")}
        ${row("Hệ điều hành", esc([m.os_name, m.os_version].filter(Boolean).join(" ")))}
        ${row("CPU", esc(cpu.join(" · ")))}
        ${row("RAM", hw.memory_mb ? gb(hw.memory_mb) : "")}
        ${row("Ổ đĩa", list(disks))}
        ${row("Card mạng", list(nics))}
        ${row("Địa chỉ IP", m.ip_address ? `<span class="mono">${esc(m.ip_address)}</span>` : "")}
        ${row("BIOS", esc(hw.bios_version || ""))}
        ${row("Máy tự báo", esc(reported) + (hw.serial_number ? `${reported ? " · " : ""}<span class="mono">S/N ${esc(hw.serial_number)}</span>` : ""))}
      </dl>`;
}

// Bảng phần mềm đã cài, có ô lọc theo tên. Chèn vào trang xong thì gọi bindSoftwareFilter.
// collapsed: gói trong một mục thu gọn (hồ sơ kỹ thuật của tài sản đã dài sẵn).
// banned: các tên đang bị cấm có trên máy này (InventoryOut.banned_software); dòng đó được đánh dấu.
function softwareList(software, collapsed = false, empty = "Agent chưa báo phần mềm nào.", banned = []) {
  if (!software.length) return `<p class="note-hint">${esc(empty)}</p>`;
  const title = `Phần mềm đã cài (${software.length})`;
  const bad = new Set(banned.map(name => name.toLowerCase()));
  const mark = s => bad.has(s.name.toLowerCase()) ? ` ${runLed(SOFTWARE_POLICIES, "banned")}` : "";
  const body = `
        <input type="search" class="sw-filter" placeholder="Lọc theo tên phần mềm" aria-label="Lọc phần mềm">
        <div class="table-scroll"><table>
          <thead><tr><th>Tên</th><th>Phiên bản</th></tr></thead>
          <tbody class="sw-rows">${software.map(s =>
            `<tr><td>${esc(s.name)}${mark(s)}</td><td class="mono muted">${esc(s.version || "Không rõ")}</td></tr>`).join("")}</tbody>
        </table></div>`;
  return collapsed
    ? `<details class="software"><summary>${title}</summary>${body}</details>`
    : `<div class="software"><h3>${title}</h3>${body}</div>`;
}

function bindSoftwareFilter(root) {
  root.querySelectorAll(".software").forEach(box => {
    const input = box.querySelector(".sw-filter");
    if (input) input.oninput = () => {
      const q = input.value.trim().toLowerCase();
      box.querySelectorAll(".sw-rows tr").forEach(tr => (tr.hidden = !!q && !tr.textContent.toLowerCase().includes(q)));
    };
  });
}

// Hồ sơ kỹ thuật do agent báo cáo hoặc do quét mạng ghi (CPU, RAM, ổ đĩa, mạng, phần mềm), kèm
// câu nói rõ dữ liệu đến từ nguồn nào. Tài sản gắn cả hai nguồn thì dữ liệu là của agent (agent
// thắng quét mạng); quét mạng khi đó chỉ cập nhật thời điểm thấy máy.
// inv = null: tài khoản không được xem (vai trò Nhân viên) nên không vẽ gì.
// changes: trang đầu của lịch sử cài / gỡ phần mềm của tài sản (/api/software-changes?asset_id=…).
function inventoryPanel(a, inv, changes) {
  if (!inv) return "";
  const dev = inv.scan_device;
  const devLink = dev ? `<a class="mono" href="#/discovery/devices/${dev.id}">${esc(dev.hostname || dev.ip_address || "số " + dev.id)}</a>` : "";
  const devHow = dev && MATCHED_BY[dev.matched_by] ? ` · ${MATCHED_BY[dev.matched_by]}` : "";
  if (!inv.last_seen) {
    return `<section class="panel"><h2>Hồ sơ kỹ thuật</h2>
      <p class="note-hint">${dev
        ? `Chưa có dữ liệu. Tài sản đang gắn với thiết bị quét ${devLink}${devHow}, nhưng quét mạng chưa ghi được gì cho tài sản này.`
        : "Chưa có dữ liệu: chưa có agent nào báo cáo và chưa có lần quét mạng nào ghi cho tài sản này."}</p></section>`;
  }
  const hw = inv.hardware || {};
  const seenBy = dev && dev.last_seen ? `, quét mạng thấy gần nhất lúc ${esc(fmtDate(dev.last_seen))}` : "";
  const source = inv.agent
    ? `Agent trên máy ${esc(inv.agent.hostname || "số " + inv.agent.id)} báo cáo lúc ${esc(fmtDate(inv.last_seen))}${MATCHED_BY[inv.agent.matched_by] ? ` · ${MATCHED_BY[inv.agent.matched_by]}` : ""}`
      + (dev ? `<br>Tài sản còn gắn với thiết bị quét ${devLink}${devHow}${seenBy}. Có agent thì hồ sơ dưới đây lấy theo agent; quét mạng chỉ cập nhật thời điểm thấy máy.` : "")
    : dev
      ? `Nguồn: quét mạng, thiết bị ${devLink}${devHow}. Thấy gần nhất lúc ${esc(fmtDate(inv.last_seen))}.`
      : `Báo cáo cuối lúc ${esc(fmtDate(inv.last_seen))}. Hiện không còn agent nào báo cáo cho tài sản này.`;
  // Tài sản mới chỉ được quét nông: chỉ có thời điểm thấy máy, và địa chỉ MAC khi một người gắn thiết bị
  // (trừ khi một tài sản khác đang mang đúng MAC đó)
  const bare = !inv.agent && dev && !inv.hardware && !inv.hostname;
  return `
    <section class="panel panel-gap">
      <div>
        <h2>Hồ sơ kỹ thuật</h2>
        <p class="note-hint">${source}</p>
      </div>
      ${bare ? `<p class="note-hint">Máy này chưa quét sâu được nên mới chỉ biết ${inv.mac_address ? `địa chỉ MAC (<span class="mono">${esc(inv.mac_address)}</span>) và ` : ""}thời điểm thấy máy trên mạng. Cấu hình và phần mềm sẽ có từ lần quét sâu đầu tiên.</p>` : `
      ${machineInfo(inv, hw)}
      ${inv.serial_differs ? `<p class="warn">Serial máy tự báo (${esc(hw.serial_number)}) khác serial đang ghi cho tài sản (${esc(a.serial_number)}). Kiểm tra lại: có thể ${inv.agent || !dev ? "agent" : "thiết bị quét"} đã được gắn nhầm máy, hoặc serial nhập tay bị sai.</p>` : ""}
      ${inv.banned_software.length ? `<p class="warn">Máy này đang cài phần mềm bị cấm: ${esc(inv.banned_software.join(", "))}. <a href="#/software/violations" data-violations-of="${esc(a.asset_tag)}">Xem ở danh sách máy vi phạm</a></p>` : ""}
      ${softwareList(inv.software, true, inv.agent || !dev ? "Agent chưa báo phần mềm nào." : "Quét mạng chưa thu được danh sách phần mềm của máy này.", inv.banned_software)}
      ${softwareHistory(a, changes)}`}
    </section>`;
}

// Lịch sử cài / gỡ phần mềm của một tài sản, trong một mục thu gọn ở hồ sơ kỹ thuật
function softwareHistory(a, page) {
  if (!page || !page.total) return `<p class="note-hint">Chưa ghi nhận lần cài hay gỡ phần mềm nào trên máy này. Lần kiểm kê đầu tiên của máy không tính là cài.</p>`;
  return `<details class="software">
        <summary>Lịch sử cài / gỡ phần mềm (${page.total})</summary>
        <div class="table-scroll"><table>
          <thead><tr><th>Phát hiện lúc</th><th>Phần mềm</th><th>Phiên bản</th><th>Thay đổi</th></tr></thead>
          <tbody>${page.items.map(c => `
            <tr><td class="mono muted">${esc(fmtServerMinute(c.detected_at))}</td><td>${esc(c.name)}</td>
              <td class="mono muted">${esc(c.version || "Không rõ")}</td><td>${runLed(SOFTWARE_ACTIONS, c.action)}</td></tr>`).join("")}</tbody>
        </table></div>
        ${page.total > page.items.length ? `<p class="note-hint">Đang hiện ${page.items.length} thay đổi gần nhất. <a href="#/software/changes" data-changes-of="${esc(a.asset_tag)}">Xem tất cả</a></p>` : ""}
      </details>`;
}

async function viewAssetDetail(id) {
  // Chỉ gọi những API mà tài khoản được phép: vai trò Nhân viên không xem được lịch sử và
  // hồ sơ kỹ thuật, và danh sách nhân viên / vị trí chỉ cần khi được cấp phát
  const [a, inv, history, changes, employees, locations] = await Promise.all([
    api(`/assets/${id}`),
    seesAll() ? api(`/assets/${id}/inventory`) : null,
    seesAll() ? api(`/assets/${id}/history`) : null,
    seesAll() ? api(`/software-changes?asset_id=${id}&limit=${ASSET_SOFTWARE_CHANGES}`) : null,
    can("asset.custody") ? api("/employees") : [],
    can("asset.custody") ? api("/locations") : [],
  ]);
  const actions = actionPanel(a, employees, locations);

  $app.innerHTML = `
    <div>
      <a class="back" href="#/assets">← ${seesAll() ? "Tài sản" : "Tài sản của tôi"}</a>
      <div class="asset-head">
        <div class="asset-title">
          <span class="tape tape-xl">${esc(a.asset_tag)}</span>
          <h1>${esc(a.name)}</h1>
          ${led(a.status)}
        </div>
        ${a.status !== "archived" && can("asset.write") ? `<a class="btn" href="#/assets/${a.id}/edit">Sửa thông tin</a>` : ""}
      </div>
    </div>
    <div class="detail-grid">
      <div class="stack">
        <section class="panel">
          <h2>Thông tin</h2>
          <dl class="info">
            <dt>Đang giao cho</dt><dd>${holder(a)}</dd>
            ${a.assigned_at ? `<dt>Giao từ</dt><dd class="mono">${fmtDate(a.assigned_at)}</dd>` : ""}
            <dt>Danh mục</dt><dd>${a.category ? esc(a.category.name) : "Chưa phân loại"}</dd>
            <dt>Serial</dt><dd class="mono">${a.serial_number ? esc(a.serial_number) : "Chưa có"}</dd>
            <dt>Hãng / Model</dt><dd>${esc([a.manufacturer, a.model].filter(Boolean).join(" / ") || "Chưa có")}</dd>
            <dt>Ghi chú</dt><dd>${a.notes ? esc(a.notes) : "Không có"}</dd>
            <dt>Ngày thêm</dt><dd class="mono">${fmtDate(a.created_at)}</dd>
          </dl>
        </section>
        ${actions ? `<section class="panel"><h2>Thao tác</h2>${actions}</section>` : ""}
        ${inventoryPanel(a, inv, changes)}
        ${history ? `<section class="panel">
          <h2>Nhật ký lưu ký</h2>
          ${history.length ? `<ol class="log">${history.map(logItem).join("")}</ol>`
                           : `<p class="note-hint">Chưa có lịch sử.</p>`}
        </section>` : ""}
      </div>
      <aside class="label-side">
        <h2>Tem tài sản</h2>
        <section class="asset-label" aria-label="Xem trước tem tài sản">
          <div class="label-band">Tài sản công ty · Phòng IT</div>
          <div class="label-body">
            <img src="/api/assets/${a.id}/qr" alt="Mã QR mở trang ${esc(a.asset_tag)}">
            <div>
              <div class="label-tag">${esc(a.asset_tag)}</div>
              <div class="label-name">${esc(a.name)}</div>
              ${a.serial_number ? `<div class="label-serial">S/N ${esc(a.serial_number)}</div>` : ""}
            </div>
          </div>
          <div class="label-foot">Không bóc tem · Mất tem báo Phòng IT</div>
        </section>
        <button class="btn" id="print">In tem</button>
        <p class="label-hint">Quét QR bằng điện thoại để mở trang này.</p>
      </aside>
    </div>`;

  $app.querySelector("#print").onclick = () => window.print();
  bindSoftwareFilter($app);
  // Hai lối sang trang Phần mềm, lọc sẵn theo mã tài sản này
  const allChanges = $app.querySelector("[data-changes-of]"), violations = $app.querySelector("[data-violations-of]");
  if (allChanges) allChanges.onclick = () => Object.assign(softwareView.changes, { q: allChanges.dataset.changesOf, action: "", offset: 0 });
  if (violations) violations.onclick = () => Object.assign(softwareView.violations, { q: violations.dataset.violationsOf, offset: 0 });
  $app.querySelectorAll("form[data-action]").forEach(form => {
    form.onsubmit = async e => {
      e.preventDefault();
      const action = form.dataset.action;
      const f = formData(form);
      let body;
      if (action === "checkout") {
        const [kind, targetId] = f.target.split(":");
        body = { note: f.note, [kind === "e" ? "employee_id" : "location_id"]: Number(targetId) };
      } else {
        body = { status: f.status, note: f.note };
        if (action === "status" && f.status === "archived" &&
            !confirm(`Chuyển ${a.asset_tag} sang "Đã thanh lý"? Sau bước này không đổi lại được trạng thái.`)) return;
      }
      try {
        const u = await api(`/assets/${id}/${action}`, { method: "POST", body });
        const receiver = u.assigned_employee?.full_name || u.assigned_location?.name;
        toast({
          checkout: `Đã cấp phát ${u.asset_tag} cho ${receiver}`,
          checkin: `Đã thu hồi ${u.asset_tag}. Trạng thái mới: ${STATUS[u.status]}`,
          status: `Đã chuyển ${u.asset_tag} sang ${STATUS[u.status]}`,
        }[action]);
        viewAssetDetail(id).catch(showError);
      } catch (err) {
        showError(err);
      }
    };
  });
}

// ===================== Danh mục / Vị trí / Nhân viên (danh sách + thêm/sửa) =====================
const SIMPLE = {
  categories: {
    title: "Danh mục", path: "/categories", perm: "catalog.manage",
    noun: "danh mục", labelField: "name",
    fields: [{ name: "name", label: "Tên danh mục", required: true, max: 100 }],
  },
  locations: {
    title: "Vị trí", path: "/locations", perm: "catalog.manage",
    noun: "vị trí", labelField: "name",
    fields: [{ name: "name", label: "Tên vị trí / phòng ban", required: true, max: 150 }],
  },
  employees: {
    title: "Nhân viên", path: "/employees", perm: "employee.manage",
    noun: "nhân viên", labelField: "full_name",
    link: "#/employees/", linkField: "full_name",
    fields: [
      { name: "code", label: "Mã NV", required: true, max: 50, mono: true },
      { name: "full_name", label: "Họ tên", required: true, max: 150, validate: fullNameRule },
      { name: "email", label: "Email", max: 150, inputmode: "email", validate: emailRule },
      { name: "department", label: "Phòng ban", max: 100 },
    ],
  },
};

async function viewSimple(cfg) {
  const items = await api(cfg.path);
  const editable = can(cfg.perm);  // không có quyền sửa thì chỉ hiện bảng
  let editingId = null;

  $app.innerHTML = `
    <div class="page-head">
      <h1>${cfg.title}</h1>
    </div>
    ${editable ? `<form id="sform" class="panel inline-form" novalidate>
      ${cfg.fields.map(f => `
        <label for="s-${f.name}"><span>${f.label}${f.required ? ' <span class="req">*</span>' : ""}</span>
          <input id="s-${f.name}" name="${f.name}" maxlength="${f.max}" ${f.required ? "required" : ""} ${f.inputmode ? `inputmode="${f.inputmode}" autocomplete="off"` : ""}>
        </label>`).join("")}
      <button class="btn btn-primary" id="ssave">Thêm</button>
      <button type="button" class="btn" id="scancel" hidden>Hủy</button>
    </form>` : ""}
    <section class="panel table-panel">
      <div class="table-scroll"><table>
        <thead><tr>${cfg.fields.map(f => `<th>${f.label}</th>`).join("")}${editable ? "<th></th>" : ""}</tr></thead>
        <tbody>
          ${items.map(it => `
            <tr>
              ${cfg.fields.map(f => `<td>${f.name === cfg.linkField
                ? `<a class="holder" href="${cfg.link}${it.id}"><span class="tile">${esc(initials(it[f.name]))}</span><span class="holder-name">${esc(it[f.name])}</span></a>`
                : `<span class="${f.mono ? "mono" : f.name === "name" ? "" : "muted"}">${it[f.name] ? esc(it[f.name]) : "Chưa có"}</span>`}</td>`).join("")}
              ${editable ? `<td class="right"><button class="btn btn-sm" data-edit="${it.id}">Sửa</button></td>` : ""}
            </tr>`).join("") || emptyRow(cfg.fields.length + (editable ? 1 : 0), `Chưa có ${cfg.noun} nào.`)}
        </tbody>
      </table></div>
    </section>`;

  if (!editable) return;
  const form = $app.querySelector("#sform");
  const saveBtn = $app.querySelector("#ssave");
  const cancelBtn = $app.querySelector("#scancel");
  const resetForm = () => {
    editingId = null;
    form.reset();
    form.querySelectorAll("[aria-invalid]").forEach(clearFieldError);
    saveBtn.textContent = "Thêm";
    cancelBtn.hidden = true;
  };
  watchFieldErrors(form);

  cancelBtn.onclick = resetForm;
  $app.querySelector("tbody").onclick = e => {
    const btn = e.target.closest("[data-edit]");
    if (!btn) return;
    const it = items.find(x => x.id === Number(btn.dataset.edit));
    editingId = it.id;
    cfg.fields.forEach(f => (form.elements[f.name].value = it[f.name] ?? ""));
    saveBtn.textContent = "Lưu";
    cancelBtn.hidden = false;
    form.elements[cfg.fields[0].name].focus();
  };
  form.onsubmit = async e => {
    e.preventDefault();
    if (!checkFields(form, cfg.fields)) return;
    const body = formData(form);
    const label = (body[cfg.labelField] || "").trim();
    try {
      await api(editingId ? `${cfg.path}/${editingId}` : cfg.path, {
        method: editingId ? "PUT" : "POST",
        body,
      });
      toast(`${editingId ? "Đã lưu" : "Đã thêm"} ${cfg.noun} ${label}`);
      viewSimple(cfg).catch(showError);
    } catch (err) {
      showFormError(form, err);
    }
  };
}

// ===================== Nhân viên: tài sản đang giữ =====================
async function viewEmployee(id) {
  const [emp, assets] = await Promise.all([
    api(`/employees/${id}`), api(`/employees/${id}/assets`),
  ]);
  $app.innerHTML = `
    <div>
      <a class="back" href="#/employees">← Nhân viên</a>
      <div class="profile">
        <span class="tile tile-lg">${esc(initials(emp.full_name))}</span>
        <div>
          <h1>${esc(emp.full_name)}</h1>
          <p class="subtitle muted">${esc([emp.code, emp.department, emp.email].filter(Boolean).join(" · "))}</p>
        </div>
      </div>
    </div>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Đang giữ ${assets.length} tài sản</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Mã tài sản</th><th>Tài sản</th><th>Serial</th><th>Trạng thái</th></tr></thead>
        <tbody>
          ${assets.map(a => `
            <tr class="clickable" data-href="#/assets/${a.id}">
              <td><a class="tape" href="#/assets/${a.id}">${esc(a.asset_tag)}</a></td>
              <td class="wrap"><div class="cell-name">${esc(a.name)}</div>${subline(a) ? `<div class="cell-sub">${esc(subline(a))}</div>` : ""}</td>
              <td class="mono muted">${a.serial_number ? esc(a.serial_number) : "Chưa có"}</td>
              <td>${led(a.status)}</td>
            </tr>`).join("") || emptyRow(4, "Nhân viên này chưa giữ tài sản nào.")}
        </tbody>
      </table></div>
    </section>`;
  bindRowLinks($app.querySelector("tbody"));
}

// ===================== Đăng nhập / đăng ký =====================
let authScreen = false;  // đang hiện màn đăng nhập hoặc đăng ký

// Ghi nhận tài khoản đang đăng nhập và báo cho khung trang (core.js): menu hiện theo quyền của tài khoản này
function setMe(user) {
  if ((me && me.id) !== (user && user.id)) resetNotifications();  // thông báo của tài khoản trước không được lọt sang
  me = user;
  M.setUser(user);
}

async function logout() {
  try { await api("/auth/logout", { method: "POST" }); } catch (err) { showError(err); return; }
  requireLogin();
}

// Gọi khi server trả 401. Không đổi location.hash, nên đăng nhập xong sẽ quay lại đúng
// trang đang mở dở (ví dụ trang tài sản vừa quét từ tem QR).
function requireLogin() {
  if (authScreen) return;
  setMe(null);
  M.bare();  // bỏ khung trang, chỉ còn ô #app trống
  $app = document.getElementById("app");
  viewAuth("login");
}

function viewAuth(mode, username = "", notice = "") {
  authScreen = true;
  const isLogin = mode === "login";
  const req = ' <span class="req">*</span>';
  $app.innerHTML = `
    <div class="auth">
      <div>
        <h1>${isLogin ? "Đăng nhập" : "Đăng ký tài khoản"}</h1>
        ${isLogin ? "" : `<p class="subtitle">Tài khoản mới cần admin duyệt rồi mới đăng nhập được.</p>`}
      </div>
      <form id="auth-form" class="panel auth-form" novalidate>
        ${notice ? `<p class="note-hint">${esc(notice)}</p>` : ""}
        ${isLogin ? "" : `<label for="a-full_name"><span>Họ tên${req}</span><input id="a-full_name" name="full_name" maxlength="150" autocomplete="name"></label>`}
        <label for="a-username"><span>Tên đăng nhập${isLogin ? "" : req}</span>
          <input id="a-username" name="username" maxlength="50" autocomplete="username" autocapitalize="none" spellcheck="false" value="${esc(username)}">
        </label>
        <label for="a-password"><span>Mật khẩu${isLogin ? "" : req}</span>
          <input id="a-password" name="password" type="password" maxlength="128" autocomplete="${isLogin ? "current-password" : "new-password"}">
        </label>
        ${isLogin ? "" : `
        <label for="a-password2"><span>Nhập lại mật khẩu${req}</span>
          <input id="a-password2" name="password2" type="password" maxlength="128" autocomplete="new-password">
        </label>
        <label for="a-role"><span>Vai trò</span>
          <select id="a-role" name="role">
            ${SIGNUP_ROLES.map(r => `<option value="${r}">${ROLES[r]}</option>`).join("")}
          </select>
        </label>`}
        <button class="btn btn-primary">${isLogin ? "Đăng nhập" : "Đăng ký"}</button>
      </form>
      <p class="muted">${isLogin ? "Chưa có tài khoản?" : "Đã có tài khoản?"}
        <button type="button" class="linklike" id="auth-switch">${isLogin ? "Đăng ký" : "Đăng nhập"}</button></p>
    </div>`;

  const form = $app.querySelector("#auth-form");
  watchFieldErrors(form);
  $app.querySelector("#auth-switch").onclick = () => viewAuth(isLogin ? "register" : "login");
  form.elements[isLogin ? (username ? "password" : "username") : "full_name"].focus();

  form.onsubmit = async e => {
    e.preventDefault();
    const rules = isLogin
      ? [{ name: "username", label: "Tên đăng nhập", required: true },
         { name: "password", label: "Mật khẩu", required: true }]
      : [{ name: "full_name", label: "Họ tên", required: true, validate: fullNameRule },
         { name: "username", label: "Tên đăng nhập", required: true, validate: usernameRule },
         { name: "password", label: "Mật khẩu", required: true, validate: passwordRule },
         { name: "password2", label: "lại mật khẩu", required: true,
           validate: v => v === form.password.value.trim() ? null : "Hai lần nhập mật khẩu chưa khớp." }];
    if (!checkFields(form, rules)) return;
    const f = formData(form);
    try {
      if (isLogin) {
        setMe(await api("/auth/login", { method: "POST", body: { username: f.username, password: f.password } }));
        authScreen = false;
        document.getElementById("toast").hidden = true;  // bỏ thông báo lỗi đăng nhập còn sót
        refreshPendingCount();
        refreshNotifications();
        M.refresh();  // vẽ trang theo location.hash đang có (không đổi lúc hiện màn đăng nhập)
      } else {
        const u = await api("/auth/register", {
          method: "POST",
          body: { full_name: f.full_name, username: f.username, password: f.password, role: f.role },
        });
        viewAuth("login", u.username, "Đã gửi yêu cầu đăng ký. Bạn đăng nhập được sau khi admin duyệt.");
      }
    } catch (err) {
      showFormError(form, err);
    }
  };
}

// ===================== Cài đặt: thông tin, mật khẩu, giao diện =====================
function viewSettings() {
  $app.innerHTML = `
    <div class="page-head">
      <h1>Cài đặt</h1>
    </div>
    <div class="settings">
      <form id="profile-form" class="panel" novalidate>
        <h2>Thông tin tài khoản</h2>
        <div class="form-grid">
          <label for="p-full_name"><span>Họ tên <span class="req">*</span></span>
            <input id="p-full_name" name="full_name" maxlength="150" autocomplete="name" value="${esc(me.full_name)}">
          </label>
          <label for="p-username"><span>Tên đăng nhập</span>
            <input id="p-username" class="mono" value="${esc(me.username)}" disabled>
          </label>
          <label for="p-role"><span>Vai trò</span>
            <input id="p-role" value="${esc(ROLES[me.role] || me.role)}" disabled>
          </label>
          <label for="p-employee"><span>Hồ sơ nhân viên</span>
            <input id="p-employee" value="${me.employee ? esc(`${me.employee.code} · ${me.employee.full_name}`) : "Chưa nối"}" disabled>
          </label>
        </div>
        <small class="field-hint">Tên đăng nhập không đổi được. Vai trò và hồ sơ nhân viên do quản trị hệ thống đặt.</small>
        <div class="form-actions"><button class="btn btn-primary">Lưu thông tin</button></div>
      </form>

      <form id="password-form" class="panel" novalidate>
        <h2>Đổi mật khẩu</h2>
        <div class="form-grid">
          <label class="full" for="p-current"><span>Mật khẩu hiện tại <span class="req">*</span></span>
            <input id="p-current" name="current_password" type="password" maxlength="128" autocomplete="current-password">
          </label>
          <label for="p-new"><span>Mật khẩu mới <span class="req">*</span></span>
            <input id="p-new" name="new_password" type="password" maxlength="128" autocomplete="new-password">
          </label>
          <label for="p-new2"><span>Nhập lại mật khẩu mới <span class="req">*</span></span>
            <input id="p-new2" name="new_password2" type="password" maxlength="128" autocomplete="new-password">
          </label>
        </div>
        <small class="field-hint">Đổi xong, các thiết bị khác đang đăng nhập tài khoản này sẽ bị đăng xuất.</small>
        <div class="form-actions"><button class="btn btn-primary">Đổi mật khẩu</button></div>
      </form>

      <section class="panel">
        <h2>Giao diện</h2>
        <div class="theme-switch" role="group" aria-label="Giao diện">
          <button type="button" data-theme-btn="system">Theo hệ thống</button>
          <button type="button" data-theme-btn="light">Sáng</button>
          <button type="button" data-theme-btn="dark">Tối</button>
        </div>
        <small class="field-hint">Mặc định theo cài đặt sáng/tối của máy. Lựa chọn được lưu trên trình duyệt này.</small>
      </section>
    </div>`;
  M.applyTheme(M.getTheme());  // đánh dấu nút đang chọn

  const profile = $app.querySelector("#profile-form");
  watchFieldErrors(profile);
  profile.onsubmit = async e => {
    e.preventDefault();
    if (!checkFields(profile, [{ name: "full_name", label: "Họ tên", required: true, validate: fullNameRule }])) return;
    try {
      setMe(await api("/auth/me", { method: "PATCH", body: { full_name: profile.full_name.value } }));
      profile.full_name.value = me.full_name;
      M.syncChrome();  // tên mới lên thanh trên
      toast("Đã lưu thông tin");
    } catch (err) {
      showFormError(profile, err);
    }
  };

  const pw = $app.querySelector("#password-form");
  watchFieldErrors(pw);
  pw.onsubmit = async e => {
    e.preventDefault();
    if (!checkFields(pw, [
      { name: "current_password", label: "mật khẩu hiện tại", required: true },
      { name: "new_password", label: "mật khẩu mới", required: true, validate: passwordRule },
      { name: "new_password2", label: "lại mật khẩu mới", required: true,
        validate: v => v === pw.new_password.value.trim() ? null : "Hai lần nhập mật khẩu mới chưa khớp." },
    ])) return;
    try {
      await api("/auth/password", {
        method: "POST",
        body: { current_password: pw.current_password.value, new_password: pw.new_password.value },
      });
      pw.reset();
      toast("Đã đổi mật khẩu");
    } catch (err) {
      showFormError(pw, err);
    }
  };
}

// ===================== Tài khoản (chỉ admin) =====================
// Số yêu cầu chờ duyệt, hiện cạnh mục "Tài khoản & phân quyền" trên thanh bên
async function refreshPendingCount(users) {
  let n = 0;
  if (can("user.manage")) {
    try { users = users || await api("/users"); } catch { return; }
    n = users.filter(u => u.status === "pending").length;
  }
  if (M.counts.users === n) return;
  M.counts.users = n;
  M.syncChrome();
}

async function viewUsers() {
  const [users, employees, matrix] = await Promise.all([api("/users"), api("/employees"), api("/auth/roles")]);
  refreshPendingCount(users);
  const linked = new Map(users.filter(u => u.employee_id).map(u => [u.employee_id, u.id]));  // nhân viên → tài khoản đã nối
  const order = { pending: 0, active: 1, disabled: 2 };
  users.sort((a, b) => order[a.status] - order[b.status] || a.username.localeCompare(b.username));

  const actionsFor = u => {
    if (u.id === me.id) return "";
    const btn = (act, label, primary) => `<button class="btn btn-sm ${primary ? "btn-primary" : ""}" data-act="${act}" data-id="${u.id}">${label}</button>`;
    if (u.status === "pending") return btn("approve", "Duyệt", true) + btn("reject", "Từ chối");
    if (u.status === "active") return btn("lock", "Khóa");
    return btn("unlock", "Mở khóa") + btn("delete", "Xóa");
  };

  $app.innerHTML = `
    <div class="page-head">
      <h1>Tài khoản</h1>
    </div>
    <section class="panel table-panel">
      <div class="table-scroll"><table>
        <thead><tr><th>Họ tên</th><th>Tên đăng nhập</th><th>Vai trò</th><th>Hồ sơ nhân viên</th><th>Trạng thái</th><th>Ngày đăng ký</th><th></th></tr></thead>
        <tbody>
          ${users.map(u => `
            <tr>
              <td><span class="holder"><span class="tile">${esc(initials(u.full_name))}</span>${esc(u.full_name)}${u.id === me.id ? '<span class="you">(bạn)</span>' : ""}</span></td>
              <td class="mono">${esc(u.username)}</td>
              <td>${u.id === me.id
                ? `<span class="role role-chip">${ROLES[u.role] || esc(u.role)}</span>`
                : `<select data-role-for="${u.id}" aria-label="Vai trò của ${esc(u.username)}">
                     ${ROLES[u.role] ? "" : `<option value="" selected disabled>Không hợp lệ: ${esc(u.role)}</option>`}
                     ${Object.keys(ROLES).map(r => `<option value="${r}" ${r === u.role ? "selected" : ""}>${ROLES[r]}</option>`).join("")}
                   </select>`}</td>
              <td><select data-employee-for="${u.id}" aria-label="Hồ sơ nhân viên của ${esc(u.username)}">
                    <option value="">Chưa nối</option>
                    ${employees.filter(e => !linked.has(e.id) || linked.get(e.id) === u.id).map(e =>
                      `<option value="${e.id}" ${e.id === u.employee_id ? "selected" : ""}>${esc(e.code)} · ${esc(e.full_name)}</option>`).join("")}
                  </select></td>
              <td><span class="led s-${USER_STATUS[u.status]?.[0] || "archived"}">${esc(USER_STATUS[u.status]?.[1] || u.status)}</span></td>
              <td class="mono muted">${esc(fmtDate(u.created_at))}</td>
              <td><div class="row-actions">${actionsFor(u)}</div></td>
            </tr>`).join("")}
        </tbody>
      </table></div>
    </section>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Bảng quyền theo vai trò</h2></div>
      <div class="table-scroll"><table class="matrix">
        <thead><tr><th>Quyền</th>${matrix.roles.map(r => `<th>${esc(r.label)}</th>`).join("")}</tr></thead>
        <tbody>
          ${matrix.permissions.map(p => `
            <tr>
              <td class="wrap">${esc(p.label)}</td>
              ${matrix.roles.map(r => p.roles.includes(r.code)
                ? `<td class="yes" aria-label="Có">●</td>` : `<td class="no" aria-label="Không">–</td>`).join("")}
            </tr>`).join("")}
        </tbody>
      </table></div>
      <p class="table-foot">Vai trò Nhân viên không có quyền nào ở trên: chỉ xem được tài sản đang giao cho hồ sơ nhân viên đã nối với tài khoản.</p>
    </section>`;

  const byId = id => users.find(u => u.id === Number(id));
  const reload = () => viewUsers().catch(showError);
  const tbody = $app.querySelector("tbody");

  tbody.onchange = async e => {
    const link = e.target.closest("[data-employee-for]");
    if (link) {  // nối hoặc bỏ nối tài khoản với hồ sơ nhân viên
      const u = byId(link.dataset.employeeFor);
      try {
        await api(`/users/${u.id}`, { method: "PATCH", body: { employee_id: link.value ? Number(link.value) : null } });
        toast(link.value ? `Đã nối ${u.username} với ${link.selectedOptions[0].textContent}` : `Đã bỏ nối hồ sơ nhân viên của ${u.username}`);
        if (u.id === me.id) { setMe(await api("/auth/me")); M.syncChrome(); }
      } catch (err) {
        showError(err);
      }
      reload();
      return;
    }
    const sel = e.target.closest("[data-role-for]");
    if (!sel) return;
    const u = byId(sel.dataset.roleFor);
    if (sel.value === "admin" &&
        !confirm(`Cấp vai trò Quản trị hệ thống cho ${u.username}? Vai trò này có toàn quyền, kể cả quản lý tài khoản.`)) {
      sel.value = u.role;
      return;
    }
    try {
      await api(`/users/${u.id}`, { method: "PATCH", body: { role: sel.value } });
      toast(`Đã đổi vai trò của ${u.username} thành ${ROLES[sel.value]}`);
    } catch (err) {
      showError(err);
    }
    reload();
  };

  tbody.onclick = async e => {
    const btn = e.target.closest("[data-act]");
    if (!btn) return;
    const u = byId(btn.dataset.id);
    const act = btn.dataset.act;
    const ask = {
      reject: `Từ chối và xóa yêu cầu đăng ký của ${u.username}?`,
      lock: `Khóa tài khoản ${u.username}? Người này sẽ bị đăng xuất ngay.`,
      delete: `Xóa hẳn tài khoản ${u.username}? Không khôi phục lại được.`,
    }[act];
    if (ask && !confirm(ask)) return;
    try {
      if (act === "reject" || act === "delete") {
        await api(`/users/${u.id}`, { method: "DELETE" });
      } else {
        await api(`/users/${u.id}`, { method: "PATCH", body: { status: act === "lock" ? "disabled" : "active" } });
      }
      toast({
        approve: `Đã duyệt tài khoản ${u.username}`,
        reject: `Đã từ chối yêu cầu của ${u.username}`,
        lock: `Đã khóa tài khoản ${u.username}`,
        unlock: `Đã mở khóa tài khoản ${u.username}`,
        delete: `Đã xóa tài khoản ${u.username}`,
      }[act]);
    } catch (err) {
      showError(err);
    }
    reload();
  };
}

// ===================== Agent (Module 1: quét qua agent) =====================
// Báo cáo gần nhất của một agent, hiện ở dòng mở rộng ngay dưới máy đó trên trang Agent.
function agentDetail(d) {
  if (!d.hardware) return `<p class="note-hint">Máy này chưa gửi báo cáo nào.</p>`;
  const where = d.asset
    ? `Cấu hình và phần mềm dưới đây cũng nằm trong hồ sơ kỹ thuật của tài sản <a class="tape" href="#/assets/${d.asset.id}">${esc(d.asset.asset_tag)}</a>.`
    : d.status === "active"
      ? "Máy chưa gắn với tài sản nào. Khi được gắn hoặc được tạo thành tài sản, cấu hình và phần mềm này được chép sang hồ sơ kỹ thuật của tài sản."
      : "Agent đã bị thu hồi, đây là báo cáo cuối của nó.";
  return `
    <div class="agent-detail-body">
      <div>
        <p class="note-hint">Báo cáo lúc ${esc(fmtDate(d.last_seen))}. ${where}</p>
        ${machineInfo(d, d.hardware)}
      </div>
      ${softwareList(d.software)}
    </div>`;
}

// Bảng "Nhật ký" cuối trang Agent (NV-1.2.1): ai thu hồi agent, ai thu hồi mã kết nạp. Chỉ người có
// agent.manage gọi được API này. Loại đối tượng: cùng mã với AUDIT_AGENT / AUDIT_ENROLLMENT_CODE
// trong app/models.py.
const AGENT_LOG_OBJECTS = { agent: "agent", enrollment_code: "mã kết nạp" };

// Ô "Đối tượng": tên do chính dòng nhật ký mang theo (tên máy là chuỗi do máy tự báo), nên agent
// hay mã đã bị xóa vẫn hiện tên, kèm "(đã xóa)"
function agentLogObject(l) {
  const name = l.object_name
    || (l.object_type === "agent" ? `agent số ${l.object_id}` : `Mã số ${l.object_id}`);
  return `<span${l.object_type === "agent" ? ` class="mono"` : ""}>${esc(name)}</span>${deletedMark(l)}`;
}

// Ô "Chi tiết": tài sản mà agent đang gắn lúc bị thu hồi
function agentLogDetail(l) {
  if (l.object_type !== "agent" || l.action !== "revoke") return "";
  const tag = l.changes.find(c => c.field === "asset")?.old_value;
  return tag ? `Lúc thu hồi đang gắn với tài sản <span class="mono">${esc(tag)}</span>`
    : `<span class="muted">Lúc thu hồi chưa gắn với tài sản nào</span>`;
}

// Trạng thái và cách vẽ của bảng, cho refreshAuditLog (phần dùng chung của ba bảng nhật ký)
const AGENT_LOG = {
  url: "/agents/audit-log", id: "agent-log", size: 20, offset: 0,
  empty: "Chưa có dòng nhật ký nào. Mỗi lần thu hồi một agent hoặc một mã kết nạp sẽ để lại một dòng ở đây.",
  cells: l => `
      <td>${esc([AUDIT_ACTIONS[l.action] || l.action, AGENT_LOG_OBJECTS[l.object_type] || l.object_type].join(" "))}</td>
      <td class="wrap agent-log-object">${agentLogObject(l)}</td>
      <td class="wrap agent-log-detail">${agentLogDetail(l)}</td>`,
};

// shownCode: mã kết nạp cần hiện kèm các lệnh cài đã điền sẵn mã (mã vừa tạo, hoặc mã bấm
// "Lệnh cài" ở bảng Mã kết nạp). Không có thì các lệnh nằm trong mục thu gọn, chừa chỗ điền mã.
async function viewAgents(shownCode = null) {
  const canManage = can("agent.manage"), canLink = can("agent.link"), canCreate = can("asset.write");
  // hasExe: máy chủ đã có bộ cài itam-agent.exe chưa (tạo bằng agent/build.py, không nằm trong git)
  const [agents, codes, hasExe] = await Promise.all([
    api("/agents"),
    canManage ? api("/enrollment-codes") : [],
    canManage ? fetch("/api/agent/download/windows", { method: "HEAD" }).then(r => r.ok, () => false) : false,
  ]);
  const pending = agents.filter(g => g.status === "active" && !g.asset);
  const linked = agents.filter(g => g.status === "active" && g.asset);
  const revoked = agents.filter(g => g.status === "revoked");
  const origin = location.origin;

  const machine = g => `
    <div class="cell-name mono">${esc(g.hostname || `Agent số ${g.id}`)}</div>
    <div class="cell-sub">${esc([[g.manufacturer, g.model].filter(Boolean).join(" "), g.os_name || PLATFORMS[g.platform] || g.platform].filter(Boolean).join(" · "))}</div>`;
  const seen = g => g.last_seen ? esc(fmtDate(g.last_seen)) : "Chưa báo cáo";
  // Nút mở dòng chi tiết (cấu hình và phần mềm). Agent chưa báo cáo lần nào thì chưa có gì để xem.
  const sw = g => g.last_seen
    ? `<button class="btn btn-sm btn-ghost" data-detail="${g.id}" aria-expanded="false">${
        g.software_count == null ? "Xem chi tiết" : `${g.software_count} phần mềm`}</button>`
    : `<span class="muted">Chưa có</span>`;
  const btn = (act, g, label, primary) =>
    `<button class="btn btn-sm ${primary ? "btn-primary" : ""}" data-act="${act}" data-id="${g.id}">${label}</button>`;
  // Ô "Mã" của bảng Mã kết nạp: mã đầy đủ để sao chép. Mã đã thu hồi không dùng được nữa nên chỉ
  // hiện vài ký tự đầu; mã tạo khi server chưa giữ mã nguyên văn (code trống) thì không xem lại được.
  const codeCell = c => {
    if (c.code && !c.revoked_at) return `<span class="enroll-code">${esc(c.code)}</span>`;
    return `<span class="mono muted">${esc(c.hint)}…</span>${c.code || c.revoked_at ? "" : `
      <div class="cell-sub">Không xem lại được mã này. Cần cài thêm máy thì tạo mã mới.</div>`}`;
  };
  // Windows dùng bộ cài itam-agent.exe (cài thành dịch vụ chạy ngầm); Linux, macOS dùng tệp Python
  const installSteps = code => `
    ${hasExe
      ? `<p><a class="btn btn-sm" href="/api/agent/download/windows" download>Tải itam-agent.exe cho Windows</a></p>`
      : ""}
    <pre class="codebox"><span class="c"># Windows: PowerShell mở bằng quyền Administrator, không cần cài Python</span>
cd $env:TEMP
curl.exe -fsSLo itam-agent.exe ${esc(origin)}/api/agent/download/windows
.\\itam-agent.exe install --server ${esc(origin)} --code ${esc(code)}

<span class="c"># Linux, macOS (cần Python 3.8 trở lên; chạy bằng sudo để đọc được serial của máy)</span>
curl -fsSLo itam_agent.py ${esc(origin)}/api/agent/script
sudo python3 itam_agent.py enroll --server ${esc(origin)} --code ${esc(code)}
sudo python3 itam_agent.py run</pre>`;

  $app.innerHTML = `
    <div class="page-head">
      <h1>Agent</h1>
    </div>

    <section class="panel table-panel">
      <div class="toolbar"><h2>Máy chờ xác nhận (${pending.length})</h2></div>
      <div class="table-scroll has-detail"><table>
        <thead><tr><th>Máy</th><th>Serial</th><th>Địa chỉ IP</th><th>Phần mềm</th><th>Báo cáo gần nhất</th><th>Vì sao chưa gắn</th><th></th></tr></thead>
        <tbody>
          ${pending.map(g => `
            <tr>
              <td class="wrap">${machine(g)}</td>
              <td class="mono muted">${g.serial_number ? esc(g.serial_number) : "Không đọc được"}</td>
              <td class="mono muted">${esc(g.ip_address || g.remote_ip || "")}</td>
              <td>${sw(g)}</td>
              <td class="mono muted">${seen(g)}</td>
              <td class="reason">${esc(g.pending_reason || "")}</td>
              <td><div class="row-actions">
                ${canCreate && g.last_seen ? btn("create", g, "Tạo tài sản", true) : ""}
                ${canLink ? btn("link", g, "Gắn vào tài sản có sẵn") : ""}
                ${canManage ? btn("revoke", g, "Thu hồi") : ""}
              </div></td>
            </tr>`).join("") || emptyRow(7, "Không có máy nào đang chờ. Máy do agent báo cáo mà chưa khớp được với tài sản nào sẽ hiện ở đây.")}
        </tbody>
      </table></div>
    </section>

    <section class="panel table-panel">
      <div class="toolbar"><h2>Agent đang báo cáo cho tài sản (${linked.length})</h2></div>
      <div class="table-scroll has-detail"><table>
        <thead><tr><th>Máy</th><th>Tài sản</th><th>Gắn nhờ</th><th>Địa chỉ IP</th><th>Phần mềm</th><th>Bản agent</th><th>Báo cáo gần nhất</th><th></th></tr></thead>
        <tbody>
          ${linked.map(g => `
            <tr>
              <td class="wrap">${machine(g)}</td>
              <td><a class="tape" href="#/assets/${g.asset.id}">${esc(g.asset.asset_tag)}</a></td>
              <td class="muted">${esc(MATCHED_BY[g.matched_by] || "")}</td>
              <td class="mono muted">${esc(g.ip_address || g.remote_ip || "")}</td>
              <td>${sw(g)}</td>
              <td class="mono muted">${esc(g.agent_version || "")}</td>
              <td class="mono muted">${seen(g)}</td>
              <td><div class="row-actions">
                ${canLink ? btn("unlink", g, "Bỏ gắn") : ""}
                ${canManage ? btn("revoke", g, "Thu hồi") : ""}
              </div></td>
            </tr>`).join("") || emptyRow(8, "Chưa có agent nào gắn với tài sản.")}
        </tbody>
      </table></div>
    </section>

    ${canManage ? `
    <section class="panel">
      <h2>Cài agent lên máy mới</h2>
      <form id="code-form" class="inline-form" novalidate>
        <label for="c-name"><span>Tên gợi nhớ cho mã kết nạp <span class="req">*</span></span>
          <input id="c-name" name="name" maxlength="150" placeholder="VD: Đợt cài phòng Kế toán tháng 12">
        </label>
        <button class="btn btn-primary">Tạo mã kết nạp</button>
      </form>
      ${shownCode ? `
      <div class="secret" id="new-code">
        <div>Mã kết nạp "${esc(shownCode.name)}" và các lệnh cài đã điền sẵn mã:</div>
        <div class="secret-line">
          <div class="secret-code">${esc(shownCode.code)}</div>
          <button type="button" class="btn btn-sm" data-copy="${esc(shownCode.code)}">Sao chép mã</button>
        </div>
        ${installSteps(shownCode.code)}
        <small class="field-hint">Một mã dùng được cho nhiều máy cho tới khi bị thu hồi; mã luôn xem lại được ở bảng Mã kết nạp bên dưới. Trên Linux và macOS, lệnh run chạy mãi và tự gửi báo cáo theo chu kỳ; muốn gửi một lần rồi thoát thì thêm --once.</small>
      </div>` : `
      <details class="install field-hint" style="margin-top:14px">
        <summary>Các lệnh cài agent</summary>
        ${installSteps("MÃ_KẾT_NẠP")}
      </details>`}
    </section>

    <section class="panel table-panel">
      <div class="toolbar"><h2>Mã kết nạp</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Tên</th><th>Mã</th><th>Người tạo</th><th>Ngày tạo</th><th class="wrap">Số agent đã kết nạp</th><th>Trạng thái</th><th></th></tr></thead>
        <tbody>
          ${codes.map(c => `
            <tr>
              <td class="wrap code-name">${esc(c.name)}</td>
              <td class="wrap">${codeCell(c)}</td>
              <td>${esc(c.created_by.full_name)}</td>
              <td class="wrap mono muted">${esc(fmtDate(c.created_at))}</td>
              <td class="mono">${c.agent_count}</td>
              <td>${c.revoked_at ? `<span class="led s-archived">Đã thu hồi</span>` : `<span class="led s-ready">Đang dùng được</span>`}</td>
              <td><div class="row-actions">
                ${c.code && !c.revoked_at ? `<button type="button" class="btn btn-sm" data-copy="${esc(c.code)}">Sao chép mã</button>
                <button type="button" class="btn btn-sm" data-install="${c.id}">Lệnh cài</button>` : ""}
                ${c.agent_count === 0
                  ? `<button class="btn btn-sm" data-act="delete-code" data-id="${c.id}">Xóa</button>`
                  : c.revoked_at ? "" : `<button class="btn btn-sm" data-act="revoke-code" data-id="${c.id}">Thu hồi</button>`}
              </div></td>
            </tr>`).join("") || emptyRow(7, "Chưa có mã kết nạp nào.")}
        </tbody>
      </table></div>
    </section>` : ""}

    ${revoked.length ? `
    <section class="panel table-panel">
      <div class="toolbar"><h2>Agent đã thu hồi (${revoked.length})</h2></div>
      <div class="table-scroll has-detail"><table>
        <thead><tr><th>Máy</th><th>Ngày kết nạp</th><th>Báo cáo cuối</th><th>Phần mềm</th><th></th></tr></thead>
        <tbody>
          ${revoked.map(g => `
            <tr>
              <td class="wrap">${machine(g)}</td>
              <td class="mono muted">${esc(fmtDate(g.enrolled_at))}</td>
              <td class="mono muted">${seen(g)}</td>
              <td>${sw(g)}</td>
              <td class="right">${canManage ? btn("delete", g, "Xóa khỏi danh sách") : ""}</td>
            </tr>`).join("")}
        </tbody>
      </table></div>
    </section>` : ""}

    ${canManage ? `
    <section class="panel table-panel">
      <div class="toolbar"><h2>Nhật ký</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Thời điểm</th><th>Người thao tác</th><th>Hành động</th><th>Đối tượng</th><th>Chi tiết</th><th>Từ địa chỉ</th></tr></thead>
        <tbody id="agent-log"></tbody>
      </table></div>
      <div class="table-foot" id="agent-log-foot"></div>
    </section>` : ""}`;

  const reload = () => viewAgents().catch(showError);
  const codeForm = $app.querySelector("#code-form");
  if (codeForm) {
    watchFieldErrors(codeForm);
    codeForm.onsubmit = async e => {
      e.preventDefault();
      if (!checkFields(codeForm, [{ name: "name", label: "tên gợi nhớ", required: true }])) return;
      try {
        const created = await api("/enrollment-codes", { method: "POST", body: formData(codeForm) });
        await viewAgents(created);
        document.getElementById("new-code")?.scrollIntoView({ block: "center" });
      } catch (err) {
        showFormError(codeForm, err);
      }
    };
  }

  $app.querySelectorAll("[data-copy]").forEach(el => (el.onclick = async () => {
    if (await copyText(el.dataset.copy)) toast("Đã sao chép mã kết nạp");
    else toast("Không sao chép được. Hãy bôi đen mã rồi nhấn Ctrl+C.", true);
  }));
  // Hiện lại khung lệnh cài đã điền sẵn mã của dòng này
  $app.querySelectorAll("[data-install]").forEach(el => (el.onclick = async () => {
    const c = codes.find(x => x.id === Number(el.dataset.install));
    try {
      await viewAgents(c);
      document.getElementById("new-code")?.scrollIntoView({ block: "center" });
    } catch (err) {
      showError(err);
    }
  }));

  // Mở / đóng dòng chi tiết ngay dưới máy. Mỗi lần mở đều tải lại để thấy báo cáo mới nhất.
  $app.querySelectorAll("[data-detail]").forEach(el => (el.onclick = async () => {
    const tr = el.closest("tr");
    const open = tr.nextElementSibling?.classList.contains("agent-detail") ? tr.nextElementSibling : null;
    if (open) {
      open.remove();
      el.setAttribute("aria-expanded", "false");
      return;
    }
    const row = document.createElement("tr");
    row.className = "agent-detail";
    row.innerHTML = `<td colspan="${tr.children.length}" class="wrap"><p class="note-hint">Đang tải…</p></td>`;
    tr.after(row);
    el.setAttribute("aria-expanded", "true");
    try {
      const d = await api(`/agents/${el.dataset.detail}`);
      if (!row.isConnected) return;  // người dùng đã đóng hoặc trang đã vẽ lại trong lúc chờ
      row.firstElementChild.innerHTML = agentDetail(d);
      bindSoftwareFilter(row);
    } catch (err) {
      if (!row.isConnected) return;  // dòng đã bị đóng: lỗi của lần tải này không còn liên quan
      row.remove();
      el.setAttribute("aria-expanded", "false");
      showError(err);
    }
  }));

  $app.querySelectorAll("[data-act]").forEach(el => (el.onclick = async () => {
    const act = el.dataset.act, id = Number(el.dataset.id);
    const g = agents.find(x => x.id === id);
    const name = g ? (g.hostname || `agent số ${g.id}`) : "";
    try {
      if (act === "create") {
        if (!confirm(`Tạo một tài sản mới từ máy ${name}? Serial, hãng và model lấy theo báo cáo của máy; sau đó sửa lại được như mọi tài sản.`)) return;
        const done = await api(`/agents/${id}/asset`, { method: "POST" });
        toast(`Đã tạo tài sản ${done.asset.asset_tag} từ máy ${name}`);
        location.hash = `#/assets/${done.asset.id}`;
        return;
      }
      if (act === "link") {
        // Server chỉ cho mỗi tài sản một agent (Agent.asset_id unique); agent bị thu hồi thì đã nhả tài sản
        linkDialog({
          name,
          about: [[g.manufacturer, g.model].filter(Boolean).join(" "), g.os_name,
            g.serial_number ? `S/N ${g.serial_number}` : ""].filter(Boolean).join(" · "),
          taken: new Map(agents.filter(x => x.asset && x.id !== g.id)
            .map(x => [x.asset.id, `Đã gắn với máy ${x.hostname || `agent số ${x.id}`}`])),
          url: `/agents/${id}/link`,
          done: reload,
        });
        return;
      }
      if (act === "unlink") {
        if (!confirm(`Bỏ gắn máy ${name} khỏi tài sản ${g.asset.asset_tag}? Hồ sơ kỹ thuật agent đã ghi cho tài sản này sẽ bị xóa; máy quay về danh sách chờ xác nhận.`)) return;
        await api(`/agents/${id}/unlink`, { method: "POST" });
        toast(`Đã bỏ gắn máy ${name}`);
      } else if (act === "revoke") {
        if (!confirm(`Thu hồi agent trên máy ${name}? Từ giờ báo cáo của nó bị từ chối; muốn dùng lại phải kết nạp lại bằng một mã kết nạp.`)) return;
        await api(`/agents/${id}/revoke`, { method: "POST" });
        AGENT_LOG.offset = 0;  // dòng nhật ký vừa ghi nằm ở trang đầu
        toast(`Đã thu hồi agent trên máy ${name}`);
      } else if (act === "delete") {
        await api(`/agents/${id}`, { method: "DELETE" });
        toast(`Đã xóa agent ${name} khỏi danh sách`);
      } else if (act === "revoke-code") {
        const c = codes.find(x => x.id === id);
        if (!confirm(`Thu hồi mã kết nạp "${c.name}"? Không kết nạp thêm được máy nào bằng mã này. ${c.agent_count} agent đã kết nạp vẫn hoạt động bình thường.`)) return;
        await api(`/enrollment-codes/${id}/revoke`, { method: "POST" });
        AGENT_LOG.offset = 0;
        toast(`Đã thu hồi mã kết nạp "${c.name}"`);
      } else if (act === "delete-code") {
        const c = codes.find(x => x.id === id);
        if (!confirm(`Xóa mã kết nạp "${c.name}"? Mã này chưa kết nạp máy nào; xóa xong không kết nạp được bằng mã này nữa.`)) return;
        await api(`/enrollment-codes/${id}`, { method: "DELETE" });
        toast(`Đã xóa mã kết nạp "${c.name}"`);
      }
    } catch (err) {
      showError(err);
    }
    reload();
  }));

  // Tải sau cùng, khi mọi nút của trang đã gắn sự kiện: nhật ký lỗi thì phần còn lại vẫn dùng được
  if (canManage) await refreshAuditLog(AGENT_LOG);
}

// Hộp chọn tài sản để gắn một máy chờ xác nhận (nút "Gắn vào tài sản có sẵn"), dùng chung cho
// trang Agent và trang Thiết bị quét. Mở ra là thấy các tài sản mới nhất; gõ vào ô tìm thì hỏi lại
// server (tìm theo mã, tên, serial, người giữ, giống trang Tài sản). Tài sản đã gắn với một máy khác
// cùng loại nguồn vẫn hiện nhưng không chọn được, để người dùng hiểu vì sao không thấy nó trong số
// chọn được. Gắn xong thì gọi done() để vẽ lại trang.
//   name, about: tên máy và dòng mô tả hiện ở đầu hộp;  noun: "máy" (agent) hoặc "thiết bị" (quét mạng)
//   taken: Map id tài sản → câu hiện ở dòng không chọn được;  url: route gắn, nhận { asset_tag }
const PICK_SIZE = 30;
function linkDialog({ name, about, taken, url, done, noun = "máy" }) {

  const dlg = document.createElement("dialog");
  dlg.className = "pick-dialog";
  dlg.setAttribute("aria-labelledby", "pick-title");
  dlg.innerHTML = `
    <form novalidate>
      <div class="modal-head"><h3 id="pick-title">Gắn ${noun} vào tài sản có sẵn</h3></div>
      <div class="modal-body">
        <div>
          <div class="cell-name mono">${esc(name)}</div>
          ${about ? `<div class="cell-sub">${esc(about)}</div>` : ""}
        </div>
        <label class="search">${icon("search")}
          <input name="q" placeholder="Tìm theo mã, tên, serial, hãng, model hoặc người giữ" autocomplete="off"
                 aria-label="Tìm tài sản" aria-controls="pick-list" autofocus>
        </label>
        <div class="pick-list" id="pick-list" role="listbox" aria-label="Tài sản"></div>
        <p class="pick-status note-hint" aria-live="polite">Đang tải…</p>
        <p class="field-error" role="alert" hidden></p>
      </div>
      <div class="modal-foot">
        <button type="button" class="btn" data-cancel>Hủy</button>
        <button type="submit" class="btn btn-primary" disabled>Gắn vào tài sản</button>
      </div>
    </form>`;
  $app.append(dlg);

  const form = dlg.querySelector("form");
  const input = form.elements.q;
  const list = dlg.querySelector(".pick-list");
  const status = dlg.querySelector(".pick-status");
  const error = dlg.querySelector(".field-error");
  const submit = form.querySelector("[type=submit]");
  // stale: ô tìm vừa đổi mà danh sách chưa lọc lại. Lúc đó không cho gắn, để Enter ngay sau khi gõ
  // (hoặc máy quét mã vạch tự gửi Enter) không gắn nhầm vào tài sản đang chọn từ danh sách cũ.
  let items = [], selected = null, seq = 0, timer, stale = false;

  const holderText = a => a.assigned_employee?.full_name || a.assigned_location?.name || "Chưa giao";
  const choosable = () => [...list.querySelectorAll('[role=option]:not([aria-disabled="true"])')];

  function select(id, scroll) {
    selected = items.find(a => a.id === id && !taken.has(a.id)) || null;
    list.querySelectorAll("[role=option]").forEach(el =>
      el.setAttribute("aria-selected", String(Number(el.dataset.id) === selected?.id)));
    submit.disabled = !selected || stale;
    submit.textContent = selected ? `Gắn vào ${selected.asset_tag}` : "Gắn vào tài sản";
    error.hidden = true;
    if (selected) {
      input.setAttribute("aria-activedescendant", `pick-${selected.id}`);
      if (scroll) document.getElementById(`pick-${selected.id}`)?.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  async function load() {
    const q = input.value.trim();
    const mine = ++seq;
    status.textContent = q ? "Đang tìm…" : "Đang tải…";
    try {
      const page = await api(`/assets?size=${PICK_SIZE}${q ? `&q=${encodeURIComponent(q)}` : ""}`);
      if (mine !== seq || !dlg.isConnected) return;  // đã có lần gõ mới hơn, hoặc hộp đã đóng
      stale = false;
      items = page.items;
      list.innerHTML = items.map(a => {
        const by = taken.get(a.id);
        const sub = [subline(a), a.serial_number ? `S/N ${a.serial_number}` : ""].filter(Boolean).join(" · ");
        return `
          <div class="pick-row" role="option" id="pick-${a.id}" data-id="${a.id}" aria-selected="false"
               ${by ? 'aria-disabled="true"' : ""}>
            <span class="tape">${esc(a.asset_tag)}</span>
            <div class="pick-main">
              <div class="cell-name">${esc(a.name)}</div>
              ${sub ? `<div class="cell-sub">${esc(sub)}</div>` : ""}
            </div>
            <div class="pick-side">
              ${by ? `<div class="cell-sub">${esc(by)}</div>`
                   : `${led(a.status)}<div class="cell-sub">${esc(holderText(a))}</div>`}
            </div>
          </div>`;
      }).join("");
      list.hidden = !items.length;
      status.textContent = !page.total
        ? (q ? `Không có tài sản nào khớp "${q}".` : "Chưa có tài sản nào.")
        : page.total > items.length
          ? `Đang hiện ${items.length} trên ${page.total} tài sản${q ? " khớp" : " mới nhất"}. Gõ thêm để thu hẹp.`
          : `${page.total} tài sản${q ? " khớp" : ""}.`;
      // Giữ lựa chọn cũ nếu vẫn còn trong kết quả; còn đúng một tài sản chọn được thì chọn luôn
      const left = choosable();
      const keep = selected && items.some(a => a.id === selected.id) ? selected.id : null;
      select(keep ?? (q && left.length === 1 ? Number(left[0].dataset.id) : null), false);
    } catch (err) {
      if (mine !== seq || !dlg.isConnected) return;
      if (err.authRequired) { dlg.close(); return; }
      status.textContent = err.message;
    }
  }

  input.oninput = () => {
    stale = true;
    submit.disabled = true;
    seq++;  // bỏ kết quả của lần tìm đang chạy dở: nó ứng với chữ cũ
    clearTimeout(timer);
    timer = setTimeout(load, 250);
  };
  // Mũi tên lên/xuống trong ô tìm để đổi tài sản đang chọn, Enter để gắn
  input.onkeydown = e => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const opts = choosable();
    if (!opts.length) return;
    const at = opts.findIndex(el => Number(el.dataset.id) === selected?.id);
    const next = at < 0 ? (e.key === "ArrowDown" ? 0 : opts.length - 1)
      : Math.min(opts.length - 1, Math.max(0, at + (e.key === "ArrowDown" ? 1 : -1)));
    select(Number(opts[next].dataset.id), true);
  };
  // Giữ focus ở ô tìm khi bấm vào danh sách (để gõ tiếp được), và bấm đúp không bôi đen chữ
  list.onmousedown = e => e.preventDefault();
  list.onclick = e => {
    const row = e.target.closest("[role=option]");
    if (row && row.getAttribute("aria-disabled") !== "true") select(Number(row.dataset.id), false);
  };
  list.ondblclick = e => {
    const row = e.target.closest("[role=option]");
    if (row && row.getAttribute("aria-disabled") !== "true") form.requestSubmit();
  };

  form.onsubmit = async e => {
    e.preventDefault();
    if (!selected || stale || submit.disabled) return;
    submit.disabled = true;
    try {
      const res = await api(url, { method: "POST", body: { asset_tag: selected.asset_tag } });
      dlg.close();
      toast(`Đã gắn ${noun} ${name} vào tài sản ${res.asset.asset_tag}`);
      done();
    } catch (err) {
      if (err.authRequired) { dlg.close(); return; }
      error.textContent = err.message;
      error.hidden = false;
      submit.disabled = false;
    }
  };
  form.querySelector("[data-cancel]").onclick = () => dlg.close();
  dlg.onclick = e => { if (e.target === dlg) dlg.close(); };  // bấm ra nền tối bên ngoài thì đóng
  dlg.onclose = () => { clearTimeout(timer); dlg.remove(); };

  dlg.showModal();
  load();
}

// ===================== Thông tin xác thực dùng để quét (NV-1.1.1) =====================
// Loại của một bộ: cùng mã với CredentialKind trong app/schemas.py và CRED_KINDS trong app/models.py
const CRED_KINDS = { winrm: "Windows (WinRM)", ssh: "SSH", snmp_v2c: "SNMP v2c", snmp_v3: "SNMP v3" };
const SNMP_AUTH = { SHA: "SHA", SHA256: "SHA-256", MD5: "MD5" };
const SNMP_PRIV = { AES: "AES", DES: "DES" };
const SNMP_V3_MIN_PASSWORD = 8;  // cùng quy tắc với server (SNMP_V3_MIN_PASSWORD trong app/schemas.py)
// Nhật ký kiểm toán: hành động (audit_log.action) và tên trường (audit_log_change.field)
const AUDIT_ACTIONS = { create: "Thêm", view: "Xem", update: "Sửa", delete: "Xóa", test: "Thử kết nối", use: "Dùng khi quét", revoke: "Thu hồi" };
const CRED_LOG_FIELDS = {
  name: "Tên", kind: "Loại", username: "Tài khoản", auth_protocol: "Thuật toán xác thực",
  priv_protocol: "Mã hóa", secret: "Giá trị bí mật",
};

// Phần dùng chung của ba bảng nhật ký kiểm toán (Thông tin xác thực, Agent, Mục tiêu và lịch quét):
// sáu cột Thời điểm, Người thao tác, ba ô riêng của từng bảng, Từ địa chỉ; mới nhất trước, có phân
// trang. `log` giữ trạng thái và cách vẽ của một bảng:
//   url     đường dẫn API đọc (trả {items, total})
//   id      id của <tbody>; hàng phân trang là phần tử có id `${id}-foot`
//   size    số dòng mỗi trang
//   offset  trang đang xem, giữ nguyên khi màn hình vẽ lại
//   cells   hàm (dòng nhật ký) → HTML của ba ô giữa: Hành động, Đối tượng, Chi tiết
//   empty   câu hiện khi chưa có dòng nào
// Mọi giá trị trong một dòng nhật ký (tên, giá trị trước và sau) là chuỗi do người dùng hoặc máy
// bị quản lý đưa vào: hàm `cells` phải cho chúng qua esc().
async function refreshAuditLog(log) {
  const page = await api(`${log.url}?limit=${log.size}&offset=${log.offset}`);
  const rows = document.getElementById(log.id);
  if (!rows) return;  // đã sang trang khác trong lúc chờ
  if (!page.items.length && log.offset > 0) {  // trang đang xem không còn dòng nào
    log.offset = 0;
    return refreshAuditLog(log);
  }
  rows.innerHTML = page.items.map(l => `
    <tr>
      <td class="mono muted">${esc(fmtDate(l.created_at))}</td>
      <td>${l.actor ? `${esc(l.actor.full_name)}<div class="cell-sub mono">${esc(l.actor.username)}</div>` : `<span class="muted">Hệ thống</span>`}</td>${log.cells(l)}
      <td class="mono muted">${l.actor_ip ? esc(l.actor_ip) : "Không rõ"}</td>
    </tr>`).join("") || emptyRow(6, log.empty);

  const foot = document.getElementById(`${log.id}-foot`);
  const from = page.total ? log.offset + 1 : 0;
  const pages = Math.max(1, Math.ceil(page.total / log.size));
  const current = Math.floor(log.offset / log.size) + 1;
  foot.innerHTML = `
    <span>Hiển thị ${from}-${log.offset + page.items.length} trong ${page.total}</span>
    <div class="pager">
      <button class="btn btn-sm" id="${log.id}-prev" ${current <= 1 ? "disabled" : ""}>Trang trước</button>
      <span>Trang ${current}/${pages}</span>
      <button class="btn btn-sm" id="${log.id}-next" ${current >= pages ? "disabled" : ""}>Trang sau</button>
    </div>`;
  foot.querySelector(`#${log.id}-prev`).onclick = () => { log.offset -= log.size; refreshAuditLog(log).catch(showError); };
  foot.querySelector(`#${log.id}-next`).onclick = () => { log.offset += log.size; refreshAuditLog(log).catch(showError); };
}

// Chữ "(đã xóa)" sau tên của một đối tượng không còn trong database
function deletedMark(l) {
  return l.object_deleted ? ` <span class="muted">(đã xóa)</span>` : "";
}

const CRED_LOG = {
  url: "/scan-credentials/audit-log", id: "cred-log", size: 20, offset: 0,
  empty: "Chưa có dòng nhật ký nào.",
  cells: l => `
      <td>${esc(AUDIT_ACTIONS[l.action] || l.action)}</td>
      <td class="wrap">${l.object_name ? esc(l.object_name) : `Bộ số ${l.object_id}`}${deletedMark(l)}</td>
      <td class="wrap cred-changes">${credLogDetail(l)}</td>`,
};

// Một dòng thay đổi của nhật ký thành chữ. Giá trị bí mật không bao giờ có trong nhật ký, chỉ có "đã đổi".
// Ô "Chi tiết" của một dòng nhật ký: thay đổi của dòng "Sửa", máy và kết quả của dòng "Thử kết nối",
// phiên quét của dòng "Dùng khi quét"
function credLogDetail(l) {
  if (l.action === "update") return l.changes.map(c => `<div>${esc(credChangeText(c))}</div>`).join("");
  if (l.action === "test" && l.test) {
    return `<div><span class="mono">${esc(l.test.host)}</span>: ${l.test.succeeded ? "kết nối được" : "không kết nối được"}</div>`
      + (l.test.message ? `<div class="muted">${esc(l.test.message)}</div>` : "");
  }
  if (l.action === "use") {
    return l.changes.filter(c => c.field === "scan_run" && c.new_value).map(c => {
      const id = /^#(\d+)/.exec(c.new_value)?.[1];
      const text = `Phiên quét ${esc(c.new_value)}`;
      return `<div>${id && can("scan.view") ? `<a href="#/discovery/runs/${id}">${text}</a>` : text}</div>`;
    }).join("");
  }
  return "";
}

function credChangeText(c) {
  const label = CRED_LOG_FIELDS[c.field] || c.field;
  if (c.field === "secret") return `${label}: đã đổi`;
  const show = v => v == null ? (c.field === "priv_protocol" ? "không mã hóa" : "trống")
    : c.field === "kind" ? (CRED_KINDS[v] || v) : c.field === "auth_protocol" ? (SNMP_AUTH[v] || v) : v;
  return `${label}: ${show(c.old_value)} → ${show(c.new_value)}`;
}

async function viewScanCredentials() {
  const creds = await api("/scan-credentials");
  const account = c => c.kind === "snmp_v2c" ? `<span class="muted">Không có</span>`
    : `<span class="mono">${esc(c.username)}</span>${c.kind === "snmp_v3"
      ? `<div class="cell-sub">${esc(SNMP_AUTH[c.auth_protocol] || c.auth_protocol)} · ${c.priv_protocol ? `mã hóa ${esc(SNMP_PRIV[c.priv_protocol] || c.priv_protocol)}` : "không mã hóa"}</div>` : ""}`;

  $app.innerHTML = `
    <div class="page-head">
      <div>
        <h1>Thông tin xác thực dùng để quét</h1>
        <p class="subtitle">Tài khoản Windows, tài khoản và khóa SSH, chuỗi SNMP mà máy chủ dùng để đăng nhập thiết bị khi quét mạng. Giá trị bí mật được mã hóa khi lưu và không xem lại được.</p>
      </div>
      <a class="btn btn-primary" href="#/discovery/credentials/new">+ Thêm thông tin xác thực</a>
    </div>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Bộ thông tin xác thực (${creds.length})</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Tên gợi nhớ</th><th>Loại</th><th>Tài khoản</th><th>Đang dùng bởi</th><th>Dùng gần nhất</th><th></th></tr></thead>
        <tbody id="cred-rows">
          ${creds.map(c => `
            <tr>
              <td class="wrap"><div class="cell-name">${esc(c.name)}</div></td>
              <td>${esc(CRED_KINDS[c.kind] || c.kind)}</td>
              <td>${account(c)}</td>
              <td class="wrap cred-targets">${c.targets.length ? esc(c.targets.join(", ")) : `<span class="muted">Chưa gắn mục tiêu nào</span>`}</td>
              <td class="mono muted">${c.last_used_at ? esc(fmtDate(c.last_used_at)) : "Chưa dùng"}</td>
              <td><div class="row-actions">
                <a class="btn btn-sm" href="#/discovery/credentials/${c.id}">Xem / sửa</a>
                <button class="btn btn-sm" data-del="${c.id}">Xóa</button>
              </div></td>
            </tr>`).join("") || emptyRow(6, 'Chưa có bộ thông tin xác thực nào. Bấm "+ Thêm thông tin xác thực" để nhập bộ đầu tiên.')}
        </tbody>
      </table></div>
    </section>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Nhật ký truy cập thông tin xác thực</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Thời điểm</th><th>Người thao tác</th><th>Hành động</th><th>Bộ thông tin</th><th>Chi tiết</th><th>Từ địa chỉ</th></tr></thead>
        <tbody id="cred-log"></tbody>
      </table></div>
      <div class="table-foot" id="cred-log-foot"></div>
    </section>`;

  $app.querySelector("#cred-rows").onclick = async e => {
    const btn = e.target.closest("[data-del]");
    if (!btn) return;
    const c = creds.find(x => x.id === Number(btn.dataset.del));
    if (!confirm(`Xóa bộ thông tin xác thực "${c.name}"? Giá trị bí mật đã lưu của bộ này bị xóa hẳn, không khôi phục được.`)) return;
    try {
      await api(`/scan-credentials/${c.id}`, { method: "DELETE" });
      toast(`Đã xóa bộ thông tin xác thực "${c.name}"`);
    } catch (err) {
      showError(err);  // còn mục tiêu quét dùng: server từ chối và nêu tên mục tiêu
    }
    viewScanCredentials().catch(showError);
  };
  await refreshAuditLog(CRED_LOG);
}

// Khối "Thử kết nối" của form sửa. Bộ SSH đi hai bước khi máy đích chưa có khóa máy chủ đã duyệt:
// lần gọi đầu server không gửi bí mật mà chỉ trả dấu vân tay (needs_host_key_confirmation); người
// dùng đối chiếu rồi xác nhận thì gọi lại kèm đúng dấu vân tay đó.
function bindCredentialTest(saved) {
  const form = $app.querySelector("#test-form");
  const out = $app.querySelector("#test-result");
  const button = form.querySelector("#test-run");
  watchFieldErrors(form);

  const send = async (host, sshHostKey) => {
    button.disabled = true;
    button.textContent = "Đang thử…";
    out.innerHTML = `<p class="muted">Đang kết nối tới ${esc(host)}. Máy không trả lời thì có thể phải chờ gần một phút.</p>`;
    try {
      const body = { host };
      if (sshHostKey) body.ssh_host_key = sshHostKey;
      show(host, await api(`/scan-credentials/${saved.id}/test`, { method: "POST", body }));
    } catch (err) {
      out.innerHTML = "";
      showFormError(form, err);  // địa chỉ sai dạng hoặc nằm trong danh sách loại trừ: báo tại ô
    } finally {
      button.disabled = false;
      button.textContent = "Thử kết nối";
    }
  };
  const show = (host, r) => {
    const detail = `<span class="muted">${esc(SCAN_PROTOCOLS[r.protocol] || r.protocol)} tới <span class="mono">${esc(host)}</span>, ${Number(r.seconds).toFixed(1)} giây</span>`;
    if (r.needs_host_key_confirmation && r.ssh_host_key) {
      out.innerHTML = `
        <span class="led s-maintenance">Chưa đăng nhập: cần xác nhận khóa máy chủ SSH</span>
        <p>${esc(r.message)}</p>
        <div class="fingerprint mono">${esc(r.ssh_host_key)}</div>
        <p class="field-hint">Xác nhận chỉ dùng cho đúng lần thử này. Muốn phiên quét đăng nhập được máy này thì duyệt khóa ở kết quả của một phiên quét.</p>
        <div class="row-actions">
          <button class="btn btn-primary" id="test-confirm">Khóa đúng, đăng nhập thử</button>
          <button class="btn" id="test-cancel">Hủy</button>
        </div>`;
      out.querySelector("#test-confirm").onclick = () => send(host, r.ssh_host_key);
      out.querySelector("#test-cancel").onclick = () => { out.innerHTML = ""; };
      return;
    }
    out.innerHTML = `
      <span class="led ${r.ok ? "s-ready" : "s-broken"}">${r.ok ? "Kết nối được" : "Không kết nối được"}</span>
      <p>${esc(r.message)}</p>
      ${r.ssh_host_key ? `<div class="cell-sub">Khóa máy chủ SSH máy này đưa ra: <span class="mono fingerprint">${esc(r.ssh_host_key)}</span></div>` : ""}
      ${detail}`;
  };
  form.onsubmit = e => {
    e.preventDefault();
    if (!checkFields(form, [{ name: "host", label: "máy cần thử", required: true }])) return;
    send(form.host.value.trim());
  };
}

// Form thêm / sửa một bộ. Mở form sửa là gọi GET /scan-credentials/{id}, server ghi một dòng "Xem"
// vào nhật ký. Giá trị bí mật đang lưu không bao giờ về tới trình duyệt: các ô bí mật luôn trống,
// để trống khi sửa nghĩa là giữ nguyên.
async function viewScanCredentialForm(id) {
  const saved = id ? await api(`/scan-credentials/${id}`) : null;
  // Giá trị đang nhập của các ô theo loại; giữ lại khi đổi loại hay đổi cách đăng nhập để không phải gõ lại
  const draft = {
    username: saved?.username ?? "", auth_protocol: saved?.auth_protocol ?? "SHA",
    priv_protocol: saved?.priv_protocol ?? "", ssh_auth: saved?.ssh_auth ?? "password",
  };

  $app.innerHTML = `
    <div>
      <a class="back" href="#/discovery/credentials">← Thông tin xác thực</a>
      <h1>${id ? "Sửa thông tin xác thực" : "Thêm thông tin xác thực"}</h1>
    </div>
    <form id="cred-form" class="panel" novalidate autocomplete="off">
      <div class="form-grid">
        <label for="c-name"><span>Tên gợi nhớ <span class="req">*</span></span>
          <input id="c-name" name="name" maxlength="150" value="${esc(saved?.name ?? "")}" placeholder="VD: AD dịch vụ quét">
        </label>
        <label for="c-kind"><span>Loại <span class="req">*</span></span>
          <select id="c-kind" name="kind">
            ${Object.entries(CRED_KINDS).map(([k, label]) => `<option value="${k}" ${k === (saved?.kind ?? "winrm") ? "selected" : ""}>${label}</option>`).join("")}
          </select>
        </label>
      </div>
      <div class="form-grid cred-kind-fields" id="cred-kind-fields"></div>
      <small class="field-hint" id="cred-secret-hint"></small>
      ${id ? `<small class="field-hint">${saved.targets.length
        ? `Mục tiêu quét đang dùng bộ này: ${esc(saved.targets.join(", "))}.` : "Chưa có mục tiêu quét nào dùng bộ này."}</small>` : ""}
      <div class="form-actions">
        <button class="btn btn-primary">${id ? "Lưu thay đổi" : "Thêm thông tin xác thực"}</button>
        <a class="btn" href="#/discovery/credentials">Hủy</a>
      </div>
    </form>
    ${id ? `
    <section class="panel" id="cred-test">
      <h2>Thử kết nối</h2>
      <p class="field-hint">Đăng nhập thử một máy bằng giá trị bí mật đang lưu của bộ này rồi ngắt ngay, không thu thập gì. Thay đổi chưa lưu ở form trên không được dùng. Mỗi lần thử ghi một dòng vào nhật ký.</p>
      <form id="test-form" class="inline-form" novalidate autocomplete="off">
        <label for="t-host"><span>Máy cần thử <span class="req">*</span></span>
          <input id="t-host" name="host" maxlength="255" spellcheck="false" placeholder="VD: 10.10.3.15 hoặc may-chu-01.congty.local">
        </label>
        <button class="btn" id="test-run">Thử kết nối</button>
      </form>
      <div class="test-result" id="test-result" aria-live="polite"></div>
    </section>` : ""}`;
  if (id) bindCredentialTest(saved);

  const form = $app.querySelector("#cred-form");
  const box = $app.querySelector("#cred-kind-fields");
  const hint = $app.querySelector("#cred-secret-hint");
  watchFieldErrors(form);

  // Khi nào bắt buộc nhập bí mật: thêm mới, hoặc bí mật đang lưu không còn hợp với cấu hình mới.
  // Server kiểm tra lại đúng các điều kiện này (routes/scan_credentials.py).
  const secretRequired = () => {
    if (!id) return true;
    const kind = form.kind.value;
    if (kind !== saved.kind) return true;
    if (kind === "ssh") return !!saved.ssh_auth && draft.ssh_auth !== saved.ssh_auth;
    if (kind === "snmp_v3") return !!draft.priv_protocol !== !!saved.priv_protocol;
    return false;
  };

  const renderKindFields = () => {
    const kind = form.kind.value;
    const need = secretRequired();
    const star = need ? ' <span class="req">*</span>' : "";
    const keep = need ? "" : "Để trống nếu giữ nguyên";
    const text = (name, label, attrs = "") => `
      <label for="c-${name}"><span>${label} <span class="req">*</span></span>
        <input id="c-${name}" name="${name}" maxlength="150" value="${esc(draft[name] ?? "")}" autocomplete="off" spellcheck="false" ${attrs}>
      </label>`;
    // autocomplete="new-password": trình duyệt không tự điền mật khẩu đăng nhập ITAM vào đây
    const secret = (name, label, max, required = need, placeholder = keep) => `
      <label for="c-${name}"><span>${label}${required ? ' <span class="req">*</span>' : ""}</span>
        <input id="c-${name}" name="${name}" type="password" maxlength="${max}" autocomplete="new-password" placeholder="${placeholder}">
      </label>`;
    const select = (name, label, options) => `
      <label for="c-${name}"><span>${label}</span>
        <select id="c-${name}" name="${name}">
          ${options.map(([v, l]) => `<option value="${v}" ${v === draft[name] ? "selected" : ""}>${l}</option>`).join("")}
        </select>
      </label>`;

    if (kind === "winrm") {
      box.innerHTML = text("username", "Tài khoản", 'placeholder="VD: CONGTY\\svc-quet hoặc svc-quet@congty.local"')
        + secret("password", "Mật khẩu", 256);
    } else if (kind === "ssh") {
      box.innerHTML = text("username", "Tài khoản", 'placeholder="VD: itam-scan"')
        + select("ssh_auth", "Cách đăng nhập", [["password", "Mật khẩu"], ["key", "Khóa riêng"]])
        + (draft.ssh_auth === "key"
          ? `<label class="full" for="c-private_key"><span>Khóa riêng${star}</span>
               <textarea id="c-private_key" name="private_key" class="key-input" maxlength="20000" rows="8" autocomplete="off" spellcheck="false"
                 placeholder="${need ? "Dán toàn bộ nội dung tệp khóa riêng, từ dòng -----BEGIN … PRIVATE KEY-----" : "Để trống nếu giữ nguyên"}"></textarea>
             </label>` + secret("passphrase", "Passphrase của khóa (nếu có)", 256, false, "")
          : secret("password", "Mật khẩu", 256));
    } else if (kind === "snmp_v2c") {
      box.innerHTML = secret("community", "Chuỗi community", 255);
    } else {
      box.innerHTML = text("username", "Tên bảo mật (security name)", 'placeholder="VD: itam-snmp"')
        + select("auth_protocol", "Thuật toán xác thực", Object.entries(SNMP_AUTH))
        + secret("auth_password", "Mật khẩu xác thực", 256)
        + select("priv_protocol", "Mã hóa", [["", "Không mã hóa"], ...Object.entries(SNMP_PRIV)])
        + (draft.priv_protocol ? secret("priv_password", "Mật khẩu mã hóa", 256) : "");
    }
    // Bí mật đã gõ dở thì giữ lại sau khi vẽ lại (đặt qua .value, không chèn vào HTML)
    for (const el of box.querySelectorAll('input[type="password"], textarea')) el.value = draft[el.name] ?? "";

    hint.textContent = !id ? "Giá trị bí mật được mã hóa khi lưu. Lưu xong không xem lại được, chỉ nhập giá trị mới để thay."
      : kind !== saved.kind ? "Đổi loại thì phải nhập giá trị bí mật mới."
      : need ? (kind === "ssh" ? "Đổi cách đăng nhập thì phải nhập giá trị bí mật mới."
        : "Bật hoặc tắt mã hóa thì phải nhập lại mật khẩu xác thực" + (draft.priv_protocol ? " và mật khẩu mã hóa." : "."))
      : "Giá trị bí mật đang lưu không xem lại được. Để trống các ô bí mật thì giữ nguyên; đã nhập thì phải nhập đủ, giá trị mới thay hẳn giá trị cũ.";
  };
  const remember = () => { for (const el of box.querySelectorAll("[name]")) draft[el.name] = el.value; };

  box.addEventListener("input", remember);
  box.addEventListener("change", e => {
    remember();
    // Hai ô chọn này quyết định form có những ô bí mật nào
    if (e.target.name === "ssh_auth" || e.target.name === "priv_protocol") renderKindFields();
  });
  form.kind.addEventListener("change", renderKindFields);
  renderKindFields();

  form.onsubmit = async e => {
    e.preventDefault();
    remember();
    const kind = form.kind.value;
    const need = secretRequired();
    const rules = [{ name: "name", label: "tên gợi nhớ", required: true }];
    if (kind !== "snmp_v2c") rules.push({ name: "username", label: kind === "snmp_v3" ? "tên bảo mật (security name)" : "tài khoản", required: true });
    let ok = checkFields(form, rules);
    // Ô bí mật không qua checkFields: hàm đó bỏ khoảng trắng hai đầu, còn bí mật phải giữ nguyên văn
    const val = name => form.elements[name]?.value ?? "";
    const bad = (name, message) => { markInvalid(form.elements[name], message, ok); ok = false; };
    const body = { name: form.name.value, kind };
    if (kind !== "snmp_v2c") body.username = val("username");
    if (kind === "winrm" || (kind === "ssh" && draft.ssh_auth === "password")) {
      if (val("password")) body.password = val("password");
      else if (need) bad("password", "Chưa nhập mật khẩu.");
    } else if (kind === "ssh") {
      if (val("private_key")) {
        body.private_key = val("private_key");
        if (val("passphrase")) body.passphrase = val("passphrase");
      } else if (need) bad("private_key", "Chưa dán khóa riêng.");
      else if (val("passphrase")) bad("private_key", "Passphrase chỉ dùng cùng khóa riêng: dán cả khóa riêng vào ô này.");
    } else if (kind === "snmp_v2c") {
      if (val("community")) body.community = val("community");
      else if (need) bad("community", "Chưa nhập chuỗi community.");
    } else {
      body.auth_protocol = val("auth_protocol");
      body.priv_protocol = val("priv_protocol") || null;
      const auth = val("auth_password"), priv = val("priv_password");
      const tooShort = v => v && v.length < SNMP_V3_MIN_PASSWORD;
      if (auth) body.auth_password = auth;
      if (priv) body.priv_password = priv;
      if (!auth && (need || priv)) bad("auth_password", priv && !need ? "Đổi mật khẩu mã hóa thì phải nhập lại cả mật khẩu xác thực." : "Chưa nhập mật khẩu xác thực.");
      else if (tooShort(auth)) bad("auth_password", `Mật khẩu xác thực SNMP v3 cần ít nhất ${SNMP_V3_MIN_PASSWORD} ký tự.`);
      if (body.priv_protocol) {
        if (!priv && (need || auth)) bad("priv_password", "Chưa nhập mật khẩu mã hóa.");
        else if (tooShort(priv)) bad("priv_password", `Mật khẩu mã hóa SNMP v3 cần ít nhất ${SNMP_V3_MIN_PASSWORD} ký tự.`);
      }
    }
    if (!ok) return;
    try {
      const out = await api(id ? `/scan-credentials/${id}` : "/scan-credentials", { method: id ? "PUT" : "POST", body });
      toast(id ? `Đã lưu thay đổi của "${out.name}"` : `Đã thêm bộ thông tin xác thực "${out.name}"`);
      location.hash = "#/discovery/credentials";
    } catch (err) {
      showFormError(form, err);
    }
  };
}

// ===================== Mục tiêu quét, danh sách loại trừ, lịch quét (NV-1.1.2) =====================
// Kiểu lịch: cùng mã với ScheduleKind trong app/schemas.py
const SCHEDULE_KINDS = { none: "Không có lịch", once: "Chạy một lần", interval: "Lặp theo chu kỳ", weekly: "Theo tuần" };
const WEEKDAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];  // 0 = thứ Hai … 6 = Chủ nhật, như phía server
const WEEKDAY_NAMES = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"];
const INTERVAL_UNITS = [["1", "phút"], ["60", "giờ"], ["1440", "ngày"]];
// Cùng giới hạn với server (SCAN_INTERVAL_MIN_MINUTES / SCAN_INTERVAL_MAX_MINUTES trong app/schemas.py)
const SCAN_INTERVAL_MIN_MINUTES = 5;
const SCAN_INTERVAL_MAX_MINUTES = 365 * 24 * 60;
const TARGET_ADDRESS_PREVIEW = 4;  // số dòng địa chỉ hiện sẵn ở bảng; phần còn lại nằm trong ô mở rộng

// Thời điểm của lịch là giờ máy chủ, không kèm múi giờ: "2026-12-25T08:00:00". Tách chuỗi chứ không
// qua Date, để múi giờ của trình duyệt không làm lệch giờ hiện ra.
function serverMoment(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(s || "");
  return m ? { date: `${m[3]}/${m[2]}/${m[1]}`, time: `${m[4]}:${m[5]}` } : { date: "", time: "" };
}
function fmtServerMinute(s) {
  const m = serverMoment(s);
  return m.date ? `${m.date} ${m.time}` : (s || "");
}

// Bảng "Nhật ký thay đổi" cuối màn: mọi lần thêm, sửa, bật, tắt, xóa một mục tiêu và thêm, xóa một
// dòng loại trừ. Ai có scan.view đều đọc được (kể cả Kiểm toán); bảng chỉ để đọc, không có nút nào.
// Loại đối tượng: cùng mã với AUDIT_SCAN_TARGET / AUDIT_SCAN_EXCLUSION trong app/models.py.
const TARGET_LOG_OBJECTS = { scan_target: "mục tiêu", scan_exclusion: "dòng loại trừ" };
// Tên trường (audit_log_change.field) theo từng loại đối tượng. Mục tiêu: các khóa của
// scan_targets.audit_fields (app/services/scan_targets.py), thêm khóa ở đó thì thêm nhãn ở đây.
// Dòng loại trừ: địa chỉ được ghi dưới tên trường "name", ghi chú dưới "note" (routes/scan_targets.py).
const TARGET_LOG_FIELDS = {
  scan_target: {
    name: "Tên", enabled: "Trạng thái bật tắt", addresses: "Danh sách địa chỉ",
    credentials: "Bộ thông tin xác thực theo thứ tự thử", schedule: "Lịch",
  },
  scan_exclusion: { name: "Địa chỉ", note: "Ghi chú" },
};

// Ô "Hành động". Bật / tắt không phải là một hành động riêng trong nhật ký: đó là dòng "update" chỉ
// đổi trường enabled (PUT /scan-targets/{id}/enabled), giá trị "bật" / "tắt" do
// scan_targets.audit_fields viết.
function targetLogAction(l) {
  const only = l.action === "update" && l.changes.length === 1 && l.changes[0].field === "enabled"
    ? l.changes[0].new_value : null;
  const verb = only === "bật" ? "Bật" : only === "tắt" ? "Tắt" : AUDIT_ACTIONS[l.action] || l.action;
  return `${verb} ${TARGET_LOG_OBJECTS[l.object_type] || l.object_type}`;
}

// Ô "Đối tượng": tên mục tiêu hoặc địa chỉ của dòng loại trừ; đã xóa thì vẫn hiện tên, kèm "(đã xóa)"
function targetLogObject(l) {
  const name = l.object_name
    || (l.object_type === "scan_exclusion" ? `Dòng loại trừ số ${l.object_id}` : `Mục tiêu số ${l.object_id}`);
  return `<span${l.object_type === "scan_exclusion" && l.object_name ? ` class="mono"` : ""}>${esc(name)}</span>${deletedMark(l)}`;
}

// Ô "Thay đổi": từng phần bị đổi kèm giá trị trước và sau. Dòng xóa chỉ ghi tên của đối tượng vừa
// xóa, đã có ở ô "Đối tượng", nên để trống. Giá trị dài hơn 255 ký tự đã bị cắt lúc ghi (kết thúc
// bằng "…"); mọi giá trị là chuỗi người dùng nhập nên đi qua esc().
function targetLogDetail(l) {
  if (l.action === "delete") return "";
  const labels = TARGET_LOG_FIELDS[l.object_type] || {};
  // API trả các thay đổi theo tên trường; hiện theo thứ tự của bảng nhãn (tên trước, lịch sau cùng),
  // trường chưa có nhãn xuống cuối
  const order = Object.keys(labels);
  const rank = c => order.includes(c.field) ? order.indexOf(c.field) : order.length;
  const show = v => v == null ? `<span class="muted">trống</span>` : esc(v);
  return [...l.changes].sort((a, b) => rank(a) - rank(b)).map(c =>
    `<div><span class="muted">${esc(labels[c.field] || c.field)}:</span> ${show(c.old_value)} → ${show(c.new_value)}</div>`).join("");
}

const TARGET_LOG = {
  url: "/scan-targets/audit-log", id: "target-log", size: 20, offset: 0,
  empty: "Chưa có thay đổi nào.",
  cells: l => `
      <td>${esc(targetLogAction(l))}</td>
      <td class="wrap target-log-object">${targetLogObject(l)}</td>
      <td class="wrap target-log-detail">${targetLogDetail(l)}</td>`,
};

async function viewScanTargets() {
  const manage = can("scan.manage");
  const [targets, exclusions] = await Promise.all([api("/scan-targets"), api("/scan-exclusions")]);

  const lines = list => list.map(a => `<div class="mono">${esc(a)}</div>`).join("");
  const addressCell = t => {
    const rest = t.addresses.slice(TARGET_ADDRESS_PREVIEW);
    return lines(t.addresses.slice(0, TARGET_ADDRESS_PREVIEW))
      + (rest.length ? `<details class="more"><summary>và ${rest.length} dòng khác</summary>${lines(rest)}</details>` : "")
      + `<div class="cell-sub">${t.address_count} địa chỉ sẽ dò</div>`;
  };
  const credCell = t => t.credentials.length
    ? `<ol class="cred-order">${t.credentials.map(c => `<li>${esc(c.name)} <span class="muted">${esc(CRED_KINDS[c.kind] || c.kind)}</span></li>`).join("")}</ol>`
    : `<span class="muted">Không gắn bộ nào, chỉ dò máy</span>`;
  const nextCell = t => !t.enabled ? `<span class="muted">Đang tắt</span>`
    : t.next_run_at ? fmtServerMinute(t.next_run_at).split(" ").map(part => `<span class="mono">${esc(part)}</span>`).join(" ")
    : `<span class="muted">${t.schedule.kind === "none" ? "Không có lịch" : "Không còn lần chạy nào"}</span>`;
  // Phiên gần nhất của mục tiêu, dẫn tới trang chi tiết của phiên đó
  const lastCell = t => t.last_run
    ? `<a href="#/discovery/runs/${t.last_run.id}">${fmtServerMinute(t.last_run.started_at).split(" ").map(part => `<span class="mono">${esc(part)}</span>`).join(" ")}</a>
       <div>${runLed(RUN_STATES, t.last_run.state)}</div>`
    : `<span class="muted">Chưa chạy</span>`;

  $app.innerHTML = `
    <div class="page-head">
      <div>
        <h1>Mục tiêu và lịch quét</h1>
        <p class="subtitle">Vùng mạng và máy mà máy chủ quét không cần agent, kèm các bộ thông tin xác thực dùng để đăng nhập và lịch chạy.</p>
      </div>
      ${manage ? `<a class="btn btn-primary" href="#/discovery/targets/new">+ Thêm mục tiêu quét</a>` : ""}
    </div>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Mục tiêu quét (${targets.length})</h2></div>
      <div class="table-scroll"><table class="targets">
        <thead><tr><th>Tên</th><th>Địa chỉ</th><th class="wrap">Bộ thông tin xác thực (theo thứ tự thử)</th><th>Lịch</th><th class="wrap">Lần chạy kế tiếp</th><th class="wrap">Lần chạy gần nhất</th>${manage ? "<th></th>" : ""}</tr></thead>
        <tbody id="target-rows">
          ${targets.map(t => `
            <tr>
              <td class="wrap"><div class="cell-name">${esc(t.name)}</div>
                <span class="led ${t.enabled ? "s-ready" : "s-archived"}">${t.enabled ? "Đang bật" : "Đã tắt"}</span></td>
              <td class="wrap target-addresses">${addressCell(t)}</td>
              <td class="wrap target-creds">${credCell(t)}</td>
              <td class="wrap target-schedule">${esc(t.schedule_text)}</td>
              <td class="wrap target-next">${nextCell(t)}</td>
              <td class="wrap target-last">${lastCell(t)}</td>
              ${manage ? `<td><div class="target-actions">
                <button class="btn btn-sm" data-run="${t.id}">Quét ngay</button>
                <div class="row-actions">
                <a class="btn btn-sm" href="#/discovery/targets/${t.id}">Sửa</a>
                <button class="btn btn-sm" data-toggle="${t.id}">${t.enabled ? "Tắt" : "Bật"}</button>
                <button class="btn btn-sm" data-del="${t.id}">Xóa</button>
              </div></div></td>` : ""}
            </tr>`).join("") || emptyRow(manage ? 7 : 6, manage ? 'Chưa có mục tiêu quét nào. Bấm "+ Thêm mục tiêu quét" để khai báo mục tiêu đầu tiên.' : "Chưa có mục tiêu quét nào.")}
        </tbody>
      </table></div>
      <p class="table-foot">Giờ của lịch tính theo đồng hồ của máy chủ. Mục tiêu đang tắt không chạy theo lịch${manage ? ', nhưng vẫn quét được bằng nút "Quét ngay"' : ""}.</p>
    </section>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Danh sách loại trừ (${exclusions.length})</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Địa chỉ</th><th>Ghi chú</th>${manage ? "<th></th>" : ""}</tr></thead>
        <tbody id="excl-rows">
          ${exclusions.map(x => `
            <tr>
              <td class="mono">${esc(x.address)}</td>
              <td class="wrap">${x.note ? esc(x.note) : `<span class="muted">Không có ghi chú</span>`}</td>
              ${manage ? `<td><div class="row-actions"><button class="btn btn-sm" data-del="${x.id}">Xóa</button></div></td>` : ""}
            </tr>`).join("") || emptyRow(manage ? 3 : 2, "Chưa có địa chỉ nào bị loại trừ.")}
        </tbody>
      </table></div>
      <p class="table-foot">Địa chỉ trong danh sách này không bị quét, dù nằm trong mục tiêu nào.</p>
      ${manage ? `
        <form id="excl-form" class="inline-form excl-form" novalidate autocomplete="off">
          <label for="x-address"><span>Địa chỉ <span class="req">*</span></span>
            <input id="x-address" name="address" maxlength="255" spellcheck="false" placeholder="VD: 10.10.3.201 hoặc 10.10.3.0/28">
            <small class="field-hint">Một địa chỉ IPv4, một dải (10.10.3.10-10.10.3.20) hoặc một CIDR. Không nhận tên máy.</small>
          </label>
          <label for="x-note"><span>Ghi chú</span>
            <input id="x-note" name="note" maxlength="255" placeholder="VD: Máy chủ kế toán, không được dò">
          </label>
          <button class="btn">Thêm vào danh sách</button>
        </form>` : ""}
    </section>
    <section class="panel table-panel">
      <div class="toolbar"><h2>Nhật ký thay đổi</h2></div>
      <div class="table-scroll"><table>
        <thead><tr><th>Thời điểm</th><th>Người thao tác</th><th>Hành động</th><th>Đối tượng</th><th>Thay đổi</th><th>Từ địa chỉ</th></tr></thead>
        <tbody id="target-log"></tbody>
      </table></div>
      <div class="table-foot" id="target-log-foot"></div>
    </section>`;
  // Người chỉ có quyền xem (Kiểm toán) vẫn thấy bảng nhật ký; các nút ghi thì không có
  if (!manage) return refreshAuditLog(TARGET_LOG);

  $app.querySelector("#target-rows").onclick = async e => {
    const scan = e.target.closest("[data-run]");
    if (scan) return startScanNow(targets.find(x => x.id === Number(scan.dataset.run)));
    const toggle = e.target.closest("[data-toggle]"), del = e.target.closest("[data-del]");
    if (!toggle && !del) return;
    const t = targets.find(x => x.id === Number((toggle || del).dataset[toggle ? "toggle" : "del"]));
    try {
      if (toggle) {
        await api(`/scan-targets/${t.id}/enabled`, { method: "PUT", body: { enabled: !t.enabled } });
        TARGET_LOG.offset = 0;  // dòng nhật ký vừa ghi nằm ở trang đầu
        toast(t.enabled ? `Đã tắt mục tiêu "${t.name}"` : `Đã bật mục tiêu "${t.name}"`);
      } else {
        if (!confirm(`Xóa mục tiêu quét "${t.name}"? Địa chỉ và lịch của mục tiêu bị xóa theo; các bộ thông tin xác thực thì còn nguyên.`)) return;
        await api(`/scan-targets/${t.id}`, { method: "DELETE" });
        TARGET_LOG.offset = 0;
        toast(`Đã xóa mục tiêu quét "${t.name}"`);
      }
    } catch (err) {
      showError(err);  // mục tiêu đã có phiên quét: server từ chối xóa và nhắc tắt
    }
    viewScanTargets().catch(showError);
  };

  $app.querySelector("#excl-rows").onclick = async e => {
    const btn = e.target.closest("[data-del]");
    if (!btn) return;
    const x = exclusions.find(item => item.id === Number(btn.dataset.del));
    if (!confirm(`Bỏ ${x.address} khỏi danh sách loại trừ? Từ lần quét sau, địa chỉ này sẽ bị quét nếu nằm trong một mục tiêu.`)) return;
    try {
      await api(`/scan-exclusions/${x.id}`, { method: "DELETE" });
      TARGET_LOG.offset = 0;
      toast(`Đã bỏ ${x.address} khỏi danh sách loại trừ`);
    } catch (err) {
      showError(err);
    }
    viewScanTargets().catch(showError);
  };

  const exclForm = $app.querySelector("#excl-form");
  watchFieldErrors(exclForm);
  exclForm.onsubmit = async e => {
    e.preventDefault();
    if (!checkFields(exclForm, [{ name: "address", label: "địa chỉ", required: true }])) return;
    try {
      const out = await api("/scan-exclusions", { method: "POST", body: { address: exclForm.address.value, note: exclForm.note.value } });
      TARGET_LOG.offset = 0;
      toast(`Đã thêm ${out.address} vào danh sách loại trừ`);
      viewScanTargets().catch(showError);
    } catch (err) {
      showFormError(exclForm, err);  // tên máy, sai dạng, trùng: báo ngay tại ô Địa chỉ
    }
  };

  // Tải sau cùng, khi mọi nút của trang đã gắn sự kiện: nhật ký lỗi thì phần còn lại vẫn dùng được
  await refreshAuditLog(TARGET_LOG);
}

// Form thêm / sửa một mục tiêu. Danh sách bộ để chọn lấy từ /scan-targets/credential-options (chỉ id,
// tên, loại; cần scan.manage, không cần scan.credential.manage). Bật / tắt làm ở bảng, không ở form này.
async function viewScanTargetForm(id) {
  const [saved, options] = await Promise.all([
    id ? api(`/scan-targets/${id}`) : null,
    api("/scan-targets/credential-options"),
  ]);
  const optionById = new Map(options.map(o => [o.id, o]));
  const sched = saved?.schedule;
  const everyParts = minutes => minutes == null ? { value: "", unit: "60" }
    : minutes % 1440 === 0 ? { value: String(minutes / 1440), unit: "1440" }
    : minutes % 60 === 0 ? { value: String(minutes / 60), unit: "60" } : { value: String(minutes), unit: "1" };
  // Lịch theo tuần lưu từng cặp (ngày, giờ); form gom các ngày chạy cùng một giờ vào một dòng
  const weeklyRows = () => {
    const byTime = new Map();
    for (const slot of sched?.weekly || []) {
      const at = slot.at_time.slice(0, 5);
      if (!byTime.has(at)) byTime.set(at, new Set());
      byTime.get(at).add(slot.weekday);
    }
    const rows = [...byTime].map(([time, days]) => ({ time, days }));
    return rows.length ? rows : [{ time: "", days: new Set() }];
  };
  // Những gì đang nhập ở hai phần vẽ lại được (danh sách bộ, các ô của lịch)
  const state = {
    credIds: saved ? saved.credentials.map(c => c.id) : [],
    kind: sched?.kind ?? "none",
    once: serverMoment(sched?.run_at),
    start: serverMoment(sched?.starts_at),
    every: everyParts(sched?.every_minutes),
    weekly: weeklyRows(),
  };

  $app.innerHTML = `
    <div>
      <a class="back" href="#/discovery/targets">← Mục tiêu và lịch quét</a>
      <h1>${id ? "Sửa mục tiêu quét" : "Thêm mục tiêu quét"}</h1>
    </div>
    <form id="target-form" class="panel target-form" novalidate autocomplete="off">
      <div class="form-grid">
        <label for="t-name"><span>Tên mục tiêu <span class="req">*</span></span>
          <input id="t-name" name="name" maxlength="150" value="${esc(saved?.name ?? "")}" placeholder="VD: Văn phòng Hà Nội tầng 3">
        </label>
        <label class="full" for="t-addresses"><span>Địa chỉ <span class="req">*</span></span>
          <textarea id="t-addresses" name="addresses" class="address-input" rows="6" spellcheck="false"
            placeholder="192.168.1.0/24&#10;192.168.2.10-192.168.2.50&#10;10.0.0.5&#10;may-chu-01.congty.local">${esc((saved?.addresses ?? []).join("\n"))}</textarea>
          <small class="field-hint">Mỗi dòng một địa chỉ: một CIDR (192.168.1.0/24), một dải (192.168.1.10-192.168.1.50, viết gọn 192.168.1.10-50), một địa chỉ IPv4 hoặc một tên máy. Một mục tiêu có tối đa 4096 địa chỉ. Tên máy chỉ được phân giải lúc quét.</small>
        </label>
      </div>
      ${saved && !saved.enabled ? `<small class="field-hint">Mục tiêu này đang tắt nên không chạy theo lịch. Bật lại ở bảng mục tiêu.</small>` : ""}

      <hr class="divider">
      <h2>Bộ thông tin xác thực sẽ thử</h2>
      <div id="target-creds"></div>
      <small class="field-hint">Với mỗi máy tìm thấy, máy chủ thử theo từng nhóm giao thức: trước hết các bộ Windows (WinRM) nếu máy mở cổng 5985 hoặc 5986, rồi các bộ SSH nếu máy mở cổng 22, cuối cùng là các bộ SNMP (v2c và v3 chung một nhóm). Thứ tự ở đây chỉ quyết định bộ nào thử trước trong cùng một nhóm; bộ đầu tiên đăng nhập và thu được dữ liệu sẽ được dùng. Sau 3 lần sai thông tin xác thực liên tiếp trên một máy, các bộ có tài khoản không được thử tiếp với máy đó, nên đặt bộ dễ đúng nhất lên trước.</small>

      <hr class="divider">
      <h2>Lịch quét</h2>
      <div class="form-grid">
        <label for="t-kind"><span>Kiểu lịch</span>
          <select id="t-kind" name="schedule_kind">
            ${Object.entries(SCHEDULE_KINDS).map(([k, label]) => `<option value="${k}" ${k === state.kind ? "selected" : ""}>${label}</option>`).join("")}
          </select>
        </label>
      </div>
      <div id="target-schedule" class="target-schedule-fields"></div>
      <small class="field-hint">Giờ tính theo đồng hồ của máy chủ. Lần chạy bị lỡ quá 5 phút (máy chủ tắt, mục tiêu đang tắt) thì bỏ qua, không chạy bù.</small>

      <div class="form-actions">
        <button class="btn btn-primary">${id ? "Lưu thay đổi" : "Thêm mục tiêu quét"}</button>
        <a class="btn" href="#/discovery/targets">Hủy</a>
      </div>
    </form>`;

  const form = $app.querySelector("#target-form");
  const credBox = $app.querySelector("#target-creds");
  const schedBox = $app.querySelector("#target-schedule");
  watchFieldErrors(form);

  // ----- Các bộ thông tin xác thực, theo thứ tự thử -----
  const renderCreds = () => {
    const chosen = state.credIds.map(i => optionById.get(i)).filter(Boolean);
    const free = options.filter(o => !state.credIds.includes(o.id));
    credBox.innerHTML = `
      ${chosen.length ? `<ol class="cred-order cred-order-edit">${chosen.map((c, i) => `
        <li>
          <span class="cred-order-name">${esc(c.name)} <span class="muted">${esc(CRED_KINDS[c.kind] || c.kind)}</span></span>
          <span class="row-actions">
            <button type="button" class="btn btn-sm" data-move="${i}" data-by="-1" ${i === 0 ? "disabled" : ""} aria-label="Đưa bộ ${esc(c.name)} lên trước">Lên</button>
            <button type="button" class="btn btn-sm" data-move="${i}" data-by="1" ${i === chosen.length - 1 ? "disabled" : ""} aria-label="Đưa bộ ${esc(c.name)} xuống sau">Xuống</button>
            <button type="button" class="btn btn-sm" data-drop="${i}" aria-label="Gỡ bộ ${esc(c.name)} khỏi mục tiêu">Gỡ</button>
          </span>
        </li>`).join("")}</ol>`
        : `<p class="muted">Chưa gắn bộ nào: mục tiêu chỉ dò xem máy nào đang hoạt động, không đăng nhập để quét sâu.</p>`}
      <div class="form-grid cred-add">
        <label for="t-cred-pick"><span>Thêm một bộ vào cuối danh sách</span>
          <select id="t-cred-pick" name="cred_pick" ${free.length ? "" : "disabled"}>
            <option value="">${free.length ? "Chọn một bộ…" : options.length ? "Đã gắn hết các bộ hiện có" : "Chưa có bộ thông tin xác thực nào"}</option>
            ${free.map(o => `<option value="${o.id}">${esc(o.name)} (${esc(CRED_KINDS[o.kind] || o.kind)})</option>`).join("")}
          </select>
        </label>
      </div>`;
  };
  credBox.addEventListener("click", e => {
    const move = e.target.closest("[data-move]"), drop = e.target.closest("[data-drop]");
    if (move) {
      const i = Number(move.dataset.move), j = i + Number(move.dataset.by);
      [state.credIds[i], state.credIds[j]] = [state.credIds[j], state.credIds[i]];
    } else if (drop) {
      state.credIds.splice(Number(drop.dataset.drop), 1);
    } else return;
    renderCreds();
  });
  credBox.addEventListener("change", e => {
    if (e.target.name !== "cred_pick" || !e.target.value) return;
    state.credIds.push(Number(e.target.value));
    renderCreds();
    credBox.querySelector("#t-cred-pick").focus();
  });
  renderCreds();

  // ----- Các ô của lịch, đổi theo kiểu lịch -----
  const moment = (label, dateName, timeName, value) => `
    <label for="t-${dateName}"><span>Ngày ${label} <span class="req">*</span></span>${M.dateInput(dateName, { value: value.date })}</label>
    <label for="t-${timeName}"><span>Giờ ${label} <span class="req">*</span></span>
      <input id="t-${timeName}" name="${timeName}" type="time" value="${esc(value.time)}">
    </label>`;
  const renderSchedule = () => {
    if (state.kind === "none") {
      schedBox.innerHTML = `<p class="muted">Mục tiêu không có lịch thì không tự chạy.</p>`;
    } else if (state.kind === "once") {
      schedBox.innerHTML = `<div class="form-grid">${moment("chạy", "run_date", "run_time", state.once)}</div>`;
    } else if (state.kind === "interval") {
      schedBox.innerHTML = `<div class="form-grid">
        <label for="t-every_value"><span>Lặp lại mỗi <span class="req">*</span></span>
          <span class="every-row">
            <input id="t-every_value" name="every_value" type="number" min="1" step="1" inputmode="numeric" value="${esc(state.every.value)}">
            <select name="every_unit" aria-label="Đơn vị của chu kỳ lặp">
              ${INTERVAL_UNITS.map(([v, label]) => `<option value="${v}" ${v === state.every.unit ? "selected" : ""}>${label}</option>`).join("")}
            </select>
          </span>
        </label>
        ${moment("bắt đầu", "start_date", "start_time", state.start)}
      </div>`;
    } else {
      schedBox.innerHTML = `<div class="weekly-rows">
        ${state.weekly.map((row, i) => `
          <div class="weekly-row">
            <fieldset class="day-pick">
              <legend>Các ngày chạy <span class="req">*</span></legend>
              ${WEEKDAYS.map((d, n) => `<label title="${WEEKDAY_NAMES[n]}"><input type="checkbox" value="${n}" ${row.days.has(n) ? "checked" : ""} aria-label="${WEEKDAY_NAMES[n]}"><span>${d}</span></label>`).join("")}
            </fieldset>
            <label for="t-w_time_${i}"><span>Giờ chạy <span class="req">*</span></span>
              <input id="t-w_time_${i}" name="w_time_${i}" type="time" value="${esc(row.time)}">
            </label>
            <button type="button" class="btn btn-sm" data-drop-row="${i}" ${state.weekly.length === 1 ? "disabled" : ""}>Bỏ dòng này</button>
          </div>`).join("")}
        <div><button type="button" class="btn btn-sm" data-add-row>+ Thêm giờ chạy khác</button></div>
      </div>`;
    }
    // M.dateInput không đặt id cho ô chữ; đặt ở đây để nhãn và dòng báo lỗi trỏ đúng ô
    for (const el of schedBox.querySelectorAll("[data-date]")) el.id = `t-${el.name}`;
  };
  // Chép những gì đang nhập ở các ô của kiểu lịch hiện tại vào state, trước khi vẽ lại hoặc gửi đi
  const remember = () => {
    const val = name => form.elements[name]?.value ?? "";
    if (state.kind === "once") state.once = { date: val("run_date"), time: val("run_time") };
    else if (state.kind === "interval") {
      state.every = { value: val("every_value"), unit: val("every_unit") };
      state.start = { date: val("start_date"), time: val("start_time") };
    } else if (state.kind === "weekly") {
      state.weekly = [...schedBox.querySelectorAll(".weekly-row")].map(row => ({
        time: row.querySelector('input[type="time"]').value,
        days: new Set([...row.querySelectorAll('input[type="checkbox"]:checked')].map(c => Number(c.value))),
      }));
    }
  };
  form.schedule_kind.addEventListener("change", () => {
    remember();  // state.kind còn là kiểu cũ
    state.kind = form.schedule_kind.value;
    renderSchedule();
  });
  schedBox.addEventListener("click", e => {
    const drop = e.target.closest("[data-drop-row]");
    if (!drop && !e.target.closest("[data-add-row]")) return;
    remember();
    if (drop) state.weekly.splice(Number(drop.dataset.dropRow), 1);
    else state.weekly.push({ time: "", days: new Set() });
    renderSchedule();
  });
  // Đổi ô ngày trong tuần thì bỏ báo lỗi của dòng đó (ô đánh dấu là ô giờ cùng dòng)
  schedBox.addEventListener("change", e => {
    if (e.target.type !== "checkbox") return;
    const time = e.target.closest(".weekly-row").querySelector('input[type="time"]');
    if (time.getAttribute("aria-invalid")) clearFieldError(time);
  });
  renderSchedule();

  form.onsubmit = async e => {
    e.preventDefault();
    remember();
    let ok = checkFields(form, [{ name: "name", label: "tên mục tiêu", required: true }]);
    const bad = (input, message) => { markInvalid(input, message, ok); ok = false; };

    const addresses = form.addresses.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    if (!addresses.length) bad(form.addresses, "Chưa nhập địa chỉ nào.");
    const body = { name: form.name.value.trim(), addresses, credential_ids: state.credIds, schedule_kind: state.kind };

    // Ngày dd/mm/yyyy và giờ HH:MM → "yyyy-mm-ddTHH:MM", ghép bằng tay: toISOString() sẽ đổi sang giờ UTC
    const readMoment = (dateName, timeName, what) => {
      const date = form.elements[dateName], time = form.elements[timeName];
      const day = date.value.trim();
      if (!day) bad(date, `Chưa nhập ngày ${what}.`);
      else if (!M.validDate(day)) bad(date, "Ngày không hợp lệ. Nhập dạng dd/mm/yyyy.");
      if (!time.value) bad(time, `Chưa nhập giờ ${what}.`);
      if (!M.validDate(day) || !time.value) return null;
      const [dd, mm, yyyy] = day.split("/");
      return `${yyyy}-${mm}-${dd}T${time.value.slice(0, 5)}`;
    };
    if (state.kind === "once") {
      body.run_at = readMoment("run_date", "run_time", "chạy");
    } else if (state.kind === "interval") {
      const input = form.elements.every_value, n = Number(input.value);
      const minutes = n * Number(form.elements.every_unit.value);
      if (!input.value.trim()) bad(input, "Chưa nhập chu kỳ lặp.");
      else if (!Number.isInteger(n) || n < 1) bad(input, "Chu kỳ lặp phải là một số nguyên từ 1 trở lên.");
      else if (minutes < SCAN_INTERVAL_MIN_MINUTES) bad(input, `Chu kỳ lặp ngắn nhất là ${SCAN_INTERVAL_MIN_MINUTES} phút.`);
      else if (minutes > SCAN_INTERVAL_MAX_MINUTES) bad(input, `Chu kỳ lặp dài nhất là ${SCAN_INTERVAL_MAX_MINUTES / 1440} ngày.`);
      body.every_minutes = minutes;
      body.starts_at = readMoment("start_date", "start_time", "bắt đầu");
    } else if (state.kind === "weekly") {
      body.weekly = [];
      state.weekly.forEach((row, i) => {
        const time = form.elements[`w_time_${i}`];
        if (!row.days.size && !row.time && state.weekly.length > 1) return;  // dòng bỏ trống hẳn: coi như không có
        if (!row.days.size) bad(time, row.time ? "Chọn ít nhất một ngày cho giờ chạy này." : "Chọn ít nhất một ngày và nhập giờ chạy.");
        else if (!row.time) bad(time, "Chưa nhập giờ chạy.");
        else for (const weekday of row.days) body.weekly.push({ weekday, at_time: row.time.slice(0, 5) });
      });
      if (ok && !body.weekly.length) bad(form.elements.w_time_0, "Chọn ít nhất một ngày và nhập giờ chạy.");
    }
    if (!ok) return;

    try {
      const out = await api(id ? `/scan-targets/${id}` : "/scan-targets", { method: id ? "PUT" : "POST", body });
      toast(id ? `Đã lưu thay đổi của "${out.name}"` : `Đã thêm mục tiêu quét "${out.name}"`);
      TARGET_LOG.offset = 0;  // về lại danh sách thì bảng nhật ký mở ở trang đầu, nơi có dòng vừa ghi
      location.hash = "#/discovery/targets";
    } catch (err) {
      // Tên ô của server → ô đang hiện trên form
      const anchor = { run_at: "run_date", starts_at: "start_date", every_minutes: "every_value",
                       weekly: "w_time_0", credential_ids: "cred_pick" };
      for (const fe of err.fieldErrors || []) fe.field = anchor[fe.field] || fe.field;
      showFormError(form, err);
    }
  };
}

// ===================== Phiên quét (NV-1.1.3) =====================
// Trạng thái phiên (ScanRunState trong app/schemas.py) và mức quét của một máy: [màu đèn, nhãn]
const RUN_STATES = {
  running: ["deployed", "Đang chạy"], stopping: ["maintenance", "Đang dừng"],
  done: ["ready", "Hoàn tất"], stopped: ["archived", "Đã dừng"], failed: ["broken", "Hỏng"],
};
const RUN_OUTCOMES = { deep: ["ready", "Quét sâu"], shallow: ["maintenance", "Chưa quét sâu"], error: ["broken", "Lỗi"] };
const SCAN_PROTOCOLS = { winrm: "WinRM", ssh: "SSH", snmp: "SNMP" };
// Loại thiết bị do lõi quét đoán hoặc đọc được (DEVICE_TYPES trong app/scanner)
const SCAN_DEVICE_TYPES = {
  windows: "Windows", linux: "Linux", macos: "macOS", network: "Thiết bị mạng",
  printer: "Máy in", ups: "UPS", unknown: "Chưa rõ",
};
const RUN_PAGE_SIZE = 50;
const RUN_REFRESH_MS = 3000;  // nhịp tự làm mới khi còn phiên đang chạy
let runListOffset = 0;

// Ngày và giờ là hai khối riêng để ô hẹp thì giờ xuống dòng, không cắt giữa chừng
const runMoment = s => fmtServerSecond(s).split(" ").map(part => `<span class="mono">${esc(part)}</span>`).join(" ");
const runLed = (map, key) => `<span class="led s-${(map[key] || ["archived"])[0]}">${esc((map[key] || [0, key])[1])}</span>`;
const runIsLive = run => run.state === "running" || run.state === "stopping";
// Giờ máy chủ kèm giây ("24/12/2026 08:00:05"); tách chuỗi như serverMoment, không qua Date
function fmtServerSecond(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(s || "");
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}:${m[6] || "00"}` : (s || "");
}
function runDuration(run) {
  if (!run.finished_at) return "";
  const seconds = Math.max(0, Math.round((new Date(run.finished_at) - new Date(run.started_at)) / 1000));
  if (isNaN(seconds)) return "";
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
  return h ? `${h} giờ ${m} phút` : m ? `${m} phút ${s} giây` : `${s} giây`;
}
// Phiên do lịch chạy hay do ai bấm
const runOrigin = run => run.scheduled_for
  ? `Theo lịch<div class="cell-sub mono">điểm lịch ${esc(fmtServerMinute(run.scheduled_for))}</div>`
  : run.requested_by ? `${esc(run.requested_by.full_name)}<div class="cell-sub">bấm Quét ngay</div>`
  : `<span class="muted">Không rõ</span>`;

// Tự làm mới một màn có phiên quét: gọi lại `load` sau mỗi nhịp, cho tới khi người dùng rời màn đó
// (khung vẽ lại #app ở mỗi lần đổi trang). `load` trả true khi còn phiên đang chạy; trả false thì
// ngừng làm mới, hoặc làm mới thưa hơn nếu có `idleMs`. Lỗi lúc làm mới (máy chủ đang khởi động
// lại…) không hiện thông báo, chỉ thử lại thưa hơn.
let liveTimer = null;
function keepFresh(load, idleMs = 0) {
  const box = $app, hash = location.hash;
  const here = () => box.isConnected && $app === box && location.hash === hash;
  clearTimeout(liveTimer);
  const tick = async () => {
    if (!here()) return;
    let wait = RUN_REFRESH_MS;
    try {
      if (!await load()) wait = idleMs;
    } catch (err) {
      if (err.authRequired) return;
      wait = RUN_REFRESH_MS * 3;
    }
    if (wait && here()) liveTimer = setTimeout(tick, wait);
  };
  liveTimer = setTimeout(tick, RUN_REFRESH_MS);
}

async function startScanNow(target) {
  if (!confirm(`Quét ngay mục tiêu "${target.name}"? Máy chủ sẽ dò các địa chỉ của mục tiêu và đăng nhập bằng những bộ thông tin xác thực đã gắn.`)) return;
  try {
    const run = await api(`/scan-targets/${target.id}/run`, { method: "POST" });
    toast(`Đã bắt đầu phiên quét #${run.id} cho "${target.name}"`);
    location.hash = `#/discovery/runs/${run.id}`;
  } catch (err) {
    showError(err);  // mục tiêu đang có phiên chạy: server từ chối
  }
}

async function viewScanRuns() {
  const box = $app;
  let shown = null;
  const load = async () => {
    const page = await api(`/scan-runs?limit=${RUN_PAGE_SIZE}&offset=${runListOffset}`);
    if ($app !== box || !box.isConnected) return false;
    if (!page.items.length && runListOffset > 0) {  // trang đang xem không còn dòng nào
      runListOffset = 0;
      return load();
    }
    const text = JSON.stringify(page);
    if (text !== shown) {  // không vẽ lại khi chưa có gì đổi, để không mất chỗ đang chọn hay đang trỏ
      shown = text;
      draw(page);
    }
    return page.items.some(runIsLive);
  };
  const draw = page => {
    const from = page.total ? runListOffset + 1 : 0;
    const pages = Math.max(1, Math.ceil(page.total / RUN_PAGE_SIZE));
    const current = Math.floor(runListOffset / RUN_PAGE_SIZE) + 1;
    const live = page.items.filter(runIsLive).length;
    box.innerHTML = `
      <div class="page-head">
        <div>
          <h1>Phiên quét</h1>
          <p class="subtitle">Mỗi lần máy chủ quét một mục tiêu, theo lịch hoặc do người bấm "Quét ngay". Bấm vào một phiên để xem kết quả từng máy.</p>
        </div>
        ${can("scan.manage") ? `<a class="btn btn-primary" href="#/discovery/targets">Quét ngay…</a>` : ""}
      </div>
      <section class="panel table-panel">
        <div class="toolbar"><h2>Lịch sử phiên quét (${page.total})</h2>${live ? `<span class="led s-deployed">${live} phiên đang chạy, tự làm mới</span>` : ""}</div>
        <div class="table-scroll"><table class="runs">
          <thead><tr><th>Phiên</th><th>Mục tiêu</th><th>Chạy bởi</th><th>Bắt đầu</th><th>Kết thúc</th><th>Trạng thái</th>
            <th class="right wrap">Thấy / quét sâu / chưa sâu / lỗi</th></tr></thead>
          <tbody id="run-rows">
            ${page.items.map(r => `
              <tr class="clickable" data-href="#/discovery/runs/${r.id}">
                <td><a class="mono" href="#/discovery/runs/${r.id}">#${r.id}</a></td>
                <td class="wrap"><div class="cell-name">${esc(r.target.name)}</div></td>
                <td class="wrap run-origin">${runOrigin(r)}</td>
                <td class="wrap run-moment">${runMoment(r.started_at)}</td>
                <td class="wrap run-moment">${r.finished_at ? runMoment(r.finished_at) : `<span class="muted">Chưa xong</span>`}</td>
                <td>${runLed(RUN_STATES, r.state)}</td>
                <td class="mono right">${r.counts.found} / ${r.counts.deep} / ${r.counts.shallow} / ${r.counts.error}</td>
              </tr>`).join("") || emptyRow(7, can("scan.manage")
                ? 'Chưa có phiên quét nào. Mở trang Mục tiêu quét và bấm "Quét ngay", hoặc chờ tới giờ của lịch.'
                : "Chưa có phiên quét nào.")}
          </tbody>
        </table></div>
        <div class="table-foot">
          <span>Hiển thị ${from}-${runListOffset + page.items.length} trong ${page.total}</span>
          <div class="pager">
            <button class="btn btn-sm" id="run-prev" ${current <= 1 ? "disabled" : ""}>Trang trước</button>
            <span>Trang ${current}/${pages}</span>
            <button class="btn btn-sm" id="run-next" ${current >= pages ? "disabled" : ""}>Trang sau</button>
          </div>
        </div>
      </section>`;
    bindRowLinks(box.querySelector("#run-rows"));
    const turn = step => () => { runListOffset = Math.max(0, runListOffset + step); load().catch(showError); };
    box.querySelector("#run-prev").onclick = turn(-RUN_PAGE_SIZE);
    box.querySelector("#run-next").onclick = turn(RUN_PAGE_SIZE);
  };
  await load();
  keepFresh(load, RUN_REFRESH_MS * 5);  // phiên theo lịch có thể bắt đầu bất cứ lúc nào: không có phiên chạy vẫn làm mới, thưa hơn
}

// Chi tiết một phiên: tổng kết, câu kết thúc (lý do hỏng, bộ bị ngừng dùng…) và kết quả từng máy.
// Khóa máy chủ SSH ở mỗi dòng là trạng thái hiện tại của thiết bị, nên nút duyệt nằm ngay ở đây.
async function viewScanRun(id) {
  const box = $app;
  const manage = can("scan.manage");
  let shown = null, run = null;

  const load = async () => {
    const data = await api(`/scan-runs/${id}`);
    if ($app !== box || !box.isConnected) return false;
    const text = JSON.stringify(data);
    if (text !== shown) {
      shown = text;
      run = data;
      draw();
    }
    return runIsLive(data);
  };
  const reload = () => load().then(live => { if (live) keepFresh(load); }).catch(showError);

  const sshKeyCell = r => {
    if (r.ssh_key_pending) {
      return `<div class="host-key">
        <div class="warn">${r.ssh_key_approved ? "Khóa máy chủ SSH vừa thấy khác khóa đã duyệt, đang chờ duyệt:" : "Khóa máy chủ SSH đang chờ duyệt:"}</div>
        <div class="fingerprint mono">${esc(r.ssh_key_pending)}</div>
        ${r.ssh_key_approved ? `<div class="cell-sub">Khóa đã duyệt: <span class="mono">${esc(r.ssh_key_approved)}</span></div>` : ""}
        ${manage ? `<button class="btn btn-sm" data-approve="${r.id}">Duyệt khóa này</button>` : ""}
      </div>`;
    }
    return r.ssh_key_approved ? `<div class="cell-sub">Khóa máy chủ SSH đã duyệt: <span class="mono">${esc(r.ssh_key_approved)}</span></div>` : "";
  };

  // Dòng phụ dưới tên máy: tài sản thiết bị đang gắn, hoặc "chờ xác nhận" (trạng thái hiện tại)
  const seesDevices = can("asset.view_all");
  const assetLine = r => r.asset
    ? `Tài sản <a class="tape" href="#/assets/${r.asset.id}" title="${esc(r.asset.name)}">${esc(r.asset.asset_tag)}</a>`
    : r.link_state === "linked" ? "Đã gắn với một tài sản"
    : seesDevices ? `<a href="#/discovery/devices/${r.device.id}">Chờ xác nhận</a>` : "Chờ xác nhận";

  const draw = () => {
    const c = run.counts;
    const live = runIsLive(run);
    const pending = run.results.filter(r => r.ssh_key_pending).length;
    box.innerHTML = `
      <div class="page-head">
        <div>
          <a class="back" href="#/discovery/runs">← Phiên quét</a>
          <h1>Phiên quét <span class="mono">#${run.id}</span></h1>
          <p class="subtitle">${esc(run.target.name)}</p>
        </div>
        ${manage ? `<div class="row-actions">
          ${live ? `<button class="btn" id="run-stop" ${run.state === "stopping" ? "disabled" : ""}>${run.state === "stopping" ? "Đang dừng…" : "Dừng phiên"}</button>`
            : `<button class="btn" id="run-again">Quét lại</button>`}
        </div>` : ""}
      </div>
      <section class="run-stats" aria-label="Tổng kết phiên">
        <div class="panel"><span class="num">${c.found}</span><span>Thiết bị trả lời</span></div>
        <div class="panel"><span class="num">${c.deep}</span><span class="led s-ready">Quét sâu được</span></div>
        <div class="panel"><span class="num">${c.shallow}</span><span class="led s-maintenance">Chưa quét sâu</span></div>
        <div class="panel"><span class="num">${c.error}</span><span class="led s-broken">Lỗi</span></div>
      </section>
      ${run.state === "stopping" ? `<p class="panel run-note">Đã có yêu cầu dừng. Phiên đang làm nốt các máy quét dở rồi kết thúc; dữ liệu của những máy chưa quét lại vẫn giữ nguyên.</p>` : ""}
      ${run.message ? `<p class="panel run-note ${run.state === "failed" ? "error" : ""}">${esc(run.message)}</p>` : ""}
      <section class="panel">
        <h2>Thông tin phiên</h2>
        <dl class="info run-info">
          <dt>Mục tiêu</dt><dd>${esc(run.target.name)}</dd>
          <dt>Chạy bởi</dt><dd>${run.scheduled_for ? `Theo lịch, điểm lịch <span class="mono">${esc(fmtServerMinute(run.scheduled_for))}</span>`
            : run.requested_by ? `${esc(run.requested_by.full_name)} <span class="muted mono">${esc(run.requested_by.username)}</span> bấm Quét ngay` : "Không rõ"}</dd>
          <dt>Trạng thái</dt><dd>${runLed(RUN_STATES, run.state)}${live ? ` <span class="muted">tự làm mới</span>` : ""}</dd>
          <dt>Bắt đầu</dt><dd class="mono">${esc(fmtServerSecond(run.started_at))}</dd>
          <dt>Kết thúc</dt><dd>${run.finished_at ? `<span class="mono">${esc(fmtServerSecond(run.finished_at))}</span> <span class="muted">(${esc(runDuration(run))})</span>` : `<span class="muted">Chưa xong</span>`}</dd>
          <dt>Số địa chỉ sẽ dò</dt><dd class="mono">${run.address_count}</dd>
          ${run.stop_requested_at ? `<dt>Yêu cầu dừng</dt><dd>${run.stop_requested_by ? esc(run.stop_requested_by.full_name) : "Hệ thống"}
            lúc <span class="mono">${esc(fmtServerSecond(run.stop_requested_at))}</span></dd>` : ""}
        </dl>
      </section>
      <section class="panel table-panel">
        <div class="toolbar"><h2>Kết quả từng máy (${run.results.length})</h2>
          ${pending ? `<span class="warn">${pending} máy có khóa máy chủ SSH chờ duyệt</span>` : ""}</div>
        <div class="table-scroll"><table class="run-results">
          <thead><tr><th>IP / MAC</th><th class="wrap">Tên máy / tài sản</th><th>Loại</th><th class="wrap">Mức quét / giao thức</th><th>Lý do / ghi chú</th></tr></thead>
          <tbody id="result-rows">
            ${run.results.map(r => `
              <tr>
                <td><span class="mono">${esc(r.ip_address)}</span>
                  <div class="cell-sub mono">${r.device.mac_address ? esc(r.device.mac_address) : "Chưa rõ MAC"}</div></td>
                <td class="wrap run-host">${r.device.hostname ? esc(r.device.hostname) : `<span class="muted">Chưa rõ</span>`}
                  <div class="cell-sub run-asset">${assetLine(r)}</div></td>
                <td>${esc(SCAN_DEVICE_TYPES[r.device.device_type] || r.device.device_type)}</td>
                <td>${runLed(RUN_OUTCOMES, r.outcome)}
                  ${r.protocol ? `<div class="cell-sub">qua ${esc(SCAN_PROTOCOLS[r.protocol] || r.protocol)}</div>` : ""}</td>
                <td class="wrap run-reason">${r.message ? `<div>${esc(r.message)}</div>` : ""}${sshKeyCell(r)}</td>
              </tr>`).join("") || emptyRow(5, live ? "Chưa có máy nào trả lời. Kết quả hiện dần khi phiên chạy." : "Không có máy nào trả lời trong phiên này.")}
          </tbody>
        </table></div>
        <p class="table-foot">Chỉ máy có trả lời mới có dòng ở đây. Khóa máy chủ SSH và tài sản đã gắn hiện theo trạng thái hiện tại của thiết bị: máy chưa có khóa đã duyệt thì không nhận thông tin xác thực SSH nào.</p>
      </section>`;

    if (!manage) return;
    const stop = box.querySelector("#run-stop"), again = box.querySelector("#run-again");
    if (stop) stop.onclick = async () => {
      if (!confirm(`Dừng phiên quét #${run.id}? Phiên làm nốt các máy đang quét dở rồi kết thúc.`)) return;
      try {
        await api(`/scan-runs/${run.id}/stop`, { method: "POST" });
        toast(`Đã yêu cầu dừng phiên quét #${run.id}`);
      } catch (err) {
        showError(err);  // phiên vừa kết thúc
      }
      reload();
    };
    if (again) again.onclick = () => startScanNow(run.target);
    box.querySelector("#result-rows").onclick = async e => {
      const btn = e.target.closest("[data-approve]");
      if (!btn) return;
      const r = run.results.find(x => x.id === Number(btn.dataset.approve));
      if (!confirm(`Duyệt khóa máy chủ SSH của ${r.ip_address}?\n\n${r.ssh_key_pending}\n\n`
        + "Chỉ duyệt khi dấu vân tay này đúng là của máy đó (xem trên chính máy bằng lệnh ssh-keygen -lf với tệp khóa công khai của sshd). "
        + "Từ phiên quét sau, máy đưa ra đúng khóa này sẽ nhận thông tin xác thực SSH.")) return;
      try {
        await api(`/scan-devices/${r.device.id}/ssh-key`, { method: "POST", body: { fingerprint: r.ssh_key_pending } });
        toast(`Đã duyệt khóa máy chủ SSH của ${r.ip_address}. Quét lại để đăng nhập máy này.`);
      } catch (err) {
        showError(err);  // khóa chờ duyệt đã đổi trong lúc xem
      }
      reload();
    };
  };

  if (await load()) keepFresh(load);
}

// ===================== Thiết bị quét (NV-1.1.3 đợt 2, NV-1.3.1) =====================
// Thiết bị do quét mạng phát hiện: máy chờ xác nhận và máy đã gắn với tài sản. Hai màn này mở cho
// mọi tài khoản có asset.view_all (như trang Agent); liên kết sang trang phiên quét chỉ vẽ cho người
// có scan.view. Mọi chuỗi ở đây (tên máy, hãng, phần mềm…) do máy bị quét tự báo: luôn đi qua esc().
const DEVICE_PAGE_SIZE = 50;
const DEVICE_SOFTWARE_PAGE = 50;
const deviceView = { q: "", pending: 0, linked: 0 };  // ô tìm và vị trí trang của hai bảng, giữ khi quay lại màn
let deviceRequest = 0;
const scanDeviceName = d => d.hostname || d.ip_address || `số ${d.id}`;
const scanAddressCell = d => `
  <span class="mono">${d.ip_address ? esc(d.ip_address) : "Chưa rõ"}</span>
  <div class="cell-sub mono">${d.mac_address ? esc(d.mac_address) : "Chưa rõ MAC"}</div>`;
const scanRunLink = id => can("scan.view") ? `<a class="mono" href="#/discovery/runs/${id}">phiên #${id}</a>` : "";
// Mức quét và thời điểm của lần thấy gần nhất
const scanSeenCell = d => d.last_seen ? `
  ${runLed(RUN_OUTCOMES, d.outcome)}
  <div class="cell-sub">${runMoment(d.last_seen)}${d.last_run_id && can("scan.view") ? ` · ${scanRunLink(d.last_run_id)}` : ""}</div>`
  : `<span class="muted">Chưa rõ</span>`;
// Tạo tài sản cần dữ liệu quét sâu hoặc ít nhất một địa chỉ MAC (server từ chối trường hợp còn lại)
const scanDeviceCreatable = d => d.has_deep_data || !!d.mac_address;

// Ba thao tác trên một thiết bị, dùng chung cho trang danh sách và trang chi tiết. done() vẽ lại trang.
async function scanDeviceAction(act, d, done) {
  const name = scanDeviceName(d);
  try {
    if (act === "create") {
      const what = d.has_deep_data
        ? "Serial, hãng và model lấy theo dữ liệu quét sâu của máy"
        : "Máy này chưa quét sâu được nên tài sản mới chỉ có tên và địa chỉ MAC của máy (không ghi địa chỉ MAC nếu một tài sản khác đang mang địa chỉ đó), cấu hình và phần mềm sẽ có từ lần quét sâu đầu tiên";
      if (!confirm(`Tạo một tài sản mới từ thiết bị ${name}? ${what}; sau đó sửa lại được như mọi tài sản.`)) return;
      const res = await api(`/scan-devices/${d.id}/asset`, { method: "POST" });
      toast(`Đã tạo tài sản ${res.asset.asset_tag} từ thiết bị ${name}`);
      location.hash = `#/assets/${res.asset.id}`;
      return;
    }
    if (act === "link") {
      // Mỗi tài sản gắn nhiều nhất một thiết bị quét; tài sản đang gắn agent thì vẫn chọn được
      const links = await api("/scan-devices/links");
      linkDialog({
        noun: "thiết bị", name,
        about: [d.device_type !== "unknown" ? SCAN_DEVICE_TYPES[d.device_type] || d.device_type : "", d.hostname ? d.ip_address : "",
          d.mac_address ? `MAC ${d.mac_address}` : ""].filter(Boolean).join(" · "),
        taken: new Map(links.filter(x => x.device_id !== d.id)
          .map(x => [x.asset_id, `Đã gắn với thiết bị quét ${x.device_name}`])),
        url: `/scan-devices/${d.id}/link`,
        done,
      });
      return;
    }
    if (act === "unlink") {
      if (!confirm(`Bỏ gắn thiết bị ${name} khỏi tài sản ${d.asset.asset_tag}? Thiết bị quay về danh sách chờ xác nhận và không tự gắn lại. `
        + "Hồ sơ kỹ thuật do quét mạng ghi cho tài sản này sẽ bị xóa; dữ liệu do agent báo cáo thì giữ nguyên.")) return;
      await api(`/scan-devices/${d.id}/unlink`, { method: "POST" });
      toast(`Đã bỏ gắn thiết bị ${name}`);
    }
  } catch (err) {
    showError(err);
  }
  done();
}

async function viewScanDevices() {
  const box = $app;
  const canLink = can("agent.link"), canCreate = can("asset.write");
  let pages = { pending: null, linked: null };
  box.innerHTML = `
    <div class="page-head">
      <div>
        <h1>Thiết bị quét</h1>
        <p class="subtitle">Máy do quét mạng phát hiện. Máy khớp đúng một tài sản thì tự gắn; máy còn lại chờ người xác nhận ở đây.</p>
      </div>
    </div>
    <form id="device-filter" class="panel device-search" role="search">
      <label class="search">${icon("search")}
        <input name="q" placeholder="Tìm theo tên máy, địa chỉ IP hoặc MAC" value="${esc(deviceView.q)}" aria-label="Tìm thiết bị quét" autocomplete="off">
      </label>
    </form>
    <section class="panel table-panel" id="devices-pending"></section>
    <section class="panel table-panel" id="devices-linked"></section>`;

  const machine = d => `
    <a class="cell-name ${d.hostname ? "mono" : ""}" href="#/discovery/devices/${d.id}">${d.hostname ? esc(d.hostname) : `Thiết bị số ${d.id}`}</a>
    <div class="cell-sub">${esc(SCAN_DEVICE_TYPES[d.device_type] || d.device_type)}</div>`;
  const btn = (act, d, label, primary) =>
    `<button class="btn btn-sm ${primary ? "btn-primary" : ""}" data-act="${act}" data-id="${d.id}">${label}</button>`;
  const foot = (state, page) => {
    const offset = deviceView[state];
    const total = Math.max(1, Math.ceil(page.total / DEVICE_PAGE_SIZE));
    const current = Math.floor(offset / DEVICE_PAGE_SIZE) + 1;
    return page.total <= DEVICE_PAGE_SIZE ? "" : `
      <div class="table-foot">
        <span>Hiển thị ${offset + 1}-${offset + page.items.length} trong ${page.total}</span>
        <div class="pager">
          <button class="btn btn-sm" data-turn="${state}:-1" ${current <= 1 ? "disabled" : ""}>Trang trước</button>
          <span>Trang ${current}/${total}</span>
          <button class="btn btn-sm" data-turn="${state}:1" ${current >= total ? "disabled" : ""}>Trang sau</button>
        </div>
      </div>`;
  };
  const count = (state, page) => deviceView.q ? `${page.total} trên ${page.counts[state]}` : page.total;

  const draw = () => {
    const { pending, linked } = pages;
    box.querySelector("#devices-pending").innerHTML = `
      <div class="toolbar"><h2>Chờ xác nhận (${count("pending", pending)})</h2></div>
      <div class="table-scroll"><table class="devices">
        <thead><tr><th>Máy</th><th>IP / MAC</th><th class="wrap">Lần thấy gần nhất</th><th>Vì sao chưa gắn</th><th></th></tr></thead>
        <tbody>
          ${pending.items.map(d => `
            <tr>
              <td class="wrap device-host">${machine(d)}</td>
              <td>${scanAddressCell(d)}</td>
              <td>${scanSeenCell(d)}</td>
              <td class="reason">${esc(d.pending_reason || "")}</td>
              <td><div class="row-actions">
                ${canCreate && scanDeviceCreatable(d) ? btn("create", d, "Tạo tài sản", d.has_deep_data) : ""}
                ${canLink ? btn("link", d, "Gắn vào tài sản có sẵn") : ""}
              </div></td>
            </tr>`).join("") || emptyRow(5, deviceView.q ? "Không có máy chờ xác nhận nào khớp ô tìm."
              : "Không có máy nào đang chờ. Máy quét thấy mà chưa khớp được với tài sản nào sẽ hiện ở đây.")}
        </tbody>
      </table></div>
      ${foot("pending", pending)}`;
    box.querySelector("#devices-linked").innerHTML = `
      <div class="toolbar"><h2>Đã gắn với tài sản (${count("linked", linked)})</h2></div>
      <div class="table-scroll"><table class="devices">
        <thead><tr><th>Máy</th><th>IP / MAC</th><th>Tài sản</th><th>Gắn nhờ</th><th class="wrap">Lần thấy gần nhất</th><th></th></tr></thead>
        <tbody>
          ${linked.items.map(d => `
            <tr>
              <td class="wrap device-host">${machine(d)}</td>
              <td>${scanAddressCell(d)}</td>
              <td class="wrap device-asset"><a class="tape" href="#/assets/${d.asset.id}">${esc(d.asset.asset_tag)}</a>
                <div class="cell-sub">${esc(d.asset.name)}</div></td>
              <td class="muted wrap">${esc(MATCHED_BY[d.matched_by] || "")}</td>
              <td>${scanSeenCell(d)}</td>
              <td><div class="row-actions">${canLink ? btn("unlink", d, "Bỏ gắn") : ""}</div></td>
            </tr>`).join("") || emptyRow(6, deviceView.q ? "Không có thiết bị đã gắn nào khớp ô tìm." : "Chưa có thiết bị quét nào gắn với tài sản.")}
        </tbody>
      </table></div>
      ${foot("linked", linked)}`;
  };

  const refresh = async () => {
    const mine = ++deviceRequest;
    const get = state => api(`/scan-devices?state=${state}&limit=${DEVICE_PAGE_SIZE}&offset=${deviceView[state]}&q=${encodeURIComponent(deviceView.q)}`);
    const [pending, linked] = await Promise.all([get("pending"), get("linked")]);
    if (mine !== deviceRequest || $app !== box || !box.isConnected) return;
    for (const [state, page] of [["pending", pending], ["linked", linked]]) {
      if (!page.items.length && deviceView[state] > 0) {  // trang đang xem không còn dòng nào
        deviceView[state] = 0;
        return refresh();
      }
    }
    pages = { pending, linked };
    draw();
  };
  const reload = () => refresh().catch(showError);

  const form = box.querySelector("#device-filter");
  let timer;
  const apply = () => {
    deviceView.q = form.q.value.trim();
    deviceView.pending = deviceView.linked = 0;
    reload();
  };
  form.onsubmit = e => { e.preventDefault(); clearTimeout(timer); apply(); };
  form.q.oninput = () => { clearTimeout(timer); timer = setTimeout(apply, 300); };
  box.onclick = e => {
    const turn = e.target.closest("[data-turn]"), act = e.target.closest("[data-act]");
    if (turn) {
      const [state, step] = turn.dataset.turn.split(":");
      deviceView[state] = Math.max(0, deviceView[state] + Number(step) * DEVICE_PAGE_SIZE);
      reload();
    } else if (act && pages.pending) {
      const d = [...pages.pending.items, ...pages.linked.items].find(x => x.id === Number(act.dataset.id));
      if (d) scanDeviceAction(act.dataset.act, d, reload);
    }
  };
  await refresh();
}

// Chi tiết một thiết bị quét: nó là máy nào, đang gắn với tài sản nào, dữ liệu quét sâu đã lưu,
// phần mềm (theo trang) và các lần phiên quét thấy nó.
async function viewScanDevice(id) {
  const box = $app;
  const canLink = can("agent.link"), canCreate = can("asset.write");
  const software = { q: "", offset: 0, request: 0 };
  let d = null;

  const drawSoftware = async () => {
    const mine = ++software.request;
    const page = await api(`/scan-devices/${id}/software?limit=${DEVICE_SOFTWARE_PAGE}&offset=${software.offset}&q=${encodeURIComponent(software.q)}`);
    const rows = box.querySelector("#device-sw-rows"), foot = box.querySelector("#device-sw-foot");
    if (mine !== software.request || $app !== box || !rows) return;
    rows.innerHTML = page.items.map(s =>
      `<tr><td>${esc(s.name)}</td><td class="mono muted">${esc(s.version || "Không rõ")}</td></tr>`).join("")
      || emptyRow(2, "Không có phần mềm nào khớp ô lọc.");
    const pagesTotal = Math.max(1, Math.ceil(page.total / DEVICE_SOFTWARE_PAGE));
    const current = Math.floor(software.offset / DEVICE_SOFTWARE_PAGE) + 1;
    foot.innerHTML = page.total <= DEVICE_SOFTWARE_PAGE ? "" : `
      <span>Hiển thị ${software.offset + 1}-${software.offset + page.items.length} trong ${page.total}</span>
      <div class="pager">
        <button class="btn btn-sm" data-sw="-1" ${current <= 1 ? "disabled" : ""}>Trang trước</button>
        <span>Trang ${current}/${pagesTotal}</span>
        <button class="btn btn-sm" data-sw="1" ${current >= pagesTotal ? "disabled" : ""}>Trang sau</button>
      </div>`;
    foot.hidden = page.total <= DEVICE_SOFTWARE_PAGE;
  };

  const draw = () => {
    const name = d.hostname || `Thiết bị số ${d.id}`;
    const hw = {
      cpu_model: d.cpu_model, cpu_cores: d.cpu_cores, cpu_threads: d.cpu_threads, memory_mb: d.memory_mb,
      disks: d.disks, nics: d.nics, bios_version: d.bios_version, manufacturer: d.manufacturer, model: d.model,
      serial_number: d.serial_number,
    };
    const state = d.state === "linked"
      ? `<span class="led s-ready">Đã gắn với tài sản</span> <a class="tape" href="#/assets/${d.asset.id}">${esc(d.asset.asset_tag)}</a>
         <span>${esc(d.asset.name)}</span>${MATCHED_BY[d.matched_by] ? ` <span class="muted">· ${esc(MATCHED_BY[d.matched_by])}</span>` : ""}`
      : `<span class="led s-maintenance">Chờ xác nhận</span><div class="device-reason">${esc(d.pending_reason || "")}</div>`;
    box.innerHTML = `
      <div class="page-head">
        <div>
          <a class="back" href="#/discovery/devices">← Thiết bị quét</a>
          <h1 class="device-title ${d.hostname ? "mono" : ""}">${esc(name)}</h1>
          <p class="subtitle">${esc(SCAN_DEVICE_TYPES[d.device_type] || d.device_type)} · do quét mạng phát hiện</p>
        </div>
        <div class="row-actions">
          ${d.state === "pending" && canCreate && scanDeviceCreatable(d) ? `<button class="btn ${d.has_deep_data ? "btn-primary" : ""}" data-act="create">Tạo tài sản</button>` : ""}
          ${d.state === "pending" && canLink ? `<button class="btn" data-act="link">Gắn vào tài sản có sẵn</button>` : ""}
          ${d.state === "linked" && canLink ? `<button class="btn" data-act="unlink">Bỏ gắn</button>` : ""}
        </div>
      </div>
      <section class="panel">
        <h2>Thiết bị</h2>
        <dl class="info device-info">
          <dt>Tài sản</dt><dd>${state}</dd>
          <dt>Địa chỉ IP gần nhất</dt><dd class="mono">${d.ip_address ? esc(d.ip_address) : "Chưa rõ"}</dd>
          <dt>Địa chỉ MAC</dt><dd class="mono">${d.mac_address ? esc(d.mac_address) : "Chưa rõ"}</dd>
          <dt>Lần quét gần nhất</dt><dd>${d.last_seen ? `${runLed(RUN_OUTCOMES, d.outcome)}${d.protocol ? ` qua ${esc(SCAN_PROTOCOLS[d.protocol] || d.protocol)}` : ""}
            <span class="muted">lúc</span> <span class="mono">${esc(fmtServerSecond(d.last_seen))}</span>` : "Chưa rõ"}</dd>
          <dt>Thấy lần đầu</dt><dd class="mono">${d.first_seen ? esc(fmtServerSecond(d.first_seen)) : "Chưa rõ"}</dd>
        </dl>
      </section>
      <section class="panel panel-gap">
        <div>
          <h2>Dữ liệu quét sâu</h2>
          <p class="note-hint">${!d.has_deep_data
            ? "Chưa quét sâu được máy này lần nào, nên mới chỉ biết địa chỉ và loại thiết bị. Cấu hình và phần mềm có khi một phiên quét đăng nhập được vào máy."
            : d.state === "linked"
              ? "Dữ liệu của lần quét sâu gần nhất. Tài sản đang gắn agent thì hồ sơ kỹ thuật của tài sản lấy theo agent, không lấy theo dữ liệu này."
              : "Dữ liệu của lần quét sâu gần nhất. Khi thiết bị được gắn hoặc được tạo thành tài sản, dữ liệu này được chép sang hồ sơ kỹ thuật của tài sản."}</p>
        </div>
        ${d.has_deep_data ? `
        ${machineInfo({ hostname: d.hostname, os_name: d.os_name, os_version: d.os_version }, hw)}
        ${d.bios_uuid || d.kernel ? `<dl class="info">
          ${d.kernel ? `<dt>Nhân hệ điều hành</dt><dd class="mono">${esc(d.kernel)}</dd>` : ""}
          ${d.bios_uuid ? `<dt>BIOS UUID</dt><dd class="mono">${esc(d.bios_uuid)}</dd>` : ""}
        </dl>` : ""}` : ""}
      </section>
      <section class="panel table-panel">
        <div class="toolbar"><h2>Các lần quét thấy máy này (${d.seen_total})</h2></div>
        <div class="table-scroll"><table>
          <thead><tr><th>Thời điểm</th><th>Địa chỉ IP</th><th>Mức quét / giao thức</th>${can("scan.view") ? "<th>Phiên quét</th>" : ""}</tr></thead>
          <tbody>
            ${d.seen.map(s => `
              <tr>
                <td class="mono">${esc(fmtServerSecond(s.scanned_at))}</td>
                <td class="mono">${esc(s.ip_address)}</td>
                <td>${runLed(RUN_OUTCOMES, s.outcome)}${s.protocol ? ` <span class="muted">qua ${esc(SCAN_PROTOCOLS[s.protocol] || s.protocol)}</span>` : ""}</td>
                ${can("scan.view") ? `<td>${scanRunLink(s.run_id)}</td>` : ""}
              </tr>`).join("")}
          </tbody>
        </table></div>
        ${d.seen_total > d.seen.length ? `<p class="table-foot">Đang hiện ${d.seen.length} lần gần nhất trên ${d.seen_total} lần.</p>` : ""}
      </section>
      ${d.has_deep_data ? `
      <section class="panel table-panel">
        <div class="toolbar"><h2>Phần mềm đã cài (${d.software_count})</h2>
          ${d.software_count ? `<label class="search">${icon("search")}
            <input type="search" id="device-sw-q" placeholder="Lọc theo tên phần mềm" aria-label="Lọc phần mềm" autocomplete="off"></label>` : ""}
        </div>
        ${d.software_count ? `
        <div class="table-scroll"><table>
          <thead><tr><th>Tên</th><th>Phiên bản</th></tr></thead>
          <tbody id="device-sw-rows"><tr><td colspan="2" class="wrap"><p class="note-hint">Đang tải…</p></td></tr></tbody>
        </table></div>
        <div class="table-foot" id="device-sw-foot" hidden></div>`
        : `<p class="note-hint device-empty">Quét mạng chưa thu được danh sách phần mềm của máy này.</p>`}
      </section>` : ""}`;

    const q = box.querySelector("#device-sw-q");
    if (q) {
      let timer;
      q.oninput = () => {
        clearTimeout(timer);
        timer = setTimeout(() => { software.q = q.value.trim(); software.offset = 0; drawSoftware().catch(showError); }, 300);
      };
    }
    if (box.querySelector("#device-sw-rows")) drawSoftware().catch(showError);
  };

  const load = async () => {
    const data = await api(`/scan-devices/${id}`);
    if ($app !== box || !box.isConnected) return;
    d = data;
    software.q = "";
    software.offset = 0;
    draw();
  };
  box.onclick = e => {
    const act = e.target.closest("[data-act]"), sw = e.target.closest("[data-sw]");
    if (act && d) scanDeviceAction(act.dataset.act, d, () => load().catch(showError));
    if (sw) {
      software.offset = Math.max(0, software.offset + Number(sw.dataset.sw) * DEVICE_SOFTWARE_PAGE);
      drawSoftware().catch(showError);
    }
  };
  await load();
}

// ===================== Phần mềm: đang cài, được phép / bị cấm, máy vi phạm, lịch sử cài / gỡ =====================
// Phân loại của một TÊN phần mềm (mọi phiên bản): khóa của API (SoftwarePolicyChoice trong schemas.py) → [màu đèn, nhãn]
const SOFTWARE_POLICIES = {
  banned: ["broken", "Bị cấm"],
  allowed: ["ready", "Được phép"],
  unclassified: ["archived", "Chưa phân loại"],
};
// Một dòng lịch sử: khóa của API (SOFTWARE_INSTALL / SOFTWARE_REMOVE trong models.py) → [màu đèn, nhãn]
const SOFTWARE_ACTIONS = { install: ["ready", "Cài"], remove: ["archived", "Gỡ"] };
const SOFTWARE_PAGE_SIZE = 50;
const ASSET_SOFTWARE_CHANGES = 50;  // số dòng lịch sử hiện ngay ở trang tài sản
// Những gì đang lọc ở từng thẻ, giữ lại khi đổi thẻ rồi quay về
const softwareView = {
  installed: { q: "", policy: "", offset: 0 },
  policy: { q: "", policy: "", offset: 0 },
  violations: { q: "", offset: 0 },
  changes: { q: "", action: "", offset: 0 },
};
let softwareRequest = 0;
const softwareAssetCell = asset => `<a class="tape" href="#/assets/${asset.id}">${esc(asset.asset_tag)}</a><div class="cell-sub">${esc(asset.name)}</div>`;

// Bốn thẻ của trang Phần mềm. Mỗi thẻ: đường dẫn, nhãn, câu mô tả, ô tìm, ô lọc (nếu có), API, đầu bảng và cách vẽ một dòng.
const SOFTWARE_TABS = {
  installed: {
    path: "software", label: "Đang cài",
    about: "Phần mềm đang cài trên các tài sản, theo báo cáo của agent và kết quả quét sâu. Tên là tên máy tự báo; phân loại gắn với tên và áp cho mọi phiên bản.",
    search: "Tìm theo tên phần mềm", filter: ["policy", "Mọi phân loại", SOFTWARE_POLICIES],
    url: v => `/software?${v.policy ? `policy=${v.policy}` : ""}`,
    head: ["Tên phần mềm", "Số máy", "Số phiên bản", "Phân loại", ""],
    empty: v => v.q || v.policy ? "Không có phần mềm nào khớp điều kiện lọc." : "Chưa có máy nào báo phần mềm. Danh sách có dữ liệu sau lần báo cáo đầu tiên của agent hoặc lần quét sâu đầu tiên.",
    row: (s, i, manage) => `
      <td class="wrap sw-name">${esc(s.name)}</td>
      <td class="mono">${s.machines}</td>
      <td class="mono muted">${s.versions}</td>
      <td>${runLed(SOFTWARE_POLICIES, s.policy)}${softwareWhoLink(s, i)}</td>
      <td><div class="row-actions">${manage ? softwarePolicyButtons(s.policy, i) : ""}</div></td>`,
  },
  policy: {
    path: "software/policy", label: "Được phép / bị cấm",
    about: "Các tên phần mềm đã được phân loại. Tên bị cấm khai báo được trước khi có máy nào cài; tên chưa có ở đây là chưa phân loại.",
    search: "Tìm theo tên phần mềm", filter: ["policy", "Bị cấm và được phép", { banned: SOFTWARE_POLICIES.banned, allowed: SOFTWARE_POLICIES.allowed }],
    url: v => `/software-policies?${v.policy ? `policy=${v.policy}` : ""}`,
    head: ["Tên phần mềm", "Phân loại", "Số máy đang cài", ""],
    empty: v => v.q || v.policy ? "Không có tên nào khớp điều kiện lọc." : "Chưa có tên phần mềm nào được phân loại.",
    row: (s, i, manage) => `
      <td class="wrap sw-name">${esc(s.name)}</td>
      <td>${runLed(SOFTWARE_POLICIES, s.policy)}${softwareWhoLink(s, i)}</td>
      <td class="mono">${s.machines}</td>
      <td><div class="row-actions">${manage ? softwarePolicyButtons(s.policy, i) : ""}</div></td>`,
  },
  violations: {
    path: "software/violations", label: "Máy vi phạm",
    about: "Tài sản đang cài phần mềm bị cấm, mỗi dòng một phần mềm trên một máy. Máy gỡ phần mềm đó, hoặc tên được bỏ cấm, thì dòng tự mất ở lần kiểm kê sau.",
    search: "Tìm theo tên phần mềm, mã hoặc tên tài sản",
    url: () => "/software-violations?",
    head: ["Tài sản", "Đang giao cho", "Phần mềm bị cấm", "Phát hiện lúc", "Thấy máy gần nhất"],
    empty: v => v.q ? "Không có máy vi phạm nào khớp ô tìm." : "Không có máy nào đang cài phần mềm bị cấm.",
    summary: page => page.total ? `${page.machines} máy đang cài phần mềm bị cấm, tổng cộng ${page.total} lượt cài.` : "",
    row: v => `
      <td class="wrap sw-asset">${softwareAssetCell(v.asset)}</td>
      <td class="wrap">${v.holder ? esc(v.holder) : `<span class="muted">Chưa giao</span>`}</td>
      <td class="wrap sw-name">${esc(v.name)}<div class="cell-sub mono">${esc(v.version || "Không rõ phiên bản")}</div></td>
      <td>${v.detected_at ? `<span class="mono muted">${esc(fmtServerMinute(v.detected_at))}</span>` : `<span class="muted">Có từ lần kiểm kê đầu</span>`}</td>
      <td class="mono muted">${esc(fmtServerMinute(v.last_seen))}</td>`,
  },
  changes: {
    path: "software/changes", label: "Lịch sử cài / gỡ",
    about: "Phần mềm được cài thêm hoặc gỡ đi giữa hai lần kiểm kê liên tiếp của cùng một máy. Lần kiểm kê đầu tiên của máy không tính là cài; nâng phiên bản hiện thành một dòng gỡ và một dòng cài.",
    search: "Tìm theo tên phần mềm, mã hoặc tên tài sản", filter: ["action", "Cài và gỡ", SOFTWARE_ACTIONS],
    url: v => `/software-changes?${v.action ? `action=${v.action}` : ""}`,
    head: ["Phát hiện lúc", "Tài sản", "Phần mềm", "Phiên bản", "Thay đổi"],
    empty: v => v.q || v.action ? "Không có thay đổi nào khớp điều kiện lọc." : "Chưa ghi nhận lần cài hay gỡ phần mềm nào.",
    row: c => `
      <td class="mono muted">${esc(fmtServerMinute(c.detected_at))}</td>
      <td class="wrap sw-asset">${softwareAssetCell(c.asset)}</td>
      <td class="wrap sw-name">${esc(c.name)}</td>
      <td class="mono muted">${esc(c.version || "Không rõ")}</td>
      <td>${runLed(SOFTWARE_ACTIONS, c.action)}</td>`,
  },
};

// Dưới đèn "Bị cấm" của một tên đang có máy cài: lối sang thẻ Máy vi phạm, lọc sẵn theo tên đó
const softwareWhoLink = (s, i) => s.policy === "banned" && s.machines
  ? `<div class="cell-sub"><a href="#/software/violations" data-who="${i}">Xem máy vi phạm</a></div>` : "";

// Nút đổi phân loại của một dòng: chỉ hiện hai lựa chọn khác với phân loại đang có
function softwarePolicyButtons(current, i) {
  const labels = { banned: "Cấm", allowed: "Cho phép", unclassified: "Bỏ phân loại" };
  return Object.keys(labels).filter(key => key !== current)
    .map(key => `<button class="btn btn-sm" data-set="${key}" data-i="${i}">${labels[key]}</button>`).join("");
}

// Phân loại một tên phần mềm rồi báo kết quả. Trả về true khi đã lưu.
async function setSoftwarePolicy(name, policy, machines, form) {
  if (policy === "banned" && machines &&
      !confirm(`Cấm "${name}"? Phần mềm này đang cài trên ${machines} máy; những người quản lý danh sách sẽ nhận thông báo.`)) return false;
  try {
    const out = await api("/software-policies", { method: "PUT", body: { name, policy } });
    toast({
      banned: `Đã cấm ${out.name}` + (out.machines ? `. Đang cài trên ${out.machines} máy.` : ""),
      allowed: `Đã cho phép ${out.name}`,
      unclassified: `Đã bỏ phân loại ${out.name}`,
    }[policy]);
    refreshNotifications();
    return true;
  } catch (err) {
    if (form) showFormError(form, err); else showError(err);
    return false;
  }
}

async function viewSoftware(tab) {
  const box = $app, cfg = SOFTWARE_TABS[tab], view = softwareView[tab];
  const manage = can("software.policy.manage");
  let page = null;
  const [field, all, options] = cfg.filter || [];
  box.innerHTML = `
    <div class="page-head">
      <div>
        <h1>Phần mềm</h1>
        <p class="subtitle">${cfg.about}</p>
      </div>
    </div>
    <nav class="tabs-line" aria-label="Các danh sách phần mềm">
      ${Object.entries(SOFTWARE_TABS).map(([key, t]) => `<a href="#/${t.path}" class="${key === tab ? "active" : ""}" ${key === tab ? 'aria-current="page"' : ""}>${t.label}</a>`).join("")}
    </nav>
    ${tab === "policy" && manage ? `
    <form id="policy-add" class="panel inline-form policy-add" novalidate autocomplete="off">
      <label for="p-name"><span>Tên phần mềm <span class="req">*</span></span>
        <input id="p-name" name="name" maxlength="255" spellcheck="false" placeholder="Đúng tên máy báo về, ví dụ uTorrent">
        <small class="field-hint">So không phân biệt hoa thường và áp cho mọi phiên bản. Tên đã phân loại thì đổi phân loại của nó.</small>
      </label>
      <label for="p-policy" class="policy-choice"><span>Phân loại</span>
        <select id="p-policy" name="policy">
          <option value="banned">${SOFTWARE_POLICIES.banned[1]}</option>
          <option value="allowed">${SOFTWARE_POLICIES.allowed[1]}</option>
        </select>
      </label>
      <button class="btn btn-primary">Lưu phân loại</button>
    </form>` : ""}
    <section class="panel table-panel">
      <form id="software-filter" class="toolbar" role="search">
        <label class="search">${icon("search")}
          <input name="q" placeholder="${cfg.search}" value="${esc(view.q)}" aria-label="${cfg.search}" autocomplete="off">
        </label>
        ${cfg.filter ? `<select name="pick" class="software-pick" aria-label="Lọc">
          <option value="">${all}</option>
          ${Object.entries(options).map(([key, [, label]]) => `<option value="${key}" ${view[field] === key ? "selected" : ""}>${label}</option>`).join("")}
        </select>` : ""}
      </form>
      <div id="software-body"><div class="empty">Đang tải…</div></div>
    </section>`;

  const draw = () => {
    const pages = Math.max(1, Math.ceil(page.total / SOFTWARE_PAGE_SIZE));
    const current = Math.floor(view.offset / SOFTWARE_PAGE_SIZE) + 1;
    const summary = cfg.summary ? cfg.summary(page) : "";
    box.querySelector("#software-body").innerHTML = `
      ${summary ? `<p class="table-note">${esc(summary)}</p>` : ""}
      <div class="table-scroll"><table class="software-list sw-${tab}">
        <thead><tr>${cfg.head.map(h => `<th>${h}</th>`).join("")}</tr></thead>
        <tbody>${page.items.map((item, i) => `<tr>${cfg.row(item, i, manage)}</tr>`).join("") || emptyRow(cfg.head.length, cfg.empty(view))}</tbody>
      </table></div>
      ${page.total ? `<div class="table-foot">
        <span>Hiển thị ${view.offset + 1}-${view.offset + page.items.length} trong ${page.total}</span>
        ${page.total > SOFTWARE_PAGE_SIZE ? `<div class="pager">
          <button class="btn btn-sm" data-turn="-1" ${current <= 1 ? "disabled" : ""}>Trang trước</button>
          <span>Trang ${current}/${pages}</span>
          <button class="btn btn-sm" data-turn="1" ${current >= pages ? "disabled" : ""}>Trang sau</button>
        </div>` : ""}
      </div>` : ""}`;
  };
  const refresh = async () => {
    const mine = ++softwareRequest;
    const got = await api(`${cfg.url(view)}&q=${encodeURIComponent(view.q)}&limit=${SOFTWARE_PAGE_SIZE}&offset=${view.offset}`);
    if (mine !== softwareRequest || $app !== box || !box.isConnected) return;
    if (!got.items.length && view.offset > 0) {  // trang đang xem không còn dòng nào
      view.offset = 0;
      return refresh();
    }
    page = got;
    draw();
  };
  const reload = () => refresh().catch(showError);

  const form = box.querySelector("#software-filter");
  let timer;
  const apply = () => {
    view.q = form.q.value.trim();
    if (field) view[field] = form.pick.value;
    view.offset = 0;
    reload();
  };
  form.onsubmit = e => { e.preventDefault(); clearTimeout(timer); apply(); };
  form.q.oninput = () => { clearTimeout(timer); timer = setTimeout(apply, 300); };
  if (field) form.pick.onchange = apply;

  box.querySelector("#software-body").onclick = async e => {
    const turn = e.target.closest("[data-turn]"), set = e.target.closest("[data-set]"), who = e.target.closest("[data-who]");
    if (turn) {
      view.offset = Math.max(0, view.offset + Number(turn.dataset.turn) * SOFTWARE_PAGE_SIZE);
      reload();
    } else if (set && page) {
      const item = page.items[Number(set.dataset.i)];
      if (item && await setSoftwarePolicy(item.name, set.dataset.set, item.machines)) reload();
    } else if (who && page) {  // sang thẻ Máy vi phạm, lọc sẵn theo tên phần mềm này
      const item = page.items[Number(who.dataset.who)];
      if (item) Object.assign(softwareView.violations, { q: item.name, offset: 0 });
    }
  };

  const add = box.querySelector("#policy-add");
  if (add) {
    watchFieldErrors(add);
    add.onsubmit = async e => {
      e.preventDefault();
      if (!checkFields(add, [{ name: "name", label: "tên phần mềm", required: true }])) return;
      const name = add.name.value.trim();
      // Số máy đang cài chưa biết ở đây: hỏi máy chủ trước để câu xác nhận nói đúng
      let machines = 0;
      if (add.policy.value === "banned") {
        try {
          const found = await api(`/software?q=${encodeURIComponent(name)}&limit=200`);
          machines = (found.items.find(s => s.name.toLowerCase() === name.toLowerCase()) || { machines: 0 }).machines;
        } catch (err) { showError(err); return; }
      }
      if (await setSoftwarePolicy(name, add.policy.value, machines, add)) {
        add.reset();
        reload();
      }
    };
  }
  await refresh();
}

// ===================== Thông báo =====================
// Loại thông báo (hằng NOTIFY_* trong models.py) → [màu của chấm, tiêu đề ngắn]. Câu đầy đủ do máy chủ viết.
const NOTIFY_KINDS = {
  software_banned_found: ["bad", "Máy có phần mềm bị cấm"],
  software_banned_marked: ["warn", "Phần mềm vừa bị cấm"],
};
const NOTIFY_PAGE_SIZE = 20;
const NOTIFY_POLL_MS = 60000;  // nhịp hỏi lại số thông báo chưa đọc
const notifyView = { unread: false, offset: 0 };
let notifySeen = "";  // nội dung lần hỏi gần nhất, để chỉ vẽ lại thanh trên khi có gì đổi

const notifyKind = n => NOTIFY_KINDS[n.kind] || ["mute", "Thông báo"];
// Nơi một thông báo dẫn tới. Đường dẫn chỉ ghép từ id là số và các đường dẫn cố định, không lấy chuỗi nào của máy chủ.
function notifyHref(n) {
  if (n.asset) return `#/assets/${Number(n.asset.id)}`;
  return n.kind === "software_banned_marked" && can("asset.view_all") ? "#/software/violations" : "#/notifications";
}

function resetNotifications() {
  notifySeen = "";
  M.counts.notifications = 0;
  M.notify = { unread: 0, items: [] };
}

// Lấy 5 thông báo mới nhất và số chưa đọc cho cái chuông ở thanh trên và mục menu Thông báo. Gọi lúc đăng nhập,
// mỗi lần mở một màn và theo nhịp NOTIFY_POLL_MS. Dùng fetch thẳng chứ không qua api(): một lần hỏi nền bị 401
// không được tự bật màn đăng nhập đè lên form người dùng đang nhập dở; lỗi nào cũng bỏ qua, nhịp sau hỏi lại.
async function refreshNotifications() {
  const user = me;
  if (!user) return;
  let page;
  try {
    const res = await fetch("/api/notifications?limit=5");
    if (!res.ok) return;
    page = await res.json();
  } catch { return; }
  if (me !== user) return;  // đã đăng xuất hoặc đổi tài khoản trong lúc chờ
  const seen = JSON.stringify(page);
  if (seen === notifySeen) return;
  notifySeen = seen;
  M.counts.notifications = page.unread;
  M.notify = {
    unread: page.unread,
    items: page.items.map(n => ({
      id: n.id, title: notifyKind(n)[1], tone: notifyKind(n)[0], body: n.message,
      at: fmtServerMinute(n.created_at), href: notifyHref(n), read: n.read,
    })),
  };
  M.syncChrome();
}

// Đánh dấu đã đọc một thông báo vừa được bấm mở (ở cái chuông hoặc ở trang Thông báo). Không chặn việc chuyển trang.
function openedNotification(id) {
  api(`/notifications/${id}/read`, { method: "POST" }).then(refreshNotifications, () => {});
}

async function viewNotifications() {
  const box = $app;
  let page = null;
  const item = n => {
    const [tone, title] = notifyKind(n), href = notifyHref(n);
    const link = n.asset ? `Mở tài sản ${esc(n.asset.asset_tag)}` : href === "#/software/violations" ? "Xem các máy vi phạm" : "";
    return `
      <li class="notice t-${tone} ${n.read ? "" : "unread"}">
        <span class="mark" aria-hidden="true"></span>
        <div class="notice-main">
          <div class="notice-title">${esc(title)}${n.read ? "" : ` <span class="notice-new">Chưa đọc</span>`}</div>
          <div class="notice-body">${esc(n.message)}</div>
          <div class="notice-meta"><time class="mono">${esc(fmtServerMinute(n.created_at))}</time>${link ? ` · <a href="${href}" data-notif-id="${n.id}">${link}</a>` : ""}</div>
        </div>
        ${n.read ? "" : `<button class="btn btn-sm" data-read="${n.id}">Đánh dấu đã đọc</button>`}
      </li>`;
  };
  const draw = () => {
    const pages = Math.max(1, Math.ceil(page.total / NOTIFY_PAGE_SIZE));
    const current = Math.floor(notifyView.offset / NOTIFY_PAGE_SIZE) + 1;
    box.innerHTML = `
      <div class="page-head">
        <div>
          <h1>Thông báo</h1>
          <p class="subtitle">${page.unread ? `${page.unread} thông báo chưa đọc.` : "Không có thông báo nào chưa đọc."}</p>
        </div>
        ${page.unread ? `<button class="btn" data-read-all>Đánh dấu tất cả đã đọc</button>` : ""}
      </div>
      <section class="panel table-panel">
        <div class="toolbar">
          <div class="tabs-line tabs-plain" role="group" aria-label="Lọc thông báo">
            <button type="button" data-show="all" class="${notifyView.unread ? "" : "active"}">Tất cả</button>
            <button type="button" data-show="unread" class="${notifyView.unread ? "active" : ""}">Chưa đọc${page.unread ? ` (${page.unread})` : ""}</button>
          </div>
        </div>
        ${page.items.length ? `<ol class="notices">${page.items.map(item).join("")}</ol>`
          : `<div class="empty">${notifyView.unread ? "Không có thông báo nào chưa đọc." : "Chưa có thông báo nào."}</div>`}
        ${page.total > NOTIFY_PAGE_SIZE ? `<div class="table-foot">
          <span>Hiển thị ${notifyView.offset + 1}-${notifyView.offset + page.items.length} trong ${page.total}</span>
          <div class="pager">
            <button class="btn btn-sm" data-turn="-1" ${current <= 1 ? "disabled" : ""}>Trang trước</button>
            <span>Trang ${current}/${pages}</span>
            <button class="btn btn-sm" data-turn="1" ${current >= pages ? "disabled" : ""}>Trang sau</button>
          </div>
        </div>` : ""}
      </section>`;
  };
  const refresh = async () => {
    const got = await api(`/notifications?limit=${NOTIFY_PAGE_SIZE}&offset=${notifyView.offset}${notifyView.unread ? "&unread=true" : ""}`);
    if ($app !== box || !box.isConnected) return;
    if (!got.items.length && notifyView.offset > 0) {
      notifyView.offset = 0;
      return refresh();
    }
    page = got;
    draw();
  };
  const reload = () => refresh().then(refreshNotifications).catch(showError);
  box.onclick = async e => {
    const show = e.target.closest("[data-show]"), turn = e.target.closest("[data-turn]"), read = e.target.closest("[data-read]");
    try {
      if (show) {
        notifyView.unread = show.dataset.show === "unread";
        notifyView.offset = 0;
      } else if (turn) {
        notifyView.offset = Math.max(0, notifyView.offset + Number(turn.dataset.turn) * NOTIFY_PAGE_SIZE);
      } else if (read) {
        await api(`/notifications/${Number(read.dataset.read)}/read`, { method: "POST" });
      } else if (e.target.closest("[data-read-all]")) {
        const out = await api("/notifications/read-all", { method: "POST" });
        toast(`Đã đánh dấu ${out.marked} thông báo là đã đọc`);
      } else return;
    } catch (err) { showError(err); return; }
    reload();
  };
  await refresh();
}

// ===================== Đăng ký màn thật với khung trang =====================
// Mỗi dòng: [đường dẫn sau "#/", hàm vẽ, quyền cần có để mở (nếu có), mục menu được tô đậm, tiêu đề tab].
// Tham số :id chỉ khớp số. Điều hướng, kiểm tra quyền mở trang và khung trang do core.js lo.
// Đường dẫn #/assets/:id đã nằm trên tem QR đã in, không đổi được.
const routes = [
  ["assets", () => viewAssetList(), null, "assets", "Tài sản"],
  ["assets/new", () => viewAssetForm(null), "asset.write", "assets", "Thêm tài sản"],
  ["assets/:id/edit", p => viewAssetForm(Number(p.id)), "asset.write", "assets", "Sửa tài sản"],
  ["assets/:id", p => viewAssetDetail(Number(p.id)), null, "assets", "Tài sản"],
  ["employees", () => viewSimple(SIMPLE.employees), "asset.view_all", "employees", "Nhân viên"],
  ["employees/:id", p => viewEmployee(Number(p.id)), "asset.view_all", "employees", "Nhân viên"],
  ["locations", () => viewSimple(SIMPLE.locations), "asset.view_all", "locations", "Vị trí"],
  ["categories", () => viewSimple(SIMPLE.categories), "asset.view_all", "categories", "Danh mục"],
  ["agents", () => viewAgents(), "asset.view_all", "agents", "Agent"],
  ["discovery/devices", () => viewScanDevices(), "asset.view_all", "discovery/devices", "Thiết bị quét"],
  ["discovery/devices/:id", p => viewScanDevice(Number(p.id)), "asset.view_all", "discovery/devices", "Thiết bị quét"],
  ["discovery/targets", () => viewScanTargets(), "scan.view", "discovery/targets", "Mục tiêu và lịch quét"],
  ["discovery/targets/new", () => viewScanTargetForm(null), "scan.manage", "discovery/targets", "Thêm mục tiêu quét"],
  ["discovery/targets/:id", p => viewScanTargetForm(Number(p.id)), "scan.manage", "discovery/targets", "Sửa mục tiêu quét"],
  ["discovery/runs", () => viewScanRuns(), "scan.view", "discovery/runs", "Phiên quét"],
  ["discovery/runs/:id", p => viewScanRun(Number(p.id)), "scan.view", "discovery/runs", "Phiên quét"],
  ["discovery/credentials", () => viewScanCredentials(), "scan.credential.manage", "discovery/credentials", "Thông tin xác thực"],
  ["discovery/credentials/new", () => viewScanCredentialForm(null), "scan.credential.manage", "discovery/credentials", "Thêm thông tin xác thực"],
  ["discovery/credentials/:id", p => viewScanCredentialForm(Number(p.id)), "scan.credential.manage", "discovery/credentials", "Sửa thông tin xác thực"],
  ["software", () => viewSoftware("installed"), "asset.view_all", "software", "Phần mềm"],
  ["software/policy", () => viewSoftware("policy"), "asset.view_all", "software", "Phần mềm được phép / bị cấm"],
  ["software/violations", () => viewSoftware("violations"), "asset.view_all", "software", "Máy vi phạm"],
  ["software/changes", () => viewSoftware("changes"), "asset.view_all", "software", "Lịch sử cài / gỡ phần mềm"],
  ["notifications", () => viewNotifications(), null, "notifications", "Thông báo"],
  ["users", () => viewUsers(), "user.manage", "users", "Tài khoản"],
  ["settings", () => viewSettings(), null, null, "Cài đặt"],
];
for (const [path, view, perm, nav, title] of routes) M.real(path, { view, perm, nav, title });

// core.js đã vẽ khung và một ô #app trống; vẽ nội dung của màn thật vào đó
M.hooks.open = async (def, params) => {
  const box = ($app = document.getElementById("app"));
  refreshNotifications();
  try {
    await def.view(params);
  } catch (err) {
    if (!err.authRequired) box.innerHTML = `<p class="error">${esc(err.message)}</p>`;
  }
};
M.hooks.login = requireLogin;  // core.js gọi khi chưa có tài khoản đăng nhập
M.hooks.logout = logout;       // nút Đăng xuất ở menu tài khoản trên thanh trên

// ===================== Khởi động =====================
async function start() {
  try {
    setMe(await api("/auth/me"));  // 401 thì api() tự hiện màn đăng nhập
  } catch (err) {
    if (!err.authRequired) document.getElementById("root").innerHTML = `<p class="error" style="padding:24px">${esc(err.message)}</p>`;
    return;
  }
  refreshPendingCount();
  M.refresh();
}
// Nhịp hỏi lại thông báo chạy suốt đời trang, kể cả khi trang mở ra ở màn đăng nhập (start() dừng sớm
// vì 401): refreshNotifications tự bỏ qua khi chưa có tài khoản đăng nhập.
setInterval(() => { if (!document.hidden) refreshNotifications(); }, NOTIFY_POLL_MS);

document.addEventListener("click", e => {
  // Nút chọn giao diện nằm trong trang Cài đặt (vẽ lại mỗi lần mở) nên bắt sự kiện ở document
  const themeBtn = e.target.closest("[data-theme-btn]");
  if (themeBtn) M.setTheme(themeBtn.dataset.themeBtn);
  // Một dòng thông báo vừa được bấm mở: ở cái chuông trên thanh trên (do core.js vẽ) hoặc ở trang Thông báo
  const note = e.target.closest("[data-notif-id]");
  if (note && me) openedNotification(Number(note.dataset.notifId));
});
start();
