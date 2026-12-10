"""
Godot export wrapper with AES-256-GCM payload protection.

This module handles exporting a Godot project to an encrypted Windows build
using the Godot headless export functionality and the
GODOT_SCRIPT_ENCRYPTION_KEY environment variable. After export, the generated
executable and PCK are encrypted for the bundled Rust loader, which decrypts
them in memory/temporary storage at launch time. The AES key is appended to the
loader executable as a 32-byte EOF trailer, so no separate key file ships with
the game.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .i18n import get_text
from .utils import ensure_output_dir, find_godot_executable


_LOADER_EXE_NAME = "GodotShieldLoader.exe"
_ENCRYPTED_GAME_NAME = "encrypted_game.bin"
_ENCRYPTED_PCK_NAME = "encrypted_pck.bin"
_GCM_NONCE_SIZE = 12
_RT_ICON = 3
_RT_GROUP_ICON = 14
_GRPICONDIR_ENTRY_SIZE = 14
_SPLASH_SCENE_NAME = "splash.tscn"
_SPLASH_SCRIPT_NAME = "splash.gd"
_SPLASH_MAIN_SCENE = "res://splash.tscn"
_SPLASH_DEFAULT_TARGET = "res://main.tscn"
_SPLASH_TEXT = "Protected by Godot Shield v1.4.1"
_SPLASH_SCENE_TEMPLATE = (
    "[gd_scene load_steps=2 format=3]\n\n"
    '[ext_resource type="Script" path="res://splash.gd" id="1_splash"]\n\n'
    '[node name="Splash" type="Control"]\n'
    "layout_mode = 3\n"
    "anchors_preset = 15\n"
    "anchor_right = 1.0\n"
    "anchor_bottom = 1.0\n"
    "grow_horizontal = 2\n"
    "grow_vertical = 2\n"
    'script = ExtResource("1_splash")\n'
)


@dataclass
class ExportResult:
    """Outcome of an export attempt.

    ``bool(result)`` mirrors ``result.success`` so existing ``if export_game(...)``
    call sites keep working, while callers that care about the details can read
    ``error_message`` / ``error_key``.
    """

    success: bool
    error_message: Optional[str] = None
    error_key: Optional[str] = None
    stderr: str = ""

    def __bool__(self) -> bool:
        return self.success


@dataclass
class _SplashBackup:
    """State needed to restore a project after the temporary splash injection."""

    project_file: Path
    original_bytes: bytes
    splash_scene: Path
    splash_script: Path


def _log(logger: Callable[[str, str], None], message: str, severity: str) -> None:
    try:
        logger(message, severity)
    except Exception:
        pass


def _failure(error_key: str, detail: str = "", stderr: str = "") -> ExportResult:
    """Build a user-friendly failure result, keeping the raw Godot output."""
    message = get_text("en", error_key)
    detail = (detail or "").strip()
    if detail and detail.lower() not in message.lower():
        message = f"{message}\nGodot said: {detail}"
    return ExportResult(
        success=False,
        error_message=message,
        error_key=error_key,
        stderr=stderr or detail,
    )


def _classify_failure(output: str) -> str:
    """Map Godot's stderr/stdout onto the most helpful i18n error message."""
    text = (output or "").lower()
    if "permission denied" in text or "access is denied" in text:
        return "export_error_output_path"
    if "template" in text or "preset" in text:
        return "export_error_templates"
    # Godot's generic export failure is almost always templates/preset related.
    return "export_error_templates"


def _loader_failure(detail: str) -> ExportResult:
    """Build a failure result for payload wrapping / loader staging."""
    message = f"Rust Loader protection failed: {detail}"
    return ExportResult(
        success=False,
        error_message=message,
        error_key="export_error_unexpected",
        stderr=detail,
    )


def _find_loader_executable() -> Optional[Path]:
    """Locate the prebuilt GodotShieldLoader.exe.

    Search order:
    1. The directory of the running Godot Shield application (``sys.executable``
       when frozen, otherwise the project root that contains ``__file__``).
    2. Inside the PyInstaller bundle (``sys._MEIPASS``) when frozen.
    3. The Rust release build under ``rust_loader/target/release``.

    ``GODOT_SHIELD_LOADER`` can still override the search for CI and custom
    installs.
    """
    override = os.environ.get("GODOT_SHIELD_LOADER", "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate.resolve()

    frozen = getattr(sys, "frozen", False)
    if frozen:
        application_dir = Path(sys.executable).resolve().parent
    else:
        application_dir = Path(__file__).resolve().parent.parent

    candidates = [application_dir / _LOADER_EXE_NAME]

    if frozen:
        bundle_root = getattr(sys, "_MEIPASS", "")
        if bundle_root:
            candidates.append(Path(bundle_root) / _LOADER_EXE_NAME)

    candidates.append(
        application_dir / "rust_loader" / "target" / "release" / _LOADER_EXE_NAME
    )

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def _parse_aes_key(encryption_key: str) -> bytes:
    """Convert the hex key produced by core.utils into 32 raw AES bytes."""
    key = (encryption_key or "").strip()
    try:
        raw = bytes.fromhex(key)
    except ValueError as exc:
        raise ValueError("encryption key is not valid hexadecimal") from exc
    if len(raw) != 32:
        raise ValueError(
            f"encryption key must be 32 bytes (64 hex characters), got {len(raw)}"
        )
    return raw


def _write_atomic(path: Path, data: bytes) -> None:
    """Write bytes through a sibling temp file so partial files never ship."""
    temp_path = path.with_name(f".{path.name}.tmp")
    try:
        temp_path.write_bytes(data)
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _encrypt_payload(data: bytes, key: bytes) -> bytes:
    """Encrypt bytes as nonce (12) || ciphertext || GCM tag (16)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(_GCM_NONCE_SIZE)
    return nonce + AESGCM(key).encrypt(nonce, data, None)


@dataclass
class _IconResources:
    """The primary icon group extracted from a Windows PE resource section."""

    group_id: int
    group_data: bytes
    icons: list[tuple[int, bytes]]

    def group_entries(self) -> dict[int, tuple[int, int, int, int, int]]:
        """Map RT_ICON ids to (width, height, colors, planes, bit_count)."""
        entries: dict[int, tuple[int, int, int, int, int]] = {}
        if len(self.group_data) < 6:
            return entries
        count = struct.unpack_from("<H", self.group_data, 4)[0]
        for index in range(count):
            offset = 6 + index * _GRPICONDIR_ENTRY_SIZE
            if offset + _GRPICONDIR_ENTRY_SIZE > len(self.group_data):
                break
            (
                width,
                height,
                colors,
                _reserved,
                planes,
                bit_count,
                _size,
                member_id,
            ) = struct.unpack_from("<BBBBHHIH", self.group_data, offset)
            entries[member_id] = (width, height, colors, planes, bit_count)
        return entries

    def to_ico(self) -> bytes:
        """Build a standalone .ico file for the rcedit fallback."""
        entries = self.group_entries()
        count = len(self.icons)
        header = struct.pack("<HHH", 0, 1, count)
        directory = bytearray()
        images = bytearray()
        image_offset = 6 + 16 * count
        for member_id, data in self.icons:
            width, height, colors, planes, bit_count = entries.get(
                member_id, (0, 0, 0, 1, 32)
            )
            directory += struct.pack(
                "<BBBBHHII",
                width,
                height,
                colors,
                0,
                planes,
                bit_count,
                len(data),
                image_offset,
            )
            images += data
            image_offset += len(data)
        return bytes(header) + bytes(directory) + bytes(images)


def _group_member_ids(group_data: bytes) -> list[int]:
    """Return the RT_ICON ids referenced by a GRPICONDIR blob."""
    if len(group_data) < 6:
        return []
    count = struct.unpack_from("<H", group_data, 4)[0]
    members: list[int] = []
    for index in range(count):
        offset = 6 + index * _GRPICONDIR_ENTRY_SIZE
        if offset + _GRPICONDIR_ENTRY_SIZE > len(group_data):
            break
        members.append(struct.unpack_from("<H", group_data, offset + 12)[0])
    return members


def _read_icon_resources(exe_path: Path) -> Optional[_IconResources]:
    """Extract the first RT_GROUP_ICON and its images with pefile."""
    try:
        import pefile
    except ImportError:
        return None

    pe = None
    try:
        pe = pefile.PE(str(exe_path), fast_load=True)
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
        )
        resources = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
        if resources is None:
            return None

        icon_images: dict[int, bytes] = {}
        group: Optional[tuple[int, bytes]] = None
        for type_entry in resources.entries:
            if type_entry.id not in (_RT_ICON, _RT_GROUP_ICON):
                continue
            if not getattr(type_entry, "directory", None):
                continue
            for name_entry in type_entry.directory.entries:
                if not getattr(name_entry, "directory", None):
                    continue
                for lang_entry in name_entry.directory.entries:
                    leaf = getattr(lang_entry, "data", None)
                    if leaf is None:
                        continue
                    raw = pe.get_data(leaf.struct.OffsetToData, leaf.struct.Size)
                    if type_entry.id == _RT_ICON:
                        if isinstance(name_entry.id, int):
                            icon_images.setdefault(name_entry.id, raw)
                    elif group is None:
                        # Icon groups are frequently stored under a string name;
                        # the group's resource name is not needed for rendering,
                        # so fall back to id 1 when it is not numeric.
                        group_id = (
                            name_entry.id
                            if isinstance(name_entry.id, int)
                            else 1
                        )
                        group = (group_id, raw)

        if group is None or not icon_images:
            return None
        referenced = [
            (member_id, icon_images[member_id])
            for member_id in _group_member_ids(group[1])
            if member_id in icon_images
        ]
        if not referenced:
            return None
        return _IconResources(
            group_id=group[0], group_data=group[1], icons=referenced
        )
    except Exception:
        return None
    finally:
        if pe is not None:
            try:
                pe.close()
            except Exception:
                pass


def _icon_resource_keys(exe_path: Path) -> list[tuple[int, int, int]]:
    """List (type, name, language) for icon resources in a PE file."""
    try:
        import pefile
    except ImportError:
        return []

    pe = None
    keys: list[tuple[int, int, int]] = []
    try:
        pe = pefile.PE(str(exe_path), fast_load=True)
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
        )
        resources = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
        if resources is None:
            return []
        for type_entry in resources.entries:
            if type_entry.id not in (_RT_ICON, _RT_GROUP_ICON):
                continue
            if not getattr(type_entry, "directory", None):
                continue
            for name_entry in type_entry.directory.entries:
                if not isinstance(name_entry.id, int):
                    continue
                if not getattr(name_entry, "directory", None):
                    continue
                for lang_entry in name_entry.directory.entries:
                    if isinstance(lang_entry.id, int):
                        keys.append((type_entry.id, name_entry.id, lang_entry.id))
        return keys
    except Exception:
        return []
    finally:
        if pe is not None:
            try:
                pe.close()
            except Exception:
                pass


def _write_icon_with_win32(target: Path, icon: _IconResources) -> bool:
    """Replace the icon resources of ``target`` using the Windows PE API."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return False

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
        kernel32.BeginUpdateResourceW.restype = wintypes.HANDLE
        kernel32.UpdateResourceW.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.WORD,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        kernel32.UpdateResourceW.restype = wintypes.BOOL
        kernel32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
        kernel32.EndUpdateResourceW.restype = wintypes.BOOL
    except Exception:
        return False

    # Read existing icon keys before the update handle locks the file.
    existing_keys = _icon_resource_keys(target)

    handle = kernel32.BeginUpdateResourceW(str(target), False)
    if not handle:
        return False

    success = True
    # Remove any icon resources the loader shipped with so only one group wins.
    for type_id, name_id, lang_id in existing_keys:
        if not kernel32.UpdateResourceW(
            handle,
            ctypes.c_void_p(type_id),
            ctypes.c_void_p(name_id),
            lang_id,
            None,
            0,
        ):
            success = False

    if success:
        success = bool(
            kernel32.UpdateResourceW(
                handle,
                ctypes.c_void_p(_RT_GROUP_ICON),
                ctypes.c_void_p(icon.group_id),
                0,
                ctypes.c_char_p(icon.group_data),
                len(icon.group_data),
            )
        )
    if success:
        for member_id, raw in icon.icons:
            if not kernel32.UpdateResourceW(
                handle,
                ctypes.c_void_p(_RT_ICON),
                ctypes.c_void_p(member_id),
                0,
                ctypes.c_char_p(raw),
                len(raw),
            ):
                success = False
                break

    if not kernel32.EndUpdateResourceW(handle, not success):
        return False
    return success


def _find_rcedit() -> Optional[Path]:
    """Locate a bundled or PATH-provided rcedit executable."""
    override = os.environ.get("GODOT_SHIELD_RCEDIT", "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate.resolve()

    source_root = Path(__file__).resolve().parent.parent
    app_root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else source_root
    )
    for directory in (source_root / "tools", source_root, app_root, Path.cwd()):
        for name in ("rcedit-x64.exe", "rcedit.exe"):
            candidate = directory / name
            if candidate.is_file():
                return candidate.resolve()

    for name in ("rcedit-x64", "rcedit"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    return None


def _apply_icon_with_rcedit(target: Path, icon: _IconResources) -> bool:
    """Fallback icon replacement through rcedit when it is available."""
    rcedit = _find_rcedit()
    if rcedit is None:
        return False

    try:
        with tempfile.TemporaryDirectory(prefix="gs-icon-") as tmp:
            ico_path = Path(tmp) / "game.ico"
            ico_path.write_bytes(icon.to_ico())
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = subprocess.run(
                [str(rcedit), str(target), "--set-icon", str(ico_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                creationflags=creationflags,
                check=False,
            )
            return result.returncode == 0
    except Exception:
        return False


def _transfer_game_icon(
    loader_data: bytes,
    source_exe: Path,
    logger: Callable[[str, str], None],
) -> bytes:
    """Copy the exported game's icon into the loader before the key trailer.

    Icon transfer is cosmetic, so any failure is logged and the pristine
    loader bytes are returned instead of aborting the protected export.
    """
    icon = _read_icon_resources(source_exe)
    if icon is None:
        _log(
            logger,
            "Could not read an icon from the exported game; keeping the loader icon.",
            "warning",
        )
        return loader_data

    try:
        with tempfile.TemporaryDirectory(prefix="gs-icon-") as tmp:
            target = Path(tmp) / "loader.exe"
            target.write_bytes(loader_data)

            if _write_icon_with_win32(target, icon) and _read_icon_resources(target):
                _log(
                    logger,
                    "Successfully transferred game icon to the Rust Loader.",
                    "success",
                )
                return target.read_bytes()

            # Reset the scratch copy before the external fallback.
            target.write_bytes(loader_data)
            if _apply_icon_with_rcedit(target, icon) and _read_icon_resources(target):
                _log(
                    logger,
                    "Successfully transferred game icon to the Rust Loader.",
                    "success",
                )
                return target.read_bytes()
    except OSError as exc:
        _log(
            logger,
            f"Could not transfer the game icon to the loader: {exc}",
            "warning",
        )
        return loader_data

    _log(
        logger,
        "Could not transfer the game icon to the Rust Loader; "
        "continuing with the loader icon.",
        "warning",
    )
    return loader_data


def _stage_rust_loader(
    output_exe: Path,
    pck_path: Path,
    encryption_key: str,
    logger: Callable[[str, str], None],
) -> ExportResult:
    """Encrypt the payload, transfer the game icon, and embed the loader key."""
    loader_path = _find_loader_executable()
    if loader_path is None:
        detail = (
            "GodotShieldLoader.exe not found. Please ensure it is in the same "
            "folder as GodotShield.exe."
        )
        _log(logger, detail, "error")
        return _loader_failure(detail)

    try:
        loader_data = loader_path.read_bytes()
    except OSError as exc:
        detail = f"Could not read the Rust Loader executable: {exc}"
        _log(logger, detail, "error")
        return _loader_failure(detail)

    if not pck_path.is_file():
        detail = (
            f"Godot did not create the expected PCK file: {pck_path}. "
            "The Rust Loader needs both the EXE and PCK to protect the game."
        )
        _log(logger, detail, "error")
        return _loader_failure(detail)

    try:
        key = _parse_aes_key(encryption_key)
    except ValueError as exc:
        _log(logger, f"Invalid AES key: {exc}", "error")
        return _loader_failure(str(exc))

    try:
        exe_data = output_exe.read_bytes()
        pck_data = pck_path.read_bytes()
    except OSError as exc:
        detail = f"Could not read the exported game files: {exc}"
        _log(logger, detail, "error")
        return _loader_failure(detail)

    try:
        encrypted_exe = _encrypt_payload(exe_data, key)
        encrypted_pck = _encrypt_payload(pck_data, key)
    except ImportError:
        detail = (
            "The 'cryptography' package is required for Rust Loader protection. "
            "Install dependencies with 'pip install -r requirements.txt'."
        )
        _log(logger, detail, "error")
        return _loader_failure(detail)
    except Exception as exc:
        detail = f"Could not encrypt the exported game files: {exc}"
        _log(logger, detail, "error")
        return _loader_failure(detail)

    # Copy the original game's icon into the loader before appending the key.
    # This keeps the protected executable visually identical in Explorer and
    # the taskbar instead of showing the default Rust icon.
    loader_data = _transfer_game_icon(loader_data, output_exe, logger)

    output_dir = output_exe.parent

    try:
        _write_atomic(output_dir / _ENCRYPTED_GAME_NAME, encrypted_exe)
        _write_atomic(output_dir / _ENCRYPTED_PCK_NAME, encrypted_pck)
        # Append the raw AES-256 key to the loader itself (32-byte EOF trailer)
        # and install the result under the game's original executable name.
        _write_atomic(output_exe, loader_data + key)
    except OSError as exc:
        detail = f"Could not stage the Rust Loader files: {exc}"
        _log(logger, detail, "error")
        return _loader_failure(detail)

    # The original PCK must never ship unencrypted.
    try:
        pck_path.unlink()
    except OSError as exc:
        detail = (
            f"Encrypted files were written, but the unencrypted PCK could not "
            f"be removed: {pck_path} ({exc})"
        )
        _log(logger, detail, "error")
        return _loader_failure(detail)

    _log(
        logger,
        f"Rust Loader installed: {loader_path.name} -> {output_exe.name}",
        "success",
    )
    _log(
        logger,
        "Game EXE and PCK encrypted with AES-256-GCM; unencrypted files removed.",
        "success",
    )
    _log(
        logger,
        "AES-256 key embedded in the loader executable (32-byte EOF trailer).",
        "info",
    )
    return ExportResult(success=True)


def _read_project_main_scene(project_text: str) -> str:
    """Return the project's configured main scene (falling back to main.tscn)."""
    for line in project_text.splitlines():
        stripped = line.strip()
        for prefix in ("application/run/main_scene", "run/main_scene"):
            if stripped.startswith(prefix) and "=" in stripped:
                value = stripped.split("=", 1)[1].strip()
                if "#" in value:
                    value = value.split("#", 1)[0].strip()
                value = value.strip('"')
                if value:
                    return value
    return _SPLASH_DEFAULT_TARGET


def _with_splash_main_scene(project_text: str) -> str:
    """Point application/run/main_scene at res://splash.tscn for the export."""
    lines = project_text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("application/run/main_scene"):
            lines[index] = f'application/run/main_scene="{_SPLASH_MAIN_SCENE}"'
            return "\n".join(lines) + "\n"
        if stripped.startswith("run/main_scene"):
            lines[index] = f'run/main_scene="{_SPLASH_MAIN_SCENE}"'
            return "\n".join(lines) + "\n"

    # No main scene was configured: add one so the splash still runs first.
    for index, line in enumerate(lines):
        if line.strip() == "[application]":
            lines.insert(index + 1, f'run/main_scene="{_SPLASH_MAIN_SCENE}"')
            return "\n".join(lines) + "\n"
    lines.extend(["", "[application]", f'run/main_scene="{_SPLASH_MAIN_SCENE}"'])
    return "\n".join(lines) + "\n"


def _splash_script(target_scene: str) -> str:
    """Build the temporary GDScript shown before the real game scene loads."""
    escaped = target_scene.replace("\\", "\\\\").replace('"', '\\"')
    return f'''extends Control

const MIN_DISPLAY_SECONDS := 2.0
const MAIN_SCENE := "{escaped}"

func _ready() -> void:
    var background := ColorRect.new()
    background.color = Color(0, 0, 0, 1)
    add_child(background)
    background.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    background.mouse_filter = Control.MOUSE_FILTER_IGNORE

    var label := Label.new()
    label.text = "{_SPLASH_TEXT}"
    label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
    label.add_theme_color_override("font_color", Color(1, 1, 1, 1))
    label.add_theme_font_size_override("font_size", 28)
    add_child(label)
    label.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    label.mouse_filter = Control.MOUSE_FILTER_IGNORE

    await get_tree().create_timer(MIN_DISPLAY_SECONDS).timeout
    get_tree().change_scene_to_file(MAIN_SCENE)
'''


def _install_splash_scene(
    project_path: Path,
    logger: Callable[[str, str], None],
) -> Optional[_SplashBackup]:
    """Inject a temporary splash scene and point project.godot at it.

    Failures are non-fatal: the export continues without the splash and the
    original project.godot is left untouched.
    """
    project_file = project_path / "project.godot"
    scene_file = project_path / _SPLASH_SCENE_NAME
    script_file = project_path / _SPLASH_SCRIPT_NAME

    try:
        original_bytes = project_file.read_bytes()
    except OSError as exc:
        _log(
            logger,
            f"Could not read project.godot for splash injection: {exc}",
            "warning",
        )
        return None

    project_text = original_bytes.decode("utf-8", errors="replace")
    target_scene = _read_project_main_scene(project_text)

    try:
        script_file.write_text(_splash_script(target_scene), encoding="utf-8")
        scene_file.write_text(_SPLASH_SCENE_TEMPLATE, encoding="utf-8")
        project_file.write_text(
            _with_splash_main_scene(project_text), encoding="utf-8"
        )
    except OSError as exc:
        _log(
            logger,
            f"Could not inject the protected splash screen: {exc}",
            "warning",
        )
        for path in (scene_file, script_file):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            project_file.write_bytes(original_bytes)
        except OSError:
            pass
        return None

    _log(
        logger,
        f"Injected protected splash screen (2s) before {target_scene}.",
        "info",
    )
    return _SplashBackup(
        project_file=project_file,
        original_bytes=original_bytes,
        splash_scene=scene_file,
        splash_script=script_file,
    )


def _restore_splash_scene(
    backup: Optional[_SplashBackup],
    logger: Callable[[str, str], None],
) -> None:
    """Restore the original project.godot and remove the injected files."""
    if backup is None:
        return
    try:
        backup.project_file.write_bytes(backup.original_bytes)
    except OSError as exc:
        _log(logger, f"Could not restore project.godot: {exc}", "warning")
    for path in (backup.splash_scene, backup.splash_script):
        try:
            path.unlink()
        except OSError:
            pass


def export_game(
    project_path: Path,
    output_exe: Path,
    encryption_key: str,
    logger: Callable[[str, str], None],
    godot_path: Optional[str] = None,
    export_preset: Optional[str] = None,
) -> ExportResult:
    """
    Export the Godot project with AES-256 PCK encryption.

    Uses the Godot executable in headless mode to perform a release export
    for the configured preset (defaulting to "Windows Desktop"). The
    encryption key is passed via environment variable
    GODOT_SCRIPT_ENCRYPTION_KEY.

    On success the exported EXE/PCK are encrypted with AES-256-GCM and the EXE
    is replaced by the prebuilt Rust Loader with the key embedded as a 32-byte
    EOF trailer. The loader decrypts the payload at runtime.

    Args:
        project_path: Path to the Godot project root.
        output_exe: Desired output .exe path (e.g., build/game.exe).
        encryption_key: 64-char hex string for AES-256 encryption.
        logger: Callback accepting (message, severity).
        godot_path: Optional custom Godot executable path from Settings.
                    Empty or invalid values fall back to the system PATH.
        export_preset: Optional Godot export preset name. Empty values fall
                       back to "Windows Desktop".

    Returns:
        ExportResult. Truthy on success; on failure ``error_message`` holds a
        clear, user-friendly explanation (including Godot's stderr details).
    """
    try:
        project_path = Path(project_path).resolve()
        output_exe = Path(output_exe).resolve()
    except Exception as exc:
        return _failure("export_error_output_path", str(exc))

    if output_exe.is_dir():
        return _failure(
            "export_error_output_path", f"Output path is a directory: {output_exe}"
        )

    # Step 1: Locate Godot executable. A valid custom path wins; an invalid or
    # empty one makes find_godot_executable() fall back to the system PATH.
    godot_exe = find_godot_executable(godot_path)
    if godot_exe is None:
        detail = (
            f"Custom Godot path is invalid: {godot_path}. "
            if godot_path
            else ""
        ) + "No 'godot' or 'godot4' executable found on PATH."
        _log(logger, detail, "error")
        return _failure("export_error_godot_missing", detail)

    _log(logger, f"Found Godot executable: {godot_exe}", "info")

    # Step 2: Ensure output directory exists
    try:
        ensure_output_dir(output_exe)
        _log(logger, f"Output directory ensured: {output_exe.parent}", "info")
    except OSError as ose:
        return _failure("export_error_output_path", str(ose))

    # Step 3: Prepare environment with encryption key
    env = os.environ.copy()
    env["GODOT_SCRIPT_ENCRYPTION_KEY"] = encryption_key
    _log(logger, "Encryption key injected into environment (AES-256).", "info")
    # Do not log the actual key for security

    # Step 4: Build export command. An empty preset keeps the original default.
    preset = (export_preset or "").strip() or "Windows Desktop"
    cmd = [
        str(godot_exe),
        "--headless",
        "--path",
        str(project_path),
        "--export-release",
        preset,
        str(output_exe),
    ]

    _log(logger, f"Running export command: {' '.join(cmd)}", "info")
    _log(logger, f"Export preset: '{preset}' -> {output_exe}", "info")

    # Step 5: Inject the protected splash scene, then execute the export. The
    # original project.godot is restored as soon as Godot exits (success,
    # failure or timeout) so the source project is never left modified.
    splash_backup = _install_splash_scene(project_path, logger)
    try:
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=str(project_path),
                bufsize=1,
            )
        except (FileNotFoundError, PermissionError, OSError) as exc:
            return _failure("export_error_launch", str(exc))

        try:
            stdout, stderr = process.communicate(timeout=600)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
                process.communicate()
            except Exception:
                pass
            return _failure("export_error_timeout", "Exceeded the 600 second limit.")
    finally:
        _restore_splash_scene(splash_backup, logger)

    stdout = stdout or ""
    stderr = stderr or ""

    # Step 6: Stream logs (Godot writes progress to stderr as well as stdout).
    for stream in (stdout, stderr):
        for line in stream.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            severity = (
                "error" if "error" in stripped.lower()
                else "warning" if "warning" in stripped.lower()
                else "info"
            )
            _log(logger, stripped, severity)

    # Step 7: Validate the result.
    if process.returncode != 0:
        detail = stderr.strip() or stdout.strip() or f"exit code {process.returncode}"
        _log(logger, f"Godot export failed with exit code {process.returncode}.", "error")
        return _failure(_classify_failure(f"{stdout}\n{stderr}"), detail, stderr)

    if not output_exe.exists():
        detail = f"Export command finished but output file not found: {output_exe}"
        _log(logger, detail, "error")
        return _failure("export_error_output_path", detail, stderr)

    # Success: report file size, then wrap the payload for the Rust Loader.
    pck_path = output_exe.with_suffix(".pck")
    try:
        from .utils import format_size

        size_str = format_size(output_exe.stat().st_size)
        _log(logger, f"Export successful: {output_exe} ({size_str})", "success")
        if pck_path.exists():
            pck_size = format_size(pck_path.stat().st_size)
            _log(logger, f"PCK file created: {pck_path} ({pck_size})", "info")
    except Exception:
        _log(logger, f"Export successful: {output_exe}", "success")

    _log(logger, "Applying Rust Loader protection (AES-256-GCM)...", "info")
    loader_result = _stage_rust_loader(
        output_exe,
        pck_path,
        encryption_key,
        logger,
    )
    if not loader_result.success:
        return loader_result

    return ExportResult(success=True)
