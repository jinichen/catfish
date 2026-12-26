use super::*;
use crate::commands::hermes_install_base::{BOOTSTRAP_SCHEMA_VERSION, COMPLETION_MARKER, INSTALL_METHOD_MARKER};
use crate::commands::hermes_install_state::CompletionRecord;
use crate::commands::hermes_install_steps::activate_stage;
use crate::services::catfish_paths::{hermes_venv_python, hermes_venv_tool};
use std::fs;
use std::os::unix::fs::PermissionsExt;

const OLD: &str = "e84079c39520fd83a678a41cbeaab2c01dc4c114";

fn fixture() -> (tempfile::TempDir, BootstrapPaths) {
    let tmp = tempfile::tempdir().unwrap();
    let _env = crate::util::test_env::env_lock();
    let paths = BootstrapPaths::new(tmp.path().to_path_buf());
    fs::create_dir_all(&paths.hermes_home).unwrap();
    (tmp, paths)
}

/// 照真机样子: 老版本 Companion 装完整的一份 (版本跟现在钉的不同)
fn complete_old(dir: &Path) {
    fs::create_dir_all(dir).unwrap();
    fs::write(dir.join("pyproject.toml"), "[project]\n").unwrap();
    fs::write(dir.join(".catfish-hermes-version"), format!("v1.0.5\n{OLD}\n")).unwrap();
    fs::write(dir.join(INSTALL_METHOD_MARKER), "catfish\n").unwrap();
    fs::write(dir.join("install-stamp.json"), r#"{"schemaVersion":2,"updateMechanism":"external"}"#).unwrap();
    for exe in [hermes_venv_python(dir), hermes_venv_tool(dir, "hermes")] {
        fs::create_dir_all(exe.parent().unwrap()).unwrap();
        fs::write(&exe, "#!/bin/sh\n").unwrap();
        fs::set_permissions(&exe, fs::Permissions::from_mode(0o755)).unwrap();
    }
    let record = CompletionRecord {
        schema_version: BOOTSTRAP_SCHEMA_VERSION,
        commit: OLD.into(),
        tag: "v1.0.5".into(),
        installed_at_unix: 0,
        installer: "t".into(),
    };
    fs::write(dir.join(COMPLETION_MARKER), serde_json::to_vec(&record).unwrap()).unwrap();
}

fn damaged(dir: &Path) {
    complete_old(dir);
    fs::remove_file(hermes_venv_python(dir)).unwrap();
}

#[test]
fn normal_upgrade_is_not_a_broken_install() {
    let (_tmp, paths) = fixture();
    for (break_it, preserve, label) in [(false, false, BACKUP), (true, true, BROKEN)] {
        let _ = fs::remove_dir_all(&paths.install_dir);
        if break_it { damaged(&paths.install_dir) } else { complete_old(&paths.install_dir) }
        let stage = paths.unique_sibling("stage");
        fs::create_dir_all(&stage).unwrap();
        let old = activate_stage(&paths, &stage, &|_| {}, 0, 7).unwrap().unwrap();
        assert_eq!(old.preserve, preserve);
        assert!(old.path.file_name().unwrap().to_string_lossy().starts_with(label), "{:?}", old.path);
    }
}

#[test]
fn piled_up_old_versions_go_and_only_newest_damaged_stays() {
    let (_tmp, paths) = fixture();
    let at = |name: &str| paths.hermes_home.join(name);
    complete_old(&paths.install_dir);
    for n in ["413-1797489545321963000", "68551-1797822788668248000"] {
        complete_old(&at(&format!("{BROKEN}{n}")));
    }
    // 进程号大小跟时间先后无关, 只看结尾的时间
    damaged(&at(&format!("{BROKEN}99999-1797000000000000000")));
    let newest = at(&format!("{BROKEN}5-1798000000000000000"));
    damaged(&newest);
    let git = at(&format!("{BROKEN}7-1796000000000000000"));
    complete_old(&git);
    fs::create_dir_all(git.join(".git")).unwrap();
    for other in ["memories", "sessions", ".catfish-hermes-stage-1-2", "hermes-agent.broken-20260101"] {
        fs::create_dir_all(at(other)).unwrap();
    }

    tidy_old_installs(&paths);
    let mut left = real_dirs(&paths, BROKEN);
    left.sort();
    let mut want = vec![newest, git];
    want.sort();
    assert_eq!(left, want);
    assert_eq!(real_dirs(&paths, TRASH).len(), 3);
    empty_trash(&real_dirs(&paths, TRASH));
    assert!(real_dirs(&paths, TRASH).is_empty());
    assert!(paths.install_dir.join("pyproject.toml").is_file());
    for other in ["memories", "sessions", ".catfish-hermes-stage-1-2", "hermes-agent.broken-20260101"] {
        assert!(at(other).is_dir(), "{other}");
    }
}

#[test]
fn symlinks_are_left_alone() {
    let (tmp, paths) = fixture();
    let elsewhere = tmp.path().join("elsewhere");
    complete_old(&elsewhere);
    std::os::unix::fs::symlink(&elsewhere, paths.hermes_home.join(format!("{BROKEN}1-2"))).unwrap();
    std::os::unix::fs::symlink(&elsewhere, paths.hermes_home.join(format!("{TRASH}1-2"))).unwrap();
    tidy_old_installs(&paths);
    empty_trash(&real_dirs(&paths, TRASH));
    assert!(elsewhere.join("pyproject.toml").is_file());
}

#[test]
fn retiring_something_missing_is_harmless() {
    let (_tmp, paths) = fixture();
    retire(&paths, &paths.hermes_home.join("nope"));
    assert!(real_dirs(&paths, TRASH).is_empty());
}
