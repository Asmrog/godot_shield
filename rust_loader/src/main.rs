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
use winapi::um::fileapi::{CreateFileW, SetFileAttributesW};
use winapi::um::handleapi::{CloseHandle, INVALID_HANDLE_VALUE};
use winapi::um::iphlpapi::GetAdaptersInfo;
use winapi::um::iptypes::IP_ADAPTER_INFO;
use winapi::um::libloaderapi::{GetModuleHandleA, GetProcAddress};
use winapi::um::processthreadsapi::GetCurrentProcess;
use winapi::um::tlhelp32::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W,
    TH32CS_SNAPPROCESS,
};
use winapi::um::winnt::{
    FILE_ATTRIBUTE_HIDDEN, FILE_SHARE_READ, FILE_SHARE_WRITE, GENERIC_READ,
};
use winapi::um::winuser::{MB_ICONERROR, MB_OK, MessageBoxW};

const WINDOW_TITLE: &str = "Godot Shield";

// Security strings are stored XOR-encrypted so they never appear as plain text
// in the binary. They are only decrypted in memory when they are needed.
const XOR_KEY: u8 = 0x5A;

const fn xor_encrypt<const N: usize>(plain: &[u8; N]) -> [u8; N] {
    let mut output = [0u8; N];
    let mut index = 0;
    while index < N {
        output[index] = plain[index] ^ XOR_KEY;
        index += 1;
    }
    output
}

const VIOLATION_MESSAGE_ENC: &[u8] = &xor_encrypt(b"Security Violation Detected");
const VM_VIOLATION_MESSAGE_ENC: &[u8] =
    &xor_encrypt(b"Security Violation: Virtual Machine Detected");
const ANALYSIS_VIOLATION_MESSAGE_ENC: &[u8] =
    &xor_encrypt(b"Security Violation: Dynamic Analysis Detected");

/// Analysis/cheat tools that should never be running next to the game.
const BLACKLIST_ENC: &[&[u8]] = &[
    &xor_encrypt(b"cheatengine.exe"),
    &xor_encrypt(b"cheat engine.exe"),
    &xor_encrypt(b"cheatengine-x86_64.exe"),
    &xor_encrypt(b"cheatengine-x86_64-sse4-avx2.exe"),
    &xor_encrypt(b"cheatengine-i386.exe"),
    &xor_encrypt(b"x64dbg.exe"),
    &xor_encrypt(b"x32dbg.exe"),
    &xor_encrypt(b"ida64.exe"),
    &xor_encrypt(b"ida.exe"),
    &xor_encrypt(b"processhacker.exe"),
    &xor_encrypt(b"processhacker-x64.exe"),
    &xor_encrypt(b"ollydbg.exe"),
    &xor_encrypt(b"ghidra.exe"),
    &xor_encrypt(b"windbg.exe"),
    &xor_encrypt(b"dnspy.exe"),
    &xor_encrypt(b"procmon.exe"),
    &xor_encrypt(b"procmon64.exe"),
    &xor_encrypt(b"scylla.exe"),
    &xor_encrypt(b"megadumper.exe"),
    &xor_encrypt(b"wireshark.exe"),
    &xor_encrypt(b"fiddler.exe"),
];
const GAME_FILE: &str = "encrypted_game.bin";
const PCK_FILE: &str = "encrypted_pck.bin";
const TEMP_EXE: &str = "game.exe";
const TEMP_PCK: &str = "game.pck";
const EMBEDDED_KEY: Option<&str> = option_env!("GODOT_SHIELD_KEY");

// CreateFileW disposition used when probing for named pipes.
const OPEN_EXISTING: u32 = 3;

type LoaderResult<T> = Result<T, String>;

fn main() {
    // Watchdog: keeps re-checking for debuggers and analysis tools while the
    // game runs, and exits silently if anything shows up.
    start_background_checks();

    let debugger_attached = calculate_math_crc32();
    let _ = std::hint::black_box(check_anti_debug());

    if debugger_attached || is_api_hooked() {
        show_encrypted_message(VIOLATION_MESSAGE_ENC, MB_ICONERROR);
        std::process::exit(1);
    }

    if is_running_in_vm() {
        show_encrypted_message(VM_VIOLATION_MESSAGE_ENC, MB_ICONERROR);
        std::process::exit(1);
    }

    if is_frida_running() {
        show_encrypted_message(ANALYSIS_VIOLATION_MESSAGE_ENC, MB_ICONERROR);
        std::process::exit(1);
    }

    if is_blacklisted_process_running() {
        show_encrypted_message(VIOLATION_MESSAGE_ENC, MB_ICONERROR);
        std::process::exit(1);
    }

    if let Err(error) = run() {
        show_message(&error, MB_ICONERROR);
        std::process::exit(1);
    }
}

/// Random 5..=15 second delay, derived from the system clock.
fn random_delay_seconds() -> u64 {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| u64::from(duration.subsec_nanos()) ^ duration.as_secs())
        .unwrap_or(0);
    5 + (nanos % 11)
}

/// Background watchdog running for the lifetime of the process.
fn start_background_checks() {
    std::thread::spawn(|| {
        // A panic in the watchdog must never leave the game unprotected.
        // Release builds use `panic = "abort"`; this also covers debug builds
        // where a panic would otherwise just kill the worker thread.
        if std::panic::catch_unwind(monitor_security).is_err() {
            std::process::abort();
        }
    });
}

fn monitor_security() {
    loop {
        std::thread::sleep(std::time::Duration::from_secs(random_delay_seconds()));

        if unsafe { IsDebuggerPresent() != 0 } {
            // Exit without any message box so the attacker gets no clue why.
            std::process::exit(1);
        }

        if blacklisted_process_name().is_some() {
            std::process::exit(1);
        }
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

/// Real anti-debug check, hidden behind an innocuous name.
fn calculate_math_crc32() -> bool {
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

/// Junk "anti-debug" decoy: fake calculations that the compiler must keep.
fn check_anti_debug() -> u32 {
    let mut value: u32 = 0x9E37_79B9;
    let mut index: u32 = 0;
    while index < 32 {
        value = std::hint::black_box(value.wrapping_mul(1_664_525).wrapping_add(1_013_904_223));
        value ^= std::hint::black_box(index.rotate_left(5));
        index += 1;
    }
    value
}

/// Detect inline hooks on `IsDebuggerPresent` (JMP / RET / INT3).
fn is_api_hooked() -> bool {
    unsafe {
        let module = GetModuleHandleA(b"kernel32.dll\0".as_ptr() as *const i8);
        if module.is_null() {
            return false;
        }

        let address = GetProcAddress(module, b"IsDebuggerPresent\0".as_ptr() as *const i8);
        if address.is_null() {
            return false;
        }

        let first_byte = *(address as *const u8);
        matches!(first_byte, 0xE9 | 0xC3 | 0xCC)
    }
}

/// Enumerate running processes and return their executable names (lowercase).
fn running_process_names() -> Vec<String> {
    let mut names = Vec::new();

    unsafe {
        let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snapshot == INVALID_HANDLE_VALUE {
            return names;
        }

        let mut entry: PROCESSENTRY32W = std::mem::zeroed();
        entry.dwSize = std::mem::size_of::<PROCESSENTRY32W>() as u32;

        let mut current = Process32FirstW(snapshot, &mut entry);
        while current != 0 {
            names.push(normalize_process_name(
                &wide_slice_to_string(&entry.szExeFile),
            ));
            current = Process32NextW(snapshot, &mut entry);
        }

        CloseHandle(snapshot);
    }

    names
}

/// Enumerate running processes and look for any of the given executable names.
fn process_exists(names: &[&str]) -> bool {
    let running = running_process_names();
    names
        .iter()
        .any(|name| running.iter().any(|process| process == name))
}

/// Check the current process list against the encrypted blacklist and return
/// the matching executable name, if any.
fn blacklisted_process_name() -> Option<String> {
    let running = running_process_names();

    for encrypted in BLACKLIST_ENC {
        let decrypted = decrypt_string(encrypted);
        let matched = running
            .iter()
            .find(|process| process.eq_ignore_ascii_case(&decrypted))
            .cloned();

        // Wipe the decrypted name, then drop it.
        let mut bytes = decrypted.into_bytes();
        zero_buffer(&mut bytes);

        if matched.is_some() {
            return matched;
        }
    }

    None
}

/// Check the current process list against the encrypted blacklist.
fn is_blacklisted_process_running() -> bool {
    blacklisted_process_name().is_some()
}

/// Decrypt a compile-time XOR-encrypted string into a temporary allocation.
fn decrypt_string(encrypted: &[u8]) -> String {
    let mut bytes = encrypted.to_vec();
    for byte in bytes.iter_mut() {
        *byte ^= XOR_KEY;
    }

    let text = String::from_utf8_lossy(&bytes).into_owned();
    zero_buffer(&mut bytes);
    text
}

/// Overwrite a byte buffer so the plaintext does not linger in memory.
fn zero_buffer(buffer: &mut [u8]) {
    for byte in buffer.iter_mut() {
        unsafe {
            ptr::write_volatile(byte, 0);
        }
    }
}

/// Overwrite a `String`'s backing storage before dropping it.
fn wipe_string(text: String) {
    let mut bytes = text.into_bytes();
    zero_buffer(&mut bytes);
}

fn wide_slice_to_string(buffer: &[u16]) -> String {
    let length = buffer
        .iter()
        .position(|&unit| unit == 0)
        .unwrap_or(buffer.len());
    String::from_utf16_lossy(&buffer[..length])
}

/// Normalize a Windows process name for comparison: strip any trailing NUL,
/// trim surrounding whitespace, and lowercase it.
fn normalize_process_name(name: &str) -> String {
    name.trim_matches('\0').trim().to_ascii_lowercase()
}

/// Detect VirtualBox/VMware-style guests via helper processes and MAC OUI.
fn is_running_in_vm() -> bool {
    const VM_PROCESSES: &[&str] = &["vmtoolsd.exe", "vboxservice.exe"];
    if process_exists(VM_PROCESSES) {
        return true;
    }
    mac_address_matches_vm()
}

fn mac_address_matches_vm() -> bool {
    // Known virtual NIC prefixes (VirtualBox, VMware, Hyper-V, QEMU, ...).
    const VM_PREFIXES: &[&[u8]] = &[
        &[0x08, 0x00, 0x27], // VirtualBox
        &[0x0A, 0x00, 0x27], // VirtualBox host-only
        &[0x00, 0x05, 0x69], // VMware
        &[0x00, 0x0C, 0x29], // VMware
        &[0x00, 0x1C, 0x14], // VMware
        &[0x00, 0x50, 0x56], // VMware
        &[0x00, 0x1C, 0x42], // Parallels
        &[0x00, 0x16, 0x3E], // Xen
        &[0x52, 0x54, 0x00], // QEMU
    ];

    unsafe {
        let mut size: u32 = 0;
        let _ = GetAdaptersInfo(ptr::null_mut(), &mut size);
        if size == 0 {
            size = 16 * 1024;
        }

        // Over-allocate with 8-byte alignment so the adapter structs are valid.
        let words = (size as usize + 7) / 8;
        let mut buffer = vec![0u64; words];
        let result = GetAdaptersInfo(buffer.as_mut_ptr() as *mut IP_ADAPTER_INFO, &mut size);
        if result != 0 {
            return false;
        }

        let mut adapter = buffer.as_mut_ptr() as *mut IP_ADAPTER_INFO;
        while !adapter.is_null() {
            let info = &*adapter;
            let length = info.AddressLength as usize;
            if length >= 3 {
                let address = &info.Address[..length.min(info.Address.len())];
                for prefix in VM_PREFIXES {
                    if address.len() >= prefix.len() && &address[..prefix.len()] == *prefix {
                        return true;
                    }
                }
            }
            adapter = info.Next;
        }
    }

    false
}

/// Detect Frida instrumentation via its helper processes and named pipes.
fn is_frida_running() -> bool {
    const FRIDA_PROCESSES: &[&str] = &[
        "frida-server.exe",
        "frida-helper.exe",
        "frida-server-64.exe",
        "frida-helper-64.exe",
    ];
    if process_exists(FRIDA_PROCESSES) {
        return true;
    }
    frida_pipe_exists()
}

fn frida_pipe_exists() -> bool {
    const FRIDA_PIPES: &[&str] = &[
        r"\\.\pipe\frida",
        r"\\.\pipe\frida-server",
        r"\\.\pipe\frida-helper",
    ];
    FRIDA_PIPES.iter().any(|name| pipe_exists(name))
}

fn pipe_exists(name: &str) -> bool {
    let wide_name = wide(name);
    unsafe {
        let handle = CreateFileW(
            wide_name.as_ptr(),
            GENERIC_READ,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            ptr::null_mut(),
            OPEN_EXISTING,
            0,
            ptr::null_mut(),
        );
        if handle == INVALID_HANDLE_VALUE {
            return false;
        }
        CloseHandle(handle);
        true
    }
}

/// Show a message that is stored XOR-encrypted, then wipe the plaintext.
fn show_encrypted_message(encrypted: &[u8], icon: u32) {
    let message = decrypt_string(encrypted);
    show_message(&message, icon);
    wipe_string(message);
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
