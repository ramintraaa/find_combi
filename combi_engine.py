"""Matching engine for Combination Finder V2 (no user interface code here).

Finds, for every target, a group of small values that adds up to it exactly.
Each small value is used at most once across all targets. Amounts are handled
as whole numbers of the smallest decimal unit, so decimals are always exact.
"""
import random
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations
from math import gcd, isqrt

MATCHED = "matched"
IMPOSSIBLE = "impossible"  # proven: no combination of the small values works
IN_USE = "in_use"          # possible, but only with values other targets use
NOT_FOUND = "not_found"    # search limit reached before an answer was certain

FULL_ENUMERATION_MAX = 16      # up to here every subset is listed
MEET_IN_MIDDLE_MAX = 38        # up to here every subset is covered exactly
FIVE_ITEM_MAX = 200            # up to here all groups of five are checked
SUBSET_SIZE = 36               # sample size for the randomised search
BITSET_BYTES = 400_000_000     # memory allowance for the reachable-sums table

# Optional thousands separators: 1234567, 1,234,567 or 12,34,567.
_NUMBER = re.compile(r"(?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})?(?:\.\d*)?")


# --------------------------------------------------------------------- input

def parse_amount(text):
    """Return text as a Decimal. Raises ValueError if it is not an amount."""
    s = text.strip().replace("\u2212", "-").replace("\u00a0", "").replace(" ", "")
    negative = False
    if s.startswith("(") and s.endswith(")"):  # accounting style negative
        negative, s = True, s[1:-1]
    if s[:1] in ("-", "+"):
        negative, s = negative or s[0] == "-", s[1:]
    elif s.endswith("-"):
        negative, s = True, s[:-1]
    if not re.search(r"[0-9]", s) or not s.isascii() or not _NUMBER.fullmatch(s):
        raise ValueError(f"not a number: {text.strip()!r}")
    value = Decimal(s.replace(",", ""))
    return -value if negative else value


def parse_lines(text):
    """Return (amounts, errors); errors are (line number, text) pairs."""
    amounts, errors = [], []
    for number, line in enumerate(text.splitlines(), 1):
        for cell in line.split("\t"):
            if cell.strip():
                try:
                    amounts.append(parse_amount(cell))
                except ValueError:
                    errors.append((number, cell.strip()))
    return amounts, errors


# ------------------------------------------------------------- single target

def _pair_table(values, ids):
    table = {}
    for i, j in combinations(ids, 2):
        table.setdefault(values[i] + values[j], []).append((i, j))
    return table


def _small_groups(values, ids, pairs, target, max_size=4):
    """Yield every group of up to max_size ids that hits target, small first."""
    for i in ids:
        if values[i] == target:
            yield (i,)
    yield from pairs.get(target, ())
    if max_size >= 3:
        for i in ids:
            for pair in pairs.get(target - values[i], ()):
                if i < pair[0]:
                    yield (i, *pair)
    if max_size >= 4:
        for total, lefts in pairs.items():
            rights = pairs.get(target - total)
            if rights and total <= target - total:
                for a, b in lefts:
                    for c, d in rights:
                        # a < c lists each group of two distinct pairs once
                        # per pairing; callers drop the repeats.
                        if a != c and a != d and b != c and b != d:
                            yield tuple(sorted((a, b, c, d)))
    if max_size >= 5:
        for a, b, c in combinations(ids, 3):
            for d, e in pairs.get(target - values[a] - values[b] - values[c], ()):
                if d not in (a, b, c) and e not in (a, b, c):
                    yield tuple(sorted((a, b, c, d, e)))


def _meet_in_middle(values, ids, target):
    """Check every subset of ids. Returns the smallest hit found, or None."""
    def subset_sums(part):
        sums = [0]
        for i in part:
            v = values[i]
            sums += [s + v for s in sums]
        return sums

    half = len(ids) // 2
    left, right = ids[:half], ids[half:]
    where = {}
    for mask, total in enumerate(subset_sums(left)):
        where.setdefault(total, mask)
    best = None
    for mask, total in enumerate(subset_sums(right)):
        other = where.get(target - total)
        if other is not None and (mask or other):
            size = bin(mask).count("1") + bin(other).count("1")
            if best is None or size < best[0]:
                best = (size, other, mask)
    if best is None:
        return None
    _, a, b = best
    return tuple(sorted([x for k, x in enumerate(left) if a >> k & 1]
                        + [x for k, x in enumerate(right) if b >> k & 1]))


def _bitset_size(values, ids, target):
    return target - 2 * sum(values[i] for i in ids if values[i] < 0) + 1


def _bitset_search(values, ids, target):
    """Exact search over all reachable sums (target >= 0).

    Bit k of the table means "a sum of k + low can be made". Only some steps
    are kept, and the ones in between are recomputed when tracing back.
    """
    order = sorted(ids, key=lambda i: -abs(values[i]))
    low = sum(values[i] for i in ids if values[i] < 0)
    window = (1 << _bitset_size(values, ids, target)) - 1

    def step(bits, v):
        return bits | ((bits << v) & window if v > 0 else bits >> -v)

    goal = target - low
    stride = isqrt(len(order)) + 1
    bits, saved, reached = 1 << -low, {}, None
    for k, i in enumerate(order):
        if k % stride == 0:
            saved[k] = bits
        bits = step(bits, values[i])
        if bits >> goal & 1:
            reached = k + 1
            break
    if reached is None:
        return None

    chosen = []
    for start in range((reached - 1) // stride * stride, -1, -stride):
        end = min(start + stride, reached)
        tables = [saved.pop(start)]
        for k in range(start, end - 1):
            tables.append(step(tables[-1], values[order[k]]))
        for k in range(end - 1, start - 1, -1):
            if not tables[k - start] >> goal & 1:
                chosen.append(order[k])
                goal -= values[order[k]]
    return tuple(sorted(chosen))


def _sampled_search(values, ids, target, rng):
    """Check every subset of a random sample, on top of a fixed base.

    The base holds values from outside the sample and brings the remaining
    amount to the middle of what the sample can make, where most sums lie.
    """
    sample = rng.sample(ids, SUBSET_SIZE)
    gap = target - sum(values[i] for i in sample) // 2
    outside = sorted(set(ids) - set(sample), key=lambda i: -abs(values[i]))
    base = []
    for i in outside:
        # Skipping some at random gives every attempt a different base.
        if abs(gap - values[i]) < abs(gap) and gap > 0 and rng.random() < 0.8:
            base.append(i)
            gap -= values[i]
    rest = target - sum(values[i] for i in base)
    group = _meet_in_middle(values, sample, rest)
    return tuple(sorted((*base, *group))) if group else None


def solve_one(values, ids, target, deadline, rng):
    """Find one group for target. Returns (group or None, certain)."""
    ids = [i for i in ids if values[i] or not target]
    if not ids:
        return None, True
    if target < 0:
        values = [-v for v in values]
        target = -target
    for i in ids:
        if values[i] == target:
            return (i,), True
    if target == 0 and all(values[i] >= 0 for i in ids):
        return None, True
    if min(values[i] for i in ids) >= 0:
        ids = [i for i in ids if values[i] <= target]
    if target > sum(values[i] for i in ids if values[i] > 0):
        return None, True
    unit = gcd(*(values[i] for i in ids))
    if target % unit:
        return None, True
    if unit > 1:
        values = [v // unit for v in values]
        target //= unit

    # Fewest numbers first: these are the most believable matches.
    size = 5 if len(ids) <= FIVE_ITEM_MAX else 4
    pairs = _pair_table(values, ids)
    group = next(_small_groups(values, ids, pairs, target, size), None)
    if group or len(ids) <= size:
        return group, True
    del pairs

    if len(ids) <= MEET_IN_MIDDLE_MAX:
        return _meet_in_middle(values, ids, target), True
    table_bytes = _bitset_size(values, ids, target) // 8
    if target and table_bytes * 2 * (isqrt(len(ids)) + 2) <= BITSET_BYTES:
        return _bitset_search(values, ids, target), True
    while time.monotonic() < deadline:
        group = _sampled_search(values, ids, target, rng)
        if group:
            return group, True
    return None, False


# -------------------------------------------------------------- many targets

def _candidates(values, ids, target, pairs, subset_sums, cap):
    """Return (groups as bit masks, whether the list is complete)."""
    if subset_sums is not None:
        found = sorted(subset_sums.get(target, ()), key=lambda m: bin(m).count("1"))
        return found[:cap], len(found) <= cap
    found = {}
    for group in _small_groups(values, ids, pairs, target):
        mask = 0
        for i in group:
            mask |= 1 << i
        found[mask] = None
        if len(found) >= cap:
            break
    return list(found), False


def _pack(options, deadline):
    """Pick non-overlapping groups for as many targets as possible.

    options maps target number to bit masks. Returns (choice, finished).
    """
    best = {}
    goal = sum(1 for masks in options.values() if masks)

    def search(live, chosen):
        nonlocal best
        if len(chosen) > len(best):
            best = dict(chosen)
        if not live or len(best) == goal:
            return True
        if len(chosen) + len(live) <= len(best):
            return True
        if time.monotonic() > deadline:
            return False
        t = min(live, key=lambda k: len(live[k]))
        for mask in live[t]:
            rest = {}
            for k, masks in live.items():
                if k != t:
                    free = [m for m in masks if not m & mask]
                    if free:
                        rest[k] = free
            chosen[t] = mask
            finished = search(rest, chosen)
            del chosen[t]
            if not finished:
                return False
            if len(best) == goal:
                return True
        return search({k: m for k, m in live.items() if k != t}, chosen)

    finished = search({k: m for k, m in options.items() if m}, {})
    return best, finished


def match_all(targets, values, deadline, progress=lambda done, total, text: None):
    """Match integer targets with integer values.

    Returns (groups, statuses): groups maps target number to value numbers.
    """
    rng = random.Random(1)
    groups = {}
    free = set(range(len(values)))
    total = len(targets)
    progress(0, total, "Looking for direct matches")

    # A value equal to a target can always go to that target: anything else
    # that wanted the value could use the target's other group instead.
    by_value = {}
    for i, v in enumerate(values):
        by_value.setdefault(v, []).append(i)
    for t, target in enumerate(targets):
        if by_value.get(target):
            i = by_value[target].pop(0)
            groups[t] = (i,)
            free.discard(i)

    open_targets = [t for t in range(total) if t not in groups]
    settled = False
    if open_targets and free:
        progress(len(groups), total, "Looking for small groups")
        ids = sorted(i for i in free if values[i])
        subset_sums = pairs = None
        if len(ids) <= FULL_ENUMERATION_MAX:
            subset_sums, sums = {}, [(0, 0)]
            wanted = {targets[t] for t in open_targets}
            for i in ids:
                sums += [(s + values[i], m | 1 << i) for s, m in sums]
            for s, m in sums[1:]:
                if s in wanted:
                    subset_sums.setdefault(s, []).append(m)
        else:
            pairs = _pair_table(values, ids)
        options, complete = {}, True
        budget = time.monotonic() + max(0.0, deadline - time.monotonic()) / 3
        for t in open_targets:
            if time.monotonic() > budget:
                complete = False
                break
            options[t], whole = _candidates(
                values, ids, targets[t], pairs, subset_sums,
                5000 if subset_sums is not None else 200)
            complete = complete and whole
        del pairs, subset_sums
        chosen, finished = _pack(options, min(deadline, time.monotonic() + 3))
        settled = complete and finished
        for t, mask in chosen.items():
            groups[t] = tuple(i for i in ids if mask >> i & 1)
            free.difference_update(groups[t])

    def solve(target, ids, seconds):
        limit = min(deadline, time.monotonic() + seconds)
        return solve_one(values, sorted(ids), target, limit, rng)

    # Longer groups, for whatever is still open.
    certain = {}
    if not settled:
        for t in [t for t in open_targets if t not in groups]:
            if time.monotonic() > deadline:
                break
            progress(len(groups), total, "Looking for larger groups")
            left = max(1, total - len(groups))
            share = max(2.0, (deadline - time.monotonic()) / left / 2)
            group, sure = solve(targets[t], free, share)
            if group:
                groups[t] = group
                free.difference_update(group)
            else:
                certain[t] = sure

    # Why is each remaining target open? Ask again with every value allowed.
    statuses = {t: MATCHED for t in groups}
    everything = set(range(len(values)))
    for t in range(total):
        if t in groups:
            continue
        if free == everything and t in certain:
            statuses[t] = IMPOSSIBLE if certain[t] else NOT_FOUND
        elif time.monotonic() > deadline:
            statuses[t] = NOT_FOUND
        else:
            progress(len(groups), total, "Checking open targets")
            group, sure = solve(targets[t], everything, 3)
            statuses[t] = IN_USE if group else IMPOSSIBLE if sure else NOT_FOUND

    # Try to free up values by finding another group for one matched target.
    if not settled:
        repair_until = min(deadline, time.monotonic() + 15)
        for t in [t for t in range(total) if statuses[t] == IN_USE]:
            for u in sorted(groups, key=lambda k: len(groups[k])):
                if time.monotonic() > repair_until:
                    break
                progress(len(groups), total, "Rearranging matches")
                pool = free | set(groups[u])
                first, _ = solve(targets[t], pool, 1)
                if not first:
                    continue
                second, _ = solve(targets[u], pool - set(first), 1)
                if second:
                    groups[t], groups[u] = first, second
                    free = pool - set(first) - set(second)
                    statuses[t] = MATCHED
                    break
    progress(len(groups), total, "Finishing")
    return groups, statuses


# ---------------------------------------------------------------- public API

@dataclass
class Row:
    target: Decimal
    status: str
    parts: list = field(default_factory=list)


@dataclass
class Result:
    rows: list             # one Row per target, in the order entered
    unused: list           # small values left over
    reverse_rows: list     # leftover small values made from open targets
    seconds: float


def find_combinations(targets, small_values, use_negatives=False,
                      time_limit=60, progress=lambda done, total, text: None):
    """Match Decimal targets with Decimal small values."""
    started = time.monotonic()
    deadline = started + time_limit
    if not use_negatives:
        targets = [abs(v) for v in targets]
        small_values = [abs(v) for v in small_values]
    places = max([0] + [-v.as_tuple().exponent for v in (*targets, *small_values)])
    big = [int(v.scaleb(places)) for v in targets]
    small = [int(v.scaleb(places)) for v in small_values]

    groups, statuses = match_all(big, small, deadline, progress)
    rows = [Row(targets[t], statuses[t], [small_values[i] for i in groups.get(t, ())])
            for t in range(len(targets))]
    used = {i for group in groups.values() for i in group}
    unused = [i for i in range(len(small)) if i not in used]
    still_open = [t for t in range(len(big)) if t not in groups]

    reverse_rows = []
    if unused and still_open:
        progress(len(groups), len(targets), "Checking the reverse direction")
        back, back_status = match_all([small[i] for i in unused],
                                      [big[t] for t in still_open],
                                      max(deadline, time.monotonic() + 5))
        reverse_rows = [Row(small_values[i], back_status[k],
                            [targets[still_open[j]] for j in back.get(k, ())])
                        for k, i in enumerate(unused)]
    return Result(rows, [small_values[i] for i in unused], reverse_rows,
                  time.monotonic() - started)
