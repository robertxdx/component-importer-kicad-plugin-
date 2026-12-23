"""Tests run against the extracted PCM archive, with a fake KiCad IPC client."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent
TEMP = tempfile.TemporaryDirectory()
PACKAGE = Path(TEMP.name)
with ZipFile(ROOT / "dist" / "Component-Importer-0.1.0.zip") as archive:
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

    def window(self):
        config = GuiConfig(downloads_folder=str(self.root), project_root="stale",
                           import_to_global_library=True, auto_import_enabled=True)
        save_gui_config(config, self.settings / "preferences.json")
        window = Importer(self.client, self.project, True, self.settings)
        window.show()
        APP.processEvents()
        self.addCleanup(window.close)
        return window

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
        self.assertFalse(window.config.auto_import_enabled)
        self.assertEqual(Path(window.config.project_root), self.root)
        window.catalog.show_parts([Part("C123", "Test", "0805", "Test part")])
        self.assertIn("C123", window.results.item(0).text())
        for index in (1, 2, 3, 0):
            window.nav.setCurrentIndex(index)
            APP.processEvents()
        window.close()
        self.assertFalse((self.root / "sym-lib-table").exists())
        self.assertFalse((self.root / "fp-lib-table").exists())

    def test_import(self):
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
        window = self.window()
        window.results.setCurrentRow(0)
        window.add.click()
        deadline = time.monotonic() + 10
        while window.thread and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.005)
        log = window.log.toPlainText()
        self.assertIsNone(window.thread, log)
        self.assertEqual(self.client.reload_library.call_count, 2, log)
        for table in ("sym-lib-table", "fp-lib-table"):
            self.assertIn("Project_Components", (self.root / table).read_text())
        for suffix in ("kicad_sym", "kicad_mod", "step"):
            self.assertTrue(list(self.root.rglob(f"*.{suffix}")), log)


if __name__ == "__main__":
    unittest.main()
