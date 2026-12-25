from __future__ import annotations

from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any, Mapping

from tigrbl_atoms import StepFn
from tigrbl_core._spec.bindings.projection import protocol_metadata
from tigrbl_core._spec.binding_spec import (
    HttpJsonRpcProtocolBindingSpec,
    HttpRestBindingSpec,
    HttpRestProtocolBindingSpec,
    RestRequestJson,
    WebSocketProtocolBindingSpec,
    WebTransportProtocolBindingSpec,
    derive_websocket_subprotocol_for_framing,
    derive_session_metadata_for_framing,
    framing_kind,
    framing_spec_name,
)
from tigrbl_core.config.constants import __JSONRPC_DEFAULT_ENDPOINT__
from tigrbl_core._spec.op_spec import OpSpec
from tigrbl_core._spec.well_known_spec import well_known_op_alias

from . import events as _ev
from .models import KernelPlan, OpKey, OpMeta, OpView
from .opview_compiler import compile_opview_from_specs
from .types import DEFAULT_PHASE_ORDER as _DEFAULT_PHASE_ORDER
from .utils import (
    _canonicalize_app,
    _compile_path_pattern,
    _opspecs,
    _phase_info_map,
    _route_payload_template,
    _table_iter,
    deepmerge_phase_chains,
)


DEFAULT_PHASE_ORDER = tuple(getattr(_ev, "PHASES", ())) or _DEFAULT_PHASE_ORDER


def _route_metadata_for_binding(binding: Any) -> dict[str, Any]:
    framing_obj = getattr(binding, "framing", None)
    framing = framing_kind(framing_obj)
    metadata: dict[str, Any] = {
        "framing": framing,
        "framing_kind": framing,
        "framing_spec": framing_spec_name(framing_obj),
    }
    proto = str(getattr(binding, "proto", "") or "")
    if isinstance(binding, WebSocketProtocolBindingSpec):
        derived_subprotocol = derive_websocket_subprotocol_for_framing(framing_obj)
        if derived_subprotocol is not None:
            metadata["websocket_subprotocol"] = derived_subprotocol
    elif proto in {"ws", "wss"}:
        metadata.update(
            derive_session_metadata_for_framing(
                binding_kind=proto,
                framing=framing_obj,
                subprotocols=tuple(getattr(binding, "subprotocols", ()) or ()),
            )
        )
    if isinstance(binding, WebTransportProtocolBindingSpec):
        if binding.control_stream is not None:
            control = binding.control_stream
            metadata["control_stream"] = {
                "name": control.name,
                "kind": control.kind,
                "opens": control.opens,
                "purpose": control.purpose,
                "framing": framing_kind(control.framing),
                "framing_spec": framing_spec_name(control.framing),
            }
        metadata["streams"] = tuple(
            {
                "name": stream.name,
                "kind": stream.kind,
                "purpose": stream.purpose,
                "framing": framing_kind(stream.framing),
                "framing_spec": framing_spec_name(stream.framing),
            }
            for stream in binding.streams
        )
        metadata["datagrams"] = tuple(
            {
                "name": datagram.name,
                "purpose": datagram.purpose,
                "framing": framing_kind(datagram.framing),
                "framing_spec": framing_spec_name(datagram.framing),
            }
            for datagram in binding.datagrams
        )
    elif proto == "webtransport":
        lane = getattr(binding, "lane", None) or getattr(binding, "profile", None)
        inner_framing = getattr(binding, "inner_framing", None)
        metadata["lane"] = lane
        metadata["inner_framing"] = framing_kind(inner_framing)
        metadata["inner_framing_spec"] = framing_spec_name(inner_framing)
        metadata["rpc_method"] = getattr(binding, "rpc_method", None)
        metadata["subscription_ack_version"] = getattr(
            binding, "subscription_ack_version", 1
        )
        if inner_framing is not None:
            metadata["inner_framing_kind"] = str(inner_framing)
            metadata["inner_framing_spec"] = framing_spec_name(inner_framing)
    metadata.update(protocol_metadata(binding))
    return metadata


def _pathspec_iter(app: Any) -> tuple[Any, ...]:
    collected: list[Any] = []
    collected.extend(tuple(getattr(app, "_tigrbl_path_specs", ()) or ()))
    routers = getattr(app, "routers", None)
    if isinstance(routers, Mapping):
        router_values = tuple(routers.values())
    elif isinstance(routers, (list, tuple)):
        router_values = tuple(routers)
    else:
        router_values = ()
    for router in router_values:
        collected.extend(tuple(getattr(router, "_tigrbl_path_specs", ()) or ()))

    seen: set[tuple[str, str, str]] = set()
    deduped: list[Any] = []
    for path in collected:
        resource = getattr(path, "well_known", None)
        key = (
            str(getattr(path, "kind", "")),
            str(getattr(path, "path", "")),
            str(getattr(resource, "name", "")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path)
    return tuple(deduped)


def _well_known_path_model(app: Any) -> type | None:
    pathspecs = tuple(
        path
        for path in _pathspec_iter(app)
        if getattr(path, "kind", None) == "well-known"
        and getattr(path, "well_known", None) is not None
    )
    if not pathspecs:
        return None

    ops: list[Any] = []
    resources: dict[str, dict[str, Any]] = {}
    for path in pathspecs:
        resource = path.well_known
        alias = well_known_op_alias(resource.name)
        resources[alias] = {
            "name": resource.name,
            "payload": resource.payload,
            "media_type": resource.media_type,
            "status_code": resource.status_code,
            "headers": dict(resource.headers or {}),
        }
        ops.append(
            OpSpec(
                alias=alias,
                target="well_known",
                arity="collection",
                persist="skip",
                expose_routes=False,
                expose_rpc=False,
                bindings=(
                    HttpRestBindingSpec(
                        proto="http.rest",
                        path=str(path.path),
                        methods=("GET",),
                    ),
                ),
                status_code=resource.status_code,
                exchange="request_response",
                tx_scope="none",
            )
        )

    ops_tuple = tuple(ops)
    model = type("TigrblWellKnownPathOps", (), {})
    model.resource_name = "well_known"
    model.__tigrbl_well_known_resources__ = resources
    model.__tigrbl_ops__ = ops_tuple
    model.ops = SimpleNamespace(
        all=ops_tuple,
        by_alias={op.alias: (op,) for op in ops_tuple},
        by_key={(op.alias, op.target): op for op in ops_tuple},
    )
    model.opspecs = model.ops
    setattr(app, "_tigrbl_kernel_well_known_model", model)
    return model


def _compile_models(app: Any) -> tuple[Any, ...]:
    models = list(_table_iter(app))
    well_known_model = _well_known_path_model(app)
    if well_known_model is not None:
        models.append(well_known_model)
    return tuple(models)


def _compile_opview_from_specs(self: Any, specs: Mapping[str, Any], sp: Any) -> OpView:
    return compile_opview_from_specs(specs, sp)


def _compose_operation(ingress, operation, egress):
    """Each shared catalog atom has one owner. Preserve every declared hook.

    Standalone operations include their own boundaries. When a binding supplies
    those boundaries, only remove the corresponding catalog injections from
    the operation, never repeated steps within a single source.
    """
    local = {}
    for phase, steps in operation.items():
        shared = (*ingress.get(phase, ()), *egress.get(phase, ()))
        origins = {
            step.__tigrbl_catalog_origin__
            for step in shared
            if hasattr(step, "__tigrbl_catalog_origin__")
        }
        local[phase] = [
            step
            for step in steps
            if getattr(step, "__tigrbl_catalog_origin__", None) not in origins
        ]
    merged = deepmerge_phase_chains(ingress, local, egress)
    # A local egress hook must run with the phase DB already bound.
    for phase, boundary in egress.items():
        if (
            local.get(phase)
            and boundary
            and getattr(boundary[0], "__tigrbl_catalog_origin__", ("",))[0]
            == "SYS_PHASE_DB_BIND"
        ):
            merged[phase] = [boundary[0], *local[phase], *boundary[1:]]
    return merged


@dataclass(frozen=True, slots=True)
class _SemanticCompilation:
    plan: KernelPlan
    rest_exact_route_to_program: Mapping[tuple[str, str], int]


def _compile_semantic_plan(self: Any, app: Any) -> _SemanticCompilation:
    app = _canonicalize_app(app)

    from tigrbl_core._spec.binding_spec import (
        HttpJsonRpcBindingSpec,
        HttpRestBindingSpec,
        HttpStreamBindingSpec,
        SseBindingSpec,
        WebSocketProtocolBindingSpec,
        WebTransportBindingSpec,
        WebTransportProtocolBindingSpec,
        WsBindingSpec,
    )

    from .invocation_records import register

    route_data: dict[str, Any] = _route_payload_template()
    opmeta: list[OpMeta] = []
    opkey_to_meta: dict[OpKey, int] = {}
    phase_chains: dict[int, Mapping[str, list[StepFn]]] = {}
    opviews: list[OpView | None] = []
    specs: list[OpSpec] = []
    rest_exact_route_to_program: dict[tuple[str, str], int] = {}
    rest_exact_request_json: dict[str, RestRequestJson] = {}
    rest_array_programs: set[int] = set()
    ingress_chain = self._build_ingress(app)
    egress_chain = self._build_egress(app)
    phases, mainline_phases, error_phases = _phase_info_map(DEFAULT_PHASE_ORDER)

    resolve_security = getattr(app, "_tigrbl_security_dependencies", None)
    actions: set[str] = set()
    for model in _compile_models(app):
        for sp in _opspecs(model):
            specs.append(sp)
            meta_index = len(opmeta)
            target = (getattr(sp, "target", sp.alias) or sp.alias).lower()
            security = getattr(sp, "security", None)
            if security is not None:
                if security.action_id in actions:
                    raise ValueError(
                        f"Duplicate operation action: {security.action_id}"
                    )
                actions.add(security.action_id)
            opmeta.append(
                OpMeta(
                    model=model,
                    alias=sp.alias,
                    target=target,
                    security=security,
                    tx_scope=str(getattr(sp, "tx_scope", None) or "inherit"),
                    transfer=getattr(sp, "transfer", None),
                    requires_db=(
                        True
                        if getattr(sp, "engine_requirements", None)
                        or getattr(sp, "engine", None) is not None
                        or getattr(sp, "engine_name", None) is not None
                        else getattr(sp, "requires_db", None)
                    ),
                )
            )
            try:
                opviews.append(
                    self._compile_opview_from_specs(self.get_specs(model), sp)
                )
            except Exception:
                opviews.append(None)
            phase_chains[meta_index] = _compose_operation(
                ingress_chain,
                self._build_op(
                    model,
                    sp.alias,
                    security_dependencies=resolve_security(model, sp)
                    if resolve_security
                    else None,
                ),
                egress_chain,
            )

            for binding in getattr(sp, "bindings", ()) or ():
                if isinstance(
                    binding,
                    (
                        HttpRestBindingSpec,
                        HttpRestProtocolBindingSpec,
                        HttpStreamBindingSpec,
                        SseBindingSpec,
                    ),
                ):
                    bucket = route_data.setdefault(
                        binding.proto, {"exact": {}, "templated": []}
                    )
                    for method in binding.methods:
                        selector = f"{method.upper()} {binding.path}"
                        if getattr(binding, "invocation_selector", None) is not None:
                            register(
                                bucket,
                                binding,
                                meta_index,
                                opmeta[meta_index],
                                selector,
                            )
                            continue
                        if selector in bucket.get("invocations", {}):
                            raise ValueError(
                                f"conflicting invocation route on {selector}"
                            )
                        opkey_to_meta[OpKey(proto=binding.proto, selector=selector)] = (
                            meta_index
                        )
                        policy = getattr(binding, "request_json", None)
                        policies = bucket.setdefault("request_json", {})
                        if policy is not None and policy.shape == "array":
                            rest_array_programs.add(meta_index)
                        if "{" in binding.path and "}" in binding.path:
                            policies.setdefault(selector, policy)
                            pattern, names = _compile_path_pattern(binding.path)
                            bucket["templated"].append(
                                {
                                    "method": method.upper(),
                                    "path": binding.path,
                                    "pattern": pattern,
                                    "names": names,
                                    "meta_index": meta_index,
                                    "selector": selector,
                                }
                            )
                        else:
                            bucket["exact"][selector] = meta_index
                            policies[selector] = policy
                            if policy is None:
                                rest_exact_request_json.pop(selector, None)
                            else:
                                rest_exact_request_json[selector] = policy
                            method, _, path = selector.partition(" ")
                            if path:
                                rest_exact_route_to_program[(method.upper(), path)] = (
                                    meta_index
                                )

                elif isinstance(
                    binding, (HttpJsonRpcBindingSpec, HttpJsonRpcProtocolBindingSpec)
                ):
                    rpc_path = str(
                        getattr(
                            binding,
                            "path",
                            getattr(binding, "endpoint", __JSONRPC_DEFAULT_ENDPOINT__),
                        )
                        or __JSONRPC_DEFAULT_ENDPOINT__
                    )
                    rpc_method = getattr(
                        binding,
                        "method",
                        getattr(binding, "rpc_method", None),
                    )
                    # RPC operation identity uses the named endpoint, while the
                    # URL index uses its resolved connection path.
                    endpoint = getattr(binding, "endpoint", None) or rpc_path
                    selector = f"{endpoint}:{rpc_method}"
                    opkey_to_meta[OpKey(proto=binding.proto, selector=selector)] = (
                        meta_index
                    )
                    proto_bucket = route_data.setdefault(
                        binding.proto, {"paths": {}, "endpoints": {}}
                    )
                    path_bucket = proto_bucket.setdefault("paths", {}).setdefault(
                        rpc_path, {}
                    )
                    endpoint_bucket = proto_bucket.setdefault(
                        "endpoints", {}
                    ).setdefault(endpoint, {})
                    proto_bucket[rpc_method] = meta_index
                    row = {
                        "meta_index": meta_index,
                        "selector": selector,
                        "method": rpc_method,
                        "path": rpc_path,
                    }
                    path_bucket[rpc_method] = row
                    endpoint_bucket[rpc_method] = row

                elif isinstance(
                    binding,
                    (
                        WsBindingSpec,
                        WebSocketProtocolBindingSpec,
                        WebTransportBindingSpec,
                        WebTransportProtocolBindingSpec,
                    ),
                ):
                    bucket = route_data.setdefault(
                        binding.proto, {"exact": {}, "templated": []}
                    )
                    if (
                        isinstance(
                            binding, (WsBindingSpec, WebSocketProtocolBindingSpec)
                        )
                        and framing_kind(getattr(binding, "framing", None)) == "jsonrpc"
                        and bool(getattr(sp, "expose_method", True))
                    ):
                        methods = bucket.setdefault("rpc_methods", {}).setdefault(
                            binding.path, {}
                        )
                        method = (
                            getattr(binding, "rpc_method", None)
                            or f"{model.__name__}.{sp.alias}"
                        )
                        if (
                            method in methods
                            and methods[method]["meta_index"] != meta_index
                        ):
                            raise ValueError(
                                f"ambiguous operation {method} on {binding.path}"
                            )
                        methods[method] = {
                            "meta_index": meta_index,
                            "ack_version": getattr(
                                binding, "subscription_ack_version", 1
                            ),
                            "tx_scope": getattr(sp, "tx_scope", "inherit"),
                        }
                        # The session entry owns the path. Methods own only their RPC keys.
                        continue
                    selector = binding.path
                    route_metadata = _route_metadata_for_binding(binding)
                    mount = None
                    if getattr(binding, "invocation_selector", None) is not None:
                        mount = register(
                            bucket, binding, meta_index, opmeta[meta_index], selector
                        )
                        if mount is None:
                            continue
                        route_metadata["invocation"] = mount
                    elif selector in bucket.get("invocations", {}):
                        raise ValueError(f"conflicting invocation route on {selector}")
                    if (
                        isinstance(binding, WsBindingSpec)
                        and binding.lifetime is not None
                    ):
                        from tigrbl_atoms.atoms.transport.websocket_records import (
                            link_socket_records,
                            owns_socket_records,
                        )

                        owns = owns_socket_records(binding, sp.handler)
                        if mount and not owns:
                            raise ValueError("invocation requires a record handler")
                        if owns:
                            if (
                                binding.lifetime != "record"
                                and sp.persist != "skip"
                                and not (
                                    binding.lifetime == "stream"
                                    and getattr(sp, "transfer", None) is not None
                                )
                            ):
                                raise ValueError(
                                    "long-lived handlers require persist='skip'"
                                )
                            route_metadata.update(
                                link_socket_records(
                                    binding, plan=mount["plan"] if mount else None
                                )
                            )
                            if getattr(sp, "transfer", None) is not None:
                                if (
                                    binding.lifetime != "stream"
                                    or binding.framing.kind != "bytes"
                                ):
                                    raise ValueError("expected a WS byte stream")
                                route_metadata["transfer"] = sp.transfer
                            if mount and len(route_metadata["socket_records"]) > 1:
                                raise ValueError(
                                    "conflicting invocation subprotocol records"
                                )
                    if binding.proto == "webtransport" and getattr(
                        binding, "stream_factory", None
                    ):
                        from tigrbl_framing import RecordPlan

                        if (
                            binding.lifetime != "record"
                            and sp.persist != "skip"
                            and not (
                                binding.lifetime == "stream"
                                and getattr(sp, "transfer", None) is not None
                            )
                        ):
                            raise ValueError(
                                "long-lived handlers require persist='skip'"
                            )
                        pipeline = binding.stream_factory.stream.pipeline
                        record_plan = (
                            mount["plan"] if mount else RecordPlan.link(binding.record)
                        )
                        if pipeline:
                            from .stream_pipeline import link_pipeline

                            if mount or getattr(sp, "transfer", None) is not None:
                                raise ValueError(
                                    "pipelines require a dedicated record stream"
                                )
                            route_metadata["pipeline_plan"] = link_pipeline(
                                record_plan, pipeline
                            )
                        route_metadata.update(
                            lifetime=binding.lifetime,
                            factory=binding.stream_factory,
                            record_plan=record_plan,
                            capacity=binding.queue_capacity,
                            transfer=getattr(sp, "transfer", None),
                            exclusive=binding.exclusive_receive,
                        )
                    opkey_to_meta[OpKey(proto=binding.proto, selector=selector)] = (
                        meta_index
                    )

                    if "{" in binding.path and "}" in binding.path:
                        pattern, names = _compile_path_pattern(binding.path)
                        bucket["templated"].append(
                            {
                                "path": binding.path,
                                "pattern": pattern,
                                "names": names,
                                "meta_index": meta_index,
                                "selector": selector,
                                **route_metadata,
                            }
                        )
                    else:
                        route_row = {
                            "path": binding.path,
                            "meta_index": meta_index,
                            "selector": selector,
                            **route_metadata,
                        }
                        if binding.proto == "webtransport":
                            bucket["exact"].setdefault(selector, meta_index)
                            bucket.setdefault("routes", {}).setdefault(
                                selector, []
                            ).append(route_row)
                            bucket.setdefault("exact_metadata", {}).setdefault(
                                selector, route_row
                            )
                        else:
                            bucket["exact"][selector] = meta_index
                            bucket.setdefault("exact_metadata", {})[selector] = (
                                route_row
                            )

    from .protocol_chains import link_carrier

    session_entries = {}
    source_sessions = {}
    for (proto, path), handler in getattr(app, "_tigrbl_session_entries", {}).items():
        bucket = route_data.get(proto, {})
        if path in bucket.get("exact", {}):
            raise ValueError(
                f"conflicting session and operation binding {proto} {path}"
            )
        entry = link_carrier(handler)
        source_sessions[proto, path] = entry, handler
        if "{" in path and "}" in path:
            pattern, _ = _compile_path_pattern(path)
            session_entries.setdefault((proto, None), []).append((pattern, entry))
        else:
            session_entries[proto, path] = entry

    semantic = KernelPlan(
        session_entries=session_entries,
        source_sessions=source_sessions,
        proto_indices=route_data,
        rest_exact_request_json=rest_exact_request_json,
        rest_array_programs=frozenset(rest_array_programs),
        opmeta=tuple(opmeta),
        source_specs=tuple(specs),
        source_opviews=tuple(opviews),
        opkey_to_meta=opkey_to_meta,
        ingress_chain=ingress_chain,
        phase_chains=phase_chains,
        egress_chain=egress_chain,
        phases=phases,
        mainline_phases=mainline_phases,
        error_phases=error_phases,
    )
    return _SemanticCompilation(semantic, rest_exact_route_to_program)


def _compile_plan(self: Any, app: Any) -> KernelPlan:
    compiled = _compile_semantic_plan(self, app)
    semantic = compiled.plan
    try:
        packed = self._pack_kernel_plan(
            semantic,
            opviews=semantic.source_opviews,
            rest_exact_route_to_program=compiled.rest_exact_route_to_program,
        )
    except TypeError:
        packed = self._pack_kernel_plan(semantic)

    phase_trees = {}
    has_phase_tree_metadata = all(
        hasattr(packed, attr)
        for attr in (
            "program_phase_tree_offsets",
            "program_phase_tree_lengths",
            "phase_tree_nodes",
        )
    )
    if packed is not None and has_phase_tree_metadata:
        for program_id in range(len(semantic.opmeta)):
            offset = (
                packed.program_phase_tree_offsets[program_id]
                if program_id < len(packed.program_phase_tree_offsets)
                else 0
            )
            length = (
                packed.program_phase_tree_lengths[program_id]
                if program_id < len(packed.program_phase_tree_lengths)
                else 0
            )
            phase_trees[program_id] = tuple(
                packed.phase_tree_nodes[offset : offset + length]
            )
    return replace(semantic, packed=packed, phase_trees=phase_trees)
