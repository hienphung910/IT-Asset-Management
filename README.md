# ITAM

Ứng dụng web quản lý tài sản CNTT của công ty: có những thiết bị nào, ai đang giữ, đang ở trạng thái gì.

| Thư mục | Nội dung |
|---|---|
| `server/` | Ứng dụng. Đã có vòng đời, cấp phát tài sản và quét máy qua agent. Nghiệp vụ chưa làm hiện dưới dạng màn mẫu |
| `mockup/` | Mockup bấm được của cả 7 module, chạy bằng dữ liệu mẫu, không cần server. Xem `mockup/README.md` |

## Tính năng

### Tài sản

- Thêm, sửa, tìm theo mã, tên, serial hoặc người giữ. Mã để trống thì tự sinh dạng `TS-000001`.
- Cấp phát cho một nhân viên hoặc một vị trí, thu hồi khi trả.
- Năm trạng thái: Sẵn sàng cấp phát, Đang sử dụng, Đang sửa chữa, Hỏng / Chờ thanh lý, Đã thanh lý. Đã thanh lý là trạng thái cuối.
- Mọi thay đổi được ghi nhật ký kèm tài khoản thao tác.
- Mã QR và tem in cho từng thiết bị.

### Danh mục dùng chung

- Danh mục thiết bị (Laptop, PC, Màn hình…), vị trí, nhân viên.
- Hãng và model nhập cùng nhau hoặc cùng để trống. Form gợi ý các giá trị đã có.
- Danh mục gắn với model: tài sản cùng model chung một danh mục, chưa nhập model thì chưa có danh mục.
- Kiểm tra khi nhập: email đúng dạng và không trùng, họ tên không chứa số, mã và serial không trùng.

### Quét máy qua agent

- Agent trên máy trạm gửi định kỳ CPU, RAM, ổ đĩa, card mạng, hệ điều hành và phần mềm đã cài.
- Server khớp máy với tài sản theo serial, BIOS UUID, MAC rồi tên máy. Máy không khớp chờ xác nhận ở trang Agent.

### Giao diện

- Sáng hoặc tối theo máy, đổi trong trang Cài đặt.
- Thanh bên có màn hình của cả 7 module. Mục chữ đậm màu là màn thật. Mục chữ nhạt là màn mẫu, có dải vàng "BẢN MẪU" ở trên: dữ liệu mẫu, thao tác không được lưu.
- Ô "Xem bản mẫu với vai trò" trên dải vàng không ảnh hưởng tới quyền của tài khoản đang đăng nhập.

## Vai trò

| Vai trò | Quyền |
|---|---|
| Quản trị hệ thống | Toàn quyền: tài sản, trạng thái, danh mục, vị trí, duyệt, khóa và đổi vai trò tài khoản |
| Quản trị hạ tầng | Xem toàn bộ, cấp và thu hồi mã kết nạp, thu hồi agent, gắn máy do agent báo cáo vào tài sản có sẵn |
| Quản lý tài sản | Xem toàn bộ, thêm và sửa tài sản, đổi trạng thái (kể cả thanh lý), cấp phát và thu hồi, thêm và sửa nhân viên, tạo tài sản từ máy do agent báo cáo hoặc gắn máy đó vào tài sản có sẵn |
| Helpdesk | Xem toàn bộ, để tra cứu thiết bị và lịch sử của người báo lỗi |
| Kiểm toán | Xem toàn bộ, không sửa gì |
| Nhân viên | Chỉ xem tài sản đang giao cho mình |

- Ai cũng tự đăng ký được với mọi vai trò trừ Quản trị hệ thống. Tài khoản mới chờ quản trị hệ thống duyệt, lúc duyệt có thể đổi vai trò.
- Tài khoản quản trị đầu tiên lấy từ `.env`.
- Nhân viên là người nhận tài sản, không cần tài khoản. Tài khoản vai trò Nhân viên phải được nối với một hồ sơ nhân viên ở trang Tài khoản mới thấy tài sản của mình.
- Tài khoản đã thao tác trên tài sản hoặc đã tạo mã kết nạp chỉ khóa được, không xóa được.
- Cài đặt (họ tên, mật khẩu, giao diện) và Đăng xuất nằm ở menu tên người dùng, góc phải thanh trên.
- Bảng quyền đầy đủ nằm ở trang Tài khoản.

## Công nghệ

- Python 3.10+, FastAPI, SQLAlchemy 2.0, Uvicorn
- MySQL 8.0
- HTML, CSS, JavaScript thuần
- Argon2id (băm mật khẩu), `qrcode` (mã QR)

## Chạy ứng dụng

Cần Python 3.10+, MySQL 8.0 và Git. Lệnh viết cho PowerShell. Trên macOS hoặc Linux, thay `.venv\Scripts\python` bằng `.venv/bin/python` và `Copy-Item` bằng `cp`.

1. Tải code:

   ```powershell
   git clone https://github.com/hienphung910/IT-Asset-Management.git
   cd IT-Asset-Management\server
   ```

2. Tạo môi trường Python và cài thư viện:

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

3. Tạo file cấu hình:

   ```powershell
   Copy-Item .env.example .env
   ```

   Trong `.env`, điền `DB_PASSWORD` (mật khẩu MySQL) và `ADMIN_PASSWORD` (mật khẩu admin đầu tiên, ít nhất 8 ký tự).

4. Bật MySQL bằng PowerShell quyền Administrator. Tên service có thể khác `MySQL80`:

   ```powershell
   Start-Service MySQL80
   ```

5. Chạy server:

   ```powershell
   .venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
   ```

6. Mở http://127.0.0.1:8000, đăng nhập bằng `ADMIN_USERNAME` (mặc định `admin`) và `ADMIN_PASSWORD`. Lần chạy đầu server tự tạo database `itam`, các bảng, 5 danh mục mặc định và tài khoản admin. Tài liệu API ở http://127.0.0.1:8000/docs.

Không có MySQL: thêm `DATABASE_URL=sqlite:///test.db` vào `.env` và bỏ bước 4.

Lỗi lúc khởi động:

| Thông báo | Cách xử lý |
|---|---|
| "Không kết nối được MySQL" | Bật MySQL, kiểm tra mật khẩu trong `.env` |
| "Hệ thống chưa có tài khoản admin" | Điền `ADMIN_PASSWORD` trong `.env` rồi chạy lại |

`ADMIN_USERNAME` và `ADMIN_PASSWORD` chỉ được dùng khi database chưa có admin. Sửa về sau không đổi mật khẩu của tài khoản đã tạo.

## Mockup

Mở `mockup/index.html`, hoặc chạy lệnh dưới rồi vào http://127.0.0.1:8765:

```powershell
python -m http.server 8765 --bind 127.0.0.1 --directory mockup
```

Mockup không gọi server, mọi thao tác mất khi tải lại trang. Cách duyệt xem `mockup/README.md`.

Các màn này cũng có trong ứng dụng dưới dạng màn mẫu (`server/static/mock/`). Thư mục `mockup/` giữ lại để trình bày và không cập nhật theo ứng dụng.

## Agent quét máy

Agent là tệp `server/agent/itam_agent.py`, cần Python 3.8+ trên máy trạm, không cần thư viện ngoài. Máy trạm tải nó từ server ở `/api/agent/script`.

1. Đăng nhập bằng Quản trị hệ thống hoặc Quản trị hạ tầng, vào trang Agent, bấm "Tạo mã kết nạp". Mã chỉ hiện một lần, kèm các lệnh dưới đây đã điền sẵn.

2. Trên máy cần quản lý, thay `ĐỊA_CHỈ_SERVER` và `MÃ_KẾT_NẠP` bằng giá trị thật (không thêm dấu ngoặc nhọn) rồi chạy.

   Linux và macOS, dùng `sudo` để đọc được serial và BIOS UUID:

   ```bash
   curl -fsSLo itam_agent.py http://ĐỊA_CHỈ_SERVER:8000/api/agent/script
   sudo python3 itam_agent.py enroll --server http://ĐỊA_CHỈ_SERVER:8000 --code MÃ_KẾT_NẠP
   sudo python3 itam_agent.py run
   ```

   Windows, PowerShell quyền Administrator:

   ```powershell
   Invoke-WebRequest http://ĐỊA_CHỈ_SERVER:8000/api/agent/script -OutFile itam_agent.py
   python itam_agent.py enroll --server http://ĐỊA_CHỈ_SERVER:8000 --code MÃ_KẾT_NẠP
   python itam_agent.py run
   ```

3. Quay lại trang Agent. Máy trùng serial với một tài sản thì tự gắn. Máy còn lại nằm ở "Máy chờ xác nhận": bấm "Tạo tài sản" hoặc "Gắn vào tài sản có sẵn". Cấu hình và phần mềm hiện ở khối "Hồ sơ kỹ thuật" của tài sản.

Lưu ý:

- `run` gửi báo cáo theo chu kỳ của server (mặc định 6 giờ, đổi bằng `AGENT_REPORT_INTERVAL_MINUTES` trong `.env`). `run --once` gửi một lần rồi thoát, hợp với cron hoặc Task Scheduler.
- Agent chưa tự cài thành dịch vụ. Muốn chạy lại sau khi khởi động máy thì đặt bằng systemd, cron hoặc Task Scheduler.
- `python itam_agent.py show` in dữ liệu sẽ gửi mà không gửi đi. Agent chỉ đọc cấu hình máy, tên và phiên bản phần mềm, không đọc tệp hay dữ liệu cá nhân.
- Khóa của agent lưu ở `/etc/itam-agent/config.json` (chạy bằng root) hoặc `%ProgramData%\ITAM-Agent\config.json` (Windows), đổi bằng `--config`. Thu hồi agent ở trang Agent thì khóa hết hiệu lực ngay.
- Chạy thật nên dùng HTTPS. Với `http://` agent vẫn chạy và in cảnh báo. Server dùng chứng chỉ tự ký thì thêm `--ca-file` kèm đường dẫn tệp CA khi kết nạp.
- Agent mới chạy thật trên Linux. Phần Windows và macOS chưa thử trên máy thật.

## Nâng cấp từ bản cũ

Server không tự sửa bảng đã có. Database tạo trước khi có sáu vai trò cần chạy hai lệnh sau một lần, hoặc xóa đi để server tạo lại:

```sql
ALTER TABLE user ADD COLUMN employee_id INT NULL,
  ADD UNIQUE KEY uq_user_employee (employee_id),
  ADD CONSTRAINT fk_user_employee FOREIGN KEY (employee_id) REFERENCES employee(id);
UPDATE user SET role = 'auditor' WHERE role = 'staff';
```

Vai trò `staff` cũ nay là Kiểm toán (`auditor`), quyền giữ nguyên. Ba bảng của agent (`enrollment_code`, `agent`, `asset_software`) server tự tạo khi khởi động.

## Cấu trúc thư mục

```
server/
  app/                 API, bảng dữ liệu, quy tắc cấp phát và thu hồi
  agent/               agent chạy trên máy trạm
  static/              giao diện web
    index.html         nạp các tệp dưới đây theo thứ tự
    style.css          bảng màu, khung trang, thành phần dùng chung
    core.js            khung trang, thanh bên, điều hướng, bộ hàm M.*
    app.js, app.css    màn thật
    mock/              màn mẫu và dữ liệu mẫu
  requirements.txt     thư viện Python
mockup/
  index.html           mở tệp này để xem mockup
  css/, js/            giao diện và màn hình mẫu theo từng module
  README.md            cách duyệt mockup
```
