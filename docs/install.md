# Install Houdini Copilot

## What you need

- Windows, and Houdini 20.5 or newer. Start Houdini once before installing so
  it creates its preferences folder (Documents\houdini22.0 or similar).
- An internet connection during setup (it downloads three Python packages).
- An AI: either a Claude account with the Claude Code CLI installed, or an API
  key for another AI (or a local server such as Ollama). You choose in the
  panel's Settings.

You do not need to install Python: Setup uses the one that comes with Houdini.

## Install with Setup (recommended)

1. Download `HoudiniCopilot-Setup-<version>.exe` and double-click it.
2. Windows SmartScreen will say "Windows protected your PC", because the
   installer is not code-signed yet. Click **More info**, then **Run anyway**.
   (If your browser blocks the download, choose Keep.)
3. Click through the wizard. It installs for your user only, no administrator
   rights needed, into `%LOCALAPPDATA%\Programs\HoudiniCopilot`.
4. On the last page, if it says the setup step failed, open the log it names
   (`install.log` in the install folder), fix what it says, and run Setup again.
5. Restart Houdini. Open the panel from any pane's tab menu (**Copilot**) or the
   **Copilot** shelf. Pick your AI under **Settings** (top right of the panel).

For Claude, install the Claude Code CLI and sign in once with
`claude auth login`. Setup only checks for it; it never installs it.

If Setup cannot find Houdini in `C:\Program Files\Side Effects Software`, it
tells you before it installs. You can continue (for example if Houdini is on
another drive) or cancel.

### What Setup does

1. Copies the files to the install folder.
2. Runs `install.py` (see below) with Houdini's own Python, hidden. The output
   goes to `install.log` in the install folder. If there is no Houdini Python,
   it falls back to `py -3`, then `python`.
3. Adds an entry to Windows Settings > Apps so you can uninstall it.

### Update

When a newer version is out, the panel shows a line at the top with an
**Update** button. Click it and Copilot downloads the new Setup from the
official GitHub release, checks its size and checksum, and runs it silently
over the same folder. Restart Houdini when it says the new version is
installed. If the download does not match the release, it is deleted and the
release page opens instead. The button waits while Copilot is answering.

You can also run the newer Setup yourself. It uses the same install folder,
replaces the program files (files that no longer ship are removed), keeps
`.venv` when its packages are still fine, and runs `install.py` again.

The check asks GitHub for the latest release when the panel opens, at most
once an hour, and sends nothing about you. Settings > "Never contact the
Copilot server" turns it off.

### Uninstall

Windows Settings > Apps > Houdini Copilot > Uninstall. It removes the Houdini
package file that Setup wrote, then deletes the install folder including
`.venv`. It never touches `~/.houdini_copilot` (your chats, notes and settings);
delete that folder by hand if you want them gone. Restart Houdini afterwards.

Silent install, for scripts: `HoudiniCopilot-Setup-<version>.exe /VERYSILENT
/SUPPRESSMSGBOXES /DIR=C:\some\folder`. The result is in `install.log`. A
silent run whose setup step failed ends with exit code 10.

## Install from the zip (developers)

Use this when you work on the code or have no Setup. You need Python 3.10 or
newer (python.org, or the one bundled with Houdini) or [uv](https://docs.astral.sh/uv/).

Double-click `install.bat`. Or, from a terminal in the unpacked folder:

```
python install.py
```

Then restart Houdini and open the panel as above. The package file points at
this folder, so keep it where it is.

## What it does

1. Creates `.venv` in this folder and installs `mcp` (below 2.0), `httpx` and
   `pydantic` into it (with `uv` if you have it, otherwise `venv` and `pip`;
   if `uv` fails, it starts over with `venv` and `pip`).
   The Houdini bridge and the MCP server are part of this folder; nothing else
   is downloaded.
2. Checks that the venv can import all three.
3. Writes `houdini_copilot.json` into the `packages` folder of every Houdini 20.5+ preferences folder it finds, using this
   system's layout only: on Windows `houdiniX.Y` in your real Documents folder
   (also when it was moved to another drive or OneDrive), on macOS
   `~/Library/Preferences/houdini/X.Y`, on Linux `~/houdiniX.Y`. A folder named
   by the `HOUDINI_USER_PREF_DIR` environment variable is used too, if it
   exists. A different
   `houdini_copilot.json` is saved as `houdini_copilot.json.bak` first.
4. If an older version of this installer wrote a second package file there
   (for a separately downloaded plugin folder), renames it to `<name>.json.bak`
   so Houdini no longer loads it. A second file that points anywhere else is
   left alone.
5. Copies `AI_Workspace.desk` to the `desktop` folder (skipped with
   `--no-desktop`, and never over a newer file).
6. Reports whether `claude` is on PATH, and what you still need to do.

Options:

| Option | Effect |
|---|---|
| `--dry-run` | Print what would happen and change nothing |
| `--prefs DIR` | Install into this preferences folder (repeat for several) |
| `--skip-venv` | Do not create or check `.venv` |
| `--force` | Reinstall the venv packages even if they look fine |
| `--no-desktop` | Do not copy the desktop file |
| `--uninstall` | Remove what the installer wrote (see below) |

## Update (zip route)

Replace this folder with the new version, then run the installer again. It
only changes what is out of date. In a git checkout, or on macOS and Linux,
the panel's Update button opens the release page instead of installing.
Use `python install.py --force` to reinstall
the venv packages.

## Uninstall (zip route)

```
python install.py --uninstall
```

This removes `houdini_copilot.json` and the copied desktop file. It leaves
`.venv` and your data in
`~/.houdini_copilot` (chats, notes, settings). Delete those by hand if you want
them gone, then restart Houdini.

## Troubleshooting

| Message | What to do |
|---|---|
| `No Python found` (install.bat, zip route) | Install Python 3.12 from python.org and tick "Add python.exe to PATH", then run it again. |
| `No Houdini 20.5+ preferences folder found` | Start Houdini once, then run again. Or pass the folder: `python install.py --prefs "C:\Users\you\Documents\houdini22.0"`. |
| `Cannot create the virtual environment: uv is not installed and this Python is ...` | Install uv or Python 3.12, then run again. |
| `create .venv ... failed` or `install ... failed` | Read the reason printed after it. Usual causes: no internet, or a blocked download. Fix it and run again. |
| `The venv cannot import mcp, httpx and pydantic` | Run `python install.py --force`. |
| `Claude Code CLI ('claude') not found on PATH` | Install Claude Code and run `claude auth login`, or choose another AI in Settings. |
| Setup says the setup step failed | Open `install.log` in the install folder (`%LOCALAPPDATA%\Programs\HoudiniCopilot`). Usual causes: Houdini never started (no preferences folder), or no internet. Fix it and run Setup again. |
| `install.log` says `WinError 448` or `untrusted mount point` | The Setup of 0.3.2 stops when a program it needs sits behind a folder link. Use the newest Setup. |
| SmartScreen blocks the installer | Click **More info**, then **Run anyway**. The installer is unsigned. |
| Setup cannot replace files | Close Houdini, run Setup again. |
| Panel missing after restart | Run `python install.py --dry-run` and check the preferences folder it lists is the one your Houdini uses (Help > About Houdini > Show Details). |
