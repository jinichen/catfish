/** 对话 tab 顶层 —— 左侧 SessionList sidebar | 右侧 ChatPanel。
 *
 * Plan C Week 3 (P0-3.1 + 3.2):
 *   - 左侧拉 ~/.hermes/state.db sessions, 区分 cli/companion 来源
 *   - 点列表项 → sessions_get 拉全部 messages → ChatStore.loadSession
 *   - "+ 新对话" → reset store, persistedSessionId 清空, 下次 send 自动新建
 *   - 流式输出中, sidebar 切换 / 新建按钮禁用 (避免条件竞争)
 */

import { ExpertPicker } from "./ExpertPicker";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useChat } from "../../hooks/useChat";
import { useChatStore } from "../../store/chat";
import { useUIStore } from "../../store/ui";
import { useCatalog } from "../../hooks/useCatalog";
import { getSession, sessionGetTaskUid, sessionUpdateTitle } from "../../lib/tauri";
import { chatMessageCount } from "../../lib/sessionMessages";
import * as streamRegistry from "../../lib/streamRegistry";
import ChatPanel from "./ChatPanel";
import SessionAttachmentsBar from "./SessionAttachmentsBar";
import ChatModelPicker from "./ChatModelPicker";
import ChatSidebar from "./ChatSidebar";
// P3.5.17.c.2 (6/17): ContextCounter 砍 — cumulative cost ≠ ctx 占用, 同款数学错.
// import ContextCounter from "./ContextCounter";  // BL-CONTEXT-COUNTER (5/13)
// P3.3.19 C Phase 3 (6/11): 工作台 chat 加 task picker, 让员工直接从工作台进 task 上下文
// (跟早安 DetailPane 共享同一 session, 哪边发都进同条 db row)
import TaskPicker from "./TaskPicker";
// 11/07: 对话右侧栏 —— 成果 (小鲶生成的网页 / 文档 / 表格 / 图片) + 浏览器 (小鲶在操作的网页)
import ArtifactPanel from "./artifacts/ArtifactPanel";
import { useCardPanelStore } from "../../store/cardPanel";
import { useArtifactAutoOpen } from "./artifacts/useArtifactAutoOpen";
import { usePolledApprovals } from "../../hooks/usePolledApprovals";
import { useArtifactStore } from "../../store/artifacts";
import { sessionArtifactPaths } from "../../lib/artifactKinds";
import { handoffStep } from "../../lib/chatHandoff";

export default function ChatTab() {
  const { catalog } = useCatalog();
  // P3.5.139 (6/29 林舟"都要去除硬编码"): 删 "catfish-private-main" 字面值兜底.
  // 5/28 起 useChat._initialModel 已禁用 (注释在 useChat.ts:60), 这个 defaultModel
  // 真正只是兼容入参形态. 实际 store.model 来源:
  //   1. Phase 4 App.tsx 启动 useEffect 拿 picker_config::current_model() 注入
  //   2. ChatTab useEffect line 166-172 catalog.default fetch 后注入
  //   3. 用户 picker 手选
  // 都没拿到 → store.model="" → ChatPanel send 时 gateway 显式报错
  // ("model 为空" 比静默兜底 catfish-private-main 更清晰, 客户改 catalog
  // 后不会出现"看着正常但其实走老 model"的鬼影 bug).
  const defaultModel = catalog?.default || catalog?.models?.[0]?.id || "";

  const {
    messages,
    isStreaming,
    isCancelling,
    streamingId,
    model,
    setModel,
    send,
    cancel,
    enqueue,                // BL-HERMES013-RED-1A (5/13 ACP /queue): 排队下一条
    resendFromUserMsg,      // BL-COMPANION-RESEND (7/23 达华 POC 催): user msg 🔄 重发
    editAndResendUserMsg,   // BL-COMPANION-EDIT (7/23 P1): user msg ✏️ 编辑后重发
    // P3.5.20.1 (6/17): steer 砍 — 整链退役.
    reset,
  } = useChat(defaultModel);

  const pendingEmailChat = useUIStore((s) => s.pendingEmailChat);
  const consumeEmailChat = useUIStore((s) => s.consumeEmailChat);
  const setActiveEmailChatId = useUIStore((s) => s.setActiveEmailChatId);
  const autoSentEmailRequest = useRef<string | null>(null);

  /**
   * 邮件交接必须走 useChat.send(): 它负责创建 session、持久化 user message、
   * tool calls 和 assistant response。旧的 UI store 主动消息路径只追加 assistant,
   * 并在另一个异步分支创建 session, 这会让模型根本没有收到“请处理这封邮件”的请求。
   *
   * 等模型准备好后再消费 action。reset 只清空当前 Companion 视图并
   * 开新 session, 不会删除旧 session, 这样邮件上下文不会混入上一段聊天。
   *
   * 12/03: 工作台里有任务在跑时不再等它跑完 (原来卡在 isStreaming, 邮件要等那个任务结束才发)。
   * 跟下面提醒条一样: 先 reset 开新对话 (不打断老的流, 它在后台跑完), 重渲染后拿到新的 send 再发。
   */
  useEffect(() => {
    const step = handoffStep({
      pendingRequestId: pendingEmailChat?.requestId,
      sentRequestId: autoSentEmailRequest.current,
      hasModel: !!model,
      isStreaming,
    });
    if (step === "wait") return;
    if (step === "new-chat-first") {
      reset();
      return;
    }

    const action = consumeEmailChat();
    if (!action) return;
    autoSentEmailRequest.current = action.requestId;
    setActiveEmailChatId(action.emailId);

    void (async () => {
      reset();
      try {
        await send(action.prompt);
      } catch (error) {
        console.warn("[catfish chat] 邮件交接发送失败:", error);
      } finally {
        // 不要清掉另一个随后排队并已启动的邮件请求的状态。
        if (useUIStore.getState().activeEmailChatId === action.emailId) {
          setActiveEmailChatId(null);
        }
      }
    })();
  }, [
    pendingEmailChat,
    model,
    isStreaming,
    consumeEmailChat,
    setActiveEmailChatId,
    reset,
    send,
  ]);

  /** 父组件持有 sidebar 的 refresh key —— 发完一条消息后 bump 让左侧列表重拉 */
  const [refreshKey, setRefreshKey] = useState(0);

  /**
   * 11/07 提醒条主按钮 (「让小鲶看看还差啥」「展开看看」…): 跟上面邮件交接同一条路 ——
   * reset 开新对话 + useChat.send 发第一句用户消息, 由 send 自己建会话、落库。
   * 提醒不再塞进当前打开的那段对话 (旧 startProactiveChat 的毛病)。
   *
   * 会话标题按那件事起 (「待办：11/9 材料闭环」), 不然左边列表里只看得到第一句
   * 「（这条是从待办到期提醒点进来的）」, 几条提醒点出来的会话分不清。send 一开头就建会话,
   * 盯着 persistedSessionId 从空变成新 id 那一下改标题, 不用等整轮回答结束。
   */
  const pendingReminderChat = useUIStore((s) => s.pendingReminderChat);
  const autoSentReminderRequest = useRef<string | null>(null);
  useEffect(() => {
    // 当前对话还在出字: 不等它 —— 先开新对话 (跟「+ 新对话」一样不打断老的流, 它在后台跑完)。
    // reset 把 isStreaming 清掉, 重渲染后拿到新的 send (老的 send 闭包里 isStreaming=true 会直接不发) 再走下面。
    const step = handoffStep({
      pendingRequestId: pendingReminderChat?.requestId,
      sentRequestId: autoSentReminderRequest.current,
      hasModel: !!model,
      isStreaming,
    });
    if (step === "wait") return;
    if (step === "new-chat-first") {
      reset();
      return;
    }
    const action = useUIStore.getState().consumeReminderChat();
    if (!action) return;
    autoSentReminderRequest.current = action.requestId;

    reset();
    let titled = false;
    const unsub = useChatStore.subscribe((s) => {
      const sid = s.persistedSessionId;
      if (titled || !sid) return;
      titled = true;
      unsub();
      void sessionUpdateTitle(sid, action.title)
        .then(() => setRefreshKey((k) => k + 1))
        .catch((e) => console.warn("[catfish chat] 提醒会话改标题失败:", e));
    });
    void (async () => {
      try {
        await send(action.prompt);
      } catch (error) {
        console.warn("[catfish chat] 提醒交接发送失败:", error);
      } finally {
        if (!titled) unsub();
        setRefreshKey((k) => k + 1);
      }
    })();
  }, [pendingReminderChat, model, isStreaming, reset, send]);

  const persistedSessionId = useChatStore((s) => s.persistedSessionId);
  const loadSession = useChatStore((s) => s.loadSession);
  const loadSessionAttachments = useChatStore((s) => s.loadSessionAttachments);
  // P3.5.30 (6/17 林舟): registry restore 消费 stream 中 / 完后真 messages 镜像.
  const setMessages = useChatStore((s) => s.setMessages);
  // P3.5.29 Phase 6.3 (6/17 林舟): catalog.default → picker 联动, 用户
  // picker 选过的 真不被覆盖** (modelPickedByUser flag).
  const modelPickedByUser = useChatStore((s) => s.modelPickedByUser);
  const setModelInStore = useChatStore((s) => s.setModel);
  // P3.5.8 BL-FILE-SESSION-INDEX-V1 Phase 2 (6/16 林舟): resume 时还原历史 image
  // base64 到 message.attachments, 让后续 toWire 走 multipart 带图给 vision LLM.
  // 老 Phase 1 只持久化 metadata, 切走 session / 重启 Companion 后历史图在 wire
  // 里失踪, gateway user_multipart=0, 私有 vision 模型空跑, 小鲶编借口.
  const restoreImageAttachments = useChatStore((s) => s.restoreImageAttachments);

  // P3.3.19 C Phase 3 (6/11): 当前 session 关联的 task_uid (null = 普通对话).
  // sidecar catfish_session_metadata 查. 每次 session 切换重拉.
  const [currentTaskUid, setCurrentTaskUid] = useState<string | null>(null);
  useEffect(() => {
    if (!persistedSessionId) {
      setCurrentTaskUid(null);
      return;
    }
    let cancelled = false;
    void sessionGetTaskUid(persistedSessionId)
      .then((uid) => {
        if (!cancelled) setCurrentTaskUid(uid);
      })
      .catch((e) => {
        if (!cancelled) {
          console.warn("[ChatTab] sessionGetTaskUid 失败:", e);
          setCurrentTaskUid(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [persistedSessionId]);

  const [loadError, setLoadError] = useState<string | null>(null);

  /** BL-COMPANION-UX2 (5/12): streaming 中点列表切换.
   *
   * BL-MULTI-SESSION-STREAM (5/24 林舟): 老逻辑切走前 cancel() abort 当前流, 长任务
   * 被打断. 新逻辑跟 streamRegistry 配合 — 切走**不再 abort**, 老 stream 在 registry
   * 里继续跑直到完成, 持久化到 db (用 ctx.sessionId 锁定写到对的 session). 用户切回
   * 来时 loadSession 从 db 读最新内容, 看到 stream 还在 / 已完成.
   *
   * BL-SWITCH-CONFIRM (5/24): 老的二次确认也撤掉 — 切走没"破坏性后果"了, 别打扰用户.
   * sidebar 上的 ⏳ 徽章 (Step 3.5) 会告诉员工"那条还在跑".
   */
  const handleSelect = useCallback(
    async (id: string) => {
      if (id === persistedSessionId) return; // 点的就是当前
      // ★ 不再 cancel! stream 继续在 registry 里跑.
      try {
        const detail = await getSession(id);
        loadSession(detail);
        // BL-FILE-SESSION-INDEX-V1 Phase 1 (5/30): 异步拉该 session 历史附件 list.
        // 不阻塞 loadSession (附件慢一点显出来不影响读消息). store 内部有 race 防护.
        void loadSessionAttachments(id);
        // P3.5.8 Phase 2 (6/16): 同上 fire-and-forget — 异步读图片 base64 还原
        // message.attachments. UI 先显纯文字 + "[📎 1 张图]" 占位, base64 拉好后
        // patch 进 messages. 切走 session 时 store 用 persistedSessionId 防 race
        // 不污染新会话.
        void restoreImageAttachments(detail);
        setLoadError(null);
      } catch (e) {
        console.error("[catfish chat] 切换会话失败:", e);
        setLoadError(`切换失败: ${e}`);
      }
    },
    [persistedSessionId, loadSession, loadSessionAttachments, restoreImageAttachments],
  );

  /** BL-COMPANION-UX2 (5/12): streaming 中也能点"+ 新对话".
   * BL-MULTI-SESSION-STREAM (5/24): 同 handleSelect, 开新对话**不再 abort** 老 stream.
   * 老 stream 在 registry 里继续跑完, 自己持久化. 新对话独立 reset store.
   */
  const handleNew = useCallback(async () => {
    if (messages.length === 0 && !persistedSessionId) return;
    // ★ 不再 cancel! 老 stream 在 streamRegistry 里自跑完.
    reset();
    setLoadError(null);
  }, [messages.length, persistedSessionId, reset]);

  // 10/26: 别处要打开某段对话 (那段对话在等批准, 见 store/approvals.ts) —— 挂载时和之后都接
  const pendingSessionFocus = useUIStore((s) => s.pendingSessionFocus);
  useEffect(() => {
    if (!pendingSessionFocus) return;
    const sid = useUIStore.getState().consumeSessionFocus();
    if (sid) void handleSelect(sid);
  }, [pendingSessionFocus, handleSelect]);

  // 10/18: 对话里「切到 X」按钮 → 新开一个跟专家的会话
  useEffect(() => {
    const h = () => void handleNew();
    window.addEventListener("catfish:new-chat", h);
    return () => window.removeEventListener("catfish:new-chat", h);
  }, [handleNew]);

  /** 包一层 send: 完成后 bump refreshKey 让 sidebar 看到新会话 / 新 message_count */
  const handleSend = useCallback(
    async (text: string, attachments: import("../../types/chat").Attachment[] = []) => {
      await send(text, attachments);
      setRefreshKey((k) => k + 1);
    },
    [send],
  );

  /** P3.5.29 Phase 6.3 (6/17 林舟) — catalog.default → picker 联动.
   *
   * 林舟诉求 (P3.5.29 verbatim): "改 yaml 全代码跟着走" → picker 也该联动.
   * 5/28 disable render-time setModel 副作用 保留 (修 picker 反 bug 核心).
   * 这 effect: 只在用户没主动 picker 选过 (`!modelPickedByUser`) 时
   * 接 catalog.default → store.model. 用户 picker 选过 → 永不被覆盖.
   *
   * 生命周期:
   *   - 首次启动: modelPickedByUser=false, catalog.default fetch 后触发 effect
   *     → setModelInStore(default, **false**) → modelPickedByUser 仍 false.
   *   - 用户 picker 改: setModel(m, true) → modelPickedByUser=true → effect 跳过.
   *   - catalog 15s polling 改 default: effect deps catalog?.default 触发 →
   *     **如果 !modelPickedByUser** propagate, 否则**跳过**.
   *
   * (原来这里还写着"reset() 新对话 → modelPickedByUser=false → effect 重新接管",
   *  那条设计 store/chat.ts:385 已经撤回了 —— reset 不再动 modelPickedByUser。
   *  留着会让人以为开新对话会重新吃 catalog.default。)
   *
   * ⚠ 8/10: 这里传的 `false` **只影响 store, 不再落盘**。之前 setModel 里写文件
   * 那句在 pickedByUser 判断外面, 于是这个"自动 propagate"把 roles.yaml 的
   * chat_default (deepseek) 写进了员工的 ~/.catfish/picker_state.json,
   * hermes 侧读文件的 memory plugin 全被带到公网去了。见 store/chat.ts setModel。
   */
  useEffect(() => {
    if (modelPickedByUser) return;
    if (!catalog?.default) return;
    if (catalog.default === model) return;
    // pickedByUser = false — signal catalog 自动 propagate, 不锁 picker
    setModelInStore(catalog.default, false);
  }, [catalog?.default, modelPickedByUser, model, setModelInStore]);

  /** P3.5.30 (6/17 林舟) — registry restore + 实时 sync.
   *
   * 修 P3.5.21 原 bug "切走 chat 再回来不见消息": 5/24 BL-MULTI-SESSION-STREAM
   * 只 ship 半边 — controller 跨生命周期跑, 镜像 messages + restore 没 wire.
   * 用户 stream 中切 tab → stream 完成 → 老 finish() 立即 delete registry → 切回
   * Chat tab store 真 stream 之前 snapshot → 等 polling 5 秒才 sync db.
   *
   * 这 effect:
   *   1. mount 时 get(persistedSessionId) → 有 stream 中 / 完后镜像 → setMessages
   *      恢复. stream 完成态dismiss(清 registry).
   *   2. subscribe stream 中 切回 真实时 sync** (onDelta 真 ms 级更新 UI).
   *      stream 结束 → dismiss.
   *
   * 前提: useChat.flushThisRound / onDone 镜像 store messages → registry.update
   * (P3.5.30 配套改动). 老路径 (没镜像): registry 只 messages = [] restore 不到,
   * setMessages 清空 store 真bug**. guard: state.messages.length > 0 才 restore.
   */
  useEffect(() => {
    if (!persistedSessionId) return;

    const tryRestore = (): boolean => {
      const state = streamRegistry.get(persistedSessionId);
      if (!state) return false;
      // guard: registry messages 空 stale 老 useChat path 真没镜像**, 别覆盖 store.
      if (state.messages.length === 0) return false;
      setMessages(state.messages);
      if (!state.isStreaming) {
        streamRegistry.dismiss(persistedSessionId);
      }
      return true;
    };

    // mount 时立即 restore (用户切回0 延迟看 final)
    tryRestore();

    // stream 中 切回 实时 sync (subscribe onDelta raf 触发)
    const unsub = streamRegistry.subscribe(persistedSessionId, () => {
      tryRestore();
    });
    return unsub;
  }, [persistedSessionId, setMessages]);

  // 5/7 BL-D14: 当前选中的 session 也自动 polling — 5s 一次重拉 detail.
  // 让微信 / 飞书 / 企微进来的新消息自动 append 到 chat 面板.
  //
  // 关键约束 (防体验崩):
  //   1. streaming 中不 poll (会跟当前流式响应冲突)
  //   2. 没选中 session 不 poll
  //   3. message_count 没变就不重 load (避免 React 重渲染抖动)
  useEffect(() => {
    if (!persistedSessionId) return;
    if (isStreaming) return;
    const POLL_MS = 5000;
    let lastMsgCount = messages.length;
    const t = window.setInterval(async () => {
      if (isStreaming) return;
      try {
        const detail = await getSession(persistedSessionId);
        // detail.meta.messageCount 是 state.db 真实总数
        // 如果跟当前 messages 长度差了 (微信/飞书/企微 进来新消息), reload
        // 11/24: 只数对话消息 —— hermes 每轮末尾记的 session_meta 行也算进 messageCount,
        // 害得每轮答完都从库里整段重读一遍 (全部消息重挂 = 闪一下)
        const dbCount = chatMessageCount(detail);
        if (dbCount > lastMsgCount) {
          lastMsgCount = dbCount;
          loadSession(detail);
          // BL-FILE-SESSION-INDEX-V1 Phase 1: polling 拉新消息时同步刷附件 list
          // (微信/飞书新消息可能带附件 metadata)
          void loadSessionAttachments(persistedSessionId);
          // 同时 bump refreshKey, sidebar 也跟着刷
          setRefreshKey((k) => k + 1);
        }
      } catch {
        // 网络抖 / state.db 锁 — silent, 下次 tick 再试
      }
    }, POLL_MS);
    return () => window.clearInterval(t);
  }, [persistedSessionId, isStreaming, messages.length, loadSession, loadSessionAttachments]);

  const artifactView = useArtifactStore((s) => s.view);
  // 11/24 右栏「待处理」只放这个会话的卡片: 换会话 / 新对话清空 (对话里那一行画出来时会重新登记)。
  // 用 layout effect: 它在所有 useEffect 之前跑, 不会把子组件 (ToolCards) 同一轮刚登记的卡片又清掉
  const noMessages = messages.length === 0;
  useLayoutEffect(() => {
    useCardPanelStore.getState().reset();
  }, [persistedSessionId, noMessages]);
  const artifactPaths = useMemo(() => sessionArtifactPaths(messages), [messages]);
  useArtifactAutoOpen(messages, isStreaming, persistedSessionId);
  usePolledApprovals(persistedSessionId, isStreaming); // 11/24: 窗口没连着那一轮时批准卡片也弹得出来

  return (
    <div className={artifactView ? "chat-workspace chat-workspace--with-artifact" : "chat-workspace"}>
      <ChatSidebar
        activeId={persistedSessionId}
        onSelect={handleSelect}
        onNew={handleNew}
        refreshKey={refreshKey}
        busy={isStreaming}
      />

      <div className="chat-workspace__main">
        <header className="chat-workspace__header">
          <div className="chat-workspace__context">
            {/* 五一 sprint 5/3 BL-D11: 占位 🐟 → 小尺寸正式头像 */}
            {/* P3.3.22 (6/11): flex-shrink: 0 + nowrap — 防 TaskPicker 加进来后
                "对话" 两字被竖向压扁 (header 一行塞太多撞挤). */}
            <span className="chat-workspace__context-title">
              <img src="/catfish-avatar.svg" alt="" width={18} height={18} style={{ display: "block" }} />
              <span className="chat-workspace__context-label">对话</span>
            </span>
            {persistedSessionId && (
              <span
                title={persistedSessionId}
                className="chat-workspace__session-id"
              >
                · {persistedSessionId}
              </span>
            )}
            {messages.length > 0 && (
              <span className="chat-workspace__message-count">
                · {messages.length} 条
              </span>
            )}
          </div>

          {/* P3.3.22 (6/11): 右组 flex-shrink: 0 防被左组 sessionId 撑挤. */}
          <div className="chat-workspace__controls">
            {/* P3.3.19 C Phase 3 (6/11): task picker — 让员工从工作台直接进
                早安 task 上下文聊. 选了 task 走跟 DetailPane 同 sessionId. */}
            <TaskPicker
              currentTaskUid={currentTaskUid}
              onSelectSession={(sid) => {
                if (sid) {
                  void handleSelect(sid);
                } else {
                  void handleNew();
                }
              }}
              model={model}
              disabled={isStreaming}
            />
            {/* P3.5.17.c.2 (6/17): ContextCounter 砍 — cumulative cost / ctx_window
                数学错, 误导. hermes 自带 ContextCompressor 处理 ctx, 不需 Companion 算. */}
            {/* 10/18: 找谁 —— 小鲶 / 本机专家; 换人就开新对话 */}
            <ExpertPicker disabled={isStreaming} onSwitch={() => void handleNew()} />
            <ChatModelPicker current={model} onChange={setModel} onNewChat={() => void handleNew()} />
          </div>
        </header>

        {loadError && (
          <div
            style={{
              padding: "8px 12px",
              fontSize: 12,
              background: "rgba(220, 38, 38, 0.08)",
              color: "#dc2626",
              borderBottom: "1px solid var(--catfish-border)",
            }}
          >
            {loadError}
          </div>
        )}

        <SessionAttachmentsBar />

        <div className="chat-workspace__panel">
          {!model ? (
            // P3.5.140 (6/29 林舟"ChatTab loading skeleton 纯文本 正在加载模型 + disable send button"):
            // store.model 空 = picker_model 文件没拿到 (App.tsx 启动 useEffect 没注入) +
            // catalog.default 也还没 fetch 到 (ChatTab catalog useEffect 没触发).
            // 一律 ChatPanel 不渲染 — 没输入框/send button = 自动 disable.
            // hooks 顺序不变 (conditional 只在 JSX, 不在 hooks).
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                height: "100%",
                color: "var(--catfish-text-muted)",
                fontSize: 14,
              }}
            >
              正在加载模型...
            </div>
          ) : (
          <ChatPanel
            messages={messages}
            isStreaming={isStreaming}
            streamingId={streamingId}
            onSend={handleSend}
            isCancelling={isCancelling}
            onCancel={cancel}
            onEnqueue={enqueue}
            onResendFromUserMsg={resendFromUserMsg}
            onEditAndResendUserMsg={editAndResendUserMsg}
            onReset={reset}
          />
          )}
        </div>
      </div>

      {artifactView && <ArtifactPanel paths={artifactPaths} />}
    </div>
  );
}
