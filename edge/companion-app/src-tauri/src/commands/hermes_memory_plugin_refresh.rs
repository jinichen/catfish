//! Hermes 已经健康时, 单独把安装包里新的 catfish-memory 插件换上去 (11/30)。
//!
//! # 病
//!
//! catfish-memory 是跟着 Hermes 源码归档 (`hermes-agent-bundle.tar.gz` 的
//! `plugins/memory/catfish-memory/`) 一起装的。而 `bootstrap_locked` 只在 Hermes 不健康
//! (commit 跟钉的不一样 / 装坏了) 时才重装 —— Hermes 版本没变时, 新安装包里改过的插件
//! **永远到不了已经装好的机器**。11/30 修日志漏记 (catfish_memory_distill.py) 时发现:
//! 之前几次只改插件的修复 (1.2.135 / 1.2.158 / 1.2.159 ...) 都是碰巧赶上 Hermes 升级才送到。
//!
//! # 做法
//!
//! 跟附加组件同一个思路 (只换它, 不重装 Hermes):
//! - 已装插件目录里记一个戳 (Companion 版本 + 归档大小)。戳对得上 → 什么都不做 (每次启动的常态)。
//! - 对不上 → 从归档里只解这一个目录 (bsdtar 按通配符取, 不到 1 秒), 跟已装的逐文件比;
//!   有差别才换, 换完返回 true 让调用方重启网关。
//! - 已装的插件目录不存在 (员工 / 开发机在 `~/.hermes/plugins/` 里放了自己的那份, 安装时
//!   树内副本被删了, 见 drop_bundled_plugins_shadowing_user) → 不管。

use anyhow::{Context, Result};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

const PLUGIN: &str = "catfish-memory";
const STAMP: &str = ".catfish-bundle-plugin-stamp";

/// 已装的插件目录: `<install_dir>/plugins/memory/catfish-memory`。
pub(crate) fn installed_plugin_dir(install_dir: &Path) -> PathBuf {
    install_dir.join("plugins").join("memory").join(PLUGIN)
}

/// 这份安装包的戳。同一个 Companion 版本、同一个归档 → 同一个戳。
pub(crate) fn bundle_stamp(version: &str, bundle: &Path) -> String {
    let len = std::fs::metadata(bundle).map(|m| m.len()).unwrap_or(0);
    format!("{version} {len}")
}

/// 返回 true = 换了新插件 (调用方要重启网关)。
pub(crate) fn refresh(bundle: &Path, install_dir: &Path, version: &str) -> Result<bool> {
    let installed = installed_plugin_dir(install_dir);
    if !installed.is_dir() {
        return Ok(false);
    }
    let stamp = bundle_stamp(version, bundle);
    if std::fs::read_to_string(installed.join(STAMP)).ok().as_deref() == Some(stamp.as_str()) {
        return Ok(false);
    }
    let work = install_dir
        .parent()
        .unwrap_or(install_dir)
        .join(format!(".catfish-plugin-refresh-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&work);
    std::fs::create_dir_all(&work).with_context(|| format!("创建 {}", work.display()))?;
    let result = refresh_in(bundle, &installed, &work, &stamp);
    let _ = std::fs::remove_dir_all(&work);
    result
}

fn refresh_in(bundle: &Path, installed: &Path, work: &Path, stamp: &str) -> Result<bool> {
    let extracted = work.join("x");
    std::fs::create_dir_all(&extracted)?;
    let status = crate::services::process::background_command("tar")
        .arg("-xzf")
        .arg(bundle)
        .arg("-C")
        .arg(&extracted)
        .arg(format!("*plugins/memory/{PLUGIN}/*"))
        .status()
        .context("启动 tar")?;
    anyhow::ensure!(status.success(), "从 {} 取 {PLUGIN} 失败: {status}", bundle.display());
    let fresh = find_plugin_dir(&extracted).with_context(|| format!("{} 里没有 {PLUGIN}", bundle.display()))?;

    if tree_digest(&fresh)? == tree_digest(installed)? {
        std::fs::write(installed.join(STAMP), stamp)?;
        return Ok(false);
    }
    // 先挪走旧的 (放 work 里, 不留在 plugins/memory/ 下 —— 那里的目录都会被当成记忆插件扫)
    let old = work.join("old");
    std::fs::rename(installed, &old).with_context(|| format!("挪开 {}", installed.display()))?;
    if let Err(error) = std::fs::rename(&fresh, installed) {
        let _ = std::fs::rename(&old, installed);
        return Err(error).with_context(|| format!("放入新的 {PLUGIN}"));
    }
    std::fs::write(installed.join(STAMP), stamp)?;
    Ok(true)
}

/// 解出来的树里找 `.../plugins/memory/catfish-memory` (归档顶层目录名各平台不一样)。
fn find_plugin_dir(root: &Path) -> Option<PathBuf> {
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let candidate = dir.join("plugins").join("memory").join(PLUGIN);
        if candidate.is_dir() {
            return Some(candidate);
        }
        for entry in std::fs::read_dir(&dir).ok()?.flatten() {
            if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                stack.push(entry.path());
            }
        }
    }
    None
}

/// 目录内容指纹: 相对路径 + 文件内容, 排序后算 sha256。不算戳文件和 Python 缓存。
pub(crate) fn tree_digest(dir: &Path) -> Result<String> {
    let mut files = Vec::new();
    let mut stack = vec![dir.to_path_buf()];
    while let Some(current) = stack.pop() {
        for entry in std::fs::read_dir(&current).with_context(|| format!("读 {}", current.display()))? {
            let entry = entry?;
            let name = entry.file_name().to_string_lossy().into_owned();
            if name == STAMP || name == "__pycache__" || name.ends_with(".pyc") {
                continue;
            }
            let path = entry.path();
            if entry.file_type()?.is_dir() {
                stack.push(path);
            } else {
                files.push(path);
            }
        }
    }
    files.sort();
    let mut hasher = Sha256::new();
    for file in files {
        let rel = file.strip_prefix(dir).unwrap_or(&file).to_string_lossy().replace('\\', "/");
        hasher.update(rel.as_bytes());
        hasher.update([0]);
        hasher.update(std::fs::read(&file).with_context(|| format!("读 {}", file.display()))?);
        hasher.update([0]);
    }
    Ok(format!("{:x}", hasher.finalize()))
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    fn write(path: &Path, body: &str) {
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, body).unwrap();
    }

    /// 造一个跟安装包同结构的归档: hermes-agent-src/plugins/memory/catfish-memory/...
    fn bundle_with(dir: &Path, distill: &str) -> PathBuf {
        let src = dir.join("src");
        let plugin = src.join("hermes-agent-src/plugins/memory/catfish-memory");
        write(&plugin.join("catfish_memory_distill.py"), distill);
        write(&plugin.join("tests/test_x.py"), "x");
        write(&src.join("hermes-agent-src/run_agent.py"), "big");
        let tar = dir.join("bundle.tar.gz");
        let ok = crate::services::process::background_command("tar")
            .arg("-czf")
            .arg(&tar)
            .arg("-C")
            .arg(&src)
            .arg("hermes-agent-src")
            .status()
            .unwrap()
            .success();
        assert!(ok);
        tar
    }

    fn installed_with(install: &Path, distill: &str) {
        let plugin = installed_plugin_dir(install);
        write(&plugin.join("catfish_memory_distill.py"), distill);
        write(&plugin.join("tests/test_x.py"), "x");
        write(&plugin.join("__pycache__/catfish_memory_distill.cpython-314.pyc"), "cache");
    }

    #[test]
    fn 插件改过就换上新的_并记戳_下次不再解() {
        let dir = tempfile::tempdir().unwrap();
        let bundle = bundle_with(dir.path(), "new");
        let install = dir.path().join("hermes/hermes-agent");
        installed_with(&install, "old");

        assert!(refresh(&bundle, &install, "1.2.287").unwrap(), "内容不同 → 换");
        let plugin = installed_plugin_dir(&install);
        assert_eq!(std::fs::read_to_string(plugin.join("catfish_memory_distill.py")).unwrap(), "new");
        assert!(plugin.join(STAMP).is_file());
        assert!(!dir.path().join("hermes").read_dir().unwrap().flatten().any(|e| e
            .file_name()
            .to_string_lossy()
            .starts_with(".catfish-plugin-refresh-")), "临时目录清掉");
        assert!(!install.join("plugins/memory").read_dir().unwrap().flatten().any(|e| e.file_name() != PLUGIN), "旧的不留在 plugins/memory/ 下");

        // 戳对得上: 就算把已装的改了也不再动 (常态启动不解归档)
        std::fs::write(plugin.join("catfish_memory_distill.py"), "local edit").unwrap();
        assert!(!refresh(&bundle, &install, "1.2.287").unwrap());
        // 换了版本 → 重新比 → 又换回安装包那份
        assert!(refresh(&bundle, &install, "1.2.288").unwrap());
    }

    #[test]
    fn 内容一样只记戳不换() {
        let dir = tempfile::tempdir().unwrap();
        let bundle = bundle_with(dir.path(), "same");
        let install = dir.path().join("hermes/hermes-agent");
        installed_with(&install, "same");
        assert!(!refresh(&bundle, &install, "1.2.287").unwrap(), "__pycache__ 不算差别");
        assert!(installed_plugin_dir(&install).join(STAMP).is_file());
    }

    #[test]
    fn 没有树内插件就不管() {
        let dir = tempfile::tempdir().unwrap();
        let bundle = bundle_with(dir.path(), "new");
        let install = dir.path().join("hermes/hermes-agent");
        std::fs::create_dir_all(&install).unwrap();
        assert!(!refresh(&bundle, &install, "1.2.287").unwrap());
        assert!(!installed_plugin_dir(&install).exists(), "员工自己 plugins/ 里那份优先, 不往树里塞");
    }
}
