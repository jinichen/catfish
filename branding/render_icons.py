#!/usr/bin/env python3
"""兼容旧图标导出命令；统一由 render_brand.mjs 生成全部品牌资源。"""
from pathlib import Path
import subprocess


def main() -> None:
    script = Path(__file__).with_name("render_brand.mjs")
    subprocess.run(["node", str(script)], check=True)


if __name__ == "__main__":
    main()
