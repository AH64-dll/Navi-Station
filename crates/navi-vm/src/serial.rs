//! Dedicated virtio-serial adapter for the Windows QEMU backend.
//! No IP socket or shared host filesystem. The fixed opening marker only
//! synchronizes the port. The existing per-boot mutual TLS authenticates it.
use anyhow::{Result, ensure};
use std::fs::{File, OpenOptions};

const READY: &[u8; 12] = b"NAVI-PORT-1\n";

#[cfg(target_os = "linux")]
fn virtio_port_present(expected: &str) -> bool {
    let Ok(entries) = std::fs::read_dir("/sys/class/virtio-ports") else {
        return false;
    };
    for entry in entries.flatten() {
        if let Ok(name) = std::fs::read_to_string(entry.path().join("name")) {
            if name.trim() == expected {
                return true;
            }
        }
    }
    false
}

#[cfg(target_os = "linux")]
pub fn guest() -> Result<Option<File>> {
    use std::io::Write;
    use std::os::unix::fs::{FileTypeExt, OpenOptionsExt};
    use std::path::Path;
    let path = Path::new("/dev/virtio-ports/org.navi.worker");
    let marker = Path::new("/etc/udev/rules.d/91-navi-worker.rules");
    if !marker.try_exists()? {
        return Ok(None);
    }
    // Universal Navi OS images ship 91-navi-worker.rules natively so one image
    // boots on both Windows WHPX (virtio-serial) and Linux KVM (AF_VSOCK).
    // Only wait for virtio-serial when the kernel exposed the org.navi.worker
    // port; otherwise fall through cleanly to AF_VSOCK when /dev/vsock exists.
    if !virtio_port_present("org.navi.worker") && Path::new("/dev/vsock").try_exists()? {
        return Ok(None);
    }
    for _ in 0..150 {
        if path.try_exists()? {
            let mut stream = OpenOptions::new()
                .read(true)
                .write(true)
                .custom_flags(libc::O_NOCTTY)
                .open(path)?;
            ensure!(
                stream.metadata()?.file_type().is_char_device(),
                "expected guest port"
            );
            stream.write_all(READY)?;
            stream.flush()?;
            return Ok(Some(stream));
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    anyhow::bail!("Navi virtio port did not appear")
}

#[cfg(windows)]
pub fn host(generation: &str, pid: u32) -> Result<File> {
    use std::io::Read;
    use std::os::windows::fs::OpenOptionsExt;
    use std::os::windows::io::AsRawHandle;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetNamedPipeServerProcessId(handle: *mut std::ffi::c_void, pid: *mut u32) -> i32;
    }
    ensure!(
        pid != 0 && generation.len() == 32 && generation.bytes().all(|c| c.is_ascii_hexdigit()),
        "invalid virtual machine identity"
    );
    let name = format!(r"\\.\pipe\navi-t3-{generation}");
    let mut stream = OpenOptions::new()
        .read(true)
        .write(true)
        .security_qos_flags(0x00010000)
        .open(name)?;
    let mut server = 0;
    // The borrowed handle remains valid for the duration of the call.
    let ok = unsafe { GetNamedPipeServerProcessId(stream.as_raw_handle(), &mut server) };
    ensure!(ok != 0 && server == pid, "unexpected guest transport owner");
    let mut marker = [0; READY.len()];
    stream.read_exact(&mut marker)?;
    ensure!(&marker == READY, "unexpected guest transport header");
    Ok(stream)
}
