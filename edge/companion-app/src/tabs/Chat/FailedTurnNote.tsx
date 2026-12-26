/** 对话里「这一轮没做完」那一条 (lib/failedTurn.ts)。不是小鲶的回答, 所以没有头像、赞踩和存知识库。 */
import { WarningCircle } from "@phosphor-icons/react";
import type { FailedTurn } from "../../lib/failedTurn";

export default function FailedTurnNote({ turn }: { turn: FailedTurn }) {
  return (
    <div className="failed-turn" role="note">
      <WarningCircle size={18} aria-hidden="true" />
      <div>
        <strong>{turn.title}</strong>
        {turn.reason && <p>{turn.reason}</p>}
        <p>{turn.advice}</p>
      </div>
    </div>
  );
}
