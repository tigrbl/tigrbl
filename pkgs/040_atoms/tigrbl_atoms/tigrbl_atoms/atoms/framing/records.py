"""Generic atom actions. Provider composition belongs to tigrbl_framing."""

from tigrbl_framing import RecordPlan as RecordPlan, RecordReader as RecordReader
from tigrbl_framing.composition import deframe as _deframe


def deframe(framer, data, *, final=False):
    return _deframe(framer, data, final=final)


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
