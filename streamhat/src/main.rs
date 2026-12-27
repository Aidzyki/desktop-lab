mod feed;
use feed::Feed;
use serde_json::{json, Value};
use std::{
    fs,
    io::{self, BufRead, BufReader, Read},
    os::unix::{
        fs::PermissionsExt,
        net::{UnixListener, UnixStream},
    },
    path::PathBuf,
    process::{Command, Stdio},
    sync::Arc,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use tiny_http::{Header, Response, Server};
fn runtime() -> PathBuf {
    PathBuf::from(std::env::var_os("XDG_RUNTIME_DIR").expect("missing XDG_RUNTIME_DIR"))
}
fn socket() -> PathBuf {
    runtime().join("streamhat/events.sock")
}
fn hud() -> io::Result<()> {
    let stream = UnixStream::connect(socket())?;
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    let mut line = String::new();
    BufReader::new(stream.take(16384)).read_line(&mut line)?;
    let v: Value = serde_json::from_str(&line)?;
    if std::env::args().any(|x| x == "--json") {
        print!("{line}");
    } else {
        let val = |k: &str| {
            if v[k].is_null() {
                "—".into()
            } else {
                v[k].to_string()
            }
        };
        println!(
            "{} | FPS {} | DRP {} | VIEW {} | CLIP {} | MIC {}",
            if v["live"] == true {
                "LIVE"
            } else if v["obs_proc"] == true {
                "OBS"
            } else {
                "OFF"
            },
            val("fps"),
            val("dropped"),
            val("viewers"),
            if v["clip"] == true { "ON" } else { "OFF" },
            match v["mic_muted"].as_bool() {
                Some(true) => "MUTED",
                Some(false) => "ON",
                _ => "?",
            }
        );
    }
    Ok(())
}
fn update(feed: &Feed, patch: Value) {
    feed.update(|v| {
        let mut changed = false;
        for (k, x) in patch.as_object().unwrap() {
            if v[k] != *x {
                v[k] = x.clone();
                changed = true;
            }
        }
        if changed {
            v["seq"] = json!(v["seq"].as_u64().unwrap_or_default() + 1);
            v["updated_at"] = json!(SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_secs_f64());
        }
    });
}
fn watch(mut cmd: Command, mut on_line: impl FnMut(&str)) {
    loop {
        if let Ok(mut child) = cmd.stdout(Stdio::piped()).spawn() {
            for line in BufReader::new(child.stdout.take().unwrap())
                .lines()
                .map_while(Result::ok)
            {
                on_line(&line);
            }
            let _ = child.wait();
        }
        thread::sleep(Duration::from_secs(2));
    }
}
fn mic(feed: &Feed) {
    let value = Command::new("pactl")
        .env("LC_ALL", "C")
        .args(["get-source-mute", "@DEFAULT_SOURCE@"])
        .output()
        .ok()
        .and_then(
            |o| match String::from_utf8_lossy(&o.stdout).split_whitespace().last() {
                Some("yes") => Some(true),
                Some("no") => Some(false),
                _ => None,
            },
        );
    update(feed, json!({"mic_muted":value}));
}
fn main() -> io::Result<()> {
    if std::env::args().nth(1).as_deref() != Some("daemon") {
        return hud();
    }
    let server = Server::http("127.0.0.1:18765").map_err(|e| io::Error::other(e.to_string()))?;
    let path = socket();
    let dir = path.parent().unwrap();
    fs::create_dir_all(dir)?;
    fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
    if path.exists() {
        fs::remove_file(&path)?;
    }
    let listener = UnixListener::bind(&path)?;
    fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
    let feed = Arc::new(Feed::default());
    feed.update(|v|*v=json!({"v":1,"seq":0,"obs_proc":false,"live":false,"fps":null,"dropped":null,"clip":false,"mic_muted":null,"viewers":null,"stale":true,"updated_at":0}));
    let root = PathBuf::from(std::env::var_os("HOME").unwrap());
    let f = feed.clone();
    let mut obs = Command::new("python3");
    obs.arg(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("obs_bridge.py"));
    thread::spawn(move || {
        watch(obs, |line| {
            if let Ok(v @ Value::Object(_)) = serde_json::from_str(line) {
                update(&f, v)
            }
        })
    });
    let f = feed.clone();
    thread::spawn(move || {
        let mut cmd = Command::new("pactl");
        cmd.env("LC_ALL", "C").arg("subscribe");
        mic(&f);
        let mut audio_seq = 0u64;
        watch(cmd, |line| {
            if [" on sink ", " on source ", " on server ", " on sink-input "]
                .iter()
                .any(|kind| line.contains(kind))
            {
                audio_seq += 1;
                update(&f, json!({"audio_seq":audio_seq}));
            }
            if line.contains(" on source ") || line.contains(" on server ") {
                mic(&f)
            }
        });
    });
    let f = feed.clone();
    thread::spawn(move || loop {
        update(
            &f,
            json!({"clip":UnixStream::connect(runtime().join("clipper-gsr.sock")).is_ok()}),
        );
        thread::sleep(Duration::from_secs(1));
    });
    let f = feed.clone();
    thread::spawn(move || {
        let mut last = Instant::now();
        loop {
            let cfg: Value = fs::read(root.join(".config/streamhat/config.json"))
                .ok()
                .and_then(|b| serde_json::from_slice(&b).ok())
                .unwrap_or_default();
            let login = cfg["twitch_login"]
                .as_str()
                .filter(|s| !s.is_empty())
                .unwrap_or("");
            if login.is_empty() {
                thread::sleep(Duration::from_secs(20));
                continue;
            }
            let count = Command::new("curl")
                .args([
                    "-fsS",
                    "--max-time",
                    "3",
                    &format!("https://decapi.me/twitch/viewercount/{login}"),
                ])
                .output()
                .ok()
                .filter(|o| o.status.success())
                .and_then(|o| {
                    let s = String::from_utf8_lossy(&o.stdout);
                    if s.contains("offline") {
                        Some(0)
                    } else {
                        s.trim().parse::<u64>().ok()
                    }
                });
            if count.is_some() {
                last = Instant::now();
            }
            if count.is_some() || last.elapsed().as_secs() >= 120 {
                update(&f, json!({"viewers":count}));
            }
            thread::sleep(Duration::from_secs(20));
        }
    });
    let f = feed.clone();
    thread::spawn(move || {
        for client in listener.incoming().flatten() {
            let f = f.clone();
            thread::spawn(move || {
                let _ = client.set_write_timeout(Some(Duration::from_secs(2)));
                let _ = f.serve(client, false);
            });
        }
    });
    for req in server.incoming_requests() {
        match req.url().split('?').next().unwrap() {
            "/events" => {
                let f = feed.clone();
                thread::spawn(move || {
                    let _ = f.serve(req.into_writer(), true);
                });
            }
            "/api" => {
                let _ = req.respond(
                    Response::from_string(feed.snapshot().to_string()).with_header(
                        Header::from_bytes("Content-Type", "application/json").unwrap(),
                    ),
                );
            }
            _ => {
                let _ = req.respond(
                    Response::from_string(include_str!("../dock.html")).with_header(
                        Header::from_bytes("Content-Type", "text/html; charset=utf-8").unwrap(),
                    ),
                );
            }
        }
    }
    Ok(())
}
#[test]
fn snapshots_only_change_once() {
    let f = Feed::default();
    let d = json!({"clip":true});
    update(&f, d.clone());
    update(&f, d);
    assert_eq!(f.snapshot()["seq"], 1);
}
