"""Link application records independently of carrier I/O."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from tigrbl_framing import RecordPlan
from tigrbl_core._spec.bindings.capabilities import BindingCapabilities
from tigrbl_core._spec.framing import (
    LengthPrefixedFramingSpec,
    JsonRpcFramingSpec,
)
from tigrbl_core._spec.protocols import (
    ApplicationProtocolSpec,
    NegotiationSpec,
    StreamFactorySpec,
    SubprotocolSpec,
)


@dataclass(frozen=True, slots=True)
class ProtocolPlan:
    protocol: ApplicationProtocolSpec
    records: Mapping[str, RecordPlan]
    factories: Mapping[str, StreamFactorySpec]
    pipelines: Mapping = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True)
class SessionPlans:
    candidates: tuple[SubprotocolSpec, ...]
    negotiation: NegotiationSpec
    plans: Mapping[str | None, ProtocolPlan]

    def select_token(self, offers):
        """Pure, prelinked selector for Tigrcorn's pre-CONNECT route table."""
        chosen = self.negotiation.select(self.candidates, tuple(offers))
        return chosen.token if chosen else None

    def select(self, offers):
        return self.plans[self.select_token(offers)]


def link_session(
    binding, capabilities: BindingCapabilities, *, registry=None
) -> SessionPlans:
    proto = binding.proto
    if proto not in capabilities.carriers:
        raise ValueError(f"unsupported carrier {proto}")
    candidates = binding.subprotocols
    fallback = binding.protocol
    if (
        fallback is None
        and getattr(getattr(binding, "framing", None), "kind", None) == "jsonrpc"
    ):
        from tigrbl_core._spec.protocols import JsonRpcProtocolSpec

        fallback = JsonRpcProtocolSpec()
    if (
        not candidates
        and fallback
        and fallback.name == "jsonrpc"
        and proto in ("ws", "wss")
    ):
        candidates = ("jsonrpc",)
    if any(isinstance(c, str) for c in candidates):
        if len(candidates) != 1 or fallback is None:
            raise ValueError("supply a protocol per token")
        candidates = (SubprotocolSpec(candidates[0], fallback),)
        fallback = None
    negotiation = binding.negotiation or NegotiationSpec(required=bool(candidates))
    if candidates and not capabilities.negotiation:
        raise ValueError("negotiation unavailable")
    if not negotiation.required and fallback is None:
        raise ValueError("missing tokenless plan")
    if negotiation.required and (fallback or not candidates):
        raise ValueError(
            "required negotiation needs explicit candidates and no fallback"
        )
    plans = {}
    entries = [(c.token, c.protocol) for c in candidates]
    if fallback:
        entries.append((None, fallback))
    for token, protocol in entries:
        if token in plans:
            raise ValueError("duplicate subprotocol")
        records = {}
        factories = {}
        pipelines = {}

        def attach(name, spec):
            try:
                records[name] = RecordPlan.link(
                    spec, target=capabilities.target, registry=registry
                )
            except ValueError as e:
                raise ValueError(f"{binding.path}[{name}]: {e}") from e

        if protocol.name == "mqtt" and proto not in (
            "ws",
            "wss",
        ):
            raise ValueError("protocol requires WebSocket")
        if protocol.name == "jsonrpc":
            if protocol.version != "2.0" or protocol.session or protocol.record:
                raise ValueError("invalid jsonrpc preset")
            if proto == "webtransport":
                if "client:bidirectional" not in capabilities.streams:
                    raise ValueError("missing control stream capability")
                attach(
                    "control", JsonRpcFramingSpec().record(LengthPrefixedFramingSpec())
                )
            else:
                attach("message", JsonRpcFramingSpec().record())
        elif protocol.session:
            if proto != "webtransport":
                raise ValueError("stream factories require webtransport")
            for factory in protocol.session.streams:
                stream = factory.stream
                effect = f"{factory.initiator}:{stream.direction}"
                if effect not in capabilities.streams:
                    raise ValueError(f"{stream.name}: missing {effect}")
                factories[stream.name] = factory
                attach(stream.name, stream.record)
                if stream.pipeline:
                    from .stream_pipeline import link_pipeline

                    pipelines[stream.name] = link_pipeline(
                        records[stream.name],
                        stream.pipeline,
                        target=capabilities.target,
                    )
            for role in protocol.session.datagrams:
                if (
                    role.record.record_framing.max_record_bytes
                    + len(role.discriminator)
                    > capabilities.datagram_bytes
                ):
                    raise ValueError(f"{role.name}: datagram budget exceeded")
                attach(role.name, role.record)
        elif protocol.record:
            if proto == "webtransport":
                raise ValueError("assign records to stream or datagram roles")
            attach("message", protocol.record)
        else:
            raise ValueError(f"{protocol.name}: no record mapping")
        plans[token] = ProtocolPlan(
            protocol,
            MappingProxyType(records),
            MappingProxyType(factories),
            MappingProxyType(pipelines),
        )
    return SessionPlans(candidates, negotiation, MappingProxyType(plans))


def message_preset(token):
    """Compatibility preset for callers without an explicit record plan."""
    if token != "jsonrpc":
        raise ValueError(f"unsupported session binding {token}")
    return RecordPlan.link(JsonRpcFramingSpec().record())
