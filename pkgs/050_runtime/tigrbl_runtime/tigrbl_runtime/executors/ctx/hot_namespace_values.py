from __future__ import annotations

from collections.abc import Mapping as ABCMapping
from typing import Any

from tigrbl_atoms.atoms.ingress.envelopes import ENVELOPE_KEYS, TEMP_ENVELOPE_KEYS

from .hot_state import (
    HotCtx,
    _ensure_hot_in_values_view,
    _LAZY_MISSING,
)


_LAZY_TEMP_KEYS = frozenset(TEMP_ENVELOPE_KEYS).union(
    {
        "route",
        "dispatch",
        "egress",
        "compiled_in_values_ready",
        "in_values",
        "in_present",
        "assembled_values",
        "virtual_in",
        "absent_fields",
        "used_default_factory",
        "in_invalid",
        "in_errors",
        "in_coerced",
    }
)


def _coerce_optional_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, ABCMapping):
        return dict(value)
    return None


def _present(value):
    return value if value is not None else _LAZY_MISSING


def _index(value):
    return value if value >= 0 else _LAZY_MISSING


def _input(hot):
    return _present(_ensure_hot_in_values_view(hot))


def _envelope_readers(kind):
    return {
        key: lambda hot, name=key: hot.envelope_value(kind, name, _LAZY_MISSING)
        for key in ENVELOPE_KEYS[kind]
    }


# Bind slot readers once. Values remain live until the compatibility view
# materializes them, including after a hook replaces the invocation state.
_NAMESPACE_READERS = {
    "route": {
        **_envelope_readers("route"),
        "selector": lambda hot: hot.route_selector or _LAZY_MISSING,
        "protocol": lambda hot: hot.route_protocol or _LAZY_MISSING,
        "program_id": lambda hot: _index(
            hot.route_program_id if hot.route_program_id >= 0 else hot.program_id
        ),
        "opmeta_index": lambda hot: _index(
            hot.route_opmeta_index if hot.route_opmeta_index >= 0 else hot.route_program_id
        ),
        "method_not_allowed": lambda hot: True if hot.route_method_not_allowed else _LAZY_MISSING,
        "short_circuit": lambda hot: True if hot.route_short_circuit else _LAZY_MISSING,
        "payload": lambda hot: hot.route_payload if hot.route_payload is not None else _input(hot),
        "path_params": lambda hot: _present(hot.route_path_params or hot.path_params),
    },
    "dispatch": {
        **_envelope_readers("dispatch"),
        "binding_protocol": lambda hot: hot.dispatch_binding_protocol or _LAZY_MISSING,
        "binding_selector": lambda hot: hot.dispatch_binding_selector or _LAZY_MISSING,
        "channel_protocol": lambda hot: hot.dispatch_channel_protocol or _LAZY_MISSING,
        "channel_selector": lambda hot: hot.dispatch_channel_selector or _LAZY_MISSING,
        "normalized_input": _input,
        "parsed_payload": _input,
    },
    "egress": {
        "transport_response": lambda hot: _present(hot.egress_transport_response),
        "sent": lambda hot: True if hot.egress_sent else _LAZY_MISSING,
    },
}


def _namespace_lazy_value(kind: str, hot: HotCtx, key: str) -> Any:
    reader = _NAMESPACE_READERS.get(kind, {}).get(key)
    return reader(hot) if reader else _LAZY_MISSING


def _sync_hot_namespace_value(kind: str, hot: HotCtx, key: str, value: Any) -> None:
    if kind == "route":
        if key == "selector" and isinstance(value, str):
            hot.route_selector = value
        elif key == "protocol" and isinstance(value, str):
            hot.route_protocol = value
        elif key == "program_id" and isinstance(value, int):
            hot.route_program_id = value
            hot.program_id = value
        elif key == "opmeta_index" and isinstance(value, int):
            hot.route_opmeta_index = value
            if hot.route_program_id < 0:
                hot.route_program_id = value
            if hot.program_id < 0:
                hot.program_id = value
        elif key == "method_not_allowed":
            hot.route_method_not_allowed = bool(value)
        elif key == "short_circuit":
            hot.route_short_circuit = bool(value)
        elif key == "payload":
            hot.route_payload = _coerce_optional_dict(value)
        elif key == "path_params":
            path_params = _coerce_optional_dict(value)
            hot.route_path_params = path_params
            hot.path_params = path_params
        else:
            hot.set_envelope_value(kind, key, value)
    elif kind == "dispatch":
        if key == "binding_protocol" and isinstance(value, str):
            hot.dispatch_binding_protocol = value
        elif key == "binding_selector" and isinstance(value, str):
            hot.dispatch_binding_selector = value
        elif key == "channel_protocol" and isinstance(value, str):
            hot.dispatch_channel_protocol = value
        elif key == "channel_selector" and isinstance(value, str):
            hot.dispatch_channel_selector = value

        elif key in {"normalized_input", "parsed_payload"}:
            route_payload = _coerce_optional_dict(value)
            if route_payload is not None:
                hot.route_payload = route_payload
        else:
            hot.set_envelope_value(kind, key, value)
    elif kind == "egress":
        if key == "transport_response":
            hot.egress_transport_response = _coerce_optional_dict(value)
        elif key == "sent":
            hot.egress_sent = bool(value)


def _clear_hot_namespace_value(kind: str, hot: HotCtx, key: str) -> None:
    if kind == "route":
        if key == "selector":
            hot.route_selector = ""
        elif key == "protocol":
            hot.route_protocol = ""
        elif key == "program_id":
            hot.route_program_id = -1
        elif key == "opmeta_index":
            hot.route_opmeta_index = -1
        elif key == "method_not_allowed":
            hot.route_method_not_allowed = False
        elif key == "short_circuit":
            hot.route_short_circuit = False
        elif key == "payload":
            hot.route_payload = None
        elif key == "path_params":
            hot.route_path_params = None
            hot.path_params = None
        else:
            hot.set_envelope_value(kind, key, None, clear=True)
    elif kind == "dispatch":
        if key == "binding_protocol":
            hot.dispatch_binding_protocol = ""
        elif key == "binding_selector":
            hot.dispatch_binding_selector = ""
        elif key == "channel_protocol":
            hot.dispatch_channel_protocol = ""
        elif key == "channel_selector":
            hot.dispatch_channel_selector = ""
        else:
            hot.set_envelope_value(kind, key, None, clear=True)
    elif kind == "egress":
        if key == "transport_response":
            hot.egress_transport_response = None
        elif key == "sent":
            hot.egress_sent = False

