"""Explicit transfer policy. Ordinary bytes and record operations stay buffered."""

from dataclasses import dataclass
from typing import Literal

from .engine_op_capabilities import EngineOpRequirement
from .serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class TransferSpec(SerdeMixin):
    mode: Literal["incremental", "buffered"] = "incremental"
    chunk_size: int = 65536
    max_buffer_bytes: int = 262144
    max_transfer_bytes: int | None = None

    def __post_init__(self):
        if self.mode not in ("buffered", "incremental"):
            raise ValueError("invalid transfer mode")
        for limit in (self.chunk_size, self.max_buffer_bytes, self.max_transfer_bytes):
            if limit is not None and (type(limit) is not int or limit <= 0):
                raise ValueError("expected a positive byte limit")
        if self.chunk_size > self.max_buffer_bytes:
            raise ValueError("chunk exceeds buffer budget")

    def requirement(self, target: str) -> EngineOpRequirement:
        action = {"upload": "write", "download": "read"}[target]
        if self.mode == "buffered":
            return EngineOpRequirement("blob." + action, "1.0.0")
        guarantees = (
            ("bounded_memory", "abortable")
            if target == "upload"
            else ("bounded_memory",)
        )
        return EngineOpRequirement(f"blob.{action}_stream", "1.0.0", guarantees)
