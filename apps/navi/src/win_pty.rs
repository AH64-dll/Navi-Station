//! Native Windows session manager replacing `tmux` with ConPTY (`CreatePseudoConsole`).
//!
//! Each managed session owns:
//! - A ConPTY pseudoconsole (or a piped fallback if `CreatePseudoConsole` fails),
//! - A background reader thread feeding:
//!   1. A bounded raw byte ring buffer with a monotonic cursor (for live xterm.js streaming),
//!   2. A bounded text screen buffer (for `capture_pane` / `cached_screen` / `harness_tail`),
//!   3. The per-session log file (`data/sessions/<id>.log`).

#![cfg(windows)]

use crate::platform;
use crate::Result;
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::ffi::OsStr;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::FromRawHandle;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

const RAW_RING_LIMIT: usize = 512 * 1024;
const SCREEN_TEXT_LIMIT: usize = 256 * 1024;

// Win32 constants
const EXTENDED_STARTUPINFO_PRESENT: u32 = 0x0008_0000;
const CREATE_UNICODE_ENVIRONMENT: u32 = 0x0000_0400;
const PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE: usize = 0x0002_0016;
const STARTF_USESTDHANDLES: u32 = 0x0000_0100;
const INVALID_HANDLE_VALUE: isize = -1;
const WAIT_OBJECT_0: u32 = 0;
const STILL_ACTIVE: u32 = 259;

#[repr(C)]
#[derive(Clone, Copy)]
struct Coord {
    x: i16,
    y: i16,
}

#[repr(C)]
struct SecurityAttributes {
    n_length: u32,
    lp_security_descriptor: *mut core::ffi::c_void,
    b_inherit_handle: i32,
}

#[repr(C)]
struct StartupInfoW {
    cb: u32,
    lp_reserved: *mut u16,
    lp_desktop: *mut u16,
    lp_title: *mut u16,
    dw_x: u32,
    dw_y: u32,
    dw_x_size: u32,
    dw_y_size: u32,
    dw_x_count_chars: u32,
    dw_y_count_chars: u32,
    dw_fill_attribute: u32,
    dw_flags: u32,
    w_show_window: u16,
    cb_reserved2: u16,
    lp_reserved2: *mut u8,
    h_std_input: isize,
    h_std_output: isize,
    h_std_error: isize,
}

#[repr(C)]
struct StartupInfoExW {
    startup_info: StartupInfoW,
    lp_attribute_list: *mut core::ffi::c_void,
}

#[repr(C)]
struct ProcessInformation {
    h_process: isize,
    h_thread: isize,
    dw_process_id: u32,
    dw_thread_id: u32,
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreatePipe(
        h_read_pipe: *mut isize,
        h_write_pipe: *mut isize,
        lp_pipe_attributes: *const SecurityAttributes,
        n_size: u32,
    ) -> i32;
    fn CreatePseudoConsole(
        size: Coord,
        h_input: isize,
        h_output: isize,
        dw_flags: u32,
        ph_pc: *mut isize,
    ) -> i32;
    fn ResizePseudoConsole(h_pc: isize, size: Coord) -> i32;
    fn ClosePseudoConsole(h_pc: isize);
    fn InitializeProcThreadAttributeList(
        lp_attribute_list: *mut core::ffi::c_void,
        dw_attribute_count: u32,
        dw_flags: u32,
        lp_size: *mut usize,
    ) -> i32;
    fn UpdateProcThreadAttribute(
        lp_attribute_list: *mut core::ffi::c_void,
        dw_flags: u32,
        attribute: usize,
        lp_value: *mut core::ffi::c_void,
        cb_size: usize,
        lp_previous_value: *mut core::ffi::c_void,
        lp_return_size: *mut usize,
    ) -> i32;
    fn DeleteProcThreadAttributeList(lp_attribute_list: *mut core::ffi::c_void);
    fn CreateProcessW(
        lp_application_name: *const u16,
        lp_command_line: *mut u16,
        lp_process_attributes: *const SecurityAttributes,
        lp_thread_attributes: *const SecurityAttributes,
        b_inherit_handles: i32,
        dw_creation_flags: u32,
        lp_environment: *const u16,
        lp_current_directory: *const u16,
        lp_startup_info: *const StartupInfoExW,
        lp_process_information: *mut ProcessInformation,
    ) -> i32;
    fn WaitForSingleObject(h_handle: isize, dw_milliseconds: u32) -> u32;
    fn GetExitCodeProcess(h_process: isize, lp_exit_code: *mut u32) -> i32;
    fn TerminateProcess(h_process: isize, u_exit_code: u32) -> i32;
    fn CloseHandle(h_object: isize) -> i32;
}

/// Snapshot of a Windows session matching `sessions::Pane` semantics.
#[derive(Clone, Debug)]
pub struct WinPane {
    pub session: String,
    pub dead: bool,
    pub dead_status: Option<i64>,
    pub command: String,
    pub pid: Option<u32>,
}

struct OutputBuffers {
    /// Bytes evicted from the front of `raw`.
    base_offset: u64,
    raw: VecDeque<u8>,
    text: String,
}

impl OutputBuffers {
    fn new() -> Self {
        Self {
            base_offset: 0,
            raw: VecDeque::new(),
            text: String::new(),
        }
    }

    fn push(&mut self, chunk: &[u8]) {
        for &b in chunk {
            self.raw.push_back(b);
        }
        while self.raw.len() > RAW_RING_LIMIT {
            self.raw.pop_front();
            self.base_offset += 1;
        }
        let decoded = String::from_utf8_lossy(chunk);
        self.text.push_str(&decoded);
        if self.text.len() > SCREEN_TEXT_LIMIT {
            let mut cut = self.text.len() - SCREEN_TEXT_LIMIT;
            while cut < self.text.len() && !self.text.is_char_boundary(cut) {
                cut += 1;
            }
            self.text.drain(..cut);
        }
    }

    fn poll_from(&self, since: u64) -> (u64, Vec<u8>) {
        let end = self.base_offset + self.raw.len() as u64;
        let start = since.max(self.base_offset).min(end);
        let skip = (start - self.base_offset) as usize;
        let bytes: Vec<u8> = self.raw.iter().skip(skip).copied().collect();
        (end, bytes)
    }
}

enum SessionHandle {
    ConPty {
        hpc: isize,
        h_process: isize,
        h_thread: isize,
        pid: u32,
        input: Mutex<Option<File>>,
    },
    Piped {
        child: Mutex<Child>,
        pid: u32,
        input: Mutex<Option<std::process::ChildStdin>>,
    },
}

// SAFETY: Win32 handles owned by `SessionHandle` are only manipulated under synchronization
// (`Mutex` or `AtomicBool` teardown guard).
unsafe impl Send for SessionHandle {}
unsafe impl Sync for SessionHandle {}

struct WinSession {
    command: String,
    handle: SessionHandle,
    buffers: Arc<Mutex<OutputBuffers>>,
    dead: AtomicBool,
    exit_code: Mutex<Option<i64>>,
    closed: AtomicBool,
}

impl WinSession {
    fn refresh_exit(&self) -> (bool, Option<i64>) {
        if self.dead.load(Ordering::Acquire) {
            return (true, *self.exit_code.lock().unwrap());
        }
        match &self.handle {
            SessionHandle::ConPty { h_process, .. } => {
                let wait = unsafe { WaitForSingleObject(*h_process, 0) };
                if wait == WAIT_OBJECT_0 {
                    let mut code: u32 = 0;
                    let status = if unsafe { GetExitCodeProcess(*h_process, &mut code) } != 0
                        && code != STILL_ACTIVE
                    {
                        Some(code as i64)
                    } else {
                        Some(0)
                    };
                    *self.exit_code.lock().unwrap() = status;
                    self.dead.store(true, Ordering::Release);
                    (true, status)
                } else {
                    (false, None)
                }
            }
            SessionHandle::Piped { child, .. } => {
                let mut guard = child.lock().unwrap();
                match guard.try_wait() {
                    Ok(Some(st)) => {
                        let code = st.code().map(i64::from);
                        *self.exit_code.lock().unwrap() = code;
                        self.dead.store(true, Ordering::Release);
                        (true, code)
                    }
                    _ => (false, None),
                }
            }
        }
    }

    fn pid(&self) -> u32 {
        match &self.handle {
            SessionHandle::ConPty { pid, .. } | SessionHandle::Piped { pid, .. } => *pid,
        }
    }

    fn write_input(&self, bytes: &[u8]) -> Result<()> {
        if self.refresh_exit().0 {
            return Err("Session is not running".into());
        }
        match &self.handle {
            SessionHandle::ConPty { input, .. } => {
                let mut guard = input.lock().unwrap();
                let Some(file) = guard.as_mut() else {
                    return Err("Session input pipe closed".into());
                };
                file.write_all(bytes).map_err(|e| e.to_string())?;
                file.flush().map_err(|e| e.to_string())?;
                Ok(())
            }
            SessionHandle::Piped { input, .. } => {
                let mut guard = input.lock().unwrap();
                let Some(stdin) = guard.as_mut() else {
                    return Err("Session input pipe closed".into());
                };
                stdin.write_all(bytes).map_err(|e| e.to_string())?;
                stdin.flush().map_err(|e| e.to_string())?;
                Ok(())
            }
        }
    }

    fn resize(&self, cols: u16, rows: u16) -> Result<()> {
        match &self.handle {
            SessionHandle::ConPty { hpc, .. } => {
                if self.closed.load(Ordering::Acquire) {
                    return Ok(());
                }
                let hr = unsafe {
                    ResizePseudoConsole(
                        *hpc,
                        Coord {
                            x: cols.clamp(20, 500) as i16,
                            y: rows.clamp(6, 180) as i16,
                        },
                    )
                };
                if hr < 0 {
                    return Err(format!("ResizePseudoConsole failed (HRESULT 0x{hr:08x})"));
                }
                Ok(())
            }
            SessionHandle::Piped { .. } => Ok(()),
        }
    }

    fn kill(&self) -> bool {
        if self.closed.swap(true, Ordering::SeqCst) {
            return false;
        }
        let was_alive = !self.refresh_exit().0;
        match &self.handle {
            SessionHandle::ConPty {
                hpc,
                h_process,
                h_thread,
                pid,
                input,
            } => {
                let _ = input.lock().unwrap().take();
                unsafe {
                    if *hpc != 0 {
                        ClosePseudoConsole(*hpc);
                    }
                    if was_alive {
                        let _ = TerminateProcess(*h_process, 1);
                    }
                }
                if was_alive {
                    let mut cmd = Command::new("taskkill");
                    cmd.args(["/F", "/T", "/PID", &pid.to_string()])
                        .stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null());
                    platform::configure_background_command(&mut cmd);
                    let _ = cmd.status();
                }
                unsafe {
                    if *h_thread != 0 {
                        CloseHandle(*h_thread);
                    }
                    if *h_process != 0 {
                        CloseHandle(*h_process);
                    }
                }
                self.dead.store(true, Ordering::Release);
            }
            SessionHandle::Piped { child, input, .. } => {
                let _ = input.lock().unwrap().take();
                let mut guard = child.lock().unwrap();
                if was_alive {
                    platform::kill_process_tree(&mut guard);
                }
                let _ = guard.wait();
                self.dead.store(true, Ordering::Release);
            }
        }
        was_alive
    }
}

impl Drop for WinSession {
    fn drop(&mut self) {
        self.kill();
    }
}

#[derive(Default)]
pub struct WinSessionManager {
    sessions: Mutex<HashMap<String, Arc<WinSession>>>,
}

impl WinSessionManager {
    #[allow(clippy::too_many_arguments)]
    pub fn launch(
        &self,
        target: &str,
        argv: &[String],
        cwd: &Path,
        env: &BTreeMap<String, String>,
        cols: u16,
        rows: u16,
        log_path: &Path,
        capture: Option<NativeCapture>,
    ) -> Result<u32> {
        let Some(program) = argv.first() else {
            return Err("Missing executable".into());
        };
        let command_name = Path::new(program)
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("shell")
            .to_string();
        // .NET Framework fails during startup when argv[0] has the verbatim
        // drive prefix added by canonicalize. Leave UNC and device paths alone.
        let mut native = argv.to_vec();
        if let Some(plain) = program.strip_prefix(r"\\?\")
            && plain.as_bytes().get(1..3) == Some(b":\\")
            && plain.as_bytes()[0].is_ascii_alphabetic()
            && plain.encode_utf16().count() < 260
        {
            native[0] = plain.to_owned();
        }
        let effective_argv = wrap_cmd_shim(&native);

        // Windows PowerShell treats a verbatim working directory as a provider
        // path. Use a DOS path only when it resolves to the same directory.
        let cwd = cwd
            .to_str()
            .and_then(|s| s.strip_prefix(r"\\?\"))
            .filter(|s| {
                s.as_bytes().get(1..3) == Some(b":\\")
                    && s.as_bytes()[0].is_ascii_alphabetic()
                    && s.encode_utf16().count() < 260
            })
            .map(Path::new)
            .filter(|plain| fs::canonicalize(plain).as_deref().ok() == Some(cwd))
            .unwrap_or(cwd);
        // CreateProcess rejects longer working directories even with a verbatim prefix.
        let shown = cwd.to_string_lossy();
        if shown.strip_prefix(r"\\?\").unwrap_or(&shown).encode_utf16().count() > 258 {
            return Err("Windows cannot start programs in a folder path longer than 258 characters. Move the project to a shorter path.".into());
        }

        // Pre-create log file for append streaming.
        if let Some(parent) = log_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let log_file = platform::open_append_private(log_path).ok();
        let buffers = Arc::new(Mutex::new(OutputBuffers::new()));

        // OpenCode run emits structured events only when stdout is redirected.
        // It waits for EOF on redirected stdin before sending the prompt.
        let json_run = matches!(command_name.to_ascii_lowercase().as_str(),
            "opencode.exe" | "opencode.cmd" | "opencode")
            && native.get(1).is_some_and(|s| s == "run")
            && (native.windows(2).any(|args| args == ["--format", "json"])
                || native.iter().any(|arg| arg == "--format=json"));
        let (handle, _reader) = if json_run {
            spawn_piped(&effective_argv, cwd, env, Arc::clone(&buffers), log_file, false, capture)?
        } else {
            spawn_conpty(
                &effective_argv,
                cwd,
                env,
                cols.clamp(20, 500),
                rows.clamp(6, 180),
                Arc::clone(&buffers),
                log_file,
            ).or_else(|_| {
                let fallback_log = platform::open_append_private(log_path).ok();
                spawn_piped(&effective_argv, cwd, env, Arc::clone(&buffers), fallback_log, true, None)
            })?
        };
        let session = WinSession {
            command: command_name,
            handle,
            buffers,
            dead: AtomicBool::new(false),
            exit_code: Mutex::new(None),
            closed: AtomicBool::new(false),
        };

        let pid = session.pid();
        self.sessions
            .lock()
            .unwrap()
            .insert(target.to_string(), Arc::new(session));
        Ok(pid)
    }

    pub fn list_panes(&self) -> Vec<WinPane> {
        let map = self.sessions.lock().unwrap();
        map.iter()
            .map(|(id, session)| {
                let (dead, dead_status) = session.refresh_exit();
                WinPane {
                    session: id.clone(),
                    dead,
                    dead_status,
                    command: session.command.clone(),
                    pid: Some(session.pid()),
                }
            })
            .collect()
    }

    pub fn capture(&self, target: &str, history_lines: i64) -> String {
        let session = self.sessions.lock().unwrap().get(target).cloned();
        let Some(session) = session else {
            return String::new();
        };
        let buffers = session.buffers.lock().unwrap();
        let text = crate::adapters::strip_ansi(&buffers.text);
        let limit = history_lines.max(1) as usize;
        let lines: Vec<&str> = text.lines().collect();
        let start = lines.len().saturating_sub(limit);
        lines[start..].join("\n")
    }

    pub fn write_raw(&self, target: &str, bytes: &[u8]) -> Result<()> {
        let session = self
            .sessions
            .lock()
            .unwrap()
            .get(target)
            .cloned()
            .ok_or("Unknown session")?;
        session.write_input(bytes)
    }

    pub fn poll_raw(&self, target: &str, since_offset: u64) -> Result<(u64, Vec<u8>, bool)> {
        let session = self
            .sessions
            .lock()
            .unwrap()
            .get(target)
            .cloned()
            .ok_or("Unknown session")?;
        let (dead, _) = session.refresh_exit();
        let (next, bytes) = session.buffers.lock().unwrap().poll_from(since_offset);
        Ok((next, bytes, !dead))
    }

    pub fn resize(&self, target: &str, cols: u16, rows: u16) -> Result<()> {
        let session = self
            .sessions
            .lock()
            .unwrap()
            .get(target)
            .cloned()
            .ok_or("Unknown session")?;
        session.resize(cols, rows)
    }

    pub fn interrupt(&self, target: &str) -> Result<()> {
        self.write_raw(target, &[0x03])
    }

    pub fn kill(&self, target: &str) -> bool {
        let session = self.sessions.lock().unwrap().remove(target);
        match session {
            Some(session) => session.kill(),
            None => false,
        }
    }

    pub fn shutdown_all(&self) {
        let sessions: Vec<Arc<WinSession>> = self
            .sessions
            .lock()
            .unwrap()
            .drain()
            .map(|(_, s)| s)
            .collect();
        for session in sessions {
            session.kill();
        }
    }
}

fn wrap_cmd_shim(argv: &[String]) -> Vec<String> {
    let Some(program) = argv.first() else {
        return Vec::new();
    };
    let lower = program.to_ascii_lowercase();
    if lower.ends_with(".cmd") || lower.ends_with(".bat") {
        let comspec = std::env::var("COMSPEC").unwrap_or_else(|_| "cmd.exe".into());
        let mut out = Vec::with_capacity(argv.len() + 2);
        out.push(comspec);
        out.push("/C".into());
        out.extend(argv.iter().cloned());
        out
    } else {
        argv.to_vec()
    }
}

fn quote_win_arg(arg: &str) -> String {
    if !arg.is_empty()
        && !arg
            .chars()
            .any(|c| c == ' ' || c == '\t' || c == '"' || c == '\n')
    {
        return arg.to_string();
    }
    let mut out = String::from("\"");
    let mut backslashes = 0usize;
    for ch in arg.chars() {
        match ch {
            '\\' => backslashes += 1,
            '"' => {
                for _ in 0..(backslashes * 2 + 1) {
                    out.push('\\');
                }
                out.push('"');
                backslashes = 0;
            }
            _ => {
                for _ in 0..backslashes {
                    out.push('\\');
                }
                out.push(ch);
                backslashes = 0;
            }
        }
    }
    for _ in 0..(backslashes * 2) {
        out.push('\\');
    }
    out.push('"');
    out
}

fn build_cmdline_wide(argv: &[String]) -> Vec<u16> {
    let line = argv
        .iter()
        .map(|arg| quote_win_arg(arg))
        .collect::<Vec<_>>()
        .join(" ");
    OsStr::new(&line)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

fn build_env_block_wide(env: &BTreeMap<String, String>) -> Vec<u16> {
    let mut block: Vec<u16> = Vec::new();
    let mut entries: Vec<_> = env.iter().collect();
    entries.sort_by_key(|(k, _)| k.to_ascii_uppercase());
    for (k, v) in entries {
        let entry = format!("{k}={v}");
        block.extend(OsStr::new(&entry).encode_wide());
        block.push(0);
    }
    block.push(0);
    block
}

pub type NativeCapture = Box<dyn FnOnce(String) + Send>;

/// Parse only complete OpenCode stdout events, never terminal echoes, stderr or model text.
#[derive(Default)]
struct EventLine {
    bytes: Vec<u8>,
    overflow: bool,
}

impl EventLine {
    fn feed(&mut self, chunk: &[u8]) -> Option<String> {
        for &byte in chunk {
            if byte != b'\n' {
                if self.bytes.len() < 65536 {
                    self.bytes.push(byte);
                } else {
                    self.overflow = true;
                }
                continue;
            }
            let result = if self.overflow { None } else { Self::parse(&self.bytes) };
            self.bytes.clear();
            self.overflow = false;
            if result.is_some() {
                return result;
            }
        }
        None
    }

    fn parse(line: &[u8]) -> Option<String> {
        let event: serde_json::Value = serde_json::from_slice(line).ok()?;
        let kind = event["type"].as_str()?;
        if !matches!(kind, "step_start" | "text" | "step_finish") {
            return None;
        }
        let id = event["sessionID"].as_str()?;
        let suffix = id.strip_prefix("ses_")?;
        if !(8..=128).contains(&suffix.len())
            || !suffix.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
            || event["part"]["sessionID"].as_str()? != id
        {
            return None;
        }
        Some(id.to_owned())
    }
}

#[cfg(test)]
mod event_tests {
    use super::EventLine;

    #[test]
    fn capture_framed_opencode_ids_only() {
        let mut line = EventLine::default();
        let valid = b"{\"type\":\"text\",\"sessionID\":\"ses_1234abcd\",\"part\":{\"sessionID\":\"ses_1234abcd\"}}\r\n";
        for bad in [
            r#"{"type":"text","part":{"text":"ses_12345678"}}"#,
            r#"{"type":"text","sessionID":"ses_12345678","part":{"sessionID":"ses_abcdefgh"}}"#,
            r#"{"type":"text","sessionID":"ses_../../path","part":{"sessionID":"ses_../../path"}}"#,
            r#"{"type":"error","sessionID":"ses_12345678","part":{"sessionID":"ses_12345678"}}"#,
        ] {
            assert!(line.feed(format!("{bad}\n").as_bytes()).is_none());
        }
        assert!(line.feed(&vec![b' '; 65537]).is_none());
        assert!(line.feed(valid).is_none());
        assert!(line.feed(&valid[..33]).is_none());
        assert_eq!(line.feed(&valid[33..]).as_deref(), Some("ses_1234abcd"));
    }
}

fn spawn_reader_thread(
    mut stream: impl Read + Send + 'static,
    buffers: Arc<Mutex<OutputBuffers>>,
    mut log_file: Option<File>,
    mut capture: Option<NativeCapture>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let mut buf = [0u8; 8192];
        let mut line = EventLine::default();
        loop {
            match stream.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    let chunk = &buf[..n];
                    if capture.is_some()
                        && let Some(id) = line.feed(chunk)
                        && let Some(save) = capture.take()
                    {
                        save(id);
                    }
                    buffers.lock().unwrap().push(chunk);
                    if let Some(file) = log_file.as_mut() {
                        let _ = file.write_all(chunk);
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(_) => break,
            }
        }
    })
}

fn spawn_conpty(
    argv: &[String],
    cwd: &Path,
    env: &BTreeMap<String, String>,
    cols: u16,
    rows: u16,
    buffers: Arc<Mutex<OutputBuffers>>,
    log_file: Option<File>,
) -> Result<(SessionHandle, thread::JoinHandle<()>)> {
    let mut in_read: isize = 0;
    let mut in_write: isize = 0;
    let mut out_read: isize = 0;
    let mut out_write: isize = 0;
    let mut hpc: isize = 0;

    unsafe {
        if CreatePipe(&mut in_read, &mut in_write, std::ptr::null(), 0) == 0 {
            return Err("CreatePipe (stdin) failed".into());
        }
        if CreatePipe(&mut out_read, &mut out_write, std::ptr::null(), 0) == 0 {
            CloseHandle(in_read);
            CloseHandle(in_write);
            return Err("CreatePipe (stdout) failed".into());
        }
        let hr = CreatePseudoConsole(
            Coord {
                x: cols as i16,
                y: rows as i16,
            },
            in_read,
            out_write,
            0,
            &mut hpc,
        );
        // ConPTY duplicates the child ends internally.
        CloseHandle(in_read);
        CloseHandle(out_write);
        if hr < 0 || hpc == 0 {
            CloseHandle(in_write);
            CloseHandle(out_read);
            return Err(format!("CreatePseudoConsole failed (HRESULT 0x{hr:08x})"));
        }

        let mut attr_size: usize = 0;
        let _ = InitializeProcThreadAttributeList(std::ptr::null_mut(), 1, 0, &mut attr_size);
        let mut attr_buf = vec![0u8; attr_size.max(64)];
        if InitializeProcThreadAttributeList(
            attr_buf.as_mut_ptr() as *mut core::ffi::c_void,
            1,
            0,
            &mut attr_size,
        ) == 0
        {
            ClosePseudoConsole(hpc);
            CloseHandle(in_write);
            CloseHandle(out_read);
            return Err("InitializeProcThreadAttributeList failed".into());
        }
        if UpdateProcThreadAttribute(
            attr_buf.as_mut_ptr() as *mut core::ffi::c_void,
            0,
            PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            hpc as *mut core::ffi::c_void,
            std::mem::size_of::<isize>(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        ) == 0
        {
            DeleteProcThreadAttributeList(attr_buf.as_mut_ptr() as *mut core::ffi::c_void);
            ClosePseudoConsole(hpc);
            CloseHandle(in_write);
            CloseHandle(out_read);
            return Err("UpdateProcThreadAttribute failed".into());
        }

        let mut si: StartupInfoExW = std::mem::zeroed();
        si.startup_info.cb = std::mem::size_of::<StartupInfoExW>() as u32;
        // Without explicit handles, a console child copies redirected handles from
        // this daemon instead of using the pseudoconsole and exits at once.
        si.startup_info.dw_flags = STARTF_USESTDHANDLES;
        si.startup_info.h_std_input = INVALID_HANDLE_VALUE;
        si.startup_info.h_std_output = INVALID_HANDLE_VALUE;
        si.startup_info.h_std_error = INVALID_HANDLE_VALUE;
        si.lp_attribute_list = attr_buf.as_mut_ptr() as *mut core::ffi::c_void;
        let mut pi: ProcessInformation = std::mem::zeroed();

        let mut cmdline = build_cmdline_wide(argv);
        let env_block = build_env_block_wide(env);
        let cwd_wide = platform::to_wide_null(cwd.as_os_str());
        let ok = CreateProcessW(
            std::ptr::null(),
            cmdline.as_mut_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT,
            env_block.as_ptr(),
            cwd_wide.as_ptr(),
            &si,
            &mut pi,
        );
        DeleteProcThreadAttributeList(attr_buf.as_mut_ptr() as *mut core::ffi::c_void);
        if ok == 0 {
            ClosePseudoConsole(hpc);
            CloseHandle(in_write);
            CloseHandle(out_read);
            return Err(format!(
                "CreateProcessW failed: {}",
                std::io::Error::last_os_error()
            ));
        }

        let input_file = File::from_raw_handle(in_write as *mut core::ffi::c_void);
        let output_file = File::from_raw_handle(out_read as *mut core::ffi::c_void);
        let reader = spawn_reader_thread(output_file, buffers, log_file, None);
        Ok((
            SessionHandle::ConPty {
                hpc,
                h_process: pi.h_process,
                h_thread: pi.h_thread,
                pid: pi.dw_process_id,
                input: Mutex::new(Some(input_file)),
            },
            reader,
        ))
    }
}

fn spawn_piped(
    argv: &[String],
    cwd: &Path,
    env: &BTreeMap<String, String>,
    buffers: Arc<Mutex<OutputBuffers>>,
    log_file: Option<File>,
    interactive: bool,
    capture: Option<NativeCapture>,
) -> Result<(SessionHandle, thread::JoinHandle<()>)> {
    let mut cmd = Command::new(&argv[0]);
    if argv.len() > 1 {
        cmd.args(&argv[1..]);
    }
    cmd.current_dir(cwd)
        .env_clear()
        .envs(env)
        .stdin(if interactive { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(platform::CREATE_NO_WINDOW);
    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    let pid = child.id();
    let input = child.stdin.take();
    let stdout = child.stdout.take().ok_or("Missing stdout pipe")?;
    let stderr = child.stderr.take().ok_or("Missing stderr pipe")?;
    let err_buffers = Arc::clone(&buffers);
    let err_log = log_file.as_ref().and_then(|f| f.try_clone().ok());
    let _stderr_reader = spawn_reader_thread(stderr, err_buffers, err_log, None);
    let stdout_reader = spawn_reader_thread(stdout, buffers, log_file, capture);
    Ok((
        SessionHandle::Piped {
            child: Mutex::new(child),
            pid,
            input: Mutex::new(input),
        },
        stdout_reader,
    ))
}
