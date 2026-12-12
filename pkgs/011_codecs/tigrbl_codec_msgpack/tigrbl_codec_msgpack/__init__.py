import msgpack


def reject_ext(code, data):
    raise ValueError(f"unknown MessagePack extension {code}")


def link(spec):
    return (
        lambda value: msgpack.packb(value, use_bin_type=spec.use_bin_type),
        lambda data: msgpack.unpackb(data, raw=False, ext_hook=reject_ext),
    )
