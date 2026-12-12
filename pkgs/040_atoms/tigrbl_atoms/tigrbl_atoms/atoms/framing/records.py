"""Composable byte records. One reader per stream and direction."""

from dataclasses import dataclass

from tigrbl_codecs import Codec, link_codec
from tigrbl_core._spec.framing import RecordSpec
from tigrbl_framing import Framer


@dataclass(frozen=True, slots=True)
class RecordPlan:
    spec: RecordSpec
    codec: Codec

    @classmethod
    def link(cls, spec, *, target="python"):
        plan = cls(spec, link_codec(spec.codec, target=target))
        plan.new_framer()
        return plan

    def new_framer(self):
        return Framer(self.spec.framing, self.spec.max_record_bytes)

    def encode(self, value):
        return self.new_framer().frame(self.codec.encode(value))

    def reader(self):
        return RecordReader(self, self.new_framer())


@dataclass(slots=True)
class RecordReader:
    plan: RecordPlan
    framer: Framer

    def feed(self, data: bytes, *, final: bool = False):
        try:
            records = self.framer.feed(data)
            if final:
                self.framer.finish()
            return [self.plan.codec.decode(b) for b in records]
        except Exception:
            self.framer.abort()
            raise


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
