"""Whole-body MIME encoding for the linked multipart declarations."""

import base64
import quopri
from collections.abc import Iterable, Mapping
import re
from secrets import token_hex

from tigrbl_codec_bytes import _as_bytes
from tigrbl_core._spec.framing import MultipartFramingSpec
from .layout import Budget, MultipartLimitError, Layout, checked_text, media


def _quoted(value):
    return checked_text(value).replace("\\", "\\\\").replace('"', '\\"')


def _headers(part):
    headers = {}
    for name, value in (part.get("headers") or {}).items():
        if not re.fullmatch(r"[!#$%&'*+.^_~|0-9A-Za-z-]+", name):
            raise ValueError("invalid multipart/form-data framing header")
        headers[name.lower()] = checked_text(str(value))
    return headers


def encode(layout, payload, parent=None):
    if not isinstance(payload, Mapping):
        raise ValueError("invalid multipart/form-data framing payload")
    requested = payload.get("boundary")
    content_type = payload.get("content_type") or payload.get("content-type")
    if requested is None and content_type is None and layout.spec.boundary is None:
        requested = token_hex(20)
    boundary = layout.boundary(requested, content_type)
    budget = Budget(layout, boundary, parent)
    parts = payload.get("parts")
    if not isinstance(parts, Iterable) or isinstance(
        parts, (str, bytes, bytearray, memoryview, Mapping)
    ):
        raise ValueError("invalid multipart/form-data framing parts")
    token = boundary.encode("ascii")
    marker = b"--" + token
    form = layout.spec.media_type == "multipart/form-data"
    body = bytearray()
    for part in parts:
        if not isinstance(part, Mapping):
            raise ValueError("invalid multipart/form-data framing part")
        name, filename = part.get("name"), part.get("filename")
        if form or name is not None:
            checked_text(name)
        rule = layout.rules.get(name)
        limit = budget.begin_part(rule)
        headers = _headers(part)
        if form or name is not None or filename is not None:
            disposition = "form-data" if form else "attachment"
            if name is not None:
                disposition += f'; name="{_quoted(name)}"'
            if filename is not None:
                disposition += f'; filename="{_quoted(filename)}"'
            headers["content-disposition"] = disposition
        transfer = headers.get("content-transfer-encoding", "binary").lower()
        nested = rule.nested if rule else None
        if "parts" in part:
            if transfer not in ("binary", "7bit", "8bit"):
                raise ValueError("unsupported nested multipart transfer encoding")
            if "content" in part or (rule and not nested):
                raise ValueError("multipart part shape mismatch")
            declared = headers.get("content-type")
            if not nested:
                kind = media(declared)[0] if declared else "multipart/mixed"
                nested = Layout.compile(MultipartFramingSpec(media_type=kind))
            child = encode(
                nested,
                {
                    "parts": part["parts"],
                    "boundary": part.get("boundary"),
                    "content_type": declared,
                },
                budget,
            )
            data = child["body"]
            headers["content-type"] = child["content_type"]
        else:
            if nested:
                raise ValueError("expected nested multipart parts")
            if rule and rule.spec.content_type:
                headers.setdefault("content-type", rule.spec.content_type)
            if "content-type" in headers:
                kind = media(headers["content-type"])[0]
                if kind.startswith("multipart/") or (
                    rule
                    and rule.spec.content_type
                    and kind != rule.spec.content_type.lower()
                ):
                    raise ValueError("multipart part media type mismatch")
            data = part.get("content", b"")
            if rule and rule.codec:
                data = rule.codec.encode(data)
            elif isinstance(data, str):
                data = data.encode("utf-8")
            else:
                data = _as_bytes(data, "multipart/form-data")
            if transfer == "base64":
                data = base64.b64encode(data)
            elif transfer == "quoted-printable":
                data = quopri.encodestring(data)
        if len(data) > limit:
            raise MultipartLimitError("multipart part byte limit exceeded")
        if re.search(rb"\r\n" + re.escape(marker) + rb"(?:--)?[ \t]*(?:\r\n|$)", data):
            raise ValueError("multipart boundary collision")
        block = b"\r\n".join(
            f"{key}: {value}".encode("utf-8") for key, value in headers.items()
        )
        if len(block) > budget.header_limit:
            raise MultipartLimitError("multipart header byte limit exceeded")
        prefix = marker + b"\r\n" + (block + b"\r\n" if block else b"") + b"\r\n"
        budget.check_total(len(body) + len(prefix) + len(data) + 2)
        body.extend(prefix)
        body.extend(data)
        body.extend(b"\r\n")
    if not body:
        raise ValueError("invalid multipart/form-data framing parts")
    body.extend(marker + b"--\r\n")
    budget.check_total(len(body))
    parameter = (
        boundary if re.fullmatch(r"[a-zA-Z0-9'+_.-]+", boundary) else f'"{boundary}"'
    )
    return {
        "body": bytes(body),
        "content_type": f"{layout.spec.media_type}; boundary={parameter}",
    }
