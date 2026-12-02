"""镜像不带本机的真实账号配置 (12/03)。

Dockerfile 是 `COPY config /app/config`, 打包机上 gitignored 的 users.yaml /
clients.yaml / database.yaml 会被一起拷进发给客户的镜像。交付现场挂载
./identity-server/config, 镜像里只需要 *.example。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_local_identity_config_excluded_from_image():
    lines = {
        ln.strip()
        for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    }
    for name in ("users.yaml", "clients.yaml", "database.yaml"):
        assert f"config/{name}" in lines, f"config/{name} 会被打进镜像"
    # 样例文件必须留在镜像里
    assert not any(ln in ("config", "config/", "config/*") for ln in lines)


def test_all_central_images_exclude_nested_caches():
    """不带 ** 的 __pycache__ 只排根目录; src/ 下的 .pyc / egg-info 曾带着打包机路径进交付镜像 (12/03)。"""
    central = ROOT.parent
    for svc in ("identity-server", "llm-gateway", "mcp-registry", "skills-hub", "web", "wiki-hub"):
        lines = {
            ln.strip()
            for ln in (central / svc / ".dockerignore").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        }
        for pat in ("**/__pycache__", "**/*.pyc", "**/*.egg-info"):
            assert pat in lines, f"{svc}/.dockerignore 缺 {pat}"
