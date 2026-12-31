"""`_apply_patches` 的每个调用点，跟重构**之前**的版本语义必须一致。

# 为什么是拿 git 历史对拍，而不是拿当前代码自检

8/13 把 19 个一模一样的 try 块收成 `_try_patch(fn, msg)` 时，AST 转换只取了
`call.func.id`，结果吞掉两样东西：

  1. **P42 的实参** —— 原来是 `_patch_p42_memory_skip_background(CV_CF_SOURCE)`。
     参数没了 → TypeError → memory 来源闸整个没装上。那道闸挡的是"员工邮件正文
     进个人知识库"，是 8/8 专门修过的隐私红线。
  2. **19 个 handler 的 `exc_info=True`** —— patch 失败不再有堆栈。

当时是做了验证的，而且全绿："19 条 error 文案逐字一致"。问题在于**我只比了
`args[0]`，也就是我自己选择要保留的那个东西**。验证范围等于设计范围，所以它
天然抓不到没想到的部分。形状检查同理：验了 `len(handler.args) == 2`，没看
`handler.keywords`；验了 try 体是单个 `_patch_*` 调用，没看那个调用有没有实参。

所以这个文件的做法反过来：**不预设该保留什么**，直接把重构前那一版从 git 取出来，
逐个调用点比对「函数名 + 实参 + 错误文案 + handler 的全部 kwargs」。凡是当年
存在的，现在都得在。

`REFACTOR_BASE` 是重构前最后一个提交。它固定不动 —— 这条测试比的是"跟历史一致"，
不是"跟上一版一致"，所以基准不该随着后续提交漂移。
"""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parent.parent
_REPO = _DIR.parents[2]
_REL = "edge/hermes-plugins/catfish-xcatfish-user/plugin.py"

#: 把 19 个 try 块收成 _try_patch 之前的最后一个提交。
REFACTOR_BASE = "cc4d71a"

#: **有意删掉**的 patch —— 必须逐个写理由。
#:
#: 这个名单存在的意义是「删除得是个决定，不是个意外」。基准提交里有、现在没有的
#: patch，要么在这里有名字有理由，要么这条测试红。
#:
#: 为什么不干脆把基准提交往前挪: 挪了就等于把所有历史差异一笔勾销，包括那些
#: **不该发生**的丢失。8/13 那次就是靠跟历史对拍才发现 P42 的实参被吞掉的。
#: **基准之后新增**的 patch —— 同样必须逐个写理由。
#:
#: 8/15 补。原来只有 INTENTIONALLY_REMOVED，但下面那条断言是 `set(old) == set(new)`
#: 双向相等，于是**加**一个 patch 也会红，而红了之后没有正规的记录去处 ——
#: 只能要么改断言(把闸放松)，要么不加。两个都不对。
#:
#: 按这个文件自己的哲学补齐: 「删除得是个决定，不是个意外」，新增也一样。
#: 一个 patch 悄悄多出来跟悄悄少一个同等危险 —— monkey-patch 是全进程生效的，
#: 谁加的、为什么加、影响面多大，得有地方写。
INTENTIONALLY_ADDED: dict[str, str] = {
    "_patch_p66_api_turn_display_kind": (
        "11/27 加 (hermes v0.23 跑 api 排队那一轮时 event.internal=True, 员工的话被存成 internal_notification,\n"
        "Companion 把它折成「系统提示」)。只改正在跑的 api 提交那一轮自己的 display_kind, 其它 internal 事件不动。"
    ),
    "_patch_p70_vision_tiles": (
        "12/31 加 (A1 施工图整张看, 编号读错一半还不说看不清; 单边超 8000 像素的图 DeepSeek 直接拒收)。\n"
        "改了什么: 先占住 tools.vision_tools.async_call_llm (上游用到时才填), 大而且像图纸 / 表格的图换成「整图 + 12 块」一次发。\n"
        "影响面: 只有看图工具那一次辅助调用, 图多 token 约 12 倍; 照片和一般截图原样。模型不收就退回整图。\n"
        "跟已有的闸: 真正的调用每次现取 agent.auxiliary_client.async_call_llm, P3 带员工 / 内网护栏照常生效。"
    ),
    "_patch_p65_api_turn_identity": (
        "11/06 加 (hermes v0.23「一个网关管所有会话」: api 对话先排队、由网关后台任务跑, 不再经过 _create_agent,\n"
        "实测主对话发给网关的请求丢了 X-Catfish-User)。\n"
        "改了什么: 包 gateway.session_api_turn.admit_api_steps, 排队时按请求上下文把「会话 → 员工 / 来源」登记进 session_registry;\n"
        "P2 / P10 取员工时 api_server 的 agent 先按会话号 (含 parent_session_id 往上几层) 查登记。\n"
        "影响面: 只决定请求头 X-Catfish-User / X-Catfish-Source 带谁; v0.22 没有这个模块, 跳过。\n"
        "跟已有的闸: 不用后台任务里的 CV 兜底 (排队任务可能是别的请求建的), 查不到照旧走 resolver。"
    ),
    "_patch_p64_hygiene_compression_user": (
        "11/03 加 (门户配额日志里微信对话的「上下文压缩」记成 client:hermes-cli)。\n"
        "改了什么: 包 GatewayTurnMixin._hmwa_hygiene_detached_attempt, 按消息来源 (resolver 同一条链) 设好 CV_CF_USER 再跑,\n"
        "hermes 在里面 copy_context() 交给后台线程, P3 辅助调用就带得上 X-Catfish-User。\n"
        "影响面: 只多一个请求头; 压缩本身、超时、锁都不碰。拿不到来源 / 员工照旧压, 已有 CV 不覆盖, 跑完复原。\n"
        "跟已有的闸: P3 只在发给 catfish 网关时带员工 (第三方端点不发), 这里不改那个判断。"
    ),
    "_patch_p62_failure_copy_zh": (
        "10/22 加 (Windows 现场供应商 key 填错, 聊天框只有 hermes 英文模板 + 乱码, 翻日志才找到原因)。\n"
        "改了什么: agent.turn_recovery.exhausted_copy 在 display.language=zh 时换成中文, 原因原样附后。\n"
        "影响面: 只有「重试用尽」那一句提示的措辞; 重试 / 退避 / 分类逻辑都不碰。非 zh 走原函数, 出错也退回原函数。\n"
        "跟已有的闸: 开头那句是 Companion upstreamErrorGuard.ts / 网关 app.py 的识别词, 已同步加上 "
        "(tests/test_failure_copy_zh.py 钉住三处一致)。\n"
        "12/26 加: 失败回复末尾 / 重启后补发的英文「This turn did not complete…」发送前换中文; 库里存的原文不动。"
    ),
    "_patch_p61c_flat_tool_turns": (
        "11/27 加 (微信一直弹「Compression aborted: … returned empty content」, 11/23–11/27 共 40 次)。\n"
        "  hermes v0.23.4 (#146750) 把要压的对话按原角色发给摘要模型, 带 tool_calls / role=tool 但不给 tools;\n"
        "  qwen-flash 照着「再调一个工具」, finish_reason=tool_calls、content 为空, 摘要失败 + 冷却, 对话超线压不下去。\n"
        "  改: 换发摘要请求那个模块 (v1.1.2 起 agent.compaction.summary, 之前 context_compressor) 里的 typed_summary_messages —— 工具调用 / 工具结果写成 assistant 文字\n"
        "      ([Tool calls: …] / [TOOL RESULT]: …), 用户的话仍只在 role=user (保住 #146750 防工具输出冒充用户批准);\n"
        "      TYPED_TURNS_POINTER 跟着改说法, 加一句「不要调工具」。影响面: 所有压缩的摘要请求; 只改请求形状, 不改压哪些。"
    ),
    "_patch_p61b_summary_length": (
        "10/19 加: 压缩摘要篇幅上限。qwen-flash 无视 hermes 的篇幅目标, 一份摘要 3 万 token / 7.7 万字 / 9 分钟\n"
        "  (会话日志把每次工具调用都列一遍; 上一轮摘要原样带进下一轮越滚越长)。\n"
        "  改: 包 ContextCompressor._build_summary_prompt —— 旧摘要截到 16000 字 (留头尾), 请求末尾加写死数字的上限。\n"
        "  副本实测: 539s → 186s, 摘要 60406 → 18346 字, 目标 / 文件 / 进度保留。影响面: 所有压缩 (空闲后台和撞线的)。"
    ),
    "_patch_p61_idle_background_compaction": (
        "10/19 加 (林舟「才一句对话就激活压缩, 时间都非常长」→「不太提示, 直接压缩, 压缩后的内容往后新增」)。\n"
        "  hermes 的压缩在员工发下一句之后撞线才开始, 员工干等 3-6 分钟。\n"
        "  改: 包 APIServerAdapter._run_agent (工作台) / GatewayRunner._handle_message (微信): 回复完上下文 >= 80K\n"
        "      就照会话卫生的 detached 压缩建临时 agent 在后台 _compress_context(in-place, commit_fence)。\n"
        "  影响面: 只在回复之后后台跑; 期间新消息照常 (hermes 水位线把新记录接在压缩结果后); 出错只记日志。"
    ),
    "_patch_p60_wechat_expert_routing": (
        "10/18 加 (专家包第三阶段, docs/EXPERT-PACK-PLAN.md)。微信里说「找资质专员」→ 这个聊天之后交给专家 profile,\n"
        "  「回小鲶」切回, 「找谁」列出能找的专家。\n"
        "  改: 包 GatewayRunner._profile_name_for_source (静态路由没结果 + 主 Bot 的微信 → 查\n"
        "      ~/.catfish/wechat_expert_routes.json, 目标必须在托管集合里) / WeixinAdapter.handle_message\n"
        "      (只在主 Bot、只认整句命令、名字必须是在跑的专家, 否则原样交给 agent)。\n"
        "  影响面: 只有微信主 Bot; 出错一律回到主小鲶, 不丢消息。"
    ),
    "_patch_p59_always_means_always": (
        "10/15 加 (林舟「只要点过始终允许, 下一次就不要再审批了, 除非那种删除等严重破坏内容的指令」)。"
        "EIS 资质 skill 一轮弹好几次 execute_code 审批, 「始终允许」被 P20 吞掉白点 9 次; 定时任务 execute_code 一律被拒。\n"
        "  改: 包 tools.approval.check_execute_code_guard (在 P54 里层) / is_approved / _human_decision。"
        "点过始终允许 → execute_code 直接放行 (聊天 / 定时任务); destructive_code 判出删除 / 结束进程 / 格式化 / "
        "改安全设置 → 有人在就每次问 (不走 smart、不记会话 / 永久批准), 没人在 (定时任务) 直接不执行。\n"
        "  影响面: 只放松「员工点过始终允许 + 静态看不出破坏」的 execute_code; P20 同时改成删除类终端命令不许永久批准。"
        "有绕过测试 (test_p59_always_means_always.py)。"
    ),
    "_patch_p58_locale_zh": (
        "10/14 加 (hermes v0.22 升级)。v0.22 网关固定提示全走 t() 语言包, P28 的字面量替换一次漏了 8 条。\n"
        "  改: 用 agent.i18n_layers.register_pack 注册 zh 包 (插件语言包那一层), 从 hermes 自带 zh 目录派生 —— "
        "去 Hermes/☤、聊天可见段的「代理」换成小鲶 (gateway.proxy / slash.egress 的网络代理不动), 审批几句改说法。\n"
        "  影响面: 只有 zh; 只改展示文字, 不碰任何判断逻辑。P28 留作兜底。"
    ),
    "_patch_p57_slash_confirm": (
        "10/14 加。员工在微信发 /new, 回来的是「确认 · 总是确认 · 取消 / 回复 /approve /always /cancel」"
        "三选一加斜杠口令 (林舟: 怎么还是这么麻烦的回复？)。\n"
        "  改: 包 GatewayRunner._request_slash_confirm 换成一句话 + 回 1/2; 包 _handle_message, "
        "有确认在等且没有执行审批在等时把 1/2 改写成 /approve /cancel 交给 hermes 原逻辑。\n"
        "  影响面: 只在 /new /reset /undo 确认等待时碰入站文字; 认不出的照旧当普通消息。"
    ),
    "_patch_p56_weixin_repeat_answer": (
        "10/13 加。15:08 员工连着两个审批都回「1」, 第二个「1」被 weixin.py 内容去重 (同人同文字 "
        "5 分钟内) 丢掉, 日志里没有入站, 审批 5 分钟后超时。\n"
        "  改: 包 WeixinAdapter._process_message —— 审批回答 + 上次同样回答之后发过新审批提示 + "
        "这条的 create_time_ms 在新提示之后 (留 2 秒时钟余量), 三条都满足才从去重缓存删掉那一条。\n"
        "  影响面: 只碰审批回答这类短文字; message_id 去重不动; 拿不到发送时间就不放行。"
        "防的是通道晚到的重投在新审批之后落地、替员工批准。"
    ),
    "_patch_p55_approval_timeout_note": (
        "10/13 加。审批超时 hermes 只把 BLOCKED 返给模型, 聊天里不发任何消息; 实测模型最后回"
        "「台账已落盘」, 没提那一步没做。\n"
        "  改: 包 check_execute_code_guard / check_all_command_guards / terminal_tool."
        "_check_all_guards_impl, 结果是「timed out without user response」时在给模型的 message "
        "末尾加一句必须告诉员工这一步没执行。\n"
        "  影响面: 只改超时那一种结果的文字; 批准 / 拒绝 / 放行路径原样。"
    ),
    "_patch_p54_readonly_execute_code": (
        "10/13 加 (林舟「只读代码免批」)。微信查一份资质列表弹五六次 execute_code 审批, 全是读 .md。\n"
        "  改: 包 tools.approval.check_execute_code_guard —— readonly_code.analyze 判只读 → 直接放行; "
        "其余照走原 guard。\n"
        "  判据: AST 白名单 (模块 / os 函数 / 外部命令及其参数), 危险对象只许在已知调用位置直接调用, "
        "被引用 / 动态取 (getattr / sys.modules / 双下划线 / import *) 一律算有副作用; "
        "分析出错走原 guard。有专门的绕过测试 (test_p54_readonly_code.py)。\n"
        "  影响面: 只放松「静态可证只读」的脚本; 写 / 删 / 联网 / 跑非白名单命令照常单次审批。"
        "P54 不碰批准记录, 每次按代码内容现判; 里层是 P59 (始终允许 / 删除类每次问)。"
    ),
    "_patch_p53_bridge_promoted_catfish_tools": (
        "10/13 加。模型用 tool_call 调被 P43 提升的 catfish_wiki_search, 上游报"
        "「not a deferrable tool」, qwen-flash 没改直接调, 绕去写 Python 读 .md → "
        "微信里两次 execute_code 审批。\n"
        "  改: tools.tool_search.resolve_underlying_call / scoped_deferrable_names —— "
        "只对 mcp__catfish_tools__ 开头、已注册、且在本会话工具列表里的名字放行。\n"
        "  影响面: 能调到的工具集合不变 (被 defer 的本来走 tool_call, 被提升的本来直接调); "
        "别的工具原逻辑; 工具自身审批 / 参数校验照常。"
    ),
    "_patch_p51_approval_prompt": (
        "10/13 加。微信等文字审批提示: 英文模板 / 「回复 `/批准 本次会话`」→ 大白话 (代码"
        "第一行注释) + 回 1 执行 / 2 不要, 代码放最后。**只给单次批准** (林舟定 A: 微信会话"
        "长寿, 「本会话都允许」实际等于长期放行)。\n"
        "  影响面: 只改 gateway.run._format_exec_approval_fallback 的返回文字; smart_denied"
        "      (管理员单次放行) 照旧走原文; 生成出错也退回原文, 审批一定发得出去。\n"
        "  跟已有闸的关系: 收紧不放松 —— 不再提供会话级 / 永久批准。"
        "P28 的英文→中文替换对新文字是空操作。"
    ),
    "_patch_p52_busy_approval_reply": (
        "10/13 加。审批在等时员工回复先进 busy handler, hermes 只认几个英文词; "
        "「/审批本次会话」这类回复被当新消息打断任务、再弹审批。\n"
        "  改: has_blocking_approval 时按意思认 (数字 / 中文口语 / 带不带斜杠, 先判否定), "
        "改写成 approve (单次) / deny 交回原 handler; 「都允许」「session」也只算单次; "
        "认不出的短回复 (≤16 字) 只回提示不打断。\n"
        "  影响面: 只在有审批在等且文本非空时生效; 其余原样。\n"
        "  跟已有闸的关系: P14 挂 _handle_message (斜杠命令那条路), 同样降成单次, 口径一致。"
    ),
    "_patch_p50_auto_continue": (
        "10/6: 模型回一句动作意图 (「逐项目比对。」) 却不调工具, finish_reason=stop "
        "回合就结束 —— 10/5 重点软件企业会话一晚三次。替员工按最多两次「继续」, "
        "见 plugin_auto_continue.py 文件头。"
    ),
    "_patch_p44_service_call_lean": (
        "8/15 加。后台分类调用不背 agent 上下文。\n"
        "  病: 邮件评级一次 42,114 输入 token 换 185 输出 token (230:1)。8/15 百炼\n"
        "      周配额 07:54 重置、09:17 就空了，83 分钟约 3000 万 token，\n"
        "      companion-email-scheduler 一家占 2470 万 (83%)。\n"
        "  改: 白名单来源在 api_server 平台上不注入工具 schema、不读记忆。\n"
        "  影响面: **只有** companion-email-scheduler / companion-phishing-scan\n"
        "      两个来源。聊天(无 source)、早安(briefing-card/advisor)、\n"
        "      知识库(wiki-suggest) 一律不动 —— 见 test_p44_service_lean.py 里\n"
        "      专门针对这三样的用例。\n"
        "  跟 P42 的区别: P42 挡记忆**写**且判据是「有 source 就跳」；P44 挡工具\n"
        "      和记忆**读**，判据是**只含两项的白名单**。沿用 P42 那条宽判据会\n"
        "      误伤早安和知识库。"
    ),
    "_install_p45_deferred_tool_guard": (
        "8/19 加。被 defer 的工具被叫到时，不许被模糊改名成另一个工具。\n"
        "  病: 林舟说「固化 site-login SKILL」，小鲶连发六次 catfish_browser_fill，\n"
        "      参数却是 catfish_freeze_skill 的 (name/namespace/description/\n"
        "      overwrite/target)。工具返 `'selector' is a required property`，\n"
        "      模型看不懂，再发一次，六轮。看着像模型犯傻。\n"
        "  真因: hermes 0.20 的 progressive disclosure 把 catfish 78 个工具里\n"
        "      P43 没提升的那 67 个全 defer 掉 —— **这是对的**。而\n"
        "      agent.valid_tool_names 是从装配**之后**的可见列表派生的\n"
        "      (tools/mcp_tool.py:6832)，于是被 defer 的名字落进\n"
        "      repair_tool_call 的模糊兜底 get_close_matches(cutoff=0.7)。\n"
        "      catfish 工具名共享 28 字符前缀，这个阈值形同虚设，实算:\n"
        "        catfish_teach_start  → catfish_search_docs   0.872\n"
        "        catfish_freeze_skill → catfish_browser_fill  0.800\n"
        "      跟当天日志里那两串一模一样。改名是就地改 tc.function.name，\n"
        "      发生在落库之前，所以事后翻 state.db 看到的是「模型调错了工具」。\n"
        "  改: 包一层 repair_tool_call —— 名字若「已注册但本次被 defer」\n"
        "      (用上游自己的 tool_search.is_deferrable_tool_name 判，不另写一份)，\n"
        "      返 None 不猜；错误消息改成指向 tool_call。\n"
        "  影响面: 只作用于**已注册且不可见**的名字。没注册的幻觉名字\n"
        "      (is_deferrable 返 False) 照常走上游模糊修复 —— 那本来就该修；\n"
        "      P43 提升过的 11 个是 core，也返 False，不受影响。\n"
        "  跟 P43 的关系: P43 是「把某几个工具提成核心免于 defer」，一次救一个，\n"
        "      名单从 4 长到 11，每次都是等员工先撞一次。P45 不改可见性，只保证\n"
        "      **剩下 67 个被叫到时不会被换成别的工具**，新加工具自动受保护。\n"
        "      两者判据不冲突: P43 决定「发不发」，P45 决定「没发时怎么答」。\n"
        "  升级: 锚点由 audit_hermes_compat.sh Section 18 盯着，含「run_agent.py\n"
        "      仍是方法内晚绑定 import」这条 —— 上游改成顶部 import 的话\n"
        "      monkeypatch 会静默失效，那一条会当场变红。"
    ),
    "_install_p49_room_link": (
        "9/10 加。横向协同 (员工 A 的小鲶让员工 B 的小鲶干活) 走 hermes 0.21 的\n"
        "  hosted room。hermes 的信任模型是「持有 key = 完全信任」，三处撞红线，\n"
        "  三个 patch 一起装 (任一失败整体不装，少一个就留洞):\n"
        "  P49.1 issue_room_grant: 邀请时 permissions 默认四个全给，A 能批准 B 机器\n"
        "        上的 execute_code。改成没显式传就只给 dispatch+status。刷新路径\n"
        "        显式传 claims[permissions] 原样继承，不会放大回去。\n"
        "  P49.2 AIAgent.run_conversation: room run 的 final_response 直接进\n"
        "        run.completed 推给 A —— B 的本地数据出端，审批只在工具调用不在\n"
        "        回复出站。截走进待审批表，B 在 Companion 点了才由 Companion 发\n"
        "        进房间 (跟 catfish_email_create_draft 同一形状)。截点必须在\n"
        "        run_conversation 返回处: api_server_runs.py:909 推 SSE 在 910\n"
        "        _set_run_status 之前，后者上拦已经出端。\n"
        "  P49.3 register_gateway_notify: B 机器上的工具审批推进 run 的 SSE，poll\n"
        "        那条 SSE 的是 A —— 审批方反了，且 event 带 B 要跑的 command。\n"
        "        room run 的 cb 换成只存不推，B 走 P15.2 的 /v1/sessions/{sid}\n"
        "        /approval 批 (session_key 就是 run_id，api_server_runs.py:613)。\n"
        "  判据统一 current_room_execution_policy() is not None —— hermes 自己在\n"
        "      api_server_runs.py:813 绑的 contextvar，三个 patch 点上都绑着。\n"
        "  影响面: 只碰 room run。非 room run (Companion 本人对话 / cron / 微信)\n"
        "      三个 patch 都直接放行，有成对测试钉着。\n"
        "  跟已有闸的关系: P15 patch 的是 _run_agent，/v1/runs 不走它 (:816 注释\n"
        "      明说 no _run_agent)，所以 P49.2 是新 seam 不是 P15 的延伸；P49.3 跟\n"
        "      P15 共用 _gateway_notify_cbs 但判据不同 (room vs chat)，不冲突。\n"
        "  副作用: P49.1 也影响 tui_gateway/methods_groups.py:311 (hermes 桌面自己\n"
        "      的房间邀请)，同样没显式传 permissions。Companion 不走 TUI，且方向\n"
        "      是限权，可接受。\n"
        "  升级: 三个目标进 plugin_verify._PATCH_TARGETS / _AIAGENT_METHOD_TARGETS。\n"
        "      issue_room_grant 的 permissions 子集能力上游本来就有 (hosted_room_\n"
        "      peer.py:739-746)，只是 handler 没暴露 —— 值得提 PR，接了 P49.1 就不\n"
        "      需要了。"
    ),
}

INTENTIONALLY_REMOVED: dict[str, str] = {
    "_patch_p25_cron_env_isolation": (
        "8/19 删。P25 (P3.5.104, 6/24) 治的是 hermes cron 把 HERMES_CRON_SESSION\n"
        "写进 os.environ 不清 —— env 是进程级跨线程的，整个 daemon 被污染，之后任何\n"
        "chat / api 调 execute_code 看见 env=1 + cron_mode=deny 就 BLOCKED。现象是\n"
        "员工那句「execute_code 一直被拦」。做法是 threadlocal 精准判定「本线程真在\n"
        "cron run_job 里」+ wrap check_execute_code_guard 在非 cron 线程临时 pop 掉 env。\n"
        "\n"
        "**上游把病因改掉了** (hermes 0.20):\n"
        "  cron/scheduler.py:3124  _cron_session_var.set('1')      ← ContextVar 不是 env\n"
        "  cron/scheduler.py:3777  _cron_session_var.reset(token)\n"
        "  tools/approval.py:227   _is_cron_approval_context() 优先 get_session_env,\n"
        "                          docstring: 'so one cron job cannot taint unrelated\n"
        "                          gateway/API/TUI turns in the same process'\n"
        "P25 注释指名的病灶行 cron/scheduler.py:1558 现在是 delivery thread_id 的代码。\n"
        "全树搜谁还在写全局 env: catfish 0 处、~/.hermes/.env 0 处、hermes 0 处。\n"
        "\n"
        "**退役证据是 P25 自己攒的** —— 它内置了探针，8/13 有人特意把它从\n"
        "logger.debug 提到 warning (「一个只在 debug 级打的证据等于没有证据」)。\n"
        "8/19 读日志: 窗口 8/08→8/20 共 12 天，同期 340 次 cron job + 494 次\n"
        "execute_code，对照组「P25 wrap」1810 次装载记录，而「接住污染」**0 次**、\n"
        "「装载时清掉污染」**0 次**。\n"
        "\n"
        "当年写下的退役条件是「长期不打 → 可以考虑退役 (但要先确认所有部署的\n"
        "hermes 版本)」。林舟 8/19 确认: 员工机 hermes 统一 0.20，大版本升级一起升。\n"
        "两个条件都满足。\n"
        "\n"
        "⚠ 删掉之后**依赖上游那个 ContextVar 化**，它改回 os.environ 的话故障形状\n"
        "跟当年一样而且不报错。两道保险:\n"
        "  tests/test_p25_pollution_visible.py (5 条，读真 hermes 树；含一条全树扫\n"
        "    「谁还在写全局 env」)\n"
        "  audit_hermes_compat.sh Section 20 (升级换树之前验锚点)\n"
        "墓碑在 plugin_cron.py 尾部。判定过程见 docs/HERMES-PATCH-AUDIT-2026-08-19.md。"
    ),
    "_patch_p36_terminal_cwd_home": (
        "8/19 删。P36 (7/8) setenv TERMINAL_CWD=$HOME —— launchd 起 hermes 时\n"
        "process cwd='/'，execute_code / terminal / file_tools 的相对路径全从 / 起。\n"
        "病是真的，但**上游 hermes 0.20 已经做了同一件事**，连「设过就尊重」那半句\n"
        "都一样 (gateway/run.py:2207-2221):\n"
        "    _configured_cwd = os.environ.get('TERMINAL_CWD', '')\n"
        "    if not _configured_cwd or _configured_cwd in CWD_PLACEHOLDERS:\n"
        "        _resolved_cwd = resolve_placeholder_terminal_cwd(\n"
        "            ..., home_fallback=str(Path.home()))\n"
        "而 gateway/cwd_placeholder.py:40-42 在 local backend 下\n"
        "`return messaging or home_fallback` —— 必然返值，不会是 None\n"
        "(返 None 上游会 pop 掉 TERMINAL_CWD，那才会退回 os.getcwd())。\n"
        "\n"
        "员工机实测 (8/19): config.yaml 无 terminal 段，.env 里 TERMINAL_ENV /\n"
        "TERMINAL_CWD / MESSAGING_CWD 三个都没配 → backend 默认 'local' →\n"
        "home_fallback 必然生效。所以 P36 是纯 no-op。\n"
        "\n"
        "⚠ 删掉之后我们**依赖上游那个 home_fallback**，它没了故障形状跟当年一样\n"
        "而且不报错。两道保险钉着:\n"
        "  tests/test_p36_retired_upstream_covers_it.py (读真 hermes 树验行为)\n"
        "  audit_hermes_compat.sh Section 19 (升级前验锚点)\n"
        "墓碑在 plugin_wechat_qr.py 尾部。判定过程见\n"
        "docs/HERMES-PATCH-AUDIT-2026-08-19.md。"
    ),
    "_patch_p19_status_callback_bridge": (
        "10/14 删 (hermes v0.22 升级)。P19 把 agent.status_callback 的压缩 / 等待提示桥成 "
        "hermes.tool.progress 推给 Companion。\n"
        "  · 在 Companion 主路径 (流式 /v1/chat/completions) 上从没生效过: 那条路不传 "
        "tool_progress_callback, 桥接不到\n"
        "  · v0.22 原生在流里发 `event: hermes.status`; 在 /v1/responses、/v1/runs 上 P19 "
        "反而会盖掉原生的状态回调\n"
        "Companion 改接原生 hermes.status。墓碑在 plugin_misc.py。"
    ),
    "_patch_p29_learn_slash_translate": (
        "10/20 删。P29 (7/3) 把 Companion 发来的 \"/learn xxx\" 换成 hermes build_learn_prompt 的结果 —— "
        "/v1/chat/completions 不过 slash 分发, 不换的话模型只当普通文字。\n"
        "唯一发 /learn 的是 Companion「📚 → 💡 让 AI 学」(LearnModal)。林舟 10/20 定: 录屏演示和让 AI 学 "
        "mac / Windows 都从没用过, 一起拿掉。入口没了, patch 无调用方。\n"
        "微信里 /learn 走 GatewayRunner, hermes 原生处理, 不受影响。墓碑在 plugin_misc.py。"
    ),
    "_patch_p27_cron_auto_retry": (
        "10/14 删 (hermes v0.22 升级)。P27 包 cron.jobs.mark_job_run 做失败 5/10/15 分钟三档重试, "
        "审计发现**从来没生效过**:\n"
        "  · cron/scheduler.py 启动时 `from cron.jobs import mark_job_run` 绑成本地名字, "
        "替换模块属性碰不到\n"
        "  · v0.22 又给 mark_job_run 加了 expected_fire_owner / status 关键字参数, 包装函数接不住\n"
        "v0.22 自带模型连不上那类失败的 5/15/30 分钟重试 (cron/unreachable_retry.py)。"
        "墓碑在 plugin_cron.py。"
    ),
    "_patch_p18_compress_endpoint": (
        "8/13 删。P18 (6/17) 做的是「Companion 在 80% 上下文时主动触发 hermes 压缩」，"
        "但查证后确认它解的问题已经被别的机制解掉了:\n"
        "  · 网关 conversation_compressor 自动压，阈值 min(context×0.7, 12万) —— "
        "    **比 P18 想要的 80% 还低**，员工根本走不到 80%\n"
        "  · 实测网关每轮都在压 (12:31 三次, 省 41~43%)，微信那条路同样覆盖\n"
        "  · hermes 自己的 ContextCompressor 在 agent.log 里**一次都没压过**\n"
        "  · P18 的 endpoint 注册了 25 次，**真调用 0 次**，TS/Rust 里零引用\n"
        "而且它同一天 (6/17) 被 P3.5.17.c.2 抽掉了前提——ContextCounter 因为"
        "「cumulative cost ≠ ctx 占用，数学错」被砍，注释写着「不需 Companion 算」。"
        "Phase 2 两个月没做不是没排上，是前提当天就没了。"
    ),
}


def _old_source() -> str | None:
    try:
        r = subprocess.run(
            ["git", "show", f"{REFACTOR_BASE}:{_REL}"],
            capture_output=True, text=True, cwd=_REPO, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 and r.stdout else None


def _fn_of(node: ast.Call) -> str | None:
    return node.func.id if isinstance(node.func, ast.Name) else None


def _old_call_sites(src: str) -> dict[str, dict]:
    """重构前: 每个 try 块 → {args, msg, handler_kwargs}"""
    n = next(x for x in ast.parse(src).body
             if getattr(x, "name", None) == "_apply_patches")
    out: dict[str, dict] = {}
    for st in n.body:
        if not isinstance(st, ast.Try):
            continue
        call = st.body[0].value
        h = st.handlers[0].body[0].value
        out[_fn_of(call)] = {
            "args": [ast.unparse(a) for a in call.args],
            "msg": ast.literal_eval(h.args[0]),
            "handler_kwargs": sorted(
                f"{k.arg}={ast.unparse(k.value)}" for k in h.keywords
            ),
        }
    return out


def _new_call_sites() -> dict[str, dict]:
    """重构后: 每个 `_try_patch(fn, msg, *args)` → 同样的三元组。

    handler kwargs 现在是 `_try_patch` 里那一处统一的 logger.error，
    所以从那个函数体里读。
    """
    src = (_DIR / "plugin.py").read_text(encoding="utf-8")
    tree = ast.parse(src)

    # _try_patch 内部那次 logger.error 的 kwargs（19 个调用点共用）
    tp = next(x for x in tree.body if getattr(x, "name", None) == "_try_patch")
    shared_kwargs: list[str] = []
    for c in ast.walk(tp):
        if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                and c.func.attr == "error"):
            shared_kwargs = sorted(
                f"{k.arg}={ast.unparse(k.value)}" for k in c.keywords
            )
    ap = next(x for x in tree.body if getattr(x, "name", None) == "_apply_patches")
    out: dict[str, dict] = {}
    for c in ast.walk(ap):
        if not (isinstance(c, ast.Call) and _fn_of(c) == "_try_patch"):
            continue
        fn = c.args[0].id
        out[fn] = {
            "args": [ast.unparse(a) for a in c.args[2:]],
            "msg": ast.literal_eval(c.args[1]),
            "handler_kwargs": shared_kwargs,
        }
    return out


@pytest.fixture(scope="module")
def pair():
    old = _old_source()
    if old is None:
        pytest.skip(f"取不到基准提交 {REFACTOR_BASE}（浅克隆 / 非 git 环境）")
    old_sites = _old_call_sites(old)
    # 有意删掉的从基准里摘出去 —— 但摘之前先确认它当年真在，
    # 免得名单里堆着一堆早就不存在的名字，久了没人敢清。
    for name in INTENTIONALLY_REMOVED:
        assert name in old_sites, (
            f"INTENTIONALLY_REMOVED 里的 {name} 在基准提交 {REFACTOR_BASE} 里并不存在 —— "
            "名单过期了，删掉这条"
        )
        old_sites.pop(name)
    return old_sites, _new_call_sites()


def test_same_set_of_patches(pair):
    """调用点集合只准按两张名单增减，不准无声变化。

    删一个 patch 是个决定，得有名字有理由。这条测试逼那个决定显式化 ——
    否则"某个 patch 悄悄没了"跟"某个 patch 被吞了实参"一样看不出来。
    加一个同理: monkey-patch 全进程生效，多出来一个而没人记一笔同样危险。
    """
    old, new = pair
    lost = set(old) - set(new)
    added = set(new) - set(old) - set(INTENTIONALLY_ADDED)
    assert not lost, (
        f"调用点少了 {lost} —— 有意删的请写进 INTENTIONALLY_REMOVED 并附理由。"
    )
    assert not added, (
        f"调用点多了 {added} —— 新增的请写进 INTENTIONALLY_ADDED 并附理由 "
        "(说清改了什么、影响面多大、跟已有的闸有没有判据冲突)。"
    )


def test_added_patches_are_actually_wired(pair):
    """INTENTIONALLY_ADDED 的名单不能过期 —— 声明加了却没真加上就是空账。

    跟 test_removed_patches_leave_no_trace 对称: 那条查"声明删了却还留着引用",
    这条查"声明加了却没真接进 _apply_patches"。
    """
    _old, new = pair
    for name in INTENTIONALLY_ADDED:
        assert name in new, (
            f"INTENTIONALLY_ADDED 里的 {name} 并没有出现在 _apply_patches 里 —— "
            "要么忘了接线，要么名单过期了"
        )


def test_removed_patches_leave_no_trace():
    """有意删掉的 patch，代码里不能还剩引用。

    P18 那次删了 4 处：re-export / _apply_patches 调用 / _patched_app_init 里的
    路由注册 / 一整段设计注释。漏掉任何一处的表现都不同——漏 re-export 是
    AttributeError，漏路由注册是 handler 不存在时 500，漏注释是误导下一个人。
    """
    src = (_REPO / _REL).read_text(encoding="utf-8")
    for name in INTENTIONALLY_REMOVED:
        assert name not in src, f"{name} 已声明删除，但 plugin.py 里还有引用"


def test_no_call_lost_its_arguments(pair):
    """★ P42 就是栽在这条上。

    `_patch_p42_memory_skip_background(CV_CF_SOURCE)` 的实参被吞掉后，patch 抛
    TypeError 被 except 接住，只留一行 error —— 而当时收尾日志还是写死的
    "✓ (15 patches applied)"，所以什么都看不出来。
    """
    old, new = pair
    lost = {k: old[k]["args"] for k in old
            if old[k]["args"] and old[k]["args"] != new[k]["args"]}
    assert not lost, f"这些 patch 的实参丢了或变了: {lost}"


def test_no_handler_lost_its_kwargs(pair):
    """★ `exc_info=True` 就是栽在这条上。

    19 个 handler 原来都带 exc_info=True。丢了之后 patch 失败只剩一句话，
    "name 'functools' is not defined" 这种错根本不知道在哪一行。
    """
    old, new = pair
    lost = {k: old[k]["handler_kwargs"] for k in old
            if set(old[k]["handler_kwargs"]) - set(new[k]["handler_kwargs"])}
    assert not lost, f"这些 handler 的 kwargs 丢了: {lost}"


def test_error_messages_unchanged(pair):
    """文案是历次事故留下的，重构不该顺手改掉一个字。"""
    old, new = pair
    diff = {k: (old[k]["msg"], new[k]["msg"]) for k in old
            if old[k]["msg"] != new[k]["msg"]}
    assert not diff, f"文案变了: {diff}"


def test_try_patch_forwards_args():
    """`_try_patch` 得真把 *args 转给 fn —— 光在签名上写着不算。

    第一版签名里连 *args 都没有；补上之后如果只是收着不转发，P42 一样是死的，
    而且更难看出来（不报错，闸就是不生效）。
    """
    src = (_DIR / "plugin.py").read_text(encoding="utf-8")
    tp = next(x for x in ast.parse(src).body
              if getattr(x, "name", None) == "_try_patch")
    assert tp.args.vararg is not None, "_try_patch 没有 *args"
    forwarded = any(
        isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "fn"
        and any(isinstance(a, ast.Starred) for a in c.args)
        for c in ast.walk(tp)
    )
    assert forwarded, "*args 收了但没转发给 fn —— P42 会静默失效"
