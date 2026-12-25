from tigrbl_codec_base import Transform, StreamCodec

KIND = "zstd"


def link_stream(spec):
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
