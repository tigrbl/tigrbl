"""Resolve providers once, with one independent decoder per reader."""

from tigrbl_framing_base import DEFAULT_MAX_RECORD_BYTES, FramingPlan, StructuredFraming
from .registry import provider_for


def _resolve(spec, target):
    if target != "python":
        raise ValueError(f"unsupported framing target {target}")
    return provider_for(spec)


def link_framing(
    spec, max_record_bytes=None, *, target="python"
) -> FramingPlan | StructuredFraming:
    provider = _resolve(spec, target)
    if provider.CAPABILITIES.structured:
        if max_record_bytes is not None:
            raise ValueError("byte record limits do not apply to structured adapters")
        return provider.link(spec)
    return provider.link(
        spec, DEFAULT_MAX_RECORD_BYTES if max_record_bytes is None else max_record_bytes
    )


def link_byte_framing(
    spec, max_record_bytes=DEFAULT_MAX_RECORD_BYTES, *, target="python"
) -> FramingPlan:
    provider = _resolve(spec, target)
    if provider.CAPABILITIES.structured:
        kind = provider.CAPABILITIES.kind
        raise ValueError(f"unsupported byte framer, {kind} requires the {kind} adapter")
    return provider.link(spec, max_record_bytes)


class Framer:
    """Compatibility facade for byte-oriented framing providers."""

    def __init__(self, spec, max_record_bytes=DEFAULT_MAX_RECORD_BYTES):
        self._reader = link_byte_framing(spec, max_record_bytes).new_framer()

    @property
    def spec(self):
        return self._reader.spec

    @property
    def limit(self):
        return self._reader.limit

    @property
    def remainder(self):
        return self._reader.remainder

    def frame(self, body: bytes) -> bytes:
        return self._reader.frame(body)

    def feed(self, chunk: bytes) -> list[bytes]:
        return self._reader.feed(chunk)

    def finish(self):
        return self._reader.finish()

    def abort(self):
        self._reader.abort()
