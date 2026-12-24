#!/usr/bin/env bash
# BL-HERMES-0152-COMPAT-AUDIT (2026-06-03):
# 扫 hermes 升级后 catfish-xcatfish-user 19+ patch + memory_router + prefetch
# 注入路径的兼容性. 升级前后各跑一次, diff 输出就知道哪里漂了.
#
# P3.5.47 (2026-06-21 林舟 hermes v0.17 升级 audit, "不要瞎猜"): 加 section
# 10-16 cover hermes 0.15.2 之后新加的 patch 跟 v0.17 god-file 重构后的依赖
# (P11 connect / P14 _handle_message+session_key_for_source / P15 _run_agent
# +approval 6 fn / P15.2 / P16 session_search_tool / P19 status_callback kwarg).
# v0.17 实测 verified pass 全过 (gateway/run.py 17555 lines, api_server.py
# 4406 lines, 全 19 patch target 跟 6 个 approval fn 都仍存原 path).
#
# P3.5.79+ (2026-07-22 林舟 v0.19 Quicksilver 血案 · aux LLM 全 502): 加 section 17
# 校 catfish gateway `central/llm-gateway/config/models.yaml` — 每个 chat mode
# model 必配 max_output_tokens. 未配 → gateway dyn 算出 max_tokens ≈ context_window,
# 超上游 vLLM --max-model-len 硬 cap · 上游返 code=400 空 message (最恶心 debug 场景).
# 完整血案见 docs/HERMES-UPGRADE-PLAYBOOK.md 坑 14. 加 model / 换上游 vLLM 必跑本 audit.
#
# 用法: bash audit_hermes_compat.sh
# 输出: 17 个 section, 每个 ✓/✗ + 计数. 任何 ✗ 都要查 hermes 该次升级改了啥
#       (section 1-16) 或 catfish gateway config 是否遗漏字段 (section 17).

set -u
HERMES_ROOT="${HERMES_ROOT:-$HOME/.hermes/hermes-agent}"
CATFISH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

echo "========================================"
echo "hermes 兼容性 audit"
echo "HERMES_ROOT=$HERMES_ROOT"
[ -f "$HERMES_ROOT/pyproject.toml" ] && echo "版本: $(grep -E '^version' "$HERMES_ROOT/pyproject.toml" | head -1)"
echo "========================================"
echo ""

fail=0
pass=0

check_file() {
    local f="$1"
    if [ -f "$HERMES_ROOT/$f" ]; then
        echo "  ✓ 文件存在: $f"
        ((pass++))
    else
        echo "  ✗ 文件丢失: $f"
        ((fail++))
    fi
}

# hermes v0.22 把大文件拆成了 mixin / 子文件 (run_agent.py → agent/*.py 的 mixin, gateway/run.py →
# gateway/run_*.py + *_mixin.py, api_server.py → api_server_*.py, tools/approval.py → approval_*.py)。
# 原文件里找不到时, 连同这些拆出来的兄弟文件一起数 —— 方法搬家不算漂移 (MRO 照样解析得到)。
split_siblings() {
    case "$1" in
        run_agent.py)                    ls "$HERMES_ROOT"/agent/*.py 2>/dev/null ;;
        gateway/run.py)                  ls "$HERMES_ROOT"/gateway/run_*.py "$HERMES_ROOT"/gateway/*_mixin.py 2>/dev/null ;;
        gateway/platforms/api_server.py) ls "$HERMES_ROOT"/gateway/platforms/api_server_*.py 2>/dev/null ;;
        tools/approval.py)               ls "$HERMES_ROOT"/tools/approval_*.py 2>/dev/null ;;
        tools/tool_search.py)            ls "$HERMES_ROOT"/tools/tool_search_*.py 2>/dev/null ;;
    esac
}

check_grep() {
    local f="$1" pat="$2" desc="$3" min="${4:-1}"
    # P3.5.47 bugfix: 老写 `|| echo 0` 在 grep no-match (return 1) 时拼"0\n0",
    # `[ "0\n0" -ge 1 ]` → "integer expression expected". grep -c 总自己输出
    # 数字 (0 或更大) 到 stdout, 这层 fallback 只为 file 不存在 grep stderr.
    local hits=$(grep -cE "$pat" "$HERMES_ROOT/$f" 2>/dev/null)
    hits=${hits:-0}
    local where="$f"
    if [ "$hits" -lt "$min" ]; then
        local sib n
        for sib in $(split_siblings "$f"); do
            n=$(grep -cE "$pat" "$sib" 2>/dev/null)
            if [ "${n:-0}" -gt 0 ]; then
                hits=$((hits + n))
                where="$where (+${sib#"$HERMES_ROOT"/})"
            fi
        done
    fi
    if [ "$hits" -ge "$min" ]; then
        echo "  ✓ $desc ($hits 处): $where"
        ((pass++))
    else
        echo "  ✗ $desc ($hits 处, 期望 $min+): $f → 模式 '$pat'"
        ((fail++))
    fi
}

check_repo_grep() {
    local f="$1" pat="$2" desc="$3" min="${4:-1}"
    local hits
    hits=$(grep -cE "$pat" "$CATFISH_ROOT/$f" 2>/dev/null)
    hits=${hits:-0}
    if [ "$hits" -ge "$min" ]; then
        echo "  ✓ $desc ($hits 处): $f"
        ((pass++))
    else
        echo "  ✗ $desc ($hits 处, 期望 $min+): $f → 模式 '$pat'"
        ((fail++))
    fi
}

echo "── 1. catfish-xcatfish-user 19 patch target 文件 ──"
check_file "agent/agent_init.py"
check_file "run_agent.py"
check_file "agent/auxiliary_client.py"
check_file "agent/title_generator.py"
check_file "gateway/platforms/api_server.py"
check_file "tools/memory_tool.py"
check_file "agent/conversation_loop.py"
# P3.5.47 加: P11/P14/P15/P15.2/P16 依赖
check_file "gateway/run.py"
check_file "tools/approval.py"
check_file "tools/session_search_tool.py"
check_file "hermes_cli/tools_config.py"
echo ""

echo "── 2. _PATCH_TARGETS func/attr ──"
check_grep "agent/agent_init.py" "def init_agent\b" "agent_init.init_agent"
check_grep "agent/auxiliary_client.py" "_MAIN_RUNTIME_FIELDS" "auxiliary_client._MAIN_RUNTIME_FIELDS"
check_grep "agent/auxiliary_client.py" "def _resolve_auto" "auxiliary_client._resolve_auto"
check_grep "agent/auxiliary_client.py" "def _normalize_main_runtime" "auxiliary_client._normalize_main_runtime"
check_grep "agent/title_generator.py" "def auto_title_session" "title_generator.auto_title_session"
check_grep "run_agent.py" "class AIAgent" "run_agent.AIAgent"
check_grep "gateway/platforms/api_server.py" "class APIServerAdapter" "api_server.APIServerAdapter"
echo ""

echo "── 3. AIAgent method ──"
check_grep "run_agent.py" "def _current_main_runtime" "AIAgent._current_main_runtime"
check_grep "run_agent.py" "def _apply_client_headers_for_base_url" "AIAgent._apply_client_headers_for_base_url"
echo ""

echo "── 4. APIServerAdapter method ──"
check_grep "gateway/platforms/api_server.py" "def _create_agent" "APIServerAdapter._create_agent"
check_grep "gateway/platforms/api_server.py" "_cors_headers_for_origin" "APIServerAdapter._cors_headers_for_origin (P8/P9)"
check_grep "gateway/platforms/api_server.py" "_origin_allowed|_check_origin" "APIServerAdapter origin check (P8)"
echo ""

echo "── 5. memory_router 依赖 (catfish-xcatfish-user/memory_router.py 用) ──"
check_grep "tools/memory_tool.py" "def memory_tool" "tools/memory_tool.py memory_tool function"
echo ""

echo "── 6. prefetch 5 数据源注入路径 (catfish-memory plugin 用) ──"
# P3.5.47 update (hermes v0.17 重构): conversation_loop 不再直接调
# _memory_manager.prefetch_all() — 改成走 _ctx.ext_prefetch_cache lazy
# pattern. prefetch_all method 本体仍在 MemoryManager (memory_manager.py
# 真 def), check 移过去. catfish-xcatfish-user 当前不用 prefetch_all
# (BACKLOG: catfish-memory plugin 待办), 这条 check 给将来 plugin 兜.
check_grep "agent/memory_manager.py" "def prefetch_all\b" "MemoryManager.prefetch_all method (catfish-memory plugin 待办)"
check_grep "agent/conversation_loop.py" "_ext_prefetch_cache|build_memory_context_block" "_ext_prefetch_cache 注入位置" 2
echo ""

echo "── 7. config.yaml char_limit 读取 (Dashboard cap 显示用) ──"
check_grep "agent/agent_init.py" "user_char_limit|memory_char_limit" "agent_init 读 config.yaml memory.char_limit" 2
echo ""

echo "── 8. MemoryManager / MemoryProvider 接口 (catfish-memory plugin 注册用) ──"
check_grep "agent/memory_manager.py" "class MemoryManager|add_provider|prefetch_all" "MemoryManager 接口" 2
check_grep "plugins/memory/__init__.py" "load_memory_provider|register_memory_provider" "plugins.memory loader" 1
echo ""

echo "── 9. tool registry (LLM 真调 tool name 漂移检查) ──"
# hermes 0.14→0.15.1 改过 tool_call/tool_describe/tool_search 名字
# 0.15.2 看会不会又改
ls "$HERMES_ROOT/tools/" 2>/dev/null | head -20
echo ""

# ═══════════════════════════════════════════════════════════════════════
# P3.5.47 新加 section 10-16 — cover hermes 0.15.2 之后加的 catfish patch
# 跟 v0.17 god-file 重构后的依赖. 跑这些 check 之前先 verify plugin.py 当前
# 真用了它们 (grep "_run_agent" / "_handle_message" / "register_gateway_notify"
# 等 in edge/hermes-plugins/catfish-xcatfish-user/plugin.py).
# ═══════════════════════════════════════════════════════════════════════

echo "── 10. _run_agent (P44/P50/P61 包; P29 10/20 退役) + 原生审批事件 (P15 10/14 退役) ──"
# P15 原来反射 _handle_chat_completions 的 _stream_q 闭包自己发审批事件, v0.22 起 hermes
# 原生发 `event: approval.request` + `POST /v1/runs/{id}/approval`, Companion 改接原生 (chat.ts)。
check_grep "gateway/platforms/api_server.py" "async def _run_agent\b" "APIServerAdapter._run_agent method"
check_grep "gateway/platforms/api_server.py" "def _register_stream_approval\b" "流式对话注册原生审批 (Companion 审批卡)"
check_grep "gateway/platforms/api_server.py" "approval\.request" "event: approval.request (Companion 审批卡)"
check_grep "gateway/platforms/api_server.py" "def _handle_run_approval\b" "POST /v1/runs/{id}/approval (Companion 点按钮)"
echo ""

echo "── 11. P11 connect (catfish-xcatfish-user middleware 注入入口) ──"
check_grep "gateway/platforms/api_server.py" "async def connect\b" "APIServerAdapter.connect (P11 wrap 入口)"
echo ""

echo "── 12. P14 GatewayRunner._handle_message + _session_key_for_source ──"
# catfish plugin.py:1551 wrap _handle_message 做中文 approve alias.
# v0.17 god-file 重构 (gateway/run.py 19157→17555 lines, mixin 化), method
# 本体可能漂 — 但 MRO 仍能解析就 OK. Check 本 file 里仍 def 或某 mixin def.
check_grep "gateway/run.py" "async def _handle_message\b" "GatewayRunner._handle_message (P14 wrap)" 1
check_grep "gateway/run.py" "def _session_key_for_source\b" "GatewayRunner._session_key_for_source (P14 调)"
# 4 个 _create_agent 内部用的 module-level fn (hermes 自己用, catfish 不直接调
# 但 catfish P6 patched_create_agent → _orig → import 这 4 个, 漂了 _orig 调爆)
check_grep "gateway/run.py" "^def _current_max_iterations\b" "gateway.run._current_max_iterations"
check_grep "gateway/run.py" "^def _resolve_runtime_agent_kwargs\b" "gateway.run._resolve_runtime_agent_kwargs"
check_grep "gateway/run.py" "^def _resolve_gateway_model\b" "gateway.run._resolve_gateway_model"
check_grep "gateway/run.py" "^def _load_gateway_config\b" "gateway.run._load_gateway_config"
echo ""

echo "── 13. P14/P15/P15.2 approval module 6 fn ──"
# catfish plugin.py:1546/1618-1623/1742 import. 漂任一 → P14 chinese alias /
# P15 approval SSE 桥 / P15.2 resolve 全 break.
check_grep "tools/approval.py" "^def has_blocking_approval\b" "approval.has_blocking_approval (P14)"
check_grep "tools/approval.py" "^def register_gateway_notify\b" "approval.register_gateway_notify (P15)"
check_grep "tools/approval.py" "^def unregister_gateway_notify\b" "approval.unregister_gateway_notify (P15)"
check_grep "tools/approval.py" "^def resolve_gateway_approval\b" "approval.resolve_gateway_approval (P15.2)"
# _gateway_notify_cbs dict + _approval_session_key contextvar 是 P15 桥的真
# 内部数据结构, 漂了 register/notify 不工作.
check_grep "tools/approval.py" "_gateway_notify_cbs\s*[:=]" "_gateway_notify_cbs dict (P15 桥)" 1
echo ""

echo "── 13.1 P15.3 unattended approval compatibility (Hermes 2026.8.31+) ──"
# Hermes 2026.8.31 added an unattended api_server gate. Catfish must retain
# the gate for ordinary API callers while allowing only a session with the
# Companion SSE approval callback to enter the interactive pending path.
# Older Hermes versions do not have this predicate, so this section is
# informational rather than a hard failure.
if grep -qE "_is_unattended_platform_approval_context" "$HERMES_ROOT/tools/approval.py" 2>/dev/null; then
    check_grep "tools/approval.py" "def _is_unattended_platform_approval_context\b" "Hermes unattended approval predicate"
    check_repo_grep "edge/hermes-plugins/catfish-xcatfish-user/plugin_approval.py" "def _patch_p15_3_unattended_companion_approval\b" "Catfish P15.3 compatibility hook"
    check_repo_grep "edge/hermes-plugins/catfish-xcatfish-user/plugin_approval.py" "_gateway_notify_cbs" "P15.3 callback presence gate"
else
    echo "  · Hermes 没有 unattended approval predicate (旧版), P15.3 不需要"
fi
echo ""

# 13.2 P15.4 (Companion 强制人工审批) 10/14 随 hermes v0.22 退役: 审批改用 smart 模式。

echo "── 14. P16 session_search_tool 存在 (catfish 主入口加速) ──"
# catfish plugin.py:413 import. 仅 file 存在就够 (catfish P16 monkey-patch
# 内部 fn / cache 行为, 漂 fn 名会 silent fall-back 到原慢路径, 不 crash).
check_file "tools/session_search_tool.py"
echo ""

echo "── 15. P19 AIAgent status_callback / stream_delta_callback kwarg ──"
# catfish P19 (plugin.py:2108) 跟 P15 闭包反射都依赖 AIAgent.__init__ 接受
# 这 2 个 callback kwarg. v0.17 仍接受 (run_agent.py:320 AIAgent.__init__
# signature 含两者).
check_grep "run_agent.py" "stream_delta_callback\s*[:=]" "AIAgent.__init__ stream_delta_callback kwarg" 1
check_grep "run_agent.py" "status_callback\s*[:=]" "AIAgent.__init__ status_callback kwarg (P19)" 1
echo ""

echo "── 16. P10 AIAgent._replace_primary_openai_client (catfish P6 调) ──"
# catfish plugin.py:961-962 用 hasattr() 软 check 再调, 漂了 silent skip
# (P6 X-Catfish-User 注入降级到老路径 _apply_client_headers_for_base_url
# 单跑). Check 出来好提前发现 wechat openid header 不重 apply.
check_grep "run_agent.py" "def _replace_primary_openai_client\b" "AIAgent._replace_primary_openai_client (P6 重建 client)"
echo ""

echo "── 17. models.yaml max_output_tokens 校 (P3.5.79+ 7/22 catfish-private-main 血案) ──"
# 背景 · gateway app.py:_compute_max_allowed_output_tokens 用 context_window 算 dyn:
#   dyn = cw - prompt_est*1.3 - safety;  upper = min(cw, max_out) if max_out>0 else cw
# 若 model 无 max_output_tokens · upper=cw · 短 prompt dyn ≈ cw · 超上游 vLLM
# --max-model-len 硬 cap · 上游 (OpenWebUI 代理 Qwen) 返 code=400 reason=空 message=空.
# 症状: 员工完整 chat 正常, hermes aux 短请求 (title/summary/proactive) 全 502. 极难查.
# 7/22 血案: catfish-private-main context_window=256000, max_output_tokens 未配 → dyn=253945
# → 超上游 250K cap → 全 aux 挂. 二分 curl 定位, 修法配 max_output_tokens: 245760.
# 军规: chat mode model **必**配 max_output_tokens. 升级/加 model 必跑本 audit.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS_YAML="$(cd "$SCRIPT_DIR/../../.." && pwd)/central/llm-gateway/config/models.yaml"
if [ ! -f "$MODELS_YAML" ]; then
    echo "  ✗ models.yaml 找不到 (期望路径 $MODELS_YAML) — script 位置不对?"
    ((fail++))
elif ! command -v python3 >/dev/null 2>&1; then
    echo "  ✗ python3 不在 PATH — 无法解析 yaml"
    ((fail++))
else
    result=$(python3 - "$MODELS_YAML" <<'PY' 2>&1
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
missing = []
checked = []
for m in cfg.get("models", []) or []:
    # 非 chat mode (embedding / reranker / etc) 无 max_output_tokens 概念, 跳过
    if m.get("mode", "chat") != "chat":
        continue
    checked.append(m.get("name", "?"))
    if not m.get("max_output_tokens"):
        missing.append(m.get("name", "?"))
if missing:
    print(f"MISSING max_output_tokens: {', '.join(missing)}")
    print(f"  已校 {len(checked)} chat model, {len(missing)} 缺: {missing}")
    sys.exit(1)
print(f"OK {len(checked)} chat model 全配 max_output_tokens")
PY
)
    rc=$?
    if [ "$rc" -eq 0 ]; then
        echo "  ✓ $result"
        ((pass++))
    else
        echo "  ✗ $result"
        echo "     修法: models.yaml 里对每个 chat mode model 加"
        echo "       max_output_tokens: <上游 vLLM --max-model-len 减 4K prompt 缓冲>"
        echo "     若不知 IT 部署 --max-model-len, curl 二分探:"
        echo "       for m in 4096 8192 16384 32768 65536 131072 245760; do curl ...max_tokens=\$m ...; done"
        echo "     真因 audit 见 docs/HERMES-UPGRADE-PLAYBOOK.md 坑 14."
        ((fail++))
    fi
fi
echo ""

# ============================================================
# Section 18 — P45 (8/19): 被 defer 工具的改名守卫锚点
# ============================================================
#
# P45 包了两个上游函数。它们**一个都不能漂**, 漂了 patch 静默失效, 而现象是
# "模型又开始乱调工具" —— 8/19 查这个花了一整天。
#
#   agent/agent_runtime_helpers.py   repair_tool_call(agent, tool_name)
#   agent/conversation_loop.py       _invalid_tool_name_error_content(name, valid)
#   tools/tool_search.py             is_deferrable_tool_name(name)  ← 判据靠它
#
# 还要盯**调用点是晚绑定**: run_agent.py 在方法内 import repair_tool_call,
# conversation_loop 用模块级名字 —— 哪天上游改成模块顶部 import 或直接内联,
# monkeypatch 就再也拦不住了, 而且照样不报错。
echo "── Section 18: P45 被 defer 工具改名守卫 ──"

check_grep "agent/agent_runtime_helpers.py" "def repair_tool_call" \
    "P45 锚点 repair_tool_call 还在"
check_grep "agent/conversation_loop.py" "def _invalid_tool_name_error_content" \
    "P45 锚点 _invalid_tool_name_error_content 还在"
check_grep "tools/tool_search.py" "def is_deferrable_tool_name" \
    "P45 判据来源 is_deferrable_tool_name 还在"
check_grep "tools/tool_search_catalog.py" "TOOL_CALL_NAME" \
    "P45 错误消息引用的 TOOL_CALL_NAME 还在"

# 晚绑定检查: repair_tool_call 必须在函数体内 import (缩进的 from)
# v0.22 起是 `_repair_tool_call = _forward("agent.agent_runtime_helpers", "repair_tool_call")`,
# agent/lazy_forward.py 每次调用时才按模块属性查 —— 同样是晚绑定
if grep -qE "^[[:space:]]+from agent\.agent_runtime_helpers import repair_tool_call" \
        "$HERMES_ROOT/run_agent.py" 2>/dev/null \
   || { grep -qE "_forward\(\"agent\.agent_runtime_helpers\", \"repair_tool_call\"\)" "$HERMES_ROOT/run_agent.py" 2>/dev/null \
        && grep -q "Resolve \`\`module.name\`\` at call time" "$HERMES_ROOT/agent/lazy_forward.py" 2>/dev/null; }; then
    echo "  ✓ run_agent.py 仍是调用时才取 repair_tool_call (晚绑定, P45 拦得住)"
    ((pass++))
else
    echo "  ✗ run_agent.py 的 repair_tool_call import 不再是方法内晚绑定"
    echo "     → P45 的 monkeypatch 会**静默失效**, 被 defer 的工具又会被改成别的工具"
    echo "     修法: 见 edge/hermes-plugins/catfish-xcatfish-user/plugin_deferred_tool_guard.py"
    ((fail++))
fi

# valid_tool_names 仍然是从"装配后"的 tools 派生 —— P45 的前提
# v0.22 起这段搬到 tools/mcp_tool_agent.py
if grep -q "agent.valid_tool_names = new_names" "$HERMES_ROOT/tools/mcp_tool.py" "$HERMES_ROOT/tools/mcp_tool_agent.py" 2>/dev/null; then
    echo "  ✓ valid_tool_names 仍由 tools 快照派生 (P45 判据前提成立)"
    ((pass++))
else
    echo "  ✗ valid_tool_names 的赋值路径变了 — 重新确认"被 defer 的不在里面"还成不成立"
    ((fail++))
fi
echo ""

# ============================================================
# Section 19 — P36 退役之后依赖的上游行为 (8/19)
# ============================================================
#
# P36 (setenv TERMINAL_CWD=$HOME) 8/19 退役, 因为上游 gateway/run.py 已经在
# TERMINAL_CWD 空/占位时兜底到 home。**我们现在依赖它。**
#
# 它没了的话故障形状跟当年一样: launchd 起 hermes → cwd="/" → execute_code
# 里的相对路径 FileNotFoundError, 而且不报错。升级前在这儿拦住。
echo "── Section 19: P36 退役依赖 (TERMINAL_CWD home 兜底) ──"

check_grep "gateway/run.py" "resolve_placeholder_terminal_cwd" \
    "上游仍在 TERMINAL_CWD 空值时走兜底链"
check_grep "gateway/run.py" "home_fallback\s*=" \
    "兜底链仍然传 home_fallback"
check_grep "gateway/cwd_placeholder.py" "return messaging or home_fallback" \
    "local backend 仍然必然返值 (返 None 会让 TERMINAL_CWD 被 pop)"

echo ""

# ============================================================
# Section 20 — P25 退役之后依赖的上游行为 (8/19)
# ============================================================
#
# P25 (cron 线程隔离) 8/19 退役, 因为上游把 HERMES_CRON_SESSION 从 os.environ
# 改成了 ContextVar + token 还原。**我们现在依赖它。**
#
# 它改回 os.environ 的话故障形状跟当年一样: cron 跑完污染整个 daemon, 之后任何
# chat / api 调 execute_code 被 cron_mode=deny 误拦, 而且不报错。
echo "── Section 20: P25 退役依赖 (cron session 走 ContextVar) ──"

check_grep "cron/scheduler.py" "set_session_vars" \
    "cron 仍走 session_context (不是全局 env)"
check_grep "cron/scheduler.py" "_VAR_MAP\[.HERMES_CRON_SESSION.\]" \
    "cron session 标记仍是 ContextVar"
check_grep "cron/scheduler.py" "_cron_session_(var|token)" \
    "cron session token 还原机制还在"
check_grep "tools/approval.py" "cron(/-q)? job cannot taint" \
    "上游仍承诺「一个 cron job 不污染无关 turn」"

# 直接判据: 不该有人往全局 env 写这个变量
_p25_writers=$(grep -rnE "os\.environ\[[\"']HERMES_CRON_SESSION[\"']\][[:space:]]*=" \
    "$HERMES_ROOT" --include=*.py 2>/dev/null | grep -v "/tests/" | grep -v hermes-runtime | wc -l | tr -d ' ')
if [ "${_p25_writers:-0}" -eq 0 ]; then
    echo "  ✓ 没有人往全局 env 写 HERMES_CRON_SESSION (P25 的病因仍然不存在)"
    ((pass++))
else
    echo "  ✗ 有 $_p25_writers 处往全局 env 写 HERMES_CRON_SESSION —— P25 的病回来了"
    echo "     → cron 跑完污染整个 daemon, execute_code 会被 cron_mode=deny 误拦"
    echo "     修法/背景: plugin_cron.py 尾部的 P25 墓碑"
    ((fail++))
fi
echo ""

# ============================================================
# Section 21 — 定时任务三个补丁 (P21 / P26 / P59) 的上游锚点 (11/09)
# ============================================================
#
# 这三个失效都不报错, 启动日志照样写「已装上」:
#   P21 定时任务跟 Companion 选的模型走 —— 包的是 cron.scheduler.run_job 这个模块属性。
#       调用方只要改成模块层 `from cron.scheduler import run_job`, 就攥着原函数绕过补丁
#       (P27 就是这么死的)。v0.22 起真正跑任务的是会话属主 gateway/session_cron.execute,
#       它在函数体里 import, 拿得到补丁。
#   P26 卡片上的暂停 / 恢复 / 删除 —— 调 cron.jobs 的 pause_job / resume_job / remove_job。
#   P59 定时任务里的「始终允许」—— 包 tools.approval 三个函数, 靠两个私有函数判断。
# 这里只验锚点还在; 真调一遍的行为验证在
#   edge/hermes-plugins/catfish-xcatfish-user/tests/test_cron_patches_on_real_hermes.py
# 升级前两样都要跑。
echo "── Section 21: 定时任务补丁锚点 (P21 / P26 / P59) ──"

check_grep "cron/scheduler.py" "^def run_job\(" "P21 cron.scheduler.run_job 还在"
check_grep "cron/scheduler.py" "^def _load_cron_job_config\(job" "P21 定模型的函数还在"
check_grep "cron/scheduler.py" "model = job\.get\(\"model\"\)" "P21 定模型时先看 job[\"model\"] (注入才有用)"
check_grep "cron/scheduler.py" "_load_cron_job_config\(job," "P21 run_job 把同一个 job 交给定模型函数"
check_grep "cron/scheduler.py" "_run_job_unless_cancelled\($" "P21 调度器调 run_job 的入口还在"
check_grep "gateway/session_cron.py" "^    from cron\.scheduler import run_job" "P21 会话属主在函数体里 import run_job (拿得到补丁)"
check_grep "gateway/session_cron.py" "^    from cron\.scheduler import _load_cron_job_config" "P21 会话属主建记录时在函数体里 import 定模型函数 (会话模型名跟 picker)"

# 直接判据: 不该有模块在顶层把 run_job 绑成本地名字 (那样会攥着原函数, P21 静默失效)
_p21_binders=$(grep -rnE "^from cron(\.scheduler)? import .*\brun_job\b|^from \.scheduler import .*\brun_job\b" \
    "$HERMES_ROOT" --include=*.py 2>/dev/null | grep -v "/tests/" | grep -v "/evals/" | wc -l | tr -d ' ')
if [ "${_p21_binders:-0}" -eq 0 ]; then
    echo "  ✓ 没有模块在顶层 import run_job (P21 补丁不会被绕过)"
    ((pass++))
else
    echo "  ✗ 有 $_p21_binders 处在模块顶层 import run_job —— 它们攥着原函数, P21 对那条路径无效"
    echo "     → 跑 tests/test_cron_patches_on_real_hermes.py 看是哪条, 再决定补丁换包哪里"
    ((fail++))
fi

check_grep "cron/jobs.py" "^def pause_job\(job_id: str, reason" "P26 cron.jobs.pause_job(job_id, reason)"
check_grep "cron/jobs.py" "^def resume_job\(job_id: str" "P26 cron.jobs.resume_job(job_id)"
check_grep "cron/jobs.py" "^def remove_job\(job_id: str\)" "P26 cron.jobs.remove_job(job_id)"
check_grep "gateway/platforms/api_server.py" "def _check_auth\(" "P26 APIServerAdapter._check_auth (三个接口鉴权)"

check_grep "tools/approval.py" "^def check_execute_code_guard\(code, env_type, has_host_access|^def check_execute_code_guard\(code: str, env_type: str, has_host_access" \
    "P59 check_execute_code_guard(code, env_type, has_host_access)"
check_grep "tools/approval.py" "^def is_approved\(" "P59 is_approved 还在"
check_grep "tools/approval.py" "^def _human_decision\(" "P59 _human_decision 还在"
check_grep "tools/approval.py" "^def _unattended_contexts\(\)" "P59 _unattended_contexts() (认定时任务 = 无人值守)"
check_grep "tools/approval.py" "^def _is_permanently_approved\(pattern_key" "P59 _is_permanently_approved(pattern_key)"

# Mac / Windows: 定时任务一律在 gateway 进程里跑, 补丁才在场 (Linux+systemd 才另起子进程, 子进程也会加载插件)
check_grep "tools/process_registry.py" "if not _IS_LINUX:" "Mac/Windows 定时任务进程内跑"
check_grep "cron/scheduler.py" "^        discover_plugins\(\)" "Linux 子进程跑定时任务时也加载插件"
echo ""

# ============================================================
# Section 22 — 小鲶秘书 (Companion 11/09) 用到的 hermes 定时任务接口和存档格式
# ============================================================
#
# Companion 不打补丁, 直接用这些; 变了不报错, 只是:
#   · 托管周期性事务 / 会前准备建不了任务 (POST /api/jobs) —— 提醒条上点「好」报错
#   · 「重跑」没反应 (POST /api/jobs/{id}/run)
#   · 会前准备的时间被当成别的 (parse_schedule 不认本地 ISO 就成了 400)
#   · 一次性任务跑完立刻删记录 → 「做完就报」看不到会前准备跑完了
#   · 「看结果」切不出正文 / 报不出结果第一句 (存档格式, lib/cronWatch.ts outputBody)
#   · delivery_failed 改名 → 没送到微信的那次当成「没状态」不报
echo "── Section 22: 小鲶秘书用到的定时任务接口 / 存档格式 ──"
check_grep "gateway/platforms/api_server.py" '\("POST", "/api/jobs", self\._handle_create_job\)' "POST /api/jobs 建任务 (托管 / 会前准备)"
check_grep "gateway/platforms/api_server.py" '\("POST", "/api/jobs/\{job_id\}/run", self\._handle_run_job\)' "POST /api/jobs/{id}/run 立即跑 (提醒条「重跑」)"
check_grep "gateway/platforms/api_server.py" '"deliver": body\.get\("deliver", "local"\)' "建任务时 deliver 照传 (我们传 local)"
check_grep "cron/jobs.py" "if 'T' in schedule or re\.match\(r'\^\\\\d\{4\}" "parse_schedule 认本地 ISO (会前准备的一次性时间)"
check_grep "cron/jobs.py" "^COMPLETED_ONESHOT_RETENTION_DAYS = " "一次性任务跑完保留记录 (做完就报看得到)"
check_grep "cron/jobs.py" '"delivery_failed" if delivery_failed else "ok"' "last_status 有 delivery_failed (跑完但没送到)"
check_grep "cron/jobs.py" "strftime\('%Y-%m-%d_%H-%M-%S'\)\}\.md" "结果存档文件名 = 本地时间 (outputTsMs 按它对时间)"
check_grep "cron/scheduler_prompt.py" '^_RESPONSE_FRAME = "\*\*Response Characters:\*\* "' "存档 Response 帧 (outputBody 按它切正文)"
check_grep "cron/scheduler_prompt.py" '^_RESPONSE_HEADING = "## Response' "存档 ## Response 标题"
check_grep "cron/scheduler.py" 'f"\{header\}\\n---\\n\\n\{output\}' "脚本模式存档: 头 + --- + 输出"
echo ""

echo "========================================"
echo "结果: pass=$pass  fail=$fail"
if [ "$fail" -eq 0 ]; then
    echo "✓ 19 patch + memory + prefetch + approval/run_agent/connect 全适配 (sec 1-16)"
    echo "  + P45 被 defer 工具改名守卫锚点在位 (sec 18)"
    echo "  + P36 退役依赖的 TERMINAL_CWD home 兜底还在 (sec 19)"
    echo "  + P25 退役依赖的 cron ContextVar 化还在 (sec 20)"
    echo "  + 定时任务补丁 P21 / P26 / P59 锚点在位 (sec 21); 行为验证跑 test_cron_patches_on_real_hermes.py"
    echo "  + 小鲶秘书用到的建任务 / 立即跑接口和结果存档格式在位 (sec 22)"
    echo "  + models.yaml chat model 全配 max_output_tokens (sec 17), 升级/加 model OK"
    exit 0
else
    echo "✗ $fail 处漂移 — sec 1-16 修 catfish-xcatfish-user/plugin.py 真 patch target"
    echo "  或回滚 hermes 版本. sec 17 fail → models.yaml 补 max_output_tokens (见 playbook 坑 14)."
    exit 1
fi
