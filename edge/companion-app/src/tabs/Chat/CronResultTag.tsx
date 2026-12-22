/** 员工回定时任务结果的那条消息下面的小标签 (12/22): 「附：<任务> 12/22 12:30 的结果」, 点开看全文。
 *
 *  全文优先读存档: 老会话读回来的消息超过 4000 字会被截断 (sessions.rs), 气泡里那份不全。
 *  存档读不到 (删了 / 换机了) 就显示消息里带着的那份。 */
import { useState } from "react";
import { CaretDown, CaretRight } from "@phosphor-icons/react";

import { readableBody, type AttachedCronResult } from "../../lib/cronReply";
import { outputBody } from "../../lib/cronWatch";
import { Markdown } from "../../lib/markdown";
import { cronJobOutputRead } from "../../lib/tauri";

export default function CronResultTag({ result }: { result: AttachedCronResult }) {
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState<string | null>(null);

  const toggle = () => {
    setOpen(!open);
    if (open || full !== null || !result.jobId || !result.outputTs) return;
    cronJobOutputRead(result.jobId, result.outputTs)
      .then((archive) => setFull(readableBody(outputBody(archive) ?? result.excerpt)))
      .catch(() => setFull(result.excerpt));
  };

  return (
    <div className="cron-result-tag">
      <button type="button" className="cron-result-tag__toggle" aria-expanded={open} onClick={toggle}>
        {open ? <CaretDown size={12} aria-hidden="true" /> : <CaretRight size={12} aria-hidden="true" />}
        <span>附：{result.jobName} {result.when} 的结果</span>
      </button>
      {open && (
        <div className="cron-result-tag__body">
          <Markdown text={full ?? result.excerpt} />
        </div>
      )}
    </div>
  );
}
