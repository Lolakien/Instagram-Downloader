# Instagram-Downloader

**Instagram Downloader · GUI và dòng lệnh trên Windows**

Nhập URL Profile một lần để quét lưới chính và tab Reels, gộp các mã bài trùng rồi tải từng bài trong cùng phiên Chromium. Chỉ sử dụng với nội dung bạn có quyền truy cập, tự động hóa và tải xuống.

## Kiểm thử từ dữ liệu trống · 0.9.0

Trên Windows, giải nén bản mới vào thư mục riêng rồi nhấp đúp **Start-Clean-Test.cmd**. Cần Python 3.11 trở lên. Lần đầu, trình khởi chạy tạo môi trường .venv nếu thiếu và cài những thành phần cần thiết. Nếu đã có môi trường ảo với các phụ thuộc và Chromium, bạn cũng có thể chạy trực tiếp trong PowerShell.

```powershell
python -m instagram_downloader.gui --clean-test
```

- Mỗi lần mở **Clean test** tạo một thư mục mới trong `local/clean-tests/run-…/`. Ứng dụng mở với URL trống, số đếm bằng 0, chưa đăng nhập. Thư mục đích cố định ở `downloads` bên trong lượt thử. Báo cáo quét và tải nằm trong `local/scans` và `local/runs` của riêng lượt đó.
- Không đọc hoặc sửa cấu hình người dùng, lịch sử SQLite, báo cáo hay thư mục tải của bản thông thường. File đã tải trong các lượt thử trước vẫn còn trên đĩa. Muốn tiếp tục cùng bộ dữ liệu trong Clean test, dùng **Resume** trước khi đóng app. Để kiểm tra Resume qua nhiều lần khởi động, dùng chế độ thông thường trong một thư mục riêng.
- **Scan only** dùng để kiểm tra số mục của từng tab. **Scan & Download** tải lần lượt. **Quick test** chỉ lấy tối đa ba bài trên màn hình đầu và lưu mã đã chọn vào lịch sử, kể cả mục Pending. Quick test không xác nhận đã quét hết Profile.
- **Stop** giữ cửa sổ Chromium. Chỉ **Log out** hoặc đóng ứng dụng mới chủ động kết thúc phiên. Nếu thấy cảnh báo tài khoản, dừng thao tác và kiểm tra Chromium.

## Quét và kiểm tra file

- Posts và Reels có trạng thái riêng. Nếu Posts trống nhưng có liên kết Reels đã xác nhận, ứng dụng tiếp tục quét Reels. Nếu Reels trống, các bài hợp lệ từ Posts vẫn được đưa vào hàng đợi.
- Bộ quét kiểm tra thay đổi trên lưới, tín hiệu đang tải, các yêu cầu dữ liệu và dấu hiệu còn trang sau. Khi chưa xác nhận được điểm cuối, xem `posts_tab`, `reels_tab` và `status` trong Scan report. Kết quả chỉ phản ánh dữ liệu quan sát được từ trang.
- Ảnh cũ cùng mã không được tính đủ cho Reel. Chỉ thay file khi đã tải và xác minh đủ dữ liệu mới. Số slide thấy trong Lookup hoặc Browser (1) được ghi nhớ ngay cả khi bài chưa đủ nguồn.
- Browser (1) tiếp tục chờ nguồn đầy đủ nếu mới thấy ảnh xem trước. Khi phát hiện cảnh báo từ phản hồi nền, ứng dụng dừng và giữ Chromium để kiểm tra.

- Giữ cấu trúc file phẳng trong Posts và Reels. CSDL tự bổ sung số mục đã xác nhận của album. Lần quét mới nhận diện thêm slide sẽ kiểm tra lại bài cũ. Chỉ cập nhật khi có bộ file đầy đủ. Giữ các slide giống hệt, sao lưu bản cần thay vào `.backup-*`. Khi đã biết album có nhiều file, một ảnh riêng lẻ không đủ để ghi nhận hoàn tất.
- Grid, Lookup và Browser (1) cùng kiểm tra thông tin loại bài và chất lượng. Ảnh thiếu bằng chứng nguồn có thể vào Pending. `IMAGE_SIZE_MISMATCH` nghĩa là kích thước ảnh giải mã khác thông tin ứng viên. `VIDEO_VERIFY_FAILED` cần kiểm tra FFmpeg và file.
- **Known** là tổng số mã trong lịch sử khi Resume. **Already saved** chỉ tính bài đã được kiểm tra và loại trước lúc chọn hàng đợi. Với Custom N và Browser (1), app dừng kiểm tra khi đã đủ N mục còn thiếu. **Skipped** chỉ đếm trong hàng đợi hiện tại. Pending có thể gồm bài thiếu nguồn và bài chưa xử lý.
- Khi 3 mục liên tiếp lỗi, ứng dụng dừng lượt. Skipped và Deferred ngắt chuỗi này. Khi có cảnh báo hạn chế truy cập, app dừng ngay và giữ Chromium để kiểm tra.
- **Ready at start**, **Expired** và **May expire** mô tả nguồn khi chuẩn bị hàng đợi. Nếu riêng thời gian chờ đã có thể làm nguồn hết hạn, app ưu tiên nguồn hết hạn sớm trong tập đã chọn. Đây là ước tính. Thời gian truyền và Pause có thể làm thêm nguồn hết hạn. Mặc định Lookups vẫn bằng 0 và thời hạn nguồn là 30 phút. Có thể chạy Scan & Download để lấy lại nguồn khi được phép. App không tự quét lại hoặc lưu URL tạm vào CSDL.
- Nếu tab Reels chưa được xác nhận, hãy xem cảnh báo ở giao diện hoặc `reels_tab` trong báo cáo. Quét hoàn tất chỉ tính các lưới tìm thấy.
- Khi mở lại profile, app chỉ phục hồi bộ file ghi dở khớp toàn bộ nhật ký và SHA-256. Nếu chuyển thư mục bị gián đoạn, chạy lại Preview. Bản sao trùng nội dung chỉ được nhận khi có nhật ký chuyển đổi khớp hoặc cùng file vật lý. Nếu có Held, giữ nguyên dữ liệu để đối chiếu.

### Kiểm tra video tùy chọn

Nếu muốn giải mã toàn bộ video mới trước khi lưu, cài FFmpeg và chạy lệnh dưới trong PowerShell trước khi mở app. Có thể tốn thêm CPU và thời gian. Video không có tiếng vẫn hợp lệ. Chế độ này kiểm tra khả năng giải mã file đã nhận, không xác nhận được nguồn gốc hay âm thanh có bị thiếu từ phía máy chủ.

```powershell
$env:DOWNLOADER_VERIFY_VIDEO = "1"
```

Để trở về mặc định, mở cửa sổ PowerShell mới hoặc chạy `Remove-Item Env:DOWNLOADER_VERIFY_VIDEO`. Kiểm tra có giới hạn 10 phút mỗi file.

### Cách đọc thống kê

Mỗi ID trong lượt tải thuộc một nhóm khi kết thúc. **Selected = Saved + Skipped + Errors + Deferred + Unprocessed**. Files là số file thuộc các mục lưu thành công. Nhật ký JSON trong `local/runs` có thể chứa tên profile và mã nội dung. Không chia sẻ nguyên thư mục này. Giữ riêng `history.sqlite3`, bản dự phòng và media. Chạy từ thư mục dự án để các đường dẫn tương đối nhất quán.

## Cài đặt lần đầu

Dùng PowerShell trong thư mục chứa các dự án. Cần Git và Python 3.11 trở lên.

```powershell
git clone --branch fix/scan-and-clean-test https://github.com/Lolakien/Instagram-Downloader.git
Set-Location Instagram-Downloader
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e ".[gui]"
& $python -m playwright install chromium
```

Nếu mở PowerShell mới, vào lại thư mục dự án rồi gán lại biến `$python` như trên. Nếu đã clone trước đó, chạy `git fetch origin` và `git switch fix/scan-and-clean-test` trong kho hiện có, rồi cài từ bước tạo môi trường ảo.

## Mở giao diện

Nếu đã có dự án và đang dùng PowerShell trong `.venv`, chạy các lệnh dưới. Giữ thư mục `local` chứa báo cáo cũ.

```powershell
git fetch origin
git switch fix/scan-and-clean-test
git pull --ff-only origin fix/scan-and-clean-test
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
- Ứng dụng tải lại từ đầu bài. Nếu album có file hỏng hoặc thiếu, **Resume** chỉ thay thế sau khi tải đủ và giữ bản cũ trong thư mục `.backup-*`. Nếu file đích trùng với file chưa xác minh hoặc dữ liệu không khớp với lịch sử trong SQLite hay `index.json` cũ, ứng dụng báo **OUTPUT_CONFLICT** để bảo vệ dữ liệu.
- **Log in** mở Chromium. **Start** cũng tự mở Chromium nếu cần. Đăng nhập thủ công và để cửa sổ này mở. Các lượt tiếp theo dùng cùng phiên tạm cho tới khi bạn chọn **Log out** hoặc đóng ứng dụng.
- **Pause** tạm dừng ở lần cuộn hoặc ranh giới file tiếp theo. Bấm **Continue** bên cạnh **Stop** để tiếp tục ngay trong phiên. **Stop** hủy lượt hiện tại kể cả khi đang Pause và giữ Chromium mở. Nếu đang chờ đăng nhập, **Stop** hủy tác vụ đã xếp hàng. Ứng dụng có thể phải chờ yêu cầu đang xử lý kết thúc. Khi đã dừng, bạn có thể chọn Profile khác hoặc dùng **Resume** trong cùng phiên. Chỉ **Log out** hoặc đóng ứng dụng mới chủ động đóng phiên Chromium cục bộ.
- **Folder name** được suy ra từ username. Giao diện chỉ ghi nhớ thư mục gốc đã dùng. Dùng **Failed** để xem lỗi, **…** để sao chép mã bài, liên kết hoặc chọn **Show in folder** để mở vị trí file đầu tiên của bài trong Windows Explorer. **Scan report** và **Download log** ở chân cửa sổ mở nhật ký JSON.

### Xem từng file trong carousel

Trong bảng tải, khi đã có danh sách nguồn của album hoặc xác nhận album cũ còn đủ file, ứng dụng tự mở dòng **Post - ID**. Bấm mũi tên để thu gọn hoặc mở lại. Các dòng **File 1**, **File 2**… theo thứ tự trong bài. Tên file xuất hiện sau khi kiểm tra file. Chọn **… → Show in folder** trên dòng con để chọn đúng file trong Windows Explorer sau khi cả bài đã lưu hoặc được xác nhận là **Skipped**.

**Verified** cho biết file tạm đã qua kiểm tra. **Completed** chỉ xuất hiện sau khi lưu trọn album và ghi lịch sử thành công. Nếu dừng giữa chừng, những file đã kiểm tra trong lượt đó hiện **Not saved**. Các bộ lọc và bộ đếm bài vẫn tính một lần cho mỗi ID. Cấu trúc thư mục và định dạng tên file giữ nguyên.

## Chuyển các bài đã tải trước phiên bản 0.7.0

Từ 0.7.0, các lượt tải mới lưu file trực tiếp vào **Posts** và **Reels**. Ứng dụng vẫn nhận diện các thư mục `IG_<code>` cũ có `index.json` hợp lệ và bỏ qua bài đã tải đủ. Cập nhật code không tự di chuyển dữ liệu cũ.

Để chuyển đổi, đóng ứng dụng và mở PowerShell trong thư mục dự án với `.venv` đã kích hoạt. Công cụ chạy ngoại tuyến, không mở Chromium và không tải lại media. Lệnh đầu chỉ kiểm tra các Profile trong `downloads`.

```powershell
python -m instagram_downloader.migrate
```

Xem số bài có thể chuyển (`Planned`), số file (`Files`) và số trường hợp cần kiểm tra (`Held`). Khi đường dẫn và số lượng đúng, chạy

```powershell
python -m instagram_downloader.migrate --apply
```

- Có thể thêm `--profile example` vào cả hai lệnh để chỉ xử lý `Profile_example`. Nếu đã đổi **Save location**, thêm `--root "D:\Media"` với đường dẫn tới thư mục chứa các thư mục `Profile_*`.
- Công cụ kiểm tra mã bài, tên file, dung lượng và SHA-256. Sau khi xác minh file đích và đọc lại thông tin trong SQLite, công cụ mới dọn file nguồn, `index.json` và thư mục bài cũ.
- Bài có file lạ, thiếu dữ liệu, trùng đích chưa xác minh hoặc sai mã kiểm tra sẽ được báo `Held`. Những bài hợp lệ khác vẫn có thể chuyển. Không tự xóa các thư mục bị giữ lại. Nếu gián đoạn, chạy lại lệnh xem trước để kiểm tra rồi tiếp tục với `--apply`.
- Giữ `history.sqlite3` cùng với **Posts** và **Reels** khi di chuyển hoặc sao lưu Profile. Phiên bản cũ không nhận diện được cấu trúc mới.

## Kiểm tra khi không tải được bài nào

Nếu `Deferred` bằng `Selected` và `Media` bằng 0, ứng dụng chưa có nguồn dùng được cho các bài đã chọn. `Errors=0` chỉ cho biết chưa ghi nhận lỗi tải file hay lỗi xử lý bài. Không cần chạy lại toàn bộ Profile để kiểm tra.

Trong **Scan & Download**, chọn **Limit → Quick test** rồi **Start**. Ứng dụng chỉ đọc lưới Posts ban đầu, không cuộn, không mở tab Reels và không tra cứu trang bài. Ứng dụng ưu tiên tối đa ba bài có nguồn để tải thử và bỏ qua bài đã lưu. Nếu không có nguồn, ứng dụng lấy tối đa ba mã đầu để báo lý do. Chế độ này vẫn cần truy cập Profile và có thể tải file thật. Khi Instagram hiển thị cảnh báo, hãy dừng và kiểm tra tài khoản.

Lệnh tương đương trong PowerShell là

```powershell
$profileUrl = Read-Host "Instagram Profile URL"
python -m instagram_downloader --download --quick-test $profileUrl
```

**Quick test** tạo nhật ký tải và lưu thông tin file thành công, không đánh dấu Profile đã quét xong. **Sample 3** và **Custom** vẫn áp dụng sau khi quét hết Profile trong chế độ thông thường.

Đọc dòng `GridSources` trong PowerShell hoặc `grid_sources` trong **Download log**. Các số đếm không chứa URL media hoặc thông tin đăng nhập.

| Chỉ số | Ý nghĩa |
|---|---|
| `inline` | Số đoạn JSON trong trang được chuyển sang bộ đọc. |
| `responses`, `parsed` | Số phản hồi API đã quan sát và số phản hồi đọc được JSON. |
| `items`, `matched`, `ready` | Số mã xét trước khi chọn mẫu thử nhanh, số mã khớp dữ liệu và số mã có nguồn dùng được tại thời điểm kiểm tra. |
| `DeferredReasons` | Thống kê nguyên nhân các bài cần chờ trong hàng đợi đã chọn. |

Nếu `matched=0`, ứng dụng chưa ghép được dữ liệu với mã bài. Nếu `matched>0` và `ready=0`, xem `DeferredReasons` để biết nguồn còn thiếu. Thử trên màn hình đầu không xác nhận tình trạng của toàn bộ Profile.

## Kiểm soát yêu cầu khi tải

Từ v0.6.0, **Scan & Download** mặc định dùng **Lookups = 0**. Chromium mở Profile và tab Reels nếu có. Khi tải, ứng dụng chỉ dùng nguồn media đã nhận trong lúc quét. Ứng dụng không tự mở từng bài trong Chromium hoặc gửi thêm yêu cầu đến trang bài đăng. Việc quét và tải file vẫn tạo lưu lượng mạng và tài khoản vẫn có thể bị giới hạn.

- **Limit** chọn số bài sau khi quét. **Lookups** giới hạn số lần tra cứu thêm qua HTTP cho mỗi Profile trong một lượt. Khi bạn đặt số lớn hơn 0, ứng dụng chỉ tra cứu mỗi bài thiếu nguồn tối đa một lần, không tự theo chuyển hướng. Sau 3 lần tra cứu liên tiếp không có nguồn dùng được, ứng dụng ngừng tra cứu cho Profile đó trong lượt này và tiếp tục tải các bài đã có nguồn.
- **Pending** gồm các bài còn chờ xử lý hoặc thiếu nguồn. Trong **Download log**, bài thiếu nguồn có `result` là `DEFERRED` và `reason` ghi nguyên nhân. Bài đó không tăng **Failed**. CLI trả mã 1 khi vẫn còn bài chưa hoàn tất.
- **Resume** có thể dùng nguồn từ lần quét gần nhất của cùng Profile trong phiên đang mở. Nguồn chỉ lưu trong bộ nhớ tối đa 30 phút. Khi mở lại ứng dụng, lịch sử còn mã bài và thông tin file đã lưu. Với **Lookups = 0**, chọn **Scan & Download** để lấy lại nguồn khi cần. Ứng dụng bỏ qua bài đã lưu đủ. Nếu trang chỉ trả ảnh bìa hoặc thiếu một phần album thì bài vẫn có thể nằm trong **Pending**.
- **Browser (1)** chỉ có trong **Resume**. Bấm **Open 1** sẽ chủ động mở một bài trong Chromium và trang có thể tạo nhiều yêu cầu dù **Lookups = 0**. Chọn **All** hoặc **Custom** để dùng luồng tải trực tiếp.
- **Browser** đếm yêu cầu do trang Chromium khởi tạo sau khi đăng nhập. **Reused** đếm bài dùng nguồn có sẵn. **Media** đếm lượt yêu cầu file. Các bộ đếm nằm trong `requests` của nhật ký JSON. Số **Browser** có thể lớn hơn 0 ngay cả khi không mở bài nào.
- Khi lỗi tải file xảy ra ba lần liên tiếp (`REPEATED_FAILURES`), GUI dừng lượt tải và giữ phiên Chromium. Khi phát hiện giới hạn, yêu cầu xác minh hoặc mất quyền truy cập, ứng dụng dừng tác vụ, khóa **Start** và giữ Chromium mở để bạn kiểm tra. Ứng dụng không tự thử lại. Hãy kiểm tra tài khoản và chỉ đăng nhập lại khi được phép.

## Tải toàn bộ từ một URL bằng CLI

Để quét và tải trong cùng phiên, chạy

```powershell
$profileUrl = Read-Host "Instagram Profile URL"
python -m instagram_downloader --download $profileUrl
```

Đăng nhập trực tiếp trong Chromium. Để ứng dụng tự chuyển trang và giữ cửa sổ mở. Nếu lượt quét chưa đạt `COMPLETED`, ứng dụng giữ báo cáo và chưa bắt đầu tải. Khi đã có báo cáo quét hoàn tất, dùng cách dưới để không cần quét lại.

## Kiểm thử bằng báo cáo đã lưu (chỉ dùng CLI)

Thay tên file ví dụ bằng đường dẫn `Report=` của lượt quét hoàn tất từ v0.2.1 trở lên. Chọn báo cáo trong `local/scans`, không dùng nhật ký tải trong `local/runs`. Báo cáo được đọc và kiểm tra trước khi đăng nhập. Báo cáo không lưu nguồn media tạm. Mặc định lệnh dưới chỉ kiểm tra file đã lưu và đánh dấu Pending cho các bài còn thiếu.

```powershell
$report = ".\local\scans\scan_example_abcdefgh.json"
python -m instagram_downloader --download --from-report $report --sample
```

`--sample` chọn tối đa 3 mã bài, ưu tiên một Post và một Reel nếu có. Loại nội dung được xác định từ dữ liệu có sẵn hoặc từ trang bài khi còn lượt tra cứu. Để chọn N mã đầu theo thứ tự quét, thay `--sample` bằng `--limit N`. Bỏ cả hai tùy chọn để chọn toàn bộ danh sách đã quét. Nếu muốn cho phép một yêu cầu bổ sung tới trang bài đăng, dùng lệnh sau.

```powershell
python -m instagram_downloader --download --from-report $report --max-lookups 1
```

Mỗi lần chạy lệnh cần đăng nhập lại. Khi chạy với URL Profile, `--sample` và `--limit` áp dụng sau khi đã quét xong. Không kết hợp `--from-report` với URL hoặc `--input`.

### File và cách tính kết quả

- Mỗi Post được lưu trực tiếp trong `downloads/Profile_<username>/Posts/`. Tên file theo thứ tự gốc, ví dụ `IG_AbCd_01.jpg`, `IG_AbCd_02.mp4`. Post có một file vẫn có đuôi `_01`. Reel đơn được lưu tại `downloads/Profile_<username>/Reels/IG_<code>.mp4`. Nếu một bài có nhiều file trong Reels, từng file cũng được đánh số để giữ thứ tự.
- Với mỗi ảnh hoặc video, ứng dụng ưu tiên nguồn trực tiếp có độ phân giải lớn nhất trong các lựa chọn có thông tin kích thước. Chương trình kiểm tra ảnh bằng bộ giải mã và kiểm tra cấu trúc MP4 có dữ liệu cùng đường hình. Bước kiểm tra MP4 không giải mã từng khung hình hay xác nhận âm thanh.
- Ứng dụng tải và kiểm tra đủ các file của bài trong vùng tạm trước khi đưa ra thư mục đích. Bảng `media_files` trong `Profile_<username>/history.sqlite3` lưu mã bài, loại thư mục, thứ tự, tổng số file, tên file, dung lượng và SHA-256. Không đổi tên file nếu muốn ứng dụng tự nhận biết bài đã tải.
- `Selected`, `Saved`, `Skipped` và `Errors` đếm theo mã bài. `Files` đếm file media mới lưu. Một carousel 4 ảnh và 1 video tính là `Saved=1 Files=5`. Khi chạy lại, các bài khớp toàn bộ dữ liệu kiểm tra được bỏ qua. Giới hạn lựa chọn tính cả các bài đã tải.
- Nhật ký tải riêng từng lượt nằm ở `local/runs/`. Nhấn Ctrl+C để dừng. Các bài đã hoàn tất vẫn được giữ lại. Lần chạy sau bắt đầu lại bài còn dở. Không lưu cookie, dữ liệu đăng nhập hoặc URL tạm của file media trong nhật ký.
- Bản này xử lý ảnh JPEG, PNG, WebP, AVIF và video MP4 có nguồn trực tiếp. Những bài chỉ có luồng phát phân đoạn hoặc không cung cấp đủ thông tin có thể chưa tải được. Không dùng ảnh bìa thay cho video.

| Kết quả | Cách xử lý |
| --- | --- |
| `NO_MATCHING_NODE` | Không có dữ liệu khớp mã bài trong phiên hiện tại. Báo cáo cũ chỉ chứa mã bài. |
| `IMAGE_PREVIEW_ONLY` | Chưa xác nhận được loại ảnh hoặc kích thước phù hợp. Khi thiếu cả hai kích thước gốc, chỉ chấp nhận ảnh có thông tin loại rõ ràng và ứng viên có ít nhất 777.600 pixel. Kích thước gốc có thể lớn hơn. |
| `DASH_ONLY` | Có thông tin luồng DASH nhưng chưa có nguồn video trực tiếp dùng được. |
| `SOURCE_EXPIRED` | Nguồn tạm đã quá 30 phút. Bài vẫn ở Pending. |
| `MEDIA_NETWORK_ERROR` | Lỗi kết nối khi tải file. Ứng dụng không tự tải lại file đó. |
| `NO_MEDIA`, `NO_VIDEO_SOURCE` | Không tìm thấy nguồn file trực tiếp của đúng bài. Kiểm tra loại bài và log. |
| `CAROUSEL_COUNT_UNKNOWN` | Đã nhận diện album nhưng chưa xác nhận được tổng số slide. Bài vẫn ở Pending. |
| `INCOMPLETE_CAROUSEL` | Thiếu dữ liệu của ít nhất một phần trong bài nhiều mục. Chưa ghi nhận bài hoàn tất. |
| `INVALID_IMAGE`, `INVALID_VIDEO`, `PARTIAL_MEDIA` | Dữ liệu không qua kiểm tra. Ứng dụng bỏ phần tạm. |
| `OUTPUT_CONFLICT` | File có sẵn hoặc thông tin xác minh không khớp. Kiểm tra file, lịch sử và thư mục cũ nếu có trước khi tải lại. |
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
| `Scan=COMPLETED` | Đã ở cuối mỗi lưới nhận diện được, không thấy chỉ báo đang tải và không thấy thay đổi qua 6 lần kiểm tra liên tiếp cách nhau 1 giây. Trang tải chậm hoặc thay đổi bố cục vẫn có thể làm thiếu bài. |
| `Scan=INCOMPLETE` | Chưa xác nhận được điểm cuối của một tab. Ứng dụng giữ phần đã quét và chưa tự tải. |
| `PostsTab=END_UNCONFIRMED` hoặc `ReelsTab=END_UNCONFIRMED` | Có dấu hiệu còn dữ liệu, lỗi phản hồi hoặc hoạt động chưa ổn định. |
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

Nhập URL và lưu file UTF-8, mỗi dòng một URL. Chạy tiếp sau khi lưu.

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
