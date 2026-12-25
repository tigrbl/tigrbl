"""Compile reusable factories. Only live readers and writers own transform state."""

from dataclasses import dataclass
from typing import Callable

from tigrbl_buffering import BoundedFIFO, RingBuffer, link_buffer
from tigrbl_codecs import link_stream_codec
from tigrbl_containers import link_container


from tigrbl_core._spec import ContainerSpec
from functools import partial


def link_stage(stage, *, target="python", providers=None):
    if isinstance(stage, ContainerSpec):
        factory = link_container(stage)
        source = (
            "packet"
            if stage.tracks and stage.kind != "wav"
            else "table"
            if stage.kind == "parquet"
            else "bytes"
        )
        return partial(factory, True), partial(factory, False), source, "bytes"
    codec = link_stream_codec(stage, target=target, providers=providers)
    return codec.encoder, codec.decoder, codec.input_type, codec.output_type


@dataclass(frozen=True, slots=True)
class PipelinePlan:
    record: object
    encoders: tuple[Callable, ...]
    decoders: tuple[Callable, ...]
    new_buffer: Callable

    def reader(self):
        return PipelineReader(self)

    def writer(self):
        return PipelineWriter(self)


def link_pipeline(record, spec, *, target="python", providers=None):
    if record.spec.codec.kind != "bytes":
        raise ValueError("stream pipelines require a byte record")
    if record.spec.application_frame is not None and spec.ordered:
        raise ValueError("value envelopes require a pass-through pipeline")
    encoders, decoders = [], []
    previous = None
    for stage in spec.ordered:
        encoder, decoder, source, output = link_stage(
            stage, target=target, providers=providers
        )
        if previous and previous != source:
            raise ValueError(f"incompatible stages: {previous} to {source}")
        encoders.append(encoder)
        decoders.insert(0, decoder)
        previous = output
    if previous and previous != "bytes":
        raise ValueError("byte records require a final byte stage")
    return PipelinePlan(
        record, tuple(encoders), tuple(decoders), link_buffer(spec.buffer)
    )


class Chain:
    def __init__(self, factories):
        self.closed = False
        self.steps = []
        try:
            for factory in factories:
                self.steps.append(factory())
        except Exception:
            self.abort()
            raise

    def run(self, values, action=None):
        if self.closed:
            raise ValueError("pipeline closed")
        try:
            for step in self.steps:
                output = [part for value in values for part in step.feed(value)]
                if action:
                    output.extend(getattr(step, action)())
                values = output
            if action == "finish":
                self.closed = True
                self.steps.clear()
            return values
        except Exception:
            self.abort()
            raise

    def abort(self):
        self.closed = True
        while self.steps:
            self.steps.pop().abort()


class PipelineReader:
    def __init__(self, plan):
        self.plan = plan.record
        self.reader = self.plan.reader()
        self.framer = self.reader.framer
        self.chain = Chain(plan.decoders)
        self.buffer = plan.new_buffer()

    def feed(self, data, *, final=False):
        try:
            records = self.reader.feed(data, final=final)
            if isinstance(self.buffer, RingBuffer):
                for record in records:
                    self.buffer.append(
                        record,
                        size=len(self.plan.encode_body(record)),
                        checkpoint=getattr(record, "keyframe", not self.chain.steps),
                        initialization=getattr(record, "initialization", False),
                    )
            elif isinstance(self.buffer, BoundedFIFO):
                # A coalesced carrier read may span many queue capacities.
                # Drain complete batches before accepting the next record.
                values = []
                for record in records:
                    try:
                        self.buffer.append(
                            record, size=len(self.plan.encode_body(record))
                        )
                    except BlockingIOError:
                        values.extend(self._drain_batch())
                        self.buffer.append(
                            record, size=len(self.plan.encode_body(record))
                        )
                values.extend(self._drain_batch("finish" if final else None))
                return values
            return self.chain.run(records, "finish" if final else None)
        except Exception:
            self.abort()
            raise

    def _drain_batch(self, action=None):
        return self.chain.run(
            [self.buffer.popleft() for _ in range(len(self.buffer.items))], action
        )

    def abort(self):
        self.chain.abort()
        self.framer.abort()


class PipelineWriter:
    def __init__(self, plan):
        self.plan = plan.record
        self.framer = self.plan.new_framer()
        self.chain = Chain(plan.encoders)

    def write(self, values, action=None):
        try:
            return b"".join(
                self.framer.frame(self.plan.encode_body(v))
                for v in self.chain.run(values, action)
            )
        except Exception:
            self.abort()
            raise

    def abort(self):
        self.chain.abort()
        self.framer.abort()
