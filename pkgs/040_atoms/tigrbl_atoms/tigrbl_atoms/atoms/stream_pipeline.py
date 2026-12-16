"""Compile reusable factories. Only live readers and writers own transform state."""

from dataclasses import dataclass
from typing import Callable

from tigrbl_buffering import BoundedFIFO, RingBuffer
from tigrbl_codecs import link_stream_codec
from tigrbl_containers import link_container


def link_buffer(spec):
    if spec is None:
        return lambda: None
    if spec.kind == "fifo":
        return lambda: BoundedFIFO(spec.max_records, spec.max_bytes)
    return lambda: RingBuffer(spec.max_records, spec.max_bytes, spec.max_age_ms)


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
    if record.spec.codec.kind != "bytes" or record.spec.application_frame is not None:
        raise ValueError(
            "stream pipelines require a byte record without a value envelope"
        )
    encoders, decoders = [], []
    if spec.codec:
        codec = link_stream_codec(spec.codec, target=target, providers=providers)
        encoders.append(codec.encoder)
        decoders.append(codec.decoder)
    if spec.container:
        factory = link_container(spec.container)
        encoders.append(lambda: factory(True))
        decoders.insert(0, lambda: factory(False))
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
                        record, size=len(record), checkpoint=not self.chain.steps
                    )
            elif isinstance(self.buffer, BoundedFIFO):
                # A coalesced carrier read may span many queue capacities.
                # Drain complete batches before accepting the next record.
                values = []
                for record in records:
                    try:
                        self.buffer.append(record, size=len(record))
                    except BlockingIOError:
                        values.extend(self._drain_batch())
                        self.buffer.append(record, size=len(record))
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
