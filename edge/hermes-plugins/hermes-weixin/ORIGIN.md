# 来源

Hermes 官方微信插件, 原样拷贝, **不要改**。

- 仓库: https://github.com/NousResearch/hermes-official-plugins (子目录 `weixin/`)
- 版本: 2.0.8, commit `6458a439b842cb6242598b7bb80586befee4875d` (hermes v1.1.3 `plugin-catalog/weixin.yaml` 钉的那一版; 之前是 v1.0.8–v1.1.2 的 2.0.3 `29d4315d`, v1.0.1–v1.0.7 的 2.0.2 `53b5b5b5`, 更早是 v0.23.6–v1.0.0 的 2.0.0 `d491bd91`)
- 许可: MIT (见 LICENSE)

为什么放这里: hermes v0.23.6 起微信搬出核心, 老用户靠「启动时从 GitHub 装」迁移; 鲶鱼的规定配置关了现场安装
(`security.allow_lazy_installs: false`), 员工机也常连不上 GitHub。所以安装包自带这份, Companion 放进
`~/.hermes/plugins/weixin/` 并在 config.yaml `plugins.enabled` 里打开 (`hermes_weixin_plugin.rs`)。
核心还自带微信的老版本 hermes 上, 插件自己的 `register()` 什么都不做, 不会出现两个微信。

升级: hermes 换版本时看新版 `plugin-catalog/weixin.yaml` 的 sha, 变了就整目录换成那一版。
