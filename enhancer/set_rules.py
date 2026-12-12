"""Set constraints shared by mature optimization and the starting-build search."""
from collections import Counter
from functools import lru_cache
from itertools import combinations

from .sets import SET_LABELS

PAIRS = '2+2'


def pair_pool(data):
    mode = data.get('set_requirement', 4)
    if mode == 4:
        return ()
    if mode != PAIRS:
        raise ValueError('套装组合须为四件套或 2+2')
    keys = data.get('set_pool')
    if (not isinstance(keys, list) or len(keys) < 2 or
            any(not isinstance(k, str) or k not in SET_LABELS for k in keys) or
            len(set(keys)) != len(keys)):
        raise ValueError('两件套组合请至少选择两个不同的有效套装')
    return tuple(keys)


def matches(data, items):
    pool = pair_pool(data)
    counts = Counter(a.set_key for a in items)
    if not pool:
        return counts[data['set_key']] >= 4
    return sum(counts[k] >= 2 for k in pool) >= 2


@lru_cache(maxsize=1)
def patterns():
    """15 partitions of two pairs plus an unrestricted slot, including 3+2."""
    from .model import SLOTS
    layouts = []
    for free in SLOTS:
        slots = tuple(s for s in SLOTS if s != free)
        for left in combinations(slots, 2):
            if slots[0] not in left:
                continue  # equivalent under interchange of two pairs
            right = tuple(s for s in slots if s not in left)
            layouts.append((left, right, free))
    return tuple(layouts)


def bucket_layouts(data, items):
    """Enumerate nonempty legal slot buckets for the bounded startup search."""
    from .model import SLOTS
    buckets = {}
    for a in items:
        for k in ('', a.set_key):
            buckets.setdefault((a.slot, k), []).append(a)
    pool = pair_pool(data)
    if not pool:
        for free in SLOTS:
            yield {s: buckets.get((s, '' if s == free else data['set_key']), []) for s in SLOTS}
        return
    for left, right, free in patterns():
        if (free, '') not in buckets:
            continue
        def available(slots):
            return [k for k in pool if all((s,k) in buckets for s in slots)]
        first, second = available(left), available(right)
        for a in first:
            for b in second:
                if a != b:
                    yield {s: buckets[s, '' if s == free else a if s in left else b] for s in SLOTS}
