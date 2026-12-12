from __future__ import annotations

import json as json_module
import base64
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from types import SimpleNamespace
from typing import Any
from collections.abc import Iterable, Mapping
from urllib.parse import parse_qs

from tigrbl_framing import decode_form

from tigrbl_core._spec.request_spec import RequestSpec


from tigrbl_typing.request import AwaitableValue, URL


class _HeadersView(Mapping[str, str]):
    __slots__ = ("_raw", "_cache")

    def __init__(self, raw_headers: Iterable[tuple[object, object]] | None) -> None:
        self._raw = tuple(
            (bytes(key).lower(), bytes(value))
            for key, value in (raw_headers or ())
            if isinstance(key, (bytes, bytearray))
            and isinstance(value, (bytes, bytearray))
        )
        self._cache: dict[str, str] | None = None

    def _ensure_cache(self) -> dict[str, str]:
        cache = self._cache
        if cache is None:
            cache = {
                key.decode("latin-1"): value.decode("latin-1")
                for key, value in self._raw
            }
            self._cache = cache
        return cache

    def __getitem__(self, key: str) -> str:
        lowered = str(key).lower().encode("latin-1")
        for raw_key, raw_value in reversed(self._raw):
            if raw_key == lowered:
                return raw_value.decode("latin-1")
        raise KeyError(key)

    def __iter__(self):
        return iter(self._ensure_cache())

    def __len__(self) -> int:
        return len(self._ensure_cache())

    def get(self, key: str, default: Any = None) -> Any:
        lowered = str(key).lower().encode("latin-1")
        for raw_key, raw_value in reversed(self._raw):
            if raw_key == lowered:
                return raw_value.decode("latin-1")
        return default


class _QueryView(Mapping[str, list[str]]):
    __slots__ = ("_raw", "_cache")

    def __init__(self, raw_query: bytes | str | None) -> None:
        self._raw = raw_query or b""
        self._cache: dict[str, list[str]] | None = None

    def _ensure_cache(self) -> dict[str, list[str]]:
        cache = self._cache
        if cache is None:
            raw = self._raw
            if isinstance(raw, bytes):
                cache = parse_qs(raw.decode("latin-1"), keep_blank_values=True)
            elif isinstance(raw, str):
                cache = parse_qs(raw, keep_blank_values=True)
            else:
                cache = {}
            self._cache = cache
        return cache

    def __getitem__(self, key: str) -> list[str]:
        return self._ensure_cache()[key]

    def __iter__(self):
        return iter(self._ensure_cache())

    def __len__(self) -> int:
        return len(self._ensure_cache())

    def get(self, key: str, default: Any = None) -> Any:
        return self._ensure_cache().get(key, default)


@dataclass(frozen=True)
class UploadedFile:
    filename: str
    content_type: str | None
    body: bytes

    @property
    def size(self) -> int:
        return len(self.body)

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


@dataclass(init=False)
class Request(RequestSpec):
    method: str
    path: str
    headers: Mapping[str, str] | Iterable[tuple[str, str]]
    query: dict[str, list[str]]
    path_params: dict[str, str]
    body: bytes
    script_name: str = ""
    app: Any | None = None
    state: SimpleNamespace = field(default_factory=SimpleNamespace)
    scope: dict[str, Any] = field(default_factory=dict)
    _json_cache: Any = field(default=None, init=False, repr=False)
    _json_loaded: bool = field(default=False, init=False, repr=False)
    _form_cache: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _form_loaded: bool = field(default=False, init=False, repr=False)

    def __init__(
        self,
        method: str | dict[str, Any],
        path: str | None = None,
        headers: Mapping[str, str] | Iterable[tuple[str, str]] | None = None,
        query: dict[str, list[str]] | None = None,
        path_params: dict[str, str] | None = None,
        body: bytes = b"",
        script_name: str = "",
        app: Any | None = None,
        state: SimpleNamespace | None = None,
        scope: dict[str, Any] | None = None,
        receive: Any | None = None,
    ) -> None:
        del receive

        self._json_cache = None
        self._json_loaded = False
        self._form_cache = None
        self._form_loaded = False

        if isinstance(method, dict):
            if scope is not None:
                raise TypeError("scope cannot be provided when first argument is scope")
            self._init_from_scope(method, app=app, state=state)
            return

        if path is None:
            raise TypeError("path is required when constructing Request from fields")

        self.method = method
        self.path = path
        self.headers = headers or {}
        self.query = query or {}
        self.path_params = path_params or {}
        self.body = body
        self.script_name = script_name
        self.app = app
        self.state = state or SimpleNamespace()
        self.scope = scope or {}

    def _init_from_scope(
        self,
        scope: dict[str, Any],
        *,
        app: Any | None,
        state: SimpleNamespace | None,
    ) -> None:
        self.method = (scope.get("method") or "GET").upper()
        self.path = scope.get("path") or "/"
        self.headers = _HeadersView(scope.get("headers", []))
        self.query = _QueryView(scope.get("query_string", b""))
        self.path_params = scope.get("path_params") or {}
        self.body = b""
        self.script_name = scope.get("root_path") or ""
        self.app = app
        self.state = state or SimpleNamespace()
        self.scope = scope

    @classmethod
    def from_scope(
        cls,
        scope: dict[str, Any],
        receive: Any | None = None,
        *,
        app: Any | None = None,
        state: SimpleNamespace | None = None,
    ) -> "Request":
        return cls(scope, app=app, state=state, receive=receive)

    def json(self) -> AwaitableValue:
        return AwaitableValue(self.json_sync())

    def json_sync(self) -> Any:
        if self._json_loaded:
            return self._json_cache
        if not self.body:
            self._json_loaded = True
            self._json_cache = None
            return None
        self._json_cache = json_module.loads(self.body)
        self._json_loaded = True
        return self._json_cache

    def b64url_encode(self, data: bytes) -> str:
        return _b64url_encode(data)

    def b64url_decode(self, data: str) -> bytes:
        return _b64url_decode(data)

    def form(self) -> AwaitableValue:
        return AwaitableValue(self.form_sync())

    def form_sync(self) -> dict[str, Any]:
        if self._form_loaded:
            return self._form_cache or {}
        content_type = self.content_type
        if not self.body:
            parsed: dict[str, Any] = {}
        elif "application/x-www-form-urlencoded" in content_type:
            raw = parse_qs(self.body.decode("utf-8"), keep_blank_values=True)
            parsed = {
                key: values[0] if len(values) == 1 else values
                for key, values in raw.items()
            }
        elif "multipart/form-data" in content_type:
            parsed = decode_form(bytes(self.body), self.headers.get("content-type") or "", upload=UploadedFile)
        else:
            parsed = {}
        self._form_cache = parsed
        self._form_loaded = True
        return parsed

    @property
    def url(self) -> URL:
        return URL(path=self.path, query=self.query, script_name=self.script_name)

    @property
    def query_params(self) -> dict[str, str]:
        return {name: vals[0] for name, vals in self.query.items() if vals}

    @property
    def cookies(self) -> dict[str, str]:
        raw = self.headers.get("cookie", "") or ""
        parsed = SimpleCookie()
        parsed.load(raw)
        return {name: morsel.value for name, morsel in parsed.items()}

    @property
    def files(self) -> dict[str, UploadedFile | list[UploadedFile]]:
        files: dict[str, UploadedFile | list[UploadedFile]] = {}
        for key, value in self.form_sync().items():
            if isinstance(value, UploadedFile):
                files[key] = value
            elif (
                isinstance(value, list)
                and value
                and all(isinstance(item, UploadedFile) for item in value)
            ):
                files[key] = value
        return files

    @property
    def content_type(self) -> str:
        return (self.headers.get("content-type") or "").lower()

    @property
    def bearer_token(self) -> str | None:
        authorization = self.headers.get("authorization", "") or ""
        scheme, _, token = authorization.partition(" ")
        cleaned = token.strip()
        return cleaned if scheme.lower() == "bearer" and cleaned else None

    @property
    def admin_key(self) -> str | None:
        key = (self.headers.get("x-admin-key") or "").strip()
        return key or None

    @property
    def session_token(self) -> str | None:
        return self.bearer_token or (self.cookies.get("sid") or "").strip() or None

    @property
    def client(self) -> SimpleNamespace:
        host = ""
        client = self.scope.get("client") if isinstance(self.scope, dict) else None
        if isinstance(client, tuple) and client:
            host = str(client[0])
        return SimpleNamespace(ip=host, host=host)


__all__ = ["Request", "URL", "AwaitableValue", "UploadedFile"]
