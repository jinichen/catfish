# A2UI basic catalog v1

`basic_catalog_v1.json` 原样拷自 https://github.com/a2ui-project/a2ui `catalogs/basic/v1/catalog.json`
(commit 3ed9601, 2026-11-13), Apache License 2.0。

`catfish_catalog_v1.json` 是从它派生的鲶鱼目录 (`a2ui_catalog.py` 生成: 留 12 个基础组件 + 邮件卡 / 日程卡 /
待办项 / 文件卡 4 个自定义组件, 去掉 openUrl, 说明里的例子换成我们的目录 id、Image 换成 Text)。
对话卡片 (`a2ui_card.py`) 用鲶鱼目录生成给模型的提示词、校验模型写的卡片; Companion 的基础组件用 `@a2ui/web_core`
里同一份基础目录的实现, 自定义组件自己画 (companion-app/src/tabs/Chat/catfishCardComponents.tsx)。两边组件名单一致
(a2ui_catalog.component_names / companion-app/src/lib/a2uiCard.ts CARD_COMPONENTS, 测试对着查)。
升级 A2UI 时: 换 basic_catalog_v1.json → `python -m catfish_tool_bridge.a2ui_catalog` 重新生成 → Companion 一起升。

# A2UI VegaChart catalog v1 (11/16 数据图表)

`vegachart_catalog_v1.json` 原样拷自同一仓库的官方扩展目录 `catalogs/vegachart/v1/catalog.json`
(commit 3a64be7, 2026-10-22), Apache License 2.0。只有一个组件 `VegaChart` (spec = Vega-Lite 图表描述, height = 高度)。
鲶鱼目录把它并进来 (`a2ui_catalog.py` CUSTOM_COMPONENTS, 属性跟上游一致, tests/test_a2ui_chart.py 对着查),
出卡 / 改卡时 `a2ui_chart.py` 再查一遍 (只认 Vega-Lite、数据写在卡里、不许 url / href / image)。
上游的 TypeScript 渲染包 (`typescript/catalogs/vegachart`, Lit 版) 没发到 npm; Companion 照它的做法用 vega-embed 写了 React 版
(companion-app/src/tabs/Chat/VegaChart.tsx: 动态加载、SVG、不要操作菜单、表达式走 vega-interpreter、loader 全拒)。
升级时: 换这个文件 → 核对 VegaChart 属性 → `python -m catfish_tool_bridge.a2ui_catalog` 重新生成。

# 11/24 升级: a2ui-agent-sdk 0.12.1 / a2ui-core 0.7.1, Companion @a2ui/react + @a2ui/web_core 0.16.1
基础目录和 VegaChart 目录在 python/a2ui-core/v0.7.1 这个 tag 上跟这里的拷贝逐字相同, 没换。
同一张卡新旧 SDK 编出来的消息逐字一样; 本机 21 张已存卡片新旧 core 校验结果一样 (新增的严格校验没多拒一张)。

# 12/15 升级: a2ui-agent-sdk 0.14.1 / a2ui-core 0.9.0, Companion @a2ui/react 0.17.1 + @a2ui/web_core 0.18.0
基础目录和 VegaChart 目录在 python/a2ui-agent-sdk/v0.14.1 这个 tag 上跟这里的拷贝逐字相同, 没换。
本机 79 张卡片 (77 张已存 + 2 个测试样例) 新旧 SDK 校验结果一样; 反编译再编回来的消息逐字一样;
新旧库各渲染一遍, 每张卡高度、文字、ChoicePicker 宽度都一样。真模型出 12 张卡, 新旧都是 12 张一次过。
新 SDK 的 Express 规则改成「不需要界面可以只回文字」, 专员角色里加了一句「每次都要输出卡片」。

# 12/22 升级: a2ui-agent-sdk 0.15.0 / a2ui-core 0.10.0, Companion @a2ui/react 0.17.2 + @a2ui/web_core 0.19.0
基础目录换成 python/a2ui-agent-sdk/v0.15.0 这个 tag 上的版本 (length 也能查数组长度、pluralize 说明改写、
媒体网址字段加 x-a2ui-url-context —— 鲶鱼目录不含 Image / Video / AudioPlayer), 重新生成了 catfish_catalog_v1.json;
VegaChart 目录逐字相同, 没换。
SDK 的不兼容改动都在 builder (Python 拼卡片) 那套, 鲶鱼只用 Express 编译 / 校验, 没用 builder。
本机 81 张已存卡片反编译再用新旧 SDK 编回来, 消息逐字一样, 一张不多拒; 526 个组件编号都符合 web_core 0.19 新加的标识符规则。
