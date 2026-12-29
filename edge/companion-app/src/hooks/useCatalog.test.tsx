// @vitest-environment jsdom
/** 12/29 模型列表全局只轮询一份: 几个组件同时用也只拉一次, 事件 / 切回窗口马上拉, 失败时重试快。 */
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const fetchCatalog = vi.fn();
vi.mock("../lib/tauri", () => ({ fetchCatalog: () => fetchCatalog() }));

import { _resetCatalog, CATALOG_POLL_MS, CATALOG_RETRY_MS, useCatalog } from "./useCatalog";

function Show() {
  const { catalog, error } = useCatalog();
  return <p>{error ?? catalog?.models.length ?? "空"}</p>;
}

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0.5); // 浮动 = 0
  fetchCatalog.mockReset().mockResolvedValue({ models: [{ id: "a" }] });
  _resetCatalog();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("三个组件一起用, 一分钟只拉一次, 都看得到结果", async () => {
  const { container } = render(<><Show /><Show /><Show /></>);
  await pass(0);
  expect(fetchCatalog).toHaveBeenCalledTimes(1);
  expect(container.textContent).toBe("111");
  await pass(CATALOG_POLL_MS - 1);
  expect(fetchCatalog).toHaveBeenCalledTimes(1);
  await pass(1);
  expect(fetchCatalog).toHaveBeenCalledTimes(2);
});

it("换模型的事件马上拉; 切回窗口隔够 15 秒才拉", async () => {
  render(<Show />);
  await pass(0);
  window.dispatchEvent(new Event("focus"));
  expect(fetchCatalog).toHaveBeenCalledTimes(1);
  window.dispatchEvent(new Event("catfish:catalog-refresh"));
  await pass(0);
  expect(fetchCatalog).toHaveBeenCalledTimes(2);
  await pass(CATALOG_RETRY_MS);
  window.dispatchEvent(new Event("focus"));
  await pass(0);
  expect(fetchCatalog).toHaveBeenCalledTimes(3);
});

it("中央连不上 (抛错 / gateway_error) 15 秒就再试", async () => {
  fetchCatalog.mockRejectedValueOnce("断了").mockResolvedValueOnce({ models: [], gateway_error: "x" });
  const { container } = render(<Show />);
  await pass(0);
  expect(container.textContent).toBe("断了");
  await pass(CATALOG_RETRY_MS);
  expect(fetchCatalog).toHaveBeenCalledTimes(2);
  await pass(CATALOG_RETRY_MS);
  expect(fetchCatalog).toHaveBeenCalledTimes(3);
  expect(container.textContent).toBe("1");
});

it("都不用了就停, 再用再起", async () => {
  const { unmount } = render(<Show />);
  await pass(0);
  unmount();
  await pass(CATALOG_POLL_MS * 5);
  expect(fetchCatalog).toHaveBeenCalledTimes(1);
  render(<Show />);
  await pass(0);
  expect(fetchCatalog).toHaveBeenCalledTimes(2);
});
