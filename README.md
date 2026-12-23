# Component Importer for KiCad 11

[Download Component-Importer-0.1.0.zip](https://github.com/robertxdx/component-importer-kicad-plugin-/raw/refs/heads/main/packages/Component-Importer-0.1.0.zip) · **Testing build** · Windows and Linux

Import a manufacturer's ZIP or find a part through LCSC and EasyEDA. The plugin bundles the import engine and opens from KiCad's toolbar. It runs in its own window, with no desktop importer installation, startup task or tray service.

For KiCad 9 and 10, use the [standalone importer](https://github.com/robertxdx/component-importer-for-kicad).

## Install

1. Download the package linked above. Leave it zipped. GitHub's **Code → Download ZIP** contains the development repository and cannot be installed in PCM.
2. In KiCad 11, enable the IPC API in **Preferences → Preferences → Plugins**. Select a Python 3.11 or newer interpreter with pip and venv support.
3. In the Project Manager, open **Plugin and Content Manager → Install from File** and select the package. Apply the changes and restart KiCad.
4. Allow time for KiCad to install Python dependencies over the internet. Open a saved project and look for **Import Components** in the schematic or PCB editor. The action also declares Project Manager support.

If the button is missing, check the selected interpreter, internet access and plugin diagnostics. KiCad maintains a separate Python environment for each plugin. Installing packages into your system interpreter does not populate that environment.

## Import

- Check the project and library name at the top. If KiCad cannot identify a single project, select the target `.kicad_pro` file. Close and reopen the importer when changing projects.
- Use **Quick** to search by specifications, part number or LCSC code. Pick a result and click **Import selected part**. **Catalog** includes previews, favorites and BOM tools. Online searches and downloads contact JLCSearch, LCSC and EasyEDA.
- Drop a ZIP, browse for one or use **ZIP** for recent downloads. Use trusted archives. The importer writes project-local libraries, backups and library tables. It does not place symbols onto a schematic or edit global library tables.
- Review the log for validation errors. The plugin requests a library refresh when KiCad reports the project. Reopen the project if new libraries are missing.
- On Windows, **Pin** follows the foreground KiCad editor when detected. On a maximized editor the tool floats over its edge. **Align** moves the tool to the screen edge when editor tracking is unavailable. This is a separate window, not a docked KiCad pane.

## Development

Use Python 3.11+, Git and a virtual environment.

```sh
python -m pip install -r plugins/requirements.txt
python build.py
python test_plugin.py -v
```

The build retrieves the [pinned importer source](https://github.com/robertxdx/component-importer-for-kicad/tree/83c22871508ae0b41a868cd2d90f93ed22260696) and uses Git archive to exclude uncommitted settings and local files. For an existing checkout, run `python build.py --engine /path/to/component-importer-for-kicad`. Output goes to `dist/`. The package includes the engine, shared widgets, assets and MIT license.

Tests exercise the extracted ZIP with a simulated IPC client. Before a stable release, test PCM installation, toolbar activation, live project detection, online downloads and library refresh in KiCad 11 on each platform.
