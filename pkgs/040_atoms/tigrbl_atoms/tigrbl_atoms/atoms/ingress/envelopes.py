"""Binding-specific views of incoming envelopes and correlation identifiers."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tigrbl_core._spec.framing import JsonRpcFramingSpec
from tigrbl_framing import RecordPlan
from tigrbl_typing.status import create_standardized_error, to_rpc_error_payload

JSON_RECORD = RecordPlan.link(JsonRpcFramingSpec().record())
JSONRPC = JSON_RECORD.application.invocation

ENVELOPE_KEYS = {"route": ("rpc_envelope",), "dispatch": ("rpc", "rpc_method")}
TEMP_ENVELOPE_KEYS = frozenset({"jsonrpc_request_id"})


def prepare_error_builders(ctx):
    if not callable(ctx.get("rpc_error_builder")):
        ctx["rpc_error_builder"] = lambda exc: to_rpc_error_payload(
            create_standardized_error(exc)
        )


def parsed_payload(parsed):
    if isinstance(parsed, dict) and parsed.get("jsonrpc") == "2.0":
        parsed = parsed.get("params")
    return parsed if isinstance(parsed, (Mapping, list)) else None


@dataclass(slots=True, kw_only=True)
class EnvelopeState:
    channel_delivery: bool = False
    endpoint_frame: Any = None
    application_frame: Any = None
    frame_value: Any = None
    parsed_json: Any = None
    parsed_json_loaded: bool = False
    dispatch_jsonrpc_request_id: Any = None
    dispatch_rpc_method: str | None = None
    route_rpc_envelope: dict[str, Any] | None = None
    dispatch_rpc_envelope: dict[str, Any] | None = None

    def envelope_value(self, kind, key, missing):
        if kind == "route" and key == "rpc_envelope":
            value = self.route_rpc_envelope or self.dispatch_rpc_envelope
        elif kind == "dispatch" and key == "rpc":
            value = self.dispatch_rpc_envelope or self.route_rpc_envelope
        elif kind == "dispatch" and key == "rpc_method":
            value = self.dispatch_rpc_method
        elif kind == "temp" and key == "jsonrpc_request_id":
            if self.dispatch_jsonrpc_request_id is not None:
                return self.dispatch_jsonrpc_request_id
            envelope = self.dispatch_rpc_envelope or self.route_rpc_envelope
            return envelope.get("id", missing) if envelope is not None else missing
        else:
            return missing
        return value if value is not None else missing

    def set_envelope_value(self, kind, key, value, *, clear=False):
        if kind in ("temp", "dispatch") and key == "jsonrpc_request_id":
            self.dispatch_jsonrpc_request_id = value
            return
        if kind == "dispatch" and key == "rpc_method":
            self.dispatch_rpc_method = value if isinstance(value, str) else None
            return
        if (kind, key) not in (("route", "rpc_envelope"), ("dispatch", "rpc")):
            return
        if not isinstance(value, dict):
            value = dict(value) if isinstance(value, Mapping) else None
        if kind == "route":
            self.route_rpc_envelope = value
        else:
            self.dispatch_rpc_envelope = value
        if clear or value is not None:
            self.dispatch_jsonrpc_request_id = (
                value.get("id") if value is not None else None
            )
            method = value.get("method") if value is not None else None
            self.dispatch_rpc_method = method if isinstance(method, str) else None

    def project_envelopes(self, temp, route, dispatch):
        if isinstance(route, dict) and "rpc_envelope" in route:
            self.set_envelope_value("route", "rpc_envelope", route.get("rpc_envelope"))
        if isinstance(dispatch, dict):
            if "rpc" in dispatch:
                self.set_envelope_value("dispatch", "rpc", dispatch.get("rpc"))
            if isinstance(dispatch.get("rpc_method"), str):
                self.dispatch_rpc_method = dispatch["rpc_method"]
        if "jsonrpc_request_id" in temp:
            self.dispatch_jsonrpc_request_id = dict.get(temp, "jsonrpc_request_id")


def has_error_response(ctx):
    temp = ctx.get("temp") if isinstance(ctx, Mapping) else None
    return isinstance(temp, Mapping) and isinstance(temp.get("rpc_error"), Mapping)
