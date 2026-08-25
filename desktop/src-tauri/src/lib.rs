//! DataSail 数帆 桌面客户端（Tauri 2 壳）
//!
//! 前端（React + React Flow）构建产物由 webview 加载，后端为独立的
//! FastAPI 服务（本地或远端）。API 地址解析：
//! 1. 环境变量 DATASAIL_API_BASE
//! 2. 配置文件 <app_config_dir>/config.json 里的 "api_base" 字段
//! 3. 默认 http://127.0.0.1:8000
//!
//! 窗口状态记忆：主窗口尺寸/位置/最大化状态持久化到
//! <app_data_dir>/window-state.json，跨启动恢复（见 setup）。

// ── 单实例保护（端口锁，零依赖方案）────────────────────────────────
/// 进程启动时先尝试绑定 127.0.0.1:SINGLE_INSTANCE_PORT，绑定成功才继续
/// 初始化 Tauri 并持有该 listener 至应用退出；绑定失败说明已有 DataSail
/// 实例在运行——重复启动/双击两次会开出两个窗口、各自连接后端，可同时
/// 编辑同一流程互相覆盖（托盘/任务栏也会出现两个图标），此时打印提示、
/// 尽力唤起已有实例的主窗口（见 setup 唤醒线程）后立即退出（exit 0）。
///
/// 选值理由：47173 落在 IANA 已注册端口区间（1024–49151）内，不属于常见
/// 服务端口（后端 8000、vite dev 5173、postgres 5432、redis 6379 等），
/// 被其他软件占用的概率极低；固定值便于文档与排障。
const SINGLE_INSTANCE_HOST: &str = "127.0.0.1";
const SINGLE_INSTANCE_PORT: u16 = 47173;

/// 单实例锁：把 TcpListener 存入 Tauri state，随应用生命周期持有端口。
/// 不用 std::mem::forget 的原因：state 在应用退出时会被 drop，端口随进程
/// 自然释放、语义清晰；mem::forget 虽在进程退出时同样由内核回收 socket，
/// 但会留下永久泄漏，不如 state 直观、可审计。
struct SingleInstanceLock(std::net::TcpListener);

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs;
use std::io::Read as _;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::webview::PageLoadEvent;
use tauri::{Manager, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_autostart::ManagerExt as AutostartManagerExt;

/// 持久化的窗口几何状态（逻辑像素；maximized 单独标记，
/// x/y/width/height 始终是普通（未最大化）窗口的边界）。
#[derive(Clone, Copy, Serialize, Deserialize)]
struct WindowState {
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    #[serde(default)]
    maximized: bool,
}

/// 窗口状态文件路径：<app_data_dir>/window-state.json
fn window_state_path(app: &tauri::AppHandle) -> Option<PathBuf> {
    app.path()
        .app_data_dir()
        .ok()
        .map(|dir| dir.join("window-state.json"))
}

/// 读取并校验持久化的窗口状态；文件缺失/损坏/越界一律返回 None（由调用方回退默认）。
fn load_window_state(
    app: &tauri::AppHandle,
    min_width: f64,
    min_height: f64,
) -> Option<WindowState> {
    let path = window_state_path(app)?;
    let text = fs::read_to_string(&path).ok()?;
    let json: Value = serde_json::from_str(&text).ok()?;
    let state = WindowState {
        x: json.get("x")?.as_f64()?,
        y: json.get("y")?.as_f64()?,
        width: json.get("width")?.as_f64()?,
        height: json.get("height")?.as_f64()?,
        maximized: json
            .get("maximized")
            .and_then(Value::as_bool)
            .unwrap_or(false),
    };
    validate_window_state(app, state, min_width, min_height)
}

/// 数值合法性 + 屏幕可见区域校验：
/// - width/height 必须 ≥ tauri.conf.json 的 minWidth/minHeight（NaN/0/负数同样拒绝）；
/// - 窗口矩形必须与某个显示器的可用区域相交，否则视为越界，回退默认；
/// - 相交时把位置/尺寸收进该显示器可用区域内，保证下次启动窗口完全可见。
fn validate_window_state(
    app: &tauri::AppHandle,
    mut state: WindowState,
    min_width: f64,
    min_height: f64,
) -> Option<WindowState> {
    if !(state.width >= min_width) || !(state.height >= min_height) {
        return None;
    }
    let monitors = app.available_monitors().ok()?;
    let (rx1, ry1, rx2, ry2) = (
        state.x,
        state.y,
        state.x + state.width,
        state.y + state.height,
    );
    // 与窗口矩形相交面积最大的显示器（逻辑坐标工作区）
    let mut best: Option<(f64, f64, f64, f64, f64)> = None; // (area, wax, way, waw, wah)
    for monitor in monitors {
        let wa = monitor.work_area();
        let sf = monitor.scale_factor().max(0.1);
        let (wax, way) = (wa.position.x as f64 / sf, wa.position.y as f64 / sf);
        let (waw, wah) = (wa.size.width as f64 / sf, wa.size.height as f64 / sf);
        let ix = (rx2.min(wax + waw) - rx1.max(wax)).max(0.0);
        let iy = (ry2.min(way + wah) - ry1.max(way)).max(0.0);
        let area = ix * iy;
        if area > 0.0 && best.as_ref().map_or(true, |b| area > b.0) {
            best = Some((area, wax, way, waw, wah));
        }
    }
    let (_, wax, way, waw, wah) = best?;
    // 尺寸不超出工作区，位置收进工作区
    state.width = state.width.min(waw);
    state.height = state.height.min(wah);
    state.x = (state.x - wax).clamp(0.0, (waw - state.width).max(0.0)) + wax;
    state.y = (state.y - way).clamp(0.0, (wah - state.height).max(0.0)) + way;
    Some(state)
}

/// 读取窗口当前几何（逻辑像素）。
fn current_window_state(win: &WebviewWindow) -> Option<WindowState> {
    let pos = win.outer_position().ok()?;
    let size = win.inner_size().ok()?;
    let sf = win.scale_factor().ok()?.max(0.1);
    Some(WindowState {
        x: pos.x as f64 / sf,
        y: pos.y as f64 / sf,
        width: size.width as f64 / sf,
        height: size.height as f64 / sf,
        maximized: win.is_maximized().unwrap_or(false),
    })
}

/// 写回 window-state.json（失败仅打日志，不阻塞窗口生命周期）。
fn save_window_state(path: &Option<PathBuf>, bounds: WindowState, maximized: bool) {
    let Some(path) = path else { return };
    let json = match serde_json::to_string_pretty(&WindowState {
        maximized,
        ..bounds
    }) {
        Ok(json) => json,
        Err(e) => {
            eprintln!("[window-state] serialize failed: {e}");
            return;
        }
    };
    if let Some(dir) = path.parent() {
        let _ = fs::create_dir_all(dir);
    }
    if let Err(e) = fs::write(path, json) {
        eprintln!("[window-state] write failed: {e}");
    }
}

// ── 本机后端自愈（Run47-A）──────────────────────────────────────────
/// 双击 App 时不再要求「先跑过 open-desktop.sh」：启动/请求前探测默认本机
/// 地址，不在跑就拉起 backend/.venv 的 uvicorn 并等健康检查通过。
///
/// 仅当解析到的 api_base 指向回环地址时才尝试拉起——远端 NAS 部署
/// （DATASAIL_API_BASE / config.json 指到别的机器）绝不能在本机乱起进程。

/// 判断 host 是否为本机回环（127.x / localhost / [::1] / 0.0.0.0）
fn is_loopback_base(base: &str) -> bool {
    let rest = match base.strip_prefix("http://") {
        Some(r) => r,
        None => match base.strip_prefix("https://") {
            Some(r) => r,
            None => return false,
        },
    };
    let authority = rest.split('/').next().unwrap_or("");
    // 去掉 IPv6 方括号与端口段
    let host = if let Some(idx) = authority.rfind(']') {
        &authority[1..idx]
    } else {
        authority.split(':').next().unwrap_or("")
    };
    let h = host.to_ascii_lowercase();
    h == "localhost" || h == "[::1]" || h == "::1" || h == "0.0.0.0" || h.starts_with("127.")
}

/// 探测后端健康接口；2 秒超时，任何响应（含非 200）都算「有服务在」。
/// 直接用 ureq 自带超时（覆盖连接+响应全程），连接被拒立即返回 false。
fn probe_backend_health(base: &str) -> bool {
    let url = format!("{base}/api/health");
    ureq::get(&url)
        .timeout(Duration::from_secs(2))
        .call()
        .is_ok()
}

/// 定位本机后端可执行文件：优先仓库 backend/.venv，其次 uv run。
/// 返回 (program, args)；None 表示找不到运行环境。
#[cfg(target_os = "macos")]
fn locate_local_backend() -> Option<(PathBuf, Vec<String>)> {
    let candidates = [
        Some(PathBuf::from(
            "/Users/litz/codespace/DataSail/backend/.venv/bin/python",
        )),
        dirs_home().map(|h| h.join("codespace/DataSail/backend/.venv/bin/python")),
    ];
    for c in candidates.into_iter().flatten() {
        if c.is_file() {
            return Some((
                c,
                vec![
                    "-m".to_string(),
                    "uvicorn".to_string(),
                    "app.main:app".to_string(),
                    "--host".to_string(),
                    "127.0.0.1".to_string(),
                    "--port".to_string(),
                    "8000".to_string(),
                ],
            ));
        }
    }
    None
}

#[cfg(not(target_os = "macos"))]
fn locate_local_backend() -> Option<(PathBuf, Vec<String>)> {
    None
}

fn dirs_home() -> Option<PathBuf> {
    std::env::var_os("HOME").map(PathBuf::from)
}

/// 拉起本机后端（detached）：cwd=backend 目录，清掉 PYTHONPATH（hermes venv
/// 全局污染会撞 pydantic_core），stdout/stderr 重定向到日志文件。
#[cfg(target_os = "macos")]
fn spawn_local_backend() -> Result<(), String> {
    let Some((program, args)) = locate_local_backend() else {
        return Err("未找到本机后端运行环境（backend/.venv）".to_string());
    };
    // 从 python 可执行路径向上找 backend 目录：判据是该目录下存在 app/main.py
    // （…/backend/.venv/bin/python → …/backend）。不依赖固定层级，防路径变动。
    let cwd = program
        .ancestors()
        .find(|p| p.join("app").join("main.py").is_file())
        .ok_or_else(|| "无法定位 backend 目录（缺 app/main.py）".to_string())?
        .to_path_buf();
    let log_path = std::env::temp_dir().join("datasail-backend.log");
    let log = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .map_err(|e| format!("打开后端日志失败：{e}"))?;
    let err_log = log
        .try_clone()
        .map_err(|e| format!("复制日志句柄失败：{e}"))?;
    std::process::Command::new(&program)
        .args(&args)
        .current_dir(&cwd)
        .env_remove("PYTHONPATH")
        .stdout(log)
        .stderr(err_log)
        .spawn()
        .map_err(|e| format!("启动后端进程失败：{e}"))?;
    blog(&format!("已拉起本机后端（cwd={}）", cwd.display()));
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn spawn_local_backend() -> Result<(), String> {
    Err("当前平台暂不支持自动拉起后端".to_string())
}

/// 诊断日志（stderr 在某些启动方式下不可见，落盘一份便于排查）
fn blog(msg: &str) {
    let line = format!(
        "[{} {msg}]\n",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0)
    );
    let _ = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open("/tmp/datasail-shell.log")
        .and_then(|mut f| std::io::Write::write_all(&mut f, line.as_bytes()));
}

/// 确保本机后端可用：活着 → ok；死了 → 拉起并轮询健康检查（最多 ~20s）。
/// 返回最终状态字符串供前端展示。
fn ensure_backend_inner(base: &str) -> Result<String, String> {
    blog(&format!("ensure_backend 开始：base={base}"));
    if !is_loopback_base(base) {
        // 远端部署：不做本机自愈，交给前端直接报错
        blog("远端地址，跳过本机自愈");
        return Ok(format!("remote:{base}"));
    }
    if probe_backend_health(base) {
        blog("后端已在运行");
        return Ok("already-running".to_string());
    }
    eprintln!("[backend] 本机后端无响应，自动拉起…");
    blog("本机后端无响应，自动拉起…");
    spawn_local_backend()?;
    // 轮询等就绪：20 × 1s
    for _ in 0..20 {
        std::thread::sleep(Duration::from_secs(1));
        if probe_backend_health(base) {
            return Ok("started".to_string());
        }
    }
    Err("后端已拉起但健康检查超时（日志见 /tmp/datasail-backend.log）".to_string())
}

/// 前端启动时调用：确保默认本机后端在跑（没跑就自动拉起来）。
/// 远端地址直接返回 remote:*，不阻塞登录流程。
#[tauri::command]
fn ensure_backend(app: tauri::AppHandle) -> Result<String, String> {
    let base = get_api_base(app);
    ensure_backend_inner(&base)
}

/// 探测指定地址的后端健康状态（设置弹窗「测试连接」用，绕系统代理）。
#[tauri::command]
fn probe_backend(base: String) -> Result<bool, String> {
    let normalized = normalize_api_base(&base)?;
    Ok(probe_backend_health(&normalized))
}

// ── 直连 API 通道（Run47-B）────────────────────────────────────────
/// WKWebView 的 fetch 走 macOS 系统代理（Clash 等）；代理切换/重载瞬间会
/// 把发往 127.0.0.1:8000 的请求也劫走 → 登录页瞬报「网络连接失败」。
/// 中央通道改经 Rust 侧 ureq 直连：不读系统代理、连接级超时，彻底绕开。
///
/// 协议：invoke('api_fetch', { method, path, headers, body }) → JSON 字符串
/// { status, headers: {"content-type": ...}, bodyBase64 | bodyText }
/// （body 默认按文本返回，二进制/含控制字符时退 base64）

const API_FETCH_TIMEOUT_SECS: u64 = 15;
const MAX_BODY_BYTES: usize = 64 * 1024 * 1024;

#[derive(Serialize)]
struct ApiFetchResult {
    status: u16,
    #[serde(rename = "contentType")]
    content_type: Option<String>,
    #[serde(rename = "bodyText")]
    body_text: Option<String>,
    #[serde(rename = "bodyBase64")]
    body_base64: Option<String>,
}

/// 单次 HTTP 请求执行（不含重试，重试逻辑留在前端保持原有语义）。
fn api_fetch_once(
    base: &str,
    method: &str,
    path: &str,
    header_pairs: &[(String, String)],
    body: Option<&str>,
) -> Result<ApiFetchResult, String> {
    let url = format!("{base}{path}");
    let mut req = match method.to_ascii_uppercase().as_str() {
        "GET" => ureq::get(&url),
        "POST" => ureq::post(&url),
        "PUT" => ureq::put(&url),
        "DELETE" => ureq::delete(&url),
        "PATCH" => ureq::patch(&url),
        "HEAD" => ureq::request("HEAD", &url),
        _ => return Err(format!("不支持的方法：{method}")),
    };
    req = req.timeout(Duration::from_secs(API_FETCH_TIMEOUT_SECS));
    for (k, v) in header_pairs {
        req = req.set(k, v);
    }
    let result: Result<ureq::Response, ureq::Error> = match body {
        Some(b) => req.send_string(b),
        None => req.call(),
    };
    // 非 2xx 也把响应体带回（前端要读 detail / 2FA code 等字段），不当作传输错误
    let resp = match result {
        Ok(resp) => resp,
        Err(ureq::Error::Status(code, resp)) => {
            let mut text = String::new();
            let ctype = resp
                .header("content-type")
                .unwrap_or("")
                .to_ascii_lowercase();
            if ctype.contains("json") || ctype.contains("text") {
                let _ = resp.into_reader().take(1 << 20).read_to_string(&mut text);
            }
            return Ok(ApiFetchResult {
                status: code,
                content_type: if ctype.is_empty() { None } else { Some(ctype) },
                body_text: if text.is_empty() { None } else { Some(text) },
                body_base64: None,
            });
        }
        Err(ureq::Error::Transport(t)) => {
            let msg = t.to_string();
            if msg.contains("timed out") || msg.contains("timeout") {
                return Err("__TIMEOUT__".to_string());
            }
            eprintln!("[api_fetch] transport error: {msg}");
            return Err("__NETWORK__".to_string());
        }
    };

    // 成功响应（2xx）：先取 status/content-type 再消费 body reader；
    // 文本可读（UTF-8 且无控制字符）按 text 返回，否则退 base64。
    let status = resp.status();
    let content_type = resp.header("content-type").map(|s| s.to_string());
    let mut bytes = Vec::new();
    resp.into_reader()
        .take(MAX_BODY_BYTES as u64)
        .read_to_end(&mut bytes)
        .map_err(|e| format!("读取响应体失败：{e}"))?;
    use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
    let has_ctrl = bytes.iter().any(|&b| b < 0x09 || (0x0e..=0x1f).contains(&b));
    let (body_text, body_base64) = if has_ctrl {
        (None, Some(BASE64.encode(&bytes)))
    } else {
        match String::from_utf8(bytes) {
            Ok(text) => (Some(text), None),
            Err(err) => (None, Some(BASE64.encode(err.into_bytes()))),
        }
    };
    Ok(ApiFetchResult {
        status,
        content_type,
        body_text,
        body_base64,
    })
}

/// 前端中央 API 通道：经 Rust 直连后端（不读系统代理）。错误以哨兵字符串
/// 返回：__TIMEOUT__ / __NETWORK__ / 中文原因，前端映射为对应 ApiError。
#[tauri::command]
fn api_fetch(
    app: tauri::AppHandle,
    method: String,
    path: String,
    headers: Option<Vec<Vec<String>>>,
    body: Option<String>,
) -> Result<ApiFetchResult, String> {
    if !path.starts_with('/') {
        return Err("path 必须以 / 开头".to_string());
    }
    let base = get_api_base(app);
    let mut pairs: Vec<(String, String)> = Vec::new();
    if let Some(rows) = headers {
        for row in rows.into_iter().filter(|r| r.len() == 2) {
            let mut it = row.into_iter();
            let k = it.next().unwrap_or_default();
            let v = it.next().unwrap_or_default();
            pairs.push((k, v));
        }
    }
    match api_fetch_once(&base, &method, &path, &pairs, body.as_deref()) {
        Ok(result) => Ok(result),
        Err(sentinel) if sentinel == "__TIMEOUT__" => Err("__TIMEOUT__".to_string()),
        Err(sentinel) if sentinel == "__NETWORK__" => Err("__NETWORK__".to_string()),
        Err(other) => Err(other),
    }
}

/// 返回后端 API 地址（供前端 get_api_base 命令调用）。
#[tauri::command]
fn get_api_base(app: tauri::AppHandle) -> String {
    // 1) 环境变量优先
    if let Ok(v) = std::env::var("DATASAIL_API_BASE") {
        let v = v.trim();
        if !v.is_empty() {
            return v.trim_end_matches('/').to_string();
        }
    }
    // 2) 配置文件 config.json {"api_base": "..."}
    if let Ok(dir) = app.path().app_config_dir() {
        let file = dir.join("config.json");
        if let Ok(text) = std::fs::read_to_string(&file) {
            if let Ok(json) = serde_json::from_str::<Value>(&text) {
                if let Some(base) = json.get("api_base").and_then(Value::as_str) {
                    let base = base.trim();
                    if !base.is_empty() {
                        return base.trim_end_matches('/').to_string();
                    }
                }
            }
        }
    }
    // 3) 默认本地后端
    "http://127.0.0.1:8000".to_string()
}

/// 校验并规范化后端地址：trim 空白与尾部 `/`，必须 http/https 开头；
/// 非法输入返回 Err(中文提示)，供前端直接展示。
fn normalize_api_base(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err("后端地址不能为空".to_string());
    }
    if !(trimmed.starts_with("http://") || trimmed.starts_with("https://")) {
        return Err("后端地址必须以 http:// 或 https:// 开头".to_string());
    }
    Ok(trimmed.to_string())
}

/// 写 <config_dir>/config.json 的 "api_base" 字段：
/// - 保留文件中已有的其它字段（合并而非覆盖整个文件）；
/// - 文件不存在/损坏视为空对象重建（不因坏配置阻塞写盘）；
/// - 目录不存在时自动创建。
/// 抽成独立函数以便单元测试（不依赖 Tauri AppHandle）。
fn write_api_base_config(config_dir: &Path, base: &str) -> Result<(), String> {
    let file = config_dir.join("config.json");
    let mut json = fs::read_to_string(&file)
        .ok()
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    json["api_base"] = Value::String(base.to_string());
    let text = serde_json::to_string_pretty(&json).map_err(|e| format!("序列化配置失败：{e}"))?;
    fs::create_dir_all(config_dir).map_err(|e| format!("创建配置目录失败：{e}"))?;
    fs::write(&file, text).map_err(|e| format!("写入配置文件失败：{e}"))?;
    Ok(())
}

/// 保存后端 API 地址（Run34-B）：前端设置弹窗 invoke 本命令。
/// 校验 http/https 前缀并 trim 尾部 `/` 后写入 <app_config_dir>/config.json，
/// 返回规范化后的地址；失败返回 Err(中文提示)。重启应用后生效（运行中内存
/// 地址不变，由前端提示用户重启）。
#[tauri::command]
fn set_api_base(app: tauri::AppHandle, base: String) -> Result<String, String> {
    let normalized = normalize_api_base(&base)?;
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|e| format!("无法定位应用配置目录：{e}"))?;
    write_api_base_config(&dir, &normalized)?;
    Ok(normalized)
}

/// 读取开机自启状态（Run39-D）：透传 tauri-plugin-autostart 的 is_enabled。
/// macOS 走 LaunchAgent（~/Library/LaunchAgents）、Windows 走注册表 Run 键、
/// Linux 走 ~/.config/autostart 目录；失败返回 Err(中文提示，供前端 toast)。
#[tauri::command]
fn get_autostart(app: tauri::AppHandle) -> Result<bool, String> {
    app.autolaunch()
        .is_enabled()
        .map_err(|e| format!("读取开机自启状态失败：{e}"))
}

/// 设置开机自启（Run39-D）：enable/disable 写盘后回读真实状态返回
/// （前端据此同步开关，避免「显示已开实则未生效」的错觉）。
#[tauri::command]
fn set_autostart(app: tauri::AppHandle, enabled: bool) -> Result<bool, String> {
    if enabled {
        app.autolaunch()
            .enable()
            .map_err(|e| format!("开启开机自启失败：{e}"))?;
    } else {
        app.autolaunch()
            .disable()
            .map_err(|e| format!("关闭开机自启失败：{e}"))?;
    }
    app.autolaunch()
        .is_enabled()
        .map_err(|e| format!("读取开机自启状态失败：{e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "datasail_set_api_base_test_{}_{}",
            name,
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn normalize_trims_trailing_slashes_and_space() {
        assert_eq!(
            normalize_api_base("  http://192.168.1.10:8000///  ").unwrap(),
            "http://192.168.1.10:8000"
        );
        assert_eq!(
            normalize_api_base("https://nas.example.com/").unwrap(),
            "https://nas.example.com"
        );
        assert_eq!(
            normalize_api_base("http://127.0.0.1:8000").unwrap(),
            "http://127.0.0.1:8000"
        );
    }

    #[test]
    fn normalize_rejects_invalid_input() {
        assert!(normalize_api_base("").is_err());
        assert!(normalize_api_base("   ").is_err());
        assert!(normalize_api_base("127.0.0.1:8000").is_err());
        assert!(normalize_api_base("ftp://nas").is_err());
        // "http://" trim 尾部 / 后为 "http:"，不再以 http:// 开头 → 拒绝（无主机段）
        assert!(normalize_api_base("http://").is_err());
        // 主机段不合法（如缺端口）时仍可通过前缀校验，最终由前端「测试连接」把关
        assert!(normalize_api_base("http://127.0.0.1:8000").is_ok());
    }

    #[test]
    fn write_creates_file_with_api_base_field() {
        let dir = temp_dir("create");
        write_api_base_config(&dir, "http://192.168.1.10:8000").unwrap();
        let json: Value =
            serde_json::from_str(&fs::read_to_string(dir.join("config.json")).unwrap()).unwrap();
        assert_eq!(json["api_base"], "http://192.168.1.10:8000");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn write_preserves_existing_fields() {
        let dir = temp_dir("merge");
        fs::write(
            dir.join("config.json"),
            r#"{"theme":"dark","api_base":"http://old:9000"}"#,
        )
        .unwrap();
        write_api_base_config(&dir, "https://new.example.com").unwrap();
        let json: Value =
            serde_json::from_str(&fs::read_to_string(dir.join("config.json")).unwrap()).unwrap();
        assert_eq!(json["theme"], "dark");
        assert_eq!(json["api_base"], "https://new.example.com");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn write_recovers_from_corrupt_existing_file() {
        let dir = temp_dir("corrupt");
        fs::write(dir.join("config.json"), "{not-json!!").unwrap();
        write_api_base_config(&dir, "http://127.0.0.1:8000").unwrap();
        let json: Value =
            serde_json::from_str(&fs::read_to_string(dir.join("config.json")).unwrap()).unwrap();
        assert_eq!(json["api_base"], "http://127.0.0.1:8000");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn loopback_detection_covers_common_hosts() {
        // 回环：应尝试本机自愈
        for base in [
            "http://127.0.0.1:8000",
            "http://localhost:8000",
            "http://127.0.0.1",
            "https://localhost:9000",
            "http://[::1]:8000",
            "http://127.9.9.9:1234",
        ] {
            assert!(is_loopback_base(base), "{base} 应判定为回环");
        }
        // 非回环：绝不在本机拉起后端
        for base in [
            "http://192.168.1.10:8000",
            "https://nas.example.com",
            "http://10.0.0.5:8000",
            "ftp://127.0.0.1", // 非 http(s) 前缀直接不认
        ] {
            assert!(!is_loopback_base(base), "{base} 不应判定为回环");
        }
    }

    /// E2E（真实拉起）：本机后端不在跑时，ensure_backend_inner 应把仓库
    /// backend/.venv 的 uvicorn 拉起来并等到健康检查通过。
    /// 仅在满足前提（macOS + venv 存在 + 8000 空闲）时执行，否则跳过。
    #[test]
    fn ensure_backend_starts_real_backend() {
        if !cfg!(target_os = "macos")
            || !Path::new("/Users/litz/codespace/DataSail/backend/.venv/bin/python").is_file()
        {
            println!("skip: 非 macOS 或无 backend/.venv");
            return;
        }
        use std::net::TcpListener;
        if TcpListener::bind(("127.0.0.1", 8000)).is_ok() {
            println!("skip: 8000 已被占用，避免干扰真实服务");
            let _ = fs::remove_file("/tmp/datasail-shell.log");
            return;
        }
        let _ = fs::remove_file("/tmp/datasail-shell.log");
        let status = ensure_backend_inner("http://127.0.0.1:8000").expect("自愈应成功");
        assert!(
            status == "started" || status == "already-running",
            "意外状态: {status}"
        );
        // 拉起的进程必须真的活着且健康
        assert!(
            probe_backend_health("http://127.0.0.1:8000"),
            "拉起后健康检查应通过"
        );
        // 收尾：杀掉测试拉起的 uvicorn（仅匹配本次测试的 uvicorn 命令行）
        let _ = std::process::Command::new("pkill")
            .args(["-f", "uvicorn app.main:app --host 127.0.0.1 --port 8000"])
            .status();
        std::thread::sleep(Duration::from_millis(500));
    }

    /// E2E（直连通道）：对真实后端发 GET /api/health，走 api_fetch_once 全链路。
    #[test]
    fn api_fetch_once_hits_health_endpoint() {
        // 前置：确保有后端可打（复用上面的拉起逻辑；已在跑则直接用）
        if !probe_backend_health("http://127.0.0.1:8000") {
            let _ = fs::remove_file("/tmp/datasail-shell.log");
            ensure_backend_inner("http://127.0.0.1:8000").expect("自愈应成功");
        }
        let result = api_fetch_once(
            "http://127.0.0.1:8000",
            "GET",
            "/api/health",
            &[],
            None,
        )
        .expect("health 请求应成功");
        assert_eq!(result.status, 200);
        let body = result.body_text.expect("health 应返回 JSON 文本");
        assert!(body.contains("\"status\":\"ok\""), "实际响应: {body}");
        let ctype = result.content_type.unwrap_or_default();
        assert!(ctype.contains("json"), "content-type 应为 json: {ctype}");
        // 收尾同上
        let _ = std::process::Command::new("pkill")
            .args(["-f", "uvicorn app.main:app --host 127.0.0.1 --port 8000"])
            .status();
        std::thread::sleep(Duration::from_millis(500));
    }
}

/// webview 侧日志（页面加载/JS 错误上报，输出到 stderr，便于排查）
#[tauri::command]
fn log_msg(msg: String) {
    eprintln!("[webview] {msg}");
}

/// 是否注册 tauri-plugin-updater（Run42-E 自动更新）：
/// 仅当 tauri.conf.json 的 plugins.updater 同时配置了非空 pubkey 与非空 endpoints 才注册。
/// 当前仓库为无签名本地构建（pubkey 占位空串），插件不注册 → 前端 invoke plugin:updater|*
/// 失败并自动降级为「检查更新 → 前往下载」手动路径，保证无签名构建不炸；
/// 正式签名发布时（tauri.conf.json 填 pubkey + 发布 latest.json/签名资产）无需改代码即自动启用。
/// 配置经 include_str! 编译期嵌入，与 generate_context! 同源，无运行时文件系统依赖。
fn updater_configured() -> bool {
    let cfg: Value = serde_json::from_str(include_str!("../tauri.conf.json"))
        .expect("tauri.conf.json 解析失败（编译期嵌入，见 updater_configured）");
    let Some(updater) = cfg.pointer("/plugins/updater") else {
        return false;
    };
    let pubkey = updater.get("pubkey").and_then(Value::as_str).unwrap_or("");
    let endpoints = updater
        .get("endpoints")
        .and_then(Value::as_array)
        .map(|a| a.len())
        .unwrap_or(0);
    !pubkey.trim().is_empty() && endpoints > 0
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // 决定性诊断：进程入口即落盘，验证「运行的二进制是否包含本代码」
    blog(&format!(
        "run() 入口 pid={}",
        std::process::id()
    ));
    // 单实例保护：先抢端口锁再初始化 Tauri。绑定失败 = 已有实例在运行，
    // 第二个实例在这里直接退出（exit 0），不会出现两个窗口/进程同时连
    // 后端编辑同一流程互相覆盖的情况。
    let lock = match std::net::TcpListener::bind((SINGLE_INSTANCE_HOST, SINGLE_INSTANCE_PORT)) {
        Ok(lock) => lock,
        Err(_) => {
            eprintln!(
                "[single-instance] DataSail 已在运行（127.0.0.1:{} 端口被占用），本实例退出",
                SINGLE_INSTANCE_PORT
            );
            // 尽力唤起已有实例的主窗口（最小化/隐藏时恢复）：connect 即触发
            // 对方唤醒线程的 accept，由对方执行 unminimize/show/set_focus。
            let _ = std::net::TcpStream::connect((SINGLE_INSTANCE_HOST, SINGLE_INSTANCE_PORT));
            std::process::exit(0);
        }
    };

    let mut builder = tauri::Builder::default()
        // J2 更新体验：shell open 用系统浏览器打开下载链接（权限见 capabilities/default.json 的 shell:allow-open）
        .plugin(tauri_plugin_shell::init())
        // Run34-A：桌面端系统通知（调度失败/Key 预警等经前端 notifyPrefs 的
        // plugin:notification|notify 直调触发；权限见 capabilities/default.json 的 notification:default）
        .plugin(tauri_plugin_notification::init())
        // Run39-D：开机自启（macOS LaunchAgent / Windows 注册表 / Linux autostart 目录；
        // 前端经 get_autostart / set_autostart 命令读写，权限见 capabilities/default.json 的 autostart:default）
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            Some(vec![]),
        ));
    // Run42-E：应用内自动更新（仅正式签名发布注册；无 pubkey 的本地构建不注册，见 updater_configured。
    // 注册后前端经 plugin:updater|check/download/install 命令走应用内下载安装，
    // 权限见 capabilities/default.json 的 updater:default）
    if updater_configured() {
        builder = builder.plugin(tauri_plugin_updater::Builder::new().build());
    }
    builder
        .invoke_handler(tauri::generate_handler![
            get_api_base,
            set_api_base,
            log_msg,
            get_autostart,
            set_autostart,
            ensure_backend,
            probe_backend,
            api_fetch
        ])
        .setup(|app| {
            blog("setup 进入");
            // 唤醒线程：持有 listener 克隆，任一新连接（第二个实例的 connect）
            // 即唤起主窗口。线程随进程退出终止，不阻塞应用退出。
            if let Ok(wake_lock) = lock.try_clone() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    for conn in wake_lock.incoming() {
                        if conn.is_err() {
                            continue;
                        }
                        if let Some(win) = handle.get_webview_window("main") {
                            let _ = win.unminimize();
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                });
            } else {
                eprintln!("[single-instance] listener 克隆失败，唤醒功能不可用（端口锁仍生效）");
            }
            // 端口锁存入 state：随应用生命周期持有，退出时释放（见 SingleInstanceLock）
            app.manage(SingleInstanceLock(lock));

            // 主窗口默认尺寸/最小尺寸由 tauri.conf.json 的 app.windows.main 定义
            //（create: false → 不自动创建，这里 from_config 手动构建，以便挂 on_page_load 诊断钩子）
            let win_cfg = app
                .config()
                .app
                .windows
                .iter()
                .find(|w| w.label == "main")
                .expect("tauri.conf.json 缺少 app.windows.main 窗口配置");
            let min_width = win_cfg.min_width.unwrap_or(960.0);
            let min_height = win_cfg.min_height.unwrap_or(600.0);

            // 启动恢复：读 window-state.json；缺失/损坏/越界则回退默认并居中
            let restored = load_window_state(app.handle(), min_width, min_height);
            let initial_bounds = restored.unwrap_or(WindowState {
                x: 0.0,
                y: 0.0,
                width: win_cfg.width,
                height: win_cfg.height,
                maximized: false,
            });
            let mut builder = WebviewWindowBuilder::from_config(app.handle(), win_cfg)?;
            if let Some(state) = restored {
                builder = builder
                    .position(state.x, state.y)
                    .inner_size(state.width, state.height);
                if state.maximized {
                    builder = builder.maximized(true);
                }
            } else {
                builder = builder.center();
            }
            let window = builder
                .on_page_load(|_win, payload| {
                    eprintln!(
                        "[webview] {} {}",
                        match payload.event() {
                            PageLoadEvent::Started => "STARTED",
                            PageLoadEvent::Finished => "FINISHED",
                        },
                        payload.url()
                    );
                })
                .build()?;
            blog("主窗口创建成功");

            // 窗口状态记忆：moved/resized 防抖（500ms）写盘；关闭前立即落盘
            let state_file = window_state_path(app.handle());
            let normal_bounds = Arc::new(Mutex::new(initial_bounds));
            let save_pending = Arc::new(Mutex::new(false));

            let win_for_events = window.clone();
            let bounds_for_events = normal_bounds.clone();
            let file_for_events = state_file.clone();
            let pending_for_events = save_pending.clone();
            window.on_window_event(move |event| match event {
                WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
                    // 非最大化时记录常规几何；最大化期间的事件携带最大化边界，忽略
                    if let Ok(false) = win_for_events.is_maximized() {
                        if let Some(bounds) = current_window_state(&win_for_events) {
                            *bounds_for_events.lock().unwrap() = bounds;
                        }
                    }
                    // 防抖：500ms 内无新事件才写盘
                    let mut pending = pending_for_events.lock().unwrap();
                    if !*pending {
                        *pending = true;
                        let pending = pending_for_events.clone();
                        let win = win_for_events.clone();
                        let file = file_for_events.clone();
                        let bounds = bounds_for_events.clone();
                        std::thread::spawn(move || {
                            std::thread::sleep(Duration::from_millis(500));
                            let mut p = pending.lock().unwrap();
                            if *p {
                                *p = false;
                                save_window_state(
                                    &file,
                                    *bounds.lock().unwrap(),
                                    win.is_maximized().unwrap_or(false),
                                );
                            }
                        });
                    }
                }
                WindowEvent::CloseRequested { .. } => {
                    // 关闭前立即落盘，避免丢最后一次调整
                    save_window_state(
                        &file_for_events,
                        *bounds_for_events.lock().unwrap(),
                        win_for_events.is_maximized().unwrap_or(false),
                    );
                }
                _ => {}
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
