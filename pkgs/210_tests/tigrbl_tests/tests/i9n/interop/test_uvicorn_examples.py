"""Exercise the live HTTP lessons with a second ASGI server."""

from importlib import import_module

import pytest

from tigrbl_examples.conftest import _reset_tigrbl_state
from tigrbl_tests.tests.i9n.uvicorn_utils import serve_uvicorn


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "module, scenario",
    [
        ("11-advanced-tigrcorn.test_11_01_rest_update", "test_rest_update_round_trip"),
        ("11-advanced-tigrcorn.test_11_02_rest_list_delete", "test_rest_list_and_delete"),
        ("11-advanced-tigrcorn.test_11_03_kernelz_visibility", "test_kernelz_includes_widget"),
        ("11-advanced-tigrcorn.test_11_04_healthz", "test_healthz_ok"),
        ("14_advanced_tigrcorn_e2e.test_01_tigrcorn_healthz", "test_healthz_endpoint"),
        ("14_advanced_tigrcorn_e2e.test_02_tigrcorn_kernelz", "test_kernelz_endpoint"),
        ("14_advanced_tigrcorn_e2e.test_03_tigrcorn_systemz", "test_systemz_route"),
        ("14_advanced_tigrcorn_e2e.test_04_tigrcorn_rpc_rest_parity", "test_rpc_and_rest_parity"),
    ],
)
async def test_uvicorn_example_interop(module, scenario):
    lesson = import_module(f"tigrbl_examples.{module}")
    _reset_tigrbl_state()
    try:
        await getattr(lesson, scenario)(serve_uvicorn)
    finally:
        _reset_tigrbl_state()
