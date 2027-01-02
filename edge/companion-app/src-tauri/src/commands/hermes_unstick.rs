//! 11/24 林舟「这是为什么？」: 小鲶答到一半本机服务 (hermes) 重启, 那一轮被记成「结果未知」,
//! hermes 就把整个对话暂停 —— 之后发什么都只回 `unknown_execution`, 员工没有任何办法解开。
//! 这里给对话里那个「放弃卡住的那一轮」按钮用: 走 hermes 自己的控制通道 (跟 `hermes sessions discard`
//! 同一条 prompt.resolve_unknown), 先取消暂停期间排着队的消息 (员工当时看到的都是报错, 不该事后自己跑起来),
//! 再确认那一轮作废。不重放任何输入。

use std::path::{Path, PathBuf};

use serde::Serialize;

#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct UnstickResult {
    pub discarded: u32,
    pub cancelled: u32,
}

const SCRIPT: &str = r#"
import asyncio, json, sys
from hermes_cli.gateway_client import connect_gateway

async def main(sid):
    async with connect_gateway() as client:
        snap = await client.rpc("session.resume", session_id=sid)
        pending = snap.get("pending", [])
        if not any(row.get("status") == "unknown" for row in pending):
            # 没卡住 (可能已经被解开): 排着的是正常排队, 不能动
            print(json.dumps({"discarded": 0, "cancelled": 0}))
            return
        cancelled = 0
        for row in pending:
            if row.get("status") == "queued":
                await client.rpc("prompt.cancel", session_id=sid, admission_id=row["admission_id"])
                cancelled += 1
        discarded = 0
        for row in pending:
            if row.get("status") == "unknown":
                await client.rpc("prompt.resolve_unknown", session_id=sid, admission_id=row["admission_id"],
                                 execution_generation=row["execution_generation"])
                discarded += 1
        print(json.dumps({"discarded": discarded, "cancelled": cancelled}))

asyncio.run(main(sys.argv[1]))
"#;

pub(crate) fn parse_output(stdout: &str) -> Result<UnstickResult, String> {
    let line = stdout.lines().rev().find(|l| l.trim_start().starts_with('{')).ok_or("没有拿到结果")?;
    let v: serde_json::Value = serde_json::from_str(line.trim()).map_err(|e| e.to_string())?;
    let n = |k: &str| v.get(k).and_then(|x| x.as_u64()).unwrap_or(0) as u32;
    Ok(UnstickResult { discarded: n("discarded"), cancelled: n("cancelled") })
}

fn valid_session_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 128 && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

#[tauri::command]
pub async fn hermes_session_unstick(session_id: String, profile: Option<String>) -> Result<UnstickResult, String> {
    if !valid_session_id(&session_id) {
        return Err("会话 id 不对".into());
    }
    let root = super::hermes_plugin::hermes_home().ok_or("找不到 Hermes 目录")?;
    let out = run_hermes_script(SCRIPT, vec![session_id], session_home(&root, profile.as_deref())?).await?;
    parse_output(&out)
}

/// 这个对话归哪个 hermes 目录管: 跟专家聊的存在专家自己的 profile 里 (1.3.66)。
/// 控制通道按目录认人, 拿小鲶的目录去找专家的对话只会得到 not_found。
fn session_home(root: &Path, profile: Option<&str>) -> Result<PathBuf, String> {
    match profile {
        None => Ok(root.to_path_buf()),
        Some(id) => {
            let dir = super::expert_bots_profiles::profile_dir(root, id)?;
            if dir.is_dir() { Ok(dir) } else { Err("这位专家已经不在这台电脑上了".into()) }
        }
    }
}

/// 用 hermes 自己的 venv 跑一段控制通道脚本, 返回 stdout
async fn run_hermes_script(script: &'static str, args: Vec<String>, home: PathBuf) -> Result<String, String> {
    let python = super::codex_probe::hermes_python()?;
    let root = python
        .parent()
        .and_then(|p| p.parent())
        .and_then(|p| p.parent())
        .ok_or("Hermes 路径异常")?
        .to_path_buf();
    tauri::async_runtime::spawn_blocking(move || {
        let out = crate::services::process::python_command(&python)
            .current_dir(&root)
            .env("HERMES_HOME", &home)
            .arg("-c")
            .arg(script)
            .args(&args)
            .output()
            .map_err(|e| format!("启动失败: {e}"))?;
        if !out.status.success() {
            let err = String::from_utf8_lossy(&out.stderr);
            let tail: String = err.lines().rev().take(3).collect::<Vec<_>>().into_iter().rev().collect::<Vec<_>>().join(" / ");
            return Err(format!("本机服务没接受: {tail}"));
        }
        Ok(String::from_utf8_lossy(&out.stdout).into_owned())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_last_json_line() {
        let r = parse_output("warn: x\n{\"discarded\": 1, \"cancelled\": 6}\n").unwrap();
        assert_eq!(r, UnstickResult { discarded: 1, cancelled: 6 });
    }

    #[test]
    fn expert_chats_resolve_in_their_own_profile() {
        let root = tempfile::tempdir().unwrap();
        let dir = root.path().join("profiles").join("expert-ab12cd3");
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(session_home(root.path(), None).unwrap(), root.path());
        assert_eq!(session_home(root.path(), Some("expert-ab12cd3")).unwrap(), dir);
        assert!(session_home(root.path(), Some("expert-gone")).is_err());
        assert!(session_home(root.path(), Some("../../etc")).is_err());
    }

    #[test]
    fn rejects_odd_session_ids() {
        assert!(valid_session_id("20261106_142422_babcd2"));
        assert!(!valid_session_id("a;rm -rf"));
        assert!(!valid_session_id(""));
    }
}
