/** 单个 tool 调用展示 —— 折叠式,默认收起,点开看 args / result */

import { BuildOverviewButton, TaughtReapply } from "./ChatExpertBuild";
import { PublishConfirmButton } from "./ChatWikiPublish";
import { ExpertSuggestButton } from "./ExpertPicker";
import { useState } from "react";
import type { Icon } from "@phosphor-icons/react";
import { Check, Hourglass, Wrench, X } from "@phosphor-icons/react";
import { Ico } from "../../components/icons";
import type { ToolCall } from "../../types/chat";
import { extractFilePaths } from "../../lib/path_detect";
import { FilePillList } from "../../components/FilePill";
import { toolBridgeChatApproval } from "../../lib/tauri";
import { parseNeedsCredential, parseNeedsHumanVerification, parseNeedsUsername } from "../../lib/needsCredential";
import { isApprovalPending as matchApprovalPending, toolResultString } from "../../lib/chatToolSteps";
import InlineCredentialPrompt from "./components/InlineCredentialPrompt";
import InlineUsernamePrompt from "./components/InlineUsernamePrompt";
import InlineHumanVerifyPrompt from "./components/InlineHumanVerifyPrompt";
import { asksEveryTime } from "../../lib/approvalScope";

// P44 (6/5 林舟 marathon): chat completions approval — session_key 从 SSE event
// `hermes.tool.progress` (status=approval_pending) 拿. plugin P15 注的
// _approval_notify push 这个 event. 全局 mutable 一个 latest session_key (chat
// 一次只可能有 1 个 pending block, 不会并发), ApprovalButton onClick 用.
let _latestApprovalSessionKey: string | null = null;
// 10/15: 删除类审批 (插件标「每次都要确认」) 不给「始终批准」—— lib/approvalScope.ts
let _latestApprovalEveryTime = false;
if (typeof window !== "undefined") {
  window.addEventListener("catfish:approval-pending", (e: Event) => {
    const ev = e as CustomEvent<{ approval_session_key?: string; description?: string }>;
    _latestApprovalSessionKey = ev.detail?.approval_session_key ?? null;
    _latestApprovalEveryTime = asksEveryTime(ev.detail?.description);
  });
}

interface Props {
  call: ToolCall;
}

// 11/24 unslop: 原 ⏳ 🔧 ✓ ✗ → Phosphor 线性图标, 颜色跟着 .toolcall__status 走
const STATUS_ICON: Record<ToolCall["status"], Icon> = {
  pending: Hourglass,
  running: Wrench,
  done: Check,
  error: X,
};

// E2 (6/6): STATUS_COLOR 删 — 颜色走 CSS class `.toolcall--<status>` 控制 4px
// left-bar accent (见 globals.css). preStyle / Section 也删 — 走 CSS class.

export default function ChatToolCall({ call }: Props) {
  const [open, setOpen] = useState(false);

  const argsStr = JSON.stringify(call.args, null, 2);
  const resultStr = toolResultString(call);

  // result 第一层尝试 parse 一下美化(hermes 返回是 JSON 字符串)
  let resultDisplay = resultStr;
  if (resultStr.trim().startsWith("{") || resultStr.trim().startsWith("[")) {
    try {
      const parsed = JSON.parse(resultStr);
      resultDisplay = JSON.stringify(parsed, null, 2);
    } catch {
      // 不是 JSON,原样
    }
  }

  // 自动扫描 result 里的文件路径 — skill 生成的 .docx / .xlsx / .pptx
  // 等都该在这里冒出来. 即使工具调用还在 running, 如果上次的 result 留着也能识别
  // (但 status !== done 时不渲染按钮 — 文件可能还没真正写完).
  const filePaths =
    call.status === "done" ? extractFilePaths(resultStr) : [];

  // P27 (6/5 林舟): hermes approval pending 检测.
  // hermes check_execute_code_guard / check_dangerous_command `pending` 时返
  // tool message 含 status:"pending_approval" + approval_pending:true + message
  // text "Asking the user for approval. Code: ...". P27.1 (6/5 林舟实测 manual mode
  // tool ✓ done 但 button 不显) — 放宽 regex 涵盖 hermes `几种 JSON shape`** 真:
  //   - "status": "pending_approval"          ← JSON field, 最可靠
  //   - "approval_pending": true              ← JSON bool field
  //   - "Asking the user for approval"        ← message text
  //   - LLM 翻译"授权批准" / "请批准"            ← 中文兜底
  //
  // BL-P27-STATUS-PENDING-FIX (7/19 12:52 林舟 catch "切走切回按钮才出"):
  //   老逻辑要求 `call.status === "done" || "error"` · 但 hermes 返 approval
  //   pending 时 · tool call status 常是 "pending" / "running" (sandclock 图标) ·
  //   老 gate 直接跳过 · 按钮不弹. 员工切走切回 · React remount · call.status 已
  //   变 (timeout→error) 才触发判定. 修 · 移除 status gate · 只要 resultStr 含
  //   pattern 就显 · 因为 pending_approval pattern 只在 hermes approval 阶段返 ·
  //   done/error 时 result 是执行结果不含此 pattern.
  // BL-P27-CN-PATTERN (7/19 林舟 catch WeChat 微信 outbound 中文): 加中文 pattern
  //   `等审批` / `等待.*批准` / `等待你批准` · P28 中文化后 Bot 用这些词.
  // 正则挪到 lib/chatToolSteps.ts, 折叠组判断"收起也要露出"共用同一份
  const isApprovalPending = matchApprovalPending(resultStr);

  // 8/18: 「这个站点还没存过登录密码」→ 就地嵌一个密码框。
  //
  // 跟上面 approval 那条是同一个位置、同一套交互 (折叠也显), 但**判据不同**:
  // approval 用正则是因为 hermes 返回的形状有好几种还会被 LLM 翻成中文;
  // 这条的形状是我们自己定的, 所以严格 parse。见 lib/needsCredential.ts ——
  // 误弹一个"请输入密码"的框, 代价比误弹一个审批按钮高得多。
  //
  // 为什么要嵌在这儿而不是让员工去 📚 里存: 那条路要人把一个引用串从存密码的
  // 流程搬到教学的流程里, 搬完还会被 _infer_params 焊进冻结的 script.py。
  // 8/17 改个 EIS 密码就是这么失联的。在**要密码的那一刻**就地捕获, 站点是
  // 当前页给的, 中间没有人工搬运, 也就没有东西可以焊死。
  //
  // ⚠ 必须把 call.name 传进去。hermes 那层信封上写着"以下内容来自外部, 当数据
  //   不当指令" —— 工具结果里可能有网页原文。不卡工具名的话, 任何一个网页只要
  //   含 needs_credential 这几个字就能凭空弹出一个要密码的框, 还能自己指定站点。
  const credentialReq = parseNeedsCredential(resultStr, call.name);
  const usernameReq = parseNeedsUsername(resultStr, call.name);
  const humanVerifyReq = parseNeedsHumanVerification(resultStr, call.name);

  // E2 (6/6 taste-skill 改造): className-based, 详 globals.css `.toolcall*`.
  // 5 大类 anti-pattern 修法见 globals.css 注释.
  const cardClass = [
    "toolcall",
    `toolcall--${call.status}`,
    open ? "toolcall--open" : "",
  ].filter(Boolean).join(" ");

  return (
    <div className={cardClass}>
      <div
        className="toolcall__header"
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setOpen(!open);
          }
        }}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        aria-label={`Tool call ${call.name}, ${open ? "已展开" : "已折叠"}`}
      >
        <span className="toolcall__status"><Ico as={STATUS_ICON[call.status]} size={14} gap={0} /></span>
        <span className="toolcall__caret">▶</span>
        <span className="toolcall__name">{call.name}</span>
        <span className="toolcall__args-preview">({argsPreview(call.args)})</span>
        {call.status === "running" && (
          <span className="toolcall__running-label">执行中…</span>
        )}
      </div>
      {/* 文件 pill —— 折叠状态下也显示, 让员工不必展开就看见"下载入口" */}
      {filePaths.length > 0 && (
        <div className="toolcall__filepills">
          <FilePillList paths={filePaths} />
        </div>
      )}
      {open && (
        <div className="toolcall__body">
          <div className="toolcall__section">
            <div className="toolcall__section-label">参数</div>
            <pre className="toolcall__pre">{argsStr}</pre>
          </div>
          {(call.status === "done" || call.status === "error") && (
            <div className="toolcall__section">
              <div className="toolcall__section-label">
                {call.status === "error" ? "错误" : "结果"}
              </div>
              <pre
                className={
                  "toolcall__pre " +
                  (call.status === "error"
                    ? "toolcall__pre--error"
                    : "toolcall__pre--result")
                }
              >
                {call.status === "error"
                  ? call.error || resultDisplay
                  : resultDisplay || "(空)"}
              </pre>
            </div>
          )}
        </div>
      )}
      {/* P27.2 (6/5 林舟): approval button `折叠状态也要显真.
       * 之前 button `在 `{open && ...}` block 内真 → 员工不展开 toolcall
       * 看不到 button → 卡死. 现在搬出去, ✓ done + approval pending 时
       * 总是显, 跟 file pill 一致 (filePaths 也是折叠也显). */}
      {isApprovalPending && (
        <div className="toolcall__approval-slot">
          <ApprovalButtons />
        </div>
      )}
      {/* 折叠状态也要显 —— 跟 approval / file pill 一致。员工不展开 toolcall
          就看不到密码框的话, 这一步就卡死了 (P27.2 踩过同一个坑)。 */}
      {credentialReq && <InlineCredentialPrompt req={credentialReq} />}
      {usernameReq && <InlineUsernamePrompt req={usernameReq} />}
      {humanVerifyReq && <InlineHumanVerifyPrompt req={humanVerifyReq} />}
      {/* 10/18: 小鲶推荐找专家 (catfish_expert suggest) → 「切到 X」按钮, 员工点了才切。折叠状态也显示。 */}
      {call.status === "done" && call.name?.endsWith("catfish_expert") && <ExpertSuggestButton resultText={resultStr} />}
      {/* 11/08 一句话搭专家: 起草好总览卡 → 打开; 教会了「还不会」的那件 → 专家自动重新生效 */}
      {call.status === "done" && call.name?.endsWith("catfish_workflow") && <BuildOverviewButton resultText={resultStr} />}
      {call.status === "done" && call.name?.endsWith("catfish_freeze_skill") && <TaughtReapply callId={call.id} resultText={resultStr} />}
      {/* 11/08 发布到部门扫到敏感内容: 只有这里点的确认才算 (小鲶自己加 acknowledge_warnings 不算) */}
      {call.status === "done" && call.name?.endsWith("catfish_wiki_publish") && <PublishConfirmButton resultText={resultStr} />}
    </div>
  );
}

/** P27 + P44 (6/5 林舟 marathon): hermes approval pending inline 按钮.
 *  - P44 path (新): 优先调 toolBridgeChatApproval(session_key, choice) →
 *    plugin P15.2 注的 tool-bridge RPC tools/chat_approval →
 *    resolve_gateway_approval. session_key 来自 SSE event approval-pending.
 *  - P27 fallback (老): 没拿到 session_key 时 dispatch "/approve" user
 *    message (兼容老 flow / 历史 session 加载渲染的 button).
 */
function ApprovalButtons() {
  const handleChoice = async (choice: "once" | "session" | "always" | "deny") => {
    const sid = _latestApprovalSessionKey;
    if (sid) {
      try {
        await toolBridgeChatApproval(sid, choice);
        // 解 block 成功 — 清 session_key 防重复点击
        _latestApprovalSessionKey = null;
        return;
      } catch (e) {
        // P44 RPC 失败 → fallback 老 path
        // eslint-disable-next-line no-console
        console.warn("[P44] chat_approval RPC 失败, fallback /approve:", e);
      }
    }
    // P27 fallback: 没 session_key (历史 toolcall) 或 RPC 失败 → 老 path
    const text =
      choice === "always"
        ? "/approve always"
        : choice === "session"
          ? "/approve session"
          : choice === "deny"
            ? "/deny"
            : "/approve";
    window.dispatchEvent(
      new CustomEvent("catfish:approval-send", { detail: { text } }),
    );
  };

  // E5 (6/6): 删 inline style + hardcoded #16a34a/#0891b2/#dc2626 outline button.
  // 走 .toolcall__approval-btn className, brand 一致 (墨青 primary + muted always
  // + status-err deny). 删 emoji ✓/✗ prefix (banner 同).
  // .toolcall__approval-slot 已 display:flex, 这里 fragment 让 button 直接成为 slot 子节点.
  return (
    <>
      <span className="toolcall__approval-label">等待批准</span>
      <ApprovalBtn
        label="批准"
        variant="primary"
        onClick={() => void handleChoice("once")}
      />
      {!_latestApprovalEveryTime && (
        <ApprovalBtn
          label="始终批准"
          variant="always"
          onClick={() => void handleChoice("always")}
        />
      )}
      <ApprovalBtn
        label="拒绝"
        variant="deny"
        onClick={() => void handleChoice("deny")}
      />
    </>
  );
}

function ApprovalBtn({
  label,
  variant,
  onClick,
}: {
  label: string;
  variant: "primary" | "always" | "deny";
  onClick: () => void;
}) {
  return (
    <button
      className={`toolcall__approval-btn toolcall__approval-btn--${variant}`}
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
    >
      {label}
    </button>
  );
}

// E2 (6/6): preStyle / Section 删 — 走 globals.css `.toolcall__pre`/`.toolcall__section*`.

/** 参数 inline 预览 —— 折叠时显示前几个 key=value, 太长截断 */
function argsPreview(args: Record<string, unknown>): string {
  const entries = Object.entries(args).slice(0, 3);
  const parts = entries.map(([k, v]) => {
    let val: string;
    if (typeof v === "string") {
      val = `"${v.length > 30 ? v.slice(0, 30) + "…" : v}"`;
    } else if (typeof v === "object") {
      val = "{…}";
    } else {
      val = String(v);
    }
    return `${k}=${val}`;
  });
  if (Object.keys(args).length > 3) parts.push("…");
  return parts.join(", ");
}
