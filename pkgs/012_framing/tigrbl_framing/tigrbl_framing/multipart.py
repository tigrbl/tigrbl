from __future__ import annotations

from collections.abc import Iterable, Mapping
from email import policy
from email.parser import BytesParser
from typing import Any

from tigrbl_codecs.legacy import _BYTES_TYPES, _as_bytes

_MULTIPART_BOUNDARY_CHARS = set(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'()+_,-./:=?"
)


def _multipart_boundary(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("invalid multipart/form-data framing boundary")
    if len(value) > 70 or any(ch not in _MULTIPART_BOUNDARY_CHARS for ch in value):
        raise ValueError("invalid multipart/form-data framing boundary")
    return value


def _multipart_body_and_content_type(payload: Any) -> tuple[bytes, str]:
    if isinstance(payload, Mapping):
        body = payload.get("body")
        content_type = payload.get("content_type") or payload.get("content-type")
        if not isinstance(content_type, str):
            boundary = payload.get("boundary")
            if isinstance(boundary, str):
                content_type = f"multipart/form-data; boundary={boundary}"
        if not isinstance(content_type, str):
            raise ValueError("invalid multipart/form-data framing content type")
        return _as_bytes(body, "multipart/form-data"), content_type
    raise ValueError("invalid multipart/form-data framing payload")


def _content_disposition_params(value: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for item in value.split(";")[1:]:
        if "=" not in item:
            continue
        key, raw = item.split("=", 1)
        params[key.strip().lower()] = raw.strip().strip('"')
    return params


def _decode_multipart_form_data(payload: Any) -> dict[str, Any]:
    body, content_type = _multipart_body_and_content_type(payload)
    header = (f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n").encode(
        "utf-8"
    )
    try:
        message = BytesParser(policy=policy.default).parsebytes(header + body)
    except Exception as exc:
        raise ValueError("invalid multipart/form-data framing payload") from exc
    if not message.is_multipart():
        raise ValueError("invalid multipart/form-data framing payload")
    boundary = message.get_boundary()
    if boundary is None:
        raise ValueError("invalid multipart/form-data framing boundary")
    parts: list[dict[str, Any]] = []
    for part in message.iter_parts():
        content = part.get_payload(decode=True)
        if content is None:
            raise ValueError("invalid multipart/form-data framing part")
        headers = {key.lower(): value for key, value in part.items()}
        disposition = headers.get("content-disposition", "")
        params = _content_disposition_params(disposition)
        row: dict[str, Any] = {
            "headers": headers,
            "name": params.get("name"),
            "filename": params.get("filename"),
            "content": content,
        }
        parts.append(row)
    return {"boundary": boundary, "parts": parts}


def _encode_multipart_form_data(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("invalid multipart/form-data framing payload")
    boundary = _multipart_boundary(payload.get("boundary"))
    raw_parts = payload.get("parts")
    if not isinstance(raw_parts, Iterable) or isinstance(
        raw_parts, (str, *_BYTES_TYPES)
    ):
        raise ValueError("invalid multipart/form-data framing parts")
    chunks: list[bytes] = []
    count = 0
    for raw_part in raw_parts:
        if not isinstance(raw_part, Mapping):
            raise ValueError("invalid multipart/form-data framing part")
        name = raw_part.get("name")
        filename = raw_part.get("filename")
        content = raw_part.get("content", b"")
        headers = {
            str(key).lower(): str(value)
            for key, value in dict(raw_part.get("headers") or {}).items()
        }
        if not isinstance(name, str) or not name:
            raise ValueError("invalid multipart/form-data framing part name")
        disposition = f'form-data; name="{name}"'
        if filename is not None:
            if not isinstance(filename, str) or not filename:
                raise ValueError("invalid multipart/form-data framing filename")
            disposition += f'; filename="{filename}"'
        headers["content-disposition"] = disposition
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        for key, value in headers.items():
            chunks.append(f"{key}: {value}\r\n".encode("utf-8"))
        chunks.append(b"\r\n")
        chunks.append(
            content.encode("utf-8")
            if isinstance(content, str)
            else _as_bytes(content, "multipart/form-data")
        )
        chunks.append(b"\r\n")
        count += 1
    if count == 0:
        raise ValueError("invalid multipart/form-data framing parts")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return {
        "body": b"".join(chunks),
        "content_type": f"multipart/form-data; boundary={boundary}",
    }
