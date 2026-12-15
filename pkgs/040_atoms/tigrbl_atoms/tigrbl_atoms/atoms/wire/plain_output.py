"""Specialize result publication when the declared output has no fields."""

from ..emit import paired_post, readtime_alias
from ..out import masking
from ..refresh import demand
from ..response import headers_from_payload
from ..schema import collect_out
from . import build_out, dump


STEPS = (
    demand._run,
    paired_post._run,
    collect_out._run,
    build_out._run,
    headers_from_payload._run,
    readtime_alias._run,
    dump._run,
    masking._run,
)


ROUTE_STEPS = STEPS[2:]


def eligible(view):
    schema = getattr(view, "schema_out", None)
    return (
        schema is not None
        and not getattr(schema, "fields", True)
        and not getattr(schema, "by_field", True)
        and not getattr(schema, "expose", True)
        and not getattr(view, "refresh_hints", True)
        and not view.paired_index
    )


def bind(view, *, route=False):
    from ..storage.to_stored import PLAIN_DEFAULTS

    refresh = None if route else demand.bind_empty_refresh()
    schema = view.schema_out
    projection = {
        "fields": schema.fields,
        "by_field": schema.by_field,
        "expose": schema.expose,
    }

    def publish(ctx):
        temp = ctx.temp
        fields = (
            ctx.bag if getattr(type(ctx), "_extension_fields_in_bag", False) else None
        )
        result = (
            fields.get("result") if fields is not None else getattr(ctx, "result", None)
        )
        untouched = getattr(temp, "pending_defaults", None)
        pending = callable(untouched) and untouched(
            PLAIN_DEFAULTS, "emit_aliases", "response_extras"
        )
        if not pending:
            buf = temp.get("emit_aliases")
            extras = temp.get("response_extras")
            # A route has no storage prelude to initialize these buffers.
            if route and buf is None and extras is None:
                pending = True
        if (
            (
                type(result) is not dict
                and (
                    type(result) is not getattr(type(ctx), "_plain_result_type", None)
                    or ("status_code" in result and "body" in result)
                )
            )
            or getattr(ctx, "opview", None) is not view
            or view.schema_out is not schema
            or not eligible(view)
            or "schema_out" in temp
            or (
                fields.get("schema_out")
                if fields is not None
                else getattr(ctx, "schema_out", None)
            )
            is not None
            or (not pending and (
                type(buf) is not dict
                or buf.get("pre")
                or not ("pre" in buf and "post" in buf and "read" in buf)
                or type(extras) is not dict
                or extras
            ))
        ):
            for step in (ROUTE_STEPS if route else STEPS):
                step(None, ctx)
            return
        if refresh is not None:
            refresh(ctx, temp)
        if route and "emit_aliases" not in temp:
            temp["emit_aliases"] = {"pre": [], "post": [], "read": []}
            temp["response_extras"] = {}
        temp["schema_out"] = projection.copy()
        temp.pop("out_values", None)
        temp.pop("out_missing", None)
        temp.pop("out_virtual_produced", None)
        if (
            fields.get("response")
            if fields is not None
            else getattr(ctx, "response", None)
        ) is not None:
            headers_from_payload._run(None, ctx)
        # A response prepared by a hook still needs ordinary synchronization.
        egress = temp.get("egress")
        if egress is not None and (
            not isinstance(egress, dict) or egress.get("transport_response") is not None
        ):
            dump._sync_transport_response_from_ctx(ctx, temp)

    return publish
