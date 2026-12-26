/**
 * 12/26「核对进度」: 你在对话里说过的新进展, 知识库里哪几页还停在旧的 —— 一页一张卡, 左边原来写的、右边改成什么。
 * 「改成」可以自己改字; 不想改的那句把勾去掉。点同意才写, 改前有备份, 旧的那句收进页尾「变更历史」。
 */
import { useEffect, useState } from "react";
import { X } from "@phosphor-icons/react";
import { ModalShell } from "../../components/ModalShell";
import { wikiProgressCheck, wikiProgressResolve, type WikiProgressItem } from "../../lib/tauri_wiki_types";
import { useWikiStore } from "../../store/wiki";
import { useWikiProgressStore } from "../../store/wikiProgress";
import { wikiProgressTick } from "../../hooks/useWikiProgress";

type Draft = { off: boolean; text: string };
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function WikiProgressReview({ onClose }: { onClose: () => void }) {
  const items = useWikiProgressStore((s) => s.items);
  const load = useWikiProgressStore((s) => s.load);
  const loadFiles = useWikiStore((s) => s.loadFiles);
  const selectFile = useWikiStore((s) => s.selectFile);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState<{ text: string; bad?: boolean } | null>(null);

  useEffect(() => { void load(); }, [load]);

  const id = (it: WikiProgressItem, key: string) => `${it.id}/${key}`;
  const draft = (it: WikiProgressItem, e: WikiProgressItem["edits"][number]): Draft =>
    drafts[id(it, e.key)] ?? { off: false, text: e.new };
  const patch = (it: WikiProgressItem, e: WikiProgressItem["edits"][number], p: Partial<Draft>) =>
    setDrafts((d) => ({ ...d, [id(it, e.key)]: { ...draft(it, e), ...p } }));
  const accepted = (it: WikiProgressItem) =>
    Object.fromEntries(it.edits.filter((e) => !draft(it, e).off).map((e) => [e.key, draft(it, e).text]));

  const resolve = async (list: WikiProgressItem[], agree: boolean) => {
    setBusy(list.length > 1 ? "all" : list[0].id);
    setNote(null);
    const failed: string[] = [];
    let done = 0;
    for (const it of list) {
      try {
        await wikiProgressResolve(it.id, agree ? accepted(it) : {});
        done += 1;
      } catch (e) {
        failed.push(`「${it.title}」没改成：${message(e)}`);
      }
    }
    const ok = agree ? `改好了 ${done} 页，旧的说法收进了各页的「变更历史」。` : "好，这几句不改，以后也不再提。";
    setNote({ text: [done ? ok : "", ...failed].filter(Boolean).join("\n"), bad: failed.length > 0 });
    await wikiProgressTick();
    if (agree && done) void loadFiles();
    setBusy("");
  };

  const check = async () => {
    setBusy("check");
    setNote(null);
    try {
      let entries = 0;
      let staged = 0;
      for (let round = 0; round < 8; round += 1) {
        const r = await wikiProgressCheck();
        entries += r.entries;
        staged += r.staged;
        await load();
        if (!r.more) break;
      }
      setNote({ text: entries === 0 ? "上次查过之后没有新的日志。" : staged === 0 ? `看了 ${entries} 条新日志，没有要改的页。` : `看了 ${entries} 条新日志。` });
      await wikiProgressTick();
    } catch (e) {
      setNote({ text: message(e), bad: true });
    } finally {
      setBusy("");
    }
  };

  const writable = items.filter((it) => Object.keys(accepted(it)).length > 0);
  return (
    <ModalShell onClose={onClose} maxWidth={960} themed>
      <div className="wiki-progress">
        <header>
          <h3>核对进度</h3>
          <button type="button" onClick={onClose} aria-label="关闭"><X size={16} /></button>
        </header>
        <p className="wiki-progress__lead">
          你在对话里说过的新进展，这几页还停在旧的。点同意才会改：旧的那句直接换掉，原话收进页尾「变更历史」，改前有备份。
        </p>
        {items.length === 0 && busy !== "check" && <p className="wiki-progress__empty">现在没有要核对的页。</p>}
        <div className="wiki-progress__list">
          {items.map((it) => (
            <section key={it.id} aria-label={it.title}>
              <button type="button" className="wiki-progress__title" title="打开这一页"
                onClick={() => { void selectFile(it.rel_path); onClose(); }}>{it.title}</button>
              {it.edits.map((e) => {
                const d = draft(it, e);
                return (
                  <div key={e.key} className="wiki-progress__edit" data-off={d.off}>
                    <div>
                      <span>原来写的</span>
                      <blockquote>{e.old}</blockquote>
                    </div>
                    <label>
                      <span>改成</span>
                      <textarea value={d.text} disabled={d.off || !!busy} rows={Math.min(8, Math.max(2, Math.ceil(d.text.length / 28)))}
                        onChange={(ev) => patch(it, e, { text: ev.target.value })} />
                    </label>
                    <footer>
                      {it.edits.length > 1 && (
                        <label><input type="checkbox" checked={!d.off} disabled={!!busy} onChange={(ev) => patch(it, e, { off: !ev.target.checked })} />改这句</label>
                      )}
                      {e.why && <small>依据：{e.why}</small>}
                    </footer>
                  </div>
                );
              })}
              <div className="wiki-progress__actions">
                <button type="button" disabled={!!busy || !writable.includes(it)} onClick={() => void resolve([it], true)}>
                  {busy === it.id ? "处理中…" : "同意"}
                </button>
                <button type="button" disabled={!!busy} onClick={() => void resolve([it], false)}>不要</button>
              </div>
            </section>
          ))}
        </div>
        {note && <p className="wiki-progress__note" data-bad={note.bad} role="status">{note.text}</p>}
        <div className="wiki-progress__foot">
          {items.length > 1 && (
            <button type="button" className="wiki-progress__primary" disabled={!!busy || writable.length === 0} onClick={() => void resolve(writable, true)}>
              {busy === "all" ? "正在改…" : `全部同意（${writable.length} 页）`}
            </button>
          )}
          <button type="button" disabled={!!busy} onClick={() => void check()}>
            {busy === "check" ? "小鲶在看最近的日志…要几分钟" : "现在查一遍"}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}
