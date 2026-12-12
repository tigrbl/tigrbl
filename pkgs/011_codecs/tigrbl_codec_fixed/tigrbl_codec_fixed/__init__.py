"""Portable fixed-width binary fields, without platform-specific alignment."""

from struct import Struct


def link(spec):
    layout = Struct(spec.format)
    names = tuple(f.name for f in spec.fields)

    def encode(value):
        if value.keys() != set(names):
            raise ValueError("unexpected fixed layout fields")
        return layout.pack(*(value[n] for n in names))

    def decode(data):
        if len(data) != layout.size:
            raise ValueError("wrong fixed layout width")
        return dict(zip(names, layout.unpack(data), strict=True))

    return encode, decode
