from types import SimpleNamespace

from tigrbl_kernel.packed_selectors import PackedSelectors


def test_replacing_plan_invalidates_session_and_rpc_indexes_for_same_packed_object():
    def plan(index):
        return SimpleNamespace(
            proto_indices={
                "ws": {"exact": {"/same": index}},
                "wss": {"exact": {"/same": index + 1}},
                "http.jsonrpc": {
                    "endpoints": {"/rpc": {"echo": {"meta_index": index}}}
                },
            }
        )

    selectors = PackedSelectors()
    packed = object()
    a, b = plan(2), plan(7)
    for current, index in ((a, 2), (b, 7), (a, 2)):
        assert selectors.exact_session(current, packed, "ws", "/same") == index
        assert selectors.exact_session(current, packed, "wss", "/same") == index + 1
        routes = selectors.jsonrpc_routes(current)
        assert routes["/rpc"]["echo"][0] == index
        assert selectors.jsonrpc_routes(current) is routes
