"""Prepare project-local libraries before KiCad reads its tables on startup."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from component_importer.backup_helper import backup_files_if_exist, get_backup_timestamp
from component_importer.library_table_updater import (
    add_footprint_library_to_table, add_symbol_library_to_table,
    find_project_library_path_in_table, make_library_nickname, path_is_inside_project,
)
from component_importer.project_library import (
    create_empty_symbol_library, resolve_footprint_library_dir, resolve_symbol_library_path,
)


def prepare_libraries(project, name):
    """Reuse the importer's path rules. Never replace existing library contents."""
    root = project.parent.resolve()
    if not project.is_file() or project.suffix.lower() != ".kicad_pro":
        raise ValueError("The selected KiCad project is no longer available.")
    if not name or name in (".", "..") or make_library_nickname(name) != name or not name.isprintable():
        raise ValueError("Choose a valid project library name.")

    libraries = root / "libraries"
    targets = {}
    pending = {}
    for table, suffix, resolve, add in (
        ("sym-lib-table", ".kicad_sym", resolve_symbol_library_path, add_symbol_library_to_table),
        ("fp-lib-table", ".pretty", resolve_footprint_library_dir, add_footprint_library_to_table),
    ):
        source = root / table
        if source.is_symlink():
            raise ValueError(f"Cannot safely update a linked {table}.")
        registered = find_project_library_path_in_table(root, table, name)
        path = registered or resolve(root, libraries, name)
        if path.suffix != suffix or not path_is_inside_project(root, path):
            raise ValueError(f"Invalid project library path for {name} in {table}.")
        exists = path.is_file() if suffix == ".kicad_sym" else path.is_dir()
        if not exists and (registered or path.exists() or path.is_symlink()):
            raise ValueError(f"Check the existing library path before reopening: {path}")
        targets[table] = path
        if not registered:
            content = source.read_bytes() if source.exists() else None
            if content is not None:
                text = content.decode("utf-8-sig").strip()
                if not text.startswith("(" + table.replace("-", "_")) or not text.endswith(")"):
                    raise ValueError(f"Invalid {table}. No libraries were created.")
            pending[source] = (content, path, add)

    if not pending:
        return False

    # Generate both table edits off to the side before touching the originals.
    with TemporaryDirectory(dir=root, prefix=".importer-") as directory:
        stage = Path(directory)
        for source, (before, path, add) in pending.items():
            if before is not None:
                shutil.copy2(source, stage / source.name)
            relative = path.resolve().relative_to(root)
            add(stage, name, stage / relative)
            if find_project_library_path_in_table(stage, source.name, name) != stage / relative:
                raise ValueError(f"Could not verify {name} in {source.name}.")

        backup_files_if_exist(root, list(pending), get_backup_timestamp())
        create_empty_symbol_library(targets["sym-lib-table"])
        targets["fp-lib-table"].mkdir(parents=True, exist_ok=True)
        changed = []
        try:
            for source, (before, _, _) in pending.items():
                if (source.read_bytes() if source.exists() else None) != before:
                    raise ValueError(f"{source.name} changed during setup. Try again.")
                staged = stage / source.name
                updated = staged.read_bytes()
                staged.replace(source)
                changed.append((source, before, updated))
        except Exception:
            for source, before, updated in reversed(changed):
                if source.is_file() and source.read_bytes() == updated:
                    if before is None:
                        source.unlink()
                    else:
                        source.write_bytes(before)
            raise
    return True
