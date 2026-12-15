"""Finite, immutable alternatives at control-flow joins. Top is represented by UNKNOWN."""

from dataclasses import dataclass

UNKNOWN = object()


@dataclass(frozen=True, slots=True)
class Names:
    values: frozenset[str]


def string_product(parts):
    """Join exact string alternatives. Widen instead of losing a target."""
    prefixes = {""}
    for part in parts:
        options = part.values if type(part) is Names else (part,)
        if not options or any(type(s) is not str for s in options):
            return UNKNOWN
        if max(map(len, prefixes)) + max(map(len, options)) > 65536:
            return UNKNOWN
        merged = set()
        for prefix in prefixes:
            for suffix in options:
                merged.add(prefix + suffix)
                if len(merged) > 32:
                    return UNKNOWN
        prefixes = merged
    return next(iter(prefixes)) if len(prefixes) == 1 else Names(frozenset(prefixes))


def string_substitution(template, argument):
    # Width, precision, mapping access and user conversions are open effects.
    if type(template) is not str or template.count("%") != 1 or "%s" not in template:
        return UNKNOWN
    prefix, _, suffix = template.partition("%s")
    return string_product((prefix, argument, suffix))


def join(left, right):
    if left is right:
        return left
    if type(left) not in (str, Names) or type(right) not in (str, Names):
        return UNKNOWN
    a = left.values if type(left) is Names else frozenset((left,))
    b = right.values if type(right) is Names else frozenset((right,))
    if b <= a:
        return left
    # Widen growing loops to unknown. Never truncate a set of possible targets.
    return Names(a | b) if len(a | b) <= 32 else UNKNOWN


def merge(old, new):
    return {key: result for key, value in old.items()
            if (result := join(value, new.get(key, UNKNOWN))) is not UNKNOWN}
