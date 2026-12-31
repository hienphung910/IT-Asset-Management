/* Kết nối thật Module 2 (Kiểm kê, Thanh lý, Điều khoản, Biên bản bàn giao)
   vào khung giao diện hiện có (core.js + style.css + app.css). */
(() => {
  const M = window.M;
  if (!M) return;

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Có lỗi xảy ra");
    return data;
  }

  function fmtVN(iso) {
    if (!iso) return "";
    const d = new Date(iso.endsWith("Z") ? iso : iso + "Z");
    if (isNaN(d)) return iso.slice(0, 16).replace("T", " ");
    return d.toLocaleString("sv-SE", { timeZone: "Asia/Ho_Chi_Minh" }).slice(0, 16);
  }

  const ST_STATUS = { open: "Đang mở", closed: "Đã đóng", completed: "Hoàn tất" };
  const DISP_STATE = { pending: "Chờ duyệt", approved: "Đã duyệt", rejected: "Từ chối" };
  const HO_STATUS = { pending: "Chờ ký", signed: "Đã ký", rejected: "Từ chối" };
  const HO_KIND = { issue: "Cấp phát", return: "Thu hồi", transfer: "Điều chuyển" };
  const DISC_TYPE = { missing: "Thất lạc", wrong_location: "Sai vị trí", out_of_scope: "Ngoài sổ" };

  // 1. Kiểm kê & Xử lý chênh lệch (#/stocktakes)
  M.screen("stocktakes", {
    nav: "stocktakes",
    title: "Kiểm kê tài sản",
    codes: ["NV-2.4.3", "NV-2.4.4"],
    render: () => {
      const id = "st-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/stocktakes");
          el.innerHTML = M.panel({
            title: `Đợt kiểm kê (${rows.length})`,
            flush: true,
            actions: M.btn("Mở đợt kiểm kê", { act: "st-new-modal", primary: true }),
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Mã đợt", r: (r) => `<span class="mono small">${M.esc(r.code)}</span>` },
                    { h: "Tên đợt", r: (r) => M.esc(r.name) },
                    { h: "Tiến độ", r: (r) => `${r.scanned_count}/${r.total_count}` },
                    { h: "Chênh lệch", r: (r) => `${r.discrepancy_count} (chưa xử lý: ${r.unresolved_count})` },
                    { h: "Trạng thái", r: (r) => M.esc(ST_STATUS[r.status] || r.status) },
                  ],
                  rows,
                  href: (r) => "#/stocktakes/" + r.id,
                  })
              : `<div class="empty">Chưa có đợt kiểm kê nào.</div>`,
            });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Kiểm kê tài sản", codes: ["NV-2.4.3", "NV-2.4.4"], body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  async function openStocktakeFormModal() {
    let locs = [], cats = [];
    try { locs = await api("/api/locations"); } catch (_) {}
    try { cats = await api("/api/categories"); } catch (_) {}
    const wrap = document.createElement("div");
    wrap.id = "st-modal-overlay";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="panel" style="width:460px;max-width:94vw;background:#fff;padding:18px;border-radius:8px">
      <h3 style="margin:0 0 12px">Mở đợt kiểm kê mới</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Tên đợt kiểm kê *</label><input id="st-f-name" class="input" style="width:100%" placeholder="VD: Kiểm kê quý IV - Tòa A"></div>
        <div><label class="small muted">Vị trí (để trống = toàn bộ)</label><select id="st-f-loc" class="input" style="width:100%"><option value="">-- Tất cả vị trí --</option>${(locs || []).map((l) => `<option value="${l.id}">${M.esc(l.name)}</option>`).join("")}</select></div>
        <div><label class="small muted">Danh mục (để trống = toàn bộ)</label><select id="st-f-cat" class="input" style="width:100%"><option value="">-- Tất cả danh mục --</option>${(cats || []).map((c) => `<option value="${c.id}">${M.esc(c.name)}</option>`).join("")}</select></div>
        <div><label class="small muted">Thời hạn</label><input id="st-f-due" type="date" class="input" style="width:100%"></div>
        <div><label class="small muted">Người thực hiện</label><input id="st-f-assignee" class="input" style="width:100%" placeholder="Tên hoặc username"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="st-f-cancel" class="btn">Hủy</button>
        <button id="st-f-submit" class="btn primary">Mở đợt</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("st-f-cancel").onclick = () => wrap.remove();
    document.getElementById("st-f-submit").onclick = () => {
      const name = (document.getElementById("st-f-name")?.value || "").trim();
      if (!name) return M.toast("Vui lòng nhập tên đợt kiểm kê.");
      const location_id = Number(document.getElementById("st-f-loc")?.value) || null;
      const category_id = Number(document.getElementById("st-f-cat")?.value) || null;
      const due_date = document.getElementById("st-f-due")?.value || "";
      const assignee = (document.getElementById("st-f-assignee")?.value || "").trim();
      api("/api/stocktakes", { method: "POST", body: JSON.stringify({ name, location_id, category_id, due_date, assignee }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã mở đợt kiểm kê mới.");
          const tb = document.querySelector("table tbody");
          if (tb) delete tb.dataset.real;
          forceRealStocktakes();
          })
        .catch((err) => M.toast(err.message));
    };
  }

  M.action("st-new-modal", () => openStocktakeFormModal());

  M.screen("stocktakes/:id", {
    nav: "stocktakes",
    title: "Chi tiết kiểm kê",
    codes: ["NV-2.4.3", "NV-2.4.4"],
    render: (p) => {
      const id = "st-detail-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const s = await api(`/api/stocktakes/${p.id}`);
          const discs = s.items.filter((i) => i.discrepancy_type);
          el.innerHTML =
            `<div class="row" style="margin-bottom:12px">` +
            (s.status === "open"
              ? M.btn("Quét mã tài sản", { act: "st-scan-prompt", arg: s.id, primary: true }) +
                M.btn("Đóng đợt", { act: "st-close-real", arg: s.id })
              : "") +
            `</div>` +
            M.panel({
              title: `Danh sách tài sản (${s.items.length})`,
              flush: true,
              body: M.table({
                cols: [
                  { h: "Mã TS", r: (i) => `<span class="mono small">${M.esc(i.asset_tag)}</span>` },
                  { h: "Tên tài sản", r: (i) => M.esc(i.asset_name) },
                  { h: "Đã quét", r: (i) => (i.scanned ? "Có" : "Chưa") },
                  { h: "Chênh lệch", r: (i) => M.esc(DISC_TYPE[i.discrepancy_type] || "—") },
                  { h: "Kết luận", r: (i) => M.esc(i.resolution || "—") },
                  {
                    h: "",
                    r: (i) =>
                      i.discrepancy_type && !i.resolved_at
                        ? M.btn("Xử lý", { act: "st-resolve-real", arg: `${s.id}:${i.id}` })
                        : "",
                    },
                ],
                rows: s.items,
                }),
              });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Chi tiết đợt kiểm kê", back: ["#/stocktakes", "Kiểm kê"], codes: ["NV-2.4.3", "NV-2.4.4"], body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("st-scan-prompt", (el, sid) => {
    const recentScans = [];
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:460px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Quét nhanh liên tục</h3>
      <div style="display:grid;gap:10px">
        <div>
          <label class="small muted">Mã tài sản * (nhấn Enter để quét tiếp)</label>
          <input id="ss-tag" class="input" style="width:100%" placeholder="VD: TS-000001">
        </div>
        <div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <label class="small muted">Kết quả nhanh</label>
            <span id="ss-ctx-badge" class="mono small" style="background:#f3f4f6;padding:2px 8px;border-radius:999px;color:#374151">${window.__lastScannedTag ? `Vừa quét: ${M.esc(window.__lastScannedTag)}` : "Chưa chọn mã"}</span>
          </div>
          <div class="row" style="gap:6px;flex-wrap:wrap;margin-top:4px" id="ss-quick-btns">
            <button type="button" class="btn primary" data-result="matched" data-note="">Khớp</button>
            <button type="button" class="btn" data-result="location_mismatch" data-note="Sai vị trí">Sai vị trí</button>
            <button type="button" class="btn" data-result="damaged" data-note="Hỏng">Hỏng</button>
            <button type="button" class="btn" data-result="missing" data-note="Mất">Mất</button>
          </div>
        </div>
        <div id="ss-loc-wrap" style="display:none">
          <label class="small muted">Phòng / Vị trí thực tế *</label>
          <input id="ss-actual-loc" class="input" style="width:100%" placeholder="VD: Phòng IT - Tầng 3">
        </div>
        <div>
          <label class="small muted" id="ss-note-label">Ghi chú tình trạng</label>
          <input id="ss-note" class="input" style="width:100%" placeholder="Để trống nếu khớp">
        </div>
        <div id="ss-recent" class="small muted" style="border-top:1px solid #e5e7eb;padding-top:8px">Chưa có lần quét nào trong phiên này.</div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ss-cancel" class="btn">Đóng</button>
        <button id="ss-submit" class="btn primary">Ghi nhận &amp; Quét tiếp</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const tagInput = document.getElementById("ss-tag");
    const noteInput = document.getElementById("ss-note");
    const locWrap = document.getElementById("ss-loc-wrap");
    const locInput = document.getElementById("ss-actual-loc");
    const noteLabel = document.getElementById("ss-note-label");
    const ctxBadge = document.getElementById("ss-ctx-badge");
    const recentEl = document.getElementById("ss-recent");
    let selectedResult = "matched";
    if (tagInput) {
      tagInput.focus();
      tagInput.oninput = () => {
        const v = (tagInput.value || "").trim();
        if (ctxBadge) ctxBadge.textContent = v ? `Đang nhập: ${v}` : (window.__lastScannedTag ? `Vừa quét: ${window.__lastScannedTag}` : "Chưa chọn mã");
        };
    }
    wrap.querySelectorAll("[data-result]").forEach((b) => {
      b.onclick = () => {
        selectedResult = b.dataset.result || "matched";
        wrap.querySelectorAll("[data-result]").forEach((x) => x.classList.toggle("primary", x === b));
        if (locWrap) locWrap.style.display = selectedResult === "location_mismatch" ? "block" : "none";
        if (noteLabel) noteLabel.textContent = (selectedResult === "damaged" || selectedResult === "missing") ? "Ghi chú tình trạng * (bắt buộc)" : "Ghi chú tình trạng";
        if (noteInput) {
          noteInput.placeholder = (selectedResult === "damaged" || selectedResult === "missing") ? "Nhập ghi chú ngắn (VD: Vỡ màn hình / Không tìm thấy)..." : "Để trống nếu khớp";
          noteInput.value = b.dataset.note || "";
          }
        };
    });
    const doScan = () => {
      const asset_tag = (tagInput?.value || "").trim();
      const rawNote = (noteInput?.value || "").trim();
      const actualLoc = (locInput?.value || "").trim();
      if (!asset_tag) return M.toast("Vui lòng nhập mã tài sản.");
      if (selectedResult === "location_mismatch" && !actualLoc) return M.toast("Vui lòng nhập phòng / vị trí thực tế.");
      if ((selectedResult === "damaged" || selectedResult === "missing") && !rawNote) return M.toast("Vui lòng nhập ghi chú ngắn cho tài sản Hỏng / Mất.");
      let condition_note = rawNote;
      if (selectedResult === "location_mismatch") condition_note = `Sai vị trí — Thực tế: ${actualLoc}${rawNote && rawNote !== "Sai vị trí" ? ` (${rawNote})` : ""}`;
      if (selectedResult === "damaged" || selectedResult === "missing") condition_note = `${rawNote} [pending_manager_action]`;
      const submitBtn = document.getElementById("ss-submit");
      if (submitBtn) submitBtn.disabled = true;
      api(`/api/stocktakes/${sid}/scan`, { method: "POST", body: JSON.stringify({ asset_tag, condition_note }) })
        .then(() => {
          window.__lastScannedTag = asset_tag;
          recentScans.unshift({ tag: asset_tag, note: condition_note || "Khớp", time: new Date().toLocaleTimeString() });
          if (recentScans.length > 5) recentScans.length = 5;
          if (recentEl) {
            recentEl.innerHTML = `<div style="font-weight:600;margin-bottom:4px">5 lần quét gần nhất:</div>` +
              recentScans.map((r) => `<div>• <span class="mono">${M.esc(r.tag)}</span> — ${M.esc(r.note)} (${r.time})</div>`).join("");
            }
          M.toast(`Đã quét ${asset_tag}`);
          if (tagInput) { tagInput.value = ""; tagInput.focus(); }
          const pb = document.querySelector(".page-body") || document.querySelector("main");
          if (pb) delete pb.dataset.realDetail;
          forceRealStocktakeDetail();
          })
        .catch((e) => M.toast(e.message))
        .finally(() => { if (submitBtn) submitBtn.disabled = false; });
    };
    document.getElementById("ss-cancel").onclick = () => wrap.remove();
    document.getElementById("ss-submit").onclick = doScan;
    if (tagInput) tagInput.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doScan(); } };
  });

  M.action("st-close-real", (el, sid) => {
    api(`/api/stocktakes/${sid}/close`, { method: "POST" })
      .then(() => {
        M.toast("Đã đóng đợt kiểm kê.");
        const pb = document.querySelector(".page-body") || document.querySelector("main");
        if (pb) delete pb.dataset.realDetail;
        forceRealStocktakeDetail();
        })
      .catch((e) => M.toast(e.message));
  });

  M.action("st-resolve-real", (el, arg) => {
    const [sid, iid] = arg.split(":");
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Xử lý chênh lệch kiểm kê</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Kết luận xử lý *</label><input id="sr-res" class="input" style="width:100%" placeholder="VD: Đã tìm thấy / Cập nhật vị trí"></div>
        <label class="small" style="display:flex;gap:8px;align-items:center"><input id="sr-loc" type="checkbox"> <span>Cập nhật vị trí tài sản theo thực tế</span></label>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="sr-cancel" class="btn">Hủy</button>
        <button id="sr-submit" class="btn primary">Lưu kết luận</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("sr-cancel").onclick = () => wrap.remove();
    document.getElementById("sr-submit").onclick = () => {
      const resolution = (document.getElementById("sr-res")?.value || "").trim();
      const update_location = !!document.getElementById("sr-loc")?.checked;
      if (!resolution) return M.toast("Vui lòng nhập kết luận xử lý.");
      api(`/api/stocktakes/${sid}/discrepancies/${iid}/resolve`, {
        method: "POST",
        body: JSON.stringify({ resolution, update_location }),
        })
        .then(() => {
          wrap.remove();
          M.toast("Đã ghi nhận kết luận.");
          const pb = document.querySelector(".page-body") || document.querySelector("main");
          if (pb) delete pb.dataset.realDetail;
          forceRealStocktakeDetail();
          })
        .catch((e) => M.toast(e.message));
    };
  });

  // 2. Thanh lý (#/disposals)
  M.screen("disposals", {
    nav: "disposals",
    title: "Thanh lý tài sản",
    codes: ["NV-2.2.4"],
    render: () => {
      const id = "disp-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/disposals");
          el.innerHTML = M.panel({
            title: `Phiếu thanh lý (${rows.length})`,
            flush: true,
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Mã phiếu", r: (r) => `<span class="mono small">${M.esc(r.code)}</span>` },
                    { h: "Tài sản", r: (r) => `${M.esc(r.asset_tag)} · ${M.esc(r.asset_name)}` },
                    { h: "Hình thức", r: (r) => M.esc(r.method) },
                    { h: "Lý do", r: (r) => M.esc(r.reason) },
                    { h: "Trạng thái", r: (r) => M.esc(DISP_STATE[r.state] || r.state) },
                    {
                      h: "",
                      r: (r) =>
                        r.state === "pending"
                          ? M.btn("Duyệt", { act: "disp-approve-real", arg: r.id, primary: true }) +
                            M.btn("Từ chối", { act: "disp-reject-real", arg: r.id })
                          : "",
                      },
                  ],
                  rows,
                  })
              : `<div class="empty">Chưa có phiếu thanh lý nào.</div>`,
            });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Thanh lý tài sản", codes: ["NV-2.2.4"], body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("disp-approve-real", (el, id) => {
    api(`/api/disposals/${id}/approve`, { method: "POST" })
      .then(() => {
        M.toast("Đã duyệt thanh lý tài sản.");
        const tb = document.querySelector("table tbody");
        if (tb) delete tb.dataset.real;
        forceRealDisposals();
        })
      .catch((e) => M.toast(e.message));
  });

  M.action("disp-reject-real", (el, id) => {
    api(`/api/disposals/${id}/reject`, { method: "POST" })
      .then(() => {
        M.toast("Đã từ chối phiếu thanh lý.");
        const tb = document.querySelector("table tbody");
        if (tb) delete tb.dataset.real;
        forceRealDisposals();
        })
      .catch((e) => M.toast(e.message));
  });

  // 3. Điều khoản sử dụng (#/terms) & Biên bản bàn giao (#/handovers)
  M.screen("terms", {
    nav: "terms",
    title: "Điều khoản sử dụng",
    codes: ["NV-2.3.3"],
    render: () => {
      const id = "terms-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/terms");
          el.innerHTML = M.panel({
            title: `Điều khoản sử dụng (${rows.length})`,
            flush: true,
            actions: M.btn("Thêm điều khoản", { act: "terms-new-real", primary: true }),
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Tiêu đề", r: (r) => M.esc(r.title) },
                    { h: "Phiên bản", r: (r) => `v${r.version}` },
                    { h: "Nội dung", r: (r) => M.esc(r.content) },
                  ],
                  rows,
                  })
              : `<div class="empty">Chưa có điều khoản nào.</div>`,
            });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Điều khoản sử dụng", codes: ["NV-2.3.3"], body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("terms-new-real", () => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:480px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Soạn điều khoản sử dụng mới</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Tiêu đề điều khoản *</label><input id="tm-title" class="input" style="width:100%" placeholder="VD: Điều khoản sử dụng thiết bị CNTT"></div>
        <div><label class="small muted">Nội dung điều khoản *</label><textarea id="tm-content" rows="5" class="input" style="width:100%" placeholder="Nhập nội dung điều khoản..."></textarea></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="tm-cancel" class="btn">Hủy</button>
        <button id="tm-submit" class="btn primary">Ban hành phiên bản mới</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("tm-cancel").onclick = () => wrap.remove();
    document.getElementById("tm-submit").onclick = () => {
      const title = (document.getElementById("tm-title")?.value || "").trim();
      const content = (document.getElementById("tm-content")?.value || "").trim();
      if (!title || !content) return M.toast("Vui lòng nhập đầy đủ tiêu đề và nội dung.");
      api("/api/terms", { method: "POST", body: JSON.stringify({ title, content }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã lưu điều khoản mới.");
          const root = document.getElementById("terms-real-root");
          if (root) root.remove();
          forceRealTerms();
          })
        .catch((e) => M.toast(e.message));
    };
  });

  M.screen("handovers", {
    nav: "handovers",
    title: "Biên bản bàn giao",
    codes: ["NV-2.3.1", "NV-2.3.2"],
    render: () => {
      const id = "ho-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/handovers");
          el.innerHTML = M.panel({
            title: `Biên bản bàn giao (${rows.length})`,
            flush: true,
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Số biên bản", r: (r) => `<span class="mono small">${M.esc(r.code)}</span>` },
                    { h: "Loại", r: (r) => M.esc(HO_KIND[r.kind] || r.kind) },
                    { h: "Nhân viên", r: (r) => M.esc(r.employee_name) },
                    { h: "Trạng thái", r: (r) => M.esc(HO_STATUS[r.status] || r.status) },
                    {
                      h: "",
                      r: (r) =>
                        M.btn("In / PDF", { act: "ho-print-real", arg: r.id }) +
                        (r.status === "pending"
                          ? M.btn("Ký xác nhận", { act: "ho-sign-real", arg: r.id, primary: true }) +
                            M.btn("Từ chối", { act: "ho-reject-real", arg: r.id })
                          : ""),
                      },
                  ],
                  rows,
                  })
              : `<div class="empty">Chưa có biên bản nào.</div>`,
            });
          window.__hoCache = rows;
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Biên bản bàn giao", codes: ["NV-2.3.1", "NV-2.3.2"], body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("ho-print-real", (el, id) => {
    const r = (window.__hoCache || []).find((x) => String(x.id) === String(id));
    if (!r) return M.toast("Không tìm thấy dữ liệu biên bản.");
    const w = window.open("", "_blank", "width=800,height=900");
    if (!w) return M.toast("Trình duyệt đã chặn cửa sổ in.");
    const assetsHtml = (r.assets || [])
      .map((a, idx) => `<tr><td>${idx + 1}</td><td>${M.esc(a.asset_tag)}</td><td>${M.esc(a.name)}</td><td>${M.esc(a.serial_number || "—")}</td></tr>`)
      .join("");
    w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${M.esc(r.code)}</title>
      <style>body{font-family:Arial,sans-serif;padding:28px;color:#111}h2{margin:0 0 8px}table{width:100%;border-collapse:collapse;margin:14px 0}th,td{border:1px solid #ccc;padding:8px;text-align:left;font-size:13px}.box{border:1px solid #ddd;padding:12px;margin:12px 0;background:#fafafa;font-size:13px}@media print{button{display:none}}</style>
      </head><body>
      <h2>BIÊN BẢN BÀN GIAO TÀI SẢN (${M.esc(r.code)})</h2>
      <p><b>Loại:</b> ${M.esc(HO_KIND[r.kind] || r.kind)} &nbsp;|&nbsp; <b>Nhân viên:</b> ${M.esc(r.employee_name)} &nbsp;|&nbsp; <b>Trạng thái:</b> ${M.esc(HO_STATUS[r.status] || r.status)}</p>
      <table><thead><tr><th>#</th><th>Mã tài sản</th><th>Tên thiết bị</th><th>Serial</th></tr></thead><tbody>${assetsHtml}</tbody></table>
      <div class="box"><b>${M.esc(r.terms_title)} (v${r.terms_version})</b><p style="white-space:pre-wrap;margin:6px 0 0">${M.esc(r.terms_content)}</p></div>
      <p><b>Xác nhận:</b> ${r.signed_at ? `Đã ký bởi ${M.esc(r.signed_by)} lúc ${M.esc(r.signed_at)} (IP: ${M.esc(r.signer_ip || "—")})` : r.reject_reason ? `Từ chối: ${M.esc(r.reject_reason)}` : "Chưa ký"}</p>
      <button onclick="window.print()">In / Lưu PDF</button>
      </body></html>`);
    w.document.close();
  });

  // 4. Yêu cầu cấp phát có phê duyệt & giữ chỗ (#/checkout-requests)
  M.screen("checkout-requests", {
    nav: "handovers",
    title: "Yêu cầu cấp phát",
    codes: ["NV-2.2.1"],
    render: () => {
      const id = "cr-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/checkout-requests");
          const fmtCrTime = (iso) => {
            if (!iso) return "—";
            const sIso = /[zZ]|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
            const d = new Date(sIso);
            return isNaN(d.getTime()) ? String(iso).slice(0, 16).replace("T", " ") : d.toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false });
          };
          window.__printCrVoucher = (r) => {
            const w = window.open("", "_blank", "width=760,height=640");
            if (!w) return M.toast("Trình duyệt đang chặn popup in phiếu.");
            w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${M.esc(r.code || "Phiếu yêu cầu")}</title>
              <style>body{font-family:Arial,sans-serif;padding:28px;color:#111}table{width:100%;border-collapse:collapse;margin:16px 0}td,th{border:1px solid #cbd5e1;padding:8px 10px;text-align:left}.sig{display:flex;justify-content:space-between;margin-top:36px;text-align:center}.sig div{width:42%}</style></head><body>
              <h2>PHIẾU YÊU CẦU CẤP PHÁT TÀI SẢN</h2>
              <div>Mã YC: <b>${M.esc(r.code || "—")}</b> · Thời gian: <b>${M.esc(fmtCrTime(r.created_at || r.requested_at))}</b></div>
              <table>
                <tr><th>Tài sản</th><td>${M.esc(r.asset_tag)} · ${M.esc(r.asset_name)}</td><th>Trạng thái</th><td><b>${M.esc(DISP_STATE[r.status] || r.status)}</b></td></tr>
                <tr><th>Nhân viên nhận</th><td>${M.esc(r.employee_name || "—")}</td><th>Người duyệt</th><td>${M.esc(r.approved_by || "—")}</td></tr>
                <tr><th>Lý do / Ghi chú</th><td colspan="3">${M.esc(r.reason || r.note || "—")}</td></tr>
              </table>
              <div class="sig"><div><b>Người lập / Duyệt</b><br><br><br>....................</div><div><b>Người nhận tài sản</b><br><br><br>....................</div></div>
              <script>window.onload=()=>window.print();<\/script></body></html>`);
            w.document.close();
          };
          const cntPending = rows.filter((r) => r.status === "pending").length;
          const cntApproved = rows.filter((r) => r.status === "approved").length;
          const cntRejected = rows.filter((r) => r.status === "rejected").length;
          const ST_BADGE = {
            pending: "background:#fef3c7;color:#92400e",
            approved: "background:#dcfce7;color:#166534",
            rejected: "background:#fee2e2;color:#b91c1c",
          };
          el.innerHTML =
            `<div class="small muted" style="margin-bottom:10px">TÀI SẢN › YÊU CẦU CẤP PHÁT</div>` +
            `<div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px">` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Tổng yêu cầu</div><div style="font-size:18px;font-weight:700">${rows.length}</div></div>` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Chờ duyệt</div><div style="font-size:18px;font-weight:700;color:#d97706">${cntPending}</div></div>` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Đã duyệt</div><div style="font-size:18px;font-weight:700;color:#16a34a">${cntApproved}</div></div>` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Từ chối</div><div style="font-size:18px;font-weight:700;color:#dc2626">${cntRejected}</div></div>` +
            `</div>` +
            `<div id="cr-form-box" style="display:none;margin-bottom:14px"></div>` +
            `<div style="display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap;align-items:center;justify-content:space-between">` +
            `<div style="display:flex;gap:8px;flex:1;flex-wrap:wrap"><input id="cr-q" class="input" style="min-width:220px;max-width:300px" placeholder="Tìm mã YC, mã TS, nhân viên..."><select id="cr-st" class="input" style="width:auto"><option value="">Tất cả trạng thái</option><option value="pending">Chờ duyệt</option><option value="approved">Đã duyệt</option><option value="rejected">Từ chối</option></select></div>` +
            `<button type="button" id="cr-csv" class="btn">Xuất CSV</button>` +
            `</div>` +
            `<div id="cr-table-wrap"></div>`;
          const renderCr = () => {
            const q = (document.getElementById("cr-q")?.value || "").trim().toLowerCase();
            const st = document.getElementById("cr-st")?.value || "";
            const filtered = rows.filter((r) => {
              if (st && r.status !== st) return false;
              if (q && !`${r.code || ""} ${r.asset_tag || ""} ${r.asset_name || ""} ${r.employee_name || ""}`.toLowerCase().includes(q)) return false;
              return true;
            });
            document.getElementById("cr-table-wrap").innerHTML = M.panel({
              title: `Yêu cầu cấp phát & giữ chỗ (${filtered.length})`,
              flush: true,
              actions: M.btn("Tạo yêu cầu cấp phát", { act: "cr-toggle-form", primary: true }),
              body: filtered.length
                ? M.table({
                    cols: [
                      { h: "Mã YC", r: (r) => `<span class="mono small">${M.esc(r.code)}</span>` },
                      { h: "Thời gian", r: (r) => `<span class="small">${M.esc(fmtCrTime(r.created_at || r.requested_at))}</span>` },
                      { h: "Tài sản", r: (r) => `${M.esc(r.asset_tag)} · ${M.esc(r.asset_name)}` },
                      { h: "Nhân viên", r: (r) => M.esc(r.employee_name) },
                      { h: "Trạng thái", r: (r) => `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;${ST_BADGE[r.status] || "background:#f3f4f6;color:#374151"};white-space:nowrap">${M.esc(DISP_STATE[r.status] || r.status)}</span>` },
                      {
                        h: "",
                        r: (r) =>
                          `<div class="row" style="gap:4px;flex-wrap:nowrap;white-space:nowrap">` +
                          (r.status === "pending"
                            ? M.btn("Duyệt & Cấp phát", { act: "cr-approve-real", arg: r.id, primary: true }) +
                              M.btn("Từ chối", { act: "cr-reject-real", arg: r.id })
                            : "") +
                          `<button type="button" class="btn" onclick="window.__printCrVoucher && window.__printCrVoucher(${JSON.stringify(r).replace(/"/g, '&quot;')})">In phiếu</button>` +
                          `</div>`,
                      },
                    ],
                    rows: filtered,
                  })
                : `<div class="empty">Chưa có yêu cầu cấp phát nào.</div>`,
            });
          };
          renderCr();
          document.getElementById("cr-q").oninput = renderCr;
          document.getElementById("cr-st").onchange = renderCr;
          document.getElementById("cr-csv").onclick = () => {
            const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
            const hdr = ["Mã YC", "Thời gian", "Mã TS", "Tên tài sản", "Nhân viên", "Trạng thái"].map(escCsv).join(",");
            const body = rows.map((r) => [r.code, fmtCrTime(r.created_at || r.requested_at), r.asset_tag, r.asset_name, r.employee_name, DISP_STATE[r.status] || r.status].map(escCsv).join(",")).join("\r\n");
            const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "yeu-cau-cap-phat.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
          };
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Yêu cầu cấp phát", codes: ["NV-2.2.1"], real: true, body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("cr-toggle-form", async () => {
    const box = document.getElementById("cr-form-box");
    if (!box) return;
    if (box.style.display !== "none") {
      box.style.display = "none";
      return;
    }
    box.style.display = "block";
    box.innerHTML = `<div class="panel"><div class="panel-body">Đang tải danh sách tài sản & nhân viên...</div></div>`;
    try {
      const [assetsRes, emps] = await Promise.all([api("/api/assets?status=ready&limit=200"), api("/api/checkout-requests/recipients")]);
      const assets = Array.isArray(assetsRes) ? assetsRes : assetsRes.items || [];
      const readyAssets = assets.filter((a) => a.status === "ready");
      if (!readyAssets.length) {
        box.innerHTML = M.panel({ title: "Tạo yêu cầu cấp phát", body: `<div class="empty">Không có tài sản nào ở trạng thái Sẵn sàng cấp phát.</div>` });
        return;
        }
      box.innerHTML = M.panel({
        title: "Tạo yêu cầu cấp phát mới",
        body: `
          <div class="form-grid" style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
            <div>
              <label class="small muted">Tài sản (Sẵn sàng cấp phát)</label>
              <select id="cr-asset-id" class="input" style="width:100%">
                ${readyAssets.map((a) => `<option value="${a.id}">${M.esc(a.asset_tag)} · ${M.esc(a.name)}</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="small muted">Nhân viên nhận</label>
              <select id="cr-emp-id" class="input" style="width:100%">
                ${emps.map((e) => `<option value="${e.id}">${M.esc(e.label || e.full_name)}</option>`).join("")}
              </select>
            </div>
          </div>
          <div style="margin-top:10px">
            <label class="small muted">Lý do / Ghi chú</label>
            <input id="cr-reason" class="input" style="width:100%" placeholder="Nhập lý do cấp phát...">
          </div>
          <div class="row" style="margin-top:12px">
            ${M.btn("Gửi yêu cầu & Giữ chỗ", { act: "cr-submit-real", primary: true })}
            ${M.btn("Hủy", { act: "cr-toggle-form" })}
          </div>
        `,
        });
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      box.innerHTML = M.panel({ title: "Lỗi", body: `<div class="empty">${M.esc(e.message)}</div>` });
    }
  });

  M.action("cr-submit-real", () => {
    const asset_id = Number(document.getElementById("cr-asset-id")?.value);
    const employee_id = Number(document.getElementById("cr-emp-id")?.value);
    const reason = document.getElementById("cr-reason")?.value || "";
    if (!asset_id || !employee_id) return M.toast("Vui lòng chọn tài sản và nhân viên.");
    api("/api/checkout-requests", {
      method: "POST",
      body: JSON.stringify({ asset_id, employee_id, reason }),
    })
      .then(() => {
        M.toast("Đã tạo yêu cầu cấp phát và giữ chỗ tài sản.");
        M.refresh();
        })
      .catch((e) => M.toast(e.message));
  });

  M.action("cr-approve-real", (el, id) => {
    api(`/api/checkout-requests/${id}/approve`, { method: "POST" })
      .then(() => { M.toast("Đã duyệt cấp phát và sinh biên bản bàn giao."); M.refresh(); })
      .catch((e) => {
        console.error("Approve error:", e);
        M.toast(e.message);
        const root = document.getElementById("cr-real-root");
        if (root) {
          let err = document.getElementById("cr-error-box");
          if (!err) {
            err = document.createElement("div");
            err.id = "cr-error-box";
            err.style.cssText = "padding:10px 14px;margin-bottom:12px;border:1px solid #d93025;background:#fce8e6;color:#a50e0e;border-radius:6px;font-size:13px";
            root.prepend(err);
            }
          err.textContent = "Lỗi duyệt cấp phát: " + e.message;
          }
        });
  });

  M.action("cr-reject-real", (el, id) => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:400px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Từ chối yêu cầu cấp phát</h3>
      <div><label class="small muted">Lý do từ chối *</label><input id="cr-rej-reason" class="input" style="width:100%" placeholder="Nhập lý do từ chối..."></div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="cr-rej-cancel" class="btn">Hủy</button>
        <button id="cr-rej-submit" class="btn primary">Xác nhận từ chối</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("cr-rej-cancel").onclick = () => wrap.remove();
    document.getElementById("cr-rej-submit").onclick = () => {
      const reason = (document.getElementById("cr-rej-reason")?.value || "").trim();
      if (!reason) return M.toast("Vui lòng nhập lý do từ chối.");
      api(`/api/checkout-requests/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }) })
        .then(() => { wrap.remove(); M.toast("Đã từ chối yêu cầu và nhả giữ chỗ."); M.refresh(); })
        .catch((e) => M.toast(e.message));
    };
  });

  M.action("ho-detail-real", (el, id) => {
    const r = (window.__hoCache || []).find((x) => String(x.id) === String(id));
    if (!r) return M.toast("Không tìm thấy biên bản.");
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    const assetsHtml = (r.assets || []).map((a) => `<li><span class="mono small">${M.esc(a.asset_tag)}</span> · ${M.esc(a.name)} ${a.serial_number ? `(SN: ${M.esc(a.serial_number)})` : ""}</li>`).join("");
    wrap.innerHTML = `<div class="modal-card panel" style="width:560px;max-width:94vw;padding:18px;max-height:88vh;overflow:auto">
      <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:10px">
        <h3 style="margin:0">Biên bản ${M.esc(r.code)}</h3>
        <span class="pill">${M.esc(HO_STATUS[r.status] || r.status)}</span>
      </div>
      <div class="small muted" style="margin-bottom:10px">Loại: <b>${M.esc(HO_KIND[r.kind] || r.kind)}</b> · Nhân viên: <b>${M.esc(r.employee_name)}</b> · Ngày lập: ${M.esc(fmtVN(r.created_at))}</div>
      <div style="margin-bottom:10px"><b>Tài sản bàn giao:</b><ul style="margin:6px 0 0 18px">${assetsHtml}</ul></div>
      <div class="panel" style="padding:10px;background:#fafafa;margin-bottom:12px">
        <div class="small"><b>${M.esc(r.terms_title)} (v${r.terms_version})</b></div>
        <div class="small" style="white-space:pre-wrap;margin-top:4px">${M.esc(r.terms_content)}</div>
      </div>
      <div class="row" style="gap:8px;justify-content:flex-end">
        <button id="hd-close" class="btn">Đóng</button>
        ${M.btn("In / PDF", { act: "ho-print-real", arg: r.id })}
        ${r.status === "pending" ? M.btn("Ký xác nhận", { act: "ho-sign-real", arg: r.id, primary: true }) + M.btn("Từ chối", { act: "ho-reject-real", arg: r.id }) : ""}
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("hd-close").onclick = () => wrap.remove();
    wrap.addEventListener("click", (ev) => { if (ev.target.closest("[data-act='ho-sign-real'], [data-act='ho-reject-real']")) wrap.remove(); });
  });

  M.action("ho-sign-real", (el, id) => {
    api(`/api/handovers/${id}/sign`, { method: "POST" })
      .then(() => {
        M.toast("Đã ký xác nhận biên bản.");
        const root = document.getElementById("ho-real-root");
        if (root) root.remove();
        forceRealHandovers();
        })
      .catch((e) => M.toast(e.message));
  });

  M.action("ho-reject-real", (el, id) => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:400px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Từ chối biên bản bàn giao</h3>
      <div><label class="small muted">Lý do từ chối *</label><input id="ho-rej-reason" class="input" style="width:100%" placeholder="Nhập lý do từ chối..."></div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ho-rej-cancel" class="btn">Hủy</button>
        <button id="ho-rej-submit" class="btn primary">Xác nhận từ chối</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("ho-rej-cancel").onclick = () => wrap.remove();
    document.getElementById("ho-rej-submit").onclick = () => {
      const reason = (document.getElementById("ho-rej-reason")?.value || "").trim();
      if (!reason) return M.toast("Vui lòng nhập lý do từ chối.");
      api(`/api/handovers/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã từ chối biên bản.");
          const root = document.getElementById("ho-real-root");
          if (root) root.remove();
          forceRealHandovers();
          })
        .catch((e) => M.toast(e.message));
    };
  });
  // 5. Phụ kiện (#/accessories)
  M.screen("accessories", {
    nav: "accessories",
    title: "Phụ kiện",
    codes: ["NV-2.1.3"],
    render: () => {
      const id = "acc-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/accessories");
          el.innerHTML = M.panel({
            title: `Phụ kiện (${rows.length})`,
            flush: true,
            actions: M.btn("Thêm phụ kiện", { act: "acc-new-real", primary: true }),
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Tên phụ kiện", r: (r) => M.esc(r.name) },
                    { h: "Danh mục", r: (r) => M.esc(r.category_name) },
                    { h: "Tổng SL", r: (r) => r.total_qty },
                    { h: "Còn sẵn", r: (r) => r.available_qty },
                  ],
                  rows,
                  })
              : `<div class="empty">Chưa có phụ kiện nào.</div>`,
            });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Phụ kiện", codes: ["NV-2.1.3"], real: true, body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("acc-new-real", () => {
    const name = prompt("Tên phụ kiện:");
    if (!name) return;
    const quantity = Number(prompt("Số lượng:", "1") || "1");
    api("/api/accessories", { method: "POST", body: JSON.stringify({ name, quantity }) })
      .then(() => { M.toast("Đã thêm phụ kiện."); M.refresh(); })
      .catch((e) => M.toast(e.message));
  });

  // 6. Linh kiện (#/components)
  M.screen("components", {
    nav: "components",
    title: "Linh kiện",
    codes: ["NV-2.1.4"],
    render: () => {
      const id = "comp-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const rows = await api("/api/components");
          el.innerHTML = M.panel({
            title: `Linh kiện (${rows.length})`,
            flush: true,
            actions: M.btn("Thêm linh kiện", { act: "comp-new-real", primary: true }),
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Tên linh kiện", r: (r) => M.esc(r.name) },
                    { h: "Serial", r: (r) => M.esc(r.serial_number || "—") },
                    { h: "Tổng SL", r: (r) => r.total_qty },
                    { h: "Còn sẵn", r: (r) => r.available_qty },
                  ],
                  rows,
                  })
              : `<div class="empty">Chưa có linh kiện nào.</div>`,
            });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Linh kiện", codes: ["NV-2.1.4"], real: true, body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("comp-new-real", () => {
    const name = prompt("Tên linh kiện:");
    if (!name) return;
    const serial_number = prompt("Serial (nếu có):", "") || "";
    const quantity = Number(prompt("Số lượng:", "1") || "1");
    api("/api/components", { method: "POST", body: JSON.stringify({ name, serial_number, quantity }) })
      .then(() => { M.toast("Đã thêm linh kiện."); M.refresh(); })
      .catch((e) => M.toast(e.message));
  });

  // 7. Vật tư tiêu hao (#/consumables)
  M.screen("consumables", {
    nav: "consumables",
    title: "Vật tư tiêu hao",
    codes: ["NV-2.1.5"],
    render: () => {
      const id = "cons-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const [rows, logs] = await Promise.all([api("/api/consumables"), api("/api/consumables/logs")]);
          el.innerHTML =
            M.panel({
              title: `Vật tư tiêu hao (${rows.length})`,
              flush: true,
              actions: M.btn("Thêm vật tư", { act: "cons-new-real", primary: true }),
              body: rows.length
                ? M.table({
                    cols: [
                      { h: "Tên vật tư", r: (r) => M.esc(r.name) },
                      { h: "Đơn vị", r: (r) => M.esc(r.unit) },
                      { h: "Tồn kho", r: (r) => r.quantity },
                      { h: "Ngưỡng tối thiểu", r: (r) => r.min_threshold },
                      {
                        h: "",
                        r: (r) =>
                          `<div class="row" style="gap:6px">` +
                          M.btn("Nhập thêm", { act: "cons-in-real", arg: r.id }) +
                          M.btn("Xuất", { act: "cons-out-real", arg: r.id }) +
                          `</div>`,
                        },
                    ],
                    rows,
                    })
                : `<div class="empty">Chưa có vật tư tiêu hao nào.</div>`,
              }) +
            `<div style="margin-top:16px">` +
            M.panel({
              title: `Lịch sử xuất nhập (${logs.length})`,
              flush: true,
              body: logs.length
                ? M.table({
                    cols: [
                      { h: "Loại", r: (l) => (l.action === "in" ? "Nhập" : "Xuất") },
                      { h: "Vật tư", r: (l) => M.esc(l.consumable_name) },
                      { h: "Số lượng", r: (l) => l.quantity },
                      { h: "Tồn sau GD", r: (l) => l.balance_after },
                      { h: "Người nhận", r: (l) => M.esc(l.recipient || "—") },
                      { h: "Trạng thái nhận", r: (l) => (l.receipt_status === "pending" ? "Chờ xác nhận nhận" : "Đã nhận") },
                      { h: "Ghi chú", r: (l) => M.esc(l.note || "—") },
                      { h: "Người thực hiện", r: (l) => M.esc(l.actor) },
                      { h: "Thời gian", r: (l) => M.esc((l.created_at || "").slice(0, 19).replace("T", " ")) },
                      {
                        h: "",
                        r: (l) =>
                          l.receipt_status === "pending"
                            ? M.btn("Xác nhận đã nhận", { act: "cons-confirm-real", arg: l.id, primary: true })
                            : "",
                        },
                    ],
                    rows: logs,
                    })
                : `<div class="empty">Chưa có lịch sử xuất nhập nào.</div>`,
              }) +
            `</div>`;
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Vật tư tiêu hao", codes: ["NV-2.1.5"], real: true, body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("cons-new-real", () => {
    const name = prompt("Tên vật tư tiêu hao:");
    if (!name) return;
    const unit = prompt("Đơn vị tính:", "Cái") || "Cái";
    const quantity = Number(prompt("Số lượng tồn:", "10") || "10");
    api("/api/consumables", { method: "POST", body: JSON.stringify({ name, unit, quantity }) })
      .then(() => { M.toast("Đã thêm vật tư tiêu hao."); M.refresh(); })
      .catch((e) => M.toast(e.message));
  });

  M.action("cons-in-real", (el, id) => {
    const wrap = document.createElement("div");
    wrap.id = "cons-in-modal";
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Nhập thêm vật tư tiêu hao</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Số lượng nhập *</label><input id="ci-qty" type="number" min="1" value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Nguồn nhập / Ghi chú</label><input id="ci-note" class="input" style="width:100%" placeholder="VD: Nhập kho - PO-2026-042" value="Nhập bổ sung"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ci-cancel" class="btn">Hủy</button>
        <button id="ci-submit" class="btn primary">Xác nhận nhập</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("ci-cancel").onclick = () => wrap.remove();
    document.getElementById("ci-submit").onclick = () => {
      const qty = Number(document.getElementById("ci-qty")?.value);
      const note = (document.getElementById("ci-note")?.value || "").trim();
      if (!qty || qty <= 0) return M.toast("Số lượng nhập phải lớn hơn 0.");
      api(`/api/consumables/${id}/adjust`, { method: "POST", body: JSON.stringify({ action: "in", quantity: qty, recipient: note, note }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã nhập thêm vật tư.");
          document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real);
          forceRealConsumables();
          })
        .catch((e) => M.toast(e.message));
    };
  });

  M.action("cons-out-real", async (el, id) => {
    let emps = [];
    try { emps = await api("/api/employees"); } catch (_) {}
    const wrap = document.createElement("div");
    wrap.id = "cons-out-modal";
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Xuất vật tư tiêu hao</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Số lượng xuất *</label><input id="co-qty" type="number" min="1" value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Cấp cho ai / Người nhận *</label><input id="co-rec" list="co-emp-list" class="input" style="width:100%" placeholder="Chọn nhân viên hoặc nhập phòng ban"><datalist id="co-emp-list">${(emps || []).map((e) => `<option value="${M.esc(e.full_name)}">`).join("")}</datalist></div>
        <div><label class="small muted">Ghi chú</label><input id="co-note" class="input" style="width:100%" value="Xuất sử dụng"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="co-cancel" class="btn">Hủy</button>
        <button id="co-submit" class="btn primary">Xác nhận xuất</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("co-cancel").onclick = () => wrap.remove();
    document.getElementById("co-submit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const qty = Number(document.getElementById("co-qty")?.value);
      const recipient = (document.getElementById("co-rec")?.value || "").trim();
      const note = (document.getElementById("co-note")?.value || "").trim();
      if (!qty || qty <= 0) return M.toast("Số lượng xuất phải lớn hơn 0.");
      if (!recipient) return M.toast("Vui lòng nhập người nhận hoặc phòng ban.");
      b.disabled = true;
      api(`/api/consumables/${id}/adjust`, { method: "POST", body: JSON.stringify({ action: "out", quantity: qty, recipient, note }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã xuất vật tư.");
          document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real);
          forceRealConsumables();
          })
        .catch((e) => { b.disabled = false; M.toast(e.message); });
    };
  });

  M.action("cons-confirm-real", (el, id) => {
    api(`/api/consumables/logs/${id}/confirm`, { method: "POST" })
      .then(() => {
        M.toast("Đã xác nhận người nhận đã nhận vật tư.");
        document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real);
        forceRealConsumables();
        })
      .catch((e) => M.toast(e.message));
  });

  // 8. Nhập từ tệp (#/import)
  M.screen("import", {
    nav: "import",
    title: "Nhập từ tệp",
    codes: ["NV-2.1.6"],
    render: () => {
      setTimeout(() => {
        const csvBtn = document.getElementById("imp-dl-csv");
        const clrBtn = document.getElementById("imp-clear-file");
        const fileIn = document.getElementById("imp-file-in");
        if (csvBtn) {
          csvBtn.onclick = () => {
            const hdr = "\uFEFFTên tài sản,Serial,Hãng sản xuất,Model,Ghi chú\r\nLaptop Dell Latitude 5440,SN-DEMO-001,Dell,Latitude 5440,Nhập kho\r\n";
            const blob = new Blob([hdr], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "mau-nhap-tai-san.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
          };
        }
        if (fileIn) {
          fileIn.addEventListener("change", () => {
            const lbl = document.getElementById("imp-file-lbl");
            const f = fileIn.files && fileIn.files[0];
            if (lbl) lbl.textContent = f ? `${f.name} (${Math.max(1, Math.round(f.size / 1024))} KB)` : "Chưa chọn tệp nào.";
            const box = document.getElementById("imp-preview-box");
            if (box && !box.dataset.impOwned) {
              box.innerHTML = f ? "Đang chuẩn bị xem trước..." : "Chưa có dữ liệu. Hãy chọn tệp .xlsx hoặc .csv ở bước 2.";
            }
          });
        }
        if (clrBtn && fileIn) {
          clrBtn.onclick = () => {
            fileIn.value = "";
            const lbl = document.getElementById("imp-file-lbl");
            if (lbl) lbl.textContent = "Chưa chọn tệp nào.";
          };
        }
      }, 0);
      return M.page({
        title: "Nhập tài sản từ tệp",
        codes: ["NV-2.1.6"],
        real: true,
        body: `
          <div id="imp-stepper" style="display:flex;gap:16px;flex-wrap:wrap;margin-bottom:14px;font-size:13px">
            <span class="pill">1. Tệp mẫu</span>
            <span class="pill">2. Tải tệp lên</span>
            <span class="pill">3. Xem trước &amp; kiểm tra</span>
            <span class="pill">4. Xác nhận nhập</span>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px">
            <div class="panel" style="padding:16px">
              <div class="small muted" style="margin-bottom:10px"><b>1. TỆP MẪU</b></div>
              <div class="row" style="gap:8px;flex-wrap:wrap">
                <a class="btn" href="/api/assets/import/template" download>Tải tệp mẫu .xlsx</a>
                <button type="button" id="imp-dl-csv" class="btn">Tải mẫu CSV (UTF-8 BOM)</button>
              </div>
            </div>
            <div class="panel" style="padding:16px">
              <div class="small muted" style="margin-bottom:10px"><b>2. TẢI TỆP LÊN</b></div>
              <div style="display:grid;gap:8px">
                <div style="display:flex;gap:8px;align-items:center">
                  <input id="imp-file-in" type="file" accept=".csv,.xlsx,.xls" class="input" style="flex:1">
                  <button type="button" id="imp-clear-file" class="btn">Xóa</button>
                </div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
                  <select id="imp-dup-mode" class="input"><option value="skip">Xử lý trùng: Bỏ qua</option><option value="update">Xử lý trùng: Cập nhật</option><option value="error">Xử lý trùng: Báo lỗi</option></select>
                  <input id="imp-batch-code" class="input" placeholder="Mã đợt nhập (tùy chọn)">
                </div>
                <div id="imp-file-lbl" class="small muted">Chưa chọn tệp nào.</div>
              </div>
            </div>
          </div>
          <div class="panel" style="padding:16px">
            <div class="small muted" style="margin-bottom:8px"><b>XEM TRƯỚC</b></div>
            <div id="imp-preview-box" class="empty">Chưa có dữ liệu. Hãy chọn tệp .xlsx hoặc .csv ở bước 2.</div>
          </div>`,
      });
    },
  });

  M.action("imp-submit-real", () => {
    const raw = (document.getElementById("imp-csv-text")?.value || "").trim();
    if (!raw) return M.toast("Vui lòng nhập ít nhất 1 dòng dữ liệu.");
    const rows = raw.split(/\r?\n/).filter(Boolean).map((line) => {
      const [name = "", serial_number = "", notes = ""] = line.split(",").map((s) => s.trim());
      return { name, serial_number, notes };
    }).filter((r) => r.name);
    if (!rows.length) return M.toast("Không có dòng hợp lệ.");
    api("/api/assets/import", { method: "POST", body: JSON.stringify({ rows }) })
      .then((res) => { M.toast(`Đã nhập ${res.created_count} tài sản mới.`); M.go("assets"); })
      .catch((e) => M.toast(e.message));
  });

  // 9. In tem hàng loạt (#/labels) - giữ nguyên URL QR #/assets/{id}
  M.screen("labels", {
    nav: "labels",
    title: "In tem hàng loạt",
    codes: ["NV-2.4.1"],
    render: () => {
      const id = "lbl-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const res = await api("/api/assets?limit=100");
          const rows = Array.isArray(res) ? res : res.items || [];
          el.innerHTML = M.panel({
            title: `Chọn tem tài sản để in (${rows.length})`,
            actions: M.btn("In tất cả tem", { act: "lbl-print-all", primary: true }),
            body: rows.length
              ? `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px">
                  ${rows.map((a) => `
                    <div class="panel" style="padding:10px;border:1px solid #ddd">
                      <div class="mono small"><b>${M.esc(a.asset_tag)}</b></div>
                      <div class="small">${M.esc(a.name)}</div>
                      <div class="muted small">QR: #/assets/${a.id}</div>
                    </div>
                  `).join("")}
                </div>`
              : `<div class="empty">Chưa có tài sản nào.</div>`,
            });
          const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "In tem hàng loạt", codes: ["NV-2.4.1"], real: true, body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("lbl-print-all", () => window.print());

  // Đảm bảo #/handovers luôn render dữ liệu thật từ /api/handovers kể cả khi core.js giữ route mẫu
  function forceRealHandovers() {
    if ((!location.hash.startsWith("#/handovers") && !location.hash.startsWith("#/portal/handovers")) || /^#\/portal\/handovers\/\d+/.test(location.hash)) return;
    setTimeout(async () => {
      const container = document.querySelector(".page-body, main, #root");
      if (!container || document.getElementById("ho-real-root")) return;
      try {
        const isPortal = location.hash.startsWith("#/portal/handovers");
        const rows = await api(isPortal ? "/api/handovers?mine=1" : "/api/handovers");
        window.__hoCache = rows;
        const pBadge = document.querySelector('a[href="#/portal/handovers"] .badge');
        if (pBadge) pBadge.textContent = String(rows.filter((r) => r.status === "pending").length);
        if (isPortal) {
          const tb = container.querySelector("table tbody");
          if (tb) {
            tb.innerHTML = rows.length
              ? rows.map((r) => `
                  <tr onclick="location.hash='#/portal/handovers/${r.id}'" style="cursor:pointer">
                    <td><span class="mono small">${M.esc(r.code)}</span></td>
                    <td>${M.esc(HO_KIND[r.kind] || r.kind)}</td>
                    <td>${(r.assets || []).map((a) => `<span class="mono small">${M.esc(a.asset_tag)}</span>`).join(", ") || "—"}</td>
                    <td>${M.esc(fmtVN(r.created_at))}</td>
                    <td><span class="pill">${M.esc(HO_STATUS[r.status] || r.status)}</span></td>
                  </tr>`).join("")
              : `<tr><td colspan="5" class="empty">Bạn chưa có biên bản bàn giao nào.</td></tr>`;
            }
          return;
          }
        const counts = {
          "CHỜ KÝ": rows.filter((r) => r.status === "pending").length,
          "QUÁ HẠN KÝ": 0,
          "BỊ TỪ CHỐI": rows.filter((r) => r.status === "rejected").length,
          "ĐÃ KÝ": rows.filter((r) => r.status === "signed").length,
          };
        container.querySelectorAll(".stat, .kpi, .card").forEach((card) => {
          if (card.parentElement) {
            card.parentElement.style.gridTemplateColumns = "repeat(4, minmax(0, 1fr))";
            }
          const txt = (card.textContent || "").toUpperCase();
          for (const [label, val] of Object.entries(counts)) {
            if (txt.includes(label)) {
              const numEl = card.querySelector(".stat-val, .kpi-val, .val, .num, strong, b") || card.lastElementChild;
              if (numEl && /^\d+$/.test((numEl.textContent || "").trim())) numEl.textContent = String(val);
              card.style.cursor = "pointer";
              card.onclick = () => {
                const stMap = { "CHỜ KÝ": "pending", "BỊ TỪ CHỐI": "rejected", "ĐÃ KÝ": "signed" };
                const sel = document.getElementById("ho-st");
                if (sel && stMap[label]) {
                  sel.value = sel.value === stMap[label] ? "" : stMap[label];
                  sel.dispatchEvent(new Event("change"));
                }
              };
            }
          }
          });
        const fmtHoTime = (iso) => {
          if (!iso) return "—";
          const sIso = /[zZ]|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
          const d = new Date(sIso);
          return isNaN(d.getTime()) ? String(iso).slice(0, 16).replace("T", " ") : d.toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false });
        };
        const panelHtml = `<div id="ho-real-root">
          <div style="display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap;align-items:center;justify-content:space-between">
            <div style="display:flex;gap:8px;flex:1;flex-wrap:wrap">
              <input id="ho-q" class="input" style="min-width:200px;max-width:280px" placeholder="Tìm số BB, mã TS, nhân viên...">
              <select id="ho-st" class="input" style="width:auto"><option value="">Tất cả trạng thái</option><option value="pending">Chờ ký</option><option value="signed">Đã ký</option><option value="rejected">Từ chối</option></select>
              <select id="ho-kind" class="input" style="width:auto"><option value="">Tất cả loại</option><option value="issue">Cấp phát</option><option value="return">Thu hồi</option><option value="transfer">Điều chuyển</option></select>
            </div>
            <button type="button" id="ho-csv" class="btn">Xuất CSV</button>
          </div>
          ${M.panel({
          title: `Biên bản bàn giao (${rows.length})`,
          flush: true,
          actions: M.btn("Yêu cầu cấp phát →", { href: "#/checkout-requests" }),
          body: rows.length
            ? M.table({
                cols: [
                  { h: "Số biên bản", r: (r) => `<span class="mono small" style="white-space:nowrap">${M.esc(r.code)}</span>` },
                  { h: "Thời gian", r: (r) => `<span class="small">${M.esc(fmtHoTime(r.created_at))}</span>` },
                  { h: "Loại", r: (r) => `<span style="white-space:nowrap">${M.esc(HO_KIND[r.kind] || r.kind)}</span>` },
                  { h: "Tài sản", r: (r) => `<span style="white-space:nowrap">${(r.assets || []).map((a) => `<span class="mono small">${M.esc(a.asset_tag)}</span>`).join(", ") || "—"}</span>` },
                  { h: "Nhân viên", r: (r) => `<span style="white-space:nowrap">${M.esc(r.employee_name)}</span>` },
                  { h: "Trạng thái", r: (r) => `<span class="pill" style="white-space:nowrap">${M.esc(HO_STATUS[r.status] || r.status)}</span>` },
                  {
                    h: "",
                    r: (r) =>
                      `<div class="row" style="gap:4px;flex-wrap:wrap">` +
                      M.btn("In / PDF", { act: "ho-print-real", arg: r.id }) +
                      (r.status === "pending"
                        ? M.btn("Ký xác nhận", { act: "ho-sign-real", arg: r.id, primary: true }) +
                          M.btn("Từ chối", { act: "ho-reject-real", arg: r.id })
                        : "") +
                      `</div>`,
                    },
                ],
                rows,
                })
            : `<div class="empty">Chưa có biên bản nào.</div>`,
          })}</div>`;
        const tablePanel = container.querySelector("table")?.closest(".panel");
        if (tablePanel) {
          tablePanel.outerHTML = panelHtml;
          }
        const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
        console.error("Handovers load error:", e);
        }
    }, 60);
  }
  window.addEventListener("hashchange", forceRealHandovers);
  window.addEventListener("load", forceRealHandovers);

  function injectCheckoutNav() {
    setTimeout(() => {
      const hoLink = document.querySelector('a[href="#/handovers"]');
      if (!hoLink) return;
      let crLink = document.querySelector('a[href="#/checkout-requests"]');
      if (!crLink) {
        crLink = hoLink.cloneNode(true);
        crLink.setAttribute("href", "#/checkout-requests");
        const label = crLink.querySelector("span:not(.badge), .nav-label") || crLink;
        if (label === crLink) crLink.textContent = "Yêu cầu cấp phát";
        else label.textContent = "Yêu cầu cấp phát";
        const badge = crLink.querySelector(".badge");
        if (badge) badge.remove();
        hoLink.parentElement.insertBefore(crLink, hoLink);
        }
      crLink.classList.toggle("active", location.hash.startsWith("#/checkout-requests"));
    }, 50);
  }
  window.addEventListener("hashchange", injectCheckoutNav);
  window.addEventListener("load", injectCheckoutNav);

  // Đồng bộ #/portal (Trang của tôi) theo đúng tài khoản đăng nhập và dữ liệu thật
  let __portalLoading = false;
  async function forceRealPortalHome() {
    if (location.hash !== "#/portal" && location.hash !== "#/portal/") return;
    const greeting = document.querySelector("#root h1, #root h2, #root .page-title");
    if (!greeting || !greeting.textContent.includes("Đỗ Mai Linh") || __portalLoading) return;
    __portalLoading = true;
    try {
      const [me, handovers, assetsRes, holds] = await Promise.all([
        api("/api/auth/me"),
        api("/api/handovers?mine=1"),
        api("/api/assets?limit=200"),
        api("/api/accessories/holdings").catch(() => []),
      ]);
      const curRoot = document.querySelector(".page-body, main, #root");
      if (!curRoot) return;
      curRoot.dataset.realPortal = "1";
      const myName = me.full_name || me.username || "bạn";
      document.querySelectorAll("#root h1, #root h2, #root .page-title").forEach((h) => {
        if ((h.textContent || "").includes("Xin chào")) h.textContent = `Xin chào, ${myName}`;
        });
      const pendingHos = handovers.filter((h) => h.status === "pending");
      window.__myPendingHandovers = pendingHos.length;
      console.log("[module2-real] portal pending handovers:", pendingHos.map((h) => h.code));
      const pBadge = document.querySelector('a[href="#/portal/handovers"] .badge, a[href="#/portal/handovers"] .pill, a[href="#/portal/handovers"] .count');
      console.log("[module2-real] portal badge:", pBadge ? pBadge.className : null, "pending:", pendingHos.length);
      if (pBadge) {
        pBadge.textContent = String(pendingHos.length);
        pBadge.style.display = pendingHos.length ? "" : "none";
        }
      document.querySelectorAll("#root div, #root p, #root section").forEach((b) => {
        if (!b.querySelector("aside, main, .sidebar, .page-body, table") && b.children.length <= 3 && (b.textContent || "").includes("BB-2026-0118")) {
          if (pendingHos.length) {
            b.innerHTML = `Bạn có <b>${pendingHos.length}</b> biên bản bàn giao đang chờ ký (${pendingHos.map((h) => M.esc(h.code)).join(", ")}). <a href="#/portal/handovers" style="text-decoration:underline;margin-left:6px">Xem & Ký ngay →</a>`;
            } else {
            b.style.display = "none";
            }
          }
        });
      const allAssets = Array.isArray(assetsRes) ? assetsRes : assetsRes.items || [];
      const assets = me.employee_id
        ? allAssets.filter((a) => a.assigned_employee_id === me.employee_id || a.employee_id === me.employee_id || a.employee?.id === me.employee_id || !("assigned_employee_id" in a))
        : allAssets;
      const myHolds = (holds || []).filter((h) => !me.employee_id || h.employee_id === me.employee_id);
      const tables = curRoot.querySelectorAll("table");
      if (tables[0]) {
        const tb = tables[0].querySelector("tbody");
        if (tb) {
          tb.innerHTML = assets.length
            ? assets.map((a) => `<tr onclick="location.hash='#/assets/${a.id}'" style="cursor:pointer"><td><span class="mono small">${M.esc(a.asset_tag)}</span></td><td>${M.esc(a.name)}</td><td>${M.esc(a.serial_number || "—")}</td></tr>`).join("")
            : `<tr><td colspan="3" class="empty">Chưa có thiết bị nào được cấp phát.</td></tr>`;
          }
        requestAnimationFrame(() => {
          document.querySelectorAll("#root h1, #root h2, #root h3, #root h4, #root .panel-head, #root .title, #root span, #root div").forEach((el) => {
            if (!el.querySelector("table") && /THIẾT BỊ ĐANG GIỮ\s*\(\d+\)/i.test(el.textContent || "")) {
              el.childNodes.forEach((n) => {
                if (n.nodeType === 3 && /THIẾT BỊ ĐANG GIỮ\s*\(\d+\)/i.test(n.textContent || "")) {
                  n.textContent = n.textContent.replace(/THIẾT BỊ ĐANG GIỮ\s*\(\d+\)/i, `THIẾT BỊ ĐANG GIỮ (${assets.length})`);
                  }
                });
              }
            });
          });
        }
      if (tables[1]) {
        const tb = tables[1].querySelector("tbody");
        if (tb) {
          tb.innerHTML = myHolds.length
            ? myHolds.map((h) => `<tr><td>${M.esc(h.accessory_name)}</td><td>${h.quantity}</td></tr>`).join("")
            : `<tr><td colspan="2" class="empty">Chưa có phụ kiện nào đang giữ.</td></tr>`;
          }
        requestAnimationFrame(() => {
          document.querySelectorAll("#root h1, #root h2, #root h3, #root h4, #root .panel-head, #root .title, #root span, #root div").forEach((el) => {
            if (!el.querySelector("table") && /PHỤ KIỆN ĐANG GIỮ\s*\(\d+\)/i.test(el.textContent || "")) {
              el.childNodes.forEach((n) => {
                if (n.nodeType === 3 && /PHỤ KIỆN ĐANG GIỮ\s*\(\d+\)/i.test(n.textContent || "")) {
                  n.textContent = n.textContent.replace(/PHỤ KIỆN ĐANG GIỮ\s*\(\d+\)/i, `PHỤ KIỆN ĐANG GIỮ (${myHolds.length})`);
                  }
                });
              }
            });
          document.querySelectorAll("#root .panel").forEach((p) => {
            if ((p.textContent || "").includes("YÊU CẦU ĐANG MỞ") && (p.textContent || "").includes("T-1049")) {
              p.style.display = "none";
              }
            });
          });
        }
    } catch (e) {
      console.error("Portal home load error:", e);
    } finally {
      __portalLoading = false;
    }
  }
  new MutationObserver(() => forceRealPortalHome()).observe(document.body, { childList: true, subtree: true });

  // Đồng bộ #/portal/handovers/:id (Chi tiết biên bản 2 cột)
  let __phdLoading = false;
  async function forceRealPortalHandoverDetail() {
    const m = location.hash.match(/^#\/portal\/handovers\/(\d+)/);
    if (!m) return;
    const hid = m[1];
    const pageBody = document.querySelector(".page-body") || document.querySelector("main");
    if (!pageBody || pageBody.dataset.realPhd === hid || __phdLoading) return;
    __phdLoading = true;
    try {
      const [rows, holds] = await Promise.all([
        api("/api/handovers?mine=1"),
        api("/api/accessories/holdings").catch(() => []),
      ]);
      window.__hoCache = rows;
      const r = rows.find((x) => String(x.id) === String(hid));
      const curBody = document.querySelector(".page-body") || document.querySelector("main");
      if (!curBody) return;
      curBody.dataset.realPhd = hid;
      if (!r) {
        curBody.innerHTML = M.panel({ title: "Không tìm thấy biên bản", body: `<div class="empty">Biên bản không tồn tại hoặc không thuộc về bạn.</div>` });
        return;
        }
      const defaultTerms = "1. Thiết bị được mang ra ngoài văn phòng khi đi công tác hoặc làm việc từ xa; người giữ chịu trách nhiệm bảo quản.\n2. Luôn bật mã hóa ổ đĩa (BitLocker/FileVault) và khóa màn hình khi rời máy.\n3. Không cho người ngoài công ty sử dụng.\n4. Mất máy phải báo trong 24 giờ; trường hợp do lỗi cá nhân có thể phải bồi thường theo giá trị còn lại.\n5. Hoàn trả đầy đủ máy, sạc và phụ kiện khi nghỉ việc.";
      const termsBody = (r.terms_content && r.terms_content.trim() !== (r.terms_title || "").trim()) ? r.terms_content : defaultTerms;
      const assetsRows = (r.assets || []).map((a) => `<tr><td><span class="mono small">${M.esc(a.asset_tag)}</span></td><td>${M.esc(a.name)}</td><td>${M.esc(a.serial_number || "—")}</td><td>Đang sử dụng</td></tr>`).join("");
      curBody.innerHTML = `
        <div class="row" style="margin-bottom:12px;gap:8px">${M.btn("← Quay lại Biên bản của tôi", { href: "#/portal/handovers" })} ${M.btn("In / PDF", { act: "ho-print-real", arg: r.id })}</div>
        <div style="display:grid;grid-template-columns:2.2fr 1fr;gap:16px;align-items:start">
          <div class="panel" style="padding:22px">
            <div class="small muted">Công ty OneNet</div>
            <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:14px">
              <h3 style="margin:0">BIÊN BẢN BÀN GIAO TÀI SẢN</h3>
              <span class="mono small"><b>${M.esc(r.code)}</b></span>
            </div>
            <div style="display:grid;gap:6px;margin-bottom:16px" class="small">
              <div style="display:grid;grid-template-columns:140px 1fr"><span class="muted">Bên giao</span><b>${M.esc(r.created_by || "—")}</b></div>
              <div style="display:grid;grid-template-columns:140px 1fr"><span class="muted">Bên nhận</span><b>${M.esc(r.employee_name)}</b></div>
              <div style="display:grid;grid-template-columns:140px 1fr"><span class="muted">Ngày lập</span><b>${M.esc(fmtVN(r.created_at))}</b></div>
            </div>
            <div class="small muted" style="margin-bottom:6px"><b>TÀI SẢN</b></div>
            <table style="width:100%;margin-bottom:16px">
              <thead><tr><th>MÃ</th><th>TÊN</th><th>SERIAL</th><th>TÌNH TRẠNG</th></tr></thead>
              <tbody>${assetsRows || `<tr><td colspan="4" class="empty">Không có tài sản.</td></tr>`}</tbody>
            </table>
            <div class="small muted" style="margin-bottom:6px"><b>PHỤ KIỆN KÈM THEO</b></div>
            <table style="width:100%;margin-bottom:16px">
              <thead><tr><th>PHỤ KIỆN</th><th style="text-align:right">SỐ LƯỢNG</th></tr></thead>
              <tbody>${(holds || []).length ? holds.map((h) => `<tr><td>${M.esc(h.accessory_name)}</td><td style="text-align:right">${h.quantity}</td></tr>`).join("") : `<tr><td colspan="2" class="muted small">Không có phụ kiện kèm theo.</td></tr>`}</tbody>
            </table>
            <div class="small muted" style="margin-bottom:6px"><b>ĐIỀU KHOẢN SỬ DỤNG · ${M.esc((r.terms_title || "").toUpperCase())} · PHIÊN BẢN ${r.terms_version}</b></div>
            <div class="small" style="white-space:pre-wrap;line-height:1.6">${M.esc(termsBody)}</div>
          </div>
          <div class="panel" style="padding:18px">
            <h3 style="margin:0 0 10px">XÁC NHẬN</h3>
            <div style="padding:10px 12px;border:1px solid #f1d3b3;background:#fdf6ee;border-radius:6px;margin-bottom:12px" class="small">
              Trạng thái: <b>${M.esc(HO_STATUS[r.status] || r.status)}</b>
            </div>
            ${r.status === "pending"
              ? `<label class="small" style="display:flex;gap:8px;align-items:flex-start;margin-bottom:12px;cursor:pointer"><input id="phd-agree" type="checkbox"> <span>Tôi đã nhận đủ tài sản, phụ kiện như trên và đồng ý điều khoản sử dụng</span></label>
                 <div style="display:grid;gap:8px">
                   <button id="phd-sign" class="btn primary" style="width:100%;justify-content:center;background:#111;color:#fff">✓ Xác nhận đã nhận</button>
                   <button id="phd-rej" class="btn" data-act="ho-reject-real" data-arg="${r.id}" style="width:100%;justify-content:center">Từ chối</button>
                 </div>
                 <div class="muted small" style="margin-top:10px">Biên bản đã ký không sửa, không ký lại.</div>`
              : `<div class="small muted">${r.signed_at ? `Đã ký bởi <b>${M.esc(r.signed_by)}</b> lúc ${M.esc(fmtVN(r.signed_at))}` : r.reject_reason ? `Đã từ chối: ${M.esc(r.reject_reason)}` : ""}</div>`}
          </div>
        </div>`;
      const signBtn = document.getElementById("phd-sign");
      if (signBtn) {
        signBtn.onclick = () => {
          if (signBtn.disabled) return;
          if (!document.getElementById("phd-agree")?.checked) return M.toast("Vui lòng tích chọn xác nhận đã nhận đủ tài sản và đồng ý điều khoản.");
          signBtn.disabled = true;
          api(`/api/handovers/${r.id}/sign`, { method: "POST" })
            .then(() => { M.toast("Đã ký xác nhận biên bản."); delete curBody.dataset.realPhd; forceRealPortalHandoverDetail(); })
            .catch((e) => { signBtn.disabled = false; M.toast(e.message); });
          };
        }
    } catch (e) {
      console.error("Portal handover detail error:", e);
    } finally {
      __phdLoading = false;
    }
  }
  new MutationObserver(() => forceRealPortalHandoverDetail()).observe(document.body, { childList: true, subtree: true });

  // Đảm bảo #/terms luôn render dữ liệu thật từ /api/terms
  function forceRealTerms() {
    if (!location.hash.startsWith("#/terms")) return;
    setTimeout(async () => {
      const container = document.querySelector(".page-body, main, #root");
      if (!container || document.getElementById("terms-real-root")) return;
      try {
        const rows = await api("/api/terms");
        const panelHtml = `<div id="terms-real-root">${M.panel({
          title: `Điều khoản sử dụng (${rows.length})`,
          flush: true,
          actions: M.btn("+ Soạn điều khoản mới", { act: "terms-new-real", primary: true }),
          body: rows.length
            ? M.table({
                cols: [
                  { h: "Tiêu đề", r: (r) => M.esc(r.title) },
                  { h: "Phiên bản", r: (r) => `<span class="mono small">v${r.version}</span>` },
                  { h: "Nội dung", r: (r) => M.esc(r.content) },
                  { h: "Người tạo", r: (r) => M.esc(r.created_by || "—") },
                ],
                rows,
                })
            : `<div class="empty">Chưa có điều khoản sử dụng nào.</div>`,
          })}</div>`;
        const tablePanel = container.querySelector("table")?.closest(".panel") || container.querySelector(".panel");
        if (tablePanel) tablePanel.outerHTML = panelHtml;
        else if (document.querySelector(".page-body")) document.querySelector(".page-body").innerHTML = panelHtml;
        const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
        console.error("Terms load error:", e);
        }
    }, 60);
  }
  window.addEventListener("hashchange", forceRealTerms);
  window.addEventListener("load", forceRealTerms);

  // Đảm bảo #/stocktakes luôn render dữ liệu thật từ /api/stocktakes (kể cả khi DOM dùng card/list thay vì <table>)
  let __stLoading = false;
  async function forceRealStocktakes() {
    if (!location.hash.startsWith("#/stocktakes") || /^#\/stocktakes\/\d+/.test(location.hash)) return;
    const tbody = document.querySelector("table tbody");
    const pageBody = document.querySelector(".page-body") || document.querySelector("main");
    const target = tbody || pageBody;
    if (!target || target.dataset.real === "1" || __stLoading) return;
    __stLoading = true;
    try {
      const rows = await api("/api/stocktakes");
      console.log("[module2-real] stocktakes loaded:", rows.length);
      const curTbody = document.querySelector("table tbody");
      if (curTbody) {
        const stPanel = curTbody.closest(".panel");
        const todayStr = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Ho_Chi_Minh" });
        const isOverdue = (r) => r.status === "open" && r.due_date && r.due_date < todayStr;
        const cntOpen = rows.filter((r) => r.status === "open").length;
        const cntOverdue = rows.filter(isOverdue).length;
        const cntUnres = rows.filter((r) => (r.unresolved_count || 0) > 0).length;
        if (stPanel && !document.getElementById("st-kpi-bar")) {
          const kpi = document.createElement("div");
          kpi.id = "st-kpi-bar";
          kpi.style.cssText = "display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px";
          kpi.innerHTML = `
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-st-kpi=""><div class="small muted">Tổng đợt</div><div style="font-size:18px;font-weight:700">${rows.length}</div></div>
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-st-kpi="open"><div class="small muted">Đang mở</div><div style="font-size:18px;font-weight:700;color:#2563eb">${cntOpen}</div></div>
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-st-kpi="overdue"><div class="small muted">Quá hạn</div><div style="font-size:18px;font-weight:700;color:#dc2626">${cntOverdue}</div></div>
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-st-kpi="unres"><div class="small muted">Chênh lệch chưa xử lý</div><div style="font-size:18px;font-weight:700;color:#d97706">${cntUnres}</div></div>`;
          stPanel.parentElement?.insertBefore(kpi, stPanel);
          const bar = document.createElement("div");
          bar.id = "st-toolbar";
          bar.style.cssText = "display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap;align-items:center;justify-content:space-between";
          bar.innerHTML = `<div style="display:flex;gap:8px;flex:1;flex-wrap:wrap"><input id="st-q" class="input" style="min-width:200px;max-width:280px" placeholder="Tìm mã KK, tên đợt..."><select id="st-st" class="input" style="width:auto"><option value="">Tất cả trạng thái</option><option value="open">Đang mở</option><option value="closed">Đã đóng</option><option value="overdue">Quá hạn</option><option value="unres">Có chênh lệch</option></select></div><button type="button" id="st-csv" class="btn">Xuất CSV</button>`;
          stPanel.parentElement?.insertBefore(bar, stPanel);
          const filterSt = () => {
            const q = (document.getElementById("st-q")?.value || "").trim().toLowerCase();
            const st = document.getElementById("st-st")?.value || "";
            curTbody.querySelectorAll("tr").forEach((tr) => {
              const txt = (tr.textContent || "").toLowerCase();
              const okQ = !q || txt.includes(q);
              const okS = !st || (st === "open" && txt.includes("đang mở")) || (st === "closed" && txt.includes("đã đóng")) || (st === "overdue" && txt.includes("quá hạn")) || (st === "unres" && !txt.includes("chưa xử lý: 0"));
              tr.style.display = okQ && okS ? "" : "none";
            });
          };
          document.getElementById("st-q").oninput = filterSt;
          document.getElementById("st-st").onchange = filterSt;
          kpi.querySelectorAll("[data-st-kpi]").forEach((c) => {
            c.onclick = () => { document.getElementById("st-st").value = c.dataset.stKpi || ""; filterSt(); };
          });
          document.getElementById("st-csv").onclick = () => {
            const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
            const hdr = ["Mã đợt", "Tên đợt", "Đã quét", "Tổng", "Chênh lệch", "Chưa xử lý", "Hạn", "Trạng thái"].map(escCsv).join(",");
            const body = rows.map((r) => [r.code, r.name, r.scanned_count, r.total_count, r.discrepancy_count, r.unresolved_count, r.due_date || "", isOverdue(r) ? "Quá hạn" : (ST_STATUS[r.status] || r.status)].map(escCsv).join(",")).join("\r\n");
            const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "dot-kiem-ke.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
          };
        }
        curTbody.dataset.real = "1";
        curTbody.innerHTML = rows.length
          ? rows.map((r) => {
              const total = Number(r.total_count) || 0;
              const scanned = Number(r.scanned_count) || 0;
              const pct = total > 0 ? Math.round((scanned / total) * 100) : 0;
              const isOpen = r.status === "open";
              const overdue = isOverdue(r);
              const stBadge = isOpen
                ? `<span style="display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#dbeafe;color:#1d4ed8;white-space:nowrap">Đang mở</span>${overdue ? ` <span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;background:#fee2e2;color:#b91c1c;white-space:nowrap">Quá hạn</span>` : ""}`
                : `<span style="display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#f3f4f6;color:#4b5563;white-space:nowrap">Đã đóng</span>`;
              return `
              <tr onclick="location.hash='#/stocktakes/${r.id}'" style="cursor:pointer">
                <td style="white-space:nowrap"><span class="mono small">${M.esc(r.code)}</span></td>
                <td style="font-weight:500">${M.esc(r.name)}</td>
                <td style="white-space:nowrap">
                  <div style="display:flex;align-items:center;gap:8px;min-width:130px">
                    <span class="small" style="min-width:44px">${scanned}/${total}</span>
                    <div style="flex:1;height:6px;background:#e5e7eb;border-radius:999px;overflow:hidden">
                      <div style="width:${pct}%;height:100%;background:${pct === 100 ? "#16a34a" : "#2563eb"};border-radius:999px"></div>
                    </div>
                  </div>
                </td>
                <td style="white-space:nowrap">${r.discrepancy_count} <span class="muted small">(chưa xử lý: ${r.unresolved_count})</span></td>
                <td style="white-space:nowrap">${M.esc(r.due_date || "—")}</td>
                <td style="white-space:nowrap">${stBadge}</td>
              </tr>`;
              }).join("")
          : `<tr><td colspan="6" class="empty">Chưa có đợt kiểm kê nào.</td></tr>`;
        } else if (pageBody) {
        pageBody.dataset.real = "1";
        pageBody.innerHTML = M.panel({
          title: `Đợt kiểm kê (${rows.length})`,
          flush: true,
          actions: M.btn("Mở đợt kiểm kê", { act: "st-new-modal", primary: true }),
          body: rows.length
            ? M.table({
                cols: [
                  { h: "Mã đợt", r: (r) => `<span class="mono small">${M.esc(r.code)}</span>` },
                  { h: "Tên đợt", r: (r) => M.esc(r.name) },
                  { h: "Tiến độ", r: (r) => `${r.scanned_count}/${r.total_count}` },
                  { h: "Chênh lệch", r: (r) => `${r.discrepancy_count} (chưa xử lý: ${r.unresolved_count})` },
                  { h: "Trạng thái", r: (r) => M.esc(ST_STATUS[r.status] || r.status) },
                ],
                rows,
                href: (r) => "#/stocktakes/" + r.id,
                })
            : `<div class="empty">Chưa có đợt kiểm kê nào.</div>`,
          });
        }
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      console.error("Stocktakes load error:", e);
    } finally {
      __stLoading = false;
    }
  }
  new MutationObserver(() => forceRealStocktakes()).observe(document.body, { childList: true, subtree: true });

  // Chặn nút "+ Mở đợt kiểm kê" mẫu trên #/stocktakes để gọi API thật
  document.addEventListener("change", async (e) => {
    if (!location.hash.startsWith("#/import")) return;
    const input = e.target.closest('input[type="file"]');
    if (!input || !input.files?.length) return;
    const file = input.files[0];
    try {
      const b64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || "").split(",")[1] || "");
        rd.onerror = reject;
        rd.readAsDataURL(file);
        });
      const data = await api("/api/assets/import/preview", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: b64 }) });
      document.querySelectorAll("div, p, span").forEach((el) => {
        if (!el.querySelector(".panel, table") && (el.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
          el.textContent = `Đã chọn: ${data.filename} - ${data.total} dòng dữ liệu`;
          }
        });
      const panelTitle = Array.from(document.querySelectorAll(".panel-head, .panel h3, .panel .title")).find((el) => (el.textContent || "").toUpperCase().includes("XEM TRƯỚC"));
      if (panelTitle) panelTitle.textContent = `XEM TRƯỚC: ${data.total} DÒNG - ${data.valid_count} HỢP LỆ - ${data.error_count} LỖI`;
      const tbody = document.querySelector("table tbody");
      const thead = document.querySelector("table thead");
      if (thead) thead.innerHTML = `<tr><th>#</th><th>TÊN TÀI SẢN</th><th>SERIAL</th><th>GHI CHÚ</th><th>TRẠNG THÁI</th></tr>`;
      if (tbody) {
        tbody.innerHTML = data.rows.length
          ? data.rows.map((r) => `
                <tr>
                <td>${r.row_num}</td>
                <td>${M.esc(r.name || "—")}</td>
                <td>${M.esc(r.serial_number || "—")}</td>
                <td>${M.esc(r.notes || "—")}</td>
                <td>${r.status === "ok" ? `<span class="pill">Hợp lệ</span>` : `<span class="pill" style="background:#fce8e6;color:#a50e0e">Lỗi: ${M.esc(r.error)}</span>`}</td>
              </tr>`).join("")
          : `<tr><td colspan="5" class="empty">Tệp không có dòng dữ liệu nào.</td></tr>`;
        }
      document.querySelectorAll("button, a").forEach((b) => {
        if ((b.textContent || "").includes("dòng hợp lệ")) {
          b.textContent = `Nhập ${data.valid_count} dòng hợp lệ`;
          b.disabled = data.valid_count === 0;
          }
        });
      M.toast(`Đã đọc ${data.total} dòng từ ${data.filename}`);
    } catch (err) {
      M.toast(err.message === "Failed to fetch" ? "Không kết nối được tới server (kiểm tra uvicorn đang chạy)." : err.message);
    }
  });

  document.addEventListener("click", (e) => {
    if (!location.hash.startsWith("#/stocktakes") || /^#\/stocktakes\/\d+/.test(location.hash)) return;
    const btn = e.target.closest("button, a");
    if (btn && (btn.textContent || "").includes("Mở đợt kiểm kê") && btn.dataset.act !== "st-new-modal") {
      e.preventDefault();
      e.stopPropagation();
      openStocktakeFormModal();
    }
  }, true);
  window.addEventListener("hashchange", forceRealStocktakes);
  window.addEventListener("load", forceRealStocktakes);

  async function openDisposalFormModal() {
    let assets = [];
    try {
      const [brokenRes, allRes] = await Promise.all([
        api("/api/assets?status=broken&limit=200").catch(() => []),
        api("/api/assets?limit=200").catch(() => []),
      ]);
      const toArr = (r) => (Array.isArray(r) ? r : r.items || []);
      const byId = new Map();
      [...toArr(brokenRes), ...toArr(allRes)].forEach((a) => {
        if (a && a.id != null) byId.set(a.id, a);
        });
      const statusOrder = { broken: 0, maintenance: 1, ready: 2, deployed: 3 };
      assets = Array.from(byId.values())
        .filter((a) => a.status !== "archived" && a.status !== "disposed")
        .sort((a, b) => (statusOrder[a.status] ?? 9) - (statusOrder[b.status] ?? 9));
    } catch (_) {}
    const statusVi = {
      broken: "Hỏng / Chờ thanh lý",
      maintenance: "Đang sửa chữa",
      ready: "Sẵn sàng cấp phát",
      deployed: "Đang sử dụng",
    };
    const renderAssetOptions = (list) =>
      list
        .map((a) => {
          const sn = a.serial_number ? ` · ${M.esc(a.serial_number)}` : "";
          const st = statusVi[a.status] || a.status;
          return `<option value="${a.id}">${M.esc(a.asset_tag)} · ${M.esc(a.name)}${sn} · [${M.esc(st)}]</option>`;
          })
        .join("");
    const wrap = document.createElement("div");
    wrap.id = "disp-modal-overlay";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="panel" style="width:480px;max-width:94vw;background:#fff;padding:18px;border-radius:8px">
      <h3 style="margin:0 0 12px">Lập phiếu đề nghị thanh lý</h3>
      <div style="display:grid;gap:10px">
        <div>
          <label class="small muted">Tài sản *</label>
          <input id="disp-f-search" class="input" style="width:100%;margin-bottom:6px" placeholder="Tìm nhanh theo mã, tên hoặc serial...">
          <select id="disp-f-asset" class="input" style="width:100%">${renderAssetOptions(assets)}</select>
        </div>
        <div><label class="small muted">Ngày thanh lý *</label><input id="disp-f-date" type="date" class="input" style="width:100%" value="${new Date().toISOString().slice(0, 10)}"></div>
        <div><label class="small muted">Hình thức *</label><select id="disp-f-method" class="input" style="width:100%"><option value="Bán">Bán</option><option value="Tiêu hủy">Tiêu hủy</option><option value="Tặng">Tặng</option></select></div>
        <div><label class="small muted">Lý do *</label><input id="disp-f-reason" class="input" style="width:100%" placeholder="VD: Hỏng không sửa được / Hết khấu hao"></div>
        <div><label class="small muted">Giá trị thu hồi (VNĐ)</label><input id="disp-f-val" type="number" class="input" style="width:100%" value="0"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="disp-f-cancel" class="btn">Hủy</button>
        <button id="disp-f-submit" class="btn primary">Lập phiếu</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const searchEl = document.getElementById("disp-f-search");
    const assetSel = document.getElementById("disp-f-asset");
    if (searchEl && assetSel) {
      searchEl.oninput = () => {
        const q = (searchEl.value || "").trim().toLowerCase();
        const filtered = q
          ? assets.filter((a) =>
              `${a.asset_tag || ""} ${a.name || ""} ${a.serial_number || ""}`.toLowerCase().includes(q)
            )
          : assets;
        assetSel.innerHTML = renderAssetOptions(filtered);
        if (filtered.length > 0) assetSel.selectedIndex = 0;
        };
    }
    document.getElementById("disp-f-cancel").onclick = () => wrap.remove();
    document.getElementById("disp-f-submit").onclick = () => {
      const asset_id = Number(document.getElementById("disp-f-asset")?.value);
      const disposal_date = document.getElementById("disp-f-date")?.value || "";
      const method = document.getElementById("disp-f-method")?.value || "Bán";
      const reason = (document.getElementById("disp-f-reason")?.value || "").trim();
      const recovery_value = Number(document.getElementById("disp-f-val")?.value) || 0;
      if (!asset_id || !disposal_date || !reason) return M.toast("Vui lòng điền đủ tài sản, ngày và lý do.");
      api("/api/disposals", { method: "POST", body: JSON.stringify({ asset_id, disposal_date, method, reason, recovery_value }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã lập phiếu đề nghị thanh lý.");
          const tb = document.querySelector("table tbody");
          if (tb) delete tb.dataset.real;
          forceRealDisposals();
          })
        .catch((err) => M.toast(err.message));
    };
  }

  // Đảm bảo #/disposals luôn render dữ liệu thật từ /api/disposals vào <tbody>
  let __dispLoading = false;
  async function forceRealDisposals() {
    if (!location.hash.startsWith("#/disposals")) return;
    const tbody = document.querySelector("table tbody");
    if (!tbody || tbody.dataset.real === "1" || __dispLoading) return;
    __dispLoading = true;
    try {
      if (!document.getElementById("disp-new-btn")) {
        const hdr = document.querySelector(".page-head .row, .page-head, main h1")?.parentElement;
        if (hdr) {
          const btn = document.createElement("button");
          btn.id = "disp-new-btn";
          btn.className = "btn primary";
          btn.textContent = "+ Lập phiếu thanh lý";
          btn.onclick = openDisposalFormModal;
          hdr.appendChild(btn);
          }
        }
      const rows = await api("/api/disposals");
      console.log("[module2-real] disposals loaded:", rows.length);
      const curTbody = document.querySelector("table tbody");
      if (!curTbody) return;
      curTbody.dataset.real = "1";
      curTbody.innerHTML = rows.length
        ? rows.map((r) => `
            <tr>
              <td><span class="mono small">${M.esc(r.code)}</span></td>
              <td>${M.esc(r.asset_tag)} · ${M.esc(r.asset_name)}</td>
              <td>${M.esc(r.reason)}</td>
              <td>${M.esc(r.method)}</td>
              <td style="white-space:nowrap"><span class="pill">${M.esc(DISP_STATE[r.state] || r.state)}</span></td>
              <td><div class="row" style="gap:4px;flex-wrap:wrap">${r.state === "pending"
                ? M.btn("Duyệt", { act: "disp-approve-real", arg: r.id, primary: true }) +
                  M.btn("Từ chối", { act: "disp-reject-real", arg: r.id })
                : ""}<button type="button" class="btn" onclick="window.__printDispVoucher && window.__printDispVoucher(${JSON.stringify(r).replace(/"/g, '&quot;')})">In phiếu</button></div></td>
            </tr>`).join("")
        : `<tr><td colspan="6" class="empty">Chưa có phiếu thanh lý nào.</td></tr>`;
      const dispPanel = tbody.closest(".panel");
      if (dispPanel) {
        const cntPend = rows.filter((r) => r.state === "pending").length;
        const cntApp = rows.filter((r) => r.state === "approved").length;
        const cntRej = rows.filter((r) => r.state === "rejected").length;
        const sumVal = rows.filter((r) => r.state === "approved").reduce((s, r) => s + (Number(r.recovery_value) || 0), 0);
        let kpi = document.getElementById("disp-kpi-bar");
        if (kpi) {
          kpi.innerHTML = `
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi=""><div class="small muted">Tổng phiếu</div><div style="font-size:18px;font-weight:700">${rows.length}</div></div>
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi="pending"><div class="small muted">Chờ duyệt</div><div style="font-size:18px;font-weight:700;color:#d97706">${cntPend}</div></div>
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi="approved"><div class="small muted">Đã duyệt</div><div style="font-size:18px;font-weight:700;color:#16a34a">${cntApp}</div></div>
            <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi="rejected"><div class="small muted">Thu hồi (${cntRej} từ chối)</div><div style="font-size:18px;font-weight:700;color:#2563eb">${sumVal.toLocaleString("vi-VN")} đ</div></div>`;
        }
      }
      if (dispPanel && !document.getElementById("disp-kpi-bar")) {
        window.__printDispVoucher = (r) => {
          const w = window.open("", "_blank", "width=760,height=640");
          if (!w) return M.toast("Trình duyệt đang chặn popup in phiếu.");
          w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${M.esc(r.code || "Phiếu thanh lý")}</title>
            <style>body{font-family:Arial,sans-serif;padding:28px;color:#111}table{width:100%;border-collapse:collapse;margin:16px 0}td,th{border:1px solid #cbd5e1;padding:8px 10px;text-align:left}.sig{display:flex;justify-content:space-between;margin-top:36px;text-align:center}.sig div{width:30%}</style></head><body>
            <h2>BIÊN BẢN ĐỀ NGHỊ THANH LÝ TÀI SẢN</h2>
            <div>Mã phiếu: <b>${M.esc(r.code || "—")}</b> · Ngày: <b>${M.esc(r.disposal_date || "—")}</b></div>
            <table>
              <tr><th>Tài sản</th><td>${M.esc(r.asset_tag)} · ${M.esc(r.asset_name)}</td><th>Trạng thái</th><td><b>${M.esc(DISP_STATE[r.state] || r.state)}</b></td></tr>
              <tr><th>Hình thức</th><td>${M.esc(r.method || "—")}</td><th>Giá trị thu hồi</th><td>${(Number(r.recovery_value) || 0).toLocaleString("vi-VN")} đ</td></tr>
              <tr><th>Lý do</th><td colspan="3">${M.esc(r.reason || "—")}</td></tr>
            </table>
            <div class="sig"><div><b>Người lập phiếu</b><br><br><br>................</div><div><b>Kế toán / Kho</b><br><br><br>................</div><div><b>Giám đốc duyệt</b><br><br><br>................</div></div>
            <script>window.onload=()=>window.print();<\/script></body></html>`);
          w.document.close();
        };
        const cntPend = rows.filter((r) => r.state === "pending").length;
        const cntApp = rows.filter((r) => r.state === "approved").length;
        const cntRej = rows.filter((r) => r.state === "rejected").length;
        const sumVal = rows.filter((r) => r.state === "approved").reduce((s, r) => s + (Number(r.recovery_value) || 0), 0);
        const kpi = document.createElement("div");
        kpi.id = "disp-kpi-bar";
        kpi.style.cssText = "display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px";
        kpi.innerHTML = `
          <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi=""><div class="small muted">Tổng phiếu</div><div style="font-size:18px;font-weight:700">${rows.length}</div></div>
          <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi="pending"><div class="small muted">Chờ duyệt</div><div style="font-size:18px;font-weight:700;color:#d97706">${cntPend}</div></div>
          <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi="approved"><div class="small muted">Đã duyệt</div><div style="font-size:18px;font-weight:700;color:#16a34a">${cntApp}</div></div>
          <div class="panel" style="padding:10px 14px;cursor:pointer" data-disp-kpi="rejected"><div class="small muted">Thu hồi (${cntRej} từ chối)</div><div style="font-size:18px;font-weight:700;color:#2563eb">${sumVal.toLocaleString("vi-VN")} đ</div></div>`;
        dispPanel.parentElement?.insertBefore(kpi, dispPanel);
        const bar = document.createElement("div");
        bar.id = "disp-toolbar";
        bar.style.cssText = "display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap;align-items:center;justify-content:space-between";
        bar.innerHTML = `<div style="display:flex;gap:8px;flex:1;flex-wrap:wrap"><input id="disp-q" class="input" style="min-width:200px;max-width:280px" placeholder="Tìm mã TL, mã TS, tên thiết bị..."><select id="disp-st" class="input" style="width:auto"><option value="">Tất cả trạng thái</option><option value="pending">Chờ duyệt</option><option value="approved">Đã duyệt</option><option value="rejected">Từ chối</option></select><select id="disp-method" class="input" style="width:auto"><option value="">Tất cả hình thức</option><option value="Bán">Bán</option><option value="Tặng">Tặng</option><option value="Tiêu hủy">Tiêu hủy</option></select></div><button type="button" id="disp-csv" class="btn">Xuất CSV</button>`;
        dispPanel.parentElement?.insertBefore(bar, dispPanel);
        const filterDisp = () => {
          const q = (document.getElementById("disp-q")?.value || "").trim().toLowerCase();
          const st = document.getElementById("disp-st")?.value || "";
          const md = (document.getElementById("disp-method")?.value || "").toLowerCase();
          tbody.querySelectorAll("tr").forEach((tr) => {
            const txt = (tr.textContent || "").toLowerCase();
            const okQ = !q || txt.includes(q);
            const okS = !st || txt.includes((DISP_STATE[st] || st).toLowerCase());
            const okM = !md || txt.includes(md);
            tr.style.display = okQ && okS && okM ? "" : "none";
          });
        };
        const dq = document.getElementById("disp-q");
        const dst = document.getElementById("disp-st");
        const dmd = document.getElementById("disp-method");
        const dcsv = document.getElementById("disp-csv");
        if (dq) dq.oninput = filterDisp;
        if (dst) dst.onchange = filterDisp;
        if (dmd) dmd.onchange = filterDisp;
        kpi.querySelectorAll("[data-disp-kpi]").forEach((c) => { c.onclick = () => { if (dst) dst.value = c.dataset.dispKpi || ""; filterDisp(); }; });
        if (dcsv) dcsv.onclick = () => {
          const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
          const hdr = ["Mã TL", "Mã TS", "Tên tài sản", "Lý do", "Hình thức", "Giá trị thu hồi", "Trạng thái"].map(escCsv).join(",");
          const body = rows.map((r) => [r.code, r.asset_tag, r.asset_name, r.reason, r.method, r.recovery_value || 0, DISP_STATE[r.state] || r.state].map(escCsv).join(",")).join("\r\n");
          const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
          const u = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = u;
          a.download = "thanh-ly-tai-san.csv";
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(u);
        };
      }
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      console.error("Disposals load error:", e);
    } finally {
      __dispLoading = false;
    }
  }
  new MutationObserver(() => forceRealDisposals()).observe(document.body, { childList: true, subtree: true });

  // Đảm bảo #/stocktakes/:id luôn render dữ liệu thật từ /api/stocktakes/{id}
  let __stDetLoading = false;
  async function forceRealStocktakeDetail() {
    const m = location.hash.match(/^#\/stocktakes\/(\d+)/);
    if (!m) return;
    const sid = m[1];
    const pageBody = document.querySelector(".page-body") || document.querySelector("main");
    if (!pageBody || pageBody.dataset.realDetail === sid || __stDetLoading) return;
    __stDetLoading = true;
    try {
      const s = await api(`/api/stocktakes/${sid}`);
      const curBody = document.querySelector(".page-body") || document.querySelector("main");
      if (!curBody) return;
      curBody.dataset.realDetail = sid;
      const items = Array.isArray(s.items) ? s.items : [];
      const total = items.length;
      const scannedCount = items.filter((i) => i.scanned).length;
      const unscannedCount = total - scannedCount;
      const discCount = items.filter((i) => i.discrepancy_type).length;
      const pct = total > 0 ? Math.round((scannedCount / total) * 100) : 0;
      const isOpen = s.status === "open";
      const statusBadge = isOpen
        ? `<span style="display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#dbeafe;color:#1d4ed8;white-space:nowrap">Đang mở</span>`
        : `<span style="display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#f3f4f6;color:#4b5563;white-space:nowrap">Đã đóng</span>`;

      const renderRows = (list) =>
        list.length
          ? list
              .map((i) => {
                const isLast = window.__lastScannedTag && window.__lastScannedTag === i.asset_tag;
                const rowBg = isLast ? "background:#f0fdf4;" : "";
                const scanBadge = i.scanned
                  ? `<span style="display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;background:#dcfce7;color:#166534;white-space:nowrap">Đã quét</span>`
                  : `<span style="display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:500;background:#f3f4f6;color:#6b7280;white-space:nowrap">Chưa quét</span>`;
                const noteStr = String(i.condition_note || i.note || "").trim();
                let discKey = i.discrepancy_type || "";
                if (!discKey && i.scanned && noteStr) {
                  const low = noteStr.toLowerCase();
                  if (low.includes("sai vị trí") || low.includes("location_mismatch")) discKey = "location_mismatch";
                  else if (low.includes("hỏng") || low.includes("damaged")) discKey = "damaged";
                  else if (low.includes("mất") || low.includes("missing")) discKey = "missing";
                  }
                let discText = `<span class="muted">—</span>`;
                if (i.asset_status === "archived") {
                  discText = `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#f3f4f6;color:#4b5563;white-space:nowrap">Đã thanh lý</span>`;
                  } else if (i.scanned) {
                  if (discKey === "location_mismatch") {
                    discText = `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#fef3c7;color:#92400e;white-space:nowrap">Sai vị trí</span>`;
                    } else if (discKey === "damaged") {
                    discText = `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#ffedd5;color:#c2410c;white-space:nowrap">Hỏng</span>`;
                    } else if (discKey === "missing") {
                    discText = `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#fee2e2;color:#b91c1c;white-space:nowrap">Mất</span>`;
                    } else if (discKey) {
                    discText = `<span style="color:#b91c1c;font-weight:600">${M.esc(DISC_TYPE[discKey] || discKey)}</span>`;
                    } else {
                    discText = `<span style="color:#166534;font-size:12px;font-weight:500">Không lệch</span>`;
                    }
                  }
                let resText = i.resolution || "";
                if (!resText && noteStr) {
                  resText = noteStr.replace("[pending_manager_action]", "").trim();
                  if (noteStr.includes("[pending_manager_action]")) {
                    resText = resText ? `${resText} · Chờ duyệt quản lý` : "Chờ duyệt quản lý";
                    }
                  } else if (!resText && i.asset_status === "archived") {
                  resText = "Đã thanh lý";
                  } else if (!resText && i.scanned && !discKey) {
                  resText = "Hoàn tất";
                  }
                const fmtScanTime = (iso) => {
                  if (!iso) return "";
                  const sIso = /[zZ]|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
                  const d = new Date(sIso);
                  return isNaN(d.getTime()) ? String(iso).slice(0, 16).replace("T", " ") : d.toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false });
                  };
                const scanMeta = i.scanned && (i.scanned_by_name || i.scanned_by || i.scanned_at)
                  ? `<div class="small muted" style="font-size:11px;margin-top:2px">${M.esc(i.scanned_by_name || i.scanned_by || "")}${i.scanned_at ? ` · ${M.esc(fmtScanTime(i.scanned_at))}` : ""}</div>`
                  : "";
                const locPart = i.location_name || i.location || "";
                const holderPart = i.holder_name || i.assigned_to_name || i.custodian_name || i.assignee_name || "";
                const locHolder = locPart && holderPart
                  ? `${locPart} · ${holderPart}`
                  : holderPart
                    ? `Đang giao · ${holderPart}`
                    : locPart || "Chưa gán vị trí";
                const dispQuickBtn = discKey === "damaged"
                  ? `<button type="button" class="btn" style="margin-left:4px" onclick="window.__preselectDisposalTag='${M.esc(i.asset_tag)}';location.hash='#/disposals'">Đề nghị thanh lý</button>`
                  : "";
                const resBtn =
                  (i.discrepancy_type && !i.resolved_at
                    ? M.btn("Xử lý", { act: "st-resolve-real", arg: `${s.id}:${i.id}` })
                    : "") + dispQuickBtn;
                return `<tr style="${rowBg}">
                  <td style="padding:10px 12px;white-space:nowrap"><span class="mono small">${M.esc(i.asset_tag)}</span></td>
                  <td style="padding:10px 12px;font-weight:500">${M.esc(i.asset_name)}</td>
                  <td style="padding:10px 12px" class="small muted">${M.esc(locHolder)}</td>
                  <td style="padding:10px 12px;white-space:nowrap">${scanBadge}${scanMeta}</td>
                  <td style="padding:10px 12px;white-space:nowrap">${discText}</td>
                  <td style="padding:10px 12px">${M.esc(resText || "—")}</td>
                  <td style="padding:10px 12px;white-space:nowrap;text-align:right">${resBtn}</td>
                </tr>`;
                })
              .join("")
          : `<tr><td colspan="7" class="empty" style="padding:18px;text-align:center">Không có tài sản phù hợp bộ lọc.</td></tr>`;

      curBody.innerHTML = `
        <div class="panel" style="padding:16px 18px;margin-bottom:14px">
          <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px">
            <div>
              <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
                <span class="mono" style="font-size:13px;color:#4b5563;background:#f3f4f6;padding:2px 8px;border-radius:6px">${M.esc(s.code)}</span>
                <h2 style="margin:0;font-size:18px;font-weight:700">${M.esc(s.name)}</h2>
                ${statusBadge}
              </div>
              <div class="small muted" style="margin-top:6px">Thời hạn: ${M.esc(s.due_date || "Chưa đặt")} · Tiến độ: <b>${scannedCount}/${total}</b> (${pct}%)</div>
            </div>
            <div class="row" style="gap:8px;flex-wrap:wrap">
              ${M.btn("← Quay lại Kiểm kê", { href: "#/stocktakes" })}
              <button type="button" id="st-export-csv" class="btn">Xuất biên bản CSV</button>
              ${isOpen ? M.btn("Quét mã tài sản", { act: "st-scan-prompt", arg: s.id, primary: true }) + M.btn("Đóng đợt", { act: "st-close-real", arg: s.id }) : ""}
            </div>
          </div>
          <div style="margin-top:12px;height:8px;background:#e5e7eb;border-radius:999px;overflow:hidden">
            <div style="width:${pct}%;height:100%;background:${pct === 100 ? "#16a34a" : "#2563eb"};transition:width .25s ease"></div>
          </div>
        </div>

        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:14px">
          <div class="panel" style="padding:12px 14px"><div class="small muted">Tổng tài sản</div><div style="font-size:20px;font-weight:700;margin-top:2px">${total}</div></div>
          <div class="panel" style="padding:12px 14px"><div class="small muted">Đã quét</div><div style="font-size:20px;font-weight:700;color:#16a34a;margin-top:2px">${scannedCount} <span class="small muted" style="font-weight:500">(${pct}%)</span></div></div>
          <div class="panel" style="padding:12px 14px"><div class="small muted">Chưa quét</div><div style="font-size:20px;font-weight:700;color:#4b5563;margin-top:2px">${unscannedCount}</div></div>
          <div class="panel" style="padding:12px 14px"><div class="small muted">Chênh lệch</div><div style="font-size:20px;font-weight:700;color:${discCount > 0 ? "#dc2626" : "#4b5563"};margin-top:2px">${discCount}</div></div>
        </div>

        <div class="panel" style="overflow:hidden">
          <div style="padding:12px 14px;border-bottom:1px solid #e5e7eb;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px">
            <input id="st-det-search" class="input" style="min-width:240px;flex:1;max-width:340px" placeholder="Tìm nhanh theo mã TS, tên tài sản...">
            <div class="row" style="gap:6px;flex-wrap:wrap" id="st-det-filters">
              <button type="button" class="btn primary" data-st-filter="all">Tất cả (${total})</button>
              <button type="button" class="btn" data-st-filter="scanned">Đã quét (${scannedCount})</button>
              <button type="button" class="btn" data-st-filter="unscanned">Chưa quét (${unscannedCount})</button>
              <button type="button" class="btn" data-st-filter="disc">Có chênh lệch (${discCount})</button>
            </div>
          </div>
          <div style="overflow-x:auto;max-height:560px">
            <table style="width:100%;border-collapse:collapse">
              <thead style="position:sticky;top:0;background:#f9fafb;z-index:1;border-bottom:1px solid #e5e7eb">
                <tr>
                  <th style="padding:10px 12px;text-align:left">Mã TS</th>
                  <th style="padding:10px 12px;text-align:left">Tên tài sản</th>
                  <th style="padding:10px 12px;text-align:left">Vị trí / Người giữ (Sổ)</th>
                  <th style="padding:10px 12px;text-align:left">Đã quét</th>
                  <th style="padding:10px 12px;text-align:left">Chênh lệch</th>
                  <th style="padding:10px 12px;text-align:left">Kết luận</th>
                  <th style="padding:10px 12px;text-align:right"></th>
                </tr>
              </thead>
              <tbody id="st-det-tbody">${renderRows(items)}</tbody>
            </table>
          </div>
        </div>`;

      let activeFilter = "all";
      const applyFilter = () => {
        const q = (document.getElementById("st-det-search")?.value || "").trim().toLowerCase();
        const filtered = items.filter((i) => {
          if (activeFilter === "scanned" && !i.scanned) return false;
          if (activeFilter === "unscanned" && i.scanned) return false;
          if (activeFilter === "disc" && !i.discrepancy_type) return false;
          if (q && !`${i.asset_tag || ""} ${i.asset_name || ""} ${i.serial_number || ""}`.toLowerCase().includes(q)) return false;
          return true;
          });
        const tb = document.getElementById("st-det-tbody");
        if (tb) tb.innerHTML = renderRows(filtered);
        };
      const sInput = document.getElementById("st-det-search");
      if (sInput) sInput.oninput = applyFilter;
      const exportBtn = document.getElementById("st-export-csv");
      if (exportBtn) {
        exportBtn.onclick = () => {
          const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
          const header = ["Mã đợt", "Mã TS", "Tên tài sản", "Vị trí / Người giữ (Sổ)", "Trạng thái quét", "Chênh lệch", "Kết luận / Ghi chú", "Người quét", "Thời gian quét"].map(escCsv).join(",");
          const body = items
            .map((i) =>
              [
                s.code || sid,
                i.asset_tag,
                i.asset_name,
                [i.location_name || i.location, i.holder_name || i.custodian_name || i.assignee_name].filter(Boolean).join(" · "),
                i.scanned ? "Đã quét" : "Chưa quét",
                DISC_TYPE[i.discrepancy_type] || i.discrepancy_type || "",
                i.resolution || i.condition_note || i.note || "",
                i.scanned_by_name || i.scanned_by || "",
                i.scanned_at ? String(i.scanned_at).slice(0, 19).replace("T", " ") : "",
              ]
                .map(escCsv)
                .join(",")
            )
            .join("\r\n");
          const blob = new Blob(["\uFEFF" + header + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `kiem-ke-${s.code || sid}.csv`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(url);
          };
        }
      document.querySelectorAll("[data-st-filter]").forEach((btn) => {
        btn.onclick = () => {
          activeFilter = btn.dataset.stFilter || "all";
          document.querySelectorAll("[data-st-filter]").forEach((b) => b.classList.toggle("primary", b === btn));
          applyFilter();
          };
        });
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      console.error("Stocktake detail load error:", sid, e);
      const curBody = document.querySelector(".page-body") || document.querySelector("main");
      if (curBody) {
        curBody.dataset.realDetail = sid;
        curBody.innerHTML = `<div class="panel" style="padding:20px;text-align:center">
          <div style="font-weight:600;margin-bottom:6px">Không tìm thấy đợt kiểm kê (#${M.esc(sid)})</div>
          <div class="small muted" style="margin-bottom:14px">${M.esc(e?.message || "Đợt kiểm kê không tồn tại hoặc đã bị xóa.")}</div>
          ${M.btn("← Quay lại danh sách Kiểm kê", { href: "#/stocktakes", primary: true })}
        </div>`;
        }
    } finally {
      __stDetLoading = false;
    }
  }
  new MutationObserver(() => forceRealStocktakeDetail()).observe(document.body, { childList: true, subtree: true });

  // Đảm bảo #/consumables luôn render dữ liệu thật từ /api/consumables và /api/consumables/logs
  let __consLoading = false;
  async function forceRealConsumables() {
    if (!location.hash.startsWith("#/consumables")) return;
    const visTable = Array.from(document.querySelectorAll("table")).find((t) => t.offsetParent !== null) || document.querySelector("table");
    const tbody = visTable?.querySelector("tbody");
    const theadText = (visTable?.querySelector("thead")?.textContent || "").toUpperCase();
    const isLogTab = theadText.includes("THỜI ĐIỂM");
    const mode = isLogTab ? "log" : "list";
    if (!tbody || tbody.dataset.real === mode || __consLoading) return;
    __consLoading = true;
    try {
      if (isLogTab) {
        const logs = await api("/api/consumables/logs");
        const curTable = Array.from(document.querySelectorAll("table")).find((t) => t.offsetParent !== null) || document.querySelector("table");
        const curTbody = curTable?.querySelector("tbody");
        if (!curTbody) return;
        curTbody.dataset.real = "log";
        const panel = curTable?.closest(".panel");
        if (panel && curTable.parentElement && !panel.querySelector("#cons-log-bar")) {
          const lbar = document.createElement("div");
          lbar.id = "cons-log-bar";
          lbar.style.cssText = "padding:10px 14px;border-bottom:1px solid #e5e7eb;display:flex;gap:8px;align-items:center;flex-wrap:nowrap;justify-content:space-between";
          lbar.innerHTML = `<div style="display:flex;gap:8px;flex:1;min-width:0">
              <input id="cons-log-q" class="input" style="min-width:160px;flex:1" placeholder="Lọc theo vật tư, người nhận, chứng từ...">
              <select id="cons-log-act" class="input" style="width:auto"><option value="">Tất cả</option><option value="out">Xuất kho</option><option value="in">Nhập thêm</option></select>
            </div>
            <button type="button" id="cons-log-csv" class="btn" style="white-space:nowrap">Xuất CSV</button>`;
          curTable.parentElement.insertBefore(lbar, curTable);
          const filterConsLogs = () => {
            const lq = (document.getElementById("cons-log-q")?.value || "").trim().toLowerCase();
            const la = document.getElementById("cons-log-act")?.value || "";
            curTbody.querySelectorAll("tr").forEach((tr) => {
              const okQ = !lq || (tr.textContent || "").toLowerCase().includes(lq);
              const okA = !la || tr.dataset.act === la;
              tr.style.display = okQ && okA ? "" : "none";
            });
          };
          document.getElementById("cons-log-q").oninput = filterConsLogs;
          document.getElementById("cons-log-act").onchange = filterConsLogs;
          document.getElementById("cons-log-csv").onclick = () => {
            const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
            const hdr = ["Thời điểm", "Vật tư", "Biến động", "Người nhận / Ghi chú", "Người thao tác"].map(escCsv).join(",");
            const vis = Array.from(curTbody.querySelectorAll("tr")).filter((tr) => tr.style.display !== "none" && tr.children.length >= 5);
            const body = vis.map((tr) => Array.from(tr.children).slice(0, 5).map((td) => escCsv(td.textContent.trim())).join(",")).join("\r\n");
            const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "nhat-ky-vat-tu.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
          };
        }
        window.__printConsVoucher = (l) => {
          const w = window.open("", "_blank", "width=760,height=640");
          if (!w) return M.toast("Trình duyệt đang chặn popup in phiếu.");
          w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>Phiếu vật tư tiêu hao</title>
            <style>body{font-family:Arial,sans-serif;padding:28px;color:#111}table{width:100%;border-collapse:collapse;margin:16px 0}td,th{border:1px solid #cbd5e1;padding:8px 10px;text-align:left}.sig{display:flex;justify-content:space-between;margin-top:36px;text-align:center}.sig div{width:42%}</style></head><body>
            <h2>${l.action === "in" ? "PHIẾU NHẬP VẬT TƯ TIÊU HAO" : "PHIẾU XUẤT VẬT TƯ TIÊU HAO"}</h2>
            <div>Thời gian: <b>${M.esc(fmtVN(l.created_at))}</b></div>
            <table>
              <tr><th>Vật tư</th><td>${M.esc(l.consumable_name || "—")}</td><th>Số lượng</th><td><b>${l.action === "in" ? "+" : "-"}${l.quantity}</b> (tồn sau: ${l.balance_after})</td></tr>
              <tr><th>Người nhận</th><td>${M.esc(l.recipient || "—")}</td><th>Người thao tác</th><td>${M.esc(l.actor || "—")}</td></tr>
              <tr><th>Ghi chú</th><td colspan="3">${M.esc(l.note || "—")}</td></tr>
            </table>
            <div class="sig"><div><b>Người giao / Lập phiếu</b><br><br><br>....................</div><div><b>Người nhận / Xác nhận</b><br><br><br>....................</div></div>
            <script>window.onload=()=>window.print();<\/script></body></html>`);
          w.document.close();
        };
        curTbody.innerHTML = logs.length
          ? logs.map((l) => `
              <tr data-act="${M.esc(l.action || "")}">
                <td>${M.esc(fmtVN(l.created_at))}</td>
                <td>${M.esc(l.consumable_name)}</td>
                <td>${l.action === "in" ? `+${l.quantity}` : `-${l.quantity}`} (tồn: ${l.balance_after})</td>
                <td>${M.esc(l.recipient || "—")}${l.note ? `<div class="muted small">${M.esc(l.note)}</div>` : ""}</td>
                <td>${M.esc(l.actor)} · <span class="pill">${l.receipt_status === "pending" ? "Chờ nhận" : "Đã nhận"}</span> ${l.receipt_status === "pending" ? M.btn("Xác nhận đã nhận", { act: "cons-confirm-real", arg: l.id, primary: true }) : ""} <button type="button" class="btn" onclick="window.__printConsVoucher && window.__printConsVoucher(${JSON.stringify(l).replace(/"/g, '&quot;')})">In phiếu</button></td>
              </tr>`).join("")
          : `<tr><td colspan="5" class="empty">Chưa có lịch sử xuất nhập nào.</td></tr>`;
        } else {
        const rows = await api("/api/consumables");
        const curTable = Array.from(document.querySelectorAll("table")).find((t) => t.offsetParent !== null) || document.querySelector("table");
        const curTbody = curTable?.querySelector("tbody");
        if (!curTbody) return;
        curTbody.dataset.real = "list";
        const lowItems = rows.filter((r) => Number(r.quantity) <= Number(r.min_threshold));
        const lowCount = lowItems.length;
        const activeTabEl = Array.from(document.querySelectorAll(".tab, [role='tab']")).find((t) =>
          t.classList.contains("active") || t.classList.contains("is-active") || t.getAttribute("aria-selected") === "true"
        );
        const isLowTab = (activeTabEl?.textContent || "").includes("Dưới ngưỡng");
        const displayRows = isLowTab ? lowItems : rows;
        const cBadge = document.querySelector('a[href="#/consumables"] .badge, a[href="#/consumables"] .pill, a[href="#/consumables"] .count');
        if (cBadge && /^\d+$/.test((cBadge.textContent || "").trim())) {
          cBadge.textContent = String(lowCount);
          cBadge.style.display = lowCount ? "" : "none";
          }
        document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
          const txt = t.textContent || "";
          if (txt.includes("Tất cả")) t.textContent = `Tất cả ${rows.length}`;
          if (txt.includes("Dưới ngưỡng")) t.textContent = `Dưới ngưỡng ${lowCount}`;
          });
        const firstPanel = curTable?.closest(".panel");
        if (firstPanel) {
          let kpi = document.getElementById("cons-kpi-bar");
          if (!kpi) {
            kpi = document.createElement("div");
            kpi.id = "cons-kpi-bar";
            kpi.style.cssText = "display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px";
            firstPanel.parentElement?.insertBefore(kpi, firstPanel);
          }
          const totalQty = rows.reduce((s, r) => s + (Number(r.quantity) || 0), 0);
          const outQty = rows.filter((r) => (Number(r.quantity) || 0) === 0).length;
          kpi.innerHTML = `
            <div class="panel" style="padding:10px 14px;border-left:3px solid #2563eb"><div class="muted small">Tổng danh mục</div><div style="font-size:20px;font-weight:700">${rows.length}</div></div>
            <div class="panel" style="padding:10px 14px;border-left:3px solid #dc2626"><div class="muted small">Dưới ngưỡng / Hết hàng</div><div style="font-size:20px;font-weight:700;color:#dc2626">${lowCount} <span class="small muted">(${outQty} hết)</span></div></div>
            <div class="panel" style="padding:10px 14px;border-left:3px solid #d97706"><div class="muted small">Đề xuất nhập</div><div style="font-size:20px;font-weight:700;color:#d97706">${rows.reduce((s, r) => s + Math.max(0, (Number(r.min_threshold) || 0) - (Number(r.quantity) || 0)), 0)}</div></div>
            <div class="panel" style="padding:10px 14px;border-left:3px solid #16a34a"><div class="muted small">Tổng tồn kho</div><div style="font-size:20px;font-weight:700;color:#16a34a">${totalQty}</div></div>`;
          if (!document.getElementById("cons-toolbar")) {
            const cbar = document.createElement("div");
            cbar.id = "cons-toolbar";
            cbar.style.cssText = "display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:10px";
            cbar.innerHTML = `<div style="display:flex;gap:8px;flex:1;flex-wrap:wrap">
                <input id="cons-q" class="input" style="min-width:220px;max-width:300px" placeholder="Lọc vật tư (tên, SKU, kho)...">
                <select id="cons-st" class="input" style="width:auto"><option value="">Tất cả</option><option value="low">Dưới ngưỡng</option><option value="ok">Đủ tồn</option></select>
              </div>
              <button type="button" id="cons-csv" class="btn">Xuất CSV</button>`;
            firstPanel.parentElement?.insertBefore(cbar, firstPanel);
            const filterCons = () => {
              const q = (document.getElementById("cons-q")?.value || "").trim().toLowerCase();
              const st = document.getElementById("cons-st")?.value || "";
              curTbody.querySelectorAll("tr").forEach((tr) => {
                const txt = (tr.textContent || "").toLowerCase();
                const okQ = !q || txt.includes(q);
                const isLow = txt.includes("dưới ngưỡng") || txt.includes("thiếu");
                const okS = !st || (st === "low" ? isLow : !isLow);
                tr.style.display = okQ && okS ? "" : "none";
              });
            };
            document.getElementById("cons-q").oninput = filterCons;
            document.getElementById("cons-st").onchange = filterCons;
            document.getElementById("cons-csv").onclick = () => {
              const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
              const hdr = ["Vật tư", "ĐVT", "Tồn kho", "Ngưỡng tối thiểu", "Trạng thái"].map(escCsv).join(",");
              const body = rows.map((r) => [r.name, r.unit || "Cái", r.quantity, r.min_threshold, r.quantity < r.min_threshold ? "Dưới ngưỡng" : "Đủ tồn"].map(escCsv).join(",")).join("\r\n");
              const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
              const u = URL.createObjectURL(blob);
              const a = document.createElement("a");
              a.href = u;
              a.download = "vat-tu-tieu-hao.csv";
              document.body.appendChild(a);
              a.click();
              a.remove();
              URL.revokeObjectURL(u);
            };
          }
        }
        const consThead = curTable.querySelector("thead");
        if (consThead) {
          consThead.innerHTML = `<tr><th style="width:28%">VẬT TƯ</th><th style="width:22%">TỒN KHO</th><th style="width:16%">NGƯỠNG &amp; ĐỀ XUẤT</th><th style="width:14%">GIÁ TRỊ</th><th style="width:20%">THAO TÁC</th></tr>`;
        }
        curTbody.innerHTML = displayRows.length
          ? displayRows.map((r) => {
              const deficit = Math.max(0, (Number(r.min_threshold) || 0) - (Number(r.quantity) || 0));
              const ratio = (Number(r.min_threshold) || 0) > 0 ? Math.min(100, Math.round(((Number(r.quantity) || 0) / Number(r.min_threshold)) * 100)) : 100;
              const stBadge = r.quantity === 0
                ? `<span class="pill" style="background:#fce8e6;color:#a50e0e">Hết hàng</span>`
                : r.quantity <= r.min_threshold
                  ? `<span class="pill" style="background:#fef7e0;color:#b06000">Dưới ngưỡng</span>`
                  : `<span class="pill" style="background:#dcfce7;color:#166534">Đủ tồn</span>`;
              const priceVal = Number(r.unit_price) || 0;
              const priceCell = priceVal > 0 ? `${priceVal.toLocaleString("vi-VN")} đ<div class="muted small">${(priceVal * (Number(r.quantity) || 0)).toLocaleString("vi-VN")} đ</div>` : "—";
              return `
              <tr>
                <td><div>${M.esc(r.name)}</div><div class="muted small">${M.esc([r.sku || r.code, r.location_name || "Kho tổng"].filter(Boolean).join(" · "))}</div></td>
                <td>
                  <div>${r.quantity} ${M.esc(r.unit)} ${stBadge}</div>
                  <div style="width:90px;height:4px;background:#e5e7eb;border-radius:999px;margin-top:4px;overflow:hidden"><div style="width:${ratio}%;height:100%;background:${r.quantity <= r.min_threshold ? "#dc2626" : "#16a34a"}"></div></div>
                </td>
                <td>${r.min_threshold}${deficit > 0 ? `<div class="small" style="color:#dc2626;font-weight:600">Thiếu ${deficit}</div>` : ""}</td>
                <td class="small">${priceCell}</td>
                <td><div class="row" style="gap:6px;flex-wrap:nowrap;white-space:nowrap">${r.quantity > 0 ? M.btn("Xuất", { act: "cons-out-real", arg: r.id }) : ""}${M.btn("Nhập thêm", { act: "cons-in-real", arg: r.id })}</div></td>
              </tr>`;
            }).join("")
          : `<tr><td colspan="5" class="empty">${isLowTab ? "Không có vật tư dưới ngưỡng tối thiểu." : "Chưa có vật tư tiêu hao nào."}</td></tr>`;
        }
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      console.error("Consumables load error:", e);
    } finally {
      __consLoading = false;
    }
  }
  new MutationObserver(() => forceRealConsumables()).observe(document.body, { childList: true, subtree: true });

  document.addEventListener("change", async (e) => {
    if (!location.hash.startsWith("#/import")) return;
    const input = e.target.closest('input[type="file"]');
    if (!input || !input.files?.length) return;
    const file = input.files[0];
    try {
      const b64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || "").split(",")[1] || "");
        rd.onerror = reject;
        rd.readAsDataURL(file);
        });
      const data = await api("/api/assets/import/preview", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: b64 }) });
      document.querySelectorAll("div, p, span").forEach((el) => {
        if (!el.querySelector(".panel, table") && (el.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
          el.textContent = `Đã chọn: ${data.filename} - ${data.total} dòng dữ liệu`;
          }
        });
      const panelTitle = Array.from(document.querySelectorAll(".panel-head, .panel h3, .panel .title")).find((el) => (el.textContent || "").toUpperCase().includes("XEM TRƯỚC"));
      if (panelTitle) panelTitle.textContent = `XEM TRƯỚC: ${data.total} DÒNG - ${data.valid_count} HỢP LỆ - ${data.error_count} LỖI`;
      const tbody = document.querySelector("table tbody");
      const thead = document.querySelector("table thead");
      if (thead) thead.innerHTML = `<tr><th>#</th><th>TÊN TÀI SẢN</th><th>SERIAL</th><th>GHI CHÚ</th><th>TRẠNG THÁI</th></tr>`;
      if (tbody) {
        tbody.innerHTML = data.rows.length
          ? data.rows.map((r) => `
                <tr>
                <td>${r.row_num}</td>
                <td>${M.esc(r.name || "—")}</td>
                <td>${M.esc(r.serial_number || "—")}</td>
                <td>${M.esc(r.notes || "—")}</td>
                <td>${r.status === "ok" ? `<span class="pill">Hợp lệ</span>` : `<span class="pill" style="background:#fce8e6;color:#a50e0e">Lỗi: ${M.esc(r.error)}</span>`}</td>
              </tr>`).join("")
          : `<tr><td colspan="5" class="empty">Tệp không có dòng dữ liệu nào.</td></tr>`;
        }
      document.querySelectorAll("button, a").forEach((b) => {
        if ((b.textContent || "").includes("dòng hợp lệ")) {
          b.textContent = `Nhập ${data.valid_count} dòng hợp lệ`;
          b.disabled = data.valid_count === 0;
          }
        });
      M.toast(`Đã đọc ${data.total} dòng từ ${data.filename}`);
    } catch (err) {
      M.toast(err.message === "Failed to fetch" ? "Không kết nối được tới server (kiểm tra uvicorn đang chạy)." : err.message);
    }
  });

  document.addEventListener("click", (e) => {
    if (!location.hash.startsWith("#/consumables")) return;
    const btn = e.target.closest("button, a");
    if (btn && (btn.textContent || "").includes("Khai báo vật tư")) {
      e.preventDefault();
      e.stopPropagation();
      const wrap = document.createElement("div");
      wrap.id = "cons-new-modal";
      wrap.className = "modal-backdrop";
      wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
      wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
        <h3 style="margin:0 0 12px">Khai báo vật tư tiêu hao</h3>
        <div style="display:grid;gap:10px">
          <div><label class="small muted">Tên vật tư *</label><input id="cn-name" class="input" style="width:100%" placeholder="VD: Cáp HDMI 2.0 dài 2m"></div>
          <div><label class="small muted">Đơn vị tính *</label><input id="cn-unit" class="input" style="width:100%" value="Cái"></div>
          <div><label class="small muted">Số lượng tồn ban đầu</label><input id="cn-qty" type="number" min="0" value="10" class="input" style="width:100%"></div>
          <div><label class="small muted">Ngưỡng tối thiểu</label><input id="cn-min" type="number" min="0" value="5" class="input" style="width:100%"></div>
        </div>
        <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
          <button id="cn-cancel" class="btn">Hủy</button>
          <button id="cn-submit" class="btn primary">Lưu vật tư</button>
        </div>
      </div>`;
      document.body.appendChild(wrap);
      document.getElementById("cn-cancel").onclick = () => wrap.remove();
      document.getElementById("cn-submit").onclick = () => {
        const name = (document.getElementById("cn-name")?.value || "").trim();
        const unit = (document.getElementById("cn-unit")?.value || "Cái").trim();
        const quantity = Number(document.getElementById("cn-qty")?.value) || 0;
        const min_threshold = Number(document.getElementById("cn-min")?.value) || 5;
        if (!name) return M.toast("Vui lòng nhập tên vật tư.");
        api("/api/consumables", { method: "POST", body: JSON.stringify({ name, unit, quantity, min_threshold }) })
          .then(() => {
            wrap.remove();
            M.toast("Đã thêm vật tư tiêu hao.");
            const tb = Array.from(document.querySelectorAll("table")).find((t) => t.offsetParent !== null)?.querySelector("tbody");
            if (tb) delete tb.dataset.real;
            forceRealConsumables();
            })
          .catch((err) => M.toast(err.message));
        };
      return;
    }
    if (e.target.closest(".tab, [role='tab'], button")) {
      setTimeout(forceRealConsumables, 40);
    }
  }, true);

  // Đảm bảo #/components luôn render dữ liệu thật từ /api/components và /api/components/installs
  let __compLoading = false;
  async function forceRealComponents() {
    if (!location.hash.startsWith("#/components")) return;
    const tables = Array.from(document.querySelectorAll("table")).filter((t) => t.offsetParent !== null && !t.closest("#comp-logs-box"));
    if (!tables.length || __compLoading) return;
    const needsUpdate = tables.some((t) => {
      const tb = t.querySelector("tbody");
      return tb && !tb.dataset.real;
    });
    if (!needsUpdate) return;
    __compLoading = true;
    try {
      const [rows, installs, logs] = await Promise.all([api("/api/components"), api("/api/components/installs"), api("/api/components/logs").catch(() => [])]);
      console.log("[module2-real] components loaded:", rows.length, "installs:", installs.length);
      const firstPanel = tables[0]?.closest(".panel");
      const secondPanel = tables[1]?.closest(".panel");
      const rmaCount = rows.reduce((s, r) => s + (Number(r.damaged_qty) || 0), 0);
      if (!document.getElementById("comp-tabs-bar") && firstPanel) {
        const tbar = document.createElement("div");
        tbar.id = "comp-tabs-bar";
        tbar.style.cssText = "display:flex;gap:16px;border-bottom:1px solid #e5e7eb;margin-bottom:14px";
        const curTab = window.__compActiveTab || "list";
        const mkTab = (key, label) => `<button type="button" data-comp-tab="${key}" style="background:none;border:none;padding:8px 2px;cursor:pointer;font-weight:${curTab === key ? "700" : "500"};border-bottom:2px solid ${curTab === key ? "#111827" : "transparent"};color:${curTab === key ? "#111827" : "#6b7280"}">${label}</button>`;
        tbar.innerHTML = mkTab("list", `Danh sách ${rows.length}`) + mkTab("hold", `Ai đang giữ ${installs.length}`) + mkTab("rma", `Chờ sửa / RMA ${rmaCount}`) + mkTab("log", `Nhật ký ${logs.length}`);
        firstPanel.parentElement?.insertBefore(tbar, document.getElementById("comp-kpi-bar") || firstPanel);
        const applyCompTab = (tab) => {
          window.__compActiveTab = tab;
          tbar.querySelectorAll("[data-comp-tab]").forEach((b) => {
            const on = b.dataset.compTab === tab;
            b.style.fontWeight = on ? "700" : "500";
            b.style.borderBottomColor = on ? "#111827" : "transparent";
            b.style.color = on ? "#111827" : "#6b7280";
          });
          const kpiEl = document.getElementById("comp-kpi-bar");
          const tbEl = document.getElementById("comp-toolbar");
          if (kpiEl) kpiEl.style.display = tab === "list" ? "grid" : "none";
          if (tbEl) tbEl.style.display = tab === "list" ? "flex" : "none";
          if (firstPanel) firstPanel.style.display = tab === "list" ? "" : "none";
          if (secondPanel) secondPanel.style.display = tab === "hold" ? "" : "none";
          const rmaEl = document.getElementById("comp-rma-box");
          if (rmaEl) rmaEl.style.display = tab === "rma" ? "" : "none";
          const logEl = document.getElementById("comp-logs-box");
          if (logEl) logEl.style.display = tab === "log" ? "" : "none";
        };
        tbar.querySelectorAll("[data-comp-tab]").forEach((b) => { b.onclick = () => applyCompTab(b.dataset.compTab); });
        applyCompTab(curTab);
      }
      for (const tbl of tables) {
        const tb = tbl.querySelector("tbody");
        if (!tb) continue;
        const theadText = (tbl.querySelector("thead")?.textContent || "").toUpperCase();
        const isInstall = theadText.includes("TÀI SẢN") && !theadText.includes("TỒN KHO");
        if (isInstall) {
          tb.dataset.real = "install";
          tb.innerHTML = installs.length
            ? installs.map((i) => `
                <tr>
                  <td><span class="mono small">${M.esc(i.asset_tag)}</span> · ${M.esc(i.asset_name)}</td>
                  <td>${M.esc(i.component_name)}</td>
                  <td>${i.quantity}</td>
                  <td>${(i.installed_at || "").slice(0, 10).split("-").reverse().join("/")}<div class="muted small">${M.esc(i.installed_by || "")}</div></td>
                  <td>${M.btn("Tháo ra", { act: "comp-uninstall-real", arg: i.id })}</td>
                </tr>`).join("")
            : `<tr><td colspan="5" class="empty">Chưa có linh kiện nào đang lắp.</td></tr>`;
          } else {
          tb.dataset.real = "list";
          tb.innerHTML = rows.length
            ? rows.map((r) => {
                const instCnt = Math.max(0, (r.total_qty || 0) - (r.available_qty || 0));
                const myInst = installs.filter((i) => i.component_id === r.id);
                const fullTitle = myInst.map((i) => `${i.asset_tag} · ${i.asset_name} (${i.quantity})`).join("\n");
                const subInst = myInst.length === 1
                  ? `${myInst[0].asset_tag} · ${myInst[0].asset_name}`
                  : myInst.length > 1
                    ? `${myInst[0].asset_tag}, +${myInst.length - 1}`
                    : "";
                const instCell = instCnt > 0
                  ? `<div style="cursor:pointer" title="${M.esc(fullTitle)}" onclick="document.querySelector('[data-comp-tab=hold]')?.click();setTimeout(()=>{const inp=document.getElementById('comp-search-input');if(inp){inp.value='${M.esc(r.name)}';inp.dispatchEvent(new Event('input'));}},30)"><b>${instCnt}</b>${subInst ? `<div class="muted small" style="font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:160px">${M.esc(subInst)}</div>` : ""}</div>`
                  : `0`;
                return `
                <tr>
                  <td>${M.esc(r.name)}<div class="muted small">${M.esc(r.category_name || "Linh kiện")}${r.serial_number ? ` · SN: ${M.esc(r.serial_number)}` : ""}</div></td>
                  <td>${r.available_qty === 0 ? `<span class="pill" style="background:#fce8e6;color:#a50e0e">Hết hàng</span>` : (r.available_qty <= (r.min_qty || 3) ? `<span class="pill" style="background:#fef7e0;color:#b06000">${r.available_qty} (Sắp hết)</span>` : r.available_qty)}</td>
                  <td>${instCell}</td>
                  <td><div class="row" style="gap:6px;flex-wrap:nowrap;white-space:nowrap">${r.available_qty > 0 ? M.btn("Lắp vào tài sản", { act: "comp-install-real", arg: r.id }) : ""}${M.btn("Nhập thêm", { act: "comp-restock-real", arg: r.id })}</div></td>
                </tr>`;
              }).join("")
            : `<tr><td colspan="4" class="empty">Chưa có linh kiện nào.</td></tr>`;
          }
        }
      if (firstPanel && !document.getElementById("comp-kpi-bar")) {
        const totalStock = rows.reduce((s, r) => s + (r.available_qty || 0), 0);
        const totalInstalled = rows.reduce((s, r) => s + Math.max(0, (r.total_qty || 0) - (r.available_qty || 0)), 0);
        const outCount = rows.filter((r) => (r.available_qty || 0) === 0).length;
        const lowCount = rows.filter((r) => (r.available_qty || 0) <= (r.min_qty || 3)).length;
        const kpi = document.createElement("div");
        kpi.id = "comp-kpi-bar";
        kpi.style.cssText = "display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin-bottom:12px";
        kpi.innerHTML = `
          <div class="panel" style="padding:10px 14px"><div class="muted small">Tổng loại linh kiện</div><div style="font-size:20px;font-weight:700">${rows.length}</div></div>
          <div class="panel" style="padding:10px 14px"><div class="muted small">Tổng tồn kho</div><div style="font-size:20px;font-weight:700">${totalStock}</div></div>
          <div class="panel" style="padding:10px 14px"><div class="muted small">Đang lắp</div><div style="font-size:20px;font-weight:700">${totalInstalled}</div></div>
          <div class="panel" style="padding:10px 14px"><div class="muted small">Sắp hết / Hết</div><div style="font-size:20px;font-weight:700;color:#b06000">${lowCount}</div></div>
          <div class="panel" style="padding:10px 14px"><div class="muted small">Hết hàng</div><div style="font-size:20px;font-weight:700;color:#dc2626">${outCount}</div></div>`;
        firstPanel.parentElement?.insertBefore(kpi, firstPanel);
        if (!document.getElementById("comp-csv-btn")) {
          const bar = document.createElement("div");
          bar.id = "comp-toolbar";
          bar.style.cssText = "display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:10px";
          bar.innerHTML = `<div style="display:flex;gap:8px;flex:1;flex-wrap:wrap">
              <input id="comp-q" class="input" style="min-width:220px;max-width:300px" placeholder="Lọc linh kiện (tên, SKU, serial)...">
              <select id="comp-cat-filter" class="input" style="width:auto">
                <option value="">Tất cả loại / trạng thái</option>
                <option value="RAM">RAM</option>
                <option value="SSD">SSD</option>
                <option value="low">Sắp hết</option>
                <option value="empty">Hết hàng</option>
              </select>
            </div>`;
          const csvBtn = document.createElement("button");
          csvBtn.id = "comp-csv-btn";
          csvBtn.className = "btn";
          csvBtn.style.width = "auto";
          csvBtn.textContent = "Xuất CSV";
          csvBtn.onclick = () => {
            const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
            const hdr = ["Linh kiện", "Loại", "Serial", "Tồn kho", "Đang lắp", "Chờ sửa/RMA", "Ngưỡng", "Trạng thái"].map(escCsv).join(",");
            const stText = (r) => (r.available_qty || 0) === 0 ? "Hết hàng" : (r.available_qty || 0) <= (r.min_qty || 3) ? "Sắp hết" : "Còn hàng";
            const body = rows.map((r) => [r.name, r.category_name || "Linh kiện", r.serial_number || "", r.available_qty, Math.max(0, (r.total_qty || 0) - (r.available_qty || 0)), r.damaged_qty || 0, r.min_qty || 3, stText(r)].map(escCsv).join(",")).join("\r\n");
            const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "ton-kho-linh-kien.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
            };
          bar.appendChild(csvBtn);
          firstPanel.parentElement?.insertBefore(bar, firstPanel);
          document.querySelectorAll("input[placeholder*='Tìm theo tên linh kiện']").forEach((oldIn) => {
            const box = oldIn.closest(".toolbar, .search-box, .row") || oldIn.parentElement;
            const targetBox = box && box.id !== "comp-toolbar" ? box : oldIn;
            if (secondPanel) {
              const tbl2 = secondPanel.querySelector("table");
              if (tbl2 && tbl2.parentElement) {
                targetBox.style.marginBottom = "12px";
                tbl2.parentElement.insertBefore(targetBox, tbl2);
              }
            } else {
              targetBox.style.display = "none";
            }
          });
          const fThead = firstPanel.querySelector("thead");
          if (fThead) {
            fThead.innerHTML = `<tr><th style="width:48%">LINH KIỆN</th><th style="width:15%">TỒN KHO</th><th style="width:12%">ĐANG LẮP</th><th style="width:25%"></th></tr>`;
          }
          const filterComp = () => {
            const q = (document.getElementById("comp-q")?.value || "").trim().toLowerCase();
            const f = document.getElementById("comp-cat-filter")?.value || "";
            const tb = firstPanel.querySelector("tbody");
            if (!tb) return;
            tb.querySelectorAll("tr").forEach((tr) => {
              const txt = (tr.textContent || "").toLowerCase();
              const okQ = !q || txt.includes(q);
              const okF = !f || (f === "low" ? txt.includes("sắp hết") : f === "empty" ? txt.includes("hết hàng") : txt.includes(f.toLowerCase()));
              tr.style.display = okQ && okF ? "" : "none";
              });
            };
          document.getElementById("comp-q").oninput = filterComp;
          document.getElementById("comp-cat-filter").onchange = filterComp;
          }
        }
      let rmaBox = document.getElementById("comp-rma-box");
      if (!rmaBox) {
        rmaBox = document.createElement("div");
        rmaBox.id = "comp-rma-box";
        rmaBox.style.marginTop = "14px";
        (document.querySelector(".page-body") || document.querySelector("main"))?.appendChild(rmaBox);
      }
      rmaBox.style.display = (window.__compActiveTab || "list") === "rma" ? "" : "none";
      const rmaItems = rows.filter((r) => (Number(r.damaged_qty) || 0) > 0);
      rmaBox.innerHTML = M.panel({
        title: `Chờ sửa / RMA (${rmaItems.length})`,
        flush: true,
        actions: `<div style="display:flex;gap:8px;flex-wrap:wrap"><input id="comp-rma-q" class="input" style="min-width:220px" placeholder="Lọc linh kiện lỗi / RMA, mã TS, chứng từ..."><select id="comp-rma-st" class="input" style="width:auto"><option value="">Tất cả</option><option value="damaged">Hỏng chờ sửa</option><option value="rma">Gửi RMA</option></select></div>`,
        body: rmaItems.length
          ? `<table style="width:100%;border-collapse:collapse"><thead><tr><th style="padding:10px 12px;text-align:left">Linh kiện</th><th style="padding:10px 12px;text-align:left">SL lỗi/RMA</th></tr></thead><tbody>${rmaItems.map((r) => `<tr><td style="padding:10px 12px">${M.esc(r.name)}</td><td style="padding:10px 12px"><b>${r.damaged_qty}</b></td></tr>`).join("")}</tbody></table>`
          : `<div class="empty" style="padding:24px;text-align:center">Hiện không có linh kiện nào đang chờ sửa hoặc gửi RMA.</div>`,
      });
      let logBox = document.getElementById("comp-logs-box");
      if (!logBox) {
        logBox = document.createElement("div");
        logBox.id = "comp-logs-box";
        logBox.style.marginTop = "16px";
        (document.querySelector(".page-body") || document.querySelector("main"))?.appendChild(logBox);
        logBox.style.display = (window.__compActiveTab || "list") === "log" ? "" : "none";
        const secondPanel = tables[1]?.closest(".panel");
        const rmaCount = rows.reduce((s, r) => s + (Number(r.damaged_qty) || 0), 0);
        if (!document.getElementById("comp-tabs-bar")) {
          const tbar = document.createElement("div");
          tbar.id = "comp-tabs-bar";
          tbar.style.cssText = "display:flex;gap:16px;border-bottom:1px solid #e5e7eb;margin-bottom:14px";
          const curTab = window.__compActiveTab || "list";
          const mkTab = (key, label) => `<button type="button" data-comp-tab="${key}" style="background:none;border:none;padding:8px 2px;cursor:pointer;font-weight:${curTab === key ? "700" : "500"};border-bottom:2px solid ${curTab === key ? "#111827" : "transparent"};color:${curTab === key ? "#111827" : "#6b7280"}">${label}</button>`;
          tbar.innerHTML = mkTab("list", `Danh sách ${rows.length}`) + mkTab("hold", `Ai đang giữ ${installs.length}`) + mkTab("rma", `Chờ sửa / RMA ${rmaCount}`) + mkTab("log", `Nhật ký ${logs.length}`);
          firstPanel.parentElement?.insertBefore(tbar, document.getElementById("comp-kpi-bar") || firstPanel);
          const applyCompTab = (tab) => {
            window.__compActiveTab = tab;
            tbar.querySelectorAll("[data-comp-tab]").forEach((b) => {
              const on = b.dataset.compTab === tab;
              b.style.fontWeight = on ? "700" : "500";
              b.style.borderBottomColor = on ? "#111827" : "transparent";
              b.style.color = on ? "#111827" : "#6b7280";
            });
            const kpiEl = document.getElementById("comp-kpi-bar");
            const tbEl = document.getElementById("comp-toolbar");
            if (kpiEl) kpiEl.style.display = tab === "list" ? "grid" : "none";
            if (tbEl) tbEl.style.display = tab === "list" ? "flex" : "none";
            if (firstPanel) firstPanel.style.display = tab === "list" ? "" : "none";
            if (secondPanel) secondPanel.style.display = tab === "hold" ? "" : "none";
            const rmaEl = document.getElementById("comp-rma-box");
          if (rmaEl) rmaEl.style.display = tab === "rma" ? "" : "none";
          const logEl = document.getElementById("comp-logs-box");
          if (logEl) logEl.style.display = tab === "log" ? "" : "none";
          };
          tbar.querySelectorAll("[data-comp-tab]").forEach((b) => { b.onclick = () => applyCompTab(b.dataset.compTab); });
          applyCompTab(curTab);
        }
      }
      const ACT_LBL = { in: "Nhập thêm", install: "Lắp vào TS", uninstall: "Tháo về kho" };
      const q = (document.getElementById("comp-search-input")?.value || "").trim().toLowerCase();
      const filteredLogs = q
        ? logs.filter((l) => [l.component_name, l.asset_tag, l.note, l.actor].some((v) => (v || "").toLowerCase().includes(q)))
        : logs;
      if (!document.getElementById("comp-search-bar")) {
        const bar = document.createElement("div");
        bar.id = "comp-search-bar";
        bar.style.cssText = "margin-bottom:12px;display:flex;gap:8px;align-items:center";
        bar.innerHTML = `<input id="comp-search-input" class="input" style="max-width:340px" placeholder="Tìm theo tên linh kiện, Serial, mã TS-...">`;
        const tbl2 = secondPanel?.querySelector("table");
        if (tbl2 && tbl2.parentElement) tbl2.parentElement.insertBefore(bar, tbl2);
        else logBox.parentElement?.insertBefore(bar, logBox);
        document.getElementById("comp-search-input").oninput = () => {
          document.querySelectorAll("table tbody").forEach((tb) => { if (!tb.closest("#comp-logs-box")) delete tb.dataset.real; });
          forceRealComponents();
          const secondPanel = tables[1]?.closest(".panel");
        const rmaCount = rows.reduce((s, r) => s + (Number(r.damaged_qty) || 0), 0);
        if (!document.getElementById("comp-tabs-bar")) {
          const tbar = document.createElement("div");
          tbar.id = "comp-tabs-bar";
          tbar.style.cssText = "display:flex;gap:16px;border-bottom:1px solid #e5e7eb;margin-bottom:14px";
          const curTab = window.__compActiveTab || "list";
          const mkTab = (key, label) => `<button type="button" data-comp-tab="${key}" style="background:none;border:none;padding:8px 2px;cursor:pointer;font-weight:${curTab === key ? "700" : "500"};border-bottom:2px solid ${curTab === key ? "#111827" : "transparent"};color:${curTab === key ? "#111827" : "#6b7280"}">${label}</button>`;
          tbar.innerHTML = mkTab("list", `Danh sách ${rows.length}`) + mkTab("hold", `Ai đang giữ ${installs.length}`) + mkTab("rma", `Chờ sửa / RMA ${rmaCount}`) + mkTab("log", `Nhật ký ${logs.length}`);
          firstPanel.parentElement?.insertBefore(tbar, document.getElementById("comp-kpi-bar") || firstPanel);
          const applyCompTab = (tab) => {
            window.__compActiveTab = tab;
            tbar.querySelectorAll("[data-comp-tab]").forEach((b) => {
              const on = b.dataset.compTab === tab;
              b.style.fontWeight = on ? "700" : "500";
              b.style.borderBottomColor = on ? "#111827" : "transparent";
              b.style.color = on ? "#111827" : "#6b7280";
            });
            const kpiEl = document.getElementById("comp-kpi-bar");
            const tbEl = document.getElementById("comp-toolbar");
            if (kpiEl) kpiEl.style.display = tab === "list" ? "grid" : "none";
            if (tbEl) tbEl.style.display = tab === "list" ? "flex" : "none";
            if (firstPanel) firstPanel.style.display = tab === "list" ? "" : "none";
            if (secondPanel) secondPanel.style.display = tab === "hold" ? "" : "none";
            const rmaEl = document.getElementById("comp-rma-box");
          if (rmaEl) rmaEl.style.display = tab === "rma" ? "" : "none";
          const logEl = document.getElementById("comp-logs-box");
          if (logEl) logEl.style.display = tab === "log" ? "" : "none";
          };
          tbar.querySelectorAll("[data-comp-tab]").forEach((b) => { b.onclick = () => applyCompTab(b.dataset.compTab); });
          applyCompTab(curTab);
        }
      };
        }
      const fmtCompTime = (iso) => {
        if (!iso) return "—";
        const sIso = /[zZ]|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
        const d = new Date(sIso);
        return isNaN(d.getTime()) ? String(iso).slice(0, 16).replace("T", " ") : d.toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false });
      };
      window.__printCompVoucher = (l) => {
        const w = window.open("", "_blank", "width=760,height=640");
        if (!w) return M.toast("Trình duyệt đang chặn popup in phiếu.");
        w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>Phiếu linh kiện</title>
          <style>body{font-family:Arial,sans-serif;padding:28px;color:#111}table{width:100%;border-collapse:collapse;margin:16px 0}td,th{border:1px solid #cbd5e1;padding:8px 10px;text-align:left}.sig{display:flex;justify-content:space-between;margin-top:36px;text-align:center}.sig div{width:42%}</style></head><body>
          <h2>PHIẾU BIẾN ĐỘNG LINH KIỆN</h2>
          <div>Loại: <b>${M.esc(ACT_LBL[l.action] || l.action)}</b> · Thời gian: <b>${M.esc(fmtCompTime(l.created_at))}</b></div>
          <table>
            <tr><th>Linh kiện</th><td>${M.esc(l.component_name || "—")}</td><th>Số lượng</th><td><b>${l.quantity}</b></td></tr>
            <tr><th>Tài sản</th><td>${M.esc(l.asset_tag || "—")}</td><th>Người thao tác</th><td>${M.esc(l.actor || "—")}</td></tr>
            <tr><th>Ghi chú</th><td colspan="3">${M.esc(l.note || "—")}</td></tr>
          </table>
          <div class="sig"><div><b>Người giao / Lập phiếu</b><br><br><br>....................</div><div><b>Người nhận / Xác nhận</b><br><br><br>....................</div></div>
          <script>window.onload=()=>window.print();<\/script></body></html>`);
        w.document.close();
      };
      logBox.innerHTML = M.panel({
        title: `Lịch sử lắp / tháo / nhập linh kiện (${filteredLogs.length})`,
        flush: true,
        actions: `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <input id="comp-log-q" class="input" style="min-width:220px" placeholder="Lọc theo linh kiện, mã TS, chứng từ, người thao tác...">
          <select id="comp-log-act" class="input" style="width:auto">
            <option value="">Tất cả</option>
            <option value="in">Nhập thêm</option>
            <option value="install">Lắp vào TS</option>
            <option value="uninstall">Tháo về kho</option>
            <option value="rma">RMA</option>
          </select>
          <button type="button" id="comp-log-csv" class="btn">Xuất CSV</button>
        </div>`,
        body: filteredLogs.length
          ? M.table({
              cols: [
                { h: "Thời điểm", r: (l) => M.esc(fmtCompTime(l.created_at)) },
                { h: "Loại", r: (l) => M.esc(ACT_LBL[l.action] || l.action) },
                { h: "Linh kiện", r: (l) => M.esc(l.component_name) },
                { h: "SL", r: (l) => l.quantity },
                { h: "Tài sản", r: (l) => M.esc(l.asset_tag || "—") },
                { h: "Người thao tác", r: (l) => M.esc(l.actor) },
                { h: "Ghi chú", r: (l) => M.esc(l.note || "—") },
                { h: "", r: (l) => `<button type="button" class="btn" onclick="window.__printCompVoucher && window.__printCompVoucher(${JSON.stringify(l).replace(/"/g, '&quot;')})">In phiếu</button>` },
              ],
              rows: filteredLogs,
              })
          : `<div class="empty">Chưa có lịch sử biến động linh kiện.</div>`,
        });
      const filterCompLogs = () => {
        const lq = (document.getElementById("comp-log-q")?.value || "").trim().toLowerCase();
        const la = document.getElementById("comp-log-act")?.value || "";
        const tb = logBox.querySelector("tbody");
        if (!tb) return;
        tb.querySelectorAll("tr").forEach((tr) => {
          const txt = (tr.textContent || "").toLowerCase();
          const actTxt = tr.children?.[1]?.textContent?.trim() || "";
          const okQ = !lq || txt.includes(lq);
          const okA = !la || (la === "rma" ? txt.includes("rma") : actTxt === (ACT_LBL[la] || la));
          tr.style.display = okQ && okA ? "" : "none";
        });
      };
      const lqEl = document.getElementById("comp-log-q");
      const laEl = document.getElementById("comp-log-act");
      const lCsvEl = document.getElementById("comp-log-csv");
      if (lqEl) lqEl.oninput = filterCompLogs;
      if (laEl) laEl.onchange = filterCompLogs;
      if (lCsvEl) {
        lCsvEl.onclick = () => {
          const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
          const hdr = ["Thời điểm", "Loại", "Linh kiện", "SL", "Tài sản", "Người thao tác", "Ghi chú"].map(escCsv).join(",");
          const vis = Array.from(logBox.querySelectorAll("tbody tr")).filter((tr) => tr.style.display !== "none" && tr.children.length >= 7);
          const body = vis.map((tr) => Array.from(tr.children).slice(0, 7).map((td) => escCsv(td.textContent.trim())).join(",")).join("\r\n");
          const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
          const u = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = u;
          a.download = "nhat-ky-linh-kien.csv";
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(u);
        };
      }
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      console.error("Components load error:", e);
    } finally {
      __compLoading = false;
    }
  }
  new MutationObserver(() => forceRealComponents()).observe(document.body, { childList: true, subtree: true });

  M.action("comp-install-real", async (el, id) => {
    const tr = el?.closest("tr");
    const compName = tr?.children?.[0]?.childNodes?.[0]?.textContent?.trim() || `Linh kiện #${id}`;
    const maxAvail = parseInt(tr?.children?.[1]?.textContent?.trim() || "0", 10) || 0;
    let assets = [];
    try {
      const [brokenRes, allRes] = await Promise.all([
        api("/api/assets?status=broken&limit=200").catch(() => []),
        api("/api/assets?limit=200").catch(() => []),
      ]);
      const toArr = (r) => (Array.isArray(r) ? r : r.items || []);
      const byId = new Map();
      [...toArr(brokenRes), ...toArr(allRes)].forEach((a) => {
        if (a && a.id != null) byId.set(a.id, a);
        });
      const statusOrder = { broken: 0, maintenance: 1, ready: 2, deployed: 3 };
      assets = Array.from(byId.values())
        .filter((a) => a.status !== "archived" && a.status !== "disposed")
        .sort((a, b) => (statusOrder[a.status] ?? 9) - (statusOrder[b.status] ?? 9));
    } catch (_) {}
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:460px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 8px">Lắp linh kiện vào tài sản</h3>
      <div class="small" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 10px;margin-bottom:12px">
        <b>${M.esc(compName)}</b> · Tồn khả dụng: <b>${maxAvail}</b>
      </div>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Tài sản đích *</label><select id="ci-asset" class="input" style="width:100%">${assets.map((a) => `<option value="${a.id}">${M.esc(a.asset_tag)} · ${M.esc(a.name)}</option>`).join("")}</select></div>
        <div><label class="small muted">Số lượng *${maxAvail > 0 ? ` (Tối đa: ${maxAvail})` : ""}</label><input id="ci-iqty" type="number" min="1"${maxAvail > 0 ? ` max="${maxAvail}"` : ""} value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Mã ticket / Ghi chú</label><input id="ci-inote" class="input" style="width:100%" placeholder="VD: Ticket #123 - Nâng cấp RAM"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ci-icancel" class="btn">Hủy</button>
        <button id="ci-isubmit" class="btn primary" style="background:#111827;color:#fff">Xác nhận lắp</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const onEsc = (e) => { if (e.key === "Escape") { wrap.remove(); document.removeEventListener("keydown", onEsc); } };
    document.addEventListener("keydown", onEsc);
    document.getElementById("ci-icancel").onclick = () => { wrap.remove(); document.removeEventListener("keydown", onEsc); };
    document.getElementById("ci-isubmit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const asset_id = Number(document.getElementById("ci-asset")?.value);
      const quantity = Number(document.getElementById("ci-iqty")?.value) || 0;
      const note = (document.getElementById("ci-inote")?.value || "").trim();
      if (!asset_id) return M.toast("Vui lòng chọn tài sản.");
      if (quantity <= 0 || (maxAvail > 0 && quantity > maxAvail)) return M.toast(`Số lượng lắp phải từ 1 đến ${maxAvail}.`);
      b.disabled = true;
      api(`/api/components/${id}/install`, { method: "POST", body: JSON.stringify({ asset_id, quantity, note }) })
        .then(() => {
          wrap.remove();
          document.removeEventListener("keydown", onEsc);
          M.toast("Đã lắp linh kiện vào tài sản.");
          document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real);
          forceRealComponents();
          })
        .catch((e) => M.toast(e.message))
        .finally(() => { b.disabled = false; });
    };
  });

  M.action("comp-uninstall-real", (el, id) => {
    const tr = el?.closest("tr");
    const assetTxt = tr?.children?.[0]?.textContent?.trim() || "";
    const compTxt = tr?.children?.[1]?.textContent?.trim() || "";
    const maxInst = parseInt(tr?.children?.[2]?.textContent?.trim() || "0", 10) || 0;
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:450px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 8px">Tháo linh kiện về kho</h3>
      <div class="small" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 10px;margin-bottom:12px">
        <div><b>${M.esc(compTxt)}</b></div>
        <div class="muted">${M.esc(assetTxt)}${maxInst > 0 ? ` · Đang lắp: <b>${maxInst}</b>` : ""}</div>
      </div>
      <div style="display:grid;gap:10px">
        <div>
          <label class="small muted">Tình trạng sau tháo *</label>
          <select id="cu-cond" class="input" style="width:100%">
            <option value="ok">Tốt (cộng lại tồn khả dụng)</option>
            <option value="damaged">Hỏng / Chờ sửa (cộng bể damaged_qty)</option>
            <option value="rma">Gửi RMA (cộng bể rma_qty)</option>
          </select>
        </div>
        <div><label class="small muted">Số lượng tháo (để trống = tháo hết${maxInst > 0 ? `, tối đa ${maxInst}` : ""})</label><input id="cu-qty" type="number" min="1"${maxInst > 0 ? ` max="${maxInst}"` : ""} class="input" style="width:100%" placeholder="Mặc định tháo hết"></div>
        <div><label class="small muted" id="cu-note-lbl">Ghi chú</label><input id="cu-note" class="input" style="width:100%" value="Tháo linh kiện về kho"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="cu-cancel" class="btn">Hủy</button>
        <button id="cu-submit" class="btn primary" style="background:#111827;color:#fff">Xác nhận tháo</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const onEsc = (e) => { if (e.key === "Escape") { wrap.remove(); document.removeEventListener("keydown", onEsc); } };
    document.addEventListener("keydown", onEsc);
    const condEl = document.getElementById("cu-cond");
    const noteLbl = document.getElementById("cu-note-lbl");
    const noteEl = document.getElementById("cu-note");
    if (condEl) {
      condEl.onchange = () => {
        const v = condEl.value;
        if (noteLbl) noteLbl.textContent = v === "ok" ? "Ghi chú" : "Lý do lỗi * (bắt buộc)";
        if (noteEl) noteEl.value = v === "ok" ? "Tháo linh kiện về kho" : "";
      };
    }
    document.getElementById("cu-cancel").onclick = () => { wrap.remove(); document.removeEventListener("keydown", onEsc); };
    document.getElementById("cu-submit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const qVal = document.getElementById("cu-qty")?.value;
      const quantity = qVal ? Number(qVal) : null;
      const condition = condEl?.value || "ok";
      const rawNote = (noteEl?.value || "").trim();
      if (quantity !== null && (quantity <= 0 || (maxInst > 0 && quantity > maxInst))) return M.toast(`Số lượng tháo phải từ 1 đến ${maxInst}.`);
      if (condition !== "ok" && !rawNote) return M.toast("Vui lòng nhập lý do lỗi.");
      const prefix = condition === "damaged" ? "[Hỏng / Chờ sửa] " : condition === "rma" ? "[Gửi RMA] " : "";
      b.disabled = true;
      api(`/api/components/installs/${id}/uninstall`, { method: "POST", body: JSON.stringify({ quantity, note: prefix + rawNote }) })
        .then(() => {
          wrap.remove();
          document.removeEventListener("keydown", onEsc);
          M.toast("Đã tháo linh kiện.");
          document.querySelectorAll("table tbody").forEach((tb) => { if (!tb.closest("#comp-logs-box")) delete tb.dataset.real; });
          forceRealComponents();
        })
        .catch((e) => M.toast(e.message))
        .finally(() => { b.disabled = false; });
    };
  });

  M.action("comp-restock-real", (el, id) => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:400px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Nhập thêm linh kiện</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Số lượng nhập *</label><input id="cr-rqty" type="number" min="1" value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Ghi chú / Nguồn nhập</label><input id="cr-rnote" class="input" style="width:100%" value="Nhập bổ sung kho"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="cr-rcancel" class="btn">Hủy</button>
        <button id="cr-rsubmit" class="btn primary">Xác nhận nhập</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("cr-rcancel").onclick = () => wrap.remove();
    document.getElementById("cr-rsubmit").onclick = () => {
      const quantity = Number(document.getElementById("cr-rqty")?.value) || 0;
      const note = (document.getElementById("cr-rnote")?.value || "").trim();
      if (quantity <= 0) return M.toast("Số lượng nhập phải lớn hơn 0.");
      api(`/api/components/${id}/restock`, { method: "POST", body: JSON.stringify({ quantity, note }) })
        .then(() => {
          wrap.remove();
          M.toast("Đã nhập thêm linh kiện.");
          document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real);
          forceRealComponents();
          })
        .catch((e) => M.toast(e.message));
    };
  });

  document.addEventListener("change", async (e) => {
    if (!location.hash.startsWith("#/import")) return;
    const input = e.target.closest('input[type="file"]');
    if (!input || !input.files?.length) return;
    const file = input.files[0];
    try {
      const b64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || "").split(",")[1] || "");
        rd.onerror = reject;
        rd.readAsDataURL(file);
        });
      const data = await api("/api/assets/import/preview", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: b64 }) });
      document.querySelectorAll("div, p, span").forEach((el) => {
        if (!el.querySelector(".panel, table") && (el.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
          el.textContent = `Đã chọn: ${data.filename} - ${data.total} dòng dữ liệu`;
          }
        });
      const panelTitle = Array.from(document.querySelectorAll(".panel-head, .panel h3, .panel .title")).find((el) => (el.textContent || "").toUpperCase().includes("XEM TRƯỚC"));
      if (panelTitle) panelTitle.textContent = `XEM TRƯỚC: ${data.total} DÒNG - ${data.valid_count} HỢP LỆ - ${data.error_count} LỖI`;
      const tbody = document.querySelector("table tbody");
      const thead = document.querySelector("table thead");
      if (thead) thead.innerHTML = `<tr><th>#</th><th>TÊN TÀI SẢN</th><th>SERIAL</th><th>GHI CHÚ</th><th>TRẠNG THÁI</th></tr>`;
      if (tbody) {
        tbody.innerHTML = data.rows.length
          ? data.rows.map((r) => `
              <tr data-emp-name="${M.esc(h.employee_name || "")}" data-emp-st="${M.esc(h.employee_status || "active")}" data-acc-name="${M.esc(typeof h.accessory_name === "string" ? h.accessory_name : (h.accessory_name?.name || ""))}" data-sku="${M.esc(h.sku || h.accessory_sku || "")}" data-batch="${M.esc(h.batch_code || h.lot_code || "")}" data-serial="${M.esc(h.serial_no || "")}">
                <td>${r.row_num}</td>
                <td>${M.esc(r.name || "—")}</td>
                <td>${M.esc(r.serial_number || "—")}</td>
                <td>${M.esc(r.notes || "—")}</td>
                <td>${r.status === "ok" ? `<span class="pill">Hợp lệ</span>` : `<span class="pill" style="background:#fce8e6;color:#a50e0e">Lỗi: ${M.esc(r.error)}</span>`}</td>
              </tr>`).join("")
          : `<tr><td colspan="5" class="empty">Tệp không có dòng dữ liệu nào.</td></tr>`;
        }
      document.querySelectorAll("button, a").forEach((b) => {
        if ((b.textContent || "").includes("dòng hợp lệ")) {
          b.textContent = `Nhập ${data.valid_count} dòng hợp lệ`;
          b.disabled = data.valid_count === 0;
          }
        });
      M.toast(`Đã đọc ${data.total} dòng từ ${data.filename}`);
    } catch (err) {
      M.toast(err.message === "Failed to fetch" ? "Không kết nối được tới server (kiểm tra uvicorn đang chạy)." : err.message);
    }
  });

  document.addEventListener("click", (e) => {
    if (!location.hash.startsWith("#/components")) return;
    const btn = e.target.closest("button, a");
    if (btn && (btn.textContent || "").includes("Khai báo linh kiện")) {
      e.preventDefault();
      e.stopPropagation();
      document.getElementById("ac-modal-overlay")?.remove();
      const wrap = document.createElement("div");
      wrap.id = "ac-modal-overlay";
      wrap.className = "modal-backdrop";
      wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
      wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
        <h3 style="margin:0 0 12px">Khai báo linh kiện</h3>
        <div style="display:grid;gap:10px">
          <div><label class="small muted">Tên linh kiện *</label><input id="cm-name" class="input" style="width:100%" placeholder="VD: RAM DDR4 16GB"></div>
          <div><label class="small muted">Loại</label><input id="cm-cat" class="input" style="width:100%" value="Linh kiện"></div>
          <div><label class="small muted">Serial (nếu có)</label><input id="cm-sn" class="input" style="width:100%"></div>
          <div><label class="small muted">Số lượng tồn *</label><input id="cm-qty" type="number" min="1" value="1" class="input" style="width:100%"></div>
        </div>
        <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
          <button id="cm-cancel" class="btn">Hủy</button>
          <button id="cm-submit" class="btn primary">Lưu linh kiện</button>
        </div>
      </div>`;
      document.body.appendChild(wrap);
      document.getElementById("cm-cancel").onclick = () => wrap.remove();
      document.getElementById("cm-submit").onclick = () => {
        const name = (document.getElementById("cm-name")?.value || "").trim();
        const category_name = (document.getElementById("cm-cat")?.value || "Linh kiện").trim();
        const serial_number = (document.getElementById("cm-sn")?.value || "").trim();
        const quantity = Number(document.getElementById("cm-qty")?.value) || 1;
        if (!name) return M.toast("Vui lòng nhập tên linh kiện.");
        api("/api/components", { method: "POST", body: JSON.stringify({ name, category_name, serial_number, quantity }) })
          .then(() => {
            wrap.remove();
            M.toast("Đã thêm linh kiện.");
            document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real);
            forceRealComponents();
            })
          .catch((err) => M.toast(err.message));
        };
      return;
    }
    if (e.target.closest(".tab, [role='tab'], button")) {
      setTimeout(forceRealComponents, 40);
    }
  }, true);

  // Đảm bảo #/accessories luôn render dữ liệu thật từ /api/accessories, /holdings, /logs
  let __accLoading = false;
  function formatAccessoryIdentity(item) {
    if (!item || typeof item !== "object") return "";
    const parts = [item.sku || item.code, item.batch_code || item.lot_code, item.serial_no || item.serial_number]
      .filter((v) => typeof v === "string" || typeof v === "number")
      .map((v) => String(v).trim())
      .filter(Boolean);
    return parts.join(" · ");
  }

  async function forceRealAccessories() {
    if (!location.hash.startsWith("#/accessories")) return;
    if (M.me && Array.isArray(M.me.permissions) && !M.me.permissions.includes("asset.view_all")) return;
    const visTable = Array.from(document.querySelectorAll("table")).find((t) => t.offsetParent !== null) || document.querySelector("table");
    const tbody = visTable?.querySelector("tbody");
    const theadText = (visTable?.querySelector("thead")?.textContent || "").toUpperCase();
    const mode = theadText.includes("THỜI ĐIỂM") ? "log" : theadText.includes("NHÂN VIÊN") ? "hold" : "list";
    if (!tbody || tbody.dataset.real === mode || __accLoading) return;
    __accLoading = true;
    try {
      const curTable = Array.from(document.querySelectorAll("table")).find((t) => t.offsetParent !== null) || document.querySelector("table");
      const curTbody = curTable?.querySelector("tbody");
      if (!curTbody) return;
      const panel = curTable.closest(".panel") || curTable.parentElement;
      curTable.style.tableLayout = "fixed";
      curTable.style.width = "100%";
      const thead = curTable.querySelector("thead");
      if (mode === "log" && thead) {
        thead.innerHTML = `<tr><th style="width:16%">THỜI ĐIỂM</th><th style="width:12%">LOẠI</th><th style="width:24%">PHỤ KIỆN</th><th style="width:8%">SL</th><th style="width:26%">NHÂN VIÊN / GHI CHÚ</th><th style="width:14%">NGƯỜI THAO TÁC</th></tr>`;
        } else if (mode === "hold" && thead) {
        thead.innerHTML = `<tr><th style="width:32%">NHÂN VIÊN</th><th style="width:38%">PHỤ KIỆN</th><th style="width:12%">SỐ LƯỢNG</th><th style="width:18%"></th></tr>`;
        } else if (thead) {
        thead.innerHTML = `<tr><th style="width:32%">PHỤ KIỆN</th><th style="width:10%">TỔNG</th><th style="width:10%">ĐANG CẤP</th><th style="width:14%">TỒN KHO</th><th style="width:34%"></th></tr>`;
        }
      if (mode === "log") {
        const logs = await api("/api/accessories/logs");
        curTbody.dataset.real = "log";
        const ACT = { issue: "Cấp phát", return: "Thu hồi", in: "Nhập thêm", adjust: "Điều chỉnh" };
        const ACT_STYLE = {
          issue: "background:#dbeafe;color:#1d4ed8",
          return: "background:#dcfce7;color:#166534",
          in: "background:#e0e7ff;color:#4338ca",
          adjust: "background:#fef3c7;color:#92400e",
          };
        if (panel && curTable.parentElement && !panel.querySelector("#acc-log-bar")) {
          const lbar = document.createElement("div");
          lbar.id = "acc-log-bar";
          lbar.style.cssText = "padding:10px 14px;border-bottom:1px solid #e5e7eb;display:flex;gap:8px;align-items:center";
          lbar.innerHTML = `<select id="acc-log-act" class="input" style="width:auto"><option value="">Tất cả thao tác</option><option value="issue">Cấp phát</option><option value="return">Thu hồi</option><option value="in">Nhập thêm</option><option value="adjust">Điều chỉnh</option></select>`;
          curTable.parentElement.insertBefore(lbar, curTable);
          document.getElementById("acc-log-act").onchange = (ev) => {
            const v = ev.target.value;
            curTbody.querySelectorAll("tr").forEach((tr) => {
              tr.style.display = !v || tr.dataset.act === v ? "" : "none";
              });
            };
          }
        curTbody.innerHTML = logs.length
          ? logs.map((l) => {
              const rawNote = String(l.note || "");
              const condBadge = rawNote.includes("Tốt")
                ? `<span style="display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;background:#dcfce7;color:#166534;margin-right:4px">Tốt</span>`
                : rawNote.includes("Hỏng")
                  ? `<span style="display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;background:#ffedd5;color:#c2410c;margin-right:4px">Hỏng</span>`
                  : rawNote.includes("Mất")
                    ? `<span style="display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;background:#fee2e2;color:#b91c1c;margin-right:4px">Mất</span>`
                    : "";
              const infoCell = [l.employee_name ? M.esc(l.employee_name) : "", rawNote ? `${condBadge}${M.esc(rawNote)}` : ""].filter(Boolean).join(" · ") || "—";
              return `
              <tr data-act="${M.esc(l.action || "")}">
                <td>${M.esc(fmtVN(l.created_at))}</td>
                <td><span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;${ACT_STYLE[l.action] || "background:#f3f4f6;color:#374151"};white-space:nowrap">${M.esc(ACT[l.action] || l.action)}</span></td>
                <td>${M.esc(typeof l.accessory_name === "string" ? l.accessory_name : (l.accessory_name?.name || ""))}${formatAccessoryIdentity(l) ? `<div class="muted small">${M.esc(formatAccessoryIdentity(l))}</div>` : ""}</td>
                <td><b>${l.quantity}</b></td>
                <td>${infoCell}</td>
                <td>${M.esc(l.actor)}</td>
              </tr>`; }).join("")
          : `<tr><td colspan="6" class="empty">Chưa có nhật ký phụ kiện.</td></tr>`;
        } else if (mode === "hold") {
        const [holds, users] = await Promise.all([
          api("/api/accessories/holdings"),
          api("/api/users").catch(() => []),
        ]);
        const empStatusMap = new Map();
        (Array.isArray(users) ? users : []).forEach((u) => {
          const st = u.employee_status || u.status || "";
          if (u.employee_id) empStatusMap.set("emp:" + String(u.employee_id).trim(), st);
          if (u.id) empStatusMap.set("usr:" + String(u.id).trim(), st);
          if (u.email) empStatusMap.set("email:" + String(u.email).trim().toLowerCase(), st);
          if (u.full_name) empStatusMap.set("name:" + String(u.full_name).trim().toLowerCase(), st);
          });
        const renderEmpBadge = (h) => {
          const raw = h.employee_status
            || empStatusMap.get("emp:" + String(h.employee_id || "").trim())
            || empStatusMap.get("usr:" + String(h.user_id || "").trim())
            || empStatusMap.get("email:" + String(h.employee_email || h.email || "").trim().toLowerCase())
            || empStatusMap.get("name:" + String(h.employee_name || "").trim().toLowerCase())
            || "active";
          const st = String(raw).trim().toLowerCase();
          if (["offboarding", "leaving", "sắp nghỉ"].includes(st)) {
            return ` <span class="pill warn" style="margin-left:6px;background:#fef3c7;color:#92400e">Sắp nghỉ</span>`;
            }
          if (["thôi việc", "resigned", "inactive", "left", "terminated", "đã nghỉ việc", "nghỉ việc"].includes(st)) {
            return ` <span class="pill bad" style="margin-left:6px;background:#fee2e2;color:#991b1b">Đã nghỉ việc</span>`;
            }
          return "";
          };
        curTbody.dataset.real = "hold";
        const panel = curTable.closest(".panel") || curTable.parentElement;
        if (panel && !panel.querySelector("#acc-hold-bar")) {
          const bar = document.createElement("div");
          bar.id = "acc-hold-bar";
          bar.style.cssText = "padding:10px 14px;border-bottom:1px solid #e5e7eb;display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap";
          bar.innerHTML = `<div style="display:flex;gap:8px;flex-wrap:wrap;flex:1">
              <input id="acc-hold-q" class="input" style="min-width:200px;max-width:300px" placeholder="Tìm theo nhân viên hoặc phụ kiện...">
              <select id="acc-hold-emp-st" class="input" style="width:auto">
                <option value="">Tất cả trạng thái NV</option>
                <option value="leaving">Sắp nghỉ</option>
                <option value="resigned">Đã nghỉ việc</option>
              </select>
            </div>
            <button type="button" id="acc-hold-csv" class="btn">Xuất CSV</button>`;
          if (curTable.parentElement) curTable.parentElement.insertBefore(bar, curTable);
          const filterHoldRows = () => {
            const q = (document.getElementById("acc-hold-q")?.value || "").trim().toLowerCase();
            const st = document.getElementById("acc-hold-emp-st")?.value || "";
            curTbody.querySelectorAll("tr").forEach((tr) => {
              const txt = (tr.textContent || "").toLowerCase();
              const okQ = !q || txt.includes(q);
              const okSt = !st || (st === "leaving" && txt.includes("sắp nghỉ")) || (st === "resigned" && txt.includes("đã nghỉ việc"));
              tr.style.display = okQ && okSt ? "" : "none";
              });
            };
          document.getElementById("acc-hold-q").oninput = filterHoldRows;
          document.getElementById("acc-hold-emp-st").onchange = filterHoldRows;
          document.getElementById("acc-hold-csv").onclick = () => {
            const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
            const hdr = ["Nhân viên", "Trạng thái NV", "Phụ kiện", "SKU", "Mã lô", "Serial", "Số lượng"].map(escCsv).join(",");
            const visRows = Array.from(curTbody.querySelectorAll("tr")).filter((tr) => tr.style.display !== "none" && tr.children.length >= 3);
            const mapEmpStVi = (st) => {
              const s = String(st || "").toLowerCase();
              if (s === "leaving_soon" || s === "pending_offboard" || s.includes("sắp nghỉ")) return "Sắp nghỉ";
              if (s === "resigned" || s === "inactive" || s.includes("nghỉ")) return "Đã nghỉ việc";
              if (!s || s === "active") return "Đang làm việc";
              return st;
              };
            const body = visRows.map((tr) => [
              tr.dataset.empName || tr.children[0].textContent.trim(),
              mapEmpStVi(tr.dataset.empSt),
              tr.dataset.accName || tr.children[1]?.querySelector(".acc-name")?.textContent?.trim() || "",
              tr.dataset.sku || "",
              tr.dataset.batch || "",
              tr.dataset.serial || "",
              tr.children[2].textContent.trim(),
            ].map(escCsv).join(",")).join("\r\n");
            const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "phu-kien-dang-giu.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
            };
          }
        curTbody.innerHTML = holds.length
          ? holds.map((h) => `
                <tr>
                <td>${M.esc(h.employee_name)}${renderEmpBadge(h)}</td>
                <td><div class="acc-name">${M.esc(typeof h.accessory_name === "string" ? h.accessory_name : (h.accessory_name?.name || ""))}</div>${formatAccessoryIdentity(h) ? `<div class="muted small acc-meta">${M.esc(formatAccessoryIdentity(h))}</div>` : ""}</td>
                <td>${h.quantity}</td>
                <td>${M.btn("Thu hồi", { act: "acc-return-real", arg: h.id })}</td>
              </tr>`).join("")
          : `<tr><td colspan="4" class="empty">Chưa có nhân viên nào đang giữ phụ kiện.</td></tr>`;
        } else {
        const rows = await api("/api/accessories");
        curTbody.dataset.real = "list";
        const totalSku = rows.length;
        const totalQty = rows.reduce((s, r) => s + (Number(r.total_qty) || 0), 0);
        const availQty = rows.reduce((s, r) => s + (Number(r.available_qty) || 0), 0);
        const issuedQty = totalQty - availQty;
        const lowCount = rows.filter((r) => (Number(r.available_qty) || 0) <= 5).length;
        if (panel && panel.parentElement) {
          let kpi = panel.parentElement.querySelector("#acc-kpi-row");
          if (!kpi) {
            kpi = document.createElement("div");
            kpi.id = "acc-kpi-row";
            kpi.style.cssText = "display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:12px";
            panel.parentElement.insertBefore(kpi, panel);
            }
          kpi.innerHTML = `
            <div class="panel" style="padding:10px 14px"><div class="small muted">Tổng mã phụ kiện</div><div style="font-size:18px;font-weight:700">${totalSku}</div></div>
            <div class="panel" style="padding:10px 14px"><div class="small muted">Tổng số lượng</div><div style="font-size:18px;font-weight:700">${totalQty}</div></div>
            <div class="panel" style="padding:10px 14px"><div class="small muted">Đang cấp</div><div style="font-size:18px;font-weight:700;color:#2563eb">${issuedQty}</div></div>
            <div class="panel" style="padding:10px 14px"><div class="small muted">Tồn kho</div><div style="font-size:18px;font-weight:700;color:#16a34a">${availQty} ${lowCount > 0 ? `<span class="small" style="color:#dc2626;font-weight:600">(${lowCount} sắp hết)</span>` : ""}</div></div>`;
          }
        const renderAccRows = (list) =>
          list.length
            ? list.map((r) => {
                const avail = Number(r.available_qty) || 0;
                const stockBadge = avail === 0
                  ? `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#fee2e2;color:#b91c1c;white-space:nowrap">Hết hàng</span>`
                  : avail <= 5
                    ? `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#fef3c7;color:#92400e;white-space:nowrap">${avail} (Sắp hết)</span>`
                    : `<span style="font-weight:600;color:#166534">${avail}</span>`;
                const issued = (Number(r.total_qty) || 0) - avail;
                const pct = r.total_qty > 0 ? Math.round((issued / r.total_qty) * 100) : 0;
                const subMeta = [r.sku || r.code, r.location_name || "Kho tổng", `Ngưỡng: ${r.min_qty ?? 5}`].filter(Boolean).join(" · ");
                return `
                <tr>
                  <td><div style="font-weight:500">${M.esc(r.name)}</div><div class="muted small">${M.esc(subMeta)}</div></td>
                  <td>${r.total_qty}</td>
                  <td>
                    <div style="display:flex;align-items:center;gap:6px">
                      <span>${issued} <span class="muted small">(${pct}%)</span></span>
                      <div style="width:48px;height:5px;background:#e5e7eb;border-radius:999px;overflow:hidden"><div style="width:${pct}%;height:100%;background:#2563eb"></div></div>
                    </div>
                  </td>
                  <td>${stockBadge}</td>
                  <td><div class="row" style="gap:6px;flex-wrap:nowrap;white-space:nowrap">${avail > 0 ? M.btn("Cấp", { act: "acc-issue-real", arg: r.id, primary: true }) : ""}${M.btn("Nhập thêm", { act: "acc-in-real", arg: r.id })}${M.btn("Điều chỉnh", { act: "acc-adj-real", arg: r.id })}</div></td>
                </tr>`;
                }).join("")
            : `<tr><td colspan="5" class="empty">Chưa có phụ kiện nào.</td></tr>`;
        if (panel && curTable.parentElement && !panel.querySelector("#acc-filter-bar")) {
          panel.querySelectorAll("input[placeholder*='Tìm']:not(#acc-q)").forEach((el) => {
            const box = el.closest(".toolbar, .search-box, .row") || el.parentElement;
            if (box && !box.contains(curTable)) box.style.display = "none";
            else el.style.display = "none";
            });
          const cats = Array.from(new Set(rows.map((r) => r.category_name || "Phụ kiện")));
          const fbar = document.createElement("div");
          fbar.id = "acc-filter-bar";
          fbar.style.cssText = "padding:10px 14px;border-bottom:1px solid #e5e7eb;display:flex;gap:8px;align-items:center;flex-wrap:wrap";
          fbar.innerHTML = `
            <input id="acc-q" class="input" style="min-width:200px;flex:1;max-width:280px" placeholder="Tìm tên phụ kiện...">
            <select id="acc-cat" class="input" style="width:auto"><option value="">Tất cả loại</option>${cats.map((c) => `<option value="${M.esc(c)}">${M.esc(c)}</option>`).join("")}</select>
            <button type="button" id="acc-low-btn" class="btn">Sắp hết tồn (${lowCount})</button>
            <button type="button" id="acc-list-csv" class="btn">Xuất CSV</button>`;
          if (curTable.parentElement) curTable.parentElement.insertBefore(fbar, curTable);
          let lowOnly = false;
          const applyAccFilter = () => {
            const q = (document.getElementById("acc-q")?.value || "").trim().toLowerCase();
            const cat = document.getElementById("acc-cat")?.value || "";
            const filtered = rows.filter((r) => {
              if (lowOnly && (Number(r.available_qty) || 0) > 5) return false;
              if (cat && (r.category_name || "Phụ kiện") !== cat) return false;
              if (q && !`${r.name || ""} ${r.sku || ""} ${r.code || ""}`.toLowerCase().includes(q)) return false;
              return true;
              });
            curTbody.innerHTML = renderAccRows(filtered);
            };
          document.getElementById("acc-q").oninput = applyAccFilter;
          document.getElementById("acc-cat").onchange = applyAccFilter;
          document.getElementById("acc-low-btn").onclick = (ev) => {
            lowOnly = !lowOnly;
            ev.currentTarget.classList.toggle("primary", lowOnly);
            applyAccFilter();
            };
          document.getElementById("acc-list-csv").onclick = () => {
            const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
            const hdr = ["Phụ kiện", "Loại", "Tổng", "Đang cấp", "Tồn kho"].map(escCsv).join(",");
            const body = rows.map((r) => [r.name, r.category_name || "Phụ kiện", r.total_qty, (Number(r.total_qty) || 0) - (Number(r.available_qty) || 0), r.available_qty].map(escCsv).join(",")).join("\r\n");
            const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
            const u = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = u;
            a.download = "danh-sach-phu-kien.csv";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(u);
            };
          }
        curTbody.innerHTML = renderAccRows(rows);
        }
      const [accsCount, holdsCount] = await Promise.all([
        api("/api/accessories").then((r) => r.length).catch(() => null),
        api("/api/accessories/holdings").then((r) => r.length).catch(() => null),
      ]);
      document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
        const txt = t.textContent || "";
        if (accsCount !== null && txt.includes("Danh sách")) t.textContent = `Danh sách ${accsCount}`;
        if (holdsCount !== null && txt.includes("Ai đang giữ")) t.textContent = `Ai đang giữ ${holdsCount}`;
        });
    } catch (e) {
      console.error("Accessories load error:", e);
    } finally {
      __accLoading = false;
    }
  }
  new MutationObserver(() => forceRealAccessories()).observe(document.body, { childList: true, subtree: true });
  window.addEventListener("hashchange", () => setTimeout(forceRealAccessories, 0));

  M.action("acc-issue-real", async (el, id) => {
    const tr = el?.closest("tr");
    const accName = tr?.children?.[0]?.querySelector("div")?.textContent?.trim() || `Phụ kiện #${id}`;
    const accSub = tr?.children?.[0]?.querySelector(".muted")?.textContent?.trim() || "";
    const accAvail = tr?.children?.[3]?.textContent?.trim() || "";
    let emps = [];
    try { emps = await api("/api/employees"); } catch (_) {}
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:450px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 8px">Cấp phát phụ kiện</h3>
      <div class="small" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 10px;margin-bottom:12px">
        <div style="font-weight:600">${M.esc(accName)}</div>
        <div class="muted">${M.esc(accSub)}${accAvail ? ` · Khả dụng: <b>${M.esc(accAvail)}</b>` : ""}</div>
      </div>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Nhân viên nhận *</label><select id="ai-emp" class="input" style="width:100%">${(emps || []).map((e) => `<option value="${e.id}">${M.esc(e.full_name)}</option>`).join("")}</select></div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div><label class="small muted">Mã lô (Batch/Lot)</label><input id="ai-batch" class="input" style="width:100%" placeholder="Tùy chọn"></div>
          <div><label class="small muted">Serial (tùy chọn)</label><input id="ai-serial" class="input" style="width:100%" placeholder="Nếu có"></div>
        </div>
        <div><label class="small muted">Số lượng *</label><input id="ai-qty" type="number" min="1" value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Ghi chú</label><input id="ai-note" class="input" style="width:100%" value="Cấp phát phụ kiện"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ai-cancel" class="btn">Hủy</button>
        <button id="ai-submit" class="btn primary">Xác nhận cấp</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("ai-cancel").onclick = () => wrap.remove();
    document.getElementById("ai-submit").onclick = (ev) => {
      const submitBtn = ev.currentTarget;
      const employee_id = Number(document.getElementById("ai-emp")?.value);
      const quantity = Number(document.getElementById("ai-qty")?.value) || 1;
      const batch_code = (document.getElementById("ai-batch")?.value || "").trim();
      const serial_no = (document.getElementById("ai-serial")?.value || "").trim();
      const note = (document.getElementById("ai-note")?.value || "").trim();
      submitBtn.disabled = true;
      api(`/api/accessories/${id}/issue`, { method: "POST", body: JSON.stringify({ employee_id, quantity, batch_code, lot_code: batch_code, serial_no, note }) })
        .then(() => { wrap.remove(); M.toast("Đã cấp phát phụ kiện."); document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real); forceRealAccessories(); })
        .catch((e) => M.toast(e.message))
        .finally(() => { submitBtn.disabled = false; });
    };
  });

  M.action("acc-return-real", (el, id) => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:400px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Thu hồi phụ kiện</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Số lượng thu hồi (để trống = thu hết)</label><input id="ar-qty" type="number" min="1" class="input" style="width:100%" placeholder="Mặc định thu hết"></div>
        <div>
          <label class="small muted">Tình trạng</label>
          <div style="display:grid;gap:6px;margin-top:4px">
            <label style="display:flex;align-items:center;gap:6px"><input type="radio" name="ar-cond" value="ok" checked> Tốt (nhập lại kho)</label>
            <label style="display:flex;align-items:center;gap:6px"><input type="radio" name="ar-cond" value="broken"> Hỏng (không nhập lại kho)</label>
            <label style="display:flex;align-items:center;gap:6px"><input type="radio" name="ar-cond" value="lost"> Mất (giảm tổng tồn)</label>
          </div>
        </div>
        <div><label class="small muted">Ghi chú / Xác nhận</label><input id="ar-note" class="input" style="width:100%" placeholder="Ghi chú tình trạng khi thu hồi..."></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ar-cancel" class="btn">Hủy</button>
        <button id="ar-submit" class="btn primary">Xác nhận thu hồi</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("ar-cancel").onclick = () => wrap.remove();
    document.getElementById("ar-submit").onclick = (ev) => {
      const submitBtn = ev.currentTarget;
      const qVal = document.getElementById("ar-qty")?.value;
      const quantity = qVal ? Number(qVal) : null;
      const condition = wrap.querySelector('input[name="ar-cond"]:checked')?.value || "ok";
      const note = (document.getElementById("ar-note")?.value || "").trim();
      const msg = condition === "ok" ? "Đã thu hồi phụ kiện về kho." : condition === "broken" ? "Đã ghi nhận thu hồi phụ kiện hỏng." : "Đã ghi nhận phụ kiện bị mất.";
      submitBtn.disabled = true;
      api(`/api/accessories/holdings/${id}/return`, { method: "POST", body: JSON.stringify({ quantity, condition, note }) })
        .then(() => { wrap.remove(); M.toast(msg); document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real); forceRealAccessories(); })
        .catch((e) => M.toast(e.message))
        .finally(() => { submitBtn.disabled = false; });
    };
  });

  M.action("acc-in-real", (el, id) => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:400px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Nhập thêm phụ kiện</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Số lượng nhập *</label><input id="ai2-qty" type="number" min="1" value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Ghi chú / Mã ticket</label><input id="ai2-note" class="input" style="width:100%" value="Nhập thêm kho"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="ai2-cancel" class="btn">Hủy</button>
        <button id="ai2-submit" class="btn primary">Xác nhận nhập</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    document.getElementById("ai2-cancel").onclick = () => wrap.remove();
    document.getElementById("ai2-submit").onclick = () => {
      const qty = Number(document.getElementById("ai2-qty")?.value);
      const note = (document.getElementById("ai2-note")?.value || "").trim();
      if (!qty || qty <= 0) return M.toast("Số lượng nhập phải lớn hơn 0.");
      api(`/api/accessories/${id}/adjust`, { method: "POST", body: JSON.stringify({ action: "in", quantity: qty, note }) })
        .then(() => { wrap.remove(); M.toast("Đã nhập thêm phụ kiện."); document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real); forceRealAccessories(); })
        .catch((e) => M.toast(e.message));
    };
  });

  M.action("acc-adj-real", (el, id) => {
    const tr = el?.closest("tr");
    const oldTotal = Number(tr?.children?.[1]?.textContent?.trim()) || 0;
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Điều chỉnh tồn kho phụ kiện</h3>
      <div style="display:grid;gap:10px">
        <div>
          <label class="small muted">Tổng số lượng mới * <span id="aa-diff" class="mono" style="margin-left:6px;color:#2563eb">(${oldTotal} → ${oldTotal})</span></label>
          <input id="aa-qty" type="number" min="0" value="${oldTotal}" class="input" style="width:100%">
        </div>
        <div>
          <label class="small muted">Lý do điều chỉnh *</label>
          <select id="aa-reason" class="input" style="width:100%">
            <option value="Kiểm kê lệch">Kiểm kê lệch</option>
            <option value="Hỏng">Hỏng</option>
            <option value="Mất">Mất</option>
            <option value="Nhập nhầm">Nhập nhầm</option>
          </select>
        </div>
        <div><label class="small muted">Ghi chú chi tiết</label><input id="aa-note" class="input" style="width:100%" placeholder="Không bắt buộc"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="aa-cancel" class="btn">Hủy</button>
        <button id="aa-submit" class="btn primary">Xác nhận</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const qtyEl = document.getElementById("aa-qty");
    const diffEl = document.getElementById("aa-diff");
    if (qtyEl && diffEl) {
      qtyEl.oninput = () => { diffEl.textContent = `(${oldTotal} → ${Number(qtyEl.value) || 0})`; };
    }
    document.getElementById("aa-cancel").onclick = () => wrap.remove();
    document.getElementById("aa-submit").onclick = () => {
      const qty = Number(qtyEl?.value);
      const reason = document.getElementById("aa-reason")?.value || "";
      const detail = (document.getElementById("aa-note")?.value || "").trim();
      if (isNaN(qty) || qty < 0) return M.toast("Số lượng không hợp lệ.");
      if (!reason) return M.toast("Vui lòng chọn lý do điều chỉnh.");
      const note = detail ? `${reason}: ${detail}` : reason;
      api(`/api/accessories/${id}/adjust`, { method: "POST", body: JSON.stringify({ action: "adjust", quantity: qty, note }) })
        .then(() => { wrap.remove(); M.toast("Đã điều chỉnh tồn kho."); document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real); forceRealAccessories(); })
        .catch((e) => M.toast(e.message));
    };
  });

  document.addEventListener("change", async (e) => {
    if (!location.hash.startsWith("#/import")) return;
    const input = e.target.closest('input[type="file"]');
    if (!input || !input.files?.length) return;
    const file = input.files[0];
    try {
      const b64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || "").split(",")[1] || "");
        rd.onerror = reject;
        rd.readAsDataURL(file);
        });
      const data = await api("/api/assets/import/preview", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: b64 }) });
      document.querySelectorAll("div, p, span").forEach((el) => {
        if (!el.querySelector(".panel, table") && (el.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
          el.textContent = `Đã chọn: ${data.filename} - ${data.total} dòng dữ liệu`;
          }
        });
      const panelTitle = Array.from(document.querySelectorAll(".panel-head, .panel h3, .panel .title")).find((el) => (el.textContent || "").toUpperCase().includes("XEM TRƯỚC"));
      if (panelTitle) panelTitle.textContent = `XEM TRƯỚC: ${data.total} DÒNG - ${data.valid_count} HỢP LỆ - ${data.error_count} LỖI`;
      const tbody = document.querySelector("table tbody");
      const thead = document.querySelector("table thead");
      if (thead) thead.innerHTML = `<tr><th>#</th><th>TÊN TÀI SẢN</th><th>SERIAL</th><th>GHI CHÚ</th><th>TRẠNG THÁI</th></tr>`;
      if (tbody) {
        tbody.innerHTML = data.rows.length
          ? data.rows.map((r) => `
                <tr>
                <td>${r.row_num}</td>
                <td>${M.esc(r.name || "—")}</td>
                <td>${M.esc(r.serial_number || "—")}</td>
                <td>${M.esc(r.notes || "—")}</td>
                <td>${r.status === "ok" ? `<span class="pill">Hợp lệ</span>` : `<span class="pill" style="background:#fce8e6;color:#a50e0e">Lỗi: ${M.esc(r.error)}</span>`}</td>
              </tr>`).join("")
          : `<tr><td colspan="5" class="empty">Tệp không có dòng dữ liệu nào.</td></tr>`;
        }
      document.querySelectorAll("button, a").forEach((b) => {
        if ((b.textContent || "").includes("dòng hợp lệ")) {
          b.textContent = `Nhập ${data.valid_count} dòng hợp lệ`;
          b.disabled = data.valid_count === 0;
          }
        });
      M.toast(`Đã đọc ${data.total} dòng từ ${data.filename}`);
    } catch (err) {
      M.toast(err.message === "Failed to fetch" ? "Không kết nối được tới server (kiểm tra uvicorn đang chạy)." : err.message);
    }
  });

  document.addEventListener("click", (e) => {
    if (!location.hash.startsWith("#/accessories")) return;
    const btn = e.target.closest("button, a");
    if (btn && (btn.textContent || "").includes("Khai báo phụ kiện")) {
      e.preventDefault();
      e.stopPropagation();
      document.getElementById("ac-modal-overlay")?.remove();
      const wrap = document.createElement("div");
      wrap.id = "ac-modal-overlay";
      wrap.className = "modal-backdrop";
      wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
      wrap.innerHTML = `<div class="modal-card panel" style="width:460px;max-width:94vw;padding:18px">
        <h3 style="margin:0 0 12px">Khai báo phụ kiện</h3>
        <div style="display:grid;gap:10px">
          <div><label class="small muted">Tên phụ kiện *</label><input id="an-name" class="input" style="width:100%" placeholder="VD: Chuột không dây Logitech"></div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
            <div><label class="small muted">Mã phụ kiện (SKU)</label><input id="an-sku" class="input" style="width:100%" placeholder="VD: PK-CHUOT-01"></div>
            <div><label class="small muted">Danh mục</label><select id="an-cat" class="input" style="width:100%"><option value="Phụ kiện">Phụ kiện</option><option value="Chuột">Chuột</option><option value="Bàn phím">Bàn phím</option><option value="Tai nghe">Tai nghe</option><option value="Cáp / Sạc">Cáp / Sạc</option><option value="Dock / Hub">Dock / Hub</option><option value="Khác">Khác</option></select></div>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
            <div><label class="small muted">Mã lô (Batch/Lot)</label><input id="an-batch" class="input" style="width:100%" placeholder="VD: LOT-2026-01"></div>
            <div><label class="small muted">Serial (tùy chọn)</label><input id="an-serial" class="input" style="width:100%" placeholder="Nếu có"></div>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px">
            <div><label class="small muted">Số lượng ban đầu *</label><input id="an-qty" type="number" min="0" value="10" class="input" style="width:100%"></div>
            <div><label class="small muted">Ngưỡng tối thiểu</label><input id="an-min" type="number" min="0" value="5" class="input" style="width:100%"></div>
            <div><label class="small muted">Đơn vị tính</label><input id="an-unit" class="input" style="width:100%" value="Cái"></div>
          </div>
          <div><label class="small muted">Ghi chú</label><input id="an-note" class="input" style="width:100%" placeholder="Không bắt buộc"></div>
        </div>
        <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
          <button id="an-cancel" class="btn">Hủy</button>
          <button id="an-submit" class="btn primary">Lưu phụ kiện</button>
        </div>
      </div>`;
      document.body.appendChild(wrap);
      document.getElementById("an-cancel").onclick = () => wrap.remove();
      document.getElementById("an-submit").onclick = (ev) => {
        const submitBtn = ev.currentTarget;
        const name = (document.getElementById("an-name")?.value || "").trim();
        const sku = (document.getElementById("an-sku")?.value || "").trim();
        const category_name = (document.getElementById("an-cat")?.value || "Phụ kiện").trim();
        const batch_code = (document.getElementById("an-batch")?.value || "").trim();
        const serial_no = (document.getElementById("an-serial")?.value || "").trim();
        const quantity = Number(document.getElementById("an-qty")?.value) || 0;
        const min_stock = Number(document.getElementById("an-min")?.value) || 5;
        const unit = (document.getElementById("an-unit")?.value || "Cái").trim();
        const note = (document.getElementById("an-note")?.value || "").trim();
        if (!name) return M.toast("Vui lòng nhập tên phụ kiện.");
        submitBtn.disabled = true;
        api("/api/accessories", { method: "POST", body: JSON.stringify({ name, sku, category_name, batch_code, lot_code: batch_code, serial_no, quantity, min_stock, threshold: min_stock, unit, note }) })
          .then(() => { wrap.remove(); M.toast("Đã thêm phụ kiện."); document.querySelectorAll("table tbody").forEach((tb) => delete tb.dataset.real); forceRealAccessories(); })
          .catch((err) => M.toast(err.message))
          .finally(() => { submitBtn.disabled = false; });
        };
      return;
    }
    if (e.target.closest(".tab, [role='tab'], button")) {
      setTimeout(forceRealAccessories, 40);
    }
  }, true);
  document.addEventListener("change", async (e) => {
    if (!location.hash.startsWith("#/import")) return;
    const input = e.target.closest('input[type="file"]');
    if (!input || !input.files?.length) return;
    const file = input.files[0];
    try {
      const b64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || "").split(",")[1] || "");
        rd.onerror = reject;
        rd.readAsDataURL(file);
        });
      const data = await api("/api/assets/import/preview", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: b64 }) });
      document.querySelectorAll("div, p, span").forEach((el) => {
        if (!el.querySelector(".panel, table") && (el.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
          el.textContent = `Đã chọn: ${data.filename} - ${data.total} dòng dữ liệu`;
          }
        });
      const panelTitle = Array.from(document.querySelectorAll(".panel-head, .panel h3, .panel .title")).find((el) => (el.textContent || "").toUpperCase().includes("XEM TRƯỚC"));
      if (panelTitle) panelTitle.textContent = `XEM TRƯỚC: ${data.total} DÒNG - ${data.valid_count} HỢP LỆ - ${data.error_count} LỖI`;
      const tbody = document.querySelector("table tbody");
      const thead = document.querySelector("table thead");
      if (thead) thead.innerHTML = `<tr><th>#</th><th>TÊN TÀI SẢN</th><th>SERIAL</th><th>GHI CHÚ</th><th>TRẠNG THÁI</th></tr>`;
      if (tbody) {
        tbody.innerHTML = data.rows.length
          ? data.rows.map((r) => `
                <tr>
                <td>${r.row_num}</td>
                <td>${M.esc(r.name || "—")}</td>
                <td>${M.esc(r.serial_number || "—")}</td>
                <td>${M.esc(r.notes || "—")}</td>
                <td>${r.status === "ok" ? `<span class="pill">Hợp lệ</span>` : `<span class="pill" style="background:#fce8e6;color:#a50e0e">Lỗi: ${M.esc(r.error)}</span>`}</td>
              </tr>`).join("")
          : `<tr><td colspan="5" class="empty">Tệp không có dòng dữ liệu nào.</td></tr>`;
        }
      document.querySelectorAll("button, a").forEach((b) => {
        if ((b.textContent || "").includes("dòng hợp lệ")) {
          b.textContent = `Nhập ${data.valid_count} dòng hợp lệ`;
          b.disabled = data.valid_count === 0;
          }
        });
      M.toast(`Đã đọc ${data.total} dòng từ ${data.filename}`);
    } catch (err) {
      M.toast(err.message === "Failed to fetch" ? "Không kết nối được tới server (kiểm tra uvicorn đang chạy)." : err.message);
    }
  });

  document.addEventListener("click", (e) => {
    if (!location.hash.startsWith("#/import")) return;
    const btn = e.target.closest("button, a");
    if (!btn) return;
    const txt = (btn.textContent || "").trim();
    if (txt.includes("dòng hợp lệ")) {
      e.preventDefault();
      e.stopPropagation();
      const ths = Array.from(document.querySelectorAll("table thead th")).map((th) => (th.textContent || "").toUpperCase());
      const nameIdx = ths.findIndex((h) => h.includes("TÊN"));
      const snIdx = ths.findIndex((h) => h.includes("SERIAL"));
      const trs = Array.from(document.querySelectorAll("table tbody tr"));
      const validRows = [];
      trs.forEach((tr) => {
        const rowTxt = (tr.textContent || "").toLowerCase();
        if (rowTxt.includes("hợp lệ") && !rowTxt.includes("lỗi")) {
          const tds = tr.querySelectorAll("td");
          const name = (tds[nameIdx >= 0 ? nameIdx : 1]?.textContent || tds[0]?.textContent || "").trim();
          const serial_number = (snIdx >= 0 ? (tds[snIdx]?.textContent || "") : "").trim();
          if (name) validRows.push({ name, serial_number: (serial_number === "—" || serial_number === "-") ? "" : serial_number, notes: "Nhập từ tệp" });
          }
        });
      if (!validRows.length) return M.toast("Không tìm thấy dòng hợp lệ để nhập.");
      btn.disabled = true;
      api("/api/assets/import", { method: "POST", body: JSON.stringify({ rows: validRows }) })
        .then((res) => { M.toast(`Đã nhập ${res.created_count} tài sản mới vào MySQL.`); M.go("assets"); })
        .catch((err) => { btn.disabled = false; M.toast(err.message); });
    } else if (txt.includes("Tải danh sách dòng lỗi")) {
      e.preventDefault();
      e.stopPropagation();
      const ths = Array.from(document.querySelectorAll("table thead th")).map((th) => `"${(th.textContent || "").trim().replace(/"/g, '""')}"`);
      const trs = Array.from(document.querySelectorAll("table tbody tr"));
      const lines = [["\"Dong\"", ...ths].join(",")];
      trs.forEach((tr, idx) => {
        if ((tr.textContent || "").toLowerCase().includes("lỗi")) {
          const cols = Array.from(tr.querySelectorAll("td")).map((td) => `"${(td.textContent || "").replace(/\s+/g, " ").trim().replace(/"/g, '""')}"`);
          lines.push([idx + 1, ...cols].join(","));
          }
        });
      const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "dong-loi.csv";
      a.click();
      M.toast("Đã tải danh sách dòng lỗi (dong-loi.csv).");
    }
  }, true);

  // Đồng bộ #/labels (In tem hàng loạt) với dữ liệu thật & cập nhật xem trước khi tick/chọn khổ giấy
  let __lblLoading = false;
  async function forceRealLabels() {
    if (!location.hash.startsWith("#/labels")) return;
    const root = document.querySelector(".page-body") || document.querySelector("main");
    if (!root || root.dataset.realLabels === "1" || __lblLoading) return;
    __lblLoading = true;
    try {
      const res = await api("/api/assets?limit=100");
      const rows = Array.isArray(res) ? res : res.items || [];
      const curRoot = document.querySelector(".page-body") || document.querySelector("main");
      if (!curRoot) return;
      curRoot.dataset.realLabels = "1";
      const idsMatch = location.hash.match(/ids=([^&]+)/);
      const idSet = idsMatch ? new Set(idsMatch[1].split(",").map((s) => s.trim())) : new Set(rows.slice(0, 4).map((a) => String(a.id)));
      curRoot.innerHTML = `
        <div style="display:grid;grid-template-columns:1fr 1.5fr;gap:16px;align-items:start">
          <div style="display:grid;gap:14px">
            <div class="panel" style="padding:16px">
              <div class="small muted" style="margin-bottom:10px"><b>MẪU TEM</b></div>
              <div style="display:grid;gap:8px">
                <div><label class="small muted">Khổ giấy</label><select id="lbl-paper" class="input" style="width:100%;margin-top:4px"><option>A4 - 24 tem/trang</option><option>A4 - 40 tem/trang</option><option>Tem 50x30mm</option><option>Tem 100x50mm</option><option>Tem cuộn 80mm</option></select></div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
                  <div><label class="small muted">Số bản/tem</label><input id="lbl-copies" type="number" min="1" max="20" value="1" class="input" style="width:100%;margin-top:4px"></div>
                  <div><label class="small muted">Ô bắt đầu</label><input id="lbl-start-pos" type="number" min="1" value="1" class="input" style="width:100%;margin-top:4px"></div>
                </div>
                <label class="small" style="display:flex;flex-direction:row;gap:8px;align-items:center;text-align:left"><input type="checkbox" class="lbl-opt" data-k="tag" style="width:auto;margin:0" checked> <span>Mã tài sản</span></label>
                <label class="small" style="display:flex;flex-direction:row;gap:8px;align-items:center;text-align:left"><input type="checkbox" class="lbl-opt" data-k="name" style="width:auto;margin:0" checked> <span>Tên tài sản</span></label>
                <label class="small" style="display:flex;flex-direction:row;gap:8px;align-items:center;text-align:left"><input type="checkbox" class="lbl-opt" data-k="sn" style="width:auto;margin:0" checked> <span>Serial</span></label>
                <label class="small" style="display:flex;flex-direction:row;gap:8px;align-items:center;text-align:left"><input type="checkbox" class="lbl-opt" data-k="co" style="width:auto;margin:0" checked> <span>Tên công ty</span></label>
                <label class="small" style="display:flex;flex-direction:row;gap:8px;align-items:center;text-align:left"><input type="checkbox" class="lbl-opt" data-k="bc" style="width:auto;margin:0" checked> <span>Mã vạch Code 128 cạnh QR</span></label>
              </div>
            </div>
            <div class="panel" style="padding:16px">
              <div class="small muted" style="margin-bottom:8px"><b>CHỌN TÀI SẢN IN TEM</b></div>
              <div style="display:grid;gap:6px;margin-bottom:10px">
                <input id="lbl-search" class="input" style="width:100%" placeholder="Tìm mã TS, tên tài sản, serial...">
                <div style="display:flex;gap:6px">
                  <select id="lbl-status" class="input" style="flex:1">
                    <option value="">Tất cả trạng thái</option>
                    <option value="ready">Sẵn sàng cấp phát</option>
                    <option value="deployed">Đang sử dụng</option>
                    <option value="maintenance">Đang sửa chữa</option>
                    <option value="broken">Hỏng / Chờ thanh lý</option>
                    <option value="archived">Đã thanh lý</option>
                  </select>
                  <button id="lbl-clear-filter" class="btn">Xóa lọc</button>
                </div>
              </div>
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:6px;flex-wrap:wrap">
                <span class="small muted" style="white-space:nowrap">Đã chọn <b id="lbl-sel-xy">0 / ${rows.length}</b></span>
                <div style="display:flex;gap:4px;white-space:nowrap">
                  <button type="button" id="lbl-sel-all" class="btn" style="white-space:nowrap">Chọn lọc</button>
                  <button type="button" id="lbl-sel-none" class="btn" style="white-space:nowrap">Bỏ chọn</button>
                </div>
              </div>
              <div id="lbl-asset-list" style="display:grid;gap:6px;max-height:280px;overflow:auto"></div>
            </div>
          </div>
          <div class="panel" style="padding:16px">
            <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:12px">
              <div class="small muted"><b>XEM TRƯỚC</b></div>
              <div class="row" style="gap:6px">
                <button type="button" id="lbl-csv-btn" class="btn">Xuất DS CSV</button>
                <button id="lbl-print-btn" class="btn primary">In <span id="lbl-count">0</span> tem</button>
              </div>
            </div>
            <div id="lbl-preview-grid"></div>
          </div>
        </div>`;
      const barcodeSvg = (code) => {
        const bars = Array.from(code).map((ch, idx) => {
          const w = ((ch.charCodeAt(0) + idx) % 3) + 1;
          return `<rect x="${idx * 5}" y="0" width="${w}" height="22" fill="#111"/>`;
          }).join("");
        return `<svg width="${code.length * 5}" height="22" viewBox="0 0 ${code.length * 5} 22" style="display:block;margin-top:4px">${bars}</svg>`;
        };
      const selectedIds = new Set(idSet);
      const renderAssetList = () => {
        const q = (document.getElementById("lbl-search")?.value || "").trim().toLowerCase();
        const st = document.getElementById("lbl-status")?.value || "";
        const filtered = rows.filter((a) => {
          if (st && a.status !== st) return false;
          if (!q) return true;
          return [a.asset_tag, a.name, a.serial_number].some((v) => (v || "").toLowerCase().includes(q));
          });
        const listEl = document.getElementById("lbl-asset-list");
        if (!listEl) return;
        listEl.innerHTML = filtered.length
          ? filtered.map((a) => `<label class="small" style="display:flex;flex-direction:row;gap:8px;align-items:center;text-align:left"><input type="checkbox" class="lbl-asset" value="${a.id}" style="width:auto;margin:0;flex-shrink:0" ${selectedIds.has(String(a.id)) ? "checked" : ""}> <span style="text-decoration:none"><span class="mono">${M.esc(a.asset_tag)}</span> · ${M.esc(a.name)}</span></label>`).join("")
          : `<div class="muted small">Không có tài sản khớp bộ lọc.</div>`;
        listEl.querySelectorAll(".lbl-asset").forEach((cb) => {
          cb.addEventListener("change", () => {
            if (cb.checked) selectedIds.add(cb.value);
            else selectedIds.delete(cb.value);
            renderPreview();
            });
          });
        };
      const renderPreview = () => {
        const opt = (k) => !!curRoot.querySelector(`.lbl-opt[data-k="${k}"]`)?.checked;
        const selectedRows = rows.filter((a) => selectedIds.has(String(a.id)));
        const cntEl = document.getElementById("lbl-count");
        if (cntEl) cntEl.textContent = String(selectedRows.length);
        const xyEl = document.getElementById("lbl-sel-xy");
        if (xyEl) xyEl.textContent = `${selectedIds.size} / ${rows.length}`;
        const grid = document.getElementById("lbl-preview-grid");
        if (!grid) return;
        grid.innerHTML = selectedRows.length
          ? `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px">
              ${selectedRows.map((a) => `
                <div style="border:1px solid #d0d5dd;border-radius:6px;background:#fff;overflow:hidden;break-inside:avoid">
                  ${opt("co") ? `<div style="background:#111;color:#fff;font-size:10px;font-weight:700;letter-spacing:.5px;padding:5px 10px">TÀI SẢN CÔNG TY · PHÒNG IT</div>` : ""}
                  <div style="padding:10px;display:flex;gap:10px;align-items:center">
                    <img src="/api/assets/${a.id}/qr" alt="QR ${M.esc(a.asset_tag)}" style="width:68px;height:68px;flex-shrink:0">
                    <div style="min-width:0;flex:1">
                      ${opt("tag") ? `<div class="mono" style="font-size:14px;font-weight:700">${M.esc(a.asset_tag)}</div>` : ""}
                      ${opt("name") ? `<div style="font-size:12px;line-height:1.3;margin-top:2px">${M.esc(a.name)}</div>` : ""}
                      ${opt("sn") ? `<div class="muted mono" style="font-size:11px;margin-top:2px">S/N ${M.esc(a.serial_number || "—")}</div>` : ""}
                      ${opt("bc") ? barcodeSvg(a.asset_tag || "ITAM") : ""}
                    </div>
                  </div>
                  <div style="border-top:1px dashed #ccc;padding:4px 10px;font-size:9px;color:#666;letter-spacing:.4px">QUÉT QR ĐỂ MỞ HỒ SƠ · KHÔNG BÓC TEM</div>
                </div>`).join("")}
            </div>`
          : `<div class="empty">Chưa chọn tài sản nào để in tem.</div>`;
        };
      curRoot.querySelectorAll(".lbl-opt, #lbl-paper, #lbl-copies, #lbl-start-pos").forEach((el) => el.addEventListener("change", renderPreview));
      document.getElementById("lbl-search").oninput = renderAssetList;
      document.getElementById("lbl-status").onchange = renderAssetList;
      document.getElementById("lbl-clear-filter").onclick = () => {
        document.getElementById("lbl-search").value = "";
        document.getElementById("lbl-status").value = "";
        renderAssetList();
        };
      const updateSelUi = () => {
        const xy = document.getElementById("lbl-sel-xy");
        if (xy) xy.textContent = `${selectedIds.size} / ${rows.length}`;
        const cnt = document.getElementById("lbl-count");
        if (cnt) cnt.textContent = String(selectedIds.size);
      };
      const selAllBtn = document.getElementById("lbl-sel-all");
      const selNoneBtn = document.getElementById("lbl-sel-none");
      const csvBtn = document.getElementById("lbl-csv-btn");
      if (selAllBtn) selAllBtn.onclick = () => { document.querySelectorAll("#lbl-asset-list input[type='checkbox']").forEach((cb) => { cb.checked = true; selectedIds.add(String(cb.value)); }); renderPreview(); updateSelUi(); };
      if (selNoneBtn) selNoneBtn.onclick = () => { selectedIds.clear(); document.querySelectorAll("#lbl-asset-list input[type='checkbox']").forEach((cb) => { cb.checked = false; }); renderPreview(); updateSelUi(); };
      if (csvBtn) csvBtn.onclick = () => {
        const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const hdr = ["Mã TS", "Tên tài sản", "Serial", "Trạng thái"].map(escCsv).join(",");
        const selRows = rows.filter((a) => selectedIds.has(String(a.id)));
        const body = selRows.map((a) => [a.asset_tag, a.name, a.serial_number || "", a.status].map(escCsv).join(",")).join("\r\n");
        const blob = new Blob(["\uFEFF" + hdr + "\r\n" + body], { type: "text/csv;charset=utf-8;" });
        const u = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = u;
        a.download = "danh-sach-in-tem.csv";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(u);
      };
      document.getElementById("lbl-print-btn").onclick = () => window.print();
      renderAssetList();
      renderPreview();
      updateSelUi();
    } catch (e) {
      console.error("Labels load error:", e);
    } finally {
      __lblLoading = false;
    }
  }
  new MutationObserver(() => forceRealLabels()).observe(document.body, { childList: true, subtree: true });

  // Trên #/assets/:id, chuyển nút Cấp phát sang luồng Yêu cầu cấp phát & giữ chỗ (chờ duyệt)
  document.addEventListener("click", async (e) => {
    const m = location.hash.match(/^#\/assets\/(\d+)/);
    if (!m) return;
    const btn = e.target.closest("button, a");
    if (!btn) return;
    const txt = (btn.textContent || "").trim();
    if (txt === "Cấp phát" || txt.includes("Cấp phát tài sản")) {
      e.preventDefault();
      e.stopPropagation();
      const assetId = Number(m[1]);
      const assetData = await api(`/api/assets/${assetId}`).catch(() => null);
      if (assetData && assetData.status !== "ready") {
        return M.toast("Chỉ được cấp phát tài sản đang ở trạng thái Sẵn sàng cấp phát.");
        }
      let emps = [];
      try { emps = await api("/api/checkout-requests/recipients"); } catch (_) {}
      document.getElementById("ac-modal-overlay")?.remove();
      const wrap = document.createElement("div");
      wrap.id = "ac-modal-overlay";
      wrap.className = "modal-backdrop";
      wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
      wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
        <h3 style="margin:0 0 12px">Gửi yêu cầu cấp phát (Chờ duyệt)</h3>
        <div style="display:grid;gap:10px">
          <div><label class="small muted">Nhân viên nhận *</label><select id="ac-emp" class="input" style="width:100%">${(emps || []).map((emp) => `<option value="${emp.id}">${M.esc(emp.label || emp.full_name)}</option>`).join("")}</select></div>
          <div><label class="small muted">Lý do / Mã ticket</label><input id="ac-reason" class="input" style="width:100%" placeholder="Nhập lý do cấp phát..."></div>
        </div>
        <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
          <button id="ac-cancel" class="btn">Hủy</button>
          <button id="ac-submit" class="btn primary">Gửi yêu cầu & Giữ chỗ</button>
        </div>
      </div>`;
      document.body.appendChild(wrap);
      wrap.querySelector("#ac-cancel").onclick = () => wrap.remove();
      wrap.querySelector("#ac-submit").onclick = (ev) => {
        const b = ev.currentTarget;
        if (b.disabled) return;
        const employee_id = Number(wrap.querySelector("#ac-emp")?.value);
        const reason = (wrap.querySelector("#ac-reason")?.value || "").trim() || "Yêu cầu cấp phát";
        if (!employee_id) return M.toast("Vui lòng chọn nhân viên nhận.");
        b.disabled = true;
        api("/api/checkout-requests", { method: "POST", body: JSON.stringify({ asset_id: assetId, employee_id, reason }) })
          .then(() => { wrap.remove(); M.toast("Đã gửi yêu cầu cấp phát & giữ chỗ (chờ duyệt)."); M.go("checkout-requests"); })
          .catch((err) => { console.error("Checkout request error:", err); b.disabled = false; M.toast(err.message); });
        };
    }
  }, true);

  // Ràng buộc UI khối THAO TÁC trên #/assets/:id theo trạng thái vòng đời
  let __adLoading = false;
  async function forceRealAssetDetailGuard() {
    const m = location.hash.match(/^#\/assets\/(\d+)/);
    if (!m) return;
    const aid = m[1];
    const root = document.querySelector(".page-body") || document.querySelector("main");
    if (!root || root.dataset.realAssetGuard === aid || __adLoading) return;
    __adLoading = true;
    try {
      const a = await api(`/api/assets/${aid}`);
      const curRoot = document.querySelector(".page-body") || document.querySelector("main");
      if (!curRoot) return;
      curRoot.dataset.realAssetGuard = aid;
      if (a.status !== "ready") {
        curRoot.querySelectorAll("button, a").forEach((b) => {
          const t = (b.textContent || "").trim();
          if (t === "Cấp phát" || t.includes("Cấp phát tài sản")) {
            b.disabled = true;
            b.style.opacity = "0.5";
            b.title = "Chỉ được cấp phát tài sản đang ở trạng thái Sẵn sàng cấp phát.";
            }
          });
        }
      if (a.status === "maintenance") {
        curRoot.querySelectorAll("select").forEach((sel) => {
          const opts = Array.from(sel.options).map((o) => o.value);
          if (opts.includes("broken") && !opts.includes("ready")) {
            const opt = document.createElement("option");
            opt.value = "ready";
            opt.textContent = "Sẵn sàng cấp phát";
            sel.prepend(opt);
            }
          });
        }
    } catch (_) {
    } finally {
      __adLoading = false;
    }
  }
  new MutationObserver(() => forceRealAssetDetailGuard()).observe(document.body, { childList: true, subtree: true });

  // Ẩn dải banner BẢN MẪU trên tất cả các màn
  function hideMockWarningText() {
    document.querySelectorAll(".demo-banner, [class*='demo-banner']").forEach((el) => {
      el.style.display = "none";
    });
    document.querySelectorAll("span, b, strong, div, p").forEach((el) => {
      if (el.children.length === 0) {
        const t = el.textContent || "";
        if (t.includes("BẢN MẪU") || t.includes("Màn này chưa có tính năng thật")) {
          el.style.display = "none";
          }
        }
      if (!el.querySelector("aside, main, .sidebar, .page-body, table") && el.children.length <= 2) {
        const t = el.textContent || "";
        if (/^CC-(8|9|10|11)\b/.test(t.trim())) {
          el.style.display = "none";
          }
        }
    });
  }
  new MutationObserver(() => hideMockWarningText()).observe(document.body, { childList: true, subtree: true });

  function enhanceImportUi() {
    if (!location.hash.startsWith("#/import")) return;
    const pb = document.querySelector(".page-body") || document.querySelector("main");
    if (!pb || pb.querySelector("#imp-dl-csv")) return;
    const xlsxBtn = Array.from(pb.querySelectorAll("a, button")).find((b) => (b.textContent || "").includes("Tải tệp mẫu"));
    if (xlsxBtn && xlsxBtn.parentElement) {
      const csvBtn = document.createElement("button");
      csvBtn.type = "button";
      csvBtn.id = "imp-dl-csv";
      csvBtn.className = "btn";
      csvBtn.style.marginLeft = "8px";
      csvBtn.textContent = "Tải mẫu CSV (UTF-8 BOM)";
      csvBtn.onclick = () => {
        const hdr = "\uFEFFTên tài sản,Serial,Hãng sản xuất,Model,Ghi chú\r\nLaptop Dell Latitude 5440,SN-DEMO-001,Dell,Latitude 5440,Nhập kho\r\n";
        const blob = new Blob([hdr], { type: "text/csv;charset=utf-8;" });
        const u = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = u;
        a.download = "mau-nhap-tai-san.csv";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(u);
      };
      xlsxBtn.parentElement.appendChild(csvBtn);
    }
    const fileIn = pb.querySelector('input[type="file"]');
    if (fileIn && fileIn.parentElement && !pb.querySelector("#imp-dup-mode")) {
      const optRow = document.createElement("div");
      optRow.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px";
      optRow.innerHTML = `<select id="imp-dup-mode" class="input"><option value="skip">Xử lý trùng: Bỏ qua</option><option value="update">Xử lý trùng: Cập nhật</option><option value="error">Xử lý trùng: Báo lỗi</option></select><input id="imp-batch-code" class="input" placeholder="Mã đợt nhập (tùy chọn)">`;
      fileIn.parentElement.appendChild(optRow);
    }
  }
  new MutationObserver(() => enhanceImportUi()).observe(document.body, { childList: true, subtree: true });

  function syncPortalBadge() {
    if (typeof window.__myPendingHandovers === "number") {
      const pBadge = document.querySelector('a[href="#/portal/handovers"] .badge, a[href="#/portal/handovers"] .pill, a[href="#/portal/handovers"] .count');
      const want = String(window.__myPendingHandovers);
      const wantDisp = window.__myPendingHandovers ? "" : "none";
      if (pBadge && (pBadge.textContent !== want || pBadge.style.display !== wantDisp)) {
        pBadge.textContent = want;
        pBadge.style.display = wantDisp;
        }
    }
    const nBadge = document.querySelector('a[href="#/notifications"] .badge, a[href="#/notifications"] .pill, a[href="#/notifications"] .count, a[href="#/notifications"] span:last-child');
    if (nBadge && nBadge.style.display !== "none" && /^\d+$/.test((nBadge.textContent || "").trim())) {
      nBadge.textContent = "0";
      nBadge.style.display = "none";
    }
    document.querySelectorAll('header .badge, .topbar .badge, button[title*="Thông báo"] span, a[href="#/notifications"] span').forEach((el) => {
      if (/^\d+$/.test((el.textContent || "").trim())) {
        el.textContent = "0";
        el.style.display = "none";
        }
    });
    if (location.hash === "#/portal" || location.hash === "#/portal/") {
      document.querySelectorAll("#root .panel, #root section").forEach((p) => {
        if ((p.textContent || "").includes("YÊU CẦU ĐANG MỞ")) {
          p.style.display = "none";
          }
        });
    }
    if (location.hash === "#/portal/requests") {
      const tb = document.querySelector("#root table tbody");
      if (tb && !tb.dataset.realReq) {
        tb.dataset.realReq = "1";
        api("/api/requests").then((rows) => {
          const openCount = rows.filter((r) => r.status === "open").length;
          document.querySelectorAll(".tab, [role='tab']").forEach((t) => {
            const txt = t.textContent || "";
            if (txt.includes("Đang mở")) t.textContent = `Đang mở ${openCount}`;
            if (txt.includes("Tất cả")) t.textContent = `Tất cả ${rows.length}`;
            });
          const thead = tb.closest("table")?.querySelector("thead");
          const isAdmin = M.me && Array.isArray(M.me.permissions) && M.me.permissions.includes("asset.view_all");
          const ST_REQ = { open: "Đang mở", in_progress: "Đang xử lý", resolved: "Đã xử lý", closed: "Đã đóng" };
          if (thead) thead.innerHTML = `<tr><th>MÃ</th><th>YÊU CẦU</th><th>NHÓM</th><th>NGÀY GỬI</th><th>TRẠNG THÁI</th>${isAdmin ? "<th></th>" : ""}</tr>`;
          tb.innerHTML = rows.length
            ? rows.map((r) => `<tr><td><span class="mono small">${M.esc(r.code)}</span></td><td>${M.esc(r.title)}</td><td>${M.esc(r.kind)}</td><td>${M.esc(fmtVN(r.created_at))}</td><td><span class="pill">${M.esc(ST_REQ[r.status] || r.status)}</span></td>${isAdmin ? `<td><div class="row" style="gap:4px">${r.status === "open" ? M.btn("Xử lý", { act: "req-st-real", arg: `${r.id}:in_progress` }) : ""}${r.status !== "closed" ? M.btn("Đóng", { act: "req-st-real", arg: `${r.id}:closed` }) : ""}</div></td>` : ""}</tr>`).join("")
            : `<tr><td colspan="${isAdmin ? 6 : 5}" class="empty">Chưa có yêu cầu hỗ trợ nào.</td></tr>`;
          }).catch(() => {});
        }
    }
    if (location.hash.startsWith("#/import")) {
      const tb = document.querySelector("#root table tbody");
      if (tb && !tb.dataset.realImp && (document.body.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
        tb.dataset.realImp = "1";
        document.querySelectorAll("div, p, span").forEach((el) => {
          if (!el.querySelector(".panel, table, input") && (el.textContent || "").includes("tai-san-phong-ke-toan.xlsx")) {
            el.textContent = "Chưa chọn tệp nào.";
            }
          });
        const panelTitle = Array.from(document.querySelectorAll(".panel-head, .panel h3, .panel .title")).find((el) => (el.textContent || "").toUpperCase().includes("XEM TRƯỚC"));
        if (panelTitle) panelTitle.textContent = "XEM TRƯỚC (Chưa có dữ liệu)";
        tb.innerHTML = `<tr><td colspan="6" class="empty">Vui lòng chọn tệp .xlsx hoặc .csv để xem trước dữ liệu.</td></tr>`;
        document.querySelectorAll("button, a").forEach((b) => {
          if ((b.textContent || "").includes("dòng hợp lệ")) {
            b.textContent = "Nhập 0 dòng hợp lệ";
            b.disabled = true;
            }
          if ((b.textContent || "").includes("Tải tệp mẫu")) {
            b.onclick = (ev) => { ev.preventDefault(); ev.stopPropagation(); window.location.href = "/api/assets/import/template"; };
            }
          });
        }
    }
    if (location.hash.startsWith("#/notifications")) {
      const pb = document.querySelector(".page-body") || document.querySelector("main");
      if (pb && !pb.dataset.realNotif) {
        pb.dataset.realNotif = "1";
        Promise.all([api("/api/notifications"), api("/api/requests").catch(() => [])]).then(([rows, reqs]) => {
          const reqByCode = Object.fromEntries((reqs || []).map((r) => [r.code, r]));
          const ST_REQ = { open: "Đang mở", in_progress: "Đang xử lý", resolved: "Đã xử lý", closed: "Đã đóng" };
          pb.innerHTML = M.panel({
            title: `Thông báo (${rows.length})`,
            flush: true,
            body: rows.length
              ? M.table({
                  cols: [
                    { h: "Tiêu đề", r: (n) => M.esc(n.title) },
                    { h: "Nội dung", r: (n) => M.esc(n.body) },
                    { h: "Thời gian", r: (n) => M.esc(fmtVN(n.created_at)) },
                    { h: "Trạng thái", r: (n) => {
                      const m = (n.title || "").match(/HT-\d+/);
                      const req = m ? reqByCode[m[0]] : null;
                      return (n.is_read ? "Đã đọc" : `<span class="pill">Chưa đọc</span>`) + (req ? ` · <span class="pill">${M.esc(ST_REQ[req.status] || req.status)}</span>` : "");
                      }},
                    { h: "", r: (n) => {
                      const m = (n.title || "").match(/HT-\d+/);
                      const req = m ? reqByCode[m[0]] : null;
                      return `<div class="row" style="gap:4px;flex-wrap:wrap">` +
                        (!n.is_read ? M.btn("Đánh dấu đã đọc", { act: "notif-read-real", arg: n.id }) : "") +
                        (req && req.status === "open" ? M.btn("Xử lý", { act: "req-st-real", arg: `${req.id}:in_progress` }) : "") +
                        (req && req.status !== "closed" ? M.btn("Đóng", { act: "req-st-real", arg: `${req.id}:closed` }) : "") +
                        `</div>`;
                      }},
                  ],
                  rows,
                  })
              : `<div class="empty">Chưa có thông báo mới.</div>`,
            });
          }).catch(() => {
          pb.innerHTML = M.panel({ title: "Thông báo", body: `<div class="empty">Chưa có thông báo mới.</div>` });
          });
        }
    }
  }
  const s = document.createElement("style");
  s.textContent = `header .badge, .topbar .badge, [aria-label*="Thông báo"] .badge, [title*="Thông báo"] .badge, [aria-label="Thông báo"] .dot, a[href="#/notifications"] .badge { display: none !important; }`;
  document.head.appendChild(s);

  window.addEventListener("hashchange", () => { setTimeout(syncPortalBadge, 60); setTimeout(syncPortalBadge, 300); });
  window.addEventListener("load", () => { setTimeout(syncPortalBadge, 150); setTimeout(syncPortalBadge, 450); });

  M.action("req-st-real", (el, arg) => {
    const [id, status] = arg.split(":");
    api(`/api/requests/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) })
      .then(() => {
        M.toast("Đã cập nhật trạng thái yêu cầu.");
        const tb = document.querySelector("#root table tbody");
        if (tb) delete tb.dataset.realReq;
        const pb = document.querySelector(".page-body") || document.querySelector("main");
        if (pb) delete pb.dataset.realNotif;
        syncPortalBadge();
        })
      .catch((e) => M.toast(e.message));
  });

  M.action("notif-read-real", (el, id) => {
    api(`/api/notifications/${id}/read`, { method: "POST" })
      .then(() => {
        M.toast("Đã đánh dấu đã đọc.");
        const pb = document.querySelector(".page-body") || document.querySelector("main");
        if (pb) delete pb.dataset.realNotif;
        syncPortalBadge();
        })
      .catch((e) => M.toast(e.message));
  });

  document.addEventListener("submit", (e) => {
    if (!location.hash.startsWith("#/portal/requests/new")) return;
    e.preventDefault();
    e.stopPropagation();
    const form = e.target;
    const title = (form.querySelector('input[type="text"], input:not([type])')?.value || "").trim();
    const description = (form.querySelector("textarea")?.value || "").trim();
    const sels = Array.from(form.querySelectorAll("select"));
    const kind = (sels[0]?.value || "Hỗ trợ").trim();
    const asset_tag = (sels[1]?.value || "").trim();
    if (!title) return M.toast("Vui lòng nhập tiêu đề yêu cầu.");
    api("/api/requests", { method: "POST", body: JSON.stringify({ title, description, kind, asset_tag }) })
      .then((res) => { M.toast(`Đã gửi yêu cầu ${res.code}`); M.go("portal/requests"); })
      .catch((err) => M.toast(err.message));
  }, true);
})();

// ---------- Phân hệ Quản lý bàn ghế & nội thất theo lô (#/furniture) ----------
(() => {
  const M = window.M;
  if (!M) return;

  async function api(url, opts = {}) {
    const res = await fetch(url, { headers: { "Content-Type": "application/json", ...(opts.headers || {}) }, ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Có lỗi xảy ra");
    return data;
  }

  M.screen("furniture", {
    nav: "furniture",
    title: "Nội thất theo lô",
    codes: ["NV-2.1.7"],
    render: () => {
      const id = "furn-real-root";
      setTimeout(async () => {
        const el = document.getElementById(id);
        if (!el) return;
        try {
          const [rows, logs, locs] = await Promise.all([api("/api/furniture"), api("/api/furniture/logs"), api("/api/locations").catch(() => [])]);
          const ACT = { in: "Nhập thêm", out: "Xuất lô", return: "Thu hồi", adjust: "Điều chỉnh" };
          const stockBadge = (r) => {
            if (r.available_qty === 0) return `<span class="pill" style="background:#fce8e6;color:#a50e0e;white-space:nowrap;display:inline-block">Hết hàng</span>`;
            const minQ = Number(r.min_qty) > 0 ? Number(r.min_qty) : 3;
            if (r.available_qty <= minQ) return `<span class="pill" style="background:#fef7e0;color:#b06000;white-space:nowrap;display:inline-block">Sắp hết</span>`;
            return `<span class="pill" style="white-space:nowrap;display:inline-block">Còn hàng</span>`;
            };
          const totalLots = rows.length;
          const totalQty = rows.reduce((s, r) => s + (Number(r.total_qty) || 0), 0);
          const availQty = rows.reduce((s, r) => s + (Number(r.available_qty) || 0), 0);
          const damagedQty = rows.reduce((s, r) => s + (Number(r.damaged_qty) || 0), 0);
          const outQty = Math.max(0, totalQty - availQty - damagedQty);
          const fmtFurnTime = (iso) => {
            if (!iso) return "—";
            const sIso = /[zZ]|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
            const d = new Date(sIso);
            return isNaN(d.getTime()) ? String(iso).slice(0, 16).replace("T", " ") : d.toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false });
            };
          const ACT_BADGE = {
            out: "background:#dbeafe;color:#1d4ed8",
            in: "background:#e0e7ff;color:#4338ca",
            return: "background:#dcfce7;color:#166534",
            adjust: "background:#fef3c7;color:#92400e",
            };
          el.innerHTML =
            `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px;flex-wrap:wrap"><div class="small muted">TÀI SẢN › NỘI THẤT THEO LÔ</div>${M.btn("+ Tạo lô nội thất", { act: "furn-new-real", primary: true })}</div>` +
            `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:12px">` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Tổng mã lô</div><div style="font-size:18px;font-weight:700">${totalLots}</div></div>` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Tổng số lượng</div><div style="font-size:18px;font-weight:700">${totalQty}</div></div>` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Đang xuất / sử dụng</div><div style="font-size:18px;font-weight:700;color:#2563eb">${outQty}</div></div>` +
            `<div class="panel" style="padding:10px 14px"><div class="small muted">Khả dụng</div><div style="font-size:18px;font-weight:700;color:#16a34a">${availQty}</div></div>` +
            `</div>` +
            `<div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap;align-items:center">` +
            `<input id="furn-search" class="input" style="max-width:240px" placeholder="Tìm mã lô, tên, vị trí...">` +
            `<select id="furn-loc-filter" class="input" style="width:auto"><option value="">Tất cả vị trí</option>${(locs || []).map((l) => `<option value="${M.esc(l.name)}">${M.esc(l.name)}</option>`).join("")}</select>` +
            `<select id="furn-st-filter" class="input" style="width:auto"><option value="">Tất cả trạng thái</option><option value="ok">Còn hàng</option><option value="low">Sắp hết</option><option value="empty">Hết hàng</option></select>` +
            `<button id="furn-export-csv" class="btn">Xuất CSV</button>` +
            `</div>` +
            `<div id="furn-table-wrap"></div>` +
            `<div style="margin-top:16px">${M.panel({
              title: `Lịch sử xuất / nhập nội thất (${logs.length})`,
              flush: true,
              actions: `<div style="display:flex;gap:6px;align-items:center"><input id="furn-log-q" class="input" style="min-width:260px;flex:1" placeholder="Tìm mã lô, người, ghi chú..."><select id="furn-log-act" class="input" style="width:auto"><option value="">Tất cả loại</option><option value="out">Xuất lô</option><option value="in">Nhập thêm</option><option value="return">Thu hồi</option><option value="adjust">Điều chỉnh</option></select></div>`,
              body: logs.length
                ? M.table({
                    cols: [
                      { h: "Thời gian", r: (l) => `<span class="small">${M.esc(fmtFurnTime(l.created_at || l.timestamp))}</span>` },
                      { h: "Chứng từ", r: (l) => `<span class="mono small">${M.esc(l.voucher_code || "—")}</span>` },
                      { h: "Mã lô", r: (l) => `<span class="mono small">${M.esc(l.batch_code)}</span>` },
                      { h: "Loại", r: (l) => `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;${ACT_BADGE[l.action] || "background:#f3f4f6;color:#374151"};white-space:nowrap">${M.esc(ACT[l.action] || l.action)}</span>` },
                      { h: "SL", r: (l) => l.quantity },
                      { h: "Tồn sau", r: (l) => l.balance_after },
                      { h: "Nhân viên / Vị trí", r: (l) => M.esc(l.employee_name || l.location_name || "—") },
                      { h: "Người thực hiện", r: (l) => M.esc(l.performed_by || l.actor || l.user_name || "—") },
                      { h: "Ghi chú", r: (l) => M.esc(l.note || "—") },
                      { h: "", r: (l) => `<button type="button" class="btn" onclick="window.__printFurnVoucher && window.__printFurnVoucher(${JSON.stringify(l).replace(/"/g, '&quot;')})">In phiếu</button>` },
                    ],
                    rows: logs,
                    })
                : `<div class="empty">Chưa có lịch sử xuất nhập.</div>`,
              })}</div>`;
          const renderFurn = () => {
            const q = (document.getElementById("furn-search")?.value || "").trim().toLowerCase();
            const loc = document.getElementById("furn-loc-filter")?.value || "";
            const st = document.getElementById("furn-st-filter")?.value || "";
            const filtered = rows.filter((r) => {
              if (loc && r.location_name !== loc) return false;
              const isEmpty = r.available_qty === 0;
              const isLow = !isEmpty && r.total_qty > 0 && r.available_qty <= Math.max(1, Math.floor(r.total_qty * 0.2));
              if (st === "empty" && !isEmpty) return false;
              if (st === "low" && !isLow) return false;
              if (st === "ok" && (isEmpty || isLow)) return false;
              if (!q) return true;
              return [r.batch_code, r.name, r.location_name, r.notes].some((v) => (v || "").toLowerCase().includes(q));
              });
            document.getElementById("furn-table-wrap").innerHTML = M.panel({
              title: `Lô bàn ghế & nội thất (${filtered.length})`,
              flush: true,
              body: filtered.length
                ? M.table({
                    cols: [
                      { h: "Mã lô", r: (r) => `<span class="mono small">${M.esc(r.batch_code)}</span>` },
                      { h: "Tên nội thất", r: (r) => `${M.esc(r.name)}<div class="muted small">${M.esc(r.location_name)}${r.notes ? ` · ${M.esc(r.notes)}` : ""}</div>` },
                      { h: "ĐVT", r: (r) => M.esc(r.unit) },
                      { h: "Tổng SL", r: (r) => r.total_qty },
                      { h: "Đang xuất", r: (r) => Math.max(0, (Number(r.total_qty) || 0) - (Number(r.available_qty) || 0) - (Number(r.damaged_qty) || 0)) },
                      { h: "Khả dụng", r: (r) => `${r.available_qty} ${stockBadge(r)}` },
                      {
                        h: "",
                        r: (r) =>
                          `<div class="row" style="display:flex;gap:4px;flex-wrap:nowrap;white-space:nowrap">` +
                          (r.available_qty > 0 ? M.btn("Xuất", { act: "furn-adj-real", arg: `${r.id}:out` }) : "") +
                          M.btn("Nhập thêm", { act: "furn-adj-real", arg: `${r.id}:in` }) +
                          M.btn("Thu hồi", { act: "furn-adj-real", arg: `${r.id}:return` }) +
                          M.btn("Đang giữ", { act: "furn-holders", arg: r.id }) +
                          M.btn("Kiểm kê", { act: "furn-stocktake", arg: `${r.id}:${r.available_qty}` }) +
                          ((r.damaged_qty || 0) > 0 ? M.btn(`Chờ sửa (${r.damaged_qty})`, { act: "furn-damaged", arg: `${r.id}:${r.damaged_qty}` }) : "") +
                          `</div>`,
                        },
                    ],
                    rows: filtered,
                    })
                : `<div class="empty">Chưa có lô nội thất nào.</div>`,
              });
            };
          renderFurn();
          document.getElementById("furn-search").oninput = renderFurn;
          document.getElementById("furn-loc-filter").onchange = renderFurn;
          document.getElementById("furn-st-filter").onchange = renderFurn;
          const logActEl = document.getElementById("furn-log-act");
          const logQEl = document.getElementById("furn-log-q");
          const filterFurnLogs = () => {
            const v = logActEl?.value || "";
            const q = (logQEl?.value || "").trim().toLowerCase();
            const logTable = (logActEl || logQEl)?.closest(".panel")?.querySelector("table tbody");
            if (!logTable) return;
            logTable.querySelectorAll("tr").forEach((tr) => {
              const actTxt = tr.children?.[2]?.textContent?.trim() || "";
              const okAct = !v || actTxt === (ACT[v] || v);
              const okQ = !q || (tr.textContent || "").toLowerCase().includes(q);
              tr.style.display = okAct && okQ ? "" : "none";
              });
            };
          if (logActEl) logActEl.onchange = filterFurnLogs;
          if (logQEl) logQEl.oninput = filterFurnLogs;
          document.getElementById("furn-export-csv").onclick = () => {
            const statusText = (r) => {
              if (r.available_qty === 0) return "Hết hàng";
              const minQ = Number(r.min_qty) > 0 ? Number(r.min_qty) : 3;
              return r.available_qty <= minQ ? "Sắp hết" : "Còn hàng";
              };
            const lines = ["Mã lô,Tên nội thất,Vị trí,ĐVT,Tổng SL,Đang giữ,Khả dụng,Chờ sửa / Hỏng,Ngưỡng cảnh báo,Trạng thái"];
            rows.forEach((r) => {
              const held = Math.max(0, (Number(r.total_qty) || 0) - (Number(r.available_qty) || 0) - (Number(r.damaged_qty) || 0));
              lines.push([r.batch_code, r.name, r.location_name, r.unit, r.total_qty, held, r.available_qty, r.damaged_qty || 0, r.min_qty || 3, statusText(r)].map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(","));
              });
            const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
            const a = document.createElement("a");
            a.href = URL.createObjectURL(blob);
            a.download = "lo-noi-that.csv";
            a.click();
            M.toast("Đã xuất danh sách lô (lo-noi-that.csv).");
            };
          } catch (e) {
          el.innerHTML = `<div class="empty">${M.esc(e.message)}</div>`;
          }
        }, 0);
      return M.page({ title: "Nội thất theo lô", codes: ["NV-2.1.7"], real: true, body: `<div id="${id}">Đang tải...</div>` });
    },
  });

  M.action("furn-new-real", async () => {
    let locs = [], existing = [];
    try { [locs, existing] = await Promise.all([api("/api/locations").catch(() => []), api("/api/furniture").catch(() => [])]); } catch (_) {}
    const nextNum = (Array.isArray(existing) ? existing.length : 0) + 1;
    const suggestCode = `NT-${String(nextNum).padStart(3, "0")}`;
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:600px;max-width:95vw;max-height:88vh;overflow-y:auto;padding:20px">
      <h3 style="margin:0 0 14px">Tạo lô nội thất mới</h3>
      <div style="display:grid;gap:10px">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <div><label class="small muted">Mã lô</label><input id="fn-code" class="input" style="width:100%" value="${suggestCode}"></div>
          <div><label class="small muted">Nhóm nội thất</label><select id="fn-group" class="input" style="width:100%"><option value="Bàn làm việc">Bàn làm việc</option><option value="Ghế">Ghế</option><option value="Tủ - Kệ">Tủ - Kệ</option><option value="Khác">Khác</option></select></div>
        </div>
        <div style="display:grid;grid-template-columns:2fr 1fr;gap:10px">
          <div><label class="small muted">Tên loại nội thất *</label><input id="fn-name" class="input" style="width:100%" placeholder="VD: Ghế xoay văn phòng"><div id="fn-err-name" class="small" style="color:#dc2626;display:none"></div></div>
          <div><label class="small muted">SKU / Mã dòng</label><input id="fn-sku" class="input" style="width:100%" placeholder="Tùy chọn"></div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <div><label class="small muted">Đơn vị tính</label><select id="fn-unit" class="input" style="width:100%"><option value="Cái">Cái</option><option value="Bộ">Bộ</option><option value="Chiếc">Chiếc</option><option value="Cụm">Cụm</option></select></div>
          <div><label class="small muted">Vị trí / Phòng *</label><select id="fn-loc" class="input" style="width:100%">${(locs || []).length ? locs.map((l) => `<option value="${M.esc(l.name)}">${M.esc(l.name)}</option>`).join("") : `<option value="Kho tổng">Kho tổng</option>`}</select></div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <div><label class="small muted">Số lượng ban đầu *</label><input id="fn-qty" type="number" min="1" value="10" class="input" style="width:100%"><div id="fn-err-qty" class="small" style="color:#dc2626;display:none"></div></div>
          <div><label class="small muted">Ngưỡng cảnh báo tối thiểu</label><input id="fn-min" type="number" min="0" value="3" class="input" style="width:100%"></div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <div><label class="small muted">Nhà cung cấp (tùy chọn)</label><input id="fn-sup" class="input" style="width:100%" placeholder="VD: Hòa Phát"></div>
          <div><label class="small muted">Đơn giá (VNĐ)</label><input id="fn-price" type="number" min="0" value="0" class="input" style="width:100%"><div id="fn-total-est" class="small muted" style="margin-top:2px">Thành tiền dự kiến: 0 đ</div></div>
        </div>
        <div><label class="small muted">Ghi chú / Số chứng từ nhập kho</label><textarea id="fn-notes" rows="2" class="input" style="width:100%" placeholder="Không bắt buộc"></textarea></div>
      </div>
      <div class="row" style="margin-top:16px;gap:8px;justify-content:flex-end">
        <button id="fn-cancel" class="btn">Hủy</button>
        <button id="fn-submit" class="btn primary" style="background:#111827;color:#fff">Lưu lô</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const onEsc = (e) => { if (e.key === "Escape") { wrap.remove(); document.removeEventListener("keydown", onEsc); } };
    document.addEventListener("keydown", onEsc);
    const qtyEl = wrap.querySelector("#fn-qty");
    const priceEl = wrap.querySelector("#fn-price");
    const estEl = wrap.querySelector("#fn-total-est");
    const updEst = () => { if (estEl) estEl.textContent = `Thành tiền dự kiến: ${((Number(qtyEl?.value) || 0) * (Number(priceEl?.value) || 0)).toLocaleString("vi-VN")} đ`; };
    if (qtyEl) qtyEl.oninput = updEst;
    if (priceEl) priceEl.oninput = updEst;
    wrap.querySelector("#fn-cancel").onclick = () => { wrap.remove(); document.removeEventListener("keydown", onEsc); };
    wrap.querySelector("#fn-submit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const batch_code = (wrap.querySelector("#fn-code")?.value || "").trim();
      const name = (wrap.querySelector("#fn-name")?.value || "").trim();
      const unit = (wrap.querySelector("#fn-unit")?.value || "Cái").trim();
      const quantity = Number(qtyEl?.value) || 0;
      const min_qty = Math.max(0, Number(wrap.querySelector("#fn-min")?.value) || 0);
      const location_name = (wrap.querySelector("#fn-loc")?.value || "").trim();
      const notes = (wrap.querySelector("#fn-notes")?.value || "").trim();
      const errName = wrap.querySelector("#fn-err-name");
      const errQty = wrap.querySelector("#fn-err-qty");
      if (errName) errName.style.display = "none";
      if (errQty) errQty.style.display = "none";
      if (!name) { if (errName) { errName.textContent = "Vui lòng nhập tên loại nội thất."; errName.style.display = "block"; } return; }
      if (!Number.isInteger(quantity) || quantity < 1) { if (errQty) { errQty.textContent = "Số lượng phải là số nguyên >= 1."; errQty.style.display = "block"; } return; }
      b.disabled = true;
      b.textContent = "Đang lưu...";
      api("/api/furniture", { method: "POST", body: JSON.stringify({ batch_code, name, unit, quantity, min_qty, location_name, notes }) })
        .then(() => { wrap.remove(); document.removeEventListener("keydown", onEsc); M.toast("Đã tạo lô nội thất."); M.refresh(); })
        .catch((e) => M.toast(e.message))
        .finally(() => { b.disabled = false; b.textContent = "Lưu lô"; });
    };
  });

  window.__printFurnVoucher = (l) => {
    const ACT = { in: "Phiếu nhập thêm", out: "Phiếu xuất lô", return: "Phiếu thu hồi", adjust: "Phiếu điều chỉnh", stocktake: "Phiếu kiểm kê", repair_done: "Phiếu hoàn tất sửa", dispose_damaged: "Phiếu thanh lý" };
    const sIso = l.created_at ? (/[zZ]|[+-]\d{2}:\d{2}$/.test(String(l.created_at)) ? String(l.created_at) : `${l.created_at}Z`) : "";
    const timeStr = sIso ? new Date(sIso).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false }) : "—";
    const w = window.open("", "_blank", "width=760,height=640");
    if (!w) return M.toast("Trình duyệt đang chặn popup in phiếu.");
    w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${M.esc(l.voucher_code || "Phiếu kho")}</title>
      <style>body{font-family:Arial,sans-serif;padding:28px;color:#111}h2{margin:0 0 6px}table{width:100%;border-collapse:collapse;margin:16px 0}td,th{border:1px solid #cbd5e1;padding:8px 10px;text-align:left}.sig{display:flex;justify-content:space-between;margin-top:36px;text-align:center}.sig div{width:42%}</style></head><body>
      <h2>${M.esc(ACT[l.action] || "BIÊN BẢN KHO NỘI THẤT")}</h2>
      <div>Mã chứng từ: <b>${M.esc(l.voucher_code || "—")}</b> · Thời gian: <b>${M.esc(timeStr)}</b></div>
      <table>
        <tr><th>Mã lô</th><td>${M.esc(l.batch_code || "—")}</td><th>Tên nội thất</th><td>${M.esc(l.batch_name || "—")}</td></tr>
        <tr><th>Số lượng</th><td><b>${l.quantity}</b></td><th>Tồn sau</th><td>${l.balance_after}</td></tr>
        <tr><th>Nhân viên / Vị trí</th><td>${M.esc(l.employee_name || l.location_name || "—")}</td><th>Người thực hiện</th><td>${M.esc(l.actor || "—")}</td></tr>
        <tr><th>Ghi chú</th><td colspan="3">${M.esc(l.note || "—")}</td></tr>
      </table>
      <div class="sig"><div><b>Người giao / Lập phiếu</b><br><br><br>....................</div><div><b>Người nhận / Xác nhận</b><br><br><br>....................</div></div>
      <script>window.onload=()=>window.print();<\/script></body></html>`);
    w.document.close();
  };

  M.action("furn-stocktake", (el, arg) => {
    const [id, curAvail] = arg.split(":");
    const avail = Number(curAvail) || 0;
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Kiểm kê nhanh lô nội thất</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Số lượng thực tế tại kho * (Khả dụng sổ: ${avail}) <span id="fs-diff" class="mono" style="margin-left:6px;color:#2563eb">(Lệch: 0)</span></label><input id="fs-qty" type="number" min="0" value="${avail}" class="input" style="width:100%"></div>
        <div><label class="small muted">Lý do chênh lệch (bắt buộc nếu lệch)</label><input id="fs-note" class="input" style="width:100%" placeholder="VD: Kiểm kê định kỳ"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="fs-cancel" class="btn">Hủy</button>
        <button id="fs-submit" class="btn primary">Lưu kiểm kê</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    const qtyEl = wrap.querySelector("#fs-qty");
    const diffEl = wrap.querySelector("#fs-diff");
    if (qtyEl && diffEl) qtyEl.oninput = () => { const d = (Number(qtyEl.value) || 0) - avail; diffEl.textContent = `(Lệch: ${d > 0 ? "+" : ""}${d})`; };
    wrap.querySelector("#fs-cancel").onclick = () => wrap.remove();
    wrap.querySelector("#fs-submit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const quantity = Number(qtyEl?.value);
      const note = (wrap.querySelector("#fs-note")?.value || "").trim() || "Kiểm kê định kỳ";
      if (isNaN(quantity) || quantity < 0) return M.toast("Số lượng thực tế không hợp lệ.");
      if (quantity !== avail && note === "Kiểm kê định kỳ") return M.toast("Vui lòng nhập lý do chênh lệch.");
      b.disabled = true;
      api(`/api/furniture/${id}/adjust`, { method: "POST", body: JSON.stringify({ action: "stocktake", quantity, note }) })
        .then(() => { wrap.remove(); M.toast("Đã lưu phiếu kiểm kê."); M.refresh(); })
        .catch((e) => M.toast(e.message))
        .finally(() => { b.disabled = false; });
    };
  });

  M.action("furn-damaged", (el, arg) => {
    const [id, curDmg] = arg.split(":");
    const maxDmg = Number(curDmg) || 0;
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">Xử lý lô Chờ sửa / Hỏng (Tối đa: ${maxDmg})</h3>
      <div style="display:grid;gap:10px">
        <div><label class="small muted">Hướng xử lý *</label><select id="fd-act" class="input" style="width:100%"><option value="repair_done">Đã sửa xong → về Khả dụng</option><option value="dispose_damaged">Chuyển thanh lý (giảm tổng SL)</option></select></div>
        <div><label class="small muted">Số lượng *</label><input id="fd-qty" type="number" min="1" max="${maxDmg}" value="${maxDmg}" class="input" style="width:100%"></div>
        <div><label class="small muted">Ghi chú</label><input id="fd-note" class="input" style="width:100%" placeholder="VD: Đã thay chân ghế / Hỏng không sửa được"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="fd-cancel" class="btn">Hủy</button>
        <button id="fd-submit" class="btn primary">Xác nhận</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    wrap.querySelector("#fd-cancel").onclick = () => wrap.remove();
    wrap.querySelector("#fd-submit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const action = wrap.querySelector("#fd-act")?.value || "repair_done";
      const quantity = Number(wrap.querySelector("#fd-qty")?.value) || 0;
      const note = (wrap.querySelector("#fd-note")?.value || "").trim() || (action === "repair_done" ? "Đã sửa xong" : "Chuyển thanh lý");
      if (quantity <= 0 || quantity > maxDmg) return M.toast(`Số lượng phải từ 1 đến ${maxDmg}.`);
      b.disabled = true;
      api(`/api/furniture/${id}/adjust`, { method: "POST", body: JSON.stringify({ action, quantity, note }) })
        .then(() => { wrap.remove(); M.toast("Đã xử lý lô chờ sửa / hỏng."); M.refresh(); })
        .catch((e) => M.toast(e.message))
        .finally(() => { b.disabled = false; });
    };
  });

  M.action("furn-holders", async (el, id) => {
    let list = [];
    try { list = await api(`/api/furniture/${id}/holdings`); } catch (_) {}
    const fmtT = (iso) => {
      if (!iso) return "—";
      const sIso = /[zZ]|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
      const d = new Date(sIso);
      return isNaN(d.getTime()) ? String(iso).slice(0, 16).replace("T", " ") : d.toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false });
    };
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:620px;max-width:95vw;padding:18px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
        <h3 style="margin:0">Sổ đang giữ lô nội thất</h3>
        <button id="fh-close" class="btn">Đóng</button>
      </div>
      ${list.length ? `<table style="width:100%;border-collapse:collapse">
        <thead><tr style="border-bottom:1px solid #e5e7eb;text-align:left"><th style="padding:8px">Đối tượng / Phòng</th><th style="padding:8px">SL giữ</th><th style="padding:8px">Chứng từ</th><th style="padding:8px">Thời gian</th><th style="padding:8px"></th></tr></thead>
        <tbody>${list.map((h) => `<tr style="border-bottom:1px solid #f3f4f6">
          <td style="padding:8px">${M.esc(h.employee_name || h.location_name || "—")}</td>
          <td style="padding:8px"><b>${h.quantity}</b></td>
          <td style="padding:8px"><span class="mono small">${M.esc(h.voucher_code || "—")}</span></td>
          <td style="padding:8px" class="small">${M.esc(fmtT(h.last_at))}</td>
          <td style="padding:8px;text-align:right">${M.btn("Thu hồi", { act: "furn-adj-real", arg: `${id}:return` })}</td>
        </tr>`).join("")}</tbody>
      </table>` : `<div class="empty" style="padding:18px;text-align:center">Chưa có bản ghi đang giữ chi tiết cho lô này.</div>`}
    </div>`;
    document.body.appendChild(wrap);
    wrap.querySelector("#fh-close").onclick = () => wrap.remove();
  });

  M.action("furn-adj-real", async (el, arg) => {
    const [id, action] = arg.split(":");
    let emps = [], locs = [];
    if (action === "out" || action === "return") {
      try { emps = await api("/api/checkout-requests/recipients"); } catch (_) {}
    }
    try { locs = await api("/api/locations"); } catch (_) {}
    const tr = el?.closest("tr");
    const heldQty = Number(tr?.children?.[4]?.textContent?.trim()) || 0;
    const titles = { out: "Xuất lô nội thất", in: "Nhập thêm lô nội thất", return: "Thu hồi lô nội thất" };
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999";
    wrap.innerHTML = `<div class="modal-card panel" style="width:420px;max-width:94vw;padding:18px">
      <h3 style="margin:0 0 12px">${titles[action] || "Điều chỉnh"}</h3>
      <div style="display:grid;gap:10px">
        ${(action === "out" || action === "return") ? `<div><label class="small muted">Nhân viên</label><select id="fa-emp" class="input" style="width:100%"><option value="">-- Theo phòng/vị trí --</option>${emps.map((e) => `<option value="${e.id}">${M.esc(e.label || e.full_name)}</option>`).join("")}</select></div>` : ""}
        <div><label class="small muted">Vị trí / Phòng</label><select id="fa-loc" class="input" style="width:100%"><option value="">-- Giữ nguyên vị trí lô --</option>${(locs || []).map((l) => `<option value="${M.esc(l.name)}">${M.esc(l.name)}</option>`).join("")}</select></div>
        ${action === "return" ? `<div><label class="small muted">Tình trạng khi thu hồi</label><select id="fa-cond" class="input" style="width:100%"><option value="Tốt">Tốt (nhập lại kho)</option><option value="Hỏng">Hỏng (chờ xử lý / thanh lý)</option><option value="Cần sửa">Cần sửa</option></select></div>` : ""}
        <div><label class="small muted">Số lượng *${action === "return" && heldQty > 0 ? ` (Tối đa đang xuất: ${heldQty})` : ""}</label><input id="fa-qty" type="number" min="1"${action === "return" && heldQty > 0 ? ` max="${heldQty}"` : ""} value="1" class="input" style="width:100%"></div>
        <div><label class="small muted">Ghi chú</label><input id="fa-note" class="input" style="width:100%" value="${action === "out" ? "Xuất sử dụng" : action === "return" ? "Thu hồi về kho" : "Nhập thêm kho"}"></div>
      </div>
      <div class="row" style="margin-top:14px;gap:8px;justify-content:flex-end">
        <button id="fa-cancel" class="btn">Hủy</button>
        <button id="fa-submit" class="btn primary">Xác nhận</button>
      </div>
    </div>`;
    document.body.appendChild(wrap);
    wrap.querySelector("#fa-cancel").onclick = () => wrap.remove();
    wrap.querySelector("#fa-submit").onclick = (ev) => {
      const b = ev.currentTarget;
      if (b.disabled) return;
      const quantity = Number(wrap.querySelector("#fa-qty")?.value) || 0;
      const employee_id = Number(wrap.querySelector("#fa-emp")?.value) || null;
      const location_name = (wrap.querySelector("#fa-loc")?.value || "").trim();
      const rawNote = (wrap.querySelector("#fa-note")?.value || "").trim();
      const cond = action === "return" ? (wrap.querySelector("#fa-cond")?.value || "Tốt") : "";
      const note = cond ? `[${cond}] ${rawNote}`.trim() : rawNote;
      if (quantity <= 0) return M.toast("Số lượng phải lớn hơn 0.");
      if (action === "return" && heldQty > 0 && quantity > heldQty) return M.toast(`Số lượng thu hồi không được vượt quá ${heldQty}.`);
      b.disabled = true;
      api(`/api/furniture/${id}/adjust`, { method: "POST", body: JSON.stringify({ action, quantity, employee_id, location_name, note }) })
        .then(() => { wrap.remove(); M.toast("Đã cập nhật lô nội thất."); M.refresh(); })
        .catch((e) => { b.disabled = false; M.toast(e.message); });
    };
  });

  function injectFurnitureNav() {
    setTimeout(() => {
      if (M.me && Array.isArray(M.me.permissions) && !M.me.permissions.includes("asset.view_all")) return;
      const accLink = document.querySelector('a[href="#/accessories"]');
      if (!accLink || document.querySelector('a[href="#/furniture"]')) return;
      const fLink = accLink.cloneNode(true);
      fLink.setAttribute("href", "#/furniture");
      const lbl = fLink.querySelector("span:not(.badge), .nav-label") || fLink;
      if (lbl === fLink) fLink.textContent = "Nội thất theo lô";
      else lbl.textContent = "Nội thất theo lô";
      fLink.classList.toggle("active", location.hash.startsWith("#/furniture"));
      accLink.parentElement.insertBefore(fLink, accLink.nextSibling);
    }, 80);
  }
  window.addEventListener("hashchange", injectFurnitureNav);
  window.addEventListener("load", injectFurnitureNav);
})();
