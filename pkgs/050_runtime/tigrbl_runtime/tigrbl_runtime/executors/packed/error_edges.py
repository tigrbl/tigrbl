from __future__ import annotations

from types import FunctionType

from ._shared import (
    Any,
    KernelPlan,
    Mapping,
    PackedKernel,
    _Ctx,
    asyncio,
    build_error_ctx,
    error_phase_for,
    import_module,
    inspect,
    normalize_phase,
    select_error_edge,
)


class _PackedErrorEdgesMixin:
    def _resolve_db_acquire(
        self,
        plan: KernelPlan,
        program_id: int,
        hot_op_plan: Any | None,
    ) -> Any:
        cache_key = (id(plan), program_id)
        cached = self._db_acquire_cache.get(cache_key)
        if cached is not None:
            return cached
        model = getattr(hot_op_plan, "model", None)
        alias = getattr(hot_op_plan, "alias", None)
        hint = str(getattr(hot_op_plan, "db_acquire_hint", "resolver") or "resolver")

        if hint == "model_get_db" and callable(
            getattr(model, "__tigrbl_get_db__", None)
        ):
            _resolver = import_module("tigrbl_concrete._concrete").engine_resolver

            def _acquire(ctx: _Ctx) -> tuple[Any, Any]:
                return _resolver.acquire(
                    router=getattr(ctx, "router", None) or getattr(ctx, "app", None),
                    model=model,
                    op_alias=alias if isinstance(alias, str) else None,
                )

            self._db_acquire_cache[cache_key] = _acquire
            return _acquire

        op_alias = alias if isinstance(alias, str) else None

        operation_key = (model, op_alias) if model is not None and op_alias is not None else None

        def _release(db: Any) -> asyncio.Task[Any] | None:
            close = getattr(db, "close", None)
            if not callable(close):
                return
            try:
                rv = close()
                if inspect.isawaitable(rv):
                    try:
                        loop = asyncio.get_running_loop()
                    except RuntimeError:
                        asyncio.run(rv)
                    else:
                        return loop.create_task(rv)
            except Exception:
                pass
            return None

        def _optional(ctx: _Ctx, *, inline_release=True) -> tuple[Any, Any] | None:
            # Cache the linked operation, never a provider selected by another owner.
            owner = ctx.get("router") or ctx.get("app")
            acquire = getattr(owner, "_tigrbl_runtime_acquire_db", None)
            if callable(acquire):
                optional = getattr(acquire, "_optional_acquire", None)
                if isinstance(optional, FunctionType) and getattr(
                    optional, "_required_acquire", None
                ) is acquire:
                    # The provider registry is mutable. Only skip an optional
                    # lookup when the owner can prove it is still empty.
                    absent = getattr(acquire, "_can_omit_acquisition", None)
                    if isinstance(absent, FunctionType) and absent(owner, model) is True:
                        return None
                    if inline_release and getattr(optional, "_inline_release", False):
                        return optional(
                            router=owner, model=model, op_alias=op_alias,
                            inline_release=True, operation_key=operation_key,
                        )
                    return optional(router=owner, model=model, op_alias=op_alias)
                session = acquire(router=owner, model=model, op_alias=op_alias)
                if session is not None:
                    return session
            resolver = getattr(owner, "_tigrbl_runtime_resolve_provider", None)
            if callable(resolver):
                provider = resolver(router=owner, model=model, op_alias=op_alias)
                if provider is not None:
                    db = provider.session()
                    return db, lambda: _release(db)
            return None

        def _acquire(ctx: _Ctx) -> tuple[Any, Any]:
            session = _optional(ctx, inline_release=False)
            if session is not None:
                return session
            raise RuntimeError("No runtime database acquisition callback is configured")

        _acquire._optional_acquire = _optional
        self._db_acquire_cache[cache_key] = _acquire
        return _acquire

    async def _run_segment(self, ctx: _Ctx, packed: PackedKernel, seg_id: int) -> None:
        ctx.phase = normalize_phase(self._segment_phase_names(packed)[seg_id])
        await self._resolve_segment_runners(packed)[seg_id](ctx)

    async def _run_error_segments(
        self,
        ctx: _Ctx,
        packed: PackedKernel,
        error_phase_segments: Mapping[str, tuple[int, ...]],
        *phase_names: str,
    ) -> None:
        seen: set[str] = set()
        for phase_name in phase_names:
            if phase_name in seen:
                continue
            seen.add(phase_name)
            for seg_id in error_phase_segments.get(phase_name, ()):
                try:
                    await self._run_segment(ctx, packed, seg_id)
                except Exception:
                    pass

    async def _run_rollback_edge(
        self,
        ctx: _Ctx,
        packed: PackedKernel,
        error_phase_segments: Mapping[str, tuple[int, ...]],
    ) -> None:
        rollback_segments = error_phase_segments.get("TX_ROLLBACK", ())
        if rollback_segments:
            await self._run_error_segments(
                ctx,
                packed,
                error_phase_segments,
                "TX_ROLLBACK",
            )
            return

        db = getattr(ctx, "db", None) or getattr(ctx, "_raw_db", None)
        rollback = getattr(db, "rollback", None)
        if not callable(rollback):
            return
        rv = rollback()
        if inspect.isawaitable(rv):
            await rv

    async def _prepare_error_edge(
        self,
        ctx: _Ctx,
        packed: PackedKernel,
        error_phase_segments: Mapping[str, tuple[int, ...]],
        exc: BaseException,
    ) -> str:
        failed_phase = str(normalize_phase(getattr(ctx, "phase", "") or ""))
        rollback_required = failed_phase in {
            "START_TX",
            "PRE_HANDLER",
            "HANDLER",
            "POST_HANDLER",
            "PRE_COMMIT",
            "TX_COMMIT",
        } and bool(getattr(ctx, "owns_tx", False))
        edge = select_error_edge(
            failed_phase,
            rollback_required=rollback_required,
        )
        build_error_ctx(
            ctx,
            exc,
            failed_phase=failed_phase,
            err_target=edge.target,
            rollback_required=edge.target.kind == "rollback",
        )
        if edge.target.kind == "rollback":
            await self._run_rollback_edge(ctx, packed, error_phase_segments)
        return error_phase_for(failed_phase)

    def _resolve_error_segments(
        self,
        packed: PackedKernel,
        program_id: int,
    ) -> Mapping[str, tuple[int, ...]]:
        cache_key = (id(packed), program_id)
        cached = self._program_error_segments_cache.get(cache_key)
        if cached is not None:
            return cached[1]

        profile_ids = self._hot_array(
            packed,
            "program_error_profile_ids",
            tuple(getattr(packed, "program_error_profile_ids", ()) or ()),
        )
        profile_offsets = self._hot_array(
            packed,
            "error_profile_offsets",
            tuple(getattr(packed, "error_profile_offsets", ()) or ()),
        )
        if profile_offsets and program_id < len(profile_ids):
            phase_names = tuple(getattr(packed, "phase_names", ()) or ())
            profile_lengths = self._hot_array(packed, "error_profile_lengths", tuple(getattr(packed, "error_profile_lengths", ()) or ()))
            phase_ids = self._hot_array(packed, "error_profile_phase_ids", tuple(getattr(packed, "error_profile_phase_ids", ()) or ()))
            seg_ref_offsets = self._hot_array(packed, "error_profile_segment_offsets", tuple(getattr(packed, "error_profile_segment_ref_offsets", ()) or ()))
            seg_ref_lengths = self._hot_array(packed, "error_profile_segment_lengths", tuple(getattr(packed, "error_profile_segment_ref_lengths", ()) or ()))
            seg_refs = self._hot_array(packed, "error_profile_segment_refs", tuple(getattr(packed, "error_profile_segment_refs", ()) or ()))
            profile_id = profile_ids[program_id]
            if 0 <= profile_id < len(profile_offsets):
                start = profile_offsets[profile_id]
                length = profile_lengths[profile_id] if profile_id < len(profile_lengths) else 0
                frozen = {}
                for idx in range(start, start + length):
                    phase_id = phase_ids[idx]
                    phase_name = (
                        phase_names[phase_id]
                        if 0 <= phase_id < len(phase_names)
                        else str(phase_id)
                    )
                    seg_start = seg_ref_offsets[idx]
                    seg_length = seg_ref_lengths[idx]
                    frozen[str(normalize_phase(phase_name))] = tuple(
                        int(seg_refs[j]) for j in range(seg_start, seg_start + seg_length)
                    )
                ordered_segments, remaining_segments = self._resolve_segments_for_program(
                    packed, program_id
                )
                self._program_error_segments_cache[cache_key] = (
                    (*ordered_segments, *remaining_segments),
                    frozen,
                )
                return frozen

        grouped: dict[str, list[int]] = {}
        segment_offsets = self._hot_array(
            packed,
            "program_segment_offsets",
            tuple(getattr(packed, "program_segment_ref_offsets", ()) or getattr(packed, "op_segment_offsets", ()) or ()),
        )
        segment_lengths = self._hot_array(
            packed,
            "program_segment_lengths",
            tuple(getattr(packed, "program_segment_ref_lengths", ()) or getattr(packed, "op_segment_lengths", ()) or ()),
        )
        segment_refs = self._hot_array(
            packed,
            "program_segment_refs",
            tuple(getattr(packed, "program_segment_refs", ()) or getattr(packed, "op_to_segment_ids", ()) or ()),
        )
        segment_phases = self._segment_phase_names(packed)
        seg_offset = segment_offsets[program_id]
        seg_length = segment_lengths[program_id]
        for i in range(seg_offset, seg_offset + seg_length):
            seg_id = segment_refs[i]
            phase_name = str(normalize_phase(segment_phases[seg_id]))
            if phase_name.startswith("ON_") or phase_name == "TX_ROLLBACK":
                grouped.setdefault(phase_name, []).append(seg_id)

        ordered_segments, remaining_segments = self._resolve_segments_for_program(
            packed, program_id
        )
        frozen = {phase: tuple(seg_ids) for phase, seg_ids in grouped.items()}
        self._program_error_segments_cache[cache_key] = (
            (*ordered_segments, *remaining_segments),
            frozen,
        )
        return frozen
