# ITAM

Ứng dụng web quản lý tài sản CNTT trong công ty: công ty đang có những thiết bị nào, ai đang giữ từng thiết bị và thiết bị đó đang ở trạng thái gì.

Repo có hai phần:

| Phần | Thư mục | Là gì |
|---|---|---|
| Ứng dụng | `server/` | Bản chạy thật. Hiện làm phần vòng đời và cấp phát tài sản, cùng phần quét máy qua agent. Giao diện đã có sẵn khung của cả 7 module: phần chưa làm hiện dưới dạng màn mẫu |
| Mockup giao diện | `mockup/` | Bản thiết kế bấm được của toàn bộ hệ thống (7 module), chỉ có dữ liệu mẫu, không cần server. Dùng để trình bày. Xem `mockup/README.md` |

## Ứng dụng làm được gì

**Tài sản**

- Thêm, sửa và tìm tài sản theo mã, tên, serial hoặc người đang giữ. Để trống mã thì hệ thống tự tạo mã dạng `TS-000001`.
- Cấp phát tài sản cho một nhân viên hoặc một vị trí, và thu hồi khi trả lại.
- Năm trạng thái: Sẵn sàng cấp phát, Đang sử dụng, Đang sửa chữa, Hỏng / Chờ thanh lý, Đã thanh lý. Tài sản đã thanh lý thì không đổi trạng thái được nữa.
- Mỗi lần thêm, sửa, cấp phát, thu hồi hay đổi trạng thái đều ghi vào nhật ký của tài sản, kèm tài khoản đã thao tác.
- Mỗi tài sản có mã QR và tem để in dán lên thiết bị.

**Danh mục dùng chung**

- Quản lý danh mục thiết bị (Laptop, PC, Màn hình…), vị trí và danh sách nhân viên.
- Hãng và model lưu riêng, form tài sản gợi ý các giá trị đã nhập. Hai ô này đi cùng nhau: nhập cả hai hoặc để trống cả hai.
- Danh mục thuộc về model, không thuộc từng tài sản: mọi tài sản cùng model có cùng danh mục, và tài sản chưa nhập hãng, model thì chưa có danh mục.
- Dữ liệu nhập được kiểm tra: email đúng dạng và không trùng giữa hai nhân viên, họ tên không chứa số, mã và serial không trùng.

**Quét máy qua agent**

- Agent cài trên máy trạm tự gửi cấu hình về server theo chu kỳ: CPU, RAM, ổ đĩa, card mạng, hệ điều hành và phần mềm đã cài.
- Server tự khớp máy với tài sản đã có theo serial, BIOS UUID, MAC rồi tên máy. Máy không khớp thì chờ người xác nhận ở trang Agent.

**Tài khoản**

- Phải đăng nhập mới dùng được. Mỗi tài khoản có một trong sáu vai trò (bảng dưới).
- Giao diện theo cài đặt sáng/tối của máy, đổi được trong trang Cài đặt.

**Màn thật và màn mẫu**

Thanh bên liệt kê màn hình của cả 7 module. Mục chữ màu đậm là màn đã có tính năng thật, đọc và ghi dữ liệu qua server. Mục chữ màu nhạt là màn mẫu của nghiệp vụ chưa làm: trên cùng có dải vàng "BẢN MẪU", dữ liệu là dữ liệu mẫu, thao tác không được lưu và mất khi tải lại trang. Ô "Xem bản mẫu với vai trò" trên dải vàng chỉ đổi cách màn mẫu hiển thị, không đổi quyền của tài khoản đang đăng nhập.

## Tài khoản và vai trò

| Vai trò | Được làm gì |
|---|---|
| Quản trị hệ thống | Toàn quyền: tài sản, trạng thái, danh mục, vị trí, duyệt, khóa và đổi vai trò tài khoản |
| Quản trị hạ tầng | Xem toàn bộ, cấp và thu hồi mã kết nạp, thu hồi agent, gắn máy do agent báo cáo vào tài sản có sẵn |
| Quản lý tài sản | Xem toàn bộ, thêm và sửa tài sản, đổi trạng thái (kể cả thanh lý), cấp phát và thu hồi, thêm và sửa nhân viên, tạo tài sản từ máy do agent báo cáo hoặc gắn máy đó vào tài sản có sẵn |
| Helpdesk | Xem toàn bộ, để tra cứu thiết bị và lịch sử của người báo lỗi |
| Kiểm toán | Xem toàn bộ, không sửa gì |
| Nhân viên | Chỉ xem tài sản đang giao cho chính mình |

- Ai cũng tự đăng ký được và chọn vai trò mong muốn (trừ Quản trị hệ thống). Tài khoản mới phải chờ quản trị hệ thống duyệt mới đăng nhập được; khi duyệt có thể đổi vai trò.
- Tài khoản quản trị đầu tiên lấy từ `.env`.
- Tài khoản đăng nhập khác với mục Nhân viên trên thanh bên. Nhân viên là danh sách người nhận tài sản, không cần có tài khoản. Quản trị hệ thống nối một tài khoản với một hồ sơ nhân viên ở trang Tài khoản; tài khoản vai trò Nhân viên phải được nối thì mới thấy tài sản của mình.
- Tài khoản đã từng thao tác trên tài sản hoặc đã tạo mã kết nạp thì không xóa được, chỉ khóa được, để nhật ký luôn còn tên người làm.
- Bấm vào tên mình ở góc phải thanh trên để mở Cài đặt (đổi họ tên, mật khẩu, giao diện) và Đăng xuất.
- Trang Tài khoản có bảng quyền theo vai trò đúng như server đang áp dụng.

## Công nghệ

Server viết bằng Python (FastAPI, SQLAlchemy 2.0), dữ liệu lưu trong MySQL 8.0. Giao diện là HTML, CSS và JavaScript thuần do chính server phục vụ, nên không cần Node.js và không có bước build.

## Chạy ứng dụng

Máy cần Python 3.10 trở lên, MySQL 8.0 (và mật khẩu của user `root`) cùng Git. Các lệnh dưới dùng PowerShell trên Windows. Trên macOS hoặc Linux, thay `.venv\Scripts\python` bằng `.venv/bin/python` và `Copy-Item` bằng `cp`.

1. Tải code về và vào thư mục `server`:

   ```powershell
   git clone https://github.com/hienphung910/IT-Asset-Management.git
   cd IT-Asset-Management\server
   ```

2. Tạo môi trường Python riêng rồi cài thư viện:

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

3. Tạo file cấu hình từ file mẫu:

   ```powershell
   Copy-Item .env.example .env
   ```

   Mở `.env`, điền mật khẩu MySQL vào `DB_PASSWORD=` và đặt mật khẩu cho tài khoản admin đầu tiên ở `ADMIN_PASSWORD=` (ít nhất 8 ký tự). File này chứa mật khẩu nên không đưa lên Git, mỗi máy tự tạo.

4. Bật MySQL. Mở PowerShell bằng quyền Administrator rồi chạy lệnh dưới (tên service có thể khác `MySQL80` nếu cài MySQL theo cách khác):

   ```powershell
   Start-Service MySQL80
   ```

5. Chạy server, vẫn trong thư mục `server`:

   ```powershell
   .venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
   ```

6. Mở http://127.0.0.1:8000. Ở lần chạy đầu, server tự tạo database `itam`, các bảng, 5 danh mục mặc định và tài khoản admin. Đăng nhập bằng `ADMIN_USERNAME` (mặc định `admin`) và `ADMIN_PASSWORD` trong `.env`. Tài liệu API tự sinh ở http://127.0.0.1:8000/docs.

**Chạy thử không cần MySQL:** thêm dòng `DATABASE_URL=sqlite:///test.db` vào `.env` rồi bỏ qua bước 4. Dữ liệu nằm trong file `test.db`.

**Khi server dừng lúc khởi động:**

| Thông báo | Cách xử lý |
|---|---|
| "Không kết nối được MySQL" | Kiểm tra MySQL đã bật chưa và mật khẩu trong `.env` có đúng không |
| "Hệ thống chưa có tài khoản admin" | Điền `ADMIN_PASSWORD` trong `.env` rồi chạy lại |

Hai dòng `ADMIN_...` chỉ được dùng khi database chưa có admin nào. Sửa chúng về sau không đổi mật khẩu của tài khoản đã tạo.

## Xem mockup

Bấm đúp `mockup/index.html`, hoặc chạy một máy chủ tĩnh rồi mở http://127.0.0.1:8765:

```powershell
python -m http.server 8765 --bind 127.0.0.1 --directory mockup
```

Mockup không gọi server và không lưu gì: mọi thao tác chỉ chạy trong bộ nhớ của trang và mất khi tải lại. Cách duyệt (đổi vai trò, bật chú thích, bản đồ màn hình) ghi trong `mockup/README.md`.

Các màn của mockup cũng nằm trong ứng dụng dưới dạng màn mẫu (`server/static/mock/`). Tính năng mới làm trong ứng dụng; thư mục `mockup/` giữ nguyên để trình bày và không tự cập nhật theo.

## Agent quét máy

Agent là một tệp Python duy nhất (`server/agent/itam_agent.py`), chỉ cần Python 3.8 trở lên trên máy trạm, không cài thêm thư viện. Server tự phát tệp này ở `/api/agent/script`.

1. Đăng nhập bằng tài khoản Quản trị hệ thống hoặc Quản trị hạ tầng, mở trang Agent và bấm "Tạo mã kết nạp". Mã chỉ hiện một lần, kèm sẵn các lệnh dưới đây đã điền địa chỉ server và mã.

2. Trên máy cần quản lý, tải agent, kết nạp rồi cho chạy. Thay `ĐỊA_CHỈ_SERVER` và `MÃ_KẾT_NẠP` bằng giá trị thật, không thêm dấu ngoặc nhọn (shell hiểu `<` `>` là chuyển hướng tệp và báo lỗi cú pháp).

   Linux và macOS (dùng `sudo` để agent đọc được serial và BIOS UUID của máy):

   ```bash
   curl -fsSLo itam_agent.py http://ĐỊA_CHỈ_SERVER:8000/api/agent/script
   sudo python3 itam_agent.py enroll --server http://ĐỊA_CHỈ_SERVER:8000 --code MÃ_KẾT_NẠP
   sudo python3 itam_agent.py run
   ```

   Windows (PowerShell mở bằng quyền Administrator):

   ```powershell
   Invoke-WebRequest http://ĐỊA_CHỈ_SERVER:8000/api/agent/script -OutFile itam_agent.py
   python itam_agent.py enroll --server http://ĐỊA_CHỈ_SERVER:8000 --code MÃ_KẾT_NẠP
   python itam_agent.py run
   ```

3. Quay lại trang Agent. Máy có serial trùng một tài sản đã nhập thì tự gắn vào tài sản đó. Máy không khớp nằm ở "Máy chờ xác nhận": bấm "Tạo tài sản" hoặc "Gắn vào tài sản có sẵn". Cấu hình và phần mềm của máy hiện ở khối "Hồ sơ kỹ thuật" trong trang tài sản.

Một số điều cần biết:

- `run` chạy mãi và gửi báo cáo theo chu kỳ do server quy định (mặc định 6 giờ, đổi bằng `AGENT_REPORT_INTERVAL_MINUTES` trong `.env`). `run --once` gửi một lần rồi thoát, dùng với cron hoặc Task Scheduler.
- Agent chưa tự cài thành dịch vụ. Muốn nó chạy lại sau khi khởi động máy thì tự đặt bằng systemd, cron hoặc Task Scheduler.
- `python itam_agent.py show` in ra đúng những gì agent sẽ gửi mà không gửi đi. Agent chỉ đọc cấu hình máy và tên, phiên bản phần mềm, không đọc tệp hay dữ liệu cá nhân.
- Khóa của agent nằm trong tệp cấu hình trên máy trạm (`/etc/itam-agent/config.json` khi chạy bằng root, `%ProgramData%\ITAM-Agent\config.json` trên Windows; đổi bằng `--config`). Thu hồi một agent ở trang Agent thì khóa đó hết hiệu lực ngay.
- Khi chạy thật nên đặt server sau HTTPS. Với địa chỉ `http://` agent vẫn chạy nhưng in cảnh báo, vì khóa và dữ liệu đi qua mạng không mã hóa. Server dùng chứng chỉ tự ký thì thêm `--ca-file` kèm đường dẫn tệp CA khi kết nạp.
- Agent mới được chạy thật trên Linux. Phần thu thập cho Windows và macOS đã viết nhưng chưa chạy thử trên máy thật.

## Nâng cấp từ bản cũ

Server không tự sửa bảng đã có. Nếu database được tạo trước khi có sáu vai trò, chạy hai lệnh SQL sau một lần (hoặc xóa database để server tạo lại từ đầu):

```sql
ALTER TABLE user ADD COLUMN employee_id INT NULL,
  ADD UNIQUE KEY uq_user_employee (employee_id),
  ADD CONSTRAINT fk_user_employee FOREIGN KEY (employee_id) REFERENCES employee(id);
UPDATE user SET role = 'auditor' WHERE role = 'staff';
```

Vai trò cũ `staff` (xem toàn bộ, không sửa) nay tên là Kiểm toán (`auditor`); quyền của các tài khoản đó không đổi.

Phần agent chỉ thêm ba bảng mới (`enrollment_code`, `agent`, `asset_software`), server tự tạo khi khởi động nên không cần chạy lệnh SQL nào.

## Cấu trúc thư mục

```
server/
  app/                 code phía server: API, bảng dữ liệu, quy tắc cấp phát và thu hồi
  agent/               agent chạy trên máy trạm (một tệp Python, server tự phát cho máy trạm tải)
  static/              giao diện web của ứng dụng
    index.html         nạp các tệp dưới đây theo thứ tự
    style.css          bảng màu, khung trang và các thành phần dùng chung
    core.js            khung trang, thanh bên, điều hướng và bộ hàm dựng thành phần (M.*)
    app.js, app.css    các màn đã có tính năng thật
    mock/              các màn mẫu và dữ liệu mẫu của nghiệp vụ chưa làm
  requirements.txt     danh sách thư viện Python
mockup/
  index.html           mở tệp này để xem mockup
  css/, js/            giao diện và các màn hình mẫu theo từng module
  README.md            cách duyệt mockup và nội dung từng tệp
```
