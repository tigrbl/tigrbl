from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from typing import get_args

from packaging.requirements import Requirement

import tigrbl
from tigrbl import ops
from tigrbl_concrete import ops as concrete_ops
from tigrbl_core._spec.headers_spec import HeadersSpec
from tigrbl_core._spec.table_profile_spec import (
    get_table_profile,
    iter_builtin_table_profile_definitions,
)

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def test_public_facade_depends_on_core_package() -> None:
    pyproject = tomllib.loads(
        (PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    dependencies = pyproject["project"]["dependencies"]

    assert "tigrbl-core" in {Requirement(item).name for item in dependencies}


def test_public_facade_reexports_headers_spec_from_core() -> None:
    assert tigrbl.HeadersSpec is HeadersSpec
    assert "HeadersSpec" in tigrbl.__all__


def test_public_builtin_op_factories_cover_every_target() -> None:
    targets = set(get_args(tigrbl.TargetOp)) - {"custom"}
    assert "ops" in tigrbl.__all__
    assert set(ops.__all__) == set(concrete_ops.__all__) == targets

    for target in targets:
        factory = getattr(ops, target)
        assert factory is getattr(concrete_ops, target)

        default = factory()
        renamed = factory(alias="renamed")
        assert isinstance(default, tigrbl.Op)
        assert default is not factory()
        assert (default.alias, default.target, default.table) == (target, target, None)
        assert (renamed.alias, renamed.target) == ("renamed", target)


def test_public_builtin_op_factories_match_profile_arity() -> None:
    for definition in iter_builtin_table_profile_definitions():
        for spec in get_table_profile(definition.kind).ops:
            factory = getattr(ops, spec.target)
            assert factory().arity == spec.arity


def test_ops_namespace_preserves_delete_route_decorator() -> None:
    from tigrbl.decorators import delete

    assert tigrbl.delete is delete
    assert ops.delete().target == "delete"


def test_publish_factory_binds_the_builtin_handler() -> None:
    class WidgetEvents(tigrbl.Table):
        emit = ops.publish(alias="emit")

    tigrbl.bind(WidgetEvents)
    publication = asyncio.run(
        WidgetEvents.handlers.emit.core_raw(
            {"payload": {"channel": "factory-export-test", "event": {"id": 1}}}
        )
    )

    assert publication["published"] is True
    assert publication["event"] == {"id": 1}


def test_control_hooks_run_in_order_only_on_the_selected_operation():
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase
    from tigrbl_runtime.executors.kernel_executor import invoke_op

    seen = []

    async def first(ctx):
        seen.append(ctx["payload"]["id"])

    class AppControl(tigrbl.Table):
        ping = ops.control(
            "ping",
            hooks=(
                HookSpec(
                    HookPhase.PRE_HANDLER, lambda ctx: seen.append("last"), order=2
                ),
                HookSpec(HookPhase.PRE_HANDLER, first, order=1),
                HookSpec(HookPhase.PRE_HANDLER, first, when=lambda ctx: False),
            ),
        )
        pong = ops.control("pong")

    tigrbl.bind(AppControl)
    result = asyncio.run(
        invoke_op(model=AppControl, alias="ping", ctx={"payload": {"id": 1}})
    )
    assert result == {"type": "pong", "correlation_id": 1}
    asyncio.run(invoke_op(model=AppControl, alias="pong", ctx={"payload": result}))
    assert seen == [1, "last"]


def test_facade_does_not_eagerly_import_deprecated_framing_shim():
    subprocess.run(
        [
            sys.executable,
            "-W", "error::DeprecationWarning",
            "-c",
            "import sys, tigrbl.types; "
            "assert 'tigrbl_core._spec.framing.compatibility' not in sys.modules",
        ],
        check=True,
    )
