//! 从 .tar.gz 里只取几个目录 / 文件 (整包解开要多解出整份 hermes 源码)。
//!
//! 两种 tar 的写法不一样, 写错那种不是没效果, 是退出码非 0:
//!   - bsdtar (Mac / Windows 自带): `--include <通配符>`
//!   - GNU tar (Linux; Mac 上装了 gnu-tar 放在 PATH 前面的也是它): `--wildcards <通配符>`
//!
//! 所以问一声 `tar --version` 再决定, 不按操作系统猜。12/29: 以前两处各写各的, 其中一处漏了
//! GNU 写法, CI 上两个测试一直红。

use anyhow::{Context, Result};
use std::path::Path;
use std::sync::OnceLock;

fn is_gnu_tar() -> bool {
    static GNU: OnceLock<bool> = OnceLock::new();
    *GNU.get_or_init(|| {
        super::process::background_command("tar")
            .arg("--version")
            .output()
            .map(|out| String::from_utf8_lossy(&out.stdout).contains("GNU tar"))
            .unwrap_or(false)
    })
}

fn pick_args(gnu: bool, patterns: &[String]) -> Vec<String> {
    if gnu {
        std::iter::once("--wildcards".to_string()).chain(patterns.iter().cloned()).collect()
    } else {
        patterns.iter().flat_map(|p| ["--include".to_string(), p.clone()]).collect()
    }
}

/// 把 `archive` 里匹配 `patterns` 的内容解到 `dest` (目录要已经在)。
pub(crate) fn extract_matching(archive: &Path, dest: &Path, patterns: &[String]) -> Result<()> {
    let status = super::process::background_command("tar")
        .arg("-xzf")
        .arg(archive)
        .arg("-C")
        .arg(dest)
        .args(pick_args(is_gnu_tar(), patterns))
        .status()
        .context("启动 tar")?;
    anyhow::ensure!(status.success(), "从 {} 取 {} 失败: {status}", archive.display(), patterns.join(" "));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 两种_tar_各用各的写法() {
        let p = ["*a.txt".to_string(), "*w/*".to_string()];
        assert_eq!(pick_args(true, &p), ["--wildcards", "*a.txt", "*w/*"]);
        assert_eq!(pick_args(false, &p), ["--include", "*a.txt", "--include", "*w/*"]);
    }

    /// 真解一次: 只出来要的, 别的不出来 —— 用这台机器自己的 tar (Mac 是 bsdtar, CI 是 GNU)。
    #[test]
    fn 只解出要的那几个() {
        let dir = tempfile::tempdir().unwrap();
        let src = dir.path().join("top");
        std::fs::create_dir_all(src.join("w/deep")).unwrap();
        for f in ["a.txt", "w/one", "w/deep/two", "big"] {
            std::fs::write(src.join(f), f).unwrap();
        }
        let archive = dir.path().join("x.tar.gz");
        let made = crate::services::process::background_command("tar")
            .arg("-czf")
            .arg(&archive)
            .arg("-C")
            .arg(dir.path())
            .arg("top")
            .status()
            .unwrap();
        assert!(made.success());
        let out = dir.path().join("out");
        std::fs::create_dir_all(&out).unwrap();
        extract_matching(&archive, &out, &["*a.txt".into(), "*w/*".into()]).unwrap();
        assert!(out.join("top/a.txt").is_file());
        assert!(out.join("top/w/one").is_file());
        assert!(out.join("top/w/deep/two").is_file());
        assert!(!out.join("top/big").exists());
    }
}
