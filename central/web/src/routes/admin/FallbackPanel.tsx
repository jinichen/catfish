/** 模型列表页上的失败切换 (12/31): 最上面的总开关, 最下面的切换记录。 */
import { useCallback, useEffect, useState } from "react";

import { BTN, DataTable, Section } from "../../components/DataTable";
import { modelConfigApi, type ModelConfig, type ModelSwitchRow } from "../../lib/model_config";
import { BOX } from "./modelConfigShared";

export function FallbackSwitch({ on, editable, models, onChanged, onError }: {
  on: boolean;
  editable: boolean;
  models: ModelConfig[];
  onChanged: () => Promise<void>;
  onError: (msg: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const configured = models.filter((m) => m.fallback?.chain?.length).length;

  async function toggle(next: boolean) {
    setBusy(true);
    try {
      await modelConfigApi.setFallback(next);
      await onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ ...BOX, fontSize: 12, lineHeight: 1.6 }}>
      <label style={{ display: "flex", gap: 6, alignItems: "center", fontWeight: 600 }}>
        <input type="checkbox" checked={on} disabled={!editable || busy} onChange={(e) => void toggle(e.target.checked)} />
        失败切换
      </label>
      <div style={{ color: "var(--text-muted)" }}>
        {on
          ? configured
            ? `已打开。${configured} 个模型配了备用，出错时会换备用模型回答，并在回答下面告诉员工。`
            : "已打开，但还没有模型配备用，所以不会切换。编辑一个模型，在「失败切换」里添加。"
          : "现在是关的：模型出错时直接告诉员工，由员工自己换模型。打开后，配了备用模型的会自动换。"}
      </div>
    </div>
  );
}

const two = (n: number) => String(n).padStart(2, "0");
const when = (ts: number) => {
  const d = new Date(ts * 1000);
  return `${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
};

export function FallbackRecords({ models }: { models: ModelConfig[] }) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<ModelSwitchRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const shown = (name: string) => models.find((m) => m.name === name)?.display_name ?? name;

  const load = useCallback(async () => {
    try {
      setErr(null);
      setRows((await modelConfigApi.switches()).switches);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => { if (open) void load(); }, [open, load]);

  const result = (r: ModelSwitchRow) => (r.to_model ? `换成 ${shown(r.to_model)}` : "没换成，报错给员工");
  const detail = (r: ModelSwitchRow) =>
    r.steps.map((s) => `${shown(s.model)}：${s.result === "ok" ? "回答了" : s.result}`).join("\n");

  return (
    <Section
      title="切换记录"
      action={
        <span style={{ display: "flex", gap: 6 }}>
          {open ? <button style={BTN} onClick={() => void load()}>刷新</button> : null}
          <button style={BTN} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "收起" : "查看"}</button>
        </span>
      }
    >
      {open ? (
        <div style={{ maxHeight: 260, overflow: "auto" }}>
          {err ? <div style={{ padding: 8, fontSize: 12, color: "var(--status-err)" }}>{err}</div> : (
            <DataTable
              rows={rows ?? []}
              rowKey={(r, i) => `${r.ts}-${i}`}
              empty={rows ? "还没有切换过。保留最近 90 天。" : "加载中…"}
              columns={[
                { header: "时间", width: 120, nowrap: true, cell: (r) => when(r.ts) },
                { header: "员工", width: "18%", truncate: true, cell: (r) => <span title={r.user}>{r.user}</span> },
                { header: "出错的模型", width: "22%", truncate: true, cell: (r) => <span title={r.from_model}>{shown(r.from_model)}</span> },
                { header: "原因", width: 110, cell: (r) => r.reason_label },
                { header: "结果", truncate: true, cell: (r) => <span title={detail(r)}>{result(r)}</span> },
              ]}
            />
          )}
        </div>
      ) : null}
    </Section>
  );
}
