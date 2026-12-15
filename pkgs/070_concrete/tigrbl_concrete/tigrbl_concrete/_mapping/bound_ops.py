"""Apply mount prefixes to operation declarations without a second route registry."""

from dataclasses import replace
from functools import wraps
from inspect import isawaitable

from tigrbl_concrete._concrete._route import upsert_route_opspec, ROUTE_OPS_MODEL_NAME


def mounted_ops(ops, *, prefix=""):
    for op in ops:
        bindings = getattr(op, "bindings", ())
        if not bindings or not prefix:
            yield op
            continue

        def mount(binding):
            path = getattr(binding, "path", None)
            if not path or not path.startswith("/"):
                return binding
            return replace(binding, path=prefix if path == "/" else prefix + path)

        yield replace(op, bindings=tuple(mount(b) for b in bindings))


def install_bound_op(owner, op, binding, handler, endpoint):
    @wraps(handler)
    async def step(ctx):
        value = handler(ctx)
        result = await value if isawaitable(value) else value
        if (
            getattr(binding, "lifetime", None) in ("record", "request")
            and result is not None
        ):
            ctx.result = result
        return result

    step.__tigrbl_declared_op__ = op
    step.__tigrbl_route_binding__ = binding
    step.__tigrbl_route_endpoint__ = endpoint
    upsert_route_opspec(owner, op, handler_step=step)


def _bound_specs(owner, ops):
    for op in ops:
        if getattr(op, "transfer", None) is not None and op.target in ("upload", "download"):
            from .transfers import bind_transfer_ops
            yield from bind_transfer_ops(owner, op)
        else:
            yield op


def lower_declared_ops(owner, ops, *, prefix=""):
    for op in _bound_specs(owner, mounted_ops(ops, prefix=prefix)):
        handler = getattr(op, "handler", None)
        if handler is None:
            continue
        validate = getattr(handler, "validate_bindings", None)
        if validate:
            validate(op)
        if len(op.bindings) == 1:
            install_bound_op(
                owner,
                op,
                op.bindings[0],
                handler,
                getattr(handler, "endpoint", handler),
            )
        elif op.bindings:
            upsert_route_opspec(owner, op, handler_step=handler)


def bound_operations(owner):
    model = getattr(owner, "tables", {}).get(ROUTE_OPS_MODEL_NAME)
    for op in getattr(getattr(model, "ops", None), "all", ()):
        for binding in op.bindings:
            yield op, binding
