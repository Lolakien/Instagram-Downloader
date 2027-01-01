# Instagram-Downloader

**Instagram Downloader · GUI và dòng lệnh trên Windows**

Nhập URL Profile một lần để quét lưới chính và tab Reels, gộp các mã bài trùng rồi tải từng bài trong cùng phiên Chromium. Chỉ sử dụng với nội dung bạn có quyền truy cập, tự động hóa và tải xuống.

## Cài đặt lần đầu

Dùng PowerShell trong thư mục chứa các dự án. Cần Git và Python 3.11 trở lên.

```powershell
git clone --branch feature/gui https://github.com/Lolakien/Instagram-Downloader.git
Set-Location Instagram-Downloader
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e ".[gui]"
& $python -m playwright install chromium
```

Nếu mở PowerShell mới, vào lại thư mục dự án rồi gán lại biến `$python` như trên. Nếu đã clone trước đó, chạy `git fetch origin` và `git switch feature/gui` trong kho hiện có, rồi cài từ bước tạo môi trường ảo.

## Mở giao diện

Nếu đã có dự án và đang dùng PowerShell trong `.venv`, chạy các lệnh dưới. Giữ thư mục `local` chứa báo cáo cũ.

```powershell
git fetch origin
git switch feature/gui
git pull --ff-only origin feature/gui
python -m pip install -e ".[gui]"
python -m instagram_downloader.gui
```

Những lần sau chỉ cần `python -m instagram_downloader.gui` hoặc `ig-gui` khi đang bật môi trường ảo. Nên chạy từ thư mục dự án để dùng chung `local/scans`, `local/runs` và `downloads` với CLI. Nếu chỉ cần CLI, cài bằng `python -m pip install -e .`.

| Chế độ | Cách dùng |
| --- | --- |
| Scan only | Quét cả Posts và Reels và lưu danh sách trong `local/scans`. |
| Scan & Download | Quét lại Profile để tìm cả bài mới rồi tải lần lượt. Mặc định **Limit → All**. |
| Resume | Dán cùng URL Profile, giữ nguyên **Save location**, chọn **Limit** rồi bấm **Start** để tải những bài còn thiếu. |

- **Resume** dùng lịch sử của cả Posts và Reels trong `Profile_<username>/history.sqlite3`. Mỗi lần quét ghi các mã bài theo thứ tự phát hiện, kể cả khi quét chưa xong. Lịch sử vẫn còn sau khi đóng ứng dụng. **Scan only** ghi lịch sử tại **Save location** và xuất báo cáo JSON trong `local/scans`.
- Lần khởi tạo lịch sử cho một Profile tại một nơi lưu, ứng dụng nhập các báo cáo quét hoàn tất hợp lệ của Profile đó từ phiên bản cũ trong `local/scans`. Báo cáo cũ không chứa đường dẫn đích, vì vậy hãy chọn đúng thư mục đã tải trước đây.
- **Resume** bỏ qua bài đã lưu đủ và kiểm tra cả dung lượng lẫn SHA-256. **Limit** áp dụng cho những bài còn thiếu theo thứ tự phát hiện, gồm bài chờ, tải dở, lỗi từ các lượt trước hoặc bị mất file. Chọn **All** để tải toàn bộ phần còn thiếu. Muốn tìm bài mới hoặc quét nốt phần chưa phát hiện, dùng **Scan & Download**.
- Ứng dụng tải lại từ đầu bài. Nếu album có file hỏng hoặc thiếu, **Resume** chỉ thay thế sau khi tải đủ và giữ bản cũ trong thư mục `.backup-*`. Nếu thiếu thông tin nhận dạng trong `index.json` hoặc có file ngoài danh sách, ứng dụng báo **OUTPUT_CONFLICT** để bảo vệ dữ liệu.
- **Log in** mở Chromium. **Start** cũng tự mở Chromium nếu cần. Đăng nhập thủ công và để cửa sổ này mở. Các lượt tiếp theo dùng cùng phiên tạm cho tới khi bạn đăng xuất, dừng hoặc đóng ứng dụng.
- **Pause** tạm dừng ở lần cuộn hoặc ranh giới file tiếp theo. Bấm **Continue** bên cạnh **Stop** để tiếp tục ngay trong phiên. **Stop** hủy lượt hiện tại và đóng phiên.
- **Folder name** được suy ra từ username. Giao diện chỉ ghi nhớ thư mục gốc đã dùng. Dùng **Failed** để xem lỗi, **…** để sao chép mã bài, liên kết hoặc mở thư mục của bài. **Scan report** và **Download log** ở chân cửa sổ mở nhật ký JSON.

## Kiểm soát yêu cầu khi tải

Ứng dụng đọc dữ liệu có cấu trúc mà trang Profile đã trả về cho Posts và Reels. Nếu xác định đủ nguồn media của đúng bài, ứng dụng tải file trực tiếp theo thứ tự, không điều hướng Chromium sang từng bài. Dữ liệu nguồn tạm chỉ tồn tại trong bộ nhớ của phiên hiện tại. Sau 30 phút, ứng dụng bỏ qua nguồn đã cũ.

- **Limit** giới hạn số bài được chọn sau khi quét. **Lookups** giới hạn số yêu cầu HTTP bổ sung đến trang bài đăng trong một lượt của một Profile. Mỗi bài cần thêm dữ liệu chỉ được tra cứu một lần, không tự động chuyển hướng hay mở thêm tab. Mặc định là 10. Đây là lựa chọn của ứng dụng, không phải hạn mức do Instagram công bố.
- Đặt **Lookups = 0** (CLI dùng `--max-lookups 0`) để bỏ qua toàn bộ yêu cầu bổ sung đến trang bài. Khi dùng **Resume** sau khi đóng ứng dụng hoặc tải từ báo cáo JSON, chỉ còn mã bài và thường cần tra cứu lại. Bài chưa giải quyết vì hết lượt vẫn là **Pending** và được ghi là `DEFERRED` trong nhật ký. Kết quả chưa đầy đủ trả về mã 1.
- Khi gặp `NO_VIDEO_SOURCE`, xem dòng `VideoLookup=` trong nhật ký tra cứu để phân biệt trường hợp không tìm thấy dữ liệu đúng bài, chỉ có DASH hoặc thiếu URL video dùng được. Để thử lại một bài mà không quét lại, chọn **Resume → Limit → Custom**, nhập **1**, đặt **Lookups = 1** và bấm **Start**.
- Nếu vẫn thiếu nguồn, **Resume → Limit → Browser (1) → Open 1** cho phép mở bài còn thiếu đầu tiên trong Chromium để trang chạy JavaScript. Một lần bấm chỉ xử lý một bài, có thể tạo nhiều yêu cầu trình duyệt ngoài giới hạn **Lookups**. Ứng dụng không tự chuyển sang chế độ này. Chọn lại **Custom** hoặc **All** để trở về cách tải trực tiếp.
- **Browser** đếm các yêu cầu do trang Chromium khởi tạo kể từ khi bắt đầu công việc, không gồm đăng nhập. **Media** đếm lượt yêu cầu file. Cả hai nằm ngoài giới hạn **Lookups**. Nhật ký JSON lưu các bộ đếm trong `requests`, gồm cả `reused` (số bài dùng dữ liệu đã có). Đây không phải bộ đếm toàn bộ lưu lượng thiết bị.
- Khi ba bài liên tiếp gặp lỗi tải (`REPEATED_FAILURES`), GUI dừng lượt tải và giữ Chromium mở để bạn có thể chọn **Resume**. Khi gặp giới hạn, yêu cầu xác minh hoặc mất quyền truy cập, ứng dụng vẫn dừng phiên. Không tự thử lại khi bị chặn. Nếu Instagram chỉ cung cấp thông tin sau khi chạy JavaScript trên trang riêng, bài có thể không tải được. Hãy xem **Download log** trước khi quyết định chạy lại.
- Giảm lượt mở trang không bảo đảm tài khoản không bị giới hạn. Chỉ sử dụng khi có quyền tự động truy cập và tải nội dung.

## Tải toàn bộ từ một URL bằng CLI

Để quét và tải trong cùng phiên, chạy

```powershell
$profileUrl = Read-Host "Instagram Profile URL"
python -m instagram_downloader --download $profileUrl
```

Đăng nhập trực tiếp trong Chromium. Để ứng dụng tự chuyển trang và giữ cửa sổ mở. Nếu lượt quét chưa đạt `COMPLETED`, ứng dụng giữ báo cáo và chưa bắt đầu tải. Khi đã có báo cáo quét hoàn tất, dùng cách dưới để không cần quét lại.

## Kiểm thử bằng báo cáo đã lưu (chỉ dùng CLI)

Thay tên file ví dụ bằng đường dẫn `Report=` của lượt quét hoàn tất từ v0.2.1 trở lên. Chọn báo cáo trong `local/scans`, không dùng nhật ký tải trong `local/runs`. Báo cáo được đọc và kiểm tra trước khi đăng nhập. Ứng dụng chỉ mở URL tạo từ mã bài hợp lệ.

```powershell
$report = ".\local\scans\scan_example_abcdefgh.json"
python -m instagram_downloader --download --from-report $report --sample
```

`--sample` chọn tối đa 3 mã bài, ưu tiên một Post và một Reel nếu có. Loại nội dung được xác định từ dữ liệu có sẵn hoặc từ trang bài khi còn lượt tra cứu. Để chọn N mã đầu theo thứ tự quét, thay `--sample` bằng `--limit N`. Bỏ cả hai tùy chọn để tải toàn bộ danh sách đã quét.

```powershell
python -m instagram_downloader --download --from-report $report
```

Mỗi lần chạy lệnh cần đăng nhập lại. Khi chạy với URL Profile, `--sample` và `--limit` áp dụng sau khi đã quét xong. Không kết hợp `--from-report` với URL hoặc `--input`.

### File và cách tính kết quả

- File nằm trong `downloads/Profile_<username>/Posts/IG_<code>/` hoặc `downloads/Profile_<username>/Reels/IG_<code>/`. Các file của một bài được đánh số từ `01` theo thứ tự. Ứng dụng giữ nguyên dữ liệu tải về.
- Với mỗi ảnh hoặc video, ứng dụng ưu tiên nguồn trực tiếp có độ phân giải lớn nhất trong các lựa chọn có thông tin kích thước. Chương trình kiểm tra ảnh bằng bộ giải mã và kiểm tra cấu trúc MP4 có dữ liệu cùng đường hình. Bước kiểm tra MP4 không giải mã từng khung hình hay xác nhận âm thanh.
- Chỉ khi lưu đủ các file đã nhận diện, thư mục bài mới xuất hiện với `index.json` ghi tên file, dung lượng và mã kiểm tra SHA-256. Không sửa hoặc xóa file này nếu muốn ứng dụng tự nhận biết bài đã tải.
- `Selected`, `Saved`, `Skipped` và `Errors` đếm theo mã bài. `Files` đếm file media mới lưu. Một carousel 4 ảnh và 1 video tính là `Saved=1 Files=5`. Khi chạy lại, các bài khớp toàn bộ dữ liệu kiểm tra được bỏ qua. Giới hạn lựa chọn tính cả các bài đã tải.
- Nhật ký tải riêng từng lượt nằm ở `local/runs/`. Nhấn Ctrl+C để dừng. Các bài đã hoàn tất vẫn được giữ lại. Lần chạy sau bắt đầu lại bài còn dở. Không lưu cookie, dữ liệu đăng nhập hoặc URL tạm của file media trong nhật ký.
- Bản này xử lý ảnh JPEG, PNG, WebP, AVIF và video MP4 có nguồn trực tiếp. Những bài chỉ có luồng phát phân đoạn hoặc không cung cấp đủ thông tin có thể chưa tải được. Không dùng ảnh bìa thay cho video.

| Kết quả | Cách xử lý |
| --- | --- |
| `NO_MEDIA`, `NO_VIDEO_SOURCE` | Không tìm thấy nguồn file trực tiếp của đúng bài. Kiểm tra loại bài và log. |
| `INCOMPLETE_CAROUSEL` | Thiếu dữ liệu của ít nhất một phần trong bài nhiều mục. Chưa ghi nhận bài hoàn tất. |
| `INVALID_IMAGE`, `INVALID_VIDEO`, `PARTIAL_MEDIA` | Dữ liệu không qua kiểm tra. Ứng dụng bỏ phần tạm. |
| `OUTPUT_CONFLICT` | Thư mục đích có sẵn và không khớp dữ liệu kiểm tra. Kiểm tra hoặc chuyển thư mục đó sang nơi an toàn trước khi tải lại. |
| `AUTH_UNKNOWN`, `UNEXPECTED_PAGE`, `RESTRICTED_MEDIA` | Ứng dụng dừng khi chưa xác nhận được phiên, bị chuyển sai bài hoặc gặp nội dung bị hạn chế. |

Nếu có `LIMITED`, `VERIFY`, `SIGNED_OUT` hoặc `DENIED`, ứng dụng dừng hàng đợi. Kiểm tra tài khoản trong Instagram trước khi chạy lại. Khi báo lỗi chỉ cần gửi dòng trạng thái từng bài và thống kê cuối, ẩn username và đường dẫn riêng tư.

## Thử một Profile

```powershell
$profileUrl = Read-Host "Instagram Profile URL"
& $python -m instagram_downloader --validate-only $profileUrl
& $python -m instagram_downloader $profileUrl
```

1. Nhập URL dạng `https://www.instagram.com/username/`. Lệnh đầu chỉ kiểm tra cú pháp và in URL chuẩn, không truy cập mạng.
2. Đăng nhập trực tiếp trong Chromium. Hoàn tất bước xác thực hai yếu tố thông thường nếu có. Nếu được hỏi lưu đăng nhập, chọn bỏ qua. Chờ tới khi thấy trang chính và thanh điều hướng. Chương trình chờ tối đa 10 phút và tự chạy tiếp.
3. Kiểm tra `Login=SIGNED_IN` và kết quả của từng Profile trong PowerShell. Đừng đóng Chromium giữa chừng. Dùng Ctrl+C nếu cần dừng.

Không nhập mật khẩu hoặc mã xác minh vào PowerShell. Chương trình không đọc giá trị ô đăng nhập, không xuất cookie, không dùng hồ sơ trình duyệt cá nhân. Khi kết thúc, chương trình đóng phiên cục bộ. Việc này không đảm bảo thu hồi phiên trên máy chủ Instagram.

## Quét liên kết

Nếu chỉ muốn thử quét, chạy trong PowerShell đã kích hoạt `.venv`.

```powershell
$profileUrl = Read-Host "Instagram Profile URL"
python -m instagram_downloader --scan --max-scrolls 3 $profileUrl
```

Để quét đến cuối các lưới nhận diện được, chạy `python -m instagram_downloader --scan $profileUrl`. Có thể thay `$profileUrl` bằng `--input .\local\profiles.txt`. Mỗi lệnh mở một phiên mới. Để chương trình tự điều hướng trong lúc quét.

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

Nhận diện dựa trên giao diện, có thể sai khi Instagram thay đổi bố cục. Thông báo tiếng Việt và tiếng Anh được hỗ trợ một phần. Mã thoát 0 khi hoàn tất chế độ đã chọn cho mọi Profile, 1 khi có Profile chưa xác nhận, quét dở hoặc bài tải lỗi, 2 khi đầu vào sai hoặc phải dừng, 130 khi nhấn Ctrl+C.

**Quyền riêng tư.** Giữ danh sách thật trong `local/`. Tên tài khoản vẫn hiện trên màn hình. Khi báo lỗi chỉ gửi mã trạng thái và số đếm, ẩn tên tài khoản. Không đăng thông tin phiên hoặc URL riêng tư lên kho công khai.

## Kiểm thử ngoại tuyến

```powershell
$env:IG_BROWSER_TESTS = "1"
& $python -m unittest discover -v
& $python -m pip check
git diff --check
```

Các kiểm thử giao diện dùng Qt ở chế độ offscreen khi đã cài gói `gui`. Các bài kiểm thử Chromium dùng trang HTML mô phỏng trên tên miền thử nghiệm .test, chặn các yêu cầu mạng bằng Playwright. Nếu chưa cài Chromium, bỏ biến môi trường trên để chỉ chạy các kiểm thử Python. Bộ kiểm thử không cần tài khoản Instagram.
