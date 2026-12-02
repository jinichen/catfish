//! 关掉鲶鱼用不到、又会在日志里刷警告的上游通道插件 (12/02)。
//!
//! hermes 核心自带 photon (iMessage) 通道插件。没装 Node 的机器上, 网关每次重新扫描专家机器人
//! 的配置都会调一遍它的依赖检查, 每次打一条
//! `photon: node binary not found on PATH, in the pm store, or via PHOTON_NODE_BIN` 警告。
//! 上游别的通道检查失败只打 DEBUG, 就它打 WARNING; 鲶鱼不支持 iMessage, 这条警告只会误导排查。
//!
//! 做法: 在 `config.yaml` 的 `plugins.disabled` 里加 `photon-platform` (manifest 名),
//! 网关就不加载这个插件, 也就不会去检查它。实测加 `photon` 不管用, 必须是 manifest 名或 `platforms/photon`。
//! 员工自己配过 photon (`.env` 里有 `PHOTON_PROJECT_ID`) 或在 `plugins.enabled` 里点名开过的, 不动。
//! 主 home 和专家机器人 profile 的 config.yaml 都处理。返回有没有改 (调用方据此重启一次 hermes)。

use std::fs;
use std::path::Path;

use anyhow::{Context, Result};
use serde_yaml::Value as YamlValue;

use super::hermes_plugin::hermes_home;

/// (manifest 名, 判断员工配过的 .env 键, 另一个能认的名字)
const UNUSED_PLATFORM_PLUGINS: &[(&str, &str, &str)] =
    &[("photon-platform", "PHOTON_PROJECT_ID", "platforms/photon")];

pub fn disable_unused_platform_plugins() -> bool {
    let Some(home) = hermes_home() else {
        return false;
    };
    let mut homes = vec![home.clone()];
    if let Ok(entries) = fs::read_dir(home.join("profiles")) {
        homes.extend(entries.filter_map(Result::ok).map(|e| e.path()).filter(|p| p.join("config.yaml").is_file()));
    }
    let mut changed = false;
    for h in homes {
        for (name, env_key, alias) in UNUSED_PLATFORM_PLUGINS {
            if env_has_key(&h.join(".env"), env_key) {
                continue;
            }
            match ensure_plugin_disabled_at(&h.join("config.yaml"), name, alias) {
                Ok(true) => {
                    log::info!("[platforms] {} plugins.disabled += {name} (鲶鱼不用, 免得刷警告)", h.display());
                    changed = true;
                }
                Ok(false) => {}
                Err(e) => log::warn!("[platforms] 改 {} 失败 ({e:#}), {name} 还会刷警告", h.display()),
            }
        }
    }
    changed
}

fn env_has_key(env: &Path, key: &str) -> bool {
    let Ok(raw) = fs::read_to_string(env) else {
        return false;
    };
    raw.lines().any(|l| {
        let l = l.trim_start().trim_start_matches("export ").trim_start();
        l.strip_prefix(key).is_some_and(|rest| {
            rest.trim_start().strip_prefix('=').is_some_and(|v| !v.trim().trim_matches(['"', '\'']).is_empty())
        })
    })
}

/// 把 `name` 加进 `plugins.disabled`。已经在 (含别名)、或员工在 `plugins.enabled` 里点名开了, 不动。
pub(super) fn ensure_plugin_disabled_at(path: &Path, name: &str, alias: &str) -> Result<bool> {
    if !path.exists() {
        return Ok(false); // 没有配置的 home 不新建
    }
    let raw = fs::read_to_string(path).with_context(|| format!("读 {} 失败", path.display()))?;
    let mut root: YamlValue =
        serde_yaml::from_str(&raw).with_context(|| format!("{} 不是合法 yaml, 不动", path.display()))?;
    let names = [YamlValue::from(name), YamlValue::from(alias)];
    let listed = |key: &str| {
        root.get("plugins")
            .and_then(|p| p.get(key))
            .and_then(|v| v.as_sequence())
            .is_some_and(|l| l.iter().any(|v| names.contains(v)))
    };
    if listed("disabled") || listed("enabled") {
        return Ok(false);
    }
    let root_map = root.as_mapping_mut().context("config.yaml 根不是 mapping")?;
    let plugins = root_map
        .entry(YamlValue::from("plugins"))
        .or_insert(YamlValue::Mapping(Default::default()));
    let Some(plugins) = plugins.as_mapping_mut() else {
        anyhow::bail!("config.yaml 的 plugins 不是 mapping, 不动");
    };
    let disabled = plugins
        .entry(YamlValue::from("disabled"))
        .or_insert(YamlValue::Sequence(Vec::new()));
    if disabled.is_null() {
        *disabled = YamlValue::Sequence(Vec::new());
    }
    let Some(list) = disabled.as_sequence_mut() else {
        anyhow::bail!("config.yaml 的 plugins.disabled 不是列表, 不动");
    };
    list.push(YamlValue::from(name));
    fs::write(path, serde_yaml::to_string(&root)?).with_context(|| format!("写 {} 失败", path.display()))?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    const N: &str = "photon-platform";
    const A: &str = "platforms/photon";

    #[test]
    fn 加进_disabled_保留原有_第二次不动() {
        let tmp = TempDir::new().unwrap();
        let cfg = tmp.path().join("config.yaml");
        fs::write(&cfg, "model: x\nplugins:\n  enabled:\n    - weixin\n  disabled: []\n  load_timeout_seconds: 90\n").unwrap();
        assert!(ensure_plugin_disabled_at(&cfg, N, A).unwrap());
        let v: YamlValue = serde_yaml::from_str(&fs::read_to_string(&cfg).unwrap()).unwrap();
        assert_eq!(v["plugins"]["disabled"][0].as_str(), Some(N));
        assert_eq!(v["plugins"]["enabled"][0].as_str(), Some("weixin"));
        assert_eq!(v["plugins"]["load_timeout_seconds"].as_i64(), Some(90));
        assert_eq!(v["model"].as_str(), Some("x"));
        assert!(!ensure_plugin_disabled_at(&cfg, N, A).unwrap(), "已经关了还报改了 → 每次启动白重启 hermes");
    }

    #[test]
    fn 员工点名开过的不关() {
        let tmp = TempDir::new().unwrap();
        let cfg = tmp.path().join("config.yaml");
        fs::write(&cfg, "plugins:\n  enabled:\n    - platforms/photon\n").unwrap();
        assert!(!ensure_plugin_disabled_at(&cfg, N, A).unwrap());
    }

    #[test]
    fn 没有_plugins_段或_disabled_为空值() {
        let tmp = TempDir::new().unwrap();
        let cfg = tmp.path().join("config.yaml");
        fs::write(&cfg, "model: x\n").unwrap();
        assert!(ensure_plugin_disabled_at(&cfg, N, A).unwrap());
        fs::write(&cfg, "plugins:\n  disabled:\n").unwrap();
        assert!(ensure_plugin_disabled_at(&cfg, N, A).unwrap());
        assert!(fs::read_to_string(&cfg).unwrap().contains(N));
    }

    #[test]
    fn 没有配置文件不新建_坏_yaml_不动() {
        let tmp = TempDir::new().unwrap();
        let cfg = tmp.path().join("config.yaml");
        assert!(!ensure_plugin_disabled_at(&cfg, N, A).unwrap());
        assert!(!cfg.exists());
        fs::write(&cfg, "plugins: [\n").unwrap();
        assert!(ensure_plugin_disabled_at(&cfg, N, A).is_err());
        assert_eq!(fs::read_to_string(&cfg).unwrap(), "plugins: [\n");
    }

    #[test]
    fn env_里配过才算配过() {
        let tmp = TempDir::new().unwrap();
        let env = tmp.path().join(".env");
        assert!(!env_has_key(&env, "PHOTON_PROJECT_ID"));
        fs::write(&env, "PHOTON_PROJECT_ID=\nOTHER=1\n").unwrap();
        assert!(!env_has_key(&env, "PHOTON_PROJECT_ID"), "空值不算配过");
        fs::write(&env, "export PHOTON_PROJECT_ID=\"abc\"\n").unwrap();
        assert!(env_has_key(&env, "PHOTON_PROJECT_ID"));
        fs::write(&env, "PHOTON_PROJECT_IDX=abc\n").unwrap();
        assert!(!env_has_key(&env, "PHOTON_PROJECT_ID"));
    }
}
