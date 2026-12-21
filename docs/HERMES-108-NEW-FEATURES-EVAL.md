# Hermes v1.0.8 新能力评估: 定时错开 / 共享项目 / webhook 排队 / shell 钩子唤醒 (2026-12-21)

> 只读代码评估, 没改代码、没碰网关。Hermes 路径相对 `~/.hermes/hermes-agent` (钉的 a6a70598)。
> 结论: **四项都不接**。顺带查出两个以前就有的问题要修 (见最后)。

## 1. 定时任务错开启动 `jitter_seconds`

- 实现: `cron/occurrences.py:62-89` 按 sha256(本机盐|任务 id|名义时间) 算 0..jitter 秒的固定延后, 只往后推,
  只对 `kind=cron` 生效; 上限被压到 `补跑窗口-60s` (每 30 分钟的任务最多 840s, `grace_minutes=0` 时只剩 60s, 无提示)。
  到点前 `spread_holds` 按住, `next_run_at` 停在名义时间; 迟到/补跑判断已扣掉偏移 (`cron/jobs.py:3227-3265`)。
- 谁能设: cronjob 工具 (`tools/cronjob_tools.py:1289`)、`hermes cron create/edit --jitter-seconds`。没有全局默认。
  **REST `POST /api/jobs` / PATCH 不透传** (`gateway/platforms/api_server.py:3188, 3273-3275`), Companion 建任务走的正是它。
- 对鲶鱼插件的影响: P21 选模型不受影响; 微信补发 `_expired` 用 `next_run_at <= now` 判断, jitter 窗口里会把上一期
  没补成的内容提前判过期; 同事周期任务 `late_minutes>15` 会误报晚了; `CronJobsCard` 「下次」会显示过去的时间。
- **治不了 9 点的 500**: 11/19–12/21 工作日 9:00–9:40 模型任务 44 次, 7 次「500」, 失败时真有别的任务并发的只有
  11/30 一次。本机中央网关日志 (12/09–12/21) 里每条「500」原文都是 `litellm.InternalServerError: OpenAIException -
  Connection error.` (约 70 ms, 根本没连上上游); 同期「连上了上游真报 500」为 0。早上网络更差: 9 点段前后 3 分钟内
  有 DNS/连接错误的概率 17.5%, 平时 7.0%。真正跟并发有关的只有 11/25 21:40 同事任务批量启动 (21 个会话)。
- 建议: 不做。周一两个 9:00 任务撞车直接改一个到 9:05。批量同事任务可考虑 `cron.max_parallel_jobs`。

## 2. 共享项目

- 实际是: **同一台电脑、同一个 Hermes 主目录下几个 profile 共用一份 `projects.db`** (`hermes_cli/projects_db.py:25-33`,
  新表 `project_agents`)。「项目」= 几个本机文件夹 + 看板, 面向写代码 (git 扫描、worktree 分支)。
  权限只按 profile 名字过滤, 没有用户/部门/审计; 不联网、不需要 Nous 账号。
- 本机: `projects.db` 还是旧结构、0 个项目; `state.db` 14860 个会话 `project_id` 全空; 鲶鱼代码没用到。
  换机清单 `device_migration/catalog.rs:317` 已带 `projects.db`; 删专家走 `hermes profile delete` 会解除挂载。
- 建议: 不接。跨机器协作继续走 RoomLink + P49, 组织知识走 wiki-hub / 专家包。它补不上「从个人到组织」的缺口。

## 3. webhook 排队

- 实际是: 只用于 `cron_job` 路由 (外部事件触发已有定时任务), 短时间连来几条攒成一批给一次运行
  (`gateway/platforms/webhook_batch.py`, 窗口 30s / 最长 300s / 每批 20 / 上限 200, 满了 429)。排队只在内存, 重启丢,
  关停时先发出。普通路由每条推送开独立会话 `webhook:{route}:{delivery}`, 进不了员工现有对话, 也进不了 Companion。
- 安全: 默认关 (要 `WEBHOOK_ENABLED` 或 `platforms.webhook`); 每条路由必须配 HMAC; 默认端口 8644 **监听所有网卡**;
  无人值守平台默认 `approvals.unattended_mode: deny`, P15.3 也不给 webhook 开人工审批, 要审批的操作一律被拒。
- 本机: 没开 (8644 无监听, config 无配置, 鲶鱼代码无开启入口)。
- 建议: 暂不开。等真有外部系统推事件的客户, 再按 `host: 127.0.0.1` + 中央转发 + cron_job 路由做。

## 4. shell 钩子唤醒会话 `async_rewake`

- 实际是: config.yaml `hooks:` 里的命令加 `async_rewake: true` 后在后台跑, 退出码 2 时把输出作为通知唤醒发起它的会话
  (`agent/shell_hooks/rewake.py`)。只能挂在回合内事件上, 不持久, 连续 20 次没人回就停。
- **Companion 用不了**: 要求会话能异步投递, `api_server` 写死 `supports_async_delivery = False`
  (`gateway/platforms/api_server.py:1008`)。只有微信/命令行能用。
- 同意机制: 每个「事件+命令」要在 `shell-hooks-allowlist.json` 登记, 或 `--accept-hooks` / `HERMES_ACCEPT_HOOKS` /
  `hooks_auto_accept: true` 一键放行; 网关约 30 秒按配置重新同步。本机全没开。
- 建议: 不启用 (员工不写代码; 鲶鱼已有插件钩子、微信补发、no_agent 定时脚本)。

## 顺带查出的两个问题 (跟 1.0.8 无关, 以前就有)

1. **模型能自己给自己开钩子, 绕过审批。** Hermes 有意不禁止写 `config.yaml` / `webhook_subscriptions.json`
   (`agent/file_safety.py:304-307`), 审批只管 `hermes config set approvals.*|command_allowlist`; 鲶鱼的 catfish-policy
   7 条规则和 journal_guard 也都不管这几个文件。被注入的模型可以用 write_file/patch 写 `hooks:` +
   `hooks_auto_accept: true`, 30 秒内生效, 之后每次调工具都以员工权限跑这条命令。
   修法: xcatfish-user 加 `pre_tool_call` 守卫, 拦 write_file/patch/terminal/execute_code 对 config.yaml 的
   `hooks` / `hooks_auto_accept` / `platforms.webhook` 和 `shell-hooks-allowlist.json`、`webhook_subscriptions.json` 的写入;
   打包核对加「网关启动参数没有 `--accept-hooks`」。(write_file 改 config.yaml 在鲶鱼下不弹审批是读代码得出, 未实跑。)
2. **连不上上游被报成「上游内部错误 (500)」, 定时任务也不会自动重跑。** `central/llm-gateway/src/catfish_gateway/errors.py`
   先匹配 `500` / `internalservererror`, 网络层判断排在后面, litellm 的 `InternalServerError: ... Connection error.` 就被
   归成 500; Hermes 的「连不上 5/15/30 分钟后重跑」(`cron/scheduler_preflight.py:33-44`) 只认网络类异常, 对 HTTP 500 不生效。
   修法: 网络层判断挪到 5xx 前面; 后台定时调用在连接失败时等网络恢复后重跑 (同模型重试, 不是换模型兜底)。

## 没核实的

- 微信会话里 async_rewake 的实际效果、api_server 建会话是否透传 project_id、换机后项目挂载能否对上: 只读了代码。
- 11/24、11/30 的网关日志已轮转, 那两次根因只能按同时出现的 DNS 错误推断。
