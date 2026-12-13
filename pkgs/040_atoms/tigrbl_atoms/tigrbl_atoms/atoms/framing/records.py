"""Composable byte records. One reader per stream and direction."""

from collections.abc import Callable
from dataclasses import dataclass, field

from tigrbl_codecs import Codec, link_codec
from tigrbl_core._spec.framing import RecordSpec
from tigrbl_framing import ByteFramer, FramingPlan, link_framing, link_byte_framing


@dataclass(frozen=True, slots=True)
class RecordPlan:
    spec: RecordSpec
    codec: Codec
    framing: FramingPlan = field(init=False)

    encode_body: Callable = field(init=False, repr=False, compare=False)
    decode_body: Callable = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        encode, decode = self.codec.encode, self.codec.decode
        if self.spec.application_frame is None:
            encode_body, decode_body = encode, decode
        else:
            envelope = link_framing(self.spec.application_frame)
            prepare, validate = envelope.encode, envelope.decode

            def encode_body(value):
                return encode(encode_envelope(prepare, value))

            def decode_body(data):
                return decode_envelope(validate, decode(data))

        object.__setattr__(self, "encode_body", encode_body)
        object.__setattr__(self, "decode_body", decode_body)
        object.__setattr__(
            self,
            "framing",
            link_byte_framing(self.spec.framing, self.spec.max_record_bytes),
        )

    @classmethod
    def link(cls, spec, *, target="python"):
        return cls(spec, link_codec(spec.codec, target=target))

    def new_framer(self):
        return self.framing.new_framer()

    def bind_writer(self):
        write = self.new_framer().frame
        encode = self.encode_body

        def send(value):
            return write(encode(value))

        return send

    def encode(self, value):
        return frame(self.new_framer(), self.encode_body(value))

    def reader(self):
        return RecordReader(self, self.new_framer())


@dataclass(slots=True)
class RecordReader:
    plan: RecordPlan
    framer: ByteFramer

    def feed_bodies(self, data, *, final=False):
        """Retain exact wire bodies for consumers projecting decoded records."""
        try:
            return [
                (body, self.plan.decode_body(body))
                for body in deframe(self.framer, data, final=final)
            ]
        except Exception:
            self.framer.abort()
            raise

    def feed(self, data: bytes, *, final: bool = False):
        try:
            records = deframe(self.framer, data, final=final)
            return [self.plan.decode_body(b) for b in records]
        except Exception:
            self.framer.abort()
            raise


def deframe(framer, data, *, final=False):
    records = framer.feed(data)
    if final:
        records.extend(framer.finish())
    return records


def decode_envelope(validate, value):
    return validate(value)


def encode_envelope(prepare, value):
    return prepare(value)


def deserialize(codec, data):
    return codec.decode(data)


def serialize(codec, value):
    return codec.encode(value)


def frame(framer, data):
    return framer.frame(data)


for action, name in (
    (decode_envelope, "protocol.decode"),
    (encode_envelope, "protocol.encode"),
    (deframe, "framing.decode"),
    (deserialize, "serialization.decode"),
    (serialize, "serialization.encode"),
    (frame, "framing.encode"),
):
    action.__tigrbl_atom_name__ = name
    action.__tigrbl_label = "atom:" + name


async def decode(ctx):
    state = ctx["temp"]["record"]
    state["decoded"] = state["reader"].feed(
        state["payload"], final=state.get("final", False)
    )
    return state["decoded"]


async def encode(ctx):
    state = ctx["temp"]["record"]
    state["outbound"] = state["plan"].encode(state["response"])
    return state["outbound"]


for fn in (encode, decode):
    fn.__tigrbl_atom_name__ = "framing." + fn.__name__
    fn.__tigrbl_label = "atom:" + fn.__tigrbl_atom_name__
