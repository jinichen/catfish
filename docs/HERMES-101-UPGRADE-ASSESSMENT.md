# Hermes v1.0.1 升级评估 (2026-12-11)

> 现钉: v1.0.0 (提交 `2e0157dd`, Companion 1.3.6 起)。评估对象: v1.0.1 (提交 `1432f26b`; tag 对象是 `64b4feac`, 不要钉它), 2026-12-11 发布。
> 12/11 定升: 下面两处已改, 随 Companion 1.3.17 换钉到 v1.0.1。
> 结论: **可以升, 改动很小 —— 一处插件补丁要改 (P39 包装要转参数), 带的微信插件换成目录里新钉的 2.0.2;
> 其余全部对得上。** 换钉时按惯例重打资源、跑离线安装 e2e 和 Windows MSI。

## 这个版本是什么

补丁版, 卷了 1.0.0 之后合进来的约 311 个 PR (1,481 个提交, 3,044 个文件); 发布说明故意不展开, 详细说明跟 v1.1.0 一起出。
写出来的新东西大多是 Desktop / TUI / 网页端 (MCP 安装管理、更新通道选择、设置页、侧栏样式等), 鲶鱼都不用。
对我们有意义的一条: `gateway.api_port` 可以钉私有监听端口 (默认 0 = 跟以前一样随机), 我们不用配。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| Python 依赖 (`uv.lock`) | 只有 vercel 0.12.0→0.7.2 (连带少了 semver / vercel-blob 等), 它不在 `--extra all` 里, 我们不装; 其余完全一样 |
| 配置版本 | 都是 57, 没有新迁移。默认值只差 4 处: `gateway.api_port: 0` (新)、`auxiliary.voice_chat.reasoning_effort` "none"→""、`x_search.provider: null` (新)、`tools.tool_search.defer` 去掉 `manage_connections` (我们本来就关了 connections) |
| 会话库表结构 | 一样 (表 / 索引 / 加列都没变) |
| API server 路由 | 一样 (39 条) |
| 鲶鱼代码引用的 Hermes 模块 / 符号 (xcatfish-user、catfish-memory、tool-bridge、微信插件、catfish-policy, 151 处) | 两版解析结果一样 (145 能解析; 6 处是微信旧路径兜底, 1.0.0 上本来就不在) |
| 插件包着的函数 (按函数体 AST 比) | 改了的: `_resolve_runtime_agent_kwargs` (**加了参数, 见下**)、`APIServerAdapter._run_agent` (末尾加 `stop_on_cancel=False`, 我们的三层包装都是 `*args, **kwargs`, 不受影响)、`_apply_client_headers_for_base_url` (路由头为空时不覆盖; 我们在原函数之后盖头, 不受影响)、`run_job` (改成按 `job_executes_in_gateway` 判断)、`run_conversation` 两处小改 |
| 固定签名的包装 (19 个, 不是 `*args, **kwargs` 的那些) | 逐个对了被包函数在两版上的签名: 只有 `_resolve_runtime_agent_kwargs` 变了, 其余一样 |
| xcatfish-user 全量测试 (含真网关: 委派 / 定时 / 微信补发 / P12·P40 真库 / P55 / P59 / 技能门禁) | 1.0.0: 847 过 / 61 跳过; 1.0.1: 847 过 / 61 跳过, **跳过清单逐条一样** (pyflakes 没装、浅克隆取不到基准提交) |
| catfish-memory | 两版都 506 过 / 9 跳过 |
| 真网关对照 (三个鲶鱼插件 + 微信插件 + 工作台两轮流式对话, 假模型) | 两版完全一样: 启动到 `delayed install ✓` 都是 6 秒; 发给模型 9 次、带的 `X-Catfish-*` 头、每次工具数 (17)、员工消息 `display_kind` 一样; 插件日志 147 行, 去掉路径 / 端口后没有差别; 没有 `失败` / `Traceback` |
| P58 中文语言包 | 177 条, 两版一样 |
| 自带技能 | 还是 44 个, 名单没变 (`check-hermes-bundled-skills.py` 两版都过), 只改了说明文字 |
| 测试过程中本机真网关 | `ai.hermes.gateway` / `com.catfish.gateway` 前后 PID 一样, 没碰 |

## 要改的

1. **P39 (Codex 登录跳过 / 跨通道保险) 的包装要把参数转过去。** 1.0.1 起网关在「会话 /model 覆盖没带 provider」或
   「频道配了模型」时调 `_resolve_runtime_agent_kwargs(target)` (`gateway/run_turn_prepare.py`); P39 的包装是无参函数,
   在真 1.0.1 上一调就 `TypeError: takes 0 positional arguments but 1 was given`, 那一轮整个失败。这条路是消息平台
   (微信) 走的, 工作台走 API server 不经过; 全量测试和真网关对照都没走到, 是按函数体 diff 查出来的。
   改法: 包装改成 `(*args, **kwargs)`, 三处 `original()` 都原样转参数。在 1.0.0 上无害 (原函数不收参数时调用方也不传)。
   回归测试 `tests/test_p39_passes_runtime_args.py` (旧代码 3 条红, 改后全绿); 在真 1.0.1 的 `gateway.run` 上也核对过。
2. **带的微信插件换成 2.0.2。** 1.0.1 的 `plugin-catalog/weixin.yaml` 从 `d491bd91` (2.0.0) 换成 `53b5b5b5` (2.0.2)。
   `ORIGIN.md` 定的规矩是跟着目录换。2.0.2 是 12/08 的一批修复, 对我们有用的: 会话过期标成可重试的致命错误,
   让重连自己恢复 (原来会一直「已连接」但收不到消息); 消息 id 去重落盘, 重启后不再重复处理;
   媒体下载中断能恢复, 失败会报出来; 引用回复带上 `[引用: …]` 前缀; 语音 SILK 转 WAV 再听写 (要 `pilk`,
   没装时照旧保留原 .silk, 只打一行警告); 原生语音才算听写, 音频文件仍按附件处理。
   两版插件在 1.0.0 / 1.0.1 核心上都跑过它自己的测试: 2.0.0 75 过; 2.0.2 117 过 / 3 跳过 (要核心的新字段
   `media_is_voice`, 两个核心都还没有)。我们包的 `send` / `_process_message` 签名没变。上游这次给 `/approve`、`/deny`
   的重复回答开了口子, 我们员工回的是「1 / 2」, 内容去重的键还是 `content:<发送人>:<md5>`, P56 照常生效。

这两处都是插件 / 安装包内容 → 跟换钉一起升 Companion 版本号。

## 换钉时做

- `.hermes-git-commit` 填**提交** `1432f26bd6df5474ce36fb3c77acf4555de283c7` (不是 tag 对象 `64b4feac`), 其余钉版本的地方同步。
- `edge/hermes-plugins/hermes-weixin/` 整目录换成 `53b5b5b5` 的 `weixin/` (不带 tests / pytest.ini, 跟现在一样), 改 `ORIGIN.md`。
- 重打 `build-mac-resources.sh` 两个架构, 跑 `hermes_install_native::e2e` (新装 + 从 1.0.0 原地升级, 旧运行时用当前
  `resources/mac-aarch64` 的副本); 推分支跑 `build-windows-msi.yml`。
- 装上后照例: `agent.log` 无插件 `失败` / `Traceback`; 网关日志 `hermes:aux:*` 没有 `content=0`;
  `select display_kind,count(*) from messages where role='user' group by 1` 跟升级前一样; 微信收发各试一条。

## 试验台

会话 scratchpad `h101/`: v1.0.1 源码 + venv (`uv export --extra all` + hermes-extra-packages + pytest), `src-100` 链到
`h100/` 的 1.0.0; `run_suite.sh` (两版全量)、`sigs.py` (被包函数签名对照)、`probe.py` + `fake_llm.py` (真网关对照)、
`p58.py` (语言包)、`wx/` (官方插件两个提交)。1.0.1 源码存成 `/tmp/hermes-codeload-1432f26b.tgz`
(不要用 `catfish-hermes-src-*` 这个名字, 会污染打包缓存)。
