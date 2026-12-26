/** 12/26: 知识库有几页进度过时了 → 挂到提醒条。每页的改法在知识库里看, 点同意才写。 */
import type { WikiProgressItem } from "../lib/tauri_wiki_types";
import type { Reminder } from "../lib/reminders";
import { prefEnabled, WIKI_PROGRESS_KEY } from "../lib/secretaryPrefs";
import { useRemindersStore } from "../store/reminders";
import { useWikiProgressStore } from "../store/wikiProgress";

const DAY = 24 * 3600_000;

export function progressReminder(items: WikiProgressItem[], now: number): Reminder | null {
  if (items.length === 0) return null;
  const names = items.slice(0, 3).map((i) => `「${i.title}」`).join("、");
  return {
    // 又准备了新的一页 = 新的一条; 今天关掉的不会因为重读又冒出来
    id: `wiki-progress:${Math.max(...items.map((i) => i.created_at))}`,
    kind: "wiki",
    createdAt: now,
    text: `知识库有 ${items.length} 页的进度跟你最近说的对不上`,
    meta: `${names}${items.length > 3 ? " 等" : ""}，改法准备好了，你点同意才改`,
    actionLabel: "看看",
    chatTitle: "",
    prompt: "",
    expiresAt: now + 7 * DAY,
  };
}

export async function wikiProgressTick(now = Date.now()): Promise<void> {
  const r = progressReminder(await useWikiProgressStore.getState().load(prefEnabled(WIKI_PROGRESS_KEY)), now);
  const store = useRemindersStore.getState();
  store.drop((x) => x.kind === "wiki" && x.id !== r?.id);
  if (r && prefEnabled(WIKI_PROGRESS_KEY)) store.add(r, now);
}
