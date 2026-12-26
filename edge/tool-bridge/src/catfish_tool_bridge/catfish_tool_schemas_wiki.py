"""知识库读写 + 发布 + 溯源 —— 10 个 tool 的 JSON Schema。

8/15 从 catfish_tool_schemas.py 拆出: 那个文件是**一整个 3362 行的
列表字面量** (78 个 schema), 越过 800 红线 4 倍。零逻辑、零变量引用,
所以按类别切成 8 份, 由 catfish_tool_schemas.py 拼回去。

加新 tool: schema 加到对应类别文件, impl 加 catfish_tools.py 或子 module,
dispatch 加 catfish_tools._dispatch_native_inner —— **dispatch 不重组**
(这条红线是 5/20 拆分时定的, 见 catfish_tool_schemas.py 文件头)。
"""
from __future__ import annotations


def _relation_enum() -> list[str]:
    """wiki 关系词: contracts 内置 + 员工自定义 + 兜底「关联」(跟写入侧 wiki_files._load_relation_vocab 同源)。"""
    from .wiki_files import _load_relation_vocab  # noqa: PLC0415
    relations, _aliases, fallback = _load_relation_vocab()
    words = sorted(relations, key=lambda w: (w not in _BUILTIN_ORDER, _BUILTIN_ORDER.index(w) if w in _BUILTIN_ORDER else 0, w))
    return (words or list(_BUILTIN_ORDER)) + [fallback]


_BUILTIN_ORDER = [
    "隶属", "包含", "负责", "参与", "协作", "依据", "遵循", "使用", "持有", "认证",
    "对标", "配套", "替代", "前置", "同类", "在办", "维护", "申报", "分析", "记录",
]

from typing import Any, Dict, List


WIKI_TOOLS: List[Dict[str, Any]] = [
    # ── Wiki Hub publish / install / unpublish ────────────
    # manifesto 公理 2 例外条款明示允许员工主动 push wiki 到团队 marketplace
    # (CATFISH-CENTRAL-MANIFESTO.md line 34-36).
    # 底层: POST gateway /v1/wiki/documents, 跟 mcp-registry 同 OIDC 鉴权.
    # 敏感词表读 ~/.catfish/wiki/sensitive_terms.txt.
    {
        "name": "catfish_wiki_publish",
        "description": (
            "把员工本机一条 wiki 笔记发布到他自己部门的 wiki-hub (默认仅同部门和管理员可见; "
            "scope=company 时同时申请全公司可见, 管理员审过后其他部门才看得到). "
            "只在员工明确要求分享时调, 后台自动学的 wiki 不要主动发.\n"
            "发布前必须告诉员工: 同事装到本机的副本无法撤回.\n"
            "凭据命中直接拒; PII/内网/敏感词命中返 warnings 并拒 —— 把 warnings 用大白话转告员工, "
            "对话里会出现「确认发布」按钮, 员工点了才会发出去 (你不能替他确认, 不要带 acknowledge_warnings 重试). "
            "同一文件再发 = 更新."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "wiki_rel_path": {
                    "type": "string",
                    "description": "'wiki/' 开头, 例 'wiki/entities/老李.md'",
                },
                "acknowledge_warnings": {
                    "type": "boolean",
                    "description": "只有界面上的「确认发布」按钮会带; 小鲶不要传",
                    "default": False,
                },
                "file_id": {
                    "type": "string",
                    "description": "一般不传 (自动带上次的); 仅覆盖特定条目时传",
                },
                "scope": {
                    "type": "string",
                    "enum": ["department", "company"],
                    "description": "department=本部门; company=全公司 (管理员审过才全公司可见)。员工没说就不传 (沿用上次)",
                },
            },
            "required": ["wiki_rel_path"],
        },
        "emoji": "📤",
        "toolset": "catfish_native",
        "available": True,
    },
    # 装到 ~/.catfish/wiki-shared/<ns>/<file_id>.md, 只读, 写 .meta.json sidecar 记 publisher/pull 时间.
    {
        "name": "catfish_wiki_install",
        "description": (
            "从部门 wiki-hub 拉一条 wiki 装到本机 (只读, 装后 catfish_wiki_search 可搜到). "
            "员工说'把这条装到本机'或要用 hub 上某条笔记时调. 只能装自己部门的; "
            "重复装 = 更新到最新版; 原作者已撤回的会被拒, 照实告诉员工."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "hub_namespace": {"type": "string", "description": "'dept/<部门>', 原样用列表里拿到的"},
                "hub_file_id": {"type": "string", "description": "服务端 file_id"},
            },
            "required": ["hub_namespace", "hub_file_id"],
        },
        "emoji": "📥",
        "toolset": "catfish_native",
        "available": True,
    },
    # 撤回后中央 PG row 保留 (audit), body/frontmatter 清零, 标 stale_after_unpublish=true.
    {
        "name": "catfish_wiki_unpublish",
        "description": (
            "撤回员工自己发布过的部门 wiki (只能撤自己的). 员工说'撤回那条 / 别让部门看了'时调. "
            "撤回前告诉员工: 中央那份会清空, 但同事已装到本机的副本撤不回."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "hub_namespace": {"type": "string", "description": "'dept/<部门>'"},
                "hub_file_id": {"type": "string"},
                "reason": {"type": "string", "description": "撤回原因, 可空"},
            },
            "required": ["hub_namespace", "hub_file_id"],
        },
        "emoji": "🗑️",
        "toolset": "catfish_native",
        "available": True,
    },
    # 范围: ~/.catfish/wiki/{entities,concepts,queries} + ~/.catfish/wiki-shared/dept/<部门>/.
    # BM25 char-level, 纯离线, 不走 gateway. 装机部门 wiki 物理在本机, 隐私边界同自家.
    {
        "name": "catfish_wiki_search",
        # 11/27: mode=query / browse 是按属性查 (原 catfish_wiki_query 在 tool_search 后面, 模型不去找;
        # 试验见 wiki_query_terms.py 文件头)。说明压到最短: 总量闸 test_tool_schema_budget.py 已经顶格。
        "description": (
            "查员工个人知识库 (含装到本机的部门 wiki)。mode:\n"
            "· search (默认): 关键词 + 语义, 标题 / 别名 / 属性值 / 全文都搜, 每条带类型、属性、状态和最相关一段。"
            "已过期、待确认的默认不列。\n"
            "· query: 按类型和属性筛 / 数 / 排序 —— 「哪些证书年底前到期」「谢竞翔维护的有几张」用它, 比搜索准。"
            "type 和 where.field 直接写中文 (资质 / 到期 / 维护人 / 发证单位), 自动对到属性; 日期用 before / after (YYYY-MM-DD)。"
            "total 是全部符合的条数 (含已过期)。\n"
            "· browse: 看有哪些类型、属性、常见取值 (可带 type)。\n"
            "全文和关系 → catfish_wiki_read。不查邮件 / 本机文件。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["search", "query", "browse"], "description": "默认 search"},
                "query": {"type": "string", "description": "search: 关键词或问题"},
                "top_k": {"type": "integer", "description": "search: 默认 5, 上限 15"},
                "include_expired": {"type": "boolean", "description": "也列已过期的"},
                "include_pending": {"type": "boolean", "description": "也列待确认的"},
                "include_sources": {"type": "boolean", "description": "也列原始资料"},
                "include_withdrawn": {"type": "boolean", "description": "也列已撤回的"},
                "type": {"type": "string", "description": "query / browse: 类型, 例 资质 / 软件 / 人"},
                "where": {"type": "array", "items": {"type": "object"},
                          "description": "query: 全部满足, 每条 {field, eq | contains | before | after | empty}"},
                "status": {"type": "string", "description": "query: 状态, 例 即将到期"},
                "sort": {"type": "string", "description": "query: 升序排的属性"},
                "fields": {"type": "array", "items": {"type": "string"}, "description": "query: 要带的属性, [\"*\"] 全部"},
                "limit": {"type": "integer", "description": "query: 默认 15"},
            },
        },
        "emoji": "📚",
        "toolset": "catfish_native",
        "available": True,
    },
    # ── wiki 读写闭环 ─────────────────────
    #
    # 起因是一次真实的绕圈: 员工让存一份材料进知识库, 存完知识体系 TAB 一直
    # 看不到。鲶鱼当时只有 search + ingest 两个工具, 没有任何一个能回答
    # 「TAB 现在到底有哪些条目」, 只好去翻 sqlite / embeddings / sync_turn 日志
    # 反推, 结论几乎全错。
    #
    # 补 list 是为了让它能查证而不是推测; 补 create 是因为 ingest 只能丢进
    # raw/sources/ 等后台蒸馏, 而 TAB 从不读那个目录 —— 员工要的「存了马上能
    # 看到」以前根本没有对应的工具。
    #
    # list 跟 TAB 同源 (Companion wiki_list_files, 扫 ~/.catfish/wiki/{entities,concepts,queries}
    # 的 .md); wiki_embeddings.db 只用于语义搜索, 不决定 TAB 显示.
    {
        "name": "catfish_wiki_list",
        "description": (
            "列出员工个人知识库全部条目, 结果与知识库显示的完全一致 (不在列表 = TAB 看不到).\n"
            "用于: 员工说'知识库里怎么没有 X / 存了看不到'时先查证, 别猜; 建条目前查重名; "
            "员工问'知识库里都有啥'. ingest 后还没蒸馏的材料不在列表里.\n"
            "按内容找用 catfish_wiki_search."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "entity / concept / query, 不传 = 全部",
                },
                "limit": {
                    "type": "integer",
                    "description": "默认 200, 新的在前",
                },
            },
            "required": [],
        },
        "emoji": "📇",
        "toolset": "catfish_native",
        "available": True,
    },
    {
        "name": "catfish_wiki_create",
        "description": (
            "在员工个人知识库新建条目 (entity / concept), 写完 TAB 立刻可见.\n"
            "员工要'存进知识库'且希望马上看到 → 用这个; 只是把文件/附件归档留底 → "
            "catfish_wiki_ingest (要等后台蒸馏); 都要就两个都调. 改已有条目 → catfish_wiki_update.\n"
            "建前先 catfish_wiki_list 查重名 (近似同名也会被拦). title 直接用中文, 不要转拼音."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "entity (人/公司/系统/证书) 或 concept (流程/方法)",
                },
                "title": {
                    "type": "string",
                    "description": "中文标题, 直接作文件名",
                },
                "body": {
                    "type": "string",
                    "description": "正文 markdown, 不含 frontmatter 和一级标题。长内容别写在这里, 用 body_file",
                },
                "body_file": {
                    "type": "string",
                    "description": (
                        "正文已经存成本机文本文件 (如全文转录 .md) 时给它的路径, 工具自己读, "
                        "不要把几千字再抄进 body。同时给 body 时 body 在前当导语"
                    ),
                },
                "props": {
                    "type": "object",
                    "description": "按类型定义直接填属性 {属性key: 值} (例 cert: cert_no / issuer / valid_until); 正文里按固定句式抽得到的会自动填",
                },
                "allow_similar": {
                    "type": "boolean",
                    "description": "标题跟已有条目很像 (「云堤」vs「云堤公司」) 时默认拒建; 确认是两个不同的东西才传 true",
                },
                "subtype": {
                    "type": "string",
                    "description": "细分类型, 如 person / org / process / 资质",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "related": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {"type": "string"},
                            {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "rel": {
                                        "type": "string",
                                        # 10/23: 内置词表 + 员工登记的自定义关系, 启动时从 contracts 读
                                        "enum": _relation_enum(),
                                        "description": (
                                            "本条目→对方. 隶属=本条目属于对方, 持有=公司→已取得的证书, "
                                            "在办=公司→正在办的证书, 维护=人→证书, 替代=新→旧. 都不贴切才用'关联'"
                                        ),
                                    },
                                },
                                "required": ["name", "rel"],
                                "additionalProperties": False,
                            },
                        ]
                    },
                    "description": "传 {name, rel}; 只传标题或 rel=关联 会进待确认",
                },
            },
            "required": ["kind", "title", "subtype"],
        },
        "emoji": "📝",
        "toolset": "catfish_native",
        "available": True,
    },
    {
        "name": "catfish_wiki_read",
        "description": (
            "读个人知识库某条目全文 + 它的全部关系 (relations: out 本条目→对方, in 别的条目→本条目, "
            "如「谁隶属于这个部门」看 in). rel_path 从 catfish_wiki_search / catfish_wiki_list 拿, "
            "或直接给 name (标题/别名). 返参 visible_in_tab 说明它是否在 TAB 里可见."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "rel_path": {
                    "type": "string",
                    "description": "必须 wiki/ 开头, 例 wiki/entities/X.md",
                },
                "name": {
                    "type": "string",
                    "description": "不知道路径时给条目标题或别名 (完全一致)",
                },
            },
        },
        "emoji": "📖",
        "toolset": "catfish_native",
        "available": True,
    },
    {
        "name": "catfish_wiki_update",
        "description": (
            "修改个人知识库已有条目 (自动备份; 用代码 / patch 直接改会被拦). 先 catfish_wiki_read. "
            "改几处用 edits; 大改才传 content 整篇覆写. 新建用 catfish_wiki_create. "
            "只改属性 (证书编号 / 有效期这类, 见 catfish_wiki_read 的 type_info.properties) 只传 props. "
            "返参有 warning = 会被 TAB 隐藏 (太短且无 frontmatter)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "rel_path": {
                    "type": "string",
                    "description": "必须 wiki/ 开头",
                },
                "content": {
                    "type": "string",
                    "description": "整篇新内容 (含 frontmatter)",
                },
                "content_file": {
                    "type": "string",
                    "description": "新内容已存成本机文本文件时给路径 (代替 content)",
                },
                "base_mtime": {
                    "type": "number",
                    "description": "catfish_wiki_read 返回的 mtime; 带上它, 读过之后被别人改过的页不会被盖掉 (交回现在的内容来合并)",
                },
                "props": {
                    "type": "object",
                    "description": "{属性key: 值}, 空串 = 清掉. 跟 content 二选一",
                },
                "edits": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{old, new}]: old 照抄原文 (要唯一), new 换成什么. 状态变了就换掉旧句, 别在页尾加一段",
                },
            },
            "required": ["rel_path"],
        },
        "emoji": "✏️",
        "toolset": "catfish_native",
        "available": True,
    },
    # 11/07: 按类型 + 属性查 (wiki_types.py, 类型定义见 edge/contracts/wiki_type_schema.json)
    {
        "name": "catfish_wiki_query",
        "description": (
            "按类型和属性查知识库, 跟 catfish_wiki_search mode=query 同一个 (那个在核心里, 优先用它)。"
            "check: true 查哪些条目不合约束。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "description": "例 资质"},
                "where": {"type": "array", "items": {"type": "object"}, "description": "{field, eq | contains | before | after | empty}"},
                "status": {"type": "string"},
                "sort": {"type": "string"},
                "fields": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer"},
                "check": {"type": "boolean", "description": "查约束"},
            },
        },
        "emoji": "🗂️",
        "toolset": "catfish_native",
        "available": True,
    },
    # 背景: 大部分条目是 employee_journal 蒸馏的, 从原始对话到条目过了四次 LLM
    # (summarize → analysis → generation → merge), 失真不可避免.
    # 实测覆盖 (255 条): recorded 28% / recorded-material 25% / inferred 38% / none 7%.
    # 存量 journal 只记 session id 后 6 位, verdict 会标出靠后缀匹配的链.
    {
        "name": "catfish_wiki_trace",
        "description": (
            "追溯知识库条目的来源, 找回原始对话/材料. 用于: 员工质疑'这条不对 / 数字哪来的 / "
            "我什么时候说过'; 你引用某条前拿不准可信度; 员工问是人写的还是 AI 蒸馏的.\n"
            "不要替员工判对错, 把原文摆给他看.\n"
            "引用前必看 provenance: recorded / recorded-material = 有记录的真实来源; "
            "inferred = 仅按标题检索到, 不能证明来源, 转述时必须讲明; none = 查不到, 照实说, 不许编."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "rel_path": {
                    "type": "string",
                    "description": "从 catfish_wiki_list / catfish_wiki_search 拿",
                },
                "with_messages": {
                    "type": "boolean",
                    "description": "拉原始对话正文, 默认 false 只给会话清单",
                },
            },
            "required": ["rel_path"],
        },
        "emoji": "🔍",
        "toolset": "catfish_native",
        "available": True,
    },
    # ── 员工显式入库 wiki (取代老的自动 ingest) ──
    #
    # 老方案 fire-and-forget: 员工上传文件 → ChatInput 自动写
    # ~/.catfish/wiki/raw/sources/ → sync_turn 3b 自动抽 entity/concept.
    # 员工反馈"不是所有文档都要进知识库, 员工显式说才入库", 于是:
    # 1. 删 ChatInput.tsx fire-and-forget (上传只是 chat context, 不污染 wiki).
    # 2. 加本 tool: 员工明说"入库/存 wiki/记住这个文档"才调 → 写 sources/ →
    #    sync_turn 3b 后台 Analysis + Generation 抽到 wiki/entities/ + concepts/ (24h 内).
    # 3. SOUL guidance 同步: 员工明说才调, 不是默认自动. AI-first, 不 hardcode 关键词.
    # 曾发生: 调完 ingest 告诉员工"去 TAB 看", 员工看不到, 陷入一轮查不出原因的排查.
    {
        "name": "catfish_wiki_ingest",
        "description": (
            "把员工的文档 (chat 附件或本机文件) 归档进个人知识库 (raw/sources), 后台逐份读完蒸馏成条目.\n"
            "只在员工明确说要存时调: '存到知识库 / 存 wiki / 入库 / 记住这个文档'. "
            "只是让你看、分析、总结附件时不调; 拿不准就先问'要存到知识库吗?'.\n"
            "蒸馏前 TAB 看不到它, 不要说'已入库去 TAB 看', 应说'原件已归档, 条目待后台生成'. "
            "要马上可见 → 改用/同时调 catfish_wiki_create.\n"
            "pdf / docx / pptx / xlsx 工具自己抽文字; 扫描件和图片抽不出 → 先 vision 逐页识别成文字存成 .md, "
            "再调本工具 (parsed_text_path 指向那个 .md). 同一个原文件再入一次 = 替换旧副本重新读."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kept_path": {
                    "type": "string",
                    "description": "原文件路径 (chat 附件填 attachment.keptPath; 本机文件填它的完整路径)",
                },
                "parsed_text_path": {
                    "type": "string",
                    "description": "已经抽好的文字 (attachment.parsedTextPath, 或你识别扫描件后存的 .md), 有就传, 优先用",
                },
                "filename": {
                    "type": "string",
                    "description": "原文件名 (attachment.name)",
                },
                "reason": {
                    "type": "string",
                    "description": "入库理由, 员工原话或转述, 30-100 字",
                },
            },
            "required": ["kept_path", "filename"],
        },
        "emoji": "📥",
        "toolset": "catfish_native",
        "available": True,
    },
]
