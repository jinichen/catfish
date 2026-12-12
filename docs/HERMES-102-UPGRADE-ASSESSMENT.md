# Hermes v1.0.2 升级评估 (2026-12-12)

> 现钉: v1.0.1 (提交 `1432f26b`, Companion 1.3.17 起)。评估对象: v1.0.2 (提交 `750c82d8`; tag 对象是 `1b2bfa83`, 不要钉它), 2026-12-10 发布。
> 结论: **不换钉。** v1.0.2 对鲶鱼用到的部分零改动, 换钉只会白走一轮升版本 + 重打 Mac / Windows 包 + 安装升级 e2e。
> 它的内容随下一个有实质改动的版本 (v1.1.0 之类) 一起带进来; 到时从 v1.0.1 直接对比。

## 这个版本是什么

补丁版: 补上 v1.0.1 没出的桌面端安装包 (macOS / Windows / Linux), 外加 1.0.1 之后合进来的修复。
v1.0.1 → v1.0.2 一共 57 个提交、106 个文件, 其中 74 个在 `apps/desktop` (Hermes 自己的桌面 App)。

## 查了什么、结果

| 项 | 结果 |
|---|---|
| 整棵源码树逐文件比 (去掉 `apps/desktop`、`apps/docs`) | 改的只有: `hermes_cli/` 里备份 / 导入 (`backup*.py`、`home_data_layout.py`)、命令行聊天界面 (`cli_*_mixin.py`、`cli_modern_layout.py`)、NixOS 容器模式 (`main_container.py`、`config.py` 的 `get_container_exec_info`、`_startup_fast.py`)、`cloud_agents/transfer.py`、`main.py` 一行; 另有 `nix/`、`scripts/releases/`、测试 |
| `gateway/`、`cron/`、`agent/`、`tools/`、会话库、插件接口 | 一个文件都没动 |
| Python 依赖 (`uv.lock` / `pyproject.toml`) | 没动; 两版 venv 的 `uv pip freeze` 只差 hermes 自己的路径 |
| 配置 | 版本号没变; 默认值只多了 `display.answer_wrap: "word"` (命令行聊天用) |
| 自带技能 (`skills/`) | 没动 |
| 容器模式新读的 `/etc/hermes/container-mode` | 只有 NixOS 模块会写; 员工的 Mac / Windows 上没有, `hermes gateway run` 行为不变 |
| 鲶鱼代码有没有用到改过的东西 (edge / plugins / scripts / central 搜 `hermes_cli.backup*`、`main_container`、`get_container_exec_info`、`hermes import` 等) | 没有 |
| 固定签名的包装 (`sigs.py`) | 两版一样 |
| xcatfish-user 全量测试 (含真网关测试) | 1.0.1: 889 过 / 62 跳过; 1.0.2: 889 过 / 62 跳过, 跳过清单逐条一样 (pyflakes 没装 57、浅克隆取不到基准提交 5) |
| catfish-memory | 两版都 506 过 / 9 跳过 |

## 什么时候再看

下一个改到 `gateway/`、`cron/`、`agent/`、`tools/`、依赖或配置版本的发布, 照 [HERMES-101-UPGRADE-ASSESSMENT.md](HERMES-101-UPGRADE-ASSESSMENT.md) 的整套做 (含 `sigs.py`、真网关对照、自带技能核对)。
