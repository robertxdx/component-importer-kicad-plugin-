"""A second toolbar invocation asks the existing window to come forward."""
import ctypes
import sys
import time

from PyQt6.QtCore import QFileSystemWatcher, QTimer, Qt
from PyQt6.QtWidgets import QApplication
from session import IDENTIFIER


def set_taskbar_identity():
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(IDENTIFIER)


class Activation:
    def __init__(self, settings):
        self.marker = settings / "restore.request"
        self.window = None
        self.listener = None
        self.timer = None

    def listen(self):
        # Only the holder of importer.lock runs this listener. Notifications
        # are best-effort, so also poll for requests made during startup.
        self.listener = QFileSystemWatcher([str(self.marker.parent)])
        self.listener.directoryChanged.connect(self.restore)
        self.timer = QTimer()
        self.timer.timeout.connect(self.restore)
        self.timer.start(750)

    def request(self):
        # One empty file per settings folder. Simultaneous clicks coalesce.
        self.marker.touch()
        for _ in range(80):
            if not self.marker.exists():
                return True
            time.sleep(0.05)
        return False

    def restore(self):
        if not self.marker.exists():
            return
        target = QApplication.activeModalWidget() or self.window
        if target is None:
            return
        if target.isMinimized():
            target.setWindowState(target.windowState() & ~Qt.WindowState.WindowMinimized)
        target.show()
        if not any(screen.availableGeometry().intersects(target.frameGeometry())
                   for screen in QApplication.screens()):
            target.move(QApplication.primaryScreen().availableGeometry().topLeft())
        target.raise_()
        target.activateWindow()
        QApplication.alert(target, 3000)
        try:
            self.marker.unlink(missing_ok=True)
        except OSError:
            # A second click may temporarily have the file open on Windows.
            pass

    def close(self):
        if self.timer:
            self.timer.stop()
        if self.listener:
            self.listener.blockSignals(True)
