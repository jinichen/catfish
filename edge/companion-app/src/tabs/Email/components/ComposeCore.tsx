/** ComposeCore — 邮件起草 panel 共享组件 (P3.5.158 Phase 2, 7/2 林舟).
 *
 * # 抽出真原因
 *
 * 5/18 BL-EMAIL-COMPOSE-SEND Compose panel 内嵌 DetailPane 里, 只支持"回复既有邮件"
 * 场景 (依赖 selected msg 派生 to/subject/quoted body / 拟稿基于原邮件). 7/2 林舟
 * catch"邮件 tab 少新建入口" — 员工在 catfish 内没法主动写新邮件, 5/18 删的
 * `📬 Mail.app` 按钮是跳系统 Mail.app 起草, 员工离开 catfish. 需要 catfish 内部
 * "新建邮件"入口, 但 Compose panel state (11 useState) + 3 handler + 250 行 JSX
 * 深耦合 msg. 抽 ComposeCore 共享组件, DetailPane 回复场景 / EmailTab 新建场景
 * 都复用.
 *
 * # Props 语义
 *
 * - **isOpen**: 控制 panel 显示. parent 决定何时打开 (回复: 点回复按钮; 新建: 点
 *   新建按钮). 关闭走 onClose callback.
 * - **initialTo/Cc/Subject/Body**: 初始值. 回复场景 parent 从 msg 派生
 *   (_replyAddress / _buildReplySubject / _buildQuotedBody), 新建场景传空.
 * - **inReplyToMsgId**: 传给 email_create_draft 真 in_reply_to 字段. 回复场景传
 *   msg.id, 新建场景传 null. backend `email_create_draft` 支持 Option 是空 = 新建.
 * - **account**: email_create_draft 走真账号. 回复场景传 msg.account (跟原邮件同
 *   账号), 新建场景 parent 决定 (通常传 default account).
 * - **originalMessage**: 拟稿 LLM call `draftEmailReply` 真原邮件 context.
 *   - 回复场景传 {id, sender, subject, date, bodyText, RFC 线程头, attachments}
 *   - 新建场景传 null → 拟稿按钮禁用 + title 变文案 "新建邮件无原邮件, 拟稿不可用"
 * - **resetKey**: state 清除触发. msg.id 变化 (换邮件) / 新建打开 / 关闭都应该清
 *   state. parent 传 msg.id (回复场景) / "new-compose" (新建场景).
 *
 * # 事件回调
 *
 * - **onClose**: 员工点 × 取消 / 发送成功 2s 后自动 close 触发.
 * - **onSendSuccess(draftId)**: 发送成功真回调. parent 可用来 refresh list / 提示 toast.
 * - **onSaveDraftSuccess(draftId)**: 保存草稿成功真回调. 同上.
 *
 * # 红线保留 (BL-EMAIL-COMPOSE-SEND 5/18)
 *
 * AI 不能绕过这个 panel 直发 send. 员工必须在 panel 里点两步 confirm 按钮才真发.
 * 抽 ComposeCore 后红线**完全保留** — 两步 confirm state machine + `disabled=!composeTo.trim()`
 * + 只暴露 onSendSuccess callback (parent 不能自己触发发送).
 */
import { useEffect, useRef, useState } from "react";
import { ArrowClockwise, FloppyDisk, HourglassSimple, Paperclip, PaperPlaneTilt, Stop } from "@phosphor-icons/react";
import { Ico } from "../../../components/icons";

import { useChatStore } from "../../../store/chat";

import {
  emailCreateDraft,
  emailSendMessage,
  emailReadMessage,
  emailAttachmentPreview,
  getPickerModel,
  type EmailDigestItem,
} from "../../../lib/tauri";
import { draftEmailReply } from "../../../lib/emailDraft";
import { buildDraftContext } from "../../../lib/emailDraftContext";
import {
  formatAttachmentContext,
  formatThreadContext,
  selectRecentThreadMessages,
  selectReplyAttachments,
  type ReplyAttachmentContext,
  type ReplyThreadMessage,
} from "../../../lib/emailReplyContext";
import { type Personality } from "../../../lib/agent";
import { _mergeReplyDraftWithQuote } from "./helpers";
import RecipientInput from "./RecipientInput";
import ComposeAttachments, { mergePicked, type KeptAttachment } from "./ComposeAttachments";
import { useAttachmentDrop } from "./useAttachmentDrop";
import FromAccountSelect, { pickFromAccount, rememberFromAccount, sendableAccounts } from "./FromAccountSelect";
import { useAttachLimitMb } from "./AttachLimitSetting";
import type { EmailAccountItem, PickedAttachment } from "../../../lib/tauri";

export interface ComposeOriginalMessage {
  id: string;
  sender: string;
  subject: string;
  date: string;
  bodyText: string;
  message_id?: string;
  in_reply_to?: string;
  references?: string;
  attachments?: Array<{ filename: string; size_bytes: number; content_type: string }>;
}

export interface ComposeCoreProps {
  /** 控制 panel 显示 */
  isOpen: boolean;
  /** 关闭 panel (取消 / 发送成功后 auto close) */
  onClose: () => void;
  /** 发送成功 callback, parent 可 refresh list / 提示 toast */
  onSendSuccess?: (draftId: string) => void;
  /** 保存草稿成功 callback */
  onSaveDraftSuccess?: (draftId: string) => void;

  /** 初始值 (回复场景派生自 msg, 新建场景传空) */
  initialTo?: string;
  initialCc?: string;
  initialSubject?: string;
  initialBody?: string;

  /** 回复场景传 msg.id, 新建场景传 null. 直接透传给 email_create_draft */
  inReplyToMsgId?: string | null;
  /** 9/26: 改草稿场景传旧草稿 id —— 存草稿 / 发送都先替换掉它 (后端 --replace) */
  replacesDraftId?: string | null;
  /** 10/29: 改草稿时旧草稿已有的附件 —— 默认带进新草稿 (后端 --keep-attachment) */
  existingAttachments?: KeptAttachment[];
  /** 11/12: 一打开就带上的附件 (会议纪要发邮件: 纪要的 Word) */
  initialAttachments?: PickedAttachment[];
  /** 走真账号. 回复场景传 msg.account, 新建场景 parent 决定 (default account) */
  account?: string;
  /** 12/09: 本机所有邮箱账号 —— 写新邮件时给「发件人」下拉用 (回复 / 转发 / 改草稿不出) */
  accounts?: EmailAccountItem[];

  /** 11/18 转发: 原邮件 id + 它的附件 (给员工看会带上哪些)。正文框里只写附言, 原文由后台接在后面 */
  forwardOf?: { id: string; attachments: Array<{ filename: string; size_bytes: number }> } | null;
  /** 拟稿真原邮件 context. null = 新建场景 → 拟稿按钮禁用 */
  originalMessage?: ComposeOriginalMessage | null;
  /** Inbox + Sent 的邮件摘要，仅用于按 RFC 头挑同一线程的近期邮件。 */
  threadCandidates?: EmailDigestItem[];


  /** agent 名字 / 人格 (拟稿真 prompt 用) */
  agentName: string;
  agentPersonality: Personality | undefined;

  /** state 清除触发 key. msg.id 变化 / 新建打开 / 关闭都应传新 key */
  resetKey: string;
}

export default function ComposeCore({
  isOpen,
  onClose,
  onSendSuccess,
  onSaveDraftSuccess,
  initialTo = "",
  initialCc = "",
  initialSubject = "",
  initialBody = "",
  inReplyToMsgId = null,
  replacesDraftId = null,
  forwardOf = null,
  existingAttachments = [],
  initialAttachments = [],
  account,
  accounts,
  originalMessage = null,
  threadCandidates = [],
  agentName,
  agentPersonality,
  resetKey,
}: ComposeCoreProps) {
  // 5/18 BL-EMAIL-COMPOSE-SEND: compose panel state — 员工可编辑真 4 字段 +
  // 发送/保存/拟稿 各阶段 state. 抽自 DetailPane 内嵌 Compose panel (P3.5.158 Phase 2).
  // 7/30: 员工在聊天页 picker 上选的 model, 起草邮件时优先用它 ——
  // 见下面 draftWithLlm 里的说明 (原来读的是滞后的 picker_state.json)。
  const chatModel = useChatStore((s) => s.model);

  const [composeTo, setComposeTo] = useState(initialTo);
  const [composeCc, setComposeCc] = useState(initialCc);
  const [composeSubject, setComposeSubject] = useState(initialSubject);
  const [composeBody, setComposeBody] = useState(initialBody);
  // 10/29: 附件 —— 新加的本地文件 + 改草稿时保留的旧附件; 12/16 转发时原邮件的附件也列成「原有」, 可以点 × 不带
  const [addedAttachments, setAddedAttachments] = useState<PickedAttachment[]>(initialAttachments);
  const [keptAttachments, setKeptAttachments] = useState<KeptAttachment[]>(
    replacesDraftId ? existingAttachments : forwardOf?.attachments ?? []);
  // 11/12: 上限员工在「邮件 → 设置」里改, 存草稿时也传给 CLI
  const attachLimitMb = useAttachLimitMb();
  // 12/09: 文件直接拖进写信区当附件 (跟「添加附件」选的合在一起去重)
  const drop = useAttachmentDrop((picked) => setAddedAttachments((cur) => mergePicked(cur, picked)));
  const attachmentsTooBig =
    addedAttachments.reduce((n, a) => n + a.size, 0) + keptAttachments.reduce((n, a) => n + (a.size_bytes || 0), 0) >
    attachLimitMb * 1024 * 1024;
  const attachmentArgs = {
    attachments: addedAttachments.map((a) => a.path),
    keepAttachments: replacesDraftId ? keptAttachments.map((a) => a.filename) : [],
    maxAttachMb: attachLimitMb,
    forward: forwardOf?.id || undefined,
    dropForwardAttachments: forwardOf?.attachments.filter((a) => !keptAttachments.some((k) => k.filename === a.filename)).map((a) => a.filename),
  };
  const [sending, setSending] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [sendResult, setSendResult] = useState<string | null>(null);
  const [sendConfirmPending, setSendConfirmPending] = useState(false);
  // 12/09: 写新邮件可选发件人; 回复 / 转发 / 改草稿落回原邮件的账号, 不给选
  const fromChoices = inReplyToMsgId || replacesDraftId || forwardOf ? [] : sendableAccounts(accounts);
  const [fromPicked, setFromPicked] = useState<string | undefined>(undefined);
  const sendAccount = fromChoices.length ? (fromPicked ?? pickFromAccount(fromChoices, account)) : account;

  // P3.5.57 Phase 2 (6/22 林舟): Compose 内"让小鲶帮我拟稿" 状态
  const [draftingLlm, setDraftingLlm] = useState(false);
  const [draftLlmError, setDraftLlmError] = useState<string | null>(null);
  const [draftLlmDone, setDraftLlmDone] = useState(false); // 拟过一次 → 按钮变"🔄 重拟"
  // 这次拟稿实际参考了哪些本地来源, 显给员工看 (空 = 没有额外来源)
  const [draftCtxNote, setDraftCtxNote] = useState("");
  // 8/21: 模型信息不足时返回的**给员工的反问清单** ([QUESTIONS] 协议)。
  // 显示在正文框上方, 绝不进正文框 —— 见 handleDraftWithLlm 里那段病历注释。
  const [draftQuestions, setDraftQuestions] = useState("");
  // 8/7: 429 退避重试时的进度提示, 免得员工干等以为卡死
  const [draftRetry, setDraftRetry] = useState("");
  const draftAbortRef = useRef<AbortController | null>(null);

  // 3s 自动取消 send confirm (抽自 DetailPane 相同逻辑)
  useEffect(() => {
    if (!sendConfirmPending) return;
    const t = window.setTimeout(() => setSendConfirmPending(false), 3000);
    return () => window.clearTimeout(t);
  }, [sendConfirmPending]);

  // resetKey 变化清 state — 换邮件 / 新建打开 / 关闭都清. 之前 DetailPane 里
  // 靠 msg.id useEffect 触发, 现在 parent 传 resetKey 达到相同效果.
  useEffect(() => {
    draftAbortRef.current?.abort();
    draftAbortRef.current = null;
    setComposeTo(initialTo);
    setComposeCc(initialCc);
    setComposeSubject(initialSubject);
    setComposeBody(initialBody);
    setSendError(null);
    setSendResult(null);
    setSendConfirmPending(false);
    setDraftLlmError(null);
    setDraftLlmDone(false);
    setFromPicked(undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);

  useEffect(() => () => draftAbortRef.current?.abort(), []);

  /** P3.5.57 Phase 2 (6/22 林舟): "让小鲶帮我拟稿" — 一次性 LLM call 填 composeBody.
   *
   *  跟"💬 让小鲶处理这封" (跳工作台 chat) 区别: 这里直接落 Compose body, 不跳 chat.
   *  失败 toast, 不挂 Compose UI. 拟过后按钮变"🔄 重拟" 给 user 不满意时重生成.
   *
   *  P3.5.158 (7/2 林舟): 抽自 DetailPane. 新建场景 originalMessage=null → 按钮
   *  禁用 (拟稿依赖原邮件 sender/subject/date/bodyText 派生 prompt).
   */
  const handleDraftWithLlm = async () => {
    if (!originalMessage) {
      // 新建场景 UI 已禁用真按钮, 这里兜底防调用
      setDraftLlmError("新建邮件无原邮件, 拟稿功能不可用");
      return;
    }
    setDraftingLlm(true);
    draftAbortRef.current?.abort();
    const draftController = new AbortController();
    draftAbortRef.current = draftController;
    setDraftLlmError(null);
    try {
      // P3.5.139 (6/29 林舟"都要去除硬编码"): 删 "catfish-private-main" 字面值.
      // 7/30: picker 这一环从 getPickerState() 改成直接读 useChatStore().model
      //       (picker_state.json 是发消息前才写的滞后副本, 切了还没发就读到旧值)。
      //
      // 8/9 林舟「模型只能 picker 模型」: 兜底从 roles.yaml chat_default 改成
      // **picker 落盘的那份**。
      //
      // 原来第二顺位是 fetchRole("chat_default") —— 那是 roles.yaml 里的另一个
      // 模型来源。员工在 picker 选了 A、写邮件却用了 roles.yaml 的 B, 而界面上
      // 毫无痕迹。跟今天砍掉的 hermes 会话级 override (P46) 和邮件评级的
      // rate_fast 是同一类问题: picker 之外还有别人能定模型。
      //
      // 现在两级都是 picker, 只是新鲜度不同:
      //   chatModel      — ChatModelPicker onChange 直接写的 store 值, 无滞后
      //   getPickerModel — ~/.catfish/picker_model, 覆盖"store 还没初始化"那个窗口
      //                    (刚启动、catalog 还没回来)
      // 都没有 → 报错, 不猜。
      let model = chatModel || "";
      if (!model) {
        const persisted = await getPickerModel();
        if (!persisted) {
          setDraftLlmError(
            "还没选模型 —— 打开对话 tab 选一个模型后再拟稿 (拟稿只用你选的那个, 不替你挑)",
          );
          return;
        }
        model = persisted;
      }
      // 所有补充上下文都在本机按需读取，失败不阻塞当前邮件拟稿。
      let context;
      const contextNotes: string[] = [];
      try {
        const ctx = await buildDraftContext(
          originalMessage.sender,
          originalMessage.subject,
          originalMessage.bodyText,
        );
        if (ctx.items.length) {
          context = ctx.items;
          contextNotes.push(`本地资料 ${ctx.items.length} 篇: ${ctx.items
            .map((c) => c.title)
            .join(" · ")}`);
        }
      } catch {
        /* Wiki 失败 → 继续处理线程和附件 */
      }

      let threadContext = "";
      const threadItems = selectRecentThreadMessages(originalMessage, threadCandidates);
      if (threadItems.length) {
        const fullThread = await Promise.all(threadItems.map(async (candidate) => {
          try {
            const raw = await emailReadMessage(candidate.id, { markRead: false });
            const full = JSON.parse(raw) as ReplyThreadMessage;
            return { ...candidate, ...full };
          } catch {
            // 列表摘要仍然比完全丢失线程线索好，并明确标注为摘要。
            return {
              ...candidate,
              body_text: candidate.body_text || "(历史邮件正文读取失败)",
            } as ReplyThreadMessage;
          }
        }));
        threadContext = formatThreadContext(fullThread);
        contextNotes.push(`线程历史 ${fullThread.length} 封`);
      }

      let attachmentContext = "";
      const attachments = selectReplyAttachments(originalMessage.attachments);
      if (attachments.length) {
        // 逐个解析并清理：避免四个 10MB 附件同时落在临时目录里。
        const usableAttachments: ReplyAttachmentContext[] = [];
        for (const attachment of attachments) {
          try {
            const preview = await emailAttachmentPreview(originalMessage.id, attachment.filename);
            if (preview.preview_text.trim()) {
              usableAttachments.push({
                filename: attachment.filename,
                contentType: attachment.content_type,
                sizeBytes: attachment.size_bytes,
                previewText: preview.preview_text,
                kind: preview.kind,
              });
            }
          } catch {
            // 单个附件解析失败不影响其他附件和当前邮件拟稿。
          }
        }
        attachmentContext = formatAttachmentContext(usableAttachments);
        if (usableAttachments.length) {
          contextNotes.push(`附件预览 ${usableAttachments.length} 个`);
        }
      }
      setDraftCtxNote(contextNotes.join(" · "));

      setDraftRetry("");
      const result = await draftEmailReply(
        {
          sender: originalMessage.sender,
          subject: originalMessage.subject,
          date: originalMessage.date,
          bodyText: originalMessage.bodyText,
          context,
          threadContext,
          attachmentContext,
          agentName,
          personality: agentPersonality,
          model,
        },
        (attempt, total, status) =>
          setDraftRetry(
            status === 429
              ? `模型正忙, 重试中 (${attempt}/${total})…`
              : `连接不稳, 重试中 (${attempt}/${total})…`,
          ),
        draftController.signal,
      );
      setDraftRetry("");
      if (!result.ok || !result.body) {
        setDraftLlmError(result.error || "未知错误");
        return;
      }
      // 8/21: 模型返回的是**给员工的反问**, 不是草稿 —— 不进正文框。
      //
      // 病历: 模型不知道员工在这件事里的角色, 整段反问「你不是个人工会小组长
      // 吧? … 你告诉我」被塞进发送框, 员工点发送就寄给对方了。跟 8/8 的
      // upstreamErrorGuard 是同型病的另一半: 那次拦的是上游把错误当正文,
      // 这次拦的是模型把问题当草稿。判据是 [QUESTIONS] 显式协议
      // (emailDraft.ts), 不做模糊启发。
      if (result.kind === "questions") {
        setDraftQuestions(result.body);
        setDraftLlmDone(true); // 按钮变"重拟" —— 员工答完可再来
        return;
      }
      setDraftQuestions("");
      // 回复场景的 initialBody 是原邮件引用。拟稿只替换回复正文，不能把引用
      // 一起覆盖掉；重拟时仍从固定 initialBody 合并，避免引用越叠越多。
      setComposeBody(_mergeReplyDraftWithQuote(result.body, initialBody));
      setDraftLlmDone(true);
    } catch (e) {
      setDraftLlmError(e instanceof Error ? e.message : String(e));
    } finally {
      if (draftAbortRef.current === draftController) draftAbortRef.current = null;
      setDraftingLlm(false);
    }
  };

  /** 只保存到 Drafts, 不发. 抽自 DetailPane 相同逻辑. */
  const handleSaveDraft = async () => {
    setDrafting(true);
    setSendError(null);
    try {
      const resultJson = await emailCreateDraft({
        to: composeTo,
        cc: composeCc || undefined,
        subject: composeSubject,
        body: composeBody,
        inReplyTo: inReplyToMsgId || undefined,
        account: sendAccount,
        replaces: replacesDraftId || undefined,
        ...attachmentArgs,
      });
      const parsed = JSON.parse(resultJson);
      const draftId = parsed?.draft_id ?? "ok";
      if (fromChoices.length) rememberFromAccount(sendAccount);
      onSaveDraftSuccess?.(draftId);
      onClose(); // 保存成功关 panel
    } catch (e) {
      setSendError(e instanceof Error ? e.message : String(e));
    } finally {
      setDrafting(false);
    }
  };

  /** 真发送: 两步 confirm. 抽自 DetailPane 相同逻辑. */
  const handleSendNow = async () => {
    if (!sendConfirmPending) {
      setSendConfirmPending(true);
      setSendError(null);
      return;
    }
    setSendConfirmPending(false);
    setSending(true);
    setSendError(null);
    setSendResult(null);
    console.log("[BL-EMAIL-COMPOSE-SEND] 起草+发送", {
      to: composeTo,
      subject: composeSubject,
    });
    try {
      const draftJson = await emailCreateDraft({
        to: composeTo,
        cc: composeCc || undefined,
        subject: composeSubject,
        body: composeBody,
        inReplyTo: inReplyToMsgId || undefined,
        account: sendAccount,
        replaces: replacesDraftId || undefined,
        ...attachmentArgs,
      });
      const draftParsed = JSON.parse(draftJson);
      const draftId = draftParsed?.draft_id;
      if (!draftId) {
        throw new Error("起草返回没 draft_id, 无法发送");
      }
      console.log("[BL-EMAIL-COMPOSE-SEND] draft 已建, 现在 send", draftId);
      const sendJson = await emailSendMessage(draftId);
      console.log("[BL-EMAIL-COMPOSE-SEND] 发送成功", sendJson);
      setSendResult("✓ 已发送");
      if (fromChoices.length) rememberFromAccount(sendAccount);
      onSendSuccess?.(draftId);
      // 2s 后关 panel (跟 DetailPane 老逻辑一致, 给员工看"✓ 已发送" 反馈)
      setTimeout(() => {
        onClose();
      }, 2000);
    } catch (e) {
      setSendError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  if (!isOpen) return null;

  // P3.5.57 (6/22 林舟 catch "都是误导"): 砍绿色红线提示横幅, 通过 UI 两步 confirm
  // 按钮自身表达红线, 不需要文字重复.
  return (
    <div
      {...drop.handlers}
      style={{
        position: "relative",
        flex: 1,
        overflowY: "auto",
        padding: "var(--space-4)",
        fontSize: 13,
        background: "var(--catfish-bg)",
        display: "flex",
        flexDirection: "column",
        gap: 10,
      }}
    >
      {fromChoices.length > 0 && (
        <FromAccountSelect choices={fromChoices} value={sendAccount} onChange={setFromPicked} disabled={sending || drafting} />
      )}
      {/* to */}
      <label style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
        <span style={{ width: 50, color: "var(--catfish-text-muted)", flex: "0 0 auto" }}>
          收件人
        </span>
        <RecipientInput
          ariaLabel="收件人"
          value={composeTo}
          onChange={setComposeTo}
          placeholder="填邮箱, 或打名字从知识库找人"
          style={{
            flex: 1,
            background: "var(--catfish-bg-elevated)",
            color: "var(--catfish-text)",
            border: "1px solid var(--catfish-border)",
            borderRadius: 4,
            padding: "6px 10px",
            fontSize: 13,
            fontFamily: "inherit",
          }}
        />
      </label>

      {/* cc */}
      <label style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
        <span style={{ width: 50, color: "var(--catfish-text-muted)", flex: "0 0 auto" }}>
          抄送
        </span>
        <RecipientInput
          ariaLabel="抄送"
          value={composeCc}
          onChange={setComposeCc}
          placeholder="可选, 多人逗号分隔"
          style={{
            flex: 1,
            background: "var(--catfish-bg-elevated)",
            color: "var(--catfish-text)",
            border: "1px solid var(--catfish-border)",
            borderRadius: 4,
            padding: "6px 10px",
            fontSize: 13,
            fontFamily: "inherit",
          }}
        />
      </label>

      {/* subject */}
      <label style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
        <span style={{ width: 50, color: "var(--catfish-text-muted)", flex: "0 0 auto" }}>
          主题
        </span>
        <input
          type="text"
          value={composeSubject}
          onChange={(e) => setComposeSubject(e.target.value)}
          style={{
            flex: 1,
            background: "var(--catfish-bg-elevated)",
            color: "var(--catfish-text)",
            border: "1px solid var(--catfish-border)",
            borderRadius: 4,
            padding: "6px 10px",
            fontSize: 13,
            fontFamily: "inherit",
          }}
        />
      </label>

      {/* P3.5.57 Phase 2: "让小鲶帮我拟稿" 按钮 + P3.5.158 新场景判空
          回复场景 originalMessage 非空且 bodyText 非空 → 按钮启用
          新建场景 originalMessage=null → 按钮禁用 + title 变文案
          回复场景但原邮件正文为空 → 按钮禁用 (拟不出稿, 老 DetailPane 相同逻辑) */}
      {/* 11/12: 新写的邮件 (没有原邮件) 拟稿用不了, 这一行不出 (原来是一个灰按钮白占一行) */}
      {originalMessage && <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <span style={{ width: 50, color: "var(--catfish-text-muted)", flex: "0 0 auto" }}>
          正文
        </span>
        {(() => {
          const canDraft = !!originalMessage?.bodyText;
          return (
            <button
              type="button"
              onClick={() => draftingLlm ? draftAbortRef.current?.abort() : void handleDraftWithLlm()}
              disabled={!canDraft}
              style={{
                background: draftLlmDone ? "var(--catfish-bg)" : "rgba(34, 197, 94, 0.1)",
                color: draftLlmDone ? "var(--catfish-text)" : "rgb(21, 128, 61)",
                border: draftLlmDone
                  ? "1px solid var(--catfish-border)"
                  : "1px solid rgba(34, 197, 94, 0.4)",
                borderRadius: 4,
                padding: "4px 10px",
                fontSize: 12,
                cursor: canDraft ? "pointer" : "not-allowed",
                fontFamily: "inherit",
                opacity: canDraft ? 1 : 0.4,
              }}
              title={
                canDraft
                  ? draftLlmDone
                    ? "不满意? 重新生成一份回复正文 (原邮件引用会保留)"
                    : `让${agentName}根据原邮件起一段回复草稿, 落到下面正文区. 你可改可不发.`
                  : originalMessage
                    ? "原邮件正文为空, 没法拟稿"
                    : "新建邮件无原邮件, 拟稿功能不可用"
              }
            >
              {draftingLlm
                ? <><Ico as={Stop} />停止拟稿</>
                : draftLlmDone
                  ? <><Ico as={ArrowClockwise} />重拟</>
                  : `让${agentName}帮我拟稿`}
            </button>
          );
        })()}
        {draftLlmError && (
          <span style={{ fontSize: 11, color: "rgb(220, 80, 60)" }}>
            ✗ 拟稿失败: {draftLlmError}
          </span>
        )}
        {draftRetry && (
          <span style={{ fontSize: 11, color: "var(--catfish-text-muted)" }}>
            <Ico as={HourglassSimple} />{draftRetry}
          </span>
        )}
        {/* 8/6: 让员工看得见这次拟稿到底参考了什么 —— 不显的话"读了资料"
            跟"没读"在界面上完全一样, 出问题也无从判断.
            8/7: 去掉 !draftLlmError 条件 —— 原来 LLM 失败就把这行藏了,
            于是 429 那次根本看不出检索成没成, 白丢一条诊断信息. */}
        {draftCtxNote && (
          <span style={{ fontSize: 11, color: "var(--catfish-text-muted)" }}>
            <Ico as={Paperclip} />{draftCtxNote}
          </span>
        )}
      </div>}

      {/* 8/21: [QUESTIONS] 协议 —— 模型说"信息不足, 先答我几个问题"。
          显示在这, **绝不进正文框** (进了就会被当草稿寄给对方, 见
          handleDraftWithLlm 里那段病历)。员工答完自己写, 或补充后点"重拟"。 */}
      {draftQuestions && (
        <div
          style={{
            fontSize: 12,
            lineHeight: 1.6,
            color: "var(--catfish-text)",
            background: "rgba(234, 179, 8, 0.10)",
            border: "1px solid rgba(234, 179, 8, 0.45)",
            borderRadius: 4,
            padding: "8px 10px",
            margin: "6px 0",
            whiteSpace: "pre-wrap",
          }}
        >
          小鲶写不了这份草稿, 先答它几个问题 (这段话不会发给对方):
          {"\n"}{draftQuestions}
        </div>
      )}

      {/* body */}
      <textarea
        value={composeBody}
        onChange={(e) => setComposeBody(e.target.value)}
        placeholder={forwardOf ? "附言 (可选), 例: 张工, 这封请看一下附件里的方案" : "正文..."}
        style={{
          flex: 1,
          minHeight: 200,
          background: "var(--catfish-bg-elevated)",
          color: "var(--catfish-text)",
          border: "1px solid var(--catfish-border)",
          borderRadius: 4,
          padding: "8px 12px",
          fontSize: 13,
          lineHeight: 1.6,
          fontFamily: "inherit",
          resize: "vertical",
        }}
      />

      {forwardOf && (
        <div style={{ fontSize: 12, color: "var(--catfish-text-muted)", lineHeight: 1.6 }} aria-label="转发说明">
          原邮件的正文 (发件人、时间、原排版) 会接在你写的附言后面一起转发
          {forwardOf.attachments.length > 0 ? "; 原来的附件列在下面「原有」, 不想带的点 × 去掉。" : "。"}
        </div>
      )}
      <ComposeAttachments
        added={addedAttachments}
        kept={keptAttachments}
        onChangeAdded={setAddedAttachments}
        onChangeKept={setKeptAttachments}
        disabled={sending || drafting}
        maxBytes={attachLimitMb * 1024 * 1024}
      />
      {drop.overlay}

      {/* 错误 / 成功提示 */}
      {sendError && (
        <div
          style={{
            padding: "8px 12px",
            background: "rgba(220, 80, 60, 0.1)",
            border: "1px solid rgba(220, 80, 60, 0.3)",
            borderRadius: 4,
            fontSize: 12,
            color: "rgb(220, 80, 60)",
            lineHeight: 1.5,
          }}
        >
          <strong>✗ 发送失败</strong>
          <br />
          {sendError}
        </div>
      )}
      {sendResult && (
        <div
          style={{
            padding: "8px 12px",
            background: "rgba(34, 197, 94, 0.1)",
            border: "1px solid rgba(34, 197, 94, 0.3)",
            borderRadius: 4,
            fontSize: 12,
            color: "rgb(21, 128, 61)",
          }}
        >
          {sendResult} (2 秒后关闭)
        </div>
      )}

      {/* 行动按钮区 */}
      <div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "center" }}>
        <button
          type="button"
          onClick={() => {
            setSendConfirmPending(false);
            setSendError(null);
            onClose();
          }}
          disabled={sending}
          style={{
            background: "transparent",
            color: "var(--catfish-text-muted)",
            border: "1px solid var(--catfish-border)",
            borderRadius: 4,
            padding: "8px 14px",
            fontSize: 13,
            cursor: sending ? "wait" : "pointer",
            fontFamily: "inherit",
            whiteSpace: "nowrap",
          }}
        >
          取消
        </button>
        <button
          type="button"
          onClick={() => void handleSaveDraft()}
          disabled={sending || drafting || attachmentsTooBig}
          style={{
            background: "var(--catfish-bg)",
            color: "var(--catfish-text)",
            border: "1px solid var(--catfish-border)",
            borderRadius: 4,
            padding: "8px 14px",
            fontSize: 13,
            cursor: drafting ? "wait" : "pointer",
            fontFamily: "inherit",
            whiteSpace: "nowrap",
          }}
          title="保存到 Mail.app Drafts, 不发送. 等会儿去 Mail.app 改完自己发."
        >
          {drafting ? "保存中…" : <><Ico as={FloppyDisk} />仅保存草稿</>}
        </button>
        <button
          type="button"
          onClick={() => void handleSendNow()}
          disabled={sending || !composeTo.trim() || attachmentsTooBig}
          style={{
            background: sendConfirmPending ? "rgba(34, 197, 94, 0.15)" : "var(--catfish-cyan)",
            color: sendConfirmPending ? "rgb(21, 128, 61)" : "#fff",
            border: sendConfirmPending
              ? "1px solid rgb(21, 128, 61)"
              : "1px solid var(--catfish-cyan)",
            borderRadius: 4,
            padding: "8px 14px",
            fontSize: 13,
            fontWeight: sendConfirmPending ? 600 : 500,
            cursor: sending ? "wait" : !composeTo.trim() ? "not-allowed" : "pointer",
            fontFamily: "inherit",
            marginLeft: "auto",
            whiteSpace: "nowrap",
          }}
          title={
            sendConfirmPending
              ? "再次点击确认发送 (3s 内有效)"
              : "起草 + 发送邮件. 红线: 必须人工点这个按钮."
          }
        >
          {sending
            ? "发送中…"
            : sendConfirmPending
              ? <><Ico as={PaperPlaneTilt} />再次点击确认 (3s)</>
              : <><Ico as={PaperPlaneTilt} />发送</>}
        </button>
      </div>
    </div>
  );
}
