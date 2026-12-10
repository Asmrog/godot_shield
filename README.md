# Godot Shield

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Release](https://img.shields.io/badge/Release-v1.4.1-success.svg)](https://github.com/Asmrog/godot_shield/releases)
[![Platform](https://img.shields.io/badge/Platform-Windows-blue.svg)]()

**Automated protection for Godot games: GDScript Obfuscation + AES-256 Payload Encryption + Custom Rust Loader.**

Godot Shield is a modern, open-source desktop application designed to help indie developers protect their games from casual reverse engineering and asset ripping. It provides a simple one-click pipeline to obfuscate your code and encrypt your game assets.

## 🎬 Demo Video

[![Godot Shield v1.4.0 Demo](https://img.youtube.com/vi/8I9sP-__uKE/maxresdefault.jpg)](https://youtu.be/8I9sP-__uKE)

## Screenshots

![Godot Shield Interface](Homescreen.png)
![Splash screen](splashscreen.png)

---

## Key Features (v1.4.1)

* **Custom Rust Loader:** The exported game is wrapped by a small native loader that adds anti-debug checks and decrypts the protected payload in a hidden temporary directory at launch time.
* **AES-256 Payload Encryption:** Both the exported EXE and PCK are encrypted with AES-256-GCM using a key derived from your custom password. The key is embedded directly into the loader executable as a 32-byte EOF trailer, so no separate key file is shipped.
* **Anti-Debug Protection:** The loader uses `IsDebuggerPresent()` and `CheckRemoteDebuggerPresent()` and refuses to run while a debugger is attached.
* **Premium UI/UX:** A sleek, developer-focused interface with drop shadows, card-based settings, Dark/Light themes, and a pulsing animated Drag & Drop zone.
* **Interactive Drag & Drop:** Drag and drop your Godot project folder directly into the app. The UI provides smooth visual feedback and a green checkmark upon successful load.
* **Custom Export Presets:** No longer limited to "Windows Desktop". You can specify custom export preset names (e.g., Linux, Web, Android) in the Settings.
* **Custom AES-256 Encryption:** Use your own secret password to derive the encryption key, with a convenient show/hide eye toggle.
* **Advanced Logs:** Copy logs to clipboard or toggle auto-scroll for easier debugging.
* **12 Languages Supported:** Fully translated UI including English, French, Italian, Spanish, Chinese, Korean, German, and four regional Arabic dialects (Moroccan, Egyptian, Saudi, Iraqi) with full RTL support.
* **Auto-Backups:** Automatically creates a safe, full backup of your project before touching any files.
* **Auto-Updater:** Checks for new releases on startup so you never miss an update.

---

## Installation & Usage

1. Go to the **[Releases](https://github.com/Asmrog/godot_shield/releases)** page.
2. Download the latest `GodotShield_vX.X.X.zip` file.
3. Extract the ZIP file to a folder of your choice.
4. Double-click `GodotShield.exe` to launch the application.
5. **Drag & Drop** your Godot project folder into the app, choose your protection level, and click **Protect Game**.

*(Note: The `obfuscator` folder must remain in the same directory as `GodotShield.exe` for the tool to work).*

### Requirements for "Standard" Export

To export an encrypted `.exe` file, you must have:

* **Godot 4.x** installed.
* **Export Templates** downloaded in the Godot Editor.
* The exact **Export Preset Name** (usually "Windows Desktop") configured in your Godot project.

### Building the Rust Loader

The prebuilt loader is read from `rust_loader/target/release/GodotShieldLoader.exe`. If it is missing, build it once with:

```powershell
cd rust_loader
cargo build --release
```

The export pipeline then:

1. Encrypts the exported `game.exe` and `game.pck` as `encrypted_game.bin` and `encrypted_pck.bin`.
2. Copies the original game's icon from `game.exe` into `GodotShieldLoader.exe` so the protected executable looks identical in Explorer and the taskbar.
3. Appends the 32-byte AES-256 key to the end of the icon-updated loader.
4. Installs that loader as the game executable (keeping the original game name) with the embedded key trailer.
5. Removes the unencrypted EXE and PCK from the output folder.

---

## The Honest Truth (Disclaimer)

No local software encryption is 100% bulletproof. If the game engine can read the code to run it, a skilled reverse engineer can extract it. **Godot Shield is designed to stop 95% of casual asset rippers**, raising the barrier significantly without requiring you to rewrite your entire game in C++.

---

## Author & License

Created with care by **[Ibrahim Anouer](https://github.com/Asmrog)**.

This project is licensed under the **MIT License**. See the [LICENSE](LICENSE) file for details.

### Credits

* **Obfuscation Engine:** [June-Tree/Godot-Source-Code-Obfuscator](https://github.com/June-Tree/Godot-Source-Code-Obfuscator)
* **UI Framework:** PySide6
