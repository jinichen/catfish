# Hermes v1.0.4 升级评估 (2026-12-15)

> 原钉: v1.0.3 (提交 `0d114645`, Companion 1.3.23 起)。
> 评估对象: v1.0.4 (提交 `3158e077`; tag 对象是 `1afa1d53`, 不要钉它), 2026-12-13 发布。
> 结论: **可以升, 插件代码一行不用改。** 只补了一条策略 (`goals.max_turns` 保持 20), 随 Companion 1.3.25 换钉。

## 这个版本是什么

补丁版, 卷了 v1.0.3 之后合进来的 146 个 PR (480 个提交, 1,353 个文件); 详细说明跟 v1.1.0 一起出。
改动里 729 个文件在桌面端 (`apps/`), 鲶鱼不用。写出来的新东西: 语音通话的实时字幕和波形、听写开关、
桌面端的更新与登录界面、图片 / 音频 / 视频原生送给主模型 (`agent.*_input_mode`)、手动 `/compress` 在
Responses API 路线上走原生压缩、配置写入加跨进程锁、**插件自动更新默认打开**、`/goal` 轮数上限调大。
发布时上游有两项桌面端 E2E (Linux) 是放行发布的, 跟网关无关。

网关 (55 个文件)、agent (37)、存储 (16)、工具 (10)、定时任务 (3) 都动了, 所以按完整流程评估。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| Python 依赖 (`uv export --extra all`) | 两版完全一样 |
| 配置版本 | 58→59。迁移 59 只把存下来的旧默认 `voice.gpt_live.model` 换成 `gpt-live-1.1`。默认值变化: `plugins.auto_apply` false→**true**、`goals.max_turns` 20→**250** (都见下); 新增 `agent.audio_input_mode` / `video_input_mode` (auto)、`runtime.disk_reserve_mb` (16)、`worktree_min_free_gb` (2)、`security.require_https_downloads` (false, 自愿开) |
| 鲶鱼代码引用的 Hermes 模块 / 符号 (xcatfish-user、catfish-memory、tool-bridge、微信插件、catfish-policy) | 两版解析结果完全一样 |
| 插件包着的函数 (按函数体 AST 比) | 变了两个: `APIServerAdapter._create_agent` 把选模型 / 选凭据那段搬进 `api_server_request_options.resolve_agent_runtime` —— 它在函数里现取 `gateway.run._resolve_runtime_agent_kwargs` / `_resolve_gateway_model`, P39 和选模型的包装照样生效, 没有模块级的旧引用; `GatewayAgent.run_conversation` 多了一个「附件读不了就不发」的分支。其余 (`_handle_message` / `_run_agent` / `run_job` / `append` / `_build_summary_prompt` / `read_conversation` 等) 都没变 |
| 固定签名的包装 (`sigs.py`) | 两版签名一样 |
| xcatfish-user 全量测试 (含真网关: 委派 / 定时 / 微信补发 / P12·P40 真库 / P55 / P59 / 技能门禁) | 两版都是 946 过 / 5 跳过, 跳过的是同样 5 条 (浅克隆取不到基准提交) |
| catfish-memory | 两版都是 506 过 / 9 跳过 |
| 真网关对照 (三个鲶鱼插件 + 微信插件 + 工作台两轮流式对话, 假模型) | 除端口和耗时外完全一样: 发给模型 9 次、`X-Catfish-*` 头、工具数、员工消息 `display_kind`; 插件日志 148 行逐行相同, 无 `失败` / `Traceback` |
| P58 中文语言包 | 没有差异 |
| 自带技能 | 43 个, 没增没减 |
| 微信插件 | `plugin-catalog/weixin.yaml` 还是 2.0.2 (`53b5b5b5`), 不用换。目录里别的插件 (langfuse、tripo 等) 换了版本, 新增 agentread / warlock, 我们都不装 |
| 压缩 | `conversation_compression` 只加了「原生压缩检查点」的豁免和手动 `/compress` 的原生路线, 都只对 Responses API 的路线生效; 鲶鱼走 chat completions, 碰不到。`compression.prepare_ahead` 仍由 1.3.23 的策略保持关 |
| 测试过程中本机真网关 | `ai.hermes.gateway` / `com.catfish.gateway` 前后 PID 一样, 没碰 |

## 要改的

1. **`goals.max_turns` 保持 20 (没配才补)。** `/goal` 是「目标没达成就自动续跑」: 每轮结束由辅助模型判断是否完成,
   没完成就再跑一轮, 判断失败按「没完成」算。上游把上限从 20 调到 250。对鲶鱼, 250 轮意味着一个判不出
   「已完成」的目标会一直烧中央模型, 跟 12/08 给帮手轮数加上限是同一个理由。保持 20: 到了自动暂停,
   员工 `/goal resume` 再续; 运维有意配过的值不动。
2. 钉版本四个文件换成 1.0.4 / `3158e077`。

## 不用改的 (查过)

- **插件自动更新 (`plugins.auto_apply`) 默认开**: 鲶鱼一直把它强制写成 false (`hermes_policy_config.rs` 的 ENFORCED),
  每次启动校正, 员工机上不会自己去网上更新插件。
- **音频 / 视频原生送模型**: auto = 模型目录说支持才直接送, 否则跟以前一样留路径说明给工具。鲶鱼的模型走中央的
  自定义端点, 没有目录信息, 行为不变。语音消息照旧走转写。
- **`_create_agent` 的改动**: API 会话的轮次从 0.23 起不经过它 (见 `plugin_api_turn.py`), 且新的取法是现取, 不受影响。

## 这次没法在离线试验台验证的

跟以前一样: 压缩 (P61) 假模型触发不到, 真微信收发没有账号。装上之后看 `agent.log` 有没有插件 `失败` /
`Traceback`, 网关日志有没有 `hermes:aux:*` 的 `content=0`。
