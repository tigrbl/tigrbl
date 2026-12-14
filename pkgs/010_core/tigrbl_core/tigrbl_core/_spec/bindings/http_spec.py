from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Type

from ...config.constants import (
    __JSONRPC_DEFAULT_ENDPOINT__,
    TIGRBL_NESTED_PATHS_ATTR,
)
from ..framing import (
    RecordSpec,
    FramingSpec,
    JsonFramingSpec,
    JsonRpcFramingSpec,
    SseFramingSpec,
    StreamFramingSpec,
    normalize_framing_spec,
)
from ..serde import SerdeMixin
from .exchange import Exchange
from .paths import resolve_binding_path
from .profiles import (
    _PROFILE_DEFAULTS,
    _default_framing_spec_for_profile,
    binding_kind_for,
    validate_app_framing_for_binding,
    validate_binding_profile_exchange,
)


@dataclass(frozen=True, slots=True)
class HttpRestProtocolBindingSpec(SerdeMixin):
    path: str
    methods: tuple[str, ...] = ("GET",)
    framing: FramingSpec = field(default_factory=JsonFramingSpec)
    proto: Literal["http.rest", "https.rest"] = "http.rest"
    profile: Literal["rest"] = "rest"
    exchange: Exchange = "request_response"

    def __post_init__(self) -> None:
        validate_binding_profile_exchange(
            binding_kind=self.proto, exchange=self.exchange
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(
            self, "methods", tuple(str(method).upper() for method in self.methods)
        )
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class HttpJsonRpcProtocolBindingSpec(SerdeMixin):
    method: str
    path: str | None = None
    framing: FramingSpec = field(default_factory=JsonRpcFramingSpec)
    proto: Literal["http.jsonrpc", "https.jsonrpc"] = "http.jsonrpc"
    profile: Literal["jsonrpc"] = "jsonrpc"
    exchange: Exchange = "request_response"

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_binding_path(self.proto, self.path))
        if not self.method:
            raise ValueError("HttpJsonRpcProtocolBindingSpec requires method")
        validate_binding_profile_exchange(
            binding_kind=self.proto, exchange=self.exchange
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(self, "method", str(self.method))
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class HTTPBindingSpec(SerdeMixin):
    proto: Literal["http", "https"] = "http"
    profile: Literal["rest", "jsonrpc", "stream", "sse"] = "rest"
    path: str | None = None
    methods: tuple[str, ...] = ("GET",)
    rpc_method: str | None = None
    endpoint: str = __JSONRPC_DEFAULT_ENDPOINT__
    exchange: Exchange | None = None
    framing: FramingSpec | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "path",
            resolve_binding_path(
                "http.jsonrpc",
                self.path
                if self.path is not None
                else (self.endpoint if self.endpoint.startswith("/") else None),
            )
            if self.profile == "jsonrpc"
            else ("/" if self.path is None else self.path),
        )
        default_exchange, default_framing = _PROFILE_DEFAULTS[self.profile]
        kind = binding_kind_for(proto=self.proto, profile=self.profile)
        exchange = validate_binding_profile_exchange(
            binding_kind=kind,
            exchange=str(self.exchange or default_exchange),
        )
        default_spec = _default_framing_spec_for_profile(self.profile)
        framing = normalize_framing_spec(self.framing, default=default_spec)
        validate_app_framing_for_binding(binding_kind=kind, framing=framing)
        if self.profile == "jsonrpc" and not self.rpc_method:
            raise ValueError("HTTPBindingSpec profile='jsonrpc' requires rpc_method")
        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class RestRequestJson:
    """Opt-in media type, syntax, and top-level shape checks for REST input."""

    shape: Literal["object", "array"]
    wrong_shape_status: Literal[400, 422] = 422

    def __post_init__(self) -> None:
        if self.shape not in ("object", "array"):
            raise ValueError("REST JSON request shape must be object or array")
        if type(self.wrong_shape_status) is not int or self.wrong_shape_status not in (
            400,
            422,
        ):
            raise ValueError("REST JSON wrong_shape_status must be 400 or 422")


@dataclass(frozen=True, slots=True)
class HttpRestBindingSpec(SerdeMixin):
    lifetime: Literal["request"] | None = field(default=None, kw_only=True)
    proto: Literal["http.rest", "https.rest"]
    methods: tuple[str, ...]
    path: str
    profile: Literal["rest"] = "rest"
    exchange: Exchange = "request_response"
    framing: FramingSpec = field(default_factory=JsonFramingSpec)

    request_json: RestRequestJson | dict[str, Any] | None = None

    invocation_selector: str | None = field(default=None, kw_only=True)
    record: RecordSpec | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if self.record is not None or self.invocation_selector is not None:
            if not isinstance(self.record, RecordSpec) or not self.invocation_selector:
                raise ValueError("HTTP invocation requires a record and selector")
            if self.request_json is not None:
                raise ValueError("record decoding conflicts with request_json")
        if self.lifetime not in (None, "request"):
            raise ValueError("HTTP REST requires request lifetime")
        validate_binding_profile_exchange(
            binding_kind=self.proto, exchange=self.exchange
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(self, "framing", framing)
        policy = self.request_json
        if policy is not None:
            if not isinstance(framing, JsonFramingSpec):
                raise ValueError("request_json requires JSON framing")
            if isinstance(policy, dict):
                policy = RestRequestJson(**policy)
            if not isinstance(policy, RestRequestJson):
                raise TypeError("request_json must be a RestRequestJson policy")
            object.__setattr__(self, "request_json", policy)


@dataclass(frozen=True, slots=True)
class HttpJsonRpcBindingSpec(SerdeMixin):
    proto: Literal["http.jsonrpc", "https.jsonrpc"]
    rpc_method: str
    endpoint: str = __JSONRPC_DEFAULT_ENDPOINT__
    profile: Literal["jsonrpc"] = "jsonrpc"
    exchange: Exchange = "request_response"
    framing: FramingSpec = field(default_factory=JsonRpcFramingSpec)

    path: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "path",
            resolve_binding_path(
                "http.jsonrpc",
                self.path
                if self.path is not None
                else (self.endpoint if self.endpoint.startswith("/") else None),
            ),
        )
        validate_binding_profile_exchange(
            binding_kind=self.proto, exchange=self.exchange
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class HttpStreamBindingSpec(SerdeMixin):
    proto: Literal["http.stream", "https.stream"]
    path: str
    methods: tuple[str, ...] = ("GET",)
    profile: Literal["stream"] = "stream"
    exchange: Exchange = "server_stream"
    framing: FramingSpec = field(default_factory=StreamFramingSpec)

    def __post_init__(self) -> None:
        validate_binding_profile_exchange(
            binding_kind=self.proto, exchange=self.exchange
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(self, "framing", framing)


@dataclass(frozen=True, slots=True)
class SseBindingSpec(SerdeMixin):
    proto: Literal["http.sse", "https.sse"] = "http.sse"
    path: str = "/"
    methods: tuple[str, ...] = ("GET",)
    profile: Literal["sse"] = "sse"
    exchange: Exchange = "server_stream"
    framing: FramingSpec = field(default_factory=SseFramingSpec)

    def __post_init__(self) -> None:
        validate_binding_profile_exchange(
            binding_kind=self.proto, exchange=self.exchange
        )
        framing = validate_app_framing_for_binding(
            binding_kind=self.proto,
            framing=self.framing,
        )
        object.__setattr__(self, "framing", framing)


def resolve_rest_nested_prefix(model: Type) -> Optional[str]:
    """Return the configured nested REST prefix for ``model`` if present."""

    cb = getattr(model, TIGRBL_NESTED_PATHS_ATTR, None)
    if callable(cb):
        return cb()
    return getattr(model, "_nested_path", None)
