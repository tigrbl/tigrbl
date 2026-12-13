"""Incremental multipart providers with linked leaf codecs."""

from collections.abc import Mapping
from functools import partial

from tigrbl_core._spec.framing import (
    MULTIPART_SPEC_BY_KIND,
    MultipartFormDataFramingSpec,
    MultipartFramingSpec,
)
from tigrbl_core._spec.framing import ApplicationFrameCapabilities, StructuredFraming

from .decoder import MultipartDecoder
from .encoder import encode
from .layout import Layout, MultipartLimitError, media

CAPABILITIES = ApplicationFrameCapabilities("multipart", representation="container", supports_nesting=True, incremental=True)


def _new_decoder(layout, boundary=None, *, content_type=None):
    return MultipartDecoder(layout, layout.boundary(boundary, content_type))


def _decode(layout, payload):
    if not isinstance(payload, Mapping):
        raise ValueError("invalid multipart/form-data framing payload")
    content_type = payload.get("content_type") or payload.get("content-type")
    boundary = layout.boundary(payload.get("boundary"), content_type)
    decoder = MultipartDecoder(layout, boundary)
    return {
        "boundary": boundary,
        "parts": decoder.feed(payload.get("body"), final=True),
    }


def link(spec):
    """Prelink leaf codecs. Create a fresh decoder for each incoming body."""
    legacy = isinstance(spec, MultipartFormDataFramingSpec)
    if isinstance(spec, tuple(MULTIPART_SPEC_BY_KIND.values())):
        spec = MultipartFramingSpec(media_type=spec.kind)
    if not isinstance(spec, MultipartFramingSpec):
        raise TypeError("expected a multipart framing spec")
    layout = Layout.compile(spec)
    return StructuredFraming(
        CAPABILITIES,
        encode_multipart if legacy else partial(encode, layout),
        partial(_decode, layout),
        partial(_new_decoder, layout),
    )


def encode_multipart(payload):
    if not isinstance(payload, Mapping) or not payload.get("boundary"):
        raise ValueError("invalid multipart/form-data framing boundary")
    return encode(Layout.compile(MultipartFramingSpec()), payload)


def decode_multipart(payload):
    if not isinstance(payload, Mapping):
        raise ValueError("invalid multipart/form-data framing payload")
    content_type = payload.get("content_type") or payload.get("content-type")
    kind = media(content_type)[0] if content_type else "multipart/form-data"
    return _decode(Layout.compile(MultipartFramingSpec(media_type=kind)), payload)


def _leaves(records, inherited=None):
    for part in records:
        name = part["name"] or inherited
        if "parts" in part:
            yield from _leaves(part["parts"], name)
        else:
            yield name, part


def decode_form(body, content_type, *, upload):
    """Project ordered form parts using the caller's upload type."""
    try:
        records = decode_multipart({"body": body, "content_type": content_type})[
            "parts"
        ]
    except MultipartLimitError:
        raise
    except ValueError:
        return {}
    out = {}
    for name, part in _leaves(records):
        if not name:
            continue
        if part["filename"] is None:
            value = part["content"].decode("utf-8")
        else:
            value = upload(
                filename=part["filename"],
                content_type=part["headers"].get("content-type"),
                body=part["content"],
            )
        if name not in out:
            out[name] = value
        elif isinstance(out[name], list):
            out[name].append(value)
        else:
            out[name] = [out[name], value]
    return out
