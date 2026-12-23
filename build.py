"""Build a KiCad PCM ZIP from a pinned importer Git tree."""
import argparse
import io
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QImage

ROOT = Path(__file__).resolve().parent
REVISION = "83c22871508ae0b41a868cd2d90f93ed22260696"
SOURCE = "https://github.com/robertxdx/component-importer-for-kicad.git"
DESKTOP = {
    "gui_main.py", "gui_main.pyw", "gui_main_window.py", "gui_config_tab.py",
    "gui_how_to_use_tab.py", "gui_updates.py",
    "cli.py", "startup_manager.py", "app_icon.ico", "app_icon.png",
}


def icon(source, size):
    image = QImage.fromData(source).scaledToWidth(size, Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Invalid importer icon")
    return bytes(buffer.data())


def plugin_source(name, content):
    # The pinned engine joins filters on spaces. Escape whitespace in the
    # individual patterns before serialization, never in the actual assignment.
    # Retire this compatibility patch when updating to a fixed engine.
    if name == "src/component_importer/symbol_footprint_linker.py":
        marker = b'    return " ".join(footprint_filters)'
        if content.count(marker) != 1:
            raise ValueError("Review the footprint filter patch for this importer revision.")
        content = content.replace(marker, (
            b'    return " ".join(re.sub(r"\\s", "?", ref) for ref in footprint_filters)'
        ))
    return content


def build(engine):
    if not engine.exists() and engine == ROOT / "engine":
        subprocess.run(["git", "clone", "--no-checkout", SOURCE, str(engine)], check=True)
    data = subprocess.check_output([
        "git", "-C", str(engine), "archive", "--format=zip", REVISION,
        "src/component_importer", "LICENSE",
    ])
    metadata = json.loads((ROOT / "metadata.json").read_text(encoding="utf-8"))
    version = metadata["versions"][0]["version"]
    destination = ROOT / "dist" / f"Component-Importer-{version}.zip"
    destination.parent.mkdir(exist_ok=True)
    with ZipFile(io.BytesIO(data)) as upstream, ZipFile(destination, "w", ZIP_DEFLATED) as out:
        out.write(ROOT / "metadata.json", "metadata.json")
        for path in sorted((ROOT / "plugins").iterdir()):
            if path.suffix in {".py", ".json", ".txt"}:
                out.write(path, "plugins/" + path.name)
        for name in upstream.namelist():
            if name.startswith("src/") and not name.endswith("/") and Path(name).name not in DESKTOP:
                out.writestr("plugins/" + name[4:], plugin_source(name, upstream.read(name)))
        out.writestr("plugins/LICENSE", upstream.read("LICENSE"))
        image = upstream.read("src/component_importer/gui_assets/app_icon.png")
        for size in (24, 48, 64):
            path = "resources/icon.png" if size == 64 else f"plugins/icon{size}.png"
            out.writestr(path, icon(image, size))
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT / "engine")
    print(build(parser.parse_args().engine))
