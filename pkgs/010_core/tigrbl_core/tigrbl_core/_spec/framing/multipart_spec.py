from __future__ import annotations

import re
from dataclasses import dataclass, field, fields

from ..serde import SerdeMixin
from ..serialization import CodecSpec
from .record_framing_spec import RecordFramingSpec


def _positive(n):
    if type(n) is not int or n <= 0:
        raise ValueError("multipart limits must be positive integers")


@dataclass(frozen=True, slots=True)
class MultipartLimitsSpec(SerdeMixin):
    max_total_bytes: int = 64 * 1024 * 1024
    max_part_bytes: int = 16 * 1024 * 1024
    max_header_bytes: int = 16 * 1024
    max_parts: int = 1024
    max_depth: int = 8

    def __post_init__(self):
        for f in fields(self):
            _positive(getattr(self, f.name))


@dataclass(frozen=True, slots=True)
class MultipartPartSpec(SerdeMixin):
    """Match a disposition name. Repeated occurrences use the same rule."""

    name: str
    codec: CodecSpec | None = None
    multipart: MultipartFramingSpec | None = None
    content_type: str | None = None
    max_bytes: int | None = None

    def __post_init__(self):
        if (
            not isinstance(self.name, str)
            or not self.name
            or any(c in self.name for c in "\r\n\0")
        ):
            raise ValueError("invalid multipart part name")
        if self.codec is not None and not isinstance(self.codec, CodecSpec):
            raise TypeError("expected CodecSpec")
        if self.multipart is not None:
            if not isinstance(self.multipart, MultipartFramingSpec):
                raise TypeError("expected MultipartFramingSpec")
            if self.codec is not None or self.content_type is not None:
                raise ValueError(
                    "nested multipart defines its own media type and cannot use a leaf codec"
                )
        if self.content_type is not None and (
            not re.fullmatch(r"[\w.+-]+/[\w.+-]+", self.content_type, flags=re.ASCII)
            or self.content_type.lower().startswith("multipart/")
        ):
            raise ValueError("expected a leaf media type")
        if self.max_bytes is not None:
            _positive(self.max_bytes)


@dataclass(frozen=True, slots=True)
class MultipartFramingSpec(RecordFramingSpec):
    boundary: str | None = None
    media_type: str = "multipart/form-data"
    parts: tuple[MultipartPartSpec, ...] = ()
    limits: MultipartLimitsSpec = field(default_factory=MultipartLimitsSpec)

    def __post_init__(self):
        if self.boundary is not None and (
            not isinstance(self.boundary, str)
            or not re.fullmatch(r"[A-Za-z0-9'()+_,./:=?-]{1,70}", self.boundary)
        ):
            raise ValueError("invalid multipart/form-data framing boundary")
        if not re.fullmatch(r"multipart/[a-z0-9.+_-]+", self.media_type):
            raise ValueError("invalid multipart media type")
        if not isinstance(self.limits, MultipartLimitsSpec):
            raise TypeError("expected MultipartLimitsSpec")
        if not isinstance(self.parts, tuple) or not all(
            isinstance(p, MultipartPartSpec) for p in self.parts
        ):
            raise TypeError("expected a tuple of MultipartPartSpec")
        if len({p.name for p in self.parts}) != len(self.parts):
            raise ValueError("duplicate multipart part declaration")
