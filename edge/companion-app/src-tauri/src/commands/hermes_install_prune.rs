//! 升级换下来的旧 Hermes 怎么收拾 (12/26, 只管 macOS / Linux; Windows 见 prune_replaced_backups)。
//!
//! 原来判断「旧的是不是装坏了」用的是 core_health_problems, 它把「版本和新版不一样」也算问题 ——
//! 于是每次正常升级, 旧版都被当成现场残缺留成 `.catfish-hermes-broken-*`, 一份约 1 GB, 从来没人删
//! (开发机上攒了 6 份)。现在: 装完整过的旧版删掉; 真装坏的留最近一份给排查; 带 `.git` 的可能有人
//! 自己改过, 一律不碰。以前攒下的在启动时一起清。
//!
//! 删 1 GB、几万个小文件要好一会儿, 所以先改名成 `.catfish-hermes-trash-*` (一瞬间), 再到后台删;
//! 删到一半退出了, 下次启动接着删。删不掉只记日志 —— 升级已经成功, 不能因为这个报失败。

use std::path::{Path, PathBuf};

use super::hermes_install_health::is_complete_install;
use super::hermes_install_state::BootstrapPaths;

const TRASH: &str = ".catfish-hermes-trash-";
const BROKEN: &str = ".catfish-hermes-broken-";
const BACKUP: &str = ".catfish-hermes-backup-";
const KEEP_BROKEN: usize = 1;

/// 挪开一份不要的旧版, 等后台删。
pub(crate) fn retire(paths: &BootstrapPaths, dir: &Path) {
    if !dir.exists() {
        return;
    }
    match std::fs::rename(dir, paths.unique_sibling("trash")) {
        Ok(()) => log::info!("[hermes-install] 旧版 Hermes 不再需要, 清理: {}", dir.display()),
        Err(error) => log::warn!("[hermes-install] 旧版 Hermes 挪不开 {}: {error}", dir.display()),
    }
}

/// 收拾以前留下的旧版。只在拿着装机锁、当前版本健康时调。
fn tidy_old_installs(paths: &BootstrapPaths) {
    let mut damaged = Vec::new();
    for dir in real_dirs(paths, BROKEN).into_iter().chain(real_dirs(paths, BACKUP)) {
        if dir.join(".git").exists() {
            continue;
        }
        if is_complete_install(&dir) {
            retire(paths, &dir);
        } else {
            damaged.push(dir);
        }
    }
    damaged.sort_by_key(|dir| std::cmp::Reverse(set_aside_at(dir)));
    for dir in damaged.iter().skip(KEEP_BROKEN) {
        retire(paths, dir);
    }
}

/// 当前版本健康时调一次: 收拾旧版 + 后台删。
pub(crate) fn clean_old_installs(paths: &BootstrapPaths) {
    tidy_old_installs(paths);
    empty_trash_in_background(paths);
}

/// 后台把挪开的删掉。
fn empty_trash_in_background(paths: &BootstrapPaths) {
    let trash = real_dirs(paths, TRASH);
    if !trash.is_empty() {
        std::thread::spawn(move || empty_trash(&trash));
    }
}

fn empty_trash(trash: &[PathBuf]) {
    for dir in trash {
        if let Err(error) = std::fs::remove_dir_all(dir) {
            log::warn!("[hermes-install] 旧版 Hermes 没删干净, 下次启动再删 {}: {error}", dir.display());
        }
    }
}

/// hermes_home 下这个前缀的真目录 (软链接不算, 免得删到别处)。
fn real_dirs(paths: &BootstrapPaths, prefix: &str) -> Vec<PathBuf> {
    let Ok(entries) = std::fs::read_dir(&paths.hermes_home) else { return Vec::new() };
    entries
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with(prefix))
        .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
        .map(|e| e.path())
        .collect()
}

/// 名字结尾是挪开时的纳秒时间 (见 BootstrapPaths::unique_sibling)。
fn set_aside_at(dir: &Path) -> u128 {
    dir.file_name()
        .and_then(|n| n.to_str())
        .and_then(|n| n.rsplit('-').next())
        .and_then(|n| n.parse().ok())
        .unwrap_or(0)
}

#[cfg(test)]
#[path = "hermes_install_prune_tests.rs"]
mod tests;
