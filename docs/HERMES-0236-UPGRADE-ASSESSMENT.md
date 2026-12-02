# Hermes v0.23.6 升级评估与适配 (2026-12-02)

> 原钉: v0.23.5 (`a428f534`)。新钉: v0.23.6 (提交 `a6d60eda`; 注意 `da946250` 是 tag 对象, 不是提交, 钉错过一次), 2026-12-02 发布。随 Companion 1.2.297 发。
> 结论: **不能原样升，适配后可以升**。微信搬出了核心，要我们自己带上；其余的改动都由上游的兼容层接住了，或者已经改好。

## 这个版本是什么

名义上是补丁版，实际是 586 个 PR、2,533 个提交的合集，主要改了两件事:

1. **大搬家**：很多模块换了位置，旧路径留了自动生成的转接文件 (shim)。权威对照表在 `hermes_agent/compat/moves.py` 的 `MOVES`，
   比如 `tools.approval` → `approval.gate`、`tools.delegate_tool` → `agent.subagents.spawn`、`toolsets` → `tools/toolsets.py`。
2. **微信、钉钉、企业微信、飞书、QQ 移出核心**：改成官方插件 (NousResearch/hermes-official-plugins)。老用户在网关启动时
   由 `hermes_cli/left_core_migration/` 从网上装。但它遵守 `security.allow_lazy_installs`，而鲶鱼的规定配置把这项关了，
   员工机也常连不上 GitHub。**不处理的话，升级后微信就断了。**

## 改了什么

| 问题 | 处理 |
|---|---|
| 微信不在核心里了，迁移器又不让装 | 官方微信插件原样放进 `edge/hermes-plugins/hermes-weixin/` (v2.0.0, `d491bd91`, MIT, 见 ORIGIN.md)。新增 `hermes_weixin_plugin.rs`：烘焙进 Companion，同步到 `~/.hermes/plugins/weixin/`，并在 `plugins.enabled` 里加上 `weixin` (员工显式关掉的不强开)，专家机器人 profile 里已有的副本一起刷新。目录名必须是 `weixin`，迁移器看到它就不再去装。 |
| 自检 `plugin_verify` 找不到微信适配器、旧模块路径 | 先查 `MOVES`，再顺着转接文件找到真文件；微信按 核心 / 内置插件 / `$HERMES_HOME/plugins/weixin` / 主 home 依次找，都没有只警告不判失败 |
| tool-bridge `wechat_push` (Windows 提醒推微信) 的两条导入路径都没了 | 加第三条：把 hermes home 里装的微信插件当包导入 (`_catfish_weixin_plugin`)，profile 里跑时也看主 home |
| `weixin_compat.function` 兜底导入同样失效 | 同样加上从插件目录导入 |
| P58 中文语言包：新条目「显示 Docker 出站代理状态」被换成「出站小鲶」 | `slash.folded.status-egress` 加进不换「代理」的名单 |
| 测试里写死的旧路径 / `Platform.WEIXIN` | 定时投递驱动、P25、P55、委派测试的跳过条件改成新旧路径都认；微信补发驱动在核心没微信时像 Companion 一样装上插件，用 `Platform("weixin")` |

## 查了什么、结果

| 项 | 结果 |
|---|---|
| 插件引用的 Hermes 模块 / 符号 (93 处) | 新版全部能解析 (经转接文件)，只有微信旧路径不行，已按上面处理 |
| 插件包着的 21 个函数 | 17 个没变；`_run_agent` 只改了导入路径 (转接文件接住)；`_resolve_delivery_targets`、`_handle_message`、`_build_summary_prompt` 有重构，相关的真网关测试两版都过 |
| 危险命令清单 (`DANGEROUS_PATTERNS`，现在在 `approval/detection/patterns.py`) | 中文翻译没有缺口 |
| `hermes-weixin` 工具集 | 上游退役成 `RETIRED_CORE_BUNDLES`，展开的 41 个工具两版完全一样，Companion 写的 `platform_toolsets.weixin` 不用改 |
| Python 依赖 (`uv.lock`) | 去掉了钉钉一族 (alibabacloud-*、dingtalk-stream、apscheduler、tzlocal) 和 playwright/greenlet/pyee (我们在 hermes-extra-packages 里自己钉了 playwright 1.64.0，照样装)；pywinpty 3.1.0 → 3.1.2 (仅 Windows)。我们的代码没用到被去掉的包 |
| xcatfish-user 全量测试 (含真网关：委派 / 定时 / 微信补发 / P12·P40 真库 / P55 / P59 / 技能门禁) | 两版都 **899/899** (含新加的 P58 测试)，一条不跳过 (委派那 3 条原来因为文件搬家在新版上被跳过，修了跳过条件后真跑通过) |
| catfish-memory | 两版都 507 过 + 同一条老失败 (树外链接，与版本无关) |
| tool-bridge `test_wechat_push` | 12 过 (含新加的 2 条插件导入测试) |
| Companion Rust | 961 过 (含新加的 4 条微信插件测试) |
| 真网关运行日志对照 (三个鲶鱼插件 + 微信插件 + 工作台两轮对话) | 鲶鱼插件日志 101 行，去掉路径后只差 P58 条数 178 → 177 (上游删了心跳 / 飞书的词条，加了 `/backup`；修掉「出站小鲶」后是 176)；P28 / P56 / P60 微信补丁都打在网关真正用的 `hermes_plugins.weixin.adapter` 上；启动到 `delayed install ✓` 两版都 6.0 秒；员工消息 `display_kind` 两版一样 |
| 迁移器会不会去网上装 | 断网 (socket 全拦) 跑 `recover_at_startup`：插件在、`allow_lazy_installs: false` 时什么都不装、不报错 |
| 插件装在 0.23.5 核心上 | 能导入，自己打日志说核心还带微信、保持不动，网关照用内置的那份 —— 不会出现两个微信 |
| 测试过程中本机真网关 | 前后 PID 一样 (17652)，没碰 |

## 已知、不处理

- 钉钉 / 企业微信 / 飞书 / QQ 也搬出了核心，但鲶鱼不支持这些通道，没带它们的插件。谁手工配过，升级后会停 (日志里有上游的安装提示)。
- 上游的空闲压缩 `compression.idle_compact_after_seconds` 默认仍是 0，保持关，不然跟 P61 重复压缩。

## 装上后要看的

- `agent.log`：`delayed install ✓`；没有插件 `失败` / `Traceback`；`P28: 微信补丁打在 hermes_plugins.weixin.adapter 上`。
- 网关状态里 `weixin` 是 connected；员工微信发一句话能回。
- `plugins/weixin/` 在，`config.yaml` 的 `plugins.enabled` 里有 `weixin`。
- P61 空闲压缩照常 (网关日志 `hermes:aux:*` 没有 `content=0`)。

## 下次升级

- 看新版 `plugin-catalog/weixin.yaml` 钉的 sha，变了就把 `hermes-weixin/` 整目录换成那一版 (不要改里面的文件)。
- 新路径以 `hermes_agent/compat/moves.py` 为准；上游说转接文件会在以后的版本删掉，到时候 `plugin_verify` 会报出来。
