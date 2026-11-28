# 🛡️ Godot Shield

![Godot Shield](screenshot.png)

[![Version](https://img.shields.io/badge/version-v1.3.1-e06c75.svg)](https://github.com/Asmrog/godot_shield/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-blue.svg)](#requirements)

**Automated protection for Godot games — GDScript obfuscation + AES-256 PCK encryption.**

Godot Shield is a modern, open-source desktop tool that helps indie developers
protect their games from casual reverse engineering and asset ripping. It
provides a simple one-click pipeline to obfuscate your code and encrypt your
game assets.

## ✨ Features

- **GDScript Obfuscation** — Renames variables and functions and strips comments
  and whitespace using
  [June-Tree/Godot-Source-Code-Obfuscator](https://github.com/June-Tree/Godot-Source-Code-Obfuscator).
- **AES-256 PCK Encryption** — Exports with `GODOT_SCRIPT_ENCRYPTION_KEY` for
  encrypted `.pck` data.
- **Two Protection Levels:**
  - `Basic`: Obfuscation only (fast, no Godot export required).
  - `Standard`: Obfuscation + encrypted Windows export (requires Godot 4.x and
    export templates).
- **Custom Export Preset** — Use any Godot export preset name from Settings.
  Leave it empty to fall back to `Windows Desktop`.
- **CLI + GUI** — Use `main.py` for automation/CI or `run_gui.py` for the
  desktop experience.
- **Multi-Language UI** — English, Arabic (with native RTL), French, Italian,
  Spanish, Chinese, Korean, and German.
- **Drag & Drop** — Drop a Godot project folder directly onto the Protect page.
- **Custom Encryption Password** — Derive the AES-256 key from your own
  password, or let Godot Shield generate one.
- **Auto-Backups** — Creates a safe copy of the project before changing files.
- **Safe Mapping File** — The obfuscation mapping JSON is moved to a hidden
  folder so it is not shipped by accident.
- **Auto-Updater** — Checks GitHub Releases on startup.
- **Polished Desktop UI** — Dark and light themes, status bar, colored logs with
  copy/auto-scroll controls, password visibility toggle, and a custom success
  dialog with a direct “open output folder” action.

## 📦 Installation

1. Go to the **[Releases](https://github.com/Asmrog/godot_shield/releases)** page.
2. Download the latest `GodotShield_vX.X.X.zip` file.
3. Extract the ZIP file to a folder of your choice.
4. Double-click `GodotShield.exe` to launch the application.

> The `obfuscator` folder must remain in the same directory as
> `GodotShield.exe` for the tool to work.

### Run from source

```bash
# Clone the repository
git clone https://github.com/Asmrog/godot_shield.git godot-shield
cd godot-shield

# Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Linux / macOS

# Install dependencies
pip install -r requirements.txt

# Clone the external obfuscator (required)
git clone https://github.com/June-Tree/Godot-Source-Code-Obfuscator.git obfuscator

# Verify the installation
python main.py version
# Should print: Godot Shield v1.3.1 — MIT License

# Launch the GUI
python run_gui.py
```

## ⚠️ Requirements for Standard Export

To export an encrypted `.exe`, you need:

- **Python 3.10+** when running from source.
- **Godot 4.x** installed and available on `PATH` (or configured in Settings).
- **Export Templates** downloaded in the Godot editor
  (`Editor > Manage Export Templates > Download`).
- A **Windows Desktop** export preset configured in your Godot project
  (`Project > Export > Add... > Windows Desktop`). If you use a different preset
  name, enter it under **Settings → Advanced Paths → Export Preset Name**.

## 🚀 Usage

### GUI

```bash
python run_gui.py
```

1. Click **Browse...** and select your Godot project folder (it must contain
   `project.godot`), or drag and drop the folder onto the drop zone.
2. Choose a protection level:
   - **Basic**: Obfuscates GDScript in place.
   - **Standard**: Obfuscates and exports an encrypted `.exe`.
3. For Standard, choose the output `.exe` path
   (default: `<project>/build/game.exe`).
4. Optionally enter a custom encryption password. Use the eye action to reveal
   or hide it.
5. Click **Protect Game**, then watch the progress bar, status bar, and logs.
6. Use **Copy Logs** or the **Auto-scroll** toggle on the Logs page as needed.
7. On success, use the dialog’s **Open Folder** button to view the build.

### CLI

```bash
# Basic protection (obfuscation only)
python main.py protect /path/to/your/godot/project --level basic

# Standard protection (obfuscation + encrypted export)
python main.py protect /path/to/your/godot/project --level standard --output /path/to/build/game.exe

# Default output for standard is <project>/build/game.exe
python main.py protect ./my-game --level standard

# Show version
python main.py version
```

## 🗂️ Project Structure

```text
godot-shield/
├── main.py                  # CLI entry point (Typer)
├── run_gui.py               # GUI entry point (PySide6)
├── requirements.txt
├── README.md
├── LICENSE
├── core/
│   ├── __init__.py
│   ├── protector.py         # Orchestrates the protection pipeline
│   ├── obfuscator.py        # GDScript obfuscation wrapper
│   ├── exporter.py          # Godot export wrapper
│   ├── i18n.py              # Translations and app version
│   ├── updater.py           # GitHub release checks
│   └── utils.py             # Shared helpers
├── gui/
│   ├── __init__.py
│   ├── app.py               # Main PySide6 window + themes
│   ├── widgets.py           # Log view, drop zone, folder picker
│   └── workers.py           # QThread workers
└── obfuscator/              # Cloned external repo (gitignored)
```

## 🔐 Security & Limitations

No local encryption is 100% bulletproof. As any experienced reverse engineer
knows, if the game engine needs to decrypt the `.pck` file to run, the AES-256
key must be stored somewhere inside the executable. A skilled attacker with
tools such as `gore` or memory dumpers can extract this key.

**Godot Shield is designed to:**

1. Stop casual “script kiddies” who drag-and-drop assets into a decompiler.
2. Automate the process of generating keys, obfuscating code, and exporting.
3. Keep the obfuscation mapping file out of your shipped game.

If you need military-grade protection against professional reverse engineers,
rewrite your critical logic in C++ with GDExtension or use a custom Godot
engine build with advanced packing.

## 🧰 Troubleshooting

- **“Obfuscator script not found”** — Clone the obfuscator repository into
  `obfuscator/` as described above.
- **“Godot executable not found”** — Install Godot 4.x and add it to `PATH`, or
  choose the executable under **Settings → Godot Path**.
- **“Export templates missing”** — Open the Godot editor and download export
  templates.
- **“Preset not found”** — Create a Windows Desktop preset named exactly
  `Windows Desktop`, or enter your preset name under
  **Settings → Advanced Paths → Export Preset Name**.
- **GUI freezes** — Protection runs in a background thread. If the UI becomes
  unresponsive, check the logs and report the issue.

## 📄 License

MIT License — see [LICENSE](LICENSE). Copyright (c) 2026 Godot Shield.

## 🙏 Credits

- **Obfuscation engine:** [June-Tree/Godot-Source-Code-Obfuscator](https://github.com/June-Tree/Godot-Source-Code-Obfuscator) — MIT License.
- **Engine:** [Godot Engine](https://godotengine.org) — MIT License.
- **UI Framework:** [PySide6](https://doc.qt.io/qtforpython/) — LGPL.
- **CLI Framework:** [Typer](https://typer.tiangolo.com/) + [Rich](https://rich.readthedocs.io/) — MIT License.

## 👨‍💻 Author

Created with ❤️ by **[Ibrahim Anouer](https://github.com/Asmrog)**.

⭐ If you find this tool useful, please consider giving it a star! It helps the
project grow and reach more developers.
