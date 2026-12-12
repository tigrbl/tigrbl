from dataclasses import dataclass

from ..correlation_spec import CorrelationSpec
from ..dispatch_spec import DispatchSpec
from ..protocol_spec import ApplicationProtocolSpec


@dataclass(frozen=True, slots=True)
class JsonRpcProtocolSpec(ApplicationProtocolSpec):
    name: str = "jsonrpc"
    version: str = "2.0"
    dispatch: DispatchSpec = DispatchSpec("method")
    correlation: CorrelationSpec = CorrelationSpec()


@dataclass(frozen=True, slots=True)
class RestProtocolSpec(ApplicationProtocolSpec):
    name: str = "rest"
    version: str = "1"


@dataclass(frozen=True, slots=True)
class SseProtocolSpec(ApplicationProtocolSpec):
    name: str = "sse"
    version: str = "1"
