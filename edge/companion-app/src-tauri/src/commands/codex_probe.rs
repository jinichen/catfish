//! Codex 后端的路径解析与二进制探测。
//!
//! 2026-08-15 从 codex_backend.rs 切出来 (1112 行超限)。纯搬迁, 逻辑一行未改,
//! 只放宽了跨模块要用的几个的可见性。
//!
//! 这一层是另外三层 (helper / shim / gateway) 共同的地基: 它们都要问
//! "hermes 装在哪、python 在哪"。

#[cfg(debug_assertions)]
use std::collections::HashSet;
#[cfg(debug_assertions)]
use std::path::Path;
use std::path::PathBuf;
#[cfg(debug_assertions)]
use std::process::{Output, Stdio};

/// 找 Codex 的那几个函数只编进开发模式 (12/26, 见 codex_backend_off.rs)。
#[cfg(debug_assertions)]
#[derive(Debug, Clone)]
pub(crate) struct CodexProbe {
    pub(crate) path: PathBuf,
    pub(crate) version_text: String,
    pub(crate) version: (u32, u32, u32),
    pub(crate) logged_in: bool,
}

pub(crate) fn home_dir() -> Result<PathBuf, String> {
    crate::util::paths::home_env()
        .map(PathBuf::from)
        .map_err(|_| "找不到用户主目录".to_string())
}

pub(crate) fn hermes_root() -> Result<PathBuf, String> {
    if let Some(value) = std::env::var_os("HERMES_HOME") {
        return Ok(PathBuf::from(value));
    }
    Ok(crate::services::catfish_paths::hermes_home_for(&home_dir()?))
}

pub(crate) fn hermes_agent_root() -> Result<PathBuf, String> {
    Ok(hermes_root()?.join("hermes-agent"))
}

pub(crate) fn hermes_python() -> Result<PathBuf, String> {
    let root = hermes_agent_root()?;
    let candidates = [
        root.join("venv/bin/python"),
        root.join("venv/bin/python3"),
        root.join("venv/Scripts/python.exe"),
    ];
    candidates
        .into_iter()
        .find(|path| path.is_file())
        .ok_or_else(|| "Hermes 运行时尚未安装".to_string())
}

#[cfg(debug_assertions)]
fn codex_candidates() -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    if let Some(value) = std::env::var_os("CODEX_BINARY") {
        candidates.push(PathBuf::from(value));
    }
    if let Some(path) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&path) {
            candidates.push(dir.join(if cfg!(windows) { "codex.exe" } else { "codex" }));
        }
    }
    candidates.extend([
        // ChatGPT 26.12 起 Codex 挪进了 codex-cli/bin/; 旧位置留着给没更新的
        PathBuf::from("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
        PathBuf::from("/Applications/ChatGPT.app/Contents/Resources/codex"),
        PathBuf::from("/opt/homebrew/bin/codex"),
        PathBuf::from("/usr/local/bin/codex"),
    ]);
    if let Ok(home) = home_dir() {
        candidates.push(home.join("Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"));
        candidates.push(home.join("Applications/ChatGPT.app/Contents/Resources/codex"));
        candidates.push(home.join(".local/bin/codex"));
        candidates.push(home.join(".npm-global/bin/codex"));
        candidates.push(home.join("AppData/Roaming/npm/codex.cmd"));
    }

    let mut seen = HashSet::new();
    candidates
        .into_iter()
        .filter(|path| seen.insert(path.clone()))
        .collect()
}

#[cfg(debug_assertions)]
fn parse_version(text: &str) -> Option<(u32, u32, u32)> {
    let re = regex::Regex::new(r"(\d+)\.(\d+)\.(\d+)").ok()?;
    let captures = re.captures(text)?;
    Some((
        captures.get(1)?.as_str().parse().ok()?,
        captures.get(2)?.as_str().parse().ok()?,
        captures.get(3)?.as_str().parse().ok()?,
    ))
}

#[cfg(debug_assertions)]
fn command_output(binary: &Path, args: &[&str]) -> Option<Output> {
    crate::services::process::background_command(binary)
        .args(args)
        .stdin(Stdio::null())
        .output()
        .ok()
}

#[cfg(debug_assertions)]
pub(crate) fn probe_codex() -> Option<CodexProbe> {
    for path in codex_candidates() {
        if !path.is_file() {
            continue;
        }
        let Some(output) = command_output(&path, &["--version"]) else {
            continue;
        };
        if !output.status.success() {
            continue;
        }
        let version_text = String::from_utf8_lossy(&output.stdout).trim().to_string();
        let Some(version) = parse_version(&version_text) else {
            continue;
        };
        let logged_in = command_output(&path, &["login", "status"])
            .filter(|value| value.status.success())
            .map(|value| {
                let combined = format!(
                    "{}\n{}",
                    String::from_utf8_lossy(&value.stdout),
                    String::from_utf8_lossy(&value.stderr)
                )
                .to_lowercase();
                combined.contains("logged in")
            })
            .unwrap_or(false);
        return Some(CodexProbe {
            path,
            version_text,
            version,
            logged_in,
        });
    }
    None
}

#[cfg(all(test, debug_assertions))]
mod tests {
    use super::{codex_candidates, parse_version};

    /// 12/26: ChatGPT 更新把 Codex 挪了位置, Companion 说「未找到 Codex CLI」。新旧位置都要找。
    #[test]
    fn looks_in_both_chatgpt_locations() {
        let all = codex_candidates();
        for rel in ["codex-cli/bin/codex", "codex"] {
            let want = std::path::Path::new("/Applications/ChatGPT.app/Contents/Resources").join(rel);
            assert!(all.contains(&want), "没找 {want:?}");
        }
    }

    #[test]
    fn parses_codex_version_with_suffix() {
        assert_eq!(
            parse_version("codex-cli 0.146.0-alpha.9.2"),
            Some((0, 146, 0))
        );
    }

    #[test]
    fn rejects_unparseable_version() {
        assert_eq!(parse_version("codex nightly"), None);
    }
}
