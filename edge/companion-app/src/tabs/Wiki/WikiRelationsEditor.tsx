/** 一个条目的关系: 逐条看、改类型、删掉, 需要时再加一条 (9/24 重做)。
 *
 * 以前是一个带默认值的「编辑关系」表单 + 下面一张只读列表: 目标下拉在找不到
 * 候选目标时默认选中列表第一项 (示例集团海南公司), 醒目的「确认关系」一点就写进
 * 一条瞎配的关系。现在:
 *   · 现有关系一行一条, 有问题的标红, 就地改类型或删掉; 对方还没有条目的给「新建这个条目」(10/23)
 *   · 加关系收起来, 类型和目标都不预选, 两个都选了才能加
 *   · 待确认条目的主按钮是「确认」—— 关系可以一条都没有
 * 改类型 / 删 / 加 只改关系, 不改待确认状态; 只有「确认」才算员工核对过。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { Check, CheckCircle, Plus, Sparkle, SpinnerGap, Trash, WarningCircle } from "@phosphor-icons/react";
import { wikiCreateEntityOrConcept, wikiUpdateFile, type RelatedRef } from "../../lib/tauri";
import { wikiGuardCheck } from "../../lib/tauri_wiki_types";
import type { WikiFileFull } from "../../lib/tauri_wiki";
import { useWikiStore } from "../../store/wiki";
import { useChatStore } from "../../store/chat";
import { findEntryByName, suggestRelationTypes, type RelationSuggestion } from "../../lib/wikiRelationSuggest";
import { applyReverseMoves } from "../../lib/wikiRelationReverse";
import { useRelationVocab } from "../../lib/wikiRelationVocab";
import {
  buildConfirmedWikiContent,
  RELATION_FALLBACK,
  RELATION_MISSING,
  relationIssue,
  stubEntryFor,
  relationTypeOptions,
} from "./wikiRelationshipTasks";

/** 一条关系的身份 (名字 + 类型), 判断是不是这次新加 / 改过的 */
export const relationKey = (name: string, rel: string | null | undefined) => `${name.trim()}\u0000${(rel ?? "").trim()}`;

export default function WikiRelationsEditor({
  selectedFile,
  onLater,
}: {
  selectedFile: WikiFileFull;
  onLater: (() => void) | null;
}) {
  const files = useWikiStore((state) => state.files);
  const loadFiles = useWikiStore((state) => state.loadFiles);
  const selectFile = useWikiStore((state) => state.selectFile);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // 11/09 结果 (没保存的原因 / 已保存) 在面板最底下, 关系一多就看不见: 出结果时滚过去
  const resultRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (error || notice) resultRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [error, notice]);
  const [adding, setAdding] = useState(false);
  const [newRel, setNewRel] = useState("");
  const [newTarget, setNewTarget] = useState("");
  // 10/23 P2: 小鲶对「关联」关系的类型建议 —— 只显示, 员工点「采纳」才写入
  const chatModel = useChatStore((state) => state.model);
  const [suggestions, setSuggestions] = useState<Record<string, RelationSuggestion>>({});
  const [suggesting, setSuggesting] = useState(false);

  const info = selectedFile.info;
  const typed = info.related.filter((relation) => relation.source !== "body");
  const bodyRefs = info.related.filter((relation) => relation.source === "body");
  const customRelations = useRelationVocab((state) => state.custom);
  const relationTypes = useMemo(
    () => relationTypeOptions(files, customRelations.map((c) => c.name)),
    [files, customRelations],
  );
  const targets = useMemo(
    () => [...new Set(files
      .filter((file) =>
        file.rel_path !== info.rel_path &&
        file.kind !== "query" &&
        !["rejected", "deprecated"].includes((file.ontology_status ?? "active").toLowerCase()))
      .map((file) => file.title))]
      .sort((a, b) => a.localeCompare(b, "zh-CN")),
    [files, info.rel_path],
  );
  const issues = typed.map((relation) => relationIssue(relation, files));
  const issueCount = issues.filter(Boolean).length;
  const isPending = (info.ontology_status ?? "active") === "pending";
  const targetValid = targets.includes(newTarget.trim());

  const save = async (next: RelatedRef[], confirm: boolean, message: string) => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      // 11/08: 保存前先校验关系类型 (人→证书不能「包含」) 和引用的页在不在; tool-bridge 没起来就跳过校验
      const guard = await wikiGuardCheck({ title: info.title, subtype: info.subtype, rel_path: info.rel_path,
                                           related: next.map((r) => ({ name: r.name, rel: r.rel ?? null })) }).catch(() => null);
      // 11/09 只拦这次新加 / 改过的: 页上别处原来就有的一条不对, 不能让「删掉另一条」也存不了
      // (林舟: 示例科技那页删「启明科技」点了没反应 —— 页上另一条老关系不合规, 整页被拦, 提示还在面板最底下)
      const before = new Set(typed.map((r) => relationKey(r.name, r.rel)));
      const newBad = (guard?.bad ?? []).filter((b) => !before.has(relationKey(b.name, b.rel)));
      if (newBad.length) {
        setError("关系用得不对, 没保存: " + newBad.map((b) => b.why).join("; "));
        return;
      }
      if (guard?.missing.length) message = `${message} (${guard.missing_message})`;
      // 正文引用原样留在正文里; buildConfirmedWikiContent 只写 frontmatter 关系
      const content = buildConfirmedWikiContent(selectedFile.content, [...bodyRefs, ...next], info, {
        keepStatus: !confirm,
      });
      await wikiUpdateFile(info.rel_path, content);
      await loadFiles();
      await selectFile(info.rel_path);
      setNotice(message);
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  };

  const untypedNames = typed
    .filter((relation) => relation.rel?.trim() === RELATION_FALLBACK)
    .map((relation) => relation.name.trim());
  const adoptable = typed
    .map((relation, index) => ({ index, s: suggestions[relation.name.trim()] }))
    .filter(({ index, s }) => s && s.rel !== RELATION_FALLBACK && typed[index].rel?.trim() === RELATION_FALLBACK &&
      (!s.reverse || !!findEntryByName(files, typed[index].name.trim())));
  const askSuggestions = async () => {
    setSuggesting(true);
    setError(null);
    setNotice(null);
    const result = await suggestRelationTypes(info, selectedFile.body, untypedNames, files, chatModel, customRelations);
    setSuggesting(false);
    if (!result.ok) {
      setError(result.error ?? "小鲶没给出建议");
      return;
    }
    setSuggestions(Object.fromEntries(result.suggestions.map((s) => [s.name, s])));
    const n = result.suggestions.filter((s) => s.rel !== RELATION_FALLBACK).length;
    setNotice(n > 0 ? `小鲶建议了 ${n} 条，看过再采纳` : "小鲶也判断不了，建议保持「关联」");
  };
  // 10/23: 反过来才成立的 → 本条目删掉, 记到对方条目上
  const adoptReversed = async (list: { index: number; s: RelationSuggestion }[]) => {
    if (list.length === 0) return { moved: [], failed: [] };
    return applyReverseMoves(list.map(({ index, s }) => ({ source: info, name: typed[index].name.trim(), rel: s.rel })), files);
  };
  const adoptAll = async () => {
    const reversed = adoptable.filter((a) => a.s.reverse);
    const { moved, failed } = await adoptReversed(reversed);
    const gone = new Set(moved.map((m) => m.name));
    // 反向的已从文件里删掉; save 写回的是本条目剩下的关系
    await save(
      typed
        .filter((relation) => !gone.has(relation.name.trim()))
        .map((relation) => {
          const hit = adoptable.find((a) => !a.s.reverse && typed[a.index] === relation);
          // 没记过去的反向建议: 原样留着
          return hit ? { ...relation, rel: hit.s.rel } : relation;
        }),
      false,
      moved.length > 0
        ? `已采纳 ${adoptable.length - reversed.length + moved.length} 条建议（其中 ${moved.length} 条记到了对方条目上）`
        : `已采纳 ${adoptable.length - reversed.length} 条建议`,
    );
    if (failed.length > 0) setError(failed.join("\n"));
  };
  const adoptOneReversed = async (index: number, s: RelationSuggestion) => {
    setSaving(true);
    setError(null);
    const { failed } = await adoptReversed([{ index, s }]);
    await loadFiles();
    await selectFile(info.rel_path);
    setSaving(false);
    if (failed.length > 0) setError(failed.join("\n"));
    else setNotice(`已改记到「${typed[index].name}」条目上：${typed[index].name} ${s.rel} ${info.title}`);
  };
  const createTarget = async (name: string) => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const { subtype, body } = stubEntryFor(name, info.title, selectedFile.body);
      await wikiCreateEntityOrConcept({ kind: "entity", title: name, subtype, tags: [], related: [], body });
      await loadFiles();
      await selectFile(info.rel_path);
      setNotice(`已新建「${name}」条目，这条关系不再标红`);
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  };
  const changeType = (index: number, rel: string) =>
    void save(typed.map((relation, i) => (i === index ? { ...relation, rel } : relation)), false, "已改关系类型");
  const remove = (index: number) =>
    void save(typed.filter((_, i) => i !== index), false, `已删除与「${typed[index].name}」的关系`);
  const add = () => {
    const name = newTarget.trim();
    if (!newRel || !targetValid) return;
    const rest = typed.filter((relation) => relation.name.trim() !== name);
    void save([...rest, { name, rel: newRel }], false, `已加上：${newRel}「${name}」`).then(() => {
      setAdding(false);
      setNewRel("");
      setNewTarget("");
    });
  };

  return (
    <section className="wiki-workbench__section">
      <div className="wiki-workbench__section-title">
        <CheckCircle size={22} aria-hidden="true" />
        <div>
          <h3>关系</h3>
          <p>
            {typed.length === 0
              ? "没有写关系。关系是可选的，没有也可以。"
              : issueCount > 0
                ? `${typed.length} 条，其中 ${issueCount} 条要处理（标红的）。`
                : `${typed.length} 条。`}
          </p>
        </div>
      </div>

      {typed.length > 0 && (
        <div className="wiki-relations">
          {typed.map((relation, index) => {
            const rel = relation.rel?.trim() ?? "";
            const options = rel && !relationTypes.includes(rel) ? [rel, ...relationTypes] : relationTypes;
            return (
              <div className="wiki-relations__row" data-issue={issues[index] === "没写关系类型"} key={`${relation.name}:${index}`}>
                <select
                  value={rel}
                  disabled={saving}
                  aria-label={`与「${relation.name}」的关系类型`}
                  onChange={(event) => changeType(index, event.target.value)}
                >
                  {!rel && <option value="">选类型…</option>}
                  {options.map((type) => <option key={type} value={type}>{type}</option>)}
                </select>
                <span className="wiki-relations__name">
                  <strong>{relation.name}</strong>
                  {issues[index] && issues[index] !== RELATION_MISSING && (
                    <small><WarningCircle size={14} aria-hidden="true" />{issues[index]}</small>
                  )}
                  {(() => {
                    const sug = suggestions[relation.name.trim()];
                    if (!sug || rel !== RELATION_FALLBACK) return null;
                    if (sug.rel === RELATION_FALLBACK) {
                      return <small className="wiki-relations__suggest">建议保持「关联」{sug.reason && `：${sug.reason}`}</small>;
                    }
                    if (sug.reverse) {
                      const found = !!findEntryByName(files, relation.name.trim());
                      return (
                        <small className="wiki-relations__suggest">
                          <Sparkle size={14} aria-hidden="true" />建议反过来记：{relation.name}「{sug.rel}」{info.title}{sug.reason && `：${sug.reason}`}
                          {found
                            ? <button type="button" disabled={saving} onClick={() => void adoptOneReversed(index, sug)}>采纳</button>
                            : <> (知识库里没有「{relation.name}」条目, 记不过去)</>}
                        </small>
                      );
                    }
                    return (
                      <small className="wiki-relations__suggest">
                        <Sparkle size={14} aria-hidden="true" />建议「{sug.rel}」{sug.reason && `：${sug.reason}`}
                        <button type="button" disabled={saving} onClick={() => changeType(index, sug.rel)}>采纳</button>
                      </small>
                    );
                  })()}
                </span>
                <button
                  type="button"
                  className="wiki-relations__remove"
                  disabled={saving}
                  onClick={() => remove(index)}
                  title="只删这条关系，不删条目和正文"
                  aria-label={`删除与「${relation.name}」的关系`}
                >
                  <Trash size={16} />
                </button>
                {issues[index] === RELATION_MISSING && (
                  <div className="wiki-relations__fix">
                    <span>
                      <WarningCircle size={16} aria-hidden="true" />
                      知识库里还没有「{relation.name.trim()}」这个条目
                    </span>
                    <button type="button" className="wiki-workbench__secondary" disabled={saving} onClick={() => remove(index)}>
                      删掉这条关系
                    </button>
                    <button type="button" className="wiki-workbench__secondary wiki-relations__fix-main" disabled={saving}
                      onClick={() => void createTarget(relation.name.trim())}>
                      <Plus size={16} aria-hidden="true" />新建这个条目
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {untypedNames.length > 0 && (
        <div className="wiki-relations__suggest-bar">
          <button type="button" className="wiki-workbench__secondary" disabled={suggesting || saving} onClick={() => void askSuggestions()}>
            {suggesting ? <SpinnerGap className="wiki-spin" size={16} /> : <Sparkle size={16} />}
            让小鲶建议这 {untypedNames.length} 条的类型
          </button>
          {adoptable.length > 1 && (
            <button type="button" className="wiki-workbench__primary" disabled={saving} onClick={() => void adoptAll()}>
              全部采纳 ({adoptable.length})
            </button>
          )}
        </div>
      )}
      {bodyRefs.length > 0 && (
        <p className="wiki-relations__body-refs">
          正文里还提到：{bodyRefs.map((relation) => relation.name).join("、")}（只用于跳转，不算关系）
        </p>
      )}

      {adding ? (
        <div className="wiki-relations__add">
          <select value={newRel} onChange={(event) => setNewRel(event.target.value)} aria-label="关系类型">
            <option value="">关系类型…</option>
            {relationTypes.map((type) => <option key={type} value={type}>{type}</option>)}
          </select>
          <input
            list="wiki-relation-targets"
            value={newTarget}
            placeholder="输入或选择条目…"
            aria-label="关系目标"
            onChange={(event) => setNewTarget(event.target.value)}
          />
          <datalist id="wiki-relation-targets">
            {targets.map((title) => <option key={title} value={title} />)}
          </datalist>
          <button type="button" className="wiki-workbench__secondary" onClick={() => setAdding(false)}>取消</button>
          <button type="button" className="wiki-workbench__primary" disabled={saving || !newRel || !targetValid} onClick={add}>
            加上
          </button>
        </div>
      ) : (
        <button type="button" className="wiki-relations__add-toggle" onClick={() => setAdding(true)} disabled={saving}>
          <Plus size={16} aria-hidden="true" />再加一条关系
        </button>
      )}

      <div className="wiki-relation-editor__actions" ref={resultRef}>
        {error && <span className="wiki-workbench__error">{error}</span>}
        {notice && <span className="wiki-workbench__success"><CheckCircle size={18} />{notice}</span>}
        {isPending && issueCount > 0 && <span className="wiki-workbench__hint">先处理标红的关系再确认</span>}
        {onLater && (
          <button type="button" className="wiki-workbench__secondary" onClick={onLater}>稍后处理</button>
        )}
        {isPending && (
          <button
            type="button"
            className="wiki-workbench__primary"
            disabled={saving || issueCount > 0}
            onClick={() => void save(typed, true, "已确认")}
          >
            {saving ? <SpinnerGap className="wiki-spin" size={20} /> : <Check size={20} />}
            确认
          </button>
        )}
      </div>
    </section>
  );
}
