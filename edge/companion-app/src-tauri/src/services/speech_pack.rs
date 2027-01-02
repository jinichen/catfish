//! 随安装包带的小语音模型 (1.3.64): 聊天框 🎤 说完就出字, 不用先装会议组件包。
//!
//! 归档 `catfish-speech.tar.gz` (scripts/build-speech-pack.sh) 启动时解到 `~/.catfish/speech/`:
//! 一个命令行程序 hermes-asr + TinyASR 中文模型 (也听得懂英文) + 判断有没有人声的 VAD。
//! 微信语音 (hermes-plugins/catfish-xcatfish-user/weixin_voice.py) 用的是同一个目录。
//!
//! 1/2 实测 (错字率): 清楚的办公短句 0.7% (会议组件 1.1%); 会议现场录音 34% (会议组件 22%) ——
//! 所以只管「对着电脑说几句话」, 会议转写和上传的录音还是会议组件包。一段 ~0.2 秒, 不用等加载。
//!
//! ⚠ 一次喂给它超过 ~30 秒会丢掉后半截 (55 秒的录音错 73/275 个字), 按停顿切成 6–15 秒一段再转
//! 就正常 (错 4 个)。改切法要拿长录音重测; weixin_voice.py 里是同一套切法。

use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;

pub const ARCHIVE: &str = "catfish-speech.tar.gz";
pub const RATE: u32 = 16_000;
const ENGINE: &str = if cfg!(windows) { "hermes-asr.exe" } else { "hermes-asr" };
const MODEL: &str = "zh.tzf";
const VAD: &str = "silero_vad.onnx";

/// 切段: 6–15 秒之间找最安静的地方下刀。
const CUT_MIN_SECS: usize = 6;
const CUT_MAX_SECS: usize = 15;
const FRAME: usize = 320; // 20 毫秒
const SMOOTH: usize = 15; // 300 毫秒

pub fn root(home: &Path) -> PathBuf {
    home.join(".catfish").join("speech")
}

/// 装好了 → 目录。
pub fn installed(home: &Path) -> Option<PathBuf> {
    let dir = root(home);
    [ENGINE, MODEL, VAD].iter().all(|f| dir.join(f).is_file()).then_some(dir)
}

/// 启动时调一次 (放后台线程): 归档 40 MB, 首次 / 换版本时解开。
pub fn ensure_extracted(resource_dir: &Path) {
    let Ok(home) = crate::util::paths::home_env() else { return };
    let archive = super::edge_runtime::archive_in(resource_dir, ARCHIVE);
    match super::edge_runtime::sync_archive(&archive, Some(&root(Path::new(&home))), &[ENGINE, MODEL, VAD]) {
        Ok(Some(dir)) => log::info!("[speech] 小语音模型已解到 {}", dir.display()),
        Ok(None) => log::debug!("[speech] 小语音模型不用动"),
        Err(e) => log::warn!("[speech] 小语音模型没解开, 语音输入会改用会议组件包 (没装就用不了): {e:#}"),
    }
}

/// 任意采样率 → 16k (加窗 sinc, 降采样时先滤掉 8k 以上, 不然会折回来变成杂音)。
pub fn resample_16k(x: &[i16], rate: u32) -> Vec<i16> {
    if rate == RATE || rate == 0 || x.is_empty() {
        return x.to_vec();
    }
    let step = rate as f64 / RATE as f64;
    let cutoff = (1.0 / step).min(1.0);
    let half = (12.0 / cutoff).ceil() as isize;
    let n = (x.len() as f64 / step) as usize;
    (0..n)
        .map(|i| {
            let center = i as f64 * step;
            let mid = center.round() as isize;
            let (mut sum, mut weight) = (0.0, 0.0);
            for k in (mid - half).max(0)..=(mid + half).min(x.len() as isize - 1) {
                let d = k as f64 - center;
                let t = d * cutoff * std::f64::consts::PI;
                let sinc = if t.abs() < 1e-9 { 1.0 } else { t.sin() / t };
                let w = sinc * (0.5 + 0.5 * (std::f64::consts::PI * d / (half as f64 + 1.0)).cos());
                sum += w * x[k as usize] as f64;
                weight += w;
            }
            (sum / weight).round().clamp(i16::MIN as f64, i16::MAX as f64) as i16
        })
        .collect()
}

/// 在停顿处切开, 每段不超过 15 秒。接起来就是原来的录音, 一个采样不少。
pub fn cut_at_pauses(x: &[i16]) -> Vec<&[i16]> {
    let hz = RATE as usize;
    let energy: Vec<f64> = x
        .chunks(FRAME)
        .map(|f| f.iter().map(|s| (*s as f64).powi(2)).sum::<f64>() / f.len() as f64)
        .collect();
    let loud = |i: usize| -> f64 {
        let a = i.saturating_sub(SMOOTH / 2);
        let b = (i + SMOOTH / 2 + 1).min(energy.len());
        energy[a..b].iter().map(|e| e.sqrt()).sum::<f64>() / (b - a) as f64
    };
    let mut out = Vec::new();
    let mut from = 0;
    while x.len() - from > CUT_MAX_SECS * hz {
        let (a, b) = ((from + CUT_MIN_SECS * hz) / FRAME, (from + CUT_MAX_SECS * hz) / FRAME);
        let at = (a..b).min_by(|i, j| loud(*i).total_cmp(&loud(*j))).unwrap_or(b) * FRAME;
        out.push(&x[from..at]);
        from = at;
    }
    out.push(&x[from..]);
    out
}

/// 各段的字接起来: 中文直接接, 英文之间补空格。
pub fn join_text(parts: &[String]) -> String {
    let mut out = String::new();
    for p in parts.iter().map(|p| p.trim()).filter(|p| !p.is_empty()) {
        if out.chars().last().is_some_and(|c| c.is_ascii()) && p.chars().next().is_some_and(|c| c.is_ascii_alphanumeric()) {
            out.push(' ');
        }
        out.push_str(p);
    }
    out
}

fn run_engine(dir: &Path, pcm: &[i16]) -> Result<String, String> {
    let mut child = super::process::background_command(dir.join(ENGINE))
        .args(["transcribe", "--language", "zh-Hans", "--threads", "4", "--model"])
        .arg(dir.join(MODEL))
        .arg("--vad")
        .arg(dir.join(VAD))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("语音识别程序起不来: {e}"))?;
    let bytes: Vec<u8> = pcm.iter().flat_map(|s| s.to_le_bytes()).collect();
    // 程序先把录音读完才开始识别; 写失败 = 它已经退了, 原因在 stderr 里
    let wrote = child.stdin.take().map(|mut i| i.write_all(&bytes));
    let out = child.wait_with_output().map_err(|e| format!("语音识别程序异常: {e}"))?;
    if !out.status.success() || !matches!(wrote, Some(Ok(()))) {
        return Err(format!("语音识别失败: {}", String::from_utf8_lossy(&out.stderr).trim()));
    }
    serde_json::from_slice::<serde_json::Value>(&out.stdout)
        .ok()
        .and_then(|v| v["text"].as_str().map(str::to_string))
        .ok_or_else(|| "语音识别程序的输出读不懂".to_string())
}

/// 录音分片 (单声道 16 位 WAV, 采样率随设备) → 文字。没人说话返回空串。
pub fn transcribe_wavs(dir: &Path, wavs: &[PathBuf]) -> Result<String, String> {
    let mut pcm: Vec<i16> = Vec::new();
    for p in wavs {
        let mut r = hound::WavReader::open(p).map_err(|e| format!("读录音失败: {e}"))?;
        let rate = r.spec().sample_rate;
        let x = r.samples::<i16>().collect::<Result<Vec<_>, _>>().map_err(|e| format!("读录音失败: {e}"))?;
        pcm.extend(resample_16k(&x, rate));
    }
    let parts = cut_at_pauses(&pcm).into_iter().map(|c| run_engine(dir, c)).collect::<Result<Vec<_>, _>>()?;
    Ok(join_text(&parts))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(hz: f64, rate: u32, secs: f64, amp: f64) -> Vec<i16> {
        (0..(rate as f64 * secs) as usize)
            .map(|i| (amp * (2.0 * std::f64::consts::PI * hz * i as f64 / rate as f64).sin()) as i16)
            .collect()
    }

    fn rms(x: &[i16]) -> f64 {
        (x.iter().map(|s| (*s as f64).powi(2)).sum::<f64>() / x.len() as f64).sqrt()
    }

    #[test]
    fn 重采样_时长对_人声留着_高频滤掉() {
        for rate in [44_100, 48_000, 96_000, 8_000, 24_000] {
            let y = resample_16k(&tone(440.0, rate, 1.0, 10_000.0), rate);
            assert!((y.len() as i64 - 16_000).abs() <= 2, "{rate}: {}", y.len());
            assert!((rms(&y) / 7071.0 - 1.0).abs() < 0.03, "{rate}: {}", rms(&y));
        }
        // 12 kHz 在 16k 采样里存不下, 不滤会折成 4 kHz 的杂音
        assert!(rms(&resample_16k(&tone(12_000.0, 48_000, 1.0, 10_000.0), 48_000)) < 200.0);
        assert_eq!(resample_16k(&[1, 2, 3], 16_000), [1, 2, 3]);
    }

    #[test]
    fn 长录音切在停顿处_不丢一个采样() {
        let mut x = tone(300.0, RATE, 10.0, 8000.0);
        x.extend(vec![0i16; 16_000]); // 10–11 秒停顿
        x.extend(tone(300.0, RATE, 12.0, 8000.0));
        let c = cut_at_pauses(&x);
        assert_eq!(c.concat(), x);
        assert_eq!(c.len(), 2);
        let at = c[0].len() as f64 / RATE as f64;
        assert!((10.0..11.0).contains(&at), "切在 {at}");
        assert!(cut_at_pauses(&tone(300.0, RATE, 100.0, 8000.0)).iter().all(|p| p.len() <= 15 * 16_000));
        assert_eq!(cut_at_pauses(&x[..16_000]).len(), 1);
        assert_eq!(cut_at_pauses(&[]).len(), 1);
    }

    #[test]
    fn 接文字_中文不加空格_英文加() {
        let j = |v: &[&str]| join_text(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert_eq!(j(&["今天开会。", "", " 明天出差。"]), "今天开会。明天出差。");
        assert_eq!(j(&["Hello there.", "How are you?"]), "Hello there. How are you?");
        assert_eq!(j(&["发给", "Kevin"]), "发给Kevin");
        assert_eq!(j(&[]), "");
    }

    #[test]
    fn 少一个文件就不算装好() {
        let t = tempfile::tempdir().unwrap();
        let dir = root(t.path());
        std::fs::create_dir_all(&dir).unwrap();
        for f in [ENGINE, MODEL] {
            std::fs::write(dir.join(f), "x").unwrap();
        }
        assert!(installed(t.path()).is_none());
        std::fs::write(dir.join(VAD), "x").unwrap();
        assert!(installed(t.path()).is_some());
    }

    /// 真包真录音: CATFISH_SPEECH_PACK=<catfish-speech.tar.gz> CATFISH_TEST_WAV=<任意采样率单声道 wav>
    /// [CATFISH_TEST_EXPECT=<要出现的字>] cargo test --lib speech_pack -- --ignored --nocapture
    #[test]
    #[ignore]
    fn e2e_真包转写() {
        let t = tempfile::tempdir().unwrap();
        let pack = PathBuf::from(std::env::var("CATFISH_SPEECH_PACK").unwrap());
        super::super::edge_runtime::sync_archive(&pack, Some(&root(t.path())), &[ENGINE, MODEL, VAD]).unwrap().unwrap();
        // 程序被杀毒软件隔离掉: 下次启动要能补回来
        std::fs::remove_file(root(t.path()).join(ENGINE)).unwrap();
        assert!(installed(t.path()).is_none());
        super::super::edge_runtime::sync_archive(&pack, Some(&root(t.path())), &[ENGINE, MODEL, VAD]).unwrap().unwrap();
        let dir = installed(t.path()).unwrap();
        let wav = PathBuf::from(std::env::var("CATFISH_TEST_WAV").unwrap());
        let at = std::time::Instant::now();
        let text = transcribe_wavs(&dir, &[wav]).unwrap();
        println!("{:.2}s · {text}", at.elapsed().as_secs_f64());
        assert!(text.contains(&std::env::var("CATFISH_TEST_EXPECT").unwrap_or_default()));
        let quiet = t.path().join("q.wav");
        let spec = hound::WavSpec { channels: 1, sample_rate: 48_000, bits_per_sample: 16, sample_format: hound::SampleFormat::Int };
        let mut w = hound::WavWriter::create(&quiet, spec).unwrap();
        (0..96_000).for_each(|_| w.write_sample(0i16).unwrap());
        w.finalize().unwrap();
        assert_eq!(transcribe_wavs(&dir, &[quiet]).unwrap(), "");
    }
}
