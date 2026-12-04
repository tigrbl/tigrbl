"""Versioned, storage-neutral contracts for provider-owned operations."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from .serde import SerdeMixin

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+")
_VERSION = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


@dataclass(frozen=True)
class EngineOpRequirement(SerdeMixin):
    capability_id: str
    contract_version: str
    guarantees: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not _IDENTIFIER.fullmatch(self.capability_id):
            raise ValueError("Expected a namespaced operation capability ID")
        version = _VERSION.fullmatch(self.contract_version)
        if version is None or any(
            item.isdigit() and len(item) > 1 and item.startswith("0")
            for item in (version[1] or "").split(".")
        ):
            raise ValueError("Expected a SemVer contract version")
        guarantees = tuple(self.guarantees)
        if any(not isinstance(value, str) or not value for value in guarantees):
            raise ValueError("Expected nonempty guarantee names")
        object.__setattr__(self, "guarantees", guarantees)


@dataclass(frozen=True)
class EngineOpCapability(EngineOpRequirement):
    def satisfies(self, requirement: EngineOpRequirement) -> bool:
        return (
            self.capability_id == requirement.capability_id
            and self.contract_version == requirement.contract_version
            and set(requirement.guarantees).issubset(self.guarantees)
        )


@dataclass(frozen=True)
class EngineOpBinding:
    capability: EngineOpCapability
    handler: Callable

    def __post_init__(self) -> None:
        if not isinstance(self.capability, EngineOpCapability) or not callable(
            self.handler
        ):
            raise TypeError("Expected a typed capability and its execution handler")


def require_engine_operation(
    bindings: tuple[EngineOpBinding, ...], requirement: EngineOpRequirement
) -> Callable:
    matches = tuple(
        binding.handler
        for binding in bindings
        if binding.capability.satisfies(requirement)
    )
    if len(matches) != 1:
        raise ValueError(
            f"Expected one provider binding for {requirement.capability_id} "
            f"{requirement.contract_version}; found {len(matches)}"
        )
    return matches[0]
