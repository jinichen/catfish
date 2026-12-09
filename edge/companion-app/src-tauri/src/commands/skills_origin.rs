//! 12/09: 「全部技能」里每个技能从哪来、开着没。
//!
//! 林舟看「高级」页:「为什么有已停用还有我装的, 不是很奇怪吗」—— 原来一张表把四种来源混在一起,
//! 还标成「我装的」, 停用的又在另一块再列一遍。现在每个技能标一个来源, 前端按来源分组、每行一个开关:
//!
//! | origin        | 是什么                                                                 |
//! |---------------|------------------------------------------------------------------------|
//! | team          | 鲶鱼仓库里团队审定的 (不能卸)                                          |
//! | department    | 部门发布、装到本机的 (~/.catfish/skills/department)                    |
//! | installed     | 员工自己装的 zip (~/.catfish/skills/external)                          |
//! | bundled       | 当前版本 hermes 自带 (hermes-agent/skills 里有)                        |
//! | hub           | 从技能市场装的 (~/.hermes/skills/.hub/lock.json)                       |
//! | bundled_old   | 旧版 hermes 自带、新版已不带 (同步记录 .bundled_manifest 里有 / 新版挪去 optional-skills / 作者是 Hermes Agent) —— 升级不会删 |
//! | learned       | 小鲶在对话里自己记下的 (作者是小鲶 / 鲶鱼 / catfish, 或没写作者)       |
//! | other         | 别处来的: 第三方作者的, 或从别的目录链接进来的 (例 ~/.claude/skills 的软链)   |
use std::collections::HashSet;
use std::path::{Path, PathBuf};

use super::skills_list::{SkillEntry, SkillNamespace, scan_skills_root};

#[derive(Default)]
pub struct OriginIndex {
    skills_dir: PathBuf,
    current: HashSet<String>,
    optional: HashSet<String>,
    manifest: HashSet<String>,
    hub: HashSet<String>,
    disabled: HashSet<String>,
}

fn names_under(root: &Path) -> HashSet<String> {
    scan_skills_root(root, "").into_iter().flat_map(|ns| ns.skills.into_iter().map(|s| s.name)).collect()
}

impl OriginIndex {
    pub fn load(hermes_home: &Path) -> Self {
        let skills_dir = hermes_home.join("skills");
        let agent = hermes_home.join("hermes-agent");
        let manifest = std::fs::read_to_string(skills_dir.join(".bundled_manifest"))
            .unwrap_or_default()
            .lines()
            .filter_map(|l| l.split(':').next().map(str::trim).filter(|n| !n.is_empty()).map(String::from))
            .collect();
        let hub = std::fs::read_to_string(skills_dir.join(".hub").join("lock.json"))
            .ok()
            .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
            .and_then(|v| v.get("installed").and_then(|i| i.as_object()).map(|o| o.keys().cloned().collect()))
            .unwrap_or_default();
        let disabled = crate::services::hermes_skills_default::list_disabled_at(&hermes_home.join("config.yaml"))
            .unwrap_or_default()
            .into_iter()
            .collect();
        Self {
            skills_dir,
            current: names_under(&agent.join("skills")),
            optional: names_under(&agent.join("optional-skills")),
            manifest,
            hub,
            disabled,
        }
    }

    /// ~/.hermes/skills 里的一个技能从哪来
    fn hermes_origin(&self, s: &SkillEntry) -> &'static str {
        let n = s.name.as_str();
        let a = s.author.to_lowercase();
        if self.current.contains(n) {
            "bundled"
        } else if std::fs::symlink_metadata(&s.path).is_ok_and(|m| m.file_type().is_symlink()) {
            // 链接进来的先认 —— 名字可能跟 hermes 可选技能撞 (例 ~/.claude/skills/hyperframes)
            "other"
        } else if self.hub.contains(n) {
            "hub"
        } else if self.manifest.contains(n) || self.optional.contains(n) || a.contains("hermes agent") {
            "bundled_old"
        } else if a.contains("小鲶") || a.contains("鲶鱼") || a.contains("catfish") {
            "learned"
        } else if a.is_empty() && !s.has_platforms {
            // 小鲶在对话里记下的技能多数不写作者; hermes / 第三方发布的都带 platforms
            "learned"
        } else {
            "other"
        }
    }
}

pub fn annotate(list: &mut [SkillNamespace], idx: &OriginIndex) {
    for ns in list.iter_mut() {
        for s in ns.skills.iter_mut() {
            s.enabled = !idx.disabled.contains(&s.name);
            s.origin = if s.is_protected {
                "team"
            } else if Path::new(&s.path).starts_with(&idx.skills_dir) {
                idx.hermes_origin(s)
            } else if ns.namespace == "department" {
                "department"
            } else {
                "installed"
            }
            .to_string();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn skill(root: &Path, rel: &str, fm: &str) {
        let d = root.join(rel);
        fs::create_dir_all(&d).unwrap();
        fs::write(d.join("SKILL.md"), format!("---\n{fm}\n---\n正文\n")).unwrap();
    }

    #[test]
    fn 按来源分_开关看_config() {
        let t = tempfile::tempdir().unwrap();
        let h = t.path();
        // 当前 hermes 自带 + 可选
        skill(&h.join("hermes-agent/skills"), "productivity/pdf", "name: pdf");
        skill(&h.join("hermes-agent/optional-skills"), "media/gif-search", "name: gif-search");
        // 员工机上的
        let s = h.join("skills");
        skill(&s, "productivity/pdf", "name: pdf\nauthor: Hermes Agent\nplatforms: [macos]");
        skill(&s, "productivity/notion", "name: notion\nplatforms: [macos]");
        skill(&s, "media/gif-search", "name: gif-search\nauthor: Hermes Agent");
        skill(&s, "github/github-auth", "name: github-auth\nauthor: Hermes Agent\nplatforms: [macos]");
        skill(&s, "creative/excalidraw", "name: excalidraw\nauthor: someone");
        skill(&s, "productivity/trip", "name: trip\nauthor: 小鲶 (catfish edge agent)\nplatforms: [macos]");
        skill(&s, "productivity/cron-edit", "name: cron-edit");
        skill(&s, "research/blogwatcher", "name: blogwatcher\nauthor: JulienTant\nplatforms: [macos]");
        skill(&h.join("elsewhere"), "linked", "name: linked");
        skill(&h.join("hermes-agent/optional-skills"), "creative/linked", "name: linked"); // 撞名也算链接进来的
        #[cfg(unix)]
        std::os::unix::fs::symlink(h.join("elsewhere/linked"), s.join("linked")).unwrap();
        fs::write(s.join(".bundled_manifest"), "pdf:abc\nnotion:def\n").unwrap();
        fs::create_dir_all(s.join(".hub")).unwrap();
        fs::write(s.join(".hub/lock.json"), r#"{"version":1,"installed":{"excalidraw":{}}}"#).unwrap();
        fs::write(h.join("config.yaml"), "skills:\n  disabled: [notion, gif-search]\n").unwrap();

        let idx = OriginIndex::load(h);
        let mut list = scan_skills_root(&s, "");
        list.push(SkillNamespace { namespace: "department".into(), skills: vec![] });
        annotate(&mut list, &idx);
        let got: std::collections::HashMap<String, (String, bool)> = list
            .iter()
            .flat_map(|ns| ns.skills.iter().map(|k| (k.name.clone(), (k.origin.clone(), k.enabled))))
            .collect();
        let o = |n: &str| got[n].0.as_str();
        assert_eq!(o("pdf"), "bundled");
        assert_eq!(o("notion"), "bundled_old"); // 同步记录里有, 新版不带
        assert_eq!(o("gif-search"), "bundled_old"); // 新版挪去可选技能
        assert_eq!(o("github-auth"), "bundled_old"); // 同步记录之前的老版本自带
        assert_eq!(o("excalidraw"), "hub");
        assert_eq!(o("trip"), "learned");
        assert_eq!(o("cron-edit"), "learned");
        assert_eq!(o("blogwatcher"), "other");
        #[cfg(unix)]
        assert_eq!(o("linked"), "other"); // 从别的目录链接进来的, 不算小鲶记下的
        assert!(!got["notion"].1 && !got["gif-search"].1 && got["pdf"].1);
    }

    #[test]
    fn 团队和部门_和员工装的() {
        let t = tempfile::tempdir().unwrap();
        let idx = OriginIndex::load(t.path());
        let e = |name: &str, path: &str, prot: bool| SkillEntry {
            name: name.into(), description: String::new(), version: None, path: path.into(), is_protected: prot,
            title: String::new(), summary: String::new(), origin: String::new(), enabled: true,
            author: String::new(), has_platforms: false,
        };
        let mut list = vec![
            SkillNamespace { namespace: "🐟 catfish:report".into(), skills: vec![e("report", "/repo/skills/x/report", true)] },
            SkillNamespace { namespace: "department".into(), skills: vec![e("lixiang", "/u/.catfish/skills/department/lixiang", false)] },
            SkillNamespace { namespace: "external".into(), skills: vec![e("zipped", "/u/.catfish/skills/external/zipped", false)] },
        ];
        annotate(&mut list, &idx);
        assert_eq!(list[0].skills[0].origin, "team");
        assert_eq!(list[1].skills[0].origin, "department");
        assert_eq!(list[2].skills[0].origin, "installed");
    }
}
