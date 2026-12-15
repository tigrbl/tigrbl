"""Single-owner transfer input. Only an explicit end can authorize a commit."""

from .bound_stream import BoundStream


class ByteStream(BoundStream):
    capabilities = frozenset(("receive", "cancel"))

    def __init__(self, policy):
        self.policy = policy
        self.bytes_received = 0
        self.finished = False
        self.cancelled = False

    def account(self, chunk):
        if not isinstance(chunk, bytes) or len(chunk) > self.policy.max_buffer_bytes:
            raise ValueError("invalid transfer chunk")
        self.bytes_received += len(chunk)
        limit = self.policy.max_transfer_bytes
        if limit is not None and self.bytes_received > limit:
            raise ValueError("upload exceeds transfer limit")
        return chunk

    async def cancel(self):
        self.cancelled = True
