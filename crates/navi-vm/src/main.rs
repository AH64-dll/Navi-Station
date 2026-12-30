//! Single-job VM supervisor and guest entry points.
use anyhow::{Context, Result, bail, ensure};
use navi_vm::{interpreter, ledger::Ledger, planner, resources, tls, wire::Job};
use serde_json::{Value, json};
use std::{
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};
#[cfg(target_os="linux")]
use navi_vm::vsock;
mod exchange;
mod serial;
const PORT: u32 = 48102;
fn now() -> Result<u64> {
    Ok(SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs())
}
fn py(script: &str, input: &Value) -> Result<Vec<u8>> {
    let mut child = Command::new(interpreter::find())
        .args(["-I", "-B", "-c", script])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()?;
    let result = serde_json::to_writer(child.stdin.take().unwrap(), input);
    let out = child.wait_with_output()?;
    result?;
    ensure!(
        out.status.success() && out.stdout.len() <= 2 * 1024 * 1024,
        "worker or verification failed"
    );
    Ok(out.stdout)
}
fn execute(job: &Job) -> Result<Value> {
    let script = match job.kind.as_str() {
        "fixture" => concat!(
            include_str!("../python/fixture.py"),
            "\n", include_str!("../python/graphics.py"),
            "\nimport sys\nresult=run()\nif json.load(sys.stdin)['goal']=='Navi graphics check': result['graphics']=graphics()\nprint(json.dumps(result))"
        ),
        "text" => concat!(include_str!("../python/providers.py"), "\nguest_main()"),
        "shell" => include_str!("../python/guest_shell.py"),
        _ => bail!("unrecognized capability"),
    };
    Ok(serde_json::from_slice(&py(script, &json!(job))?)?)
}
fn verify(job: &Job, result: &Value, dir: &Path) -> Result<Value> {
    let (ext, data) = match job.kind.as_str() {
        "fixture" => (
            "png",
            py(
                concat!(
                    include_str!("../python/verify.py"),
                    "\nimport sys,json;sys.stdout.buffer.write(verify(json.load(sys.stdin)))"
                ),
                result,
            )?,
        ),
        "python" | "shell" => {
            ensure!(
                result["id"] == job.id && result["generation"] == job.generation,
                "invalid guest identity"
            );
            ensure!(
                result["exit"].is_i64()
                    && result["kernel"].is_string()
                    && result["output"].as_str().is_some_and(|s| s.len() <= 98304),
                "invalid guest result"
            );
            ("json", serde_json::to_vec_pretty(result)?)
        }
        "text" => {
            let text = result["text"].as_str().context("missing text")?;
            ensure!(
                !text.trim().is_empty() && text.len() <= 65536,
                "text length"
            );
            ("txt", text.as_bytes().to_owned())
        }
        _ => bail!("unknown job"),
    };
    let output = dir.join(format!("{}.{}", job.id, ext));
    let mut f = fs::File::create_new(&output)?;
    f.write_all(&data)?;
    f.sync_all()?;
    if job.kind=="fixture" && job.goal=="Navi graphics check" {
        let report=result["graphics"].as_str().context("missing guest graphics report")?;
        ensure!(report.len()<=1536,"oversized graphics report");
        return Ok(json!({"artifact":output,"verification":"title and PNG structure","graphics":report}));
    }
    Ok(
        json!({"artifact":output,"verification":if ext=="png"{"title and PNG structure"}else if ext=="json"{"guest identity and output format"}else{"text format only"}}),
    )
}
fn run(
    db: &mut Ledger,
    dir: &Path,
    job: &Job,
    channel: impl FnOnce() -> Result<Box<dyn Stream>>,
) -> Result<Value> {
    tracked(db, dir, job, || {
        ensure!(job.kind != "python", "Python tasks require Mini");
        let mut stream = channel()?;
        exchange::exchange(&mut stream, job)
    })
}

fn tracked(
    db: &mut Ledger,
    dir: &Path,
    job: &Job,
    work: impl FnOnce() -> Result<Value>,
) -> Result<Value> {
    job.validate(&job.generation, now()?)?;
    ensure!(
        db.submit(
            &job.id,
            &json!({"kind":job.kind,"generation":job.generation,"deadline":job.deadline})
                .to_string()
        )?,
        "duplicate job"
    );
    let mut state = "queued";
    let outcome = (|| {
        db.transition(&job.id, state, "starting", "connecting")?;
        state = "starting";
        db.transition(&job.id, state, "running", "worker started")?;
        state = "running";
        let result = work()?;
        db.transition(&job.id, state, "verifying", "received")?;
        state = "verifying";
        job.validate(&job.generation, now()?)?;
        let receipt = verify(job, &result, dir)?;
        if job.kind == "python" && result["exit"].as_i64() != Some(0) {
            db.transition(
                &job.id,
                state,
                "failed",
                "Python returned a nonzero exit code, see saved receipt",
            )?;
        } else {
            db.transition(&job.id, state, "completed", "artifact saved")?;
        }
        Ok(receipt)
    })();
    if outcome.is_err() && state != "queued" {
        db.transition(&job.id, state, "failed", "check VM or evidence")?;
    }
    outcome
}
trait Stream: Read + Write {}
impl<T: Read + Write> Stream for T {}
fn input() -> Result<Value> {
    bounded_input(8192)
}
fn bounded_input(max: u64) -> Result<Value> {
    let mut buf = Vec::new();
    std::io::stdin().take(max + 1).read_to_end(&mut buf)?;
    ensure!(buf.len() as u64 <= max, "oversized request");
    Ok(serde_json::from_slice(&buf)?)
}
fn main() -> Result<()> {
    // This executable owns its process. All files are private by default.
    #[cfg(unix)]
    unsafe {
        libc::umask(0o077);
    }
    let argv: Vec<_> = std::env::args().skip(1).collect();
    let args: Vec<_> = argv.iter().map(String::as_str).collect();
    #[cfg(windows)]
    if matches!(args.first(),Some(&("queue"|"result"|"enqueue"|"batch"|"dispatch"|"cancel"|"windows-event"|"events"|"inbox"|"budget"|"usage"|"reconcile"|"sync"|"sync-pending"|"dashboard"))) {
        let helper=std::env::current_exe()?.with_file_name("t3").join("windows_queue.py");
        ensure!(helper.is_file(),"Windows queue tools are missing");
        let op=if args[0]=="windows-event" {"event"} else {args[0]};
        let status=Command::new(interpreter::find()).args(["-I","-B"]).arg(helper).arg(op).args(&args[1..]).status()?;
        ensure!(status.success(),"Windows queue operation failed");
        return Ok(());
    }
    #[cfg(windows)]
    if args.first()==Some(&"os") {
        let helper=std::env::current_exe()?.with_file_name("t3").join("navi_machine.py");
        ensure!(helper.is_file(),"Navi OS tools are missing");
        let status=Command::new(interpreter::find()).args(["-I","-B"]).arg(helper).args(&args[1..]).status()?;
        ensure!(status.success(),"Navi OS request failed");
        return Ok(());
    }
    #[cfg(windows)]
    if matches!(args.first(),Some(&("console"|"fixture"|"status"|"stop"|"telemetry"))) || args.as_slice()==["list"] {
        let helper=std::env::current_exe()?.with_file_name("t3").join("t3_browser.py");
        ensure!(helper.is_file(),"T3 host tools are missing");
        let status=Command::new(interpreter::find()).args(["-I","-B"]).arg(helper).args(&argv).status()?;
        ensure!(status.success(),"T3 controller failed");
        return Ok(());
    }
    #[cfg(windows)]
    if matches!(args.first(), Some(&("doctor" | "settings" | "os-settings" | "pause" | "resume" | "stop-mini" | "local" | "devices")))
        || (args.first() == Some(&"mini") && (args.len() != 2 || args[1].starts_with('-'))) {
        let script = concat!(include_str!("../python/tuning.py"), "\n",
                             include_str!("../python/navi_os_settings.py"), "\n",
                             include_str!("../python/windows_gpu.py"), "\n", include_str!("../python/windows_controller.py"));
        // Together these are longer than the Windows command-line limit.
        let file = std::env::temp_dir().join(format!("navi-vm-{}.py", uuid::Uuid::new_v4().simple()));
        fs::OpenOptions::new().write(true).create_new(true).open(&file)?.write_all(script.as_bytes())?;
        let status = Command::new(interpreter::find()).args(["-I","-B"]).arg(&file)
            .arg(std::env::current_exe()?).args(&argv).status();
        let _ = fs::remove_file(&file);
        let status = status?;
        ensure!(status.success(), "Windows VM controller failed");
        return Ok(());
    }
    let out = match args.as_slice() {
        #[cfg(target_os="linux")]
        ["guest", root] => {
            let root = Path::new(root);
            let generation = fs::read_to_string(root.join("generation.txt"))?;
            let channel = match serial::guest()? {
                Some(port) => port,
                None => vsock::accept(PORT)?,
            };
            let mut stream = tls::server(channel, root)?;
            exchange::serve(&mut stream, generation.trim(), execute)?;
            return Ok(());
        }
        ["policy"] => {
            let (a, g, c, h, p, r) = serde_json::from_value(input()?)?;
            json!(resources::decide(a, g, c, h, p, r))
        }
        ["doctor"] => {
            serde_json::from_slice(&py(include_str!("../python/preflight.py"), &json!(null))?)?
        }
        [cmd, dir, rest @ ..] if matches!(*cmd, "event" | "observe") => {
            let dir = PathBuf::from(dir);
            fs::create_dir_all(&dir)?;
            let mut db = rusqlite::Connection::open(dir.join("events.sqlite"))?;
            db.busy_timeout(std::time::Duration::from_secs(3))?;
            match (*cmd, rest) {
                ("event", [limit]) => {
                    planner::route(&mut db, &input()?, now()? as i64, limit.parse()?)?
                }
                ("observe", []) => {
                    let data = bounded_input(512 * 1024)?;
                    let events = data.as_array().context("expected event array")?;
                    json!(planner::observe(&mut db, events, now()? as i64)?)
                }
                _ => bail!("expected event DIR LIMIT or observe DIR"),
            }
        }
        [cmd, dir, rest @ ..] => {

            let dir = PathBuf::from(dir);
            fs::create_dir_all(&dir)?;
            let lock = fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(false)
                .open(dir.join("lock"))?;
            if *cmd != "list" {
                ensure!(
                    lock.try_lock().is_ok(),
                    "busy"
                );
            }
            let mut db = Ledger::open(&dir.join("jobs.sqlite"))?;
            match (*cmd, rest) {
                ("list", []) => db.list()?,
                ("recover", []) => json!({"interrupted":db.recover()?}),
                ("mini", []) => {
                    let job: Job = serde_json::from_value(bounded_input(512 * 1024)?)?;
                    ensure!(
                        job.kind == "python"
                            && dir.file_name().and_then(|n| n.to_str())
                                == Some(job.generation.as_str()),
                        "invalid software job"
                    );
                    tracked(&mut db, &dir, &job, || {
                        let script = concat!(
                            include_str!("../python/mini_image.py"),
                            "\n",
                            "import sys",
                            "\nprint(json.dumps(launch(json.load(sys.stdin))))"
                        );
                        Ok(serde_json::from_slice(&py(script, &json!(job))?)?)
                    })?
                }
                #[cfg(windows)]
                ("send-port", [pid]) => {
                    let generation = fs::read_to_string(dir.join("generation.txt"))?;
                    let job: Job = serde_json::from_value(bounded_input(512 * 1024)?)?;
                    job.validate(generation.trim(), now()?)?;
                    let host = dir.join("host");
                    run(&mut db, &dir, &job, || {
                        let port = serial::host(&job.generation, pid.parse()?)?;
                        Ok(Box::new(tls::client(port, &host)?))
                    })?
                }
                #[cfg(target_os="linux")]
                ("send", [cid]) => {
                    let generation = fs::read_to_string(dir.join("generation.txt"))?;
                    let job: Job = serde_json::from_value(bounded_input(512 * 1024)?)?;
                    job.validate(generation.trim(), now()?)?;
                    let host = dir.join("host");
                    run(&mut db, &dir, &job, || {
                        Ok(Box::new(tls::client(
                            vsock::wait_for_worker(cid.parse()?, PORT)?,
                            &host,
                        )?))
                    })?
                }
                _ => bail!("expected list, recover, event DIR LIMIT or send DIR CID"),
            }
        }
        _ => bail!(
            "navi-vm doctor | policy | list DIR | recover DIR | event DIR LIMIT | send DIR CID | guest DIR"
        ),
    };
    println!("{}", out);
    Ok(())
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::net::UnixStream;
    #[test]
    fn wrong_job_is_rejected() -> Result<()> {
        let mut db = Ledger::open(Path::new(":memory:"))?;
        let job = Job {
            id: "job".into(),
            generation: "a".repeat(32),
            kind: "fixture".into(),
            goal: "check".into(),
            deadline: now()? + 60,
        };
        let (a, mut b) = UnixStream::pair()?;
        let worker = std::thread::spawn(move || {
            let _: Job = navi_vm::wire::recv(&mut b).unwrap();
            navi_vm::wire::send(
                &mut b,
                &json!({"id":"other","generation":"a".repeat(32),"result":{}}),
            )
            .unwrap();
        });
        assert!(run(&mut db, Path::new("."), &job, || Ok(Box::new(a))).is_err());
        worker.join().unwrap();
        assert_eq!(db.list()?[0]["state"], "failed");
        assert!(
            run(&mut db, Path::new("."), &job, || panic!(
                "duplicate dispatched"
            ))
            .is_err()
        );
        Ok(())
    }

    #[test]
    #[ignore = "needs Python, Blood Browser and OpenSSL"]
    fn browser_over_tls() -> Result<()> {
        let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let cmd = Command::new(interpreter::find())
            .args([
                "-B",
                "-c",
                "from certificates import issue; import sys; issue(sys.argv[1])",
            ])
            .arg(&dir)
            .current_dir("python")
            .status()?;
        ensure!(cmd.success(), "certificate creation");
        let mut db = Ledger::open(&dir.join("jobs.sqlite"))?;
        let job = Job {
            id: "browser".into(),
            generation: "a".repeat(32),
            kind: "fixture".into(),
            goal: "check".into(),
            deadline: now()? + 90,
        };
        let (a, b) = UnixStream::pair()?;
        for s in [&a, &b] {
            s.set_read_timeout(Some(std::time::Duration::from_secs(45)))?;
        }
        let guest = dir.join("guest");
        let worker = std::thread::spawn(move || {
            exchange::serve(&mut tls::server(b, &guest)?, &"a".repeat(32), execute)
        });
        let receipt = run(&mut db, &dir, &job, || {
            Ok(Box::new(tls::client(a, &dir.join("host"))?))
        })?;
        worker.join().unwrap()?;
        assert_eq!(db.list()?[0]["state"], "completed");
        assert!(fs::metadata(receipt["artifact"].as_str().unwrap())?.len() > 100);
        drop(db);
        fs::remove_dir_all(dir)?;
        Ok(())
    }
}
