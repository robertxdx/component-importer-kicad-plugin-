"""KiCad IPC project resolution and library refresh."""
from pathlib import Path

IDENTIFIER = "com.github.robertxdx.component-importer"
# Integer values from KiCad 11's common DocumentType, LibraryType and
# LibraryTableScope protobuf enums. kipy accepts ints for these calls.
DOCTYPE_SCHEMATIC, DOCTYPE_PCB, DOCTYPE_PROJECT = 1, 3, 6
LT_SYMBOL, LT_FOOTPRINT, LTS_PROJECT = 1, 2, 2


def project_file(project):
    raw = getattr(project, "path", "")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        return None
    if path.is_file() and path.suffix.lower() == ".kicad_pro":
        return path.resolve()
    if not path.is_dir():
        return None
    name = getattr(project, "name", "")
    if name:
        candidate = path / (Path(name).name.removesuffix(".kicad_pro") + ".kicad_pro")
        return candidate.resolve() if candidate.is_file() else None
    matches = list(path.glob("*.kicad_pro"))
    return matches[0].resolve() if len(matches) == 1 and matches[0].is_file() else None


def open_projects(client):
    projects = set()
    for kind in (DOCTYPE_PROJECT, DOCTYPE_SCHEMATIC, DOCTYPE_PCB):
        try:
            docs = client.get_open_documents(kind)
        except Exception:
            # An editor may be closed or not implement this document request.
            continue
        for doc in docs:
            path = project_file(getattr(doc, "project", None))
            if path:
                projects.add(path)
    return projects


def check_target(client, project, detected):
    if not project.is_file() or project.suffix.lower() != ".kicad_pro":
        raise ValueError("The selected KiCad project is no longer available.")
    client.ping()
    current = open_projects(client)
    if (detected or current) and project not in current:
        raise ValueError("The active project changed. Reopen Component Importer in KiCad.")


def reload_one(client, kind, library):
    if hasattr(client, "reload_library"):
        reply = client.reload_library(kind, LTS_PROJECT, [library])
    else:
        from kipy.proto.common.commands.library_commands_pb2 import (
            GetLibraryItems, LibraryItemsResponse, ReloadLibrary,
        )
        from kipy.proto.common.types.library_types_pb2 import LibraryCommandStatus

        command = ReloadLibrary(type=kind, scope=LTS_PROJECT, nickname=[library])
        try:
            reply = client._client.send(command, LibraryCommandStatus)
        except Exception as error:
            if "no handler available" not in str(error).lower():
                raise
            # RC1 can defer initializing the adapter until the first item query.
            client._client.send(GetLibraryItems(type=kind, nickname=[library]), LibraryItemsResponse)
            reply = client._client.send(command, LibraryCommandStatus)
    # IPC transport success doesn't mean the nickname exists in the live table.
    if reply is False:
        raise ValueError("Refresh declined")
    code = getattr(reply, "code", None)
    if isinstance(code, int) and code != 1:  # LibraryCommandStatus.LCS_OK
        raise ValueError(reply.error_message or f"KiCad status {code}")


def refresh(client, library, root=None, on_result=None):
    from component_importer.library_table_updater import find_project_library_path_in_table

    missing, failed, accepted, inactive = [], [], [], []
    for kind, table, label in ((LT_SYMBOL, "sym-lib-table", "symbols"),
                               (LT_FOOTPRINT, "fp-lib-table", "footprints")):
        if root is not None:
            try:
                path = find_project_library_path_in_table(root, table, library)
                if not path or not (path.is_file() if kind == LT_SYMBOL else path.is_dir()):
                    missing.append(table)
                    continue
            except (OSError, ValueError) as error:
                missing.append(f"{table} ({error})")
                continue
        try:
            reload_one(client, kind, library)
            accepted.append(label)
        except Exception as error:
            reason = str(error)
            if "no handler available" in reason.lower():
                inactive.append("Schematic Editor" if kind == LT_SYMBOL else "PCB Editor")
            else:
                failed.append(f"{label} ({reason})")
    lines = []
    if missing:
        lines.append(f"{library} missing or invalid in " + ", ".join(missing) + ". Check the library path or create the library in Config.")
    elif root is not None:
        lines.append(f"{library} verified in sym-lib-table and fp-lib-table.")
    if accepted:
        lines.append("KiCad accepted refresh for " + " and ".join(accepted) + ".")
    if inactive:
        lines.append("Live refresh unavailable. Open " + " and ".join(inactive) + " to load the library.")
    if on_result and (failed or len(accepted) == 2):
        on_result(library, bool(failed))
    if failed:
        lines.append("Could not refresh " + ", ".join(failed) + ". Use Config > Reopen KiCad to load the saved tables.")
    return "\n".join(lines)
