from __future__ import annotations

import warnings
from tigrbl_codec_json import link as link_json
from tigrbl_framing_jsonrpc import prepare_jsonrpc, validate_jsonrpc

warnings.warn(
    "tigrbl_codec_jsonrpc is deprecated. Use tigrbl_framing_jsonrpc for envelopes "
    "and JsonRpcFramingSpec().record() for serialized records.",
    DeprecationWarning,
    stacklevel=2,
)


def link(spec):
    encode_json, decode_json = link_json(spec)

    def encode(value):
        return encode_json(prepare_jsonrpc(value))

    def decode(data):
        return validate_jsonrpc(decode_json(data))

    return encode, decode
