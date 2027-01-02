use super::*;
use std::path::PathBuf;

/// 假脚本冒充 meeting_asr_qwen.py --serve。
fn fake(tmp: &Path, body: &str) -> Option<Server> {
    let python = ["python3", "python"].iter().find(|p| {
        crate::services::process::background_command(p).arg("-c").arg("import json").output().is_ok_and(|o| o.status.success())
    })?;
    let script = tmp.join("fake.py");
    std::fs::write(&script, format!("import json,sys,time\ndef out(**k):\n    print(json.dumps(k), flush=True)\n{body}")).unwrap();
    let hq = Installed { version: "1".into(), python: PathBuf::from(python), models: tmp.to_path_buf() };
    Some(spawn(&hq, &script, &tmp.join("cache")).unwrap())
}

const LONG: Duration = Duration::from_secs(20);

#[test]
fn 先加载后转_一个进程接着转几段_坏的一段不影响下一段() {
    let tmp = tempfile::tempdir().unwrap();
    let Some(mut s) = fake(tmp.path(), r#"
time.sleep(0.3)
out(event="ready")
for line in sys.stdin:
    r = json.loads(line)
    if r["dir"].endswith("bad"):
        out(event="clip", id=r["id"], error="读不了")
    else:
        out(event="clip", id="别人的", text="不是这段")
        out(event="clip", id=r["id"], text=" 差旅费 ")
"#) else { return };
    assert_eq!(request(&mut s, Path::new("a"), LONG).unwrap(), "差旅费");
    assert_eq!(request(&mut s, Path::new("bad"), LONG).unwrap_err(), ("读不了".to_string(), false));
    assert_eq!(request(&mut s, Path::new("b"), LONG).unwrap(), "差旅费");
}

#[test]
fn 进程退了或太久没结果_都报错_并且不再用这个进程() {
    let tmp = tempfile::tempdir().unwrap();
    let Some(mut s) = fake(tmp.path(), "sys.exit(0)\n") else { return };
    assert!(request(&mut s, Path::new("a"), LONG).unwrap_err().1);
    let mut s = fake(tmp.path(), "time.sleep(30)\n").unwrap();
    let t = Instant::now();
    assert!(request(&mut s, Path::new("a"), Duration::from_millis(300)).unwrap_err().1);
    assert!(t.elapsed() < Duration::from_secs(5));
}

#[test]
fn 没有显卡加速的电脑_说不合适就不再试() {
    let tmp = tempfile::tempdir().unwrap();
    let Some(mut s) = fake(tmp.path(), "out(event=\"unavailable\", message=\"没有显卡加速\")\n") else { return };
    let (why, dead) = request(&mut s, Path::new("a"), LONG).unwrap_err();
    assert!(why.contains("没有显卡加速") && dead);
    assert!(UNSUITABLE.swap(false, Ordering::Relaxed));
}

/// 真组件: CATFISH_TEST_CLIPS=<放 seg-*.wav 的目录> cargo test --lib 真组件_ -- --ignored --nocapture
#[test]
#[ignore]
fn 真组件_冷启动和接着转() {
    let home = PathBuf::from(std::env::var("CATFISH_TEST_HOME").unwrap());
    let script = Path::new(env!("CARGO_MANIFEST_DIR")).join("scripts/meeting_asr_qwen.py");
    let dir = PathBuf::from(std::env::var("CATFISH_TEST_CLIPS").unwrap());
    warm(&home, &script);
    for _ in 0..3 {
        let t = Instant::now();
        let text = transcribe(&home, &script, &dir).unwrap();
        println!("{:.1}s {text}", t.elapsed().as_secs_f64());
        assert!(!text.is_empty());
    }
    release();
}
