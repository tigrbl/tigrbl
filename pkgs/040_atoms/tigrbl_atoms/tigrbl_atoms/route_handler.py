from __future__ import annotations

import inspect
from contextlib import AsyncExitStack, aclosing, closing
from dataclasses import dataclass
from typing import Any, Callable, Literal

from .atoms.egress.to_transport_response import project_handler_result


@dataclass(frozen=True, slots=True)
class RouteHandlerDeclaration:
    handler: Callable[..., Any]
    request_adapter: Callable[[Any], Any]
    status_code: int | None
    request_factory: Callable[..., Any] | None = None


@dataclass(frozen=True, slots=True)
class HandlerArgument:
    name: str
    source: Literal["dependency", "context", "request", "implicit_request", "path"]
    dependency: Callable[..., Any] | None = None


@dataclass(frozen=True, slots=True)
class RouteHandlerPlan:
    model: type
    alias: str
    declaration: RouteHandlerDeclaration
    arguments: tuple[HandlerArgument, ...]


async def _dependency_value(stack: AsyncExitStack, resolver: Callable[[], Any]) -> Any:
    value = resolver()
    if inspect.isasyncgen(value):
        generator = await stack.enter_async_context(aclosing(value))
        try:
            return await anext(generator)
        except StopAsyncIteration as exc:
            raise RuntimeError("Async dependency did not yield a value.") from exc
    if inspect.isgenerator(value):
        generator = stack.enter_context(closing(value))
        try:
            return next(generator)
        except StopIteration as exc:
            raise RuntimeError("Dependency did not yield a value.") from exc
    if inspect.isawaitable(value):
        return await value
    return value


async def invoke_no_args(declaration: RouteHandlerDeclaration, ctx: Any) -> None:
    """A handler with no arguments needs no path lookup or dependency stack."""
    if declaration.status_code is not None:
        ctx.status_code = declaration.status_code
    result = declaration.handler()
    if inspect.isawaitable(result):
        result = await result
    project_handler_result(ctx, result)


def bind_context_handler(plan):
    """A context argument needs neither dependency teardown nor a request adapter."""
    if len(plan.arguments) != 1 or plan.arguments[0].source != "context":
        return None
    name = plan.arguments[0].name
    declaration = plan.declaration
    handler = declaration.handler
    native_async = inspect.iscoroutinefunction(handler)

    async def invoke(ctx):
        params = ctx.get("path_params")
        value = params[name] if params and name in params else ctx
        if declaration.status_code is not None:
            ctx.status_code = declaration.status_code
        result = handler(**{name: value})
        if native_async or inspect.isawaitable(result):
            result = await result
        project_handler_result(ctx, result)

    return invoke


async def invoke_route_handler(plan: RouteHandlerPlan, ctx: Any) -> None:
    declaration = plan.declaration
    path_params = ctx.get("path_params") or {}
    async with AsyncExitStack() as stack:
        arguments = {}
        request = None
        for argument in plan.arguments:
            name = argument.name
            if name in path_params:
                arguments[name] = path_params[name]
            elif argument.source == "dependency":
                owner = ctx.get("app") or ctx.get("router")
                overrides = getattr(owner, "dependency_overrides", {}) or {}
                resolver = overrides.get(argument.dependency, argument.dependency)
                arguments[name] = await _dependency_value(stack, resolver)
            elif argument.source == "context":
                arguments[name] = ctx
            elif argument.source == "request":
                if request is None:
                    request = declaration.request_adapter(ctx)
                arguments[name] = request
            elif argument.source == "implicit_request" and not path_params:
                arguments[name] = ctx.get("request")

        if declaration.status_code is not None:
            ctx.status_code = declaration.status_code
        result = declaration.handler(**arguments)
        if inspect.isawaitable(result):
            result = await result
        project_handler_result(ctx, result)


@dataclass(frozen=True, slots=True)
class ContextProjection:
    """A read-only operation value or a request-local slot initializer."""

    constant: Any = None
    project: Callable[..., Any] | None = None
    needs_request: bool = False


class RequestSlot:
    """Build the context request once, even across repeated attribute reads."""

    __slots__ = ("request", "_request_inputs")

    def __getattr__(self, name):
        if name != "request":
            raise AttributeError(name)
        factory, scope, fields = self._request_inputs
        request = factory(scope.copy(), app=fields["app"])
        if "body" in fields:
            request.body = fields["body"]
        self.request = fields["request"] = request
        del self._request_inputs
        return request


def bind_http_handler(plan, projection: ContextProjection | None = None):
    """Bind carrier inputs and any compiler-approved context projection."""
    from .packed_inputs import read_http_body

    context_names = tuple(arg.name for arg in plan.arguments if arg.source == "context")
    if context_names and projection is None:
        return None
    if any(
        arg.source
        not in ("path", "request", "implicit_request", "dependency", "context")
        for arg in plan.arguments
    ):
        return None
    handler = plan.declaration.handler
    native_async = inspect.iscoroutinefunction(handler)
    if not plan.arguments and native_async:

        async def no_inputs(env, fields, params):
            return await handler()

        return no_inputs

    request_names = tuple(arg.name for arg in plan.arguments if arg.source == "request")
    names = tuple(arg.name for arg in plan.arguments)
    factory = plan.declaration.request_factory
    if request_names and factory is None:
        return None

    constant = projection.constant if projection else None
    project = projection.project if projection else None
    context_request = projection is not None and projection.needs_request
    if constant is not None and len(plan.arguments) == 1 and native_async:
        name = context_names[0]
        bound = {name: constant}

        async def metadata(env, fields, params):
            if params and name in params:
                return await handler(**{name: params[name]})
            return await handler(**bound)

        return metadata

    if context_request:
        from ._request import Request as internal_request

        if factory is None:
            return None
    dependencies = tuple(arg for arg in plan.arguments if arg.source == "dependency")

    async def invoke(env, fields, params):
        kwargs = {key: params[key] for key in names if params and key in params}
        if context_names:
            context = constant if project is None else project(env, fields, params)
            for key in context_names:
                if key not in kwargs:
                    kwargs[key] = context
        if request_names or context_request:
            read_body = params is not None or env.scope["method"] not in {
                "GET",
                "HEAD",
                "OPTIONS",
            }
            if read_body:
                fields["body"] = await read_http_body(env.receive)
        if request_names:
            request = factory(env.scope.copy(), app=fields["app"])
            if params is not None:
                request.path_params = dict(params)
            if read_body:
                request.body = fields["body"]
            for key in request_names:
                kwargs.setdefault(key, request)
            fields["request"] = request
            if context_request:
                context.request = request
        elif context_request:
            context._request_inputs = (
                internal_request if params is None else factory,
                env.scope,
                fields,
            )
        if dependencies:
            async with AsyncExitStack() as stack:
                for arg in dependencies:
                    if arg.name not in kwargs:
                        overrides = (
                            getattr(fields["app"], "dependency_overrides", None) or {}
                        )
                        resolver = overrides.get(arg.dependency, arg.dependency)
                        kwargs[arg.name] = await _dependency_value(stack, resolver)
                value = handler(**kwargs)
                return (
                    await value if native_async or inspect.isawaitable(value) else value
                )
        value = handler(**kwargs)
        if native_async or inspect.isawaitable(value):
            return await value
        return value

    return invoke
