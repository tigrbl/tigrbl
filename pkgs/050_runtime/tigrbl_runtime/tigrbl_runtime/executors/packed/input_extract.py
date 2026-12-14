from __future__ import annotations

from tigrbl_atoms.atoms.ingress.binding_inputs import (
    prepare_decoded_request,
    prepare_request,
    input_payload,
    invalid_input,
)
from ._shared import (
    Any,
    HotCtx,
    Mapping,
    PackedKernel,
    _Ctx,
    _DECODE_STRATEGY_BODY_ONLY_MAPPING,
    _DECODE_STRATEGY_BODY_ONLY_SINGLE_FIELD,
    _DECODE_STRATEGY_GENERIC_HASHED,
    _PARAM_SOURCE_BODY,
    _PARAM_SOURCE_HEADER,
    _PARAM_SOURCE_PATH,
    _PARAM_SOURCE_QUERY,
    _atom_compiled_lookup_name,
    _atom_publish_compiled_slots,
)


class _PackedInputExtractMixin:
    @staticmethod
    def _compiled_lookup_name(field_name: str, field_meta: Any) -> str:
        return _atom_compiled_lookup_name(field_name, field_meta)

    @staticmethod
    def _publish_compiled_slots(
        hot: HotCtx,
        field_names: tuple[str, ...],
        field_index: Mapping[str, int],
        slot_values: list[Any],
        slot_present: bytearray,
    ) -> None:
        _atom_publish_compiled_slots(
            hot,
            field_names,
            field_index,
            slot_values,
            slot_present,
        )

    def _resolve_param_shape_decode_strategy(
        self,
        packed: PackedKernel,
        program_id: int,
        param_shape_id: int,
        field_names: tuple[str, ...],
        by_field: Mapping[str, Any],
    ) -> tuple[int, tuple[tuple[int, str, int, int], ...]]:
        cache_key = (id(packed), program_id, param_shape_id)
        cached = self._param_shape_decode_strategy_cache.get(cache_key)
        if cached is not None:
            return cached

        start, length = self._param_shape_descriptor_slice(packed, param_shape_id)
        strategy: tuple[int, tuple[tuple[int, str, int, int], ...]] = (
            _DECODE_STRATEGY_GENERIC_HASHED,
            (),
        )
        if length > 0 and field_names:
            source_masks_fallback = tuple(
                getattr(packed, "param_shape_source_masks", ()) or ()
            )
            slot_ids_fallback = tuple(getattr(packed, "param_shape_slot_ids", ()) or ())
            decoder_ids_fallback = tuple(
                getattr(packed, "param_shape_decoder_ids", ()) or ()
            )
            max_lengths_fallback = tuple(
                getattr(packed, "param_shape_max_lengths", ()) or ()
            )
            rows: list[tuple[int, str, int, int]] = []
            body_only = True
            for idx in range(start, start + length):
                source_mask = self._hot_int_at(
                    packed,
                    "param_shape_source_masks",
                    idx,
                    source_masks_fallback,
                )
                if source_mask != _PARAM_SOURCE_BODY:
                    body_only = False
                    break
                slot_id = self._hot_int_at(
                    packed,
                    "param_shape_slot_ids",
                    idx,
                    slot_ids_fallback,
                )
                if not (0 <= slot_id < len(field_names)):
                    body_only = False
                    break
                field_name = field_names[slot_id]
                field_meta = (
                    by_field.get(field_name, {})
                    if isinstance(by_field, Mapping)
                    else {}
                )
                rows.append(
                    (
                        slot_id,
                        self._compiled_lookup_name(field_name, field_meta),
                        self._hot_int_at(
                            packed,
                            "param_shape_decoder_ids",
                            idx,
                            decoder_ids_fallback,
                        ),
                        self._hot_int_at(
                            packed,
                            "param_shape_max_lengths",
                            idx,
                            max_lengths_fallback,
                        ),
                    )
                )
            if body_only and rows:
                strategy_kind = (
                    _DECODE_STRATEGY_BODY_ONLY_SINGLE_FIELD
                    if len(rows) == 1
                    else _DECODE_STRATEGY_BODY_ONLY_MAPPING
                )
                strategy = (strategy_kind, tuple(rows))

        self._param_shape_decode_strategy_cache[cache_key] = strategy
        return strategy

    def _link_decoded_input(
        self, phases, parse_input, prepare_context, packed, program_id, op
    ):
        """Preserve each hook boundary and replace only the compiled input reader."""

        shape_id = self._resolve_program_param_shape_id(packed, program_id, op)

        async def prepare_decoded(ctx):
            hot = ctx.temp.get("hot_ctx")
            if hot is None:
                hot = HotCtx(
                    route_payload=ctx.get("payload"), path_params=ctx.get("path_params")
                )
                ctx.temp["hot_ctx"] = hot
                prepare_context(ctx, packed, program_id, op)
            elif not prepare_decoded_request(self, ctx, hot):
                return await parse_input(ctx)
            await self._prepare_compiled_input(
                ctx, hot, packed, program_id, op, decoded=True, param_shape_id=shape_id
            )
            self._publish_route_payload(ctx, hot)

        entries = tuple(
            (
                phase,
                caps,
                tuple(
                    (prepare_decoded if fn is parse_input else fn, flag)
                    for fn, flag in calls
                ),
            )
            if phase == "INGRESS_PARSE"
            else (phase, caps, calls)
            for phase, caps, calls in phases
        )
        return prepare_decoded, entries

    async def _prepare_compiled_input(
        self,
        ctx: _Ctx,
        hot: HotCtx,
        packed: PackedKernel,
        program_id: int,
        hot_op_plan: Any | None,
        *,
        decoded: bool = False,
        param_shape_id: int | None = None,
    ) -> None:
        if param_shape_id is None:
            param_shape_id = self._resolve_program_param_shape_id(
                packed, program_id, hot_op_plan
            )
        if hot.slot_values is not None and hot.param_shape_id == param_shape_id:
            return

        hot.param_shape_id = param_shape_id
        hot.input_plan = None
        if not decoded and hot.body_bytes is not None:
            decoded = prepare_decoded_request(self, ctx, hot)
        if not decoded or hot.route_rpc_envelope is None:
            hot.transport_kind_id = self._resolve_program_transport_kind_id(
                packed, program_id, hot_op_plan
            )
            if not decoded:
                await prepare_request(
                    self, ctx, hot, packed, program_id, param_shape_id
                )
        if param_shape_id < 0:
            return
        plan = self._resolve_compiled_param_plan(
            ctx, packed, program_id, param_shape_id
        )
        hot.input_plan = plan
        if not plan.descriptor_plans:
            return

        body_payload = input_payload(hot, plan, decoded=decoded)
        body_mapping = body_payload if isinstance(body_payload, dict) else None
        if (
            body_mapping is not None
            and plan.reserved_input_keys
            and not plan.reserved_input_keys.isdisjoint(body_mapping)
        ):
            reserved_body_keys = sorted(
                key for key in body_mapping if key in plan.reserved_input_keys
            )
            if reserved_body_keys:
                raise invalid_input(
                    [
                        {
                            "field": key,
                            "code": "extra_forbidden",
                            "message": "Field is not permitted in request input.",
                        }
                        for key in reserved_body_keys
                    ],
                )
        path_mapping = hot.route_path_params or hot.path_params
        field_names = plan.field_names
        slot_values: list[Any] = [None] * len(field_names)
        slot_present = bytearray(len(field_names))

        if (
            plan.strategy_kind == _DECODE_STRATEGY_BODY_ONLY_SINGLE_FIELD
            and body_mapping is not None
            and plan.strategy_rows
        ):
            hot.body_hashed_items = None
            hot.query_hashed_spans = None
            hot.header_hashed_pairs = None
            slot_id, lookup_name, decoder_id, max_length = plan.strategy_rows[0]
            value = body_mapping.get(lookup_name)
            if value is not None:
                try:
                    coerced = self._decode_scalar(value, decoder_id)
                except Exception:
                    coerced = value
                if (
                    max_length > 0
                    and isinstance(coerced, str)
                    and len(coerced) > max_length
                ):
                    coerced = coerced[:max_length]
                slot_values[slot_id] = coerced
                slot_present[slot_id] = 1
            self._publish_compiled_slots(
                hot, field_names, plan.field_index, slot_values, slot_present
            )
            return

        if (
            plan.strategy_kind == _DECODE_STRATEGY_BODY_ONLY_MAPPING
            and body_mapping is not None
            and plan.strategy_rows
        ):
            hot.body_hashed_items = None
            hot.query_hashed_spans = None
            hot.header_hashed_pairs = None
            for slot_id, lookup_name, decoder_id, max_length in plan.strategy_rows:
                value = body_mapping.get(lookup_name)
                if value is None:
                    continue
                try:
                    coerced = self._decode_scalar(value, decoder_id)
                except Exception:
                    coerced = value
                if (
                    max_length > 0
                    and isinstance(coerced, str)
                    and len(coerced) > max_length
                ):
                    coerced = coerced[:max_length]
                slot_values[slot_id] = coerced
                slot_present[slot_id] = 1
            self._publish_compiled_slots(
                hot, field_names, plan.field_index, slot_values, slot_present
            )
            return

        hot.body_hashed_items = None
        query_spans: tuple[tuple[int, int, int, int], ...] = ()
        if plan.needs_query:
            if hot.query_hashed_spans is None:
                hot.query_hashed_spans = self._parse_query_spans(hot.raw_query_string)
            query_spans = hot.query_hashed_spans
        else:
            hot.query_hashed_spans = None
        header_pairs: tuple[tuple[int, bytes], ...] = ()
        if plan.needs_header:
            raw_headers = hot.raw_headers or ()
            if hot.header_hashed_pairs is None:
                hot.header_hashed_pairs = self._header_hash_pairs(raw_headers)
            header_pairs = hot.header_hashed_pairs
        else:
            hot.header_hashed_pairs = None

        for row in plan.descriptor_plans:
            slot_id = row.slot_id
            value = None
            found = False
            if row.source_mask & _PARAM_SOURCE_BODY and body_mapping is not None:
                if row.lookup_name in body_mapping:
                    found, value = True, body_mapping[row.lookup_name]
            if (
                not found
                and row.source_mask & _PARAM_SOURCE_PATH
                and path_mapping is not None
            ):
                if row.lookup_name in path_mapping:
                    found, value = True, path_mapping[row.lookup_name]
            if not found and row.source_mask & _PARAM_SOURCE_QUERY:
                found, value = self._lookup_query_value(
                    hot.raw_query_string, query_spans, row.lookup_hash
                )
            if not found and row.source_mask & _PARAM_SOURCE_HEADER and row.header_hash:
                found, value = self._lookup_hashed_pairs(header_pairs, row.header_hash)
            if not found:
                continue
            try:
                coerced = self._decode_scalar(value, row.decoder_id)
            except Exception:
                coerced = value
            if (
                row.max_length > 0
                and isinstance(coerced, str)
                and len(coerced) > row.max_length
            ):
                coerced = coerced[: row.max_length]
            slot_values[slot_id] = coerced
            slot_present[slot_id] = 1

        self._publish_compiled_slots(
            hot, field_names, plan.field_index, slot_values, slot_present
        )
