use serde_json::Value;
use std::{
    io::{self, BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    process::{Command, Stdio},
    sync::mpsc::{self, Sender},
    thread,
};

fn launch() -> Command {
    let dir = std::env::current_exe()
        .unwrap()
        .parent()
        .unwrap()
        .to_owned();
    let frozen = dir.join("worker").join("DaListenerWorker.exe");
    if frozen.is_file() {
        return Command::new(frozen);
    }
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap();
    let mut cmd = Command::new(root.join(".venv/Scripts/python.exe"));
    cmd.current_dir(root)
        .args(["-m", "dalistener.native_worker"]);
    cmd
}

pub fn start(request: Value, notify: impl Fn(Value) + Send + 'static) -> Sender<Value> {
    let (tx, rx) = mpsc::channel::<Value>();
    tx.send(request).unwrap();
    thread::spawn(move || {
        let run = || -> io::Result<()> {
            let mut child = launch()
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .creation_flags(0x08000000)
                .spawn()?;
            let _job = super::windows::Job::guard(&child);
            let mut pipe = child.stdin.take().unwrap();
            thread::spawn(move || {
                for message in rx {
                    if writeln!(pipe, "{message}").is_err() || message["cmd"] == "stop" {
                        break;
                    }
                }
            });
            for line in BufReader::new(child.stdout.take().unwrap())
                .lines()
                .map_while(Result::ok)
            {
                if let Ok(event) = serde_json::from_str(&line) {
                    notify(event);
                }
            }
            if !child.wait()?.success() {
                return Err(io::Error::other("Worker exited"));
            }
            Ok(())
        };
        if run().is_err() {
            notify(
                serde_json::json!({"kind":"error","text":"Worker unavailable. Check your installation."}),
            );
        }
        notify(serde_json::json!({"kind":"done"}));
    });
    tx
}
