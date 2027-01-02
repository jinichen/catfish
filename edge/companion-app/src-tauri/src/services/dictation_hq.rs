//! 聊天框 🎤 的高精度转写 (1.3.65): 常驻一个 meeting_asr_qwen.py --serve。
//!
//! 随包的小模型 1 秒出字, 但带口音的话错得多 (实测错字率 29%, 高精度组件 0.5%)。高精度组件每次现起要加载 ~15 秒,
//! 所以员工一按 🎤 就 [`warm`] 起它 —— 说话那几秒正好加载; 说完 [`transcribe`]。闲 5 分钟它自己退, 把 2–3 GB 内存还回去。
//! 没有显卡加速的电脑 (一般的 Windows / Intel Mac) 它会说「不合适」然后退, 这次开机就不再试。

use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use crate::services::meeting_asr::{self as asr, Installed};

/// 从要结果算起最多等这么久 (含还没加载完的时间)。
const WAIT: Duration = Duration::from_secs(90);

#[derive(Debug, serde::Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
enum Event {
    Ready,
    Unavailable { message: String },
    Error { message: String },
    Clip { id: String, text: Option<String>, error: Option<String> },
}

struct Server {
    child: Child,
    stdin: ChildStdin,
    events: Receiver<Event>,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

static SERVER: Mutex<Option<Server>> = Mutex::new(None);
static UNSUITABLE: AtomicBool = AtomicBool::new(false);
static NEXT_ID: AtomicU64 = AtomicU64::new(1);

/// 这台电脑能不能用: 装了组件, 而且没试出「不合适」。
pub fn usable(home: &Path) -> bool {
    !UNSUITABLE.load(Ordering::Relaxed) && crate::services::meeting_asr_hq::installed(home).is_some()
}

fn spawn(hq: &Installed, script: &Path, empty_cache: &Path) -> Result<Server, String> {
    // 不用 asr::offline_command: 那个会降优先级, 这里员工正等着
    std::fs::create_dir_all(empty_cache).map_err(|e| e.to_string())?;
    let mut child = crate::services::process::python_command(&hq.python)
        .arg(script)
        .arg("--serve")
        .arg("--models").arg(&hq.models)
        .env("HTTPS_PROXY", "http://127.0.0.1:9")
        .env("HTTP_PROXY", "http://127.0.0.1:9")
        .env("NO_PROXY", "")
        .env("MODELSCOPE_CACHE", empty_cache)
        .env("HF_HUB_OFFLINE", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("起高精度转写失败: {e}"))?;
    let (Some(stdin), Some(stdout)) = (child.stdin.take(), child.stdout.take()) else {
        let _ = child.kill();
        return Err("起高精度转写失败: 没有管道".into());
    };
    let (tx, events) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Ok(ev) = serde_json::from_str(line.trim()) {
                if tx.send(ev).is_err() {
                    break;
                }
            }
        }
    });
    Ok(Server { child, stdin, events })
}

fn ensure<'a>(slot: &'a mut Option<Server>, hq: &Installed, script: &Path, empty_cache: &Path) -> Result<&'a mut Server, String> {
    // 闲久了它自己退了 → 重起
    if slot.as_mut().is_some_and(|s| !matches!(s.child.try_wait(), Ok(None))) {
        *slot = None;
    }
    if slot.is_none() {
        *slot = Some(spawn(hq, script, empty_cache)?);
    }
    slot.as_mut().ok_or_else(|| "高精度转写没起来".into())
}

/// 提前加载。正在转上一段时它本来就在, 不等锁 (不能卡住「开始录音」)。
pub fn warm(home: &Path, script: &Path) {
    let Some(hq) = crate::services::meeting_asr_hq::installed(home) else { return };
    if UNSUITABLE.load(Ordering::Relaxed) {
        return;
    }
    if let Ok(mut slot) = SERVER.try_lock() {
        if let Err(e) = ensure(&mut slot, &hq, script, &asr::root(home).join(".empty-cache")) {
            log::warn!("[speech] {e}");
        }
    }
}

/// 一段录音 → 文字。阻塞。
pub fn transcribe(home: &Path, script: &Path, dir: &Path) -> Result<String, String> {
    let hq = crate::services::meeting_asr_hq::installed(home).ok_or("高精度组件还没装")?;
    let mut slot = SERVER.lock().unwrap_or_else(|e| e.into_inner());
    let r = request(ensure(&mut slot, &hq, script, &asr::root(home).join(".empty-cache"))?, dir, WAIT);
    if let Err((_, true)) = &r {
        *slot = None;
    }
    r.map_err(|(why, _)| why)
}

/// 出错时第二项 = 这个进程不能再用了。
fn request(server: &mut Server, dir: &Path, wait: Duration) -> Result<String, (String, bool)> {
    let want = NEXT_ID.fetch_add(1, Ordering::Relaxed).to_string();
    let line = serde_json::json!({ "id": want, "dir": dir }).to_string() + "\n";
    // 写不进去 = 它已经退了; 退之前说过的话还在 events 里, 接着往下读能拿到原因
    let _ = server.stdin.write_all(line.as_bytes()).and_then(|_| server.stdin.flush());
    let deadline = Instant::now() + wait;
    loop {
        match server.events.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
            Ok(Event::Ready) => {}
            Ok(Event::Unavailable { message }) => {
                UNSUITABLE.store(true, Ordering::Relaxed);
                return Err((format!("这台电脑不用高精度转写: {message}"), true));
            }
            Ok(Event::Error { message }) => return Err((message, true)),
            Ok(Event::Clip { id, text, error }) if id == want => {
                return match (text, error) {
                    (Some(t), _) => Ok(t.trim().to_string()),
                    (None, e) => Err((e.unwrap_or_else(|| "没有结果".into()), false)),
                };
            }
            Ok(Event::Clip { .. }) => {}
            Err(RecvTimeoutError::Timeout) => return Err(("高精度转写太久没出来".into(), true)),
            Err(RecvTimeoutError::Disconnected) => return Err(("高精度转写进程退出了".into(), true)),
        }
    }
}

/// 会议要用同一个大模型 / 要重装组件时先让出来 (内存不叠加, Windows 上文件也不占着)。
pub fn release() {
    *SERVER.lock().unwrap_or_else(|e| e.into_inner()) = None;
}

#[cfg(test)]
#[path = "dictation_hq_tests.rs"]
mod tests;
