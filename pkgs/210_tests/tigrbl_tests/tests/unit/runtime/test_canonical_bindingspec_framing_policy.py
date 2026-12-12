from __future__ import annotations

import pytest

import tigrbl
from tigrbl import (
    BINDING_PROFILE_EXCHANGE_SUPPORT,
    HTTPBindingSpec,
    HttpJsonRpcBindingSpec,
    HttpRestBindingSpec,
    HttpStreamBindingSpec,
    JsonRpcFramingSpec,
    SseBindingSpec,
    WebSocketBindingSpec,
    WebTransportBindingSpec,
    WsBindingSpec,
    canonical_binding_kind,
    normalize_binding_spec,
    validate_app_framing_for_binding,
    validate_binding_profile_exchange,
)
from tigrbl_core._spec import (
    JsonFramingSpec,
    MultipartFormDataFramingSpec,
    NdjsonFramingSpec,
    SseFramingSpec,
)
from tigrbl_kernel.protocol_bindings import compile_binding_protocol_plan


def test_canonical_bindingspec_classes_are_public_exports() -> None:
    assert tigrbl.HTTPBindingSpec is HTTPBindingSpec
    assert tigrbl.WebSocketBindingSpec is WebSocketBindingSpec
    assert tigrbl.WebTransportBindingSpec is WebTransportBindingSpec
    assert tigrbl.JsonRpcFramingSpec is JsonRpcFramingSpec


def test_alias_to_canonical_normalization_table_is_stable() -> None:
    rows = (
        (
            HttpRestBindingSpec(proto="http.rest", methods=("GET",), path="/items"),
            HTTPBindingSpec,
            "http.rest",
            "rest",
        ),
        (
            HttpJsonRpcBindingSpec(proto="http.jsonrpc", rpc_method="Item.read"),
            HTTPBindingSpec,
            "http.jsonrpc",
            "jsonrpc",
        ),
        (
            HttpStreamBindingSpec(proto="https.stream", path="/stream"),
            HTTPBindingSpec,
            "https.stream",
            "stream",
        ),
        (
            SseBindingSpec(proto="https.sse", path="/events"),
            HTTPBindingSpec,
            "https.sse",
            "sse",
        ),
        (
            WsBindingSpec(proto="wss", path="/socket"),
            WebSocketBindingSpec,
            "wss",
            "websocket",
        ),
        (
            WebTransportBindingSpec(path="/transport"),
            WebTransportBindingSpec,
            "webtransport",
            "webtransport",
        ),
    )

    for alias, expected_type, expected_kind, expected_profile in rows:
        canonical = normalize_binding_spec(alias)
        assert isinstance(canonical, expected_type)
        assert canonical_binding_kind(canonical) == expected_kind
        assert canonical.profile == expected_profile


def test_profile_and_framing_are_separate_vocabularies() -> None:
    rest = HTTPBindingSpec(
        proto="http", profile="rest", path="/items", framing=JsonFramingSpec()
    )
    rpc = HTTPBindingSpec(
        proto="http",
        profile="jsonrpc",
        rpc_method="Item.read",
        framing=JsonRpcFramingSpec(),
    )
    sse = HTTPBindingSpec(
        proto="https", profile="sse", path="/events", framing=SseFramingSpec()
    )

    assert rest.profile == "rest"
    assert rest.framing == JsonFramingSpec()
    assert rpc.profile == "jsonrpc"
    assert rpc.framing == JsonRpcFramingSpec()
    assert sse.profile == "sse"
    assert sse.framing == SseFramingSpec()


def test_canonical_bindingspecs_serde_roundtrip() -> None:
    specs = (
        HTTPBindingSpec(proto="http", profile="rest", path="/items", methods=("GET",)),
        HTTPBindingSpec(proto="http", profile="jsonrpc", rpc_method="Item.read"),
        HTTPBindingSpec(
            proto="https", profile="stream", path="/stream", framing=NdjsonFramingSpec()
        ),
        WebSocketBindingSpec(
            proto="wss",
            path="/socket",
            framing=JsonRpcFramingSpec(),
            subprotocols=("jsonrpc",),
        ),
        WebTransportBindingSpec(path="/transport"),
    )

    for spec in specs:
        assert spec.__class__.from_json(spec.to_json()) == spec


def test_http_framing_policy_runtime_gates() -> None:
    assert (
        validate_app_framing_for_binding(
            binding_kind="http.rest", framing=JsonFramingSpec()
        )
        == JsonFramingSpec()
    )
    assert (
        validate_app_framing_for_binding(
            binding_kind="http.rest",
            framing=MultipartFormDataFramingSpec(),
        )
        == MultipartFormDataFramingSpec()
    )
    assert (
        validate_app_framing_for_binding(
            binding_kind="http.jsonrpc", framing=JsonRpcFramingSpec()
        )
        == JsonRpcFramingSpec()
    )
    assert (
        validate_app_framing_for_binding(
            binding_kind="http.stream", framing=NdjsonFramingSpec()
        )
        == NdjsonFramingSpec()
    )
    assert (
        validate_app_framing_for_binding(
            binding_kind="http.sse", framing=SseFramingSpec()
        )
        == SseFramingSpec()
    )

    with pytest.raises(ValueError, match="framing"):
        validate_app_framing_for_binding(
            binding_kind="http.rest", framing=SseFramingSpec()
        )
    with pytest.raises(ValueError, match="framing"):
        validate_app_framing_for_binding(
            binding_kind="http.jsonrpc", framing=JsonFramingSpec()
        )
    with pytest.raises(ValueError, match="framing"):
        validate_app_framing_for_binding(
            binding_kind="http.sse", framing=JsonFramingSpec()
        )


def test_http_rest_multipart_form_data_binding_policy_t2() -> None:
    binding = HTTPBindingSpec(
        proto="https",
        profile="rest",
        path="/upload",
        methods=("POST",),
        framing=MultipartFormDataFramingSpec(),
    )
    alias = HttpRestBindingSpec(
        proto="http.rest",
        methods=("POST",),
        path="/upload",
        framing=MultipartFormDataFramingSpec(),
    )
    plan = compile_binding_protocol_plan(
        "Upload.create",
        {
            "kind": "http.rest",
            "path": "/upload",
            "methods": ("POST",),
            "framing": "multipart/form-data",
        },
    )

    assert binding.framing == MultipartFormDataFramingSpec()
    assert alias.framing == MultipartFormDataFramingSpec()
    assert "ingress.receive" in plan["atom_anchors"]
    assert "transport.emit_complete" in plan["atom_anchors"]


@pytest.mark.parametrize(
    "spec",
    (
        lambda: HTTPBindingSpec(
            proto="http",
            profile="jsonrpc",
            rpc_method="Upload.create",
            framing=MultipartFormDataFramingSpec(),
        ),
        lambda: HTTPBindingSpec(
            proto="http",
            profile="stream",
            path="/upload",
            framing=MultipartFormDataFramingSpec(),
        ),
        lambda: HTTPBindingSpec(
            proto="http",
            profile="sse",
            path="/events",
            framing=MultipartFormDataFramingSpec(),
        ),
        lambda: WsBindingSpec(
            proto="ws",
            path="/upload",
            framing=MultipartFormDataFramingSpec(),
        ),
        lambda: WebTransportBindingSpec(inner_framing=MultipartFormDataFramingSpec()),
    ),
)
def test_multipart_form_data_binding_policy_negative_corpus_t2(spec) -> None:
    with pytest.raises(ValueError, match="multipart/form-data|framing"):
        spec()


def test_profile_exchange_policy_matrix_is_public_and_fail_closed() -> None:
    assert BINDING_PROFILE_EXCHANGE_SUPPORT == {
        "http.rest": ("request_response",),
        "https.rest": ("request_response",),
        "http.jsonrpc": ("request_response",),
        "https.jsonrpc": ("request_response",),
        "http.stream": ("server_stream", "client_stream"),
        "https.stream": ("server_stream", "client_stream"),
        "http.sse": ("server_stream",),
        "https.sse": ("server_stream",),
        "ws": ("bidirectional_stream",),
        "wss": ("bidirectional_stream",),
        "webtransport": ("bidirectional_stream", "client_stream", "server_stream"),
    }

    for binding_kind, allowed in BINDING_PROFILE_EXCHANGE_SUPPORT.items():
        for exchange in allowed:
            assert (
                validate_binding_profile_exchange(
                    binding_kind=binding_kind,
                    exchange=exchange,
                )
                == exchange
            )

    with pytest.raises(ValueError, match="unsupported binding"):
        validate_binding_profile_exchange(
            binding_kind="ftp", exchange="request_response"
        )


def test_http_stream_client_stream_exchange_is_governed_request_body_support() -> None:
    binding = HTTPBindingSpec(
        proto="https",
        profile="stream",
        path="/upload",
        exchange="client_stream",
    )
    alias = HttpStreamBindingSpec(
        proto="http.stream",
        path="/upload",
        exchange="client_stream",
    )
    plan = compile_binding_protocol_plan(
        "Upload.append",
        {"kind": "http.stream", "path": "/upload", "exchange": "client_stream"},
    )

    assert binding.exchange == "client_stream"
    assert alias.exchange == "client_stream"
    assert "transport.receive" in plan["atom_anchors"]
    assert tuple(row["subevent"] for row in plan["lifecycle_rows"]) == (
        "stream.chunk.received",
        "stream.receive_complete",
    )


@pytest.mark.parametrize(
    "spec",
    (
        lambda: HTTPBindingSpec(proto="http", profile="rest", exchange="server_stream"),
        lambda: HTTPBindingSpec(
            proto="http",
            profile="jsonrpc",
            rpc_method="Item.read",
            exchange="client_stream",
        ),
        lambda: HTTPBindingSpec(
            proto="http", profile="sse", exchange="bidirectional_stream"
        ),
        lambda: WebSocketBindingSpec(
            proto="ws", path="/socket", exchange="fire_and_forget"
        ),
        lambda: WsBindingSpec(proto="wss", path="/socket", exchange="server_stream"),
        lambda: HttpRestBindingSpec(
            proto="http.rest", methods=("GET",), path="/items", exchange="server_stream"
        ),
        lambda: HttpJsonRpcBindingSpec(
            proto="http.jsonrpc", rpc_method="Item.read", exchange="server_stream"
        ),
        lambda: SseBindingSpec(
            proto="http.sse", path="/events", exchange="client_stream"
        ),
    ),
)
def test_profile_exchange_negative_corpus(spec) -> None:
    with pytest.raises(ValueError, match="exchange"):
        spec()


@pytest.mark.parametrize(
    "binding",
    (
        {"kind": "http.rest", "path": "/items", "exchange": "server_stream"},
        {
            "kind": "http.jsonrpc",
            "rpc_method": "Item.read",
            "exchange": "client_stream",
        },
        {"kind": "http.sse", "path": "/events", "exchange": "bidirectional_stream"},
        {"kind": "ws", "path": "/socket", "exchange": "fire_and_forget"},
        {"kind": "wss", "path": "/socket", "exchange": "server_stream"},
    ),
)
def test_kernel_plan_rejects_profile_exchange_drift(binding) -> None:
    with pytest.raises(ValueError, match="exchange"):
        compile_binding_protocol_plan("Transport.bad", binding)


def test_websocket_jsonrpc_and_ndjson_subprotocol_policy() -> None:
    assert (
        validate_app_framing_for_binding(
            binding_kind="ws",
            framing=JsonRpcFramingSpec(),
            subprotocols=("jsonrpc",),
        )
        == JsonRpcFramingSpec()
    )
    assert WebSocketBindingSpec(
        proto="ws",
        path="/socket",
        framing=JsonRpcFramingSpec(),
    ).subprotocols == ("jsonrpc",)
    assert WsBindingSpec(
        proto="wss",
        path="/socket",
        framing=NdjsonFramingSpec(),
    ).subprotocols == ("ndjson",)
    assert WsBindingSpec(
        proto="wss",
        path="/socket",
        framing=NdjsonFramingSpec(),
        subprotocols=("NDJSON",),
    ).subprotocols == ("ndjson",)


@pytest.mark.parametrize(
    "spec",
    (
        lambda: HTTPBindingSpec(
            proto="http", profile="rest", framing=JsonRpcFramingSpec()
        ),
        lambda: HTTPBindingSpec(
            proto="http",
            profile="jsonrpc",
            rpc_method="Item.read",
            framing=NdjsonFramingSpec(),
        ),
        lambda: HTTPBindingSpec(proto="http", profile="sse", framing=JsonFramingSpec()),
        lambda: WebTransportBindingSpec(framing=JsonRpcFramingSpec()),
    ),
)
def test_profile_framing_confusion_negative_corpus(spec) -> None:
    with pytest.raises(ValueError, match="framing|JSON-RPC|unsupported"):
        spec()


@pytest.mark.parametrize("subtype", ["mixed", "related", "alternative"])
def test_multipart_binding_roundtrip(subtype):
    from tigrbl_atoms.atoms.framing.codec import decode_frame, encode_frame
    from tigrbl_core._spec import framing
    from tigrbl_framing import link_framing

    kind = "multipart/" + subtype
    cls = getattr(tigrbl, f"Multipart{subtype.title()}FramingSpec")
    spec = framing.framing_spec_from_kind(kind)
    assert type(spec) is cls
    for proto in ("http", "https"):
        binding = HTTPBindingSpec(
            proto=proto, profile="rest", methods=("POST",), path="/parts", framing=spec
        )
        assert binding.framing.kind == kind
    with pytest.raises(ValueError, match="framing"):
        validate_app_framing_for_binding(binding_kind="http.jsonrpc", framing=spec)

    wire = encode_frame(
        kind,
        {
            "boundary": "example",
            "parts": [{"content": b"first"}, {"content": b"second"}],
        },
    )
    assert wire["content_type"] == kind + "; boundary=example"
    decoded = decode_frame(kind, wire)
    assert [part["content"] for part in decoded["parts"]] == [b"first", b"second"]
    assert decoded == link_framing(tigrbl.MultipartFramingSpec(media_type=kind)).decode(
        wire
    )
    with pytest.raises(ValueError):
        decode_frame(
            kind, dict(wire, content_type="multipart/form-data; boundary=example")
        )
