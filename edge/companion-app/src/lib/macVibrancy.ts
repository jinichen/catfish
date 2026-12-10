/**
 * 12/10: Mac 上左栏和会话列表透出系统毛玻璃 (NSVisualEffectView sidebar 材质)。
 *
 * 窗口透明 + 系统效果只在 Mac 打开 (src-tauri/tauri.macos.conf.json); 这里给 <html> 标
 * data-vibrancy="on", styles/mac-vibrancy.css 只在这个标记下把外层背景让出来。
 * Windows、浏览器里调试都不标 —— 窗口不透明, 透明背景只会变成一块白 / 黑。
 */
export function shouldUseVibrancy(userAgent: string, inTauri: boolean): boolean {
  return inTauri && /Macintosh|Mac OS X/.test(userAgent) && !/Windows/.test(userAgent);
}

export function markVibrancy(doc: Document = document): void {
  const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  if (shouldUseVibrancy(navigator.userAgent, inTauri)) doc.documentElement.dataset.vibrancy = "on";
}
