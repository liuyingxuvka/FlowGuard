"""Offline boundary candidates for the frozen round 32 sampling plan.

The caller supplies real recordings and the original union separately, plus only
integer literals from the copy bodies in source order. No source loading,
execution, comparison or judgement of eligibility takes place here.
"""
from copy import deepcopy
import json
import math
import re


_MAX_INT = (1 << 53) - 1
_MAX_LENGTH = 4096
_SURROGATE = re.compile(r'[\ud800-\udfff]')


def _ordinary(value, js):
    """A seed must consist entirely of replayable, untagged JSON values."""
    if value is None or type(value) is bool:
        return True
    if type(value) is str:
        return not _SURROGATE.search(value)
    if type(value) is int:
        return -_MAX_INT <= value <= _MAX_INT
    if type(value) is float:
        return (math.isfinite(value) and abs(value) <= _MAX_INT
                and not (js and value == 0 and math.copysign(1, value) < 0))
    if type(value) is list:
        return all(_ordinary(item, js) for item in value)
    if type(value) is dict:
        # The JS recorder reserves all $ keys. Python escapes real __ keys
        # with an extra underscore before adding its path and tuple tags.
        return all(type(key) is str and not _SURROGATE.search(key)
                   and not (key.startswith('$') if js else key in ('__path__', '__tuple__'))
                   and _ordinary(item, js) for key, item in value.items())
    return False


def _key(row, js):
    # Same identity as signals.copy_inputs. JS arguments are indexed by position.
    return json.dumps(row, sort_keys=not js, allow_nan=False)


def _eligible(row, js):
    try:
        if type(row) is dict and all(type(key) in (str, int) and _ordinary(value, js)
                                     for key, value in row.items()):
            return _key(row, js)
    except (RecursionError, TypeError, ValueError):
        # Cyclic, too deep or otherwise unencodable. Never use a partial input.
        return None
    return None


def _resize(value, size, js):
    """Take a prefix or repeat the final code point. Never split a UTF-16 pair."""
    fill = value[-1:] or 'x'
    if not js:
        return value[:size].ljust(size, fill)
    # Restrict the temporary encoding even for a very long recording.
    units = value[:size].encode('utf-16-le')
    if len(units) >= 2 * size:
        try:
            return units[:2 * size].decode('utf-16-le')
        except UnicodeDecodeError:
            return None
    count, remainder = divmod(size - len(units) // 2, 2 if ord(fill) > 0xffff else 1)
    return None if remainder else value + fill * count


def _variants(value, literals, js, *, nested=False):
    if type(value) in (list, dict):
        keys = range(len(value)) if type(value) is list else value if js else sorted(value)
        for key in keys:
            for replacement in _variants(value[key], literals, js, nested=True):
                changed = value.copy()
                changed[key] = replacement
                yield changed
    elif type(value) is str:
        for n in literals:
            for size in (n - 1, n, n + 1):
                if 0 <= size <= _MAX_LENGTH:
                    resized = _resize(value, size, js)
                    if resized is not None:
                        yield resized
    elif nested and type(value) in (int, float):
        yield 0
        for n in literals:
            for number in (n - 1, n, n + 1):
                if -_MAX_INT <= number <= _MAX_INT:
                    yield number


def propose(recorded, original, literals, *, js=False):
    """Return up to eight new inputs, with one changed leaf per recording."""
    bounds = dict.fromkeys(n for n in literals if type(n) is int and -_MAX_INT <= n <= _MAX_INT)
    if not bounds:
        return []
    seeds = {}
    for row in recorded:
        if (identity := _eligible(row, js)) is not None:
            seeds.setdefault(identity, row)
    seen = set(seeds)
    seen.update(key for row in original if (key := _eligible(row, js)) is not None)
    rows = []
    for seed in seeds.values():
        for parameter, value in seed.items():
            for variant in _variants(value, bounds, js):
                changed = seed.copy()
                changed[parameter] = variant
                identity = _key(changed, js)
                if identity not in seen:
                    seen.add(identity)
                    rows.append(deepcopy(changed))
                    if len(rows) == 8:
                        return rows
    return rows
