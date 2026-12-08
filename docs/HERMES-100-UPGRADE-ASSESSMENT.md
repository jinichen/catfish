# Hermes v1.0.0 升级评估 (2026-12-08)

> 现钉: v0.23.6 (提交 `a6d60eda`)。评估对象: v1.0.0 (提交 `2e0157dd`; tag 对象是 `c53eb4ed`, 不要钉它), 2026-12-08 发布。
> 结论: **可以升, 但不是原样升 —— 要改两处插件补丁、补一项规定配置, 再按惯例跑离线安装 e2e 和 Windows MSI。**
> 1.0.0 发布时豁免了几项上游 CI (Gemini e2e、Windows 安装包更新、一次网络抖动), 原本建议等 1.0.x 修复版;
> 12/08 定直接升: 下面三处已改, 随 Companion 1.3.6 换钉到 v1.0.0。

## 这个版本是什么

发布说明写的是「自 v0.23.0 起」的累计 (约 2.2 万提交), 里面相当一部分 (提示缓存保温、网关空闲后再重启、
微信等移出核心) **0.23.6 已经有了**, 鲶鱼已经在用。0.23.6 → 1.0.0 的实际差异: 源码 (不含测试 / 网页 / 应用 / 插件目录)
约 1,200 个 .py 文件有改动。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| Python 依赖 (`uv.lock`) | 包名完全一样; 只有 semver 3.1.0→3.2.0、ty 0.0.89→1.1.0 (类型检查器, 我们不用) |
| 鲶鱼代码引用的 Hermes 模块 / 符号 (xcatfish-user、catfish-memory、tool-bridge、微信插件, 151 处) | 两版解析结果**完全一样** (145 能解析; 6 处是微信旧路径的兜底导入, 0.23.6 上本来就不在) |
| 插件包着的函数 (按函数体 AST 比) | 大部分没变。改了的 8 个都是签名不变的内部小改: `APIServerAdapter._run_agent` (加保活闸门参数)、`cron.scheduler.run_job` (prompt 判空)、`MemoryManager.sync_all` / `queue_prefetch_all` (加定时任务保留判断)、`session_search` (profile 判空)、`_hmwa_hygiene_detached_attempt` (把异常传下去)、`_apply_client_headers_for_base_url` (凭据切换)、`TurnFacadeMixin.run_conversation` (绑会话数据用途)。包装方式都不受影响 |
| 会话库表结构 | 只多 5 个索引 (`idx_events_non_heartbeat`、`idx_sessions_project_id`、`idx_state_meta_local_*` ×3), 没有新表 / 新列 |
| 配置版本 | 56 → 57: 只有一条迁移 —— `delegation.max_iterations` 原默认 250 改成不限 (见下) |
| xcatfish-user 全量测试 (含真网关: 委派 / 定时 / 微信补发 / P12·P40 真库 / P55 / P59 / 技能门禁) | 0.23.6: 851 过 / 56 跳过; 1.0.0: 850 过 / **1 失败** / 56 跳过 (跳过的都是「本机没装 pyflakes」, 两版一样)。失败那条见下 |
| catfish-memory | 两版都 507 过 + 同一条老失败 (树外链接, 与版本无关) |
| 真网关对照 (三个鲶鱼插件 + 微信插件 + 工作台两轮流式对话, 假模型) | 启动到 `delayed install ✓`: 0.23.6 8.1 秒, 1.0.0 5.0 秒; 发给模型的请求 9 次、带的 `X-Catfish-*` 头、每次的工具数 (17) 两版一样; 员工消息 `display_kind` 两版一样; 插件日志 178 行, 去掉时间 / 编号后只差 P58 条数 176→177; 没有 `失败` / `Traceback` |
| P58 中文语言包 | 新增 1 条 `gateway.errors.workspace_recreated` (worktree 被删后重建的提示), 「代理」→「小鲶」照常替换 |
| 微信插件 | 1.0.0 的 `plugin-catalog/weixin.yaml` 仍钉 `d491bd91`, 跟我们带的一样, 不用换 |
| Companion 重启网关 | Companion 调 `hermes gateway restart`; 「有对话在跑就拒绝」那句报错 0.23.6 已经没有了, 1.0.0 也没有, 行为不变 |
| 测试过程中本机真网关 | `ai.hermes.gateway` / `com.catfish.gateway` 前后 PID 一样, 没碰 |

## 要改的 (1.3.6 已改)

1. **P59 (始终允许对 execute_code 生效)**: 1.0.0 新增 `tools/mcp/policy.py`, 模块加载时就 `from approval.gate import is_approved`,
   攥着原函数, 真网关测试 `P59 没有模块攥着原 is_approved` 报出来。它只用在 MCP 工具的信任判断上, 而 P59 只在
   「删除类脚本强制问人」时改 `is_approved` 的结果, 那条路不经过它 —— **眼下不改变行为**。但补丁的前提 (所有人按模块
   属性取) 已经不成立, 应该在装补丁时把已经攥着原函数的模块也一起换掉 (扫 `sys.modules`, 至少覆盖 `tools.mcp.policy`)。
2. **P26 (定时任务暂停接口) 的自检**: `cron.jobs.pause_job` 加了一个**带默认值的仅关键字参数** `skip_missed`,
   我们 `pause_job(job_id, reason)` 照样能用 (同一个测试里「暂停 / 恢复 / 删除真生效」都过了)。只是驱动脚本的签名比对
   太严, 改成「前两个位置参数是 job_id, reason, 多出来的都有默认值」。
3. **规定配置补 `delegation.max_iterations`**: 1.0.0 把帮手 (子代理) 的步数上限从 250 改成不限, 迁移会把员工配置里
   的 250 删掉。主对话我们限了 `agent.max_turns: 90`, 帮手不限的话卡住的任务会一直调中央模型。在
   `hermes_policy_config.rs` 里「没配才补」一个上限 (建议 90, 跟主对话一样)。

1.3.6 的做法: ① `plugin_approval_always._rebind_holders` 装补丁时先加载 `tools.mcp.policy`, 再把 `sys.modules` 里
还攥着原函数的模块一并换成包装版 (真 1.0.0 上核对 `tools.mcp.policy.is_approved` 已是包装版); ② 驱动脚本改成「前几个
参数不变、多出来的都有默认值」; ③ `delegation.max_iterations` 没配或还是老默认 250 → 90, 运维调过的数不动。
改完 xcatfish-user 在 0.23.6 / 1.0.0 上都是 852 过 / 56 跳过 / 0 失败。

以上都是插件 / Companion 改动 → 按惯例升 Companion 版本号; 改动在 0.23.6 上也是无害的, 可以先于换钉发。

## 新行为, 对我们的影响

- **无人值守的轮次不许合并 / 发布 / 推 main** (#163453): 我们定时任务不做这些, 不受影响。
- **远程 / 云端代理操作本机** (#165743): 默认关, 只在 Desktop 里开; 我们不用 Desktop。
- **新装默认开机自启**: 只管交互式 `hermes setup`; Companion 是非交互安装, 自己管 launchd, 不变。
- **Desktop 不再带 Chromium**: 只影响 Hermes Desktop; 鲶鱼浏览器用 hermes-extra-packages 里钉的 playwright 1.64.0 + 自带 Chromium, 不变。
- **工具 schema 精简、TTS / manage_connections 改成按需加载**: 我们关了 connections; 真网关里每次请求的工具数两版一样 (17)。
- **ByteRover / RetainDB 记忆、飞书等通道移出核心**: 不用。
- **`SessionDB` / `hermes_state` 只剩转接, v0.27 删**: P12 / P40 在 0.23.3 起已经改挂 `SQLiteSessionRepository` / `SQLiteMessageRepository`, 转接只给 ≤0.23.2 兜底; 到 0.27 时删掉兜底即可。

## 没覆盖到的 (换钉时做)

- 离线安装 e2e (新装 + 从 0.23.6 原地升级): 要先改 `.hermes-git-commit` / tag / target-version 为 `2e0157dd` / `v1.0.0`,
  重打 `build-mac-resources.sh` 两个架构, 再跑 `hermes_install_native::e2e` (升级那条要 `CATFISH_TEST_RUNTIME_OLD`)。
- Windows: 推分支跑 `build-windows-msi.yml` (离线安装 + SQLCipher + tool-bridge 冒烟)。
- P61 空闲压缩只能看装上后的 `agent.log` (试验台里触发不了, 以前也是)。
- 装上后照例: `agent.log` 无插件 `失败` / `Traceback`; 网关日志 `hermes:aux:*` 没有 `content=0`;
  `select display_kind,count(*) from messages where role='user' group by 1` 跟升级前一样。

## 试验台

会话 scratchpad `h100/`: 两版源码 + 各自 venv (`uv export --extra all` + hermes-extra-packages + pytest)、
`audit.py` (符号解析对照)、`bodyhash.py` / `fdiff.py` (被包函数 AST 对照 / 差异)、`probe.py` + `fake_llm.py`
(真网关 + 假模型, 对照启动时间 / 插件日志 / 请求头 / display_kind)、`p58.py` (语言包差异)。
1.0.0 源码用 codeload 取, 存成 `/tmp/hermes-codeload-2e0157dd.tgz` (不要用 `catfish-hermes-src-*` 这个名字, 会污染打包缓存)。
