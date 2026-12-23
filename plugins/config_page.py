"""Project destination and session watcher controls for the KiCad toolbar."""
import os
from pathlib import Path
from urllib.parse import quote

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QWidget

from component_importer import gui_design as ui
from component_importer.library_table_updater import (
    extract_library_table_blocks, extract_quoted_table_field, find_project_library_path_in_table,
)


def local_libraries(root):
    """Offer existing project-local symbol/footprint pairs, never global libraries."""
    table = root / "sym-lib-table"
    if not table.is_file():
        return []
    names = []
    try:
        for block in extract_library_table_blocks(table.read_text(encoding="utf-8")):
            name = extract_quoted_table_field(block, "name")
            if not name:
                continue
            try:
                sym = find_project_library_path_in_table(root, table.name, name)
                fp = find_project_library_path_in_table(root, "fp-lib-table", name)
            except ValueError:
                continue
            if sym and fp and sym.is_file() and fp.is_dir() and sym.suffix == ".kicad_sym" and fp.suffix == ".pretty":
                names.append(name)
    except (OSError, UnicodeError):
        return []
    return sorted(set(names))


class ConfigPage(QWidget):
    def __init__(self, settings, project, config):
        super().__init__()
        self.options = QSettings(str(settings / "importer.ini"), QSettings.Format.IniFormat)
        self.default_library = config.library_name
        layout = ui.page(self, "Import settings", "Changes are saved automatically.")
        card, target = ui.card("Project library", "library")
        self.project_path = ui.PathLabel()
        target.addWidget(self.project_path)
        target.addWidget(ui.label("Library name", "field"))
        row = QHBoxLayout()
        self.libraries = QComboBox()
        self.libraries.setEditable(True)
        self.libraries.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.libraries.setAccessibleName("Project library name")
        self.library = self.libraries.lineEdit()
        self.library.setAccessibleName("Project library name")
        row.addWidget(self.libraries, 1)
        self.refresh = ui.button("Refresh libraries", "refresh")
        row.addWidget(self.refresh)
        self.reopen = ui.button("Reopen KiCad", "external")
        self.reopen.setToolTip("Close this KiCad session and reopen the same project")
        row.addWidget(self.reopen)
        target.addLayout(row)
        hint = ui.label("Choose a local library or type a new name. The first import creates both the symbol and footprint libraries.", "muted")
        hint.setWordWrap(True)
        target.addWidget(hint)
        self.limit = ui.label(
            "KiCad 11 can refresh an existing library, but may miss a new library name. "
            "After the first import, use Reopen KiCad once if the library is missing.", "setupWarning")
        self.limit.setWordWrap(True)
        target.addWidget(self.limit)
        layout.addWidget(card)
        card, watch = ui.card("Watch folder", "folder")
        row = QHBoxLayout()
        self.folder = QLineEdit(config.downloads_folder)
        self.folder.setReadOnly(True)
        self.folder.setAccessibleName("Watch folder")
        row.addWidget(self.folder, 1)
        self.browse = ui.button("Browse", "folder")
        row.addWidget(self.browse)
        watch.addLayout(row)
        self.auto = QCheckBox("Auto-import new ZIPs from the watch folder")
        # Previous versions always saved the standalone app flag as false.
        self.auto.setChecked(self.options.value("watch/enabled", True, type=bool))
        watch.addWidget(self.auto)
        self.status = ui.label("", "emphasis")
        self.status.setWordWrap(True)
        watch.addWidget(self.status)
        hint = ui.label("Only new component ZIPs are imported. For existing files, use Manual Import.", "muted")
        hint.setWordWrap(True)
        watch.addWidget(hint)
        layout.addWidget(card)
        layout.addStretch()
        self.set_project(project)

    def set_project(self, project):
        self.project_path.set_value(str(project))
        self.key = "libraries/" + quote(os.path.normcase(str(project.resolve())), safe="")
        self.libraries.clear()
        self.libraries.addItems(local_libraries(project.parent))
        self.libraries.setEditText(self.options.value(self.key, self.default_library, type=str))

    def remember(self, name):
        self.options.setValue(self.key, name)
        self.options.setValue("watch/enabled", self.auto.isChecked())
        self.options.sync()
        if self.options.status() != QSettings.Status.NoError:
            raise OSError("Could not save importer settings.")

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose watch folder", self.folder.text())
        if path and Path(path).is_dir():
            self.folder.setText(str(Path(path)))
            return True
        return False
