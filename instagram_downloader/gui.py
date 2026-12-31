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
        QLineEdit, QMenu, QProgressBar, QPushButton, QSizePolicy, QStackedWidget, QTabBar, QTableView,
        QVBoxLayout, QWidget,
    )
except ModuleNotFoundError:
    raise SystemExit('Cài giao diện bằng lệnh python -m pip install -e ".[gui]"') from None

from .discovery import OUTPUT, load_for_download
from .download import DownloadOptions, select
from .gui_view import STYLE, LimitBox, Results, Selector, configure_table, icon
from .gui_worker import Job, Worker
from .media import Item
from .profiles import InputError, username
from .storage import folder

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
    return QVBoxLayout(frame)


def button(layout, title, key, slot, style=""):
    widget = QPushButton(title)
    if key:
        widget.setIcon(icon(key))
    widget.setCursor(Qt.PointingHandCursor)
    widget.setObjectName(style)
    widget.clicked.connect(slot)
    layout.addWidget(widget)
    return widget


def field_row(fields, caption, stretch):
    box = QVBoxLayout()
    box.setSpacing(7)
    fields.addLayout(box, stretch)
    box.addWidget(caption)
    return line(box, 8)


def entry(layout, title):
    field = QLineEdit()
    field.setAccessibleName(title)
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
        self.setMinimumSize(745, 640)
        available = self.screen().availableGeometry()
        self.resize(min(940, available.width() - 32), min(930, available.height() - 68))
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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = self._strip(outer, "header")
        logo = label()
        logo.setPixmap(icon("logo", size=35).pixmap(35, 35))
        self.header.addWidget(logo)
        self.header.addWidget(label("Instagram Downloader", "brand"))
        self.header.addStretch()
        self.dot = label("●")
        self.header.addWidget(self.dot)
        self.session = label()
        self.header.addWidget(self.session)
        self.login = button(self.header, "Đăng nhập", None, self.toggle_login)

        self.body = QVBoxLayout()
        outer.addLayout(self.body, 1)
        self.form_layout = panel(self.body)
        self._form(self.form_layout)
        self._metrics()
        self.area_layout = panel(self.body, 1)
        self._activity(self.area_layout)

        self.footer = self._strip(outer, "footer")
        self.footer.addWidget(label("Instagram Downloader  ·  Posts + Reels", "small"))
        self.footer.addStretch()
        self.scan_button = button(self.footer, "Báo cáo quét", "file", lambda: self.show_report(self.last_scan), "link")
        self.run_button = button(self.footer, "Nhật ký tải", "file", lambda: self.show_report(self.last_run), "link")
        self.url.textChanged.connect(self.changed)
        self.root.textChanged.connect(self.changed)
        self.scope.currentIndexChanged.connect(self.changed)
        self.limit.valueChanged.connect(self.changed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pump)
        self.timer.start(40)
        self.set_mode(FULL)
        self.url.setFocus()

    @staticmethod
    def _strip(outer, name):
        frame = QFrame()
        frame.setObjectName(name)
        outer.addWidget(frame)
        layout = QHBoxLayout(frame)
        layout.setSpacing(12)
        return layout

    def _form(self, box):
        self.source_title = label()
        address = QVBoxLayout()
        address.setSpacing(7)
        box.addLayout(address)
        address.addWidget(self.source_title)
        source = line(address)
        self.url = entry(source, "URL Profile Instagram")
        self.url.setPlaceholderText("https://www.instagram.com/username/")
        self.input_report = entry(source, "Báo cáo quét")
        self.input_report.setReadOnly(True)
        self.input_report.setPlaceholderText("Chọn file scan_…json trong local/scans")
        self.paste = button(source, "Dán", "paste", self.paste_url, "paste")
        self.pick = button(source, "Chọn JSON", "folder", self.browse_report)

        fields = line(box, 14)
        self.save_label = label()
        dest = field_row(fields, self.save_label, 2)
        self.root = entry(dest, "Thư mục gốc")
        self.root.setText(self.settings.value("root", str(Path("downloads").absolute()), type=str))
        self.scan_folder = entry(dest, "Thư mục báo cáo")
        self.scan_folder.setReadOnly(True)
        self.scan_folder.setText(str(OUTPUT.absolute()))
        self.browse = button(dest, "", "folder", self.browse_root, "browse")
        self.browse.setAccessibleName("Chọn thư mục gốc")
        self.browse.setToolTip("Chọn thư mục gốc")
        self.folder_label = label()
        self.folder = entry(field_row(fields, self.folder_label, 1), "Tên thư mục")
        self.folder.setReadOnly(True)
        self.folder.setFocusPolicy(Qt.ClickFocus)
        self.folder.setPlaceholderText("Tự nhận diện")
        self.quantity = QWidget()
        count_box = QVBoxLayout(self.quantity)
        count_box.setContentsMargins(0, 0, 0, 0)
        count_box.setSpacing(7)
        count_box.addWidget(label("Giới hạn"))
        choices = line(count_box, 8)
        self.scope = Selector()
        self.scope.setAccessibleName("Phạm vi tải")
        self.scope.addItems(["Tất cả", "Thử 3 bài", "Giới hạn"])
        self.scope.setMinimumWidth(118)
        choices.addWidget(self.scope)
        self.limit = LimitBox()
        self.limit.setAccessibleName("Số bài đầu tiên")
        self.limit.setRange(1, 999999)
        self.limit.setValue(10)
        self.limit.setSuffix(" bài")
        choices.addWidget(self.limit)
        fields.addWidget(self.quantity)

        commands = line(box, 12)
        frame = QFrame()
        frame.setObjectName("segment")
        tabs = QHBoxLayout(frame)
        tabs.setContentsMargins(4, 4, 4, 4)
        tabs.setSpacing(2)
        self.modes = QButtonGroup(self)
        for i, title in ((SCAN, "Chỉ quét"), (FULL, "Quét và tải"), (REPORT, "Từ báo cáo")):
            tab = button(tabs, title, None, lambda checked=False, n=i: self.set_mode(n), "tab")
            tab.setCheckable(True)
            self.modes.addButton(tab, i)
        commands.addWidget(frame)
        commands.addStretch()
        self.stop = button(commands, "Dừng", "stop", self.stop_session, "stop")
        self.pause = button(commands, "Tạm dừng", "pause", self.toggle_pause, "primary")
        self.start = button(commands, "Bắt đầu", "play", self.start_job, "primary")
        self.url.returnPressed.connect(self.start.click)

    def _metrics(self):
        layout = line(self.body, 12)
        self.cards = []
        self.counters = {}
        for i, name, color in ((0, "Tìm thấy", "#f4f2fc"), (2, "Đã lưu", "#5ddeba"),
                               (3, "Bỏ qua", "#ffbc69"), (4, "Lỗi", "#ff809b")):
            card = panel(layout, 1)
            self.cards.append(card)
            card.addWidget(label(name))
            counter = label("0", "metric")
            counter.setStyleSheet(f"color:{color}")
            counter.setAccessibleName(name)
            card.addWidget(counter)
            self.counters[i] = counter

    def _activity(self, box):
        header = line(box)
        self.status = label("Sẵn sàng", "heading")
        self.status.setWordWrap(True)
        header.addWidget(self.status, 1)
        self.percent = label("0%", "percent")
        header.addWidget(self.percent)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.scan_complete = False
        box.addWidget(self.bar)
        details = line(box)
        self.progress = label()
        self.timer_text = label()
        details.addWidget(self.progress)
        details.addStretch()
        details.addWidget(self.timer_text)

        listing = QVBoxLayout()
        listing.setSpacing(0)
        box.addLayout(listing, 1)
        self.filter = QTabBar()
        self.filter.setAccessibleName("Lọc danh sách")
        self.filter.setExpanding(False)
        self.filter.setDrawBase(False)
        for name, status in (("Tất cả", ""), ("Đang xử lý", "ACTIVE"), ("Chờ tải", "WAITING"),
                             ("Đã lưu", "SAVED"), ("Bỏ qua", "SKIPPED"), ("Lỗi", "ERROR")):
            self.filter.setTabData(self.filter.addTab(name), status)
        self.filter.currentChanged.connect(self.filter_rows)
        listing.addWidget(self.filter)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        listing.addWidget(divider)
        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.pages.setMinimumHeight(74)
        listing.addWidget(self.pages, 1)
        self.results = Results()
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.results)
        self.proxy.setFilterKeyColumn(3)
        self.proxy.setFilterRole(Qt.UserRole)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        configure_table(self.table)
        self.table.clicked.connect(self.click_row)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.pages.addWidget(self.table)
        self.empty = QWidget()
        message = QVBoxLayout(self.empty)
        message.setContentsMargins(0, 0, 0, 0)
        message.setSpacing(6)
        message.addStretch()
        self.picture = label()
        self.picture.setPixmap(icon("empty", "#ab8ce8", 36).pixmap(36, 36))
        self.empty_title = label("", "heading")
        self.empty_text = label()
        for widget in (self.picture, self.empty_title, self.empty_text):
            message.addWidget(widget, 0, Qt.AlignCenter)
        message.addStretch()
        self.pages.addWidget(self.empty)
        footer = line(box)
        self.hint = label()
        self.hint.setWordWrap(True)
        footer.addWidget(self.hint, 1)
        self.open_folder = button(footer, "Mở thư mục", "folder", self.open_output, "open")

    def resizeEvent(self, event):
        # Grow the gutters gradually so crossing a breakpoint never hides a row.
        scale = min(1.0, max(0.0, (self.height() - 680) / 290))

        def space(small, large):
            return round(small + (large - small) * scale)

        self.header.setContentsMargins(21, space(6, 13), 21, space(6, 13))
        self.footer.setContentsMargins(21, space(1, 5), 21, space(1, 5))
        self.body.setSpacing(space(9, 18))
        margin = space(9, 23)
        self.body.setContentsMargins(21, margin, 21, margin)
        padding = space(8, 20)
        for layout in (self.form_layout, self.area_layout):
            layout.setContentsMargins(19, padding, 19, padding)
        self.form_layout.setSpacing(space(8, 20))
        self.area_layout.setSpacing(space(6, 11))
        for card in self.cards:
            padding = space(7, 17)
            card.setContentsMargins(16, padding, 16, padding)
            card.setSpacing(space(2, 8))
        self.picture.setVisible(self.height() >= 740)
        self.table.verticalHeader().setDefaultSectionSize(space(58, 76))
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
        self.source_title.setText("Báo cáo quét đã hoàn tất" if mode == REPORT else "URL Profile Instagram")
        self.save_label.setText("Nơi lưu báo cáo quét" if mode == SCAN else "Nơi lưu")
        self.folder_label.setText("Tài khoản" if mode == SCAN else "Tên thư mục")
        self.folder.setAccessibleName(self.folder_label.text())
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
            self.notice = str(exc)
            self.folder.clear()
        else:
            self.folder.setText(f"@{self.job.name}" if self.mode == SCAN else f"Profile_{self.job.name}")
            self.folder.setCursorPosition(0)
            if self.job.report:
                self.last_scan = self.report_path
                options = DownloadOptions(self.job.report, self.job.limit, self.job.sample)
                entries = select(self.job.report, options)
                self.queue(len(self.job.report.sources), entries)
                self.status.setText(f"Sẵn sàng tải từ báo cáo  ·  @{self.job.name}")
        self.folder.setToolTip(self.folder.text())
        self.root.setToolTip(self.root.text())
        self.controls()
        self.refresh()

    def reset(self):
        self.notice = ""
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
        self.session.setText("Đã đăng nhập" if self.online else "Chưa đăng nhập")
        self.dot.setStyleSheet("color:#58dfb4" if self.online else "color:#efbc70")
        self.start.setEnabled(not locked and self.job is not None)
        self.start.setText("Quét" if self.mode == SCAN else "Tải 3 bài thử" if self.scope.currentIndex() == SAMPLE
                           else "Bắt đầu")
        self.start.setVisible(not self.busy)
        self.pause.setVisible(self.busy)
        self.pause.setEnabled(bool(self.busy and self.online and not stopping))
        self.pause.setText("Tiếp tục" if self.pausing else "Tạm dừng")
        self.pause.setIcon(icon("play" if self.pausing else "pause"))
        self.stop.setEnabled(bool(self.worker and (self.busy or not self.online) and not stopping))
        self.open_folder.setEnabled(self.job is not None or self.mode == SCAN)
        self.scan_button.setEnabled(bool(self.last_scan))
        self.run_button.setEnabled(bool(self.last_run))

    def click_row(self, index):
        if index.column() == 4:
            self.row_menu(index, self.table.visualRect(index).bottomRight())

    def context_menu(self, point):
        index = self.table.indexAt(point)
        if index.isValid():
            self.row_menu(index, point)

    def row_menu(self, index, point):
        source = self.proxy.mapToSource(index)
        code, kind, status, _ = self.results.rows[source.row()]
        item = Item(code, kind == "Reel")
        menu = QMenu(self.table)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.addAction("Sao chép mã bài", lambda: QApplication.clipboard().setText(code))
        menu.addAction("Sao chép liên kết", lambda: QApplication.clipboard().setText(item.url))
        if self.job and status in ("SAVED", "SKIPPED"):
            path = folder(self.job.name, item, self.job.root)
            menu.addAction("Mở thư mục bài", lambda: self.open_path(path))
        menu.popup(self.table.viewport().mapToGlobal(point))

    def open_output(self):
        if self.mode == SCAN:
            path = OUTPUT.absolute()
        elif self.job:
            path = self.job.root / f"Profile_{self.job.name}"
            if not path.exists():
                path = self.job.root
        else:
            return
        self.open_path(path, create=True)

    def open_path(self, path, *, create=False):
        try:
            if create:
                path.mkdir(parents=True, exist_ok=True)
            if not path.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError
        except OSError:
            self.notice = "Không mở được thư mục. Kiểm tra đường dẫn."
        else:
            self.notice = ""
        self.refresh()

    def show_report(self, path):
        if (not path or path.suffix.lower() != ".json" or not path.is_file()
                or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute())))):
            self.notice = "Không mở được báo cáo."
        else:
            self.notice = ""
        self.refresh()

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
            kind = self.results.rows[self.active][1]
            self.status.setText(f"Đang xử lý {kind} {number(self.active + 1)}")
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
        self.proxy.setFilterFixedString(self.filter.tabData(self.filter.currentIndex()) or "")
        self.refresh()

    def refresh(self):
        for i, counter in self.counters.items():
            counter.setText(number(self.stats[i]))
        found, selected, saved, skipped, errors = self.stats
        n = saved + skipped + errors
        if self.started is not None:
            self.elapsed = int(monotonic() - self.started)
        scanning = self.busy and not selected
        percent = n * 100 / selected if selected else 100 if self.scan_complete else 0
        percent_text = f"{percent:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        self.percent.setText("…" if scanning else f"{percent_text}%")
        self.bar.setRange(0, 0 if scanning else 10000)
        self.bar.setValue(round(percent * 100))
        hours, seconds = divmod(self.elapsed, 3600)
        self.timer_text.setText(f"{hours:02d}:{seconds // 60:02d}:{seconds % 60:02d}")
        if selected:
            self.progress.setText(f"{number(n)} / {number(selected)} bài đã chọn   ·   {number(self.files)} file")
        else:
            self.progress.setText(f"{number(found)} bài tìm thấy")
        count = self.proxy.rowCount()
        self.hint.setText(self.notice or f"Hiển thị {number(count)} bài")
        self.filter.setEnabled(bool(self.results.rows))
        if count:
            self.pages.setCurrentWidget(self.table)
        else:
            self.pages.setCurrentWidget(self.empty)
            if self.results.rows:
                title, note = "Không có bài phù hợp", "Chọn một trạng thái khác để xem danh sách."
            elif self.busy:
                title, note = "Đang chuẩn bị danh sách", "Giữ cửa sổ Chromium mở trong khi ứng dụng chạy."
            elif self.job and not self.job.report:
                title = f"@{self.job.name}"
                note = f'Chọn “{self.start.text()}” để quét cả Posts và Reels.'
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
