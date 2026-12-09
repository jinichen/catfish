/**
 * 12/09: 写邮件时把文件直接拖进来当附件 (林舟「应该支持附件拖拽进去才合理」)。
 *
 * 网页拖放拿不到本机路径 (窗口关了系统级拖放, 见 tauri.conf.json), 起草邮件要的是路径 ——
 * 所以每个文件按 1MB 一段传给 Rust `email_stage_dropped_part` 写进临时目录, 拿回路径后
 * 跟「添加附件」选的文件走同一条路 (mergePicked 去重、超限提醒都照旧)。
 */
import { useState, type DragEvent, type ReactNode } from "react";

import { emailStageDroppedPart, type PickedAttachment } from "../../../lib/tauri";

const PART = 1024 * 1024;

function b64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

/** 一个拖进来的文件 → 本机暂存路径。文件夹 / 读不了的抛错。 */
export async function stageDroppedFile(f: File, stage = emailStageDroppedPart): Promise<PickedAttachment> {
  let picked: PickedAttachment | null = null;
  let offset = 0;
  do {
    let chunk: ArrayBuffer;
    try {
      chunk = await f.slice(offset, offset + PART).arrayBuffer();
    } catch {
      throw new Error(`「${f.name}」读不了 (文件夹要先压缩成 zip 再拖)`);
    }
    picked = await stage(picked?.path ?? null, f.name, b64(new Uint8Array(chunk)));
    offset += PART;
  } while (offset < f.size);
  return picked;
}

const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types?.includes("Files");

export function useAttachmentDrop(onAdded: (picked: PickedAttachment[]) => void, disabled?: boolean) {
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<string | null>(null);

  const handlers = {
    onDragOver: (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault(); // 不接住的话文件路径会被当文字插进正文框
      if (!disabled) setOver(true);
    },
    onDragLeave: (e: DragEvent) => {
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
    },
    onDrop: (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setOver(false);
      const files = Array.from(e.dataTransfer.files);
      if (disabled || !files.length) return;
      void (async () => {
        setError(null);
        const done: PickedAttachment[] = [];
        try {
          for (const f of files) {
            setBusy(`正在添加「${f.name}」…`);
            done.push(await stageDroppedFile(f));
          }
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
        } finally {
          setBusy("");
          if (done.length) onAdded(done);
        }
      })();
    },
  };

  const overlay: ReactNode = (
    <>
      {over && (
        <div aria-hidden style={{ position: "absolute", inset: 8, zIndex: 5, pointerEvents: "none", borderRadius: 8,
                                  border: "2px dashed var(--catfish-cyan)", background: "var(--catfish-bg)", opacity: 0.92,
                                  display: "flex", alignItems: "center", justifyContent: "center",
                                  color: "var(--catfish-text)", fontSize: 14 }}>
          松开鼠标, 添加为附件
        </div>
      )}
      {(busy || error) && (
        <span role={error ? "alert" : "status"}
              style={{ fontSize: 12, color: error ? "var(--status-err)" : "var(--catfish-text-muted)" }}>
          {error || busy}
        </span>
      )}
    </>
  );

  return { handlers, overlay };
}
