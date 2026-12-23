<p align="center">
  <img src="docs/app_icon.png" width="92" alt="">
</p>

<h1 align="center">Component Importer for KiCad 11</h1>

<p align="center">
  Import symbols, footprints and 3D models into your open KiCad project.<br>
  Watch a folder for supplier ZIPs, search LCSC or import a file manually.
</p>

<p align="center">
  <img alt="KiCad 11 IPC plugin" src="https://img.shields.io/badge/KiCad_11-IPC_plugin-2356a5?style=flat-square">
  <img alt="Testing build 0.3.5" src="https://img.shields.io/badge/testing-v0.3.5-10776f?style=flat-square">
  <img alt="Windows and Linux" src="https://img.shields.io/badge/Windows_%C2%B7_Linux-334155?style=flat-square">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-334155?style=flat-square"></a>
</p>

<p align="center">
  <a href="https://github.com/robertxdx/component-importer-kicad-plugin-/raw/refs/heads/main/packages/Component-Importer-0.3.5.zip"><strong>Download Component-Importer-0.3.5.zip</strong></a>
  &nbsp; · &nbsp; <a href="#install">Install</a>
  &nbsp; · &nbsp; <a href="#automatic-zip-import">Auto-import</a>
  &nbsp; · &nbsp; <a href="https://github.com/robertxdx/component-importer-for-kicad">KiCad 9 &amp; 10 desktop app</a>
</p>

![LCSC Search inside the KiCad 11 plugin with example searches, favorites and BOM tools](docs/lcsc-search.png)

## Install

1. Download the [plugin ZIP](https://github.com/robertxdx/component-importer-kicad-plugin-/raw/refs/heads/main/packages/Component-Importer-0.3.5.zip) and leave it zipped. GitHub’s **Code → Download ZIP** contains the source tree.
2. In KiCad 11, open **Preferences → Preferences → Plugins**. Enable the IPC API and select Python 3.11 or newer with pip and venv support.
3. In Project Manager, open **Plugin and Content Manager → Install from File**. Select the ZIP, apply changes and restart KiCad. The first setup needs internet access to install dependencies.
4. Open a saved schematic or PCB and click **Import Components** on the toolbar. The plugin opens in its own window. It includes the import engine, so no standalone app is required.

> [!TIP]
> **Upgrading?** Turn off auto-import and close the running importer before installing. Re-enable it after the update.

## Automatic ZIP import

Click **Import Components** once per KiCad session. In **Config**, select your project library and use **Browse** to choose a download folder. Leave **Auto-import new ZIPs** checked and wait for **Watching**. With auto-import enabled, clicking **×** minimizes the importer. Click **Import Components** again to bring it back.

![Config showing a registered project library and the Downloads watch folder](docs/config.png)

Download a KiCad ZIP from Ultra Librarian, SnapEDA or another supplier into that folder. After the file size settles for about four seconds, the plugin checks the contents and starts the import. A backup scan runs every three seconds in case the browser’s final rename goes unnoticed. A popup shows the part, project and library after validation, or explains what went wrong. In the schematic, press **A** and search for the part number.

| What you have | Where to start |
| --- | --- |
| A new supplier ZIP with one KiCad symbol library and at least one footprint | **Config** watches for new downloads. Existing ZIPs and complete KiCad projects are skipped. |
| A ZIP already on disk | **Manual Import** lets you browse, pick a recent ZIP or drag it onto the window. |
| A part number, LCSC code or specification | **LCSC Search** supports previews, favorites and BOM tools. Online searches and downloads use JLCSearch, LCSC and EasyEDA. |
| A preferred symbol appearance | **Style** controls symbol formatting for future imports. |

Use trusted archives. The watcher pauses when KiCad reports no project or multiple projects. Confirm the destination before switching projects. To quit the importer, uncheck auto-import and close its window. Closing the KiCad session also stops monitoring. There is no Windows startup entry.

## Project libraries

The importer merges symbols, copies footprints, links available 3D models, saves included datasheets and updates `sym-lib-table` and `fp-lib-table`. It keeps backups and source ZIPs in the project. Global library tables and schematic placement stay under your control.

- **New library** — Enter a name in **Config** and click **Create library and reopen KiCad**. Both libraries are registered before KiCad restarts, even with no components. You can also let the first import create the library.
- **Existing library** — Pick it from the list or type its exact name and press Enter. The destination changes immediately. Existing parts stay in their original libraries.
- **Saved settings** — Each project remembers its own library name. The watch folder and auto-import checkbox are shared across projects.

## Troubleshooting

<details>
<summary><strong>“Filter … should match an imported footprint” when a filename contains spaces</strong></summary>

With version 0.3.5 or later, select the same project library and import the original ZIP once using **Manual Import**. The plugin recognizes the old generated filter and repairs it without renaming the footprint. A log message confirms the repair. Custom filters are left alone.

</details>

<details>
<summary><strong>KiCad cannot find a newly created library</strong></summary>

The log reports table verification and live refresh separately. If an editor is unavailable, open the relevant schematic or PCB editor. Use **Refresh libraries** to retry. KiCad 11 RC1 can miss a newly added library until the project reopens. If the refresh fails, choose **Reopen KiCad** and respond to the normal save prompts.

On Windows the plugin requests a normal close of the matching Project Manager. On Linux, or if the manager window cannot be identified, close that Project Manager when prompted. **Cancel reopen** stops the relaunch. A library already created remains on disk.

The one-time helper waits up to 150 seconds for that specific KiCad process to exit, then opens the same project in the same KiCad installation. Check `reopen.log` in the plugin settings folder if startup fails. Click **Import Components** again to resume watching.

</details>

<details>
<summary><strong>The toolbar button is missing or the importer is hidden</strong></summary>

Check the IPC setting, selected Python interpreter, network access and plugin diagnostics. KiCad maintains a separate Python environment for each plugin. Click the toolbar action again to restore a minimized importer.

A hidden 0.2.0 window can survive a KiCad restart on Windows. If upgrading from that version, wait for any active import to finish, save your work and restart Windows once. Leave the lock file in place.

</details>

## Build and test

Use Python 3.11+, Git and a virtual environment.

```sh
python -m pip install -r plugins/requirements.txt
python build.py
python test_plugin.py -v
```

The build uses a [pinned importer source tree](https://github.com/robertxdx/component-importer-for-kicad/tree/83c22871508ae0b41a868cd2d90f93ed22260696). The plugin build adjusts footprint filter generation for filenames containing spaces in the bundled copy. To use an existing checkout, run `python build.py --engine /path/to/component-importer-for-kicad`. The installable package is written to `dist/`.

Tests exercise the extracted ZIP with a simulated IPC client. When [reporting an issue](https://github.com/robertxdx/component-importer-kicad-plugin-/issues), include your KiCad version, operating system and relevant log lines with private paths removed.

[MIT license](LICENSE) · [Standalone Component Importer](https://github.com/robertxdx/component-importer-for-kicad)
