# POC · 鲶鱼 (Catfish) 中央服务器 · 部署 SOP

**版本**: 2026-07-18  ·  **交付**: 鲶鱼团队 → 客户 IT

---

## 一、前置检查

Linux 服务器 (Ubuntu 22.04+ / Debian 12+ / CentOS 8+) · Docker + Compose 已装:

```bash
docker --version         # >= 24
docker compose version   # >= v2

# 架构
uname -m
# x86_64  → 用 amd64 包
# aarch64 → 用 arm64 包
```

**资源建议**:
- CPU: 4 core+
- RAM: 8 GB+
- Disk: 30 GB+
- 网络: 员工电脑能访问服务器 8998 · 8999 端口

---

## 二、安装

### 1. 解压对应架构包

```bash
# amd64 服务器
tar xzf catfish-poc-central-amd64-20260718.tar.gz -C /opt/catfish-central/
# 或 arm64 服务器
# tar xzf catfish-poc-central-arm64-20260718.tar.gz -C /opt/catfish-central/

cd /opt/catfish-central/
ls
# 期望: images/  docker-compose.yml  .env.example  README.md
```

### 2. Docker load 全部 image

```bash
for f in images/*.tar; do
    echo "loading $f ..."
    docker load < "$f"
done

# verify
docker images | grep -E "catfish|postgres"
# 期望: 6 catfish image + postgres:16-alpine
```

### 3. 配置 .env

```bash
cp .env.example .env
vim .env  # 或 nano

# 必填:
#   PG_PASSWORD          → 随机字符串 · openssl rand -hex 24
#   JWT_SIGNING_KEY      → openssl rand -hex 32
#
# 可选 (客户 IT 自己有 LLM provider 才填):
#   DASHSCOPE_API_KEY / GEMINI_API_KEY / 私网 LLM 配置
#
# OIDC (setup.sh 按 SERVER_IP / ENABLE_HTTPS 自动写入)
#   CATFISH_OIDC_ISSUER=https://<server-ip>       # 仅需手工改域名部署
```

### 4. 起服务

```bash
docker compose up -d

# verify 全部 healthy (等 60 秒)
sleep 60
docker compose ps
# 期望: 全部 `Up (healthy)`

# 检查关键 log
docker compose logs gateway --tail 20 | grep -iE "auth:|OIDCProvider 初始化"
# 期望: `auth: env=prod → Composite[OIDC(...), DevToken]`
```

---

## 三、Verify 服务器就绪

```bash
# identity 8998
curl -s http://<server-ip>:8998/health
# 期望: {"status":"ok",...}

# gateway 8999
curl -s http://<server-ip>:8999/healthz
# 期望: {"status":"ok"}

# 从员工机测 (若在同一内网)
curl -s http://<server-ip>:8998/.well-known/jwks.json
```

---

## 四、员工 Companion 配置

员工装完 Companion dmg 后:
1. 打开 Companion → **仪表盘** → **服务器配置** → **改**
2. 填:
   - **Gateway URL**: `http://<server-ip>:8999`
   - **Identity URL**: `http://<server-ip>:8998`
3. **保存** → 提示重启
4. 关掉 Companion 重新打开
5. 首次点 chat · 弹浏览器 SSO · 输 email + 密码
6. 通了 · POC 就绪

---

## 四点五、员工 Companion 装完后 · **邮件 tab 手工装 CLI** (Task #8)

Companion 邮件 tab 若提示 "catfish-email CLI 没装" · IT 每台员工机跑一次 (5 min · 永久):

```bash
# 员工 mac 上
export PATH=~/.hermes/hermes-agent/venv/bin:$PATH
mkdir -p ~/.local/bin
ln -sf ~/.hermes/hermes-agent/venv/bin/catfish-email ~/.local/bin/catfish-email
which catfish-email  # verify
```

或员工 POC 期只用 chat · 邮件 tab 不用. 长期 fix (Task #8): rebuild dmg bundle email-agent · 员工机零手工.

---

## 五、常见问题

### Q1: `docker compose up` 起来 · gateway 挂 · log 报 `No inference provider`
A: .env 里 provider key 缺 (DASHSCOPE_API_KEY / GEMINI_API_KEY / etc). 客户 IT 自己配 LLM.

### Q2: 员工 chat 401 invalid token
A: 常见:
- `.env` 里 `CATFISH_ENV=dev` (应 `prod`) — docker-compose.yml default 已 prod
- `.env` 里 `CATFISH_OIDC_AUDIENCE` 单值 — docker-compose.yml default 已双值 `catfish-companion,catfish-gateway`
- identity restart 后员工需重新 SSO (rm ~/.catfish/oauth · 重开 Companion)

### Q3: chat 500 · litellm APIConnectionError orjson
A: image `catfish-gateway:0.1.2` (0.1.1 起) 已含 orjson (Task #68 fix). 若挂 · `docker exec catfish-gateway pip show orjson` verify.

### Q4: 员工 Companion 提示 CATFISH_ENV=prod 但 gateway 起不来
A: 检查 · `docker compose logs gateway --tail 50` · 若 · alembic 挂 · postgres 未 healthy · 等 60 秒 · postgres 起来后 gateway 会自动重连.

---

## 六、升级

新版本包 · 停服务 → 覆盖 → 起:

```bash
docker compose down
# 覆盖 (保 .env · 保 volumes)
tar xzf catfish-poc-central-<arch>-<新日期>.tar.gz --exclude='.env*' -C /opt/catfish-central/
for f in /opt/catfish-central/images/*.tar; do docker load < "$f"; done
docker compose up -d
```

---

## 七、备份

装好以后**每天夜里自动备份**，不用设。一份备份是一个文件，里面有数据库、登录密钥、共享技能和知识库、限额审计、
`.env`、证书和配置；备份时服务照常用。打完会从头读一遍核对，坏的不算数。升级前也会自动先备一份，备不成就停下。

| 想要 | Linux | Windows（Docker Desktop） |
|---|---|---|
| 现在备份一次 | `bash backup.sh` | `.\backup.ps1` |
| 看有哪些备份 | `bash backup.sh --list` | `.\backup.ps1 -List` |
| **每次再存一份到别的机器 / 网络盘** | `bash backup.sh --dir /mnt/nas/catfish` | `.\backup.ps1 -Dir \\服务器\共享` |
| 改保留份数（默认 7） | `bash backup.sh --keep 14` | `.\backup.ps1 -Keep 14` |
| **恢复** | `bash restore.sh <备份文件>` | `.\restore.ps1 <备份文件>` |

- 备份存在安装目录的 `backups/`，记录在 `logs/backup.log`。**只存在本机等于没有异地备份**，请设一个网络盘或另一台机器的
  共享目录（Linux 先挂载好）。装机时也可以直接写：`BACKUP_DIR=/mnt/nas/catfish bash setup.sh`（Windows `-BackupDir`）。
- 网络盘断了会报失败（`backups/上次失败.txt`），不会悄悄存到本机空目录；接回来后 Linux 一小时内、Windows 次日补上。
- Windows 不装 Docker 的那种（WSL2）：默认另存在 `C:\CatfishCentral\backups`。命令在里面跑：
  `wsl -d CatfishCentral -u root --cd /opt/catfish/catfish-poc bash restore.sh`
- 恢复前会先核对备份、再把现在的数据自动备一份；停服务之前任何一步失败，现场都不动。要退回去，恢复那份「before-restore」即可。
- **换一台机器恢复**：新机器先照常装好（版本不低于原来那台），再跑恢复。员工的账号密码和接入码不变；IP 变了要重发门户地址。
  备份文件在网络盘上读不了时，先拷到本机。
- 备份文件里有加密主密钥和证书私钥，**等于整台服务器的钥匙**，只放可信的地方，不要发邮件或群。
- 组件包目录 `components/` 不备（几个 GB），丢了从门户重新上传。

---

## 八、卸载

```bash
docker compose down -v   # -v 清 volume (postgres 数据没了)
docker rmi $(docker images | grep -E "catfish|postgres:16" | awk '{print $3}')
rm -rf /opt/catfish-central/
```

---

**技术支持**: 林舟 <alice@example-corp.cn>
**紧急**: 客户 IT 遇挂 · Slack / 微信 @林舟
