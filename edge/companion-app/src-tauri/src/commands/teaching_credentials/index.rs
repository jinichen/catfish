//! 标签索引的**纯逻辑** —— 名字归一化 / 站点归一化 / 合并 / 读写。
//!
//! # 为什么单独一个文件
//!
//! 这里一行 tauri、一行 keyring 都没有。因为 tauri 在 Linux 上要链 GTK,
//! 而 CI / 沙箱里装不了 —— 逻辑跟它绑在一起, `cargo test` 就一次都跑不了。
//!
//! 8/18 撞到的就是这个: 站点判据是这次改动里最容易出错的一块 (见 normalize_site),
//! 却因为整个 crate 编不动而完全没法验。拆开之后这些函数可以脱离 GUI 依赖跑,
//! 见 `companion-app/pure-tests/`。
//!
//! 上面那层 (`mod.rs`) 只剩四个 #[tauri::command] 和一个 keyring 的 entry_for。

use serde::{Deserialize, Serialize};
use std::path::PathBuf;
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub(crate) const ACCOUNT: &str = "catfish-teaching";
/// 教学凭据在系统凭据库里的命名空间。**这是唯一一份定义** —— socket_proto.rs 的
/// 白名单直接 use 它, 不另抄。抄一份的后果是"存进去了但取不出来", 而且两边各自
/// 看都正常 (8/17 那个 bug 的形状)。
pub(crate) const SERVICE_PREFIX: &str = "catfish-teaching:";

/// 浏览器地址栏只可能是这两个。见 `normalize_site` 里为什么必须限定。
const WEB_SCHEMES: [&str; 2] = ["http", "https"];

/// secret_resolver 认得的 scheme (secret_resolver.py:95-102)。
/// 名称框里出现它们 = 员工粘的是引用串不是名字。
const SECRET_SCHEMES: [&str; 3] = ["keychain://", "wincred://", "env://"];

/// 把员工填进"名称"框的东西收敛成一个**纯名字**。
///
/// # 为什么需要这一步 (8/17 实盘撞的)
///
/// 员工机器上出现过这么一条:
///
///   label     = keychain://catfish-teaching:http://eis.example-corp.cn
///   reference = keychain://catfish-teaching:keychain://catfish-teaching:http://eis.example-corp.cn
///
/// 前缀套了两层。成因是这个循环:
///   ① 保存后界面显示"安全引用", 旁边有「复制引用」
///   ② 员工把引用粘回"名称"框 (或者点一下 `本机已存` 那一行 ——
///      EduPopover.tsx 的 `setLabel(item.label)` 会把标签填回输入框)
///   ③ 再存一次 → reference_for(service_name(label)) 又包一层
///   ④ 新的 label 本身又是个引用 → 回到 ②, **每点一次多一层**
///
/// 自洽但没用: 套两层的引用确实能解析 (resolver 的 partition("://") 只切第一个),
/// 但它跟教学流程里写的那个引用对不上, 表现就是"存了也白存"。
pub(crate) fn normalize_label(raw: &str) -> Result<String, String> {
    let mut s = raw.trim();

    // 把本 UI 自己产出的引用剥回纯名字。粘回来的意图是"覆盖这一条", 该让它成立。
    // 循环剥 —— 已经套了两层的历史数据也要能救回来。上限防手工构造的病态输入。
    for _ in 0..8 {
        let before = s;
        for scheme in ["keychain://", "wincred://"] {
            if let Some(rest) = s.strip_prefix(scheme) {
                // 只认**我们自己的命名空间**。别的 scheme+名字剥了会改变含义,
                // 见下面那个 Err。
                if let Some(inner) = rest.strip_prefix(SERVICE_PREFIX) {
                    s = inner;
                }
            }
        }
        if s == before {
            break;
        }
    }

    // 剥完还以 secret scheme 开头 = 员工粘的是**别处**的引用
    // (例 keychain://eis_password, 那是 TEACHING-SOP.md:107 手工
    // `security add-generic-password -s eis_password` 那一套)。
    // 本 UI 产不出那种名字 —— 它总会加 catfish-teaching: 前缀。悄悄剥成
    // eis_password 再加前缀会变成 catfish-teaching:eis_password, 名字对不上,
    // 又是一次"存了也白存"。所以明说, 不猜。
    //
    // ⚠ 判据是"以 secret scheme 开头", 不是"含 ://"。
    //   含 :// 太宽 —— `http://eis.example-corp.cn` 本身就是个合理的名字 (员工机器上
    //   那条坏记录剥完正好是它), 用宽判据会连"把坏数据删掉"这条路一起堵死。
    if SECRET_SCHEMES.iter().any(|p| s.starts_with(*p)) {
        return Err(format!(
            "「{s}」看起来是一个引用串, 不是名称。\n\
             这里只填名字 (例: EIS / OA), 引用串由程序拼出来。\n\
             如果教学流程要的是别的命名空间 (例 keychain://eis_password), \
             本界面产不出那种名字 —— 见 docs/TEACHING-SOP.md 的手工命令。"
        ));
    }

    if s.is_empty() {
        return Err("请填写凭据名称".to_string());
    }
    if s.len() > 80 || s.chars().any(|c| c.is_control()) {
        return Err("凭据名称过长或包含不可用字符".to_string());
    }
    Ok(s.to_string())
}

/// 归一化 + 加命名空间前缀。**返两个值, 两个都有人用**:
///   .0 纯名字   → 写进标签索引 (存原样的话"名字是引用串"那条会一直留着)
///   .1 service  → 系统凭据库的 service 名
///
/// 8/17 第一版把这个函数拆散写进两个命令里, 结果它只剩测试在调 ——
/// `cargo test` 直接报 `function service_name is never used`。
/// 生产不用、只有测试用的函数就是死代码, 而且测试会因此测了一条没人走的路。
pub(crate) fn service_name(label: &str) -> Result<(String, String), String> {
    let name = normalize_label(label)?;
    let target = format!("{SERVICE_PREFIX}{name}");
    Ok((name, target))
}

/// 把员工填的东西收敛成一个 **hostname**。取不出来返 Err。
///
/// # 判据只有一份
///
/// tool-bridge 的 `credential_sites.host_of()` 是同一套规则, 两边的测试都读
/// `edge/shared-fixtures/hostname_cases.json`。
///
/// 必须是同一套 —— 存进去的 key 和查的 key 对不上, 表现就是「员工明明存了,
/// 教学还说没存过」, 而两边各自看都正常。这正是 8/17 那个 bug 的形状。
///
/// # 三条不能放宽的
///
///   · **限定 http/https**。`"keychain://catfish-teaching:EIS"` 拿去当 URL 解析,
///     `catfish-teaching` 会被当成 host 且全程不报错 —— 凭空造出一个假站点,
///     任何 host 是它的页面都会拿到别人的密码。8/17 那条坏 label 正是这形状。
///   · **不剥 `www.`**。两个 host 就是两个, 要一起用就在 UI 里显式加。
///   · **裸串要求含 `.`**。否则 "EIS" / "教学登录" 这种员工起的名字会被当成
///     单标签域名, 索引里就多出一堆匹配不到任何真站点的鬼条目。
pub(crate) fn normalize_site(raw: &str) -> Result<String, String> {
    let s = raw.trim();
    if s.is_empty() {
        return Err("站点不能为空".to_string());
    }
    if s.contains("://") {
        let parsed = url::Url::parse(s).map_err(|e| format!("「{s}」不是合法网址: {e}"))?;
        if !WEB_SCHEMES.contains(&parsed.scheme()) {
            return Err(format!(
                "「{s}」不是网页地址 (只认 http / https)。\n\
                 这里填的是网站, 例: eis.example-corp.cn 或 http://eis.example-corp.cn/"
            ));
        }
        // Url 对 IPv6 返 "[::1]", 而 Python 的 urlparse().hostname 返 "::1"。
        // 两边要一致, 以 Python 为准 —— 查找那侧是它说了算。
        let host = parsed
            .host_str()
            .ok_or_else(|| format!("「{s}」里没有网站地址"))?
            .trim_start_matches('[')
            .trim_end_matches(']')
            .to_lowercase();
        return Ok(host);
    }
    if s.contains('.') && !s.contains(' ') && !s.contains('/') {
        return Ok(s.to_lowercase());
    }
    Err(format!(
        "「{s}」看不出是哪个网站。\n\
         填网站地址, 例: eis.example-corp.cn / http://eis.example-corp.cn/ —— 不是给它起的名字。"
    ))
}

/// 归一化一串站点, 去重保序。空列表原样返回 (= 这条凭据不参与按站点查找)。
pub(crate) fn normalize_sites(raw: &[String]) -> Result<Vec<String>, String> {
    let mut out: Vec<String> = Vec::with_capacity(raw.len());
    for s in raw {
        let h = normalize_site(s)?;
        if !out.contains(&h) {
            out.push(h);
        }
    }
    Ok(out)
}

/// 引用串 —— 教学流程里 `secret_ref` 用的就是这个。
/// scheme 必须跟 tool-bridge 的 secret_resolver 对得上:
///   macOS   keychain:// → `security find-generic-password -s <target> -w`
///   Windows wincred://  → `keyring.get_password("catfish", <target>)`
pub(crate) fn reference_for(target: &str) -> String {
    #[cfg(target_os = "windows")]
    {
        format!("wincred://{target}")
    }
    #[cfg(not(target_os = "windows"))]
    {
        format!("keychain://{target}")
    }
}

/// 打开凭据库条目。service / user 两个位置的用法必须跟 secret_resolver 一致,
/// 写进去读不出来就白存了 (两边都对过: macOS 查 service 不带 -a, Windows 查
// ─── 标签索引 (只有标签, 没有密码) ────────────────────────────────

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TeachingCredential {
    /// 员工填的名称, 例 "教学网站"
    pub label: String,
    /// 教学流程里粘贴的那个 secret_ref
    pub reference: String,
    /// ISO-8601, 只用于列表排序和"这是什么时候存的"
    pub created_at: String,
    /// 这条凭据管哪些网站 (hostname)。tool-bridge 按 `page.url` 查的就是它。
    ///
    /// 空 = 不参与按站点查找。老数据都是空的, 但 `credential_sites.sites_of()`
    /// 会退回把 `label` 当 URL 解析一次 —— 8/17 存的那条 label 正好是
    /// `http://eis.example-corp.cn`, 所以不迁移也能立刻匹配上。
    ///
    /// `skip_serializing_if` 是为了让没配站点的老行**保持原样三个字段**,
    /// 不平白多出一个 `"sites": []`。
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub sites: Vec<String>,
    /// 登录用户名 (12/07)。**不是机密** —— 用户名本来就是明文进对话的
    /// (`catfish_browser_fill(text=…)`), 放这里只是为了跟密码挂在同一条上,
    /// 小鲶按站点取, 不用再靠记忆或者猜 (12/07 林舟问「有没有保存用户名」)。
    /// 空 = 没存; 跟 sites 一样不写进文件, 老行保持原样。
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub username: String,
}

fn index_path() -> Result<PathBuf, String> {
    let home = std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .ok_or("HOME 未设")?;
    let dir = PathBuf::from(home).join(".catfish");
    std::fs::create_dir_all(&dir).map_err(|e| format!("创建 ~/.catfish/ 失败: {e}"))?;
    Ok(dir.join("teaching_credentials.json"))
}

/// 把历史上写进去的"名字是引用串"的条目就地归一化, 并合并重名 (8/17)。
///
/// # 为什么读的时候做, 而不是等下次保存
///
/// 8/17 只加了 normalize_label 之后, 新存的是干净名字, **老那条还躺在索引里**,
/// 于是列表变成两行:
///
/// ```text
/// http://eis.example-corp.cn
/// keychain://catfish-teaching:http://eis.example-corp.cn
/// ```
///
/// ⚠ 上面这个 fence 必须带 `text`。不带的话 rustdoc 会把缩进块当 Rust 代码去编,
///   doctest 直接报 `expected one of ! or ::` —— 8/18 拆文件后第一次真跑
///   `cargo test` 就撞到了 (在这之前 tauri 依赖让整个 crate 在 Linux 上编不动,
///   这条 doctest 从写下那天起就没运行过)。
///
/// 两行指的是同一件事, 看着比修之前还乱。而且点老那行的「删除」会归一化成
/// 同一个 service, 把**新**那条的凭据删掉 —— 点"删垃圾"删掉了好的。
///
/// 归一化后重名的只留一条, created_at 取最早的 (跟 upsert 一个语义:
/// 覆盖密码不算新建)。reference 按归一化后的名字**重算**, 不能沿用旧值 ——
/// 旧值正是那个套了两层的串。
///
/// ⚠ 归一化不了的 (例如手工塞进去的怪数据) **原样留着**, 不丢。
///   列表里能看见, 也就还能点删除清掉。
fn migrate_index(items: Vec<TeachingCredential>) -> Vec<TeachingCredential> {
    let mut out: Vec<TeachingCredential> = Vec::with_capacity(items.len());
    for it in items {
        // 站点归一化不了的**丢掉那一个**, 不是丢整行 —— 整行没了凭据就删不掉了。
        // 留着一个匹配不到任何页面的假站点更糟: 它会静默地什么都不匹配。
        let sites = it
            .sites
            .iter()
            .filter_map(|s| normalize_site(s).ok())
            .fold(Vec::new(), |mut acc: Vec<String>, h| {
                if !acc.contains(&h) {
                    acc.push(h);
                }
                acc
            });
        let fixed = match service_name(&it.label) {
            Ok((name, target)) => TeachingCredential {
                label: name,
                reference: reference_for(&target),
                created_at: it.created_at,
                sites,
                username: it.username,
            },
            Err(_) => TeachingCredential { sites, ..it },
        };
        match out.iter().position(|x| x.label == fixed.label) {
            Some(i) => {
                if fixed.created_at < out[i].created_at {
                    out[i].created_at = fixed.created_at;
                }
                // ★ 被合掉那行的站点要并进来, 不能跟着它一起消失。
                //   两行本来就指同一条凭据 (归一化后同名), 站点是并集。
                for s in fixed.sites {
                    if !out[i].sites.contains(&s) {
                        out[i].sites.push(s);
                    }
                }
                if out[i].username.is_empty() {
                    out[i].username = fixed.username;
                }
            }
            None => out.push(fixed),
        }
    }
    out
}

/// 读索引。读不出来一律当空 —— 索引坏掉不该让员工连保存都做不了,
/// 凭据本体在系统凭据库里, 没受影响。
pub(crate) fn read_index() -> Vec<TeachingCredential> {
    let Ok(path) = index_path() else {
        return Vec::new();
    };
    let Ok(text) = std::fs::read_to_string(&path) else {
        return Vec::new();
    };
    if text.trim().is_empty() {
        return Vec::new();
    }
    let parsed: Vec<TeachingCredential> = serde_json::from_str(&text).unwrap_or_else(|e| {
        log::warn!("teaching_credentials.json 解析失败, 当空处理: {e}");
        Vec::new()
    });
    migrate_index(parsed)
}

pub(crate) fn write_index(items: &[TeachingCredential]) -> Result<(), String> {
    let path = index_path()?;
    let text =
        serde_json::to_string_pretty(items).map_err(|e| format!("serialize 失败: {e}"))?;
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, text).map_err(|e| format!("写 tmp 失败: {e}"))?;
    // 索引里没有密码, 0600 是保守做法不是必需 —— 但它确实泄露"这台机器上
    // 存过哪些系统的凭据", 没必要让同机其它用户看见。
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, &path).map_err(|e| format!("rename atomic 失败: {e}"))?;
    Ok(())
}

/// 同名的换掉, 没有的追加。返回更新后的列表。
///
/// `item.sites` 为空表示**这次调用没提站点**, 不表示"要清空站点"。
/// 改密码时前端只传 label + password, 站点得原样留着。
pub(crate) fn upsert(mut items: Vec<TeachingCredential>, item: TeachingCredential) -> Vec<TeachingCredential> {
    // 用 position() 先拿下标, 不用 iter_mut().find() ——
    // `if let Some(x) = v.iter_mut().find(..) { } else { v.push(..) }` 是借用
    // 检查过不去的经典写法: 可变借用被认为在 else 分支里仍然存活。
    match items.iter().position(|i| i.label == item.label) {
        Some(idx) => {
            // created_at 保留最早那次 —— 覆盖密码不算"新建"
            let created = items[idx].created_at.clone();
            // ★ 站点同理, 而且这条更要紧: `..item` 会把它**静默清空**。
            //   编译得过、测试不看就过 —— 表现是员工改完密码, 多入口那几个
            //   站点全部失联, 而他只是改了个密码。
            let sites = if item.sites.is_empty() {
                items[idx].sites.clone()
            } else {
                item.sites.clone()
            };
            // 用户名同理: 改密码那次不带用户名, 不能把存过的清掉。
            let username = if item.username.is_empty() {
                items[idx].username.clone()
            } else {
                item.username.clone()
            };
            items[idx] = TeachingCredential { created_at: created, sites, username, ..item };
        }
        None => items.push(item),
    }
    items
}

/// 这个站点已经被别的凭据管着了吗。返回那条的 label。
///
/// 同一个站点挂两条凭据时, `credential_sites.ref_for_url()` 取 createdAt 最新的 ——
/// 能跑, 但员工看不出来为什么用的是那条。所以宁可在写入时拦下来让他自己决定,
/// 不替他猜。
pub(crate) fn site_owner(items: &[TeachingCredential], site: &str, except: &str) -> Option<String> {
    items
        .iter()
        .find(|i| i.label != except && i.sites.iter().any(|s| s == site))
        .map(|i| i.label.clone())
}

// ─── Tauri 命令 ──────────────────────────────────────────────────

/// 存一条凭据。
///
/// `sites` 三态, 别混:

#[cfg(test)]
#[path = "index_tests.rs"]
mod tests;
