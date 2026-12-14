"""Link only known decoded input and delivery boundaries around the shared operation body."""

from functools import partial
from itertools import groupby
from inspect import iscoroutinefunction

from tigrbl_atoms.atoms.dispatch import op_resolve
from tigrbl_atoms.atoms.egress import asgi_send, headers_apply, linked, application
from tigrbl_atoms.atoms.ingress import ctx_init
from tigrbl_atoms.atoms.sys.phase_db import phase_db_capabilities
from tigrbl_atoms.atoms.transport import sink_bind
from tigrbl_atoms.effects import spec_for
from tigrbl_core._spec import AtomSpec, AtomCompilationSpec

from .trace import instrument_atom

BEGIN, PARSE, DISPATCH = "INGRESS_BEGIN", "INGRESS_PARSE", "INGRESS_DISPATCH"
SHAPE, FINALIZE = "EGRESS_SHAPE", "EGRESS_FINALIZE"
_EXPECTED = (
    (BEGIN, ctx_init._run),
    (PARSE, sink_bind._run),
    (DISPATCH, op_resolve._run),
    *((SHAPE, fn) for fn in linked.SHAPE),
    *((FINALIZE, fn) for fn in linked.FINALIZE),
    (FINALIZE, asgi_send._run),
)


def bind_boundaries(
    steps, index, op, prepare, operation, before_response, complete, tracing, link
):
    if len(steps) != len(_EXPECTED) or any(
        p != q or f is not g for (p, f), (q, g) in zip(steps, _EXPECTED)
    ):
        return None

    sender = asgi_send.bind_unary_sender(
        getattr(op, "model", None), getattr(op, "alias", None)
    )

    def selected(ctx):
        op_resolve.publish_selected(ctx, index)

    def compile_boundary(available, *stages):
        available = set(available)
        rows = []
        for phase, group in groupby(stages, key=lambda pair: pair[0].anchor):
            calls = []
            for spec, fn in group:
                if not spec.compilation.bindable or not available.issuperset(
                    spec.requires
                ):
                    raise ValueError(f"Invalid atom composition at {spec.name}")
                available.update(spec.provides)
                suspend = iscoroutinefunction(fn)
                if tracing:
                    fn = instrument_atom(
                        None,
                        fn,
                        label=spec.name,
                        fixed_phase=spec.anchor,
                        context_index=0,
                        strict_sync=not suspend,
                    )
                calls.append((fn, suspend))
            rows.append((phase, phase_db_capabilities(phase), tuple(calls)))
        return link(tuple(rows))

    ingress = compile_boundary(
        ("decoded", "selected"),
        (INIT, partial(ctx_init._run, None)),
        (INPUT, prepare),
        (SINK, partial(sink_bind._run, None)),
        (PUBLISH, selected),
    )
    # The trusted fused shape atom also supplies a lowering for untraced runs.
    shape = (
        ((FRAME, application.frame), (HEADERS, partial(headers_apply._run, None)))
        if tracing
        else ((HTTP_SHAPE, application.http_shape),)
    )
    http = compile_boundary(
        (PUBLISH.name,),
        *shape,
        (RESPONSE, linked.finalize),
        (SEND, sender or partial(asgi_send._run, None)),
    )
    stream = compile_boundary(
        (PUBLISH.name,), (FRAME, application.frame), (CHANNEL, application.channel)
    )

    async def execute(ctx, hot):
        egress = stream if hot.channel_delivery else http
        await ingress(ctx)
        await operation(ctx, None, None)
        if before_response is not None:
            await before_response(ctx)
        await egress(ctx)
        if complete is not None:
            await complete(ctx)

    return execute


def _spec(name, phase, requires=()):
    return AtomSpec(
        name,
        phase,
        requires=requires,
        provides=(name,),
        compilation=AtomCompilationSpec(bindable=True),
    )


INIT = _spec("ingress.ctx_init", BEGIN)
INPUT = _spec("ingress.decoded_input", PARSE, ("decoded", INIT.name))
SINK = _spec("transport.sink_bind", PARSE, (INPUT.name,))
PUBLISH = _spec("dispatch.publish_selected", DISPATCH, ("selected", SINK.name))
FRAME = _spec("application.frame", SHAPE, (PUBLISH.name,))
HEADERS = _spec("egress.headers_apply", SHAPE, (FRAME.name,))
HTTP_SHAPE = spec_for(application.http_shape)
RESPONSE = _spec("egress.http_response", FINALIZE, (HEADERS.name,))
SEND = _spec("egress.asgi_send", FINALIZE, (RESPONSE.name,))
CHANNEL = _spec("egress.channel", FINALIZE, (FRAME.name,))
