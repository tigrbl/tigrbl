"""Link trusted declarations once. Wire headers never select a codec."""

from __future__ import annotations

from dataclasses import dataclass
from email import policy
from email.message import Message
from types import MappingProxyType
from typing import Mapping

from tigrbl_codecs import Codec, link_codec
from tigrbl_core._spec.framing import MultipartFramingSpec, MultipartPartSpec


def checked_text(value):
    if not isinstance(value, str) or not value or any(c in value for c in "\r\n\0"):
        raise ValueError("invalid multipart/form-data framing header")
    return value


def media(value):
    message = Message(policy=policy.default)
    message["Content-Type"] = checked_text(value)
    if message["Content-Type"].defects:
        raise ValueError("invalid multipart/form-data framing content type")
    return message.get_content_type(), message.get_boundary()


@dataclass(frozen=True)
class Rule:
    spec: MultipartPartSpec
    codec: Codec | None
    nested: Layout | None


@dataclass(frozen=True)
class Layout:
    spec: MultipartFramingSpec
    rules: Mapping[str, Rule]

    @classmethod
    def compile(cls, spec, ancestors=()):
        if spec.boundary and spec.boundary in ancestors:
            raise ValueError("reused multipart boundary")
        rules = {}
        for part in spec.parts:
            nested = None
            if part.multipart:
                nested = cls.compile(part.multipart, ancestors + (spec.boundary,))
            rules[part.name] = Rule(
                part, link_codec(part.codec) if part.codec else None, nested
            )
        return cls(spec, MappingProxyType(rules))

    def boundary(self, value=None, content_type=None):
        boundary = self.spec.boundary
        if content_type is not None:
            kind, token = media(content_type)
            if kind != self.spec.media_type or not token:
                raise ValueError("invalid multipart/form-data framing content type")
            if value is not None and value != token:
                raise ValueError("conflicting multipart/form-data framing boundary")
            value = token
        if boundary is not None and value is not None and boundary != value:
            raise ValueError("conflicting multipart/form-data framing boundary")
        token = value if value is not None else boundary
        if token is None:
            raise ValueError("missing multipart/form-data framing boundary")
        if token != boundary:
            MultipartFramingSpec(boundary=token)
        return token


class MultipartLimitError(ValueError):
    """An inbound or outbound multipart exceeded a declared resource limit."""


class Budget:
    """Each container counts every descendant, including nested containers."""

    def __init__(self, layout, boundary, parent=None):
        self.limits = layout.spec.limits
        self.remaining = self.limits.max_parts
        self.parent = parent
        self.boundary = boundary
        self.header_limit = self.limits.max_header_bytes
        self.part_limit = self.limits.max_part_bytes
        self.depth = self.limits.max_depth
        if parent:
            self.depth = min(self.depth, parent.depth - 1)
            self.header_limit = min(self.header_limit, parent.header_limit)
            self.part_limit = min(self.part_limit, parent.part_limit)
            if self.depth < 1:
                raise MultipartLimitError("multipart nesting depth exceeded")
            while parent:
                if boundary == parent.boundary:
                    raise ValueError("reused multipart boundary")
                parent = parent.parent

    def begin_part(self, rule):
        current = self
        while current:
            current.remaining -= 1
            if current.remaining < 0:
                raise MultipartLimitError("multipart part count exceeded")
            current = current.parent
        if rule and rule.spec.max_bytes:
            return min(self.part_limit, rule.spec.max_bytes)
        return self.part_limit

    def check_total(self, size):
        if size > self.limits.max_total_bytes:
            raise MultipartLimitError("multipart total byte limit exceeded")
