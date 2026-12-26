/** 12/26 知识库里进度过时的页 (tool-bridge wiki_progress.py 准备好的改法) —— 提醒条、知识库横条、核对弹窗共用一份。 */
import { create } from "zustand";
import { wikiProgressList, type WikiProgressItem } from "../lib/tauri_wiki_types";

interface WikiProgressState {
  items: WikiProgressItem[];
  open: boolean;
  setOpen: (open: boolean) => void;
  /** 读不到 (工具服务没起来) 就保持原样 */
  load: (auto?: boolean) => Promise<WikiProgressItem[]>;
}

export const useWikiProgressStore = create<WikiProgressState>((set, get) => ({
  items: [],
  open: false,
  setOpen: (open) => set({ open }),
  load: async (auto) => {
    try {
      const items = (await wikiProgressList(auto)).items;
      set({ items });
      return items;
    } catch (e) {
      console.warn("[wiki-progress] 读待核对的页失败:", e);
      return get().items;
    }
  },
}));
