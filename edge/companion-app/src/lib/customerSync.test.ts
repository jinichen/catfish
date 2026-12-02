import { afterEach, describe, expect, it, vi } from "vitest";

const { fetchWithAuth } = vi.hoisted(() => ({ fetchWithAuth: vi.fn() }));
vi.mock("./me", async (orig) => ({ ...(await orig<typeof import("./me")>()), fetchWithAuth }));

import { fetchCustomerSoul, syncCustomerFromCentral } from "./customerSync";
import type { MeInfo } from "./me";

const me = (extra: Partial<MeInfo>): MeInfo => ({
  email: "a@x.cn",
  department: "d",
  role: "employee",
  managed_departments: [],
  auth_method: "oidc",
  ...extra,
});

afterEach(() => fetchWithAuth.mockReset());

describe("syncCustomerFromCentral", () => {
  it("中央给了客户名就连同下发的 SOUL 一起同步; 空客户名不取 SOUL; 老中央没这个字段就不动", async () => {
    const setCustomer = vi.fn(async () => true);
    const fetchSoul = vi.fn(async () => ({ customer: "acme", content: "# 示例科技约定" }));
    await syncCustomerFromCentral({ fetchMe: async () => me({ customer: "acme" }), fetchSoul, setCustomer });
    expect(setCustomer).toHaveBeenLastCalledWith("acme", "# 示例科技约定");
    fetchSoul.mockClear();
    await syncCustomerFromCentral({ fetchMe: async () => me({ customer: "" }), fetchSoul, setCustomer });
    expect(setCustomer).toHaveBeenLastCalledWith("", null);
    expect(fetchSoul).not.toHaveBeenCalled();
    setCustomer.mockClear();
    expect(await syncCustomerFromCentral({ fetchMe: async () => me({}), fetchSoul, setCustomer })).toBe(false);
    expect(setCustomer).not.toHaveBeenCalled();
  });

  it("取 SOUL 失败 / 老中央没接口 / 两边客户名对不上 → 只同步客户名, 内容传 null (本机文件不动)", async () => {
    const setCustomer = vi.fn(async () => true);
    const fetchMe = async () => me({ customer: "acme" });
    await syncCustomerFromCentral({ fetchMe, fetchSoul: async () => { throw new Error("HTTP 500"); }, setCustomer });
    expect(setCustomer).toHaveBeenLastCalledWith("acme", null);
    await syncCustomerFromCentral({ fetchMe, fetchSoul: async () => null, setCustomer });
    expect(setCustomer).toHaveBeenLastCalledWith("acme", null);
    await syncCustomerFromCentral({ fetchMe, fetchSoul: async () => ({ customer: "byd", content: "x" }), setCustomer });
    expect(setCustomer).toHaveBeenLastCalledWith("acme", null);
  });
});

describe("fetchCustomerSoul", () => {
  it("调中央 /v1/edge/customer-soul; 404 = 老中央返回 null; 字段缺省补空串", async () => {
    fetchWithAuth.mockResolvedValueOnce(new Response(JSON.stringify({ customer: "acme", content: "c" })));
    expect(await fetchCustomerSoul()).toEqual({ customer: "acme", content: "c" });
    expect(String(fetchWithAuth.mock.calls[0][0])).toMatch(/\/v1\/edge\/customer-soul$/);
    fetchWithAuth.mockResolvedValueOnce(new Response("", { status: 404 }));
    expect(await fetchCustomerSoul()).toBeNull();
    fetchWithAuth.mockResolvedValueOnce(new Response(JSON.stringify({})));
    expect(await fetchCustomerSoul()).toEqual({ customer: "", content: "" });
    fetchWithAuth.mockResolvedValueOnce(new Response("", { status: 500 }));
    await expect(fetchCustomerSoul()).rejects.toThrow("HTTP 500");
  });
});
