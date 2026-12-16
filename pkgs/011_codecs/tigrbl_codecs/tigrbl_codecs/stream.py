"""Link once. Each direction opens an independent transform."""

from dataclasses import dataclass
from typing import Callable
import codecs


@dataclass(frozen=True, slots=True)
class StreamCodec:
    encoder: Callable
    decoder: Callable


class Transform:
    def __init__(self, push, finish=tuple, flush=tuple):
        self.push, self._finish, self._flush = push, finish, flush
        self.closed = False

    def _call(self, fn, *args):
        if self.closed:
            raise ValueError("transform closed")
        try:
            return fn(*args)
        except Exception:
            self.abort()
            raise

    def feed(self, value):
        return self._call(self.push, value)

    def flush(self):
        return self._call(self._flush)

    def finish(self):
        result = self._call(self._finish)
        self.abort()
        return result

    def abort(self):
        self.closed = True
        self.push = self._finish = self._flush = None


def _nonempty(value):
    return (value,) if value else ()


def _incremental(factory, method, empty):
    step = getattr(factory(), method)
    return Transform(
        lambda value: _nonempty(step(value)), lambda: _nonempty(step(empty, final=True))
    )


def _zstd(spec):
    try:
        import zstandard as zstd
    except ImportError as exc:
        raise ValueError("install tigrbl-codecs[zstd]") from exc
    limit = spec.block_bytes

    def encoder():
        pending = bytearray()
        compress = zstd.ZstdCompressor().compress

        def flush():
            if not pending:
                return ()
            result = compress(bytes(pending))
            pending.clear()
            return (result,)

        def push(data):
            view = memoryview(data)
            out = []
            while view:
                n = min(len(view), limit - len(pending))
                pending.extend(view[:n])
                view = view[n:]
                if len(pending) == limit:
                    out.extend(flush())
            return tuple(out)

        return Transform(push, flush, flush)

    def decoder():
        decompress = zstd.ZstdDecompressor().decompress

        def push(frame):
            if not 0 <= zstd.frame_content_size(frame) <= limit:
                raise ValueError("invalid Zstandard frame size")
            return (decompress(frame, max_output_size=limit, allow_extra_data=False),)

        return Transform(push)

    return StreamCodec(encoder, decoder)


def link_stream_codec(spec, *, target="python", providers=None):
    from . import link_codec

    if providers and spec.kind in providers:
        return providers[spec.kind](spec, target=target)
    if target != "python":
        raise ValueError("unsupported stream target")
    if spec.kind == "text":
        enc = codecs.getincrementalencoder(spec.encoding)
        dec = codecs.getincrementaldecoder(spec.encoding)
        return StreamCodec(
            lambda: _incremental(enc, "encode", ""),
            lambda: _incremental(dec, "decode", b""),
        )
    if spec.kind == "zstd":
        return _zstd(spec)
    codec = link_codec(spec, target=target)
    return StreamCodec(
        lambda: Transform(lambda v: (codec.encode(v),)),
        lambda: Transform(lambda b: (codec.decode(b),)),
    )
