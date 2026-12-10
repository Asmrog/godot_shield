# 🛡️ Godot Shield

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Release](https://img.shields.io/badge/Release-v1.4.1-success.svg)](https://github.com/Asmrog/godot_shield/releases)
[![Platform](https://img.shields.io/badge/Platform-Windows-blue.svg)]()

**Automated protection for Godot games — GDScript Obfuscation + AES-256 PCK Encryption.**

Godot Shield is a modern, open-source desktop application designed to help indie developers protect their games from casual reverse engineering and asset ripping. It provides a simple one-click pipeline to obfuscate your code and encrypt your game assets.

## 🎬 Demo Video

[![Godot Shield v1.4.1 Demo](https://img.youtube.com/vi/8I9sP-__uKE/maxresdefault.jpg)](https://youtu.be/8I9sP-__uKE)

---

## ✨ Key Features (v1.4.1)

* 🦀 **Custom Rust Loader:** The exported game is wrapped by a lightweight, native Rust loader that adds advanced runtime security and decrypts the protected payload safely at launch.
* 🔐 **AES-256 Payload Encryption:** Both the exported EXE and PCK are encrypted with AES-256. The key is securely hidden inside the loader, so no separate key file is shipped.
* 🛡️ **Advanced Anti-Debugging:** Detects analysis tools at runtime and terminates the process immediately.
* 🚫 **Virtual Machine & Sandbox Detection:** Prevents the protected game from running in common analysis environments.
* 🔬 **Dynamic Instrumentation Protection:** Blocks runtime patching and hooking attempts (Anti-Frida).
* 🔒 **Encrypted Memory Strings:** Critical security strings are encrypted in the binary to prevent static analysis.
* ⚙️ **Continuous Background Integrity Monitoring:** Silently monitors the environment while the game is running.
* 🎨 **Premium UI/UX:** A sleek, developer-focused interface with drop shadows, card-based settings, Dark/Light themes, and a pulsing animated Drag & Drop zone.
* 📥 **Interactive Drag & Drop:** Drag and drop your Godot project folder directly into the app.
* ⚙️ **Custom Export Presets:** No longer limited to "Windows Desktop". You can specify custom export preset names.
* 👁️ **Custom AES-256 Encryption:** Use your own secret password to derive the encryption key, with a convenient show/hide toggle.
* 📋 **Advanced Logs:** Copy logs to clipboard or toggle auto-scroll for easier debugging.
* 🌍 **12 Languages Supported:** Fully translated UI including English, French, Italian, Spanish, Chinese, Korean, German, and four regional Arabic dialects with full RTL support.
* 💾 **Auto-Backups:** Automatically creates a safe, full backup of your project before touching any files.
* 🔄 **Auto-Updater:** Checks for new releases on startup so you never miss an update.

---

## 📦 Installation & Usage

1. Go to the **[Releases](https://github.com/Asmrog/godot_shield/releases)** page.
2. Download the latest `GodotShield_vX.X.X.zip` file.
3. Extract the ZIP file to a folder of your choice.
4. Double-click `GodotShield.exe` to launch the application.
5. **Drag & Drop** your Godot project folder into the app, choose your protection level, and click **Protect Game**.

### ⚠️ Requirements for "Standard" Export
To export an encrypted `.exe` file, you must have:
* **Godot 4.x** installed.
* **Export Templates** downloaded in the Godot Editor.
* The exact **Export Preset Name** (usually "Windows Desktop") configured in your Godot project.

---

## ⚠️ The Honest Truth (Disclaimer)

No local software encryption is 100% bulletproof. If the game engine can read the code to run it, a skilled reverse engineer can ultimately extract it.

**Godot Shield is designed to make reverse engineering time-consuming, frustrating, and economically unviable for casual attackers.** It does not require you to rewrite your entire game in C++ to benefit from this raised barrier.

---

## 👨‍💻 Author & License

Created with ❤️ by **[Ibrahim Anouer](https://github.com/Asmrog)**.

This project is licensed under the **MIT License**. See the [LICENSE](LICENSE) file for details.

### 🙏 Credits
* **Obfuscation Engine:** [June-Tree/Godot-Source-Code-Obfuscator](https://github.com/June-Tree/Godot-Source-Code-Obfuscator)
* **UI Framework:** PySide6
