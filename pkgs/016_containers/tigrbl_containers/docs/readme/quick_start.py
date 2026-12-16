from tigrbl_containers import ZipEntries

writer = ZipEntries(4096, encode=True)
writer.feed(b"one")
writer.feed(b"two")
(archive,) = writer.finish()
reader = ZipEntries(4096, encode=False)
reader.feed(archive)
assert reader.finish() == (b"one", b"two")
