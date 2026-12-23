"""Non-blocking import feedback, independent of the minimized main window."""
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout


class ImportNotice(QFrame):
    def __init__(self):
        flags = Qt.WindowType
        super().__init__(None, flags.Tool | flags.FramelessWindowHint |
                         flags.WindowStaysOnTopHint | flags.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setObjectName("importNotice")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(5)
        self.title, self.detail = QLabel(), QLabel()
        for label in (self.title, self.detail):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        self.title.setObjectName("noticeTitle")
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def display(self, title, detail, *, error=False):
        accent = "#ffb56b" if error else "#5ce0bd"
        self.setStyleSheet(f"""
            QFrame#importNotice {{ background: #162536; border-left: 5px solid {accent}; }}
            QFrame#importNotice QLabel {{ background: transparent; color: #eef4fa; font-size: 14px; padding: 0; }}
            QFrame#importNotice QLabel#noticeTitle {{ color: {accent}; font-size: 16px; font-weight: bold; }}
        """)
        self.title.setText(title)
        self.detail.setText(detail.strip()[:220])
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.setFixedWidth(min(400, area.width() - 32))
        self.adjustSize()
        self.move(area.right() - self.width() - 16, area.bottom() - self.height() - 16)
        self.show()
        self.timer.start(10000 if error else 6500)

    def mousePressEvent(self, event):
        self.hide()
