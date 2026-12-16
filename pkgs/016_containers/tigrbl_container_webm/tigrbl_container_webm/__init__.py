"""Bounded webm provider."""

from tigrbl_container_base import ContainerCapabilities, link_native

KIND = "webm"
CAPABILITIES = ContainerCapabilities(KIND, True, True, True)
WEBM_CLUSTER = bytes.fromhex("1f43b675")
WEBM_HEADER = bytes.fromhex("1a45dfa3")


def webm_checkpoint(payload: bytes, *, keyframe: bool) -> bool:
    """The producer identifies the first independently decodable block."""
    return keyframe and payload.startswith(WEBM_CLUSTER)


class WebMParts:
    """Relay pre-muxed WebM parts without transcoding or reassembling a file."""

    def __init__(self, limit):
        self.limit = limit
        self.started = False

    def feed(self, data):
        if not data or len(data) > self.limit:
            raise ValueError("invalid WebM part size")
        if not self.started and not data.startswith(WEBM_HEADER):
            raise ValueError("missing WebM initialization")
        self.started = True
        return (data,)

    def finish(self):
        return ()

    def flush(self):
        return ()

    def abort(self):
        self.started = False


def link(spec):
    if not spec.tracks:
        return lambda encode: WebMParts(spec.max_bytes)
    return link_native(spec)
