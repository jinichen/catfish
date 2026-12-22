/** 定时任务结果下面「回小鲶一句」(12/22) —— 「看结果」弹窗和看板的历史结果共用。规则见 lib/cronReply.ts。 */
import { useEffect, useRef, useState, type ReactNode } from "react";

/** 写了一半关掉弹窗, 再打开还在 (只在这次进程里) */
const DRAFTS = new Map<string, string>();

export default function CronReplyBox({
  draftKey,
  agentName,
  question,
  onSend,
  autoFocus = false,
  actions,
}: {
  draftKey: string;
  agentName: string;
  question: string | null;
  onSend: (reply: string) => void;
  autoFocus?: boolean;
  /** 跟「发送」排在同一行的其他按钮 (弹窗的「关闭」) */
  actions?: ReactNode;
}) {
  const [text, setText] = useState(() => DRAFTS.get(draftKey) ?? "");
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (autoFocus) ref.current?.focus({ preventScroll: true });
  }, [autoFocus]);
  // 跟着内容长高, 上限在样式里
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`;
  }, [text]);

  const change = (v: string) => {
    setText(v);
    if (v) DRAFTS.set(draftKey, v);
    else DRAFTS.delete(draftKey);
  };
  const send = () => {
    const reply = text.trim();
    if (!reply) return;
    DRAFTS.delete(draftKey);
    onSend(reply);
  };

  return (
    <div className="cron-reply">
      {question && (
        <p className="cron-reply__question">
          <strong>{agentName}问你：</strong>{question}
        </p>
      )}
      <div className="cron-reply__row">
        <textarea
          ref={ref}
          className="cron-reply__input"
          rows={1}
          value={text}
          onChange={(e) => change(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          placeholder={question ? `回${agentName}一句…` : `想接着问或让${agentName}接着做什么，写在这里…`}
          aria-label={`回${agentName}一句`}
        />
        <button type="button" className="reminder-bar__primary" onClick={send} disabled={!text.trim()}>
          发送
        </button>
        {actions}
      </div>
    </div>
  );
}
