"""Lazy runtime bridge to canonical kernel lowering services.

Functions retain their kernel identity. Loading one service does not import
unrelated protocol chains during concrete model initialization.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tigrbl_kernel.protocol_chains import bind_session_handler
    from tigrbl_kernel.callbacks import callback_hook_phases, compile_callback_attempt
    from tigrbl_kernel.opview_compiler import compile_opview_from_specs
    from tigrbl_kernel import trace
    from tigrbl_kernel.trace import trace_bound_hook

__all__ = [
    "bind_session_handler",
    "compile_opview_from_specs",
    "trace",
    "callback_hook_phases",
    "compile_callback_attempt",
    "trace_bound_hook",
]


def __getattr__(name: str) -> Any:
    if name == "bind_session_handler":
        from tigrbl_kernel.protocol_chains import bind_session_handler

        return bind_session_handler
    if name == "compile_opview_from_specs":
        from tigrbl_kernel.opview_compiler import compile_opview_from_specs

        return compile_opview_from_specs
    if name == "trace":
        from tigrbl_kernel import trace

        return trace
    if name == "callback_hook_phases":
        from tigrbl_kernel.callbacks import callback_hook_phases

        return callback_hook_phases
    if name == "compile_callback_attempt":
        from tigrbl_kernel.callbacks import compile_callback_attempt

        return compile_callback_attempt
    if name == "trace_bound_hook":
        from tigrbl_kernel.trace import trace_bound_hook

        return trace_bound_hook
    raise AttributeError(name)
