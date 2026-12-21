/**
 * 一场会议的详情 (10/1): 按状态走 —— 待转写 → 转写中 → 已转写 (改说话人名 / 看转写 / 纪要)。
 */
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import {
  formatClock,
  meetingDelete,
  meetingMinutes,
  meetingSetSpeakers,
  meetingSpeakers,
  meetingHqStatus,
  meetingTranscribe,
  meetingTranscribeHq,
  meetingTranscribePhase,
  meetingTranscript,
  onHqInstallProgress,
  onTranscribeProgress,
  type AsrStatus,
  type HqStatus,
  type MeetingMeta,
  type Transcript,
} from "../../lib/tauri_meeting";
import { CheckCircle } from "@phosphor-icons/react";

import { Ico } from "../../components/icons";
import { Btn, cardStyle, ErrorLine, inputStyle } from "../Collab/roomLinkUi";
import AsrSetup from "./AsrSetup";
import LiveAssist, { LiveNotes } from "./LiveAssist";
import MinutesView from "./MinutesView";
import TranscriptView from "./TranscriptView";
import { sampleSegment, toggleClip } from "./meetingPlayer";
import { estimatePercent, STATUS_LABEL } from "./meetingHelpers";

const PHASE_LABEL: Record<string, string> = {
  starting: "启动中",
  loading: "加载模型",
  preparing: "拼接录音",
  recognizing: "识别中",
  refining: "精细识别 (Qwen3)",
  writing: "写结果",
};
const SPK_COLORS = ["#0E6169", "#F0703A", "#6B5BD2", "#2F8F4E", "#B5476B", "#8A6D1F"];

export default function MeetingDetail({
  meta,
  asr,
  onChanged,
  onDeleted,
}: {
  meta: MeetingMeta;
  asr: AsrStatus;
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const [phase, setPhase] = useState<{ phase: string; audio?: number | null; done?: number | null; total?: number | null } | null>(null);
  // 11/17 高精度转写组件 (Qwen3-ASR, 可选)。12/21 (「两种转写同时存在不合理」): 只留一个「重新转写」,
  // 装了高精度才在点开后让选普通 / 高精度; 没装就直接普通转写, 下载入口挪到会议页左栏 (AsrHqOffer)
  const [hq, setHq] = useState<HqStatus | null>(null);
  const [redoChoice, setRedoChoice] = useState(false);
  useEffect(() => {
    const loadHq = () => void meetingHqStatus().then(setHq).catch(() => setHq(null));
    loadHq();
    // 左栏装好高精度组件后, 这里不用重开会议就能选
    const un = onHqInstallProgress((p) => { if (p.done && !p.error) loadHq(); });
    return () => void un.then((f) => f());
  }, []);
  const [elapsed, setElapsed] = useState(0);
  const [notesTick, setNotesTick] = useState(0);   // 会后改了会中小鲶的条目 → 纪要重读
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const dirty = useRef(false);
  const [speakersOpen, setSpeakersOpen] = useState(true);
  const [tab, setTabState] = useState<"minutes" | "transcript">("minutes");
  // 11/24: 内容区一个滚动框, 纪要 / 转写各记各的位置 —— 切走时记下, 切回来摆回去
  const scrollRef = useRef<HTMLDivElement>(null);
  const tabScroll = useRef<Record<string, number>>({});
  const setTab = (t: "minutes" | "transcript") => {
    const el = scrollRef.current;
    if (el) tabScroll.current[tab] = el.scrollTop;
    setTabState(t);
  };
  // 切过去那一刻 (画到屏幕之前) 摆回这个页上次的位置; 没看过的页从顶上开始
  useLayoutEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = tabScroll.current[tab] ?? 0;
  }, [tab]);
  // 删除点两下: Tauri WebView 里 window.confirm() 静默返回 null (CronJobsCard 7/6 记过), 跟模板删除同一个做法
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const started = useRef<number>(0);

  useEffect(() => {
    setTranscript(null);
    setError(null);
    setSaved(false);
    setConfirmDelete(false);
    // 换了一场会议: 回到纪要、从顶上看, 上一场记的滚动位置作废
    setTabState("minutes");
    tabScroll.current = {};
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
    dirty.current = false;
    if (meta.status === "transcribed") {
      meetingTranscript(meta.id).then(setTranscript).catch((e) => setError(String(e)));
      // 展开 / 收起在打开这场会议时定一次: 没起过名字、也还没生成纪要才展开 (生成前改名, 负责人更准);
      // 不能跟着输入实时算, 不然填下第一个名字那栏就收起来了
      void Promise.all([
        meetingSpeakers(meta.id).catch((): Record<string, string> => ({})),
        meetingMinutes(meta.id).catch(() => null),
      ]).then(([n, m]) => {
        setNames(n);
        setSpeakersOpen(!m && !Object.values(n).some((v) => v.trim()));
      });
    }
  }, [meta.id, meta.status]);

  // onChanged 每次渲染都是新函数 (MeetingTab 里的箭头函数): 放 ref 里, 订阅不跟着它反复退订 / 重订 —— 重订的空当会漏进度事件
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  useEffect(() => {
    const un = onTranscribeProgress((p) => {
      if (p.id !== meta.id) return;
      if (p.done) {
        setPhase(null);
        if (p.error) setError(p.error);
        onChangedRef.current();
      } else {
        if (!started.current) started.current = Date.now();
        setPhase((cur) => ({ phase: p.phase, audio: p.duration_secs ?? cur?.audio }));
      }
    });
    return () => void un.then((f) => f());
  }, [meta.id]);

  // 11/17 (林舟「一直挂在准备中, 是卡住了吗」): 事件会漏 (切走再回来、重订的空当), 转写中每 3 秒也问一次后端到哪一步了;
  // 已用时间也按后端的开始时间算, 切回来不从 0 数
  useEffect(() => {
    if (meta.status !== "transcribing") return;
    let stop = false;
    const poll = () => void meetingTranscribePhase(meta.id).then((p) => {
      if (stop || !p) return;
      started.current = Date.now() - p.elapsed_secs * 1000;
      setPhase((cur) => ({ phase: p.phase, audio: p.duration_secs ?? cur?.audio, done: p.done, total: p.total }));
    }).catch(() => undefined);
    poll();
    const t = window.setInterval(poll, 3000);
    const tick = window.setInterval(() => started.current && setElapsed((Date.now() - started.current) / 1000), 1000);
    return () => { stop = true; window.clearInterval(t); window.clearInterval(tick); };
  }, [meta.id, meta.status]);

  async function transcribe() {
    setError(null);
    started.current = Date.now();
    try {
      await meetingTranscribe(meta.id);
      onChanged();
    } catch (e) {
      setError(String(e));
    }
  }

  async function transcribeHq() {
    setError(null);
    started.current = Date.now();
    try {
      await meetingTranscribeHq(meta.id);
      onChanged();
    } catch (e) {
      setError(String(e));
    }
  }

  async function remove() {
    if (!confirmDelete) {
      setConfirmDelete(true);
      window.setTimeout(() => setConfirmDelete(false), 4000);
      return;
    }
    setConfirmDelete(false);
    setDeleting(true);
    setError(null);
    try {
      await meetingDelete(meta.id);
      onDeleted();
    } catch (e) {
      setError(String(e));
    } finally {
      setDeleting(false);
    }
  }

  async function saveNames() {
    if (!dirty.current) return;
    dirty.current = false;
    try {
      await meetingSetSpeakers(meta.id, names);
      setSaved(true);
    } catch (e) {
      setError(String(e));
    }
  }

  const busyNow = meta.status === "recording" || meta.status === "transcribing";
  const head = (
    <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        {/* 11/24: 标题和时间并成一行, 固定头部压矮 */}
        <div style={{ display: "flex", alignItems: "baseline", gap: 12, minWidth: 0 }}>
          <h3 style={{ margin: 0, fontSize: "var(--text-md)", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 }}
              title={meta.title}>{meta.title}</h3>
          <span style={{ fontSize: 12, color: "var(--catfish-text-muted)", whiteSpace: "nowrap", flexShrink: 0 }}>
            {meta.created_at.slice(0, 16).replace("T", " ")} · {formatClock(meta.duration_secs)} · {meta.attendees} 人 · {STATUS_LABEL[meta.status]}
          </span>
        </div>
        {confirmDelete && (
          <div style={{ fontSize: 12, color: "var(--catfish-danger, #d9534f)", marginTop: 4 }}>
            录音、转写、纪要都会删掉, 找不回来; 已「存进知识库」的那份不受影响。确定的话再点一次。
          </div>
        )}
      </div>
      <span title={busyNow ? "录音 / 转写中不能删" : "删除这场会议"}>
        <Btn kind="ghost" disabled={deleting || busyNow} onClick={() => void remove()}>
          {deleting ? "删除中…" : confirmDelete ? "再点一次确认删除" : "删除"}
        </Btn>
      </span>
    </div>
  );

  let body = null;
  let fixed = null;
  if (meta.status === "recording") {
    // 11/15 会中小鲶: 实时文字 + 问小鲶 + 主动提示
    body = <LiveAssist meta={meta} />;
  } else if (meta.status === "recorded" || meta.status === "failed") {
    body = asr.installed ? (
      <>
        {meta.status === "failed" && meta.error && <ErrorLine>上次转写失败: {meta.error}</ErrorLine>}
        {/* 一屏一个实色主按钮 (左栏的「开始录音」), 这里用描边 */}
        <Btn kind="ghost" disabled={asr.transcribing} onClick={() => void transcribe()}>
          {asr.transcribing ? "有别的会议在转写, 稍等" : meta.status === "failed" ? "重新转写" : "开始转写"}
        </Btn>
        <div style={{ fontSize: 11, color: "var(--catfish-text-muted)" }}>
          在本机转写, 大约是会议时长的 1/8 (一小时会议约 8 分钟), 期间可以照常用电脑。
        </div>
      </>
    ) : (
      <AsrSetup status={asr} onReady={onChanged} />
    );
  } else if (meta.status === "transcribing") {
    const pct = estimatePercent(elapsed, phase?.audio ?? meta.duration_secs);
    body = (
      <div style={{ fontSize: 13 }}>
        转写中 · {PHASE_LABEL[phase?.phase ?? ""] ?? "准备中"}
        {pct !== null && phase?.phase === "recognizing" ? ` · 约 ${pct}%` : ""}
        {phase?.phase === "refining" && phase.total ? ` · 约 ${Math.floor(((phase.done ?? 0) / phase.total) * 100)}%` : ""}
        {elapsed > 0 && (
          <span style={{ color: "var(--catfish-text-muted)" }}>
            {" "}· 已用 {Math.floor(elapsed / 60)} 分 {String(Math.floor(elapsed % 60)).padStart(2, "0")} 秒
          </span>
        )}
      </div>
    );
  } else if (meta.status === "transcribed" && transcript) {
    const spks = [...new Set(transcript.segments.map((s) => s.spk))].sort((a, b) => a - b);
    const named = spks.filter((s) => names[String(s)]?.trim());
    const edits = transcript.segments.filter((s) => s.orig_text).length;
    const redoMins = Math.max(1, Math.round(meta.duration_secs / 8 / 60));
    // 高精度实测: 两小时的会 Mac 约 40 分钟, Windows (没有独立显卡) 约 80 分钟
    const hqMins = Math.max(1, Math.round(meta.duration_secs / (navigator.userAgent.includes("Windows") ? 1.5 : 3) / 60));
    const hqReady = !!hq?.installed;
    // 11/17 (林舟「这个 UI 是不是需要优化」): 十个说话人框原来常年摊在纪要上面占四行 —— 改成可收起的一栏,
    // 没起过名字时展开, 起过就收成一行名单; 名字改完离开输入框自动存, 不用再点「保存名字」。
    const open = speakersOpen;
    const speakers = (
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 8, flexWrap: "wrap", fontSize: 13 }}>
          <button type="button" onClick={() => setSpeakersOpen(!open)} aria-expanded={open}
                  style={{ border: "none", background: "transparent", cursor: "pointer", padding: 0, minHeight: 24, fontSize: 13, fontWeight: 600,
                           color: "var(--catfish-text)", fontFamily: "inherit" }}>
            {open ? "▾" : "▸"} 说话人 {spks.length} 位
          </button>
          <span style={{ flex: 1, minWidth: 0, fontSize: 12, color: "var(--catfish-text-muted)", overflow: "hidden",
                         textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {open
              ? "填上真名, 纪要里的负责人更准; 点 ▶ 听他说的一句认人。离开输入框自动保存"
              : named.length
                ? spks.map((s) => names[String(s)]?.trim() || `说话人${s + 1}`).join("、")
                : "还没填真名 · 点开填, 或者让小鲶在纪要里换"}
          </span>
          {saved && <span style={{ fontSize: 12, color: "var(--status-ok)" }}><Ico as={CheckCircle} />已保存</span>}
          {/* 收起时也要看得到 (11/17 林舟「没看到重新转写的按钮」—— 原来只在展开时出) */}
          {/* 11/17 林舟「点了重新转写就直接进转写, 为什么还那么多确认」: 一点就转 —— 原转写和名字都自动备份
              (transcript.before-*.json / speakers.before-*.json), 不会丢。装了高精度组件才多一步选哪种 */}
          <span title={hqReady ? "选普通还是高精度" : `按新的说话人分法重新转一遍, 约 ${redoMins} 分钟; 原转写${edits ? ` (含改过的 ${edits} 句)` : ""}和起过的名字自动备份`}>
            <Btn kind="ghost" disabled={asr.transcribing}
                 onClick={() => (hqReady ? setRedoChoice((v) => !v) : void transcribe())}>重新转写</Btn>
          </span>
        </div>
        {hqReady && redoChoice && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", fontSize: 12, color: "var(--catfish-text-muted)", alignItems: "center" }}>
            <Btn kind="ghost" disabled={asr.transcribing} onClick={() => { setRedoChoice(false); void transcribe(); }}>
              普通 · 约 {redoMins} 分钟 · 重新分说话人
            </Btn>
            <Btn kind="ghost" disabled={asr.transcribing} onClick={() => { setRedoChoice(false); void transcribeHq(); }}>
              高精度 · 约 {hqMins} 分钟 · 只把字认得更准, 说话人和名字不变
            </Btn>
            <span>原转写{edits ? ` (含改过的 ${edits} 句)` : ""}和名字都会自动备份</span>
          </div>
        )}
        {open && (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(160px, 1fr))", gap: 8,
                        maxHeight: "28vh", overflowY: "auto" /* 在固定头部里: 人多时自己滚, 别把内容区挤没 */ }}>
            {/* 11/12: 每个说话人旁边 ▶ 听他说得最长的一句, 听出是谁再填名字 */}
            {spks.map((s) => {
              const sample = sampleSegment(transcript.segments, s);
              const color = SPK_COLORS[s % SPK_COLORS.length];
              return (
                <span key={s} style={{ display: "flex", alignItems: "center", gap: 4, minWidth: 0 }}>
                  <input
                    aria-label={`说话人${s + 1} 的名字`}
                    style={{ ...inputStyle, flex: 1, minWidth: 0, width: "auto", boxShadow: `inset 3px 0 0 ${color}` }}
                    placeholder={`说话人${s + 1}`}
                    value={names[String(s)] ?? ""}
                    onChange={(e) => {
                      setSaved(false);
                      dirty.current = true;
                      setNames({ ...names, [String(s)]: e.target.value });
                    }}
                    onBlur={() => void saveNames()}
                    onKeyDown={(e) => { if (e.key === "Enter") void saveNames(); }}
                  />
                  {sample && (
                    <button type="button" aria-label={`听说话人${s + 1}`} title="听他说的一句, 认出是谁"
                            onClick={() => void toggleClip(`spk-${meta.id}-${s}`, meta.id, sample).catch((e) => setError(`放不了: ${String(e)}`))}
                            style={{ border: "none", background: "transparent", cursor: "pointer", padding: "4px", minWidth: 24, minHeight: 24, fontSize: 11,
                                     color: "var(--catfish-text-muted)" }}>▶</button>
                  )}
                </span>
              );
            })}
          </div>
        )}
      </div>
    );
    const tabBtn = (t: "minutes" | "transcript", label: string) => (
      <button type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
              style={{ border: "none", background: tab === t ? "var(--catfish-bg-elevated)" : "transparent", cursor: "pointer",
                       padding: "4px 16px", minHeight: 28, borderRadius: 6, fontSize: 13, fontFamily: "inherit", whiteSpace: "nowrap",
                       fontWeight: tab === t ? 600 : 400,
                       color: tab === t ? "var(--catfish-text)" : "var(--catfish-text-muted)",
                       boxShadow: tab === t ? "0 1px 2px rgba(0,0,0,0.12)" : "none" }}>
        {label}
      </button>
    );
    fixed = (
      <>
        {speakers}
        <div role="tablist" aria-label="纪要 / 转写"
             style={{ display: "inline-flex", alignSelf: "flex-start", gap: 4, padding: 4, borderRadius: 8,
                      background: "var(--catfish-bg-cream)" }}>
          {tabBtn("minutes", "纪要")}
          {tabBtn("transcript", `转写 · ${transcript.segments.length} 句`)}
        </div>
      </>
    );
    // 两个都挂着, 只切显示: 转写里改的错字、小鲶改到一半的纪要, 切过去再切回来都还在; 各自的滚动位置也各记各的
    body = (
      <>
        <div style={{ display: tab === "minutes" ? "contents" : "none" }}>
          <MinutesView key={notesTick} meta={meta} names={names} />
        </div>
        <div style={{ display: tab === "transcript" ? "contents" : "none" }}>
          <TranscriptView key={meta.id} meetingId={meta.id} transcript={transcript} names={names} colors={SPK_COLORS} />
        </div>
      </>
    );
  }

  // 11/24 林舟「头部和内容区分开处理, 头部固定, 内容区支持垂直滚动」:
  // 固定: 标题行 + 说话人行 (含重新转写) + 纪要/转写切换; 滚动: 下面的纪要 / 转写正文。
  // 纪要和转写各记各的滚动位置 (切过去再切回来不跳回顶)。
  return (
    <div style={{ ...cardStyle, flex: 1, minHeight: 0, gap: 0, padding: 0, overflow: "hidden", display: "flex", flexDirection: "column" }}>
      <div className="meeting-detail__head"
           style={{ display: "flex", flexDirection: "column", gap: 8, padding: "var(--space-4) var(--space-4) var(--space-2)",
                    borderBottom: "1px solid var(--catfish-border)", flexShrink: 0 }}>
        {head}
        {fixed}
      </div>
      <div ref={scrollRef} className="meeting-detail__body"
           style={{ flex: 1, minHeight: 0, overflowY: "auto", display: "flex", flexDirection: "column", gap: "var(--space-3)",
                    padding: "var(--space-3) var(--space-4) var(--space-4)" }}>
        {body}
        {meta.status !== "recording" && <LiveNotes key={meta.id} meetingId={meta.id} onChanged={() => setNotesTick((n) => n + 1)} />}
        {error && <ErrorLine>{error}</ErrorLine>}
      </div>
    </div>
  );
}
