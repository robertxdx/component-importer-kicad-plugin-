"""KiCad 11 Component Importer toolbar action."""
from collections import deque
from dataclasses import replace
from pathlib import Path
import sys

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QStackedWidget, QTabBar, QVBoxLayout, QWidget,
)

from component_importer import gui_design as ui
from component_importer.gui_config_manager import (
    infer_part_name_from_zip, load_gui_config, save_gui_config, validate_gui_config,
)
from component_importer.gui_import_tab import ImportTab
from component_importer.gui_import_worker import ImportComponentWorker
from component_importer.gui_search_tab import SearchTab
from component_importer.gui_style import apply_theme
from component_importer.gui_symbol_style_tab import SymbolStyleTab
from component_importer.search_store import SearchStore
from component_importer.single_instance import SingleInstanceLock
from lifetime import HostLifetime
from activation import Activation, set_taskbar_identity
from session import IDENTIFIER, check_target, open_projects, refresh
from watch import SessionWatch, link_density_variants
from side_window import SideWindow, editor_handle


class Catalog(SearchTab):
    changed = pyqtSignal(list, str)

    def show_message(self, message):
        super().show_message(message)
        self.changed.emit([], message)

    def show_parts(self, parts):
        super().show_parts(parts)
        self.changed.emit(self.parts, f"{len(self.parts)} matches")


class Importer(QMainWindow):
    def __init__(self, client, project, detected, settings, hwnd=None):
        super().__init__()
        self.client, self.project, self.detected = client, project, detected
        self.settings = settings / "preferences.json"
        config = load_gui_config(self.settings)
        downloads = Path(config.downloads_folder)
        if not downloads.is_dir():
            downloads = settings / "downloads"
            downloads.mkdir(exist_ok=True)
        self.config = replace(config, project_root=str(project.parent),
                              downloads_folder=str(downloads), import_to_global_library=False,
                              auto_import_enabled=False, start_with_windows=False)
        self.shutting_down = False
        self.queue = deque()
        self.thread = None
        self.setWindowTitle(f"Component Importer · {project.stem}")
        self.setAcceptDrops(True)
        self.resize(400, 760)
        apply_theme(self.config.dark_mode)
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("masthead")
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 0, 10, 0)
        self.nav = QTabBar()
        self.nav.setDrawBase(False)
        self.nav.setExpanding(False)
        row.addWidget(self.nav, 1)
        self.pin = QPushButton("Pin" if hwnd else "Align")
        self.pin.setCheckable(bool(hwnd))
        self.pin.setToolTip("Follow the KiCad editor" if hwnd else "Place at the screen edge")
        row.addWidget(self.pin)
        layout.addWidget(header)
        target = QHBoxLayout()
        target.setContentsMargins(14, 10, 12, 4)
        self.project_label = ui.PathLabel()
        self.project_label.set_value(project.name)
        target.addWidget(self.project_label, 1)
        self.library = QLineEdit(self.config.library_name)
        self.library.setAccessibleName("Project library name")
        self.library.setToolTip("Project library name")
        self.library.setFixedWidth(183)
        self.library.setCursorPosition(0)
        target.addWidget(self.library)
        layout.addLayout(target)
        controls = QHBoxLayout()
        controls.setContentsMargins(14, 4, 12, 4)
        self.auto = QCheckBox("Auto-import ZIPs")
        self.auto.setChecked(True)
        self.auto.setToolTip(f"Watch new component ZIPs in {downloads} until this window closes")
        controls.addWidget(self.auto)
        self.watch_status = ui.label("", "muted")
        self.watch_status.setWordWrap(True)
        controls.addWidget(self.watch_status, 1)
        layout.addLayout(controls)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(300)
        self.log.setFixedHeight(100)
        layout.addWidget(self.log)
        self.catalog = Catalog(config=self.config, store=SearchStore(settings))
        self.manual = ImportTab(self.config)
        self.style_tab = SymbolStyleTab(self.config)
        for title, page in (("Quick", self.quick_page()), ("Catalog", self.catalog),
                            ("ZIP", self.manual), ("Style", self.style_tab)):
            self.nav.addTab(title)
            # Wide pages should never impose their minimum size on the side window.
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        self.catalog.changed.connect(self.show_results)
        self.catalog.importRequested.connect(self.enqueue)
        self.manual.importRequested.connect(self.enqueue)
        for tab in (self.catalog, self.manual, self.style_tab):
            tab.logMessage.connect(self.log.appendPlainText)
        self.side = SideWindow(self, hwnd)
        self.pin.toggled.connect(self.toggle_pin)
        self.nav.currentChanged.connect(self.switch_page)
        self.log.appendPlainText(f"Target project: {project}")
        if hwnd:
            self.pin.setChecked(True)
        else:
            self.pin.clicked.connect(lambda: self.toggle_pin(True))
            self.side.pin(True)
        self.recent_zips()
        self.watcher = SessionWatch(self)
        self.auto.toggled.connect(self.watcher.sync)
        self.watcher.sync()

    def set_project(self, project):
        self.detected = True
        if self.project == project:
            return
        self.project = project
        self.config = replace(self.config, project_root=str(project.parent))
        self.style_tab.config = self.config
        self.manual.update_config(self.config)
        self.catalog.update_config(self.config)
        self.setWindowTitle(f"Component Importer - {project.stem}")
        self.project_label.set_value(project.name)
        self.log.appendPlainText(f"Target project: {project}")

    def recent_zips(self):
        self.manual.refresh_downloads(show_log=False)
        if self.manual.zip_files:
            self.summary.setText("Recent ZIP files")
            for path in self.manual.zip_files:
                item = QListWidgetItem(ui.icon("archive"), path.name)
                item.setToolTip(str(path))
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.results.addItem(item)
            self.add.setText("Import selected ZIP")

    def quick_page(self):
        widget = QWidget()
        box = QVBoxLayout(widget)
        box.setContentsMargins(14, 10, 14, 14)
        box.setSpacing(10)
        title = ui.label("Find a component", "pageTitle")
        title.setWordWrap(True)
        box.addWidget(title)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Part number, value or LCSC code")
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(160)
        self.query.returnPressed.connect(self.search)
        row.addWidget(self.query, 1)
        find = ui.button("Search", "search", "primary")
        find.clicked.connect(self.search)
        row.addWidget(find)
        box.addLayout(row)
        self.summary = ui.label("Try 10k 0603, ESP32-S3 or C6186.", "muted")
        self.summary.setWordWrap(True)
        box.addWidget(self.summary)
        self.results = QListWidget()
        self.results.setTextElideMode(Qt.TextElideMode.ElideRight)
        box.addWidget(self.results, 1)
        self.add = ui.button("Import selected part", "download", "primary")
        self.add.setEnabled(False)
        self.add.clicked.connect(self.download)
        self.results.currentRowChanged.connect(lambda index: self.add.setEnabled(index >= 0))
        box.addWidget(self.add)
        browse = ui.button("Choose a ZIP file", "archive")
        browse.clicked.connect(self.browse)
        box.addWidget(browse)
        hint = ui.label("You can also drop a component ZIP here.", "muted")
        hint.setWordWrap(True)
        box.addWidget(hint)
        return widget

    def toggle_pin(self, enabled):
        if enabled:
            self.nav.setCurrentIndex(0)
        self.pin.setText(('Unpin' if enabled else 'Pin') if self.side.editor else 'Align')
        self.side.pin(enabled)

    def switch_page(self, index):
        center = self.frameGeometry().center()
        self.stack.setCurrentIndex(index)
        if index == 0:
            self.resize(400, self.height())
            if not self.pin.isCheckable():
                self.side.pin(True)
            elif not self.pin.isChecked():
                self.pin.setChecked(True)
        else:
            self.pin.setChecked(False)
            area = self.screen().availableGeometry()
            width, height = min(1200, area.width() - 24), min(840, area.height() - 70)
            self.resize(width, height)
            self.move(max(area.left(), min(center.x() - width // 2, area.right() - width - 12)),
                      max(area.top(), min(center.y() - height // 2, area.bottom() - height - 55)))

    def search(self):
        if self.query.text().strip():
            self.catalog.set_query_text(self.query.text().strip())
            self.catalog.search()
        else:
            self.catalog.cancel_request()
            self.show_results([], 'Search by part number or LCSC code.')
            self.recent_zips()

    def show_results(self, parts, message):
        self.results.clear()
        self.add.setText("Import selected part")
        self.summary.setText(message)
        for part in parts:
            label = f"{part.mpn or part.code}    {part.package}\n{part.code}   {part.description}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, part.code)
            item.setToolTip(label)
            self.results.addItem(item)
        if parts:
            self.results.setCurrentRow(0)

    def download(self):
        if self.catalog.download or self.catalog.import_batch:
            self.log.appendPlainText("A download is already running.")
            return
        item = self.results.currentItem()
        if item:
            code = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(code, Path):
                self.enqueue(str(code))
                return
            self.log.appendPlainText(f"Downloading {code} from EasyEDA…")
            self.catalog.begin_download(code)

    def browse(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose component ZIP",
                                              self.config.downloads_folder, "ZIP (*.zip)")
        if name:
            self.enqueue(name)

    def dragEnterEvent(self, event):
        if any(url.toLocalFile().lower().endswith(".zip") for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.toLocalFile().lower().endswith(".zip"):
                self.enqueue(url.toLocalFile())
        event.acceptProposedAction()

    def preferences(self):
        name = self.library.text().strip()
        if not name or name in {".", ".."} or any(c in name for c in '/\\:'):
            raise ValueError("Enter a project library name without path separators.")
        return replace(self.style_tab.build_config_from_fields(), library_name=name)

    def enqueue(self, path, part=None, *, automatic=False):
        if self.shutting_down:
            return
        try:
            config = self.preferences()
            errors = validate_gui_config(config)
            if errors:
                raise ValueError("\n".join(errors))
            self.library.setText(config.library_name)
            self.watcher.mark_known(path)
            self.queue.append((path, part or infer_part_name_from_zip(path), config, automatic))
        except Exception as error:
            self.log.appendPlainText(str(error))
            return
        self.start_next()

    def start_next(self):
        if self.thread or not self.queue:
            return
        try:
            check_target(self.client, self.project, self.detected)
        except Exception as error:
            self.queue.clear()
            self.log.appendPlainText(f"Import cancelled. {error}")
            return
        path, part, config, automatic = self.queue.popleft()
        if automatic and (not self.auto.isChecked() or self.watcher.project != self.project
                          or open_projects(self.client) != {self.project}):
            self.log.appendPlainText("Skipped automatic import because the target changed.")
            self.start_next()
            return
        self.log.appendPlainText(f"Importing {part} into {config.library_name}…")
        self.worker = ImportComponentWorker(path, part, config)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self.completed)
        self.worker.failed.connect(self.log.appendPlainText)
        for signal in (self.worker.finished, self.worker.failed):
            signal.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.idle)
        self.thread.start()

    def completed(self, result, validation, output):
        if not validation.get("passed"):
            try:
                if link_density_variants(result):
                    from component_importer.import_validator import validate_imported_part
                    from component_importer.gui_import_worker import build_compact_import_log
                    validation = validate_imported_part(project_root=self.project.parent,
                                                        result=result, library_name=self.worker.config.library_name)
                    output = build_compact_import_log(result, validation, self.worker.part_name)
            except Exception as error:
                self.log.appendPlainText(f"Model link error: {error}")
        self.log.appendPlainText(output)
        if not validation.get("passed"):
            self.log.appendPlainText("Validation failed. Check the project libraries.")
        elif self.shutting_down:
            return
        elif self.project in open_projects(self.client):
            self.log.appendPlainText(refresh(self.client, self.worker.config.library_name))
        else:
            self.log.appendPlainText("Reopen the project in KiCad to refresh libraries.")

    def idle(self):
        self.thread.deleteLater()
        self.thread = self.worker = None
        if self.shutting_down:
            self.close()
            QApplication.quit()
        else:
            self.start_next()

    def host_closed(self):
        self.shutting_down = True
        self.watcher.poll.stop()
        self.watcher.stop()
        self.side.timer.stop()
        self.catalog.cancel_request()
        self.catalog.previews.select("")
        self.catalog.import_batch = None
        self.catalog.import_queue.clear()
        self.queue.clear()
        if self.thread:
            # Keep the event loop alive until the worker has finished its writes.
            self.hide()
        else:
            self.close()
            QApplication.quit()

    def closeEvent(self, event):
        if self.thread or (not self.shutting_down and
                           (self.queue or self.catalog.download or self.catalog.import_batch)):
            self.log.appendPlainText("Please wait for the import to finish before closing.")
            event.ignore()
            return
        try:
            save_gui_config(replace(self.preferences(), project_root=""), self.settings)
        except (ValueError, OSError) as exc:
            if not self.shutting_down:
                QMessageBox.warning(self, "Could not save preferences", str(exc))
        self.catalog.cancel_request()
        self.catalog.previews.select("")
        self.watcher.poll.stop()
        self.watcher.stop()
        self.side.timer.stop()
        event.accept()


def main():
    set_taskbar_identity()
    hwnd = editor_handle()
    # Native Windows file pickers suspend Qt timers, including the host monitor.
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    app = QApplication(sys.argv)
    app.setApplicationName("Component Importer")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon48.png"))))
    lock = activation = lifetime = None
    try:
        from kipy import KiCad
        client = KiCad(client_name=IDENTIFIER, timeout_ms=900)
        client.ping()
        settings = Path(client.get_plugin_settings_path(IDENTIFIER))
        if not settings.is_absolute():
            raise ValueError("KiCad did not supply a plugin settings directory.")
        settings.mkdir(parents=True, exist_ok=True)
        lock = SingleInstanceLock(settings / "importer.lock")
        activation = Activation(settings)
        if not lock.acquire():
            if activation.request():
                return 0
            raise RuntimeError(
                "Could not reach the running importer. If upgrading from 0.2.0, "
                "save your work, close all KiCad windows and wait for the old watcher "
                "to exit. Otherwise check write access to the plugin settings folder."
            )
        activation.listen()
        lifetime = HostLifetime(client)
        projects = open_projects(client)
        if len(projects) == 1:
            project = next(iter(projects))
        else:
            file, _ = QFileDialog.getOpenFileName(None, "Choose the target KiCad project",
                                                  "", "KiCad projects (*.kicad_pro)")
            if not file:
                return 0
            project = Path(file).resolve()
            if projects and project not in projects:
                raise ValueError("Select one of the projects open in this KiCad session.")
        window = Importer(client, project, bool(projects), settings, hwnd)
        activation.window = lifetime.window = window
        window.show()
        window.query.setFocus()
        return app.exec()
    except Exception as error:
        if lifetime and lifetime.ended:
            return 0
        QMessageBox.critical(None, "Component Importer", str(error))
        return 1
    finally:
        if lifetime:
            lifetime.timer.stop()
        if activation:
            activation.close()
        if lock:
            lock.release()


if __name__ == "__main__":
    sys.exit(main())
