/** 主导航栏。
 *
 * 9/12: 底部「专注」按钮 (BL-E15, 5/3) 连同专注模式一起删了 —— 它只是把界面换成
 * 一张伪 IDE 假日志图, 不屏蔽任何通知/调度, 5/4 后没人动过; 对政企客户是信任风险。
 */

import { useEffect } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import type { Icon } from "@phosphor-icons/react";
import {
  BookOpenText,
  CaretDoubleLeft,
  CaretDoubleRight,
  EnvelopeSimple,
  GearSix,
  Handshake,
  Microphone,
  GraduationCap,
  SquaresFour,
  SunHorizon,
} from "@phosphor-icons/react";
import { useUIStore, type TabId } from "../store/ui";
import { useAgentStore } from "../store/agent";
import { pendingFormCount, useForms } from "../lib/formsStore";
import { pendingTaskCount, useColleagueTasks } from "../lib/colleagueTasksStore";
import { useWorkflowPending } from "../lib/workflowStore";
import { pendingCount, useRoomLink } from "../lib/roomLinkStore";
import { pendingRoomCount, pendingReviseCount, useColleagueRooms } from "../lib/colleagueRoomsStore";
import { markSeen, unseenCount, useTaskDone } from "../lib/taskDoneStore";
import { isTauriRuntime } from "../lib/runtime";
import { useVisibleReminders } from "../store/reminders";
import { useSharedCheckDot } from "../lib/sharedCheckStore";

// 注: "会话" tab 已并入 "工作台" 的左侧 sidebar (P0-3.1), 这里不再列出
// BL-CONSOLE-TAB-KILL (5/16): 控制台 tab 砍, 90% 跟仪表盘"本地服务"卡重叠 + log
// 对一般员工无用. 启停操作挪到 ServicesCard. 真要看 log 走 ~/Library/Logs/.
// BL-TAB-RENAME (5/16): "对话" → "工作台". 跟 ChatGPT/Claude 区分定位:
// catfish 是数字员工不是聊天工具, 员工在这干活. 跟 "仪表盘"形成"做事 vs 看事" 对偶.
const TABS: { id: TabId; label: string; icon: Icon }[] = [
  // 5/20 BL-COMPANION-TAB-ORDER-SWAP: 早安 ↔ 工作台 互换. 早安放最左, 开窗第一眼看 today.
  // 默认 activeTab 仍 chat (员工核心动作还是工作台对话), 只是排版上早安更显眼.
  { id: "briefing", label: "早安", icon: SunHorizon },
  { id: "chat", label: "工作台", icon: SquaresFour },
  // 5/18 BL-COMPANION-EMAIL-TAB: 跟 工作台/仪表盘 纯文字对齐, 不加 📧 emoji
  // (单独加图标视觉不一致, 林舟 5/18 反馈)
  { id: "email", label: "邮件", icon: EnvelopeSimple },
  // P50 (9/10): 横向协同 — 请同事的小鲶帮忙 / 等我点头. 有待点头的事时显红点数.
  { id: "collab", label: "协同", icon: Handshake },
  // 10/1: 会议 —— 录会议 → 本机转写 → 纪要 → 写回 (docs/MEETING-MINUTES-PLAN.md)
  { id: "meeting", label: "会议", icon: Microphone },
  // 11/18: 学习 —— 小鲶当教练: 摸底 → 路线图 → 一步一步讲 (docs/LEARNING-PLAN.md)
  { id: "learn", label: "学习", icon: GraduationCap },
  // { id: "console", label: "控制台" },  // 5/16 砍
  // BL-CATFISH-WIKI-MODE P3.3 (6/4): 知识体系 tab — 跟其它 tab 纯文字对齐, 无 emoji
  // 6/9 林舟: 知识体系 ↔ 仪表盘 互换. 知识体系日常翻看比仪表盘多, 放中段.
  //          仪表盘 (本地服务 / 配额 / 隐私 / 技能) 是配置看不勤, 放最右当"设置".
  { id: "wiki", label: "资料库", icon: BookOpenText },
  // 10/3 林舟: 最后一项叫「设置」不叫「仪表盘」—— 里面就是本地服务 / 搜索范围 / 配额 / 隐私 /
  //   账号安全 / 技能这些配置。tab id 仍是 dashboard (路由、事件、测试都认这个名字)。
  { id: "dashboard", label: "设置", icon: GearSix },
];

export default function TabBar() {
  const activeTab = useUIStore((s) => s.activeTab);
  const setActiveTab = useUIStore((s) => s.setActiveTab);
  const collapsed = useUIStore((s) => s.railCollapsed);
  const toggleRail = useUIStore((s) => s.toggleRail);
  const agentName = useAgentStore((s) => s.name);
  // 订阅即开始轮询邮筒 + P49 探针 —— 导航常驻, 所以员工不进「协同」页也能看到红点。
  // 10/17: 收到还没填的表也算 (formsStore 订阅即轮询填表邮筒)。
  // 11/4: 同事派给我、还没交回的任务也算 (colleagueTasksStore 订阅即轮询任务邮筒)。
  const collabPending = pendingCount(useRoomLink()) + pendingFormCount(useForms()) + pendingTaskCount(useColleagueTasks())
    + pendingRoomCount(useColleagueRooms()) + pendingReviseCount(useColleagueRooms());
  // 9/12: 后台任务做完/没做成、员工还没看 —— 桌宠删了, 信号改挂在「工作台」项上。
  const taskUnseen = unseenCount(useTaskDone());
  // 10/17: 工作流停在对外步骤前等确认的, 也算进 Dock 角标 (员工不在鲶鱼里也知道有事)
  const workflowWaiting = useWorkflowPending().length;
  // 11/07: 提醒条只在工作台显示; 人在别的页面时不切过去, 只在「工作台」上点个小圆点
  const reminderWaiting = useVisibleReminders().length > 0;
  // 12/05: 装的共享内容 (技能 / 专家包 / 部门知识页) 有新版 / 被撤回, 员工还没在早安点「知道了」 → 「早安」上点个小圆点
  const sharedWaiting = useSharedCheckDot();

  // 员工在工作台 tab 且窗口有焦点 = 看到了。窗口重新获焦时也再判一次
  // (Cmd+Tab 回来的那一下, activeTab 没变但人回来了)。
  useEffect(() => {
    if (activeTab !== "chat" || taskUnseen === 0) return;
    const check = () => {
      if (document.hasFocus()) markSeen();
    };
    check();
    window.addEventListener("focus", check);
    return () => window.removeEventListener("focus", check);
  }, [activeTab, taskUnseen]);

  // Dock 角标 = 等我点头的 + 没看的任务结果。员工不在 Companion 里也知道有事。
  useEffect(() => {
    if (!isTauriRuntime()) return;
    const n = collabPending + taskUnseen + workflowWaiting;
    void getCurrentWindow().setBadgeCount(n > 0 ? n : undefined).catch(() => {});
  }, [collabPending, taskUnseen, workflowWaiting]);

  return (
    <nav className="app-rail" aria-label="主导航" data-collapsed={collapsed || undefined}>
      <div className="app-rail__brand" title="鲶鱼 Companion">
        <img src="/catfish-logo.svg" alt="" />
      </div>

      <div className="app-rail__nav">
        {TABS.map((t) => {
          const active = activeTab === t.id;
          const IconComponent = t.icon;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className="app-rail__item"
              data-active={active || undefined}
              aria-current={active ? "page" : undefined}
              // 收起时只剩图标: 名字放 tooltip 和读屏
              title={collapsed ? t.label : undefined}
              aria-label={collapsed ? t.label : undefined}
            >
              <IconComponent size={21} weight={active ? "fill" : "regular"} aria-hidden="true" />
              <span className="app-rail__label">{t.label}</span>
              {t.id === "collab" && collabPending > 0 && (
                <span className="app-rail__badge" aria-label={`${collabPending} 条等你点头`}>
                  {collabPending > 9 ? "9+" : collabPending}
                </span>
              )}
              {t.id === "chat" && taskUnseen > 0 && (
                <span className="app-rail__badge" aria-label={`${taskUnseen} 个任务有结果了`}>
                  {taskUnseen > 9 ? "9+" : taskUnseen}
                </span>
              )}
              {/* 已经有数字角标就不再叠一个点 */}
              {t.id === "chat" && !active && reminderWaiting && taskUnseen === 0 && (
                <span className="app-rail__dot" role="img" aria-label="工作台有提醒" />
              )}
              {t.id === "briefing" && !active && sharedWaiting && (
                <span className="app-rail__dot" role="img" aria-label="装的技能 / 专家 / 知识页有更新" />
              )}
            </button>
          );
        })}
      </div>

      <div className="app-rail__footer">
        <button
          type="button"
          className="app-rail__item app-rail__toggle"
          onClick={toggleRail}
          title={collapsed ? "展开侧栏" : "收起侧栏, 只留图标"}
          aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
          aria-expanded={!collapsed}
        >
          {collapsed ? <CaretDoubleRight size={16} aria-hidden="true" /> : <CaretDoubleLeft size={16} aria-hidden="true" />}
          <span className="app-rail__label">收起</span>
        </button>
        <div className="app-rail__identity" title={`当前数字副手：${agentName}`}>
          <img src="/catfish-avatar.svg" alt="" />
          <span>{agentName}</span>
        </div>
      </div>
    </nav>
  );
}
