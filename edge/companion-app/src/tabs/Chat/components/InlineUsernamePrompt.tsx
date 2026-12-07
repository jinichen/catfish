/** 教学 / 登录时就地存**用户名** —— `needs_username` 卡片底下那个框 (12/08)。
 *
 * # 为什么要有
 *
 * 1.2.320 起小鲶按站点取用户名 (username_for_site)。没存时它只能在对话里问员工,
 * 员工在对话里打的用户名**不会**存下来, 下次还问 (12/08 林舟「对话框里输入的
 * 用户名会保存到用户名吗」)。跟密码一样: 在要用户名的那一刻就地存, 站点是当前
 * 页给的, 存完小鲶接着重试。
 *
 * # 两种情况
 *
 *   这个站点已经存过密码  → 只问用户名, setTeachingCredentialUsername 挂到那条上
 *   这个站点什么都没存    → 用户名 + 密码一起问, saveTeachingCredential 新存一条
 *                           (Rust 侧没有"只有用户名没有密码"的条目, 也不该有 ——
 *                           登录总要密码, 分两次问员工只会更烦)
 *
 * 会话重新加载时那张 needs_username 卡片还在 —— 已经存过就只显示一行"已存",
 * 不再弹框 (跟 InlineCredentialPrompt 同一个理由)。
 */

import { useEffect, useState } from "react";
import type { CSSProperties } from "react";
import {
  listTeachingCredentials,
  saveTeachingCredential,
  setTeachingCredentialUsername,
  type TeachingCredential,
} from "../../../lib/tauri";
import { usernameRetryPrompt, type UsernameRequest } from "../../../lib/needsCredential";

/** 发一条普通用户消息 —— 跟审批按钮 / 密码框同一条路 (ChatPanel 监听这个 event)。 */
function sendToChat(text: string) {
  window.dispatchEvent(new CustomEvent("catfish:approval-send", { detail: { text } }));
}

export default function InlineUsernamePrompt({ req }: { req: UsernameRequest }) {
  const [entry, setEntry] = useState<TeachingCredential | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const all = await listTeachingCredentials();
        setEntry(all.find((c) => (c.sites ?? []).includes(req.site) || c.label === req.site) ?? null);
      } catch (e) {
        console.warn("[username] 列表读取失败:", e);
      } finally {
        setLoaded(true);
      }
    })();
  }, [req.site]);

  const save = async () => {
    const u = username.trim();
    if (!u || busy) return;
    if (!entry && !password) return;
    setError("");
    setBusy(true);
    try {
      if (entry) await setTeachingCredentialUsername(entry.label, u);
      else await saveTeachingCredential(req.site, password, [req.site], u);
      setPassword("");
      setDone(`已保存 ${req.site} 的用户名`);
      sendToChat(usernameRetryPrompt(req.site));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  if (!loaded) return null;
  if (done) {
    return (
      <div style={wrapStyle}>
        <div style={{ ...hintStyle, color: "var(--catfish-cyan)" }}>✓ {done}，正在重试…</div>
      </div>
    );
  }
  // 重新加载会话: 早就存过了, 不再弹框。
  if (entry?.username) {
    return (
      <div style={wrapStyle}>
        <div style={hintStyle}>
          {req.site} 的用户名已经存过了（{entry.username}）。要改在 教学入口 → 登录密码 里改。
        </div>
      </div>
    );
  }

  const canSave = !!username.trim() && (!!entry || !!password) && !busy;
  return (
    <div style={wrapStyle} role="group" aria-label="保存登录用户名">
      <div style={titleStyle}>
        <strong>{req.site}</strong> 还没存登录用户名
      </div>
      <div style={hintStyle}>
        {entry ? "存一次，以后小鲶登录这个网站就不用再问你。" : "这个网站也还没存密码，一起存上。"}
      </div>
      <div style={rowStyle}>
        <input
          value={username}
          autoFocus
          onChange={(e) => setUsername(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && canSave) void save(); }}
          placeholder={`${req.site} 的用户名 / 工号 / 邮箱`}
          aria-label="登录用户名"
          autoComplete="off"
          style={inputStyle}
        />
        {entry && (
          <button type="button" disabled={!canSave} onClick={() => void save()} style={btnStyle(canSave)}>
            {busy ? "保存中…" : "保存并继续"}
          </button>
        )}
      </div>
      {!entry && (
        <div style={rowStyle}>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && canSave) void save(); }}
            placeholder={`${req.site} 的登录密码`}
            autoComplete="off"
            style={inputStyle}
          />
          <button type="button" disabled={!canSave} onClick={() => void save()} style={btnStyle(canSave)}>
            {busy ? "保存中…" : "保存并继续"}
          </button>
        </div>
      )}
      {error && <div style={errStyle}>{error}</div>}
      <div style={{ ...hintStyle, fontSize: 11 }}>
        用户名存在本机，密码只写入系统凭据库，都不进聊天。以后改在 教学入口 → 登录密码。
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
const inputStyle: CSSProperties = {
  flex: 1, minWidth: 0, padding: "6px 9px", border: "1px solid var(--catfish-border)", borderRadius: 6,
  background: "transparent", color: "var(--catfish-text)", fontSize: 13,
};
const btnStyle = (enabled: boolean): CSSProperties => ({
  padding: "6px 12px", fontSize: 12, border: "1px solid var(--catfish-cyan)", borderRadius: 6,
  background: "var(--catfish-cyan)", color: "white", flexShrink: 0,
  cursor: enabled ? "pointer" : "default", opacity: enabled ? 1 : 0.5,
});
const errStyle: CSSProperties = { fontSize: 12, color: "var(--catfish-danger, #c0392b)", whiteSpace: "pre-wrap" };
