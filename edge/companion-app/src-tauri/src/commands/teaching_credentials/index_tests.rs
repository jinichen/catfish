//! index.rs 的测试 —— 拆出来是因为 index.rs 连测试过了 800 行 (12/07 加用户名时)。
//! 用 `#[path]` 挂回 index.rs, pure-tests 那边按相对路径也能找到。

use super::*;

#[test]
fn builds_namespaced_service_name() {
    assert_eq!(service_name("教学登录").unwrap().1, "catfish-teaching:教学登录");
}

#[test]
fn rejects_empty_name() {
    assert!(service_name("  ").is_err());
}

// ── 8/17: 引用串套娃 ─────────────────────────────────────────
//
// 员工机器上真出现过 (截图 + ~/.catfish/teaching_credentials.json):
//   label     = keychain://catfish-teaching:http://eis.example-corp.cn
//   reference = keychain://catfish-teaching:keychain://catfish-teaching:http://eis.example-corp.cn
// 而且会自我放大 —— 点一次 `本机已存` 就把引用填回名称框, 再存又一层。

#[test]
fn strips_our_own_reference_pasted_back() {
    // 粘回来的意图是"覆盖这一条", 该跟直接填名字得到同一个 service
    assert_eq!(
        service_name("keychain://catfish-teaching:EIS").unwrap().1,
        service_name("EIS").unwrap().1,
    );
}

#[test]
fn unwraps_already_doubled_history() {
    // 已经套了两层的历史数据要能救回来, 否则那条记录永远删不掉
    let doubled = "keychain://catfish-teaching:keychain://catfish-teaching:EIS";
    assert_eq!(service_name(doubled).unwrap().1, "catfish-teaching:EIS");
}

#[test]
fn name_containing_a_url_is_a_valid_name() {
    // ★ 判据必须是"以 secret scheme 开头", 不是"含 ://"。
    //   员工机器上那条坏记录剥完正好是 http://eis.example-corp.cn —— 用宽判据会把
    //   "清理坏数据"这条路一起堵死。
    assert_eq!(
        service_name("keychain://catfish-teaching:http://eis.example-corp.cn").unwrap().1,
        "catfish-teaching:http://eis.example-corp.cn",
    );
    assert!(service_name("http://eis.example-corp.cn").is_ok());
}

#[test]
fn rejects_foreign_namespace_reference() {
    // keychain://eis_password 是 TEACHING-SOP.md:107 手工那一套。
    // 本 UI 产不出那种名字 (总会加 catfish-teaching:), 悄悄剥成
    // catfish-teaching:eis_password 名字对不上 —— 明说, 不猜。
    let e = service_name("keychain://eis_password").unwrap_err();
    assert!(e.contains("引用串"), "错误信息要说清是引用串不是名称: {e}");
    assert!(service_name("env://EIS_PASSWORD").is_err());
}

/// 三个字段全自己给的构造器。
///
/// 跟下面那个 `cred(label, created)` 并存, 因为职责不同:
///   cred     —— reference 按 label 自动拼**正确**的, 测 upsert / 序列化用
///   raw_cred —— reference 由调用方给, 才能塞一个**错的** (套两层的) 进去,
///               验 migrate_index 会不会重算它
/// 用 cred 就测不出"重算"这件事 —— 它给的本来就是对的。
fn raw_cred(label: &str, reference: &str, created: &str) -> TeachingCredential {
    TeachingCredential {
        label: label.into(),
        reference: reference.into(),
        created_at: created.into(),
        sites: Vec::new(),
        username: String::new(),
    }
}

// ── 8/18: 站点判据必须跟 tool-bridge 一模一样 ───────────────────

/// ★★★ 这条是整个"按站点找密码"能不能成立的地基。
///
/// 存密码在 Rust, 查密码在 Python。两边各写一份 hostname 归一化, 迟早会漂 ——
/// 而漂开的表现是**员工存了、教学说没存过**, 两边各自看都完全正常, 日志里
/// 什么都没有。跟 8/17 那个 secret_ref 对不上是同一个形状。
///
/// 所以判据只留一份 JSON, 两边测试都读它。谁想放宽, 改那个文件, 两边一起红。
/// 跟 wiki_visibility_cases / wiki_resolve_cases 同一套安排, 见 edge/contracts/。
///
/// ⚠ 这里用 `include_str!` 而不是 wiki_read.rs 那种 `CARGO_MANIFEST_DIR` +
///   运行时读。不是随手写的: 本模块**被两个 crate 编译** —— src-tauri 自己,
///   以及 companion-app/pure-tests (它用 #[path] 包这个真文件, 好在没有 GTK
///   的机器上也能跑)。`CARGO_MANIFEST_DIR` 在两边不同, 那条路必断一边;
///   `include_str!` 认的是**源文件**位置, 两边都对。
#[test]
fn hostname_rules_match_the_python_side() {
    let raw = include_str!("../../../../../contracts/credential_site_cases.json");
    let v: serde_json::Value = serde_json::from_str(raw).expect("契约表不是合法 JSON");
    let cases = v["cases"].as_array().expect("契约表缺 cases 数组");
    assert!(cases.len() >= 20, "契约表被删剩 {} 条了", cases.len());

    let mut bad = Vec::new();
    for c in cases {
        let name = c["name"].as_str().unwrap_or("");
        let input = c["input"].as_str().expect("case 缺 input");
        let want = c["expect"].as_str().expect("case 缺 expect");
        // Python 侧用空串表示"不是站点", Rust 侧用 Err —— 这里对齐。
        let got = normalize_site(input).unwrap_or_default();
        if got != want {
            bad.push(format!("  [{name}] {input:?} 期望 {want:?} 实得 {got:?}"));
        }
    }
    assert!(
        bad.is_empty(),
        "跟 tool-bridge 的 host_of() 判据不一致 —— \
         存进去的 key 和查的 key 会对不上:\n{}",
        bad.join("\n")
    );
}

#[test]
fn normalize_sites_dedupes_and_keeps_order() {
    let got = normalize_sites(&[
        "http://eis.example-corp.cn/login".into(),
        "NEIS.example-corp.cn".into(),
        "eis.example-corp.cn".into(), // 跟第一条同一个 host
    ])
    .unwrap();
    assert_eq!(got, vec!["eis.example-corp.cn", "neis.example-corp.cn"]);
}

#[test]
fn normalize_sites_rejects_the_whole_list_on_one_bad_entry() {
    // 悄悄丢掉填错的那个, 员工会以为它生效了 —— 直到某天登录失败才发现。
    let e = normalize_sites(&["eis.example-corp.cn".into(), "教学登录".into()]).unwrap_err();
    assert!(e.contains("教学登录"), "报错要指出是哪一个: {e}");
}

#[test]
fn migrate_merges_the_doubled_row_into_the_clean_one() {
    // ★★★ 8/17 现场: 加了 normalize_label 之后列表变成两行, 指的是同一件事。
    //     林舟原话"混乱了"。
    let out = migrate_index(vec![
        raw_cred(
            "keychain://catfish-teaching:http://eis.example-corp.cn",
            "keychain://catfish-teaching:keychain://catfish-teaching:http://eis.example-corp.cn",
            "2026-08-01T00:00:00Z",
        ),
        raw_cred(
            "http://eis.example-corp.cn",
            "keychain://catfish-teaching:http://eis.example-corp.cn",
            "2026-08-17T00:00:00Z",
        ),
    ]);
    assert_eq!(out.len(), 1, "同一件事该合成一行, 得到 {out:?}");
    assert_eq!(out[0].label, "http://eis.example-corp.cn");
    assert_eq!(
        out[0].created_at, "2026-08-01T00:00:00Z",
        "created_at 取最早的 —— 跟 upsert 一个语义"
    );
}

#[test]
fn migrate_recomputes_reference_instead_of_trusting_the_stored_one() {
    // ★★ 存着的那个 reference 正是套两层的串, 沿用就等于没修
    let out = migrate_index(vec![raw_cred(
        "keychain://catfish-teaching:EIS",
        "keychain://catfish-teaching:keychain://catfish-teaching:EIS",
        "2026-08-01T00:00:00Z",
    )]);
    assert_eq!(out[0].reference.matches(SERVICE_PREFIX).count(), 1);
    assert_eq!(out[0].reference, "keychain://catfish-teaching:EIS");
}

#[test]
fn migrate_keeps_rows_it_cannot_normalize() {
    // 归一化不了的原样留着 —— 丢了就再也删不掉了
    let out = migrate_index(vec![raw_cred("keychain://eis_password", "x", "2026-01-01T00:00:00Z")]);
    assert_eq!(out.len(), 1);
    assert_eq!(out[0].label, "keychain://eis_password");
}

#[test]
fn migrate_is_idempotent() {
    let once = migrate_index(vec![raw_cred(
        "keychain://catfish-teaching:EIS",
        "keychain://catfish-teaching:keychain://catfish-teaching:EIS",
        "2026-08-01T00:00:00Z",
    )]);
    let twice = migrate_index(once.clone());
    assert_eq!(format!("{once:?}"), format!("{twice:?}"));
}

#[test]
fn reference_never_doubles_the_prefix() {
    // 兜底: 不管输入怎么套, 产出的引用里前缀只能出现一次
    for input in [
        "EIS",
        "keychain://catfish-teaching:EIS",
        "keychain://catfish-teaching:keychain://catfish-teaching:EIS",
    ] {
        let r = reference_for(&service_name(input).unwrap().1);
        assert_eq!(
            r.matches(SERVICE_PREFIX).count(),
            1,
            "输入 {input:?} 产出 {r:?} —— 前缀出现了不止一次",
        );
    }
}

#[test]
fn reference_scheme_matches_secret_resolver() {
    // tool-bridge/secret_resolver.py 只认这两个 scheme。这里拼错了,
    // 员工拿到的引用串在教学时会 resolve 失败, 而失败信息还会把人
    // 引导去命令行 —— 正好绕开这个界面存在的理由。
    let r = reference_for("catfish-teaching:教学登录");
    assert!(
        r.starts_with("keychain://") || r.starts_with("wincred://"),
        "引用串 scheme 不对: {r}"
    );
    assert!(r.ends_with("catfish-teaching:教学登录"));
}

fn cred(label: &str, created: &str) -> TeachingCredential {
    TeachingCredential {
        label: label.to_string(),
        reference: format!("keychain://catfish-teaching:{label}"),
        created_at: created.to_string(),
        sites: Vec::new(),
        username: String::new(),
    }
}

fn cred_with_sites(label: &str, created: &str, sites: &[&str]) -> TeachingCredential {
    TeachingCredential {
        sites: sites.iter().map(|s| s.to_string()).collect(),
        ..cred(label, created)
    }
}

// ── 12/07: 用户名跟 sites 一样, 改密码那次不能把它清掉 ──────────────

#[test]
fn upsert_keeps_username_when_password_changes() {
    let old = TeachingCredential { username: "linzhou".into(), ..cred("eis.example.cn", "2026-08-01") };
    // 改密码: 前端只传 label + password, 用户名为空
    let out = upsert(vec![old], cred("eis.example.cn", "2026-12-07"));
    assert_eq!(out[0].username, "linzhou");
    // 带了新用户名 → 用新的
    let newer = TeachingCredential { username: "lin".into(), ..cred("eis.example.cn", "2026-12-08") };
    assert_eq!(upsert(out, newer)[0].username, "lin");
}

#[test]
fn username_round_trips_and_old_rows_stay_three_fields() {
    let with = TeachingCredential { username: "linzhou".into(), ..cred("a.example.cn", "2026-12-07") };
    let json = serde_json::to_string(&with).unwrap();
    assert!(json.contains("\"username\":\"linzhou\""), "{json}");
    let back: TeachingCredential = serde_json::from_str(&json).unwrap();
    assert_eq!(back.username, "linzhou");
    // 没存用户名的老行不平白多出 "username": ""
    assert!(!serde_json::to_string(&cred("b.example.cn", "x")).unwrap().contains("username"));
}

#[test]
fn migrate_keeps_username_and_merges_it() {
    // 归一化后重名的两行: 一行有用户名一行没有 → 合并后留着用户名
    let a = raw_cred("keychain://catfish-teaching:http://eis.example.cn", "x", "2026-08-01");
    let b = TeachingCredential { username: "linzhou".into(), ..raw_cred("http://eis.example.cn", "y", "2026-08-02") };
    let out = migrate_index(vec![a, b]);
    assert_eq!(out.len(), 1);
    assert_eq!(out[0].username, "linzhou");
}

// ── 8/18: sites 在合并路径上不能被吃掉 ─────────────────────────

#[test]
fn upsert_keeps_sites_when_the_caller_does_not_mention_them() {
    // ★★★ 改密码就是这条路: 前端只传 label + password, sites 是 None。
    //
    //   `TeachingCredential { created_at, ..item }` 会把 sites 换成 item 的
    //   (空的) —— **编译得过, 不看就发现不了**。表现是员工改了个密码,
    //   多入口那几个站点全失联, 而他什么都没动过。
    let items = vec![cred_with_sites("EIS", "2026-08-01T00:00:00Z", &["eis.example-corp.cn", "neis.example-corp.cn"])];
    let out = upsert(items, cred("EIS", "2026-08-18T00:00:00Z"));
    assert_eq!(out.len(), 1);
    assert_eq!(
        out[0].sites,
        vec!["eis.example-corp.cn", "neis.example-corp.cn"],
        "改密码不该动站点配置"
    );
}

#[test]
fn upsert_replaces_sites_when_the_caller_gives_them() {
    // 员工在 UI 里改站点列表 → 以他给的为准
    let items = vec![cred_with_sites("EIS", "2026-08-01T00:00:00Z", &["old.example-corp.cn"])];
    let out = upsert(items, cred_with_sites("EIS", "2026-08-18T00:00:00Z", &["new.example-corp.cn"]));
    assert_eq!(out[0].sites, vec!["new.example-corp.cn"]);
}

#[test]
fn migrate_unions_sites_of_rows_it_merges() {
    // ★★ 两行归一化后同名会合成一行。被合掉那行的站点要并进来 ——
    //    直接丢掉的话, 员工配的入口莫名其妙少一个。
    let out = migrate_index(vec![
        cred_with_sites("keychain://catfish-teaching:EIS", "2026-08-01T00:00:00Z", &["eis.example-corp.cn"]),
        cred_with_sites("EIS", "2026-08-17T00:00:00Z", &["neis.example-corp.cn"]),
    ]);
    assert_eq!(out.len(), 1);
    assert_eq!(out[0].sites, vec!["eis.example-corp.cn", "neis.example-corp.cn"]);
}

#[test]
fn migrate_drops_only_the_bad_site_not_the_whole_row() {
    // 整行丢掉的话这条凭据就再也删不掉了 (列表里看不见)。
    // 留着假站点更糟 —— 它会静默地什么都匹配不到。
    let out = migrate_index(vec![cred_with_sites(
        "EIS",
        "2026-08-01T00:00:00Z",
        &["eis.example-corp.cn", "这不是站点"],
    )]);
    assert_eq!(out.len(), 1, "行要留着");
    assert_eq!(out[0].sites, vec!["eis.example-corp.cn"]);
}

#[test]
fn migrate_normalizes_sites() {
    let out = migrate_index(vec![cred_with_sites(
        "EIS",
        "2026-08-01T00:00:00Z",
        &["http://EIS.example-corp.cn/cas/login", "eis.example-corp.cn"],
    )]);
    assert_eq!(out[0].sites, vec!["eis.example-corp.cn"], "归一化后重复的要去掉");
}

#[test]
fn migrate_normalizes_sites_even_when_the_label_cannot_be_normalized() {
    // ★★ 8/18 做变异时发现的缺口: 把 `Err(_) => TeachingCredential { sites, ..it }`
    //    改回 `Err(_) => it`, 27 条测试**全绿** —— 没有一条走"label 归一化不了
    //    但配了站点"这个组合。
    //
    //    漏掉的后果不是没影响: site_owner / add_site 是按 `s == site` 精确比的,
    //    索引里留着 `http://EIS.example-corp.cn/x` 这种原样串, 冲突检查就照不到它,
    //    于是同一个站点被两条凭据同时认领, 而 UI 上看不出任何异常。
    let out = migrate_index(vec![cred_with_sites(
        "keychain://eis_password", // 外部命名空间, normalize_label 会拒
        "2026-01-01T00:00:00Z",
        &["http://EIS.example-corp.cn/cas"],
    )]);
    assert_eq!(out.len(), 1, "行要留着 —— 丢了就再也删不掉");
    assert_eq!(out[0].label, "keychain://eis_password", "label 原样保留");
    assert_eq!(
        out[0].sites,
        vec!["eis.example-corp.cn"],
        "站点仍然要归一化 —— 否则冲突检查按字符串比会漏掉它"
    );
}

#[test]
fn migrate_sites_is_idempotent() {
    let once = migrate_index(vec![cred_with_sites(
        "EIS", "2026-08-01T00:00:00Z", &["http://EIS.example-corp.cn/x", "坏的"],
    )]);
    let twice = migrate_index(once.clone());
    assert_eq!(format!("{once:?}"), format!("{twice:?}"));
}

#[test]
fn site_owner_finds_the_conflict_and_ignores_self() {
    let items = vec![
        cred_with_sites("EIS", "2026-08-01T00:00:00Z", &["eis.example-corp.cn"]),
        cred_with_sites("OA", "2026-08-02T00:00:00Z", &["oa.example-corp.cn"]),
    ];
    assert_eq!(site_owner(&items, "oa.example-corp.cn", "EIS").as_deref(), Some("OA"));
    // 自己的站点不算冲突 —— 否则改自己的密码都会被拦下来
    assert_eq!(site_owner(&items, "eis.example-corp.cn", "EIS"), None);
    assert_eq!(site_owner(&items, "别的.example-corp.cn", "EIS"), None);
}

#[test]
fn old_rows_without_sites_still_parse() {
    // ★ 员工机器上现在那条就是三个字段。加了新字段之后要还读得进来,
    //   否则升级一装, 索引整个当空 —— 存过的密码在钥匙串里但列表空了。
    let old = r#"[{"label":"http://eis.example-corp.cn",
                   "reference":"keychain://catfish-teaching:http://eis.example-corp.cn",
                   "createdAt":"2026-08-17T09:37:44.889575+00:00"}]"#;
    let parsed: Vec<TeachingCredential> = serde_json::from_str(old).unwrap();
    assert_eq!(parsed.len(), 1);
    assert!(parsed[0].sites.is_empty());
}

#[test]
fn rows_without_sites_serialize_to_the_same_three_fields() {
    // 没配站点的行不该平白多出一个 "sites": []
    let json = serde_json::to_string(&cred("EIS", "2026-08-01T00:00:00Z")).unwrap();
    assert!(!json.contains("sites"), "空站点不该写进文件: {json}");
}

#[test]
fn upsert_replaces_same_label_and_keeps_created_at() {
    // 同名再存一次 = 覆盖密码, 不是新建。created_at 要留最早那次,
    // 不然列表里"最近存的"排序会骗人。
    let items = vec![cred("EIS", "2026-08-01T00:00:00Z")];
    let out = upsert(items, cred("EIS", "2026-08-10T00:00:00Z"));
    assert_eq!(out.len(), 1, "同名不该出现两条");
    assert_eq!(out[0].created_at, "2026-08-01T00:00:00Z");
}

#[test]
fn upsert_appends_new_label() {
    let items = vec![cred("EIS", "2026-08-01T00:00:00Z")];
    let out = upsert(items, cred("OA", "2026-08-10T00:00:00Z"));
    assert_eq!(out.len(), 2);
    assert!(out.iter().any(|i| i.label == "OA"));
}

#[test]
fn index_never_carries_a_password_field() {
    // 这条是红线的结构化表达: 索引文件是明文 JSON, 里面**只能**有
    // label / reference / createdAt 三个字段。哪天有人往
    // TeachingCredential 上加个 password, 这里会红。
    // 配了站点的行 —— 字段最多就这四个
    let json =
        serde_json::to_string(&cred_with_sites("EIS", "2026-08-01T00:00:00Z", &["eis.example-corp.cn"]))
            .unwrap();
    let v: serde_json::Value = serde_json::from_str(&json).unwrap();
    // 排序后再比 —— serde_json 默认用 BTreeMap, 键序是字典序不是声明序,
    // 按声明序断言会挂在一个跟本意无关的地方。
    let mut keys: Vec<&str> = v.as_object().unwrap().keys().map(|s| s.as_str()).collect();
    keys.sort_unstable();
    assert_eq!(
        keys,
        vec!["createdAt", "label", "reference", "sites"],
        "索引结构变了 —— 密码只能待在系统凭据库里, 绝不能进这个文件"
    );
}
