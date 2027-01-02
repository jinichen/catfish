# 许可说明 / License notice

鲶鱼 (Catfish) 1.3.4 起按 [Business Source License 1.1](LICENSE) 发布:

- 可以看源码、改、自己内部用 —— 包括在本单位自己的服务器上部署给本单位员工用。
- 不可以拿去对外商用: 托管成服务收费、当软件卖 / 转授权、替别人部署实施收费, 都要另外取得商业授权。
- 每个版本自首次公开起满 4 年 (最晚 2030-12-08) 自动转为 Apache License 2.0。

1.3.3 及更早的版本仍按当时的 Apache License 2.0 提供。

Catfish 1.3.4 and later are licensed under the Business Source License 1.1
(see `LICENSE`). Versions 1.3.3 and earlier were released under the Apache
License 2.0 and remain available under those terms.

## 第三方代码 / Third-party components

下面这些目录是从别处拷进来的, 按各自的原许可证, 不受本仓 LICENSE 约束:

| 目录 | 来源 | 许可 |
|---|---|---|
| `edge/hermes-plugins/hermes-weixin/` | Nous Research | MIT (目录内 LICENSE) |
| `skills/creative/huashu-design/` | alchaincyf | MIT (目录内 LICENSE) |
| `edge/tool-bridge/src/catfish_tool_bridge/data/a2ui/` 中拷自 A2UI 的目录文件 | a2ui-project | Apache 2.0 (见目录内 NOTICE.md) |
| `edge/hermes-plugins/catfish-xcatfish-user/tests/fixtures/voice_zh.silk` (只用于测试) | Google FLEURS | CC BY 4.0 |
| `fonts/opensource/` | 各字体作者 | 见目录内 README |

安装包里的语音输入小模型: [hermes-asr](https://github.com/NousResearch/hermes-asr) 与
[TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) (Apache 2.0)、Silero VAD (MIT), 许可文件随包解到 `~/.catfish/speech/`。

运行时依赖 (hermes-agent、Tauri、React、FastAPI 等) 按各自许可证分发。
