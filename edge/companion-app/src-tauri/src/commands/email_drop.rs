//! 12/09: 写邮件时把文件直接拖进来当附件 (林舟「应该支持附件拖拽进去才合理」)。
//!
//! 窗口关了系统级拖放 (tauri.conf.json `dragDropEnabled: false`, 让对话框 / 群聊的网页拖放能用),
//! 网页拖进来的只有文件内容、没有本机路径; 而起草邮件要的是路径 (跟「添加附件」一样交给
//! catfish-email)。所以前端把内容分段传过来, 这里写进临时目录, 交回路径。
//!
//! - 一个文件一个子目录, 保留原文件名 (邮件里附件名就是它)
//! - 分段: 第一段 `path=None` 新建, 后续带上第一段交回的路径追加; 路径必须在暂存目录里
//! - 一天前的暂存顺手清掉 (起草后 Mail / IMAP 已经把附件拷进草稿了)

use base64::Engine;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use super::email::PickedAttachment;

const KEEP_FOR: Duration = Duration::from_secs(24 * 3600);
static SEQ: AtomicU64 = AtomicU64::new(0);

fn drop_root() -> PathBuf {
    std::env::temp_dir().join("catfish-mail-drop")
}

/// 只取文件名本身; 空名 / `.` / `..` 不收
fn safe_name(name: &str) -> Result<String, String> {
    let base = name.rsplit(['/', '\\']).next().unwrap_or("").trim();
    if base.is_empty() || base == "." || base == ".." {
        return Err(format!("文件名不对: {name:?}"));
    }
    Ok(base.chars().take(200).collect())
}

fn clean_old(root: &Path) {
    let Ok(entries) = std::fs::read_dir(root) else { return };
    for e in entries.flatten() {
        let old = e
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| t.elapsed().ok())
            .is_some_and(|age| age > KEEP_FOR);
        if old {
            let _ = std::fs::remove_dir_all(e.path());
        }
    }
}

fn new_file(root: &Path, name: &str) -> Result<PathBuf, String> {
    clean_old(root);
    let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let dir = root.join(format!("{nanos}-{}", SEQ.fetch_add(1, Ordering::Relaxed)));
    std::fs::create_dir_all(&dir).map_err(|e| format!("建暂存目录失败: {e}"))?;
    Ok(dir.join(name))
}

/// 续传的路径必须是暂存目录里已有的文件 (不让前端借这个往别处写)
fn existing_in_root(root: &Path, path: &str) -> Result<PathBuf, String> {
    let p = Path::new(path).canonicalize().map_err(|e| format!("找不到暂存的附件: {e}"))?;
    let root = root.canonicalize().map_err(|e| format!("找不到暂存目录: {e}"))?;
    if !p.starts_with(&root) || !p.is_file() {
        return Err("附件路径不在暂存目录里".into());
    }
    Ok(p)
}

fn stage_part(root: &Path, path: Option<&str>, name: &str, data_b64: &str) -> Result<PickedAttachment, String> {
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(data_b64)
        .map_err(|e| format!("附件内容解码失败: {e}"))?;
    let target = match path {
        None => new_file(root, &safe_name(name)?)?,
        Some(p) => existing_in_root(root, p)?,
    };
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&target)
        .map_err(|e| format!("写暂存附件失败: {e}"))?;
    f.write_all(&bytes).map_err(|e| format!("写暂存附件失败: {e}"))?;
    Ok(PickedAttachment {
        name: target.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(),
        size: std::fs::metadata(&target).map(|m| m.len()).unwrap_or(0),
        path: target.to_string_lossy().into_owned(),
    })
}

/// 拖进来的文件一段 (base64) 写进暂存; 第一段 path 传 null, 后面传第一段交回的 path。
#[tauri::command]
pub fn email_stage_dropped_part(path: Option<String>, name: String, data_b64: String) -> Result<PickedAttachment, String> {
    stage_part(&drop_root(), path.as_deref(), &name, &data_b64)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn b64(b: &[u8]) -> String {
        base64::engine::general_purpose::STANDARD.encode(b)
    }

    #[test]
    fn 分段写成一个文件_保留原名() {
        let root = tempfile::tempdir().unwrap();
        let a = stage_part(root.path(), None, "采购合同.zip", &b64(b"PK\x03\x04abc")).unwrap();
        assert_eq!(a.name, "采购合同.zip");
        let b = stage_part(root.path(), Some(&a.path), "采购合同.zip", &b64(b"def")).unwrap();
        assert_eq!(b.path, Path::new(&a.path).canonicalize().unwrap().to_string_lossy());
        assert_eq!(std::fs::read(&b.path).unwrap(), b"PK\x03\x04abcdef");
        assert_eq!(b.size, 10);
    }

    #[test]
    fn 同名文件各放各的目录() {
        let root = tempfile::tempdir().unwrap();
        let a = stage_part(root.path(), None, "a.txt", &b64(b"1")).unwrap();
        let b = stage_part(root.path(), None, "a.txt", &b64(b"2")).unwrap();
        assert_ne!(a.path, b.path);
    }

    #[test]
    fn 文件名里的目录去掉_空名不收() {
        assert_eq!(safe_name("../../etc/passwd").unwrap(), "passwd");
        assert_eq!(safe_name("C:\\x\\报价.xlsx").unwrap(), "报价.xlsx");
        assert!(safe_name("..").is_err());
        assert!(safe_name("  ").is_err());
    }

    #[test]
    fn 续传路径必须在暂存目录里() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::NamedTempFile::new().unwrap();
        let err = stage_part(root.path(), Some(outside.path().to_str().unwrap()), "x", &b64(b"1")).unwrap_err();
        assert!(err.contains("不在暂存目录"), "{err}");
        assert_eq!(std::fs::read(outside.path()).unwrap(), b"");
    }
}
