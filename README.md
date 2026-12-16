# ITAM

Ứng dụng web quản lý tài sản CNTT của công ty: có những thiết bị nào, ai đang giữ, đang ở trạng thái gì.

| Thư mục | Nội dung |
|---|---|
| `server/` | Ứng dụng. Đã có vòng đời, cấp phát tài sản và quét máy qua agent. Nghiệp vụ chưa làm hiện dưới dạng màn mẫu |
| `mockup/` | Mockup bấm được của cả 7 module, dùng dữ liệu mẫu, để trình bày. Xem `mockup/README.md` |

## Tính năng

### Tài sản

- Thêm, sửa, tìm theo mã, tên, serial, hãng, model hoặc người giữ (gõ nhiều từ thì tài sản phải khớp đủ các từ, không cần liền nhau). Mã để trống thì tự sinh dạng `TS-000001`.
- Cấp phát cho một nhân viên hoặc một vị trí, thu hồi khi trả. Ai đang giữ tài sản nào nằm ở bảng riêng `asset_assignment` (bảng "đang sử dụng"), không nằm trong bảng tài sản.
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
- Trên Windows, agent là một tệp `itam-agent.exe` không cần Python. Nó tự cài thành dịch vụ chạy ngầm và tự chạy mỗi khi bật máy.
- Server khớp máy với tài sản theo serial, BIOS UUID, MAC rồi tên máy. Máy không khớp chờ xác nhận ở trang Agent.

### Giao diện

- Sáng hoặc tối theo máy, đổi trong trang Cài đặt.
- Thanh bên có màn hình của cả 7 module. Mục chữ đậm màu là màn thật. Mục chữ nhạt là màn mẫu, có dải vàng "BẢN MẪU" ở trên: dữ liệu mẫu, thao tác không được lưu.

## Vai trò

| Vai trò | Quyền |
|---|---|
| Quản trị hệ thống | Toàn quyền: tài sản, trạng thái, danh mục, vị trí, duyệt, khóa và đổi vai trò tài khoản |
| Quản trị hạ tầng | Xem toàn bộ, cấp và thu hồi mã kết nạp, thu hồi agent, gắn máy do agent báo cáo vào tài sản có sẵn |
| Quản lý tài sản | Xem toàn bộ, thêm và sửa tài sản, đổi trạng thái (kể cả thanh lý), cấp phát và thu hồi, thêm và sửa nhân viên, tạo tài sản từ máy do agent báo cáo hoặc gắn máy đó vào tài sản có sẵn |
| Helpdesk | Xem toàn bộ, không sửa |
| Kiểm toán | Xem toàn bộ, không sửa |
| Nhân viên | Chỉ xem tài sản đang giao cho mình |

- Ai cũng tự đăng ký được với mọi vai trò trừ Quản trị hệ thống. Tài khoản mới chờ quản trị hệ thống duyệt, lúc duyệt có thể đổi vai trò.
- Tài khoản quản trị đầu tiên lấy từ `.env`.
- Tài khoản vai trò Nhân viên phải được nối với một hồ sơ nhân viên ở trang Tài khoản mới thấy tài sản của mình.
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

`ADMIN_USERNAME` và `ADMIN_PASSWORD` chỉ có tác dụng khi database chưa có admin.

## Mockup

Mở `mockup/index.html`, hoặc chạy lệnh dưới rồi vào http://127.0.0.1:8765:

```powershell
python -m http.server 8765 --bind 127.0.0.1 --directory mockup
```

Cách duyệt xem `mockup/README.md`. Các màn này cũng có trong ứng dụng dưới dạng màn mẫu (`server/static/mock/`).

## Agent quét máy

Agent chạy trên máy trạm, gửi định kỳ cấu hình máy và phần mềm đã cài về server. Có hai bản:

| Bản | Dùng cho | Cách chạy |
|---|---|---|
| `itam-agent.exe` | Windows, không cần Python | Tự cài thành dịch vụ "ITAM Agent": chạy ngầm, tự chạy mỗi khi bật máy |
| `server/agent/itam_agent.py` | Linux, macOS (Python 3.8+) | Chạy bằng lệnh. Muốn tự chạy khi bật máy thì đặt bằng systemd, cron hoặc launchd |

### Tạo bộ cài cho Windows

`itam-agent.exe` không nằm trong git. Tạo nó một lần trên một máy Windows có Python 3.9+. Lần đầu cần mạng để tải PyInstaller và pywin32 vào môi trường riêng `server/agent/build/venv`.

```powershell
cd server
python agent\build.py
```

Kết quả nằm ở `server/agent/dist/itam-agent.exe`. Server phát tệp này ở `/api/agent/download/windows`, và trang Agent hiện nút tải khi tệp đã có. Sửa `itam_agent.py` thì chạy lại lệnh trên.

### Cài agent

1. Đăng nhập bằng Quản trị hệ thống hoặc Quản trị hạ tầng, vào trang Agent, bấm "Tạo mã kết nạp". Mã hiện kèm các lệnh dưới đây đã điền sẵn. Về sau vẫn xem lại được: bảng Mã kết nạp có nút "Sao chép mã" và "Lệnh cài" cho từng mã còn dùng được.

2. Trên máy cần quản lý, thay `ĐỊA_CHỈ_SERVER` và `MÃ_KẾT_NẠP` bằng giá trị thật (không thêm dấu ngoặc nhọn) rồi chạy.

   Windows, PowerShell quyền Administrator:

   ```powershell
   cd $env:TEMP
   curl.exe -fsSLo itam-agent.exe http://ĐỊA_CHỈ_SERVER:8000/api/agent/download/windows
   .\itam-agent.exe install --server http://ĐỊA_CHỈ_SERVER:8000 --code MÃ_KẾT_NẠP
   ```

   `cd $env:TEMP` để tệp tải về không nằm trong `C:\Windows\System32`, thư mục mặc định của PowerShell quyền Administrator. Thay cho các lệnh trên, có thể tải `itam-agent.exe` bằng nút trên trang Agent rồi bấm đúp, đồng ý cho chạy bằng quyền Administrator, nhập địa chỉ server và mã kết nạp.

   Linux và macOS:

   ```bash
   curl -fsSLo itam_agent.py http://ĐỊA_CHỈ_SERVER:8000/api/agent/script
   sudo python3 itam_agent.py enroll --server http://ĐỊA_CHỈ_SERVER:8000 --code MÃ_KẾT_NẠP
   sudo python3 itam_agent.py run
   ```

3. Quay lại trang Agent. Máy trùng serial với một tài sản thì tự gắn. Máy còn lại nằm ở "Máy chờ xác nhận": bấm "Tạo tài sản" hoặc "Gắn vào tài sản có sẵn". Cấu hình và phần mềm hiện ở khối "Hồ sơ kỹ thuật" của tài sản.

### Agent trên Windows

Lệnh `install` kết nạp máy, chép chương trình vào `C:\Program Files\ITAM Agent\` rồi tạo dịch vụ `ITAMAgent` (tên hiện trong services.msc: "ITAM Agent"). Dịch vụ:

- chạy bằng tài khoản SYSTEM, không có cửa sổ;
- tự khởi động khi bật máy, trễ khoảng 2 phút để mạng kịp sẵn sàng;
- bị lỗi thì Windows chạy lại sau 1 phút;
- ghi nhật ký vào `C:\ProgramData\ITAM-Agent\agent.log`, tối đa 4 tệp 1 MB.

Cấu hình (có khóa của agent) và nhật ký nằm ở `C:\ProgramData\ITAM-Agent\`. Chỉ SYSTEM và nhóm Administrators đọc được thư mục này: `install` tạo nó với quyền đã khóa sẵn rồi mới ghi khóa vào. Người dùng thường tạo được thư mục con trong ProgramData, nên nếu thư mục này đã có mà không do `install` tạo, `install` không dùng cấu hình trong đó mà chuyển nó sang `ITAM-Agent.khong-dung-<thời điểm>` rồi kết nạp lại từ đầu.

Các lệnh, chạy trong PowerShell quyền Administrator. Lệnh có `.\` chạy bản exe trong thư mục hiện tại (bản vừa tải). Bản đã cài nằm ở `C:\Program Files\ITAM Agent\itam-agent.exe`; gọi nó trong PowerShell phải có `&` phía trước, như dòng đầu.

| Lệnh | Tác dụng |
|---|---|
| `& "C:\Program Files\ITAM Agent\itam-agent.exe" status` | Trạng thái dịch vụ, server, số agent và 15 dòng nhật ký gần nhất |
| `.\itam-agent.exe install` | Cài lại hoặc nâng cấp lên bản exe mới. Agent cũ còn hiệu lực thì giữ nguyên, không cần mã. Agent cũ đã bị thu hồi thì cần `--server` và `--code` để kết nạp lại |
| `.\itam-agent.exe uninstall` | Gỡ dịch vụ và chương trình, giữ cấu hình để cài lại không phải kết nạp lại |
| `.\itam-agent.exe uninstall --purge` | Gỡ cả cấu hình và nhật ký |
| `.\itam-agent.exe show` | In dữ liệu agent sẽ gửi |

Lưu ý:

- Agent gửi báo cáo theo chu kỳ của server (mặc định 6 giờ, đổi bằng `AGENT_REPORT_INTERVAL_MINUTES` trong `.env`). Trên Linux và macOS, `run --once` gửi một lần rồi thoát, hợp với cron.
- Thu hồi agent ở trang Agent thì khóa của nó hết hiệu lực ngay và dịch vụ Windows tự dừng. Muốn dùng lại máy đó: chạy lại `install` với `--server` và một mã kết nạp mới, hoặc bấm đúp exe rồi nhập mã. Muốn đổi sang server khác: `uninstall --purge` rồi `install`.
- Gỡ bằng chính bản trong Program Files thì tệp exe đang chạy chỉ bị xóa khi khởi động lại máy. Cài lại trước lúc đó vẫn được.
- Trên Windows, kết nạp bằng `install`. Lệnh `enroll` không ghi vào `C:\ProgramData\ITAM-Agent`, chỉ dùng kèm `--config` khi chạy thử.
- `itam-agent.exe show` hoặc `python itam_agent.py show` in dữ liệu agent sẽ gửi: cấu hình máy, tên và phiên bản phần mềm.
- Trên Linux, khóa của agent lưu ở `/etc/itam-agent/config.json` (chạy bằng root), đổi bằng `--config`.
- Phần mềm cài riêng cho một người dùng Windows chỉ được báo khi người đó đang đăng nhập.
- `itam-agent.exe` chưa được ký số, nên SmartScreen hoặc phần mềm diệt virus có thể cảnh báo khi tải và chạy lần đầu. Triển khai thật nên ký số bộ cài.
- Chạy thật nên dùng HTTPS. Server dùng chứng chỉ tự ký thì thêm `--ca-file` kèm đường dẫn tệp CA khi kết nạp hoặc cài.
- Agent đã chạy thật trên Linux. Trên Windows 11, phần thu thập và gửi báo cáo của `itam-agent.exe` (`show`, `enroll`, `run`) đã chạy thật; phần dịch vụ (`install`, `uninstall`, tự chạy khi bật máy) mới được thử từng phần khi không có quyền Administrator, chưa cài thật lần nào. macOS chưa thử trên máy thật.

## Sơ đồ cơ sở dữ liệu

`docs/SoDoERD.html` là sơ đồ ERD vẽ theo kiểu MySQL Workbench, mở bằng trình duyệt: phóng to, thu nhỏ, rê chuột lên một bảng để xem các quan hệ của nó. `docs/SoDoERD.svg` là riêng sơ đồ, để chèn vào báo cáo. Đổi bảng thì vẽ lại bằng `docs/gen_erd.py` (chạy ở thư mục gốc repo bằng python của `server/.venv`); bảng hay khóa ngoại mới cần thêm vị trí trong `LAYOUT` và đường nối trong `ROUTES` của tệp đó.

## Nâng cấp từ bản cũ

### Tách người giữ ra bảng `asset_assignment`

Database tạo trước thay đổi này còn hai cột `assigned_employee_id`, `assigned_location_id` trong bảng `asset`, và server sẽ dừng lúc khởi động kèm hướng dẫn. Tắt server, sao lưu database, rồi chạy một lần trong thư mục `server/`:

```powershell
.venv\Scripts\python migrate_asset_assignment.py
```

Trên Linux/macOS dùng `.venv/bin/python`. Script tạo bảng `asset_assignment`, chép người giữ của các tài sản đang cấp phát sang đó (thời điểm giao lấy từ lần cấp phát gần nhất trong nhật ký), rồi xóa hai cột cũ. Chạy lại không sao: phần đã chuyển thì bỏ qua. Script chạy được với cả MySQL và SQLite.

### Sáu vai trò

Database tạo trước khi có sáu vai trò: chạy hai lệnh sau một lần, hoặc xóa database để server tạo lại.

```sql
ALTER TABLE user ADD COLUMN employee_id INT NULL,
  ADD UNIQUE KEY uq_user_employee (employee_id),
  ADD CONSTRAINT fk_user_employee FOREIGN KEY (employee_id) REFERENCES employee(id);
UPDATE user SET role = 'auditor' WHERE role = 'staff';
```

Vai trò `staff` cũ nay là Kiểm toán (`auditor`), quyền giữ nguyên.

## Cấu trúc thư mục

```
server/
  app/                 API, bảng dữ liệu, quy tắc cấp phát và thu hồi
  migrate_asset_assignment.py  chuyển database cũ sang bảng asset_assignment (chạy một lần)
  agent/               agent chạy trên máy trạm và script đóng gói itam-agent.exe (build.py)
  static/              giao diện web
    index.html         nạp các tệp dưới đây theo thứ tự
    style.css          bảng màu, khung trang, thành phần dùng chung
    core.js            khung trang, thanh bên, điều hướng, bộ hàm M.*
    app.js, app.css    màn thật
    mock/              màn mẫu và dữ liệu mẫu
  requirements.txt     thư viện Python
docs/
  SoDoERD.html         sơ đồ ERD (mở bằng trình duyệt), SoDoERD.svg để chèn vào báo cáo
  gen_erd.py           vẽ lại sơ đồ từ các model
mockup/
  index.html           mở tệp này để xem mockup
  css/, js/            giao diện và màn hình mẫu theo từng module
  README.md            cách duyệt mockup
```
