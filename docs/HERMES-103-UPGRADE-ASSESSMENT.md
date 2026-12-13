# Hermes v1.0.3 升级评估 (2026-12-13)

> 原钉: v1.0.1 (提交 `1432f26b`, Companion 1.3.17 起; v1.0.2 只动桌面端, 没换钉)。
> 评估对象: v1.0.3 (提交 `0d114645`; tag 对象是 `be3ead9c`, 不要钉它), 2026-12-12 发布。
> 结论: **可以升, 插件代码一行不用改。** 只做了三处随版本的调整 (下面「要改的」), 随 Companion 1.3.23 换钉。

## 这个版本是什么

补丁版, 卷了 v1.0.2 之后合进来的约 372 个 PR (1,660 个提交, 2,366 个文件); 详细说明跟 v1.1.0 一起出。
写出来的新东西大多是语音 (Gemini 听写、Grok / ElevenLabs 实时语音)、桌面端、TUI, 鲶鱼都不用。
跟我们有关的两条: **压缩摘要提前在后台准备 (`compression.prepare_ahead`) 默认打开了**; 文件类工具搬进
`tools/builtin/files/` (旧路径有 shim)。发布时上游有一项桌面端 E2E 测试是放行发布的, 跟网关无关。

和 v1.0.2 不同, 这次网关 (68 个文件)、agent (44)、工具 (45)、定时任务 (2)、存储 (7)、依赖、配置版本都动了,
所以按完整流程评估。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| Python 依赖 (`uv.lock`) | av 18.1.0→18.1.1; 新增 hypothesis / sortedcontainers (测试用)。其余一样 |
| 配置版本 | 57→58。迁移 58 只管语音 (`voice.voice_chat_mode` 老配置保持 chained)。默认值变化: `compression.prepare_ahead` false→**true** (见下)、`codex_responses_native` false→"auto" (Codex 用, 我们不用)、`display.answer_wrap` 新增, 其余都是语音 / 听写 |
| 鲶鱼代码引用的 Hermes 模块 / 符号 (xcatfish-user、catfish-memory、tool-bridge、微信插件、catfish-policy) | 两版解析结果完全一样。这次搬走的 `tools.file_operations*` / `tools.fuzzy_match` 等我们没引用 |
| 插件包着的函数 (按函数体 AST 比) | 只有 `_hmwa_hygiene_detached_attempt` 变了: 会话卫生压缩接手活 agent 已准备好的摘要 (`hand_over`), 结束时释放 (`release_for_agent`)。P64 的包装是 `*args, **kwargs` 原样转, 不受影响。`run_conversation` / `_run_agent` / `run_job` / `append_message` 等都没变 |
| 固定签名的包装 (`sigs.py`) | 两版签名一样 |
| xcatfish-user 全量测试 (含真网关: 委派 / 定时 / 微信补发 / P12·P40 真库 / P55 / P59 / 技能门禁) | 同一份插件代码: 1.0.1 和 1.0.3 都是 951 条; 1.0.3 venv 装了 pyflakes, 946 过 / 5 跳过, 跳过的 5 条是「浅克隆取不到基准提交」, 1.0.1 上同样跳过 |
| catfish-memory | 506 过 / 9 跳过, 跟 1.0.1 一样 |
| 真网关对照 (三个鲶鱼插件 + 微信插件 + 工作台两轮流式对话, 假模型) | 除版本号外完全一样: 启动时间、发给模型的次数、`X-Catfish-*` 头、工具数、员工消息 `display_kind`, 插件日志无 `失败` / `Traceback` |
| P58 中文语言包 | 多出 3 条语音相关的翻译 (实时语音审批 / 监督模式), 我们不用 |
| 自带技能 | 44→43: 上游删了 `google-workspace`, 没有新技能 |
| 微信插件 | `plugin-catalog/weixin.yaml` 还是 2.0.2 (`53b5b5b5`), 不用换 |
| 测试过程中本机真网关 | `ai.hermes.gateway` / `com.catfish.gateway` 前后 PID 一样, 没碰 |

## `compression.prepare_ahead` 为什么先关

1.0.3 起默认开: 对话快到压缩阈值时, 后台另起一路先把下一次的摘要写好, 真到阈值时直接拼上。
上下文变量会带进那条线程 (员工头照常带)。但:

- 鲶鱼的 P61 已经在员工空闲时压缩, 这条再开就是多一路后台摘要调用, 没用上就白花;
- 这是新路, 离线试验台的假模型触发不到压缩 (之前 P61 也一样, 只能靠生产日志), 过去 P61 / P61b / P61c
  三次静默出错都出在压缩这一块。

所以 `hermes_policy_config.rs` 在没配时写 `compression.prepare_ahead: false`, 行为跟 1.0.1 一样;
运维要开可以自己配成 true, 不会被改回去。以后想开, 先在生产机看一段时间 `compaction-prepare` 的日志再定。

## 要改的 (都已改)

1. `.hermes-git-commit` = `0d1146454c1f98757ec420f14ab480c29dc8367e`, `.hermes-git-tag` = `v1.0.3`, `.hermes-target-version` = `1.0.3`。
2. `hermes-bundled-skills.txt` 删掉 `google-workspace`, 核对版本写成 1.0.3。
3. `hermes_policy_config.rs`: `compression.prepare_ahead` 没配才补 false (带 Rust 测试)。

## 换钉时做

- 重打 `build-mac-resources.sh` 两个架构, 跑 `hermes_install_native::e2e` (新装 + 从 1.0.1 原地升级, 旧运行时用
  1.3.22 打包时的 `resources/mac-aarch64` 副本); 推 main 跑 `build-windows-msi.yml`。
- 装上后照例: `agent.log` 无插件 `失败` / `Traceback`; 网关日志 `hermes:aux:*` 没有 `content=0`;
  `select display_kind,count(*) from messages where role='user' group by 1` 跟升级前一样; 微信收发各试一条。

## 试验台

会话 scratchpad `h101/`: `src-103` (v1.0.3 源码 + venv: `uv export --extra all` + hermes-extra-packages + pytest /
pytest-asyncio / pyflakes)、`run103.sh` (venv、签名、函数体、模块引用、技能、语言包、两套测试、真网关对照一次跑完)。
源码包存成 `h101/hermes-codeload-0d114645.tgz` (不要用 `catfish-hermes-src-*` 这个名字, 会污染打包缓存)。
