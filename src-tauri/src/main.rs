#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Backend(Mutex<Option<Child>>);

fn find_backend(app: &tauri::App) -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(p) = std::env::var("PILGRIM_BACKEND") {
        candidates.push(PathBuf::from(p));
    }
    if let Ok(dir) = app.path().resource_dir() {
        candidates.push(dir.join("resources").join("PilgrimGarage"));
        candidates.push(dir.join("PilgrimGarage"));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("resources").join("PilgrimGarage"));
        }
    }
    // Development fallbacks (cargo run / tauri dev).
    candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("resources").join("PilgrimGarage"));
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    if let Some(root) = manifest.parent() {
        candidates.push(root.join("dist").join("PilgrimGarage").join("PilgrimGarage"));
        candidates.push(root.join("dist").join("tauri").join("PilgrimGarage"));
    }
    if let Some(home) = std::env::var_os("HOME") {
        candidates.push(PathBuf::from(&home).join(".local/lib/pilgrim-garage/PilgrimGarage"));
    }
    candidates.into_iter().find(|p| p.is_file())
}

fn free_port() -> u16 {
    TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(7283)
}

fn backend_ready(port: u16) -> bool {
    use std::io::{Read, Write};
    let addr = format!("127.0.0.1:{}", port);
    let mut stream = match TcpStream::connect_timeout(
        &addr.parse().unwrap_or_else(|_| "127.0.0.1:7283".parse().unwrap()),
        Duration::from_millis(350),
    ) {
        Ok(s) => s,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
    let req = "GET /api/state HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
    if stream.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut buf = [0u8; 256];
    match stream.read(&mut buf) {
        Ok(n) if n > 0 => {
            let head = String::from_utf8_lossy(&buf[..n]);
            head.starts_with("HTTP/1.1 200") || head.starts_with("HTTP/1.0 200")
        }
        _ => false,
    }
}

fn spawn_backend(path: &Path) -> std::io::Result<(Child, u16)> {
    let port = free_port();
    let mut cmd = Command::new(path);
    cmd.arg("--no-browser")
        .arg("--port")
        .arg(port.to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    // If this desktop shell dies (including SIGTERM/SIGKILL), the kernel kills the
    // Python save engine with it instead of leaving an orphan holding a port.
    unsafe {
        cmd.pre_exec(|| {
            libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM);
            Ok(())
        });
    }
    let child = cmd.spawn()?;
    Ok((child, port))
}

fn wait_ready(port: u16, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if backend_ready(port) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(180));
    }
    false
}

fn error_html(msg: &str) -> String {
    let escaped = msg.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;");
    format!(
        "data:text/html;charset=utf-8,{}",
        urlencoding(&format!(
            "<html><body style=\"background:#0b0d0c;color:#e8e4d4;font-family:sans-serif;padding:40px\"><h2 style=\"color:#d9862b\">Pilgrim Garage could not start</h2><p>{}</p><p style=\"color:#9aa392\">Make sure the bundled backend is installed, or start with PILGRIM_BACKEND=/path/to/PilgrimGarage.</p></body></html>",
            escaped
        ))
    )
}

fn urlencoding(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => out.push(b as char),
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let backend = find_backend(app);
            let (url, child) = match backend {
                Some(path) => match spawn_backend(&path) {
                    Ok((mut child, port)) => {
                        if wait_ready(port, Duration::from_secs(25)) {
                            (
                                format!("http://127.0.0.1:{}/", port),
                                Some(child),
                            )
                        } else {
                            let _ = child.kill();
                            (
                                error_html("The save engine did not answer on its local port within 25 seconds."),
                                None,
                            )
                        }
                    }
                    Err(e) => (
                        error_html(&format!("Could not start the save engine ({}): {}", path.display(), e)),
                        None,
                    ),
                },
                None => (
                    error_html("The bundled save engine was not found."),
                    None,
                ),
            };
            app.manage(Backend(Mutex::new(child)));
            let parsed = url.parse().expect("valid startup url");
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(parsed))
                .title("Pilgrim Garage")
                .inner_size(1400.0, 900.0)
                .min_inner_size(1024.0, 680.0)
                .resizable(true)
                .on_page_load(|_window, payload| {
                    eprintln!("[pilgrim] page load: {}", payload.url());
                })
                .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Pilgrim Garage")
        .run(|app_handle, event| {
            if let RunEvent::Exit = event {
                if let Some(state) = app_handle.try_state::<Backend>() {
                    if let Ok(mut guard) = state.0.lock() {
                        if let Some(mut child) = guard.take() {
                            let _ = child.kill();
                            let _ = child.wait();
                        }
                    }
                }
            }
        });
}
