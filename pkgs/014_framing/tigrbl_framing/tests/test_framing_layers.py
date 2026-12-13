"""Enforce the provider boundaries at import, linking and wire level."""

from types import SimpleNamespace

import pytest
from tigrbl_core._spec import framing as spec
from tigrbl_core._spec.serialization import JsonCodecSpec, TextCodecSpec
from tigrbl_framing import (
    APPLICATION_PROVIDERS,
    RECORD_PROVIDERS,
    FramingRegistry,
    link_record,
    link_record_framing,
    link_application_framing,
    ndjson_record,
)


def test_families_are_disjoint_and_enforce_direction():
    assert not APPLICATION_PROVIDERS.keys() & RECORD_PROVIDERS.keys()
    for provider in RECORD_PROVIDERS.values():
        assert isinstance(provider.CAPABILITIES, spec.RecordFramingCapabilities)
    for provider in APPLICATION_PROVIDERS.values():
        assert isinstance(provider.CAPABILITIES, spec.ApplicationFrameCapabilities)
    with pytest.raises(ValueError, match="byte framer"):
        link_record_framing(spec.JsonRpcFramingSpec())
    with pytest.raises(ValueError, match="record boundary"):
        link_application_framing(spec.WholeMessageFramingSpec())
    assert link_application_framing(
        spec.MultipartMixedFramingSpec()
    ).capabilities.supports_nesting
    assert not link_application_framing(
        spec.SseFramingSpec()
    ).capabilities.supports_decode
    assert link_record_framing(
        spec.LengthPrefixedFramingSpec()
    ).capabilities.supports_fragmentation


def test_old_record_declarations_load_and_emit_canonical_names():
    boundary = spec.LengthPrefixedFramingSpec()
    current = spec.RecordSpec(JsonCodecSpec(), record_framing=boundary)
    with pytest.warns(DeprecationWarning, match="record_framing"):
        assert spec.RecordSpec(JsonCodecSpec(), framing=boundary) == current
    payload = current.to_dict()
    assert "framing" not in payload
    payload["framing"] = payload.pop("record_framing")
    payload["framing"]["__dataclass__"] = (
        "tigrbl_core._spec.framing.length_prefixed_spec:LengthPrefixedFramingSpec"
    )
    with pytest.warns(DeprecationWarning, match="record_framing"):
        assert spec.RecordSpec.from_dict(payload) == current
    with pytest.raises(TypeError):
        spec.RecordSpec(JsonCodecSpec(), boundary, framing=boundary)
    rpc = spec.JsonRpcFramingSpec().record(boundary)
    assert spec.RecordSpec.from_json(rpc.to_json()) == rpc


def test_incremental_ndjson_preset_and_reader_isolation():
    linked = link_record(ndjson_record(max_record_bytes=16))
    a, b = linked.reader(), linked.reader()
    wire = linked.encode({"a": 1})
    assert wire == b'{"a":1}\n'
    assert a.feed(wire[:3]) == []
    assert b.feed(wire * 2, final=True) == [{"a": 1}] * 2
    assert a.feed(wire[3:], final=True) == [{"a": 1}]
    with pytest.raises(ValueError):
        linked.reader().feed(b'{"a": 1}', final=True)


def test_binary_boundary_is_independent_of_envelope_validation():
    plan = link_application_framing(spec.AppFrameFramingSpec(3))
    reader = plan.new_decoder()
    one, two = (plan.encode({"kind": 3, "payload": x}) for x in (b"", b"abc"))
    assert list(reader.feed(one[:5])) == []
    assert list(reader.feed(one[5:] + two)) == [plan.decode(one), plan.decode(two)]
    with pytest.raises(ValueError, match="limit"):
        list(reader.feed(two[:7] + bytes([4])))
    assert list(reader.feed(two)) == [plan.decode(two)]
    assert list(reader.feed(one[:1])) == []
    with pytest.raises(ValueError, match="incomplete"):
        reader.finish()


class CustomFrame(spec.ApplicationFramingSpec):
    pass


def test_compiler_local_discovery_binds_once(monkeypatch):
    calls = []
    caps = spec.ApplicationFrameCapabilities("custom", supported_codecs=("json",))

    def bind(declaration):
        calls.append(declaration)
        return spec.StructuredFraming(caps, lambda x: [x], lambda x: x[0])

    provider = SimpleNamespace(CAPABILITIES=caps, link=bind)
    plugin = SimpleNamespace(
        name="custom", load=lambda: lambda: (CustomFrame, provider)
    )
    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda group: [plugin] if group == "tigrbl.framing.application" else [],
    )
    registry = FramingRegistry().discover()
    frame = CustomFrame("custom")
    declaration = spec.RecordSpec(
        JsonCodecSpec(), spec.WholeMessageFramingSpec(), application_frame=frame
    )
    linked = link_record(declaration, registry=registry)
    for item in range(3):
        assert linked.reader().feed(linked.encode(item)) == [item]
    assert calls == [frame]
    with pytest.raises(ValueError, match="unsupported framing spec"):
        link_record(declaration)
    with pytest.raises(ValueError, match="duplicate"):
        registry.discover()
    with pytest.raises(TypeError):
        registry.register_record_framing(spec.RecordFramingSpec, provider)
    with pytest.raises(ValueError, match="serialization"):
        link_record(
            spec.RecordSpec(
                TextCodecSpec(), spec.WholeMessageFramingSpec(), application_frame=frame
            ),
            registry=registry,
        )


def test_record_provider_registration_is_local():
    class Boundary(spec.WholeMessageFramingSpec):
        pass

    registry = FramingRegistry()
    provider = RECORD_PROVIDERS[spec.WholeMessageFramingSpec]
    registry.register_record_framing(Boundary, provider)
    assert link_record_framing(Boundary(), registry=registry).new_framer().feed(
        b"x"
    ) == [b"x"]
    with pytest.raises(ValueError, match="duplicate"):
        registry.register_record_framing(Boundary, provider)
