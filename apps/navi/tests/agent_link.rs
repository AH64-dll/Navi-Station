use serde_json::{Value, json};
use std::{
    io::Write,
    process::{Command, Stdio},
};
const ID: &str = "prj-0123abcd";
fn test_home() -> std::path::PathBuf {
    std::env::temp_dir().join("navi-synthetic-home")
}
fn test_runtime() -> std::path::PathBuf {
    std::env::temp_dir().join("navi-no-station-here")
}
fn cmd() -> Command {
    let mut c = Command::new(env!("CARGO_BIN_EXE_navid"));
    c.env_clear()
        .env("HOME", test_home())
        .env("NAVI_RUNTIME_DIR", test_runtime());
    #[cfg(windows)]
    {
        for key in ["TEMP", "TMP", "SYSTEMROOT"] {
            if let Some(val) = std::env::var_os(key) {
                c.env(key, val);
            }
        }
    }
    c
}
#[test]
fn scoped_manifest_antigravity() {
    for name in ["agy", "antigravity"] {
        let o = cmd()
            .args(["link", name, "--project-id", ID])
            .output()
            .unwrap();
        assert!(o.status.success());
        let stdout = String::from_utf8(o.stdout).unwrap();
        let raw = stdout
            .lines()
            .find(|l| l.trim_start().starts_with('{'))
            .unwrap();
        let v: Value = serde_json::from_str(raw).unwrap();
        let a = &v["mcpServers"]["navi"];
        assert!(std::path::Path::new(a["command"].as_str().unwrap()).is_absolute());
        assert_eq!(a["args"], json!(["mcp", "--project-id", ID]));
        assert_eq!(
            a["env"],
            json!({"NAVI_HARNESS":"antigravity","NAVI_RUNTIME_DIR":test_runtime().to_string_lossy()})
        );
        assert_eq!(a.as_object().unwrap().len(), 3);
    }
}
#[test]
fn explicit_binding_required() {
    for id in [
        "bad",
        "<REPLACE_WITH_PROJECT_ID>",
        "prj-000000000",
        "prj-zzzzzzzz",
    ] {
        assert!(
            !cmd()
                .args(["mcp", "--project-id", id])
                .output()
                .unwrap()
                .status
                .success()
        );
    }
    assert!(
        !cmd()
            .env_remove("NAVI_RUNTIME_DIR")
            .args(["mcp", "--project-id", ID])
            .output()
            .unwrap()
            .status
            .success()
    );
    assert!(
        !cmd()
            .env("NAVI_RUNTIME_DIR", "relative/path")
            .args(["mcp", "--project-id", ID])
            .output()
            .unwrap()
            .status
            .success()
    );
}
#[test]
fn real_pipes_handshake_inventory_and_refusals() {
    // A private workspace never gets the virtual machine tools, installed or not.
    for isolated in [true, false] {
        handshake_inventory_and_refusals(isolated);
    }
}
fn handshake_inventory_and_refusals(isolated: bool) {
    let mut c = cmd()
        .envs(isolated.then_some(("NAVI_ISOLATED", "1")))
        .args(["mcp", "--project-id", ID])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut w = c.stdin.take().unwrap();
    for request in [
        json!({"jsonrpc":"2.0","id":1,"method":"tools/list"}),
        json!({"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}}}),
        json!({"jsonrpc":"2.0","method":"notifications/initialized"}),
        json!({"jsonrpc":"2.0","id":3,"method":"tools/list"}),
        json!({"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"navi_progress","arguments":{"project":"other"}}}),
        json!({"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"shell","arguments":{}}}),
        json!({"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"navi_progress","arguments":{}}}),
        json!({"jsonrpc":"2.0","id":7,"method":"ping"}),
    ] {
        writeln!(w, "{request}").unwrap();
    }
    drop(w);
    let out = c.wait_with_output().unwrap();
    assert!(out.status.success());
    let parsed: Vec<Value> = String::from_utf8(out.stdout)
        .unwrap()
        .lines()
        .map(|x| serde_json::from_str(x).unwrap())
        .collect();
    assert_eq!(parsed.len(), 7);
    assert_eq!(parsed[0]["error"]["code"], -32600);
    assert_eq!(parsed[1]["result"]["protocolVersion"], "2025-11-25");
    let tools = parsed[2]["result"]["tools"].as_array().unwrap();
    let names: Vec<_> = tools.iter().map(|t| t["name"].as_str().unwrap()).collect();
    let progress = ["navi_progress", "navi_report_progress", "navi_track_task"];
    let machines = ["navi_run_in_vm", "navi_vm_result", "navi_os_run", "navi_os_output", "navi_os_computer"];
    assert_eq!(names[..3], progress);
    // The others appear only where Navi VM was built or installed next to navid.
    assert!(names.len() == 3 || (!isolated && names[3..] == machines), "{names:?}");
    assert!(
        tools
            .iter()
            .all(|t| t["inputSchema"]["properties"].get("project").is_none())
    );
    for r in &parsed[3..6] {
        assert_eq!(r["result"]["isError"], true);
    }
    assert!(
        parsed[5]["result"]["content"][0]["text"]
            .as_str()
            .unwrap()
            .starts_with("Selected Navi project:")
    );
    assert_eq!(parsed[6]["result"], json!({}));
}
