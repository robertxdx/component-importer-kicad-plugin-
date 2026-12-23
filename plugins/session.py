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


def refresh(client, library):
    failed = []
    for kind, label in ((LT_SYMBOL, "symbols"), (LT_FOOTPRINT, "footprints")):
        try:
            if hasattr(client, "reload_library"):
                client.reload_library(kind, LTS_PROJECT, [library])
            else:
                # kicad-python 0.9.3 ships KiCad 11 messages without a wrapper.
                from kipy.proto.common.commands.library_commands_pb2 import ReloadLibrary
                from kipy.proto.common.types.library_types_pb2 import LibraryCommandStatus
                request = ReloadLibrary(type=kind, scope=LTS_PROJECT, nickname=[library])
                status = client._client.send(request, LibraryCommandStatus)
                if status.code != LibraryCommandStatus.LCS_OK:
                    failed.append(label)
        except Exception:
            failed.append(label)
    if failed:
        return "Reopen the KiCad project to refresh " + " and ".join(failed) + "."
    return "KiCad library refresh requested."
