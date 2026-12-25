from __future__ import annotations

import dis
import inspect
from typing import Any

from tigrbl_atoms.route_handler import (
    ContextProjection,
    HandlerArgument,
    RequestSlot,
    RouteHandlerDeclaration,
    RouteHandlerPlan,
    invoke_route_handler,
    bind_context_handler,
    invoke_no_args,
)
from tigrbl_typing.protocols import is_dependency_like
from tigrbl_atoms.atoms.egress.to_transport_response import project_handler_result

# Private invocation-local continuation for results requiring ordinary projection.
_HANDLER_OUTCOME = object()


def compile_route_handler(
    model: type, alias: str, declaration: RouteHandlerDeclaration
):
    parameters = tuple(inspect.signature(declaration.handler).parameters.values())
    arguments = []
    for parameter in parameters:
        name = parameter.name
        annotation = parameter.annotation
        marker = parameter.default
        if is_dependency_like(marker):
            argument = HandlerArgument(name, "dependency", marker.dependency)
        elif name in {"ctx", "_ctx"} or annotation is dict or annotation is Any:
            argument = HandlerArgument(name, "context")
        elif (
            name in {"request", "_request"}
            or getattr(annotation, "__name__", None) == "Request"
        ):
            argument = HandlerArgument(name, "request")
        elif len(parameters) == 1 and parameter.default is inspect.Parameter.empty:
            argument = HandlerArgument(name, "implicit_request")
        else:
            argument = HandlerArgument(name, "path")
        arguments.append(argument)

    plan = RouteHandlerPlan(model, alias, declaration, tuple(arguments))

    special = bind_context_handler(plan)

    async def step(ctx: Any) -> None:
        if getattr(type(ctx), "_extension_fields_in_bag", False):
            outcome = ctx.bag.pop(_HANDLER_OUTCOME, None)
            if outcome is not None:
                result, error = outcome
                if declaration.status_code is not None:
                    ctx.status_code = declaration.status_code
                if error is not None:
                    raise error
                project_handler_result(ctx, result)
                return
        if special is not None:
            return await special(ctx)
        if arguments:
            await invoke_route_handler(plan, ctx)
        else:
            await invoke_no_args(declaration, ctx)

    step._tigrbl_route_handler_plan = plan
    step.__tigrbl_label = "hook:wire:tigrbl:route:handler"
    return step


def _context_reads(handler, names):
    """Accept only direct, non-escaping reads of ordinary Python parameters."""
    if inspect.ismethod(handler):
        handler = handler.__func__
    if (
        not inspect.isfunction(handler)
        or hasattr(handler, "__wrapped__")
        or hasattr(handler, "__signature__")
    ):
        return None
    code = handler.__code__
    if not names.issubset(
        code.co_varnames[: code.co_argcount + code.co_kwonlyargcount]
    ):
        return None
    if names.intersection(code.co_cellvars) or set(code.co_names).intersection(
        {"locals", "vars", "eval", "exec", "_getframe", "currentframe"}
    ):
        return None
    reads = set()
    instructions = tuple(dis.get_instructions(handler))
    for index, instruction in enumerate(instructions):
        if "FAST" not in instruction.opname:
            continue
        value = instruction.argval
        if not isinstance(value, (str, tuple)):
            return None
        operands = value if isinstance(value, tuple) else (value,)
        if not any(isinstance(v, str) and v in names for v in operands):
            continue
        if instruction.opname in (
            "LOAD_FAST_LOAD_FAST",
            "LOAD_FAST_BORROW_LOAD_FAST_BORROW",
        ):
            if len(operands) != 2 or operands[0] in names:
                return None
        elif instruction.opname not in (
            "LOAD_FAST",
            "LOAD_FAST_BORROW",
            "LOAD_FAST_CHECK",
        ):
            return None
        following = instructions[index + 1]
        if (
            following.opname in ("LOAD_METHOD", "LOAD_ATTR")
            and following.argval == "get"
        ):
            # Only a single literal key. A bound method can otherwise escape.
            tail = instructions[index + 2 : index + 5]
            if (
                len(tail) < 2
                or tail[0].opname != "LOAD_CONST"
                or type(tail[0].argval) is not str
            ):
                return None
            call = (
                tail[2] if len(tail) == 3 and tail[1].opname == "PRECALL" else tail[1]
            )
            if call.opname != "CALL" or call.arg != 1:
                return None
            reads.add(tail[0].argval)
        elif following.opname == "LOAD_ATTR":
            reads.add(following.argval)
        else:
            return None
    return reads


def _read_slot(self, name):
    return getattr(self, name)


def bind_http_context(route, op, status):
    """Bind constants once and allocate only the request slots actually read."""
    names = {arg.name for arg in route.arguments if arg.source == "context"}
    if not names:
        return None
    reads = _context_reads(route.declaration.handler, names)
    constants = dict(
        op=op.alias,
        model=op.model,
        target=op.target,
        phase="HANDLER",
        status_code=status,
    )
    dynamic = {"path", "method", "path_params", "app", "router", "request"}
    if reads is None or reads - constants.keys() - dynamic:
        return None
    slots = reads & dynamic
    needs_request = "request" in slots
    view = type(
        "_RouteContext",
        (RequestSlot,) if needs_request else (),
        {
            "__slots__": tuple(sorted(slots - {"request"})),
            "get": _read_slot,
            **{name: constants[name] for name in reads - slots},
        },
    )
    if not slots:
        return ContextProjection(constant=view())

    path = "path" in slots
    method = "method" in slots
    path_params = "path_params" in slots
    app = "app" in slots
    router = "router" in slots

    def project(env, fields, params):
        ctx = view()
        if path:
            ctx.path = env.scope["path"]
        if method:
            ctx.method = env.scope["method"]
        if path_params:
            ctx.path_params = params
        if app:
            ctx.app = fields["app"]
        if router:
            ctx.router = fields["app"]
        return ctx

    return ContextProjection(project=project, needs_request=needs_request)
