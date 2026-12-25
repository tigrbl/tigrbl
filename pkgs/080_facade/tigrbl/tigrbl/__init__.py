"""Tigrbl public API facade over split core packages."""

from __future__ import annotations

from importlib import import_module
from pkgutil import extend_path
import sys

__path__ = extend_path(__path__, __name__)


# Compatibility aliases so legacy ``tigrbl.<segment>`` imports resolve to
# the new split packages.
_ALIAS_MODULES = {
    "_spec": "tigrbl_core._spec",
    "_base": "tigrbl_base._base",
    "_concrete": "tigrbl_concrete._concrete",
    "core": "tigrbl_ops_oltp",
    "runtime": "tigrbl_runtime.runtime",
    "executors": "tigrbl_runtime.executors",
    "atoms": "tigrbl_atoms.atoms",
}


def _optional_import(path: str):
    try:
        return import_module(path)
    except ImportError:
        return None


def _install_alias(alias: str, target: str) -> None:
    module = _optional_import(target)
    if module is None:
        return

    alias_name = f"{__name__}.{alias}"
    sys.modules.setdefault(alias_name, module)

    target_prefix = f"{target}."
    alias_prefix = f"{alias_name}."
    for name, loaded in tuple(sys.modules.items()):
        if name.startswith(target_prefix):
            suffix = name[len(target_prefix) :]
            sys.modules.setdefault(f"{alias_prefix}{suffix}", loaded)

    module_path = getattr(module, "__path__", None)
    if not module_path:
        return

    from pkgutil import walk_packages

    for info in walk_packages(module_path, target_prefix):
        # Only explicit imports of the legacy framing shim should warn.
        if info.name == "tigrbl_core._spec.framing.compatibility":
            continue
        submodule = _optional_import(info.name)
        if submodule is None:
            continue
        suffix = info.name[len(target_prefix) :]
        sys.modules.setdefault(f"{alias_prefix}{suffix}", submodule)


for alias, target in _ALIAS_MODULES.items():
    _install_alias(alias, target)

for alias, target in {
    "runtime.events": "tigrbl_kernel.events",
    "runtime.labels": "tigrbl_kernel.labels",
    "runtime.status": "tigrbl_typing.status",
}.items():
    _install_alias(alias, target)
    parent_alias, attr_name = alias.rsplit(".", 1)
    parent_module = sys.modules.get(f"{__name__}.{parent_alias}")
    target_module = sys.modules.get(target) or _optional_import(target)
    if parent_module is not None and target_module is not None:
        setattr(parent_module, attr_name, target_module)


from tigrbl_concrete.callbacks import (  # noqa: E402
    Callback,
    CallbackSpec,
    DefineCallback,
    callback_ctx,
    run_callback_attempts,
)
from tigrbl_concrete.webhooks import (  # noqa: E402
    DefineWebhook,
    Webhook,
    WebhookSpec,
    webhook_ctx,
)

_spec = import_module("tigrbl_core._spec")
_base = import_module("tigrbl_base._base")
_concrete = import_module("tigrbl_concrete._concrete")
canon = None
orm = import_module("tigrbl_orm.orm")
runtime = _optional_import("tigrbl_runtime.runtime")
atoms = _optional_import("tigrbl_atoms.atoms")
kernel = None
core = _optional_import("tigrbl_ops_oltp")

# Backward-compatible names requested for top-level facade access.
specs = _spec
base = _base
concrete = _concrete

from tigrbl_concrete._concrete import (  # noqa: E402
    APIKey,
    Alias,
    App,
    BackgroundTask,
    Binding,
    BindingRegistry,
    BulkCrudTable,
    Column,
    CORSMiddleware,
    CrudTable,
    EngineSession,
    EventStreamTable,
    EventStreamResponse,
    FileResponse,
    ForeignKey,
    Hook,
    HTMLResponse,
    HTTPBasic,
    HTTPBearer,
    JsonRpcBulkCrudTable,
    JsonRpcOlapTable,
    JsonRpcOltpTable,
    JsonRpcTable,
    JSONResponse,
    MutualTLS,
    OAuth2,
    LtapTable,
    SnapshotTable,
    OlapTable,
    OltpTable,
    OpenIdConnect,
    Op,
    PlainTextResponse,
    RealtimeTable,
    RestBulkCrudTable,
    RestJsonRpcOlapTable,
    RestJsonRpcOltpTable,
    RestJsonRpcTable,
    RestOlapTable,
    RestOltpTable,
    RedirectResponse,
    Request,
    TransportResponse,
    UploadedFile,
    WebSocket,
    WebSocketJsonRpcTable,
    WebSocketTable,
    WebTransportBidiTable,
    WebTransportClientStreamTable,
    WebTransportDatagramTable,
    WebTransportServerStreamTable,
    WebTransportTable,
    Response,
    Route,
    Router,
    Schema,
    StorageTransform,
    Middleware,
    RestTable,
    SseTable,
    StreamTable,
    StreamingResponse,
    Table,
    TableRegistry,
    TigrblApp,
    TigrblRouter,
)
from tigrbl_concrete._concrete.dependencies import Depends  # noqa: E402
from tigrbl_typing.status.exceptions import HTTPException  # noqa: E402
from tigrbl.engine import resolver  # noqa: E402
from tigrbl.system import mount_diagnostics  # noqa: E402
from tigrbl_core.config.constants import DEFAULT_HTTP_METHODS, HOOK_DECLS_ATTR  # noqa: E402
from tigrbl.decorators import (  # noqa: E402
    alias,
    allow_anon,
    alias_ctx,
    delete,
    engine_ctx,
    get,
    hook_ctx,
    op_alias,
    op_ctx,
    patch,
    post,
    put,
    response_ctx,
    schema_ctx,
    sse_ctx,
    stream_ctx,
    websocket_ctx,
    webtransport_ctx,
)
from tigrbl_concrete._decorators.middlewares import (  # noqa: E402
    middleware as middleware,
    middlewares as middlewares,
)
from tigrbl.factories.op import makeOp, op  # noqa: E402
from tigrbl import ops  # noqa: E402
from tigrbl_atoms.atoms.session.websocket import WebSocketSession  # noqa: E402
from tigrbl.factories.table import (  # noqa: E402
    activateTableSpec,
    activateTableSpecs,
    defineTableSpec,
    deriveTableSpec,
    provideTableSpec,
)
from tigrbl_concrete.records import (  # noqa: E402
    clear_table_records,
    clear_records,
    create_table_record,
    create_record,
    database_from_context,
    delete_table_record,
    delete_record,
    field,
    field_value,
    first_table_record,
    first_record,
    invoke_table_operation,
    list_table_records,
    list_records,
    maybe_await,
    normalize_items,
    payload_from_context,
    provideTableHandler,
    read_table_record,
    read_record,
    record_identifier,
    update_table_record,
    update_record,
)
from tigrbl.schema import _build_list_params, _build_schema, get_schema  # noqa: E402
from tigrbl.ddl import bootstrap_dbschema, ensure_schemas, register_sqlite_attach  # noqa: E402

from tigrbl_base._base import (  # noqa: E402
    AppBase,
    CrudTableBase,
    EngineBase,
    EngineProviderBase,
    EngineSessionBase,
    ForeignKeyBase,
    HookBase,
    RealtimeTableBase,
    RouterBase,
    TableBase,
    TableRegistryBase,
)
from tigrbl_core._spec import (  # noqa: E402
    AppSpec,
    Arity,
    BINDING_PROFILE_EXCHANGE_SUPPORT,
    BindingRegistrySpec,
    BindingSpec,
    HTTPBindingSpec,
    ColumnSpec,
    DocsPayloadKind,
    DocsPayloadSpec,
    DocsProjectionSelection,
    DocsProjectionSpec,
    DocsUixKind,
    DocsUixSpec,
    EngineSpec,
    EngineRegistry,
    Exchange,
    FieldSpec,
    Framing,
    ForeignKeySpec,
    HeadersSpec,
    HookPhase,
    HttpJsonRpcBindingSpec,
    HttpJsonRpcProtocolBindingSpec,
    HttpRestBindingSpec,
    RestRequestJson,
    HttpRestProtocolBindingSpec,
    HttpStreamBindingSpec,
    IOSpec,
    ApplicationFramingSpec,
    JsonRpcFramingSpec,
    OpSpec,
    TransferSpec,
    OperationSecurity,
    PathKind,
    PathSpec,
    PersistPolicy,
    PHASE,
    PHASES,
    RequestSpec,
    ResponseSpec,
    RouterSpec,
    SseBindingSpec,
    SchemaArg,
    SchemaRef,
    SchemaSpec,
    EngineSessionCfg,
    EngineSessionSpec,
    StorageSpec,
    StorageTransformSpec,
    StorageTypeRef,
    TableProfileSpec,
    TableRegistrySpec,
    TableSpec,
    TargetOp,
    TemplateSpec,
    TxScope,
    WebSocketBindingSpec,
    WebTransportBindingSpec,
    WebSocketProtocolBindingSpec,
    WebTransportDatagramSpec,
    WebTransportProtocolBindingSpec,
    WebTransportStreamSpec,
    WellKnownResourceSpec,
    WsBindingSpec,
    canonical_binding_kind,
    normalize_binding_spec,
    path_for_binding,
    validate_app_framing_for_binding,
    validate_binding_profile_exchange,
)
from tigrbl_runtime.executors.phase_runner import _invoke  # noqa: E402


def bind(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.model").bind(*args, **kwargs)


def rebind(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.model").rebind(*args, **kwargs)


def build_schemas(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.model")._materialize_schemas(
        *args, **kwargs
    )


def build_hooks(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.model")._bind_model_hooks(
        *args, **kwargs
    )


def build_handlers(*args, **kwargs):
    mod = import_module("tigrbl_concrete._mapping.model")
    specs = mod._materialize_handlers(*args, **kwargs)
    model = args[0] if args else kwargs.get("model")
    spec_arg = args[1] if len(args) > 1 else kwargs.get("specs", ())
    spec_tuple = tuple(spec_arg or ())
    if model is not None:
        mod._bind_model_hooks(model, spec_tuple)
    return specs


def register_rpc(*args, **kwargs):
    return import_module("tigrbl_base._base._rpc_map").register_and_attach(
        *args, **kwargs
    )


def build_rest(*args, **kwargs):
    if "router" not in kwargs:
        kwargs["router"] = None
    return import_module("tigrbl_concrete._mapping.model")._materialize_rest_router(
        *args, **kwargs
    )


def include_tables(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.router.include").include_tables(
        *args, **kwargs
    )


def include_model(*args, **kwargs):
    if len(args) == 1 and isinstance(args[0], type) and not kwargs:
        return args[0], None
    return import_module("tigrbl_concrete._mapping.router.include").include_model(
        *args, **kwargs
    )


def include_table(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.router.include").include_table(
        *args, **kwargs
    )


def include_models(*args, **kwargs):
    return import_module("tigrbl_concrete._mapping.router.include").include_models(
        *args, **kwargs
    )


async def rpc_call(*args, **kwargs):
    return await import_module("tigrbl_concrete._mapping.router.rpc").rpc_call(
        *args, **kwargs
    )


from tigrbl_core._compat import warn_legacy_engine_session_name  # noqa: E402
from tigrbl_core._spec.engine_session_spec import (  # noqa: E402
    readonly as _readonly_fn,
    engine_session_spec as _engine_session_spec_fn,
    tx_read_committed as _tx_read_committed_fn,
    tx_repeatable_read as _tx_repeatable_read_fn,
    tx_serializable as _tx_serializable_fn,
)

readonly = _readonly_fn
engine_session_spec = _engine_session_spec_fn
tx_read_committed = _tx_read_committed_fn
tx_repeatable_read = _tx_repeatable_read_fn
tx_serializable = _tx_serializable_fn


_PROTOCOL_SPECS = (
    "ProtocolRegistrySpec",
    "FramingRegistrySpec",
    "CodecRegistrySpec",
    "ApplicationProtocolSpec",
    "BindingCapabilities",
    "BytesCodecSpec",
    "CborCodecSpec",
    "CodecCapabilities",
    "CodecSpec",
    "CorrelationSpec",
    "AppFrameFramingSpec",
    "DatagramFramingSpec",
    "DelimiterFramingSpec",
    "DispatchSpec",
    "EnvelopeSpec",
    "FixedLayoutCodecSpec",
    "FixedLayoutFieldSpec",
    "FixedSizeFramingSpec",
    "JsonCodecSpec",
    "JsonRpcCodecSpec",
    "JsonRpcProtocolSpec",
    "LengthPrefixedFramingSpec",
    "MessagePackCodecSpec",
    "MultipartMixedFramingSpec",
    "MultipartRelatedFramingSpec",
    "MultipartAlternativeFramingSpec",
    "MultipartFormDataFramingSpec",
    "MultipartFramingSpec",
    "MultipartLimitsSpec",
    "MultipartPartSpec",
    "NegotiationSpec",
    "OperationLifetime",
    "PortableSpecs",
    "ProtobufCodecSpec",
    "ProtocolDatagramSpec",
    "ProtocolMessageSpec",
    "ProtocolSessionSpec",
    "ProtocolStreamSpec",
    "RecordFramingSpec",
    "RecordFramingCapabilities",
    "ApplicationFrameCapabilities",
    "RecordSpec",
    "RestProtocolSpec",
    "SseProtocolSpec",
    "StreamFactorySpec",
    "StreamFramingSpec",
    "StreamRecordFramingSpec",
    "SubprotocolSpec",
    "FragmentationSpec",
    "StreamStageSpec",
    "StreamGraphSpec",
    "AudioFormatSpec",
    "VideoFormatSpec",
    "MediaTrackSpec",
    "AudioCodecSpec",
    "VideoCodecSpec",
    "GzipCodecSpec",
    "Base64CodecSpec",
    "PcmCodecSpec",
    "OpusCodecSpec",
    "AacCodecSpec",
    "FlacCodecSpec",
    "Mp3CodecSpec",
    "VorbisCodecSpec",
    "Vp8CodecSpec",
    "Vp9CodecSpec",
    "H264CodecSpec",
    "H265CodecSpec",
    "Av1CodecSpec",
    "MjpegCodecSpec",
    "WebMContainerSpec",
    "MatroskaContainerSpec",
    "Mp4ContainerSpec",
    "OggContainerSpec",
    "MpegTsContainerSpec",
    "WavContainerSpec",
    "ZipContainerSpec",
    "TarContainerSpec",
    "ParquetContainerSpec",
    "RingBufferSpec",
    "FifoBufferSpec",
    "tar_gzip",
    "StreamPipelineSpec",
    "BufferSpec",
    "ContainerSpec",
    "ZstdCodecSpec",
    "TextCodecSpec",
    "VarintLengthFramingSpec",
    "WholeMessageFramingSpec",
    "resolve_binding_path",
)


def __getattr__(name: str):
    if name == "BoundStream":
        from tigrbl_atoms.atoms.transport.bound_stream import BoundStream

        return BoundStream
    if name == "SessionRoutes":
        from tigrbl_kernel.session_routes import SessionRoutes

        return SessionRoutes
    if name in _PROTOCOL_SPECS:
        return getattr(_spec, name)
    if name == "SessionSpec":
        warn_legacy_engine_session_name("tigrbl.SessionSpec", "EngineSessionSpec")
        return EngineSessionSpec
    if name == "SessionCfg":
        warn_legacy_engine_session_name("tigrbl.SessionCfg", "EngineSessionCfg")
        return EngineSessionCfg
    if name == "session_spec":
        warn_legacy_engine_session_name("tigrbl.session_spec", "engine_session_spec")
        return engine_session_spec
    if name == "TigrblSessionBase":
        warn_legacy_engine_session_name("tigrbl.TigrblSessionBase", "EngineSessionBase")
        return EngineSessionBase
    if name == "DefaultSession":
        warn_legacy_engine_session_name("tigrbl.DefaultSession", "EngineSession")
        return EngineSession
    raise AttributeError(name)


from tigrbl_kernel.trace import Timeline  # noqa: E402
from tigrbl_typing.trace import TraceSink  # noqa: E402


__all__ = [
    "BoundStream",
    *_PROTOCOL_SPECS,
    "SessionRoutes",
    "DefineWebhook",
    "Webhook",
    "WebhookSpec",
    "webhook_ctx",
    "Callback",
    "CallbackSpec",
    "DefineCallback",
    "callback_ctx",
    "run_callback_attempts",
    "Timeline",
    "TraceSink",
    "specs",
    "base",
    "concrete",
    "canon",
    "orm",
    "runtime",
    "atoms",
    "kernel",
    "core",
    "TigrblApp",
    "TigrblRouter",
    "Router",
    "Binding",
    "BindingRegistry",
    "BINDING_PROFILE_EXCHANGE_SUPPORT",
    "Depends",
    "HTTPException",
    "TableBase",
    "CrudTableBase",
    "RealtimeTableBase",
    "RouterBase",
    "EngineSessionBase",
    "Op",
    "op",
    "makeOp",
    "ops",
    "defineTableSpec",
    "deriveTableSpec",
    "provideTableSpec",
    "activateTableSpec",
    "activateTableSpecs",
    "clear_table_records",
    "clear_records",
    "create_table_record",
    "create_record",
    "database_from_context",
    "delete_table_record",
    "delete_record",
    "field",
    "field_value",
    "first_table_record",
    "first_record",
    "invoke_table_operation",
    "list_table_records",
    "list_records",
    "maybe_await",
    "normalize_items",
    "payload_from_context",
    "provideTableHandler",
    "read_table_record",
    "read_record",
    "record_identifier",
    "update_table_record",
    "update_record",
    "HTTPBasic",
    "HTTPBearer",
    "APIKey",
    "OAuth2",
    "OpenIdConnect",
    "MutualTLS",
    "OpSpec",
    "TransferSpec",
    "OperationSecurity",
    "TargetOp",
    "Arity",
    "PersistPolicy",
    "TxScope",
    "PHASE",
    "PHASES",
    "HookPhase",
    "Exchange",
    "Framing",
    "ApplicationFramingSpec",
    "JsonRpcFramingSpec",
    "HTTPBindingSpec",
    "HttpJsonRpcBindingSpec",
    "HttpJsonRpcProtocolBindingSpec",
    "HttpRestBindingSpec",
    "RestRequestJson",
    "HttpRestProtocolBindingSpec",
    "PathKind",
    "PathSpec",
    "path_for_binding",
    "WellKnownResourceSpec",
    "DocsPayloadKind",
    "DocsPayloadSpec",
    "DocsProjectionSelection",
    "DocsProjectionSpec",
    "DocsUixKind",
    "DocsUixSpec",
    "SchemaRef",
    "SchemaArg",
    "alias_ctx",
    "get",
    "op_ctx",
    "post",
    "put",
    "patch",
    "delete",
    "websocket_ctx",
    "sse_ctx",
    "stream_ctx",
    "webtransport_ctx",
    "hook_ctx",
    "schema_ctx",
    "response_ctx",
    "alias",
    "allow_anon",
    "Alias",
    "op_alias",
    "engine_ctx",
    "ResponseSpec",
    "HttpStreamBindingSpec",
    "SseBindingSpec",
    "WebSocketBindingSpec",
    "WebTransportBindingSpec",
    "WebSocketProtocolBindingSpec",
    "WebTransportDatagramSpec",
    "WebTransportProtocolBindingSpec",
    "WebTransportStreamSpec",
    "WsBindingSpec",
    "canonical_binding_kind",
    "normalize_binding_spec",
    "validate_app_framing_for_binding",
    "validate_binding_profile_exchange",
    "bind",
    "rebind",
    "build_schemas",
    "build_hooks",
    "build_handlers",
    "register_rpc",
    "build_rest",
    "include_model",
    "include_table",
    "include_models",
    "include_tables",
    "rpc_call",
    "_invoke",
    "_build_schema",
    "_build_list_params",
    "get_schema",
    "mount_diagnostics",
    "ensure_schemas",
    "register_sqlite_attach",
    "bootstrap_dbschema",
    "DEFAULT_HTTP_METHODS",
    "Request",
    "UploadedFile",
    "WebSocket",
    "WebSocketSession",
    "EngineSession",
    "Response",
    "TransportResponse",
    "JSONResponse",
    "BackgroundTask",
    "resolver",
    "AppSpec",
    "BindingSpec",
    "BindingRegistrySpec",
    "RouterSpec",
    "TableSpec",
    "TableProfileSpec",
    "TableRegistrySpec",
    "ColumnSpec",
    "FieldSpec",
    "IOSpec",
    "StorageSpec",
    "StorageTransform",
    "Middleware",
    "StorageTransformSpec",
    "StorageTypeRef",
    "ForeignKeySpec",
    "HeadersSpec",
    "RequestSpec",
    "SchemaSpec",
    "EngineSessionCfg",
    "EngineSessionSpec",
    "engine_session_spec",
    "tx_read_committed",
    "tx_repeatable_read",
    "tx_serializable",
    "readonly",
    "EngineSpec",
    "EngineRegistry",
    "EngineBase",
    "EngineProviderBase",
    "TemplateSpec",
    "ForeignKeyBase",
    "HookBase",
    "TableRegistryBase",
    "AppBase",
    "App",
    "Table",
    "CrudTable",
    "RealtimeTable",
    "RestTable",
    "RestJsonRpcTable",
    "JsonRpcTable",
    "BulkCrudTable",
    "RestBulkCrudTable",
    "JsonRpcBulkCrudTable",
    "RestOltpTable",
    "JsonRpcOltpTable",
    "RestJsonRpcOltpTable",
    "OltpTable",
    "RestOlapTable",
    "JsonRpcOlapTable",
    "RestJsonRpcOlapTable",
    "LtapTable",
    "SnapshotTable",
    "OlapTable",
    "StreamTable",
    "SseTable",
    "EventStreamTable",
    "WebSocketTable",
    "WebSocketJsonRpcTable",
    "WebTransportTable",
    "WebTransportBidiTable",
    "WebTransportClientStreamTable",
    "WebTransportServerStreamTable",
    "WebTransportDatagramTable",
    "Column",
    "CORSMiddleware",
    "Route",
    "Schema",
    "Hook",
    "ForeignKey",
    "TableRegistry",
    "HOOK_DECLS_ATTR",
    "middleware",
    "middlewares",
    "EventStreamResponse",
    "FileResponse",
    "HTMLResponse",
    "PlainTextResponse",
    "StreamingResponse",
    "RedirectResponse",
]
