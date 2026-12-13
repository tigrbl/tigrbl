from __future__ import annotations

import struct
from dataclasses import dataclass

from ..serde import SerdeMixin
from ..serialization import CodecSpec, FixedLayoutCodecSpec
from .binding_framing_spec import ApplicationFramingSpec
from .fixed_size_spec import FixedSizeFramingSpec
from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class RecordSpec(SerdeMixin):
    codec: CodecSpec
    framing: RecordFramingSpec
    max_record_bytes: int = 3 * 1024 * 1024

    application_frame: ApplicationFramingSpec | None = None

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
            self.framing, RecordFramingSpec
        ):
            raise TypeError("invalid record components")
        if type(self.max_record_bytes) is not int or self.max_record_bytes <= 0:
            raise ValueError("invalid record limit")
        size = (
            struct.calcsize(self.codec.format)
            if isinstance(self.codec, FixedLayoutCodecSpec)
            else None
        )
        if isinstance(self.framing, FixedSizeFramingSpec):
            if size is not None and self.framing.size != size:
                raise ValueError("record size differs from layout")
            size = self.framing.size
        if size and size > min(
            self.max_record_bytes,
            getattr(self.framing, "max_record_bytes", self.max_record_bytes),
        ):
            raise ValueError("layout exceeds record limit")
