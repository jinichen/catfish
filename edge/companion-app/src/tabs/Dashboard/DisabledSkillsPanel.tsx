/**
 * 技能库「高级」里的已停用技能 (10/22)。
 *
 * Companion 第一次启动时把 hermes 自带、办公用不上的技能 (机器学习 / GitHub / 写代码 / 智能家居 ...)
 * 默认停用 —— 技能清单每次聊天都整份发给模型, 白占几千字, 首个回复更慢。需要的时候在这里点「启用」,
 * 之后不会再被关掉 (src-tauri/src/services/hermes_skills_default.rs)。新对话生效。
 *
 * 12/09: 70 多个名字摊成一堵「名字 + 启用」的墙, 找一个要扫半天 —— 改成能搜的、对齐的列表。
 */
import { useEffect, useMemo, useState } from "react";

import { fetchDisabledSkills, setSkillsEnabled } from "../../lib/tauri";
import { muted } from "../Collab/formsUi";
import { inputStyle, itemStyle } from "../Collab/roomLinkUi";

export default function DisabledSkillsPanel() {
  const [names, setNames] = useState<string[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const k = q.trim().toLowerCase();
    return (names ?? []).filter((n) => !k || n.toLowerCase().includes(k));
  }, [names, q]);

  const load = () => {
    fetchDisabledSkills()
      .then(setNames)
      .catch((e) => setMsg(`读不到停用列表: ${String(e)}`));
  };
  useEffect(load, []);

  const enable = async (list: string[], key: string) => {
    setBusy(key);
    setMsg(null);
    try {
      const n = await setSkillsEnabled(list, true);
      setMsg(n > 0 ? `已启用 ${n} 个, 新开的对话里生效。` : "没有需要启用的。");
      load();
    } catch (e) {
      setMsg(`启用失败: ${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  if (names === null && !msg) return null;
  return (
    <div style={{ ...itemStyle, gap: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
        <strong style={{ fontSize: 13 }}>已停用的技能 ({names?.length ?? 0})</strong>
        {names && names.length > 0 && (
          <button type="button" disabled={busy !== null} onClick={() => void enable([], "*")}
                  style={{ fontSize: 12, cursor: busy ? "wait" : "pointer" }}>
            {busy === "*" ? "启用中…" : "全部启用"}
          </button>
        )}
      </div>
      <div style={{ ...muted, fontSize: 12 }}>
        机器学习、GitHub、写代码、智能家居这类办公用不上的自带技能默认不开 —— 它们的说明每次聊天都要发给模型,
        开着会让小鲶回复变慢。需要哪个点「启用」, 新开的对话里就能用, 以后也不会再被关掉。
      </div>
      {names && names.length > 0 && (
        <>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜技能名"
                 aria-label="搜停用的技能" style={{ ...inputStyle, maxWidth: 280 }} />
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", columnGap: 16 }}>
            {shown.map((n) => (
              <div key={n} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8,
                                    minHeight: 32, borderBottom: "1px solid var(--catfish-border)" }}>
                <span style={{ fontSize: 12, fontFamily: "var(--font-mono)", overflow: "hidden", textOverflow: "ellipsis",
                               whiteSpace: "nowrap" }} title={n}>{n}</span>
                <button type="button" disabled={busy !== null} onClick={() => void enable([n], n)}
                        style={{ fontSize: 12, padding: "0 8px", minHeight: 24, whiteSpace: "nowrap", flex: "none",
                                 border: "none", background: "transparent", color: "var(--catfish-cyan-bright)",
                                 cursor: busy ? "wait" : "pointer" }}>
                  {busy === n ? "…" : "启用"}
                </button>
              </div>
            ))}
          </div>
          {shown.length === 0 && <div style={{ ...muted, fontSize: 12 }}>没有叫「{q.trim()}」的停用技能</div>}
        </>
      )}
      {msg && <div style={{ fontSize: 12 }}>{msg}</div>}
    </div>
  );
}
