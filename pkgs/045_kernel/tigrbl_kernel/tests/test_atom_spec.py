from dataclasses import FrozenInstanceError

import pytest

from tigrbl_atoms.atoms.dispatch import op_resolve
from tigrbl_atoms.atoms.egress import linked
from tigrbl_atoms.effects import spec_for
from tigrbl_core._spec import AtomLifetime, AtomSpec
from tigrbl_kernel.atoms import _wrap_atom


def test_catalog_declarations_and_opaque_defaults():
    atom = op_resolve.INSTANCE
    assert atom.spec == AtomSpec(atom.name, atom.anchor)
    assert (
        _wrap_atom(atom, anchor=atom.anchor).__tigrbl_atom_spec__.anchor == atom.anchor
    )
    spec = spec_for(lambda ctx: None)
    assert spec.lifetime is AtomLifetime.INVOCATION
    assert spec.effects.performs_io and spec.effects.may_suspend
    assert not spec.compilation.inlineable
    with pytest.raises(FrozenInstanceError):
        spec.name = "unsafe"
    assert spec_for(linked.shape).compilation.inlineable


def test_selection_cannot_leak_into_rerouted_invocations():
    from types import SimpleNamespace

    temp = dict(
        program_id=3,
        webtransport_selection=SimpleNamespace(selector="/wt:a", program_id=3),
    )
    resolve = op_resolve._selected_index
    assert resolve(temp, "webtransport.jsonrpc", "/wt:a") == 3
    assert resolve(temp, "webtransport.jsonrpc", "/wt:b") is None
    assert resolve(temp, "http.jsonrpc", "/wt:a") is None
    temp["program_id"] = 2
    assert resolve(temp, "webtransport.jsonrpc", "/wt:a") is None


@pytest.mark.parametrize("prior", [False, True])
def test_fused_output_and_status_preserve_observable_state(prior):
    import asyncio
    from types import SimpleNamespace
    from tigrbl_kernel.atom_runs import compile_run

    def fresh():
        return SimpleNamespace(
            bag={},
            status_code=201,
            result={"created": True},
            temp={
                "route": {"rpc_envelope": {"jsonrpc": "2.0", "id": 0}},
                "egress": {"wire_payload": 0} if prior else {},
            },
        )

    expected, actual = fresh(), fresh()
    linked.shape(expected)
    linked.finalize(expected)
    run = compile_run(
        (
            ("shape", 0, ((linked.shape, False),)),
            ("finalize", 0, ((linked.finalize, False),)),
        ),
        None,
        None,
    )
    asyncio.run(run(actual))
    del actual.phase
    assert expected == actual
    assert actual.status_code == 200
    assert actual.transport_response["headers"] is not actual.response_headers


def test_http_identity_isolation_and_traceparent():
    from tigrbl_atoms.atoms.ingress.identity import prepare_transport_identity

    scope = {"type": "http"}
    one = prepare_transport_identity(scope)
    two = prepare_transport_identity(scope)
    assert one == two and one is not two
    assert len({one[k] for k in ("request_id", "correlation_id", "trace_id")}) == 3
    assert len(one["span_id"]) == 16
    trace = b"00-" + b"1" * 32 + b"-" + b"2" * 16 + b"-01"
    assert (
        prepare_transport_identity(
            {"type": "http", "headers": [(b"traceparent", trace)]}
        )["trace_id"]
        == "1" * 32
    )


def test_request_prerequisites_and_lifetimes():
    from tigrbl_atoms.atoms.ingress import identity_specs as ids
    from tigrbl_kernel.asgi_dispatch import AsgiLifecycle, _compile_ingress

    assert ids.REQUEST.lifetime is AtomLifetime.REQUEST
    assert _compile_ingress(AsgiLifecycle.REQUEST, ids.HTTP).request_bound
    assert not _compile_ingress(
        AsgiLifecycle.WEBSOCKET_SESSION, ids.WEBSOCKET
    ).request_bound
    with pytest.raises(ValueError, match="prerequisites"):
        _compile_ingress(AsgiLifecycle.REQUEST, ids.HTTP[1:])
    with pytest.raises(ValueError, match="request scope"):
        _compile_ingress(AsgiLifecycle.WEBTRANSPORT_SESSION, ids.HTTP)


class _BoundPayload(dict):
    pass


class _Connection:
    connection_id = "c"

    def request(self, request, stream=None):
        payload = _BoundPayload(
            version=1, connection_id=self.connection_id, request_id=request
        )
        payload.connection = self
        if stream is not None:
            payload["http_stream_id"] = str(stream)
        return payload


def test_http_request_and_invocation_isolation():
    from tigrbl_atoms.atoms.ingress.identity import (
        invocation_identity,
        prepare_transport_identity,
    )

    connection = _Connection()
    identities = []
    for i in range(2):
        metadata = connection.request(str(i), i)
        scope = {"type": "http", "extensions": {"tigr.transport_identity": metadata}}
        identity = prepare_transport_identity(scope, borrow=True)
        assert identity["connection_id"] == "c"
        assert identity["request_id"] == identity["http_stream_id"] == str(i)
        assert "transport_session_id" not in identity
        first, second = invocation_identity(identity), invocation_identity(identity)
        assert first["invocation_id"] != second["invocation_id"]
        assert first["parent_span_id"] == identity["span_id"]
        assert "invocation_id" not in prepare_transport_identity(scope)
        identities.append(identity)
    for key in ("trace_id", "span_id", "correlation_id"):
        assert identities[0][key] != identities[1][key]


def test_bound_response_capability_and_traceparent():
    from tigrbl_atoms.atoms.transport.asgi_channel import bind_asgi_ingress
    from tigrbl_atoms.protocol_scope import project_asgi_scope

    class Sender:
        def bind_tigr_correlation(self, value):
            self.value = value
            return True

    metadata = _Connection().request("r")
    for traced in (False, True):
        scope = {
            "type": "http",
            "extensions": {"tigr.transport_identity": metadata},
            "state": {"tigrbl_trusted_correlation": True},
            "headers": [
                (b"x-correlation-id", b"trusted"),
                (b"traceparent", b"00-" + b"1" * 32 + b"-" + b"2" * 16 + b"-01"),
            ],
        }
        sender = Sender()
        events = []
        send = bind_asgi_ingress(
            scope,
            project_asgi_scope(scope),
            sender,
            events.append if traced else None,
            request_bound=True,
        )
        assert (send is sender) == (not traced)
        if not traced:
            assert sender.value == b"trusted"
        identity = scope["state"]["_tigrbl_transport_identity"]
        assert identity["trace_id"] == "1" * 32
        assert identity["parent_span_id"] == "2" * 16
        assert identity["correlation_id"] == "trusted"


def test_invalid_binding_falls_back_to_live_mapping():
    from tigrbl_atoms.atoms.ingress.identity import prepare_transport_identity

    payload = _Connection().request("r")
    payload["connection_id"] = "new"
    scope = {"type": "http", "extensions": {"tigr.transport_identity": payload}}
    assert prepare_transport_identity(scope)["connection_id"] == "new"
    payload["version"] = True
    scope = {"type": "http", "extensions": {"tigr.transport_identity": payload}}
    result = prepare_transport_identity(scope)
    assert "connection_id" not in result and "identity_diagnostic" in result


def test_async_correlation_capability_uses_standard_sender():
    from tigrbl_atoms.atoms.transport.asgi_channel import bind_asgi_ingress
    from tigrbl_atoms.protocol_scope import project_asgi_scope

    class Sender:
        async def bind_tigr_correlation(self, value):
            raise AssertionError("async binding must not be invoked")

    scope = {"type": "http"}
    sender = Sender()
    send = bind_asgi_ingress(
        scope, project_asgi_scope(scope), sender, None, request_bound=True
    )
    assert send is not sender
