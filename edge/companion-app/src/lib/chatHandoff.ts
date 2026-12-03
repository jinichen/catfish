/**
 * 别的页面把一件事交给小鲶 (邮件「让小鲶处理」、提醒条主按钮) 时, 工作台下一步做什么 (12/03)。
 *
 * 12/03 林舟: 工作台里有任务在跑时, 在邮件里点「让小鲶处理」要等那个任务跑完才开始 ——
 * 邮件交接卡在 isStreaming 上等。交接本来就要开新对话 (reset), 而 reset 不打断老的流
 * (它在后台跑完、照常落库), 所以不用等: 先 reset, 重渲染后 isStreaming 清掉、拿到新的 send 再发。
 * 提醒条一直是这么做的, 两条路现在共用这个判断。
 */
export type HandoffStep = "wait" | "new-chat-first" | "send";

export function handoffStep(opts: {
  pendingRequestId: string | null | undefined;
  sentRequestId: string | null;
  hasModel: boolean;
  isStreaming: boolean;
}): HandoffStep {
  const { pendingRequestId, sentRequestId, hasModel, isStreaming } = opts;
  if (!pendingRequestId || !hasModel) return "wait";
  if (sentRequestId === pendingRequestId) return "wait"; // 已经发过这一条
  if (isStreaming) return "new-chat-first"; // 不等当前对话跑完
  return "send";
}
