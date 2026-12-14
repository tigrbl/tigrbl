from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from ..framing import FramingSpec, JsonRpcFramingSpec, TextFramingSpec
from ..operation_lifetime import OperationLifetime
from ..serialization import BytesCodecSpec, TextCodecSpec
from ..framing import RecordSpec, WholeMessageFramingSpec
from ..protocols import ApplicationProtocolSpec, NegotiationSpec, SubprotocolSpec
from ..serde import SerdeMixin
from .exchange import Exchange
from .paths import resolve_binding_path
from .profiles import (
    derive_websocket_subprotocols,
    validate_app_framing_for_binding,
    validate_binding_profile_exchange,
)


@dataclass(frozen=True, slots=True)
class WebSocketProtocolBindingSpec(SerdeMixin):
    path: str | None = None
    framing: FramingSpec = field(default_factory=TextFramingSpec)
    proto: Literal["ws", "wss"] = "ws"
    profile: Literal["websocket"] = "websocket"
    exchange: Exchange = "bidirectional_stream"

    subscription_ack_version: Literal[1, 2] = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_binding_path(self.proto, self.path))
        if type(
            self.subscription_ack_version
        ) is not int or self.subscription_ack_version not in (1, 2):
            raise ValueError("subscription_ack_version must be 1 or 2")
        exchange = validate_binding_profile_exchange(
            binding_kind=self.proto,
            exchange=self.exchange,
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class WebSocketBindingSpec(SerdeMixin):
    proto: Literal["ws", "wss"] = "ws"
    profile: Literal["websocket"] = "websocket"
    path: str | None = None
    subprotocols: tuple[str | SubprotocolSpec, ...] = ()
    exchange: Exchange = "bidirectional_stream"
    framing: FramingSpec = field(default_factory=TextFramingSpec)

    protocol: ApplicationProtocolSpec | None = field(default=None, kw_only=True)
    negotiation: NegotiationSpec | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_binding_path(self.proto, self.path))
        if self.protocol is not None and not isinstance(
            self.protocol, ApplicationProtocolSpec
        ):
            raise TypeError("invalid application protocol")
        mappings = [p for p in self.subprotocols if isinstance(p, SubprotocolSpec)]
        if any(
            not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", m.token) for m in mappings
        ):
            raise ValueError("invalid WebSocket token")
        if mappings and (
            len(mappings) != len(self.subprotocols)
            or len({p.token for p in mappings}) != len(mappings)
        ):
            raise ValueError("duplicate or mixed subprotocol mappings")

        if self.protocol and self.protocol.name == "jsonrpc":
            if not isinstance(self.framing, (TextFramingSpec, JsonRpcFramingSpec)):
                raise ValueError("conflicting JSON-RPC framing")
            object.__setattr__(self, "framing", JsonRpcFramingSpec())
        subprotocols = (
            self.subprotocols
            if mappings
            else derive_websocket_subprotocols(
                framing=self.framing,
                subprotocols=self.subprotocols,
            )
        )
        exchange = validate_binding_profile_exchange(
            binding_kind=self.proto,
            exchange=self.exchange,
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
            subprotocols=tuple(p.token for p in mappings) if mappings else subprotocols,
        )
        object.__setattr__(self, "subprotocols", subprotocols)
        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class WsBindingSpec(SerdeMixin):
    lifetime: OperationLifetime | None = field(default=None, kw_only=True)
    record: RecordSpec | None = field(default=None, kw_only=True)
    proto: Literal["ws", "wss"] = "ws"
    path: str | None = None
    subprotocols: tuple[str | SubprotocolSpec, ...] = ()
    profile: Literal["websocket"] = "websocket"
    exchange: Exchange = "bidirectional_stream"
    framing: FramingSpec = field(default_factory=TextFramingSpec)

    subscription_ack_version: Literal[1, 2] = 1

    protocol: ApplicationProtocolSpec | None = field(default=None, kw_only=True)
    negotiation: NegotiationSpec | None = field(default=None, kw_only=True)

    invocation_selector: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_binding_path(self.proto, self.path))
        if self.protocol is not None and not isinstance(
            self.protocol, ApplicationProtocolSpec
        ):
            raise TypeError("invalid application protocol")
        mappings = [p for p in self.subprotocols if isinstance(p, SubprotocolSpec)]
        if any(
            not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", m.token) for m in mappings
        ):
            raise ValueError("invalid WebSocket token")
        if mappings and (
            len(mappings) != len(self.subprotocols)
            or len({p.token for p in mappings}) != len(mappings)
        ):
            raise ValueError("duplicate or mixed subprotocol mappings")

        if type(
            self.subscription_ack_version
        ) is not int or self.subscription_ack_version not in (1, 2):
            raise ValueError("subscription_ack_version must be 1 or 2")
        if self.protocol and self.protocol.name == "jsonrpc":
            if not isinstance(self.framing, (TextFramingSpec, JsonRpcFramingSpec)):
                raise ValueError("conflicting JSON-RPC framing")
            object.__setattr__(self, "framing", JsonRpcFramingSpec())
        subprotocols = (
            self.subprotocols
            if mappings
            else derive_websocket_subprotocols(
                framing=self.framing,
                subprotocols=self.subprotocols,
            )
        )
        exchange = validate_binding_profile_exchange(
            binding_kind=self.proto,
            exchange=self.exchange,
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
            subprotocols=tuple(p.token for p in mappings) if mappings else subprotocols,
        )
        object.__setattr__(self, "subprotocols", subprotocols)
        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "framing", framing)

        protocol_record = getattr(self.protocol, "record", None)
        if protocol_record is not None:
            if self.record is not None and self.record != protocol_record:
                raise ValueError("conflicting WebSocket record declarations")
            object.__setattr__(self, "record", protocol_record)
        if self.invocation_selector is not None and self.record is None:
            raise ValueError("invocation requires a record")
        if self.lifetime is None and self.record is None:
            return
        lifetime = OperationLifetime(
            self.lifetime if self.lifetime is not None else "record"
        )
        if lifetime not in (
            OperationLifetime.SESSION,
            OperationLifetime.STREAM,
            OperationLifetime.RECORD,
        ):
            raise ValueError("invalid WebSocket operation lifetime")
        object.__setattr__(self, "lifetime", lifetime)
        if framing.kind == "jsonrpc":
            if lifetime != "record" or self.record is not None:
                raise ValueError("JSON-RPC owns its WebSocket record binding")
            return
        if lifetime == "session" and self.record is None:
            return
        if framing.kind not in ("text", "bytes", "binary"):
            raise ValueError("use a text or byte carrier for WebSocket records")
        if self.record is None:
            object.__setattr__(self, "record", self.native_record())
        elif not isinstance(self.record, RecordSpec):
            raise TypeError("expected a WebSocket RecordSpec")

    def native_record(self):
        codec = TextCodecSpec() if self.framing.kind == "text" else BytesCodecSpec()
        return RecordSpec(codec, WholeMessageFramingSpec())
