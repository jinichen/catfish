/** 输入框 + 发送按钮 + 停止按钮 + 图片附件
 *
 * 快捷键 / 输入方式:
 *   Enter        发送
 *   Shift+Enter  换行
 *   Cmd/Ctrl+L   清屏（reset 整个对话）
 *
 *   📎 按钮       打开 file picker, 选 1+ 张图
 *   粘贴 (Cmd+V) 自动捕获剪贴板里的图片
 *   拖入文件     直接拖到输入框区域
 *
 * 图片走 base64 进 in-memory attachment, 不写磁盘也不进 state.db (MVP 简化).
 */

import { useEffect, useRef, useState, type KeyboardEvent, type ClipboardEvent, type DragEvent, type ChangeEvent } from "react";
import { confirmDialog } from "../../components/dialogs";
import { invoke } from "@tauri-apps/api/core";
import { ArrowBendDownLeft, Microphone, Paperclip, Warning } from "@phosphor-icons/react";
import { Ico } from "../../components/icons";
import type { Attachment } from "../../types/chat";
import { useUIStore } from "../../store/ui";  // BL-E13 主动闲聊 prefill
import { useChatStore } from "../../store/chat";
import { draftKey, loadDraft, saveDraft } from "../../store/composerDraft";  // 11/24 切页不丢草稿
import { useAgentStore } from "../../store/agent";  // BL-E11 后续: 员工自定义名
// 5/20 拆: useTeachingStore / useAutoContinueStore / useChatStore 移到子组件
// P3.5.167 (7/3 林舟拍板 B): 教学入口叠成 📚 EduPopover 省空间。
// 10/20: 里面的 🎬 录屏演示 / 💡 让 AI 学 两边都没用过, 拿掉了, 剩教学模式 + 登录密码。
import EduPopover from "./components/EduPopover";

interface Props {
  isStreaming: boolean;
  /** 8/3: 按了停止但流还没停下来 (在等 tool 返回) */
  isCancelling?: boolean;
  onSend: (text: string, attachments: Attachment[]) => void;
  onCancel: () => void;
  /** BL-HERMES013-RED-1A (5/13 借鉴 Hermes 0.13 ACP /queue): streaming 中
   *  排队下一条, 等当前 [DONE] 自动 send. 10/10 起运行中发消息一律排队,
   *  只有点停止才中断 (老 onCancelAndSend "停下并发送" 砍了)。 */
  onEnqueue: (text: string, attachments: Attachment[]) => void;
  // P3.5.20.1 (6/17): onSteer prop 砍 — steer 整链退役.
  onReset: () => void;
}


// 5/20 拆 1107 → ~600: helpers + 5 子组件抽到 components/
// P3.5.177 (7/6): ingestAttachmentSourceFireForget 严格 kill (员工 send 时不自动
// 入库). helper 严格保留在 attachmentHelpers.ts 备用 (若 future 需 fallback).
import {
  attachErrorText,
  fileToAttachment,
  MAX_ATTACHMENTS,
  SUPPORTED_AUDIO_EXTS,
} from "./components/attachmentHelpers";
import AutoContinueToggleButton from "./components/AutoContinueToggleButton";
import AttachmentTray from "./components/AttachmentTray";
import QueuedMessagesStrip from "./components/QueuedMessagesStrip";
// P3.5.167 (7/3 林舟): TeachingToggleButton 移入 EduPopover, ChatInput 不再直接
// 引用. 老组件文件保留 (EduPopover 复用 useTeachingStore 内部 state 逻辑), 只是
// 不再作独立 button render. 未来若需彻底删可 grep 无 caller 后再动.
// import TeachingToggleButton from "./components/TeachingToggleButton";
// 9/23: 拖入微信「合并转发」导出的 ZIP → 确认框 → 导入本机 → 作为附件发给模型
import { HOLD_MS, applyRefined, awaitingRefine, insertSpoken, type Dictated, type SpokenSpan } from "../../lib/dictation";
import { fixSpoken } from "../../lib/speechFix";
import WeChatImportDialog from "./components/WeChatImportDialog";
import {
  discardWeChatStage,
  documentSlots,
  importWeChatExport,
  isZipFile,
  skippedDocumentsNote,
  stageWeChatExport,
  toAttachment,
  toDocumentAttachments,
  type WeChatImportChoice,
  type WeChatStage,
} from "../../lib/wechatImport";

export default function ChatInput({
  isStreaming,
  isCancelling,
  onSend,
  onCancel,
  onEnqueue,
  onReset,
}: Props) {
  // BL-E11 后续: placeholder 用员工自定义名 ("跟老李说话…")
  const agentName = useAgentStore((s) => s.name);
  // 11/24 林舟「切换到其他 TAB 再切回来输入被清空了」: 字和附件存在组件外面 (store/composerDraft), 按会话分开 ——
  // 切页时这个组件会卸掉, 回来从那里接着; 换会话换成那个会话自己的草稿
  const sessionKey = draftKey(useChatStore((s) => s.persistedSessionId));
  const [text, setText] = useState(() => loadDraft(sessionKey).text);
  const [attachments, setAttachments] = useState<Attachment[]>(() => loadDraft(sessionKey).attachments);
  const draftKeyRef = useRef(sessionKey);
  useEffect(() => {
    if (draftKeyRef.current === sessionKey) return;
    draftKeyRef.current = sessionKey;
    releaseHold(); // 换了会话: 那句留在原会话的草稿里, 不能发到这边来
    const d = loadDraft(sessionKey);
    setText(d.text);
    setAttachments(d.attachments);
  }, [sessionKey]);
  useEffect(() => {
    saveDraft(draftKeyRef.current, { text, attachments });
  }, [text, attachments]);
  const [attachError, setAttachError] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [wechatStage, setWechatStage] = useState<WeChatStage | null>(null);
  const [wechatBusy, setWechatBusy] = useState(false);
  const [wechatError, setWechatError] = useState<string | null>(null);
  // 5/5 林舟报"上传 Excel 没反应" 修: 大文件 base64 + Python 解析需要几秒,
  // 之前 UI 0 反馈, 员工以为坏了. 加个 "正在解析..." 状态.
  // BL-VOICE3 (5/10): 音频转录耗时更长 (30 分钟会议录音可能跑 1-2 分钟),
  // 用 parseLabel 区分 "正在解析文件" vs "正在转录音频".
  const [isParsingFile, setIsParsingFile] = useState(false);
  const [parseLabel, setParseLabel] = useState<string>("正在解析文件…");
  // 🎤 语音录音状态 (进程内录音 + 随包小模型本机转写, 见 speech.rs)
  const [isRecording, setIsRecording] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [speechHint, setSpeechHint] = useState<string | null>(null);
  // 等着换成更准文字的几段 (lib/dictation.ts)。textRef: 异步回来时要看最新的字
  const spansRef = useRef<SpokenSpan[]>([]);
  const textRef = useRef(text);
  textRef.current = text;
  // 点了发送, 在等核对 (1.3.67)。holdRef: 到点就发的那个计时器
  const [isHolding, setIsHolding] = useState(false);
  const holdRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sendNowRef = useRef<() => void>(() => undefined);
  sendNowRef.current = sendNow; // 异步里发的时候要用最新的附件 / 运行状态
  useEffect(
    () => () => {
      // 切到别的页, 这个组件会卸掉: 员工已经点过发送, 不能悄悄不发
      if (!holdRef.current) return;
      sendNowRef.current();
      saveDraft(draftKeyRef.current, { text: "", attachments: [] });
    },
    [],
  );
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // 输入框 auto-grow（最多 200px 高度）
  useEffect(() => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 200) + "px";
  }, [text]);

  // mount 后聚焦
  useEffect(() => {
    taRef.current?.focus();
  }, []);

  // 主动闲聊 BL-E13: 从 ProactiveCard / 通知点击塞过来的 starter, 预填到输入框.
  // 用 zustand store 跨组件传, mount 后消费一次 (避免组件重渲再填入).
  const consumePrefill = useUIStore((s) => s.consumeChatPrefill);
  const pendingPrefill = useUIStore((s) => s.pendingChatPrefill);
  useEffect(() => {
    if (pendingPrefill) {
      const v = consumePrefill();
      if (v) {
        setText(v);
        // 微延迟聚焦, 让 textarea 渲染好
        setTimeout(() => taRef.current?.focus(), 0);
      }
    }
  }, [pendingPrefill, consumePrefill]);

  // 🎤 录音逻辑 — 全本地 (进程内录系统默认麦克风 + 1.3.64 起随包小模型转写)
  // 按下 🎤: invoke speech_start_recording
  // 再按 🎤: invoke speech_stop_quick → 文字 append (不到 1 秒); 再 speech_refine → 更准的换上去 (1.3.65)
  // (绕过 WKWebView 不支持 navigator.mediaDevices.getUserMedia 的限制)
  async function startRecording() {
    if (isRecording || isTranscribing) return;
    releaseHold(); // 还要接着说, 前面那句先别发
    try {
      await invoke("speech_start_recording");
      setIsRecording(true);
      setSpeechHint("正在录音… 再按麦克风按钮结束");
    } catch (err) {
      console.error("speech_start_recording failed:", err);
      setSpeechHint(`录音启动失败: ${(err as Error).message || err}`);
      setTimeout(() => setSpeechHint(null), 4000);
    }
  }

  async function stopRecording() {
    if (!isRecording) return;
    setIsRecording(false);
    setIsTranscribing(true);
    setSpeechHint("识别中…");
    try {
      const said = await invoke<Dictated>("speech_stop_quick");
      const put = insertSpoken(textRef.current, said.text);
      setText((textRef.current = put.text));
      spansRef.current.push({ clip: said.clip, draft: draftKeyRef.current, base: put.base, shown: put.shown });
      taRef.current?.focus();
      void refineSpoken(said);
    } catch (err) {
      console.error("speech_stop_quick failed:", err);
      flashHint(`识别失败: ${(err as Error).message || err}`, 4000);
    } finally {
      setIsTranscribing(false);
    }
  }

  function flashHint(hint: string, ms: number) {
    setSpeechHint(hint);
    setTimeout(() => setSpeechHint((cur) => (cur === hint ? null : cur)), ms);
  }

  /** 更准的文字出来就换掉刚才那段; 员工改过那段、已经发了、换了会话的都不动 */
  async function refineSpoken(said: Dictated) {
    const checking = said.text ? "正在核对听错的字…" : "这段不好认，正在仔细听…";
    setSpeechHint(checking);
    const heard = await invoke<string | null>("speech_refine", { clip: said.clip }).catch((err) => {
      console.error("speech_refine failed:", err);
      return null;
    });
    const better = heard ?? (await fixSpoken(said.text, useChatStore.getState().model));
    const done = applyRefined(textRef.current, draftKeyRef.current, spansRef.current, said.clip, better);
    spansRef.current = done.spans;
    if (done.changed) setText((textRef.current = done.text));
    if (holdRef.current && !awaitingRefine(textRef.current, draftKeyRef.current, spansRef.current)) sendNowRef.current();
    // 这时又在录下一段的话, 提示已经换成「正在录音」, 别盖掉
    setSpeechHint((cur) => (cur === checking ? null : cur));
    if (!said.text && !better) flashHint("没识别出文字 (说得太短 / 没有人声?)", 4000);
  }

  /** 把一组 File 加进 attachments, 校验失败显示在 attachError */
  async function addFiles(files: FileList | File[]): Promise<void> {
    setAttachError(null);
    releaseHold(); // 还在加东西, 别没加完就发
    const all = Array.from(files);
    // 9/23: .zip 只认微信「合并转发」导出, 走确认框; 其余照旧解析
    const zips = all.filter(isZipFile);
    const arr = all.filter((f) => !isZipFile(f));
    if (zips.length > 1 || (zips.length === 1 && wechatStage)) {
      setAttachError("一次导入一个微信聊天记录 ZIP");
      return;
    }
    if (attachments.length + all.length > MAX_ATTACHMENTS) {
      setAttachError(`一条消息最多 ${MAX_ATTACHMENTS} 个附件 (现有 ${attachments.length} 个), 删几个再加, 或分两条发`);
      return;
    }
    setIsParsingFile(true);
    try {
      if (zips.length === 1) {
        setParseLabel("正在读取微信聊天记录…");
        try {
          setWechatError(null);
          setWechatStage(await stageWeChatExport(zips[0]));
        } catch (e) {
          // 读取器的原话 (比如「不是认识的微信聊天记录格式」) 直接给员工看
          setAttachError((e as Error).message || String(e));
          return;
        }
      }
      const next: Attachment[] = [];
      const failed: string[] = [];
      for (const [i, f] of arr.entries()) {
        // 10/2: 一次加十几个 (发票) 时显示进度, 不然"正在解析文件…"一挂半分钟像卡死
        const progress = arr.length > 1 ? ` (${i + 1}/${arr.length})` : "";
        // BL-VOICE3 (5/10): 音频转录可能跑 30s+, 用专属 label 安抚员工
        try {
          const isAudio =
            f.type.startsWith("audio/") ||
            SUPPORTED_AUDIO_EXTS.some((ext) => (f.name || "").toLowerCase().endsWith(ext));
          setParseLabel(isAudio ? `正在转录音频${progress}…(可能要几十秒, 取决于音频长度)` : `正在解析文件${progress}…`);
        } catch {
          setParseLabel("正在解析文件…");
        }
        try {
          next.push(await fileToAttachment(f));
        } catch (e) {
          // 10/2: 原来一个文件出错就 return, 一叠 30 张发票里一张格式不对, 另外 29 张也全丢。
          // 现在跳过坏的, 其余照加, 最后统一说哪几个没加上。
          failed.push(`${f.name}: ${attachErrorText(e)}`);
        }
      }
      setAttachments((cur) => [...cur, ...next]);
      if (failed.length) {
        setAttachError(`${failed.length} 个没加上 —— ${failed.join("; ")}`);
      }
    } finally {
      setIsParsingFile(false);
    }
  }

  async function confirmWeChatImport(choice: WeChatImportChoice): Promise<void> {
    if (!wechatStage) return;
    setWechatBusy(true);
    setWechatError(null);
    try {
      const result = await importWeChatExport(
        wechatStage, choice, documentSlots(MAX_ATTACHMENTS, attachments.length),
      );
      // 二期: 包里的 pdf/docx 跟聊天记录一起进这条消息, 是普通文件附件
      const added = [toAttachment(wechatStage, result), ...toDocumentAttachments(result)];
      setAttachments((cur) => [...cur, ...added]);
      setAttachError(skippedDocumentsNote(result));
      setWechatStage(null);
    } catch (e) {
      setWechatError((e as Error).message || String(e));
    } finally {
      setWechatBusy(false);
    }
  }

  function cancelWeChatImport(): void {
    if (wechatStage) {
      // 暂存文件删不掉也不挡员工 —— Rust 那边一小时后会自己清
      void discardWeChatStage(wechatStage).catch(() => undefined);
    }
    setWechatStage(null);
    setWechatError(null);
  }

  function removeAttachment(idx: number): void {
    setAttachments((cur) => cur.filter((_, i) => i !== idx));
    setAttachError(null);
  }

  function releaseHold() {
    if (holdRef.current) clearTimeout(holdRef.current);
    holdRef.current = null;
    setIsHolding(false);
  }

  /** 语音的字还在核对: 先等它换好再发; 等的时候再点一次 = 马上发 */
  function submit() {
    if (!text.trim() && attachments.length === 0) return;
    if (!holdRef.current && awaitingRefine(text, draftKeyRef.current, spansRef.current)) {
      holdRef.current = setTimeout(() => sendNowRef.current(), HOLD_MS);
      setIsHolding(true);
      return;
    }
    sendNow();
  }

  function sendNow() {
    releaseHold();
    const t = textRef.current.trim();
    if (!t && attachments.length === 0) return;
    // 10/10 林舟: 运行中再发 = 排队, 不打断; 只有点停止才中断。
    if (isStreaming) {
      onEnqueue(t, attachments);
    } else {
      onSend(t, attachments);
    }
    // P3.5.177 (7/6 林舟军规审判): 老 P16 fire-and-forget auto-ingest 严格删.
    //
    // 老行为: 员工每次 send 严格自动写 attachment 全文到 wiki/raw/sources/ →
    // sync_turn 3b 严格自动抽 entity/concept 到 wiki/entities + concepts.
    // 员工 7/6 反馈: "不是所有文档都要进知识库, 是员工显式的方式要求".
    //
    // 新行为: 上传只是 chat context (不污染 wiki), 员工明说"入库/存 wiki/
    // 记住这个文档" 严格 LLM 严格调 catfish_wiki_ingest tool 严格触发. AI-first,
    // 不 hardcode 关键词. 详见 catfish_tool_schemas.py `catfish_wiki_ingest`.
    //
    // ingestAttachmentSourceFireForget helper 严格保留 (以防 future 需 fallback),
    // 但严格不再自动调.
    // for (const att of attachments) {
    //   ingestAttachmentSourceFireForget(att);
    // }
    setText((textRef.current = ""));
    spansRef.current = [];
    setAttachments([]);
    setAttachError(null);
  }

  // P3.5.20 / P3.5.20.1 (6/17 林舟): steerSubmit + [🎯 改主意] button + onSteer
  // prop + useChat.steer + lib/steer.ts + chatWire.applySteerPrefix + _steered
  // field + ChatMessage isSteered render 整链砍 — 设计意图未实现, 实测同效.

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Cmd/Ctrl+L 清屏
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "l") {
      e.preventDefault();
      void confirmDialog("清空当前对话？").then((ok) => ok && onReset());
      return;
    }
    // Shift+Enter: 换行（默认行为）
    if (e.key === "Enter" && e.shiftKey) return;
    // Enter: 发送
    if (e.key === "Enter") {
      e.preventDefault();
      if (e.repeat && isHolding) return; // 按住没松开, 不算「再点一次」
      submit();
    }
  }

  /** 粘贴: 看剪贴板里有没有图片(截屏后直接 Cmd+V) 或文件(从 Finder 复制).
   *
   * 5/5 林舟报"文件粘贴不行" 修: 之前只过滤 image/* MIME, 文档 (PDF/Excel/Word)
   * 被忽略. 改成所有 kind="file" 都收, 让 fileToAttachment 自己 classifyFile,
   * 不支持的格式会 throw 显示在 attachError. */
  function onPaste(e: ClipboardEvent<HTMLTextAreaElement>) {
    const items = Array.from(e.clipboardData?.items ?? []);
    const pastedFiles: File[] = [];
    for (const it of items) {
      if (it.kind === "file") {
        const f = it.getAsFile();
        if (f) pastedFiles.push(f);
      }
    }
    if (pastedFiles.length > 0) {
      e.preventDefault(); // 阻止把二进制乱码塞进 textarea
      void addFiles(pastedFiles);
    }
    // 没文件就走默认 (粘贴文本)
  }

  /** 拖放: dragover/drop 在最外层 div 上挂, 防止默认行为 (浏览器会打开图片) */
  function onDragOver(e: DragEvent<HTMLDivElement>) {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
      setIsDragOver(true);
    }
  }
  function onDragLeave(_e: DragEvent<HTMLDivElement>) {
    setIsDragOver(false);
  }
  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setIsDragOver(false);
    const files = e.dataTransfer?.files;
    if (files && files.length > 0) void addFiles(files);
  }

  /** 点 📎 按钮 → 触发 file input */
  function onPickFile() {
    fileInputRef.current?.click();
  }
  function onFileInputChange(e: ChangeEvent<HTMLInputElement>) {
    const files = e.target.files;
    if (files && files.length > 0) void addFiles(files);
    // 清掉 value, 不然下次选同一张图不触发 onChange
    if (e.target) e.target.value = "";
  }

  // streaming 中也允许"发送" (实际是排队). canSend = 有内容.
  const hasContent = text.trim().length > 0 || attachments.length > 0;
  const canSend = hasContent;

  return (
    <div
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={`chat-composer${isDragOver ? " chat-composer--dragover" : ""}`}
    >
      {wechatStage && (
        <WeChatImportDialog
          stage={wechatStage}
          maxDocuments={documentSlots(MAX_ATTACHMENTS, attachments.length)}
          busy={wechatBusy}
          error={wechatError}
          onConfirm={(choice) => void confirmWeChatImport(choice)}
          onCancel={cancelWeChatImport}
        />
      )}
      {/* 附件区: 少的铺开, 多了收成一行汇总 (10/27, 见 AttachmentTray) */}
      <AttachmentTray
        attachments={attachments}
        onRemove={removeAttachment}
        onClear={() => setAttachments([])}
      />

      {/* 🎤 语音 hint toast (方案 B 五一 sprint Day 1) */}
      {(isHolding || speechHint) && (
        <div
          style={{
            color: "var(--catfish-cyan)",
            fontSize: 12,
            marginBottom: "var(--space-2)",
            background: "var(--catfish-cyan-tint)",
            padding: "var(--space-1) var(--space-2)",
            borderRadius: "var(--radius-sm)",
            display: "inline-block",
          }}
        >
          <Ico as={Microphone} size={14} />
          {isHolding ? "正在核对，好了自动发。不想等就再点一次发送" : speechHint}
        </div>
      )}

      {/* 错误提示 (附件相关) */}
      {attachError && (
        <div
          style={{
            color: "var(--status-err)",
            fontSize: 12,
            marginBottom: "var(--space-2)",
          }}
        >
          <Ico as={Warning} size={14} />{attachError}
        </div>
      )}

      {/* BL-HERMES013-RED-1A (5/13): queue 状态显示 — 排队中的消息列出 +
          支持点 X 撤回. 当前 stream [DONE] 时 useChat 自动 dequeue + send */}
      <QueuedMessagesStrip isStreaming={isStreaming} onSend={onSend} />

      {/* 5/5 文件解析进行中 (Excel / 大 PDF 几秒级, 之前 0 反馈员工以为坏了)
          BL-VOICE3 (5/10): 音频本机转写, 几十秒级别, label 区分提示 */}
      {isParsingFile && (
        <div className="chat-composer__status">
          <Paperclip size={14} aria-hidden="true" />
          {parseLabel}
        </div>
      )}

      <div className="chat-composer__surface">
        {/* 隐藏的 file input — 点 📎 按钮触发 (图片 + 文档) */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/*,.pdf,.xlsx,.xls,.docx,.csv,.txt,.md,.markdown,.log,.zip,.mp3,.wav,.m4a,.flac,.aac,.ogg,.mp4,.mov,.m4v,.mkv,.webm"
          multiple
          onChange={onFileInputChange}
          style={{ display: "none" }}
        />

        {/* 📎 附件按钮 */}
        <button
          type="button"
          onClick={onPickFile}
          disabled={isStreaming || attachments.length >= MAX_ATTACHMENTS}
          title="添加图片或文档，也可拖入文件或粘贴截图"
          aria-label="添加附件"
          className="chat-composer__tool-button"
        >
          <Paperclip size={18} aria-hidden="true" />
        </button>

        {/* 📚 教学入口 popover (P3.5.167, 7/3 林舟拍板 B 方案 "叠起来省空间"):
              🎓 教学模式  (老 TeachingToggle, BL-LEAN-SESSION 5/13)
              登录密码     (8/18, 教学用的站点密码)
            10/20: 🎬 录屏演示 / 💡 让 AI 学 拿掉 (两边都没用过)。 */}
        <EduPopover isStreaming={isStreaming} />

        {/* ⏭ 自动接力 toggle (BL-AUTO-CONTINUE 5/13 林舟"长程任务咋办").
            P3.5.46 (6/20 林舟 catch '🔄 跟长程啥关系'): emoji 🔄 → ⏭ 跟系统自带 retry
            区分. 系统 retry (chat.ts P3.5.34 修-A/D, 默认开透明) 管"流挂了" 技术
            故障 (上游 idle / finish_reason 缺失); 本 toggle 管 "LLM finish_reason=
            stop 正常结束但任务没完" semantic 场景 — 自动发"继续" 续上下文
            (上限 3 轮防失控). 取代 gateway 删的 BL-FIX23 mid-task retry.
            适合长任务 (合并多个 Excel / 资质材料整理 / 长流程 skill 串联).
            关闭回常态: LLM stop 就 stop, 自己打"继续". 跨 session 隔离.
            10/26: 触发条件收窄成明确的「半途停下」(网关工具上限叫停 / 输出截断), 见
            store/auto_continue.ts autoContinueDecision —— "正常 stop 但没做完" 前端判断不了。 */}
        <AutoContinueToggleButton isStreaming={isStreaming} />

        {/* 🎤 语音输入按钮 — 本机转写 (1.3.64 起随包小模型, 不用装会议组件)
           按一下开始录音, 再按一下停止 → 自动转文字填到 textarea. 数据 100% 本地. */}
        <button
          type="button"
          onClick={isRecording ? stopRecording : startRecording}
          disabled={isStreaming || isTranscribing}
          title={
            isRecording
              ? "再按一下结束录音"
              : isTranscribing
              ? "识别中…"
              : "语音输入 (本机转写, 不上传)"
          }
          aria-label={isRecording ? "结束录音" : "语音输入"}
          data-active={isRecording || undefined}
          className="chat-composer__tool-button chat-composer__tool-button--voice"
        >
          {isTranscribing ? <span aria-hidden="true">…</span> : <Microphone size={18} aria-hidden="true" />}
        </button>

        <textarea
          ref={taRef}
          value={text}
          onChange={(e) => {
            releaseHold(); // 又在改字: 改完自己再发
            setText(e.target.value);
          }}
          onKeyDown={onKey}
          onPaste={onPaste}
          placeholder={
            attachments.length > 0
              ? "加点说明 (可空) — Enter 发送"
              : `跟${agentName}说话…`
          }
          rows={1}
          className="chat-composer__textarea"
          disabled={false /* 仍允许写下一个，发送按钮在 streaming 时变停止 */}
        />
        {/* 10/10 林舟: 运行中有内容 → [停止] [排队发送], Enter = 排队发送。
            只有点停止才中断当前任务; 老"停下并发送"(Enter 默认 abort) 砍了 ——
            员工补一句话不该把正在跑的活掐掉。 */}
        {isStreaming && hasContent ? (
          <div className="chat-composer__send-group">
            <button
              type="button"
              onClick={onCancel}
              disabled={isCancelling}
              title={
                isCancelling
                  ? "已经在停了 — 正在等当前这步工具返回, 它没法中途掐断"
                  : "停止当前任务 (排队的消息不会自动发)"
              }
              className="chat-composer__secondary-button"
            >
              {isCancelling ? "停止中…" : "停止"}
            </button>
            <button
              type="button"
              onClick={submit}
              title="等当前任务跑完自动发 (Enter 同效)"
              className="chat-composer__primary-button"
            >
              排队发送
            </button>
          </div>
        ) : isStreaming ? (
          /* 8/3: 已经按过停止 → 按钮如实说"在收尾", 而不是继续显示"停止"。
             已发出的 tool 调用取消不掉 (Tauri invoke 无取消机制), 这段等待
             是真实存在的。老版本这里一直显示"停止", 员工点完毫无变化, 就
             得出"停止按钮无效"的结论 —— 而 abort 其实已经发出去了。
             按钮置灰是因为再点一次确实没有任何额外效果, 不该假装有。 */
          <button
            type="button"
            onClick={onCancel}
            disabled={isCancelling}
            title={
              isCancelling
                ? "已经在停了 — 正在等当前这步工具返回, 它没法中途掐断"
                : "停止当前流"
            }
            className="chat-composer__stop-button"
          >
            {isCancelling ? "停止中…" : "停止"}
          </button>
        ) : (
          <button
            type="button"
            onClick={submit}
            disabled={!canSend}
            className="chat-composer__primary-button"
          >
            发送
            <ArrowBendDownLeft className="chat-composer__send-key" size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}

/** 文件类型 → emoji 图标 */
