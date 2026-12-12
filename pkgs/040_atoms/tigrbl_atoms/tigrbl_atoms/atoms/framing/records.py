"""Composable byte records. One reader per stream and direction."""

from dataclasses import dataclass, field

from tigrbl_codecs import Codec, link_codec
from tigrbl_core._spec.framing import RecordSpec
from tigrbl_framing import ByteFramer, FramingPlan, link_byte_framing


@dataclass(frozen=True, slots=True)
class RecordPlan:
    spec: RecordSpec
    codec: Codec
    framing: FramingPlan = field(init=False)

    def __post_init__(self):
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

    def encode(self, value):
        return frame(self.new_framer(), serialize(self.codec, value))

    def reader(self):
        return RecordReader(self, self.new_framer())


@dataclass(slots=True)
class RecordReader:
    plan: RecordPlan
    framer: ByteFramer

    def feed(self, data: bytes, *, final: bool = False):
        try:
            records = deframe(self.framer, data, final=final)
            return [deserialize(self.plan.codec, b) for b in records]
        except Exception:
            self.framer.abort()
            raise


def deframe(framer, data, *, final=False):
    records = framer.feed(data)
    if final:
        records.extend(framer.finish())
    return records


def deserialize(codec, data):
    return codec.decode(data)


def serialize(codec, value):
    return codec.encode(value)


def frame(framer, data):
    return framer.frame(data)


for action, name in (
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
