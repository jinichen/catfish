/**
 * 写新邮件时选「发件人」(12/09 林舟: 「对于多邮箱, 应该能够让我选用哪个邮箱发送」)。
 *
 * 原来新邮件固定用「默认账号」, 员工没法换; 默认账号是 IMAP 直连的邮箱时还会落到
 * Apple Mail 去起草, Mail.app 里没这个账号就发不出去 (后端那半见 email-agent cli_action
 * `_adapter_for_account`)。回复 / 转发 / 改草稿不出这一栏 —— 那些要落回原邮件所在的账号。
 */
import type { EmailAccountItem } from "../../../lib/tauri";

const LAST_FROM_KEY = "catfish.email.lastFrom";

const CLIENT_LABEL: Record<string, string> = {
  apple_mail: "邮件 App",
  imap: "直连",
  outlook_win: "Outlook",
  foxmail_mac: "Foxmail",
};

/** 能写新邮件的账号 (can_draft=false 的来源起草不了), 同一地址只留一个。 */
export function sendableAccounts(accounts: EmailAccountItem[] | undefined): EmailAccountItem[] {
  const seen = new Set<string>();
  const out: EmailAccountItem[] = [];
  for (const a of accounts ?? []) {
    const key = (a.address || "").trim().toLowerCase();
    if (!key || a.can_draft === false || seen.has(key)) continue;
    seen.add(key);
    out.push(a);
  }
  return out;
}

function storedLastFrom(): string {
  try {
    return localStorage.getItem(LAST_FROM_KEY) || "";
  } catch {
    return "";
  }
}

/** 默认发件人: 上次用过的 → 上层给的默认账号 → 标了默认的 → 第一个。 */
export function pickFromAccount(choices: EmailAccountItem[], preferred?: string): string | undefined {
  const has = (addr?: string) =>
    !!addr && choices.some((a) => a.address.toLowerCase() === addr.toLowerCase());
  const last = storedLastFrom();
  if (has(last)) return last;
  if (has(preferred)) return preferred;
  return choices.find((a) => a.is_default)?.address || choices[0]?.address;
}

export function rememberFromAccount(address: string | undefined): void {
  if (!address) return;
  try {
    localStorage.setItem(LAST_FROM_KEY, address);
  } catch {
    /* 记不住就下次再选 */
  }
}

export default function FromAccountSelect({
  choices,
  value,
  onChange,
  disabled,
}: {
  choices: EmailAccountItem[];
  value: string | undefined;
  onChange: (address: string) => void;
  disabled?: boolean;
}) {
  return (
    <label style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
      <span style={{ width: 50, color: "var(--catfish-text-muted)", flex: "0 0 auto" }}>发件人</span>
      <select
        aria-label="发件人"
        value={value ?? ""}
        disabled={disabled || choices.length < 2}
        onChange={(e) => onChange(e.target.value)}
        style={{
          flex: 1,
          background: "var(--catfish-bg-elevated)",
          color: "var(--catfish-text)",
          border: "1px solid var(--catfish-border)",
          borderRadius: 4,
          padding: "6px 10px",
          fontSize: 13,
          fontFamily: "inherit",
        }}
      >
        {choices.map((a) => (
          <option key={a.address} value={a.address}>
            {a.address}
            {a.client && CLIENT_LABEL[a.client] ? ` · ${CLIENT_LABEL[a.client]}` : ""}
          </option>
        ))}
      </select>
    </label>
  );
}
