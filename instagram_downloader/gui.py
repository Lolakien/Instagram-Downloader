"""Desktop UI. All Playwright work stays on the dedicated session thread."""

import subprocess
import sys
from contextlib import chdir, nullcontext
from pathlib import Path
from queue import Empty
from tempfile import mkdtemp
from time import monotonic

try:
    from PySide6.QtCore import QSettings, QSortFilterProxyModel, Qt, QTimer, QUrl
    from PySide6.QtGui import QDesktopServices, QFont
    from PySide6.QtWidgets import (
        QApplication,
        QButtonGroup,
        QFileDialog,
        QFrame,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMenu,
        QProgressBar,
        QPushButton,
        QSizePolicy,
        QStackedWidget,
        QTabBar,
        QTreeView,
        QVBoxLayout,
        QWidget,
    )
except ModuleNotFoundError:
    raise SystemExit('Install the desktop app with python -m pip install -e ".[gui]"') from None

from . import catalog
from .direct import DEFAULT_LOOKUPS
from .gui_view import STYLE, LimitBox, Results, Selector, configure_table, icon
from .gui_worker import Job, Worker
from .media import Item, MediaError
from .profiles import InputError, username
from .storage import file_at

FULL, SCAN, RESUME = range(3)
ALL, SAMPLE, LIMIT, MODE_OPTION = range(4)
HELP = {
    "NO_USABLE_SOURCE": "No source available. Run Scan & Download to refresh. Check Pending in the log.",
    "PENDING_SOURCES": "Some items lack a complete source. See Pending and the download log.",
    "LOOKUPS_PAUSED": "3 lookups found no source. Further lookups stopped for this run.",
    "REPEATED_FAILURES": "3 consecutive failures. Session kept open. Use Resume to retry.",
    "AUTH_UNKNOWN": "Could not verify login. Check Chromium before continuing.",
    "UNEXPECTED_PAGE": "Unexpected response. Check Chromium before continuing.",
    "SIGNED_OUT": "Session expired. Log in again.",
    "LOGIN_TIMEOUT": "Login timed out.",
    "VERIFY": "Instagram requires verification. Check your account before restarting.",
    "LIMITED": "Instagram has limited activity. Check your account before continuing.",
    "DENIED": "Instagram denied access.",
    "BROWSER_ERROR": "Install Chromium with python -m playwright install chromium",
    "BROWSER_CLOSED": "Chromium closed.",
    "SAVE_ERROR": "Check free space and folder permissions.",
    "INCOMPLETE": "Grid end not confirmed. Partial results kept. Check the scan report.",
    "STALLED": "The grid stopped responding. Partial results kept.",
    "UNKNOWN": "Could not detect the profile grid.",
    "PRIVATE": "Private profile.",
    "EMPTY": "No posts found.",
    "UNAVAILABLE": "Profile not found.",
    "NETWORK_ERROR": "Check your network connection.",
    "CANCELLED": "Stopped.",
    "NO_HISTORY": "No history here. Check the save location or run Scan & Download first.",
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
    return f"{n:,}"


class Window(QWidget):
    def __init__(self, settings=None, *, clean_test=False):
        super().__init__()
        self.clean_test = clean_test
        self.setWindowTitle("Instagram Downloader" + (" · Clean test" if clean_test else ""))
        self.setWindowIcon(icon("logo", size=40))
        self.setObjectName("window")
        self.setStyleSheet(STYLE)
        self.setMinimumSize(745, 640)
        available = self.screen().availableGeometry()
        self.resize(min(940, available.width() - 32), min(930, available.height() - 68))
        self.settings = (
            None
            if clean_test
            else (settings if settings is not None else QSettings("InstagramDownloader", "Desktop"))
        )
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
        self.header.addWidget(label(self.windowTitle(), "brand"))
        self.header.addStretch()
        self.dot = label("●")
        self.header.addWidget(self.dot)
        self.session = label()
        self.header.addWidget(self.session)
        self.login = button(self.header, "Log in", None, self.toggle_login)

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
        self.scan_button = button(
            self.footer, "Scan report", "file", lambda: self.show_report(self.last_scan), "link"
        )
        self.run_button = button(
            self.footer, "Download log", "file", lambda: self.show_report(self.last_run), "link"
        )
        self.url.textChanged.connect(self.changed)
        self.root.textChanged.connect(self.changed)
        self.scope.currentIndexChanged.connect(self.changed)
        self.limit.valueChanged.connect(self.changed)
        self.lookups.valueChanged.connect(self.changed)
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
        address = QVBoxLayout()
        address.setSpacing(7)
        box.addLayout(address)
        address.addWidget(label("Instagram URL"))
        source = line(address)
        self.url = entry(source, "Instagram URL")
        self.url.setPlaceholderText("https://www.instagram.com/username/")
        self.paste = button(source, "Paste", "paste", self.paste_url, "paste")

        fields = line(box, 14)
        self.save_label = label()
        dest = field_row(fields, self.save_label, 2)
        self.root = entry(dest, "Save location")
        default_root = str(Path("downloads").absolute())
        self.root.setText(
            default_root if self.clean_test else self.settings.value("root", default_root, type=str)
        )
        self.root.setReadOnly(self.clean_test)
        self.browse = button(dest, "", "folder", self.browse_root, "browse")
        self.browse.setAccessibleName("Choose save location")
        self.browse.setToolTip("Choose save location")
        self.folder_label = label()
        self.folder = entry(field_row(fields, self.folder_label, 1), "Folder name")
        self.folder.setReadOnly(True)
        self.folder.setFocusPolicy(Qt.ClickFocus)
        self.folder.setPlaceholderText("Auto-detect")
        self.quantity = QWidget()
        count_box = QVBoxLayout(self.quantity)
        count_box.setContentsMargins(0, 0, 0, 0)
        count_box.setSpacing(7)
        count_box.addWidget(label("Limit"))
        choices = line(count_box, 8)
        self.scope = Selector()
        self.scope.setAccessibleName("Download limit")
        self.scope.addItems(["All", "Sample 3", "Custom"])
        self.scope.setMinimumWidth(118)
        choices.addWidget(self.scope)
        self.limit = LimitBox()
        self.limit.setAccessibleName("Number of items")
        self.limit.setRange(1, 999999)
        self.limit.setValue(10)
        self.limit.setSuffix(" items")
        choices.addWidget(self.limit)
        fields.addWidget(self.quantity)

        commands = line(box, 7)
        frame = QFrame()
        frame.setObjectName("segment")
        tabs = QHBoxLayout(frame)
        tabs.setContentsMargins(4, 4, 4, 4)
        tabs.setSpacing(2)
        self.modes = QButtonGroup(self)
        for i, title in ((SCAN, "Scan only"), (FULL, "Scan && Download"), (RESUME, "Resume")):
            tab = button(tabs, title, None, lambda checked=False, n=i: self.set_mode(n), "tab")
            tab.setCheckable(True)
            self.modes.addButton(tab, i)
        commands.addWidget(frame)
        commands.addStretch()
        self.lookup_label = label("Lookups")
        self.lookups = LimitBox()
        self.lookups.setRange(0, 9999)
        self.lookups.setValue(DEFAULT_LOOKUPS)
        self.lookups.setFixedWidth(88)
        self.lookups.setAccessibleName("Maximum extra post requests")
        tip = "Extra post requests per run. Set 0 to use profile data only. Media transfers are separate."
        self.lookups.setToolTip(tip)
        self.lookup_label.setToolTip(tip)
        commands.addWidget(self.lookup_label)
        commands.addWidget(self.lookups)
        self.stop = button(commands, "Stop", "stop", self.stop_job, "stop")
        self.pause = button(commands, "Pause", "pause", self.toggle_pause, "primary")
        self.start = button(commands, "Start", "play", self.start_job, "primary")
        self.url.returnPressed.connect(self.start.click)

    def _metrics(self):
        layout = line(self.body, 12)
        self.cards = []
        self.counters = {}
        for i, name, color in (
            (0, "Discovered", "#f4f2fc"),
            (2, "Downloaded", "#5ddeba"),
            (3, "Skipped", "#ffbc69"),
            (4, "Failed", "#ff809b"),
        ):
            card = panel(layout, 1)
            self.cards.append(card)
            title = label(name)
            if i == 0:
                self.total_title = title
            card.addWidget(title)
            counter = label("0", "metric")
            counter.setStyleSheet(f"color:{color}")
            counter.setAccessibleName(name)
            card.addWidget(counter)
            self.counters[i] = counter

    def _activity(self, box):
        header = line(box)
        self.status = label("Ready", "heading")
        self.status.setWordWrap(True)
        header.addWidget(self.status, 1)
        self.percent = label("0%", "percent")
        header.addWidget(self.percent)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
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
        self.filter.setAccessibleName("Filter items")
        self.filter.setExpanding(False)
        self.filter.setDrawBase(False)
        for name, status in (
            ("All", ""),
            ("Downloading", "ACTIVE"),
            ("Pending", "WAITING"),
            ("Completed", "SAVED"),
            ("Skipped", "SKIPPED"),
            ("Failed", "ERROR"),
        ):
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
        self.proxy.setAutoAcceptChildRows(True)
        self.table = QTreeView()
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
        self.open_folder = button(footer, "Open folder", "folder", self.open_output, "open")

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
        super().resizeEvent(event)

    def set_mode(self, mode):
        if self.modes.checkedId() != -1 and self.mode == mode:
            return
        self.mode = mode
        self.modes.button(mode).setChecked(True)
        self.save_label.setText("Save location")
        self.folder_label.setText("Profile" if mode == SCAN else "Folder name")
        self.folder.setAccessibleName(self.folder_label.text())
        self.quantity.setVisible(mode != SCAN)
        self.lookup_label.setVisible(mode != SCAN)
        self.lookups.setVisible(mode != SCAN)
        # The last option is mode-specific. Never carry Quick test into Open 1.
        if self.scope.currentIndex() == MODE_OPTION or mode != RESUME:
            self.scope.setCurrentIndex(ALL)
        self.scope.removeItem(MODE_OPTION)
        if mode == RESUME:
            self.scope.addItem("Browser (1)")
        elif mode == FULL:
            self.scope.addItem("Quick test")
        self.changed()

    def paste_url(self):
        self.url.setText(QApplication.clipboard().text().strip())

    def browse_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose save location", self.root.text())
        if path:
            self.root.setText(str(Path(path)))

    def selection(self):
        try:
            name = username(self.url.text())
        except InputError:
            raise InputError(
                "Enter a valid Instagram profile URL."
                if self.url.text().strip()
                else "Enter a profile URL to detect the folder name."
            ) from None
        root = Path(self.root.text().strip())
        if not root.is_absolute():
            raise InputError("Choose an absolute path for the save location.")
        quick = self.mode == FULL and self.scope.currentIndex() == MODE_OPTION
        return Job(
            name,
            root,
            resume=self.mode == RESUME,
            scan_only=self.mode == SCAN,
            sample=self.scope.currentIndex() == SAMPLE,
            lookups=0 if quick else self.lookups.value(),
            quick=quick,
            browser_one=self.mode == RESUME and self.scope.currentIndex() == MODE_OPTION,
            limit=self.limit.value() if self.scope.currentIndex() == LIMIT else None,
        )

    def changed(self):
        if self.busy:
            return
        browser_one = self.mode == RESUME and self.scope.currentIndex() == MODE_OPTION
        quick = self.mode == FULL and self.scope.currentIndex() == MODE_OPTION
        self.lookups.setVisible(self.mode != SCAN and not browser_one and not quick)
        self.lookup_label.setVisible(self.mode != SCAN and not browser_one and not quick)
        self.start.setText("Open 1" if browser_one else "Start")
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
        self.status.setText("Ready")
        self.last_scan = self.last_run = None
        self.scan_complete = False
        self.restored = 0
        self.request_summary = ""
        self.source_summary = self.remaining_summary = self.scan_note = ""
        self.known = None
        self.total_title.setText("Known" if self.mode == RESUME else "Discovered")

    def controls(self):
        stopping = self.worker and self.worker.stopping.is_set()
        cancelling = self.worker and self.worker.cancelled.is_set()
        blocked = self.worker and self.worker.blocked.is_set()
        locked = self.busy or bool(stopping or blocked) or bool(self.worker and not self.online)
        for widget in [
            self.url,
            self.root,
            self.paste,
            self.browse,
            self.quantity,
            self.lookups,
            *self.modes.buttons(),
        ]:
            widget.setEnabled(not locked)
        if self.clean_test:
            self.browse.setEnabled(False)
        self.login.setEnabled(not stopping)
        self.login.setText("Log out" if self.worker else "Log in")
        self.session.setText(
            "Check access"
            if blocked
            else "Logged in"
            if self.online
            else "Signing in…"
            if self.worker
            else "Logged out"
        )
        self.dot.setStyleSheet("color:#58dfb4" if self.online else "color:#efbc70")
        self.start.setEnabled(not locked and self.job is not None)
        self.start.setVisible(not self.busy)
        self.pause.setVisible(self.busy)
        self.pause.setEnabled(bool(self.busy and self.online and not (stopping or cancelling or blocked)))
        self.pause.setText("Continue" if self.pausing else "Pause")
        self.pause.setIcon(icon("play" if self.pausing else "pause"))
        self.stop.setEnabled(bool(self.worker and self.busy and not (stopping or cancelling or blocked)))
        self.open_folder.setEnabled(self.job is not None)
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
        parent = source.parent()
        position = source.row() if parent.isValid() else 0
        row = parent.row() if parent.isValid() else source.row()
        code, kind, status, _ = self.results.rows[row]
        item = Item(code, kind == "Reel")
        menu = QMenu(self.table)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.addAction("Copy ID", lambda: QApplication.clipboard().setText(code))
        menu.addAction("Copy link", lambda: QApplication.clipboard().setText(item.url))
        if self.job and status in ("SAVED", "SKIPPED"):
            job = self.job
            menu.addAction("Show in folder", lambda: self.show_item(job, item, position))
        menu.popup(self.table.viewport().mapToGlobal(point))

    def show_item(self, job, item, position=0):
        try:
            path = file_at(job.name, item, job.root, position)
            if sys.platform == "win32":
                subprocess.Popen(["explorer.exe", "/select,", str(path.absolute())])
            else:
                self.open_path(path.parent)
        except (OSError, MediaError):
            self.notice = "Cannot locate this item. Check the files and history."
            self.refresh()

    def open_output(self):
        if self.job:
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
            self.notice = "Cannot open folder. Check the path."
        else:
            self.notice = ""
        self.refresh()

    def show_report(self, path):
        if (
            not path
            or path.suffix.lower() != ".json"
            or not path.is_file()
            or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute())))
        ):
            self.notice = "Cannot open report."
        else:
            self.notice = ""
        self.refresh()

    def connect_browser(self, job=None):
        self.worker = Worker()
        if job:
            self.worker.submit(job)
        self.status.setText("Log in to Instagram in Chromium")
        self.worker.start()
        self.controls()

    def toggle_login(self):
        if self.worker:
            self.stop_session()
        else:
            self.connect_browser()

    def start_job(self):
        if (
            self.busy
            or not self.job
            or (self.worker and (self.worker.stopping.is_set() or self.worker.blocked.is_set()))
        ):
            return
        self.reset()
        self.busy = True
        self.started = monotonic()
        if self.settings is not None:
            self.settings.setValue("root", str(self.job.root))
        if self.worker:
            self.status.setText("Preparing…")
            try:
                self.worker.submit(self.job)
            except RuntimeError:
                self.finish("Closing session. Try again once it has closed.")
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
            self.status.setText("Pausing…")
        else:
            self.worker.paused.clear()
            self.status.setText("Resuming…")
        self.controls()

    def stop_job(self):
        if self.worker and self.busy:
            self.worker.stop()
            self.status.setText("Stopping task…")
            self.controls()

    def stop_session(self):
        if self.worker:
            self.worker.shutdown()
            self.status.setText("Closing session…")
            self.controls()

    def queue(self, discovered, items):
        total = self.known if self.known is not None else discovered + self.restored
        self.stats[:2] = [total, len(items)]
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
            self.status.setText("Preparing…" if self.busy else "Ready")
            self.controls()
        elif key == "access" and args[0] == "GRID_VISIBLE":
            self.status.setText("Scanning Posts…")
        elif key == "scanning":
            tab, scroll, self.stats[0] = args
            self.status.setText(f"Scanning {tab}  ·  Scroll {number(scroll)}")
        elif key == "scan_report":
            status, self.last_scan, data = args
            self.stats[0] = data["total"]
            if status == "INCOMPLETE":
                self.scan_note = f"Posts: {data['posts_tab']} · Reels: {data['reels_tab']}"
            elif status == "COMPLETED" and data.get("reels_tab") == "NOT_SEEN":
                self.scan_note = "Reels tab not confirmed"
            if self.mode == SCAN or status != "COMPLETED":
                self.results.replace([[i["code"], i["type"], "SCANNED", 0] for i in data["items"]])
            self.controls()
        elif key == "restoring":
            self.status.setText("Checking saved items…")
        elif key == "checking":
            self.status.setText(f"Checking history {number(args[0])} / {number(args[1])}")
        elif key == "known":
            self.known = args[0]
        elif key == "sources":
            ready, expired, risk = args
            self.source_summary = f"Ready at start {ready} · Expired {expired}"
            if risk:
                self.source_summary += f" · May expire {risk}"
            if not ready and not self.lookups.value():
                self.source_summary += " · Scan again for missing sources"
        elif key == "remaining":
            left, pending, reasons = args
            self.remaining_summary = f"Unprocessed {left}" if left else ""
            if pending:
                self.remaining_summary += " " + ", ".join(f"{k} {v}" for k, v in reasons.items())
        elif key == "restored":
            self.restored = args[0]
            self.controls()
        elif key == "queue":
            self.queue(*args)
            self.status.setText("Downloading…")
        elif key == "active":
            self.active = args[0]
            self.results.change(self.active, "ACTIVE")
            kind = self.results.rows[self.active][1]
            self.status.setText(f"Downloading {kind} {number(self.active + 1)}")
            if self.filter.currentIndex() == 0:
                self.table.scrollTo(self.proxy.mapFromSource(self.results.index(self.active, 0)))
        elif key == "album":
            self.results.album(self.active, args[0])
            self.expand_album(self.active)
        elif key == "file":
            position, name = args
            self.results.file_progress(self.active, position, name)
            if not name:
                parent = self.proxy.mapFromSource(self.results.index(self.active, 0))
                if parent.isValid() and self.table.isExpanded(parent):
                    self.table.scrollTo(self.proxy.index(position, 0, parent))
        elif key == "result":
            index, status, files = args
            self.results.change(index, "WAITING" if status == "DEFERRED" else status, files)
            if self.filter.currentIndex() and index in self.results.albums:
                self.expand_album(index)
            if status != "DEFERRED":
                self.stats[{"SAVED": 2, "SKIPPED": 3}.get(status, 4)] += 1
            self.files += files
            self.active = None
        elif key == "paused":
            self.status.setText("Paused")
        elif key == "resumed":
            self.status.setText("Resuming…")
        elif key == "requests":
            stats, deferred = args
            self.request_summary = (
                f"Browser {stats['browser']}  ·  Lookups {stats['lookups']}"
                f"  ·  Reused {stats['reused']}  ·  Media {stats['media']}"
            )
            if deferred:
                self.request_summary += f"  ·  Pending {deferred}"
        elif key == "run_report":
            self.last_run = args[0]
            self.controls()
        elif key == "done":
            code, reason = args
            if code:
                self.finish(HELP.get(reason, reason or "Some downloads failed. Select Failed for details."))
            else:
                self.scan_complete = self.mode == SCAN
                self.finish(
                    "Reels tab not confirmed"
                    if self.scan_note
                    else "Scan complete"
                    if self.scan_complete
                    else "All items already saved"
                    if self.restored and not self.stats[1]
                    else "Completed"
                )
        elif key == "blocked":
            self.online = False
            reason = args[0]
            self.finish(f"{reason} · Check Chromium. Log out before starting another task.")
        elif key == "closed":
            reason = args[0]
            self.online = False
            self.worker = None
            if reason == "CANCELLED" and not self.busy:
                self.finish("Session closed")
            else:
                self.finish(f"{HELP[reason]}  ({reason})" if reason in HELP else reason)
            if self.closing:
                self.close()

    def expand_album(self, row):
        parent = self.proxy.mapFromSource(self.results.index(row, 0))
        if parent.isValid():
            self.table.expand(parent)

    def filter_rows(self):
        self.proxy.setFilterFixedString(self.filter.tabData(self.filter.currentIndex()) or "")
        for row in self.results.albums:
            self.expand_album(row)
        self.refresh()

    def refresh(self):
        for i, counter in self.counters.items():
            counter.setText(number(self.stats[i]))
        found, selected, saved, skipped, errors = self.stats
        n = saved + skipped + errors
        if self.started is not None:
            self.elapsed = int(monotonic() - self.started)
        scanning = self.busy and not selected
        percent = n * 100 / selected if selected else 100 if self.scan_complete or self.restored else 0
        percent_text = f"{percent:.2f}".rstrip("0").rstrip(".")
        self.percent.setText("…" if scanning else f"{percent_text}%")
        self.bar.setRange(0, 0 if scanning else 10000)
        self.bar.setValue(round(percent * 100))
        hours, seconds = divmod(self.elapsed, 3600)
        self.timer_text.setText(f"{hours:02d}:{seconds // 60:02d}:{seconds % 60:02d}")
        if selected:
            self.progress.setText(
                f"{number(n)} / {number(selected)} items   ·   {number(self.files)} file"
                + ("" if self.files == 1 else "s")
            )
        else:
            self.progress.setText(f"{number(found)} items discovered")
        count = self.proxy.rowCount()
        summary = f"Showing {number(count)} item" + ("" if count == 1 else "s")
        if self.restored:
            summary += f"   ·   {number(self.restored)} already saved"
        details = [
            self.request_summary or summary,
            self.source_summary,
            self.remaining_summary,
            self.scan_note,
        ]
        if self.restored and self.request_summary:
            details.append(f"Already saved {number(self.restored)}")
        self.hint.setText(self.notice or " · ".join(x for x in details if x))
        self.filter.setEnabled(bool(self.results.rows))
        if count:
            self.pages.setCurrentWidget(self.table)
        else:
            self.pages.setCurrentWidget(self.empty)
            if self.results.rows:
                title, note = "No matching items", "Select a different filter to see more items."
            elif self.busy:
                title, note = "Preparing your queue", "Keep Chromium open while the app is running."
            elif self.mode == RESUME and self.restored and not selected:
                title, note = "Nothing pending", "Use Scan & Download to look for new posts and reels."
            elif self.job and self.job.quick:
                title = "Test the first profile screen"
                note = "Up to 3 items. No scrolling, Reels tab or extra post requests."
            elif self.job and self.job.browser_one:
                title = "Open one item in Chromium"
                note = "Opens the first pending item only. The page may send multiple requests."
            elif self.mode == RESUME:
                title = "Resume downloads"
                note = (
                    "No extra lookups. Only media cached in this session can download."
                    if self.lookups.value() == 0
                    else "Use the same profile URL and save location."
                )
            elif self.job:
                title = f"@{self.job.name}"
                note = (
                    "Scan posts and reels. Download only sources found during this scan."
                    if self.mode == FULL and self.lookups.value() == 0
                    else f"Click {self.start.text()} to scan both posts and reels."
                )
            else:
                title, note = "No items yet", "Paste an Instagram profile URL to scan posts and reels."
            self.empty_title.setText(title)
            self.empty_text.setText(note)

    def pump(self):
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
        event.accept()


def new_test_directory():
    """Use one fresh workspace per launch. Never copy or remove earlier sessions."""
    local = Path.cwd() / "local"
    parent = local / "clean-tests"
    for directory in (local, parent):
        catalog.exists(directory)  # Reject symlinks and junctions.
        directory.mkdir(exist_ok=True)
    return Path(mkdtemp(prefix="run-", dir=parent))


def main():
    clean_test = "--clean-test" in sys.argv[1:]
    app = QApplication([arg for arg in sys.argv if arg != "--clean-test"])
    app.setStyle("Fusion")
    app.setApplicationName("Instagram Downloader")
    if sys.platform == "win32":
        app.setFont(QFont("Segoe UI"))
    # The worker uses relative paths for scan imports, reports and default media.
    # Change directory before any job or settings object is created.
    try:
        workspace = chdir(new_test_directory()) if clean_test else nullcontext()
    except (OSError, MediaError):
        print("Cannot create an isolated test directory. Check local/clean-tests.")
        return 2
    with workspace:
        window = Window(clean_test=clean_test)
        window.show()
        return app.exec()


if __name__ == "__main__":
    sys.exit(main())
