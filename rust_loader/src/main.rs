//! Godot Shield Loader
//!
//! Small launcher that protects an exported Godot build:
//!   1. Refuses to run when a debugger is attached.
//!   2. Decrypts the AES-256-GCM encrypted game executable and PCK into a
//!      temporary directory.
//!   3. Runs the game from that directory and removes the temporary files
//!      as soon as the game exits.
//!
//! The AES key is resolved in this order:
//!   * the 32-byte key embedded at the end of this executable (EOF trailer)
//!   * `--key <hex-or-base64>` on the command line
//!   * the `GODOT_SHIELD_KEY` environment variable
//!   * the `GODOT_SHIELD_KEY` value embedded at compile time
#![windows_subsystem = "windows"]

use std::env;
use std::ffi::OsStr;
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::os::windows::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitStatus};
use std::ptr;

use aes_gcm::aead::{Aead, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as BASE64;
use winapi::shared::minwindef::BOOL;
use winapi::um::debugapi::{CheckRemoteDebuggerPresent, IsDebuggerPresent};
use winapi::um::fileapi::SetFileAttributesW;
use winapi::um::processthreadsapi::GetCurrentProcess;
use winapi::um::winnt::FILE_ATTRIBUTE_HIDDEN;
use winapi::um::winuser::{MB_ICONERROR, MB_OK, MessageBoxW};

const WINDOW_TITLE: &str = "Godot Shield";
const VIOLATION_MESSAGE: &str = "Security Violation Detected";
const GAME_FILE: &str = "encrypted_game.bin";
const PCK_FILE: &str = "encrypted_pck.bin";
const TEMP_EXE: &str = "game.exe";
const TEMP_PCK: &str = "game.pck";
const EMBEDDED_KEY: Option<&str> = option_env!("GODOT_SHIELD_KEY");

type LoaderResult<T> = Result<T, String>;

fn main() {
    if debugger_attached() {
        show_message(VIOLATION_MESSAGE, MB_ICONERROR);
        std::process::exit(1);
    }

    if let Err(error) = run() {
        show_message(&error, MB_ICONERROR);
        std::process::exit(1);
    }
}

fn run() -> LoaderResult<()> {
    let loader_dir = loader_directory()?;
    let game_args = game_arguments();

    let key = resolve_key()?;
    let encrypted_game = loader_dir.join(GAME_FILE);
    let encrypted_pck = loader_dir.join(PCK_FILE);

    require_file(&encrypted_game)?;
    require_file(&encrypted_pck)?;

    let temp_dir = tempfile::tempdir()
        .map_err(|error| format!("Could not create a temporary directory:\n{error}"))?;
    hide_directory(temp_dir.path());

    let game_exe = temp_dir.path().join(TEMP_EXE);
    let game_pck = temp_dir.path().join(TEMP_PCK);

    decrypt_file(&encrypted_game, &game_exe, &key)?;
    decrypt_file(&encrypted_pck, &game_pck, &key)?;

    let status = launch_game(&game_exe, temp_dir.path(), &game_args)?;

    // Remove the decrypted files as soon as the game exits. A short retry loop
    // covers Windows briefly keeping handles open after process termination.
    remove_directory(temp_dir.path());
    drop(temp_dir);

    std::process::exit(status.code().unwrap_or(0));
}

fn remove_directory(path: &Path) {
    for attempt in 0..5 {
        match fs::remove_dir_all(path) {
            Ok(()) => return,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return,
            Err(_) if attempt < 4 => {
                std::thread::sleep(std::time::Duration::from_millis(100 * (attempt + 1)));
            }
            Err(_) => return,
        }
    }
}

fn debugger_attached() -> bool {
    unsafe {
        if IsDebuggerPresent() != 0 {
            return true;
        }

        let mut remote_debugger: BOOL = 0;
        if CheckRemoteDebuggerPresent(GetCurrentProcess(), &mut remote_debugger) != 0
            && remote_debugger != 0
        {
            return true;
        }
    }

    false
}

fn show_message(message: &str, icon: u32) {
    let message = wide(message);
    let title = wide(WINDOW_TITLE);
    unsafe {
        MessageBoxW(
            ptr::null_mut(),
            message.as_ptr(),
            title.as_ptr(),
            MB_OK | icon,
        );
    }
}

fn wide(text: &str) -> Vec<u16> {
    OsStr::new(text).encode_wide().chain(Some(0)).collect()
}

fn loader_directory() -> LoaderResult<PathBuf> {
    let exe = env::current_exe()
        .map_err(|error| format!("Could not locate the loader executable:\n{error}"))?;
    exe.parent()
        .map(Path::to_path_buf)
        .ok_or_else(|| "Could not determine the loader directory.".to_string())
}

fn game_arguments() -> Vec<std::ffi::OsString> {
    let mut args = env::args_os().skip(1).peekable();
    let mut forwarded = Vec::new();

    while let Some(arg) = args.next() {
        let text = arg.to_string_lossy();
        if text == "--key" {
            // Consume the loader-only value.
            let _ = args.next();
        } else if text.starts_with("--key=") {
            // Loader-only flag, do not forward it to the game.
        } else {
            forwarded.push(arg);
        }
    }

    forwarded
}

fn get_embedded_key() -> Vec<u8> {
    let exe = match env::current_exe() {
        Ok(path) => path,
        Err(_) => return Vec::new(),
    };

    let mut file = match File::open(&exe) {
        Ok(file) => file,
        Err(_) => return Vec::new(),
    };

    let length = match file.metadata() {
        Ok(metadata) => metadata.len(),
        Err(_) => return Vec::new(),
    };
    if length < 32 {
        return Vec::new();
    }

    if file.seek(SeekFrom::End(-32)).is_err() {
        return Vec::new();
    }

    let mut key = vec![0u8; 32];
    match file.read_exact(&mut key) {
        Ok(()) => key,
        Err(_) => Vec::new(),
    }
}

fn resolve_key() -> LoaderResult<Vec<u8>> {
    let embedded = get_embedded_key();
    if embedded.len() == 32 {
        return Ok(embedded);
    }

    if let Some(key) = command_line_key() {
        return parse_key(&key);
    }

    if let Ok(key) = env::var("GODOT_SHIELD_KEY") {
        if !key.trim().is_empty() {
            return parse_key(&key);
        }
    }

    if let Some(key) = EMBEDDED_KEY {
        if !key.trim().is_empty() {
            return parse_key(key);
        }
    }

    Err(
        "No AES-256 key was found.\n\nThe loader is missing its embedded key trailer. \
         Re-export the game with Godot Shield, or provide a key with --key or the \
         GODOT_SHIELD_KEY environment variable."
            .to_string(),
    )
}

fn command_line_key() -> Option<String> {
    let mut args = env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--key" {
            return args.next();
        }
        if let Some(value) = arg.strip_prefix("--key=") {
            return Some(value.to_string());
        }
    }
    None
}

fn parse_key(value: &str) -> LoaderResult<Vec<u8>> {
    let value = value.trim();

    if let Some(bytes) = decode_hex(value) {
        if bytes.len() == 32 {
            return Ok(bytes);
        }
        return Err(format!(
            "The AES-256 key must be 32 bytes (64 hex characters), got {} bytes.",
            bytes.len()
        ));
    }

    if let Ok(bytes) = BASE64.decode(value) {
        if bytes.len() == 32 {
            return Ok(bytes);
        }
    }

    Err("Invalid AES-256 key. Use 64 hex characters or a base64 encoded 32-byte key.".to_string())
}

fn decode_hex(value: &str) -> Option<Vec<u8>> {
    let value = value.trim();
    if value.len() % 2 != 0 {
        return None;
    }

    let mut bytes = Vec::with_capacity(value.len() / 2);
    for pair in value.as_bytes().chunks_exact(2) {
        let high = hex_digit(pair[0])?;
        let low = hex_digit(pair[1])?;
        bytes.push((high << 4) | low);
    }
    Some(bytes)
}

fn hex_digit(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

fn require_file(path: &Path) -> LoaderResult<()> {
    if path.is_file() {
        Ok(())
    } else {
        Err(format!(
            "Required file is missing:\n{}\n\nKeep the encrypted files next to the loader.",
            path.display()
        ))
    }
}

fn hide_directory(path: &Path) {
    let wide_path: Vec<u16> = path.as_os_str().encode_wide().chain(Some(0)).collect();
    unsafe {
        SetFileAttributesW(wide_path.as_ptr(), FILE_ATTRIBUTE_HIDDEN);
    }
}

fn decrypt_file(input: &Path, output: &Path, key: &[u8]) -> LoaderResult<()> {
    let data =
        fs::read(input).map_err(|error| format!("Could not read {}:\n{error}", input.display()))?;

    // Layout written by the exporter: 12-byte nonce || ciphertext || 16-byte tag.
    if data.len() < 12 + 16 {
        return Err(format!(
            "Encrypted file is too small or corrupt:\n{}",
            input.display()
        ));
    }

    let cipher = <Aes256Gcm as KeyInit>::new_from_slice(key)
        .map_err(|_| "The AES-256 key has an invalid length.".to_string())?;
    let nonce = Nonce::from_slice(&data[..12]);
    let plaintext = cipher.decrypt(nonce, &data[12..]).map_err(|_| {
        format!(
            "Decryption failed (wrong key or corrupt file):\n{}",
            input.display()
        )
    })?;

    fs::write(output, plaintext)
        .map_err(|error| format!("Could not write {}:\n{error}", output.display()))?;

    Ok(())
}

fn launch_game(
    game_exe: &Path,
    working_dir: &Path,
    args: &[std::ffi::OsString],
) -> LoaderResult<ExitStatus> {
    let mut child = Command::new(game_exe)
        .args(args)
        .current_dir(working_dir)
        .spawn()
        .map_err(|error| format!("Could not start the game:\n{error}"))?;

    child
        .wait()
        .map_err(|error| format!("The game process ended unexpectedly:\n{error}"))
}
