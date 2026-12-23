"""Project destination and session watcher controls for the KiCad toolbar."""
import os
from pathlib import Path
from urllib.parse import quote

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QWidget

from component_importer import gui_design as ui
from component_importer.library_table_updater import (
    extract_library_table_blocks, extract_quoted_table_field, find_project_library_path_in_table,
    make_library_nickname,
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
        self.libraries.setCompleter(None)
        self.libraries.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.libraries.setAccessibleName("Project library name")
        self.library = self.libraries.lineEdit()
        self.library.setAccessibleName("Project library name")
        row.addWidget(self.libraries, 1)
        self.refresh = ui.button("Refresh libraries", "refresh")
        row.addWidget(self.refresh)
        self.reopen = ui.button("Reopen KiCad", "external")
        self.needs_reopen = set()
        self.library.textChanged.connect(self.update_library_action)
        row.addWidget(self.reopen)
        target.addLayout(row)
        hint = ui.label("Choose an existing project library or enter a new name to create empty symbol and footprint libraries.", "muted")
        hint.setWordWrap(True)
        target.addWidget(hint)
        self.ready = ui.label("Already registered. You can switch to this library without reopening KiCad.", "emphasis")
        self.ready.setWordWrap(True)
        target.addWidget(self.ready)
        self.limit = ui.label("", "setupWarning")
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
        hint = ui.label("With auto-import on, closing this window minimizes it until KiCad exits. For existing ZIPs, use Manual Import.", "muted")
        hint.setWordWrap(True)
        watch.addWidget(hint)
        layout.addWidget(card)
        layout.addStretch()
        self.set_project(project)

    def set_project(self, project):
        self.project_path.set_value(str(project))
        self.key = "libraries/" + quote(os.path.normcase(str(project.resolve())), safe="")
        self.needs_reopen.clear()
        self.libraries.clear()
        self.libraries.addItems(local_libraries(project.parent))
        self.libraries.setEditText(self.options.value(self.key, self.default_library, type=str))

        self.update_library_action()

    def update_library_action(self):
        raw = self.library.text().strip()
        valid = bool(raw) and raw not in (".", "..") and not any(c in raw for c in '/\\:')
        name = make_library_nickname(raw)
        exists = self.libraries.findText(name) >= 0
        pending = name in self.needs_reopen
        self.refresh.setVisible(exists)
        self.reopen.setVisible(not exists or pending)
        self.reopen.setEnabled(valid)
        self.ready.setVisible(exists and not pending)
        self.limit.setVisible(not exists or pending)
        if exists:
            self.limit.setText("This library is saved on disk. Try Refresh libraries first. "
                               "If KiCad cannot find it, reopen the project once.")
            self.reopen.setText("Reopen KiCad")
            self.reopen.setToolTip("Close this KiCad session and reopen the same project")
        else:
            self.limit.setText("KiCad 11 may need to reopen the project to recognize a new library. "
                               "You can create it before importing any parts.")
            self.reopen.setText("Create library and reopen KiCad")
            self.reopen.setToolTip(f"Register {name} in both project tables before reopening KiCad")

    def refresh_result(self, name, failed):
        if failed:
            self.needs_reopen.add(name)
        else:
            self.needs_reopen.discard(name)
        self.update_library_action()

    def mark_registered(self, name):
        if self.libraries.findText(name) < 0:
            self.needs_reopen.add(name)
            current = self.library.text()
            self.libraries.addItem(name)
            self.libraries.setEditText(current)
        self.update_library_action()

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
