from __future__ import annotations

from tigrbl_kernel.packed_dispatch import bind_scope, ensure_hot_context

from ..ctx.hot_namespaces import _HotNamespaceDict
from ._shared import (
    Any,
    HotCtx,
    Mapping,
    PackedKernel,
    _Ctx,
    attrgetter,
    normalize_phase,
)


def _projection_keys(namespace, temp, unbound):
    if unbound and type(namespace) is _HotNamespaceDict and namespace._temp is temp:
        return namespace.keys()
    return namespace


class _PackedHotContextMixin:
    @staticmethod
    def _assemble_present_slots(hot, values, present, plan):
        # Validation completed before this copy. Public slot views stay independent.
        hot.assembled_slot_values = list(values)
        hot.assembled_slot_present = bytearray(present)
        hot.virtual_slot_values = list(values)
        hot.virtual_slot_present = bytearray(len(values))
        hot.assembled_values_view = hot.virtual_in_view = None
        hot.used_default_factory = ()
        hot.absent_fields = (() if len(hot.in_present_names) == len(plan.field_names) else
            tuple(plan.field_names[i] for i in plan.assemble_order if not present[i]))

    @staticmethod
    def _publish_compiled_payload(ctx: _Ctx, hot: HotCtx) -> None:
        field_names = tuple(getattr(hot, "slot_field_names", ()) or ())
        values = getattr(hot, "assembled_slot_values", None)
        present = getattr(hot, "assembled_slot_present", None)
        if not field_names or values is None or present is None:
            return
        payload = {
            field_names[idx]: values[idx]
            for idx in range(min(len(field_names), len(values), len(present)))
            if present[idx]
        }
        if not payload:
            return
        target = ctx.bag if type(ctx) is _Ctx else ctx
        target["payload"] = target["in_data"] = target["data"] = payload

    @staticmethod
    def _publish_route_payload(ctx: _Ctx, hot: HotCtx) -> None:
        payload = hot.route_payload
        if type(ctx) is _Ctx and type(payload) is dict:
            bag = ctx.bag
            bag["payload"] = payload.copy()
            bag["in_data"] = payload.copy()
            bag["data"] = payload.copy()
            return
        if payload is None or not isinstance(payload, Mapping):
            return
        ctx["payload"] = dict(payload)
        ctx["in_data"] = dict(payload)
        ctx["data"] = dict(payload)

    def _resolve_segments_for_program(
        self, packed: PackedKernel, program_id: int
    ) -> tuple[tuple[int, ...], tuple[int, ...]]:
        cache_key = (id(packed), program_id)
        cached = self._program_segments_cache.get(cache_key)
        if cached is not None:
            return cached

        offsets_fallback = tuple(
            getattr(packed, "program_segment_ref_offsets", ())
            or getattr(packed, "op_segment_offsets", ())
            or ()
        )
        lengths_fallback = tuple(
            getattr(packed, "program_segment_ref_lengths", ())
            or getattr(packed, "op_segment_lengths", ())
            or ()
        )
        refs_fallback = tuple(
            getattr(packed, "program_segment_refs", ())
            or getattr(packed, "op_to_segment_ids", ())
            or ()
        )
        segment_phases = self._segment_phase_names(packed)
        seg_offset = self._hot_int_at(
            packed,
            "program_segment_offsets",
            program_id,
            offsets_fallback,
        )
        seg_length = self._hot_int_at(
            packed,
            "program_segment_lengths",
            program_id,
            lengths_fallback,
        )
        if seg_offset is None or seg_length is None:
            resolved = ((), ())
            self._program_segments_cache[cache_key] = resolved
            return resolved
        ordered_segments: list[int] = []
        by_phase: dict[str, list[int]] = {}
        remaining: list[int] = []
        seen_segment_ids: set[int] = set()
        for i in range(int(seg_offset), int(seg_offset) + int(seg_length)):
            seg_id = self._hot_int_at(
                packed,
                "program_segment_refs",
                i,
                refs_fallback,
            )
            if seg_id is None:
                continue
            phase = str(normalize_phase(segment_phases[seg_id]))
            if phase.startswith("ON_") or phase == "TX_ROLLBACK":
                continue
            by_phase.setdefault(phase, []).append(seg_id)

        for phase in self._PHASE_EXECUTION_ORDER:
            for seg_id in by_phase.pop(phase, ()):  # pragma: no branch
                if seg_id in seen_segment_ids:
                    continue
                seen_segment_ids.add(seg_id)
                ordered_segments.append(seg_id)

        for i in range(int(seg_offset), int(seg_offset) + int(seg_length)):
            seg_id = self._hot_int_at(
                packed,
                "program_segment_refs",
                i,
                refs_fallback,
            )
            if seg_id is None:
                continue
            if seg_id in seen_segment_ids:
                continue
            phase = str(segment_phases[seg_id])
            phase = str(normalize_phase(phase))
            if phase.startswith("ON_") or phase == "TX_ROLLBACK":
                continue
            seen_segment_ids.add(seg_id)
            remaining.append(seg_id)

        resolved = (tuple(ordered_segments), tuple(remaining))
        self._program_segments_cache[cache_key] = resolved
        return resolved

    @staticmethod
    def _coerce_int(value: Any) -> int | None:
        return value if isinstance(value, int) else None

    @staticmethod
    def _coerce_dict(value: Any) -> dict[str, Any] | None:
        if isinstance(value, dict):
            return value
        if isinstance(value, Mapping):
            return dict(value)
        return None

    @classmethod
    def _sync_hot_from_temp(cls, temp: dict[str, Any], hot: HotCtx) -> None:
        # A namespace owned by this temp cannot project any lazy fields
        # before its first HotCtx is installed. Inspect only stored keys.
        unbound = not isinstance(dict.get(temp, "hot_ctx"), HotCtx)
        route = dict.get(temp, "route")
        if isinstance(route, dict):
            route_keys = _projection_keys(route, temp, unbound)
            if "selector" in route_keys and isinstance(value := route.get("selector"), str):
                hot.route_selector = str(value)
            if "protocol" in route_keys and isinstance(value := route.get("protocol"), str):
                hot.route_protocol = str(value)
            if "program_id" in route_keys:
                program_id = cls._coerce_int(route.get("program_id"))
                if program_id is not None:
                    hot.route_program_id = program_id
                    hot.program_id = program_id
            if "opmeta_index" in route_keys:
                opmeta_index = cls._coerce_int(route.get("opmeta_index"))
                if opmeta_index is not None:
                    hot.route_opmeta_index = opmeta_index
                    if hot.route_program_id < 0:
                        hot.route_program_id = opmeta_index
                    if hot.program_id < 0:
                        hot.program_id = opmeta_index
            if "method_not_allowed" in route_keys:
                hot.route_method_not_allowed = bool(route.get("method_not_allowed"))
            if "short_circuit" in route_keys:
                hot.route_short_circuit = bool(route.get("short_circuit"))
            if "payload" in route_keys:
                hot.route_payload = cls._coerce_dict(route.get("payload"))
            if "path_params" in route_keys:
                path_params = cls._coerce_dict(route.get("path_params"))
                hot.route_path_params = path_params
                hot.path_params = path_params
        dispatch = dict.get(temp, "dispatch")
        if isinstance(dispatch, dict):
            dispatch_keys = _projection_keys(dispatch, temp, unbound)
            if "binding_protocol" in dispatch_keys and isinstance(value := dispatch.get("binding_protocol"), str):
                hot.dispatch_binding_protocol = str(value)
            if "binding_selector" in dispatch_keys and isinstance(value := dispatch.get("binding_selector"), str):
                hot.dispatch_binding_selector = str(value)
            if "channel_protocol" in dispatch_keys and isinstance(value := dispatch.get("channel_protocol"), str):
                hot.dispatch_channel_protocol = str(value)
            if "channel_selector" in dispatch_keys and isinstance(value := dispatch.get("channel_selector"), str):
                hot.dispatch_channel_selector = str(value)
            if "normalized_input" in dispatch_keys or "parsed_payload" in dispatch_keys:
                hot.route_payload = cls._coerce_dict(
                    dispatch.get("normalized_input", dispatch.get("parsed_payload"))
                )

        egress = dict.get(temp, "egress")
        if isinstance(egress, dict):
            egress_keys = _projection_keys(egress, temp, unbound)
            if "transport_response" in egress_keys:
                hot.egress_transport_response = cls._coerce_dict(
                    egress.get("transport_response")
                )
            if "sent" in egress_keys:
                hot.egress_sent = bool(egress.get("sent"))

        hot.project_envelopes(temp, route, dispatch)

    @classmethod
    def bind_scope(cls, env):
        return bind_scope(cls, env, HotCtx)

    @classmethod
    def _ensure_hot_ctx(cls, ctx: _Ctx, env: Any) -> HotCtx:
        return ensure_hot_context(cls, ctx, env, HotCtx)

    @staticmethod
    def _coerce_model_column_keys(obj: Any) -> tuple[str, ...] | None:
        table = getattr(obj, "__table__", None)
        columns = getattr(table, "columns", None)
        if columns is None:
            return None
        out: list[str] = []
        for col in columns:
            key = getattr(col, "key", None)
            if isinstance(key, str) and key:
                out.append(key)
        return tuple(out)

    def _serialize_model_row(self, obj: Any) -> Any:
        if obj is None or isinstance(obj, Mapping):
            return obj
        model_type = type(obj)
        serializer = self._model_row_serializer_cache.get(model_type)
        if serializer is None:
            keys = self._coerce_model_column_keys(obj)
            if keys is None:
                return obj
            getter = attrgetter(*keys)
            serializer = (keys, getter)
            self._model_row_serializer_cache[model_type] = serializer
        keys, getter = serializer
        if not keys:
            return obj
        values = getter(obj)
        if len(keys) == 1:
            values = (values,)
        return dict(zip(keys, values))
