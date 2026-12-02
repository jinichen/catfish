/** 客户专属 SOUL 跟中央走 (10/31; 12/02 内容也由中央下发)。
 *
 * 原来客户端没设 env 就默认某一家客户, 每家客户的员工都加载了那家的内网约定; 后来客户专属 SOUL
 * 还编进安装包。现在每套部署在中央 .env 写 CATFISH_CUSTOMER, 通过 /api/me 的 customer 告诉
 * Companion; 内容由中央 GET /v1/edge/customer-soul 下发, Companion 写到 ~/.hermes/SOUL_<客户>.md。
 */
import { config } from "./env";
import { fetchMe, fetchWithAuth } from "./me";
import { identitySetCustomer } from "./tauri_compliance";

export interface CustomerSoul {
  customer: string;
  content: string;
}

/** 取中央下发的客户专属 SOUL。老中央没这个接口 (404) 返回 null —— 本机原样, 不写也不删。 */
export async function fetchCustomerSoul(): Promise<CustomerSoul | null> {
  const resp = await fetchWithAuth(`${config.gatewayUrl}/v1/edge/customer-soul`);
  if (resp.status === 404) return null;
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const body = (await resp.json()) as Partial<CustomerSoul>;
  return {
    customer: typeof body.customer === "string" ? body.customer : "",
    content: typeof body.content === "string" ? body.content : "",
  };
}

/** 取一次中央的 customer + 客户 SOUL 并同步给 Rust 端。中央太老 (没 customer 字段) 就不动, 保持本机原样。 */
export async function syncCustomerFromCentral(
  deps: {
    fetchMe: typeof fetchMe;
    fetchSoul: typeof fetchCustomerSoul;
    setCustomer: typeof identitySetCustomer;
  } = {
    fetchMe,
    fetchSoul: fetchCustomerSoul,
    setCustomer: identitySetCustomer,
  },
): Promise<boolean> {
  const me = await deps.fetchMe();
  if (typeof me.customer !== "string") return false;
  if (!me.customer.trim()) return deps.setCustomer(me.customer, null);
  let soul: string | null = null;
  try {
    const got = await deps.fetchSoul();
    // 两个接口说的不是同一家客户 (中央刚改配置) 就先不写内容, 下次再对
    if (got && got.customer.trim().toLowerCase() === me.customer.trim().toLowerCase()) soul = got.content;
  } catch (e) {
    console.warn("[customer] 从中央取客户 SOUL 失败 (先只同步客户名, 下次再试):", e);
  }
  return deps.setCustomer(me.customer, soul);
}

/** 启动后过一会儿同步一次 (等登录 / 网络就绪), 之后每 6 小时再看一眼。返回停止函数。 */
export function startCustomerSync(): () => void {
  const tick = () => {
    syncCustomerFromCentral().catch((e) => console.warn("[customer] 从中央取客户名失败 (下次再试):", e));
  };
  const first = setTimeout(tick, 20_000);
  const timer = setInterval(tick, 6 * 3600_000);
  return () => {
    clearTimeout(first);
    clearInterval(timer);
  };
}
