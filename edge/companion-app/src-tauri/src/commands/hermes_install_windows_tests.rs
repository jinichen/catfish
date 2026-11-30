use super::*;
use std::os::unix::fs::PermissionsExt;

fn fixture() -> (tempfile::TempDir, BootstrapPaths) {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().join("hermes");
    let paths = BootstrapPaths {
        home: dir.path().to_path_buf(),
        install_dir: root.join("hermes-agent"),
        lock_file: root.join("lock"),
        transaction_file: root.join("transaction"),
        last_error_file: root.join("error"),
        hermes_home: root,
    };
    std::fs::create_dir_all(&paths.install_dir).unwrap();
    std::fs::write(paths.install_dir.join("pyproject.toml"), "[project]\n").unwrap();
    std::fs::write(paths.install_dir.join(".catfish-hermes-version"), hermes_pinned_commit()).unwrap();
    // 10/14 hermes v0.22: 健康安装必须带 updateMechanism=external 的安装戳
    std::fs::write(paths.install_dir.join("install-stamp.json"), r#"{"schemaVersion":2,"updateMechanism":"external"}"#).unwrap();
    (dir, paths)
}

fn executable(path: &Path, status: u8) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, format!("#!/bin/sh\nexit {status}\n")).unwrap();
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o755)).unwrap();
}

#[test]
fn successful_core_without_markers_is_adopted_without_rebuilding_venv() {
    let (_dir, paths) = fixture();
    executable(&hermes_venv_python(&paths.install_dir), 0);
    executable(&hermes_venv_tool(&paths.install_dir, "hermes"), 0);
    let user_file = paths.install_dir.join("venv/retained-addon");
    std::fs::write(&user_file, "keep").unwrap();
    assert!(reuse_verified_core(&paths).unwrap());
    assert!(core_health_problems(&paths, true).is_empty());
    assert_eq!(std::fs::read_to_string(user_file).unwrap(), "keep");
    assert!(reuse_verified_core(&paths).unwrap());
}

#[test]
fn failed_runtime_probe_or_wrong_pin_never_creates_completion_marker() {
    let (_dir, paths) = fixture();
    executable(&hermes_venv_python(&paths.install_dir), 1);
    executable(&hermes_venv_tool(&paths.install_dir, "hermes"), 0);
    assert!(!reuse_verified_core(&paths).unwrap());
    executable(&hermes_venv_python(&paths.install_dir), 0);
    std::fs::write(paths.install_dir.join(".catfish-hermes-version"), "0".repeat(40)).unwrap();
    assert!(!reuse_verified_core(&paths).unwrap());
    assert!(!paths.install_dir.join(super::super::hermes_install_base::COMPLETION_MARKER).exists());
}

// 10/14: 新装机流程 (不再跑 install.ps1) 解压源码失败时, 旧安装必须原样换回来。
#[test]
fn failed_source_extract_restores_previous_install() {
    let (dir, paths) = fixture();
    std::fs::write(paths.install_dir.join("keep-me"), "old").unwrap();
    let runtime = dir.path().join("runtime");
    std::fs::create_dir_all(&runtime).unwrap();
    // 不是 gzip 的"归档" (>1KB 才算可用资源)
    std::fs::write(runtime.join("hermes-agent-bundle.tar.gz"), vec![b'x'; 4096]).unwrap();
    let artifacts = RuntimeArtifacts::from_dir(runtime);
    assert!(replace_source(&artifacts, &paths).is_err());
    assert_eq!(std::fs::read_to_string(paths.install_dir.join("keep-me")).unwrap(), "old");
    let leftovers: Vec<_> = std::fs::read_dir(&paths.hermes_home).unwrap().flatten()
        .filter(|e| e.file_name().to_string_lossy().contains(".replaced-")).collect();
    assert!(leftovers.is_empty(), "失败时不该留下 .replaced-*");
}

// ─── 9/18: .replaced-* 无限堆积 ──────────────────────────────
//
// 离线安装器换版本时把旧目录挪成 hermes-agent.replaced-<时间戳>。那是有意的
// 退路, 但从来没人清 —— 真机上攒了 22 个、18 GB。成功之后保留最近一份就够。

fn backup(paths: &BootstrapPaths, stamp: &str) -> PathBuf {
    let dir = paths.hermes_home.join(format!("hermes-agent.replaced-{stamp}"));
    std::fs::create_dir_all(dir.join("venv")).unwrap();
    std::fs::write(dir.join("venv/big"), "x".repeat(1024)).unwrap();
    dir
}

#[test]
fn prune_keeps_the_newest_backup_and_removes_the_rest() {
    let (_dir, paths) = fixture();
    let old = backup(&paths, "20260901-100000");
    let mid = backup(&paths, "20260910-100000");
    let new = backup(&paths, "20260917-100000");

    assert_eq!(prune_replaced_backups(&paths, 1), 2);
    assert!(!old.exists() && !mid.exists());
    assert!(new.exists(), "最近一份要留着 —— 新版本有问题时这是唯一能翻回去的东西");
    assert!(paths.install_dir.exists(), "绝不能碰安装目录本身");
}

#[test]
fn prune_is_a_noop_when_within_the_keep_budget() {
    let (_dir, paths) = fixture();
    let only = backup(&paths, "20260917-100000");
    assert_eq!(prune_replaced_backups(&paths, 1), 0);
    assert!(only.exists());
}

#[test]
fn prune_ignores_unrelated_siblings() {
    let (_dir, paths) = fixture();
    backup(&paths, "20260901-100000");
    backup(&paths, "20260910-100000");
    let unrelated = paths.hermes_home.join("hermes-agent-backup-manual");
    std::fs::create_dir_all(&unrelated).unwrap();
    let broken = paths.hermes_home.join("hermes-agent.broken-20260101-000000");
    std::fs::create_dir_all(&broken).unwrap();

    prune_replaced_backups(&paths, 1);
    assert!(unrelated.exists(), "名字不匹配的目录一律不碰");
    assert!(broken.exists(), ".broken- 是 git 路径留的, 不归这里管");
}

// 11/30: 装坏后换回旧版 —— 坏的挪成 .failed-*, 旧版回到安装目录
#[test]
fn restore_backup_moves_broken_aside_and_brings_old_back() {
    let (_dir, paths) = fixture();
    let backup = paths.hermes_home.join("hermes-agent.replaced-1");
    std::fs::create_dir_all(&backup).unwrap();
    std::fs::write(backup.join("old-marker"), "old").unwrap();
    std::fs::write(paths.install_dir.join("broken-marker"), "new").unwrap();

    restore_backup(&paths, &backup).unwrap();

    assert_eq!(std::fs::read_to_string(paths.install_dir.join("old-marker")).unwrap(), "old");
    assert!(!paths.install_dir.join("broken-marker").exists());
    assert!(!backup.exists());
    let failed: Vec<_> = std::fs::read_dir(&paths.hermes_home)
        .unwrap()
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with("hermes-agent.failed-"))
        .collect();
    assert_eq!(failed.len(), 1, "装坏的留一份给排查");
    assert!(failed[0].path().join("broken-marker").is_file());
}

#[test]
fn restore_backup_without_broken_dir_just_moves_back() {
    let (_dir, paths) = fixture();
    std::fs::remove_dir_all(&paths.install_dir).unwrap();
    let backup = paths.hermes_home.join("hermes-agent.replaced-1");
    std::fs::create_dir_all(&backup).unwrap();
    restore_backup(&paths, &backup).unwrap();
    assert!(paths.install_dir.is_dir() && !backup.exists());
}

#[test]
fn prune_stale_uv_caches_keeps_current_process_and_other_dirs() {
    let (_dir, paths) = fixture();
    let h = &paths.hermes_home;
    for name in [
        ".catfish-hermes-uv-cache-10132-1794204182926348500",
        ".catfish-hermes-uv-cache-616-1792026125660182700",
        ".catfish-hermes-uv-cache-4242-1796027198463924300",
        ".catfish-uv-cache",
        ".catfish-hermes-python-stage-1",
    ] {
        std::fs::create_dir_all(h.join(name).join("sub")).unwrap();
    }
    assert_eq!(prune_stale_uv_caches(h, 4242), 2);
    assert!(h.join(".catfish-hermes-uv-cache-4242-1796027198463924300").is_dir(), "本进程正在用的不删");
    assert!(h.join(".catfish-uv-cache").is_dir(), "核心安装的共用缓存不动");
    assert!(h.join(".catfish-hermes-python-stage-1").is_dir());
    assert!(paths.install_dir.is_dir());
}
