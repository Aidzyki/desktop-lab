use serde_json::Value;
use std::{
    io::{self, Write},
    sync::{Condvar, Mutex},
    time::Duration,
};
#[derive(Default)]
pub struct Feed {
    state: Mutex<(u64, Value)>,
    changed: Condvar,
}
impl Feed {
    pub fn update(&self, edit: impl FnOnce(&mut Value)) {
        let mut state = self.state.lock().unwrap();
        let old = state.1.clone();
        edit(&mut state.1);
        if old != state.1 {
            state.0 += 1;
            self.changed.notify_all();
        }
    }
    pub fn snapshot(&self) -> Value {
        self.state.lock().unwrap().1.clone()
    }
    pub fn serve(&self, mut out: impl Write, http: bool) -> io::Result<()> {
        if http {
            out.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n")?;
        }
        let mut last = None;
        loop {
            let state = self.state.lock().unwrap();
            let (s, _) = self
                .changed
                .wait_timeout_while(state, Duration::from_secs(10), |s| last == Some(s.0))
                .unwrap();
            let (seq, data) = s.clone();
            drop(s);
            if !http {
                writeln!(out, "{data}")?;
            } else if last == Some(seq) {
                out.write_all(b": ping\n\n")?;
            } else {
                writeln!(out, "data: {data}\n")?;
            }
            last = Some(seq);
            out.flush()?;
        }
    }
}
