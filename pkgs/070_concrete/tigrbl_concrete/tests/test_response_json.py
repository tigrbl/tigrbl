import json
from pathlib import Path

import pytest

from tigrbl_concrete._concrete._response import as_json


def test_default_serializer_handles_nested_utf8_and_binary_values():
    payload = {"items": [["café", 17], [b"abc", Path("result")]]}
    response = as_json(payload)
    assert response.body == '{"data":{"items":[["café",17],["YWJj","result"]]},"ok":true}'.encode()


def test_response_rejects_nonfinite_numbers():
    with pytest.raises(ValueError):
        as_json({"value": float("nan")})


def test_explicit_serializer_still_receives_the_unwrapped_payload():
    response = as_json({"x": 1}, envelope=False, dumps=lambda value: json.dumps([value]).encode())
    assert json.loads(response.body) == [{"x": 1}]
