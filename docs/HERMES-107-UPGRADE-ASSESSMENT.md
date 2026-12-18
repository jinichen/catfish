# Hermes v1.0.7 升级评估 (2026-12-18)

> 原钉: v1.0.6 (提交 `bfc3c81c`, Companion 1.3.33 起)。
> 评估对象: v1.0.7 (提交 `364f6582`; tag 对象是 `af27ee1f`, 不要钉它), 2026-12-18 发布。
> 结论: **可以直接换, 插件和审批提示都不用改。** 随 Companion 1.3.35 换钉。

## 这个版本是什么

补丁版, v1.0.6 之后 398 个提交、925 个文件、148 个 PR。发布说明没细写, 提到的有: 桌面端输入框的「下一句建议」
(灰字提示)、桌面端打开会话更快、本地模型选项、插件能通过带凭据的请求调 Nous Portal、客户端数据源优先从
hermes-assets 读。大头在桌面端 (`apps/`) 和测试。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| Python 依赖 | 只有 `filelock` 4.2.6 → 4.3.2 (uv.lock), 其它一样 |
| 配置 | 版本还是 59。默认值多了 4 项: `display.prompt_suggestions` (下一句建议, 默认开)、`terminal.ssh_*` 两项、`model_catalog.url` 换到 hermes-assets |
| 下一句建议会不会多花钱 | 不会。只对 `cli` / `tui` / `desktop` 三种界面生成 (`agent/prompt_suggestion.py` `_COMPOSER_PLATFORMS`); 工作台走 `api_server`、微信走 `weixin`, 都不触发额外请求 |
| 鲶鱼引用的 Hermes 模块 / 符号 (295 个) | 两版解析完全一样 (264 在, 31 个旧版退路两版都不在) |
| 插件包着 / 用到的函数 (184 个) | 签名变了 2 个, 都是末尾加了带默认值的关键字参数: `AIAgent.run_conversation(…, *, hold_silence_reply=False)`、`MessageEvent(…, _goal_round=None)`; 我们的包装都是 `*args, **kwargs` 透传, 不受影响。函数体变了 12 个: `_handle_message` (多传一个 `stop_epoch` 给收尾钩子)、`_load_cron_job_config` (取定时任务模型的写法整理, 结果一样)、`ContextCompressor` (摘要尾部处理修了一处, 我们包的 `_build_summary_prompt` 没变)、待批写入 (`write_approval`, 加了编号校验) 等。P64 包的 `_hmwa_hygiene_detached_attempt`、两处 `_run_agent`、定时投递 `_deliver_result` 都没变 |
| 危险命令清单 (`approval/detection/`) | 没变, 不用补中文原因 |
| xcatfish-user 全量测试 (含真网关委派 / 定时 / 微信补发 / 技能门禁) | 两版都是 889 过 / 62 跳过, 跳过清单一样 |
| catfish-memory | 两版都是 506 过 / 9 跳过 |
| 真网关对照 (三个鲶鱼插件 + 微信插件, 两轮流式对话, 假模型) | 发模型次数、`X-Catfish-*` 头、工具数、`display_kind` 都一样; 插件日志 143 行除路径 / 会话号 / 时间外逐行相同, 没有 `失败` / `Traceback` |
| 自带技能 | 还是 43 个, 只有 `hermes-agent` 技能的说明改了字 |
| 微信插件 | `plugin-catalog/weixin.yaml` 没变 |
| 测试过程中本机真网关 | PID 前后一样, 没碰 |

## 这次没法在离线试验台验证的

跟以前一样: 压缩 (P61) 假模型触发不到, 真微信收发没有账号。装上后看 `agent.log` 有没有插件 `失败` /
`Traceback`, 网关日志有没有 `hermes:aux:*` 的 `content=0`。
