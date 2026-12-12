from __future__ import annotations

from typing import Literal

Exchange = Literal[
    "request_response",
    "server_stream",
    "event_stream",
    "client_stream",
    "bidirectional",
    "bidirectional_stream",
    "fire_and_forget",
]

_EXCHANGE_ALIASES = {
    "bidirectional": "bidirectional_stream",
    "event_stream": "server_stream",
}

_CANONICAL_EXCHANGES = {
    "request_response",
    "server_stream",
    "client_stream",
    "bidirectional_stream",
    "fire_and_forget",
}


def normalize_exchange(exchange: str | None) -> str:
    token = str(exchange or "")
    normalized = _EXCHANGE_ALIASES.get(token, token)
    if normalized not in _CANONICAL_EXCHANGES:
        raise ValueError(
            f"invalid exchange token {exchange!r}; expected canonical exchange"
        )
    return normalized


def matches_exchange_selector(*, selector: str, exchange: str | None) -> bool:
    return normalize_exchange(selector) == normalize_exchange(exchange)
