/** 与 Rust commands::identity::IdentityInfo 对齐 */

export interface IdentityInfo {
  systemUser: string;
  soulSource: string;
  soulTarget?: string;
  skin: string;
  defaultModel?: string;
  activeSessionId?: string;
  activeSessionModel?: string;
}

/** 与 Rust commands::skills::* 对齐 */

export interface SkillEntry {
  name: string;
  description: string;
  version?: string;
  /** 6/2 BL-SKILLS-PUBLISH-WIRE: 真 skill 目录绝对路径. MySkillsCard 共享按钮
   * 直接传给 catfish_skill_publish(skill_path=...). Rust serde camelCase 单字段不变. */
  path: string;
  /** E7.P1 (6/6): true = 团队审定 (catfish 仓库 skills/), 不能删, UI 加锁标.
   *  false = 员工自录 (~/.catfish/skills/) 或自装 (~/.hermes/, ~/.claude/), 可删
   *  (E7 phase 2 接卸载按钮). */
  isProtected: boolean;
  /** 10/19: 给人看的中文名 / 一句话说明 (Rust skill_names.rs, 跟 tool-bridge 同一套规则) */
  title: string;
  summary: string;
  /** 12/09: 从哪来 —— team / department / installed / bundled / bundled_old / hub / learned / other
   *  (Rust commands/skills_origin.rs; 只有全部技能列表填) */
  origin?: string;
  /** 12/09: 没被停用 (hermes config.yaml skills.disabled) */
  enabled?: boolean;
}

export interface SkillNamespace {
  namespace: string;
  skills: SkillEntry[];
}

export interface McpServerEntry {
  name: string;
  command: string;
  args: string[];
  /** 10/31: 远程 MCP 的网址 (本机程序为 null) */
  url?: string | null;
  /** 10/31: 要网页登录授权 (OAuth) */
  oauth?: boolean;
  /** E7.P1 (6/6): catfish-* 前缀 MCP = 主链路核心 (catfish-tools), 不能删. */
  isProtected: boolean;
}
