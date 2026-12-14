"""Opt-in compact UTF-8 JSON. Uses orjson numeric rules and native types.

Nonfinite floats serialize to null. Use the default provider when strict
nonfinite rejection, arbitrary precision integers or ASCII escaping matter.
"""

import orjson


def link(spec):
    if spec.ensure_ascii or not spec.compact:
        raise ValueError("orjson requires compact UTF-8 JSON without ASCII escaping")
    return orjson.dumps, orjson.loads
