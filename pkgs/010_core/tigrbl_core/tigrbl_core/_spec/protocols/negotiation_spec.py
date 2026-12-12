from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .subprotocol_spec import SubprotocolSpec


@dataclass(frozen=True, slots=True)
class NegotiationSpec(SerdeMixin):
    required: bool = True
    preference: str = "server"

    def __post_init__(self):
        if self.preference not in ("server", "client"):
            raise ValueError("invalid preference")

    def select(
        self, candidates: tuple[SubprotocolSpec, ...], offered: tuple[str, ...]
    ) -> SubprotocolSpec | None:
        by_token = {s.token: s for s in candidates}
        if len(by_token) != len(candidates):
            raise ValueError("duplicate subprotocol token")
        if not offered and not self.required:
            return None
        common = by_token.keys() & set(offered)
        for token in by_token if self.preference == "server" else offered:
            if token in common:
                return by_token[token]
        raise ValueError("no compatible subprotocol")
