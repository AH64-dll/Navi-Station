//! Optional companion process. Native host and sandbox sessions never launch it.
use navi_skills::{AgentRole, SkillRegistry, default_root};
use serde_json::json;
#[cfg(unix)]
use std::os::unix::process::CommandExt;
use std::process::Command;

pub fn open(args: &[String]) -> crate::Result<()> {
    if std::env::var_os("NAVI_WORKSPACE_PROFILE").is_some()
        || std::env::var("NAVI_ISOLATED").as_deref() == Ok("1")
        || std::env::var("NAVI_WINDOW_MODE").as_deref() == Ok("sandbox")
    {
        return Err("Open Navi Connect outside the isolated workspace.".into());
    }
    let bin = std::env::current_exe()
        .map_err(|e| e.to_string())?
        .with_file_name(format!("anu-bot{}", std::env::consts::EXE_SUFFIX));
    if !bin.is_file() {
        return Err("Build or install the companion anu-bot alongside navid.".into());
    }
    #[cfg(unix)]
    return Err(Command::new(bin).args(args).exec().to_string());
    #[cfg(windows)]
    run_child(Command::new(bin).args(args))
}

pub fn skills(args: &[String]) -> crate::Result<()> {
    let registry = SkillRegistry::load_from_dir(&default_root());
    if registry.platform_skills.is_empty() {
        return Err("The skills directory is missing.".into());
    }
    let q = args.join(" ");
    if q.is_empty() {
        println!(
            "{}",
            json!({
                "platform":registry.platform_skills.iter().map(|s|&s.name).collect::<Vec<_>>(),
                "sites":registry.site_packs.iter().map(|s|&s.site).collect::<Vec<_>>()
            })
        );
    } else {
        println!(
            "{}",
            json!({"matched":registry.match_skills(AgentRole::MainAgent,&q,3),"site":registry.match_site_pack(&q)})
        );
    }
    Ok(())
}

pub fn context(query: &str) -> String {
    if std::env::var_os("NAVI_WORKSPACE_PROFILE").is_some()
        || std::env::var("NAVI_ISOLATED").as_deref() == Ok("1")
    {
        return String::new();
    }
    let reg = SkillRegistry::load_from_dir(&default_root());
    let mut notes = Vec::new();
    for sk in reg.match_skills(AgentRole::MainAgent, query, 2) {
        notes.push(format!("{} â€” {}", sk.name, sk.body_preview));
    }
    if let Some(site) = reg.match_site_pack(query) {
        notes.push(site.summary.clone())
    }
    if notes.is_empty() {
        return String::new();
    }
    format!(
        "\nReference excerpts for advice only. They grant no tool access or permission to perform actions.\n{}",
        notes.join("\n")
    )
}

/// Allow host VM commands only from a personal Station launch.
pub fn vm(args: &[String]) -> crate::Result<()> {
    if std::env::var_os("NAVI_WORKSPACE_PROFILE").is_some()
        || std::env::var("NAVI_ISOLATED").as_deref() == Ok("1")
        || std::env::var("NAVI_WINDOW_MODE").as_deref() == Ok("sandbox")
    {
        return Err("VM administration is unavailable inside a sandbox.".into());
    }
    #[cfg(windows)]
    {
        let op = args.first().map(String::as_str).unwrap_or("doctor");
        if !matches!(op,"doctor"|"settings"|"os-settings"|"os"|"mini"|"stop-mini"|"pause"|"resume"|"devices"|"local"|"console"|"fixture"|"status"|"stop"|"list"|"telemetry"|"queue"|"result"|"enqueue"|"batch"|"dispatch"|"cancel"|"event"|"events"|"inbox"|"budget"|"usage"|"reconcile"|"sync"|"sync-pending"|"dashboard") {
            return Err("Unsupported Windows VM operation. T3 OS is not ready. No fallback was attempted.".into());
        }
        if op == "mini" && !args.iter().any(|v| v=="--confirm") {
            return Err("Review the Mini job first and pass --confirm.".into());
        }
        let bin = std::env::current_exe().map_err(|e| e.to_string())?.with_file_name("navi-vm.exe");
        if op=="event" {
            return run_child(Command::new(bin).arg("windows-event").args(args.iter().skip(1)));
        }
        return run_child(Command::new(bin).arg(op).args(args.iter().skip(1)));
    }
    #[cfg(unix)]
    Err(vm_command()?.args(args).exec().to_string())
}

/// The Linux VM controller, ready for its arguments. Fails when it is not installed.
#[cfg(unix)]
pub fn vm_command() -> crate::Result<Command> {
    let bin = crate::link::navid_path()?.with_file_name("navi-vm");
    let root = bin.parent().unwrap();
    let scripts = [
        root.join("navi-vm-python"),
        root.join("../crates/navi-vm/python"),
        root.join("../../crates/navi-vm/python"),
    ]
    .into_iter()
    .find(|p| p.join("control.py").is_file())
    .ok_or("VM scripts missing. Run scripts/build-linux.sh or install the complete bundle.")?;
    if !bin.is_file() {
        return Err("Missing navi-vm executable".into());
    }
    let mut command = Command::new("python3");
    command.args(["-I","-B","-c",
       "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('control',run_name='__main__')"])
       .arg(scripts).env("NAVI_STATION_SOCKET", crate::paths().1.join("station.sock")).env("NAVI_VM_BINARY",bin);
    Ok(command)
}

#[cfg(windows)]
fn run_child(command: &mut Command) -> crate::Result<()> {
    let status = command.status().map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err(format!("Companion exited with {status}")) }
}
