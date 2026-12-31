"""Presentation and a virtualized result list for the desktop window."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QComboBox, QHeaderView, QSpinBox, QTableView

ICONS = {
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "up": '<path d="m6 15 6-6 6 6"/>',
    "profile": '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 6 0 0 1 16 0v2"/>',
    "folder": '<path d="M3 6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z M3 10h18"/>',
    "link": '<path d="M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2"/>',
    "paste": '<rect x="8" y="3" width="8" height="5" rx="2"/><path d="M8 5H5v16h14V5h-3M9 13h6M9 17h5"/>',
    "file": '<path d="M5 3h9l5 5v13H5ZM14 3v6h5M9 13h6M9 17h4"/>',
    "scan": '<path d="M3 9V4h5m8 0h5v5m0 6v5h-5m-8 0H3v-5M4 12h16"/>',
    "down": '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
    "play": '<path d="M6 4v16l13-8Z"/>',
    "pause": '<path d="M8 5v14m8-14v14" stroke-width="3"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "saved": '<path d="M5 12l5 5L20 6" stroke-width="2.5"/>',
    "skip": '<path d="M5 5v14l11-7ZM19 5v14"/>',
    "error": '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 3v.3"/>',
    "selected": '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="m7 12 4 4 6-7"/>',
    "found": '<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
    "photo": '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="9" r="1.5"/><path d="m4 17 5-4 4 4 4-6 4 5"/>',
    "reel": '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="M3 9h18M8 3l3 6m3-6 3 6m-7 3v6l5-3Z"/>',
    "empty": '<rect x="3" y="3" width="18" height="18" rx="5"/><path d="M12 7v9m-4-4 4 4 4-4"/>',
}
LOGO = """<defs><linearGradient id="g" x1="0%" y1="0%" x2="90%" y2="90%">
<stop stop-color="#9759ff"/><stop offset=".55" stop-color="#e64898"/>
<stop offset="1" stop-color="#ff984d"/></linearGradient></defs>
<rect width="24" height="24" rx="7" fill="url(#g)" stroke="none"/>
<path d="M12 5.6v9m-4-4 4 4 4-4M6.7 17.9h10.6" stroke="white"/>"""


def icon(name, color="#c3c5d8", size=18):
    body = LOGO if name == "logo" else ICONS[name]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none">{body}</svg>')
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


STYLE = """
QWidget { background:transparent; color:#eff0f8; font-size:14px; }
QWidget#window { background:#101118; }
QLabel#brand { font-weight:700; font-size:22px; }
QLabel#secondary { color:#abb0c2; font-size:13px; }
QLabel#heading { font-weight:600; font-size:15px; }
QLabel#metric { font-weight:700; font-size:22px; }
QFrame#panel { background:#1a1c26; border:1px solid #2d303d; border-radius:15px; }
QFrame#segment { background:#11131c; border-radius:10px; }
QFrame#divider { background:#303340; }
QLineEdit, QSpinBox, QComboBox {
    background:#12141d; border:1px solid #383b4a; padding:0 11px; border-radius:8px;
    min-height:36px; selection-background-color:#7145ce; color:#f5f4fa;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPushButton:focus { border-color:#a785fb; }
QComboBox::drop-down { border:none; width:25px; }
QSpinBox::up-button, QSpinBox::down-button { border:none; width:26px; }
QComboBox QAbstractItemView { background:#212431; border:1px solid #393c4c; selection-background-color:#523d79; }
QPushButton {
    background:#262936; border:1px solid #3a3d4d; padding:0 14px; border-radius:8px;
    font-weight:600; font-size:13px; min-height:36px;
}
QPushButton:hover { background:#333646; border-color:#55596f; }
QPushButton:pressed { background:#1c1f2a; }
QPushButton#tab { background:transparent; border:1px solid transparent; min-height:30px; color:#aeb3c7; padding:0 13px; }
QPushButton#tab:hover { color:white; background:#292d3e; }
QPushButton#tab:checked { background:#39304e; color:#e6d7ff; border-color:#564175; }
QPushButton#primary { color:white; border-color:#a785f5; background:#7d50df; min-width:96px; }
QPushButton#primary:hover { background:#8d60ee; }
QPushButton#primary:disabled { color:#c3b1e9; background:#48376a; border-color:#5c4982; }
QPushButton#stop:enabled { background:#38242f; border-color:#583345; color:#ff9ba9; }
QPushButton#stop:hover:enabled { background:#4d2939; }
QPushButton:disabled, QLineEdit:disabled, QComboBox:disabled { color:#82869a; background:#20222d; border-color:#2f3240; }
QProgressBar { background:#303341; border:0; border-radius:3px; }
QProgressBar::chunk { border-radius:3px; background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #8861ff,stop:1 #f360a6); }
QTableView { border:none; color:#e6e6f2; background:#1a1c26; alternate-background-color:#1e202b;
             selection-background-color:#393150; selection-color:white; outline:0; }
QHeaderView { background:#222531; }
QHeaderView::section { background:#222531; border:none; color:#b5bacd; font-size:13px; padding:7px 6px; }
QScrollBar:vertical { background:#171923; width:10px; border:0; }
QScrollBar::handle:vertical { background:#45495d; min-height:24px; border-radius:5px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QToolTip { background:#272b39; color:#eff0ff; border:1px solid #484a60; padding:5px; }
"""

LABELS = {"WAITING": "Chờ tải", "ACTIVE": "Đang xử lý", "SCANNED": "Đã quét",
          "SAVED": "Đã lưu", "SKIPPED": "Bỏ qua", "STOPPED": "Đã dừng"}
COLORS = {"WAITING": "#bcc0d0", "ACTIVE": "#c8abff", "SCANNED": "#95bfff",
          "SAVED": "#58dfb4", "SKIPPED": "#efc77d", "STOPPED": "#a9adc0"}


class Selector(QComboBox):
    def __init__(self):
        super().__init__()
        self.arrow = icon("chevron", "#aaaec5", 17)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        self.arrow.paint(painter, self.width() - 24, self.height() // 2 - 8, 16, 16)
        painter.end()


class LimitBox(QSpinBox):
    def __init__(self):
        super().__init__()
        self.up = icon("up", size=14)
        self.down = icon("chevron", size=14)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        self.up.paint(painter, self.width() - 22, 5, 14, 14)
        self.down.paint(painter, self.width() - 22, self.height() - 19, 14, 14)
        painter.end()


class Results(QAbstractTableModel):
    headers = ("STT", "Mã bài", "Loại", "Trạng thái", "Số file")

    def __init__(self):
        super().__init__()
        self.rows = []
        self.icons = {"Post": icon("photo", "#a090fe"), "Reel": icon("reel", "#fa92c4")}

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def change(self, index, status, count=0):
        self.rows[index][2:] = [status, count]
        self.dataChanged.emit(self.index(index, 3), self.index(index, 4))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)

    def headerData(self, section, orientation, role):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        i, col = index.row(), index.column()
        code, kind, status, count = self.rows[i]
        if role == Qt.DisplayRole:
            return (str(i + 1), code, kind, LABELS.get(status, status), str(count) if count else "—")[col]
        if role == Qt.UserRole:
            return status if status in LABELS else "ERROR"
        if role == Qt.ForegroundRole and col == 3:
            return QColor(COLORS.get(status, "#ff839d"))
        if role == Qt.DecorationRole and col == 2:
            return self.icons[kind]
        if role == Qt.ToolTipRole:
            return status if col == 3 else code


def configure_table(table: QTableView):
    table.setShowGrid(False)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(34)
    table.setSelectionBehavior(QTableView.SelectRows)
    table.setSelectionMode(QTableView.SingleSelection)
    table.setEditTriggers(QTableView.NoEditTriggers)
    table.setAlternatingRowColors(True)
    header = table.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.Stretch)
    for column, size in ((0, 65), (2, 125), (4, 88)):
        header.setSectionResizeMode(column, QHeaderView.Fixed)
        header.resizeSection(column, size)
