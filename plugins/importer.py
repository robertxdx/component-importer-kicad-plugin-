"""KiCad 11 Component Importer toolbar action."""
from collections import deque
from dataclasses import replace
from pathlib import Path
import sys

from PyQt6.QtCore import Qt, QThread
from PyQt6.QtGui import QCursor, QIcon
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QMainWindow, QMessageBox,
    QPlainTextEdit, QScrollArea, QStackedWidget, QTabBar, QVBoxLayout, QWidget,
)

from config_page import ConfigPage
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
from notifications import ImportNotice
from footprint_filters import repair_existing_filters
from reopen import reopen
from activation import Activation, set_taskbar_identity
from session import IDENTIFIER, check_target, open_projects, refresh
from watch import SessionWatch, link_density_variants


class Importer(QMainWindow):
    def __init__(self, client, project, detected, settings):
        super().__init__()
        self.client, self.project, self.detected = client, project, detected
        self.settings = settings / "preferences.json"
        config = load_gui_config(self.settings)
        apply_theme(config.dark_mode)
        self.setup = ConfigPage(settings, project, config)
        self.auto = self.setup.auto
        self.library = self.setup.library
        self.watch_status = self.setup.status
        self.config = replace(config, project_root=str(project.parent),
                              library_name=self.library.text(), import_to_global_library=False,
                              auto_import_enabled=self.auto.isChecked(), start_with_windows=False)
        self.shutting_down = False
        self.notice = ImportNotice()
        self.automatic = False
        self.host = self.reopen_ticket = None
        self.queue = deque()
        self.thread = None
        self.setWindowTitle(f"Component Importer · {project.stem}")
        self.setAcceptDrops(True)
        screen = QApplication.screenAt(QCursor.pos()) or self.screen()
        area = screen.availableGeometry()
        self.resize(min(1200, area.width() - 32), min(860, area.height() - 72))
        self.move(area.center() - self.rect().center())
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
        row.addWidget(self.nav)
        self.destination = ui.PathLabel()
        self.destination.setObjectName("brand")
        self.destination.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.destination, 1)
        self.show_destination()
        layout.addWidget(header)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(300)
        self.log.setFixedHeight(88)
        layout.addWidget(self.log)
        self.catalog = SearchTab(config=self.config, store=SearchStore(settings))
        self.catalog.search_view_button.setText("Search")
        self.manual = ImportTab(self.config)
        self.style_tab = SymbolStyleTab(self.config)
        for title, page in (("Config", self.setup), ("LCSC Search", self.catalog),
                            ("Manual Import", self.manual), ("Style", self.style_tab)):
            self.nav.addTab(title)
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        self.catalog.importRequested.connect(self.enqueue)
        self.manual.importRequested.connect(self.enqueue)
        for tab in (self.catalog, self.manual, self.style_tab):
            tab.logMessage.connect(self.log.appendPlainText)
        self.nav.currentChanged.connect(self.stack.setCurrentIndex)
        self.log.appendPlainText(f"Target project: {project}")
        self.watcher = SessionWatch(self)
        self.setup.browse.clicked.connect(self.browse_folder)
        self.setup.refresh.clicked.connect(self.refresh_libraries)
        self.setup.reopen.clicked.connect(self.reopen_kicad)
        self.library.editingFinished.connect(self.apply_settings)
        self.setup.libraries.activated.connect(self.apply_settings)
        self.auto.toggled.connect(self.apply_settings)
        self.watcher.sync()

    def show_destination(self):
        self.destination.set_value(f"{self.project.stem}  /  {self.config.library_name}")

    def update_config(self, config):
        previous = self.config
        self.config = self.style_tab.config = config
        self.show_destination()
        if config.downloads_folder != previous.downloads_folder:
            self.watcher.pause("Changing watch folder")
            self.manual.zip_path_edit.clear()
        if config != previous:
            self.manual.update_config(config)
            self.catalog.update_config(config)

    def save_preferences(self):
        self.setup.remember(self.config.library_name)
        # Keep the pre-upgrade default for projects without a saved choice.
        save_gui_config(replace(self.config, project_root="",
                                library_name=self.setup.default_library), self.settings)

    def apply_settings(self):
        try:
            self.update_config(self.preferences())
            self.library.setText(self.config.library_name)
            self.save_preferences()
        except (ValueError, OSError) as exc:
            self.log.appendPlainText(str(exc))
        self.watcher.sync()

    def browse_folder(self):
        if self.setup.choose_folder():
            self.apply_settings()

    def reopen_kicad(self):
        try:
            reopen(self)
        except Exception as exc:
            QMessageBox.warning(self, "Could not reopen KiCad", str(exc))

    def refresh_libraries(self):
        try:
            check_target(self.client, self.project, self.detected)
            name = self.preferences().library_name
            self.log.appendPlainText(refresh(self.client, name, self.project.parent, self.setup.refresh_result))
        except Exception as exc:
            self.log.appendPlainText(str(exc))

    def set_project(self, project):
        self.detected = True
        if self.project == project:
            return
        self.project = project
        self.setup.set_project(project)
        self.update_config(replace(self.config, project_root=str(project.parent),
                                   library_name=self.library.text()))
        self.setWindowTitle(f"Component Importer - {project.stem}")
        self.log.appendPlainText(f"Target project: {project}")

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
        return replace(self.style_tab.build_config_from_fields(), library_name=name,
                       downloads_folder=self.setup.folder.text(), auto_import_enabled=self.auto.isChecked())

    def report_problem(self, title, detail, *, notify=True):
        self.log.appendPlainText(f"{title}: {detail}")
        if notify and not self.shutting_down:
            self.notice.display(title, detail, error=True)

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
            self.report_problem("Import failed", f"{Path(path).name} - {error}", notify=automatic)
            return
        self.start_next()

    def start_next(self):
        if self.thread or not self.queue:
            return
        try:
            check_target(self.client, self.project, self.detected)
        except Exception as error:
            self.report_problem("Import cancelled", str(error), notify=any(item[3] for item in self.queue))
            self.queue.clear()
            return
        path, part, config, automatic = self.queue.popleft()
        if automatic and (config.downloads_folder != self.config.downloads_folder
                          or not self.auto.isChecked() or self.watcher.project != self.project
                          or open_projects(self.client) != {self.project}):
            self.report_problem("Auto-import skipped", f"Target changed. Check {part} in Manual Import.")
            self.start_next()
            return
        self.log.appendPlainText(f"Importing {part} into {config.library_name}…")
        self.automatic = automatic
        self.worker = ImportComponentWorker(path, part, config)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self.completed)
        self.worker.failed.connect(self.failed)
        for signal in (self.worker.finished, self.worker.failed):
            signal.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.idle)
        self.thread.start()

    def failed(self, reason):
        self.report_problem("Import failed", f"{self.worker.part_name} - {reason}", notify=self.automatic)

    def completed(self, result, validation, output):
        name = self.worker.config.library_name
        repaired = False
        if result.get("skipped_existing"):
            try:
                repaired = repair_existing_filters(result, self.project.parent, name)
            except Exception as error:
                self.report_problem("Footprint filter repair failed", str(error), notify=self.automatic)
                return
            if repaired:
                output += "\nRepaired footprint filters for existing component."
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
        if self.shutting_down:
            return
        if self.automatic:
            detail = f"{self.worker.part_name}\n{self.project.stem} / {name}"
            if not validation.get("passed"):
                reason = next((line for line in output.splitlines() if "ERROR" in line),
                              "Check the importer log.")
                self.notice.display("Import needs attention", f"{self.worker.part_name} - {reason}", error=True)
            elif repaired:
                self.notice.display("Footprint filters repaired", detail)
            elif result.get("skipped_existing"):
                self.notice.display("Component already exists", detail)
            else:
                self.notice.display("Component imported successfully", detail)
        if self.project in open_projects(self.client):
            if validation.get("passed"):
                self.setup.mark_registered(name)
            self.log.appendPlainText(refresh(self.client, name, self.project.parent, self.setup.refresh_result))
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
        self.notice.hide()
        self.watcher.poll.stop()
        self.watcher.stop()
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
        if self.auto.isChecked() and not self.shutting_down:
            event.ignore()
            self.showMinimized()
            if not self.thread:
                self.notice.display("Component Importer minimized",
                                    self.watch_status.text() + ". Turn off auto-import to quit.")
            return
        if self.thread or (not self.shutting_down and
                           (self.queue or self.catalog.download or self.catalog.import_batch)):
            self.log.appendPlainText("Please wait for the import to finish before closing.")
            event.ignore()
            return
        try:
            self.config = self.preferences()
            self.save_preferences()
        except (ValueError, OSError) as exc:
            if not self.shutting_down:
                QMessageBox.warning(self, "Could not save preferences", str(exc))
        self.catalog.cancel_request()
        self.catalog.previews.select("")
        self.watcher.poll.stop()
        self.watcher.stop()
        self.notice.hide()
        event.accept()


def main():
    set_taskbar_identity()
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
                "The running importer did not respond. Wait for any active import to finish "
                "and try again. If a hidden 0.2.0 window is still running after the upgrade, "
                "save your work and restart your computer once."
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
        window = Importer(client, project, bool(projects), settings)
        window.host = lifetime.host
        activation.window = lifetime.window = window
        window.show()
        window.nav.setFocus()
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
