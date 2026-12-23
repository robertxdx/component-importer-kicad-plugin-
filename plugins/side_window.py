"""Position a floating tool beside its launching KiCad editor on Windows."""
import ctypes
from ctypes import wintypes as w
from pathlib import Path
import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QCursor, QGuiApplication


def editor_handle():
    if sys.platform != "win32":
        return None
    ui, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    ui.GetForegroundWindow.restype = w.HWND
    hwnd = ui.GetForegroundWindow()
    pid = w.DWORD()
    ui.GetWindowThreadProcessId(w.HWND(hwnd), ctypes.byref(pid))
    kernel.OpenProcess.restype = w.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = w.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(w.HANDLE(handle), 0, path, ctypes.byref(size)):
            if Path(path.value).name.lower() in {"kicad.exe", "eeschema.exe", "pcbnew.exe"}:
                return hwnd
    finally:
        kernel.CloseHandle(w.HANDLE(handle))
    return None


def side_bounds(editor, work, width, gap):
    left, top, right, bottom = editor
    x0, y0, x1, y1 = work
    if right + width + gap <= x1:
        x = right + gap
    elif left - width - gap >= x0:
        x = left - width - gap
    else:
        x = min(right, x1) - width - gap
    top = max(y0, top)
    return max(x0, x), top, width, min(y1, bottom) - top


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


class SideWindow:
    def __init__(self, window, hwnd):
        self.window = window
        self.editor = w.HWND(hwnd)
        self.previous = None
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.follow)
        self.timer.setInterval(250)

    def pin(self, enabled):
        self.timer.stop()
        self.previous = None
        if not self.editor:
            if enabled:
                screen = QGuiApplication.screenAt(QCursor.pos()) or self.window.screen()
                rect = screen.availableGeometry()
                self.window.setGeometry(rect.right() - self.window.width() - 12,
                                        rect.top() + 40, self.window.width(), rect.height() - 90)
            return
        ui = ctypes.windll.user32
        # Set the owner of our own top-level window. Never modify KiCad's window.
        ui.SetWindowLongPtrW(w.HWND(int(self.window.winId())), -8,
                            self.editor if enabled else w.HWND())
        if enabled:
            self.follow()
            self.timer.start()

    def follow(self):
        ui = ctypes.windll.user32
        rect = w.RECT()
        if not ui.GetWindowRect(self.editor, ctypes.byref(rect)):
            self.timer.stop()
            # The editor can close while the project manager remains open.
            # The session watcher handles KiCad shutdown.
            self.window.pin.setChecked(False)
            return
        if ui.IsIconic(self.editor) or self.window.isMinimized():
            return
        ui.MonitorFromWindow.restype = w.HANDLE
        monitor = ui.MonitorFromWindow(self.editor, 2)
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        if not ui.GetMonitorInfoW(w.HANDLE(monitor), ctypes.byref(info)):
            return
        def bounds(r):
            return r.left, r.top, r.right, r.bottom

        scale = self.window.devicePixelRatioF()
        target = side_bounds(bounds(rect), bounds(info.work), round(400 * scale), round(10 * scale))
        if target != self.previous and target[3] > 0:
            ui.SetWindowPos(w.HWND(int(self.window.winId())), None, *target, 0x14)  # no focus or Z change
            self.previous = target
