"""Built-in declarations mapped to their standalone providers."""

from types import MappingProxyType
from tigrbl_core._spec import framing

import tigrbl_framing_app_frame as app_frame
import tigrbl_framing_datagram as datagram
import tigrbl_framing_whole_message as whole_message
import tigrbl_framing_stream as stream
import tigrbl_framing_length_prefixed as length_prefixed
import tigrbl_framing_fixed_size as fixed_size
import tigrbl_framing_delimiter as delimiter
import tigrbl_framing_varint_length as varint_length
import tigrbl_framing_multipart as multipart
import tigrbl_framing_jsonrpc as jsonrpc
import tigrbl_framing_ndjson as ndjson
import tigrbl_framing_sse as sse
import tigrbl_framing_media as media
import tigrbl_framing_header as header

RECORD_PROVIDERS = MappingProxyType(
    {
        header.HeaderFramingSpec: header,
        framing.DatagramFramingSpec: datagram,
        framing.WholeMessageFramingSpec: whole_message,
        framing.StreamRecordFramingSpec: stream,
        framing.LengthPrefixedFramingSpec: length_prefixed,
        framing.FixedSizeFramingSpec: fixed_size,
        framing.DelimiterFramingSpec: delimiter,
        framing.VarintLengthFramingSpec: varint_length,
    }
)
APPLICATION_PROVIDERS = MappingProxyType(
    {
        framing.AppFrameFramingSpec: app_frame,
        framing.MultipartFramingSpec: multipart,
        **{cls: multipart for cls in framing.MULTIPART_SPEC_BY_KIND.values()},
        framing.JsonRpcFramingSpec: jsonrpc,
        framing.NdjsonFramingSpec: ndjson,
        media.MediaFramingSpec: media,
        framing.SseFramingSpec: sse,
    }
)
PROVIDERS = MappingProxyType({**RECORD_PROVIDERS, **APPLICATION_PROVIDERS})


class FramingRegistry:
    """A compiler-local extension set. Importing the facade never loads plugins."""

    def __init__(self):
        self._providers = dict(PROVIDERS)

    def _register(self, spec_type, provider, family, capabilities):
        if not isinstance(spec_type, type) or not issubclass(spec_type, family):
            raise TypeError(f"expected a {family.__name__} subclass")
        if not isinstance(
            getattr(provider, "CAPABILITIES", None), capabilities
        ) or not callable(getattr(provider, "link", None)):
            raise TypeError(f"invalid {capabilities.__name__} provider")
        if spec_type in self._providers:
            raise ValueError(f"duplicate framing provider for {spec_type.__name__}")
        self._providers[spec_type] = provider
        return provider

    def register_record_framing(self, spec_type, provider):
        return self._register(
            spec_type,
            provider,
            framing.RecordFramingSpec,
            framing.RecordFramingCapabilities,
        )

    def register_application_framing(self, spec_type, provider):
        return self._register(
            spec_type,
            provider,
            framing.ApplicationFramingSpec,
            framing.ApplicationFrameCapabilities,
        )

    def discover(self):
        """Load explicitly requested entry points returning (spec class, provider)."""
        from importlib.metadata import entry_points

        staged = FramingRegistry()
        staged._providers = self._providers.copy()
        for group, register in (
            ("tigrbl.framing.record", staged.register_record_framing),
            ("tigrbl.framing.application", staged.register_application_framing),
        ):
            for entry in sorted(entry_points(group=group), key=lambda item: item.name):
                register(*entry.load()())
        self._providers = staged._providers
        return self

    def provider_for(self, spec):
        for cls in type(spec).__mro__:
            if cls in self._providers:
                return self._providers[cls]
        raise ValueError(f"unsupported framing spec: {type(spec).__name__}")


_default = FramingRegistry()
register_record_framing = _default.register_record_framing
register_application_framing = _default.register_application_framing
discover_framing = _default.discover


def provider_for(spec, *, registry=None):
    return (_default if registry is None else registry).provider_for(spec)
