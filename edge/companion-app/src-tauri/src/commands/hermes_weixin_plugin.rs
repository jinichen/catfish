//! 微信通道插件 weixin: Companion 启动时自动装 + 启用 (12/02, 适配 hermes v0.23.6)。
//!
//! hermes v0.23.6 把微信 (连同钉钉 / 企业微信 / 飞书 / QQ) 移出了核心, 改成官方插件
//! (NousResearch/hermes-official-plugins `weixin/`)。上游的迁移器会在网关启动时去网上装,
//! 但我们的策略 `security.allow_lazy_installs: false` 不让它装 —— 不随包带上, 升级后微信就断了。
//!
//! 所以把官方插件原样放进仓库 (`edge/hermes-plugins/hermes-weixin/`, 来源与版本见 ORIGIN.md),
//! 烘焙进 Companion, 同步到 `~/.hermes/plugins/weixin/`。目录名必须是 `weixin`: 上游迁移器
//! 看到 `plugins/weixin` 在就不再去装。核心还自带微信的老版本上, 插件的 register() 什么都不做。
//!
//! 机制跟 catfish-policy 完全一样 (`sync_baked_files` / `ensure_named_plugin_enabled_at`):
//! 健康软链不动, 其他情况写烘焙文件; `plugins.enabled` 补上名字, 员工显式 disabled 就尊重;
//! 文件真变了由调用方统一重启一次 hermes。专家机器人 profile 里已有的副本一起刷新。

use super::hermes_plugin::{
    config_yaml_path, ensure_named_plugin_enabled_at, hermes_home, sync_baked_files,
};

const WEIXIN_PLUGIN_NAME: &str = "weixin";

/// 官方插件的运行文件 + 许可证。升级插件时整目录替换, 新增 .py / .yaml 要加到这里,
/// 守护测试 `baked_覆盖仓库里所有运行文件` 会拦。
const WEIXIN_BAKED_FILES: &[(&str, &str)] = &[
    ("__init__.py", include_str!("../../../../hermes-plugins/hermes-weixin/__init__.py")),
    ("_i18n.py", include_str!("../../../../hermes-plugins/hermes-weixin/_i18n.py")),
    ("adapter.py", include_str!("../../../../hermes-plugins/hermes-weixin/adapter.py")),
    ("gateway_env.py", include_str!("../../../../hermes-plugins/hermes-weixin/gateway_env.py")),
    ("plugin.yaml", include_str!("../../../../hermes-plugins/hermes-weixin/plugin.yaml")),
    ("LICENSE", include_str!("../../../../hermes-plugins/hermes-weixin/LICENSE")),
];

/// 同步文件 + 启用。返回插件文件有没有真的变 (调用方据此决定重启 hermes)。
/// 失败只 warn, 不挂 Companion 启动。
pub fn bootstrap_weixin_plugin() -> bool {
    let Some(home) = hermes_home() else {
        return false;
    };
    let changed = match sync_baked_files(&home.join("plugins").join(WEIXIN_PLUGIN_NAME), WEIXIN_BAKED_FILES) {
        Ok(c) => c,
        Err(e) => {
            log::warn!("[weixin] 同步微信插件失败 ({e:#}), 微信通道可能用不了");
            return false;
        }
    };
    let changed = changed
        | super::hermes_profile_plugins::sync_profile_copies(WEIXIN_PLUGIN_NAME, WEIXIN_BAKED_FILES);
    if let Some(cfg) = config_yaml_path() {
        match ensure_named_plugin_enabled_at(&cfg, WEIXIN_PLUGIN_NAME) {
            Ok(true) => log::info!("[weixin] config.yaml plugins.enabled += {WEIXIN_PLUGIN_NAME}"),
            Ok(false) => {}
            Err(e) => log::warn!("[weixin] config.yaml 改写失败 ({e:#}), 微信插件可能不生效"),
        }
    }
    changed
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use tempfile::TempDir;

    #[test]
    fn baked_覆盖仓库里所有运行文件() {
        let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../hermes-plugins/hermes-weixin");
        let entries = fs::read_dir(&dir).expect("仓库里应有 edge/hermes-plugins/hermes-weixin");
        let baked: Vec<&str> = WEIXIN_BAKED_FILES.iter().map(|(n, _)| *n).collect();
        let mut missing: Vec<String> = entries
            .flatten()
            .map(|e| e.file_name().to_string_lossy().to_string())
            .filter(|n| n.ends_with(".py") || n.ends_with(".yaml"))
            .filter(|n| !baked.contains(&n.as_str()))
            .collect();
        missing.sort();
        assert!(missing.is_empty(), "这些文件在仓库里但没进 WEIXIN_BAKED_FILES, 装出去会缺: {missing:?}");
    }

    #[test]
    fn 插件名和目录名是_weixin() {
        // 上游迁移器按 plugins/weixin 目录判断装没装; manifest 名也得是 weixin 才能被 plugins.enabled 认
        let (_, manifest) = WEIXIN_BAKED_FILES.iter().find(|(n, _)| *n == "plugin.yaml").unwrap();
        assert!(manifest.lines().any(|l| l.trim() == "name: weixin"), "plugin.yaml 的 name 不是 weixin");
        assert_eq!(WEIXIN_PLUGIN_NAME, "weixin");
    }

    #[test]
    fn 同步后文件齐全_第二次不算变() {
        let tmp = TempDir::new().unwrap();
        let p = tmp.path().join("plugins").join(WEIXIN_PLUGIN_NAME);
        assert!(sync_baked_files(&p, WEIXIN_BAKED_FILES).unwrap());
        for (name, content) in WEIXIN_BAKED_FILES {
            assert!(!content.is_empty(), "{name} 烘焙内容空");
            assert_eq!(fs::read_to_string(p.join(name)).unwrap(), *content);
        }
        assert!(!sync_baked_files(&p, WEIXIN_BAKED_FILES).unwrap(), "内容一致却报变了 → 每次启动白重启 hermes");
    }

    #[test]
    fn 启用时保留已有插件_尊重_disabled() {
        let tmp = TempDir::new().unwrap();
        let cfg = tmp.path().join("config.yaml");
        fs::write(&cfg, "plugins:\n  enabled:\n    - catfish-xcatfish-user\n    - catfish-policy\n").unwrap();
        assert!(ensure_named_plugin_enabled_at(&cfg, WEIXIN_PLUGIN_NAME).unwrap());
        let raw = fs::read_to_string(&cfg).unwrap();
        assert!(raw.contains("catfish-xcatfish-user") && raw.contains("catfish-policy") && raw.contains("- weixin"), "{raw}");
        assert!(!ensure_named_plugin_enabled_at(&cfg, WEIXIN_PLUGIN_NAME).unwrap());

        fs::write(&cfg, "plugins:\n  enabled: []\n  disabled:\n    - weixin\n").unwrap();
        assert!(!ensure_named_plugin_enabled_at(&cfg, WEIXIN_PLUGIN_NAME).unwrap(), "员工关掉的不能强开");
    }
}
