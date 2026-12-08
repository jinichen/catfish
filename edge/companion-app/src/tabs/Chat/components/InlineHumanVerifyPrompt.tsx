/** 网页要真人验证时, 卡片底下那个「已完成，继续」(12/08)。
 *
 * # 为什么要有
 *
 * 12/08 测 1688 查价: 连搜几次就被阿里滑块拦下。滑块 / 点选 / 拼图是网站防自动程序的,
 * 小鲶不做也不该做 —— 交给员工: 鲶鱼浏览器就在眼前 (工具已经把那个标签页切到前面),
 * 拖一下, 点这里, 小鲶从刚才那一步接着做。
 *
 * 跟用户名框不同, 这里没有要存的东西, 所以会话重新加载时按钮还在; 点了也只是发一句
 * "我完成了, 接着做", 不会做错事。
 */

import { useState } from "react";
import type { CSSProperties } from "react";
import { humanVerifyContinuePrompt, type HumanVerifyRequest } from "../../../lib/needsCredential";

/** 发一条普通用户消息 —— 跟审批按钮 / 密码框同一条路 (ChatPanel 监听这个 event)。 */
function sendToChat(text: string) {
  window.dispatchEvent(new CustomEvent("catfish:approval-send", { detail: { text } }));
}

export default function InlineHumanVerifyPrompt({ req }: { req: HumanVerifyRequest }) {
  const [sent, setSent] = useState(false);

  if (sent) {
    return (
      <div style={wrapStyle}>
        <div style={{ ...hintStyle, color: "var(--catfish-cyan)" }}>已告诉小鲶继续</div>
      </div>
    );
  }
  return (
    <div style={wrapStyle} role="group" aria-label="网页需要人工验证">
      <div style={titleStyle}>
        <strong>{req.site}</strong> 要人工验证（{req.vendorLabel}）
      </div>
      <div style={hintStyle}>
        请到鲶鱼浏览器里完成验证（拖滑块或按提示点选），完成后点下面的按钮，小鲶接着做。
      </div>
      <div style={rowStyle}>
        <button
          type="button"
          onClick={() => {
            setSent(true);
            sendToChat(humanVerifyContinuePrompt(req.site));
          }}
          style={btnStyle}
        >
          已完成，继续
        </button>
      </div>
    </div>
  );
}

const wrapStyle: CSSProperties = {
  display: "flex", flexDirection: "column", gap: 8, marginTop: 8, padding: 12,
  border: "1px solid var(--catfish-border)", borderRadius: 8, background: "var(--catfish-bg)",
};
const titleStyle: CSSProperties = { fontSize: 13, color: "var(--catfish-text)" };
const hintStyle: CSSProperties = { fontSize: 12, lineHeight: 1.5, color: "var(--catfish-text-muted)" };
const rowStyle: CSSProperties = { display: "flex", gap: 6, alignItems: "center" };
const btnStyle: CSSProperties = {
  padding: "6px 12px", fontSize: 12, border: "1px solid var(--catfish-cyan)", borderRadius: 6,
  background: "var(--catfish-cyan)", color: "white", cursor: "pointer", alignSelf: "flex-start",
};
