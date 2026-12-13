"""Resolve providers once, with one independent decoder per reader."""

from tigrbl_framing_base import DEFAULT_MAX_RECORD_BYTES, FramingPlan, StructuredFraming
from tigrbl_core._spec.framing import (
    ApplicationFrameCapabilities,
    RecordFramingCapabilities,
)
from .registry import provider_for


def _resolve(spec, target, registry):
    if target != "python":
        raise ValueError(f"unsupported framing target {target}")
    return provider_for(spec, registry=registry)


def link_record_framing(
    spec, max_record_bytes=DEFAULT_MAX_RECORD_BYTES, *, target="python", registry=None
) -> FramingPlan:
    provider = _resolve(spec, target, registry)
    if not isinstance(provider.CAPABILITIES, RecordFramingCapabilities):
        kind = provider.CAPABILITIES.kind
        raise ValueError(f"unsupported byte framer, {kind} requires the {kind} adapter")
    plan = provider.link(spec, max_record_bytes)
    if not isinstance(plan, FramingPlan) or plan.capabilities != provider.CAPABILITIES:
        raise TypeError("invalid linked record framing provider")
    return plan


def link_application_framing(
    spec, *, target="python", registry=None
) -> StructuredFraming:
    provider = _resolve(spec, target, registry)
    if not isinstance(provider.CAPABILITIES, ApplicationFrameCapabilities):
        raise ValueError("record boundary cannot serve as application framing")
    result = provider.link(spec)
    if (
        not isinstance(result, StructuredFraming)
        or result.capabilities != provider.CAPABILITIES
    ):
        raise TypeError("invalid linked application framing provider")
    if result.capabilities.supports_decode and not callable(result.decode):
        raise TypeError("missing application frame decoder")
    if result.capabilities.supports_encode and not callable(result.encode):
        raise TypeError("missing application frame encoder")
    return result


def link_framing(spec, max_record_bytes=None, *, target="python", registry=None):
    """Compatibility dispatch for callers that accept either family."""
    provider = _resolve(spec, target, registry)
    if isinstance(provider.CAPABILITIES, ApplicationFrameCapabilities):
        if max_record_bytes is not None:
            raise ValueError("byte record limits do not apply to structured adapters")
        return link_application_framing(spec, target=target, registry=registry)
    limit = DEFAULT_MAX_RECORD_BYTES if max_record_bytes is None else max_record_bytes
    return link_record_framing(spec, limit, target=target, registry=registry)


link_byte_framing = link_record_framing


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
