"""Presentation and a virtualized result list for the desktop window."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QComboBox, QHeaderView, QSpinBox, QStyle, QStyledItemDelegate, QTableView

ICONS = {
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "up": '<path d="m6 15 6-6 6 6"/>',
    "folder": '<path d="M3 6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z M3 10h18"/>',
    "paste": '<rect x="8" y="3" width="8" height="5" rx="2"/><path d="M8 5H5v16h14V5h-3M9 13h6M9 17h5"/>',
    "file": '<path d="M5 3h9l5 5v13H5ZM14 3v6h5M9 13h6M9 17h4"/>',
    "play": '<path d="M6 4v16l13-8Z" fill="#ffffff" stroke="#ffffff"/>',
    "pause": '<path d="M8 5v14m8-14v14" stroke-width="3"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2" fill="#d0cfdf"/>',
    "photo": '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="9" r="1.5"/><path d="m4 17 5-4 4 4 4-6 4 5"/>',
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
QWidget { background:transparent; color:#f1f1f8; font-size:13px; }
QWidget#window { background:#12121a; }
QFrame#header { background:#15151e; border-bottom:1px solid #30303e; }
QFrame#footer { background:#14141d; border-top:1px solid #30303e; }
QLabel#brand { font-weight:700; font-size:16px; }
QLabel#secondary { color:#b2b4c7; }
QLabel#small { color:#9b9db2; font-size:12px; }
QLabel#heading { font-weight:600; font-size:15px; }
QLabel#percent { color:#c6a3ff; font-weight:600; }
QLabel#metric { font-weight:600; font-size:25px; }
QFrame#panel { background:#1c1d29; border:1px solid #303141; border-radius:13px; }
QFrame#segment { background:#13141e; border-radius:10px; }
QFrame#divider { background:#353646; }
QLineEdit, QSpinBox, QComboBox {
    background:#13141e; border:1px solid #3c3c50; padding:0 11px; border-radius:8px;
    min-height:40px; selection-background-color:#7145ce; color:#f5f4fa;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPushButton:focus { border-color:#a785fb; }
QComboBox::drop-down { border:none; width:26px; }
QSpinBox::up-button, QSpinBox::down-button { border:none; width:25px; }
QComboBox QAbstractItemView, QMenu {
    background:#212331; border:1px solid #424457; selection-background-color:#523d79; padding:4px;
}
QMenu::item { padding:7px 14px; border-radius:5px; }
QMenu::item:selected { background:#4d386e; }
QPushButton {
    background:#292a39; border:1px solid #3c3e50; padding:0 14px; border-radius:8px;
    min-height:37px;
}
QPushButton:hover { background:#343648; border-color:#57596f; }
QPushButton:pressed { background:#1d1e2b; }
QPushButton#browse, QPushButton#paste { min-height:40px; }
QPushButton#browse { min-width:44px; padding:0; }
QPushButton#open { min-height:33px; font-size:12px; padding:0 11px; }
QPushButton#tab { background:transparent; border:1px solid transparent; min-height:32px; color:#b4b7cb; padding:0 12px; }
QPushButton#tab:hover { color:white; background:#2a2b40; }
QPushButton#tab:checked { background:#483660; color:#e3cdff; border-color:#60497e; }
QPushButton#primary { color:white; border-color:#a785f5; background:#8050dd; min-width:72px; font-weight:600; }
QPushButton#primary:hover { background:#9362ed; }
QPushButton#primary:disabled { color:#cbb6ed; background:#49366c; border-color:#59427d; }
QPushButton#stop:hover:enabled { background:#4d2939; border-color:#653749; color:#ffabbb; }
QPushButton:disabled { color:#9296ad; background:#242634; border-color:#343645; }
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled { color:#c0c1d1; border-color:#353749; }
QPushButton#link { font-size:12px; color:#c8b2f5; background:transparent; border:none; padding:0 4px; min-height:26px; }
QPushButton#link:hover, QPushButton#link:focus { background:#322947; }
QPushButton#link:disabled { color:#8b8da2; }
QProgressBar { background:#343546; border:0; border-radius:3px; }
QProgressBar::chunk { border-radius:3px; background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #8963ff,stop:1 #f360a6); }
QTabBar::tab { background:transparent; padding:11px 0 10px; margin-right:23px;
               color:#adb0c4; border-bottom:2px solid transparent; }
QTabBar::tab:hover { color:#dfcffd; }
QTabBar::tab:selected { color:#c7a7ff; border-color:#ab7fff; }
QTableView { border:none; color:#e6e6f2; background:#1c1d29; outline:0; }
QScrollBar:vertical { background:#1c1d29; width:7px; border:0; }
QScrollBar::handle:vertical { background:#4b4b61; min-height:24px; border-radius:3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QToolTip { background:#272b39; color:#eff0ff; border:1px solid #484a60; padding:5px; }
"""

LABELS = {"WAITING": "Pending", "ACTIVE": "Downloading", "SCANNED": "Scanned",
          "SAVED": "Completed", "SKIPPED": "Skipped", "STOPPED": "Stopped"}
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
    headers = ("Item", "Completed", "Progress", "Status", "Actions")

    def __init__(self):
        super().__init__()
        self.rows = []

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def change(self, index, status, count=0):
        self.rows[index][2:] = [status, count]
        self.dataChanged.emit(self.index(index, 1), self.index(index, 3))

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
            progress = {"SAVED": "100%", "ACTIVE": "…"}.get(status, "—")
            return (f"{kind} {i + 1}", f"{count} file" + ("s" if count != 1 else "") if count else "—", progress,
                    LABELS.get(status, status), "…")[col]
        if role == Qt.UserRole:
            return status if status in LABELS else "ERROR"
        if role == Qt.UserRole + 1:
            return code, kind
        if role == Qt.ToolTipRole:
            return {3: status, 4: "Actions"}.get(col, code)
        if role == Qt.AccessibleTextRole and col == 0:
            return f"{kind} {i + 1}, ID {code}"


class MediaRow(QStyledItemDelegate):
    """Draw only visible items, keeping the queue independent of media/network access."""
    palettes = (("#5f51a1", "#ae679b"), ("#395c84", "#599b9b"),
                ("#a45374", "#e29a7d"), ("#42539c", "#8b76bf"))

    def __init__(self, parent):
        super().__init__(parent)
        self.glyphs = {"Post": icon("photo", "#ffffff", 19), "Reel": icon("play", "#ffffff", 19)}

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.Antialiasing)
        if option.state & QStyle.State_Selected:
            painter.fillRect(rect, QColor("#332d49"))
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor("#252635"))
        painter.fillRect(rect.left(), rect.bottom(), rect.width(), 1, QColor("#303141"))
        font = QFont(option.font)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#b5b6cc"))
        text = index.data()
        if index.column() == 0:
            code, kind = index.data(Qt.UserRole + 1)
            self.title(painter, rect, text, code, kind)
        elif index.column() == 3:
            self.badge(painter, rect, text, index.data(Qt.UserRole))
        elif index.column() == 4:
            font.setPixelSize(19)
            painter.setFont(font)
            painter.drawText(rect.adjusted(0, -7, 0, 0), Qt.AlignCenter, text)
        else:
            painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()

    def title(self, painter, rect, text, code, kind):
        height = min(51, rect.height() - 14)
        tile = QRect(rect.x(), rect.center().y() - height // 2, 44, height)
        first, last = self.palettes[sum(map(ord, code)) % len(self.palettes)]
        gradient = QLinearGradient(tile.topLeft(), tile.bottomRight())
        gradient.setColorAt(0, QColor(first))
        gradient.setColorAt(1, QColor(last))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(tile, 7, 7)
        glyph = QRect(0, 0, 20, 20)
        glyph.moveCenter(tile.center())
        self.glyphs[kind].paint(painter, glyph)
        line = QRect(rect.x() + 56, rect.center().y() + 1, rect.width() - 61, 20)
        painter.setPen(QColor("#a4a7be"))
        caption = painter.fontMetrics().elidedText(f"ID  {code}", Qt.ElideMiddle, line.width())
        painter.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, caption)
        font = painter.font()
        font.setPixelSize(13)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#f0f1f8"))
        painter.drawText(line.translated(0, -21), Qt.AlignLeft | Qt.AlignVCenter, text)

    @staticmethod
    def badge(painter, rect, text, status):
        color = QColor(COLORS.get(status, "#ff839d"))
        background = QColor(color)
        background.setAlpha(31)
        metrics = painter.fontMetrics()
        text = metrics.elidedText(text, Qt.ElideRight, rect.width() - 20)
        pill = QRect(0, 0, metrics.horizontalAdvance(text) + 17, 26)
        pill.moveCenter(rect.center())
        painter.setPen(Qt.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(pill, 6, 6)
        painter.setPen(color)
        painter.drawText(pill, Qt.AlignCenter, text)


def configure_table(table: QTableView):
    table.setShowGrid(False)
    table.verticalHeader().hide()
    table.horizontalHeader().hide()
    table.setItemDelegate(MediaRow(table))
    table.setSelectionBehavior(QTableView.SelectRows)
    table.setSelectionMode(QTableView.SingleSelection)
    table.setEditTriggers(QTableView.NoEditTriggers)
    table.setVerticalScrollMode(QTableView.ScrollPerPixel)
    table.setMouseTracking(True)
    header = table.horizontalHeader()
    header.setMinimumSectionSize(30)
    header.setSectionResizeMode(QHeaderView.Stretch)
    for column, size in ((1, 108), (2, 96), (3, 155), (4, 34)):
        header.setSectionResizeMode(column, QHeaderView.Fixed)
        header.resizeSection(column, size)
