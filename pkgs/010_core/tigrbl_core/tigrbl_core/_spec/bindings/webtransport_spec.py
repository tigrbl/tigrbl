from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from ..framing import BytesFramingSpec, FramingSpec, RecordSpec, framing_kind
from ..operation_lifetime import OperationLifetime
from ..protocols import ProtocolStreamSpec, StreamFactorySpec
from ..protocols import ApplicationProtocolSpec, NegotiationSpec, SubprotocolSpec
from ..serde import SerdeMixin
from .exchange import Exchange
from .paths import resolve_binding_path
from .profiles import (
    _PROFILE_DEFAULTS,
    WebTransportLane,
    WebTransportStreamKind,
    validate_webtransport_inner_framing,
    validate_webtransport_lane_exchange,
    webtransport_lane_for_profile,
)


def _coerce_webtransport_stream_spec(
    value: "WebTransportStreamSpec | dict[str, Any]",
    *,
    default_name: str = "",
) -> "WebTransportStreamSpec":
    if isinstance(value, WebTransportStreamSpec):
        return value
    return WebTransportStreamSpec(
        name=str(value.get("name") or default_name),
        kind=value.get("kind", "bidi_stream"),  # type: ignore[arg-type]
        opens=value.get("opens"),  # type: ignore[arg-type]
        purpose=value.get("purpose"),  # type: ignore[arg-type]
        framing=value.get("framing"),
    )


def _coerce_webtransport_datagram_spec(
    value: "WebTransportDatagramSpec | dict[str, Any]",
) -> "WebTransportDatagramSpec":
    if isinstance(value, WebTransportDatagramSpec):
        return value
    return WebTransportDatagramSpec(
        name=str(value.get("name") or ""),
        purpose=value.get("purpose"),  # type: ignore[arg-type]
        framing=value.get("framing"),
    )


@dataclass(frozen=True, slots=True)
class WebTransportStreamSpec(SerdeMixin):
    name: str
    kind: WebTransportStreamKind
    framing: FramingSpec
    opens: Literal["first", "peer"] | None = None
    purpose: str | None = None

    def __post_init__(self) -> None:
        kind = str(self.kind)
        if kind not in {"bidi_stream", "unidi_client_stream", "unidi_server_stream"}:
            raise ValueError(f"unsupported WebTransport stream kind {kind!r}")
        framing = validate_webtransport_inner_framing(
            lane=kind, inner_framing=self.framing
        )
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "framing", framing)
        if self.purpose is not None:
            object.__setattr__(self, "purpose", str(self.purpose))


@dataclass(frozen=True, slots=True)
class WebTransportDatagramSpec(SerdeMixin):
    name: str
    framing: FramingSpec
    purpose: str | None = None

    def __post_init__(self) -> None:
        if not str(self.name):
            raise ValueError("WebTransport datagram specs require a name")
        framing = validate_webtransport_inner_framing(
            lane="datagram",
            inner_framing=self.framing,
        )
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "framing", framing)
        if self.purpose is not None:
            object.__setattr__(self, "purpose", str(self.purpose))


@dataclass(frozen=True, slots=True)
class WebTransportProtocolBindingSpec(SerdeMixin):
    path: str | None = None
    control_stream: WebTransportStreamSpec | dict[str, Any] | None = None
    streams: tuple[WebTransportStreamSpec | dict[str, Any], ...] = ()
    datagrams: tuple[WebTransportDatagramSpec | dict[str, Any], ...] = ()
    proto: Literal["webtransport"] = "webtransport"
    profile: Literal["webtransport"] = "webtransport"
    exchange: Exchange = "bidirectional_stream"

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_binding_path(self.proto, self.path))
        validate_webtransport_lane_exchange(lane="session", exchange=self.exchange)
        control = None
        if self.control_stream is not None:
            control = _coerce_webtransport_stream_spec(
                self.control_stream,
                default_name="control",
            )
            if control.kind != "bidi_stream":
                raise ValueError("WebTransport control_stream must use bidi_stream")
            if control.opens != "first":
                raise ValueError("WebTransport control_stream must open first")
        streams = tuple(_coerce_webtransport_stream_spec(item) for item in self.streams)
        datagrams = tuple(
            _coerce_webtransport_datagram_spec(item) for item in self.datagrams
        )
        names = [item.name for item in streams] + [item.name for item in datagrams]
        if any(not name for name in names):
            raise ValueError("WebTransport stream and datagram specs require names")
        if len(set(names)) != len(names):
            raise ValueError("WebTransport lane names must be unique")
        object.__setattr__(self, "control_stream", control)
        object.__setattr__(self, "streams", streams)
        object.__setattr__(self, "datagrams", datagrams)
        object.__setattr__(self, "exchange", "bidirectional_stream")


@dataclass(frozen=True, slots=True)
class WebTransportBindingSpec(SerdeMixin):
    proto: Literal["webtransport"] = "webtransport"
    path: str | None = None
    profile: Literal[
        "webtransport",
        "session",
        "bidi_stream",
        "unidi_client_stream",
        "unidi_server_stream",
        "datagram",
    ] = "webtransport"
    lane: WebTransportLane | None = None
    exchange: Exchange = "bidirectional_stream"
    framing: None = None
    inner_framing: FramingSpec | None = None
    rpc_method: str | None = None

    subscription_ack_version: Literal[1, 2] = 1
    lifetime: OperationLifetime | None = field(default=None, kw_only=True)
    record: RecordSpec | None = field(default=None, kw_only=True)
    stream_factory: StreamFactorySpec | None = field(default=None, kw_only=True)
    queue_capacity: int = field(default=16, kw_only=True)
    exclusive_receive: bool = field(default=False, kw_only=True)

    protocol: ApplicationProtocolSpec | None = field(default=None, kw_only=True)
    negotiation: NegotiationSpec | None = field(default=None, kw_only=True)
    subprotocols: tuple[SubprotocolSpec, ...] = field(default=(), kw_only=True)

    invocation_selector: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_binding_path(self.proto, self.path))
        if self.protocol is not None and not isinstance(
            self.protocol, ApplicationProtocolSpec
        ):
            raise TypeError("invalid application protocol")
        mappings = [p for p in self.subprotocols if isinstance(p, SubprotocolSpec)]
        if self.subprotocols and (
            len(mappings) != len(self.subprotocols)
            or len({p.token for p in mappings}) != len(mappings)
        ):
            raise ValueError("duplicate or mixed subprotocol mappings")

        if type(
            self.subscription_ack_version
        ) is not int or self.subscription_ack_version not in (1, 2):
            raise ValueError("subscription_ack_version must be 1 or 2")
        if self.framing is not None:
            raise ValueError(
                "WebTransportBindingSpec does not accept top-level app framing; "
                "use inner_framing for stream/datagram lanes"
            )
        profile_lane = webtransport_lane_for_profile(self.profile)
        lane = webtransport_lane_for_profile(self.lane or self.profile)
        if (
            self.lane is not None
            and self.profile not in {"webtransport", "session"}
            and lane != profile_lane
        ):
            raise ValueError(
                f"WebTransport lane {lane!r} conflicts with profile {self.profile!r}"
            )
        if type(self.queue_capacity) is not int or self.queue_capacity < 1:
            raise ValueError("queue_capacity must be positive")
        if type(self.exclusive_receive) is not bool or (
            self.exclusive_receive and self.lifetime not in ("session", "stream")
        ):
            raise ValueError("exclusive receive requires a session or stream owner")
        if self.invocation_selector is not None and self.record is None and self.stream_factory is None:
            raise ValueError("invocation requires a record")
        legacy_boundary = (self.lifetime == "datagram" and lane == "datagram") or (
            self.lifetime == "record"
            and lane == "bidi_stream"
            and framing_kind(self.inner_framing) == "jsonrpc"
        )
        if legacy_boundary and self.record is None and self.stream_factory is None:
            object.__setattr__(self, "lifetime", OperationLifetime(self.lifetime))
        elif (
            self.lifetime is not None
            or self.record is not None
            or self.stream_factory is not None
        ):
            lifetime = OperationLifetime(
                self.lifetime if self.lifetime is not None else "record"
            )
            if lifetime not in (
                OperationLifetime.RECORD,
                OperationLifetime.STREAM,
                OperationLifetime.SESSION,
            ):
                raise ValueError(
                    "stream bindings require session, stream or record lifetime"
                )
            if lane not in ("bidi_stream", "unidi_client_stream"):
                raise ValueError("a client-initiated stream lane is required")
            if self.inner_framing is not None and not isinstance(
                self.inner_framing, BytesFramingSpec
            ):
                raise ValueError("record framing requires a byte carrier")
            if (
                self.rpc_method
                or self.protocol
                or self.subprotocols
                or self.negotiation
            ):
                raise ValueError(
                    "explicit stream ownership conflicts with protocol dispatch"
                )
            direction = "bidirectional" if lane == "bidi_stream" else "unidirectional"
            factory = self.stream_factory
            if factory is None:
                if not isinstance(self.record, RecordSpec):
                    raise ValueError("a record or stream factory is required")
                factory = StreamFactorySpec(
                    stream=ProtocolStreamSpec(
                        name=lane, direction=direction, record=self.record
                    ),
                    initiator="client",
                    creation="per_invocation",
                    max_concurrent=1 if self.exclusive_receive else 16,
                )
            if (
                not isinstance(factory, StreamFactorySpec)
                or self.exclusive_receive
                and factory.max_concurrent != 1
                or factory.initiator != "client"
                or factory.stream.direction != direction
                or self.record is not None
                and factory.stream.record != self.record
            ):
                raise ValueError("stream factory conflicts with binding")
            object.__setattr__(self, "lifetime", lifetime)
            object.__setattr__(self, "record", factory.stream.record)
            object.__setattr__(self, "stream_factory", factory)
            object.__setattr__(self, "inner_framing", BytesFramingSpec())
        default_exchange, _default_framing = _PROFILE_DEFAULTS[lane]
        exchange = str(self.exchange or default_exchange)
        if (
            self.exchange == "bidirectional_stream"
            and default_exchange != "bidirectional_stream"
        ):
            exchange = default_exchange
        exchange = validate_webtransport_lane_exchange(lane=lane, exchange=exchange)
        inner_framing = validate_webtransport_inner_framing(
            lane=lane,
            inner_framing=self.inner_framing,
        )
        rpc_method = self.rpc_method
        if rpc_method is not None:
            rpc_method = str(rpc_method).strip()
            if not rpc_method:
                raise ValueError("WebTransport rpc_method must not be empty")
            if lane != "bidi_stream" or framing_kind(inner_framing) != "jsonrpc":
                raise ValueError(
                    "WebTransport rpc_method requires a bidi_stream lane with JSON-RPC framing"
                )
        object.__setattr__(self, "framing", None)
        object.__setattr__(self, "lane", lane)
        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "inner_framing", inner_framing)
        object.__setattr__(self, "rpc_method", rpc_method)
