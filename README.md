# Instagram-Downloader

**Phase 2 · Quét Posts và Reels trên Windows**

Ứng dụng nhận URL Profile, mở một cửa sổ Chromium tạm để bạn đăng nhập, sau đó kiểm tra lần lượt các Profile trong cùng phiên. Thêm `--scan` để thu thập liên kết bài viết và Reel. Chưa tải ảnh hoặc video. Chỉ sử dụng với nội dung bạn được phép truy cập và có quyền tự động hóa.

## Cài đặt lần đầu

Dùng PowerShell trong thư mục chứa các dự án. Cần Git và Python 3.11 trở lên.

```powershell
git clone --branch feature/content-discovery https://github.com/Lolakien/Instagram-Downloader.git
Set-Location Instagram-Downloader
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e .
& $python -m playwright install chromium
```

Nếu mở PowerShell mới, vào lại thư mục dự án rồi gán lại biến `$python` như trên. Nếu đã clone trước đó, chạy `git fetch origin` và `git switch feature/content-discovery` trong kho hiện có, rồi cài từ bước tạo môi trường ảo.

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

## Quét liên kết

Nếu đã cài Phase 1 và đang mở PowerShell trong `.venv`, chuyển nhánh rồi thử tối đa 3 lần cuộn cho mỗi Profile.

```powershell
git fetch origin
git switch feature/content-discovery
$profile = Read-Host "Instagram Profile URL"
python -m instagram_downloader --scan --max-scrolls 3 $profile
```

Để quét đến cuối các lưới nhận diện được, chạy `python -m instagram_downloader --scan $profile`. Có thể thay `$profile` bằng `--input .\local\profiles.txt`. Mỗi lệnh mở một phiên mới. Để chương trình tự điều hướng trong lúc quét.

- Chương trình đọc các liên kết có hình thu nhỏ trên lưới chính. Nếu phát hiện liên kết tab Reels của đúng Profile, chương trình mở tab đó sau khi quét lưới chính. Mỗi lần cuộn cách nhau ít nhất 1 giây.
- `Discovered` đếm mã bài duy nhất, phân biệt chữ hoa và chữ thường. Một bài nhiều ảnh chỉ tính một lần. Liên kết dạng `/reel/` hoặc mã xuất hiện trong tab Reels được tính là Reel. Các mã còn lại được tính là Post.
- `Duplicates` đếm số mã xuất hiện trên nhiều tab hoặc dưới cả hai dạng liên kết. Các ô giữ nguyên khi cuộn không làm tăng số này. `Total = Posts + Reels` đã loại trùng.
- Mỗi lượt bắt đầu quét một Profile tạo báo cáo JSON riêng trong `local/scans/` khi kết thúc, kể cả khi người dùng nhấn Ctrl+C trong lúc quét. Dòng `Report=` chỉ đường dẫn. File chứa username, trạng thái, thống kê và URL chuẩn hóa. Thư mục này được Git bỏ qua.

| Kết quả | Cách đọc |
| --- | --- |
| `Scan=COMPLETED` | Đã ở cuối mỗi lưới nhận diện được, không thấy chỉ báo đang tải và không có thêm mã mới qua 3 lần kiểm tra liên tiếp. Trang tải chậm hoặc thay đổi bố cục vẫn có thể làm thiếu bài. |
| `ReelsTab=NOT_SEEN` | Không thấy liên kết tab Reels. Chỉ quét lưới chính, có thể thiếu Reel đăng riêng. |
| `ReelsTab=PENDING` | Đã thấy liên kết tab Reels nhưng chưa mở tab. |
| `Scan=SCROLL_LIMIT` | Đã dùng hết số lần cuộn cho phép của Profile trước khi quét xong. |
| `Scan=STALLED` | Lưới đứng yên hoặc báo đang tải kéo dài. Kết quả có thể thiếu. |
| `Scan=CANCELLED` | Người dùng đã ngắt lượt quét. |
| `SAVE_ERROR` | Không thể ghi báo cáo. Kiểm tra quyền ghi và dung lượng đĩa. |

## Tiếp tục khi đã quét xong Posts nhưng Reels bị gián đoạn

Nếu báo cáo v0.2.0 có `Scan=UNKNOWN ReelsTab=UNKNOWN Duplicates=0` và chưa hiện dòng tiến độ của Reels, dùng đường dẫn ở dòng `Report=` của chính lượt đó. Ví dụ dưới đây dùng tên file minh họa.

```powershell
$report = ".\local\scans\scan_example_abcdefgh.json"
python -m instagram_downloader --resume-reels $report
```

Chương trình kiểm tra JSON trước khi mở Chromium, yêu cầu đăng nhập như cũ rồi mở thẳng tab Reels của Profile trong báo cáo. Lệnh này duyệt Reels từ đầu. Chương trình giữ các mã bài đã lưu, gộp bài trùng và tạo một file mới. `Restored` cho biết số mã nạp lại. Có thể thêm `--max-scrolls 3` để giới hạn lượt quét mới. Không dùng cùng URL hoặc `--input`.

Từ v0.2.1 mỗi mục có thêm `sources` để giữ nguồn phân loại khi tiếp tục. Chỉ dùng lệnh này sau khi đã hoàn tất lưới Posts. Nếu tab vẫn báo `UNKNOWN`, dòng `ReelsCheck` cho biết đường dẫn có khớp, có thấy dấu hiệu đăng nhập, tiêu đề, liên kết đúng Profile, số liên kết tiềm năng và số ô có hình. Khi báo lỗi chỉ cần gửi dòng này cùng `Tab=Reels` và `Scan=`.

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

Nhận diện dựa trên giao diện, có thể sai khi Instagram thay đổi bố cục. Thông báo tiếng Việt và tiếng Anh được hỗ trợ một phần. Mã thoát 0 khi hoàn tất chế độ đã chọn cho mọi Profile, 1 khi có Profile chưa xác nhận hoặc quét dở, 2 khi đầu vào sai hoặc phải dừng, 130 khi nhấn Ctrl+C.

**Quyền riêng tư.** Giữ danh sách thật trong `local/`. Tên tài khoản vẫn hiện trên màn hình. Khi báo lỗi chỉ gửi mã trạng thái và số đếm, ẩn tên tài khoản. Không đăng thông tin phiên hoặc URL riêng tư lên kho công khai.

## Kiểm thử ngoại tuyến

```powershell
$env:IG_BROWSER_TESTS = "1"
& $python -m unittest discover -v
& $python -m pip check
git diff --check
```

Các bài kiểm thử Chromium dùng trang HTML mô phỏng trên tên miền thử nghiệm .test, chặn các yêu cầu mạng bằng Playwright. Nếu chưa cài Chromium, bỏ biến môi trường trên để chỉ chạy các kiểm thử Python. Bộ kiểm thử không cần tài khoản Instagram.
