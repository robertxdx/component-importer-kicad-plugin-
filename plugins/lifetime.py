"""Follow the KiCad process which started this plugin, including through a venv launcher."""
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QDialog

try:
    import psutil
except ImportError:
    psutil = None  # Older KiCad environments can still use the IPC fallback.


def launching_process():
    if psutil is None:
        return None
    try:
        for parent in psutil.Process().parents():
            if parent.name().lower().removesuffix(".exe") in {"kicad", "eeschema", "pcbnew", "kicad-cli"}:
                return parent
    except psutil.Error:
        pass
    return None


class HostLifetime:
    def __init__(self, client):
        self.client = client
        self.host = launching_process()
        self.window = None
        self.ended = False
        self.failures = 0
        self.timer = QTimer()
        self.timer.timeout.connect(self.check)
        self.timer.start(500 if self.host is not None else 1500)

    def check(self):
        if self.ended:
            return
        if self.host is not None:
            try:
                # is_running also checks creation time to guard against PID reuse.
                if self.host.is_running() and self.host.status() != psutil.STATUS_ZOMBIE:
                    return
            except psutil.NoSuchProcess:
                pass
            except psutil.Error:
                self.host = None
                self.timer.setInterval(1500)
                return
        else:
            try:
                self.client.ping()
                self.failures = 0
                return
            except Exception as error:
                # KiCad can return a busy API response while a modal editor is open.
                if type(error).__name__ != "ConnectionError":
                    self.failures = 0
                    return
                self.failures += 1
                if self.failures < 3:
                    return
        self.ended = True
        self.timer.stop()
        if self.window is not None:
            self.window.host_closed()
        for dialog in QApplication.topLevelWidgets():
            if isinstance(dialog, QDialog) and dialog.isVisible():
                dialog.reject()
