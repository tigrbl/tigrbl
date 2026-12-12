from io import BytesIO

import cbor2


def link(spec):
    def decode(data):
        stream = BytesIO(data)
        result = cbor2.load(stream, allow_duplicate_keys=False, max_depth=64)
        if stream.read(1):
            raise ValueError("trailing CBOR data")
        return result

    return lambda value: cbor2.dumps(value, canonical=spec.canonical), decode
