//! Cross-platform OS primitives for `navid`.
//!
//! On Unix this module preserves the exact POSIX/Linux semantics (`flock`,
//! `O_NOFOLLOW`, `0o600`/`0o700`, Unix domain sockets, `/dev/urandom`,
//! `localtime_r`, `kill`). On Windows it provides native Win32 equivalents
//! (`LockFileEx`, `BCryptGenRandom`, `NAVI-WIN-IPC-V1` authenticated loopback
//! TCP descriptors, `GetFileInformationByHandle`, `SetConsoleCtrlHandler`,
//! `GetLocalTime`, `PATHEXT` resolution, `rundll32`/`explorer`) with zero
//! external crates.

use crate::Result;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

#[cfg(unix)]
use std::os::fd::AsRawFd;
#[cfg(unix)]
use std::os::unix::ffi::OsStrExt;
#[cfg(unix)]
use std::os::unix::fs::{DirBuilderExt, FileTypeExt, MetadataExt, OpenOptionsExt, PermissionsExt};
#[cfg(unix)]
use std::os::unix::net::{UnixListener, UnixStream};

#[cfg(windows)]
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
#[cfg(windows)]
use std::os::windows::ffi::OsStrExt;
#[cfg(windows)]
use std::os::windows::io::AsRawHandle;
#[cfg(windows)]
use std::os::windows::process::CommandExt;

/// Windows creation flag that suppresses flashing console windows for helpers.
#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Windows descriptor header shared with `station_ipc.py` and `navi-connectors`.
#[cfg(windows)]
pub const WIN_IPC_MAGIC: &str = "NAVI-WIN-IPC-V1";

/// PATH separator (`:` on Unix, `;` on Windows).
pub const fn path_sep() -> char {
    #[cfg(windows)]
    {
        ';'
    }
    #[cfg(not(windows))]
    {
        ':'
    }
}

/// Home directory: `HOME` first, then `USERPROFILE` or `HOMEDRIVE`+`HOMEPATH` on Windows.
pub fn home_dir() -> Option<PathBuf> {
    if let Some(home) = std::env::var_os("HOME").filter(|v| !v.is_empty()) {
        return Some(PathBuf::from(home));
    }
    #[cfg(windows)]
    {
        if let Some(profile) = std::env::var_os("USERPROFILE").filter(|v| !v.is_empty()) {
            return Some(PathBuf::from(profile));
        }
        if let (Some(drive), Some(path)) = (
            std::env::var_os("HOMEDRIVE").filter(|v| !v.is_empty()),
            std::env::var_os("HOMEPATH").filter(|v| !v.is_empty()),
        ) {
            let mut combined = drive;
            combined.push(path);
            return Some(PathBuf::from(combined));
        }
    }
    None
}

/// Default `(data_dir, runtime_dir)` pair, honoring `NAVI_DATA_DIR` / `NAVI_RUNTIME_DIR`.
pub fn default_paths() -> (PathBuf, PathBuf) {
    #[cfg(unix)]
    {
        let home = std::env::var("HOME").expect("HOME required");
        let data = PathBuf::from(
            std::env::var("NAVI_DATA_DIR").unwrap_or_else(|_| format!("{home}/.local/share/navi")),
        );
        let base = std::env::var("XDG_RUNTIME_DIR")
            .unwrap_or_else(|_| format!("/tmp/navi-{}", unsafe { libc::geteuid() }));
        let runtime = PathBuf::from(
            std::env::var("NAVI_RUNTIME_DIR").unwrap_or_else(|_| format!("{base}/navi-station")),
        );
        (data, runtime)
    }
    #[cfg(windows)]
    {
        let local_app_data = std::env::var_os("LOCALAPPDATA")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .or_else(|| home_dir().map(|h| h.join("AppData").join("Local")));
        let station = std::env::var_os("NAVI_WINDOWS_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| local_app_data.unwrap_or_else(std::env::temp_dir)
                .join("Navi").join("Windows"));
        let data = std::env::var_os("NAVI_DATA_DIR")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| station.join("data"));
        let runtime = std::env::var_os("NAVI_RUNTIME_DIR")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| station.join("runtime"));
        (data, runtime)
    }
}

/// Fills `buf` with cryptographically strong OS random bytes.
pub fn random_bytes(buf: &mut [u8]) {
    #[cfg(unix)]
    {
        File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(buf))
            .expect("OS randomness");
    }
    #[cfg(windows)]
    {
        const BCRYPT_USE_SYSTEM_PREFERRED_RNG: u32 = 0x0000_0002;
        #[link(name = "bcrypt")]
        unsafe extern "system" {
            fn BCryptGenRandom(
                h_algorithm: *mut core::ffi::c_void,
                pb_buffer: *mut u8,
                cb_buffer: u32,
                dw_flags: u32,
            ) -> i32;
        }
        let status = unsafe {
            BCryptGenRandom(
                std::ptr::null_mut(),
                buf.as_mut_ptr(),
                buf.len() as u32,
                BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            )
        };
        assert_eq!(status, 0, "BCryptGenRandom failed: {status}");
    }
}

/// Creates `path` if missing and verifies it is a trusted user directory.
pub fn private_dir(path: &Path) -> Result<()> {
    fs::create_dir_all(path).map_err(|e| e.to_string())?;
    let meta = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        if !meta.is_dir() || meta.uid() != unsafe { libc::geteuid() } {
            return Err(format!("Untrusted directory: {}", path.display()));
        }
        fs::set_permissions(path, fs::Permissions::from_mode(0o700)).map_err(|e| e.to_string())
    }
    #[cfg(windows)]
    {
        if meta.file_type().is_symlink() || !meta.is_dir() {
            return Err(format!("Untrusted directory: {}", path.display()));
        }
        Ok(())
    }
}

/// Creates a single new directory with owner-only permissions on Unix.
pub fn create_private_dir(path: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        fs::DirBuilder::new().mode(0o700).create(path)
    }
    #[cfg(windows)]
    {
        fs::create_dir(path)
    }
}

/// Creates a brand new file (`create_new`) with mode `0o600` on Unix.
pub fn create_private_file(path: &Path) -> io::Result<File> {
    let mut opts = OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    opts.mode(0o600);
    opts.open(path)
}

/// Opens a file for append, creating it with mode `0o600` on Unix.
pub fn open_append_private(path: &Path) -> io::Result<File> {
    let mut opts = OpenOptions::new();
    opts.create(true).append(true);
    #[cfg(unix)]
    opts.mode(0o600);
    opts.open(path)
}

/// Sets mode `0o600` on Unix; no-op on Windows (user-local AppData directory ACLs apply).
pub fn set_private_file_permissions(path: &Path) {
    #[cfg(unix)]
    {
        let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
    }
    #[cfg(not(unix))]
    {
        let _ = path;
    }
}

/// Opens an existing regular file without following symlinks.
pub fn open_nofollow_read(path: &Path) -> io::Result<File> {
    #[cfg(unix)]
    {
        OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(path)
    }
    #[cfg(windows)]
    {
        let meta = fs::symlink_metadata(path)?;
        if meta.file_type().is_symlink() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "Refusing to follow symlink",
            ));
        }
        if !meta.is_file() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "Not a regular file",
            ));
        }
        File::open(path)
    }
}

/// Returns `(device_or_volume_serial, inode_or_file_index)` and verifies ownership.
pub fn snapshot_file_identity(path: &Path) -> Result<(u64, u64)> {
    #[cfg(unix)]
    {
        let meta = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
        if !meta.is_file() || meta.uid() != unsafe { libc::geteuid() } || meta.mode() & 0o077 != 0 {
            return Err("Unsafe attachment snapshot".into());
        }
        Ok((meta.dev(), meta.ino()))
    }
    #[cfg(windows)]
    {
        let meta = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
        if meta.file_type().is_symlink() || !meta.is_file() {
            return Err("Unsafe attachment snapshot".into());
        }
        win_file_id_by_path(path)
    }
}

/// Checks whether `directory` is a trusted private directory owned by this user.
pub fn is_owned_private_dir(directory: &Path) -> Result<bool> {
    match fs::symlink_metadata(directory) {
        Ok(meta) => {
            #[cfg(unix)]
            {
                Ok(meta.is_dir()
                    && meta.uid() == unsafe { libc::geteuid() }
                    && meta.mode() & 0o077 == 0)
            }
            #[cfg(windows)]
            {
                Ok(meta.is_dir() && !meta.file_type().is_symlink())
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(true),
        Err(e) => Err(e.to_string()),
    }
}

#[cfg(windows)]
fn win_file_id_by_path(path: &Path) -> Result<(u64, u64)> {
    #[repr(C)]
    struct FileTime {
        low: u32,
        high: u32,
    }
    #[repr(C)]
    struct ByHandleFileInfo {
        file_attributes: u32,
        creation_time: FileTime,
        last_access_time: FileTime,
        last_write_time: FileTime,
        volume_serial_number: u32,
        file_size_high: u32,
        file_size_low: u32,
        number_of_links: u32,
        file_index_high: u32,
        file_index_low: u32,
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandle(
            h_file: isize,
            lp_file_information: *mut ByHandleFileInfo,
        ) -> i32;
    }
    let file = open_nofollow_read(path).map_err(|e| e.to_string())?;
    let mut info: ByHandleFileInfo = unsafe { std::mem::zeroed() };
    let ok = unsafe { GetFileInformationByHandle(file.as_raw_handle() as isize, &mut info) };
    if ok == 0 {
        return Err("Could not query file identity".into());
    }
    let file_index = ((info.file_index_high as u64) << 32) | (info.file_index_low as u64);
    Ok((info.volume_serial_number as u64, file_index))
}

/// Exclusive non-blocking advisory lock held for the lifetime of the value.
pub struct FileLock {
    _file: File,
}

impl FileLock {
    pub fn acquire(path: &Path, check_owner: bool) -> Result<Self> {
        #[cfg(unix)]
        {
            let file = OpenOptions::new()
                .create(true)
                .truncate(false)
                .read(true)
                .write(true)
                .mode(0o600)
                .custom_flags(libc::O_NOFOLLOW)
                .open(path)
                .map_err(|e| e.to_string())?;
            if check_owner {
                let meta = file.metadata().map_err(|e| e.to_string())?;
                if !meta.is_file() || meta.uid() != unsafe { libc::geteuid() } {
                    return Err("Untrusted Navi daemon lock".into());
                }
            }
            if unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
                return Err("Lock already held".into());
            }
            Ok(Self { _file: file })
        }
        #[cfg(windows)]
        {
            const LOCKFILE_FAIL_IMMEDIATELY: u32 = 0x0000_0001;
            const LOCKFILE_EXCLUSIVE_LOCK: u32 = 0x0000_0002;
            #[repr(C)]
            struct Overlapped {
                internal: usize,
                internal_high: usize,
                offset: u32,
                offset_high: u32,
                event: isize,
            }
            #[link(name = "kernel32")]
            unsafe extern "system" {
                fn LockFileEx(
                    h_file: isize,
                    dw_flags: u32,
                    dw_reserved: u32,
                    n_number_of_bytes_to_lock_low: u32,
                    n_number_of_bytes_to_lock_high: u32,
                    lp_overlapped: *mut Overlapped,
                ) -> i32;
            }
            if let Ok(meta) = fs::symlink_metadata(path)
                && (meta.file_type().is_symlink() || (check_owner && !meta.is_file()))
            {
                return Err("Untrusted Navi daemon lock".into());
            }
            let file = OpenOptions::new()
                .create(true)
                .truncate(false)
                .read(true)
                .write(true)
                .open(path)
                .map_err(|e| e.to_string())?;
            let mut overlapped: Overlapped = unsafe { std::mem::zeroed() };
            let ok = unsafe {
                LockFileEx(
                    file.as_raw_handle() as isize,
                    LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY,
                    0,
                    1,
                    0,
                    &mut overlapped,
                )
            };
            if ok == 0 {
                return Err("Lock already held".into());
            }
            Ok(Self { _file: file })
        }
    }
}

/// Local IPC stream (Unix domain socket on Unix, authenticated loopback TCP on Windows).
pub struct LocalStream {
    #[cfg(unix)]
    inner: UnixStream,
    #[cfg(windows)]
    inner: TcpStream,
}

impl LocalStream {
    pub fn connect(path: &Path) -> io::Result<Self> {
        #[cfg(unix)]
        {
            Ok(Self {
                inner: UnixStream::connect(path)?,
            })
        }
        #[cfg(windows)]
        {
            let (addr, token) = read_win_descriptor(path)?;
            let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2))?;
            let _ = stream.set_nodelay(true);
            if let Some(tok) = token {
                stream.set_write_timeout(Some(Duration::from_secs(2)))?;
                write!(stream, "AUTH {tok}\n")?;
                stream.flush()?;
            }
            Ok(Self { inner: stream })
        }
    }

    pub fn set_read_timeout(&self, dur: Option<Duration>) -> io::Result<()> {
        self.inner.set_read_timeout(dur)
    }

    pub fn set_write_timeout(&self, dur: Option<Duration>) -> io::Result<()> {
        self.inner.set_write_timeout(dur)
    }

    pub fn try_clone(&self) -> io::Result<Self> {
        Ok(Self {
            inner: self.inner.try_clone()?,
        })
    }

    pub fn shutdown(&self, how: std::net::Shutdown) -> io::Result<()> {
        self.inner.shutdown(how)
    }
}

impl Read for LocalStream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        self.inner.read(buf)
    }
}

impl Write for LocalStream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.inner.write(buf)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

/// Local IPC listener bound to a station socket path (or Windows descriptor file).
pub struct LocalListener {
    #[cfg(unix)]
    inner: UnixListener,
    #[cfg(windows)]
    inner: TcpListener,
    #[cfg(windows)]
    token: String,
    #[cfg(windows)]
    path: PathBuf,
    #[cfg(windows)]
    descriptor: String,
}

impl LocalListener {
    pub fn bind_station(socket: &Path) -> Result<Self> {
        #[cfg(unix)]
        {
            match fs::symlink_metadata(socket) {
                Ok(meta)
                    if meta.file_type().is_socket()
                        && meta.uid() == unsafe { libc::geteuid() } =>
                {
                    fs::remove_file(socket).map_err(|e| e.to_string())?;
                }
                Ok(_) => {
                    return Err("Refusing to replace a non-station entry at the socket path".into());
                }
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Err(e) => return Err(e.to_string()),
            }
            let inner = UnixListener::bind(socket).map_err(|e| e.to_string())?;
            Ok(Self { inner })
        }
        #[cfg(windows)]
        {
            match fs::symlink_metadata(socket) {
                Ok(meta) if meta.file_type().is_file() && !meta.file_type().is_symlink() => {
                    let prefix = fs::read_to_string(socket).unwrap_or_default();
                    if !prefix.starts_with(WIN_IPC_MAGIC) {
                        return Err(
                            "Refusing to replace a non-station entry at the socket path".into(),
                        );
                    }
                    fs::remove_file(socket).map_err(|e| e.to_string())?;
                }
                Ok(_) => {
                    return Err("Refusing to replace a non-station entry at the socket path".into());
                }
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Err(e) => return Err(e.to_string()),
            }
            let listener = TcpListener::bind("127.0.0.1:0").map_err(|e| e.to_string())?;
            let addr = listener.local_addr().map_err(|e| e.to_string())?;
            let mut raw = [0u8; 32];
            random_bytes(&mut raw);
            let token: String = raw.iter().map(|b| format!("{b:02x}")).collect();
            let descriptor = format!("{WIN_IPC_MAGIC}\n{addr}\n{token}\n");
            let mut file = create_private_file(socket).map_err(|e| e.to_string())?;
            file.write_all(descriptor.as_bytes())
                .map_err(|e| e.to_string())?;
            file.flush().map_err(|e| e.to_string())?;
            Ok(Self {
                inner: listener,
                token,
                path: socket.to_path_buf(),
                descriptor,
            })
        }
    }

    /// Cleanup for exits that skip destructors. A leftover Windows endpoint costs
    /// the next launch two seconds because loopback connects retry before failing.
    pub fn retire_on_exit(&self) -> impl FnOnce() + Send + 'static {
        #[cfg(windows)]
        let (path, descriptor) = (self.path.clone(), self.descriptor.clone());
        move || {
            #[cfg(windows)]
            retire_descriptor(&path, &descriptor);
        }
    }

    pub fn accept_authenticated(&self) -> io::Result<LocalStream> {
        #[cfg(unix)]
        {
            let (stream, _) = self.inner.accept()?;
            Ok(LocalStream { inner: stream })
        }
        #[cfg(windows)]
        {
            loop {
                let (stream, _) = self.inner.accept()?;
                let _ = stream.set_nodelay(true);
                let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
                let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
                // Do not consume the first request when TCP coalesces it with AUTH.
                let mut reader = BufReader::with_capacity(1, stream);
                let mut auth_line = String::new();
                let read = (&mut reader).take(256).read_line(&mut auth_line);
                if read.is_err() || auth_line.trim_end_matches(['\r', '\n']).len() > 200 {
                    continue;
                }
                let expected = format!("AUTH {}", self.token);
                let provided = auth_line.trim_end_matches(['\r', '\n']);
                if constant_time_eq(provided.as_bytes(), expected.as_bytes()) {
                    let stream = reader.into_inner();
                    return Ok(LocalStream { inner: stream });
                }
                // Unauthorized loopback caller (e.g., browser CSRF or other user): close and continue.
                let mut stream = reader.into_inner();
                let _ = stream.shutdown(Shutdown::Both);
            }
        }
    }
}

/// Remove the endpoint file only if it still describes this listener.
#[cfg(windows)]
fn retire_descriptor(path: &Path, descriptor: &str) {
    if let Ok(meta) = fs::symlink_metadata(path)
        && meta.file_type().is_file()
        && !meta.file_type().is_symlink()
        && fs::read_to_string(path).ok().as_deref() == Some(descriptor)
    {
        let _ = fs::remove_file(path);
    }
}

#[cfg(windows)]
impl Drop for LocalListener {
    fn drop(&mut self) {
        retire_descriptor(&self.path, &self.descriptor);
    }
}

#[cfg(windows)]
fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (x, y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

#[cfg(windows)]
fn read_win_descriptor(path: &Path) -> io::Result<(SocketAddr, Option<String>)> {
    let text = fs::read_to_string(path)?;
    let mut lines = text.lines();
    if lines.next().unwrap_or_default().trim() != WIN_IPC_MAGIC {
        return Err(io::Error::new(
            io::ErrorKind::ConnectionRefused,
            "Invalid Navi station descriptor",
        ));
    }
    let addr: SocketAddr = lines
        .next()
        .unwrap_or_default()
        .trim()
        .parse()
        .map_err(|_| {
            io::Error::new(
                io::ErrorKind::ConnectionRefused,
                "Invalid Navi station address",
            )
        })?;
    if !addr.ip().is_loopback() {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "Station address must be loopback",
        ));
    }
    let token = lines
        .next()
        .map(str::trim)
        .filter(|t| !t.is_empty())
        .map(str::to_owned);
    Ok((addr, token))
}

/// Checks whether a PID currently exists.
pub fn pid_alive(pid: i64) -> bool {
    if pid <= 1 {
        return false;
    }
    #[cfg(unix)]
    {
        unsafe { libc::kill(pid as i32, 0) == 0 }
    }
    #[cfg(windows)]
    {
        const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
        const STILL_ACTIVE: u32 = 259;
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn OpenProcess(access: u32, inherit: i32, pid: u32) -> isize;
            fn GetExitCodeProcess(handle: isize, exit_code: *mut u32) -> i32;
            fn CloseHandle(handle: isize) -> i32;
        }
        let Ok(pid_u32) = u32::try_from(pid) else {
            return false;
        };
        let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid_u32) };
        if handle == 0 {
            return false;
        }
        let mut code: u32 = 0;
        let ok = unsafe { GetExitCodeProcess(handle, &mut code) };
        unsafe { CloseHandle(handle) };
        ok != 0 && code == STILL_ACTIVE
    }
}

/// Checks whether `pid` is a running Navi worker process.
pub fn pid_is_worker(pid: i32, worker: &str) -> bool {
    if pid <= 1 {
        return false;
    }
    #[cfg(unix)]
    {
        if unsafe { libc::kill(pid, 0) } != 0 {
            return false;
        }
        fs::read(format!("/proc/{pid}/cmdline"))
            .map(|bytes| String::from_utf8_lossy(&bytes).contains(&format!("{worker}.py")))
            .unwrap_or(false)
    }
    #[cfg(windows)]
    {
        let _ = worker;
        if !pid_alive(pid as i64) {
            return false;
        }
        const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn OpenProcess(access: u32, inherit: i32, pid: u32) -> isize;
            fn QueryFullProcessImageNameW(
                handle: isize,
                flags: u32,
                exe_name: *mut u16,
                size: *mut u32,
            ) -> i32;
            fn CloseHandle(handle: isize) -> i32;
        }
        let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid as u32) };
        if handle == 0 {
            return false;
        }
        let mut buf = [0u16; 1024];
        let mut len = buf.len() as u32;
        let ok = unsafe { QueryFullProcessImageNameW(handle, 0, buf.as_mut_ptr(), &mut len) };
        unsafe { CloseHandle(handle) };
        if ok == 0 {
            return false;
        }
        let exe = String::from_utf16_lossy(&buf[..len as usize]).to_ascii_lowercase();
        exe.ends_with("navid.exe") || exe.contains("python")
    }
}

/// Terminates a child process and its descendants.
pub fn kill_process_tree(child: &mut Child) {
    #[cfg(unix)]
    {
        let pid = child.id() as i32;
        if unsafe { libc::kill(-pid, libc::SIGKILL) } != 0 {
            let _ = child.kill();
        }
    }
    #[cfg(windows)]
    {
        let pid = child.id();
        let mut cmd = Command::new("taskkill");
        cmd.args(["/F", "/T", "/PID", &pid.to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        configure_background_command(&mut cmd);
        let _ = cmd.status();
        let _ = child.kill();
    }
}

/// Installs termination handlers (SIGTERM/SIGINT on Unix, console ctrl handler on Windows).
pub fn install_termination_handler(flag: &'static AtomicBool) {
    #[cfg(unix)]
    {
        static FLAG_PTR: std::sync::OnceLock<&'static AtomicBool> = std::sync::OnceLock::new();
        let _ = FLAG_PTR.set(flag);
        extern "C" fn on_sig(_: libc::c_int) {
            if let Some(f) = FLAG_PTR.get() {
                f.store(true, Ordering::SeqCst);
            }
        }
        unsafe {
            libc::signal(
                libc::SIGTERM,
                on_sig as extern "C" fn(libc::c_int) as libc::sighandler_t,
            );
            libc::signal(
                libc::SIGINT,
                on_sig as extern "C" fn(libc::c_int) as libc::sighandler_t,
            );
        }
    }
    #[cfg(windows)]
    {
        static FLAG_PTR: std::sync::OnceLock<&'static AtomicBool> = std::sync::OnceLock::new();
        let _ = FLAG_PTR.set(flag);
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn SetConsoleCtrlHandler(
                handler: Option<extern "system" fn(u32) -> i32>,
                add: i32,
            ) -> i32;
        }
        extern "system" fn on_ctrl(_ctrl_type: u32) -> i32 {
            if let Some(f) = FLAG_PTR.get() {
                f.store(true, Ordering::SeqCst);
                1
            } else {
                0
            }
        }
        unsafe {
            // A launcher can leave Ctrl+C disabled. Terminals would inherit that
            // and ignore interrupts, so turn it back on for this process tree.
            SetConsoleCtrlHandler(None, 0);
            SetConsoleCtrlHandler(Some(on_ctrl), 1);
        }
    }
}

/// Restores default SIGPIPE behavior for short-lived CLI commands on Unix (no-op on Windows).
pub fn reset_sigpipe_default() {
    #[cfg(unix)]
    unsafe {
        libc::signal(libc::SIGPIPE, libc::SIG_DFL);
    }
}

/// Hides console windows when spawning background helper processes on Windows.
pub fn configure_background_command(command: &mut Command) {
    #[cfg(windows)]
    {
        command.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(windows))]
    {
        let _ = command;
    }
}

/// Applies process-group isolation on Unix; no-op (use `CREATE_NO_WINDOW`) on Windows.
pub fn configure_process_group(command: &mut Command) {
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    #[cfg(windows)]
    {
        command.creation_flags(CREATE_NO_WINDOW);
    }
}

/// Returns whether `path` is a regular executable file on the current OS.
pub fn is_executable_file(path: &Path) -> bool {
    let Ok(meta) = fs::metadata(path) else {
        return false;
    };
    if !meta.is_file() {
        return false;
    }
    #[cfg(unix)]
    {
        if meta.mode() & 0o111 == 0 {
            return false;
        }
        let Some(cpath) = std::ffi::CString::new(path.as_os_str().as_bytes()).ok() else {
            return false;
        };
        unsafe { libc::access(cpath.as_ptr(), libc::X_OK) == 0 }
    }
    #[cfg(windows)]
    {
        let Some(ext) = path.extension().and_then(|e| e.to_str()) else {
            return false;
        };
        let dot_ext = format!(".{}", ext.to_ascii_lowercase());
        windows_pathext()
            .iter()
            .any(|candidate| candidate.eq_ignore_ascii_case(&dot_ext))
    }
}

#[cfg(windows)]
fn windows_pathext() -> Vec<String> {
    let raw = std::env::var("PATHEXT").unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".into());
    let mut exts: Vec<String> = raw
        .split(';')
        .map(str::trim)
        .filter(|e| !e.is_empty())
        .map(|e| e.to_ascii_lowercase())
        .collect();
    for fallback in [".exe", ".cmd", ".bat", ".com"] {
        if !exts.iter().any(|e| e == fallback) {
            exts.push(fallback.to_string());
        }
    }
    exts
}

/// Candidate paths for resolving a bare command name inside `dir` (expands `PATHEXT` on Windows).
pub fn resolve_candidates(dir: &Path, name: &str) -> Vec<PathBuf> {
    #[cfg(unix)]
    {
        vec![dir.join(name)]
    }
    #[cfg(windows)]
    {
        let mut out = vec![dir.join(name)];
        let has_ext = Path::new(name).extension().is_some();
        if !has_ext {
            for ext in windows_pathext() {
                out.push(dir.join(format!("{name}{ext}")));
            }
        }
        out
    }
}

/// Encodes a path as a null-terminated UTF-16 vector (Windows helpers).
#[cfg(windows)]
#[allow(dead_code)]
pub fn to_wide_null(s: &std::ffi::OsStr) -> Vec<u16> {
    s.encode_wide().chain(std::iter::once(0)).collect()
}

/// Local calendar clock breakdown for `chief::clock_sentence`.
pub struct LocalTimeParts {
    pub wday: usize,
    pub mon: usize,
    pub mday: u32,
    pub year: i32,
    pub hour: u32,
    pub min: u32,
}

pub fn local_time_parts() -> Option<LocalTimeParts> {
    #[cfg(unix)]
    {
        let seconds = (crate::now() / 1000) as libc::time_t;
        let mut tm: libc::tm = unsafe { std::mem::zeroed() };
        if unsafe { libc::localtime_r(&seconds, &mut tm) }.is_null() {
            return None;
        }
        Some(LocalTimeParts {
            wday: tm.tm_wday.clamp(0, 6) as usize,
            mon: tm.tm_mon.clamp(0, 11) as usize,
            mday: tm.tm_mday.max(1) as u32,
            year: tm.tm_year + 1900,
            hour: tm.tm_hour.clamp(0, 23) as u32,
            min: tm.tm_min.clamp(0, 59) as u32,
        })
    }
    #[cfg(windows)]
    {
        #[repr(C)]
        struct SystemTime {
            year: u16,
            month: u16,
            day_of_week: u16,
            day: u16,
            hour: u16,
            minute: u16,
            second: u16,
            milliseconds: u16,
        }
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetLocalTime(lp_system_time: *mut SystemTime);
        }
        let mut st: SystemTime = unsafe { std::mem::zeroed() };
        unsafe { GetLocalTime(&mut st) };
        Some(LocalTimeParts {
            wday: (st.day_of_week as usize).min(6),
            mon: st.month.saturating_sub(1).min(11) as usize,
            mday: st.day as u32,
            year: st.year as i32,
            hour: (st.hour as u32).min(23),
            min: (st.minute as u32).min(59),
        })
    }
}

/// Builds a detached OS command to open an HTTP(S) URL.
pub fn open_url_command(url: &str) -> Command {
    #[cfg(windows)]
    {
        let mut cmd = Command::new("rundll32.exe");
        cmd.args(["url.dll,FileProtocolHandler", url]);
        cmd
    }
    #[cfg(not(windows))]
    {
        let mut cmd = Command::new("xdg-open");
        cmd.arg(url);
        cmd
    }
}

/// Builds a detached OS command to open a local file or folder.
pub fn open_path_command(path: &Path) -> Command {
    #[cfg(windows)]
    {
        let mut cmd = Command::new("explorer.exe");
        cmd.arg(path);
        cmd
    }
    #[cfg(not(windows))]
    {
        let mut cmd = Command::new("xdg-open");
        cmd.arg(path);
        cmd
    }
}

/// Locates Firefox on Windows/Unix for the separate `navi-agent` profile launch.
pub fn find_firefox() -> PathBuf {
    #[cfg(windows)]
    {
        for candidate in [
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
        ] {
            let p = PathBuf::from(candidate);
            if p.is_file() {
                return p;
            }
        }
        PathBuf::from("firefox.exe")
    }
    #[cfg(not(windows))]
    {
        PathBuf::from("firefox")
    }
}
