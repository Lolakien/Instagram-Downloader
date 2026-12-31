"""Desktop UI. All Playwright work stays on the dedicated session thread."""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty
from time import monotonic

try:
    from PySide6.QtCore import QSettings, QSortFilterProxyModel, Qt, QTimer, QUrl
    from PySide6.QtGui import QDesktopServices, QFont
    from PySide6.QtWidgets import (
        QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel,
        QLineEdit, QProgressBar, QPushButton, QSizePolicy, QStackedWidget, QTableView,
        QVBoxLayout, QWidget,
    )
except ModuleNotFoundError:
    raise SystemExit('Cài giao diện bằng lệnh python -m pip install -e ".[gui]"') from None

from .discovery import OUTPUT, load_for_download
from .download import DownloadOptions, select
from .gui_view import STYLE, LimitBox, Results, Selector, configure_table, icon
from .gui_worker import Job, Worker
from .profiles import InputError, username

FULL, SCAN, REPORT = range(3)
ALL, SAMPLE, LIMIT = range(3)
HELP = {
    "SIGNED_OUT": "Phiên đã hết. Hãy đăng nhập lại.",
    "LOGIN_TIMEOUT": "Hết thời gian đăng nhập.",
    "VERIFY": "Instagram yêu cầu xác minh. Kiểm tra tài khoản trước khi chạy lại.",
    "LIMITED": "Instagram đang giới hạn thao tác. Hãy dừng và kiểm tra tài khoản.",
    "DENIED": "Instagram từ chối truy cập.",
    "BROWSER_ERROR": "Kiểm tra Chromium bằng lệnh python -m playwright install chromium",
    "BROWSER_CLOSED": "Đã đóng Chromium.",
    "SAVE_ERROR": "Kiểm tra dung lượng đĩa và quyền ghi vào thư mục.",
    "UNKNOWN": "Chưa nhận diện được lưới nội dung.",
    "PRIVATE": "Profile riêng tư.",
    "EMPTY": "Profile chưa có bài.",
    "UNAVAILABLE": "Không tìm thấy Profile.",
    "NETWORK_ERROR": "Kiểm tra kết nối mạng.",
    "CANCELLED": "Đã dừng.",
}


def label(text="", style="secondary"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(style)
    return widget


def line(layout, gap=10):
    row = QHBoxLayout()
    row.setSpacing(gap)
    layout.addLayout(row)
    return row


def panel(layout, stretch=0):
    frame = QFrame()
    frame.setObjectName("panel")
    layout.addWidget(frame, stretch)
    inside = QVBoxLayout(frame)
    inside.setContentsMargins(19, 16, 19, 16)
    inside.setSpacing(11)
    return inside


def button(layout, title, key, slot, style=""):
    widget = QPushButton(icon(key), title)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setObjectName(style)
    widget.clicked.connect(slot)
    layout.addWidget(widget)
    return widget


def entry(layout, title, key):
    field = QLineEdit()
    field.setAccessibleName(title)
    field.addAction(icon(key, "#9398ad"), QLineEdit.LeadingPosition)
    layout.addWidget(field, 1)
    return field


def number(n):
    return f"{n:,}".replace(",", ".")


class Window(QWidget):
    def __init__(self, settings=None):
        super().__init__()
        self.setWindowTitle("Instagram Downloader")
        self.setWindowIcon(icon("logo", size=40))
        self.setObjectName("window")
        self.setStyleSheet(STYLE)
        self.resize(1050, 785)
        self.setMinimumSize(835, 660)
        self.settings = settings if settings is not None else QSettings("InstagramDownloader", "Desktop")
        self.reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scan-reader")
        self.pending = self.report = self.report_path = None
        self.worker = self.job = self.started = None
        self.last_scan = self.last_run = self.active = None
        self.online = self.busy = self.closing = self.pausing = False
        self.mode = FULL
        self.elapsed = 0
        self.stats = [0] * 5
        self.files = 0
        body = QVBoxLayout(self)
        body.setContentsMargins(23, 18, 23, 18)
        body.setSpacing(14)
        header = line(body, 12)
        logo = label()
        logo.setPixmap(icon("logo", size=40).pixmap(40, 40))
        header.addWidget(logo)
        header.addWidget(label("Instagram Downloader", "brand"))
        header.addStretch()
        self.session = label()
        header.addWidget(self.session)
        self.login = button(header, "Đăng nhập", "profile", self.toggle_login)
        self.form_layout = panel(body)
        self._form(self.form_layout)
        self.metrics_layout = panel(body)
        self._metrics(self.metrics_layout)
        self.area_layout = panel(body, 1)
        self._activity(self.area_layout)
        self.url.textChanged.connect(self.changed)
        self.root.textChanged.connect(self.changed)
        self.scope.currentIndexChanged.connect(self.changed)
        self.limit.valueChanged.connect(self.changed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pump)
        self.timer.start(40)
        self.set_mode(FULL)
        self.url.setFocus()

    def _form(self, box):
        top = line(box)
        frame = QFrame()
        frame.setObjectName("segment")
        tabs = QHBoxLayout(frame)
        tabs.setContentsMargins(4, 4, 4, 4)
        tabs.setSpacing(2)
        self.modes = QButtonGroup(self)
        for i, (title, glyph) in enumerate((("Quét và tải", "down"), ("Chỉ quét", "scan"),
                                            ("Từ báo cáo", "file"))):
            tab = button(tabs, title, glyph, lambda checked=False, n=i: self.set_mode(n), "tab")
            tab.setCheckable(True)
            self.modes.addButton(tab, i)
        top.addWidget(frame)
        top.addStretch()
        self.open_folder = button(top, "Mở thư mục", "folder", self.open_output)
        self.source_title = label()
        box.addWidget(self.source_title)
        source = line(box)
        self.url = entry(source, "URL Profile", "link")
        self.url.setPlaceholderText("https://www.instagram.com/username/")
        self.url.returnPressed.connect(lambda: self.start.click() if self.start.isEnabled() else None)
        self.input_report = entry(source, "Báo cáo quét", "file")
        self.input_report.setReadOnly(True)
        self.input_report.setPlaceholderText("Chọn file scan_…json trong local/scans")
        self.paste = button(source, "Dán", "paste", self.paste_url)
        self.pick = button(source, "Chọn JSON", "folder", self.browse_report)

        fields = line(box, 16)
        save_box = QVBoxLayout()
        save_box.setSpacing(7)
        fields.addLayout(save_box, 1)
        self.save_label = label("Nơi lưu")
        save_box.addWidget(self.save_label)
        dest = line(save_box)
        self.root = entry(dest, "Thư mục gốc", "folder")
        self.root.setText(self.settings.value("root", str(Path("downloads").absolute()), type=str))
        self.scan_folder = entry(dest, "Thư mục báo cáo", "folder")
        self.scan_folder.setReadOnly(True)
        self.scan_folder.setText(str(OUTPUT.absolute()))
        self.browse = button(dest, "Chọn", "folder", self.browse_root)
        self.quantity = QWidget()
        count_box = QVBoxLayout(self.quantity)
        count_box.setContentsMargins(0, 0, 0, 0)
        count_box.setSpacing(7)
        count_box.addWidget(label("Phạm vi tải"))
        choices = line(count_box, 8)
        self.scope = Selector()
        self.scope.setAccessibleName("Phạm vi tải")
        self.scope.addItems(["Tất cả", "Thử 3 bài", "Giới hạn"])
        self.scope.setMinimumWidth(154)
        choices.addWidget(self.scope)
        self.limit = LimitBox()
        self.limit.setAccessibleName("Số bài đầu tiên")
        self.limit.setRange(1, 999999)
        self.limit.setValue(10)
        self.limit.setSuffix(" bài")
        choices.addWidget(self.limit)
        fields.addWidget(self.quantity)
        commands = line(box)
        self.hint = label()
        self.hint.setWordWrap(True)
        commands.addWidget(self.hint, 1)
        self.stop = button(commands, "Dừng", "stop", self.stop_session, "stop")
        self.pause = button(commands, "Tạm dừng", "pause", self.toggle_pause)
        self.start = button(commands, "Bắt đầu", "play", self.start_job, "primary")

    def _metrics(self, box):
        layout = line(box, 16)
        self.counters = []
        for i, (name, glyph, color) in enumerate((
            ("Tìm thấy", "found", "#a3baff"), ("Đã chọn", "selected", "#bd9aff"),
            ("Đã lưu", "saved", "#52deb1"), ("Bỏ qua", "skip", "#eac37e"),
            ("Lỗi", "error", "#ff84a0"),
        )):
            if i:
                divider = QFrame()
                divider.setObjectName("divider")
                divider.setFixedSize(1, 38)
                layout.addWidget(divider)
            badge = label()
            badge.setPixmap(icon(glyph, color, 20).pixmap(20, 20))
            layout.addWidget(badge)
            area = QVBoxLayout()
            area.setSpacing(0)
            layout.addLayout(area, 1)
            area.addWidget(label(name))
            counter = label("0", "metric")
            counter.setAccessibleName(name)
            area.addWidget(counter)
            self.counters.append(counter)

    def _activity(self, box):
        header = line(box)
        self.status = label("Sẵn sàng", "heading")
        self.status.setWordWrap(True)
        header.addWidget(self.status, 1)
        self.progress = label()
        header.addWidget(self.progress)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.scan_complete = False
        box.addWidget(self.bar)
        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.pages.setMinimumHeight(75)
        box.addWidget(self.pages, 1)
        self.results = Results()
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.results)
        self.proxy.setFilterKeyColumn(3)
        self.proxy.setFilterRole(Qt.UserRole)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        configure_table(self.table)
        self.pages.addWidget(self.table)
        self.empty = QWidget()
        message = QVBoxLayout(self.empty)
        message.setSpacing(6)
        message.addStretch()
        self.picture = label()
        self.picture.setPixmap(icon("empty", "#ab8ce8", 38).pixmap(38, 38))
        self.empty_title = label("", "heading")
        self.empty_text = label()
        for widget in (self.picture, self.empty_title, self.empty_text):
            message.addWidget(widget, 0, Qt.AlignCenter)
        message.addStretch()
        self.pages.addWidget(self.empty)
        footer = line(box)
        self.filter = Selector()
        self.filter.setAccessibleName("Lọc danh sách")
        for name, status in (("Tất cả trạng thái", ""), ("Đang xử lý", "ACTIVE"), ("Chờ tải", "WAITING"),
                             ("Đã lưu", "SAVED"), ("Bỏ qua", "SKIPPED"), ("Lỗi", "ERROR")):
            self.filter.addItem(name, status)
        self.filter.currentIndexChanged.connect(self.filter_rows)
        footer.addWidget(self.filter)
        footer.addStretch()
        self.scan_button = button(footer, "Báo cáo quét", "file", lambda: self.show_report(self.last_scan))
        self.run_button = button(footer, "Nhật ký tải", "file", lambda: self.show_report(self.last_run))

    def resizeEvent(self, event):
        compact = self.height() < 735
        self.layout().setSpacing(9 if compact else 14)
        margin = 10 if compact else 18
        self.layout().setContentsMargins(23, margin, 23, margin)
        for layout in (self.form_layout, self.metrics_layout, self.area_layout):
            padding = 10 if compact else 16
            layout.setContentsMargins(19, padding, 19, padding)
            layout.setSpacing(7 if compact else 11)
        self.picture.setVisible(not compact)
        super().resizeEvent(event)

    def set_mode(self, mode):
        if self.modes.checkedId() != -1 and self.mode == mode:
            return
        self.mode = mode
        self.modes.button(mode).setChecked(True)
        self.url.setVisible(mode != REPORT)
        self.paste.setVisible(mode != REPORT)
        self.input_report.setVisible(mode == REPORT)
        self.pick.setVisible(mode == REPORT)
        self.source_title.setText("Báo cáo quét đã hoàn tất" if mode == REPORT else "URL Profile")
        self.save_label.setText("Nơi lưu báo cáo quét" if mode == SCAN else "Thư mục gốc")
        self.scan_folder.setVisible(mode == SCAN)
        self.root.setVisible(mode != SCAN)
        self.browse.setVisible(mode != SCAN)
        self.quantity.setVisible(mode != SCAN)
        if mode == REPORT:
            latest = self.last_scan
            if latest and latest != self.report_path and latest.is_file():
                self.read_report(latest)
            self.scope.setCurrentIndex(SAMPLE)
        else:
            self.scope.setCurrentIndex(ALL)
        self.changed()

    def paste_url(self):
        self.url.setText(QApplication.clipboard().text().strip())

    def browse_root(self):
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục gốc", self.root.text())
        if path:
            self.root.setText(str(Path(path)))

    def browse_report(self):
        path, _ = QFileDialog.getOpenFileName(self, "Chọn báo cáo quét", str(OUTPUT.absolute()),
                                             "Báo cáo quét (*.json)")
        if path:
            self.read_report(Path(path))

    def read_report(self, path):
        if self.pending:
            self.pending.cancel()
        self.report_path = path
        self.last_scan = None
        self.report = None
        self.report_error = None
        self.input_report.setText(str(path))
        self.input_report.setCursorPosition(0)
        self.input_report.setToolTip(str(path))
        self.pending = self.reader.submit(load_for_download, path)
        self.scope.setCurrentIndex(SAMPLE)
        self.changed()

    def selection(self):
        if self.mode == REPORT:
            if self.pending:
                raise InputError("Đang kiểm tra báo cáo…")
            if not self.report:
                raise InputError(getattr(self, "report_error", None) or "Chọn báo cáo đã quét xong.")
            name = self.report.name
        else:
            try:
                name = username(self.url.text())
            except InputError:
                raise InputError("Nhập một URL Profile hợp lệ." if self.url.text().strip()
                                 else "Nhập URL để nhận diện thư mục Profile.") from None
        root = Path(self.root.text().strip())
        if self.mode != SCAN and not root.is_absolute():
            raise InputError("Chọn đường dẫn tuyệt đối cho thư mục gốc.")
        return Job(name, root, self.report if self.mode == REPORT else None,
                   self.mode == SCAN, self.scope.currentIndex() == SAMPLE,
                   self.limit.value() if self.scope.currentIndex() == LIMIT else None)

    def changed(self):
        if self.busy:
            return
        self.limit.setVisible(self.scope.currentIndex() == LIMIT)
        self.reset()
        try:
            self.job = self.selection()
        except InputError as exc:
            self.job = None
            self.hint.setText(str(exc))
        else:
            self.hint.setText(f"@{self.job.name}" if self.mode == SCAN else f"Profile_{self.job.name}")
            if self.job.report:
                self.last_scan = self.report_path
                options = DownloadOptions(self.job.report, self.job.limit, self.job.sample)
                entries = select(self.job.report, options)
                self.queue(len(self.job.report.sources), entries)
                self.status.setText(f"Sẵn sàng tải từ báo cáo  ·  @{self.job.name}")
        self.controls()
        self.refresh()

    def reset(self):
        self.results.replace([])
        self.stats = [0] * 5
        self.filter.setCurrentIndex(0)
        self.active = self.started = None
        self.files = self.elapsed = 0
        self.status.setText("Sẵn sàng")
        self.last_run = None
        self.scan_complete = False

    def controls(self):
        stopping = self.worker and self.worker.stopping.is_set()
        locked = self.busy or bool(stopping) or bool(self.worker and not self.online)
        for widget in [self.url, self.root, self.paste, self.pick, self.browse, self.quantity, *self.modes.buttons()]:
            widget.setEnabled(not locked)
        self.login.setEnabled(not locked)
        self.login.setText("Đăng xuất" if self.online else "Đăng nhập")
        self.session.setText("●  Đã đăng nhập" if self.online else "●  Chưa đăng nhập")
        self.session.setStyleSheet("color:#58dfb4" if self.online else "color:#b0b3c5")
        self.start.setEnabled(not locked and self.job is not None)
        self.start.setText("Quét" if self.mode == SCAN else "Tải 3 bài thử" if self.scope.currentIndex() == SAMPLE
                           else "Bắt đầu")
        self.pause.setEnabled(self.busy and self.online and not stopping)
        self.pause.setText("Tiếp tục" if self.pausing else "Tạm dừng")
        self.pause.setIcon(icon("play" if self.pausing else "pause"))
        self.stop.setEnabled(bool(self.worker and (self.busy or not self.online) and not stopping))
        self.open_folder.setEnabled(self.job is not None or self.mode == SCAN)
        self.scan_button.setEnabled(bool(self.last_scan))
        self.run_button.setEnabled(bool(self.last_run))

    def open_output(self):
        if self.mode == SCAN:
            path = OUTPUT.absolute()
        elif self.job:
            path = self.job.root / f"Profile_{self.job.name}"
            if not path.exists():
                path = self.job.root
        else:
            return
        try:
            path.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError
        except OSError:
            self.hint.setText("Không mở được thư mục. Kiểm tra đường dẫn.")

    def show_report(self, path):
        if (not path or path.suffix.lower() != ".json" or not path.is_file()
                or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute())))):
            self.hint.setText("Không mở được báo cáo.")

    def connect_browser(self, job=None):
        self.worker = Worker()
        if job:
            self.worker.submit(job)
        self.status.setText("Đăng nhập trực tiếp trong Chromium")
        self.worker.start()
        self.controls()

    def toggle_login(self):
        if self.worker:
            self.stop_session()
        else:
            self.connect_browser()

    def start_job(self):
        if self.busy or not self.job or (self.worker and self.worker.stopping.is_set()):
            return
        self.reset()
        self.busy = True
        self.started = monotonic()
        self.last_scan = self.report_path if self.job.report else None
        if not self.job.scan_only:
            self.settings.setValue("root", str(self.job.root))
        if self.worker:
            self.status.setText("Đang chuẩn bị…")
            try:
                self.worker.submit(self.job)
            except RuntimeError:
                self.finish("Đang đóng phiên. Hãy mở lại sau khi đã đóng.")
                return
        else:
            self.connect_browser(self.job)
        self.controls()
        self.refresh()

    def toggle_pause(self):
        if not self.worker or not self.busy:
            return
        self.pausing = not self.pausing
        if self.pausing:
            self.worker.paused.set()
            self.status.setText("Đang chờ tạm dừng…")
        else:
            self.worker.paused.clear()
            self.status.setText("Đang tiếp tục…")
        self.controls()

    def stop_session(self):
        if self.worker:
            self.worker.stop()
            self.status.setText("Đang đóng phiên…")
            self.controls()

    def queue(self, discovered, items):
        self.stats[:2] = [discovered, len(items)]
        self.results.replace([[i.code, "Reel" if i.reel else "Post", "WAITING", 0] for i in items])

    def finish(self, text):
        if self.active is not None:
            self.results.change(self.active, "STOPPED")
            self.active = None
        if self.started is not None:
            self.elapsed = int(monotonic() - self.started)
        self.started = None
        self.busy = self.pausing = False
        self.status.setText(text)
        self.controls()

    def receive(self, key, args):
        if key == "online":
            self.online = True
            self.status.setText("Đang chuẩn bị…" if self.busy else "Sẵn sàng")
            self.controls()
        elif key == "access" and args[0] == "GRID_VISIBLE":
            self.status.setText("Đang quét Posts…")
        elif key == "scanning":
            tab, scroll, self.stats[0] = args
            self.status.setText(f"Đang quét {tab}  ·  Lần cuộn {number(scroll)}")
        elif key == "scan_report":
            status, self.last_scan, data = args
            self.stats[0] = data["total"]
            if self.mode == SCAN or status != "COMPLETED":
                self.results.replace([[i["code"], i["type"], "SCANNED", 0] for i in data["items"]])
            self.controls()
        elif key == "queue":
            self.queue(*args)
            self.status.setText("Đang tải…")
        elif key == "active":
            self.active = args[0]
            self.results.change(self.active, "ACTIVE")
            self.status.setText(f"Đang xử lý bài {number(self.active + 1)} / {number(self.stats[1])}")
            if self.filter.currentIndex() == 0:
                self.table.scrollTo(self.proxy.mapFromSource(self.results.index(self.active, 0)))
        elif key == "result":
            index, status, files = args
            self.results.change(index, status, files)
            self.stats[{"SAVED": 2, "SKIPPED": 3}.get(status, 4)] += 1
            self.files += files
            self.active = None
        elif key == "paused":
            self.status.setText("Đã tạm dừng")
        elif key == "resumed":
            self.status.setText("Đang tiếp tục…")
        elif key == "run_report":
            self.last_run = args[0]
            self.controls()
        elif key == "done":
            code, reason = args
            if code:
                self.finish(HELP.get(reason, reason or "Có bài tải lỗi. Chọn bộ lọc Lỗi để kiểm tra."))
            else:
                self.scan_complete = self.mode == SCAN
                self.finish("Đã quét xong" if self.scan_complete else "Đã hoàn tất")
        elif key == "closed":
            reason = args[0]
            self.online = False
            self.worker = None
            if reason == "CANCELLED" and not self.busy:
                self.finish("Đã đóng phiên")
            else:
                self.finish(f"{HELP[reason]}  ({reason})" if reason in HELP else reason)
            if self.closing:
                self.close()

    def filter_rows(self):
        self.proxy.setFilterFixedString(self.filter.currentData() or "")
        self.refresh()

    def refresh(self):
        for counter, count in zip(self.counters, self.stats):
            counter.setText(number(count))
        found, selected, saved, skipped, errors = self.stats
        n = saved + skipped + errors
        if self.started is not None:
            self.elapsed = int(monotonic() - self.started)
        scanning = self.busy and not selected
        percent = n * 100 / selected if selected else 100 if self.scan_complete else 0
        percent_text = f"{percent:.1f}".replace(".", ",") if 0 < percent < 100 else str(int(percent))
        self.bar.setRange(0, 0 if scanning else 10000)
        self.bar.setValue(round(percent * 100))
        timer = f"{self.elapsed // 60:02d}:{self.elapsed % 60:02d}"
        summary = f"{number(n)} / {number(selected)} bài   ·   {percent_text}%" if selected else f"{number(found)} bài"
        self.progress.setText(f"{summary}   ·   {number(self.files)} file   ·   {timer}")
        self.filter.setEnabled(bool(self.results.rows))
        if self.proxy.rowCount() > 0:
            self.pages.setCurrentWidget(self.table)
        else:
            self.pages.setCurrentWidget(self.empty)
            if self.results.rows:
                title, note = "Không có bài phù hợp", "Chọn một trạng thái khác để xem danh sách."
            elif self.busy:
                title, note = "Đang chuẩn bị danh sách", "Giữ cửa sổ Chromium mở trong khi ứng dụng chạy."
            elif self.mode == REPORT:
                title, note = "Chọn báo cáo quét", "Bạn có thể tải từ danh sách đã lưu mà không cần quét lại Profile."
            else:
                title, note = "Chưa có bài nào", "Dán URL Profile hoặc chọn Từ báo cáo để dùng danh sách đã quét."
            self.empty_title.setText(title)
            self.empty_text.setText(note)

    def pump(self):
        if self.pending and self.pending.done() and not self.closing:
            try:
                self.report = self.pending.result()
            except InputError as exc:
                self.report_error = str(exc)
            except Exception:
                self.report_error = "Không đọc được báo cáo quét."
            finally:
                self.pending = None
            if self.mode == REPORT:
                self.changed()
        if self.worker is None:
            return
        # Bound each update to keep scrolling, painting and Stop responsive.
        deadline = monotonic() + 0.008
        while self.worker and monotonic() < deadline:
            try:
                key, args = self.worker.events.get_nowait()
            except Empty:
                break
            self.receive(key, args)
        self.refresh()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
            self.closing = True
            self.stop_session()
            return
        self.reader.shutdown(wait=False, cancel_futures=True)
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("Instagram Downloader")
    if sys.platform == "win32":
        app.setFont(QFont("Segoe UI"))
    window = Window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
