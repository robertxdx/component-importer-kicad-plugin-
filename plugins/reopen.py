"""Reopen one project after its KiCad Project Manager exits normally."""
import ctypes
from ctypes import wintypes as w
from pathlib import Path
import re
import sys
import threading
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from prepare import prepare_libraries
from relaunch import start_helper
from session import open_projects


def manager_title(title, project):
    return re.fullmatch(rf"\*?{re.escape(project.stem)}\s+[-–—]\s+KiCad 11(?:\.\d+)*",
                        title.strip(), re.IGNORECASE) is not None


def manager_window(pid, project):
    """Match only the launching process's manager, never an editor or another instance."""
    if sys.platform != "win32":
        return None
    ui = ctypes.windll.user32
    matches = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(handle, unused):
        hwnd = w.HWND(handle)
        owner = w.DWORD()
        ui.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and ui.IsWindowVisible(hwnd) and ui.IsWindowEnabled(hwnd):
            title = ctypes.create_unicode_buffer(1024)
            ui.GetWindowTextW(hwnd, title, len(title))
            if manager_title(title.value, project):
                matches.append(handle)
        return True

    ui.EnumWindows(visit, 0)
    return matches[0] if len(matches) == 1 else None


def close_manager(host, project, handle, cancelled):
    # WM_CLOSE allows KiCad to ask about unsaved files. Keep the Qt loop responsive
    # while the user decides. A veto must not arm a restart for a later exit.
    ui = ctypes.windll.user32
    if not host.is_running() or manager_window(host.pid, project) != handle:
        cancelled.set()
        return
    hwnd = w.HWND(handle)
    if ui.IsIconic(hwnd):
        ui.ShowWindowAsync(hwnd, 9)
    ui.SetForegroundWindow(hwnd)
    ui.SendMessageTimeoutW(hwnd, 0x0010, 0, 0, 0x0002, 120000, None)
    # A wxWidgets window can still exist during a normal shutdown. Only treat
    # a visible, enabled manager with the same project still open as a veto.
    for _ in range(15):
        time.sleep(.2)
        if cancelled.is_set() or not host.is_running() or not ui.IsWindow(hwnd):
            return
    if manager_window(host.pid, project) == handle:
        cancelled.set()


def reopen(window):
    if window.shutting_down or window.reopen_ticket:
        return
    host = window.host
    project = window.project
    if not host or host.name().lower() not in ("kicad.exe", "kicad"):
        raise ValueError("Open the project from KiCad Project Manager to use Reopen KiCad.")
    executable = Path(host.exe())
    if not executable.is_file() or executable.name.lower() not in ("kicad.exe", "kicad"):
        raise ValueError("Could not locate the running KiCad Project Manager.")
    name = window.preferences().library_name
    create = window.setup.libraries.findText(name) < 0
    intro = (f"Create or register the project library '{name}' in both library tables, "
             "then close KiCad and reopen " if create else "Close this KiCad session and reopen ")
    handle = manager_window(host.pid, project)
    how = ("KiCad will ask about unsaved changes before closing." if handle else
           "Close KiCad Project Manager yourself when prompted. The importer will wait for it to exit.")
    if QMessageBox.question(window, "Reopen KiCad",
                            f"{intro}{project.name}?\n\n{how}\n\n"
                            "Click Import Components again after reopening to resume auto-import.",
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                            QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
        return
    # A download or project switch can happen while the confirmation is visible.
    if window.shutting_down or not host.is_running():
        return
    if window.thread or window.queue or window.catalog.download or window.catalog.import_batch or window.watcher.candidates:
        raise ValueError("Wait for pending ZIPs, downloads and imports to finish before reopening.")
    if not project.is_file() or window.project != project or open_projects(window.client) != {project}:
        raise ValueError("Open just the selected project in KiCad before reopening.")
    window.config = window.preferences()
    if window.config.library_name != name:
        raise ValueError("The library name changed. Review it and try again.")
    window.save_preferences()
    if create:
        prepare_libraries(project, name)
        window.setup.mark_registered(name)
        window.log.appendPlainText(f"{name} is registered in sym-lib-table and fp-lib-table.")
    waiting = QMessageBox(window)
    waiting.setWindowTitle("Reopen KiCad")
    waiting.setText("Respond to any save prompts in KiCad." if handle else
                    "Close KiCad Project Manager now, including any open editors.")
    waiting.setInformativeText(f"{project.name} will reopen when KiCad exits.")
    cancel_button = waiting.addButton("Cancel reopen", QMessageBox.ButtonRole.RejectRole)
    cancelled = threading.Event()
    timer = QTimer(waiting)
    timer.timeout.connect(lambda: waiting.reject() if cancelled.is_set() else None)
    ticket = start_helper(host, executable, project, window.settings.parent)
    window.reopen_ticket = ticket
    window.watcher.poll.stop()
    window.watcher.pause("Waiting for KiCad to close")
    timer.start(200)
    QTimer.singleShot(150000, waiting.reject)
    try:
        if handle:
            threading.Thread(target=close_manager, args=(host, project, handle, cancelled),
                             daemon=True).start()
        waiting.exec()
        # A normal Qt shutdown may dismiss this dialog. Only explicit
        # cancellation or a veto should disarm the independent helper.
        if not window.shutting_down and (cancelled.is_set() or waiting.clickedButton() is cancel_button):
            ticket.unlink(missing_ok=True)
    except Exception:
        ticket.unlink(missing_ok=True)
        raise
    finally:
        timer.stop()
        waiting.deleteLater()
        if not window.shutting_down:
            window.reopen_ticket = None
            window.watcher.poll.start()
            window.watcher.sync()
            window.log.appendPlainText("Reopen cancelled. No new KiCad session will start.")
