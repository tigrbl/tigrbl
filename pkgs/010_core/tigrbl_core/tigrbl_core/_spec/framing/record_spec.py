from __future__ import annotations

import struct
from dataclasses import dataclass

from ..serde import SerdeMixin
from ..serialization import CodecSpec, FixedLayoutCodecSpec
from .application import ApplicationFramingSpec
from .record.fixed_size_spec import FixedSizeFramingSpec
from .record.record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True, init=False)
class RecordSpec(SerdeMixin):
    codec: CodecSpec
    record_framing: RecordFramingSpec
    max_record_bytes: int = 3 * 1024 * 1024
    application_frame: ApplicationFramingSpec | None = None

    def __init__(
        self,
        codec,
        record_framing=None,
        max_record_bytes=3 * 1024 * 1024,
        application_frame=None,
        *,
        framing=None,
    ):
        if framing is not None:
            import warnings

            if record_framing is not None:
                raise TypeError("supply only record_framing")
            warnings.warn(
                "RecordSpec(framing=...) is deprecated. Use record_framing= instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            record_framing = framing
        object.__setattr__(self, "codec", codec)
        object.__setattr__(self, "record_framing", record_framing)
        object.__setattr__(self, "max_record_bytes", max_record_bytes)
        object.__setattr__(self, "application_frame", application_frame)
        self.__post_init__()

    @classmethod
    def from_dict(cls, payload):
        if "framing" in payload:
            import warnings

            if "record_framing" in payload:
                raise TypeError("supply only record_framing")
            warnings.warn(
                "Saved RecordSpec.framing is deprecated. Use record_framing instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            payload = dict(payload)
            payload["record_framing"] = payload.pop("framing")
        return super(RecordSpec, cls).from_dict(payload)

    @property
    def framing(self):
        """Compatibility accessor for existing record declarations."""
        return self.record_framing

    def __post_init__(self):
        if self.application_frame is not None:
            if not isinstance(self.application_frame, ApplicationFramingSpec):
                raise TypeError("invalid application frame")
            if (
                getattr(self.codec, "kind", None) != "json"
                and self.application_frame.kind == "jsonrpc"
            ):
                raise ValueError("JSON-RPC requires JSON serialization")
        if not isinstance(self.codec, CodecSpec) or not isinstance(
            self.record_framing, RecordFramingSpec
        ):
            raise TypeError("invalid record components")
        if type(self.max_record_bytes) is not int or self.max_record_bytes <= 0:
            raise ValueError("invalid record limit")
        size = (
            struct.calcsize(self.codec.format)
            if isinstance(self.codec, FixedLayoutCodecSpec)
            else None
        )
        if isinstance(self.record_framing, FixedSizeFramingSpec):
            if size is not None and self.record_framing.size != size:
                raise ValueError("record size differs from layout")
            size = self.record_framing.size
        if size and size > min(
            self.max_record_bytes,
            getattr(self.record_framing, "max_record_bytes", self.max_record_bytes),
        ):
            raise ValueError("layout exceeds record limit")
