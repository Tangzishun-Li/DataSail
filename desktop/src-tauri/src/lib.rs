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

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::webview::PageLoadEvent;
use tauri::{Manager, WebviewWindow, WebviewWindowBuilder, WindowEvent};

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

/// webview 侧日志（页面加载/JS 错误上报，输出到 stderr，便于排查）
#[tauri::command]
fn log_msg(msg: String) {
    eprintln!("[webview] {msg}");
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // J2 更新体验：shell open 用系统浏览器打开下载链接（权限见 capabilities/default.json 的 shell:allow-open）
        .plugin(tauri_plugin_shell::init())
        .invoke_handler(tauri::generate_handler![get_api_base, log_msg])
        .setup(|app| {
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
