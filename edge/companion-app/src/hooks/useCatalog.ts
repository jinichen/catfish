/** 拉 gateway /v1/catalog —— 可用模型列表 (模型选择、对话页、仪表盘共用)。
 *
 * 12/29: 整个 Companion 只有一个轮询。原来每个用到的组件各自每 15 秒拉一次, 对话页一开就是两份,
 * 几百人同时在线时中央端大半请求都是它。现在共用一份、一分钟一次; 要新的时候不等:
 * 打开模型选择 / 换模型 (catfish:catalog-refresh 事件) 和切回窗口时马上拉。
 * 拉失败时 15 秒一试, 中央恢复了能很快看到。
 */

import { useSyncExternalStore } from "react";
import { fetchCatalog } from "../lib/tauri";
import type { CatalogResponse } from "../types/catalog";

export const CATALOG_POLL_MS = 60_000;
export const CATALOG_RETRY_MS = 15_000;

interface CatalogState {
  catalog: CatalogResponse | null;
  error: string | null;
}

let state: CatalogState = { catalog: null, error: null };
const listeners = new Set<() => void>();
let timer: ReturnType<typeof setTimeout> | null = null;
let inflight: Promise<void> | null = null;
let fetchedAt = 0;

/** 上下浮动一成: 早上大家同时开机, 别让所有电脑在同一秒来问 */
const jitter = (ms: number) => ms * (0.9 + Math.random() * 0.2);

function schedule(ms: number) {
  if (timer) clearTimeout(timer);
  timer = listeners.size ? setTimeout(() => void refreshCatalog(), jitter(ms)) : null;
}

export function refreshCatalog(): Promise<void> {
  if (inflight) return inflight;
  inflight = (async () => {
    let failed = false;
    try {
      const catalog = await fetchCatalog();
      // Rust 那边中央连不上时照样返回 (带本机模型), 原因放在 gateway_error
      failed = !!(catalog as { gateway_error?: unknown } | null)?.gateway_error;
      state = { catalog, error: null };
    } catch (e) {
      failed = true;
      state = { ...state, error: String(e) };
    }
    fetchedAt = Date.now();
    inflight = null;
    for (const l of listeners) l();
    schedule(failed ? CATALOG_RETRY_MS : CATALOG_POLL_MS);
  })();
  return inflight;
}

const onRefresh = () => void refreshCatalog();
const onFocus = () => {
  if (Date.now() - fetchedAt >= CATALOG_RETRY_MS) void refreshCatalog();
};

function subscribe(cb: () => void): () => void {
  listeners.add(cb);
  if (listeners.size === 1) {
    window.addEventListener("catfish:catalog-refresh", onRefresh);
    window.addEventListener("focus", onFocus);
    void refreshCatalog();
  }
  return () => {
    listeners.delete(cb);
    if (listeners.size > 0) return;
    window.removeEventListener("catfish:catalog-refresh", onRefresh);
    window.removeEventListener("focus", onFocus);
    if (timer) clearTimeout(timer);
    timer = null;
  };
}

const getSnapshot = (): CatalogState => state;

export function useCatalog(): CatalogState {
  return useSyncExternalStore(subscribe, getSnapshot);
}

/** 测试用 */
export function _resetCatalog(): void {
  if (timer) clearTimeout(timer);
  timer = null;
  inflight = null;
  fetchedAt = 0;
  listeners.clear();
  state = { catalog: null, error: null };
}
