# Hermes v1.0.8 升级评估 (2026-12-21)

> 原钉: v1.0.7 (提交 `364f6582`, Companion 1.3.35 起)。
> 评估对象: v1.0.8 (提交 `a6a70598`; tag 是注释 tag 对象, 不要钉它), 2026-12-20 发布。
> 结论: **能换, 但不是零改动。** 不改的话鲶鱼主插件整个加载不上 (见下面第一条)。改了 5 处, 随 Companion 1.3.37 换钉 (1.3.36 提交后打包时才发现第 5 条, 没出包)。

## 这个版本是什么

汇总补丁版, v1.0.7 之后 2058 个提交、2159 个文件、416 个 PR。发布说明提到: 共享项目、强调色、定时任务错开启动
(`jitter_seconds`)、webhook 排队、shell 钩子能唤醒会话、流式输出和搜索变快。配置版本 59 → 60。

## 必须改的

1. **插件静态自检误报, 整个 xcatfish-user 拒绝加载。** `gateway/response_filters.py` 的
   `INTERNAL_NOTIFICATION_DISPLAY_KIND` 挪到 `session_rules/display_kinds.py`, 原文件改成
   `from session_rules.display_kinds import (...)` 再导出。运行时名字还在, 但 `plugin_verify.py` 只认
   `NAME =` 赋值, 报「缺失」, 按「不允许半加载」整个插件不装。后果: 员工消息被存成 `internal_notification`、
   请求不带 `X-Catfish-*` 头 (中央网关认不出来源/用户)、审批中文化、微信补发等全部失效, 而且对话照样能回, 不看
   `agent.log` 发现不了。改法: 静态检查也认模块顶层 `from X import NAME` (含 `as` 别名); 函数里的 import 不算。
   测试 `test_verify_reexport.py`。
2. **「始终允许」碰上新的 `browser_exec` 闸。** `check_execute_code_guard(code, env_type, has_host_access=False,
   tool="execute_code")`: `tools/browser_use_cli.py` 也走这道闸 (`tool="browser_exec"`, 自己的批准键), `code`
   还可能是要问人时才调用的函数。P59 的包装原来把它当 execute_code 的字符串脚本处理。现在只有
   `tool == "execute_code"` 且 `code` 是字符串时才按「始终允许」走, 其它原样交给 hermes; 包装也不去调用传进来的
   函数。鲶鱼规定配置关了 `browser` 工具集, 实际碰不到, 但不能留错。测试加在 `test_p59_always_means_always.py`。
3. **断网等待默认 6 小时 → 鲶鱼设 0。** 新配置 `agent.offline_wait_minutes` (默认 360): 连接类失败且第一跳
   (代理, 否则 base_url 的主机) TCP 连不上时, 这一轮挂起最多 6 小时, 只发一句英文「🌐 Waiting for network」。
   鲶鱼的第一跳是本机 Companion 代理 `127.0.0.1`, 它连不上时微信、定时任务会默默等 6 小时。
   `hermes_policy_config.rs` 缺这项时写 0 (= v1.0.7 的行为, 失败照常报), 员工自己改过的不动。
4. **随包微信插件 2.0.2 → 2.0.3** (`plugin-catalog/weixin.yaml` sha `53b5b5b5` → `29d4315d`), 整目录换成官方
   那一版。改动: 发送失败分「确定没送到」和「不知道送到没有」(后者不再换 client_id 重发, 免得重复)、大附件分块
   加密 (原来 386 MB 附件能把 2 GB 内存的机器撑爆)、上传失败重试、过期的 context_token 会清掉、凭据文件 0600。
   我们包的 `WeixinAdapter.send`、`_api_get`、`save_weixin_account` 都还在; 微信补发认的
   `session not ready` 文字没变。官方 213 个测试在 v1.0.8 上 213 过 / 3 跳过。

5. **离线包的构建后端** (评估时又漏查了, 0.23.2 那次一样是打包时才撞上): 上游 `pyproject [build-system]`
   `setuptools` 84.1.0 → 84.2.1, `build_hermes_wheelhouse.py` 的 `BUILD_BACKEND` 逐字核对它, 跟着改。
   以后评估把 `[build-system]` 列进必查项。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| 构建后端 `[build-system]` | setuptools 84.1.0 → 84.2.1 (见上第 5 条), wheel 还是 0.48.0 |
| Python 依赖 | 一批小版本 (certifi、pydantic 2.14.4、packaging、Markdown、tzdata、browser-harness 0.1.16 等) 和可选组件版本; 值得一提的是 `nemo-relay` 0.11 → 1.0 (只在 macOS arm64 装, 说明写明没有网络上报) |
| 配置 | 版本 59 → 60。新增 `agent.offline_wait_minutes` (见上)、`compression.context_hard_ceiling_seconds` (默认 0 = 关); v60 迁移把 `lsp.enabled` 改成关、`lsp.install_strategy` 改成 manual —— 鲶鱼不配 LSP, 无影响 |
| 鲶鱼引用的 Hermes 模块 / 符号 (295 个) | 两版解析一样 (264 在, 31 个旧版退路两版都不在) |
| 插件包着 / 用到的函数 (184 个) | 签名只变了 `check_execute_code_guard` (见上第 2 条)。函数体变了的有 `ContextCompressor`、`MemoryManager`、`cron.jobs.update_job` (加 `jitter_seconds`)、`cron.scheduler.run_job`、`GatewayRunner`、`_handle_active_session_busy_message`、`hydrate_profile_secret_sources`、`AIAgent.run_conversation` 等; 我们的包装都是透传, 两版测试结果一致 |
| 危险命令清单 (`approval/detection/`) | 没变, 不用补中文原因。`approval/gate.py` 多了 `browser_exec` 闸 (见上) |
| xcatfish-user 全量测试 (含真网关委派 / 定时 / 微信补发 / 技能门禁) | 改之前 v1.0.8: 1 失败 + 3 错误 (插件没装上)。改之后两版都是 891 过 / 62 跳过 (比上次多的 2 个是新加的 P59 测试) |
| catfish-memory | 两版都是 506 过 / 9 跳过 |
| 真网关对照 (三个鲶鱼插件 + 微信插件, 两轮流式对话, 假模型) | 改之前 v1.0.8 不带 `X-Catfish-*` 头、员工消息 `display_kind` 变成 `internal_notification`; 改之后发模型次数、头、工具数、`display_kind` 和 v1.0.7 一样。插件日志多一行 (P59 也替换了 `tools.browser_use_cli` 里的引用)、语言包 180 → 181 条, 其余除路径/时间/线程名外逐行相同, 没有 `失败` / `Traceback` |
| 对照跑了 4 次, 有 1 次 | 网关启动时 hermes 自己报 `Failed to enumerate resume-pending sessions: database is locked` (WARNING 带 Traceback, 在 `gateway/run_restored_delivery.py` 读投递账本时撞上自己的写锁)。另外 3 次没有; 只影响「启动时接着投上次没投完的」这一步, 新装的机器没有欠投。报错栈里没有鲶鱼插件的代码, 记一笔, 装上后日志里偶尔看到不用慌 |
| 自带技能 | 还是 43 个, 只有 microsoft-office / pdf 两个技能说明改了字 |
| 测试过程中本机真网关 | PID 前后一样, 没碰 |

## 这次没法在离线试验台验证的

跟以前一样: 压缩 (P61) 假模型触发不到, 真微信收发没有账号。装上后看 `agent.log` 有没有插件 `失败` /
`Traceback` / `verify (静态) fail`, 网关日志有没有 `hermes:aux:*` 的 `content=0`。

教训: 这次「对话照样能回」但主插件整个没装, 只有对照 `X-Catfish-*` 头和 `agent.log` 才看得出来。升级评估
必须看真网关日志, 不能只看测试有没有红。
