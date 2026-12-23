"""Session-only ZIP detection. Never start automatically with the OS."""
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from PyQt6.QtCore import QTimer
from component_importer.gui_scan_watcher import ZipFolderWatcher
from component_importer.models import AssetType
from component_importer.zip_scanner import scan_cad_zip
from session import open_projects


def component_archive(path):
    # Skip unrelated ZIPs, whole projects and library collections. A single
    # vendor component can include several footprint density variants.
    path = Path(path)
    if path.is_symlink() or path.suffix.lower() != ".zip":
        return False
    try:
        assets = scan_cad_zip(path)
        if sum(a.asset_type == AssetType.SYMBOL_LIB for a in assets) != 1:
            return False
        if not any(a.asset_type == AssetType.FOOTPRINT for a in assets):
            return False
        with ZipFile(path) as archive:
            return not any(name.lower().endswith((".kicad_pro", ".kicad_sch", ".kicad_pcb"))
                           for name in archive.namelist())
    except (OSError, ValueError, BadZipFile, NotImplementedError):
        return False


class SessionWatch(ZipFolderWatcher):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.project = None
        self.message.connect(window.log.appendPlainText)
        self.zipDetected.connect(self.ready)
        self.poll = QTimer(self)
        self.poll.setInterval(3000)
        self.poll.timeout.connect(self.sync)
        self.poll.start()

    def pause(self, reason):
        if self.is_active():
            self.stop()
        self.project = None
        self.window.watch_status.setText(reason)

    def sync(self):
        window = self.window
        if window.shutting_down:
            return
        projects = open_projects(window.client)
        enabled = window.auto.isChecked()
        if len(projects) != 1:
            self.pause("Paused - open one project in an editor" if enabled else "Auto-import is off")
            return
        project = next(iter(projects))
        if not enabled:
            self.pause("Auto-import is off")
        elif not Path(window.config.downloads_folder).is_dir():
            self.pause("Watch folder unavailable. Choose a folder with Browse.")
            enabled = False
        elif self.project == project and self.is_active() and self.file_watcher.directories():
            return
        else:
            self.pause("Paused - checking project")
        if window.thread or window.queue or window.catalog.download or window.catalog.import_batch:
            return
        window.set_project(project)
        if not enabled:
            return
        self.start(window.config.downloads_folder)
        if not self.file_watcher.directories():
            self.pause("Cannot watch this folder. Check folder permissions.")
            return
        self.project = project
        window.watch_status.setText("Watching " + (self.folder.name or str(self.folder)))
        window.watch_status.setToolTip(window.config.downloads_folder)
        window.log.appendPlainText(f"New component ZIPs will import into {project.name}.")

    def on_directory_changed(self, folder):
        if self.folder and Path(folder) == self.folder:
            super().on_directory_changed(folder)

    def ready(self, path):
        if not self.project or not component_archive(path):
            return
        if open_projects(self.window.client) != {self.project}:
            self.pause("Paused - project changed")
            return
        self.window.enqueue(path, automatic=True)


def link_density_variants(result):
    """Match TI package numbers such as PWP16_TEX[-L/-M] to PWP0016D.stp."""
    from component_importer.footprint_3d_fixer import (
        find_3d_models_in_footprint, replace_3d_model_paths,
    )
    models = result.get("models_3d", [])
    footprints = [Path(f) for f in result.get("footprints", [])]
    if len(models) != 1 or len(footprints) < 2:
        return False
    model = Path(models[0])
    match = re.fullmatch(r"([A-Z]+)0*([1-9][0-9]*)[A-Z]?", model.stem)
    if not match or model.suffix.lower() not in {".stp", ".step"}:
        return False
    base = "".join(match.groups()) + "_TEX"
    names = {path.stem for path in footprints}
    if base not in names or not names <= {base, base + "-L", base + "-M"}:
        return False
    changed = False
    for footprint in footprints:
        if not find_3d_models_in_footprint(footprint):
            changed |= replace_3d_model_paths(footprint, model.name)
    return changed
