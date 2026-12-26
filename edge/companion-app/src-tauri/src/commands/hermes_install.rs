//! Hermes Agent 首次装机与版本对齐。
//!
//! 首启引导遵守四条约束：
//! 1. Tauri `setup` 只派发后台任务，不等待数百 MB 归档解压和依赖安装；
//! 2. 进程内 mutex + 跨进程文件锁保证同一时刻只有一个安装器；
//! 3. 只有完整健康检查通过后才原子写完成标记，不能再凭 `pyproject.toml` 猜完成；
//! 4. 源码先落在 `~/.hermes` 同盘 staging，随后 rename 到最终位置。安装失败或
//!    进程中断时恢复旧版本，避免 `/tmp` 解压后再 `cp -R` 六万多个文件。

use anyhow::{Context, Result};
use std::path::{Path, PathBuf};
use tauri::Emitter;

#[cfg(any(not(target_os = "windows"), test))]
use super::hermes_install_artifacts::RuntimeArtifacts;
#[cfg(not(target_os = "windows"))]
use super::hermes_install_artifacts::resolve_runtime_dir;
use super::hermes_install_base::{
    hermes_pinned_tag, report, BootstrapProgressState,
    HermesBootstrapProgress, ProgressReporter, HERMES_BOOTSTRAP_PROGRESS_EVENT,
    LAST_BOOTSTRAP_PROGRESS,
};
#[cfg(any(
    all(any(target_os = "macos", target_os = "linux"), not(debug_assertions)),
    all(target_os = "windows", not(debug_assertions))
))]
use super::hermes_install_base::remember_progress;
use super::hermes_install_health::core_health_problems;
use super::hermes_install_recover::{acquire_bootstrap_lock, recover_interrupted_transaction};
use super::hermes_install_state::{record_failure, BootstrapPaths};
#[cfg(any(not(target_os = "windows"), test))]
use super::hermes_install_state::write_completion_marker;
#[cfg(not(target_os = "windows"))]
use super::hermes_install_state::remove_any;
#[cfg(any(test, all(not(target_os = "windows"), debug_assertions)))]
use crate::services::catfish_paths::hermes_venv_python;
// 9/23: 附加组件改按安装指纹判断后, 非测试代码不再直接探可执行文件
#[cfg(test)]
use crate::services::catfish_paths::hermes_venv_tool;
#[cfg(not(target_os = "windows"))]
use super::hermes_install_steps::{
    activate_stage, addon_current, install_catfish_email, EMAIL_ADDON, WECHAT_READER_ADDON, install_catfish_wechat_reader,
    link_catfish_email_bin, link_catfish_wechat_reader_bin, prepare_source_stage,
    rollback_install,
};
#[cfg(not(target_os = "windows"))]
use super::{hermes_install_native, hermes_install_prune::{clean_old_installs, retire}};

/// 一步装机: 报"进行中" → 做 → 报"完成"。失败原样往上抛, 由 bootstrap_locked 回滚。
#[cfg(not(target_os = "windows"))]
fn native_step<T>(
    stage: &str,
    title: &str,
    completed_steps: &mut u8,
    total_steps: u8,
    reporter: &ProgressReporter<'_>,
    work: impl FnOnce() -> Result<T>,
) -> Result<T> {
    report(reporter, stage, BootstrapProgressState::Running, *completed_steps, total_steps, title, None);
    let value = work().with_context(|| format!("Hermes 安装阶段 {stage}"))?;
    *completed_steps += 1;
    report(
        reporter,
        stage,
        BootstrapProgressState::Completed,
        *completed_steps,
        total_steps,
        format!("{title}完成"),
        None,
    );
    Ok(value)
}

#[cfg(not(target_os = "windows"))]
fn resolve_optional_runtime_dir(resource_dir: &Path) -> Result<PathBuf> {
    // 9/28: `tauri dev` 的 resource_dir 里没有 mac 运行时 (那些只在
    // tauri.<arch>.conf.json 打包时才带上), 附加组件 (邮件 / 读聊天记录) 在开发构建
    // 下永远拿不到安装包 —— addon_current 只能退回"文件在就算", 源码改了, 装着的
    // 还是上次正式安装的那一份 (9/28 实况: 界面 1.0.49, 邮件组件 9/27, 读信照样报
    // 修过的那个语法错)。开发构建直接用源码树里的资源目录, 它在 tauri dev 之前刚被
    // scripts/refresh-email-resource.mjs 重建过; 包一变, 指纹就变, 就会重装。
    #[cfg(debug_assertions)]
    {
        let arch = if cfg!(target_arch = "aarch64") { "mac-aarch64" } else { "mac-x64" };
        let source_tree = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources").join(arch);
        if source_tree.join("catfish-email-dist.tar.gz").is_file() && source_tree.join("uv").is_file() {
            return Ok(source_tree);
        }
    }
    resolve_runtime_dir(resource_dir)
}

/// 附加组件 (邮件 / 读聊天记录): 装着的不是这个安装包里的那一份就重装, 再建稳定入口。
///
/// 9/28 从 bootstrap_locked 的「已安装」分支里原样抽出来, 让开发构建也能走这一步
/// (见 refresh_addons_for_dev)。唯一的顺序变化: 建邮件入口挪到了 jieba/playwright
/// 补装之前 (两者互不依赖)。
#[cfg(not(target_os = "windows"))]
fn refresh_addons(resource_dir: &Path, paths: &BootstrapPaths) {
    let addon_artifacts = resolve_optional_runtime_dir(resource_dir).map(RuntimeArtifacts::from_dir);
    let email_tar = addon_artifacts.as_ref().ok().and_then(|a| a.email_tar.as_ref());
    let reader_tar = addon_artifacts.as_ref().ok().and_then(|a| a.wechat_reader_tar.as_ref());
    if !addon_current(paths, EMAIL_ADDON, email_tar) {
        log::warn!("[catfish-email] 缺失或不是本安装包的版本 —— 只重装它, 不重装 hermes。");
        match addon_artifacts
            .as_ref()
            .map_err(|e| anyhow::anyhow!("{e:#}"))
            .and_then(|artifacts| install_catfish_email(artifacts, paths))
        {
            Ok(()) => log::info!("[catfish-email] 补装完成"),
            // 补装失败不能挡住启动 —— 邮件不可用是局部功能缺失,
            // 起不来是整个 Companion 没了。但必须出声: 这条静默了
            // 一周多才被现场发现。
            Err(e) => log::warn!("[catfish-email] 补装失败, 邮件 tab 仍不可用: {e:#}"),
        }
    }
    if let Err(e) = link_catfish_email_bin(paths) {
        // 原来是 `let _ =` —— 建软链失败 (权限 / ~/.local/bin 被占成普通
        // 文件 / 磁盘满) 一个字都不会有, 员工只看到"CLI 没装"。
        log::warn!("[catfish-email-link] 建软链失败: {e:#}");
    }
    if !addon_current(paths, WECHAT_READER_ADDON, reader_tar) {
        log::warn!("[wechat-reader] 缺失或不是本安装包的版本 —— 只重装它。");
        match addon_artifacts
            .as_ref()
            .map_err(|e| anyhow::anyhow!("{e:#}"))
            .and_then(|artifacts| install_catfish_wechat_reader(artifacts, paths))
        {
            Ok(()) => log::info!("[wechat-reader] 补装完成"),
            Err(e) => log::warn!("[wechat-reader] 补装失败，聊天导出分析不可用: {e:#}"),
        }
    }
    if let Err(e) = link_catfish_wechat_reader_bin(paths) {
        log::warn!("[wechat-reader] 稳定入口创建失败: {e:#}");
    }
}

/// 调试构建 (tauri dev) 不跑 bootstrap (lib.rs:「调试构建跳过 packaged Hermes
/// bootstrap」), 附加组件因此永远不更新 —— 9/28 实况: 界面已是 1.0.52, 邮件组件
/// 还是 9/27 那份, 读信一直报早就修掉的语法错。开发构建启动时只补这一步 (不碰
/// Hermes 本身), 安装包用源码树里的那份 (resolve_optional_runtime_dir 的 debug 分支),
/// 它在 tauri dev 前刚被 refresh-email-resource.mjs 重建过。
#[cfg(all(not(target_os = "windows"), debug_assertions))]
pub fn refresh_addons_for_dev() {
    let Ok(home) = crate::util::paths::home_env() else {
        return;
    };
    let paths = BootstrapPaths::new(PathBuf::from(home));
    if !hermes_venv_python(&paths.install_dir).exists() {
        log::info!("[dev] 本机还没装 Hermes, 附加组件不补");
        return;
    }
    refresh_addons(Path::new(env!("CARGO_MANIFEST_DIR")), &paths);
}

/// 严格安装判断。`pyproject.toml` 单独存在不再代表安装成功。
pub fn hermes_agent_installed() -> bool {
    let Ok(home) = crate::util::paths::home_env() else {
        return false;
    };
    core_health_problems(&BootstrapPaths::new(PathBuf::from(home)), true).is_empty()
}

/// 本地核心服务 (Hermes / Tool Bridge / Local Search) 的启动条件: 只看 Hermes 核心。
///
/// 9/24 之前 Windows 上这里还要求邮件组件就绪。现场实测: 邮件组件重装时
/// pywin32 的 DLL 被占用, 装到一半失败, 邮件探针从此不过 —— Hermes 跟着永远
/// 不启动, 聊天整个不可用。一个附加组件坏了不该拖垮核心; 邮件扫描器单独等
/// [`email_components_ready`]。
///
/// 10/26: 正在往 hermes 环境里换依赖时也不算就绪 —— 这时起的 tool-bridge 会占住要换的文件。
pub fn hermes_runtime_ready() -> bool {
    !super::hermes_runtime_deps::swapping() && hermes_agent_installed()
}

/// 邮件扫描器的启动条件。Windows 上要确认 catfish-email 是带 `discover` 的新版
/// 且 pywin32 能导入, 否则扫描器会拿旧入口跑 (原来放在 hermes_runtime_ready 里的判据)。
pub fn email_components_ready() -> bool {
    #[cfg(target_os = "windows")]
    {
        let Ok(home) = crate::util::paths::home_env() else {
            return false;
        };
        return super::hermes_install_windows::optional_components_ready(&BootstrapPaths::new(
            PathBuf::from(home),
        ));
    }
    #[cfg(not(target_os = "windows"))]
    true
}

/// 安装包里的 catfish-memory 跟已装的不一样就单独换掉 (不重装 Hermes)。返回 true = 换了, 要重启网关。
fn refresh_memory_plugin(resource_dir: &Path, paths: &BootstrapPaths) -> bool {
    let Some(bundle) = super::hermes_install_artifacts::resolve_runtime_dir(resource_dir)
        .ok()
        .and_then(|dir| super::hermes_install_artifacts::RuntimeArtifacts::from_dir(dir).hermes_tar)
    else {
        return false;
    };
    match super::hermes_memory_plugin_refresh::refresh(&bundle, &paths.install_dir, env!("CARGO_PKG_VERSION")) {
        Ok(changed) => {
            if changed {
                log::info!("[catfish-memory] 换上了本安装包里的新插件");
            }
            changed
        }
        Err(e) => {
            log::warn!("[catfish-memory] 更新插件失败, 继续用已装的: {e:#}");
            false
        }
    }
}

#[cfg(target_os = "windows")]
fn bootstrap_locked(
    resource_dir: &Path,
    paths: &BootstrapPaths,
    reporter: &ProgressReporter<'_>,
) -> Result<()> {
    recover_interrupted_transaction(paths)?;
    let current_health = core_health_problems(paths, true);
    if super::hermes_install_windows::reuse_verified_core(paths)? {
        // Windows 的 MSI 不再执行安装 CustomAction。已存在核心环境时只补缺
        // 附加组件，绝不重新解压 Hermes，也不走 Unix wheel 安装路径。
        report(reporter, "addons", BootstrapProgressState::Running, 1, 2,
            "Hermes 核心已验证并保留，正在检查/修复附加组件", None);
        super::hermes_install_windows::ensure_optional_components(resource_dir, paths)?;
        // 10/21: hermes 实际在用的环境 (含它自己另建的) 缺鲶鱼的包就补, 跟 macOS 同一套
        let deps_changed = super::hermes_runtime_deps::ensure_runtime_deps(resource_dir, paths);
        // 11/30: Hermes 版本没变时插件也要能更新 (见 hermes_memory_plugin_refresh.rs)
        let plugin_changed = refresh_memory_plugin(resource_dir, paths);
        if deps_changed || plugin_changed {
            super::hermes_plugin::restart_hermes_gateway();
        }
        report(
            reporter,
            "complete",
            BootstrapProgressState::Skipped,
            0,
            0,
            format!("Hermes {} 已完整安装，无需重复准备", hermes_pinned_tag()),
            None,
        );
        return Ok(());
    }

    log::warn!(
        "Hermes 健康检查未通过，将修复: {}",
        current_health.join("; ")
    );
    let result = super::hermes_install_windows::bootstrap(resource_dir, paths, reporter);
    if result.is_err() && !core_health_problems(paths, true).is_empty() {
        // 邮件组件与 Hermes 核心是两个独立能力。核心资源损坏、版本迁移或
        // Chromium 下载包异常时，不能让已经存在的 Python venv 也失去自动补装
        // catfish-email 的机会；否则现场只能手动执行 install-catfish-email.ps1。
        // ensure_optional_components 自己会检查 venv/归档并把失败写入同一份日志，
        // 因此这里是可重入的 best-effort，不掩盖核心安装错误。
        log::warn!(
            "[windows-bootstrap] Hermes 核心准备失败，仍尝试独立补装邮件/附加组件"
        );
        if let Err(error) = super::hermes_install_windows::ensure_optional_components(resource_dir, paths) {
            log::warn!("[windows-bootstrap] 独立补装附加组件仍失败: {error:#}");
        }
    }
    result
}

#[cfg(not(target_os = "windows"))]
pub(crate) fn bootstrap_locked(
    resource_dir: &Path,
    paths: &BootstrapPaths,
    reporter: &ProgressReporter<'_>,
) -> Result<()> {
    let reusable_stage = recover_interrupted_transaction(paths)?;
    let current_health = core_health_problems(paths, true);
    if current_health.is_empty() {
        // 8/5 (达华现场): hermes 健康 ≠ catfish-email 装了。
        //
        // catfish-email 的 wheel 是 7/30 (beb25f0) 才开始进安装包的。在那之前
        // 装机的员工, 机器上 hermes 是完整健康的 —— commit 跟 pin 一致、
        // COMPLETION_MARKER 也在 —— 于是每次启动都走这条"跳过"分支,
        // install_catfish_email 永远够不着。给他们发新包也没用, 因为新包一样
        // 判定健康、一样跳过。
        //
        // 实测达华 (macOS M1) 就卡在这里: 邮件 tab 报「catfish-email CLI 没装」,
        // 而界面给的修复命令指向 `edge/email-agent/` —— 员工手里只有 dmg,
        // 那个目录根本不存在。四条路 (自动 bootstrap / 重装按钮 / 装新包 /
        // 照提示操作) 全堵死。
        //
        // 为什么不把 catfish-email 加进 core_health_problems: 那会让**所有**
        // 老机器判定不健康, 走完整路径重装几百 MB 的 python/node/chromium ——
        // 为一个 76K 的 wheel 付这个代价不合理, 而且升级时长会吓到现场。
        //
        // 这里只补那一个, 不动 hermes。9/23 起判据从「文件在不在」改成「装的是不是
        // 这个安装包里的那一份」(安装指纹, 跟 Windows 同一套): 文件在但版本旧, 一样
        // 要重装 —— 否则升级 Companion 带来的新 wheel 永远到不了老机器。
        refresh_addons(resource_dir, paths);
        clean_old_installs(paths);
        // 11/06: 换过安装目录后 launchd 服务还指着老目录里的启动器 (1.2.79 升 hermes v0.23 撞到) → 重新生成
        #[cfg(target_os = "macos")]
        super::hermes_install_gateway::repair_launchd_launcher(paths);
        // 同上: hermes 健康 ≠ jieba/playwright 装了。判据用 import 而不是看目录 ——
        // site-packages 里有目录但 import 不了的情况见过 (装了一半)。10/21 起连 hermes
        // 自己另建的运行环境一起查 (见 hermes_runtime_deps.rs)。
        let deps_changed = super::hermes_runtime_deps::ensure_runtime_deps(resource_dir, paths);
        // 11/30: Hermes 版本没变时插件也要能更新 (见 hermes_memory_plugin_refresh.rs)
        let plugin_changed = refresh_memory_plugin(resource_dir, paths);
        if deps_changed || plugin_changed {
            super::hermes_plugin::restart_hermes_gateway();
        }
        report(
            reporter,
            "complete",
            BootstrapProgressState::Skipped,
            0,
            0,
            format!("Hermes {} 已完整安装，无需重复准备", hermes_pinned_tag()),
            None,
        );
        return Ok(());
    }
    log::warn!(
        "Hermes 健康检查未通过，将修复: {}",
        current_health.join("; ")
    );

    let runtime_dir = resolve_runtime_dir(resource_dir)?;
    let artifacts = RuntimeArtifacts::from_dir(runtime_dir);
    artifacts.validate_bootstrap_tools()?;
    log::info!(
        "[runtime] 使用 {}，离线归档 {}/{}",
        artifacts.dir.display(),
        artifacts.archive_count(),
        crate::commands::hermes_install_artifacts::RUNTIME_ARCHIVES.len()
    );

    // 10/14 (hermes v0.22.0): 每一步都由 Companion 自己做 (hermes_install_native.rs), 只用安装包
    // 里带的东西, 不调上游 install.sh、不联网。归档缺了直接报错, 不再退到联网安装。
    if !artifacts.is_complete_bundle() {
        anyhow::bail!(
            "安装包里的 Hermes 运行时不完整 ({}/{}), 请重新安装 Companion",
            artifacts.archive_count(),
            crate::commands::hermes_install_artifacts::RUNTIME_ARCHIVES.len()
        );
    }
    let total_steps: u8 = 7;
    let mut completed_steps = 0;

    let stage = prepare_source_stage(
        reusable_stage,
        &artifacts,
        paths,
        &mut completed_steps,
        total_steps,
        reporter,
    )?;
    // 10/14: 换目录前停网关 (否则旧进程读到一半被挪走的文件, 进来的对话失败), 装完 / 回滚后再起
    let stopped_gateway = super::hermes_install_gateway::stop_for_install(paths);
    let backup = match activate_stage(paths, &stage, reporter, completed_steps, total_steps) {
        Ok(backup) => backup,
        Err(error) => {
            super::hermes_install_gateway::resume_after_install(paths, stopped_gateway);
            return Err(error);
        }
    };

    let install_result = (|| -> Result<()> {
        let python = native_step("python", "正在准备 Python 3.14", &mut completed_steps, total_steps, reporter, || {
            hermes_install_native::ensure_embedded_python(&artifacts, paths)
        })?;
        native_step("venv", "正在准备 Python 环境", &mut completed_steps, total_steps, reporter, || {
            hermes_install_native::create_venv(&artifacts, paths, &python)
        })?;
        native_step("python-deps", "正在安装 Hermes 核心组件", &mut completed_steps, total_steps, reporter, || {
            hermes_install_native::install_python_deps(&artifacts, paths)
        })?;
        native_step("browser", "正在准备浏览器自动化组件", &mut completed_steps, total_steps, reporter, || {
            hermes_install_native::install_chromium(&artifacts, paths);
            Ok(())
        })?;
        native_step("config", "正在准备本机配置", &mut completed_steps, total_steps, reporter, || {
            hermes_install_native::prepare_config(paths)?;
            hermes_install_native::link_cli(paths)?;
            hermes_install_native::finish(paths)
        })?;

        let pre_marker_problems = core_health_problems(paths, false);
        if !pre_marker_problems.is_empty() {
            anyhow::bail!(
                "安装器退出成功但健康检查失败: {}",
                pre_marker_problems.join("; ")
            );
        }
        write_completion_marker(&paths.install_dir)?;
        let final_problems = core_health_problems(paths, true);
        if !final_problems.is_empty() {
            anyhow::bail!("完成标记写入后健康检查失败: {}", final_problems.join("; "));
        }
        // 10/14: 浏览器工具 / 中文分词这些额外包已经在 python-deps 那一步跟 hermes 一起装好了。
        // 邮件是附加功能 —— 装不上不回滚整个 hermes, 但要留下能查的日志。
        if let Err(e) = install_catfish_email(&artifacts, paths) {
            log::warn!("[catfish-email] 装失败, 邮件 tab 会不可用: {e:#}");
        }
        if let Err(e) = install_catfish_wechat_reader(&artifacts, paths) {
            log::warn!("[wechat-reader] 安装失败，聊天导出分析不可用: {e:#}");
        }
        link_catfish_email_bin(paths)?;
        if let Err(e) = link_catfish_wechat_reader_bin(paths) {
            log::warn!("[wechat-reader] 稳定入口创建失败: {e:#}");
        }
        Ok(())
    })();

    if let Err(error) = install_result {
        let rollback_error = rollback_install(paths, backup.as_ref()).err();
        super::hermes_install_gateway::resume_after_install(paths, stopped_gateway);
        if let Some(rollback_error) = rollback_error {
            return Err(error).context(format!("且回滚失败: {rollback_error:#}"));
        }
        return Err(error);
    }
    super::hermes_install_gateway::resume_after_install(paths, stopped_gateway);

    if let Some(backup) = backup {
        if backup.preserve {
            log::warn!("现场残缺 Hermes 已保留用于诊断: {}", backup.path.display());
        } else {
            retire(paths, &backup.path);
        }
    }
    remove_any(&paths.transaction_file)?;
    clean_old_installs(paths);
    let _ = remove_any(&paths.last_error_file);
    report(
        reporter,
        "complete",
        BootstrapProgressState::Completed,
        total_steps,
        total_steps,
        "Hermes 运行环境已准备完成",
        None,
    );
    Ok(())
}

fn ensure_hermes_installed_with_reporter(
    resource_dir: &Path,
    reporter: &ProgressReporter<'_>,
) -> Result<()> {
    let home = crate::util::paths::home_env()
        .map(PathBuf::from)
        .context("无法确定用户家目录")?;
    let paths = BootstrapPaths::new(home);
    report(
        reporter,
        "lock",
        BootstrapProgressState::Running,
        0,
        0,
        "正在检查 Hermes 运行环境",
        None,
    );
    let _lock = acquire_bootstrap_lock(&paths, reporter)?;
    let result = bootstrap_locked(resource_dir, &paths, reporter);
    if let Err(error) = &result {
        record_failure(&paths, error);
        let detail = format!("{error:#}");
        // 9/24: 附加组件 (邮件等) 失败时核心照常启动 (见 hermes_runtime_ready),
        // 提示不能再说成「运行环境准备失败」—— 员工会以为整个小鲶都不能用。
        let summary = if detail.contains("附加组件准备失败") {
            "邮件等附加组件准备失败，聊天等核心功能不受影响，可稍后重试"
        } else {
            "Hermes 运行环境准备失败，可稍后重试"
        };
        report(
            reporter,
            "complete",
            BootstrapProgressState::Failed,
            0,
            0,
            summary,
            Some(detail),
        );
    } else {
        // Both platform paths must clear an old failure after a successful repair.
        let _ = std::fs::remove_file(&paths.last_error_file);
    }
    result
}

// 这里原来有个 `pub fn ensure_hermes_installed(resource_dir)`, 注释写着
// "保留同步 API，供测试和非 UI 调用复用" —— 但全仓库没有任何一处调它,
// 编译器 dead_code 也报了。注释描述的是一个意图, 不是事实。
//
// 需要同步语义的直接用 ensure_hermes_installed_with_reporter(dir, &|_| {}),
// 一行的事; 留一个没人走的公开包装只会让人以为它还在链路上。

/// Tauri setup 使用：立即返回，所有磁盘/网络工作在后台线程完成。
#[cfg(any(
    all(any(target_os = "macos", target_os = "linux"), not(debug_assertions)),
    all(target_os = "windows", not(debug_assertions))
))]
pub fn spawn_hermes_bootstrap(app: tauri::AppHandle, resource_dir: PathBuf) {
    let queued_app = app.clone();
    let queued = HermesBootstrapProgress {
        phase: "queued".to_owned(),
        state: BootstrapProgressState::Queued,
        completed_steps: 0,
        total_steps: 0,
        message: "Hermes 运行环境将在后台准备".to_owned(),
        error: None,
    };
    remember_progress(&queued);
    let _ = queued_app.emit(HERMES_BOOTSTRAP_PROGRESS_EVENT, queued);
    if let Err(error) = std::thread::Builder::new()
        .name("hermes-bootstrap".to_owned())
        .spawn(move || {
            let event_app = app.clone();
            let reporter = move |progress: HermesBootstrapProgress| {
                if let Err(error) = event_app.emit(HERMES_BOOTSTRAP_PROGRESS_EVENT, progress) {
                    log::warn!("发送 Hermes bootstrap 进度失败: {error}");
                }
            };
            if let Err(error) = ensure_hermes_installed_with_reporter(&resource_dir, &reporter) {
                log::warn!("Hermes 后台 bootstrap 失败: {error:#}");
                return;
            }
            // 10/19: 老 hermes 写的开机自启脚本写死了旧解释器 (3.11), 升级后登录就拉起一个
            // 加载不了新环境的网关。每次启动按当前 hermes 重写, 有改动才重启网关。
            #[cfg(all(windows, not(debug_assertions)))]
            super::hermes_gateway_launcher::reconcile_windows_launcher();
            // 12/09: hermes 自己登记的 Python / 依赖环境是老版本留下的 → 挪开登记, 重启时 hermes 按现状
            // 重写 launchd 启动项, 网关回到安装包的 venv (见 hermes_store_guard)。Windows 在上面那步里做。
            #[cfg(all(target_os = "macos", not(debug_assertions)))]
            if super::hermes_store_guard::set_aside_uncommitted_store_python("打开 Companion 时") {
                super::hermes_plugin::restart_hermes_gateway();
            }
        })
    {
        log::warn!("创建 Hermes bootstrap 后台线程失败: {error}");
    }
}

/// 前端监听器可能晚于 Tauri setup 挂载；提供当前快照，避免首个事件丢失后
/// 安装卡片一直不出现。事件仍负责实时更新，这个 command 只补初始状态。
#[tauri::command]
pub fn hermes_bootstrap_status() -> Option<HermesBootstrapProgress> {
    LAST_BOOTSTRAP_PROGRESS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .clone()
}

/// Dashboard 手工重装入口保留原 command 名称与“等待结果”语义，但把阻塞工作
/// 放进 blocking worker，避免占用 Tauri async runtime/UI 线程。
#[tauri::command]
pub async fn reinstall_hermes_agent(app: tauri::AppHandle) -> Result<(), String> {
    use tauri::Manager;
    let resource_dir = app
        .path()
        .resource_dir()
        .map_err(|error| format!("拿不到 resource_dir: {error}"))?;
    let event_app = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let reporter = move |progress: HermesBootstrapProgress| {
            if let Err(error) = event_app.emit(HERMES_BOOTSTRAP_PROGRESS_EVENT, progress) {
                log::warn!("发送 Hermes reinstall 进度失败: {error}");
            }
        };
        ensure_hermes_installed_with_reporter(&resource_dir, &reporter)
            .map_err(|error| format!("装 Hermes 失败: {error:#}"))
    })
    .await
    .map_err(|error| format!("Hermes 安装 worker 异常结束: {error}"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    // 只有测试用到的 —— 放在 mod 内部, 放到文件顶上会让非测试编译报 unused import。
    //
    // ⚠ 这里必须写 crate::commands::, 不能写 super::。文件顶上的 `super` 指的是
    // commands, 但在 mod tests 里面 `super` 指的是 hermes_install 本身, 差一层。
    use crate::commands::hermes_install_artifacts::{
        resolve_runtime_dir_for_home, RUNTIME_ARCHIVES,
    };
    use crate::commands::hermes_install_base::{
        hermes_pinned_commit, COMPLETION_MARKER, INSTALL_METHOD_MARKER, STAGE_READY_MARKER,
    };
    use crate::commands::hermes_install_health::parse_version_file;
    use crate::commands::hermes_install_state::{
        write_json_atomic, write_transaction, CompletionRecord, TransactionRecord,
    };

    fn write_large_file(path: &Path) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, vec![b'x'; 2048]).unwrap();
    }

    fn make_runtime(dir: &Path, archive_count: usize) {
        write_large_file(&dir.join("install.sh"));
        write_large_file(&dir.join("uv"));
        for archive in RUNTIME_ARCHIVES.iter().take(archive_count) {
            write_large_file(&dir.join(archive));
        }
    }

    fn make_executable(path: &Path) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, b"#!/bin/sh\nexit 0\n").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mut permissions = fs::metadata(path).unwrap().permissions();
            permissions.set_mode(0o755);
            fs::set_permissions(path, permissions).unwrap();
        }
    }

    fn make_core_install(paths: &BootstrapPaths) {
        let dir = &paths.install_dir;
        fs::create_dir_all(dir).unwrap();
        fs::write(dir.join("pyproject.toml"), b"[project]\n").unwrap();
        fs::write(
            dir.join(".catfish-hermes-version"),
            format!("{}\n{}\n", hermes_pinned_tag(), hermes_pinned_commit()),
        )
        .unwrap();
        fs::write(dir.join(INSTALL_METHOD_MARKER), b"catfish\n").unwrap();
        fs::write(dir.join("install-stamp.json"), br#"{"schemaVersion":2,"updateMechanism":"external"}"#).unwrap();
        make_executable(&hermes_venv_python(dir));
        make_executable(&hermes_venv_tool(dir, "hermes"));
    }

    #[test]
    fn runtime_selection_prefers_more_complete_external_bundle() {
        let temp = tempfile::tempdir().unwrap();
        let resources = temp.path().join("app-resources");
        let home = temp.path().join("home");
        make_runtime(&resources.join("resources/mac"), 0);
        make_runtime(&home.join(".catfish/runtime"), RUNTIME_ARCHIVES.len());

        let selected = resolve_runtime_dir_for_home(&resources, Some(&home)).unwrap();
        assert_eq!(selected, home.join(".catfish/runtime"));
    }

    #[test]
    fn runtime_selection_keeps_bundle_as_tie_breaker() {
        let temp = tempfile::tempdir().unwrap();
        let resources = temp.path().join("app-resources");
        let home = temp.path().join("home");
        make_runtime(&resources.join("resources/mac"), 2);
        make_runtime(&home.join(".catfish/runtime"), 2);

        let selected = resolve_runtime_dir_for_home(&resources, Some(&home)).unwrap();
        assert_eq!(selected, resources.join("resources/mac"));
    }

    #[test]
    fn only_all_archives_enable_the_complete_bundle_fast_path() {
        let temp = tempfile::tempdir().unwrap();
        let partial_dir = temp.path().join("partial");
        let complete_dir = temp.path().join("complete");
        make_runtime(&partial_dir, RUNTIME_ARCHIVES.len() - 1);
        make_runtime(&complete_dir, RUNTIME_ARCHIVES.len());

        assert!(!RuntimeArtifacts::from_dir(partial_dir).is_complete_bundle());
        assert!(RuntimeArtifacts::from_dir(complete_dir).is_complete_bundle());
    }

    #[test]
    fn pyproject_alone_is_not_a_healthy_install() {
        let temp = tempfile::tempdir().unwrap();
        // BootstrapPaths::new 读 HERMES_HOME (进程全局), 别的测试会临时改它 —— 排队。
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(temp.path().to_path_buf());
        fs::create_dir_all(&paths.install_dir).unwrap();
        fs::write(paths.install_dir.join("pyproject.toml"), b"[project]\n").unwrap();

        let problems = core_health_problems(&paths, true);
        assert!(problems.iter().any(|p| p.contains("Hermes CLI")));
        assert!(problems.iter().any(|p| p.contains(COMPLETION_MARKER)));
    }

    #[test]
    fn completion_marker_is_required_and_validated() {
        let temp = tempfile::tempdir().unwrap();
        // BootstrapPaths::new 读 HERMES_HOME (进程全局), 别的测试会临时改它 —— 排队。
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(temp.path().to_path_buf());
        make_core_install(&paths);
        assert!(core_health_problems(&paths, false).is_empty());
        assert!(!core_health_problems(&paths, true).is_empty());

        write_completion_marker(&paths.install_dir).unwrap();
        assert!(core_health_problems(&paths, true).is_empty());

        let mut marker: CompletionRecord =
            serde_json::from_slice(&fs::read(paths.install_dir.join(COMPLETION_MARKER)).unwrap())
                .unwrap();
        marker.commit = "0".repeat(40);
        write_json_atomic(&paths.install_dir.join(COMPLETION_MARKER), &marker).unwrap();
        assert!(core_health_problems(&paths, true)
            .iter()
            .any(|p| p.contains("完成标记版本无效")));
    }

    #[test]
    fn interrupted_activation_restores_previous_install() {
        let temp = tempfile::tempdir().unwrap();
        // BootstrapPaths::new 读 HERMES_HOME (进程全局), 别的测试会临时改它 —— 排队。
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(temp.path().to_path_buf());
        fs::create_dir_all(&paths.hermes_home).unwrap();
        fs::create_dir_all(&paths.install_dir).unwrap();
        fs::write(paths.install_dir.join("partial"), b"new").unwrap();
        let backup = paths.unique_sibling("backup-test");
        fs::create_dir_all(&backup).unwrap();
        fs::write(backup.join("old"), b"old").unwrap();
        write_transaction(&paths, "installing", None, Some(&backup), false).unwrap();

        assert!(recover_interrupted_transaction(&paths).unwrap().is_none());
        assert!(paths.install_dir.join("old").is_file());
        assert!(!paths.install_dir.join("partial").exists());
        assert!(!paths.transaction_file.exists());
    }

    #[test]
    fn ready_staging_is_reused_after_interruption() {
        let temp = tempfile::tempdir().unwrap();
        // BootstrapPaths::new 读 HERMES_HOME (进程全局), 别的测试会临时改它 —— 排队。
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(temp.path().to_path_buf());
        fs::create_dir_all(&paths.hermes_home).unwrap();
        let stage = paths.unique_sibling("stage-test");
        fs::create_dir_all(&stage).unwrap();
        fs::write(stage.join("pyproject.toml"), b"[project]\n").unwrap();
        fs::write(
            stage.join(".catfish-hermes-version"),
            format!("{}\n", hermes_pinned_commit()),
        )
        .unwrap();
        fs::write(stage.join(STAGE_READY_MARKER), b"offline\n").unwrap();
        write_transaction(&paths, "staged", Some(&stage), None, false).unwrap();

        assert_eq!(
            recover_interrupted_transaction(&paths).unwrap(),
            Some(stage)
        );
    }

    #[test]
    fn interrupted_atomic_switch_restores_old_install_and_reuses_stage() {
        let temp = tempfile::tempdir().unwrap();
        // BootstrapPaths::new 读 HERMES_HOME (进程全局), 别的测试会临时改它 —— 排队。
        let _env = crate::util::test_env::env_lock();
        let paths = BootstrapPaths::new(temp.path().to_path_buf());
        fs::create_dir_all(&paths.hermes_home).unwrap();

        // 模拟 old -> backup 已完成、stage -> final 尚未发生时进程退出。
        let backup = paths.unique_sibling("broken-test");
        fs::create_dir_all(&backup).unwrap();
        fs::write(backup.join("old"), b"old").unwrap();
        let stage = paths.unique_sibling("stage-test");
        fs::create_dir_all(&stage).unwrap();
        fs::write(stage.join("pyproject.toml"), b"[project]\n").unwrap();
        fs::write(
            stage.join(".catfish-hermes-version"),
            format!("{}\n", hermes_pinned_commit()),
        )
        .unwrap();
        fs::write(stage.join(STAGE_READY_MARKER), b"offline\n").unwrap();
        write_transaction(&paths, "activating", Some(&stage), Some(&backup), true).unwrap();

        assert_eq!(
            recover_interrupted_transaction(&paths).unwrap(),
            Some(stage.clone())
        );
        assert!(paths.install_dir.join("old").is_file());
        assert!(stage.is_dir());
        let transaction: TransactionRecord =
            serde_json::from_slice(&fs::read(&paths.transaction_file).unwrap()).unwrap();
        assert_eq!(transaction.phase, "staged");
    }

    #[test]
    fn commit_pin_and_version_parser_are_strict() {
        let commit = hermes_pinned_commit();
        assert_eq!(commit.len(), 40);
        assert!(commit.chars().all(|ch| ch.is_ascii_hexdigit()));
        assert!(hermes_pinned_tag().starts_with('v'));
        let text = format!("{}\n{}\n", hermes_pinned_tag(), commit);
        assert_eq!(parse_version_file(&text).as_deref(), Some(commit));
        assert!(parse_version_file("3ef6bbd\n").is_none());
        assert!(parse_version_file(&"z".repeat(40)).is_none());
    }
}
