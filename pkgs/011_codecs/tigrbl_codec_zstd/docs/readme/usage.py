from tigrbl_codec_zstd import KIND, link_stream

assert KIND == "zstd"
assert callable(link_stream)
