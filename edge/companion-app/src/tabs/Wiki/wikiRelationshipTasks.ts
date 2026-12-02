import type { RelatedRef, WikiConflict, WikiFileInfo } from "../../lib/tauri_wiki";
import { buildHierarchy, hierarchyIssues, type HierarchyDirection, type HierarchyLink } from "./wikiHierarchy";
import { resolveWikiRef } from "../../lib/wikiResolve";

/**
 * 9/24 (林舟「没有关系的还要强制确定关系, 不是很乱吗」) 重排:
 *   · 删掉「缺少关系」—— 关系是可选的, 三条写入产线也不再因为没关系判 pending
 *   · 同一个名字指向不明 (ambiguous) 合成一条任务: 「示例科技」一个撞名曾经
 *     报成 24 条"关系异常", 其实只要选一次它指谁
 *   · 待确认条目自己的关系问题在工作台里逐条标出, 不再另开 broken 任务重复列
 */
export type WikiRelationshipTaskKind =
  | "conflict" | "unverified" | "pending" | "ambiguous" | "broken" | "untyped" | "skiplevel" | "multiparent" | "stale" | "duplicate";

export interface WikiRelationshipTask {
  id: string;
  kind: WikiRelationshipTaskKind;
  title: string;
  detail: string;
  file: WikiFileInfo;
  duplicatePaths?: string[];
  relationName?: string;
  /** kind === "conflict" 时: 哪个字段、两个值 */
  conflict?: WikiConflict;
  /** kind === "ambiguous" 时: 哪些条目写了这个名字 / 它可能指的条目 */
  refs?: WikiFileInfo[];
  candidates?: WikiFileInfo[];
  /** kind === "stale" 时: 距上次更新多少天 */
  staleDays?: number;
  /** kind === "untyped" 时: 每个条目只写了「关联」的对方名字 (一条任务管全部, 批量整理) */
  untypedItems?: { file: WikiFileInfo; names: string[] }[];
  /** kind === "skiplevel" / "multiparent" 时: 涉及的上下级关系 (skiplevel 只有多余的那条) */
  hierarchyLinks?: HierarchyLink[];
}

/** 9/24: 带进度的项目/证书, 超过这么多天没更新就列出来核对 */
export const STALE_DAYS = 30;
const STALE_SUBTYPES = new Set(["project", "cert"]);

function daysSince(date: string | null | undefined, today: Date): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec((date ?? "").trim());
  if (!m) return null;
  const then = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.floor((now - then) / 86400000);
}

/** 进度可能过时的条目: 正文带进度段落 + 项目/证书 + 超过 STALE_DAYS 天没更新 */
export function staleFiles(files: WikiFileInfo[], today: Date = new Date()): Array<[WikiFileInfo, number]> {
  return files.flatMap((file): Array<[WikiFileInfo, number]> => {
    if (!file.tracks_status || !STALE_SUBTYPES.has((file.subtype ?? "").toLowerCase())) return [];
    if ((file.ontology_status ?? "active") === "pending") return [];
    const days = daysSince(file.updated, today);
    return days !== null && days > STALE_DAYS ? [[file, days]] : [];
  });
}

/** 与 Rust wiki_read.rs STATUS_MARKERS 同一份词 */
export const STATUS_MARKERS = ["当前状态", "状态（", "状态(", "进度（", "进度(", "**进度", "办理中", "等出证", "待出证", "等审核", "待审核"];

/** 正文里带进度的那几行 (核对时直接给员工看, 不用翻全文) */
export function statusLines(body: string, limit = 6): string[] {
  const lines = body.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const out: string[] = [];
  lines.forEach((line, i) => {
    if (out.length >= limit || !STATUS_MARKERS.some((marker) => line.includes(marker))) return;
    // 标题行 ("## 当前状态") 本身没内容, 带上下一行
    out.push(/^#{1,6}\s/.test(line) && lines[i + 1] ? `${line.replace(/^#+\s*/, "")}：${lines[i + 1]}` : line);
  });
  return out.map((line) => line.replace(/\*\*/g, "").slice(0, 200));
}

/** "内容还对": 只把 frontmatter updated 改成今天, 正文不动 */
export function markReviewedContent(content: string, today: Date = new Date()): string {
  const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  const m = /^(\uFEFF?[\t ]*---\r?\n)([\s\S]*?)(\r?\n---)/.exec(content);
  if (!m) throw new Error("该条目缺少 frontmatter");
  const fm = /^updated\s*:.*$/m.test(m[2]) ? m[2].replace(/^updated\s*:.*$/m, `updated: ${iso}`) : `${m[2]}\nupdated: ${iso}`;
  return content.slice(0, m.index) + m[1] + fm + content.slice(m.index + m[1].length + m[2].length);
}

/** 10/23: 关系没错、只是对方还没有条目 (董青 隶属 江苏徐州分公司) —— 以前写「找不到这个条目」,
 *  界面只给改类型 / 删掉, 两个都不对路; 现在关系那行给「新建这个条目」。 */
export const RELATION_MISSING = "知识库里还没有这个条目：可以新建，或删掉这条关系";

/** 给缺的关系对方建条目: 类型按名字猜 (单位 / 部门, 猜不出算单位, 新建后能改),
 *  正文 = 本条目里提到它的那几行 (都是核对过原文的事实), 再注明从哪来。 */
export function stubEntryFor(name: string, fromTitle: string, fromBody: string): { subtype: string; body: string } {
  const subtype = /(部|中心|办公室|办公厅|小组|处|科|室|事业部)$/.test(name) ? "department"
    : /^[\u4e00-\u9fff]{2,3}$/.test(name) && !/(公司|集团|政府|局|院|委|厅|行|所|会)$/.test(name) ? "person"
    : "org";
  const mentions = fromBody
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#") && line.includes(name))
    .slice(0, 5)
    .map((line) => (line.startsWith("- ") ? line : `- ${line}`));
  const body = [`# ${name}`, "", ...mentions, ...(mentions.length ? [""] : []), `（从「${fromTitle}」条目的关系建出来的，内容待补充）`, ""].join("\n");
  return { subtype, body };
}

/** 一条 frontmatter 关系的问题; 正文引用和没问题的返回 null。 */
export function relationIssue(relation: RelatedRef, files: WikiFileInfo[]): string | null {
  if (relation.source === "body") return null;
  const name = relation.name.trim();
  if (!name) return null;
  if (!relation.rel?.trim()) return "没写关系类型";
  const resolution = resolveWikiRef(name, files);
  if (resolution.kind === "miss") return RELATION_MISSING;
  if (resolution.kind === "ambiguous") return `有 ${resolution.candidates.length} 个条目都叫这个名字`;
  return null;
}

/** `entity_type` → 类型; `rel:示例科技` → 与「示例科技」的关系 */
export function conflictFieldLabel(field: string): string {
  if (field.startsWith("rel:")) return `与「${field.slice(4)}」的关系`;
  if (field === "entity_type" || field === "concept_type") return "类型";
  return field;
}

/** 只识别 frontmatter 里的旧关系；正文 wikilink 不属于迁移范围。 */
export function hasLegacyWikiRelations(files: WikiFileInfo[]): boolean {
  return files.some((file) =>
    file.related.some((relation) => relation.source !== "body" && !relation.rel?.trim()),
  );
}

// 9/17: 关系词表是闭合的, 跟 edge/contracts/wiki_relation_vocab.json 一份
// (Python 蒸馏侧运行时读, Rust include_str, 这里手抄 + 测试钉住三份一致)。
// 顺序 = 下拉顺序; 兜底「关联」放最后 —— 它只说明有关系, 不说明是什么关系,
// 写入侧按"没类型"处理 (pending), 所以不能是默认选中的第一项。
export const RELATION_VOCAB = [
  "隶属",
  "包含",
  "负责",
  "参与",
  "协作",
  "依据",
  "遵循",
  "使用",
  "持有",
  "认证",
  "对标",
  "配套",
  "替代",
  "前置",
  "同类",
  // 10/23: 在办 (公司→还没拿到的证书) / 维护 (人→证书) / 申报 (申报项目→目标证书) / 分析 (报告→分析对象)
  "在办",
  "维护",
  "申报",
  "分析",
  "记录", // 台账/对照表/数据 → 所记的人或公司 (不是上下级)
  "印发", // 10/23: 文件 → 发文机关 (十五五规划被写成「隶属 省政府」, 词表里没有合适的词)
] as const;
export const RELATION_FALLBACK = "关联";
const DEFAULT_RELATION_TYPES: string[] = [...RELATION_VOCAB, RELATION_FALLBACK];

function normalizeName(value: string): string {
  return value
    .normalize("NFKC")
    .toLocaleLowerCase("zh-CN")
    .replace(/[\s·•,，.。()（）\-_]/g, "");
}

/** 11/08: 公司类后缀去掉再比 (「云堤」vs「云堤公司」) */
const ORG_SUFFIX = /(集团)?(股份)?(有限)?(责任)?公司$|有限公司|股份有限公司|科技公司$|信息科技|信息技术|科技$|公司$/;
function stripSuffix(name: string): string {
  return name.replace(ORG_SUFFIX, "") || name;
}
const GENERIC_TAIL = new Set(["平台", "机制", "系统", "项目", "专项", "方案", "办法", "制度", "规范", "流程", "中心", "部", "部门", "处", "组", "室"]);
function isSubsequence(short: string, long: string): boolean {
  let i = 0;
  for (const ch of long) if (i < short.length && ch === short[i]) i += 1;
  return i === short.length;
}
/** 「像」的定义 (跟 tool-bridge wiki_guard.names_alike 同一条): 归一后一样, 或短的是长的子序列且长度不少于长的一半
 *  (「人力部」/「人力资源部」算; 「北京分公司」对「北京示例科技…福州分公司」不算)。两个字以下不比。 */
export function namesAlike(a: string, b: string): boolean {
  const na = stripSuffix(normalizeName(a));
  const nb = stripSuffix(normalizeName(b));
  if (!na || !nb) return false;
  if (na === nb) return true;
  const [short, long] = na.length <= nb.length ? [na, nb] : [nb, na];
  if (short.length < 3 || short.length * 2 < long.length || !isSubsequence(short, long)) return false;
  // 短的是长的开头 (「示例集团」/「示例集团海南公司」) 多半是上下级, 不算; 后面多的是泛称才算 (「墨攻」/「墨攻平台」)
  return !long.startsWith(short) || GENERIC_TAIL.has(long.slice(short.length));
}
function sameType(a: WikiFileInfo, b: WikiFileInfo): boolean {
  return a.kind === b.kind && (!a.subtype || !b.subtype || a.subtype === b.subtype);
}

function duplicateGroups(files: WikiFileInfo[], ignored: ReadonlySet<string> = new Set()): WikiFileInfo[][] {
  const candidates = files.filter((file) => file.kind !== "query");
  const namesByPath = new Map<string, Set<string>>();
  const pathsByName = new Map<string, Set<string>>();

  for (const file of candidates) {
    const names = new Set(
      [file.title, ...file.aliases]
        .map(normalizeName)
        .filter((name) => name.length >= 2),
    );
    namesByPath.set(file.rel_path, names);
    for (const name of names) {
      const paths = pathsByName.get(name) ?? new Set<string>();
      paths.add(file.rel_path);
      pathsByName.set(name, paths);
    }
  }

  // 邻接: 名字 / 别名完全一样的 (老规则) + 名字「像」的 (11/08, 同类型才比)
  const neighbors = new Map<string, Set<string>>();
  const link = (a: string, b: string) => {
    if (a === b) return;
    (neighbors.get(a) ?? neighbors.set(a, new Set()).get(a)!).add(b);
    (neighbors.get(b) ?? neighbors.set(b, new Set()).get(b)!).add(a);
  };
  for (const paths of pathsByName.values()) {
    const list = [...paths];
    for (let i = 1; i < list.length; i += 1) link(list[0], list[i]);
  }
  for (let i = 0; i < candidates.length; i += 1) {
    for (let j = i + 1; j < candidates.length; j += 1) {
      const a = candidates[i];
      const b = candidates[j];
      if (!sameType(a, b)) continue;
      if (namesAlike(a.title, b.title) || a.aliases.some((x) => namesAlike(x, b.title)) || b.aliases.some((x) => namesAlike(x, a.title))) {
        link(a.rel_path, b.rel_path);
      }
    }
  }

  const groups: WikiFileInfo[][] = [];
  const visited = new Set<string>();
  for (const file of candidates) {
    if (!neighbors.has(file.rel_path) || visited.has(file.rel_path)) continue;
    const groupPaths = new Set<string>([file.rel_path]);
    const queue = [file.rel_path];
    while (queue.length > 0) {
      const path = queue.shift()!;
      for (const neighbor of neighbors.get(path) ?? []) {
        if (!groupPaths.has(neighbor)) {
          groupPaths.add(neighbor);
          queue.push(neighbor);
        }
      }
    }
    groupPaths.forEach((path) => visited.add(path));
    const group = candidates.filter((candidate) => groupPaths.has(candidate.rel_path));
    // 点过「不是同一个」的组不再提示 (完全一样的组除外 —— 同一个名字指两条永远是问题)
    if (group.length > 1 && !ignored.has(group.map((f) => f.rel_path).sort().join("|"))) groups.push(group);
  }
  return groups;
}

export function buildWikiRelationshipTasks(
  files: WikiFileInfo[],
  today: Date = new Date(),
  keptUntyped: ReadonlySet<string> = new Set(),
  customHierarchy: Readonly<Record<string, HierarchyDirection>> = {},
  ignoredDuplicates: ReadonlySet<string> = new Set(),
): WikiRelationshipTask[] {
  const isPending = (file: WikiFileInfo) => (file.ontology_status ?? "active") === "pending";

  const pending = files.filter(isPending).map((file): WikiRelationshipTask => {
    const typed = file.related.filter((relation) => relation.source !== "body");
    const issues = typed.filter((relation) => relationIssue(relation, files)).length;
    // 10/23: 一条事实都没对上原文的也会待确认 (catfish_memory_wiki_ground), 说清楚
    const noFacts = (file.unverified?.length ?? 0) > 0 && (file.evidence?.length ?? 0) === 0;
    return {
      id: `pending:${file.rel_path}`,
      kind: "pending",
      title: `确认「${file.title}」`,
      detail: noFacts
        ? `小鲶写的 ${file.unverified!.length} 条事实都没对上原文 (见「没对上原文」), 处理完再确认`
        : typed.length === 0
        ? "小鲶新建的条目，没有写关系（关系可选），看一眼就能确认"
        : issues > 0
          ? `小鲶写了 ${typed.length} 条关系，其中 ${issues} 条要处理`
          : `小鲶写了 ${typed.length} 条关系，没问题就确认`,
      file,
    };
  });

  // 指向不明: 按名字合并。待确认条目也算进引用方 —— 选一次, 所有写这个名字的一起改。
  const ambiguousByName = new Map<string, { refs: WikiFileInfo[]; candidates: WikiFileInfo[] }>();
  const broken: WikiRelationshipTask[] = [];
  for (const file of files) {
    for (const relation of file.related) {
      if (relation.source === "body") continue;
      const name = relation.name.trim();
      if (!name) continue;
      const resolution = relation.rel?.trim() ? resolveWikiRef(name, files) : null;
      if (resolution?.kind === "ambiguous") {
        const group = ambiguousByName.get(name) ?? { refs: [], candidates: resolution.candidates };
        if (!group.refs.includes(file)) group.refs.push(file);
        ambiguousByName.set(name, group);
        continue;
      }
      if (isPending(file)) continue; // 在它自己的待确认任务里逐条标出
      const issue = relationIssue(relation, files);
      if (!issue) continue;
      broken.push({
        id: `broken:${file.rel_path}:${name}`,
        kind: "broken",
        title: `「${file.title}」的一条关系要改`,
        detail: `“${name}”：${issue}`,
        file,
        relationName: name,
      });
    }
  }
  const ambiguous = [...ambiguousByName.entries()].map(([name, group]): WikiRelationshipTask => ({
    id: `ambiguous:${name}`,
    kind: "ambiguous",
    title: `「${name}」指的是哪一个`,
    detail: `${group.refs.length} 处关系写了这个名字，${group.candidates.length} 个条目都叫它；选一次，全部一起改`,
    file: group.refs[0],
    relationName: name,
    refs: group.refs,
    candidates: group.candidates,
  }));

  const duplicates = duplicateGroups(files, ignoredDuplicates).map((group): WikiRelationshipTask => ({
    id: `duplicate:${group.map((file) => file.rel_path).sort().join("|")}`,
    kind: "duplicate",
    title: `核对「${group.map((file) => file.title).join(" / ")}」`,
    detail: `${group.length} 个名字一样或很像的条目，可能是同一个东西：是就合并，不是就点「不是同一个」`,
    file: group[0],
    duplicatePaths: group.map((file) => file.rel_path),
  }));

  // 9/17 (semantica 第 2 条): 蒸馏跟已有内容打架 —— 盘上保留了旧值, 新值等员工定。
  // 排最前: 这是"两个说法哪个对", 比"还没定"更需要人。
  const conflicts = files.flatMap((file): WikiRelationshipTask[] =>
    (file.conflicts ?? []).map((conflict) => ({
      id: `conflict:${file.rel_path}:${conflict.field}`,
      kind: "conflict",
      title: `「${file.title}」的${conflictFieldLabel(conflict.field)}有两个说法`,
      detail: `现在是“${conflict.current}”，小鲶${conflict.seen ? `根据 ${conflict.seen} ` : ""}认为是“${conflict.proposed}”；选一个`,
      file,
      conflict,
    })),
  );

  // 9/24: 进度可能过时 —— 公司条目、ISO 50001 等的进度曾停在几周前没人发现
  const stale = staleFiles(files, today)
    .sort((a, b) => b[1] - a[1])
    .map(([file, days]): WikiRelationshipTask => ({
      id: `stale:${file.rel_path}`,
      kind: "stale",
      title: `「${file.title}」的进度 ${days} 天没更新`,
      detail: `上次更新 ${file.updated}；看一下正文里的进度还对不对`,
      file,
      staleDays: days,
    }));

  // 10/23 P2: 只写了「关联」的关系 —— 说明有关系、不说明是什么关系。原来不算问题, 工作台
  // 里看不到。**全部合成一条任务** (林舟本机 145 个条目 288 条, 一个条目一条任务会把清单淹掉),
  // 在一张表里让小鲶一次建议、员工批量采纳。点过「保持关联」的 (keptUntyped) 不再列。
  // 待确认 / 已有「关系要改」任务的条目不算在内 (它们的编辑器里同样能改)。
  const brokenPaths = new Set(broken.map((task) => task.file.rel_path));
  const untypedItems = files
    .filter((file) => !isPending(file) && !brokenPaths.has(file.rel_path) && file.kind !== "query")
    .map((file) => ({
      file,
      names: file.related
        .filter((relation) => relation.source !== "body" && relation.rel?.trim() === RELATION_FALLBACK)
        .map((relation) => relation.name.trim())
        .filter((name) => name && !keptUntyped.has(`${file.rel_path}::${name}`)),
    }))
    .filter((item) => item.names.length > 0);
  const untypedTotal = untypedItems.reduce((n, item) => n + item.names.length, 0);
  const untyped: WikiRelationshipTask[] = untypedItems.length === 0 ? [] : [{
    id: "untyped:all",
    kind: "untyped",
    title: `${untypedTotal} 条关系没标类型`,
    detail: `${untypedItems.length} 个条目只写了「关联」；让小鲶一次建议，在一张表里看过采纳`,
    file: untypedItems[0].file,
    untypedItems,
  }];

  // 10/23: 层级质量 (wikiHierarchy.ts) —— 跨级重复 (已在部门下, 又直挂公司) / 多个上级
  const byPath = new Map(files.map((file) => [file.rel_path, file]));
  const titleOf = (path: string | undefined) => (path && byPath.get(path)?.title) || path || "";
  const hierarchy = hierarchyIssues(buildHierarchy(files.filter((file) => !isPending(file)), customHierarchy))
    .filter((issue) => byPath.has(issue.child))
    .map((issue): WikiRelationshipTask => issue.kind === "skiplevel"
      ? {
        id: `skiplevel:${issue.child}:${issue.links[0].parent}`,
        kind: "skiplevel",
        title: `「${titleOf(issue.child)}」跨级挂了「${titleOf(issue.links[0].parent)}」`,
        detail: `已经在「${titleOf(issue.via)}」下面，「${titleOf(issue.via)}」又在「${titleOf(issue.links[0].parent)}」下面；直挂的这条多余`,
        file: byPath.get(issue.child)!,
        hierarchyLinks: issue.links,
      }
      : {
        id: `multiparent:${issue.child}`,
        kind: "multiparent",
        title: `「${titleOf(issue.child)}」挂在 ${issue.links.length} 个上级下`,
        detail: `上级：${issue.links.map((l) => titleOf(l.parent)).join("、")}；确认哪个才是，其余去掉或改成别的关系`,
        file: byPath.get(issue.child)!,
        hierarchyLinks: issue.links,
      });

  // 10/23: 蒸馏出来但对不上原文的事实 (catfish_memory_wiki_verify), 员工决定加回还是丢掉
  const unverified = files
    .filter((file) => (file.unverified?.length ?? 0) > 0)
    .map((file): WikiRelationshipTask => ({
      id: `unverified:${file.rel_path}`,
      kind: "unverified",
      title: `「${file.title}」${file.unverified!.length} 条没对上原文`,
      detail: "蒸馏时这几条在原文里找不到出处, 没写进正文。确实对的加回去, 不对的丢掉。",
      file,
    }));
  return [...conflicts, ...unverified, ...ambiguous, ...pending, ...broken, ...hierarchy, ...untyped, ...stale, ...duplicates];
}

/** 待确认里「没有要改的关系」的那些 —— 可以一次全部确认。 */
export function cleanPendingFiles(files: WikiFileInfo[]): WikiFileInfo[] {
  return files.filter(
    (file) =>
      (file.ontology_status ?? "active") === "pending" &&
      (file.conflicts?.length ?? 0) === 0 &&
      file.related.every((relation) => !relationIssue(relation, files)),
  );
}

/** 把关系里写的名字 from 换成 to (指向不明 → 选定的那个条目), 其它关系原样。 */
export function renameRelationTarget(relations: RelatedRef[], from: string, to: string): RelatedRef[] {
  return relations.map((relation) =>
    relation.source !== "body" && relation.name.trim() === from.trim() ? { ...relation, name: to } : relation,
  );
}

/**
 * 下拉选项 = 词表 + 兜底。9/17 之前还会把库里已出现的 rel 一并列出来 —— 那正是
 * 自造词 (持有主体/采用口径/不同条目) 越滚越多的入口; 现在写入侧会把表外值归成
 * 「关联」, 再列出来只会让员工选一个存不进去的词。
 */
export function relationTypeOptions(_files: WikiFileInfo[], custom: readonly string[] = []): string[] {
  // 10/23: 员工在「关系类型」里登记的词排在内置词后面、「关联」前面
  const extra = custom.filter((name) => !DEFAULT_RELATION_TYPES.includes(name));
  return [...RELATION_VOCAB, ...extra, RELATION_FALLBACK];
}

function quoteYaml(value: string): string {
  return `"${value.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;
}

type WikiRelationFileMetadata = Pick<
  WikiFileInfo,
  "kind" | "title" | "subtype" | "tags" | "sources" | "aliases"
>;

function serializeList(values: string[]): string {
  return `[${values.map((value) => quoteYaml(value)).join(", ")}]`;
}

function buildLegacyFrontmatter(metadata: WikiRelationFileMetadata, relations: RelatedRef[]): string {
  const lines = [
    `type: ${metadata.kind}`,
    `title: ${quoteYaml(metadata.title)}`,
  ];
  if (metadata.subtype?.trim()) {
    lines.push(`${metadata.kind === "concept" ? "concept_type" : "entity_type"}: ${quoteYaml(metadata.subtype.trim())}`);
  }
  if (metadata.kind === "entity" && metadata.aliases.length > 0) {
    lines.push(`aliases: ${serializeList(metadata.aliases)}`);
  }
  lines.push(`tags: ${serializeList(metadata.tags)}`);
  lines.push(`related: [${relations
    .filter((relation) => relation.source !== "body")
    .map((relation) => {
      const rel = relation.rel?.trim();
      return rel
        ? `{name: ${quoteYaml(relation.name)}, rel: ${quoteYaml(rel)}}`
        : quoteYaml(relation.name);
    })
    .join(", ")}]`);
  lines.push(`sources: ${serializeList(metadata.sources)}`);
  lines.push("ontology_status: active");
  return lines.join("\n");
}

/**
 * 更新关系时兼容旧 Markdown：读取端允许 BOM、空白和 CRLF，写入端也必须如此。
 * 没有 frontmatter 的历史条目只在用户点击“确认关系”后补齐最小元数据。
 */
export function buildConfirmedWikiContent(
  content: string,
  relations: RelatedRef[],
  metadata?: WikiRelationFileMetadata,
  /** 9/24: 只改关系、不代表员工已核对 (删一条 / 加一条 / 批量改名) → 状态原样 */
  options: { keepStatus?: boolean } = {},
): string {
  const normalized = content.replace(/^\uFEFF/, "");
  const opening = normalized.match(/^[\t ]*---\r?\n/);
  if (!opening) {
    if (!metadata) throw new Error("该条目缺少标准 frontmatter，无法确定条目类型");
    return `---\n${buildLegacyFrontmatter(metadata, relations)}\n---\n\n${content}`;
  }

  const frontmatterStart = opening[0].length;
  const remainder = normalized.slice(frontmatterStart);
  const closing = /\r?\n---(?=\r?\n|$)/.exec(remainder);
  if (!closing || closing.index === undefined) throw new Error("该条目的 frontmatter 不完整");
  const end = frontmatterStart + closing.index;

  const serialized = relations
    .filter((relation) => relation.source !== "body")
    .map((relation) => {
      const rel = relation.rel?.trim();
      return rel
        ? `{name: ${quoteYaml(relation.name)}, rel: ${quoteYaml(rel)}}`
        : quoteYaml(relation.name);
    })
    .join(", ");
  const lines = normalized.slice(frontmatterStart, end).replace(/\r\n/g, "\n").split("\n");
  let foundRelated = false;
  let foundStatus = false;
  const nextLines = lines.map((line) => {
    if (/^\s*related\s*:/.test(line)) {
      foundRelated = true;
      return `related: [${serialized}]`;
    }
    if (/^\s*ontology_status\s*:/.test(line)) {
      foundStatus = true;
      return options.keepStatus ? line : "ontology_status: active";
    }
    return line;
  });
  if (!foundRelated) nextLines.push(`related: [${serialized}]`);
  if (!foundStatus && !options.keepStatus) nextLines.push("ontology_status: active");
  return `---\n${nextLines.join("\n")}\n---${normalized.slice(end + closing[0].length)}`;
}
