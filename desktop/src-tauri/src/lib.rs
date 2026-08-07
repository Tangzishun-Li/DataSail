//! DataSail 数帆 桌面客户端（Tauri 2 壳）
//!
//! 前端（React + React Flow）构建产物由 webview 加载，后端为独立的
//! FastAPI 服务（本地或远端）。API 地址解析：
//! 1. 环境变量 DATASAIL_API_BASE
//! 2. 配置文件 <app_config_dir>/config.json 里的 "api_base" 字段
//! 3. 默认 http://127.0.0.1:8000

use serde_json::Value;
use tauri::webview::PageLoadEvent;
use tauri::{Manager, WebviewUrl, WebviewWindowBuilder};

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
        .invoke_handler(tauri::generate_handler![get_api_base, log_msg])
        .setup(|app| {
            // 主窗口（builder 创建以便挂 on_page_load 诊断钩子）
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("DataSail 数帆")
                .inner_size(1280.0, 800.0)
                .min_inner_size(1024.0, 680.0)
                .resizable(true)
                .center()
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
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
