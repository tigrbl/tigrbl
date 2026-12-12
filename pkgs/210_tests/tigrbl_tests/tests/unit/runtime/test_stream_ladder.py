from pathlib import Path

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    (
        "http_unidi",
        "ws_stream",
        "wt_unidi",
        "wt_bidi",
        "wt_unidi_fragmented",
        "wt_bidi_fragmented",
    ),
)
@pytest.mark.parametrize("count", (1, 4))
async def test_raw_stream_benchmarks(monkeypatch, case, count):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_stream_ladder as ladder

    items = [f"message-{i}".encode() for i in range(count)]
    app, received = ladder.build_stream_app(case, items)
    for _ in range(2):
        await ladder.exchange(app, case, items, received)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ("http_unidi", "ws_stream", "wt_bidi"))
async def test_stream_benchmark_rejects_missing_payload(monkeypatch, case):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_stream_ladder as ladder

    items = [b"first", b"last"]
    app, received = ladder.build_stream_app(case, items)

    async def drop(scope, receive, send):
        async def filtered(event):
            if (
                event.get("body") == b"first"
                or event.get("data") == b"first"
                or event.get("text") == "first"
            ):
                return
            await send(event)

        await app(scope, receive, filtered)

    with pytest.raises(AssertionError):
        await ladder.exchange(drop, case, items, received)


@pytest.mark.asyncio
async def test_upload_benchmark_rejects_skipped_handler(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_stream_ladder as ladder

    async def skip(scope, receive, send):
        await send(dict(type="webtransport.close", session_id="s"))

    with pytest.raises(AssertionError):
        await ladder.exchange(skip, "wt_unidi", [b"first"], [])
