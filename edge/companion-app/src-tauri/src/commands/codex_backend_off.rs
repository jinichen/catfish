//! 正式包里的 `codex_backend` —— 顶替同名的完整实现 (见 commands/mod.rs 的 cfg)。
//!
//! 12/26 定的: Codex 直连 OpenAI, 不经中央网关, 只留在开发机上 (`npm run tauri:dev`),
//! 发给员工的包不带。所以这里不找 Codex、不列 Codex 模型、也没有启用的路。
//!
//! 留下的只有「切回普通模型」: 换模型时前端都会调 `codex_backend_select_model`,
//! 万一这台机器的 Hermes 配置停在 Codex 上 (开发模式切过去没切回来), 靠它恢复。

use serde::Serialize;

use super::codex_gateway::{hermes_api_ready, restart_hermes_gateway_if_down};
use super::codex_helper::run_hermes_helper;
use super::codex_shim::remove_hermes_codex_shim;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ModelSelectResult {
    pub requires_new_session: bool,
}

/// 正式包没有本机模型源。
pub fn catalog_models() -> Vec<serde_json::Value> {
    Vec::new()
}

#[tauri::command]
pub async fn codex_backend_select_model(model: String) -> Result<ModelSelectResult, String> {
    if model.trim().is_empty() {
        return Err("模型名不能为空".to_string());
    }
    tauri::async_runtime::spawn_blocking(|| {
        // 固定 disable, 不用 select —— select 遇到 gpt-* 会去启用 Codex。
        let state = run_hermes_helper("disable", None, None)?;
        remove_hermes_codex_shim();
        if !hermes_api_ready() {
            restart_hermes_gateway_if_down()?;
        }
        Ok(ModelSelectResult {
            requires_new_session: state.result.is_some_and(|r| r.requires_new_session),
        })
    })
    .await
    .map_err(|error| format!("模型切换失败: {error}"))?
}
