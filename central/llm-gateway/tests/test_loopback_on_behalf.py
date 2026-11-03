"""11/03 林舟「记到员工名下」: 网关替员工写主动搭话开场白, 配额日志记到员工, 不再是 internal:gateway-loopback。"""
from __future__ import annotations

from catfish_gateway import proactive
from catfish_gateway.auth import User, resolve_effective_user_email


def _loopback() -> User:
    return User(sub="internal:gateway-loopback", role="admin", tier="internal", auth_method="internal_loopback")


def test_网关自调带员工就记员工():
    assert resolve_effective_user_email(_loopback(), "alice@example-corp.cn") == "alice@example-corp.cn"


def test_没带或不像email还是内部身份():
    assert resolve_effective_user_email(_loopback(), None) == "internal:gateway-loopback"
    assert resolve_effective_user_email(_loopback(), "client:hermes-cli") == "internal:gateway-loopback"


def test_普通员工令牌带别人的头照旧忽略():
    assert resolve_effective_user_email(User(sub="alice@example-corp.cn"), "bob@example-corp.cn") == "alice@example-corp.cn"


def test_开场白请求带上员工():
    assert proactive._on_behalf_of("alice@example-corp.cn") == {"X-Catfish-User": "alice@example-corp.cn"}
    assert proactive._on_behalf_of(None) == {}
