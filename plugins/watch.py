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
        self.missed_polls = 0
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
        self.missed_polls = 0
        self.window.watch_status.setText(reason)

    def sync(self):
        window = self.window
        if window.shutting_down:
            return
        projects = open_projects(window.client)
        enabled = window.auto.isChecked()
        # A modal editor can briefly make all IPC requests fail. Keep the
        # baseline for two polls, but never write until the project is confirmed.
        if enabled and self.project and not projects and self.missed_polls < 2:
            self.missed_polls += 1
            window.watch_status.setText("Waiting for KiCad to confirm the project")
            return
        self.missed_polls = 0
        if len(projects) != 1:
            if enabled and self.project:
                window.report_problem("Auto-import paused", "Open one project in a KiCad editor. Use Manual Import for files downloaded while paused.")
            self.pause("Paused - open one project in an editor" if enabled else "Auto-import is off")
            return
        project = next(iter(projects))
        if not enabled:
            self.pause("Auto-import is off")
        elif not Path(window.config.downloads_folder).is_dir():
            self.pause("Watch folder unavailable. Choose a folder with Browse.")
            enabled = False
        elif self.project == project and self.is_active():
            # Browser temp-file renames can escape the OS change notification.
            # Keep the original baseline even if Qt drops its directory watch.
            if not self.file_watcher.directories():
                self.file_watcher.addPath(str(self.folder))
            window.watch_status.setText("Watching " + (self.folder.name or str(self.folder)))
            self.scan_for_new_zip_candidates()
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
            window.log.appendPlainText("Folder events unavailable. Checking every three seconds.")
        self.project = project
        window.watch_status.setText("Watching " + (self.folder.name or str(self.folder)))
        window.watch_status.setToolTip(window.config.downloads_folder)
        window.log.appendPlainText(f"New component ZIPs will import into {project.name}.")

    def on_directory_changed(self, folder):
        if self.folder and Path(folder) == self.folder:
            super().on_directory_changed(folder)

    def ready(self, path):
        if not self.project:
            return
        if not component_archive(path):
            if Path(path).name.lower().startswith("ul_"):
                self.window.report_problem("ZIP skipped", f"{Path(path).name} - Check the KiCad files in Manual Import.")
            return
        projects = open_projects(self.window.client)
        if not projects:
            # The next poll will either retry this file or pause the watcher.
            self.known_files.discard(str(Path(path).resolve()))
            return
        if projects != {self.project}:
            self.pause("Paused - project changed")
            self.window.report_problem("Auto-import paused", f"Check the open project and use Manual Import for {Path(path).name}.")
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
    match = re.fullmatch(r"([A-Z]+)0*([1-9][0-9]*)([A-Z]?)", model.stem)
    if not match or model.suffix.lower() not in {".stp", ".step"}:
        return False
    package, pins, revision = match.groups()
    names = {path.stem for path in footprints}
    # Ultra Librarian can put the family and pin count before the TI code,
    # e.g. HTSSOP44_DDW-E_TEX with DDW0044E.stp. Require an exact match.
    bases = {package + pins + "_TEX"}
    if revision:
        bases.update(name for name in names if re.fullmatch(
            rf"[A-Z]+{pins}_{package}-{revision}_TEX", name))
    if not any(base in names and names <= {base, base + "-L", base + "-M"} for base in bases):
        return False
    changed = False
    for footprint in footprints:
        if not find_3d_models_in_footprint(footprint):
            changed |= replace_3d_model_paths(footprint, model.name)
    return changed
