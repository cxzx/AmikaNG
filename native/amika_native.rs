//! AmikaNG Native Core 0.35.0 — 纯 Rust 标准库自研原生运行时（无 Python、无第三方 crate）。
//!
//! 第一批迁移：原生 CLI、局域网设备发现、原生 HTTP 身体投屏源、DLNA/UPnP AVTransport 投屏、
//! 唤醒词解析、投屏会话状态、Windows 防火墙规则安装。
//!
//! 编译：
//!   rustc -O native/amika_native.rs -o native/bin/AmikaNG.exe
//!
//! 用法：
//!   AmikaNG.exe status
//!   AmikaNG.exe cast status
//!   AmikaNG.exe cast devices
//!   AmikaNG.exe cast serve --port 8877
//!   AmikaNG.exe cast summon --target "客厅电视" --port 8877
//!   AmikaNG.exe cast say "阿米卡过来"
//!   AmikaNG.exe cast dismiss
//!   AmikaNG.exe cast firewall [--elevate]
//!   AmikaNG.exe body out.png

use std::collections::HashSet;
use std::env;
use std::fs;
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, Shutdown, SocketAddr, TcpListener, TcpStream, ToSocketAddrs, UdpSocket};
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const VERSION: &str = "0.35.0-native";
const DEFAULT_PORT: u16 = 8877;
const SSDP_ADDR: &str = "239.255.255.250:1900";
const SERVICE_TYPE: &str = "urn:schemas-upnp-org:service:AVTransport:1";
const BOUNDARY: &str = "amika-native-frame";

fn now_secs() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let code = run(&args);
    if code != 0 {
        std::process::exit(code);
    }
}

fn run(args: &[String]) -> i32 {
    let cmd = args.get(0).map(|s| s.as_str()).unwrap_or("help");
    match cmd {
        "version" | "--version" | "-V" => {
            println!("AmikaNG Native {} (Rust std-only, no Python)", VERSION);
            0
        }
        "help" | "--help" | "-h" => {
            print_help();
            0
        }
        "status" => {
            native_status();
            0
        }
        "modules" => {
            print_modules();
            0
        }
        "selfcheck" => selfcheck(),
        "body" => {
            let out = args.get(1).cloned().unwrap_or_else(|| "amika_body.png".to_string());
            let (w, h) = (480u32, 640u32);
            let png = render_body_png(w, h, now_secs());
            match fs::write(&out, png) {
                Ok(_) => { println!("{{\"ok\":true,\"file\":\"{}\",\"width\":{},\"height\":{}}}", esc(&out), w, h); 0 }
                Err(e) => { eprintln!("写出失败: {}", e); 1 }
            }
        }
        "cast" => cast_cmd(&args[1..]),
        _ => {
            eprintln!("未知命令: {}（使用 help 查看）", cmd);
            1
        }
    }
}

fn print_help() {
    println!(
        "AmikaNG Native {}\n\
         纯 Rust 标准库原生核心，不依赖 Python / 第三方包。\n\n\
         命令：\n\
           status                     原生核心状态（IP/端口/会话/依赖自检）\n\
           modules                    迁移进度（已原生 / 迁移中 / 待迁移）\n\
           selfcheck                  检查本进程是否依赖 python.exe（应返回 no_python=true）\n\
           body [out.png]             生成原生 2D 龙女身体帧\n\
           cast status                投屏服务状态与协议能力\n\
           cast devices               发现局域网 DLNA/DIAL/Chromecast 屏幕（有线+无线）\n\
           cast serve [--port 8877]   启动原生身体投屏 HTTP 源（/body /body.png /health）\n\
           cast summon [--target 名]  唤醒投屏：启动原生服务 + 发现屏幕 + DLNA 投屏\n\
           cast say \"阿米卡过来\"       识别唤醒词并执行 summon / dismiss\n\
           cast dismiss               停止投屏并结束原生服务\n\
           cast firewall [--elevate]  为原生 AmikaNG.exe 安装 Windows 防火墙入站规则\n",
        VERSION
    );
}

fn print_modules() {
    println!("{{\"version\":\"{}\",\"self_developed\":true,\"python_required\":false,\"modules\":[", VERSION);
    let rows = [
        ("native.cli", "done", "Rust std CLI/参数/JSON 输出"),
        ("cast.discovery", "done", "SSDP 多网卡发现 + UPnP 描述解析"),
        ("cast.body", "done", "原生 HTTP 服务 + 纯 Rust PNG 龙女身体绘制"),
        ("cast.dlna", "done", "AVTransport SetAVTransportURI/Play/Stop"),
        ("cast.voice", "done", "中文唤醒词“阿米卡过来/回去”解析"),
        ("cast.session", "done", "原生投屏会话状态与后台服务进程管理"),
        ("cast.firewall", "done", "原生 EXE 入站规则（netsh / 提权安装）"),
        ("cast.chromecast", "planned", "CastV2 TLS/Protobuf 原生实现"),
        ("cast.airplay", "planned", "AirPlay / HAP 配对原生实现"),
        ("render3d", "planned", "3D 龙女软件光栅移植到 Rust"),
        ("brain", "planned", "自研超模型推理内核迁移到 Rust"),
        ("voice", "planned", "WASAPI 采集 + 自研 ASR/TTS 迁移到 Rust"),
        ("ui", "planned", "Win32 原生桌面/设置/托盘迁移到 Rust"),
    ];
    for (i, (name, status, desc)) in rows.iter().enumerate() {
        println!("  {{\"name\":\"{}\",\"status\":\"{}\",\"desc\":\"{}\"}}{}",
                 name, status, desc, if i + 1 == rows.len() { "" } else { "," });
    }
    println!("]}}");
}

fn native_status() {
    let ips = local_ipv4s();
    let saved = read_state();
    println!(
        "{{\"ok\":true,\"version\":\"{}\",\"runtime\":\"rust-std-native\",\"python_required\":false,\
         \"self_developed\":true,\"ipv4\":{},\"default_port\":{},\"wake_words\":[\"阿米卡过来\",\"Amika 来一下\",\"龙女现身\"],\
         \"dismiss_words\":[\"回去\",\"退下\",\"关掉投屏\"],\"session\":{}}}",
        VERSION, json_str_list(&ips), DEFAULT_PORT,
        saved.as_ref().map(|s| format!("{{\"active\":true,\"target\":\"{}\",\"control_url\":\"{}\",\"server_pid\":{},\"port\":{}}}",
            esc(&s.target), esc(&s.control_url), s.pid, s.port)).unwrap_or_else(|| "{\"active\":false}".to_string())
    );
}

fn selfcheck() -> i32 {
    let exe = env::current_exe().ok();
    let parent_is_python = env::var("PYTHONHOME").is_ok() || env::var("PYTHONPATH").is_ok();
    let name = exe.as_ref().and_then(|p| p.file_name()).and_then(|s| s.to_str()).unwrap_or("");
    let is_python_exe = name.to_lowercase().starts_with("python");
    println!("{{\"ok\":{},\"exe\":\"{}\",\"is_python_exe\":{},\"python_env_present\":{},\"no_python\":{},\"runtime\":\"rust-std-native\"}}",
             !is_python_exe, esc(&exe.as_ref().map(|p| p.display().to_string()).unwrap_or_default()),
             is_python_exe, parent_is_python, !is_python_exe && !parent_is_python);
    if is_python_exe { 1 } else { 0 }
}

// ---------------------------------------------------------------- 网络与唤醒

fn local_ipv4s() -> Vec<String> {
    let mut ips: Vec<String> = Vec::new();
    #[cfg(windows)]
    {
        if let Ok(out) = Command::new("ipconfig").output() {
            let text = String::from_utf8_lossy(&out.stdout);
            for line in text.lines() {
                let lower = line.to_lowercase();
                let marker = if lower.contains("ipv4") { Some(line.find(':').map(|i| i + 1)) } else { None };
                if let Some(pos) = marker {
                    let tail = line[pos..].trim();
                    let token = tail.split_whitespace().next().unwrap_or("");
                    let token = token.trim_end_matches(|c| c == '(' || c == ')');
                    if token.parse::<Ipv4Addr>().is_ok() && !ips.contains(&token.to_string()) {
                        ips.push(token.to_string());
                    }
                }
            }
        }
    }
    if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
        if sock.connect("8.8.8.8:80").is_ok() {
            if let Ok(addr) = sock.local_addr() {
                if let IpAddr::V4(v4) = addr.ip() {
                    let s = v4.to_string();
                    if !v4.is_loopback() && !ips.contains(&s) { ips.push(s); }
                }
            }
        }
    }
    if ips.is_empty() { ips.push("127.0.0.1".to_string()); }
    ips.sort_by_key(|ip| ip_rank(ip));
    ips
}

fn ip_rank(ip: &str) -> i32 {
    if ip.starts_with("192.168.") { 0 }
    else if ip.starts_with("10.") { 1 }
    else if ip.starts_with("172.") { 2 }
    else if ip.starts_with("198.18.") || ip.starts_with("198.19.") { 5 }
    else if ip.starts_with("127.") { 9 }
    else { 3 }
}

fn primary_local_ip() -> String {
    local_ipv4s().into_iter().next().unwrap_or_else(|| "127.0.0.1".to_string())
}

fn parse_intent(text: &str) -> Option<&'static str> {
    let t: String = text.chars()
        .filter(|c| !c.is_whitespace() && !"，。！？、,.!?；;：:".contains(*c))
        .collect::<String>().to_lowercase();
    if t.is_empty() { return None; }
    for d in ["回去", "退下", "别投了", "关掉投屏", "关闭投屏", "收回", "消失"] {
        if t.contains(d) { return Some("dismiss"); }
    }
    let has_name = ["阿米卡", "amika", "米卡", "小龙女", "龙女", "小青龙"].iter().any(|n| t.contains(n));
    let has_cue = ["过来", "来一下", "来我这", "到我这", "出来", "现身", "投过来", "显示出来", "来"].iter().any(|c| t.contains(c));
    if (has_name && has_cue) || ["过来", "来", "来一下", "到我这来"].contains(&t.as_str()) {
        return Some("summon");
    }
    None
}

#[derive(Clone, Debug)]
struct Target {
    name: String,
    ip: String,
    location: String,
    control_url: String,
    protocol: String,
}

fn ssdp_search(timeout_ms: u64) -> Vec<(String, String)> {
    let sock = match UdpSocket::bind("0.0.0.0:0") {
        Ok(s) => s,
        Err(_) => return Vec::new(),
    };
    let _ = sock.set_read_timeout(Some(Duration::from_millis(250)));
    let _ = sock.set_write_timeout(Some(Duration::from_millis(500)));
    let _ = sock.set_multicast_ttl_v4(4);
    let queries = [
        "ssdp:all",
        "urn:schemas-upnp-org:device:MediaRenderer:1",
        "urn:dial-multiscreen-org:service:dial:1",
    ];
    for st in queries {
        let msg = format!(
            "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: {}\r\n\r\n", st);
        let _ = sock.send_to(msg.as_bytes(), SSDP_ADDR);
    }
    let deadline = SystemTime::now() + Duration::from_millis(timeout_ms);
    let mut seen = HashSet::new();
    let mut found = Vec::new();
    let mut buf = [0u8; 65535];
    while SystemTime::now() < deadline {
        match sock.recv_from(&mut buf) {
            Ok((n, addr)) => {
                let text = String::from_utf8_lossy(&buf[..n]).to_string();
                let location = header_value(&text, "location").unwrap_or_default();
                if location.is_empty() { continue; }
                let key = format!("{}|{}", location, addr.ip());
                if seen.insert(key.clone()) {
                    found.push((addr.ip().to_string(), location));
                }
            }
            Err(_) => { /* timeout 或 WouldBlock，继续直到 deadline */ }
        }
    }
    found
}

fn header_value(headers: &str, name: &str) -> Option<String> {
    for line in headers.lines() {
        if let Some((k, v)) = line.split_once(':') {
            if k.trim().eq_ignore_ascii_case(name) {
                return Some(v.trim().to_string());
            }
        }
    }
    None
}

fn xml_tag(text: &str, tag: &str) -> Option<String> {
    let open = format!("<{}", tag);
    let close = format!("</{}>", tag);
    let start = text.find(&open)?;
    let rest = &text[start..];
    let gt = rest.find('>')?;
    let end = rest.find(&close)?;
    let val = &rest[gt + 1..end];
    Some(val.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").trim().to_string())
}

fn resolve_url(base: &str, rel: &str) -> String {
    if rel.starts_with("http://") || rel.starts_with("https://") { return rel.to_string(); }
    if let Some(scheme_end) = base.find("://") {
        let after = &base[scheme_end + 3..];
        let host_end = after.find('/').map(|i| i + scheme_end + 3).unwrap_or(base.len());
        let origin = &base[..host_end];
        if rel.starts_with('/') { format!("{}{}", origin, rel) }
        else if let Some(last) = base[..host_end].rfind('/') { format!("{}/{}", &base[..last], rel) }
        else { format!("{}/{}", base, rel) }
    } else { rel.to_string() }
}

fn http_request(url: &str, method: &str, extra_headers: &[(&str, &str)], body: &[u8], timeout_ms: u64) -> Result<String, String> {
    let rest = url.strip_prefix("http://").ok_or_else(|| "只支持 http://".to_string())?;
    let (hostport, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/"),
    };
    let host = hostport.split(':').next().unwrap_or(hostport);
    let addr_str = if hostport.contains(':') { hostport.to_string() } else { format!("{}:80", hostport) };
    let mut addrs = addr_str.to_socket_addrs().map_err(|e| e.to_string())?;
    let addr: SocketAddr = addrs.next().ok_or_else(|| "地址解析失败".to_string())?;
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(timeout_ms)).map_err(|e| e.to_string())?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(timeout_ms)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(timeout_ms)));
    let mut req = format!("{} {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nUser-Agent: AmikaNG-Native/{}\r\n",
                          method, path, hostport, VERSION);
    for (k, v) in extra_headers { req.push_str(&format!("{}: {}\r\n", k, v)); }
    if !body.is_empty() { req.push_str(&format!("Content-Length: {}\r\n", body.len())); }
    req.push_str("\r\n");
    stream.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
    if !body.is_empty() { stream.write_all(body).map_err(|e| e.to_string())?; }
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).map_err(|e| e.to_string())?;
    let _ = stream.shutdown(Shutdown::Both);
    let text = String::from_utf8_lossy(&raw).to_string();
    if let Some(pos) = text.find("\r\n\r\n") {
        let (head, rest) = text.split_at(pos);
        let first = head.lines().next().unwrap_or("");
        let code: u16 = first.split_whitespace().nth(1).and_then(|s| s.parse().ok()).unwrap_or(0);
        if code >= 400 { return Err(format!("HTTP {} {}", code, rest.trim())); }
        Ok(rest.trim_start().to_string())
    } else { Ok(text) }
}

fn discover_targets(timeout_ms: u64) -> Vec<Target> {
    let mut out: Vec<Target> = Vec::new();
    for (ip, location) in ssdp_search(timeout_ms) {
        let desc = match http_request(&location, "GET", &[], &[], 1800) {
            Ok(d) => d,
            Err(_) => continue,
        };
        let name = xml_tag(&desc, "friendlyName").or_else(|| xml_tag(&desc, "modelName")).unwrap_or_else(|| ip.clone());
        let mut control = String::new();
        // 找 AVTransport 的 service 块
        if let Some(pos) = desc.find("AVTransport") {
            let start = desc[..pos].rfind("<service").unwrap_or(0);
            let end = desc[pos..].find("</service>").map(|i| pos + i + 10).unwrap_or(desc.len());
            if let Some(c) = xml_tag(&desc[start..end], "controlURL") { control = resolve_url(&location, &c); }
        }
        let lower = desc.to_lowercase();
        let protocol = if lower.contains("dial") || lower.contains("chromecast") || lower.contains("google") { "chromecast" }
                       else { "dlna" };
        if protocol == "dlna" && control.is_empty() { continue; }
        out.push(Target { name, ip, location, control_url: control, protocol: protocol.to_string() });
    }
    out.sort_by(|a, b| a.name.cmp(&b.name));
    out
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
}

fn soap_call(control_url: &str, action: &str, args: &[(&str, &str)]) -> Result<String, String> {
    let body_args: String = args.iter().map(|(k, v)| format!("<{}>{}</{}>", k, xml_escape(v), k)).collect();
    let env = format!(
        "<?xml version=\"1.0\" encoding=\"utf-8\"?><s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" \
         s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\"><s:Body><u:{} xmlns:u=\"{}\">\
         {}</u:{}></s:Body></s:Envelope>", action, SERVICE_TYPE, body_args, action);
    let soap_action = format!("\"{}{}\"", SERVICE_TYPE, format!("#{}", action));
    http_request(control_url, "POST", &[("Content-Type", "text/xml; charset=\"utf-8\""), ("SOAPACTION", &soap_action)],
                 env.as_bytes(), 4000)
}

fn didl_metadata(title: &str, url: &str, mime: &str) -> String {
    let class = if mime.starts_with("video/") { "object.item.videoItem" } else { "object.item.imageItem.photo" };
    format!(
        "<DIDL-Lite xmlns=\"urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\" \
         xmlns:upnp=\"urn:schemas-upnp-org:metadata-1-0/upnp/\"><item id=\"amika-native-1\" parentID=\"-1\" restricted=\"1\">\
         <dc:title>{}</dc:title><upnp:class>{}</upnp:class><res protocolInfo=\"http-get:*:{}:*\">{}</res></item></DIDL-Lite>",
        xml_escape(title), class, mime, xml_escape(url))
}

fn dlna_play(target: &Target, media_url: &str, mime: &str) -> Result<(), String> {
    if target.control_url.is_empty() { return Err("该设备没有 AVTransport 控制地址".to_string()); }
    let meta = didl_metadata("Amika 原生身体", media_url, mime);
    soap_call(&target.control_url, "SetAVTransportURI",
              &[("InstanceID", "0"), ("CurrentURI", media_url), ("CurrentURIMetaData", &meta)])?;
    let _ = soap_call(&target.control_url, "SetPlayMode", &[("InstanceID", "0"), ("NewPlayMode", "REPEAT_ONE")]);
    soap_call(&target.control_url, "Play", &[("InstanceID", "0"), ("Speed", "1")])?;
    Ok(())
}

fn dlna_stop(control_url: &str) -> Result<(), String> {
    soap_call(control_url, "Stop", &[("InstanceID", "0")]).map(|_| ())
}

// ---------------------------------------------------------------- 原生身体 PNG

fn crc32(data: &[u8]) -> u32 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for &b in data {
        crc ^= b as u32;
        for _ in 0..8 {
            if crc & 1 != 0 { crc = (crc >> 1) ^ 0xEDB8_8320; } else { crc >>= 1; }
        }
    }
    !crc
}

fn adler32(data: &[u8]) -> u32 {
    let (mut a, mut b) = (1u32, 0u32);
    for &byte in data {
        a = (a + byte as u32) % 65521;
        b = (b + a) % 65521;
    }
    (b << 16) | a
}

fn zlib_store(data: &[u8]) -> Vec<u8> {
    let mut out = vec![0x78u8, 0x01];
    let mut idx = 0usize;
    if data.is_empty() {
        out.extend_from_slice(&[0x01, 0x00, 0x00, 0xFF, 0xFF]);
    } else {
        while idx < data.len() {
            let chunk = (data.len() - idx).min(65535);
            let last = idx + chunk >= data.len();
            out.push(if last { 0x01 } else { 0x00 });
            let len = chunk as u16;
            out.extend_from_slice(&len.to_le_bytes());
            out.extend_from_slice(&(!len).to_le_bytes());
            out.extend_from_slice(&data[idx..idx + chunk]);
            idx += chunk;
        }
    }
    out.extend_from_slice(&adler32(data).to_be_bytes());
    out
}

fn png_chunk(out: &mut Vec<u8>, tag: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    out.extend_from_slice(tag);
    out.extend_from_slice(data);
    let mut crc_data = Vec::with_capacity(4 + data.len());
    crc_data.extend_from_slice(tag);
    crc_data.extend_from_slice(data);
    out.extend_from_slice(&crc32(&crc_data).to_be_bytes());
}

fn encode_png(width: u32, height: u32, rgb: &[u8]) -> Vec<u8> {
    let stride = (width * 3) as usize;
    let mut raw = Vec::with_capacity((stride + 1) * height as usize);
    for y in 0..height as usize {
        raw.push(0);
        raw.extend_from_slice(&rgb[y * stride..(y + 1) * stride]);
    }
    let mut out = vec![0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];
    let mut ihdr = Vec::new();
    ihdr.extend_from_slice(&width.to_be_bytes());
    ihdr.extend_from_slice(&height.to_be_bytes());
    ihdr.extend_from_slice(&[8, 2, 0, 0, 0]);
    png_chunk(&mut out, b"IHDR", &ihdr);
    png_chunk(&mut out, b"IDAT", &zlib_store(&raw));
    png_chunk(&mut out, b"IEND", &[]);
    out
}

struct Canvas { w: i32, h: i32, buf: Vec<u8> }

impl Canvas {
    fn new(w: u32, h: u32) -> Self {
        let mut buf = vec![0u8; (w * h * 3) as usize];
        for y in 0..h {
            let fy = y as f32 / h as f32;
            let r = (8.0 + 6.0 * fy) as u8;
            let g = (18.0 + 26.0 * (1.0 - fy)) as u8;
            let b = (30.0 + 34.0 * (1.0 - fy)) as u8;
            for x in 0..w {
                let i = ((y * w + x) * 3) as usize;
                buf[i] = r; buf[i + 1] = g; buf[i + 2] = b;
            }
        }
        Canvas { w: w as i32, h: h as i32, buf }
    }
    fn blend(&mut self, x: i32, y: i32, c: (u8, u8, u8), a: f32) {
        if x < 0 || y < 0 || x >= self.w || y >= self.h { return; }
        let i = ((y * self.w + x) * 3) as usize;
        let a = a.clamp(0.0, 1.0);
        self.buf[i] = (self.buf[i] as f32 * (1.0 - a) + c.0 as f32 * a) as u8;
        self.buf[i + 1] = (self.buf[i + 1] as f32 * (1.0 - a) + c.1 as f32 * a) as u8;
        self.buf[i + 2] = (self.buf[i + 2] as f32 * (1.0 - a) + c.2 as f32 * a) as u8;
    }
    fn ellipse(&mut self, cx: f32, cy: f32, rx: f32, ry: f32, c: (u8, u8, u8), a: f32) {
        let x0 = (cx - rx).floor().max(0.0) as i32;
        let x1 = (cx + rx).ceil().min((self.w - 1) as f32) as i32;
        let y0 = (cy - ry).floor().max(0.0) as i32;
        let y1 = (cy + ry).ceil().min((self.h - 1) as f32) as i32;
        for y in y0..=y1 {
            for x in x0..=x1 {
                let dx = (x as f32 - cx) / rx.max(0.001);
                let dy = (y as f32 - cy) / ry.max(0.001);
                if dx * dx + dy * dy <= 1.0 { self.blend(x, y, c, a); }
            }
        }
    }
    fn polygon(&mut self, pts: &[(f32, f32)], c: (u8, u8, u8), a: f32) {
        let ymin = pts.iter().map(|p| p.1).fold(f32::INFINITY, f32::min).max(0.0) as i32;
        let ymax = pts.iter().map(|p| p.1).fold(f32::NEG_INFINITY, f32::max).min((self.h - 1) as f32) as i32;
        for y in ymin..=ymax {
            let mut xs: Vec<f32> = Vec::new();
            let fy = y as f32;
            for i in 0..pts.len() {
                let (x1, y1) = pts[i];
                let (x2, y2) = pts[(i + 1) % pts.len()];
                if (y1 <= fy && fy < y2) || (y2 <= fy && fy < y1) {
                    xs.push(x1 + (fy - y1) * (x2 - x1) / (y2 - y1));
                }
            }
            xs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let mut j = 0;
            while j + 1 < xs.len() {
                let xa = xs[j].max(0.0) as i32;
                let xb = xs[j + 1].min((self.w - 1) as f32) as i32;
                for x in xa..=xb { self.blend(x, y, c, a); }
                j += 2;
            }
        }
    }
}

fn render_body_png(w: u32, h: u32, t: f64) -> Vec<u8> {
    let mut cv = Canvas::new(w, h);
    let wf = w as f32;
    let hf = h as f32;
    let sway = (t * 0.9).sin() as f32 * wf * 0.012;
    let cx = wf * 0.5 + sway;
    let head_y = hf * 0.25;
    let skin = (238, 205, 186);
    let hair = (26, 170, 190);
    let hair_dark = (12, 82, 112);
    let horn = (244, 214, 128);
    let dress = (26, 110, 150);
    let glow = (90, 230, 255);
    // 龙角
    cv.polygon(&[(cx - wf * .14, head_y - hf * .08), (cx - wf * .25, head_y - hf * .22), (cx - wf * .10, head_y - hf * .14)], horn, 1.0);
    cv.polygon(&[(cx + wf * .14, head_y - hf * .08), (cx + wf * .25, head_y - hf * .22), (cx + wf * .10, head_y - hf * .14)], horn, 1.0);
    // 长发
    cv.ellipse(cx, head_y + hf * .02, wf * .19, hf * .13, hair_dark, 1.0);
    cv.polygon(&[(cx - wf * .18, head_y + hf * .02), (cx - wf * .24, hf * .64), (cx - wf * .08, hf * .60), (cx - wf * .06, head_y + hf * .08)], hair_dark, 1.0);
    cv.polygon(&[(cx + wf * .18, head_y + hf * .02), (cx + wf * .24, hf * .64), (cx + wf * .08, hf * .60), (cx + wf * .06, head_y + hf * .08)], hair_dark, 1.0);
    // 身体与裙装
    cv.ellipse(cx, hf * .46, wf * .085, hf * .07, skin, 1.0);
    cv.polygon(&[(cx - wf * .12, hf * .49), (cx + wf * .12, hf * .49), (cx + wf * .22, hf * .86), (cx - wf * .22, hf * .86)], dress, 1.0);
    cv.ellipse(cx - wf * .20, hf * .57, wf * .035, hf * .12, skin, 1.0);
    cv.ellipse(cx + wf * .20, hf * .57, wf * .035, hf * .12, skin, 1.0);
    // 头、刘海、眼睛
    cv.ellipse(cx, head_y, wf * .135, hf * .085, skin, 1.0);
    cv.ellipse(cx, head_y - hf * .045, wf * .15, hf * .05, hair, 1.0);
    cv.ellipse(cx - wf * .05, head_y + hf * .005, wf * .018, hf * .011, (20, 42, 60), 1.0);
    cv.ellipse(cx + wf * .05, head_y + hf * .005, wf * .018, hf * .011, (20, 42, 60), 1.0);
    cv.ellipse(cx - wf * .05, head_y + hf * .001, wf * .006, hf * .004, glow, 1.0);
    cv.ellipse(cx + wf * .05, head_y + hf * .001, wf * .006, hf * .004, glow, 1.0);
    cv.ellipse(cx, head_y + hf * .038, wf * .022, hf * .007, (190, 96, 108), 0.8);
    // 裙摆流光
    cv.polygon(&[(cx - wf * .22, hf * .86), (cx + wf * .22, hf * .86), (cx + wf * .15, hf * .95), (cx - wf * .15, hf * .95)], (18, 68, 102), 1.0);
    cv.ellipse(cx, hf * .95, wf * .30, hf * .012, glow, 0.16);
    encode_png(w, h, &cv.buf)
}

// ---------------------------------------------------------------- 原生 HTTP 身体源

fn body_page_html(port: u16) -> String {
    format!(
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">\
<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Amika 原生身体投屏</title>\
<style>html,body{{margin:0;height:100%;background:#05090f;color:#cfe9ff;font-family:system-ui,sans-serif;overflow:hidden}}\
.stage{{height:100%;display:flex;align-items:center;justify-content:center}}\
img{{max-width:100%;max-height:100%;object-fit:contain;filter:drop-shadow(0 0 30px rgba(80,200,255,.25))}}\
.badge{{position:fixed;left:16px;top:14px;padding:6px 12px;border:1px solid rgba(120,220,255,.35);\
border-radius:999px;background:rgba(8,20,32,.65);font-size:13px}}.dot{{display:inline-block;width:8px;height:8px;\
border-radius:50%;background:#52e6b0;margin-right:8px;box-shadow:0 0 10px #52e6b0}}</style></head><body>\
<div class=\"badge\"><span class=\"dot\"></span>AMIKA · NATIVE · PORT {port}</div>\
<div class=\"stage\"><img id=\"body\" src=\"/body.png\" alt=\"Amika body\"></div>\
<script>setInterval(function(){{var i=document.getElementById('body');i.src='/body.png?t='+Date.now();}},500);</script>\
</body></html>", port = port)
}

fn http_reply(stream: &mut TcpStream, code: u16, ctype: &str, body: &[u8]) {
    let reason = match code { 200 => "OK", 404 => "Not Found", 405 => "Method Not Allowed", _ => "Error" };
    let head = format!("HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n",
                       code, reason, ctype, body.len());
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body);
    let _ = stream.flush();
}

fn serve_body(port: u16) -> i32 {
    let listener = match TcpListener::bind(("0.0.0.0", port)) {
        Ok(l) => l,
        Err(e) => { eprintln!("原生投屏源绑定 0.0.0.0:{} 失败: {}", port, e); return 1; }
    };
    println!("{{\"ok\":true,\"service\":\"amika-native-cast\",\"version\":\"{}\",\"port\":{},\"url\":\"http://{}:{}/body\",\"python\":false}}",
             VERSION, port, primary_local_ip(), port);
    let _ = std::io::stdout().flush();
    for incoming in listener.incoming() {
        let mut stream = match incoming {
            Ok(s) => s,
            Err(_) => continue,
        };
        thread::spawn(move || {
            let _ = stream.set_read_timeout(Some(Duration::from_millis(1500)));
            let mut buf = [0u8; 8192];
            let n = stream.read(&mut buf).unwrap_or(0);
            if n == 0 { return; }
            let req = String::from_utf8_lossy(&buf[..n]).to_string();
            let first = req.lines().next().unwrap_or("");
            let mut parts = first.split_whitespace();
            let method = parts.next().unwrap_or("");
            let path_full = parts.next().unwrap_or("/");
            let path = path_full.split('?').next().unwrap_or("/");
            if method != "GET" && method != "HEAD" {
                http_reply(&mut stream, 405, "text/plain", b"method not allowed");
                return;
            }
            match path {
                "/" | "/body" | "/index.html" => {
                    http_reply(&mut stream, 200, "text/html; charset=utf-8", body_page_html(port).as_bytes());
                }
                "/health" => {
                    let js = format!("{{\"ok\":true,\"service\":\"amika-native-cast\",\"version\":\"{}\",\"port\":{},\"runtime\":\"rust-std\",\"python\":false,\"body\":\"native 2D DragonGirl raster\"}}", VERSION, port);
                    http_reply(&mut stream, 200, "application/json; charset=utf-8", js.as_bytes());
                }
                "/body.png" | "/avatar.png" | "/frame.png" => {
                    let png = render_body_png(480, 640, now_secs());
                    http_reply(&mut stream, 200, "image/png", &png);
                }
                _ => {
                    http_reply(&mut stream, 404, "text/plain", b"not found");
                }
            }
        });
    }
    0
}

// ---------------------------------------------------------------- 投屏会话

#[derive(Clone)]
struct SavedState {
    target: String,
    control_url: String,
    pid: u32,
    port: u16,
}

fn state_path() -> PathBuf {
    env::temp_dir().join("amikang_native_cast.state")
}

fn save_state(s: &SavedState) {
    let text = format!("target={}\ncontrol_url={}\npid={}\nport={}\n", s.target, s.control_url, s.pid, s.port);
    let _ = fs::write(state_path(), text);
}

fn read_state() -> Option<SavedState> {
    let text = fs::read_to_string(state_path()).ok()?;
    let mut target = String::new();
    let mut control_url = String::new();
    let mut pid = 0u32;
    let mut port = DEFAULT_PORT;
    for line in text.lines() {
        if let Some((k, v)) = line.split_once('=') {
            match k { "target" => target = v.to_string(), "control_url" => control_url = v.to_string(),
                      "pid" => pid = v.parse().unwrap_or(0), "port" => port = v.parse().unwrap_or(DEFAULT_PORT), _ => {} }
        }
    }
    Some(SavedState { target, control_url, pid, port })
}

fn spawn_native_server(port: u16) -> Result<u32, String> {
    let exe = env::current_exe().map_err(|e| e.to_string())?;
    let mut cmd = Command::new(exe);
    cmd.args(["cast", "serve", "--port", &port.to_string()]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        cmd.creation_flags(DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP);
    }
    #[cfg(not(windows))]
    {
        cmd.stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null());
    }
    let child = cmd.spawn().map_err(|e| e.to_string())?;
    Ok(child.id())
}

fn kill_pid(pid: u32) {
    if pid == 0 { return; }
    #[cfg(windows)]
    {
        let _ = Command::new("taskkill").args(["/PID", &pid.to_string(), "/T", "/F"]).output();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill").args(["-9", &pid.to_string()]).output();
    }
}

fn cast_cmd(args: &[String]) -> i32 {
    let sub = args.get(0).map(|s| s.as_str()).unwrap_or("status");
    let port = flag_u16(args, "--port").unwrap_or(DEFAULT_PORT);
    match sub {
        "status" => {
            println!("{{\"ok\":true,\"version\":\"{}\",\"runtime\":\"rust-native\",\"http_port\":{},\"protocols\":{{\"dlna\":true,\"chromecast_discovery\":true,\"chromecast_cast\":false,\"airplay\":false,\"miracast\":false}},\"wired_and_wireless\":true,\"session\":{}}}",
                     VERSION, port, read_state().map(|s| format!("{{\"active\":true,\"target\":\"{}\",\"port\":{},\"server_pid\":{}}}", esc(&s.target), s.port, s.pid)).unwrap_or_else(|| "{\"active\":false}".to_string()));
            0
        }
        "devices" => {
            let timeout = flag_u64(args, "--timeout").unwrap_or(1600);
            let targets = discover_targets(timeout);
            println!("{{\"ok\":true,\"count\":{},\"targets\":[", targets.len());
            for (i, t) in targets.iter().enumerate() {
                println!("  {{\"name\":\"{}\",\"ip\":\"{}\",\"protocol\":\"{}\",\"control_url\":\"{}\",\"location\":\"{}\"}}{}",
                         esc(&t.name), esc(&t.ip), esc(&t.protocol), esc(&t.control_url), esc(&t.location),
                         if i + 1 == targets.len() { "" } else { "," });
            }
            println!("]}}");
            0
        }
        "serve" => serve_body(port),
        "summon" => cast_summon(args, port),
        "dismiss" => cast_dismiss(),
        "say" => {
            let text = args.get(1).cloned().unwrap_or_default();
            match parse_intent(&text) {
                Some("summon") => cast_summon(args, port),
                Some("dismiss") => cast_dismiss(),
                _ => { println!("{{\"ok\":false,\"intent\":null,\"text\":\"{}\"}}", esc(&text)); 1 }
            }
        }
        "firewall" => install_firewall(args.iter().any(|a| a == "--elevate")),
        _ => { eprintln!("未知 cast 子命令: {}（status/devices/serve/summon/dismiss/say/firewall）", sub); 1 }
    }
}

fn cast_summon(args: &[String], port: u16) -> i32 {
    let target_name = flag_str(args, "--target").unwrap_or_default();
    let timeout = flag_u64(args, "--timeout").unwrap_or(1600);
    let pid = match spawn_native_server(port) {
        Ok(p) => p,
        Err(e) => { eprintln!("启动原生投屏源失败: {}", e); return 1; }
    };
    thread::sleep(Duration::from_millis(250));
    let targets = discover_targets(timeout);
    if targets.is_empty() {
        kill_pid(pid);
        println!("{{\"ok\":false,\"stage\":\"no_target\",\"targets\":0,\"hint\":\"未发现 DLNA/DIAL 屏幕；请确认同一有线/无线局域网且电视已开启投屏\"}}");
        return 1;
    }
    let chosen = targets.iter().find(|t| !target_name.is_empty() && (t.name.to_lowercase().contains(&target_name.to_lowercase()) || t.ip == target_name))
        .cloned().unwrap_or_else(|| targets[0].clone());
    let url = format!("http://{}:{}/body.png", primary_local_ip(), port);
    let result = if chosen.protocol == "dlna" {
        dlna_play(&chosen, &url, "image/png")
    } else {
        Err("Chromecast CastV2 原生发送尚未迁移；当前可把 URL 手动投到屏幕".to_string())
    };
    match result {
        Ok(_) => {
            save_state(&SavedState { target: chosen.name.clone(), control_url: chosen.control_url.clone(), pid, port });
            println!("{{\"ok\":true,\"runtime\":\"rust-native\",\"protocol\":\"{}\",\"target\":\"{}\",\"ip\":\"{}\",\"media_url\":\"{}\",\"server_pid\":{},\"port\":{}}}",
                     esc(&chosen.protocol), esc(&chosen.name), esc(&chosen.ip), esc(&url), pid, port);
            0
        }
        Err(e) => {
            kill_pid(pid);
            println!("{{\"ok\":false,\"stage\":\"cast_failed\",\"target\":\"{}\",\"protocol\":\"{}\",\"error\":\"{}\",\"media_url\":\"{}\"}}",
                     esc(&chosen.name), esc(&chosen.protocol), esc(&e), esc(&url));
            1
        }
    }
}

fn cast_dismiss() -> i32 {
    if let Some(s) = read_state() {
        let stop_ok = dlna_stop(&s.control_url).is_ok();
        kill_pid(s.pid);
        let _ = fs::remove_file(state_path());
        println!("{{\"ok\":true,\"stage\":\"dismissed\",\"target\":\"{}\",\"dlna_stop\":{},\"server_pid\":{}}}",
                 esc(&s.target), stop_ok, s.pid);
        0
    } else {
        println!("{{\"ok\":true,\"stage\":\"already_idle\"}}");
        0
    }
}

fn install_firewall(elevate: bool) -> i32 {
    let exe = env::current_exe().map(|p| p.display().to_string()).unwrap_or_else(|_| "AmikaNG.exe".to_string());
    let rule_name = "AmikaNG Native Core";
    let add_args = vec![
        "advfirewall".to_string(), "firewall".to_string(), "add".to_string(), "rule".to_string(),
        format!("name={}", rule_name), "dir=in".to_string(), "action=allow".to_string(),
        format!("program={}", exe), "enable=yes".to_string(), "profile=any".to_string(),
    ];
    let direct = Command::new("netsh").args(&add_args).output();
    let direct_ok = direct.as_ref().map(|o| o.status.success()).unwrap_or(false);
    if direct_ok {
        println!("{{\"ok\":true,\"rule\":\"{}\",\"program\":\"{}\",\"elevated\":false}}", rule_name, esc(&exe));
        return 0;
    }
    if elevate {
        // 通过系统 UAC 提权执行同一条规则，之后不再弹 Python 防火墙提示。
        let ps = format!(
            "Start-Process -FilePath netsh -ArgumentList '{}' -Verb RunAs -Wait",
            add_args.iter().map(|a| format!("\\\"{}\\\"", a)).collect::<Vec<_>>().join(" ")
        );
        let st = Command::new("powershell").args(["-NoProfile", "-Command", &ps]).status();
        if st.map(|s| s.success()).unwrap_or(false) {
            println!("{{\"ok\":true,\"rule\":\"{}\",\"program\":\"{}\",\"elevated\":true}}", rule_name, esc(&exe));
            return 0;
        }
    }
    let quoted: Vec<String> = add_args.iter().map(|a| if a.contains(' ') || a.contains('=') { format!("\"{}\"", a) } else { a.clone() }).collect();
    println!("{{\"ok\":false,\"needs_admin\":true,\"rule\":\"{}\",\"program\":\"{}\",\"command\":\"netsh {}\",\"hint\":\"以管理员运行本命令或执行 AmikaNG.exe cast firewall --elevate；规则生效后系统不再弹窗\"}}",
             rule_name, esc(&exe), esc(&quoted.join(" ")));
    1
}

// ---------------------------------------------------------------- 小工具

fn flag_str(args: &[String], flag: &str) -> Option<String> {
    args.windows(2).find(|w| w[0] == flag).map(|w| w[1].clone())
}
fn flag_u16(args: &[String], flag: &str) -> Option<u16> { flag_str(args, flag).and_then(|v| v.parse().ok()) }
fn flag_u64(args: &[String], flag: &str) -> Option<u64> { flag_str(args, flag).and_then(|v| v.parse().ok()) }

fn esc(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => {},
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

fn json_str_list(items: &[String]) -> String {
    format!("[{}]", items.iter().map(|s| format!("\"{}\"", esc(s))).collect::<Vec<_>>().join(","))
}