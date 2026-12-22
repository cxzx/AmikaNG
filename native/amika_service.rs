//! AmikaNG engineering service (Rust std-only reverse proxy + health endpoint).
//! Routes OpenAI/Ollama traffic to the local AmikaNG Python gateway and exposes
//! a native /native/health probe. Build: rustc -O native/amika_service.rs -o native/bin/amika_service
use std::env;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::thread;
use std::time::Duration;

fn handle(mut client: TcpStream, upstream: &str) {
    let mut buf = [0u8; 65536];
    let n = match client.read(&mut buf) { Ok(n) if n > 0 => n, _ => return };
    let req = String::from_utf8_lossy(&buf[..n]);
    let first = req.lines().next().unwrap_or("");
    if first.starts_with("GET /native/health") {
        let body = "{\"ok\":true,\"service\":\"amika-native-service\",\"backend\":\"amika_super\"}";
        let resp = format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", body.len(), body);
        let _ = client.write_all(resp.as_bytes());
        return;
    }
    let mut up = match TcpStream::connect(upstream) { Ok(s) => s, Err(_) => return };
    let _ = up.set_read_timeout(Some(Duration::from_secs(120)));
    if up.write_all(&buf[..n]).is_err() { return; }
    let mut out = Vec::new();
    let _ = up.read_to_end(&mut out);
    let _ = client.write_all(&out);
}

fn main() {
    let args: Vec<String> = env::args().collect();
    let port: u16 = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(5801);
    let upstream = args.get(2).cloned().unwrap_or_else(|| "127.0.0.1:5800".to_string());
    let listener = TcpListener::bind(("127.0.0.1", port)).expect("bind failed");
    println!("AmikaNG native service: http://127.0.0.1:{} -> {}", port, upstream);
    for stream in listener.incoming().flatten() {
        let up = upstream.clone();
        thread::spawn(move || handle(stream, &up));
    }
}