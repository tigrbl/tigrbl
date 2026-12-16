"""Bounded, in-memory container sessions."""

from dataclasses import dataclass
from io import BytesIO


@dataclass(frozen=True, slots=True)
class ContainerCapabilities:
    kind: str
    mux: bool = False
    demux: bool = False
    incremental: bool = False


class LimitedIO(BytesIO):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def write(self, data):
        if self.tell() + len(data) > self.limit:
            raise ValueError("container size limit exceeded")
        return super().write(data)


class FileSession:
    def __init__(self, spec, encode):
        self.spec, self.encode = spec, encode
        self.data = LimitedIO(spec.max_bytes)

    def feed(self, value):
        if self.encode:
            self.add(value)
        else:
            self.data.write(value)
        return ()

    def flush(self):
        return ()

    def finish(self):
        try:
            if self.encode:
                self.seal()
                return (self.data.getvalue(),)
            self.data.seek(0)
            return tuple(self.read())
        finally:
            self.abort()

    def abort(self):
        self.data.close()


def link_native(spec):
    import av

    ids = [t.track_id for t in spec.tracks]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("unique media tracks required")

    class MuxSession(FileSession):
        archive = None

        def __init__(self, encode):
            super().__init__(spec, encode)
            if encode:
                options = (
                    {"movflags": "frag_keyframe+empty_moov"}
                    if getattr(spec, "fragmented", False)
                    else {}
                )
                self.archive = av.open(
                    self.data, "w", format=spec.kind, options=options
                )
                self.streams = {}
                for track in spec.tracks:
                    fmt = track.format
                    video = hasattr(fmt, "width")
                    name = track.codec.kind
                    name = {"h265": "hevc"}.get(name, name)
                    stream = self.archive.add_stream(
                        name, rate=fmt.frame_rate if video else fmt.sample_rate
                    )
                    if video:
                        (
                            stream.codec_context.width,
                            stream.codec_context.height,
                            stream.codec_context.pix_fmt,
                        ) = (
                            fmt.width,
                            fmt.height,
                            fmt.pixel_format,
                        )
                    else:
                        stream.codec_context.layout = (
                            "mono" if fmt.channels == 1 else "stereo"
                        )
                    if getattr(track.codec, "extradata", None):
                        stream.codec_context.extradata = track.codec.extradata
                    self.streams[track.track_id] = stream

        def add(self, value):
            key, packet = (
                (ids[0], value)
                if len(ids) == 1 and not isinstance(value, tuple)
                else value
            )
            packet.stream = self.streams[key]
            self.archive.mux(packet)

        def seal(self):
            archive, self.archive = self.archive, None
            archive.close()

        def read(self):
            with av.open(
                self.data, "r", format=spec.kind, options={"protocol_whitelist": "pipe"}
            ) as archive:
                if len(archive.streams) != len(ids):
                    raise ValueError("unexpected track count")
                for track, stream in zip(spec.tracks, archive.streams, strict=True):
                    expected = {"h265": "hevc"}.get(track.codec.kind, track.codec.kind)
                    if stream.codec_context.codec.id != av.Codec(expected, "r").id:
                        raise ValueError("unexpected track codec")
                remaining = spec.max_bytes
                for packet in archive.demux():
                    if packet.size:
                        remaining -= packet.size
                        if remaining < 0:
                            raise ValueError("demux budget exceeded")
                        yield (
                            packet
                            if len(ids) == 1
                            else (ids[packet.stream.index], packet)
                        )

        def abort(self):
            try:
                if self.archive:
                    self.seal()
            finally:
                super().abort()

    return MuxSession
