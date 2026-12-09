/**
 * 设置 → 技能 →「高级」分页 (12/09)。
 *
 * 给 IT 排错看的东西原来压在「技能库」底部 (林舟「感觉很乱」): 73 个停用技能的「启用」按钮墙、
 * 小鲶自带的全部技能 (按分类)、连接的工具服务 (MCP)、装 URL / zip / 接入 MCP。挪到这里, 技能库只留员工看的。
 */
import { muted } from "../Collab/formsUi";
import { cardStyle } from "../Collab/roomLinkUi";
import DisabledSkillsPanel from "./DisabledSkillsPanel";
import SkillsMcpCard from "./SkillsMcpCard";

export default function SkillsAdvancedCard() {
  return (
    <div style={{ ...cardStyle, height: "auto" }}>
      <div style={{ ...muted, fontSize: 12 }}>
        给 IT 排错用: 停用 / 启用小鲶自带的技能, 看本机装了哪些技能和工具服务, 手动安装。平时不用来这里。
      </div>
      <DisabledSkillsPanel />
      <SkillsMcpCard />
    </div>
  );
}
