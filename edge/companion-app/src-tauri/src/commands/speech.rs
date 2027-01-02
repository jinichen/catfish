//! 语音输入 (聊天 🎤) + 上传音频转文字 —— 10/1 改版。
//!
//! 原来是"起 brew 装的 ffmpeg 录音 (avfoundation 写死设备 `:0`, 最长 5 分钟) +
//! whisper.cpp small/medium 转文字"。ffmpeg / whisper-cli / 模型都不在安装包里, 客户机上
//! 根本跑不起来; `:0` 在开发机上是 iPhone 连续互通麦克风; whisper small 中文会议集
//! 字错率 ~25% (FunASR ~7%)。林舟 10/1 拍板: 并入会议功能, 删掉 whisper。
//!
//! 现在:
//!   录音 = services::meeting_recorder (进程内 cpal, 系统默认麦克风, 10 分钟上限)
//!   转写 (上传的录音) = 会议组件包 (FunASR) 的 meeting_asr.py, `--speakers 0` 不分说话人
//!   解码 = macOS 自带 afconvert / Windows 组件包里的 PyAV (上传的 mp3 / m4a / 视频音轨 → 16k wav)
//!
//! 10/2: Windows 也开了 (原来非 macOS 一律"只支持 macOS")。录音本来就是 cpal 跨平台,
//! 缺的只是 Windows 版会议组件包和解码 —— 见 scripts/build-meeting-asr-pack.sh。
//!
//! 命令名和返回形状不变, 聊天输入框一行不用改。(录屏学习的旁白原来也用它, 10/20 录屏学习拿掉。)
//!
//! 1.3.64: 聊天框 🎤 改用随包的小模型 (services::speech_pack) —— 不用先装 2 GB 的会议组件包,
//! 说完不到 1 秒出字 (原来每次要先加载模型, 6 秒的话等 ~18 秒)。小模型不在 (被杀毒软件隔离 /
//! 开发构建没解过) 而会议组件包装了的, 照旧用会议组件包。上传的录音、会议转写不变;
//! 外语练习的中 / 英文装了会议组件包就还用它 (读错要听得出来), 没装才用小模型。
//!
//! 1.3.65: 小模型带口音的话错得多 (实测 29%), 聊天框分两步 —— [`speech_stop_quick`] 先给小模型的字,
//! [`speech_refine`] 再给更准的: 装了高精度组件、电脑又跑得动的重转一遍 (services::dictation_hq)。返回 None 时
//! 界面只把文字发给员工当前选的模型改同音字 (src/lib/speechFix.ts)。更准的没出来就用原来的, 不报错。
//!
//! ⚠ 录音器全局只有一个, 会议录音也用它: 停 / 取消前先确认在录的是**语音输入自己的
//! 目录**, 绝不能把一场正在录的会议停掉。

use tauri::Window;

#[cfg(any(target_os = "macos", windows))]
mod imp {
    use std::path::{Path, PathBuf};

    use crate::services::meeting_asr::{self as asr, AudioInput, TranscribeArgs};
    use crate::services::meeting_recorder as rec;
    use crate::services::{dictation_hq, meeting_audio, meeting_store, speech_pack};

    /// 语音输入最长 10 分钟 (说一段话, 不是开会)。
    const DICTATE_MAX_SECS: u32 = 600;

    pub(super) fn dictate_dir() -> PathBuf {
        std::env::temp_dir().join("catfish-dictate")
    }

    fn is_dictating() -> bool {
        rec::status().dir.as_deref() == Some(dictate_dir().display().to_string().as_str())
    }

    pub(super) fn need_asr() -> Result<asr::Installed, String> {
        asr::installed(&meeting_store::home()?)
            .ok_or_else(|| "语音转文字要先在「会议」页下载并安装会议组件包 (一次就好)".to_string())
    }

    /// 能不能转语音输入: 小模型或者会议组件包, 有一个就行。
    fn need_dictation() -> Result<(), String> {
        let home = meeting_store::home()?;
        if speech_pack::installed(&home).is_some() || asr::installed(&home).is_some() {
            return Ok(());
        }
        Err("语音识别的程序不在 (可能被杀毒软件拦了)。重开一次鲶鱼会自动补上; 还不行就把鲶鱼加进杀毒软件的信任名单".into())
    }

    /// 一段话 → 文字。小模型出错时, 装了会议组件包的再用它转一遍 (话已经说完了, 别让员工重说)。
    fn dictation_text(dir: &Path) -> Result<String, String> {
        let home = meeting_store::home()?;
        let Some(pack) = speech_pack::installed(&home) else {
            return transcribe(AudioInput::Dir(dir));
        };
        match speech_pack::transcribe_wavs(&pack, &meeting_audio::list_segments(dir)) {
            Ok(t) if t.is_empty() => Err("没识别出文字 (音频太短 / 没有人声?)".into()),
            Ok(t) => Ok(t),
            Err(e) if asr::installed(&home).is_some() => {
                log::warn!("[speech] 小模型没转成, 改用会议组件包: {e}");
                transcribe(AudioInput::Dir(dir))
            }
            Err(e) => Err(e),
        }
    }

    pub(super) fn start() -> Result<(), String> {
        need_dictation()?;
        let st = rec::status();
        if st.recording {
            return Err(if is_dictating() { "已经在录音中, 先停止".into() } else { "会议正在录音, 结束会议录音后再用语音输入".into() });
        }
        let dir = dictate_dir();
        let _ = std::fs::remove_dir_all(&dir);
        rec::start(&dir, None, DICTATE_MAX_SECS, DICTATE_MAX_SECS, None)?;
        sweep_clips();
        // 趁员工说话把高精度模型加载好
        if let Some((home, script)) = refiner() {
            dictation_hq::warm(&home, &script);
        }
        Ok(())
    }

    const CLIP_PREFIX: &str = "catfish-dictate-clip-";

    fn clip_dir(clip: &str) -> Result<PathBuf, String> {
        if clip.is_empty() || !clip.bytes().all(|b| b.is_ascii_digit()) {
            return Err("录音编号不对".into());
        }
        Ok(std::env::temp_dir().join(format!("{CLIP_PREFIX}{clip}")))
    }

    /// 上次没来得及核对就关了鲶鱼的, 录音别一直留在电脑上。
    fn sweep_clips() {
        for e in std::fs::read_dir(std::env::temp_dir()).into_iter().flatten().flatten() {
            let old = || e.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.elapsed().ok()).is_some_and(|d| d.as_secs() > 3600);
            if e.file_name().to_string_lossy().starts_with(CLIP_PREFIX) && old() {
                let _ = std::fs::remove_dir_all(e.path());
            }
        }
    }

    /// 高精度组件现在能不能用 (会议正在转写时不抢内存)。
    fn refiner() -> Option<(PathBuf, PathBuf)> {
        let home = meeting_store::home().ok()?;
        if !dictation_hq::usable(&home) || super::super::meeting_asr_cmd::transcribing() {
            return None;
        }
        Some((home, super::super::file_parse_env::find_script("meeting_asr_qwen.py").ok()?))
    }

    /// 停录音, 先给小模型的字; 录音留着给 [`refine`]。
    pub(super) fn stop_quick() -> Result<super::Dictated, String> {
        let clip = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0).to_string();
        let kept = clip_dir(&clip)?;
        let can_refine = refiner().is_some();
        let text = stop_and(|dir| {
            let text = dictation_text(dir);
            // 小模型一个字没听出来, 高精度的也许能
            if (text.is_ok() || can_refine) && std::fs::rename(dir, &kept).is_ok() {
                return Ok(text.unwrap_or_default());
            }
            text
        })?;
        Ok(super::Dictated { text, clip })
    }

    /// 高精度组件重转一遍; None = 用不了 / 没转成。录音用完就删。
    pub(super) fn refine(clip: &str) -> Result<Option<String>, String> {
        let dir = clip_dir(clip)?;
        let text = refiner().and_then(|(home, script)| match dictation_hq::transcribe(&home, &script, &dir) {
            Ok(t) if !t.is_empty() => Some(t),
            Ok(_) => None,
            Err(e) => {
                log::warn!("[speech] 高精度没转成: {e}");
                None
            }
        });
        let _ = std::fs::remove_dir_all(&dir);
        Ok(text)
    }

    /// 停录音并转写; 阻塞 (调用方放 spawn_blocking)。
    pub(super) fn stop_and_transcribe() -> Result<String, String> {
        stop_and(dictation_text)
    }

    fn stop_and(to_text: impl FnOnce(&Path) -> Result<String, String>) -> Result<String, String> {
        if !is_dictating() {
            return Err("没在语音输入".into());
        }
        let sum = rec::stop()?.ok_or("没在录音")?;
        let dir = dictate_dir();
        let result = (|| {
            if sum.seconds < 0.5 {
                return Err("录音太短".to_string());
            }
            to_text(&dir)
        })();
        let _ = std::fs::remove_dir_all(&dir);
        result
    }

    /// 学习外语 (11/18): 按语言转 —— 中文 / 英语走默认组件, 别的语言 (日语…) 走高精度组件 (Qwen3-ASR)。
    pub(super) fn stop_and_transcribe_lang(language: &str) -> Result<String, String> {
        use crate::services::meeting_asr_hq as hq;
        if !hq::clip_needs_hq(language) {
            return stop_and(|dir| match need_asr() {
                Ok(_) => transcribe(AudioInput::Dir(dir)),
                Err(_) => dictation_text(dir),
            });
        }
        let home = meeting_store::home()?;
        let Some(inst) = hq::installed(&home) else {
            let _ = cancel();
            return Err("日语等外语的语音转文字要先在「会议」页装「高精度转写组件」(一次就好); 也可以先打字".into());
        };
        if !is_dictating() {
            return Err("没在语音输入".into());
        }
        let sum = rec::stop()?.ok_or("没在录音")?;
        let dir = dictate_dir();
        let result = (|| {
            if sum.seconds < 0.5 {
                return Err("录音太短".to_string());
            }
            let script = super::super::file_parse_env::find_script("meeting_asr_qwen.py")?;
            let out = std::env::temp_dir().join(format!("catfish-stt-lang-{}.json", std::process::id()));
            let r = hq::transcribe_clip(&inst, &script, &dir, language, &out, &asr::root(&home).join(".empty-cache"));
            let _ = std::fs::remove_file(&out);
            r
        })();
        let _ = std::fs::remove_dir_all(&dir);
        let text = result?;
        if text.is_empty() {
            return Err("没识别出文字 (音频太短 / 没有人声?)".into());
        }
        Ok(text)
    }

    pub(super) fn cancel() -> Result<(), String> {
        if is_dictating() {
            rec::stop()?;
        }
        let _ = std::fs::remove_dir_all(dictate_dir());
        Ok(())
    }

    /// 不分说话人的整段转写 → 文字。
    pub(super) fn transcribe(audio: AudioInput) -> Result<String, String> {
        let inst = need_asr()?;
        let home = meeting_store::home()?;
        let script = super::super::file_parse_env::find_script("meeting_asr.py")?;
        let out = std::env::temp_dir().join(format!("catfish-stt-{}.json", std::process::id()));
        let args = TranscribeArgs { script: &script, audio, out: &out, speakers: 0, local_speakers: 0, hotwords: &[] };
        let r = asr::transcribe(&inst, &args, &asr::root(&home).join(".empty-cache"), |_| {})
            .and_then(|_| asr::read_text(&out));
        let _ = std::fs::remove_file(&out);
        let text = r?;
        if text.is_empty() {
            return Err("没识别出文字 (音频太短 / 没有人声?)".into());
        }
        Ok(text)
    }

    /// 上传的音频: base64 → 原文件 → afconvert 16k wav → 转写。返回 (文字, 时长秒)。
    pub(super) fn transcribe_bytes(bytes: &[u8], filename: &str) -> Result<(String, Option<f64>), String> {
        let ext = Path::new(filename).extension().and_then(|e| e.to_str()).unwrap_or("bin").to_lowercase();
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let raw = std::env::temp_dir().join(format!("catfish-audio-raw-{stamp}.{ext}"));
        std::fs::write(&raw, bytes).map_err(|e| format!("写临时文件失败: {e}"))?;
        transcribe_file(raw)
    }

    /// 已经在磁盘上的原音频 (10/14 分块上传) → 16k wav → 转写。`raw` 用完删掉。
    pub(super) fn transcribe_file(raw: PathBuf) -> Result<(String, Option<f64>), String> {
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let wav = std::env::temp_dir().join(format!("catfish-audio-{stamp}.wav"));
        let inst = match need_asr() {
            Ok(i) => i,
            Err(e) => {
                let _ = std::fs::remove_file(&raw);
                return Err(e);
            }
        };
        let script = super::super::file_parse_env::find_script("meeting_asr.py")?;
        let r = asr::decode_to_wav16k(&inst, &script, &raw, &wav).and_then(|_| {
            let secs = hound::WavReader::open(&wav)
                .ok()
                .map(|r| r.duration() as f64 / r.spec().sample_rate.max(1) as f64);
            transcribe(AudioInput::File(&wav)).map(|t| (t, secs))
        });
        let _ = std::fs::remove_file(&raw);
        let _ = std::fs::remove_file(&wav);
        r
    }
}

#[derive(Debug, serde::Serialize)]
pub struct TranscribeResult {
    pub text: String,
    pub duration_sec: Option<f64>,
    pub original_filename: String,
}

#[cfg(not(any(target_os = "macos", windows)))]
const UNSUPPORTED: &str = "语音转文字目前只支持 macOS / Windows";

#[tauri::command]
pub fn speech_start_recording(_window: Window) -> Result<(), String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        imp::start()
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        Err(UNSUPPORTED.into())
    }
}

#[tauri::command]
pub async fn speech_stop_and_transcribe(_window: Window) -> Result<String, String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        let text = tauri::async_runtime::spawn_blocking(imp::stop_and_transcribe)
            .await
            .map_err(|e| format!("转写任务异常: {e}"))??;
        log::info!("speech_stop_and_transcribe: ✅ 识别 {} 字", text.chars().count());
        Ok(text)
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        Err(UNSUPPORTED.into())
    }
}

/// 聊天框 🎤 第一步的结果。`text` 可能是空的 (小模型没听出来, 等第二步)。
#[derive(Debug, serde::Serialize)]
pub struct Dictated {
    pub text: String,
    pub clip: String,
}

/// 聊天框 🎤: 停录音, 先给小模型的字 (不到 1 秒)。
#[tauri::command]
pub async fn speech_stop_quick(_window: Window) -> Result<Dictated, String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        let d = tauri::async_runtime::spawn_blocking(imp::stop_quick)
            .await
            .map_err(|e| format!("转写任务异常: {e}"))??;
        log::info!("[speech] 小模型 {} 字", d.text.chars().count());
        Ok(d)
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        Err(UNSUPPORTED.into())
    }
}

/// 聊天框 🎤 第二步: 高精度组件重转的文字。None = 用不了 / 没转成。
#[tauri::command]
pub async fn speech_refine(_window: Window, clip: String) -> Result<Option<String>, String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        let started = std::time::Instant::now();
        let better = tauri::async_runtime::spawn_blocking(move || imp::refine(&clip))
            .await
            .map_err(|e| format!("转写任务异常: {e}"))??;
        if let Some(t) = &better {
            log::info!("[speech] 高精度 {} 字 · {:.1}s", t.chars().count(), started.elapsed().as_secs_f64());
        }
        Ok(better)
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = clip;
        Ok(None)
    }
}

/// 学习外语 (11/18 第 5 步): 停录音并按语言转写 (en / ja / ko …)。中文 / 英语跟 speech_stop_and_transcribe 一样。
#[tauri::command]
pub async fn speech_stop_and_transcribe_lang(_window: Window, language: String) -> Result<String, String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        tauri::async_runtime::spawn_blocking(move || imp::stop_and_transcribe_lang(&language))
            .await
            .map_err(|e| format!("转写任务异常: {e}"))?
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = language;
        Err(UNSUPPORTED.into())
    }
}

#[tauri::command]
pub fn speech_cancel_recording(_window: Window) -> Result<(), String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        imp::cancel()
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        Ok(())
    }
}

/// 拖进聊天框的音频文件转文字。mp3 / m4a / aac / flac / opus / wav / aiff, 以及
/// mp4 / mov 的音轨 (afconvert 实测都能解)。
#[tauri::command]
pub async fn transcribe_audio_from_b64(
    _window: Window,
    file_b64: String,
    filename: String,
) -> Result<TranscribeResult, String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        use base64::Engine;
        let bytes = base64::engine::general_purpose::STANDARD
            .decode(file_b64.trim())
            .map_err(|e| format!("base64 解码失败: {e}"))?;
        if bytes.len() < 1024 {
            return Err(format!("音频文件过小 ({} bytes), 不像有效音频", bytes.len()));
        }
        let name = filename.clone();
        log::info!("transcribe_audio_from_b64: {name} ({} KB)", bytes.len() / 1024);
        let (text, duration_sec) = tauri::async_runtime::spawn_blocking(move || imp::transcribe_bytes(&bytes, &name))
            .await
            .map_err(|e| format!("转写任务异常: {e}"))??;
        Ok(TranscribeResult { text, duration_sec, original_filename: filename })
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = (file_b64, filename);
        Err(UNSUPPORTED.into())
    }
}

/// 10/14: 分块传上来的音频 (见 upload_stage.rs), 上限 200MB, 不再整份 base64 过 IPC。
#[tauri::command(rename_all = "camelCase")]
pub async fn transcribe_audio_from_staged(
    _window: Window,
    upload_id: String,
    filename: String,
) -> Result<TranscribeResult, String> {
    #[cfg(any(target_os = "macos", windows))]
    {
        let raw = super::upload_stage::take_path(&upload_id, &filename)?;
        let size = std::fs::metadata(&raw).map(|m| m.len()).unwrap_or(0);
        if size < 1024 {
            let _ = std::fs::remove_file(&raw);
            return Err(format!("音频文件过小 ({size} bytes), 不像有效音频"));
        }
        log::info!("transcribe_audio_from_staged: {filename} ({} KB)", size / 1024);
        let (text, duration_sec) = tauri::async_runtime::spawn_blocking(move || imp::transcribe_file(raw))
            .await
            .map_err(|e| format!("转写任务异常: {e}"))??;
        Ok(TranscribeResult { text, duration_sec, original_filename: filename })
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = (upload_id, filename);
        Err(UNSUPPORTED.into())
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::imp;
    use std::path::PathBuf;

    /// 真包: 装进临时 HOME → 上传一个 m4a (afconvert 解码) → 不分说话人转写。默认跳过。
    ///   CATFISH_MEETING_PACK=<包> CATFISH_TEST_M4A=<m4a> CATFISH_BASE_PYTHON=<python3.11> \
    ///   cargo test --lib commands::speech::tests -- --ignored --nocapture --test-threads=1
    #[test]
    #[ignore]
    fn e2e_upload_m4a_transcribes_without_whisper() {
        let pack = PathBuf::from(std::env::var("CATFISH_MEETING_PACK").unwrap());
        let m4a = std::fs::read(std::env::var("CATFISH_TEST_M4A").unwrap()).unwrap();
        // 新包自带 Python 3.11; 只有老包才要 CATFISH_BASE_PYTHON
        let base = std::env::var("CATFISH_BASE_PYTHON").ok().map(PathBuf::from);
        let home = tempfile::tempdir().unwrap();
        crate::services::meeting_asr::install(&pack, home.path(), base.as_deref(), |_| {}).unwrap();
        std::env::set_var("HOME", home.path());

        let t = std::time::Instant::now();
        let (text, secs) = imp::transcribe_bytes(&m4a, "memo.m4a").unwrap();
        println!("m4a {secs:?}s → {:.1}s · {text}", t.elapsed().as_secs_f64());
        assert!(text.chars().count() > 5);
        assert!(secs.unwrap() > 1.0);

        // 不认识的格式要给人话, 不是一串 afconvert 报错
        let err = imp::transcribe_bytes(&vec![7u8; 4096], "x.m4a").unwrap_err();
        assert!(err.contains("音频解码"), "{err}");
    }

    /// 会议在录时, 语音输入不能开、更不能把会议停掉。默认跳过 (要真麦克风 + 装好的包)。
    #[test]
    #[ignore]
    fn dictation_never_stops_a_meeting_recording() {
        let meeting = tempfile::tempdir().unwrap();
        crate::services::meeting_recorder::start(meeting.path(), None, 300, 3600, None).unwrap();
        // 没装包的机器 start 会先报"要安装组件包", 装了的报"会议正在录音"; 两种都不能开录
        assert!(imp::start().is_err());
        assert!(imp::stop_and_transcribe().unwrap_err().contains("没在语音输入"));
        imp::cancel().unwrap();
        assert!(crate::services::meeting_recorder::status().recording, "会议录音被语音输入停掉了");
        crate::services::meeting_recorder::stop().unwrap();
    }
}
