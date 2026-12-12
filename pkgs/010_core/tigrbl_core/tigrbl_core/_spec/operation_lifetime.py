"""Invocation boundaries, independent of stream direction and framing."""

from enum import Enum


class OperationLifetime(str, Enum):
    REQUEST = "request"
    SESSION = "session"
    STREAM = "stream"
    RECORD = "record"
    DATAGRAM = "datagram"
