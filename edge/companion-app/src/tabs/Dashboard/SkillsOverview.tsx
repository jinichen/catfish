/**
 * 设置 → 技能 →「高级」里的全部技能 (12/09)。
 *
 * 原来是两块: 「已停用的技能」一堵启用按钮墙 + 「全部技能」按 hermes 分类目录列、还标成「我装的」
 * (其实混着 hermes 自带、旧版本留下的、技能市场装的、小鲶自己记下的)。林舟:「为什么有已停用还有我装的,
 * 不是很奇怪吗」。现在一张表: 按来源分组 (Rust commands/skills_origin.rs 判), 每行一个开关, 能卸的给「卸载」。
 * 默认各组收起只看个数; 搜索或「只看关着的」时展开有结果的组。
 */
import { useMemo, useState } from "react";

import { restoreSkill, setSkillsEnabled, uninstallSkill } from "../../lib/tauri";
import type { SkillEntry, SkillNamespace } from "../../types/identity";
import { muted } from "../Collab/formsUi";
import { inputStyle, itemStyle } from "../Collab/roomLinkUi";
import { Dialog } from "./SkillsMcpDialogs";

export const GROUPS: { key: string; origins: string[]; label: string; note: string }[] = [
  { key: "team", origins: ["team", "department"], label: "部门 / 团队给的",
    note: "公司审定或部门发布的。团队审定的不能在这里卸载。" },
  { key: "bundled", origins: ["bundled"], label: "小鲶自带的",
    note: "当前版本自带。办公用不上的 (写代码、机器学习、智能家居这类) 默认关着。" },
  { key: "old", origins: ["bundled_old"], label: "旧版本留下的",
    note: "新版已经不带了 (挪到可选技能或停止维护), 升级时不会自动删。还能用, 不需要可以关掉或卸载。" },
  { key: "mine", origins: ["hub", "installed"], label: "你装的",
    note: "从技能市场装的, 或用下面「+ 装 zip」「+ 装 URL」装的。" },
  { key: "learned", origins: ["learned"], label: "小鲶自己记下的",
    note: "小鲶在对话里学会、自己存下来的做法。" },
  { key: "other", origins: ["other", ""], label: "别处来的",
    note: "第三方作者的, 或从电脑上别的目录链接进来的。" },
];

const groupOf = (s: SkillEntry) => GROUPS.find((g) => g.origins.includes(s.origin ?? "")) ?? GROUPS[GROUPS.length - 1];

interface Undo { trashPath: string; originalPath: string; label: string }

export default function SkillsOverview({ skills, reload }: { skills: SkillNamespace[] | null; reload: () => void }) {
  const [q, setQ] = useState("");
  const [offOnly, setOffOnly] = useState(false);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<SkillEntry | null>(null);
  const [undo, setUndo] = useState<Undo | null>(null);

  const all = useMemo(() => {
    const seen = new Set<string>();
    return (skills ?? []).flatMap((ns) => ns.skills).filter((s) => !seen.has(s.path) && !!seen.add(s.path));
  }, [skills]);
  const filtering = q.trim() !== "" || offOnly;
  const rows = useMemo(() => {
    const k = q.trim().toLowerCase();
    return all.filter((s) => (!offOnly || s.enabled === false)
      && (!k || s.name.toLowerCase().includes(k) || (s.title || "").toLowerCase().includes(k)));
  }, [all, q, offOnly]);
  const offCount = all.filter((s) => s.enabled === false).length;

  const toggle = async (s: SkillEntry) => {
    const on = s.enabled === false;
    setBusy(s.path);
    setMsg(null);
    try {
      await setSkillsEnabled([s.name], on);
      setMsg(`已${on ? "打开" : "关掉"}「${s.title || s.name}」, 新开的对话里生效。`);
      reload();
    } catch (e) {
      setMsg(`没改成: ${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const remove = async (s: SkillEntry) => {
    setConfirm(null);
    setBusy(s.path);
    setMsg(null);
    try {
      const r = await uninstallSkill(s.path);
      setUndo({ trashPath: r.trashPath, originalPath: r.originalPath, label: s.title || s.name });
      reload();
    } catch (e) {
      setMsg(`卸载失败: ${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const restore = async () => {
    if (!undo) return;
    try {
      await restoreSkill(undo.trashPath, undo.originalPath);
      setMsg(`「${undo.label}」已放回。`);
      reload();
    } catch (e) {
      setMsg(`没放回去: ${String(e)}`);
    }
    setUndo(null);
  };

  if (skills === null) return <div style={{ ...itemStyle, ...muted }}>正在读本机的技能…</div>;
  return (
    <div style={{ ...itemStyle, gap: 12 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <strong style={{ fontSize: 13 }}>本机的全部技能 · {all.length} 个, 关着 {offCount} 个</strong>
        <span style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 12 }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, cursor: "pointer" }}>
            <input type="checkbox" checked={offOnly} onChange={(e) => setOffOnly(e.target.checked)} />
            只看关着的
          </label>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜技能"
                 aria-label="搜技能" style={{ ...inputStyle, width: 200 }} />
        </span>
      </div>
      <div style={{ ...muted, fontSize: 12 }}>
        关掉的技能小鲶不会用, 说明也不会发给模型 —— 关掉用不上的能让回复快一点。改动在新开的对话里生效。
      </div>
      {msg && <div style={{ fontSize: 12 }}>{msg}</div>}
      {undo && (
        <div style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 8 }}>
          已卸载「{undo.label}」(移到了回收站)
          <button type="button" onClick={() => void restore()} style={{ fontSize: 12 }}>撤销</button>
        </div>
      )}

      {GROUPS.map((g) => {
        const inGroup = rows.filter((s) => groupOf(s) === g);
        const total = all.filter((s) => groupOf(s) === g);
        if (inGroup.length === 0) return null;
        const off = total.filter((s) => s.enabled === false).length;
        const isOpen = filtering || !!open[g.key];
        return (
          <section key={g.key} style={{ borderTop: "1px solid var(--catfish-border)", paddingTop: 8 }}>
            <button type="button" aria-expanded={isOpen} onClick={() => setOpen({ ...open, [g.key]: !open[g.key] })}
                    disabled={filtering}
                    style={{ display: "flex", alignItems: "baseline", gap: 8, width: "100%", background: "none", border: "none",
                             padding: "4px 0", cursor: filtering ? "default" : "pointer", textAlign: "left", color: "inherit" }}>
              <span style={{ fontSize: 11, width: 10, color: "var(--catfish-text-muted)" }}>{isOpen ? "▾" : "▸"}</span>
              <strong style={{ fontSize: 13 }}>{g.label}</strong>
              <span style={{ ...muted, fontSize: 12 }}>
                {filtering ? `${inGroup.length} 个` : `${total.length} 个${off ? ` · 关着 ${off} 个` : ""}`}
              </span>
            </button>
            {isOpen && (
              <>
                <div style={{ ...muted, fontSize: 12, margin: "0 0 4px 18px" }}>{g.note}</div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(320px, 1fr))", columnGap: 24,
                              marginLeft: 18 }}>
                  {inGroup.map((s) => <Row key={s.path} s={s} busy={busy !== null}
                                           onToggle={() => void toggle(s)} onRemove={() => setConfirm(s)} />)}
                </div>
              </>
            )}
          </section>
        );
      })}
      {rows.length === 0 && <div style={{ ...muted, fontSize: 12 }}>{q.trim() ? `没有叫「${q.trim()}」的技能` : "没有关着的技能"}</div>}

      {confirm && (
        <Dialog title={`卸载「${confirm.title || confirm.name}」?`} onClose={() => setConfirm(null)}>
          <div className="install-dialog__hint">技能文件会移到回收站, 卸载后马上可以点「撤销」放回来。只想不让小鲶用的话, 关掉就行。</div>
          <div className="install-dialog__actions">
            <button className="approval-banner__btn-link" onClick={() => setConfirm(null)}>取消</button>
            <button className="approval-banner__btn-deny" onClick={() => void remove(confirm)}>卸载</button>
          </div>
        </Dialog>
      )}
    </div>
  );
}

function Row({ s, busy, onToggle, onRemove }: { s: SkillEntry; busy: boolean; onToggle: () => void; onRemove: () => void }) {
  const on = s.enabled !== false;
  const title = s.title || s.name;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 36, borderBottom: "1px solid var(--catfish-border)" }}>
      <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontSize: 13,
                     color: on ? "var(--catfish-text)" : "var(--catfish-text-muted)" }} title={s.summary || s.name}>
        {title}
        {title !== s.name && <span style={{ marginLeft: 6, fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--catfish-text-muted)" }}>{s.name}</span>}
      </span>
      {!s.isProtected && (
        <button type="button" disabled={busy} onClick={onRemove}
                style={{ fontSize: 12, border: "none", background: "transparent", color: "var(--catfish-text-muted)",
                         cursor: busy ? "wait" : "pointer", padding: "0 4px" }}>
          卸载
        </button>
      )}
      <button type="button" role="switch" aria-checked={on} aria-label={`${title} ${on ? "开着" : "关着"}`}
              title={on ? "开着, 点一下关掉" : "关着, 点一下打开"} disabled={busy} onClick={onToggle}
              style={{ flex: "none", position: "relative", width: 32, height: 18, padding: 0, borderRadius: 9,
                       cursor: busy ? "wait" : "pointer", border: "none",
                       background: on ? "var(--catfish-cyan)" : "var(--catfish-border)" }}>
        <span aria-hidden="true" style={{ position: "absolute", top: 2, left: on ? 16 : 2, width: 14, height: 14,
                                          borderRadius: 7, background: "#fff", transition: "left 120ms" }} />
      </button>
    </div>
  );
}
