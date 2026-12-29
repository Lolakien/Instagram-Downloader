# Instagram-Downloader

**Phase 1 · Kiểm tra đăng nhập và truy cập Profile trên Windows**

Ứng dụng nhận URL Profile, mở một cửa sổ Chromium tạm để bạn đăng nhập, sau đó kiểm tra lần lượt các Profile trong cùng phiên. Bản này chưa cuộn quét toàn bộ Posts, Reels hay tải file. Chỉ sử dụng với nội dung bạn được phép truy cập và có quyền tự động hóa.

## Cài đặt lần đầu

Dùng PowerShell trong thư mục chứa các dự án. Cần Git và Python 3.11 trở lên.

```powershell
git clone --branch feature/profile-access https://github.com/Lolakien/Instagram-Downloader.git
Set-Location Instagram-Downloader
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e .
& $python -m playwright install chromium
```

Nếu mở PowerShell mới, vào lại thư mục dự án rồi gán lại biến `$python` như trên. Nếu đã clone trước đó, chạy `git fetch origin` và `git switch feature/profile-access` trong kho hiện có, rồi cài từ bước tạo môi trường ảo.

## Thử một Profile

```powershell
$profile = Read-Host "Instagram Profile URL"
& $python -m instagram_downloader --validate-only $profile
& $python -m instagram_downloader $profile
```

1. Nhập URL dạng `https://www.instagram.com/username/`. Lệnh đầu chỉ kiểm tra cú pháp và in URL chuẩn, không truy cập mạng.
2. Đăng nhập trực tiếp trong Chromium. Hoàn tất bước xác thực hai yếu tố thông thường nếu có. Nếu được hỏi lưu đăng nhập, chọn bỏ qua. Chờ tới khi thấy trang chính và thanh điều hướng. Chương trình chờ tối đa 10 phút và tự chạy tiếp.
3. Kiểm tra `Login=SIGNED_IN` và kết quả của từng Profile trong PowerShell. Đừng đóng Chromium giữa chừng. Dùng Ctrl+C nếu cần dừng.

Không nhập mật khẩu hoặc mã xác minh vào PowerShell. Chương trình không đọc giá trị ô đăng nhập, không xuất cookie, không dùng hồ sơ trình duyệt cá nhân. Khi kết thúc, chương trình đóng phiên cục bộ. Việc này không đảm bảo thu hồi phiên trên máy chủ Instagram.

## Nhiều Profile trong một phiên

```powershell
New-Item -ItemType Directory -Force .\local | Out-Null
if (!(Test-Path .\local\profiles.txt)) {
    Copy-Item .\profiles.example.txt .\local\profiles.txt
}
notepad .\local\profiles.txt
```

Thay các ví dụ và lưu file UTF-8, mỗi dòng một URL. Chạy tiếp sau khi lưu.

```powershell
& $python -m instagram_downloader --validate-only --input .\local\profiles.txt
& $python -m instagram_downloader --input .\local\profiles.txt
```

Có thể nhập nhiều URL trực tiếp và kết hợp với `--input`. Ứng dụng đọc tham số trực tiếp trước, bỏ dòng trống và dòng bắt đầu bằng `#` trong file, bỏ tham số chia sẻ và gộp tên trùng không phân biệt hoa thường. Nếu một URL sai, toàn bộ danh sách dừng trước khi đăng nhập. Chỉ dùng HTTPS trên instagram.com, www.instagram.com hoặc m.instagram.com. Không nhận link bài đăng, Reel, Story hay tab Reels.

## Đọc kết quả

| Trạng thái | Ý nghĩa và cách xử lý |
| --- | --- |
| SIGNED_IN | Đã thấy dấu hiệu đăng nhập trên thanh điều hướng. |
| GRID_VISIBLE | URL và tiêu đề đúng Profile, có liên kết bài hoặc Reel kèm hình thu nhỏ. Chưa xác nhận đủ bài hoặc khả năng tải. |
| PRIVATE / EMPTY | Trang báo riêng tư hoặc chưa có bài. Tiếp tục Profile sau. |
| UNAVAILABLE | Trang báo không có nội dung hoặc trả về HTTP 404. Kiểm tra lại URL và quyền xem. |
| UNKNOWN | Sau 20 giây chưa đủ dấu hiệu nhận diện. Có thể do bố cục, ngôn ngữ hoặc trang tải chậm. |
| LOGIN_TIMEOUT / SIGNED_OUT | Chưa xác nhận được đăng nhập hoặc đã mất phiên. Dừng cả lượt. |
| VERIFY / LIMITED / DENIED | Phát hiện yêu cầu xác minh, giới hạn hoặc từ chối truy cập. Dừng và kiểm tra trực tiếp trong Instagram. Không tự thử lại. |
| UNEXPECTED_SITE | Vừa chuyển sang tên miền ngoài danh sách. Dừng và kiểm tra địa chỉ. |
| BROWSER_CLOSED / NETWORK_ERROR / BROWSER_ERROR | Kiểm tra cửa sổ, kết nối hoặc cài đặt Chromium. |

Nhận diện dựa trên giao diện, có thể sai khi Instagram thay đổi bố cục. Thông báo tiếng Việt và tiếng Anh được hỗ trợ một phần. Mã thoát 0 khi mọi Profile có lưới hiển thị hoặc kiểm tra cú pháp thành công, 1 khi có Profile chưa xác nhận được, 2 khi đầu vào sai hoặc phải dừng, 130 khi nhấn Ctrl+C.

**Quyền riêng tư.** Giữ danh sách thật trong `local/`. Tên tài khoản vẫn hiện trên màn hình. Khi báo lỗi chỉ gửi mã trạng thái và số đếm, ẩn tên tài khoản. Không đăng thông tin phiên hoặc URL riêng tư lên kho công khai.

## Kiểm thử ngoại tuyến

```powershell
$env:IG_BROWSER_TESTS = "1"
& $python -m unittest discover -v
& $python -m pip check
git diff --check
```

Các bài kiểm thử Chromium dùng trang HTML mô phỏng trên tên miền thử nghiệm .test, chặn các yêu cầu mạng bằng Playwright. Nếu chưa cài Chromium, bỏ biến môi trường trên để chỉ chạy các kiểm thử Python. Bộ kiểm thử không cần tài khoản Instagram.
