/** 12/10: Mac 毛玻璃只在 Mac 的 Companion 窗口里开; Mac 的窗口配置跟主配置除了透明 / 效果两项完全一样。 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { shouldUseVibrancy } from "./macVibrancy";

const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)";
const WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36 Edg/131";

describe("Mac 毛玻璃", () => {
  it("只有 Mac + Tauri 窗口里才开", () => {
    expect(shouldUseVibrancy(MAC, true)).toBe(true);
    expect(shouldUseVibrancy(MAC, false)).toBe(false); // 浏览器里调试: 窗口不透明, 开了只会一片白
    expect(shouldUseVibrancy(WIN, true)).toBe(false);
  });

  it("tauri.macos.conf.json 的窗口 = 主配置的窗口 + 透明 + sidebar 效果 (平台配置整个替换窗口数组, 别漂)", () => {
    const dir = resolve(__dirname, "../../src-tauri");
    const main = JSON.parse(readFileSync(resolve(dir, "tauri.conf.json"), "utf8"));
    const mac = JSON.parse(readFileSync(resolve(dir, "tauri.macos.conf.json"), "utf8"));
    const { transparent, windowEffects, ...rest } = mac.app.windows[0];
    expect(rest).toEqual(main.app.windows[0]);
    expect(transparent).toBe(true);
    expect(windowEffects.effects).toEqual(["sidebar"]);
    expect(main.app.macOSPrivateApi).toBe(true); // 窗口透明要这个 (Cargo.toml 的 macos-private-api 特性配套)
    expect(main.app.windows[0].transparent).toBeUndefined(); // Windows 不透明
  });
});
