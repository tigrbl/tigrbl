from __future__ import annotations

from pathlib import Path

PKGS_ROOT = Path(__file__).resolve().parents[4]
PKG = PKGS_ROOT / "080_facade" / "tigrbl" / "tigrbl"
RUNTIME_PKG = PKGS_ROOT / "050_runtime" / "tigrbl_runtime" / "tigrbl_runtime"


def test_dependency_invoke_is_runtime_event_anchor():
    system = (RUNTIME_PKG / "runtime" / "system.py").read_text()
    phase_runner = (RUNTIME_PKG / "executors" / "phase_runner.py").read_text()
    executors_init = (RUNTIME_PKG / "executors" / "__init__.py").read_text()
    assert not (RUNTIME_PKG / "executors" / "invoke.py").exists()
    assert "DEP_EXTRA" in system
    assert '"SECURITY"' in system
    assert '"DEPENDENCIES"' in system
    from tigrbl_kernel.packed_access import OPERATION_PHASES, TRANSIENT_PHASES

    for phases in (OPERATION_PHASES, TRANSIENT_PHASES):
        assert phases[:3] == ("SECURITY", "DEPENDENCIES", "PRE_TX_BEGIN")
    assert "OPERATION_PHASES" in phase_runner and "TRANSIENT_PHASES" in phase_runner
    assert "invoke_op" not in executors_init
    assert "tigrbl_ops_oltp" not in phase_runner


def test_runtime_gateway_executes_plans_and_delegates_egress():
    runtime_source = (RUNTIME_PKG / "runtime" / "runtime.py").read_text()
    executor_source = (RUNTIME_PKG / "executors" / "kernel_executor.py").read_text()
    packed_source = (RUNTIME_PKG / "executors" / "packed" / "execute.py").read_text()
    assert not (RUNTIME_PKG / "channel" / "websocket.py").exists()

    assert "kernel.kernel_plan(app)" in runtime_source
    assert "await _invoke(" in executor_source
    kernel = PKGS_ROOT / "045_kernel" / "tigrbl_kernel" / "tigrbl_kernel"
    dispatch_source = (kernel / "packed_dispatch.py").read_text()
    assert "await dispatch(" in packed_source
    for action in ("responses.success(", "responses.failure(", "resolve_ingress("):
        assert action in dispatch_source
        assert action not in packed_source
    for module in ("packed_dispatch", "operation_chain", "program_link"):
        assert "tigrbl_runtime" not in (kernel / f"{module}.py").read_text()
    assert "_send_transport_response" not in packed_source
    assert "dispatch_legacy_websocket" not in packed_source
    for name in ("_app", "_router", "tigrbl_app", "tigrbl_router"):
        source = (
            PKGS_ROOT
            / "070_concrete/tigrbl_concrete/tigrbl_concrete/_concrete"
            / f"{name}.py"
        )
        assert "websocket" not in source.read_text().lower()


def test_docs_facades_delegate_to_canonical_generators():
    from tigrbl.system.docs.openapi.schema import openapi
    from tigrbl.system.docs.openrpc import build_openrpc_spec
    from tigrbl_concrete.system.docs.openapi.schema import openapi as canonical_openapi
    from tigrbl_concrete.system.docs.openrpc import (
        build_openrpc_spec as canonical_openrpc,
    )

    assert openapi is canonical_openapi
    assert build_openrpc_spec is canonical_openrpc


def test_runtime_has_no_carrier_specific_dispatch_or_adapters():
    import ast

    forbidden = {
        "ws",
        "wss",
        "http.rest",
        "https.rest",
        "rpc_error",
        "rpc_error_builder",
    }
    offenders = []
    for path in RUNTIME_PKG.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                token = node.module or ""
            elif isinstance(node, ast.alias):
                token = node.name
            elif isinstance(node, ast.Name):
                token = node.id
            elif isinstance(node, ast.Attribute):
                token = node.attr
            elif isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                token = node.name
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                token = node.value
            else:
                continue
            if token in forbidden or any(
                name in token.lower()
                for name in ("websocket", "webtransport", "jsonrpc")
            ):
                offenders.append((path.name, node.lineno, token))
    assert offenders == []
