/** 「你装的共享内容」(技能 / 专家包 / 部门知识页) 的上次检查结果 + 员工点过「知道了」的那一批 (12/05)。
 *
 * 原来只有早安页那一条 (SharedContentStrip) 读结果, 员工不打开早安就不知道有新版 / 被撤回。
 * 现在左侧导航「早安」上挂一个小红点, 跟那一条用同一份结果、同一个「知道了」:
 *   - 读的是 Rust 后台每 6 小时查完落盘的 ~/.catfish/shared_check.json (shared_check_last, 不联网);
 *     导航常驻, 所以这里每 10 分钟、窗口重新获焦时再读一次本机文件, 后台查完的新结果最晚 10 分钟上红点。
 *   - 早安那一条「现在查」/ 更新完拿到的新结果、点「知道了」都写进这里, 红点跟着变, 不用等下一次读。
 */
import { useEffect, useSyncExternalStore } from "react";

import { sharedCheckLast, type SharedCheckResult, type SharedItem } from "./tauri_shared";

const ACK_KEY = "catfish.sharedCheck.ack";
const REREAD_MS = 10 * 60 * 1000;

/** 这一批变化的指纹: 多了一条、状态变了、出了新版本号 → 指纹变, 点过的「知道了」就不算数了。 */
export function fingerprint(r: SharedCheckResult | null): string {
  if (!r) return "";
  const part = (xs: SharedItem[] | undefined, tag: string) =>
    (xs ?? []).map((x) => `${tag}:${x.kind}:${x.key}:${x.status}:${x.latest_version ?? ""}`);
  return [...part(r.updates, "u"), ...part(r.withdrawn, "w"), ...part(r.hidden, "h")].sort().join("|");
}

function readAck(): string {
  try {
    return localStorage.getItem(ACK_KEY) ?? "";
  } catch {
    return "";
  }
}

interface State {
  result: SharedCheckResult | null;
  ack: string;
}

let state: State = { result: null, ack: readAck() };
const listeners = new Set<() => void>();

function emit(next: Partial<State>) {
  state = { ...state, ...next };
  listeners.forEach((l) => l());
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function setSharedResult(result: SharedCheckResult | null) {
  emit({ result });
}

/** 点「知道了」: 收起当前这一批 (早安那一条和导航红点一起)。 */
export function ackShared(fp: string) {
  try {
    localStorage.setItem(ACK_KEY, fp);
  } catch {
    /* 存不了就只收起这一次 */
  }
  emit({ ack: fp });
}

/** 从本机文件重读上次结果 (不联网)。读不到就保持原样。 */
export async function reloadShared(): Promise<void> {
  try {
    setSharedResult(await sharedCheckLast());
  } catch {
    /* tool-bridge 还没起来等, 下一次再读 */
  }
}

export function useSharedCheck(): State {
  return useSyncExternalStore(subscribe, () => state);
}

/** 有员工还没点「知道了」的变化 → true。 */
export function hasUnackedShared(s: State): boolean {
  const fp = fingerprint(s.result);
  return fp !== "" && fp !== s.ack;
}

/** 导航用: 挂上就开始定时重读; 返回要不要亮红点。 */
export function useSharedCheckDot(): boolean {
  const s = useSharedCheck();
  useEffect(() => {
    void reloadShared();
    const t = window.setInterval(() => void reloadShared(), REREAD_MS);
    const onFocus = () => void reloadShared();
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(t);
      window.removeEventListener("focus", onFocus);
    };
  }, []);
  return hasUnackedShared(s);
}

/** 只给测试用: 重置模块状态。 */
export function __resetSharedCheckForTest() {
  state = { result: null, ack: readAck() };
  listeners.forEach((l) => l());
}
