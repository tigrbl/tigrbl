"""Composable byte records. One reader per stream and direction."""

from collections.abc import Callable
from dataclasses import InitVar, dataclass, field

from tigrbl_codecs import Codec, link_codec
from tigrbl_core._spec.framing import RecordSpec, StructuredFraming
from tigrbl_framing_base import ByteFramer, FramingPlan
from .linker import link_application_framing, link_record_framing


@dataclass(frozen=True, slots=True)
class RecordPlan:
    spec: RecordSpec
    codec: Codec
    framing: FramingPlan = field(init=False)
    encode_body: Callable = field(init=False, repr=False, compare=False)
    decode_body: Callable = field(init=False, repr=False, compare=False)

    application: StructuredFraming | None = field(init=False, default=None, repr=False, compare=False)
    registry: InitVar[object] = None
    target: InitVar[str] = "python"

    on_decode_error: InitVar[Callable | None] = None

    def __post_init__(self, registry, target, on_decode_error):
        encode, decode = self.codec.encode, self.codec.decode
        if self.spec.application_frame is None:
            encode_body, decode_body = encode, decode
        else:
            envelope = link_application_framing(
                self.spec.application_frame, registry=registry, target=target
            )
            object.__setattr__(self, "application", envelope)
            caps = envelope.capabilities
            if (
                caps.representation != "value"
                or not caps.supports_encode
                or not caps.supports_decode
            ):
                raise ValueError("a record requires a bidirectional value envelope")
            if (
                caps.supported_codecs
                and self.spec.codec.kind not in caps.supported_codecs
            ):
                raise ValueError("unsupported serialization for application frame")
            prepare, validate = envelope.encode, envelope.decode

            def encode_body(value):
                return encode(prepare(value))

            def decode_body(data):
                return validate(decode(data))

        if on_decode_error is not None:
            # A complete body can fail independently of the next record.
            # Boundary errors still abort the reader.
            unpack = decode_body

            def decode_body(data):
                try:
                    return unpack(data)
                except (ValueError, TypeError, KeyError) as exc:
                    return on_decode_error(exc)

        object.__setattr__(self, "encode_body", encode_body)
        object.__setattr__(self, "decode_body", decode_body)
        object.__setattr__(
            self,
            "framing",
            link_record_framing(
                self.spec.record_framing,
                self.spec.max_record_bytes,
                registry=registry,
                target=target,
            ),
        )

    @classmethod
    def link(cls, spec, *, target="python", registry=None, on_decode_error=None):
        return cls(spec, link_codec(spec.codec, target=target), registry, target, on_decode_error)

    def new_framer(self):
        return self.framing.new_framer()

    def bind_message_reader(self):
        """Decode exactly one complete carrier message with provider limits."""
        reader = self.reader()
        read = getattr(reader.framer, "read_message", None)
        if read is None:

            def unpack(data):
                (value,) = reader.feed(data, final=True)
                return value

            return unpack
        decode = self.decode_body

        def receive(data):
            try:
                return decode(read(data))
            except Exception:
                reader.framer.abort()
                raise

        return receive

    def bind_writer(self):
        write = self.new_framer().frame
        encode = self.encode_body

        def send(value):
            return write(encode(value))

        return send

    def encode(self, value):
        return self.new_framer().frame(self.encode_body(value))

    def reader(self):
        return RecordReader(self, self.new_framer())


@dataclass(slots=True)
class RecordReader:
    plan: RecordPlan
    framer: ByteFramer

    def feed_bodies(self, data, *, final=False):
        """Retain exact wire bodies for consumers projecting decoded records."""
        try:
            return [
                (body, self.plan.decode_body(body))
                for body in deframe(self.framer, data, final=final)
            ]
        except Exception:
            self.framer.abort()
            raise

    def feed(self, data: bytes, *, final: bool = False):
        try:
            records = deframe(self.framer, data, final=final)
            return [self.plan.decode_body(b) for b in records]
        except Exception:
            self.framer.abort()
            raise


def deframe(framer, data, *, final=False):
    records = framer.feed(data)
    if final:
        records.extend(framer.finish())
    return records


def link_record(spec, *, target="python", registry=None):
    return RecordPlan.link(spec, target=target, registry=registry)
