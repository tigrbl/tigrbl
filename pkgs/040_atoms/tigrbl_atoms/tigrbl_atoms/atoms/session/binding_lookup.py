from typing import Any, Mapping


def _binding_path(binding: Mapping[str, Any]) -> str | None:
    if isinstance(binding, Mapping):
        path = binding.get("path") or binding.get("connect_path")
    else:
        path = getattr(binding, "path", None) or getattr(
            binding,
            "connect_path",
            None,
        )
    return str(path) if path is not None else None


def _op_bindings(op: Any) -> tuple[Any, ...]:
    bindings = (
        op.get("bindings", ())
        if isinstance(op, Mapping)
        else getattr(op, "bindings", ())
    )
    return tuple(bindings or ())


def _binding_proto(binding: Any) -> str:
    if isinstance(binding, Mapping):
        proto = binding.get("proto") or binding.get("protocol") or "ws"
    else:
        proto = getattr(binding, "proto", None) or getattr(binding, "protocol", None)
    return str(proto or "ws").lower()
