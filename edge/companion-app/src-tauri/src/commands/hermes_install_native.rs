//! hermes v0.22 起 Companion 自己装 hermes 的各步 (macOS / Windows 共用; 10/14)。
//!
//! 原来是调上游 install.sh 的 `--stage xxx` + 我们打的离线补丁。v0.22.0 上游安装器整个重写成
//! "拿 uv + Python → 交给 hermes pm 联网按 uv.lock 装", 只认 Python 3.14, 补丁锚点全部对不上
//! (docs/HERMES-022-UPGRADE-ASSESSMENT.md)。现在每一步都在这里, 只用安装包里带的东西, 不碰网络:
//!
//! | 步骤 | 做什么 | 原来 install.sh 的哪一段 |
//! |---|---|---|
//! | `ensure_embedded_python` | 解 cpython-3.14.7-embed 到 `$HERMES_HOME/python-3.14` | check_python 的离线补丁 |
//! | `create_venv` | `uv venv <install>/venv --python <上一步>` | setup_venv |
//! | `install_python_deps` | wheelhouse 离线装 (钉版本 + sha256), 再 editable 装 hermes | install_deps |
//! | `install_chromium` | 解 chromium-embed 到 Playwright 默认目录 | node-deps 的离线补丁 |
//! | `prepare_config` | ~/.hermes 目录骨架 + .env / config.yaml 模板 | stage_config |
//! | `link_cli` | `~/.local/bin/hermes` 启动脚本 (仅 macOS / Linux; Windows 用 venv\Scripts\hermes.exe) | setup_path |
//! | `finish` | `.install_method` | complete |
//!
//! wheelhouse / catfish-requirements.txt / install-stamp.json (hermes_install_health::INSTALL_STAMP) 在打包时写进源码树
//! (scripts/build_hermes_wheelhouse.py、build-mac-resources.sh [5.5])。

use anyhow::{Context, Result};
use std::path::{Path, PathBuf};
use std::process::Command;

use crate::services::catfish_paths::hermes_venv_python;

use super::hermes_install_artifacts::RuntimeArtifacts;
#[cfg(not(target_os = "windows"))]
use super::hermes_install_base::INSTALL_METHOD_MARKER;
use super::hermes_install_state::{remove_any, BootstrapPaths};

/// 安装包里钉的 Python 小版本 (cpython-3.14.7-embed)。上游 v0.22 的依赖只在 3.14 上装。
pub(crate) const PYTHON_MINOR: (u32, u32) = (3, 14);
/// 打包时写进源码树的两样东西 (见文件头)
pub(crate) const WHEELHOUSE_DIR: &str = "wheelhouse";
pub(crate) const REQUIREMENTS_FILE: &str = "catfish-requirements.txt";

fn run(mut command: Command, description: &str) -> Result<()> {
    let output = command.output().with_context(|| format!("启动 {description}"))?;
    if !output.status.success() {
        let tail = |b: &[u8]| {
            let s = String::from_utf8_lossy(b);
            let lines: Vec<&str> = s.lines().collect();
            lines[lines.len().saturating_sub(15)..].join("\n")
        };
        anyhow::bail!(
            "{description} 失败 ({})\n{}\n{}",
            output.status,
            tail(&output.stderr),
            tail(&output.stdout)
        );
    }
    Ok(())
}

/// uv 只看我们给的东西: 不读用户的 uv 配置, 不下 Python, 不联网。
fn uv(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths) -> Command {
    let mut command = crate::services::process::background_command(&artifacts.uv);
    #[cfg(not(target_os = "windows"))]
    command.env("HOME", &paths.home);
    #[cfg(target_os = "windows")]
    {
        // 9/26 现场: uv 缓存撞过 Windows error 4390 (硬链接 / 重解析点) —— 一律复制, 缓存放自己的目录
        command
            .env("UV_LINK_MODE", "copy")
            .env("UV_CACHE_DIR", paths.hermes_home.join(".catfish-uv-cache"));
    }
    command
        .env("UV_NO_CONFIG", "1")
        .env("UV_PYTHON_DOWNLOADS", "never")
        .env("UV_OFFLINE", "1")
        .env_remove("VIRTUAL_ENV")
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME");
    command
}

/// 10/14: 放 `python-3.14`, **不复用** 0.21 时代的 `$HERMES_HOME/python` (3.11)。
/// 会议转写组件包的 venv 是用那个 3.11 建的 (meeting_asr::install 取 hermes venv 的基础解释器),
/// 原地换成 3.14 会让已经装好的会议转写当场坏掉; 老目录留着, 由会议组件自己的升级处理。
pub(crate) fn embedded_python_root(paths: &BootstrapPaths) -> PathBuf {
    paths.hermes_home.join("python-3.14")
}

pub(crate) fn embedded_python(paths: &BootstrapPaths) -> PathBuf {
    python_in(&embedded_python_root(paths))
}

/// python-build-standalone 的布局: Windows 是根目录下 python.exe, 其它是 bin/python3
fn python_in(root: &Path) -> PathBuf {
    if cfg!(target_os = "windows") {
        root.join("python.exe")
    } else {
        root.join("bin").join("python3")
    }
}

fn python_is_wanted(python: &Path) -> bool {
    let check = format!(
        "import sys; raise SystemExit(0 if sys.version_info[:2] == ({}, {}) else 1)",
        PYTHON_MINOR.0, PYTHON_MINOR.1
    );
    crate::services::process::background_command(python)
        .arg("-c")
        .arg(check)
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

/// `$HERMES_HOME/python-3.14` 是 3.14 就复用; 不是 (没有 / 坏了) 就解包里那份换上 (坏的挪成 `.broken-<时间>`)。
pub(crate) fn ensure_embedded_python(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths) -> Result<PathBuf> {
    let root = embedded_python_root(paths);
    let python = embedded_python(paths);
    if python_is_wanted(&python) {
        return Ok(python);
    }
    let tar = artifacts
        .python_tar
        .as_ref()
        .context("安装包里没有内嵌 Python (cpython-3.14.7-embed.tar.gz)")?;
    let stage = paths.hermes_home.join(format!(".catfish-python-stage-{}", std::process::id()));
    remove_any(&stage)?;
    std::fs::create_dir_all(&stage).with_context(|| format!("创建 {}", stage.display()))?;
    let mut untar = crate::services::process::background_command("tar");
    // 12/03: 不再 --strip-components=1。Mac 打包签名后重打的归档条目带 `./` 前缀 (`./python/bin/python3`),
    // 剥一层只剥掉 `.`, 落成 stage/python/bin/python3 —— 1.0.122 起的 Mac 正式包在没装过的机器上
    // 都报「内嵌 Python 不是 3.14」。现在整个解开, 再找真正的 Python 根目录, 两种写法都认。
    untar.arg("-xzf").arg(tar).arg("-C").arg(&stage);
    if let Err(e) = untar_python(untar, &stage, paths) {
        let _ = remove_any(&stage);
        return Err(e);
    }
    let extracted = match python_root_in(&stage) {
        Some(dir) if python_is_wanted(&python_in(&dir)) => dir,
        _ => {
            let _ = remove_any(&stage);
            anyhow::bail!("内嵌 Python 不是 {}.{}: {}", PYTHON_MINOR.0, PYTHON_MINOR.1, tar.display());
        }
    };
    if root.exists() {
        let stamp = chrono::Utc::now().format("%Y%m%d-%H%M%S");
        let old = paths.hermes_home.join(format!("python-3.14.broken-{stamp}"));
        std::fs::rename(&root, &old).with_context(|| format!("挪开坏的 Python {}", root.display()))?;
        log::warn!("[hermes-install] {} 不可用, 挪到 {}", root.display(), old.display());
    }
    std::fs::rename(&extracted, &root).with_context(|| format!("放置内嵌 Python {}", root.display()))?;
    if extracted != stage {
        let _ = remove_any(&stage);
    }
    Ok(python)
}

/// 解开的归档里 Python 的根目录: stage 自己 (已经平铺), 或 stage 下唯一的那个目录 (`python/`, 不管条目带不带 `./`)。
fn python_root_in(stage: &Path) -> Option<PathBuf> {
    if python_in(stage).is_file() {
        return Some(stage.to_path_buf());
    }
    let dirs: Vec<PathBuf> = std::fs::read_dir(stage)
        .ok()?
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.is_dir())
        .collect();
    match dirs.as_slice() {
        [only] if python_in(only).is_file() => Some(only.clone()),
        _ => None,
    }
}

/// 解内嵌 Python。Windows 上安全软件只拦了 VC 运行库两个 DLL、而 System32 里有它们时继续 (10/21,
/// 见 hermes_python_dlls); System32 也没有就报一句说得清的; 别的失败原样报。
fn untar_python(mut untar: Command, stage: &Path, paths: &BootstrapPaths) -> Result<()> {
    let output = untar.output().context("启动 解压内嵌 Python")?;
    if output.status.success() {
        return Ok(());
    }
    let stderr = String::from_utf8_lossy(&output.stderr);
    if cfg!(target_os = "windows") {
        if let Some(dlls) = super::hermes_python_dlls::blocked_runtime_dlls(&stderr) {
            let system32 = super::hermes_python_dlls::system32();
            if python_root_in(stage).is_some() && super::hermes_python_dlls::all_present_in(&system32, &dlls) {
                log::warn!(
                    "[hermes-install] {} 没写进内嵌 Python 目录 (多半被安全软件拦了), System32 里有, 用系统那份继续",
                    dlls.join(", ")
                );
                return Ok(());
            }
            anyhow::bail!(super::hermes_python_dlls::blocked_message(&dlls, &paths.hermes_home, &stderr));
        }
    }
    let tail: Vec<&str> = stderr.lines().collect();
    anyhow::bail!(
        "解压内嵌 Python 失败 ({})\n{}",
        output.status,
        tail[tail.len().saturating_sub(15)..].join("\n")
    )
}

pub(crate) fn create_venv(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths, python: &Path) -> Result<()> {
    let venv = paths.install_dir.join("venv");
    remove_any(&venv)?;
    let mut command = uv(artifacts, paths);
    command.arg("venv").arg("--quiet").arg(&venv).arg("--python").arg(python);
    run(command, "创建 Hermes Python 环境")
}

/// 只用源码树里的 wheelhouse 装, 版本和 sha256 都钉死 (--require-hashes)。
/// 修复路径 (hermes 健康但额外包缺) 也走这里 —— 同一份清单, 装过的包 uv 秒过。
pub(crate) fn install_python_deps(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths) -> Result<()> {
    let dir = &paths.install_dir;
    let wheelhouse = dir.join(WHEELHOUSE_DIR);
    let requirements = dir.join(REQUIREMENTS_FILE);
    if !wheelhouse.is_dir() || !requirements.is_file() {
        anyhow::bail!(
            "Hermes 源码里没有离线依赖 ({WHEELHOUSE_DIR}/ 或 {REQUIREMENTS_FILE}) —— 安装包不完整, \
             检查 build-mac-resources.sh [5.5]"
        );
    }
    let venv_python = hermes_venv_python(dir);
    install_requirements(artifacts, paths, &venv_python)?;
    let mut project = uv(artifacts, paths);
    project
        .arg("pip")
        .arg("install")
        .arg("--quiet")
        .arg("--python")
        .arg(&venv_python)
        .arg("--no-index")
        .arg("--find-links")
        .arg(&wheelhouse)
        .arg("--no-deps")
        .arg("-e")
        .arg(dir);
    run(project, "安装 Hermes 本体")?;
    let mut check = crate::services::process::background_command(&venv_python);
    // 额外包要先查、hermes 最后 import (10/25): hermes 有另建的运行环境时, `import hermes_cli.main`
    // 会把 sys.path 换到那个环境 (installs/<id>/environments/…), 之后的 import 查的就不是这里了
    // —— 那个环境还没补装时, 这里明明装好了也报缺 (10/25 本机: 刚装好的 tzdata 报 ModuleNotFound)。
    check
        .arg("-c")
        .arg(format!("{}; import hermes_cli.main", super::hermes_install_artifacts::hermes_extra_import_check()));
    run(check, "验证 Hermes 和额外依赖可导入").map_err(|error| {
        // 11/30: 安全软件拦 / 隔离了某个包的 .pyd → 说清楚是哪个文件、去哪恢复, 不只甩 Traceback
        let raw = format!("{error:#}");
        match super::hermes_python_dlls::failed_extension(&raw).filter(|_| cfg!(target_os = "windows")) {
            Some((package, name)) => {
                let site_packages = dir.join("venv").join("Lib").join("site-packages");
                let present = super::hermes_python_dlls::extension_present(&site_packages, &package, &name);
                anyhow::anyhow!(super::hermes_python_dlls::blocked_extension_message(
                    &package,
                    &name,
                    present,
                    &paths.hermes_home,
                    &raw
                ))
            }
            None => error,
        }
    })
}

/// 把源码树里那份钉版本 + sha256 的依赖清单离线装进指定 Python 环境。
/// hermes 自己的 venv 和 hermes 另建的运行环境 (hermes_runtime_deps.rs) 共用。
pub(crate) fn install_requirements(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths, python: &Path) -> Result<()> {
    run(requirements_command(artifacts, paths, python, &[]), "安装 Hermes 依赖 (离线)")
}

/// 同一份清单, 但 `packages` 这几个强制重装 (10/26)。安装记录坏了的包 (Windows 上文件被占、装到一半:
/// dist-info 只剩 licenses, 没有 METADATA) uv 当它已装就跳过, 只有点名重装修得好。
///
/// 不用 `--reinstall` 全部重装: 10/26 实测 Windows 上重装到 httpx 时改写 Scripts\*.exe 被拒
/// ("Failed to update Windows PE resources ... 拒绝访问"), 前面卸了的 ruamel.yaml 没装回去, 网关起不来。
pub(crate) fn reinstall_packages(
    artifacts: &RuntimeArtifacts,
    paths: &BootstrapPaths,
    python: &Path,
    packages: &[String],
) -> Result<()> {
    run(requirements_command(artifacts, paths, python, packages), "重装安装记录坏了的依赖 (离线)")
}

fn requirements_command(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths, python: &Path, reinstall: &[String]) -> Command {
    let dir = &paths.install_dir;
    let mut deps = uv(artifacts, paths);
    deps.arg("pip").arg("install");
    for package in reinstall {
        deps.arg("--reinstall-package").arg(package);
    }
    deps.arg("--quiet")
        .arg("--python")
        .arg(python)
        .arg("--no-index")
        .arg("--find-links")
        .arg(dir.join(WHEELHOUSE_DIR))
        .arg("--require-hashes")
        // 11/06 hermes v0.23: 清单本来就是打包时解好的完整闭包 (版本钉死 + sha256), 不再重新解依赖 ——
        // 上游用 override 压过的版本 (Pillow 13 vs browser-harness 钉的 12.3) 重新解会说冲突装不上
        .arg("--no-deps")
        .arg("--compile-bytecode") // 首次启动不用现编; jieba 那几句 SyntaxWarning 也只出现在这里
        .arg("-r")
        .arg(dir.join(REQUIREMENTS_FILE));
    deps
}

/// Playwright 默认找浏览器的地方。跟 Python playwright 的 registry 一致
/// (macOS: ~/Library/Caches, Windows: %LOCALAPPDATA%, Linux: ~/.cache)。
fn playwright_browsers_dir(paths: &BootstrapPaths) -> Option<PathBuf> {
    #[cfg(target_os = "windows")]
    {
        let _ = paths;
        std::env::var_os("LOCALAPPDATA").map(|d| PathBuf::from(d).join("ms-playwright"))
    }
    #[cfg(target_os = "macos")]
    {
        Some(paths.home.join("Library").join("Caches").join("ms-playwright"))
    }
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    {
        Some(paths.home.join(".cache").join("ms-playwright"))
    }
}

/// 解 chromium-embed (打包时那版 playwright 下的)。浏览器是附加功能: 失败只告警, 不拦装机。
pub(crate) fn install_chromium(artifacts: &RuntimeArtifacts, paths: &BootstrapPaths) {
    let Some(tar) = artifacts.chromium_tar.as_ref() else {
        log::warn!("[hermes-install] 安装包里没有 chromium-embed.tar.gz, 鲶鱼浏览器工具不可用");
        return;
    };
    let Some(dest) = playwright_browsers_dir(paths) else {
        log::warn!("[hermes-install] 找不到 Playwright 浏览器目录 (LOCALAPPDATA 未设), 鲶鱼浏览器工具不可用");
        return;
    };
    let result = std::fs::create_dir_all(&dest)
        .with_context(|| format!("创建 {}", dest.display()))
        .and_then(|()| {
            let mut untar = crate::services::process::background_command("tar");
            untar.arg("-xzf").arg(tar).arg("-C").arg(&dest);
            run(untar, "解压 Chromium")
        });
    match result {
        Ok(()) => log::info!("[hermes-install] Chromium 解到 {}", dest.display()),
        Err(e) => log::warn!("[hermes-install] 解 Chromium 失败, 鲶鱼浏览器工具不可用: {e:#}"),
    }
}

/// 上游 stage_config 的同款: 目录骨架 + .env (600) + config.yaml 模板 (已有的一律不动)。
pub(crate) fn prepare_config(paths: &BootstrapPaths) -> Result<()> {
    let home = &paths.hermes_home;
    for sub in [
        "cron", "sessions", "logs", "pairing", "hooks", "image_cache", "audio_cache", "memories", "skills",
    ] {
        std::fs::create_dir_all(home.join(sub)).with_context(|| format!("创建 {}/{sub}", home.display()))?;
    }
    let env = home.join(".env");
    if !env.exists() {
        let example = paths.install_dir.join(".env.example");
        if example.is_file() {
            std::fs::copy(&example, &env).with_context(|| format!("写 {}", env.display()))?;
        } else {
            std::fs::write(&env, b"").with_context(|| format!("写 {}", env.display()))?;
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&env, std::fs::Permissions::from_mode(0o600));
    }
    let config = home.join("config.yaml");
    let template = paths.install_dir.join("cli-config.yaml.example");
    if !config.exists() && template.is_file() {
        std::fs::copy(&template, &config).with_context(|| format!("写 {}", config.display()))?;
    }
    // 启动时的 ensure 在装机之前就跑过了 (那会儿还没有 config.yaml), 这里当场补上,
    // 免得新装的机器第一次起 hermes 用的是 v0.22 出厂默认 (自动删会话、轮数不限、插件没授权 ...)
    if let Err(e) = crate::services::hermes_language::ensure_default_at(&config) {
        log::warn!("装机写 display.language 失败 (不阻塞): {e}");
    }
    match crate::services::hermes_policy_config::ensure_at(&config) {
        Ok(changed) => log::info!("装机写入 hermes 规定配置: {}", changed.join(", ")),
        Err(e) => log::warn!("装机写 hermes 规定配置失败 (不阻塞, 下次启动再补): {e}"),
    }
    // 10/23: 长期记忆 / 蒸馏的开关 (memory.provider: catfish-memory) 原来只在启动时补 ——
    // 新装机器启动那会儿还没有 config.yaml, 要等下次重启 Companion 才生效。这里当场补。
    match crate::services::memory_provider_config::ensure_at(&config) {
        Ok(true) => log::info!("装机写入 memory.provider: catfish-memory"),
        Ok(false) => {}
        Err(e) => log::warn!("装机写 memory.provider 失败 (不阻塞, 下次启动再补): {e}"),
    }
    if let Err(e) = crate::services::tool_loop_config::ensure_at(&config) {
        log::warn!("装机写工具循环硬停止失败 (不阻塞, 下次启动再补): {e}");
    }
    if let Some(home) = config.parent() {
        let marker = home.join(crate::services::hermes_skills_default::MARKER);
        if let Err(e) = crate::services::hermes_skills_default::apply_once_at(&config, &marker) {
            log::warn!("装机默认停用技能失败 (不阻塞, 下次启动再补): {e:#}");
        }
    }
    Ok(())
}

/// `~/.local/bin/hermes` —— 员工 / IT 在终端里敲 hermes 用 (Companion 自己直接调 venv)。
#[cfg(not(target_os = "windows"))]
pub(crate) fn link_cli(paths: &BootstrapPaths) -> Result<()> {
    let bin_dir = paths.home.join(".local").join("bin");
    std::fs::create_dir_all(&bin_dir).with_context(|| format!("创建 {}", bin_dir.display()))?;
    let launcher = bin_dir.join("hermes");
    let script = format!(
        "#!/bin/sh\nunset PYTHONPATH\nunset PYTHONHOME\nexec \"{}\" \"{}\" \"$@\"\n",
        hermes_venv_python(&paths.install_dir).display(),
        paths.install_dir.join("hermes").display()
    );
    let _ = remove_any(&launcher);
    std::fs::write(&launcher, script).with_context(|| format!("写 {}", launcher.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&launcher, std::fs::Permissions::from_mode(0o755))
            .with_context(|| format!("chmod {}", launcher.display()))?;
    }
    Ok(())
}

/// Windows 用 hermes_install_windows::write_windows_install_markers (同时写版本标记)。
#[cfg(not(target_os = "windows"))]
pub(crate) fn finish(paths: &BootstrapPaths) -> Result<()> {
    std::fs::write(paths.install_dir.join(INSTALL_METHOD_MARKER), b"catfish\n").context("写 .install_method")
}

#[cfg(all(test, not(target_os = "windows")))]
mod e2e {
    use super::*;

    /// 真装一遍 (隔离 HOME, 不碰 ~/.hermes), 用 build-mac-resources.sh 打出来的资源。默认跳过:
    ///   CATFISH_TEST_RUNTIME=src-tauri/resources/mac-aarch64 \
    ///   cargo test --lib hermes_install_native::e2e -- --ignored --nocapture
    /// 跑两遍装机: 第二遍必须走"已完整安装"的快路径 (健康检查认这个安装)。
    #[test]
    #[ignore]
    fn installs_offline_from_bundle_and_is_healthy() {
        let runtime = std::path::PathBuf::from(std::env::var("CATFISH_TEST_RUNTIME").unwrap())
            .canonicalize()
            .unwrap();
        let resource = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(resource.path().join("resources")).unwrap();
        std::os::unix::fs::symlink(&runtime, resource.path().join("resources").join("mac")).unwrap();
        let home = tempfile::tempdir().unwrap();
        // BootstrapPaths::new 读 HERMES_HOME (进程全局), 别的测试会临时改它 —— 排队。
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(home.path().to_path_buf());
        let steps = std::sync::Mutex::new(Vec::new());
        let reporter = |p: super::super::hermes_install_base::HermesBootstrapProgress| {
            println!("{:?}", p);
            steps.lock().unwrap().push(format!("{:?}", p));
        };
        let started = std::time::Instant::now();
        super::super::hermes_install::bootstrap_locked(resource.path(), &paths, &reporter).unwrap();
        println!("首装 {:.1}s", started.elapsed().as_secs_f64());
        let problems = super::super::hermes_install_health::core_health_problems(&paths, true);
        assert!(problems.is_empty(), "{problems:?}");
        assert!(!paths.install_dir.join(".git").exists());
        // hermes 本身能跑, 而且就是 pin 的那个版本 + external (10/17: 不再写死版本号, 升 pin 不用改这里)
        let out = crate::services::process::background_command(paths.install_dir.join("venv/bin/hermes"))
            .arg("--version")
            .env("HOME", &paths.home)
            .env("HERMES_HOME", &paths.hermes_home)
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&out.stdout);
        println!("{text}");
        assert!(text.contains(super::super::hermes_install_base::hermes_pinned_tag()), "{text}");
        // 工具桥 (catfish-tools MCP) 在员工机上就是用这个 venv + PYTHONPATH 跑的: 全部模块都要导得进
        let tool_bridge = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tool-bridge/src");
        let probe = r#"
import pkgutil, importlib, catfish_tool_bridge as t
bad = []
# Intel Mac 上这几个是打包时现编的 (cryptography 带 Rust 二进制), 真加载一次
# 11/06 hermes v0.23: PIL (上游 override 压到 Pillow 13, 装依赖 --no-deps) / sqlcipher3 (群聊本机库加密) 也真加载
for m in ("cryptography.hazmat.bindings._rust", "greenlet", "watchdog.observers", "yaml", "PIL.Image", "sqlcipher3"):
    try:
        importlib.import_module(m)
    except Exception as e:
        bad.append(f"{m}: {e!r}")
for m in pkgutil.walk_packages(t.__path__, "catfish_tool_bridge."):
    try:
        importlib.import_module(m.name)
    except Exception as e:
        bad.append(f"{m.name}: {e!r}")
print("\n".join(bad))
raise SystemExit(1 if bad else 0)
"#;
        let out = crate::services::process::background_command(paths.install_dir.join("venv/bin/python"))
            .args(["-c", probe])
            .env("PYTHONPATH", &tool_bridge)
            .env("HOME", &paths.home)
            .env("HERMES_HOME", &paths.hermes_home)
            .output()
            .unwrap();
        assert!(out.status.success(), "工具桥导入失败:\n{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));
        // 第二遍: 快路径
        let started = std::time::Instant::now();
        super::super::hermes_install::bootstrap_locked(resource.path(), &paths, &reporter).unwrap();
        println!("第二遍 {:.1}s", started.elapsed().as_secs_f64());
        assert!(steps.lock().unwrap().last().unwrap().contains("Skipped"));
    }

    /// 11/06: 原地升级 —— 先用老资源 (上一版安装包, hermes 0.22.2) 装, 写点员工数据, 再用新资源 (0.23) 装一遍:
    ///   CATFISH_TEST_RUNTIME_OLD=<老 resources/mac-aarch64> CATFISH_TEST_RUNTIME=src-tauri/resources/mac-aarch64 \
    ///   cargo test --lib hermes_install_native::e2e::upgrades -- --ignored --nocapture
    #[test]
    #[ignore]
    fn upgrades_in_place_from_previous_bundle() {
        let pick = |var: &str| {
            let runtime = std::path::PathBuf::from(std::env::var(var).unwrap()).canonicalize().unwrap();
            let resource = tempfile::tempdir().unwrap();
            std::fs::create_dir_all(resource.path().join("resources")).unwrap();
            std::os::unix::fs::symlink(&runtime, resource.path().join("resources").join("mac")).unwrap();
            resource
        };
        let (old, new) = (pick("CATFISH_TEST_RUNTIME_OLD"), pick("CATFISH_TEST_RUNTIME"));
        let home = tempfile::tempdir().unwrap();
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(home.path().to_path_buf());
        let reporter = |p: super::super::hermes_install_base::HermesBootstrapProgress| println!("{p:?}");
        super::super::hermes_install::bootstrap_locked(old.path(), &paths, &reporter).unwrap();
        // 这一遍是新 Companion 装的老归档, 它把装好的记成新 pin 的 commit; 员工机上是老 Companion 装的, 记的是老 commit。
        // 照员工机的样子改回老 commit (CATFISH_TEST_OLD_COMMIT = 老版本仓里的 .hermes-git-commit)。
        let old_commit = std::env::var("CATFISH_TEST_OLD_COMMIT").unwrap();
        let new_commit = super::super::hermes_install_base::hermes_pinned_commit();
        for f in [".catfish-hermes-version", super::super::hermes_install_base::COMPLETION_MARKER] {
            let p = paths.install_dir.join(f);
            let text = std::fs::read_to_string(&p).unwrap();
            assert!(text.contains(new_commit), "{f}: {text}");
            std::fs::write(&p, text.replace(new_commit, old_commit.trim())).unwrap();
        }
        let version = |paths: &BootstrapPaths| {
            let out = crate::services::process::background_command(paths.install_dir.join("venv/bin/hermes"))
                .arg("--version")
                .env("HOME", &paths.home)
                .env("HERMES_HOME", &paths.hermes_home)
                .output()
                .unwrap();
            String::from_utf8_lossy(&out.stdout).lines().next().unwrap_or("").to_string()
        };
        let before = version(&paths);
        println!("老版本: {before}");
        // 员工数据: 记忆 / 配置里的自定义项, 升级后都得在
        std::fs::create_dir_all(paths.hermes_home.join("memories")).unwrap();
        std::fs::write(paths.hermes_home.join("memories/MEMORY.md"), "爱用表格").unwrap();
        let started = std::time::Instant::now();
        super::super::hermes_install::bootstrap_locked(new.path(), &paths, &reporter).unwrap();
        println!("升级 {:.1}s", started.elapsed().as_secs_f64());
        let after = version(&paths);
        println!("新版本: {after}");
        // 两版 Companion 钉同一个 Hermes 时 (1.3.44 → 1.3.45) 版本号本来就不变, 只验下面的健康和数据;
        // 两边给同一个目录时 (没有老归档, 只验换版本的过程) 也一样
        if old_commit.trim() != new_commit && std::env::var("CATFISH_TEST_RUNTIME_OLD") != std::env::var("CATFISH_TEST_RUNTIME") {
            assert_ne!(before, after, "装完版本没变 = 没升级");
        }
        assert!(after.contains(super::super::hermes_install_base::hermes_pinned_tag().trim_start_matches('v')), "{after}");
        let problems = super::super::hermes_install_health::core_health_problems(&paths, true);
        assert!(problems.is_empty(), "{problems:?}");
        assert!(!paths.install_dir.join(".git").exists());
        // 12/26: 正常升级不留旧版 (原来每次留一份 1 GB 的 .catfish-hermes-broken-*)
        let kept: Vec<String> = std::fs::read_dir(&paths.hermes_home).unwrap().flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .filter(|n| n.starts_with(".catfish-hermes-broken-") || n.starts_with(".catfish-hermes-backup-"))
            .collect();
        assert!(kept.is_empty(), "{kept:?}");
        assert_eq!(std::fs::read_to_string(paths.hermes_home.join("memories/MEMORY.md")).unwrap(), "爱用表格");
        let out = crate::services::process::background_command(paths.install_dir.join("venv/bin/python"))
            .args(["-c", "import PIL.Image, sqlcipher3, jieba, yaml, playwright.sync_api, gateway.run, run_agent"])
            .env("HOME", &paths.home)
            .env("HERMES_HOME", &paths.hermes_home)
            .output()
            .unwrap();
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(cmd: &Command) -> Vec<String> {
        cmd.get_args().map(|a| a.to_string_lossy().into_owned()).collect()
    }

    #[test]
    fn 点名重装只多几个_reinstall_package_其余跟普通补装一样离线钉哈希() {
        let tmp = tempfile::TempDir::new().unwrap();
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(tmp.path().to_path_buf());
        let artifacts = RuntimeArtifacts::from_dir(tmp.path().join("runtime"));
        let python = tmp.path().join("py");
        let normal = args(&requirements_command(&artifacts, &paths, &python, &[]));
        let named = args(&requirements_command(&artifacts, &paths, &python, &["multidict".into()]));
        assert!(!normal.iter().any(|a| a.starts_with("--reinstall")), "{normal:?}");
        assert_eq!(&named[2..4], ["--reinstall-package", "multidict"]);
        assert_eq!([&named[..2], &named[4..]].concat(), normal);
        assert!(!named.contains(&"--reinstall".to_string()), "不全部重装");
        for want in ["--no-index", "--require-hashes", "-r"] {
            assert!(normal.contains(&want.to_string()), "{normal:?}");
        }
    }

    /// 12/03: 源码里的归档是 `python/bin/...`, Mac 签名后重打的是 `./python/bin/...`。两种都要找得到根目录。
    #[test]
    fn 内嵌python归档带不带点斜杠前缀都找得到根目录() {
        let tmp = tempfile::TempDir::new().unwrap();
        let src = tmp.path().join("src");
        let py = python_in(&src.join("python"));
        std::fs::create_dir_all(py.parent().unwrap()).unwrap();
        std::fs::write(&py, "x").unwrap();
        for (name, members) in [("plain", "python"), ("dotted", ".")] {
            let tar = tmp.path().join(format!("{name}.tar.gz"));
            let ok = Command::new("tar").arg("czf").arg(&tar).arg("-C").arg(&src).arg(members).status().unwrap();
            assert!(ok.success());
            let listing = Command::new("tar").arg("tzf").arg(&tar).output().unwrap().stdout;
            assert_eq!(String::from_utf8_lossy(&listing).starts_with("./"), name == "dotted");
            let stage = tmp.path().join(format!("stage-{name}"));
            std::fs::create_dir_all(&stage).unwrap();
            let ok = Command::new("tar").arg("-xzf").arg(&tar).arg("-C").arg(&stage).status().unwrap();
            assert!(ok.success());
            assert_eq!(python_root_in(&stage), Some(stage.join("python")), "{name}");
        }
        // 已经平铺的也认; 空的 / 多个目录的不认
        assert_eq!(python_root_in(&src.join("python")), Some(src.join("python")));
        let empty = tmp.path().join("empty");
        std::fs::create_dir_all(empty.join("a")).unwrap();
        std::fs::create_dir_all(empty.join("b")).unwrap();
        assert_eq!(python_root_in(&empty), None);
    }
}
