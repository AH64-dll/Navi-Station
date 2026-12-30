//! Finds the Python interpreter that runs the host tools.
use std::path::{Path, PathBuf};

/// Windows puts a Store shortcut named python.exe in WindowsApps, and the
/// python.org installer leaves PATH alone unless asked. Prefer a real
/// interpreter on PATH, then the standard install folders, then the shortcut,
/// which also serves Python installed from the Store.
pub fn find() -> PathBuf {
    if !cfg!(windows) {
        return "python3".into();
    }
    // The installer ships a private copy next to the program.
    if let Some(own) = std::env::current_exe().ok().map(|p| p.with_file_name("python").join("python.exe"))
        && own.is_file()
    {
        return own;
    }
    let folder = |name| std::env::var_os(name).map(PathBuf::from);
    let path: Vec<_> = std::env::var_os("PATH")
        .map(|p| std::env::split_paths(&p).collect())
        .unwrap_or_default();
    search(&path, folder("LOCALAPPDATA").as_deref(), folder("ProgramFiles").as_deref())
        .unwrap_or_else(|| "python.exe".into())
}

fn search(path: &[PathBuf], local: Option<&Path>, programs: Option<&Path>) -> Option<PathBuf> {
    let shortcut = |p: &Path| p.to_string_lossy().to_ascii_lowercase().replace('/', "\\").contains("\\microsoft\\windowsapps");
    let on_path = path.iter().filter(|p| p.is_absolute() && !shortcut(p)).map(|p| p.join("python.exe"));
    let mut installed: Vec<(u32, PathBuf)> = [local.map(|p| p.join("Programs\\Python")), programs.map(Path::to_owned)]
        .into_iter()
        .flatten()
        .filter_map(|p| std::fs::read_dir(p).ok())
        .flatten()
        .flatten()
        .filter_map(|e| {
            let version = e.file_name().to_str()?.strip_prefix("Python3")?.parse().ok()?;
            (version >= 11).then(|| (version, e.path().join("python.exe")))
        })
        .collect();
    installed.sort_by_key(|(version, _)| std::cmp::Reverse(*version));
    on_path
        .chain(installed.into_iter().map(|(_, p)| p))
        .chain(local.map(|p| p.join("Python\\bin\\python.exe")))
        .find(|p| p.is_file())
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;

    #[test]
    fn skips_the_store_shortcut_and_prefers_path_then_newest() -> std::io::Result<()> {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let make = |p: &str| -> std::io::Result<PathBuf> {
            let dir = root.join(p);
            std::fs::create_dir_all(&dir)?;
            std::fs::write(dir.join("python.exe"), "")?;
            Ok(dir)
        };
        let shortcut = make("Microsoft\\WindowsApps")?;
        let path = [shortcut, PathBuf::from("relative")];
        assert_eq!(search(&path, Some(&root), None), None);
        let manager = make("Python\\bin")?;
        assert_eq!(search(&path, Some(&root), None), Some(manager.join("python.exe")));
        make("Programs\\Python\\Python39")?;
        make("Programs\\Python\\Python311")?;
        let newest = make("Programs\\Python\\Python314")?;
        assert_eq!(search(&path, Some(&root), None), Some(newest.join("python.exe")));
        let chosen = make("chosen")?;
        assert_eq!(search(&[path[0].clone(), chosen.clone()], Some(&root), None), Some(chosen.join("python.exe")));
        std::fs::remove_dir_all(root)
    }
}
