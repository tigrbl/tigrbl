from tigrbl_codec_gzip import KIND, link_stream

assert KIND == "gzip"
assert callable(link_stream)
