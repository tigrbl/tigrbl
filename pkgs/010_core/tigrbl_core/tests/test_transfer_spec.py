import pytest
from tigrbl_core._spec import OpSpec, TransferSpec


def test_explicit_transfer():
    assert OpSpec(alias="upload", target="upload").exchange == "request_response"
    spec = TransferSpec()
    assert (
        OpSpec(alias="upload", target="upload", transfer=spec).exchange
        == "client_stream"
    )
    assert spec.requirement("download").capability_id == "blob.read_stream"
    assert (
        TransferSpec(mode="buffered").requirement("upload").capability_id
        == "blob.write"
    )
    with pytest.raises(ValueError):
        TransferSpec(max_buffer_bytes=1)
    with pytest.raises(ValueError):
        OpSpec(alias="upload", target="upload", transfer=spec, exchange="server_stream")
