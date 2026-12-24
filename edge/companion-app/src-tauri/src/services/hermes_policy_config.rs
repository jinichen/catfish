//! 10/14 hermes v0.22: Companion 启动时给 hermes config.yaml 补 / 改几项鲶鱼的规定配置。
//!
//! v0.22 换了一批默认值, 不管的话员工机上会出事 (docs/HERMES-022-UPGRADE-ASSESSMENT.md「B」):
//!
//! | key | v0.22 默认 | 鲶鱼 | 为什么 |
//! |---|---|---|---|
//! | `sessions.auto_prune` | true | **false** | 90 天前的会话被删, 不认 Companion 的软删标记和任务关联 (实测留孤儿行) |
//! | `auth.adopt_external_logins` | true | **false** | 会去接管本机别的工具的登录 (Codex / Claude 等), 不该替员工做 |
//! | `security.allow_lazy_installs` | true | **false** | 用到某功能时现场 pip 装包 —— 离线机装不上还卡着, 也绕过了打包时锁的版本 |
//! | `nous.guest` | true | **false** | 没登录 Nous 也去试它的免费通道, 启动时一串 "Nous client unavailable" |
//! | `tools.connectors.enabled` | true | **false** + `agent.disabled_toolsets` 加 `connections` | 第三方连接器 (把数据接到外部 SaaS), 员工机不开放 |
//! | `plugins.entries.<鲶鱼插件>` | 未授权 | `granted_capabilities: [tools.override]` | 两个插件都替换内置 memory 工具, v0.22 起没授权就被拒, 记忆路由整个失效 |
//! | `agent.max_turns` | 不设 = **不限** | 90 (没配才补) | 一轮对话里模型最多连调多少次工具; 不限会把一个卡住的任务跑到天荒地老 |
//! | `approvals.mode` | smart | smart (没配才补, 写明) | 10/14 定: AI 先判断, 拿不准再问员工 |
//! | `approvals.smart_policy` | 空 | 公司规则 (空才补) | 给判断审批的 AI 的规则, 10/14 林舟确认的措辞 |
//! | `approvals.timeout` | 300 秒 | 1800 (没配才补) | 10/26 林舟定: 等员工批准 30 分钟。5 分钟开个会回来就作废, 只能从头重做 |
//! | `webapp.enabled` (v0.23) | false | **false** | 网关把桌面工作台开成网页 (可以开到局域网 / 公网), 员工机不开放 |
//! | `plugins.auto_apply` (v0.23) | false | **false** | 插件自动更新; 鲶鱼插件由 Companion 发版, 不让 hermes 自己换 |
//! | `agent.disabled_toolsets` 加 `browser` (只 v0.23+) | — | 加 | v0.23 删了老 browser_* 工具, 浏览器工具集只剩 `browser_exec` (在本机跑任意 Python, 等于开了 shell); 鲶鱼用自己的 catfish_browser_*。v0.22 上这个工具集还是老工具, 不动 |
//! | `delegation.gateway_mode` (v0.23) | auto | **inline** | 11/11: 小鲶派帮手 (delegate_task) 时, auto 对 API 会话 (Companion) 走后台: 本轮立刻结束只回「已派出」, 结果写进会话不叫醒模型 —— 员工再说一句才看得到; 帮手要删文件的审批请求也发不到员工 (待审批列表里没有), 干等到超时。inline = 帮手并行干完、本轮汇总回答, 审批照常弹 (临时网关实测) |
//! | `delegation.subagent_auto_approve` | false | **false** | 帮手碰到要审批的命令不许自动放行 (写明, 防有人改开) |
//! | `delegation.max_concurrent_children` | 10 | 3 (没配才补) | 同时最多几个帮手。10 个会一下打 10 路请求给中央模型, 费用和排队都扛不住 |
//! | `delegation.max_iterations` | v1.0 起不设 = **不限** (老默认 250) | 90 (没配或还是老默认 250 才补) | 12/08 hermes v1.0: 一个帮手最多连调多少次工具。不限会让卡住的帮手一直烧中央模型; 跟 `agent.max_turns` 同一个数 |
//! | `image_gen.provider` / `video_gen.provider` (v0.23) | 未设 (FAL, 要员工自己的海外 key) | **catfish** | 11/17: 小鲶出图 / 出视频走鲶鱼中央 (插件 media_gen.py 注册的供应商), 模型和单价是中央「模型」页的配置 |
//! | `platform_toolsets.<api_server/weixin/cli/cron>` 加 `video_gen` (v0.23) | 视频工具集默认关 | 加 (没配的写成「平台默认 + video_gen」) | 11/17: 不然 video_generate 不出现; 实测这样写只多出 video_gen, 别的工具集一个不少 |
//! | `plugins.load_timeout_seconds` | 10 秒 | 90 (没配才补) | 11/02: 8G 内存的 Windows 上小鲶插件装载要十几秒, 超时后它启动时注册的 memory 工具被 hermes 忽略 —— 重启后第一个对话的「记住」写进了 hermes 自带的记忆 |
//! | `compression.prepare_ahead` (v1.0.3) | **true** (1.0.1 是 false) | false (没配才补) | 12/13 hermes v1.0.3: 快到压缩阈值时后台先写一份摘要备用。鲶鱼的 P61 已经在员工空闲时压, 这条再开等于多一路后台摘要调用 (没用上就白花); 也是没在离线试验台跑到的新路, 先保持 1.0.1 的行为 (docs/HERMES-103-UPGRADE-ASSESSMENT.md) |
//! | `goals.max_turns` (v1.0.4) | **250** (1.0.3 是 20) | 20 (没配才补) | 12/15 hermes v1.0.4: `/goal` 没达成时自动续跑的轮数上限。250 轮等于让一个判不出「已完成」的目标一直烧中央模型; 保持 1.0.3 的 20, 到了自动暂停, 员工 `/goal resume` 再续 (docs/HERMES-104-UPGRADE-ASSESSMENT.md) |
//! | `agent.offline_wait_minutes` (v1.0.8) | **360** (新加) | 0 (没配才补) | 12/21 hermes v1.0.8: 连不上模型的第一跳时, 不报错而是等网络回来 (最多 6 小时) 再接着跑。鲶鱼的第一跳是本机 127.0.0.1 的 Companion 代理, 它连不上只说明 Companion 没开 / 卡了 —— 微信消息和定时任务会干等 6 小时没有回音。0 = 保持 1.0.7 的行为 (重试几轮后报错, 员工能看到) (docs/HERMES-108-UPGRADE-ASSESSMENT.md) |
//! | `cron.proactive` (v1.1.0) | **true** (新加) | false (没配才补) | 12/24 hermes v1.1.0: 系统提示里加一段「员工一提到有时间的事就主动建定时任务」。员工随口说句「下周三出差」就会多出任务或确认卡, 每个任务到点还都要花中央模型的钱; 保持 1.0.8 的行为 —— 员工开口才建 (docs/HERMES-110-UPGRADE-ASSESSMENT.md) |
//!
//! 「强制」的几项每次启动都校正 (有人改回去也改回来) —— 都是安全 / 数据相关, 员工不该自己开;
//! 「没配才补」的尊重已有值 (运维可能有意调过)。config.yaml 不存在 (hermes 没装) → 不凭空造文件。
//! hermes 按进程读配置, 下次 hermes 重启生效。

use anyhow::{Context, Result};
use serde_yaml::{Mapping, Value as YamlValue};
use std::fs;
use std::path::{Path, PathBuf};

/// 给 smart 审批判断用的公司规则 (10/14 林舟确认)。
pub const SMART_POLICY: &str = "读取本机文件、查询数据、生成报表的脚本可以批准; \
删除或覆盖文件、向外部地址发送数据、安装软件、修改系统配置、操作邮件 / 微信发送的, 一律 ESCALATE";

pub const MAX_TURNS: u64 = 90;

/// 每个插件装载 (import + register) 最多等多久 (秒)。hermes 默认 10, 慢机器上小鲶插件不够用。
pub const PLUGIN_LOAD_TIMEOUT_S: u64 = 90;

/// 等员工批准多久 (秒)。hermes 自己的默认是 300, 没配时按 300 算 (见 [`approval_timeout_s`])。
pub const APPROVAL_TIMEOUT_S: u64 = 1800;
const HERMES_DEFAULT_APPROVAL_TIMEOUT_S: u64 = 300;

/// 替换内置 memory 工具的两个鲶鱼插件。
const TOOL_OVERRIDE_PLUGINS: [&str; 2] = ["catfish-xcatfish-user", "catfish-memory"];
const TOOL_OVERRIDE_CAPABILITY: &str = "tools.override";

/// 强制的布尔项: (路径, 值)
const ENFORCED: [(&[&str], bool); 9] = [
    (&["sessions", "auto_prune"], false),
    (&["auth", "adopt_external_logins"], false),
    (&["security", "allow_lazy_installs"], false),
    (&["nous", "guest"], false),
    (&["tools", "connectors", "enabled"], false),
    (&["webapp", "enabled"], false),
    (&["plugins", "auto_apply"], false),
    (&["delegation", "subagent_auto_approve"], false),
    // 12/21: shell 钩子一键放行 —— 开了以后 config.yaml 里任何 hooks 条目都不经登记直接跑, 绕过审批
    (&["hooks_auto_accept"], false),
];

/// 出图 / 出视频的供应商名 (hermes 插件 catfish-xcatfish-user/media_gen.py 注册的)。
pub const MEDIA_GEN_PROVIDER: &str = "catfish";
/// 要打开视频工具集的平台 → 它的默认工具集 (hermes_cli/platforms.py)。Companion 对话 / 微信 / 命令行 / 定时任务。
const VIDEO_GEN_PLATFORMS: [(&str, &str); 4] = [
    ("api_server", "hermes-api-server"),
    ("weixin", "hermes-weixin"),
    ("cli", "hermes-cli"),
    ("cron", "hermes-cron"),
];

/// 给某个平台打开一个默认关着的工具集。
/// 没配过 (或配成 null) → 写成 `[平台默认工具集, toolset]`: hermes 对这种「组合 + 显式」的列表照常展开组合、
/// 只多加显式那个 (v0.23.2 实测四个平台都只多 video_gen); 配过列表 → 没有就追加; 配成别的 (字符串等) 不动。
fn ensure_platform_toolset(root: &mut Mapping, platform: &str, composite: &str, toolset: &str) -> bool {
    let sec = section(root, &["platform_toolsets"]);
    let key = YamlValue::from(platform);
    match sec.get_mut(&key) {
        None | Some(YamlValue::Null) => {
            sec.insert(key, YamlValue::Sequence(vec![YamlValue::from(composite), YamlValue::from(toolset)]));
            true
        }
        Some(YamlValue::Sequence(seq)) => {
            if seq.iter().any(|v| v.as_str() == Some(toolset)) {
                false
            } else {
                seq.push(YamlValue::from(toolset));
                true
            }
        }
        Some(_) => false,
    }
}

/// 小鲶派帮手时等帮手干完、本轮回答 (见文件头表格 `delegation.gateway_mode`)。
pub const DELEGATION_GATEWAY_MODE: &str = "inline";
/// 同时最多几个帮手。
pub const DELEGATION_MAX_CHILDREN: u64 = 3;
/// 帮手单个最多连调工具次数; hermes 老默认 250 视同没配 (v1.0 迁移会删掉它变成不限)。
pub const DELEGATION_MAX_ITERATIONS: u64 = MAX_TURNS;
const HERMES_OLD_DELEGATION_MAX_ITERATIONS: u64 = 250;
/// `/goal` 自动续跑的轮数上限 (hermes ≤1.0.3 的默认; 1.0.4 起上游默认 250)。
pub const GOALS_MAX_TURNS: u64 = 20;
/// 连不上模型第一跳时等网络回来的分钟数 (hermes v1.0.8 新加, 上游默认 360); 0 = 不等, 重试几轮后报错。
pub const OFFLINE_WAIT_MINUTES: u64 = 0;

fn yaml_path() -> Result<PathBuf> {
    if let Ok(home) = std::env::var("HERMES_HOME") {
        return Ok(PathBuf::from(home).join("config.yaml"));
    }
    let home = crate::util::paths::home_env().context("找不到 HOME / USERPROFILE 环境变量")?;
    Ok(crate::services::catfish_paths::hermes_home_for(&PathBuf::from(home)).join("config.yaml"))
}

/// 沿路径取 (没有就建) 子 mapping; 中间有非 mapping 的值 (写坏了) 换成 mapping。
fn section<'a>(root: &'a mut Mapping, path: &[&str]) -> &'a mut Mapping {
    let mut node = root;
    for key in path {
        let entry = node
            .entry(YamlValue::from(*key))
            .or_insert_with(|| YamlValue::Mapping(Mapping::new()));
        if !entry.is_mapping() {
            *entry = YamlValue::Mapping(Mapping::new());
        }
        node = entry.as_mapping_mut().expect("刚确保是 mapping");
    }
    node
}

/// 设 `path` = value; 返回是否改了。
fn set_if_different(root: &mut Mapping, path: &[&str], value: YamlValue) -> bool {
    let (last, parents) = path.split_last().expect("路径非空");
    let sec = section(root, parents);
    let key = YamlValue::from(*last);
    if sec.get(&key) == Some(&value) {
        return false;
    }
    sec.insert(key, value);
    true
}

/// 没配 (或值为空) 才设; 返回是否改了。
fn set_if_missing(root: &mut Mapping, path: &[&str], value: YamlValue) -> bool {
    let (last, parents) = path.split_last().expect("路径非空");
    let sec = section(root, parents);
    let key = YamlValue::from(*last);
    let empty = match sec.get(&key) {
        None | Some(YamlValue::Null) => true,
        Some(YamlValue::String(s)) => s.trim().is_empty(),
        _ => false,
    };
    if !empty {
        return false;
    }
    sec.insert(key, value);
    true
}

/// 列表里没有就追加 (原来不是列表就换成列表); 返回是否改了。
fn ensure_in_list(root: &mut Mapping, path: &[&str], item: &str) -> bool {
    let (last, parents) = path.split_last().expect("路径非空");
    let sec = section(root, parents);
    let key = YamlValue::from(*last);
    let list = sec.entry(key).or_insert_with(|| YamlValue::Sequence(Vec::new()));
    if !list.is_sequence() {
        *list = YamlValue::Sequence(Vec::new());
    }
    let seq = list.as_sequence_mut().expect("刚确保是列表");
    if seq.iter().any(|v| v.as_str() == Some(item)) {
        return false;
    }
    seq.push(YamlValue::from(item));
    true
}

/// 把规定配置落到 config.yaml。返回改了哪些 key (空 = 没改)。
pub fn ensure_at(path: &Path) -> Result<Vec<String>> {
    ensure_with_home(path, path.parent().unwrap_or(Path::new(".")))
}

/// 专家 Bot 的 profile (`<hermes home>/profiles/<id>/config.yaml`) 也要同一套规定配置 (11/11)。
///
/// 原来只给主配置写, profile 是建的时候从主配置克隆一次, 之后只同步模型和凭据 —— 后来加的规定项
/// (今天的派帮手三项、v0.23 关掉的浏览器工具集 ...) 到不了专家 Bot。hermes 版本看主目录, 不看 profile 目录。
pub fn ensure_profile(profile_config: &Path, hermes_home: &Path) -> Result<Vec<String>> {
    ensure_with_home(profile_config, hermes_home)
}

/// 启动时给已有的每个 profile 补一遍 (没有 profiles 目录 = 没建过专家 Bot, 什么都不做)。
pub fn ensure_profiles() -> Vec<(String, Result<Vec<String>>)> {
    let Ok(main) = yaml_path() else { return Vec::new() };
    let Some(home) = main.parent() else { return Vec::new() };
    let Ok(dirs) = fs::read_dir(home.join("profiles")) else { return Vec::new() };
    let mut out = Vec::new();
    for entry in dirs.flatten() {
        let cfg = entry.path().join("config.yaml");
        if cfg.is_file() {
            out.push((entry.file_name().to_string_lossy().into_owned(), ensure_profile(&cfg, home)));
        }
    }
    out
}

fn ensure_with_home(path: &Path, version_home: &Path) -> Result<Vec<String>> {
    if !path.exists() {
        return Ok(Vec::new());
    }
    let raw = fs::read_to_string(path).with_context(|| format!("读 {}", path.display()))?;
    let mut root: YamlValue = if raw.trim().is_empty() {
        YamlValue::Mapping(Mapping::new())
    } else {
        // 解析失败不要覆盖 —— 那是 hermes 自己也读不了的文件, 写回去只会丢东西
        serde_yaml::from_str(&raw).with_context(|| format!("{} 不是合法 YAML", path.display()))?
    };
    let map = root.as_mapping_mut().context("config.yaml 顶层不是 mapping")?;
    let mut changed = Vec::new();

    for (keys, value) in ENFORCED {
        if set_if_different(map, keys, YamlValue::from(value)) {
            changed.push(keys.join("."));
        }
    }
    if ensure_in_list(map, &["agent", "disabled_toolsets"], "connections") {
        changed.push("agent.disabled_toolsets+connections".into());
    }
    let v023 = crate::services::hermes_gateway_route::hermes_home_is_v023(version_home);
    if v023 && ensure_in_list(map, &["agent", "disabled_toolsets"], "browser") {
        changed.push("agent.disabled_toolsets+browser".into());
    }
    // 11/17 出图 / 出视频走鲶鱼中央 (供应商接口和视频工具集 v0.23 才有)
    if v023 {
        for key in ["image_gen", "video_gen"] {
            if set_if_different(map, &[key, "provider"], YamlValue::from(MEDIA_GEN_PROVIDER)) {
                changed.push(format!("{key}.provider"));
            }
        }
        for (platform, composite) in VIDEO_GEN_PLATFORMS {
            if ensure_platform_toolset(map, platform, composite, "video_gen") {
                changed.push(format!("platform_toolsets.{platform}+video_gen"));
            }
        }
    }
    for plugin in TOOL_OVERRIDE_PLUGINS {
        let base = ["plugins", "entries", plugin];
        if ensure_in_list(map, &[base[0], base[1], base[2], "granted_capabilities"], TOOL_OVERRIDE_CAPABILITY) {
            changed.push(format!("plugins.entries.{plugin}.granted_capabilities"));
        }
        // v0.22 自己记授权时也同时写这个旧键 (plugin_capabilities.record_consent), 跟它一致
        if set_if_different(map, &[base[0], base[1], base[2], "allow_tool_override"], YamlValue::from(true)) {
            changed.push(format!("plugins.entries.{plugin}.allow_tool_override"));
        }
    }
    if set_if_missing(map, &["agent", "max_turns"], YamlValue::from(MAX_TURNS)) {
        changed.push("agent.max_turns".into());
    }
    if set_if_missing(map, &["approvals", "mode"], YamlValue::from("smart")) {
        changed.push("approvals.mode".into());
    }
    if set_if_missing(map, &["approvals", "smart_policy"], YamlValue::from(SMART_POLICY)) {
        changed.push("approvals.smart_policy".into());
    }
    if set_if_missing(map, &["approvals", "timeout"], YamlValue::from(APPROVAL_TIMEOUT_S)) {
        changed.push("approvals.timeout".into());
    }
    if set_if_missing(map, &["plugins", "load_timeout_seconds"], YamlValue::from(PLUGIN_LOAD_TIMEOUT_S)) {
        changed.push("plugins.load_timeout_seconds".into());
    }
    if set_if_missing(map, &["compression", "prepare_ahead"], YamlValue::from(false)) {
        changed.push("compression.prepare_ahead".into());
    }
    if set_if_missing(map, &["goals", "max_turns"], YamlValue::from(GOALS_MAX_TURNS)) {
        changed.push("goals.max_turns".into());
    }
    if set_if_missing(map, &["agent", "offline_wait_minutes"], YamlValue::from(OFFLINE_WAIT_MINUTES)) {
        changed.push("agent.offline_wait_minutes".into());
    }
    if set_if_missing(map, &["cron", "proactive"], YamlValue::from(false)) {
        changed.push("cron.proactive".into());
    }
    if set_if_different(map, &["delegation", "gateway_mode"], YamlValue::from(DELEGATION_GATEWAY_MODE)) {
        changed.push("delegation.gateway_mode".into());
    }
    if set_if_missing(map, &["delegation", "max_concurrent_children"], YamlValue::from(DELEGATION_MAX_CHILDREN)) {
        changed.push("delegation.max_concurrent_children".into());
    }
    let old_default = YamlValue::from(HERMES_OLD_DELEGATION_MAX_ITERATIONS);
    let is_old_default = map
        .get("delegation")
        .and_then(|d| d.get("max_iterations"))
        .is_some_and(|v| v == &old_default);
    let iter_value = YamlValue::from(DELEGATION_MAX_ITERATIONS);
    if (is_old_default && set_if_different(map, &["delegation", "max_iterations"], iter_value.clone()))
        || set_if_missing(map, &["delegation", "max_iterations"], iter_value)
    {
        changed.push("delegation.max_iterations".into());
    }

    if changed.is_empty() {
        return Ok(changed);
    }
    let out = serde_yaml::to_string(&root).context("序列化 config.yaml 失败")?;
    let tmp = path.with_extension("yaml.policy.tmp");
    fs::write(&tmp, out).with_context(|| format!("写 {}", tmp.display()))?;
    fs::rename(&tmp, path).with_context(|| format!("rename → {}", path.display()))?;
    Ok(changed)
}

/// 生产入口 (lib.rs setup 用)。
pub fn ensure() -> Result<Vec<String>> {
    ensure_at(&yaml_path()?)
}

/// hermes 实际等员工批准多久 (秒) —— 界面倒计时 / 超时提示跟它对齐。
/// 跟 hermes 读法一致 (tools/approval_context.py _get_approval_timeout): 读 `approvals.timeout`,
/// 没配 / 不是整数按 hermes 默认 300。hermes 的批准事件里不带这个数, 只能读配置。
pub fn approval_timeout_at(path: &Path) -> u64 {
    let Ok(raw) = fs::read_to_string(path) else {
        return HERMES_DEFAULT_APPROVAL_TIMEOUT_S;
    };
    let Ok(root) = serde_yaml::from_str::<YamlValue>(&raw) else {
        return HERMES_DEFAULT_APPROVAL_TIMEOUT_S;
    };
    match &root["approvals"]["timeout"] {
        YamlValue::Number(n) => n.as_u64().filter(|v| *v > 0).unwrap_or(HERMES_DEFAULT_APPROVAL_TIMEOUT_S),
        YamlValue::String(s) => s.trim().parse().ok().filter(|v| *v > 0).unwrap_or(HERMES_DEFAULT_APPROVAL_TIMEOUT_S),
        _ => HERMES_DEFAULT_APPROVAL_TIMEOUT_S,
    }
}

pub fn approval_timeout_s() -> u64 {
    yaml_path().map(|p| approval_timeout_at(&p)).unwrap_or(HERMES_DEFAULT_APPROVAL_TIMEOUT_S)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    fn cfg(tmp: &TempDir, body: &str) -> PathBuf {
        let p = tmp.path().join("config.yaml");
        fs::write(&p, body).unwrap();
        p
    }

    fn root(p: &Path) -> YamlValue {
        serde_yaml::from_str(&fs::read_to_string(p).unwrap()).unwrap()
    }

    #[test]
    fn expert_bot_profiles_get_the_same_policy() {
        let tmp = TempDir::new().unwrap();
        let profile = tmp.path().join("profiles").join("expert-1");
        fs::create_dir_all(&profile).unwrap();
        let cfg_path = profile.join("config.yaml");
        fs::write(&cfg_path, "model:\n  provider: custom\ndelegation:\n  gateway_mode: auto\n").unwrap();
        let changed = ensure_profile(&cfg_path, tmp.path()).unwrap();
        assert!(changed.contains(&"delegation.gateway_mode".to_string()), "{changed:?}");
        let r = root(&cfg_path);
        assert_eq!(r["delegation"]["gateway_mode"].as_str(), Some("inline"));
        assert_eq!(r["sessions"]["auto_prune"].as_bool(), Some(false));
        assert_eq!(r["model"]["provider"].as_str(), Some("custom"), "profile 自己的模型配置不动");
    }

    #[test]
    fn goals_max_turns_stays_20_unless_operator_set() {
        let tmp = tempfile::tempdir().unwrap();
        let p1 = cfg(&tmp, "model:\n  default: x\n");
        assert!(ensure_at(&p1).unwrap().contains(&"goals.max_turns".to_string()));
        assert_eq!(root(&p1)["goals"]["max_turns"].as_u64(), Some(20));
        assert!(!ensure_at(&p1).unwrap().contains(&"goals.max_turns".to_string()));
        let p2 = cfg(&tmp, "goals:\n  max_turns: 250\n");
        assert!(!ensure_at(&p2).unwrap().contains(&"goals.max_turns".to_string()));
        assert_eq!(root(&p2)["goals"]["max_turns"].as_u64(), Some(250));
    }

    #[test]
    fn compression_prepare_ahead_off_unless_operator_set() {
        let tmp = tempfile::tempdir().unwrap();
        let p1 = cfg(&tmp, "model:\n  default: x\n");
        assert!(ensure_at(&p1).unwrap().contains(&"compression.prepare_ahead".to_string()));
        assert_eq!(root(&p1)["compression"]["prepare_ahead"].as_bool(), Some(false));
        let p2 = cfg(&tmp, "compression:\n  prepare_ahead: true\n");
        assert!(!ensure_at(&p2).unwrap().contains(&"compression.prepare_ahead".to_string()));
        assert_eq!(root(&p2)["compression"]["prepare_ahead"].as_bool(), Some(true));
    }

    #[test]
    fn delegation_max_iterations_capped_but_operator_value_kept() {
        let tmp = TempDir::new().unwrap();
        // 没配 (hermes v1.0 = 不限) → 90
        let p1 = cfg(&tmp, "model:\n  provider: custom\n");
        assert!(ensure_at(&p1).unwrap().contains(&"delegation.max_iterations".to_string()));
        assert_eq!(root(&p1)["delegation"]["max_iterations"].as_u64(), Some(90));
        // 第二次启动不再改
        assert!(!ensure_at(&p1).unwrap().contains(&"delegation.max_iterations".to_string()));
        // hermes 老默认 250 视同没配 → 90 (不然 v1.0 迁移把它删掉变不限)
        let p2 = cfg(&tmp, "delegation:\n  max_iterations: 250\n");
        assert!(ensure_at(&p2).unwrap().contains(&"delegation.max_iterations".to_string()));
        assert_eq!(root(&p2)["delegation"]["max_iterations"].as_u64(), Some(90));
        // 运维自己调过的数不动
        let p3 = cfg(&tmp, "delegation:\n  max_iterations: 40\n");
        assert!(!ensure_at(&p3).unwrap().contains(&"delegation.max_iterations".to_string()));
        assert_eq!(root(&p3)["delegation"]["max_iterations"].as_u64(), Some(40));
    }

    #[test]
    fn missing_file_is_left_alone() {
        let tmp = TempDir::new().unwrap();
        let p = tmp.path().join("config.yaml");
        assert!(ensure_at(&p).unwrap().is_empty());
        assert!(!p.exists());
    }

    #[test]
    fn writes_everything_on_a_fresh_config_and_keeps_other_keys() {
        let tmp = TempDir::new().unwrap();
        let p = cfg(&tmp, "model:\n  provider: custom\n  base_url: http://127.0.0.1:8999/v1\ndisplay:\n  language: zh\n");
        let changed = ensure_at(&p).unwrap();
        assert!(changed.contains(&"sessions.auto_prune".to_string()), "{changed:?}");
        let r = root(&p);
        assert_eq!(r["sessions"]["auto_prune"].as_bool(), Some(false));
        assert_eq!(r["auth"]["adopt_external_logins"].as_bool(), Some(false));
        assert_eq!(r["security"]["allow_lazy_installs"].as_bool(), Some(false));
        assert_eq!(r["nous"]["guest"].as_bool(), Some(false));
        assert_eq!(r["tools"]["connectors"]["enabled"].as_bool(), Some(false));
        assert_eq!(r["webapp"]["enabled"].as_bool(), Some(false));
        assert_eq!(r["plugins"]["auto_apply"].as_bool(), Some(false));
        assert_eq!(r["agent"]["disabled_toolsets"][0].as_str(), Some("connections"));
        assert_eq!(r["agent"]["disabled_toolsets"].as_sequence().unwrap().len(), 1, "v0.22: 不关 browser 工具集");
        assert_eq!(r["agent"]["max_turns"].as_u64(), Some(90));
        assert_eq!(r["approvals"]["mode"].as_str(), Some("smart"));
        assert!(r["approvals"]["smart_policy"].as_str().unwrap().contains("ESCALATE"));
        assert_eq!(r["approvals"]["timeout"].as_u64(), Some(1800));
        assert_eq!(approval_timeout_at(&p), 1800);
        assert_eq!(r["plugins"]["load_timeout_seconds"].as_u64(), Some(90));
        assert_eq!(r["delegation"]["gateway_mode"].as_str(), Some("inline"));
        assert_eq!(r["delegation"]["subagent_auto_approve"].as_bool(), Some(false));
        assert_eq!(r["delegation"]["max_concurrent_children"].as_u64(), Some(3));
        for plugin in TOOL_OVERRIDE_PLUGINS {
            let e = &r["plugins"]["entries"][plugin];
            assert_eq!(e["granted_capabilities"][0].as_str(), Some("tools.override"), "{plugin}");
            assert_eq!(e["allow_tool_override"].as_bool(), Some(true), "{plugin}");
        }
        // 原有的不动
        assert_eq!(r["model"]["provider"].as_str(), Some("custom"));
        assert_eq!(r["display"]["language"].as_str(), Some("zh"));
        // 第二次 no-op
        assert!(ensure_at(&p).unwrap().is_empty());
    }

    #[test]
    fn v023_关掉只剩_browser_exec_的浏览器工具集() {
        let tmp = TempDir::new().unwrap();
        let guards = tmp.path().join("hermes-agent").join("hermes_cli");
        fs::create_dir_all(&guards).unwrap();
        fs::write(guards.join("gateway_lifecycle_guards.py"), "").unwrap();
        let p = cfg(&tmp, "model:\n  provider: custom\n");
        let changed = ensure_at(&p).unwrap();
        assert!(changed.contains(&"agent.disabled_toolsets+browser".to_string()), "{changed:?}");
        let toolsets: Vec<_> = root(&p)["agent"]["disabled_toolsets"]
            .as_sequence()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_string())
            .collect();
        assert_eq!(toolsets, ["connections", "browser"]);
        assert!(ensure_at(&p).unwrap().is_empty(), "第二次 no-op");
    }

    fn v023_home(tmp: &TempDir) {
        let guards = tmp.path().join("hermes-agent").join("hermes_cli");
        fs::create_dir_all(&guards).unwrap();
        fs::write(guards.join("gateway_lifecycle_guards.py"), "").unwrap();
    }

    fn strs(v: &YamlValue) -> Vec<String> {
        v.as_sequence().unwrap().iter().map(|x| x.as_str().unwrap().to_string()).collect()
    }

    #[test]
    fn v023_出图出视频走鲶鱼中央_打开视频工具集() {
        let tmp = TempDir::new().unwrap();
        v023_home(&tmp);
        let p = cfg(&tmp, "model:\n  provider: custom\nimage_gen:\n  provider: fal\nplatform_toolsets:\n  weixin:\n  - hermes-weixin\n  - web\n  cli: \"[hermes-cli]\"\n");
        let changed = ensure_at(&p).unwrap();
        for k in ["image_gen.provider", "video_gen.provider", "platform_toolsets.api_server+video_gen",
                  "platform_toolsets.weixin+video_gen", "platform_toolsets.cron+video_gen"] {
            assert!(changed.contains(&k.to_string()), "{k} 不在 {changed:?}");
        }
        let r = root(&p);
        assert_eq!(r["image_gen"]["provider"].as_str(), Some("catfish"), "员工 / 别人设的 fal 改回来");
        assert_eq!(r["video_gen"]["provider"].as_str(), Some("catfish"));
        assert_eq!(strs(&r["platform_toolsets"]["api_server"]), ["hermes-api-server", "video_gen"], "没配过: 平台默认 + video_gen");
        assert_eq!(strs(&r["platform_toolsets"]["cron"]), ["hermes-cron", "video_gen"]);
        assert_eq!(strs(&r["platform_toolsets"]["weixin"]), ["hermes-weixin", "web", "video_gen"], "配过列表: 保留原有, 追加");
        assert_eq!(r["platform_toolsets"]["cli"].as_str(), Some("[hermes-cli]"), "配成字符串的不动 (hermes 自己会解析)");
        assert!(ensure_at(&p).unwrap().is_empty(), "第二次 no-op");
    }

    #[test]
    fn v022_不碰出图出视频() {
        let tmp = TempDir::new().unwrap();
        let p = cfg(&tmp, "model:\n  provider: custom\n");
        let changed = ensure_at(&p).unwrap();
        assert!(!changed.iter().any(|k| k.contains("_gen") || k.contains("platform_toolsets")), "{changed:?}");
        let r = root(&p);
        assert!(r["image_gen"].is_null() && r["platform_toolsets"].is_null());
    }

    #[test]
    fn enforced_keys_are_flipped_back_but_tuned_ones_are_respected() {
        let tmp = TempDir::new().unwrap();
        let p = cfg(
            &tmp,
            "sessions:\n  auto_prune: true\nagent:\n  max_turns: 150\n  disabled_toolsets:\n  - browser\n\
             approvals:\n  mode: manual\n  smart_policy: 运维自己写的规则\n  timeout: 600\n",
        );
        ensure_at(&p).unwrap();
        let r = root(&p);
        assert_eq!(r["sessions"]["auto_prune"].as_bool(), Some(false), "安全项要改回来");
        assert_eq!(r["agent"]["max_turns"].as_u64(), Some(150), "运维调过的轮数不动");
        assert_eq!(r["approvals"]["mode"].as_str(), Some("manual"), "已配的审批模式不动");
        assert_eq!(r["approvals"]["smart_policy"].as_str(), Some("运维自己写的规则"));
        assert_eq!(approval_timeout_at(&p), 600, "运维调过的等待时长不动, 界面也按它倒计时");
        let p2 = cfg(&tmp, "plugins:\n  load_timeout_seconds: 30\n");
        ensure_at(&p2).unwrap();
        assert_eq!(root(&p2)["plugins"]["load_timeout_seconds"].as_u64(), Some(30), "运维调过的插件装载时限不动");
        let toolsets: Vec<_> = r["agent"]["disabled_toolsets"]
            .as_sequence()
            .unwrap()
            .iter()
            .filter_map(|v| v.as_str())
            .collect();
        assert_eq!(toolsets, ["browser", "connections"], "原有的保留, 追加 connections");
        // 11/11 派帮手: 本轮等结果、不许自动放行 —— 改了也改回来; 同时几个帮手尊重运维的值
        let p3 = cfg(&tmp, "delegation:\n  gateway_mode: auto\n  subagent_auto_approve: true\n  max_concurrent_children: 5\n");
        ensure_at(&p3).unwrap();
        let r3 = root(&p3);
        assert_eq!(r3["delegation"]["gateway_mode"].as_str(), Some("inline"));
        assert_eq!(r3["delegation"]["subagent_auto_approve"].as_bool(), Some(false));
        assert_eq!(r3["delegation"]["max_concurrent_children"].as_u64(), Some(5), "运维调过的帮手数不动");
        let p4 = cfg(&tmp, "hooks_auto_accept: true\n");
        ensure_at(&p4).unwrap();
        assert_eq!(root(&p4)["hooks_auto_accept"].as_bool(), Some(false), "钩子一键放行改回关");
    }

    #[test]
    fn existing_grants_are_kept_and_not_duplicated() {
        let tmp = TempDir::new().unwrap();
        let p = cfg(
            &tmp,
            "plugins:\n  enabled:\n  - catfish-xcatfish-user\n  entries:\n    catfish-memory:\n      \
             granted_capabilities:\n      - llm.model_override\n      - tools.override\n",
        );
        ensure_at(&p).unwrap();
        let r = root(&p);
        let grants = r["plugins"]["entries"]["catfish-memory"]["granted_capabilities"].as_sequence().unwrap();
        assert_eq!(grants.len(), 2);
        assert_eq!(r["plugins"]["enabled"][0].as_str(), Some("catfish-xcatfish-user"));
    }

    #[test]
    fn approval_timeout_falls_back_to_hermes_default() {
        let tmp = TempDir::new().unwrap();
        assert_eq!(approval_timeout_at(&tmp.path().join("none.yaml")), 300, "没文件");
        assert_eq!(approval_timeout_at(&cfg(&tmp, "model: {}\n")), 300, "没配");
        assert_eq!(approval_timeout_at(&cfg(&tmp, "approvals:\n  timeout: '900'\n")), 900, "写成字符串也认");
        assert_eq!(approval_timeout_at(&cfg(&tmp, "approvals:\n  timeout: abc\n")), 300);
        assert_eq!(approval_timeout_at(&cfg(&tmp, "model: [unclosed\n")), 300);
    }

    #[test]
    fn cron_proactive_off_unless_operator_set() {
        let tmp = tempfile::tempdir().unwrap();
        let p = cfg(&tmp, "cron:\n  model: x\n");
        assert!(ensure_at(&p).unwrap().contains(&"cron.proactive".to_string()));
        assert_eq!(root(&p)["cron"]["proactive"].as_bool(), Some(false));
        assert_eq!(root(&p)["cron"]["model"].as_str(), Some("x"), "同一节里别的设置不动");
        let p2 = cfg(&tmp, "cron:\n  proactive: true\n");
        assert!(!ensure_at(&p2).unwrap().contains(&"cron.proactive".to_string()));
        assert_eq!(root(&p2)["cron"]["proactive"].as_bool(), Some(true), "运维调过的不动");
    }

    #[test]
    fn offline_wait_defaults_to_zero_but_keeps_existing() {
        let tmp = TempDir::new().unwrap();
        let p = cfg(&tmp, "model: {}\n");
        ensure_at(&p).unwrap();
        assert_eq!(root(&p)["agent"]["offline_wait_minutes"].as_u64(), Some(0));
        let p2 = cfg(&tmp, "agent:\n  offline_wait_minutes: 30\n");
        ensure_at(&p2).unwrap();
        assert_eq!(root(&p2)["agent"]["offline_wait_minutes"].as_u64(), Some(30), "运维调过的不动");
    }

    #[test]
    fn broken_yaml_is_not_overwritten() {
        let tmp = TempDir::new().unwrap();
        let p = cfg(&tmp, "model: [unclosed\n");
        assert!(ensure_at(&p).is_err());
        assert_eq!(fs::read_to_string(&p).unwrap(), "model: [unclosed\n");
    }
}
