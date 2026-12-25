"""Portable graph nodes, retention policies and pipeline declarations."""

from dataclasses import dataclass
from ..serde import SerdeMixin
from ..serialization import CodecSpec
from .policies import ContainerSpec, BufferSpec


@dataclass(frozen=True, slots=True)
class FragmentationSpec(SerdeMixin):
    max_payload: int = 1200
    max_bytes: int = 3 * 1024 * 1024
    max_pending: int = 16
    timeout_ms: int = 1000

    def __post_init__(self):
        if (
            self.max_payload <= 16
            or min(self.max_bytes, self.max_pending, self.timeout_ms) <= 0
        ):
            raise ValueError("invalid fragmentation limits")


@dataclass(frozen=True, slots=True)
class StreamStageSpec(SerdeMixin):
    name: str
    transform: CodecSpec | ContainerSpec | BufferSpec | FragmentationSpec
    inputs: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.name or len(set(self.inputs)) != len(self.inputs):
            raise ValueError("invalid stream stage")
        if not isinstance(
            self.transform, (CodecSpec, ContainerSpec, BufferSpec, FragmentationSpec)
        ):
            raise TypeError("unsupported transform")


@dataclass(frozen=True, slots=True)
class StreamGraphSpec(SerdeMixin):
    stages: tuple[StreamStageSpec, ...]
    outputs: tuple[str, ...]

    def __post_init__(self):
        names = {s.name for s in self.stages}
        if (
            len(names) != len(self.stages)
            or not self.outputs
            or not set(self.outputs) <= names
            or len(set(self.outputs)) != len(self.outputs)
        ):
            raise ValueError("invalid graph names or outputs")
        if any(not set(s.inputs) <= names for s in self.stages):
            raise ValueError("unknown graph input")


@dataclass(frozen=True, slots=True)
class StreamPipelineSpec(SerdeMixin):
    codec: CodecSpec | None = None
    container: ContainerSpec | None = None
    buffer: BufferSpec | None = None
    stages: tuple[CodecSpec | ContainerSpec, ...] = ()

    def __post_init__(self):
        if self.stages and (self.codec or self.container):
            raise ValueError("supply stages or codec/container")
        if not (self.stages or self.codec or self.container or self.buffer):
            raise ValueError("empty stream pipeline")
        if any(not isinstance(s, (CodecSpec, ContainerSpec)) for s in self.stages):
            raise TypeError("pipeline stages require codecs or containers")

    @property
    def ordered(self):
        return self.stages or tuple(
            s for s in (self.codec, self.container) if s is not None
        )
