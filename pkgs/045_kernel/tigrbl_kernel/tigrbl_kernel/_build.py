from __future__ import annotations

import datetime as _dt
import decimal as _dc
import inspect
import logging
import uuid as _uuid
import zlib
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Dict, List, Mapping

from tigrbl_atoms import StepFn
from tigrbl_atoms.atoms.sys.phase_db import run as _bind_phase_db
from tigrbl_atoms.phases import phase_info
from tigrbl_atoms.route_handler import RouteHandlerDeclaration
from tigrbl_atoms.types import PHASE_SEQUENCE, EdgeTarget, PhaseTreeEdge, PhaseTreeNode, error_phase_for
from tigrbl_core.config.resolver import resolve_cfg
from tigrbl_typing.phases import canonicalize_phase_input as normalize_phase

from . import events as _ev
from .atoms import (
    _hook_phase_chains,
    _inject_atoms,
    _inject_dependency_atoms,
    _is_persistent,
    _wrap_atom,
)
from .models import BatchOpPlan, HotOpPlan, KernelPlan, OpKey, OpView, PackedKernel
from .measure import (
    load_packed_kernel_hot_sections,
    measure_packed_kernel,
    serialize_packed_kernel_measurement_view,
)
from .route_handlers import compile_route_handler
from .types import (
    EGRESS_PHASES,
    INGRESS_PHASES,
    LOWER_KIND_ASYNC_DIRECT,
    LOWER_KIND_SPLIT_EXTRACTABLE,
    LOWER_KIND_SYNC_EXTRACTABLE,
)
from .utils import (
    _atom_name,
    _classify_step_lowering,
    _effect_descriptor_for_step,
    _label_step,
    _opspecs,
)

logger = logging.getLogger(__name__)


_PHASE_DB_LABEL = "atom:sys:phase_db@SYS_PHASE_DB_BIND"
_RUNTIME_EXECUTION_ORDER = PHASE_SEQUENCE
_HOT_RUNNER_GENERIC = 0
_HOT_RUNNER_LINEAR_DIRECT = 1
_HOT_RUNNER_COMPILED_PARAM = 2
_HOT_RUNNER_WS_UNARY_TEXT = 3
_TRANSPORT_KIND_GENERIC = 0
_TRANSPORT_KIND_REST = 1
_TRANSPORT_KIND_JSONRPC = 2
_TRANSPORT_KIND_CHANNEL = 3
_PARAM_SOURCE_BODY = 1
_PARAM_SOURCE_QUERY = 2
_PARAM_SOURCE_PATH = 4
_PARAM_SOURCE_HEADER = 8
_DECODER_NONE = 0
_DECODER_STR = 1
_DECODER_INT = 2
_DECODER_FLOAT = 3
_DECODER_BOOL = 4
_DECODER_UUID = 5
_DECODER_DECIMAL = 6
_DECODER_DATETIME = 7
_DECODER_DATE = 8
_DECODER_TIME = 9
_DIRECT_BYPASS_ATOM_NAMES = frozenset(
    {
        "ingress.ctx_init",
        "ingress.transport_extract",
        "transport.sink_bind",
        "ingress.input_prepare",
        "dispatch.binding_match",
        "dispatch.binding_parse",
        "dispatch.input_normalize",
        "dispatch.op_resolve",
        "schema.collect_in",
        "handler.custom",
        "sys.handler_persistence",
        "schema.collect_out",
        "wire.build_out",
        "response.headers_from_payload",
        "emit.readtime_alias",
        "wire.dump",
        "out.masking",
        "response.negotiate",
        "response.render",
        "response.template",
        "response.error_to_transport",
        "egress.result_normalize",
        "egress.out_dump",
        "egress.envelope_apply",
        "egress.headers_apply",
        "egress.http_finalize",
        "egress.to_transport_response",
        "egress.asgi_send",
    }
)


def _phase_stamp(self: Any, model: type, alias: str) -> tuple[Any, ...]:
    hooks_root = getattr(model, "hooks", None) or SimpleNamespace()
    alias_ns = getattr(hooks_root, alias, None)
    specs = getattr(getattr(model, "ops", SimpleNamespace()), "by_alias", {})
    sp_list = specs.get(alias) or ()
    sp = sp_list[0] if sp_list else None
    if sp is None:
        sp = next(
            (item for item in _opspecs(model) if getattr(item, "alias", None) == alias),
            None,
        )
    phase_lists = tuple(
        (
            phase,
            id(getattr(alias_ns, phase, None)),
            len(getattr(alias_ns, phase, ()) or ()),
        )
        for phase in _ev.PHASES
    )
    return (
        id(hooks_root),
        id(alias_ns),
        phase_lists,
        id(specs),
        id(sp_list),
        id(sp),
        id(self._atoms()),
    )


def _phase_db_step() -> StepFn:
    step = _wrap_atom(_bind_phase_db, anchor="SYS_PHASE_DB_BIND")
    setattr(step, "__tigrbl_label", _PHASE_DB_LABEL)
    return step


def _prepend_phase_db_binding(
    chains: Dict[str, List[StepFn]],
    phases: tuple[str, ...] | list[str],
) -> None:
    for phase in phases:
        steps = list(chains.get(phase, ()) or ())
        if steps and getattr(steps[0], "__tigrbl_label", None) == _PHASE_DB_LABEL:
            chains[phase] = steps
            continue
        chains[phase] = [_phase_db_step(), *steps]


def _batch_policy_for_op(sp: Any | None, *, alias: str, target: str, persistent: bool) -> Mapping[str, Any]:
    cfg = resolve_cfg(op=alias, opspec=sp).as_dict()
    batch = cfg.get("batch")
    if not isinstance(batch, Mapping):
        return {"enabled": False}
    policy = dict(batch)
    allow_reads = bool(policy.get("allow_reads", False))
    if target in {"read", "list"} and not allow_reads:
        policy["enabled"] = False
    if not persistent and not allow_reads:
        policy["enabled"] = False
    return policy


def _is_batch_domain_run(run: Any) -> bool:
    mod = getattr(run, "__module__", "") or ""
    parts = mod.split(".")
    try:
        index = parts.index("atoms")
    except ValueError:
        return False
    domain = parts[index + 1] if index + 1 < len(parts) else None
    if domain == "transport" and parts[-1] == "sink_bind":
        return False
    return domain in {"transport", "intent", "batch", "fanout"}


def _batch_op_plan_from_policy(policy: Mapping[str, Any] | None) -> BatchOpPlan:
    policy = policy if isinstance(policy, Mapping) else {}

    def _int(name: str, default: int) -> int:
        try:
            return max(0, int(policy.get(name, default)))
        except Exception:
            return default

    return BatchOpPlan(
        enabled=bool(policy.get("enabled", False)),
        max_size=_int("max_size", 64),
        max_bytes=_int("max_bytes", 1_048_576),
        max_delay_ms=_int("max_delay_ms", 1),
        admission_timeout_ms=_int("admission_timeout_ms", 5),
        conflict_policy=str(policy.get("conflict_policy", "single_fallback")),
        overflow_policy=str(policy.get("overflow_policy", "backpressure")),
        result_fanout=str(policy.get("result_fanout", "by_admission")),
        allow_reads=bool(policy.get("allow_reads", False)),
        max_queue_depth=_int("max_queue_depth", 1024),
        max_in_flight=_int("max_in_flight", 16),
    )


def _batch_policy_for_meta(meta: Any) -> BatchOpPlan:
    model = getattr(meta, "model", None)
    alias = str(getattr(meta, "alias", "") or "")
    target = str(getattr(meta, "target", alias) or alias).lower()
    sp = next(
        (item for item in _opspecs(model) if getattr(item, "alias", None) == alias),
        None,
    )
    persist_policy = getattr(sp, "persist", "default")
    persistent = persist_policy != "skip" and target not in {"read", "list"}
    return _batch_op_plan_from_policy(
        _batch_policy_for_op(
            sp,
            alias=alias,
            target=target,
            persistent=persistent,
        )
    )


def _build_op(
    self,
    model: type,
    alias: str,
    *,
    security_dependencies: tuple[Any, ...] | None = None,
) -> Dict[str, List[StepFn]]:
    from .core import DEFAULT_PHASE_ORDER

    try:
        cache = self._phase_chains.setdefault(model, {})
    except TypeError:
        cache = self._phase_chains_by_id.setdefault(id(model), {})
    stamp = (*_phase_stamp(self, model, alias), security_dependencies)
    cached = cache.get(alias)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    chains = _hook_phase_chains(model, alias)
    chains["HANDLER"] = [
        compile_route_handler(model, alias, step)
        if isinstance(step, RouteHandlerDeclaration)
        else step
        for step in chains.get("HANDLER", ())
    ]
    specs = getattr(getattr(model, "ops", SimpleNamespace()), "by_alias", {})
    sp_list = specs.get(alias) or ()
    sp = sp_list[0] if sp_list else None
    if sp is None:
        sp = next(
            (item for item in _opspecs(model) if getattr(item, "alias", None) == alias),
            None,
        )
    if any(getattr(step, "__tigrbl_carrier__", False) for step in chains["HANDLER"]):
        # A carrier runs the shared boundaries and declared dependencies. Its
        # selected operation owns validation, persistence and response shaping.
        _inject_dependency_atoms(chains, sp, security_dependencies)
        cache[alias] = (stamp, chains)
        return chains
    target = (getattr(sp, "target", alias) or "").lower()
    persist_policy = getattr(sp, "persist", "default")
    persistent = (
        persist_policy != "skip" and target not in {"read", "list"}
    ) or _is_persistent(chains)
    batch_policy = _batch_policy_for_op(
        sp,
        alias=alias,
        target=target,
        persistent=persistent,
    )

    try:
        _inject_atoms(
            chains,
            self._atoms() or (),
            persistent=persistent,
            target=target,
            bound_transfer=getattr(sp, "transfer", None) is not None and bool(chains.get("HANDLER")),
            provider_transfer=(
                target in ("upload", "download")
                and getattr(sp, "transfer", None) is not None
                and sp.transfer.requirement(target) in (getattr(sp, "engine_requirements", ()) or ())
                and bool(chains.get("HANDLER"))
            ),
            batch_policy=batch_policy,
        )
    except Exception:
        logger.exception(
            "kernel: atom injection failed for %s.%s",
            getattr(model, "__name__", model),
            alias,
        )

    _inject_dependency_atoms(chains, sp, security_dependencies)

    for phase in DEFAULT_PHASE_ORDER:
        chains.setdefault(phase, [])
    phase_db_phases = [
        phase for phase in DEFAULT_PHASE_ORDER
        if phase not in {"SECURITY", "DEPENDENCIES"} or chains[phase]
    ]
    _prepend_phase_db_binding(chains, phase_db_phases)
    cache[alias] = (stamp, chains)
    return chains


def _build(self, model: type, alias: str) -> Dict[str, List[StepFn]]:
    return self._build_op(model, alias)


def _build_ingress(self, app: Any) -> Dict[str, List[StepFn]]:
    del app
    order = {name: idx for idx, name in enumerate(_ev.all_events_ordered())}
    ingress_atoms: Dict[str, List[tuple[str, Any]]] = {}
    for anchor, run in self._atoms() or ():
        if _is_batch_domain_run(run):
            continue
        if not _ev.is_valid_event(anchor):
            continue
        phase = _ev.phase_for_event(anchor)
        if phase not in INGRESS_PHASES:
            continue
        ingress_atoms.setdefault(phase, []).append((anchor, run))

    out: Dict[str, List[StepFn]] = {}
    for phase, atoms in ingress_atoms.items():
        ordered = sorted(atoms, key=lambda item: order.get(item[0], 10_000))
        out[phase] = [_wrap_atom(run, anchor=anchor) for anchor, run in ordered]
    for phase in INGRESS_PHASES:
        out.setdefault(phase, [])
    _prepend_phase_db_binding(out, list(INGRESS_PHASES))
    return out


def _build_egress(self, app: Any) -> Dict[str, List[StepFn]]:
    del app
    order = {name: idx for idx, name in enumerate(_ev.all_events_ordered())}
    egress_atoms: Dict[str, List[tuple[str, Any]]] = {}
    for anchor, run in self._atoms() or ():
        if _is_batch_domain_run(run):
            continue
        if not _ev.is_valid_event(anchor):
            continue
        phase = _ev.phase_for_event(anchor)
        if phase not in EGRESS_PHASES:
            continue
        egress_atoms.setdefault(phase, []).append((anchor, run))

    out: Dict[str, List[StepFn]] = {}
    for phase, atoms in egress_atoms.items():
        ordered = sorted(atoms, key=lambda item: order.get(item[0], 10_000))
        out[phase] = [_wrap_atom(run, anchor=anchor) for anchor, run in ordered]
    for phase in EGRESS_PHASES:
        out.setdefault(phase, [])
    _prepend_phase_db_binding(out, list(EGRESS_PHASES))
    return out


def _plan_labels(self, model: type, alias: str) -> list[str]:
    from .core import DEFAULT_PHASE_ORDER

    labels: list[str] = []
    chains = self._build(model, alias)
    opspec = next(
        (sp for sp in _opspecs(model) if getattr(sp, "alias", None) == alias),
        None,
    )
    persist = getattr(opspec, "persist", "default") != "skip"

    tx_begin = "START_TX:hook:sys:txn:begin@START_TX"
    tx_end = "TX_COMMIT:hook:sys:txn:commit@TX_COMMIT"
    if persist:
        labels.append(tx_begin)

    def _display_phase(phase: str, step_label: str) -> str:
        if phase != "POST_COMMIT":
            return phase
        if "@out:build" in step_label:
            return "POST_HANDLER"
        if "@out:dump" in step_label:
            return "POST_RESPONSE"
        return phase

    for phase in DEFAULT_PHASE_ORDER:
        if phase in {"START_TX", "TX_COMMIT"}:
            continue
        for step in chains.get(phase, ()) or ():
            step_label = _label_step(step, phase)
            if "SYS_PHASE_DB_BIND" in str(step_label):
                continue
            labels.append(f"{_display_phase(phase, step_label)}:{step_label}")

    if persist:
        labels.append(tx_end)

    return labels


def _segment_label(self, program_id: int, phase: str) -> str:
    return f"program:{program_id}:{phase}"


def _structural_atom_signature(
    step: StepFn,
    phase: str,
) -> tuple[str, int, tuple[int, ...], bool]:
    raw_label = getattr(step, "__tigrbl_label", None) or _label_step(step, phase)
    label = str(raw_label)
    label_prefix, marker, label_suffix = label.rpartition("@")
    if marker and str(normalize_phase(label_suffix)) == str(normalize_phase(phase)):
        label = label_prefix
    effect_id, payload = _effect_descriptor_for_step(step)
    is_async = bool(getattr(step, "_tigrbl_is_async", False))
    if not is_async:
        marker = getattr(step, "__code__", None)
        is_async = bool(getattr(marker, "co_flags", 0) & 0x80)
    return (label, effect_id, payload, is_async)


def _structural_atom_scope(step: StepFn) -> tuple[str, int]:
    if (
        getattr(step, "_tigrbl_route_handler_plan", None) is not None
        or _step_has_route_binding(step)
    ):
        return ("route", id(step))
    direct_dep = getattr(step, "__tigrbl_direct_dep", None)
    if direct_dep is not None:
        return ("dep", id(direct_dep))
    try:
        params = tuple(inspect.signature(step).parameters.values())
        positional = sum(
            1
            for param in params
            if param.kind
            in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        )
        if positional > 1:
            return ("call", id(step))
    except (TypeError, ValueError):
        pass
    for candidate in (step, getattr(step, "__tigrbl_direct_run", None)):
        owner = getattr(candidate, "__self__", None)
        if owner is not None:
            return ("owner", id(owner))
    return ("shared", 0)


def _structural_atom_opcode_key(step: StepFn, phase: str) -> str:
    atom_name = _atom_name(step)
    if isinstance(atom_name, str) and atom_name:
        return atom_name
    raw_label = getattr(step, "__tigrbl_label", None) or _label_step(step, phase)
    label = str(raw_label)
    label_prefix, marker, _ = label.rpartition("@")
    if marker:
        return label_prefix
    return label


def _stable_name_hash64(value: str, *, lowercase: bool = False) -> int:
    normalized = value.lower() if lowercase else value
    encoded = normalized.encode("utf-8")
    lo = zlib.crc32(encoded) & 0xFFFFFFFF
    hi = zlib.crc32(encoded, 0x9E3779B9) & 0xFFFFFFFF
    return (hi << 32) | lo


def _decoder_id_for_py_type(py_type: object) -> int:
    if py_type is str:
        return _DECODER_STR
    if py_type is int:
        return _DECODER_INT
    if py_type is float:
        return _DECODER_FLOAT
    if py_type is bool:
        return _DECODER_BOOL
    if py_type is _uuid.UUID:
        return _DECODER_UUID
    if py_type is _dc.Decimal:
        return _DECODER_DECIMAL
    if py_type is _dt.datetime:
        return _DECODER_DATETIME
    if py_type is _dt.date:
        return _DECODER_DATE
    if py_type is _dt.time:
        return _DECODER_TIME
    return _DECODER_NONE


def _program_binding_protos(plan: KernelPlan, program_id: int) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for opkey, meta_index in plan.opkey_to_meta.items():
        if meta_index != program_id:
            continue
        proto = str(opkey.proto)
        if proto in seen:
            continue
        seen.add(proto)
        out.append(proto)
    return tuple(out)


def _program_transport_kind_id(proto_names: tuple[str, ...]) -> int:
    has_jsonrpc = any(proto.endswith(".jsonrpc") for proto in proto_names)
    has_rest = any(proto.endswith(".rest") for proto in proto_names)
    has_channel = any(proto in {"ws", "wss", "webtransport"} for proto in proto_names)
    families = sum(1 for flag in (has_jsonrpc, has_rest, has_channel) if flag)
    if families > 1:
        return _TRANSPORT_KIND_GENERIC
    if has_jsonrpc:
        return _TRANSPORT_KIND_JSONRPC
    if has_rest:
        return _TRANSPORT_KIND_REST
    if has_channel:
        return _TRANSPORT_KIND_CHANNEL
    return _TRANSPORT_KIND_GENERIC


def _program_path_param_names(plan: KernelPlan, program_id: int) -> frozenset[str]:
    names: set[str] = set()
    for bucket in plan.proto_indices.values():
        if not isinstance(bucket, Mapping):
            continue
        templated = bucket.get("templated")
        if not isinstance(templated, list):
            continue
        for entry in templated:
            if not isinstance(entry, Mapping):
                continue
            if entry.get("meta_index") != program_id:
                continue
            raw_names = entry.get("names")
            if not isinstance(raw_names, (list, tuple)):
                continue
            for name in raw_names:
                if isinstance(name, str) and name:
                    names.add(name)
    return frozenset(names)


def _program_has_exact_proto_binding(
    plan: KernelPlan,
    program_id: int,
    *,
    allowed_protos: frozenset[str],
) -> bool:
    for proto, bucket in (getattr(plan, "proto_indices", {}) or {}).items():
        if proto not in allowed_protos or not isinstance(bucket, Mapping):
            continue
        exact = bucket.get("exact")
        if not isinstance(exact, Mapping):
            continue
        for meta_index in exact.values():
            if meta_index == program_id:
                return True
    return False


def _program_has_exact_http_like_no_input_binding(
    plan: KernelPlan,
    program_id: int,
) -> bool:
    methods: set[str] = set()
    saw_exact = False
    for proto, bucket in (getattr(plan, "proto_indices", {}) or {}).items():
        if proto not in {"http.rest", "https.rest", "http.sse", "https.sse"}:
            continue
        if not isinstance(bucket, Mapping):
            continue
        exact = bucket.get("exact")
        if not isinstance(exact, Mapping):
            continue
        for selector, meta_index in exact.items():
            if meta_index != program_id or not isinstance(selector, str):
                continue
            method, _, path = selector.partition(" ")
            if not path:
                continue
            saw_exact = True
            methods.add(method.upper())
    return bool(saw_exact and methods and methods.issubset({"GET", "HEAD"}))


def _step_has_route_binding(step: StepFn) -> bool:
    for candidate in (step, getattr(step, "__tigrbl_direct_run", None)):
        endpoint = getattr(candidate, "__tigrbl_route_endpoint__", None)
        path = getattr(getattr(candidate, "__tigrbl_route_binding__", None), "path", None)
        if callable(endpoint) and isinstance(path, str) and path:
            return True
    closure = getattr(step, "__closure__", None)
    if not closure:
        return False
    for cell in closure:
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        path = getattr(value, "path_template", None) or getattr(value, "path", None)
        methods = getattr(value, "methods", None)
        handler = getattr(value, "handler", None)
        if (
            isinstance(path, str)
            and path
            and methods is not None
            and handler is not None
        ):
            return True
    return False


def _compile_program_param_shape(
    opview: OpView | None,
    *,
    path_param_names: frozenset[str],
) -> tuple[tuple[int, int, int, int, int, int, int, int], ...]:
    if opview is None:
        return ()
    fields = tuple(getattr(opview.schema_in, "fields", ()) or ())
    by_field = getattr(opview.schema_in, "by_field", {}) or {}
    descriptors: list[tuple[int, int, int, int, int, int, int, int]] = []
    for slot_id, field_name in enumerate(fields):
        if not isinstance(field_name, str):
            continue
        meta = by_field.get(field_name, {}) or {}
        lookup_name = str(meta.get("alias_in") or field_name)
        header_name = meta.get("header_in")
        source_mask = _PARAM_SOURCE_BODY | _PARAM_SOURCE_QUERY
        if field_name in path_param_names or lookup_name in path_param_names:
            source_mask |= _PARAM_SOURCE_PATH
        if isinstance(header_name, str) and header_name:
            source_mask |= _PARAM_SOURCE_HEADER
            header_hash = _stable_name_hash64(header_name, lowercase=True)
        else:
            header_hash = 0
        max_length = meta.get("max_length")
        descriptors.append(
            (
                _stable_name_hash64(lookup_name),
                int(header_hash),
                int(source_mask),
                int(slot_id),
                int(_decoder_id_for_py_type(meta.get("py_type"))),
                1 if bool(meta.get("required")) else 0,
                1 if bool(meta.get("header_required_in")) else 0,
                int(max_length) if isinstance(max_length, int) and max_length > 0 else 0,
            )
        )
    return tuple(descriptors)


def _program_hot_runner_id(
    *,
    proto_names: tuple[str, ...],
    ordered_segments: tuple[int, ...],
    remaining_segments: tuple[int, ...],
    param_shape_id: int,
    transport_kind_id: int,
    compiled_param_eligible: bool,
    exact_http_like_no_input: bool,
    websocket_fast_path: bool,
    decoded_invocation: bool = False,
) -> int:
    if websocket_fast_path and (ordered_segments or remaining_segments):
        return _HOT_RUNNER_WS_UNARY_TEXT
    if (
        decoded_invocation and compiled_param_eligible
        and (ordered_segments or remaining_segments)
    ):
        return _HOT_RUNNER_COMPILED_PARAM
    if exact_http_like_no_input and (ordered_segments or remaining_segments):
        return _HOT_RUNNER_COMPILED_PARAM
    if (
        compiled_param_eligible
        and
        param_shape_id >= 0
        and (
            transport_kind_id in {_TRANSPORT_KIND_REST, _TRANSPORT_KIND_JSONRPC}
            or any(
                proto.endswith(".rest")
                or proto.endswith(".jsonrpc")
                or proto.endswith(".sse")
                for proto in proto_names
            )
        )
        and (ordered_segments or remaining_segments)
    ):
        return _HOT_RUNNER_COMPILED_PARAM
    if ordered_segments or remaining_segments:
        return _HOT_RUNNER_LINEAR_DIRECT
    return _HOT_RUNNER_GENERIC


def _direct_endpoint(steps, *, composed=False):
    """Only an isolated endpoint with no additional required steps can be fused."""
    endpoint = None
    for step in steps:
        name = getattr(step, "__tigrbl_atom_name__", None)
        candidate = next(
            (
                fn
                for fn in (step, getattr(step, "__tigrbl_direct_run", None))
                if callable(getattr(fn, "__tigrbl_route_endpoint__", None))
            ),
            None,
        )
        if candidate is not None:
            if endpoint is not None and endpoint is not candidate:
                return None
            endpoint = candidate
            continue
        if name in {"dep.security", "dep.extra"}:
            if getattr(step, "__tigrbl_has_direct_dep", True):
                return None
            continue
        if name == "sys.phase_db" or name in _DIRECT_BYPASS_ATOM_NAMES:
            continue
        if not getattr(step, "__tigrbl_skip_in_compiled_param", False):
            return None
    if endpoint is None:
        return None
    binding = getattr(endpoint, "__tigrbl_route_binding__", None)
    path = getattr(binding, "path", None)
    if not isinstance(path, str) or not path or "{" in path or "}" in path:
        return None
    op = getattr(endpoint, "__tigrbl_declared_op__", None)
    if op is not None and (
        op.persist != "skip"
        or (op.target != "custom" and not (
            op.target in ("upload", "download") and op.transfer is not None
        ))
        or op.returns != "raw"
        or any(
            (
                None if composed else op.hooks,
                op.security,
                None if composed else op.deps,
                op.secdeps,
                op.batch,
                None if composed else op.request_model,
                op.response_model,
                op.engine,
                op.engine_name,
                op.engine_requirements,
                op.response,
                op.status_code,
                op.core,
                op.core_raw,
            )
        )
    ):
        return None
    return endpoint


def _compose_raw_operation(phased):
    """Keep the actual compiled wrappers, in order, for raw record operations."""
    from inspect import (
        iscoroutinefunction,
        isgeneratorfunction,
        isasyncgenfunction,
        unwrap,
    )

    retained = []
    skeleton = []
    for phase, step in phased:
        if getattr(step, "__tigrbl_has_direct_dep", False):
            if not getattr(step, "__tigrbl_label", "").startswith("hook:dep:extra:"):
                return None
            retained.append((phase, step))
        elif phase in ("PRE_HANDLER", "POST_HANDLER") and not getattr(
            step, "__tigrbl_atom_name__", None
        ):
            if not iscoroutinefunction(step) or not hasattr(step, "__wrapped__"):
                return None
            retained.append((phase, step))
        else:
            skeleton.append(step)
    endpoint = _direct_endpoint(skeleton, composed=True)
    if endpoint is None or _direct_operation(endpoint) is None:
        return None
    op = endpoint.__tigrbl_declared_op__
    binding = endpoint.__tigrbl_route_binding__
    if binding.lifetime != "record" or any(
        str(getattr(getattr(h, "phase", None), "value", getattr(h, "phase", None)))
        not in ("PRE_HANDLER", "POST_HANDLER")
        for h in op.hooks
    ):
        return None
    if not retained and not op.request_model:
        return None
    if any(not callable(getattr(h, "fn", None)) for h in op.hooks):
        return None
    declared = {id(unwrap(h.fn)) for h in op.hooks}
    for _, step in retained:
        if getattr(step, "__tigrbl_has_direct_dep", False):
            dep = step.__tigrbl_direct_dep
            fn = getattr(dep, "dependency", dep)
            if not callable(fn) or isgeneratorfunction(fn) or isasyncgenfunction(fn):
                return None
        elif id(unwrap(step)) not in declared:
            return None
    if len(retained) != len(op.hooks) + len(op.deps):
        return None
    # Dependencies and schema validation may inspect prepared input.
    # Reuse these exact atoms instead of substituting a second validator.
    prepare = bool(op.deps or op.request_model)
    keep = {id(step) for _, step in retained}
    chain = []
    for phase, step in phased:
        name = getattr(step, "__tigrbl_atom_name__", None)
        if (
            step is endpoint
            or id(step) in keep
            or (
                name in ("ingress.ctx_init", "transport.sink_bind")
                or prepare
                and name
                in (
                    "ingress.transport_extract",
                    "ingress.input_prepare",
                    "dispatch.binding_match",
                    "dispatch.binding_parse",
                    "dispatch.input_normalize",
                    "dispatch.op_resolve",
                    "schema.collect_in",
                    "wire.build_in",
                    "wire.validate_in",
                )
            )
        ):
            if not iscoroutinefunction(step):
                return None
            chain.append((phase, step))
    if sum(step is endpoint for _, step in chain) != 1:
        return None
    if op.request_model and not any(
        getattr(step, "__tigrbl_atom_name__", None) == "wire.validate_in"
        for _, step in chain
    ):
        return None
    linked = tuple(chain)

    async def run(ctx):
        for phase, step in linked:
            ctx.phase = phase
            await step(ctx)

    run.__tigrbl_requires_acquire__ = True
    return run


def _websocket_adapter(step):
    from tigrbl_core._spec.binding_spec import framing_kind

    if step is None:
        return None
    binding = step.__tigrbl_route_binding__
    from tigrbl_atoms.atoms.transport.websocket_records import owns_socket_records

    op = getattr(step, "__tigrbl_declared_op__", None)
    if owns_socket_records(binding, getattr(op, "handler", None)):
        return None
    if binding.proto in ("ws", "wss") and framing_kind(binding.framing) == "text":
        return (
            binding.path,
            binding.proto,
            str(binding.exchange or "bidirectional_stream"),
            "text",
            step.__tigrbl_route_endpoint__,
        )
    return None


def _runtime_websocket_fast_path_spec(steps):
    return _websocket_adapter(_direct_endpoint(steps))


def _direct_operation(step):
    if step is None or not hasattr(step, "__tigrbl_declared_op__"):
        return None
    binding = step.__tigrbl_route_binding__
    if getattr(binding, "stream_factory", None) is not None:
        return step
    from tigrbl_atoms.atoms.transport.websocket_records import owns_socket_records

    if owns_socket_records(binding, getattr(step.__tigrbl_declared_op__, "handler", None)):
        return step
    if (
        binding.proto in ("http.rest", "https.rest")
        and getattr(binding, "lifetime", None) == "request"
        and binding.methods == ("GET",)
        and binding.request_json is None
        and binding.framing.kind == "json"
    ):
        return step
    return None


def _build_route_matrix(
    self,
    *,
    proto_names: tuple[str, ...],
    selector_names: tuple[str, ...],
    opkey_to_meta: Mapping[OpKey, int],
) -> tuple[tuple[int, ...], ...]:
    proto_to_id = {name: idx for idx, name in enumerate(proto_names)}
    selector_to_id = {name: idx for idx, name in enumerate(selector_names)}
    matrix = [[-1 for _ in selector_names] for _ in proto_names]
    for key, meta_index in opkey_to_meta.items():
        proto_id = proto_to_id.get(key.proto)
        selector_id = selector_to_id.get(key.selector)
        if proto_id is None or selector_id is None:
            continue
        matrix[proto_id][selector_id] = int(meta_index)
    return tuple(tuple(row) for row in matrix)


def _stage_name(value: Any) -> str | None:
    return getattr(value, "__name__", None) if value is not None else None


def _phase_tree_nodes_for_program(
    *,
    program_id: int,
    segment_ids: tuple[int, ...],
    segment_phases: tuple[str, ...],
) -> tuple[PhaseTreeNode, ...]:
    phase_to_segments: dict[str, list[int]] = {}
    ordered_phases: list[str] = []
    for seg_id in segment_ids:
        phase = str(normalize_phase(segment_phases[seg_id]))
        if phase.startswith("ON_") or phase == "TX_ROLLBACK":
            continue
        if phase not in phase_to_segments:
            phase_to_segments[phase] = []
            ordered_phases.append(phase)
        phase_to_segments[phase].append(seg_id)

    nodes: list[PhaseTreeNode] = []
    for idx, phase in enumerate(ordered_phases):
        node_id = f"program:{program_id}:{phase}"
        next_node_id = (
            f"program:{program_id}:{ordered_phases[idx + 1]}"
            if idx + 1 < len(ordered_phases)
            else None
        )
        try:
            pinfo = phase_info(phase)  # type: ignore[arg-type]
            stage_in = _stage_name(pinfo.stage_in)
            stage_out = _stage_name(pinfo.stage_out)
            rollback_required = bool(pinfo.in_tx)
        except Exception:
            stage_in = None
            stage_out = None
            rollback_required = False

        err_phase = error_phase_for(phase)
        err_target = (
            EdgeTarget.rollback("TX_ROLLBACK", fallback=err_phase)
            if rollback_required
            else EdgeTarget.node(err_phase)
        )
        nodes.append(
            PhaseTreeNode(
                node_id=node_id,
                phase=phase,
                stage_in=stage_in,
                stage_out=stage_out,
                segment_ids=tuple(phase_to_segments[phase]),
                ok_child=PhaseTreeEdge(
                    kind="ok",
                    target=(
                        EdgeTarget.node(next_node_id)
                        if next_node_id is not None
                        else EdgeTarget.terminal("ok")
                    ),
                ),
                err_child=PhaseTreeEdge(kind="err", target=err_target),
                terminal_behavior="continue" if next_node_id is not None else "terminal",
                linear_index=idx,
            )
        )
    return tuple(nodes)


def _pack_kernel_plan(
    self,
    plan: KernelPlan,
    *,
    opviews: tuple[OpView | None, ...] = (),
    rest_exact_route_to_program: Mapping[tuple[str, str], int] | None = None,
) -> PackedKernel:
    from .core import DEFAULT_PHASE_ORDER

    selector_names = tuple(sorted({key.selector for key in plan.opkey_to_meta.keys()}))
    proto_names = tuple(sorted(plan.proto_indices.keys()))
    # Explicit frame mounts have already decoded the input. They need no
    # HTTP route or parameter descriptors to enter the shared operation body.
    invocation_programs = {
        method["meta_index"]
        for proto, bucket in plan.proto_indices.items()
        if proto in {"ws", "wss", "webtransport", "http.rest", "https.rest"}
        for mount in bucket.get("invocations", {})
        for method in bucket["methods"][mount].values()
    }
    op_names = tuple(
        f"{getattr(meta.model, '__name__', None) or getattr(meta.model, 'model_ref', None) or str(meta.model)}.{meta.alias}"
        for meta in plan.opmeta
    )

    proto_to_id = {name: idx for idx, name in enumerate(proto_names)}
    selector_to_id = {name: idx for idx, name in enumerate(selector_names)}
    op_to_id = {name: idx for idx, name in enumerate(op_names)}

    phase_names: tuple[str, ...] = tuple(
        str(normalize_phase(phase)) for phase in DEFAULT_PHASE_ORDER
    )
    phase_to_id = {name: idx for idx, name in enumerate(phase_names)}

    param_shape_index: dict[
        tuple[tuple[int, int, int, int, int, int, int, int], ...], int
    ] = {}
    param_shape_offsets: list[int] = []
    param_shape_lengths: list[int] = []
    param_shape_source_masks: list[int] = []
    param_shape_slot_ids: list[int] = []
    param_shape_decoder_ids: list[int] = []
    param_shape_required_flags: list[int] = []
    param_shape_header_required_flags: list[int] = []
    param_shape_nullable_flags: list[int] = []
    param_shape_max_lengths: list[int] = []
    param_shape_lookup_hashes: list[int] = []
    param_shape_header_hashes: list[int] = []
    program_param_shape_ids: list[int] = []
    program_transport_kind_ids: list[int] = []

    for program_id, _meta in enumerate(plan.opmeta):
        program_proto_names = _program_binding_protos(plan, program_id)
        transport_kind_id = _program_transport_kind_id(program_proto_names)
        program_transport_kind_ids.append(transport_kind_id)
        program_path_names = _program_path_param_names(plan, program_id)
        opview = opviews[program_id] if program_id < len(opviews) else None
        shape = _compile_program_param_shape(
            opview,
            path_param_names=program_path_names,
        )
        if not shape:
            program_param_shape_ids.append(-1)
            continue
        param_shape_id = param_shape_index.get(shape)
        if param_shape_id is None:
            param_shape_id = len(param_shape_offsets)
            param_shape_index[shape] = param_shape_id
            param_shape_offsets.append(len(param_shape_slot_ids))
            param_shape_lengths.append(len(shape))
            for (
                lookup_hash,
                header_hash,
                source_mask,
                slot_id,
                decoder_id,
                required_flag,
                header_required_flag,
                max_length,
            ) in shape:
                param_shape_lookup_hashes.append(lookup_hash)
                param_shape_header_hashes.append(header_hash)
                param_shape_source_masks.append(source_mask)
                param_shape_slot_ids.append(slot_id)
                param_shape_decoder_ids.append(decoder_id)
                param_shape_required_flags.append(required_flag)
                param_shape_header_required_flags.append(header_required_flag)
                nullable = bool(
                    getattr(opview, "schema_in", None)
                    and getattr(opview.schema_in, "by_field", {}).get(
                        getattr(opview.schema_in, "fields", ())[slot_id], {}
                    ).get("nullable", True)
                )
                param_shape_nullable_flags.append(1 if nullable else 0)
                param_shape_max_lengths.append(max_length)
        program_param_shape_ids.append(param_shape_id)

    atom_index: dict[tuple[str, int, tuple[int, ...], bool, tuple[str, int]], int] = {}
    atom_opcode_index: dict[str, int] = {}
    step_table: list[StepFn] = []
    atom_catalog_labels: list[str] = []
    atom_catalog_opcode_ids: list[int] = []
    atom_opcode_keys: list[str] = []
    effect_ids: list[int] = []
    effect_payloads: list[tuple[int, ...]] = []
    step_async_flags: list[bool] = []

    segment_index: dict[tuple[tuple[int, ...], int, str], int] = {}
    segment_offsets: list[int] = []
    segment_lengths: list[int] = []
    segment_step_ids: list[int] = []
    segment_phases: list[str] = []
    segment_executor_kinds: list[str] = []

    op_segment_offsets: list[int] = []
    op_segment_lengths: list[int] = []
    op_to_segment_ids: list[int] = []
    program_compiled_param_phase_steps: list[tuple[tuple[str, tuple[StepFn, ...]], ...]] = []
    program_has_route_bound_step: list[bool] = []

    for program_id, _meta in enumerate(plan.opmeta):
        chains = dict(plan.phase_chains.get(program_id, {}) or {})
        op_segment_offsets.append(len(op_to_segment_ids))
        seg_count = 0
        phase_step_entries: list[tuple[str, tuple[StepFn, ...]]] = []
        has_route_bound_step = False
        for phase in DEFAULT_PHASE_ORDER:
            steps = list(chains.get(phase, ()) or ())
            if not steps:
                continue

            normalized_phase = str(normalize_phase(phase))
            phase_step_entries.append((normalized_phase, tuple(steps)))
            if not has_route_bound_step:
                has_route_bound_step = any(_step_has_route_binding(step) for step in steps)
            kinds = {_classify_step_lowering(step, phase) for step in steps}
            if len(kinds) == 1 and LOWER_KIND_SYNC_EXTRACTABLE in kinds:
                segment_executor_kind = LOWER_KIND_SYNC_EXTRACTABLE
            elif LOWER_KIND_ASYNC_DIRECT in kinds:
                segment_executor_kind = LOWER_KIND_ASYNC_DIRECT
            else:
                segment_executor_kind = LOWER_KIND_SPLIT_EXTRACTABLE

            atom_ids: list[int] = []
            for step in steps:
                signature = _structural_atom_signature(step, phase)
                dedupe_key = (*signature, _structural_atom_scope(step))
                step_id = atom_index.get(dedupe_key)
                if step_id is None:
                    step_id = len(step_table)
                    atom_index[dedupe_key] = step_id
                    opcode_key = _structural_atom_opcode_key(step, phase)
                    opcode_id = atom_opcode_index.get(opcode_key)
                    if opcode_id is None:
                        opcode_id = len(atom_opcode_keys)
                        atom_opcode_index[opcode_key] = opcode_id
                        atom_opcode_keys.append(opcode_key)
                    step_table.append(step)
                    atom_catalog_labels.append(signature[0])
                    atom_catalog_opcode_ids.append(opcode_id)
                    effect_ids.append(signature[1])
                    effect_payloads.append(signature[2])
                    step_async_flags.append(signature[3])
                atom_ids.append(step_id)

            phase_id = phase_to_id.get(normalized_phase)
            if phase_id is None:
                phase_id = len(phase_names)
            segment_signature = (tuple(atom_ids), phase_id, segment_executor_kind)
            seg_id = segment_index.get(segment_signature)
            if seg_id is None:
                seg_id = len(segment_offsets)
                segment_index[segment_signature] = seg_id
                segment_offsets.append(len(segment_step_ids))
                segment_lengths.append(len(atom_ids))
                segment_step_ids.extend(atom_ids)
                segment_phases.append(normalized_phase)
                segment_executor_kinds.append(segment_executor_kind)
            seg_count += 1
            op_to_segment_ids.append(seg_id)
        op_segment_lengths.append(seg_count)
        program_compiled_param_phase_steps.append(tuple(phase_step_entries))
        program_has_route_bound_step.append(has_route_bound_step)

    route_to_program = self._build_route_matrix(
        proto_names=proto_names,
        selector_names=selector_names,
        opkey_to_meta=plan.opkey_to_meta,
    )

    hot_op_plans: list[HotOpPlan] = []
    phase_tree_nodes: list[PhaseTreeNode] = []
    program_phase_tree_offsets: list[int] = []
    program_phase_tree_lengths: list[int] = []
    error_profile_index: dict[tuple[tuple[str, tuple[int, ...]], ...], int] = {}
    error_profile_offsets: list[int] = []
    error_profile_lengths: list[int] = []
    error_profile_phase_ids: list[int] = []
    error_profile_segment_ref_offsets: list[int] = []
    error_profile_segment_ref_lengths: list[int] = []
    error_profile_segment_refs: list[int] = []
    program_error_profile_ids: list[int] = []
    program_hot_runner_ids: list[int] = []
    batch_policy_index: dict[BatchOpPlan, int] = {}
    batch_policy_table: list[BatchOpPlan] = []
    program_batch_policy_ids: list[int] = []
    for program_id, _meta in enumerate(plan.opmeta):
        meta = plan.opmeta[program_id]
        batch_plan = _batch_policy_for_meta(meta)
        batch_policy_id = batch_policy_index.get(batch_plan)
        if batch_policy_id is None:
            batch_policy_id = len(batch_policy_table)
            batch_policy_index[batch_plan] = batch_policy_id
            batch_policy_table.append(batch_plan)
        program_batch_policy_ids.append(batch_policy_id)
        seg_offset = op_segment_offsets[program_id]
        seg_length = op_segment_lengths[program_id]
        by_phase: dict[str, list[int]] = {}
        ordered_segments: list[int] = []
        remaining_segments: list[int] = []
        seen_segment_ids: set[int] = set()
        error_segment_ids: dict[str, list[int]] = {}
        fusible_sync_segment_ids: list[int] = []
        nonfusible_segment_ids: list[int] = []
        dispatch_proto_ids: set[int] = set()
        dispatch_selector_count = 0

        for opkey, meta_index in plan.opkey_to_meta.items():
            if meta_index != program_id:
                continue
            proto_id = proto_to_id.get(opkey.proto)
            if proto_id is not None:
                dispatch_proto_ids.add(proto_id)
            dispatch_selector_count += 1

        for idx in range(seg_offset, seg_offset + seg_length):
            seg_id = op_to_segment_ids[idx]
            phase = str(normalize_phase(segment_phases[seg_id]))
            if phase.startswith("ON_") or phase == "TX_ROLLBACK":
                error_segment_ids.setdefault(phase, []).append(seg_id)
                continue
            by_phase.setdefault(phase, []).append(seg_id)

        for phase in _RUNTIME_EXECUTION_ORDER:
            for seg_id in by_phase.pop(phase, ()):
                if seg_id in seen_segment_ids:
                    continue
                seen_segment_ids.add(seg_id)
                ordered_segments.append(seg_id)

        for idx in range(seg_offset, seg_offset + seg_length):
            seg_id = op_to_segment_ids[idx]
            if seg_id in seen_segment_ids:
                continue
            phase = str(normalize_phase(segment_phases[seg_id]))
            if phase.startswith("ON_") or phase == "TX_ROLLBACK":
                continue
            seen_segment_ids.add(seg_id)
            remaining_segments.append(seg_id)

        direct_endpoint = _direct_endpoint(
            tuple(
                step_table[step_id]
                for seg_id in (*ordered_segments, *remaining_segments)
                for step_id in segment_step_ids[
                    segment_offsets[seg_id] : segment_offsets[seg_id] + segment_lengths[seg_id]
                ]
            )
        )

        direct_operation = None
        if meta.security is None:
            direct_operation = _direct_operation(direct_endpoint)
            if direct_endpoint is None:
                direct_operation = _compose_raw_operation(
                    tuple(
                        (
                            str(normalize_phase(segment_phases[seg_id])),
                            step_table[step_id],
                        )
                        for seg_id in (*ordered_segments, *remaining_segments)
                        for step_id in segment_step_ids[
                            segment_offsets[seg_id] : segment_offsets[seg_id]
                            + segment_lengths[seg_id]
                        ]
                    )
                )
        websocket_fast_path = _websocket_adapter(direct_endpoint)
        for seg_id in (*ordered_segments, *remaining_segments):
            if segment_executor_kinds[seg_id] == LOWER_KIND_SYNC_EXTRACTABLE:
                fusible_sync_segment_ids.append(seg_id)
                continue
            nonfusible_segment_ids.append(seg_id)

        program_phase_tree_offsets.append(len(phase_tree_nodes))
        program_nodes = _phase_tree_nodes_for_program(
            program_id=program_id,
            segment_ids=tuple((*ordered_segments, *remaining_segments)),
            segment_phases=tuple(segment_phases),
        )
        phase_tree_nodes.extend(program_nodes)
        program_phase_tree_lengths.append(len(program_nodes))

        error_profile_signature = tuple(
            (phase, tuple(seg_ids))
            for phase, seg_ids in sorted(error_segment_ids.items())
        )
        error_profile_id = error_profile_index.get(error_profile_signature)
        if error_profile_id is None:
            error_profile_id = len(error_profile_offsets)
            error_profile_index[error_profile_signature] = error_profile_id
            error_profile_offsets.append(len(error_profile_phase_ids))
            error_profile_lengths.append(len(error_profile_signature))
            for phase, seg_ids in error_profile_signature:
                normalized_phase = str(normalize_phase(phase))
                phase_id = phase_to_id.get(normalized_phase)
                if phase_id is None:
                    phase_id = len(phase_names)
                error_profile_phase_ids.append(phase_id)
                error_profile_segment_ref_offsets.append(len(error_profile_segment_refs))
                error_profile_segment_ref_lengths.append(len(seg_ids))
                error_profile_segment_refs.extend(seg_ids)
        program_error_profile_ids.append(error_profile_id)
        param_shape_id = (
            program_param_shape_ids[program_id]
            if program_id < len(program_param_shape_ids)
            else -1
        )
        transport_kind_id = (
            program_transport_kind_ids[program_id]
            if program_id < len(program_transport_kind_ids)
            else _TRANSPORT_KIND_GENERIC
        )
        exact_http_like_no_input = param_shape_id < 0 and _program_has_exact_proto_binding(
            plan,
            program_id,
            allowed_protos=frozenset(
                {"http.rest", "https.rest", "http.sse", "https.sse"}
            ),
        )
        alias_name = str(getattr(meta, "alias", "") or "")
        target_name = str(getattr(meta, "target", "") or "")
        opview = opviews[program_id] if program_id < len(opviews) else None
        compiled_param_eligible = not (
            program_id in plan.rest_array_programs
            or alias_name.startswith("bulk_")
            or target_name.startswith("bulk_")
            # Selector aliases and URL precedence are validated by wire.validate_in.
            # The scalar compiled decoder does not implement that contract yet.
            or any(
                entry.get("selector")
                for entry in (
                    getattr(getattr(opview, "schema_in", None), "by_field", {}) or {}
                ).values()
            )
        )
        compiled_param_phase_steps = (
            program_compiled_param_phase_steps[program_id]
            if param_shape_id < 0
            and program_has_route_bound_step[program_id]
            and _program_has_exact_proto_binding(
                plan,
                program_id,
                allowed_protos=frozenset(
                    {"http.rest", "https.rest", "http.sse", "https.sse"}
                ),
            )
            else ()
        )
        hot_runner_id = _program_hot_runner_id(
            proto_names=program_proto_names,
            ordered_segments=tuple(ordered_segments),
            remaining_segments=tuple(remaining_segments),
            param_shape_id=param_shape_id,
            transport_kind_id=transport_kind_id,
            compiled_param_eligible=compiled_param_eligible,
            exact_http_like_no_input=(
                exact_http_like_no_input and program_id not in plan.rest_array_programs
            ),
            websocket_fast_path=websocket_fast_path is not None,
            decoded_invocation=program_id in invocation_programs,
        )
        program_hot_runner_ids.append(hot_runner_id)
        direct_session_runner = None
        if hot_runner_id == _HOT_RUNNER_WS_UNARY_TEXT and websocket_fast_path is not None:
            from tigrbl_atoms.atoms.transport.websocket_unary import bind_unary_endpoint

            direct_session_runner = bind_unary_endpoint(websocket_fast_path[4])

        hot_op_plans.append(
            HotOpPlan(
                program_id=program_id,
                model=getattr(meta, "model", None),
                alias=str(getattr(meta, "alias", "") or ""),
                target=str(getattr(meta, "target", "") or ""),
                opview=opviews[program_id] if program_id < len(opviews) else None,
                ordered_segment_ids=tuple(ordered_segments),
                remaining_segment_ids=tuple(remaining_segments),
                error_segment_ids={
                    phase: tuple(seg_ids)
                    for phase, seg_ids in error_segment_ids.items()
                },
                fusible_sync_segment_ids=tuple(fusible_sync_segment_ids),
                nonfusible_segment_ids=tuple(nonfusible_segment_ids),
                tx_scope=getattr(meta, "tx_scope", "inherit"),
                transfer=getattr(meta, "transfer", None),
                requires_db=getattr(meta, "requires_db", None),
                db_acquire_hint=(
                    "model_get_db"
                    if callable(
                        getattr(getattr(meta, "model", None), "__tigrbl_get_db__", None)
                    )
                    else "resolver"
                ),
                dispatch_proto_ids=tuple(sorted(dispatch_proto_ids)),
                dispatch_selector_count=dispatch_selector_count,
                program_error_profile_id=error_profile_id,
                program_hot_runner_id=hot_runner_id,
                param_shape_id=param_shape_id,
                transport_kind_id=transport_kind_id,
                batch_policy_id=batch_policy_id,
                batch=batch_plan,
                compiled_param_phase_steps=compiled_param_phase_steps,
                decoded_invocation=program_id in invocation_programs,
                direct_session_runner=direct_session_runner,
                direct_operation=direct_operation,
                websocket_path=websocket_fast_path[0] if websocket_fast_path is not None else "",
                websocket_protocol=websocket_fast_path[1] if websocket_fast_path is not None else "",
                websocket_exchange=websocket_fast_path[2] if websocket_fast_path is not None else "",
                websocket_framing=websocket_fast_path[3] if websocket_fast_path is not None else "",
                websocket_direct_endpoint=websocket_fast_path[4] if websocket_fast_path is not None else None,
            )
        )

    packed = PackedKernel(
        proto_names=proto_names,
        selector_names=selector_names,
        op_names=op_names,
        proto_to_id=proto_to_id,
        selector_to_id=selector_to_id,
        op_to_id=op_to_id,
        route_to_program=route_to_program,
        atom_catalog_labels=tuple(atom_catalog_labels),
        atom_catalog_opcode_ids=tuple(atom_catalog_opcode_ids),
        atom_opcode_keys=tuple(atom_opcode_keys),
        atom_catalog_effect_ids=tuple(effect_ids),
        atom_catalog_effect_payloads=tuple(effect_payloads),
        atom_catalog_async_flags=tuple(step_async_flags),
        param_shape_offsets=tuple(param_shape_offsets),
        param_shape_lengths=tuple(param_shape_lengths),
        param_shape_source_masks=tuple(param_shape_source_masks),
        param_shape_slot_ids=tuple(param_shape_slot_ids),
        param_shape_decoder_ids=tuple(param_shape_decoder_ids),
        param_shape_required_flags=tuple(param_shape_required_flags),
        param_shape_header_required_flags=tuple(param_shape_header_required_flags),
        param_shape_nullable_flags=tuple(param_shape_nullable_flags),
        param_shape_max_lengths=tuple(param_shape_max_lengths),
        param_shape_lookup_hashes=tuple(param_shape_lookup_hashes),
        param_shape_header_hashes=tuple(param_shape_header_hashes),
        program_param_shape_ids=tuple(program_param_shape_ids),
        program_transport_kind_ids=tuple(program_transport_kind_ids),
        batch_policy_table=tuple(batch_policy_table),
        program_batch_policy_ids=tuple(program_batch_policy_ids),
        segment_offsets=tuple(segment_offsets),
        segment_lengths=tuple(segment_lengths),
        segment_step_ids=tuple(segment_step_ids),
        segment_phases=tuple(segment_phases),
        segment_executor_kinds=tuple(segment_executor_kinds),
        segment_catalog_offsets=tuple(segment_offsets),
        segment_catalog_lengths=tuple(segment_lengths),
        segment_catalog_atom_ids=tuple(segment_step_ids),
        segment_catalog_phase_ids=tuple(
            phase_to_id.get(str(normalize_phase(phase)), 0) for phase in segment_phases
        ),
        segment_catalog_executor_kinds=tuple(segment_executor_kinds),
        phase_names=tuple(phase_names),
        phase_to_id=phase_to_id,
        op_segment_offsets=tuple(op_segment_offsets),
        op_segment_lengths=tuple(op_segment_lengths),
        op_to_segment_ids=tuple(op_to_segment_ids),
        program_segment_ref_offsets=tuple(op_segment_offsets),
        program_segment_ref_lengths=tuple(op_segment_lengths),
        program_segment_refs=tuple(op_to_segment_ids),
        program_hot_runner_ids=tuple(program_hot_runner_ids),
        error_profile_offsets=tuple(error_profile_offsets),
        error_profile_lengths=tuple(error_profile_lengths),
        error_profile_phase_ids=tuple(error_profile_phase_ids),
        error_profile_segment_ref_offsets=tuple(error_profile_segment_ref_offsets),
        error_profile_segment_ref_lengths=tuple(error_profile_segment_ref_lengths),
        error_profile_segment_refs=tuple(error_profile_segment_refs),
        program_error_profile_ids=tuple(program_error_profile_ids),
        step_table=tuple(step_table),
        step_labels=tuple(atom_catalog_labels),
        numba_effect_ids=tuple(effect_ids),
        numba_effect_payloads=tuple(effect_payloads),
        step_async_flags=tuple(step_async_flags),
        rest_exact_route_to_program=dict(rest_exact_route_to_program or {}),
        hot_op_plans=tuple(hot_op_plans),
        phase_tree_nodes=tuple(phase_tree_nodes),
        program_phase_tree_offsets=tuple(program_phase_tree_offsets),
        program_phase_tree_lengths=tuple(program_phase_tree_lengths),
        executor_kind="python",
    )
    build_python_executor = getattr(self, "_build_python_packed_executor", None)
    build_numba_executor = getattr(self, "_build_numba_packed_executor", None)
    measured = replace(
        packed,
        executor=build_python_executor(packed)
        if callable(build_python_executor)
        else None,
        numba_executor=build_numba_executor(packed)
        if callable(build_numba_executor)
        else None,
    )
    hot_block_bytes = serialize_packed_kernel_measurement_view(measured)
    hot_block_sections = load_packed_kernel_hot_sections(hot_block_bytes)
    measured = replace(
        measured,
        hot_block_bytes=hot_block_bytes,
        hot_block_view={},
        hot_block_sections=hot_block_sections,
    )
    return replace(measured, measurement=measure_packed_kernel(measured))


def _compile_bootstrap_plan(self, app: Any) -> Dict[str, List[StepFn]]:
    return self._build_ingress(app)
