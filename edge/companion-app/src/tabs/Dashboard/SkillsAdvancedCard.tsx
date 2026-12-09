/**
 * 设置 → 技能 →「高级」分页 (12/09)。
 *
 * 给 IT 排错看的东西原来压在「技能库」底部 (林舟「感觉很乱」)。挪到这里后又改了一版 (林舟「为什么有已停用
 * 还有我装的」): 本机全部技能按来源分组、每行一个开关 (SkillsOverview), 下面是工具服务 (MCP) 和手动安装
 * (SkillsMcpCard)。技能数据在这里读一次, 两张卡共用 —— 装完 zip / 卸载后两边一起刷新。
 */
import { useInstalledSkillsAndMcp } from "../../hooks/useIdentity";
import { muted } from "../Collab/formsUi";
import { cardStyle } from "../Collab/roomLinkUi";
import SkillsMcpCard from "./SkillsMcpCard";
import SkillsOverview from "./SkillsOverview";

export default function SkillsAdvancedCard() {
  const data = useInstalledSkillsAndMcp();
  return (
    <div style={{ ...cardStyle, height: "auto" }}>
      <div style={{ ...muted, fontSize: 12 }}>
        给 IT 排错用: 看本机装了哪些技能、从哪来, 打开 / 关掉 / 卸载, 接工具服务, 手动安装。平时不用来这里。
      </div>
      {data.error && <div style={{ fontSize: 12, color: "var(--status-err)" }}>读不到技能列表: {data.error}</div>}
      <SkillsOverview skills={data.error ? [] : data.skills} reload={data.reload} />
      <SkillsMcpCard data={data} />
    </div>
  );
}
