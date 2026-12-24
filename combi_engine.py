"""Matching engine for Combination Finder V2 (no user interface code here).

Finds, for every target, a group of small values that adds up to it exactly.
Each small value is used at most once across all targets. Amounts are handled
as whole numbers of the smallest decimal unit, so decimals are always exact.

Matching order:
1. A small value equal to a target goes to that target.
2. The other targets are handled from top to bottom. Each takes the group that
   uses the topmost small values still free: the first value is used if any
   group with it works, then the second value, and so on.
   With negatives in the list that rule would add long runs of values that
   cancel out. There, a target takes the group that reaches least far down the
   list, and of those the one with the fewest values.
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

MEET_IN_MIDDLE_MAX = 38        # up to here every subset is covered exactly
SUBSET_SIZE = 36               # sample size for the randomised search
BITSET_BYTES = 400_000_000     # memory allowance for the reachable-sums table
QUICK_TABLE_WORK = 200_000_000 # table bytes times values: about 0.1 seconds
HALF_LIMIT = 1 << 19           # most sums to list for one half of the values
HALF_WORK = 3_000_000          # most steps to spend on listing them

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


def _small_groups(values, ids, pairs, target):
    """Yield groups of up to four ids that hit target, covering every case."""
    for i in ids:
        if values[i] == target:
            yield (i,)
    yield from pairs.get(target, ())
    for i in ids:
        for pair in pairs.get(target - values[i], ()):
            if i not in pair:
                yield (i, *pair)
    for total, lefts in pairs.items():
        rights = pairs.get(target - total)
        if rights and total <= target - total:
            for a, b in lefts:
                for c, d in rights:
                    if a != c and a != d and b != c and b != d:
                        yield (a, b, c, d)


class TooMany(Exception):
    """There are too many sums to list them all."""


def _meet_in_middle(values, ids, target):
    """Check every subset of ids. Returns the topmost group, or None.

    Without negatives, sums above target are dropped on the way, so this also
    covers long lists when only a few values fit into target at a time.
    Raises TooMany if that is still too much.
    """
    prune = all(values[i] >= 0 for i in ids)

    def subset_sums(part):
        # Built from the bottom up, so a higher mask means higher values used.
        sums, masks, work = [0], [0], 0
        for bit, i in enumerate(reversed(part)):
            v, flag = values[i], 1 << bit
            if prune:
                kept = [k for k, s in enumerate(sums) if s + v <= target]
                sums += [sums[k] + v for k in kept]
                masks += [masks[k] | flag for k in kept]
            else:
                sums += [s + v for s in sums]
                masks += [m | flag for m in masks]
            work += len(sums)
            if len(sums) > HALF_LIMIT or work > HALF_WORK:
                raise TooMany
        return sums, masks

    def members(part, mask):
        return [i for bit, i in enumerate(reversed(part)) if mask >> bit & 1]

    half = len(ids) // 2
    upper, lower = ids[:half], ids[half:]
    where = dict(zip(*subset_sums(lower)))
    for total, mask in zip(*map(reversed, subset_sums(upper))):
        other = where.get(target - total)
        if other is not None and (mask or other):
            return tuple(sorted(members(upper, mask) + members(lower, other)))
    return None


def _bitset_size(values, ids, target):
    return target - 2 * sum(values[i] for i in ids if values[i] < 0) + 1


def _bitset_search(values, ids, target):
    """Exact search over all reachable sums (target > 0).

    Returns the topmost group, or None. Values are added from the bottom up,
    so tracing back meets the top value first and can prefer to use it. Bit k of the table means "a sum of k + low can be made". Only some steps are
    kept, and the ones in between are recomputed when tracing back.
    """
    order = ids[::-1]
    low = sum(values[i] for i in ids if values[i] < 0)
    window = (1 << _bitset_size(values, ids, target)) - 1

    def step(bits, v):
        return bits | ((bits << v) & window if v > 0 else bits >> -v)

    goal = target - low
    stride = isqrt(len(order)) + 1
    bits, saved = 1 << -low, {}
    for k, i in enumerate(order):
        if k % stride == 0:
            saved[k] = bits
        bits = step(bits, values[i])
    if not bits >> goal & 1:
        return None

    chosen = []
    for start in range((len(order) - 1) // stride * stride, -1, -stride):
        end = min(start + stride, len(order))
        tables = [saved.pop(start)]
        for k in range(start, end - 1):
            tables.append(step(tables[-1], values[order[k]]))
        for k in range(end - 1, start - 1, -1):
            before = goal - values[order[k]]
            if before >= 0 and tables[k - start] >> before & 1:
                chosen.append(order[k])
                goal = before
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


def _table_fits(values, ids, target):
    size = _bitset_size(values, ids, target) // 8
    return size * 2 * (isqrt(len(ids)) + 2) <= BITSET_BYTES


def _exact_search(values, ids, target):
    """Topmost group or None, whichever method is quick. May raise TooMany."""
    if (target and _table_fits(values, ids, target)
            and _bitset_size(values, ids, target) // 8 * len(ids) <= QUICK_TABLE_WORK):
        return _bitset_search(values, ids, target)
    return _meet_in_middle(values, ids, target)


def _useful(values, ids, target):
    """Drop values that cannot be part of any group for target (>= 0)."""
    ids = [i for i in ids if values[i]]
    if all(values[i] > 0 for i in ids):
        ids = [i for i in ids if values[i] <= target]
    return ids


def _find_any(values, ids, target, deadline, rng):
    """Find any group for target. Returns (group or None, certain)."""
    if target < 0:
        values, target = [-v for v in values], -target
    ids = _useful(values, ids, target)
    if target > sum(values[i] for i in ids if values[i] > 0) or not ids:
        return None, True
    if target % gcd(*(values[i] for i in ids)):
        return None, True
    try:
        return _exact_search(values, ids, target), True
    except TooMany:
        pass
    group = next(_small_groups(values, ids, _pair_table(values, ids), target), None)
    attempts = 0
    while not group and time.monotonic() < deadline:
        if attempts == 3 and target and _table_fits(values, ids, target):
            return _bitset_search(values, ids, target), True
        group = _sampled_search(values, ids, target, rng)
        attempts += 1
    return group, bool(group)


def _fewest(values, ids, target):
    """Check every subset of ids. Returns the smallest group, or None."""
    def subset_sums(part):
        sums = [(0, 0, 0)]
        for bit, i in enumerate(reversed(part)):
            sums += [(s + values[i], n + 1, m | 1 << bit) for s, n, m in sums]
        return sums

    half = len(ids) // 2
    upper, lower = ids[:half], ids[half:]
    where = {}
    for total, count, mask in subset_sums(lower):
        if total not in where or count <= where[total][0]:
            where[total] = count, mask
    best = None
    for total, count, mask in reversed(subset_sums(upper)):
        count2, mask2 = where.get(target - total, (0, None))
        if mask2 is not None and count + count2 and (best is None or count + count2 < best[0]):
            best = count + count2, mask, mask2
    if best is None:
        return None
    return tuple(sorted(i for part, mask in ((upper, best[1]), (lower, best[2]))
                        for bit, i in enumerate(reversed(part)) if mask >> bit & 1))


def _nearest_top(values, ids, target, deadline, rng):
    """solve_topmost for lists with negatives: the shortest start that works."""
    certain = True

    def search(count):
        nonlocal certain
        limit = min(deadline, time.monotonic() + 2)
        group, sure = _find_any(values, ids[:count], target, limit, rng)
        certain = certain and sure
        return group

    low, high = 0, 8
    while not (group := search(high)):
        if high >= len(ids):
            return None, certain
        low, high = high, high * 2
    high = min(high, len(ids))
    while high - low > 1:
        middle = (low + high) // 2
        shorter = search(middle)
        if shorter:
            high, group = middle, shorter
        else:
            low = middle
    if high <= MEET_IN_MIDDLE_MAX:
        return _fewest(values, ids[:high], target), certain
    return group, False


def solve_topmost(values, ids, target, deadline, rng):
    """Find the group for target that uses the topmost values.

    ids must be in list order. Returns (group or None, certain). For a group,
    certain means it is proven to be the right one by the matching order; for
    None, it means no group exists.
    """
    ids = [i for i in ids if values[i]]
    if any(values[i] < 0 for i in ids):
        return _nearest_top(values, ids, target, deadline, rng)
    if target <= 0:
        return None, True
    chosen, certain, fallback = [], True, None
    while True:
        ids = _useful(values, ids, target)
        # Take as long a run from the top as possible, then complete it. A
        # longer run leaves a smaller amount, which is quicker to search.
        starts = [0]
        for i in ids:
            if starts[-1] + values[i] > target:
                break
            starts.append(starts[-1] + values[i])
        for tries, count in enumerate(range(len(starts) - 1, -1, -1)):
            rest = target - starts[count]
            if not rest:
                return (*chosen, *ids[:count]), certain
            if tries == 2 and not chosen:
                group, sure = _find_any(values, ids, target, deadline, rng)
                if not group:
                    return None, sure
                fallback = group
            if time.monotonic() > deadline:
                return (*chosen, *fallback) if fallback else None, False
            pool = _useful(values, ids[count:], rest)
            if not pool:
                continue
            unit = gcd(*(values[i] for i in pool))
            if rest % unit or rest > sum(values[i] for i in pool):
                continue
            small = {i: values[i] // unit for i in pool}
            try:
                group = _exact_search(small, pool, rest // unit)
            except TooMany:
                pass
            else:
                if group:
                    return (*chosen, *ids[:count], *group), certain
                continue
            limit = min(deadline, time.monotonic() + 2)
            group, sure = _find_any(values, pool, rest, limit, rng)
            if group:
                chosen += ids[:count]
                fallback = group
                # The next value is too big or was just ruled out.
                ids, target = ids[count + 1:], rest
                break
            certain = certain and sure
        else:
            if fallback:  # only reached if a search above ran out of time
                return (*chosen, *fallback), False
            return None, certain


# -------------------------------------------------------------- many targets

def match_all(targets, values, deadline, progress=lambda done, text, target=None: None):
    """Match integer targets with integer values.

    Returns (groups, statuses, unsure): groups maps target number to value
    numbers, and unsure holds matched targets whose group is correct but not
    proven to be the topmost one. progress gets the number of matches so far,
    the current step and, if there is one, the number of the current target.
    """
    rng = random.Random(1)
    groups, statuses, unsure = {}, {}, set()
    total = len(targets)
    progress(0, "Looking for exact matches")
    by_value = {}
    for i, v in enumerate(values):
        by_value.setdefault(v, []).append(i)
    for t, target in enumerate(targets):
        if by_value.get(target):
            groups[t] = (by_value[target].pop(0),)
            statuses[t] = MATCHED

    everything = list(range(len(values)))
    used = {i for group in groups.values() for i in group}
    waiting = [t for t in range(total) if t not in groups]
    open_targets = []
    for k, t in enumerate(waiting):
        now = time.monotonic()
        if now > deadline:
            statuses[t] = NOT_FOUND
            continue
        progress(len(groups), "Processing", t)
        # A hard target may use a good part of the time, but not all of it.
        share = max(2.0, (deadline - now) / min(4, len(waiting) - k))
        free = [i for i in everything if i not in used]
        group, sure = solve_topmost(values, free, targets[t],
                                    min(deadline, now + share), rng)
        if group:
            groups[t] = group
            statuses[t] = MATCHED
            used.update(group)
            if not sure:
                unsure.add(t)
        elif len(free) == len(values):
            statuses[t] = IMPOSSIBLE if sure else NOT_FOUND
        else:
            open_targets.append(t)

    # Why are these open? Ask again with every value allowed.
    for t in open_targets:
        statuses[t] = NOT_FOUND
        if time.monotonic() < deadline:
            progress(len(groups), "Checking why there is no match for", t)
            group, sure = _find_any(values, everything, targets[t],
                                    min(deadline, time.monotonic() + 3), rng)
            statuses[t] = IN_USE if group else IMPOSSIBLE if sure else NOT_FOUND
    return groups, statuses, unsure


# ---------------------------------------------------------------- public API

@dataclass
class Row:
    target: Decimal
    status: str
    parts: list = field(default_factory=list)
    topmost: bool = True   # False if time ran out before this was certain


@dataclass
class Result:
    rows: list             # one Row per target, in the order entered
    unused: list           # small values left over
    reverse_rows: list     # leftover small values made from open targets
    seconds: float


def find_combinations(targets, small_values, use_negatives=False,
                      time_limit=60, progress=lambda done, total, text: None):
    """Match Decimal targets with Decimal small values.

    progress gets the number of matches, the number of targets and a text that
    names the target being worked on.
    """
    started = time.monotonic()
    deadline = started + time_limit
    if not use_negatives:
        targets = [abs(v) for v in targets]
        small_values = [abs(v) for v in small_values]
    places = max([0] + [-v.as_tuple().exponent for v in (*targets, *small_values)])
    big = [int(v.scaleb(places)) for v in targets]
    small = [int(v.scaleb(places)) for v in small_values]

    def report(done, step, t=None):
        if t is not None:
            step += f" target {t + 1} of {len(targets)}: {targets[t]:,f}"
        progress(done, len(targets), step)

    groups, statuses, unsure = match_all(big, small, deadline, report)
    rows = [Row(targets[t], statuses[t], [small_values[i] for i in groups.get(t, ())],
                t not in unsure)
            for t in range(len(targets))]
    used = {i for group in groups.values() for i in group}
    unused = [i for i in range(len(small)) if i not in used]
    still_open = [t for t in range(len(big)) if t not in groups]

    reverse_rows = []
    if unused and still_open:
        def report_reverse(_done, step, k=None):
            step = "Checking the reverse direction"
            if k is not None:
                step += (f", unused smaller value {k + 1} of {len(unused)}: "
                         f"{small_values[unused[k]]:,f}")
            progress(len(groups), len(targets), step)

        back, back_status, _ = match_all([small[i] for i in unused],
                                         [big[t] for t in still_open],
                                         max(deadline, time.monotonic() + 5), report_reverse)
        reverse_rows = [Row(small_values[i], back_status[k],
                            [targets[still_open[j]] for j in back.get(k, ())])
                        for k, i in enumerate(unused)]
    return Result(rows, [small_values[i] for i in unused], reverse_rows,
                  time.monotonic() - started)
