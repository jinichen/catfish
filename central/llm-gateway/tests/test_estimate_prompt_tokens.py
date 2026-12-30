"""prompt token 估算 (fallback.estimate_prompt_tokens)。"""
from __future__ import annotations

from catfish_gateway.fallback import estimate_prompt_tokens


def test_estimate_empty():
    assert estimate_prompt_tokens([]) == 0
    assert estimate_prompt_tokens(None) == 0


def test_estimate_single_string():
    """中文 1000 字 → ~500 tokens (chars / 2)"""
    msgs = [{"role": "user", "content": "中" * 1000}]
    assert estimate_prompt_tokens(msgs) == 500


def test_estimate_multipart_text_only_counts():
    """multipart vision: image_url 不算, 只算 text"""
    msgs = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "看这张图"},  # 4 字 / 2 = 2
            {"type": "image_url", "image_url": {"url": "data:..."}},  # 不算
        ],
    }]
    assert estimate_prompt_tokens(msgs) == 2


def test_estimate_tool_call_arguments_counted():
    """assistant 的 tool_calls.arguments 也算 (不然漏算长 args)"""
    msgs = [{
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"function": {"name": "x", "arguments": "a" * 100}},
        ],
    }]
    assert estimate_prompt_tokens(msgs) == 50


def test_estimate_multi_turn():
    """多 message 累加"""
    msgs = [
        {"role": "system", "content": "S" * 100},  # 50
        {"role": "user", "content": "U" * 200},    # 100
        {"role": "assistant", "content": "A" * 50},  # 25
    ]
    assert estimate_prompt_tokens(msgs) == 175


def test_estimate_includes_tools_schema():
    """tools schema 应该算进 prompt 估算"""
    from catfish_gateway.fallback import estimate_prompt_tokens

    messages = [{"role": "user", "content": "hi"}]
    # 不传 tools
    without_tools = estimate_prompt_tokens(messages)

    # 传 50 个 tool (模拟 catfish 实际场景)
    tools = [
        {
            "type": "function",
            "function": {
                "name": f"tool_{i}",
                "description": "A test tool that does X" * 20,  # ~400 char desc
                "parameters": {
                    "type": "object",
                    "properties": {
                        "arg1": {"type": "string", "description": "arg description"},
                        "arg2": {"type": "number"},
                    },
                },
            },
        }
        for i in range(50)
    ]
    with_tools = estimate_prompt_tokens(messages, tools=tools)

    # tools 50 个 * 大约 600 char/tool = 30K char / 4 char/token = 7.5K token
    assert with_tools > without_tools, "加 tools 后估算应该变大"
    assert with_tools - without_tools > 5000, (
        f"50 tools 应至少加 5K token, 实际只 +{with_tools - without_tools}"
    )


def test_estimate_no_tools_unchanged():
    """tools=None / [] → 跟没传 tools 一样"""
    from catfish_gateway.fallback import estimate_prompt_tokens

    messages = [{"role": "user", "content": "hi"}]
    none_val = estimate_prompt_tokens(messages, tools=None)
    empty = estimate_prompt_tokens(messages, tools=[])
    no_arg = estimate_prompt_tokens(messages)
    assert none_val == empty == no_arg


def test_estimate_tools_only_no_messages():
    """没 messages 但有 tools — 也能估"""
    from catfish_gateway.fallback import estimate_prompt_tokens

    tools = [
        {"type": "function", "function": {"name": "test", "parameters": {}}}
    ]
    n = estimate_prompt_tokens([], tools=tools)
    assert n > 0, "tools schema 也应有 token 数"
