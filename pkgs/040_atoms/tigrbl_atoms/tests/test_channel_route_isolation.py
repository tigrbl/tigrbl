import re
from types import SimpleNamespace

import pytest

from tigrbl_atoms.atoms.ingress.route import _resolve_program_id_from_channel


class Context(dict):
    pass


@pytest.mark.parametrize("other", ["wss", "webtransport"])
def test_channel_fallback_only_matches_its_binding(other):
    ctx = Context(channel=SimpleNamespace(protocol="ws", path="/feed/42"))
    ctx.temp = {}
    plan = SimpleNamespace(proto_indices={other: {"exact": {"/feed/42": 3}}})
    assert _resolve_program_id_from_channel(ctx, plan) == -1
    assert ctx.temp == {}
    plan.proto_indices["ws"] = {
        "templated": [
            {"pattern": re.compile(r"^/feed/(?P<item>[0-9]+)$"), "meta_index": 6}
        ]
    }
    assert _resolve_program_id_from_channel(ctx, plan) == 6
    assert ctx["channel"].path_params == {"item": "42"}
    assert (
        ctx.temp["route"]["path_params"]
        == ctx.temp["dispatch"]["path_params"]
        == {"item": "42"}
    )


def test_scope_projection_preserves_io_and_custom_extensions():
    from tigrbl_atoms.atoms.ingress.scope_dispatch import project_scope

    scope = {
        "type": "websocket",
        "scheme": "wss",
        "path": "/echo",
        "extensions": {"vendor.feature": object()},
        "subprotocols": ["one"],
    }
    env = SimpleNamespace(scope=scope, receive=object(), send=object())
    ctx = project_scope(env, SimpleNamespace)
    assert ctx.raw_scope is scope
    assert ctx.raw_receive is env.receive and ctx.raw_send is env.send
    assert (ctx.protocol, ctx.selector) == ("wss", "/echo")
