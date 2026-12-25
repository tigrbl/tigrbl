"""Concrete generic class implementations for tigrbl."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "Alias": "_alias",
    "Binding": "_binding",
    "BindingRegistry": "_binding",
    "App": "_app",
    "Column": "_column",
    "Engine": "_engine",
    "Hook": "_hook",
    "Op": "_op",
    "Route": "_route",
    "Router": "_router",
    "Schema": "_schema",
    "ForeignKey": "_storage",
    "StorageTransform": "_storage",
    "BulkCrudTable": "_table",
    "CrudTable": "_table",
    "EventStreamTable": "_table",
    "JsonRpcBulkCrudTable": "_table",
    "JsonRpcOlapTable": "_table",
    "JsonRpcOltpTable": "_table",
    "JsonRpcTable": "_table",
    "LtapTable": "_ltap",
    "SnapshotTable": "_ltap",
    "OlapTable": "_table",
    "OltpTable": "_table",
    "RealtimeTable": "_table",
    "RestBulkCrudTable": "_table",
    "RestJsonRpcOlapTable": "_table",
    "RestJsonRpcOltpTable": "_table",
    "RestJsonRpcTable": "_table",
    "RestOlapTable": "_table",
    "RestOltpTable": "_table",
    "RestTable": "_table",
    "SseTable": "_table",
    "StreamTable": "_table",
    "Table": "_table",
    "WebSocketJsonRpcTable": "_table",
    "WebSocketTable": "_table",
    "WebTransportBidiTable": "_table",
    "WebTransportClientStreamTable": "_table",
    "WebTransportDatagramTable": "_table",
    "WebTransportServerStreamTable": "_table",
    "WebTransportTable": "_table",
    "Template": "_response",
    "TableRegistry": "_table_registry",
    "Response": "_response",
    "TransportResponse": "_response",
    "JSONResponse": "_json_response",
    "HTMLResponse": "_html_response",
    "PlainTextResponse": "_plain_text_response",
    "StreamingResponse": "_streaming_response",
    "EventStreamResponse": "_event_stream_response",
    "EngineSession": "_engine_session",
    "EngineSession": "_session",
    "FileResponse": "_file_response",
    "RedirectResponse": "_redirect_response",
    "Request": "_request",
    "UploadedFile": "_request",
    "WebSocket": "_websocket",
    "Webhook": "_webhook",
    "Body": "_body",
    "Depends": "dependencies",
    "APIKey": "_security",
    "HTTPBasic": "_security",
    "HTTPBearer": "_security",
    "OAuth2": "_security",
    "OpenIdConnect": "_security",
    "MutualTLS": "_security",
    "TigrblApp": "tigrbl_app",
    "TigrblRouter": "tigrbl_router",
    "BackgroundTask": "_background",
    "wrap_sessionmaker": "_engine_session",
    "allow_anon": "_allow_anon",
    "Middleware": "_middleware",
    "CORSMiddleware": "_cors_middleware",
}

__all__ = list(_EXPORTS)

for _symbol in __all__:
    globals().pop(_symbol, None)


def __getattr__(name: str) -> Any:
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(name)
    module = import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value
