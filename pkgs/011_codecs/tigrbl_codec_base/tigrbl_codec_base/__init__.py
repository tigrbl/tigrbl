"""Link once. Each direction opens an independent transform."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True, slots=True)
class StreamCodec:
    encoder: Callable
    decoder: Callable
    input_type: str = "bytes"
    output_type: str = "bytes"
    preserves_boundaries: bool = False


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


def link_native(spec, name):
    """Exchange PyAV frames and packets, retaining timestamps across calls."""
    from fractions import Fraction
    import av

    fmt = spec.format
    video = hasattr(fmt, "width")

    def open_session(encode):
        backend = name
        if not encode and name == "av1" and "libdav1d" in av.codecs_available:
            backend = "libdav1d"
        if encode and name == "vorbis" and "libvorbis" in av.codecs_available:
            backend = "libvorbis"
        ctx = av.CodecContext.create(backend, "w" if encode else "r")
        if encode and backend == "vorbis":
            ctx.options = {"strict": "experimental"}
        if video:
            ctx.width, ctx.height = fmt.width, fmt.height
            if encode:
                ctx.pix_fmt = (
                    "yuvj420p"
                    if name == "mjpeg" and fmt.pixel_format == "yuv420p"
                    else fmt.pixel_format
                )
                ctx.time_base = Fraction(1, fmt.frame_rate)
                ctx.framerate = fmt.frame_rate
                ctx.gop_size = spec.keyframe_interval
                if spec.low_latency:
                    ctx.max_b_frames = 0
                    if spec.kind in ("vp8", "vp9"):
                        ctx.options = {"deadline": "realtime", "lag-in-frames": "0"}
                    elif spec.kind in ("h264", "h265"):
                        ctx.options = {"tune": "zerolatency"}
        else:
            ctx.sample_rate = fmt.sample_rate
            ctx.layout = "mono" if fmt.channels == 1 else "stereo"
            if encode:
                supported = [f.name for f in ctx.codec.audio_formats or ()]
                ctx.format = (
                    fmt.sample_format
                    if not supported or fmt.sample_format in supported
                    else supported[0]
                )
        if encode:
            ctx.bit_rate = spec.bitrate
        elif spec.extradata:
            ctx.extradata = spec.extradata
        ctx.open()
        fn = ctx.encode if encode else ctx.decode
        resampler = (
            av.AudioResampler(
                format=ctx.format, layout=ctx.layout, rate=ctx.sample_rate
            )
            if encode and not video
            else None
        )
        started = False

        def push(value):
            nonlocal started
            started = True
            if resampler:
                return tuple(
                    packet
                    for frame in resampler.resample(value)
                    for packet in fn(frame)
                )
            if encode:
                value = value.reformat(
                    width=fmt.width, height=fmt.height, format=ctx.pix_fmt
                )
            elif isinstance(value, bytes):
                value = av.Packet(value)
            return tuple(fn(value))

        def finish():
            if not started:
                return ()
            return (push(None) if resampler else ()) + tuple(fn(None))

        session = Transform(push, finish)
        session.extradata = bytes(ctx.extradata or b"")
        return session

    return StreamCodec(
        lambda: open_session(True),
        lambda: open_session(False),
        "video" if video else "audio",
        "packet",
        True,
    )
