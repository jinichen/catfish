import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowsLeftRight,
  Books,
  CheckCircle,
  ClockCounterClockwise,
  SealWarning,
  Copy,
  LinkSimple,
  ListChecks,
  MagnifyingGlass,
  Tag,
  TreeStructure,
  UsersThree,
  WarningCircle,
} from "@phosphor-icons/react";
import { useWikiStore } from "../../store/wiki";
import {
  wikiMigrateLegacyRelations,
  wikiReadFile,
  wikiUpdateFile,
  type WikiRelationMigrationResult,
} from "../../lib/tauri_wiki";
import WikiTree from "./WikiTree";
import { useKeptUntyped } from "../../lib/wikiUntypedKept";
import { useIgnoredDuplicates } from "../../lib/wikiDuplicateIgnored";
import { customHierarchy, useRelationVocab } from "../../lib/wikiRelationVocab";
import WikiRelationTypesModal from "./WikiRelationTypesModal";
import WikiPropsReview from "./WikiPropsReview";
import WikiProgressReview from "./WikiProgressReview";
import { useWikiProgressStore } from "../../store/wikiProgress";
import WikiTypeDefsModal from "./WikiTypeDefsModal";
import WikiConstraintsModal from "./WikiConstraintsModal";
import {
  buildConfirmedWikiContent,
  buildWikiRelationshipTasks,
  cleanPendingFiles,
  hasLegacyWikiRelations,
  type WikiRelationshipTaskKind,
} from "./wikiRelationshipTasks";

// 11/10 林舟: 「层级」「检索打分」没用, 拿掉; 只留关系整理 / 全部知识 (导航名「知识体系」改成「知识库」)
// 11/12: 加「同事分享」—— 部门 / 全公司分享的知识原来藏在 设置 → 技能 → 部门知识库, 找知识的人不会去那翻
export type WikiWorkspaceMode = "organize" | "browse" | "shared";

const TASK_META: Record<
  WikiRelationshipTaskKind,
  { label: string; icon: typeof CheckCircle }
> = {
  conflict: { label: "两个说法", icon: ArrowsLeftRight },
  unverified: { label: "没对上原文", icon: SealWarning },
  ambiguous: { label: "指向不明", icon: LinkSimple },
  pending: { label: "待确认", icon: CheckCircle },
  broken: { label: "关系要改", icon: WarningCircle },
  untyped: { label: "没标类型", icon: Tag },
  skiplevel: { label: "跨级重复", icon: TreeStructure },
  multiparent: { label: "多个上级", icon: TreeStructure },
  stale: { label: "进度待核对", icon: ClockCounterClockwise },
  duplicate: { label: "可能重复", icon: Copy },   // 11/08: 名字一样或很像 (人力部 / 人力资源部)
};

export default function WikiOrganizer({
  mode,
  onModeChange,
  taskId,
  onSelectTask,
  onTaskCount,
}: {
  mode: WikiWorkspaceMode;
  onModeChange: (mode: WikiWorkspaceMode) => void;
  taskId: string | null;
  onSelectTask: (taskId: string | null) => void;
  /** 11/12: 待整理的关系有几条 (读完列表后报一次) —— 0 条时知识库默认打开「全部知识」, 右边不写「从左侧选一项」 */
  onTaskCount?: (n: number) => void;
}) {
  const files = useWikiStore((state) => state.files);
  const filesLoading = useWikiStore((state) => state.filesLoading);
  const filesError = useWikiStore((state) => state.filesError);
  const loadFiles = useWikiStore((state) => state.loadFiles);
  const selectFile = useWikiStore((state) => state.selectFile);
  const [search, setSearch] = useState("");
  const [kindFilter, setKindFilter] = useState<WikiRelationshipTaskKind | "all">("all");
  const [migration, setMigration] = useState<WikiRelationMigrationResult | null>(null);
  const [migrationRunning, setMigrationRunning] = useState(false);
  const [migrationError, setMigrationError] = useState<string | null>(null);

  // 11/12: 只在打开时拉一次。原来「列表空 + 没在拉」就拉 —— 知识库本来就是空的 (新员工) 时,
  // 每拉完一次 filesLoading 变回 false, 又满足条件, 无限重拉 (测试页里直接卡死)。
  const triedLoad = useRef(false);
  useEffect(() => {
    if (triedLoad.current || files.length > 0 || filesLoading) return;
    triedLoad.current = true;
    void loadFiles();
  }, [files.length, filesLoading, loadFiles]);

  const keptUntyped = useKeptUntyped();
  const ignoredDuplicates = useIgnoredDuplicates();
  // 10/23: 关系类型 (内置 + 自定义); 打开知识库就加载一次, 下拉 / 建议都从 store 拿
  const customRelations = useRelationVocab((state) => state.custom);
  const loadRelationVocab = useRelationVocab((state) => state.load);
  const [showRelationTypes, setShowRelationTypes] = useState(false);
  const [showPropsReview, setShowPropsReview] = useState(false);
  // 12/26: 最近说过的新进展还没跟上的页
  const progressCount = useWikiProgressStore((state) => state.items.length);
  const showProgress = useWikiProgressStore((state) => state.open);
  const setShowProgress = useWikiProgressStore((state) => state.setOpen);
  const loadProgress = useWikiProgressStore((state) => state.load);
  useEffect(() => { void loadProgress(); }, [loadProgress]);
  const [showTypeDefs, setShowTypeDefs] = useState(false);
  const [showConstraints, setShowConstraints] = useState(false);
  useEffect(() => {
    void loadRelationVocab();
  }, [loadRelationVocab]);
  const tasks = useMemo(
    () => buildWikiRelationshipTasks(files, new Date(), keptUntyped, customHierarchy(customRelations), ignoredDuplicates),
    [files, keptUntyped, customRelations, ignoredDuplicates],
  );
  const hasLegacyRelations = useMemo(() => hasLegacyWikiRelations(files), [files]);
  const counts = useMemo(() => {
    const out: Record<WikiRelationshipTaskKind, number> = { conflict: 0, unverified: 0, ambiguous: 0, pending: 0, broken: 0, untyped: 0, skiplevel: 0, multiparent: 0, stale: 0, duplicate: 0 };
    for (const task of tasks) out[task.kind] += 1;
    return out;
  }, [tasks]);
  const visibleKinds = (Object.keys(TASK_META) as WikiRelationshipTaskKind[]).filter((kind) => counts[kind] > 0);
  const cleanPending = useMemo(() => cleanPendingFiles(files), [files]);
  const [bulkRunning, setBulkRunning] = useState(false);
  const [bulkError, setBulkError] = useState<string | null>(null);

  // 9/24: 待确认里关系都没问题的 (含一条关系都没写的) —— 一次确认完, 不用逐条点。
  const confirmAllClean = async () => {
    setBulkRunning(true);
    setBulkError(null);
    const failed: string[] = [];
    for (const file of cleanPending) {
      try {
        const full = await wikiReadFile(file.rel_path);
        await wikiUpdateFile(file.rel_path, buildConfirmedWikiContent(full.content, full.info.related, full.info));
      } catch (error) {
        failed.push(`${file.title}: ${String(error)}`);
      }
    }
    await loadFiles();
    setBulkRunning(false);
    if (failed.length > 0) setBulkError(failed.join("\n"));
  };
  useEffect(() => {
    if (!filesLoading) onTaskCount?.(tasks.length);
  }, [filesLoading, tasks.length, onTaskCount]);

  const visibleTasks = useMemo(() => {
    const query = search.trim().toLocaleLowerCase("zh-CN");
    return tasks.filter((task) => {
      if (kindFilter !== "all" && task.kind !== kindFilter) return false;
      return !query || `${task.title} ${task.detail}`.toLocaleLowerCase("zh-CN").includes(query);
    });
  }, [kindFilter, search, tasks]);

  const previewLegacyMigration = async () => {
    setMigrationRunning(true);
    setMigrationError(null);
    try {
      setMigration(await wikiMigrateLegacyRelations(true));
    } catch (error) {
      setMigrationError(String(error));
    } finally {
      setMigrationRunning(false);
    }
  };

  const executeLegacyMigration = async () => {
    if (!migration || migration.converted_relations === 0 || migrationRunning) return;
    setMigrationRunning(true);
    setMigrationError(null);
    try {
      setMigration(await wikiMigrateLegacyRelations(false));
      await loadFiles();
    } catch (error) {
      setMigrationError(String(error));
    } finally {
      setMigrationRunning(false);
    }
  };

  useEffect(() => {
    if (mode !== "organize" || filesLoading) return;
    if (tasks.length === 0) {
      if (taskId) onSelectTask(null);
      return;
    }
    if (taskId && tasks.some((task) => task.id === taskId)) return;
    const first = tasks[0];
    onSelectTask(first.id);
    void selectFile(first.file.rel_path);
  }, [filesLoading, mode, onSelectTask, selectFile, taskId, tasks]);

  return (
    <div className="wiki-organizer">
      <div className="wiki-organizer__switch" role="tablist" aria-label="知识库视图">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "organize"}
          data-active={mode === "organize"}
          onClick={() => onModeChange("organize")}
        >
          <ListChecks size={16} aria-hidden="true" />
          关系整理
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "browse"}
          data-active={mode === "browse"}
          onClick={() => onModeChange("browse")}
        >
          <Books size={16} aria-hidden="true" />
          全部知识
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "shared"}
          data-active={mode === "shared"}
          onClick={() => onModeChange("shared")}
        >
          <UsersThree size={16} aria-hidden="true" />
          同事分享
        </button>
      </div>

      {showProgress && <WikiProgressReview onClose={() => setShowProgress(false)} />}
      {progressCount > 0 && mode !== "shared" && (
        <button type="button" className="wiki-organizer__progress" onClick={() => setShowProgress(true)}>
          <ClockCounterClockwise size={16} aria-hidden="true" />
          <span>{progressCount} 页的进度跟你最近说的对不上</span>
          <strong>核对</strong>
        </button>
      )}
      {mode === "shared" ? (
        <div className="wiki-organizer__shared-note">
          <p>同事分享到本部门、以及管理员通过后全公司都能看的知识页, 都在右边。</p>
          <p>点「预览」先看全文; 点「收进知识库」存一份到你本机, 之后在「全部知识」里能找到, 小鲶回答问题时也会查。</p>
          <p>你自己的知识页要分享给同事: 在「全部知识」里打开那一页, 点「分享」。</p>
        </div>
      ) : mode === "browse" ? (
        <div className="wiki-organizer__browse"><WikiTree /></div>
      ) : (
        <>
          {/* 11/12 (林舟「中间这块面板 UI 是不是需要优化」): 搜索框原来跟「关系 / 属性 / 类型定义」三个按钮挤一行、折成两行,
              三个按钮看着像筛选条件。现在: 有待处理的才出搜索框 (占满一行); 三个按钮挪到最下面「整理工具」, 各带一句说明。 */}
          {(tasks.length > 0 || search) && (
            <label className="wiki-organizer__search">
              <MagnifyingGlass size={16} aria-hidden="true" />
              <span className="sr-only">搜索整理任务</span>
              <input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="搜索关系任务"
              />
            </label>
          )}
          {showRelationTypes && <WikiRelationTypesModal onClose={() => setShowRelationTypes(false)} />}
          {showPropsReview && <WikiPropsReview onClose={() => setShowPropsReview(false)} />}
          {showTypeDefs && <WikiTypeDefsModal onClose={() => setShowTypeDefs(false)} />}
          {showConstraints && <WikiConstraintsModal onClose={() => setShowConstraints(false)} />}

          <div className="wiki-organizer__summary" aria-label="关系健康概览">
            {visibleKinds.map((kind) => {
              const Icon = TASK_META[kind].icon;
              return (
                <button
                  type="button"
                  key={kind}
                  data-active={kindFilter === kind}
                  data-kind={kind}
                  onClick={() => setKindFilter(kindFilter === kind ? "all" : kind)}
                  aria-pressed={kindFilter === kind}
                >
                  <Icon size={16} aria-hidden="true" />
                  <span>{TASK_META[kind].label}</span>
                  <strong>{counts[kind]}</strong>
                </button>
              );
            })}
          </div>

          {cleanPending.length > 1 && (
            <div className="wiki-organizer__bulk">
              <span>{cleanPending.length} 条待确认的关系都没问题</span>
              <button type="button" onClick={() => void confirmAllClean()} disabled={bulkRunning}>
                {bulkRunning ? "确认中…" : "全部确认"}
              </button>
              {bulkError && <small className="wiki-organizer__migration-error">{bulkError}</small>}
            </div>
          )}

          {hasLegacyRelations && (
            <section className="wiki-organizer__migration" aria-label="旧关系格式整理">
              <div>
                <strong>发现旧关系格式</strong>
                <span>只补通用“关联”，不改变目标或猜测具体语义。</span>
              </div>
              <button type="button" onClick={() => void previewLegacyMigration()} disabled={migrationRunning}>
                {migrationRunning ? "处理中…" : "检查旧关系"}
              </button>
              {migration && (
                <div className="wiki-organizer__migration-result" aria-live="polite">
                  <span>
                    {migration.dry_run
                      ? `扫描 ${migration.scanned_files} 个文件，发现 ${migration.converted_relations} 条可整理关系。`
                      : `已整理 ${migration.converted_relations} 条旧关系，修改 ${migration.changed_files} 个文件。`}
                  </span>
                  {migration.dry_run && migration.converted_relations > 0 && (
                    <button type="button" onClick={() => void executeLegacyMigration()} disabled={migrationRunning}>
                      一次性整理
                    </button>
                  )}
                  {!migration.dry_run && migration.backup_dir && <small>原文件已备份：{migration.backup_dir}</small>}
                </div>
              )}
              {migrationError && <span className="wiki-organizer__migration-error">整理失败：{migrationError}</span>}
            </section>
          )}

          <div className="wiki-organizer__task-heading">
            <div>
              <h3>待处理任务</h3>
              <span>{visibleTasks.length} 项</span>
            </div>
            {kindFilter !== "all" && (
              <button type="button" onClick={() => setKindFilter("all")}>查看全部</button>
            )}
          </div>

          {filesLoading && <div className="wiki-organizer__status">正在整理知识关系…</div>}
          {filesError && (
            <div className="wiki-organizer__status wiki-organizer__status--error">
              <WarningCircle size={16} aria-hidden="true" />
              {filesError}
            </div>
          )}
          {!filesLoading && !filesError && visibleTasks.length === 0 && (
            <div className="wiki-organizer__complete">
              <CheckCircle size={24} aria-hidden="true" />
              <strong>当前关系已整理完成</strong>
              <span>新知识进入后，会自动出现在这里。</span>
              <button type="button" onClick={() => onModeChange("browse")}>
                去「全部知识」看看
              </button>
            </div>
          )}

          <div className="wiki-organizer__tasks">
            {visibleTasks.map((task) => {
              const Icon = TASK_META[task.kind].icon;
              const open = () => { onSelectTask(task.id); void selectFile(task.file.rel_path); };
              // 10/24: 不用 <button> —— WKWebView 里按钮装多行文字 (两行截断的标题 + 一行灰字) 时
              // 高度算短, 灰字掉到卡片框外 (换 grid 也没用); 普通块元素一定随内容长高
              return (
                <div
                  role="button"
                  tabIndex={0}
                  key={task.id}
                  data-active={taskId === task.id}
                  data-kind={task.kind}
                  onClick={open}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } }}
                >
                  <span className="wiki-organizer__task-icon">
                    <Icon size={16} aria-hidden="true" />
                  </span>
                  <span className="wiki-organizer__task-copy">
                    <strong>{task.title}</strong>
                    <small>{task.detail}</small>
                  </span>
                </div>
              );
            })}
          </div>

          <section className="wiki-organizer__tools" aria-label="整理工具">
            <h3>整理工具</h3>
            <button type="button" onClick={() => setShowRelationTypes(true)}>
              <Tag size={16} aria-hidden="true" />
              <span><strong>关系类型{customRelations.length > 0 ? ` (含 ${customRelations.length} 个自定义)` : ""}</strong>
                <small>「上级 / 负责人 / 合作方」这类关系有哪些、什么意思</small></span>
            </button>
            <button type="button" onClick={() => setShowProgress(true)}>
              <ClockCounterClockwise size={16} aria-hidden="true" />
              <span><strong>核对进度</strong><small>你最近在对话里说过的新进展，哪几页还停在旧的</small></span>
            </button>
            <button type="button" onClick={() => setShowPropsReview(true)}>
              <ListChecks size={16} aria-hidden="true" />
              <span><strong>整理属性</strong><small>把证书正文里的编号、发证机构、有效期抽成属性</small></span>
            </button>
            <button type="button" onClick={() => setShowTypeDefs(true)}>
              <TreeStructure size={16} aria-hidden="true" />
              <span><strong>类型定义</strong><small>每一类知识有哪些属性、到期前几天提醒、能做哪些事</small></span>
            </button>
            <button type="button" onClick={() => setShowConstraints(true)}>
              <SealWarning size={16} aria-hidden="true" />
              <span><strong>约束检查</strong><small>必填没填、值不在选项里、编号重复、属性和关系对不上</small></span>
            </button>
          </section>
        </>
      )}
    </div>
  );
}
