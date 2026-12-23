"""Tests run against the extracted PCM archive, with a fake KiCad IPC client."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent
TEMP = tempfile.TemporaryDirectory()
PACKAGE = Path(TEMP.name)
with ZipFile(ROOT / "dist" / "Component-Importer-0.3.5.zip") as archive:
    archive.extractall(PACKAGE)
sys.path.insert(0, str(PACKAGE / "plugins"))

from importer import QApplication, Importer
from session import check_target, open_projects, refresh
from component_importer.gui_config_manager import GuiConfig, save_gui_config
from component_importer.online_component_search import Part

APP = QApplication([])


class PluginTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "Board.kicad_pro"
        self.project.write_text("{}")
        self.settings = self.root / "prefs"
        self.client = Mock()
        doc = SimpleNamespace(project=SimpleNamespace(path=str(self.root), name="Board"))
        self.client.get_open_documents.side_effect = lambda kind: [doc] if kind in (1, 3) else []

    @staticmethod
    def dispose(window):
        from PyQt6.QtCore import QEvent
        window.shutting_down = True
        window.close()
        APP.processEvents()
        window.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def window(self):
        config = GuiConfig(downloads_folder=str(self.root), project_root="stale",
                           import_to_global_library=True, auto_import_enabled=True)
        save_gui_config(config, self.settings / "preferences.json")
        window = Importer(self.client, self.project, True, self.settings)
        window.show()
        APP.processEvents()
        self.addCleanup(self.dispose, window)
        return window

    def test_manager_title_and_launch_arguments(self):
        from reopen import manager_title
        from relaunch import launch_project
        project = self.root / "Board 2 [test].kicad_pro"
        project.touch()
        self.assertTrue(manager_title("Board 2 [test] — KiCad 11.0", project))
        self.assertFalse(manager_title("Board 2 [test] — Schematic Editor", project))
        self.assertFalse(manager_title("Other — KiCad 11.0", project))
        exe = self.root / "KiCad Tools" / "kicad.exe"
        with patch("relaunch.subprocess.Popen") as popen, patch.dict(
                os.environ, {"KICAD_API_SOCKET": "old", "KICAD_API_TOKEN": "old"}):
            launch_project(exe, project)
            self.assertEqual(popen.call_args.args[0], [str(exe), str(project)])
            self.assertNotIn("KICAD_API_SOCKET", popen.call_args.kwargs["env"])
            self.assertNotIn("KICAD_API_TOKEN", popen.call_args.kwargs["env"])
            project.unlink()
            with self.assertRaises(FileNotFoundError):
                launch_project(exe, project)
            popen.assert_called_once()

    def test_helper_failure_keeps_kicad_open(self):
        from PyQt6.QtWidgets import QMessageBox
        from reopen import reopen
        window = self.window()
        exe = self.root / "kicad.exe"
        exe.touch()
        window.host = Mock()
        window.host.name.return_value = exe.name
        window.host.exe.return_value = str(exe)
        with patch("reopen.manager_window", return_value=123), \
                patch("reopen.close_manager") as close, \
                patch("reopen.start_helper", side_effect=RuntimeError("Could not start")), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            with self.assertRaisesRegex(RuntimeError, "Could not start"):
                reopen(window)
            close.assert_not_called()
        self.assertIsNone(window.reopen_ticket)
        self.assertTrue(window.watcher.is_active())

    def test_helper_waits_and_launches_once(self):
        import relaunch
        from types import SimpleNamespace
        host = Mock()
        host.create_time.return_value = 10.0
        exe = self.root / "kicad.exe"
        host.exe.return_value = str(exe)
        ticket = self.root / "pending"
        ticket.touch()
        api = SimpleNamespace(Process=lambda pid: host, TimeoutExpired=TimeoutError,
                              NoSuchProcess=ProcessLookupError)
        host.wait.side_effect = [TimeoutError(), TimeoutError(), None]
        with patch.dict(sys.modules, {"psutil": api}), patch("relaunch.time.sleep"), \
                patch("relaunch.launch_project") as launch:
            launch.return_value.wait.side_effect = subprocess.TimeoutExpired("kicad", 3)
            relaunch.run(ticket, 103, 10.0, exe, self.project)
            self.assertEqual(host.wait.call_count, 3)
            launch.assert_called_once_with(exe, self.project)
            self.assertFalse(ticket.exists())
            ticket.touch()
            host.wait.side_effect = lambda timeout: ticket.unlink()
            relaunch.run(ticket, 103, 10.0, exe, self.project)
            self.assertEqual(launch.call_count, 1)
            ticket.touch()
            with self.assertRaises(ValueError):
                relaunch.run(ticket, 103, 11.0, exe, self.project)
            self.assertEqual(launch.call_count, 1)

    def test_reopen_cancel_busy_or_changed_project(self):
        from PyQt6.QtWidgets import QMessageBox
        from reopen import reopen
        window = self.window()
        self.assertIs(window.setup.reopen.parentWidget().window(), window)
        self.assertIn("new library", window.setup.limit.text())
        exe = self.root / "kicad.exe"
        exe.touch()
        window.host = Mock()
        window.host.name.return_value = exe.name
        window.host.exe.return_value = str(exe)
        with patch("reopen.manager_window", return_value=123), \
                patch("reopen.close_manager") as close, \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as ask:
            window.setup.reopen.click()
            ask.assert_called_once()
            self.assertIsNone(window.reopen_ticket)
            self.assertFalse((self.root / "sym-lib-table").exists())
            self.assertFalse((self.root / "fp-lib-table").exists())
            self.assertFalse((self.root / "libraries").exists())
            ask.return_value = QMessageBox.StandardButton.Yes
            window.watcher.candidates["pending"] = {}
            with self.assertRaisesRegex(ValueError, "pending"):
                reopen(window)
            window.watcher.candidates.clear()
            self.client.get_open_documents.side_effect = lambda kind: []
            with self.assertRaisesRegex(ValueError, "selected project"):
                reopen(window)
            close.assert_not_called()
        self.assertTrue(window.watcher.is_active())

    def test_create_and_return_to_registered_library(self):
        from prepare import prepare_libraries
        from config_page import local_libraries
        from PyQt6.QtWidgets import QMessageBox
        for name in ("newComponents", "newComponents2"):
            self.assertTrue(prepare_libraries(self.project, name))
            self.assertFalse(prepare_libraries(self.project, name))
        tables = {self.root / t: (self.root / t).read_bytes() for t in ("sym-lib-table", "fp-lib-table")}
        self.assertEqual(local_libraries(self.root), ["newComponents", "newComponents2"])
        window = self.window()
        combo = window.setup.libraries
        with patch.object(QMessageBox, "question") as ask, patch("importer.reopen") as restart:
            window.library.setText("AnotherLibrary")
            self.assertEqual(window.setup.reopen.text(), "Create library and reopen KiCad")
            self.assertTrue(window.setup.reopen.isVisible())
            self.assertFalse(window.setup.refresh.isVisible())
            window.library.setText("newComponents2")
            window.library.editingFinished.emit()
            self.assertEqual(window.config.library_name, "newComponents2")
            self.assertFalse(window.setup.reopen.isVisible())
            self.assertTrue(window.setup.refresh.isVisible())
            window.setup.refresh.click()
            self.assertIn("verified in sym-lib-table and fp-lib-table", window.log.toPlainText())
            index = combo.findText("newComponents")
            combo.setCurrentIndex(index)
            combo.activated.emit(index)
            self.assertEqual(window.config.library_name, "newComponents")
            self.assertTrue(window.setup.ready.isVisible())
            self.assertFalse(window.setup.reopen.isVisible())
            self.assertTrue(window.watcher.is_active())
            ask.assert_not_called()
            restart.assert_not_called()
        for table, content in tables.items():
            self.assertEqual(table.read_bytes(), content)
        self.assertEqual(self.client.reload_library.call_count, 2)
        self.client.reload_library.reset_mock()
        self.make_archive()
        window.manual.refresh_downloads(show_log=False)
        window.manual.downloads_list.setCurrentRow(0)
        window.manual.import_button.click()
        self.verify_import(window, "newComponents")
        libraries = self.root / "libraries"
        self.assertIn('"TEST"', (libraries / "newComponents.kicad_sym").read_text())
        self.assertNotIn('"TEST"', (libraries / "newComponents2.kicad_sym").read_text())
        self.assertEqual(list((libraries / "newComponents2.pretty").iterdir()), [])

    def test_library_setup_conflict_preserves_project(self):
        from prepare import prepare_libraries
        table = self.root / "fp-lib-table"
        original = '(fp_lib_table (lib (name "Board") (type "KiCad") (uri "${OUTSIDE}/Board.pretty")))'
        table.write_text(original)
        with self.assertRaises(ValueError):
            prepare_libraries(self.project, "Board")
        self.assertEqual(table.read_text(), original)
        self.assertFalse((self.root / "sym-lib-table").exists())
        self.assertFalse((self.root / "libraries").exists())

    def test_refresh_failure_only_offers_reopen_for_affected_library(self):
        from prepare import prepare_libraries
        for name in ("One", "Two"):
            prepare_libraries(self.project, name)
        window = self.window()
        window.library.setText("One")
        self.client.reload_library.side_effect = RuntimeError("Not loaded")
        window.setup.refresh.click()
        self.assertTrue(window.setup.reopen.isVisible())
        self.assertEqual(window.setup.reopen.text(), "Reopen KiCad")
        window.library.setText("Two")
        self.assertFalse(window.setup.reopen.isVisible())
        window.library.setText("One")
        self.client.reload_library.side_effect = None
        window.setup.refresh.click()
        self.assertFalse(window.setup.reopen.isVisible())

    def test_veto_resumes_watcher(self):
        from PyQt6.QtWidgets import QMessageBox
        window = self.window()
        exe = self.root / "kicad.exe"
        exe.touch()
        window.host = Mock()
        window.host.name.return_value = exe.name
        window.host.exe.return_value = str(exe)
        ticket = self.settings / "test.pending"
        ticket.touch()
        def veto(host, project, handle, cancelled):
            cancelled.set()
        with patch("reopen.manager_window", return_value=123), \
                patch("reopen.close_manager", side_effect=veto) as close, \
                patch("reopen.start_helper", return_value=ticket), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            window.setup.reopen.click()
            close.assert_called_once()
        self.assertFalse(ticket.exists())
        self.assertIsNone(window.reopen_ticket)
        self.assertTrue(window.watcher.is_active())
        self.assertTrue(window.watcher.poll.isActive())

    def test_reopen_only_after_host_exits(self):
        # Exercise the plugin entry point in a separate event loop with a fake
        # KiCad host. Never send close requests to the actual desktop.
        code = """
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox
from component_importer.single_instance import SingleInstanceLock
import importer

with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    project = root / 'Reopen test.kicad_pro'
    project.write_text('{}')
    exe = root / 'kicad.exe'
    exe.touch()
    host = Mock()
    host.name.return_value = exe.name
    host.exe.return_value = str(exe)
    host.is_running.return_value = True
    client = Mock()
    client.get_plugin_settings_path.return_value = str(root)
    doc = SimpleNamespace(project=SimpleNamespace(path=str(root), name=project.stem))
    client.get_open_documents.return_value = [doc]
    events = []
    def end(host, project, handle, cancelled):
        assert (root / 'libraries/newComponents2.kicad_sym').is_file()
        assert (root / 'libraries/newComponents2.pretty').is_dir()
        for table in ['sym-lib-table', 'fp-lib-table']:
            assert (root / table).read_text().count('"newComponents2"') == 1
        events.append('close')
        host.is_running.return_value = False
    ticket = root / 'test.pending'
    def arm(process, program, target, settings):
        assert process.is_running()
        assert (program, target) == (exe, project.resolve())
        ticket.touch()
        events.append('ready')
        return ticket
    class Window(importer.Importer):
        def show(self):
            super().show()
            self.library.setText("newComponents2")
            QTimer.singleShot(20, self.setup.reopen.click)
            QTimer.singleShot(4000, importer.QApplication.quit)
    api = SimpleNamespace(KiCad=Mock(return_value=client))
    with patch.dict('sys.modules', {'kipy': api}), patch('importer.Importer', Window), \
            patch('lifetime.launching_process', return_value=host), \
            patch('reopen.manager_window', return_value=123), \
            patch('reopen.close_manager', side_effect=end), \
            patch('reopen.start_helper', side_effect=arm), \
            patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
        assert importer.main() == 0
    assert events == ['ready', 'close'], events
    assert ticket.exists()
    lock = SingleInstanceLock(root / 'importer.lock')
    assert lock.acquire()
    lock.release()
"""
        subprocess.run([sys.executable, "-B", "-c", code], cwd=PACKAGE / "plugins",
                       check=True, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_upgrade_with_pending_restore_request(self):
        from activation import Activation
        from component_importer.single_instance import SingleInstanceLock
        self.settings.mkdir()
        path = self.settings / "importer.lock"
        legacy = SingleInstanceLock(path)
        self.assertTrue(legacy.acquire())
        self.addCleanup(legacy.release)
        lock = SingleInstanceLock(path)
        self.assertFalse(lock.acquire())
        activation = Activation(self.settings)
        activation.marker.touch()
        legacy.release()
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        activation.listen()
        self.addCleanup(activation.close)
        activation.window = self.window()
        deadline = time.monotonic() + 3
        while activation.marker.exists() and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.01)
        self.assertFalse(activation.marker.exists())
        self.assertTrue(activation.window.isVisible())
        self.assertTrue(activation.window.watcher.is_active())

    def test_second_launch_restores_minimized_window(self):
        from activation import Activation
        from component_importer.single_instance import SingleInstanceLock
        window = self.window()
        lock = SingleInstanceLock(self.settings / "importer.lock")
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        activation = Activation(self.settings)
        activation.window = window
        activation.listen()
        self.addCleanup(activation.close)
        window.catalog.query_edit.setText("DRV101F")
        original_watcher = window.watcher
        for minimize in (True, False):
            if minimize:
                window.showMinimized()
                APP.processEvents()
                self.assertTrue(window.isMinimized())
            else:
                window.hide()
            code = """
import sys
from pathlib import Path
from PyQt6.QtCore import QCoreApplication
from activation import Activation
from component_importer.single_instance import SingleInstanceLock
app = QCoreApplication([])
prefs = Path(sys.argv[1])
assert not SingleInstanceLock(prefs / 'importer.lock').acquire()
assert Activation(prefs).request()
"""
            process = subprocess.Popen(
                [sys.executable, "-c", code, str(self.settings)], cwd=PACKAGE / "plugins",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + 10
            while process.poll() is None and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(.01)
            self.assertEqual(process.wait(timeout=2), 0)
            self.assertTrue(window.isVisible())
            self.assertFalse(window.isMinimized())
            self.assertEqual(window.catalog.query_edit.text(), "DRV101F")
            self.assertIs(window.watcher, original_watcher)
            self.assertTrue(window.watcher.is_active())

    def test_minimized_host_exit_with_watching_disabled(self):
        from lifetime import HostLifetime
        window = self.window()
        window.showMinimized()
        window.auto.setChecked(False)
        with patch("lifetime.launching_process") as launcher:
            monitor = HostLifetime(self.client)
            monitor.window = window
            launcher.return_value.is_running.return_value = True
            monitor.check()
            self.assertTrue(window.isVisible())
            launcher.return_value.is_running.return_value = False
            monitor.check()
        self.assertTrue(monitor.ended)
        self.assertFalse(window.isVisible())
        self.assertFalse(window.watcher.poll.isActive())

    def test_host_exit_during_import(self):
        window = self.window()
        archive = self.make_archive()
        window.enqueue(str(archive))
        window.enqueue(str(archive))
        self.assertTrue(window.thread)
        self.assertTrue(window.queue)
        window.host_closed()
        self.assertFalse(window.queue)
        self.assertFalse(window.watcher.is_active())
        self.assertFalse(window.isVisible())
        deadline = time.monotonic() + 10
        while window.thread and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.005)
        self.assertIsNone(window.thread)
        self.assertTrue((self.root / "sym-lib-table").is_file())
        self.client.reload_library.assert_not_called()
        self.assertTrue((self.settings / "preferences.json").exists())

    def test_picker_dismissed_on_exit(self):
        from lifetime import HostLifetime
        from PyQt6.QtWidgets import QDialog
        with patch("lifetime.launching_process") as launcher:
            monitor = HostLifetime(self.client)
            launcher.return_value.is_running.return_value = False
            picker = QDialog()
            picker.show()
            monitor.check()
            self.assertFalse(picker.isVisible())

    def test_no_parent_requires_repeated_connection_loss(self):
        from lifetime import HostLifetime
        with patch("lifetime.launching_process", return_value=None):
            monitor = HostLifetime(self.client)
        monitor.window = Mock()
        self.client.ping.side_effect = [ConnectionError(), ConnectionError(), RuntimeError("Busy"),
                                        None, ConnectionError(), ConnectionError(), ConnectionError()]
        for _ in range(6):
            monitor.check()
            monitor.window.host_closed.assert_not_called()
        monitor.check()
        monitor.window.host_closed.assert_called_once()

    def test_archive(self):
        import component_importer
        self.assertTrue(Path(component_importer.__file__).is_relative_to(PACKAGE))
        metadata = json.loads((PACKAGE / "metadata.json").read_text())
        plugin = json.loads((PACKAGE / "plugins/plugin.json").read_text())
        self.assertEqual(metadata["identifier"], plugin["identifier"])
        self.assertEqual(metadata["versions"][0]["runtime"], "ipc")
        action = plugin["actions"][0]
        for name in [action["entrypoint"], *action["icons-light"], *action["icons-dark"]]:
            self.assertTrue((PACKAGE / "plugins" / name).is_file())

    def test_new_folder_and_library(self):
        window = self.window()
        window.library.setText("Board Parts")
        window.library.editingFinished.emit()
        self.assertEqual(window.library.text(), "Board_Parts")
        self.make_archive()
        window.watcher.scan_for_new_zip_candidates()
        self.assertTrue(window.watcher.candidates)
        folder = self.root / "Supplier"
        folder.mkdir()
        (folder / "existing.zip").write_bytes((self.root / "TEST.zip").read_bytes())
        with patch("config_page.QFileDialog.getExistingDirectory", return_value=str(folder)):
            window.setup.browse.click()
        self.assertEqual(window.watcher.folder, folder)
        self.assertFalse(window.watcher.candidates)
        self.assertIn(str((folder / "existing.zip").resolve()), window.watcher.known_files)
        self.assertEqual(window.catalog.downloads_folder, str(folder))
        self.assertEqual(window.manual.zip_files, [folder / "existing.zip"])
        window.auto.click()
        self.assertFalse(window.watcher.is_active())
        window.close()
        reopened = Importer(self.client, self.project, True, self.settings)
        self.addCleanup(self.dispose, reopened)
        self.assertEqual(reopened.library.text(), "Board_Parts")
        self.assertEqual(reopened.setup.folder.text(), str(folder))
        self.assertFalse(reopened.auto.isChecked())
        self.assertFalse(reopened.watcher.is_active())
        reopened.auto.click()
        self.assertTrue(reopened.watcher.is_active())
        self.assertFalse(reopened.watcher.candidates)
        (folder / "new.zip").write_bytes((self.root / "TEST.zip").read_bytes())
        reopened.watcher.stable_delay_seconds = 0
        reopened.watcher.scan_for_new_zip_candidates()
        reopened.watcher.check_candidates()
        self.verify_import(reopened, "Board_Parts")
        self.assertIn("verified in sym-lib-table and fp-lib-table", reopened.log.toPlainText())
        from config_page import local_libraries
        self.assertEqual(local_libraries(self.root), ["Board_Parts"])
        reopened.setup.refresh.click()
        self.assertEqual(self.client.reload_library.call_count, 4)

    def test_library_name_follows_project(self):
        window = self.window()
        window.library.setText("FirstBoard")
        window.library.editingFinished.emit()
        window.auto.setChecked(False)
        other = self.root / "second.kicad_pro"
        other.write_text("{}")
        window.set_project(other)
        self.assertEqual(window.library.text(), "Project_Components")
        window.set_project(self.project)
        self.assertEqual(window.library.text(), "FirstBoard")

    def test_rejected_reload_is_not_reported_as_success(self):
        self.client.reload_library.side_effect = [
            SimpleNamespace(code=2, error_message="Library not found"),
            SimpleNamespace(code=1, error_message=""),
        ]
        message = refresh(self.client, "New")
        self.assertIn("Library not found", message)
        self.assertIn("Reopen", message)
        self.assertIn("accepted refresh for footprints", message)
        self.assertNotIn("accepted refresh for symbols", message)
        self.assertIn("missing", refresh(self.client, "Unused", self.root))
        self.assertEqual(self.client.reload_library.call_count, 2)

    def test_project_change(self):
        self.assertEqual(open_projects(self.client), {self.project.resolve()})
        self.client.get_open_documents.side_effect = lambda kind: []
        with self.assertRaises(ValueError):
            check_target(self.client, self.project, True)
        check_target(self.client, self.project, False)

    def test_failed_reload(self):
        self.client.reload_library.side_effect = RuntimeError("Not loaded")
        self.assertIn("Reopen", refresh(self.client, "Test"))
        self.assertEqual(self.client.reload_library.call_count, 2)

    def test_open_and_search_without_writes(self):
        window = self.window()
        self.assertFalse(window.config.import_to_global_library)
        self.assertTrue(window.config.auto_import_enabled)
        self.assertEqual(Path(window.config.project_root), self.root)
        window.catalog.show_parts([Part("C123", "Test", "0805", "Test part")])
        self.assertEqual(window.catalog.parts[0].code, "C123")
        self.assertEqual([window.nav.tabText(i) for i in range(window.nav.count())],
                         ["Config", "LCSC Search", "Manual Import", "Style"])
        self.assertEqual(window.nav.currentIndex(), 0)
        size = window.size()
        self.assertGreaterEqual(size.width(), min(1100, window.screen().availableGeometry().width() - 32))
        for index in (1, 2, 3, 0):
            window.nav.setCurrentIndex(index)
            APP.processEvents()
            self.assertEqual(window.size(), size)
        window.auto.setChecked(False)
        window.close()
        self.assertFalse(window.catalog.previews.timer.isActive())
        self.assertFalse((self.root / "sym-lib-table").exists())
        self.assertFalse((self.root / "fp-lib-table").exists())

    def make_archive(self):
        archive = self.root / "TEST.zip"
        with ZipFile(archive, "w") as out:
            out.writestr("TEST.kicad_sym", """(kicad_symbol_lib
              (version 20231120) (generator "test")
              (symbol "TEST"
                (property "Reference" "U" (at 0 2.54 0))
                (property "Value" "TEST" (at 0 0 0))
                (symbol "TEST_1_1" (pin input line (at 0 0 0)
                   (length 2.54) (name "IN") (number "1")))))""")
            out.writestr("TEST.kicad_mod", """(footprint "TEST"
              (version 20240108) (generator "test") (layer "F.Cu")
              (model "TEST.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1))
              (rotate (xyz 0 0 0))))""")
            out.writestr("TEST.step", "test model")
        return archive

    def test_spaced_footprint_names_in_watch_folder(self):
        window = self.window()
        archive = self.make_archive()
        with ZipFile(archive) as source:
            symbols = source.read("TEST.kicad_sym")
            footprint = source.read("TEST.kicad_mod")
        with ZipFile(archive, "w") as out:
            out.writestr("TEST.kicad_sym", symbols)
            out.writestr("PKG 6.kicad_mod", footprint)
            out.writestr("PKG 6-L.kicad_mod", footprint)
            out.writestr("TEST.step", "test model")
        window.watcher.stable_delay_seconds = 0
        window.watcher.sync()
        window.watcher.check_candidates()
        self.verify_import(window)
        self.assertIn("Symbol import: OK", window.log.toPlainText())
        library = self.root / "libraries"
        self.assertTrue((library / "Project_Components.pretty" / "PKG 6.kicad_mod").is_file())
        text = (library / "Project_Components.kicad_sym").read_text()
        self.assertIn('(property "Footprint" "Project_Components:PKG 6"', text)
        self.assertIn('"Project_Components:PKG?6 Project_Components:PKG?6-L"', text)

    def test_repair_only_generated_filter_in_matching_symbol(self):
        from footprint_filters import repair_existing_filters
        from component_importer.symbol_footprint_linker import build_ki_fp_filters_value
        self.assertEqual(build_ki_fp_filters_value(["Parts:A  B", "Parts:C"]), "Parts:A??B Parts:C")
        path = self.root / "Parts.kicad_sym"
        fp = self.root / "X 6.kicad_mod"
        fp.touch()
        result = dict(selected_symbol_library=path, existing_assets=dict(
            existing_footprints=[fp], source_symbol_names=["Target", "Custom"]))
        def symbol(name, pattern):
            return (f'(symbol "{name}" (property "Footprint" "Parts:X 6") '
                    f'(property "ki_fp_filters" "{pattern}"))\r\n')
        def library(pattern):
            return ("(kicad_symbol_lib\r\n" + symbol("Other", "Parts:X 6")
                    + symbol("Target", pattern) + symbol("Custom", "Parts:X*") + ")").encode()
        before = library("Parts:X 6")
        path.write_bytes(before)
        self.assertTrue(repair_existing_filters(result, self.root, "Parts"))
        self.assertEqual(path.read_bytes(), library("Parts:X?6"))
        self.assertFalse(repair_existing_filters(result, self.root, "Parts"))
        backups = list((self.root / "libraries" / "backups").rglob(path.name))
        self.assertEqual([backup.read_bytes() for backup in backups], [before])

    def test_manual(self):
        self.make_archive()
        window = self.window()
        window.nav.setCurrentIndex(2)
        window.manual.downloads_list.setCurrentRow(0)
        window.manual.import_button.click()
        self.verify_import(window)

    def test_new_download_only(self):
        window = self.window()
        window.showMinimized()
        window.watcher.stable_delay_seconds = 0
        self.make_archive()
        window.watcher.scan_for_new_zip_candidates()
        window.watcher.check_candidates()
        self.verify_import(window)
        self.assertFalse(window.watcher.candidates)

    def test_close_keeps_watching_and_poll_catches_missed_rename_once(self):
        window = self.window()
        window.close()
        APP.processEvents()
        self.assertTrue(window.isMinimized())
        self.assertTrue(window.watcher.is_active())
        window.watcher.file_watcher.blockSignals(True)
        window.watcher.stable_delay_seconds = 0
        self.make_archive()
        window.watcher.sync()
        window.watcher.check_candidates()
        self.verify_import(window)
        self.assertTrue(window.isMinimized())
        self.assertTrue(window.notice.isVisible())
        self.assertEqual(window.notice.title.text(), "Component imported successfully")
        self.assertIn("TEST", window.notice.detail.text())
        self.assertIn("Board / Project_Components", window.notice.detail.text())
        window.watcher.sync()
        self.assertFalse(window.watcher.candidates)
        window.host_closed()
        self.assertFalse(window.isVisible())
        self.assertFalse(window.notice.isVisible())

    def test_busy_editor_defers_download_until_same_project_returns(self):
        window = self.window()
        watcher = window.watcher
        watcher.stable_delay_seconds = 0
        self.make_archive()
        watcher.scan_for_new_zip_candidates()
        original = self.client.get_open_documents.side_effect
        self.client.get_open_documents.side_effect = RuntimeError("Busy")
        watcher.sync()
        watcher.check_candidates()
        self.assertIsNone(window.thread)
        self.assertFalse((self.root / "sym-lib-table").exists())
        self.client.get_open_documents.side_effect = original
        watcher.sync()
        watcher.check_candidates()
        self.verify_import(window)

    def test_watch_error_and_duplicate_not_reported_as_success(self):
        window = self.window()
        window.showMinimized()
        window.watcher.stable_delay_seconds = 0
        with ZipFile(self.root / "ul_TEST.zip", "w") as archive:
            archive.writestr("readme.txt", "No CAD data")
        window.watcher.sync()
        window.watcher.check_candidates()
        self.assertEqual(window.notice.title.text(), "ZIP skipped")
        self.assertTrue(window.notice.isVisible())
        window.automatic = True
        window.worker = SimpleNamespace(part_name="TEST", config=window.config)
        window.failed("Access denied")
        self.assertIn("Access denied", window.notice.detail.text())
        window.completed({}, {"passed": False}, "3D model import: ERROR - missing")
        self.assertEqual(window.notice.title.text(), "Import needs attention")
        self.assertIn("missing", window.notice.detail.text())
        window.completed({"skipped_existing": True}, {"passed": True}, "Skipped")
        self.assertEqual(window.notice.title.text(), "Component already exists")

    def test_ultralibrarian_package_and_revision(self):
        from watch import link_density_variants
        paths = [self.root / ("HTSSOP44_DDW-E_TEX" + suffix + ".kicad_mod")
                 for suffix in ("", "-L", "-M")]
        for path in paths:
            path.write_text('(footprint "Test")')
        for wrong in ("DDW0044D.stp", "DDW0048E.stp", "PWP0044E.stp"):
            self.assertFalse(link_density_variants({"footprints": paths, "models_3d": [wrong]}))
        result = {"footprints": paths, "models_3d": ["DDW0044E.stp"]}
        self.assertTrue(link_density_variants(result))
        self.assertTrue(all("DDW0044E.stp" in path.read_text() for path in paths))
        self.assertFalse(link_density_variants(result))

    def test_no_backlog_or_unrelated_imports(self):
        archive = self.make_archive()
        window = self.window()
        self.assertIn(str(archive.resolve()), window.watcher.known_files)
        with ZipFile(self.root / "other.zip", "w") as out:
            out.writestr("photo.png", "sample")
        window.watcher.stable_delay_seconds = 0
        window.watcher.scan_for_new_zip_candidates()
        window.watcher.check_candidates()
        self.assertIsNone(window.thread)
        self.assertFalse((self.root / "sym-lib-table").exists())
        window.auto.setChecked(False)
        self.assertFalse(window.watcher.is_active())

    def test_switch_during_download(self):
        window = self.window()
        self.make_archive()
        window.watcher.scan_for_new_zip_candidates()
        self.assertTrue(window.watcher.candidates)
        previous = self.client.get_open_documents(1)[0]
        other = self.root / "new"
        other.mkdir()
        target = other / "next.kicad_pro"
        target.write_text("{}")
        new = SimpleNamespace(project=SimpleNamespace(path=str(other), name="next"))
        self.client.get_open_documents.side_effect = lambda kind: [previous, new]
        window.watcher.sync()
        self.assertFalse(window.watcher.is_active())
        self.assertFalse(window.watcher.candidates)
        self.client.get_open_documents.side_effect = lambda kind: [new]
        window.watcher.sync()
        self.assertTrue(window.watcher.is_active())
        self.assertEqual(window.project, target.resolve())
        self.assertEqual(Path(window.preferences().project_root), other.resolve())
        self.assertFalse(window.watcher.candidates)
        self.assertIsNone(window.thread)

    def test_model_matching(self):
        from watch import link_density_variants
        paths = [self.root / (name + ".kicad_mod") for name in ("PWP16_TEX", "PWP16_TEX-L")]
        for path in paths:
            path.write_text('(footprint "Test")')
        result = {"footprints": paths, "models_3d": ["PWP0032D.stp"]}
        self.assertFalse(link_density_variants(result))
        result["models_3d"] = ["PWP0016D.stp"]
        self.assertTrue(link_density_variants(result))
        self.assertTrue(all("PWP0016D.stp" in path.read_text() for path in paths))

    def verify_import(self, window, name="Project_Components"):
        deadline = time.monotonic() + 10
        while window.thread and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.005)
        log = window.log.toPlainText()
        self.assertIsNone(window.thread, log)
        self.assertEqual(self.client.reload_library.call_count, 2, log)
        for table in ("sym-lib-table", "fp-lib-table"):
            self.assertIn(name, (self.root / table).read_text())
        for suffix in ("kicad_sym", "kicad_mod", "step"):
            self.assertTrue(list(self.root.rglob(f"*.{suffix}")), log)


if __name__ == "__main__":
    unittest.main()
