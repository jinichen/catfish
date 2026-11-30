# Catfish Logo Evolution Implementation Plan

**Goal:** 在原有 C 形标识与鲶鱼角色基础上，统一优化可编辑母版及实际应用资源。

**Architecture:** SVG 为正式母版；保留 C 形双曲线、单眼、橙色锚点。角色保留原始轮廓，统一配色与眼神。用 Sharp 和项目 Tauri CLI 输出位图及平台容器。

**Tech Stack:** SVG、Node.js、Sharp、Tauri CLI。

1. 备份 branding 的旧母版，更新主标、单色、应用图标母版；增加透明符号与反白版。
2. 调整原吉祥物、头像、桌宠的色彩和装饰，保持既有身体与双须结构。
3. 编写 branding/render_brand.mjs，同步 public SVG，导出 PNG、ICNS、ICO、移动端图标；将旧 render_icons.py 改为兼容入口。
4. 生成前后及小尺寸预览，检查 SVG 解析、输出尺寸、透明通道、ICO 内嵌尺寸和应用副本一致性。
5. 运行文件长度严格检查及 git diff --check，打包资源并记录使用说明。无需自动提交或安装应用。
