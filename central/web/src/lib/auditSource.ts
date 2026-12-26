// 10/22: 配额日志「来源」列 —— 网关审计里的 X-Catfish-Source 翻成管理员看得懂的话。
//
// 原来这一页只有「员工」列, 后台任务一律显示成 client:hermes-cli (hermes 的服务账号),
// 管理员看到一串失败不知道是什么在跑 (10/22 那串 504 其实是员工机的记忆蒸馏)。
// 名字由各调用方写死 (Companion / hermes 插件 / tool-bridge), 这里只管翻译;
// 不认识的原样显示, 不猜。

const LABELS: Record<string, string> = {
  // 11/17 小鲶出图 / 出视频 (hermes 插件 media_gen.py)
  "plugin:media-image": "出图 / 改图",
  "plugin:media-video": "出视频",
  "companion-chat": "对话",
  "companion-advisor": "早安 · 智能参谋",
  "companion-advisor-transform": "早安 · 智能参谋",
  "companion-briefing-card": "早安 · 卡片",
  "companion-profile": "后台 · 画像识别",
  "companion-email-scheduler": "后台 · 邮件分类",
  "companion-phishing-scan": "后台 · 钓鱼扫描",
  "companion-email-draft": "邮件拟稿",
  "companion-wiki-suggest": "知识库 · 关联建议",
  "plugin:memory-distill": "后台 · 记忆蒸馏",
  "plugin:memory-summarize": "后台 · 对话摘要",
  "plugin:memory-classify": "后台 · 记忆分类",
  "plugin:skill-eval": "后台 · 技能验证题",
  "plugin:memory-wiki-analysis": "后台 · 知识库整理",
  "plugin:memory-wiki-generation": "后台 · 知识库整理",
  "plugin:memory-wiki-merge": "后台 · 知识库整理",
  "plugin:toolbridge-meeting": "会议 · 纪要 / 让小鲶改",
  // 11/18: 跟 Companion 本机数据外发记录 (egress_log.py / egressRule.ts) 同一套叫法; 原来这些没登记, 显示一串 plugin:toolbridge-…
  "plugin:toolbridge-meeting-live": "会议 · 会中问小鲶 / 提示",
  "plugin:toolbridge-learning": "学习 · 摸底 / 讲解",
  "plugin:toolbridge-learning-practice": "学习 · 练习",
  "plugin:toolbridge-learning-cards": "学习 · 做复习卡",
  "plugin:toolbridge-learning-graph": "学习 · 沉淀要点",
  "plugin:toolbridge-learning-drill": "学习 · 答辩陪练",
  "plugin:toolbridge-learning-lang": "学习 · 外语",
  "plugin:toolbridge-card": "对话 · 卡片",
  "plugin:toolbridge-room-revise": "一起改文档 · 合并建议",
  "plugin:toolbridge-style-samples": "文书风格 · 总结范文",
  "plugin:toolbridge-task-check": "派任务 · 核对结果",
  "plugin:toolbridge-expert-builder": "专家 · 一句话搭专家",
  "plugin:memory-wiki-ground": "后台 · 知识卡核对",
  "plugin:memory-wiki": "后台 · 知识卡整理",
  "plugin:memory-reconcile": "后台 · 记忆整理",
  "plugin:memory-recall-embed": "后台 · 记忆检索",
  "companion-wiki-relation-suggest": "知识库 · 关系类型建议",
  // 11/06: tool-bridge 直接调网关的这几处原来不带来源, 配额日志一串「未标来源」(当天那几条是整理记忆)
  "plugin:toolbridge-room-assist": "群聊 · 小鲶总结 / 起草",
  "plugin:toolbridge-memory-compact": "记忆 · 整理记忆",
  "plugin:toolbridge-memory-compact-auto": "记忆 · 快满了自动准备整理建议",
  "plugin:toolbridge-memory-dedupe": "记忆 · 去重判断",
  "plugin:toolbridge-expertise": "后台 · 专长提取",
  "plugin:toolbridge-browser-locate": "浏览器 · 看图找位置",
  "plugin:toolbridge-captcha": "浏览器 · 识别验证码",
  "plugin:toolbridge-workflow": "工作流 · 小鲶判断",
  "plugin:toolbridge-wiki-props": "知识库 · 整理属性",
  "plugin:toolbridge-wiki-progress": "知识库 · 找出进度过时的页",
  "plugin:catfish-xcatfish-user": "后台 · 界面翻译",
  // 10/30: 网关自己调自己写主动搭话的开场白 (Companion 回到窗口 / 久没说话 / 待办快到期时触发)
  "gateway-proactive-starter": "后台 · 主动搭话",
  "gateway-proactive-contextual": "后台 · 主动搭话",
};

// hermes 自己发起、没有外部请求带来源时, 鲶鱼插件按 hermes 的 platform 标 `hermes:<platform>`
const HERMES_PLATFORMS: Record<string, string> = {
  cron: "后台 · 定时任务",
  curator: "后台 · 技能整理",
  subagent: "子任务",
  api_server: "对话",
  webui: "对话",
  tui: "对话 (命令行)",
  cli: "对话 (命令行)",
  weixin: "微信",
  wechat: "微信",
};

// 10/25: hermes 自己的辅助调用 (看图 / 上下文压缩 / 起标题 …), 鲶鱼插件标 `hermes:aux:<task>`。
// 原来不带来源, 员工账号下显示成「未标来源」(10/24 那串输入小、输出大的就是看图和压缩)。
const HERMES_AUX: Record<string, string> = {
  compression: "对话 · 上下文压缩",
  vision: "对话 · 看图",
  title_generation: "对话 · 起标题",
  approval: "对话 · 审批判断",
  background_review: "后台 · 技能 / 记忆复盘",
  mcp: "MCP 工具",
  moa_reference: "对话 · 多模型参考",
  moa_aggregator: "对话 · 多模型汇总",
};

/** 审计一行的来源说明。`user` 用来区分没标来源的服务账号调用 (client:xxx) 和员工自己的。 */
export function auditSourceLabel(source: string | undefined, user: string): string {
  const s = (source ?? "").trim();
  if (s) {
    if (LABELS[s]) return LABELS[s];
    if (s.startsWith("hermes:")) {
      const p = s.slice("hermes:".length);
      if (p === "aux") return "hermes 辅助";
      if (p.startsWith("aux:")) {
        const task = p.slice("aux:".length);
        return HERMES_AUX[task] ?? `hermes 辅助 · ${task}`;
      }
      return HERMES_PLATFORMS[p] ?? `hermes · ${p}`;
    }
    // 11/18: 还没登记的新来源别原样甩一串英文 —— 按前缀给个大类, 原文在鼠标悬停里
    if (s.startsWith("plugin:toolbridge-")) return `小鲶后台 · ${s.slice("plugin:toolbridge-".length)}`;
    if (s.startsWith("plugin:memory-")) return `后台 · 记忆 (${s.slice("plugin:memory-".length)})`;
    if (s.startsWith("companion-")) return `Companion · ${s.slice("companion-".length)}`;
    return s;
  }
  // 10/30 之前网关自己调自己 (身份 internal:gateway-loopback) 不带来源。查过只有主动搭话一处这么调
  // (那天在网关里抓到的提示词就是 proactive.py 的开场白模板), 老记录按它显示
  if (user === "internal:gateway-loopback") return "后台 · 主动搭话";
  // 没标来源: 服务账号 = hermes 内部辅助调用 (会话标题 / 上下文压缩等, 不经过插件打标)
  if (user.startsWith("client:")) return "后台 · hermes 辅助";
  // 员工账号没标来源: 10/22 之前 hermes 主对话 / 微信 / 定时任务都不带来源; 10/25 之前 hermes 的看图 /
  // 上下文压缩 / 起标题也不带 (1.1.72 起标 hermes:aux:<task>)。老记录分不出是哪个
  return "未标来源";
}
