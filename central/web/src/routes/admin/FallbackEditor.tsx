/** 失败切换 (12/31 重做): 模型编辑页里的一块 —— 出错时换哪几个备用模型、哪几类原因才换。
 *
 * 规则在网关 fallback.py 文件头。这里只列网关真的会执行的东西: 原因六类、最多两个备用、
 * 内网不能切公网 —— 选不了的直接不给选, 不等保存才报错。
 * 配得对不对平时看不出来 (只在出错时才走), 所以有「测试切换」真的问一遍。
 */
import { useState } from "react";

import { BTN } from "../../components/DataTable";
import {
  backupProblem, backupWarnings, DEFAULT_REASONS, FALLBACK_REASONS, MAX_BACKUPS, modelConfigApi,
  type BackupTestResult, type FallbackReason, type ModelConfig,
} from "../../lib/model_config";
import { BOX, HINT, INPUT, LABEL } from "./modelConfigShared";

const btn = (off: boolean) => (off ? { ...BTN, opacity: 0.4, cursor: "default" } : BTN);

export function FallbackEditor({ model, all, autoFallback, onChange }: {
  model: ModelConfig;
  all: ModelConfig[];
  autoFallback: boolean;
  onChange: (m: ModelConfig) => void;
}) {
  const chain = model.fallback?.chain ?? [];
  const reasons = model.fallback?.on_errors ?? DEFAULT_REASONS;
  const [testing, setTesting] = useState(false);
  const [results, setResults] = useState<BackupTestResult[]>([]);
  const [testError, setTestError] = useState<string | null>(null);

  const set = (next: { chain?: string[]; on_errors?: FallbackReason[] }) => {
    setResults([]);
    setTestError(null);
    onChange({ ...model, fallback: { chain, on_errors: reasons, ...next } });
  };
  const swap = (i: number, j: number) => {
    const next = [...chain];
    [next[i], next[j]] = [next[j], next[i]];
    set({ chain: next });
  };
  const candidates = all.filter((m) => !chain.includes(m.name) && !backupProblem(model, m.name, all));
  const shown = (name: string) => all.find((m) => m.name === name)?.display_name ?? name;

  async function test() {
    setTesting(true);
    setResults([]);
    setTestError(null);
    try {
      setResults((await modelConfigApi.testFallback(model, chain)).results);
    } catch (e) {
      setTestError(e instanceof Error ? e.message : String(e));
    } finally {
      setTesting(false);
    }
  }

  return (
    <div style={{ marginTop: 10, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
      <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>失败切换</div>
      <div style={{ ...HINT, marginBottom: 8 }}>
        这个模型出错时，按顺序换下面的备用模型来回答，并在回答下面告诉员工。已经开始回答的不会中途换。
      </div>

      {!autoFallback ? (
        <div style={{ ...BOX, padding: 6, fontSize: 12, borderColor: "var(--status-warn)", marginBottom: 8 }}>
          总开关还没打开，下面配的暂时不会生效。到「模型」列表页最上面打开。
        </div>
      ) : null}

      <label style={LABEL}>备用模型（从上到下依次尝试，最多 {MAX_BACKUPS} 个）</label>
      {chain.length === 0 ? (
        <div style={{ ...HINT, marginBottom: 4 }}>没有加，这个模型出错时直接告诉员工。</div>
      ) : (
        <div style={{ marginBottom: 4 }}>
          {chain.map((name, i) => {
            const problem = backupProblem(model, name, all) ?? (i >= MAX_BACKUPS ? `最多 ${MAX_BACKUPS} 个` : null);
            const notes = problem ? [] : backupWarnings(model, name, all);
            const r = results.find((x) => x.model === name);
            return (
              <div key={name} style={{ padding: "3px 0", fontSize: 12 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span style={{ color: "var(--text-muted)", width: 16 }}>{i + 1}.</span>
                  <span title={name} style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {shown(name)}
                  </span>
                  <button style={btn(i === 0)} disabled={i === 0} onClick={() => swap(i - 1, i)}>上移</button>
                  <button style={btn(i === chain.length - 1)} disabled={i === chain.length - 1} onClick={() => swap(i, i + 1)}>下移</button>
                  <button style={{ ...BTN, color: "var(--status-err)" }} onClick={() => set({ chain: chain.filter((x) => x !== name) })}>
                    移除
                  </button>
                </div>
                {problem ? <Line tone="err">{problem}，保存前要移除</Line> : null}
                {notes.map((n) => <Line key={n} tone="muted">{n}</Line>)}
                {r ? (
                  <Line tone={r.ok ? "ok" : "err"}>
                    {r.ok ? `测试通过，${((r.ms ?? 0) / 1000).toFixed(1)} 秒回答` : `用不了：${r.problem}`}
                  </Line>
                ) : null}
              </div>
            );
          })}
        </div>
      )}

      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        {chain.length < MAX_BACKUPS ? (
          <select
            aria-label="添加备用模型"
            style={{ ...INPUT, width: 280 }}
            value=""
            disabled={!candidates.length}
            onChange={(e) => { if (e.target.value) set({ chain: [...chain, e.target.value] }); }}
          >
            <option value="">{candidates.length ? "添加备用模型…" : "没有可以做备用的模型"}</option>
            {candidates.map((m) => {
              const notes = backupWarnings(model, m.name, all);
              return <option key={m.name} value={m.name}>{m.display_name}{notes.length ? `（${notes.length} 条提醒）` : ""}</option>;
            })}
          </select>
        ) : null}
        {chain.length ? (
          <button style={BTN} disabled={testing} onClick={() => void test()}>{testing ? "正在测试…" : "测试切换"}</button>
        ) : null}
      </div>
      {model.tier === "private" ? <div style={HINT}>内网模型只能选内网模型做备用，对话内容不会因为出错发到公网。</div> : null}
      {testError ? <Line tone="err">{testError}</Line> : null}

      <div style={{ marginTop: 8 }}>
        <label style={LABEL}>什么情况下换</label>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 14px", fontSize: 12 }}>
          {FALLBACK_REASONS.map(({ key, label, hint }) => (
            <label key={key} title={hint} style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input
                type="checkbox"
                checked={reasons.includes(key)}
                onChange={(e) => set({
                  on_errors: FALLBACK_REASONS.map((r) => r.key).filter((k) => (k === key ? e.target.checked : reasons.includes(k))),
                })}
              />
              {label}
            </label>
          ))}
        </div>
        {reasons.includes("balance") ? (
          <div style={HINT}>勾了「余额或额度用完」：欠费时会自动换走，不会有人来报故障，记得看切换记录，别忘了充值。</div>
        ) : null}
      </div>
    </div>
  );
}

function Line({ tone, children }: { tone: "ok" | "err" | "muted"; children: React.ReactNode }) {
  const color = { ok: "var(--status-ok)", err: "var(--status-err)", muted: "var(--text-muted)" }[tone];
  return <div style={{ fontSize: 11, lineHeight: 1.5, color, paddingLeft: 22, overflowWrap: "anywhere" }}>{children}</div>;
}
