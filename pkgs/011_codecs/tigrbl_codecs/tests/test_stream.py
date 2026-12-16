import pytest

from tigrbl_codecs import link_stream_codec
from tigrbl_core._spec import JsonCodecSpec, TextCodecSpec, ZstdCodecSpec


def test_stateless_adapter_preserves_null():
    plan = link_stream_codec(JsonCodecSpec())
    assert plan.encoder().feed(None) == (b"null",)
    assert plan.decoder().feed(b"null") == (None,)


def test_flush_is_nonterminal_abort_discards_partial_character():
    plan = link_stream_codec(TextCodecSpec())
    reader = plan.decoder()
    assert reader.feed(b"\xc3") == ()
    assert reader.flush() == ()
    assert reader.feed(b"\xa9") == ("é",)
    assert reader.finish() == ()
    with pytest.raises(ValueError, match="closed"):
        reader.feed(b"more")
    other = plan.decoder()
    assert other.feed(b"\xc3") == ()
    other.abort()
    other.abort()
    with pytest.raises(ValueError, match="closed"):
        other.finish()


def test_oversized_zstandard_frame_is_rejected():
    zstd = pytest.importorskip("zstandard")
    reader = link_stream_codec(ZstdCodecSpec(8)).decoder()
    with pytest.raises(ValueError):
        reader.feed(zstd.ZstdCompressor().compress(b"a" * 1000))
