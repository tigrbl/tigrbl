"""Select a session operation using compiled route metadata."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tigrbl_atoms.atoms.transport.webtransport_reader import DecodedRecordEvent


@dataclass(frozen=True, slots=True)
class WebTransportProgramSelection:
    program_id: int = -1
    path_params: Mapping[str, str] | None = None
    lane: str | None = None
    rpc_envelope: Mapping[str, Any] | None = None
    disposition: str = "no_match"
    subscription_ack_version: int = 1
    selector: str | None = None


def _webtransport_route_rows(
    plan: Any,
    path: str,
) -> tuple[tuple[Mapping[str, Any], Mapping[str, str]], ...]:
    bucket = plan.proto_indices.get("webtransport")
    if not isinstance(bucket, Mapping):
        return ()

    rows: list[tuple[Mapping[str, Any], Mapping[str, str]]] = []
    exact_routes = bucket.get("routes")
    if isinstance(exact_routes, Mapping):
        exact = exact_routes.get(path)
        if isinstance(exact, list):
            rows.extend((row, {}) for row in exact if isinstance(row, Mapping))

    templated = bucket.get("templated")
    if isinstance(templated, list):
        for row in templated:
            if not isinstance(row, Mapping):
                continue
            pattern = row.get("pattern")
            if pattern is None or not hasattr(pattern, "match"):
                continue
            matched = pattern.match(path)
            if matched is not None:
                rows.append((row, matched.groupdict()))
    return tuple(rows)


def _webtransport_rpc_envelope(message: Mapping[str, Any]) -> Mapping[str, Any] | None:
    payload = message.get("data")
    if isinstance(message, DecodedRecordEvent) and payload is message.body:
        return message.envelope
    if payload is None:
        payload = message.get("bytes")
    if isinstance(payload, (bytes, bytearray, memoryview)):
        try:
            payload = json.loads(bytes(payload).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
    elif isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return None
    return payload if isinstance(payload, Mapping) else None


def resolve_webtransport_program(
    plan: Any,
    *,
    path: str,
    message: Mapping[str, Any],
) -> WebTransportProgramSelection:
    return WebTransportBindings(plan, path).select(message)


class WebTransportBindings:
    """Index only the compiled rows matching this session's path."""

    @classmethod
    def for_path(cls, plan, path):
        """Share route metadata only for declared exact paths, never captured parameters."""
        cache = getattr(plan, "_session_bindings", None)
        if cache is None:
            return cls(plan, path)
        key = ("webtransport", path)
        if key in cache:
            return cache[key]
        bindings = cls(plan, path)
        bucket = plan.proto_indices.get("webtransport")
        if (
            isinstance(bucket, Mapping)
            and not bucket.get("templated")
            and path in (bucket.get("routes") or {})
        ):
            cache[key] = bindings
        return bindings

    def __init__(self, plan, path):
        rows = _webtransport_route_rows(plan, path)
        self.lane_defaults = _lane_defaults(rows)
        self.owned = {row["lane"]: row for row, _ in rows if "record_plan" in row}
        if self.owned and (
            len(self.owned) != len(rows)
            or len({row["factory"].stream.name for row in self.owned.values()})
            != len(rows)
            or len(rows) > 1
            and any(
                row["lifetime"] == "session" or row.get("exclusive") for row, _ in rows
            )
        ):
            raise ValueError("ambiguous stream ownership at this path")
        self.by_lane = {}
        self.methods = {}
        for entry in rows:
            row, _ = entry
            lane = row.get("lane") or row.get("profile")
            self.by_lane.setdefault(lane, []).append(entry)
            if lane == "bidi_stream" and row.get("rpc_method"):
                self.methods.setdefault(row["rpc_method"], []).append(entry)
        # Only link unambiguous methods. The envelope and route parameters
        # belong to the invocation, including on a reused control stream.
        self.rpc_targets = {}
        for method, matches in self.methods.items():
            if len(matches) == 1:
                row, params = matches[0]
                index = row.get("meta_index")
                if isinstance(index, int):
                    self.rpc_targets[method] = (
                        index,
                        params,
                        row.get("subscription_ack_version", 1),
                        f"{path}:{method}",
                    )
        bidi = self.by_lane.get("bidi_stream")
        self.rpc = (
            bool(self.methods)
            or not bidi
            or any(row.get("inner_framing") not in ("text", "bytes") for row, _ in bidi)
        )

    def select(self, message: Mapping[str, Any]) -> WebTransportProgramSelection:
        event_type = str(message.get("type") or "")
        if event_type == "webtransport.connect" and self.owned:
            row = next(iter(self.owned.values()))
            if row["lifetime"] == "session":
                return WebTransportProgramSelection(
                    program_id=row["meta_index"],
                    lane="session",
                    disposition="dispatch",
                    path_params=dict(self.by_lane[row["lane"]][0][1]),
                    subscription_ack_version=row["subscription_ack_version"],
                )
        if event_type in {
            "webtransport.connect",
            "webtransport.disconnect",
            "transport.emit.complete",
            "transport.emit.failed",
        }:
            return WebTransportProgramSelection(disposition="lifecycle")

        lane: str | None = None
        rpc_envelope: Mapping[str, Any] | None = None
        rpc_method: str | None = None
        if event_type == "webtransport.stream.receive":
            direction = str(message.get("stream_direction") or "bidi")
            lane = (
                "unidi_client_stream"
                if direction == "client_to_server"
                else "bidi_stream"
            )
        elif event_type == "webtransport.datagram.receive":
            lane = "datagram"
        else:
            return WebTransportProgramSelection(disposition="unsupported_event")

        candidates = self.by_lane.get(lane, ())
        if lane == "bidi_stream" and self.rpc:
            rpc_envelope = _webtransport_rpc_envelope(message)
            method = rpc_envelope.get("method") if rpc_envelope is not None else None
            rpc_method = method if isinstance(method, str) and method else None
            if rpc_method is None:
                return WebTransportProgramSelection(
                    lane=lane,
                    rpc_envelope=rpc_envelope,
                    disposition="invalid_jsonrpc",
                )
            target = self.rpc_targets.get(rpc_method)
            if target is not None:
                index, params, version, selector = target
                return WebTransportProgramSelection(
                    index, dict(params), lane, rpc_envelope, "dispatch", version, selector
                )
            candidates = self.methods.get(rpc_method, ())
            if not candidates:
                return WebTransportProgramSelection(
                    lane=lane,
                    rpc_envelope=rpc_envelope,
                    disposition="method_not_found",
                )

        if len(candidates) != 1:
            return WebTransportProgramSelection(
                lane=lane,
                rpc_envelope=rpc_envelope,
                disposition="ambiguous" if candidates else "no_match",
            )
        row, path_params = candidates[0]
        program_id = row.get("meta_index")
        if not isinstance(program_id, int):
            return WebTransportProgramSelection(
                lane=lane,
                rpc_envelope=rpc_envelope,
                disposition="invalid_plan",
            )
        return WebTransportProgramSelection(
            program_id=program_id,
            path_params=dict(path_params),
            lane=lane,
            rpc_envelope=rpc_envelope,
            disposition="dispatch",
            subscription_ack_version=row.get("subscription_ack_version", 1),
        )


def lane_defaults(plan, path):
    return _lane_defaults(_webtransport_route_rows(plan, path))


def _lane_defaults(rows):
    """Infer raw framing only when all matching operations on a lane agree."""
    kinds = {}
    for row, _ in rows:
        lane = row.get("lane") or row.get("profile")
        kinds.setdefault(lane, set()).add(
            None if row.get("rpc_method") else row.get("inner_framing")
        )
    return {
        lane: next(iter(choices))
        for lane, choices in kinds.items()
        if len(choices) == 1 and choices <= {"text", "bytes"}
    }
