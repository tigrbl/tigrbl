from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
import zlib

from tigrbl_atoms.transport_kinds import (
    TRANSPORT_KIND_REST as TRANSPORT_KIND_REST,
    TRANSPORT_KIND_CHANNEL as TRANSPORT_KIND_CHANNEL,
    TRANSPORT_KIND_JSONRPC as TRANSPORT_KIND_JSONRPC,
    TRANSPORT_KIND_GENERIC as TRANSPORT_KIND_GENERIC,
)
from .models import PackedHotSection, PackedHotSectionDirectory, PackedKernel

TRANSACTION_PHASES = (
    "PRE_HANDLER",
    "HANDLER",
    "POST_HANDLER",
    "PRE_COMMIT",
    "TX_COMMIT",
)
OPERATION_PHASES = (
    "SECURITY",
    "DEPENDENCIES",
    "PRE_TX_BEGIN",
    "START_TX",
    *TRANSACTION_PHASES,
)


TRANSIENT_PHASES = tuple(
    name for name in OPERATION_PHASES if name not in {"START_TX", "TX_COMMIT"}
)

HOT_RUNNER_GENERIC = 0
HOT_RUNNER_LINEAR_DIRECT = 1
HOT_RUNNER_COMPILED_PARAM = 2
HOT_RUNNER_WS_UNARY_TEXT = 3

DIRECT_INVOKE_STEP = 0
DIRECT_INVOKE_RUN = 1
DIRECT_INVOKE_RUN_WITH_NONE = 2
DIRECT_INVOKE_RUN_WITH_DEP = 3


class ProgramBinding:
    """Plan-local decisions shared by all carriers, including linear programs."""

    __slots__ = ("operation", "session", "direct", "needs_db", "direct_db", "runner")

    def __init__(self, operation):
        self.operation = operation
        self.session = callable(getattr(operation, "direct_session_runner", None))
        self.direct = getattr(operation, "direct_operation", None)
        self.needs_db = (
            getattr(operation, "requires_db", None) is not False
            or getattr(operation, "tx_scope", None) != "none"
            or getattr(operation, "db_acquire_hint", None) == "model_get_db"
        )
        self.direct_db = bool(getattr(self.direct, "__tigrbl_requires_acquire__", False))
        # Resolve executable code inside the normal error boundary on first use.
        self.runner = None


@dataclass(frozen=True, slots=True)
class BoundOperation:
    """Plan-bound operation link. Invocation context and cleanup are never cached."""

    packed: PackedKernel
    index: int
    runner: Any

    @classmethod
    def resolve(cls, plan, index, link):
        if link is None:
            return None
        runner = link(plan.packed, index)
        return None if runner is None else cls(plan.packed, index, runner)

    async def execute(self, ctx, hot):
        """Use the same linked decoded entry as a session invocation."""
        decoded = getattr(self.runner, "run_decoded", None)
        if (
            decoded is not None
            and getattr(hot, "frame_value", None) is not None
            and hot.body_bytes is not None
        ):
            return await decoded(ctx, None, None)
        return await self.runner(ctx)

    async def __call__(self, ctx, *, phase=None):
        await self.runner(ctx, phase=phase)


def link_direct_operation(owner, model, alias):
    """Select only an unambiguous operation supported by the configured executor."""
    services = getattr(owner, "runtime", None)
    if services is None:
        return None
    executor = services.executors.get(services.default_executor)
    link = getattr(executor, "link_operation", None)
    if link is None:
        return None
    plan = services.kernel.kernel_plan(owner)
    index = plan.operation_id(model, alias)
    if index is None:
        return None
    runner = link(plan.packed, index)
    if runner is not None:
        return plan, index, runner
    return None


def _specialize_steps(steps, op, parse_input=None):
    """Only substitute exact builtins. User steps and tracing keep their order."""
    from tigrbl_atoms.atoms.dispatch import op_resolve
    from tigrbl_atoms.atoms.emit import paired_pre
    from tigrbl_atoms.atoms.resolve import paired_gen
    from tigrbl_atoms.atoms.storage import to_stored
    from tigrbl_atoms.atoms.wire import plain_output
    from tigrbl_atoms.atoms.schema import collect_in
    from tigrbl_atoms.atoms.egress import asgi_send, linked as egress
    from tigrbl_atoms.atoms.response import linked as response
    from tigrbl_atoms.atoms.sys import start_tx, commit_tx
    from tigrbl_atoms.atoms.sys.phase_db import bind_optional_transaction

    view = getattr(op, "opview", None)
    plain = (
        view is not None
        and not getattr(view, "paired_index", True)
        and not getattr(view, "to_stored_transforms", True)
    )
    unscoped = getattr(op, "tx_scope", None) == "none"
    storage = (paired_gen._run, to_stored._run, paired_pre._run)
    output = plain_output.STEPS
    plain_result = plain and plain_output.eligible(view)
    # Only a standalone route handler can prove the schema snapshot is unobserved.
    callbacks = [
        fn
        for _, kind, fn, _, _ in steps
        if kind == DIRECT_INVOKE_STEP and fn is not parse_input
    ]
    route = (
        getattr(callbacks[0], "_tigrbl_route_handler_plan", None)
        if len(callbacks) == 1
        else None
    )
    schema = getattr(view, "schema_in", None)
    bare_route = (
        route is not None
        and all(arg.source in ("request", "path") for arg in route.arguments)
        and getattr(op, "param_shape_id", None) == -1
        and not getattr(schema, "fields", True)
        and not getattr(schema, "by_field", True)
    )

    def matches(group, flags=()):
        return i + len(group) <= len(steps) and all(
            p == phase
            and k == kind
            and c is group[j]
            and asynchronous == (flags[j] if flags else False)
            for j, (p, k, c, _, asynchronous) in enumerate(steps[i : i + len(group)])
        )

    i = 0
    while i < len(steps):
        phase, kind, call, dep, is_async = steps[i]
        if kind == DIRECT_INVOKE_RUN_WITH_NONE:
            if (
                bare_route
                and phase == "PRE_HANDLER"
                and call is collect_in._run
                and not is_async
            ):
                i += 1
                continue
            if (
                bare_route
                and plain_result
                and phase == "POST_COMMIT"
                and call is plain_output.ROUTE_STEPS[0]
                and matches(plain_output.ROUTE_STEPS)
            ):
                yield (
                    phase,
                    DIRECT_INVOKE_RUN,
                    plain_output.bind(view, route=True),
                    None,
                    False,
                )
                i += len(plain_output.ROUTE_STEPS)
                continue
            if call is op_resolve._run and not is_async:
                yield phase, DIRECT_INVOKE_RUN, op_resolve.bind(), None, False
                i += 1
                continue
            if (
                plain
                and phase == "PRE_HANDLER"
                and call is storage[0]
                and matches(storage)
            ):
                yield (
                    phase,
                    DIRECT_INVOKE_RUN,
                    to_stored.bind_plain_storage(view),
                    None,
                    False,
                )
                i += len(storage)
                continue
            if (
                plain_result
                and phase == "POST_COMMIT"
                and call is output[0]
                and matches(output)
            ):
                yield phase, DIRECT_INVOKE_RUN, plain_output.bind(view), None, False
                i += len(output)
                continue
            if (
                phase == "POST_COMMIT"
                and call is response.STEPS[0]
                and matches(response.STEPS, (False, False, True, True))
            ):
                yield phase, DIRECT_INVOKE_RUN, response.publish, None, True
                i += len(response.STEPS)
                continue
            if (
                phase == "EGRESS_SHAPE"
                and call is egress.SHAPE[0]
                and matches(egress.SHAPE)
            ):
                yield phase, DIRECT_INVOKE_RUN, egress.shape, None, False
                i += len(egress.SHAPE)
                continue
            if (
                phase == "EGRESS_FINALIZE"
                and call is egress.FINALIZE[0]
                and matches(egress.FINALIZE)
            ):
                yield phase, DIRECT_INVOKE_RUN, egress.finalize, None, False
                i += len(egress.FINALIZE)
                continue
            if phase == "EGRESS_FINALIZE" and is_async and call is asgi_send._run:
                sender = asgi_send.bind_unary_sender(
                    getattr(op, "model", None), getattr(op, "alias", None)
                )
                if sender is not None:
                    kind, call = DIRECT_INVOKE_RUN, sender
            if (
                unscoped
                and is_async
                and (call is start_tx._run or call is commit_tx._run)
            ):
                call = bind_optional_transaction(call, begin=call is start_tx._run)
                kind = DIRECT_INVOKE_RUN
        yield phase, kind, call, dep, is_async
        i += 1


def index_operation_phases(phases):
    """Select whole phase runs in canonical order, preserving repeated entries."""
    entries = {}
    for entry in phases:
        entries.setdefault(entry[0], []).append(entry)
    operation = tuple(
        entry for name in OPERATION_PHASES for entry in entries.get(name, ())
    )
    transient = tuple(entry for entry in operation if entry[0] in TRANSIENT_PHASES)
    return entries, operation, transient


def link_phase_steps(steps, op=None, *, parse_input=None):
    """Link consecutive atom runs after the compiler inserts input validation."""
    from functools import partial
    from itertools import groupby
    from operator import itemgetter

    from tigrbl_atoms.atoms.sys.phase_db import phase_db_capabilities

    if op is not None:
        steps = _specialize_steps(steps, op, parse_input)
    for phase, entries in groupby(steps, key=itemgetter(0)):
        caps = phase_db_capabilities(phase)
        calls = []
        for _, kind, call, dep, is_async in entries:
            if kind == DIRECT_INVOKE_RUN_WITH_DEP:
                call = partial(call, dep)
            elif kind == DIRECT_INVOKE_RUN_WITH_NONE:
                call = partial(call, None)
            calls.append((call, is_async))
        yield phase, caps, tuple(calls)


HTTP_METHOD_ID_BY_NAME = {
    "GET": 1,
    "HEAD": 2,
    "POST": 3,
    "PUT": 4,
    "PATCH": 5,
    "DELETE": 6,
    "OPTIONS": 7,
    "TRACE": 8,
    "CONNECT": 9,
}


def hot_block_view(packed: PackedKernel) -> Mapping[str, Any]:
    view = getattr(packed, "hot_block_view", None)
    return view if isinstance(view, Mapping) else {}


def hot_block_sections(packed: PackedKernel) -> PackedHotSectionDirectory | None:
    sections = getattr(packed, "hot_block_sections", None)
    return sections if isinstance(sections, PackedHotSectionDirectory) else None


def hot_section(packed: PackedKernel, key: str) -> PackedHotSection | None:
    directory = hot_block_sections(packed)
    if directory is None:
        return None
    return directory.get(key)


def hot_array(
    packed: PackedKernel,
    key: str,
    fallback: tuple[Any, ...] | tuple[int, ...] | tuple[str, ...],
) -> tuple[Any, ...]:
    values = hot_block_view(packed).get(key)
    if isinstance(values, tuple):
        return values
    if isinstance(values, list):
        return tuple(values)
    return fallback


def hot_int_at(
    packed: PackedKernel,
    key: str,
    index: int,
    fallback: tuple[int, ...] | tuple[Any, ...],
) -> int | None:
    section = hot_section(packed, key)
    if section is not None:
        if 0 <= index < int(section.count):
            return section.get_int(index)
        return None
    if 0 <= index < len(fallback):
        return int(fallback[index])
    return None


def hot_count(
    packed: PackedKernel,
    key: str,
    fallback: tuple[int, ...] | tuple[Any, ...] | tuple[str, ...],
) -> int:
    section = hot_section(packed, key)
    if section is not None:
        return int(section.count)
    return len(fallback)


def stable_name_hash64(value: str, *, lowercase: bool = False) -> int:
    normalized = value.lower() if lowercase else value
    encoded = normalized.encode("utf-8")
    lo = zlib.crc32(encoded) & 0xFFFFFFFF
    hi = zlib.crc32(encoded, 0x9E3779B9) & 0xFFFFFFFF
    return (hi << 32) | lo


def http_method_id(method: str) -> int:
    normalized = str(method or "").upper()
    cached = HTTP_METHOD_ID_BY_NAME.get(normalized)
    if cached is not None:
        return cached
    return 1024 + (stable_name_hash64(normalized) & 0xFFFF)


def coerce_int(value: Any) -> int | None:
    return value if isinstance(value, int) else None


def coerce_dict(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def resolve_program_hot_runner_id(
    packed: PackedKernel,
    program_id: int,
    hot_op_plan: Any | None,
) -> int:
    if hot_op_plan is not None:
        program_hot_runner_id = coerce_int(
            getattr(hot_op_plan, "program_hot_runner_id", None)
        )
        if program_hot_runner_id is not None:
            return program_hot_runner_id
    fallback = tuple(getattr(packed, "program_hot_runner_ids", ()) or ())
    value = hot_int_at(packed, "program_hot_runner_ids", program_id, fallback)
    return int(value) if value is not None else HOT_RUNNER_GENERIC
