"""Emit a native lookup section for linked inner operation entries."""

from .link import LinkedProgram


def emit_inner_dispatch_c(program: LinkedProgram) -> str:
    """Emit a sized UTF-8 lookup keyed by transport, route template and method.

    The result is an operation slot or UINT32_MAX. A complete executable must
    also link the operation bodies and the enclosing transport session.
    """
    routes = {}
    for call in program.inner_calls:
        if not 0 <= call.operation < 0xFFFFFFFF:
            raise ValueError(f"Inner operation is outside native slot range: {call.operation}")
        key = tuple(field.encode("utf-8") for field in (call.protocol, call.path, call.method))
        if routes.setdefault(key, call.operation) != call.operation:
            raise ValueError(f"Ambiguous native inner selector: {key!r}")

    blob = bytearray()
    offsets = {}
    entries = []
    for key, operation in sorted(routes.items()):
        spans = []
        for field in key:
            if field not in offsets:
                offsets[field] = len(blob)
                blob.extend(field)
            spans.append(f"{{{offsets[field]}, {len(field)}}}")
        entries.append("    {{" + ", ".join(spans) + f"}}, {operation}}}")

    data = ", ".join(str(byte) for byte in blob) or "0"
    rows = ",\n".join(entries) or "    {{{0, 0}, {0, 0}, {0, 0}}, UINT32_MAX}"
    return f"""#include <stddef.h>
#include <stdint.h>
#include <string.h>

struct span {{ size_t start, length; }};
static const unsigned char names[] = {{{data}}};
static const struct {{ struct span key[3]; uint32_t operation; }} selectors[] = {{
{rows}
}};

uint32_t tgpkhot_find_inner(
    const char *protocol, size_t protocol_length, const char *path, size_t path_length,
    const char *method, size_t method_length
) {{
    const char *key[] = {{protocol, path, method}};
    const size_t lengths[] = {{protocol_length, path_length, method_length}};
    size_t low = 0, high = {len(entries)};
    while (low < high) {{
        size_t mid = low + (high - low) / 2;
        int order = 0;
        for (size_t field = 0; field < 3 && !order; ++field) {{
            struct span span = selectors[mid].key[field];
            size_t common = span.length < lengths[field] ? span.length : lengths[field];
            if (common) order = memcmp(key[field], names + span.start, common);
            if (!order) order = (lengths[field] > span.length) - (lengths[field] < span.length);
        }}
        if (!order) return selectors[mid].operation;
        if (order < 0) high = mid;
        else low = mid + 1;
    }}
    return UINT32_MAX;
}}
"""
