# Component Importer for KiCad 11

[Download Component-Importer-0.3.3.zip](https://github.com/robertxdx/component-importer-kicad-plugin-/raw/refs/heads/main/packages/Component-Importer-0.3.3.zip) · **Testing build** · Windows and Linux

Import a manufacturer's ZIP or find a part through LCSC and EasyEDA. The plugin bundles the import engine and opens from KiCad's toolbar. It runs in its own window, with no desktop importer installation, startup task or tray service.

For KiCad 9 and 10, use the [standalone importer](https://github.com/robertxdx/component-importer-for-kicad).

## Install

**Upgrading from 0.2.0 on Windows**

Close the old importer before upgrading. A minimized 0.2.0 window can stay hidden after KiCad exits. If you see **Could not reach the running importer**, wait for any active import to finish. Open **Resource Monitor** (Win + R, `resmon`), select **CPU** and search **Associated Handles** for `importer.lock`. Find the `pythonw.exe` row whose path ends in `com.github.robertxdx.component-importer\importer.lock`. Use its current PID in `taskkill /PID <PID> /FI "IMAGENAME eq pythonw.exe"` to request a normal close. Leave out `/F` so an active import can finish.

If you cannot identify the old process or it stays open, save your work and restart Windows once. Leave the lock file in place. If the update is already installed, click **Import Components** again without reinstalling. The new importer keeps its own taskbar entry.

1. Download the package linked above. Leave it zipped. GitHub's **Code → Download ZIP** contains the development repository and cannot be installed in PCM.
2. In KiCad 11, enable the IPC API in **Preferences → Preferences → Plugins**. Select a Python 3.11 or newer interpreter with pip and venv support.
3. In the Project Manager, open **Plugin and Content Manager → Install from File** and select the package. Apply the changes and restart KiCad.
4. Allow time for KiCad to install Python dependencies over the internet. Open a saved project and look for **Import Components** in the schematic or PCB editor. The action also declares Project Manager support.

If the button is missing, check the selected interpreter, internet access and plugin diagnostics. KiCad maintains a separate Python environment for each plugin. Installing packages into your system interpreter does not populate that environment.

## Automatic import from Ultra Librarian and other suppliers

1. Open a saved schematic or board in KiCad 11. Click **Import Components** once per session. Click it again to restore the running importer without interrupting auto-import.
2. In **Config**, select an existing project library or type a new name. The plugin remembers the name for each project. Click **Browse** to choose a watch folder. The folder and **Auto-import new ZIPs from the watch folder** checkbox apply across projects. Auto-import starts enabled on the first run.
3. Wait for **Watching** and minimize the importer. Download a KiCad component ZIP to the selected folder. Leave it zipped. After about four seconds of stable file size the plugin checks the archive and queues it for import.
4. In the schematic, press **A** and search for the part in the target library. If KiCad has not picked up a new library, choose **Config → Reopen KiCad**.

The watcher imports new ZIPs containing one KiCad symbol library and at least one footprint. It skips archives containing KiCad projects, boards or schematics. Existing files are ignored. Use manual import for older downloads or other layouts. Any supplier can produce a matching ZIP, so turn off auto-import before downloading untrusted files.

When switching projects, wait for the displayed project and watch status to update before downloading. The watcher pauses if IPC reports zero or multiple projects. It sees only the KiCad instance that launched the plugin. Avoid running multiple watchers on the same watch folder.

Closing the KiCad instance that launched the plugin also closes the importer, even when minimized or paused. Closing just one editor leaves it available while the same KiCad process runs. On shutdown it stops monitoring Downloads, drops queued jobs and lets an active library write finish. An active download may finish in the background without starting an import.

## Manual import

- Check **Config** for the target project. If KiCad cannot identify a single project, select the target `.kicad_pro` file. This manual selection alone does not enable automatic import.
- Use **LCSC Search** to search by specification, part number or LCSC code. Pick a result and import it to KiCad. Previews, favorites and BOM tools are available here. Online searches and downloads contact JLCSearch, LCSC and EasyEDA.
- In **Manual Import**, browse for a ZIP or select one from the watch folder. You can also drop a ZIP onto the window. Use trusted archives.
- Use **Style** to configure how imported symbols look.

## Library updates

The importer writes project-local libraries, backups, `sym-lib-table` and `fp-lib-table`. It leaves global tables and the schematic untouched. To set up an empty library, type a new name under **Config → Project library**, click **Create library and reopen KiCad** and confirm. The plugin registers the symbol file and footprint folder in both project tables before requesting a normal close. No ZIP is needed. If you cancel the initial confirmation, no library is created. Cancelling the relaunch after creation leaves the library in place.

To switch back to a registered library, select it from the **Library name** list or type its exact name and press Enter. It becomes the destination immediately. No restart is required. **Refresh libraries** is optional. **Reopen KiCad** is available if a live refresh fails. You can also import directly to a new name and let the first import create the library. Changing the name selects a different destination for future imports. Existing parts stay where they were imported.

The log reports table verification and KiCad's live refresh separately. **Config → Refresh libraries** retries the selected library without importing a ZIP. If the editor is unavailable, open the relevant schematic or PCB editor. If KiCad 11 RC1 reports a newly created library as missing even though both tables are verified, choose **Config → Reopen KiCad** after the first import.

Confirm the project name and respond to KiCad’s normal save prompts. On Windows the plugin requests a normal close of the matching Project Manager. On Linux or if the manager window cannot be identified, close that Project Manager yourself while the importer waits. **Cancel reopen** stops the pending relaunch. No process is force-closed. Before KiCad closes, a one-time helper confirms it is ready. It waits up to 150 seconds for that specific KiCad process to exit and reopens the same project in the same installation. It runs only for this request. The plugin settings folder contains a short `reopen.log` for diagnosing launch failures. Click **Import Components** again to resume watching.

## Development

Use Python 3.11+, Git and a virtual environment.

```sh
python -m pip install -r plugins/requirements.txt
python build.py
python test_plugin.py -v
```

The build retrieves the [pinned importer source](https://github.com/robertxdx/component-importer-for-kicad/tree/83c22871508ae0b41a868cd2d90f93ed22260696) and uses Git archive to exclude uncommitted settings and local files. For an existing checkout, run `python build.py --engine /path/to/component-importer-for-kicad`. Output goes to `dist/`. The package includes the engine, shared widgets, assets and MIT license.

Tests exercise the extracted ZIP with a simulated IPC client. Before a stable release, test PCM installation, toolbar activation, live project detection, online downloads and library refresh in KiCad 11 on each platform.
