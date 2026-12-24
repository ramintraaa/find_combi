"""Matching engine for Combination Finder V3 (no user interface code here).

Finds, for every target, a group of small values that adds up to it exactly.
Each small value is used at most once across all targets. Amounts are handled
as whole numbers of the smallest decimal unit, so decimals are always exact.

Matching order (the same as in V2):
1. A small value equal to a target goes to that target.
2. The other targets are handled from top to bottom. Each takes the group that
   uses the topmost small values still free: the first value is used if any
   group with it works, then the second value, and so on.
   With negatives in the list that rule would add long runs of values that
   cancel out. There, a target takes the group that reaches least far down the
   list, and of those the one with the fewest values.

What V3 changes is how a group is searched for, so that long lists and large
amounts still get a proven answer:
- A target takes a run of values from the top and then only has to complete
  the small amount that is left, one step at a time. Each step asks a yes or
  no question ("can this amount still be made from the values below?").
- "Yes" is settled as soon as one way is found, usually after a few dozen
  values. Only "no" needs every value, and its table is only as large as the
  amount that is left, not the target.
- One shared table over all values proves at once which targets no group can
  ever reach.
"""
import random
import re
import time
from bisect import bisect_right
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations
from math import gcd, isqrt

try:  # optional: tables are about nine times quicker and need less memory
    import numpy
except ImportError:
    numpy = None

MATCHED = "matched"
IMPOSSIBLE = "impossible"  # proven: no combination of the small values works
IN_USE = "in_use"          # possible, but only with values other targets use
NOT_FOUND = "not_found"    # search limit reached before an answer was certain

MEET_IN_MIDDLE_MAX = 38        # up to here every subset is covered exactly
SUBSET_SIZE = 36               # sample size for the randomised search
BITSET_BYTES = 600_000_000     # memory allowance for a table that is traced back
TABLE_BYTES = 512_000_000      # largest table for a yes or no question
TABLE_SPEED = 500_000_000      # table bytes times values done in a second
QUICK_TABLE_WORK = 400_000_000 # table bytes times values: under a second
# With numpy a table is changed in place, so one copy is all it needs.
NUMPY_TABLE_BYTES = 2_500_000_000
NUMPY_TABLE_SPEED = 4_000_000_000
NUMPY_TRACE_BYTES = 1_500_000_000  # for the copies kept while tracing back
NUMPY_BLOCK = 1 << 16          # table words handled at a time
SHARED_TABLE_WORK = 20_000_000_000  # most work for the table over all values
HALF_LIMIT = 1 << 19           # most sums to list for one half of the values
HALF_WORK = 3_000_000          # most steps to spend on listing them
FEW_FIT_LIMIT = 1 << 20        # the same when sums above the target are dropped,
FEW_FIT_WORK = 60_000_000      # which is done with quicker steps
SAMPLE_SECONDS = 5             # longest random search for one question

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


def _meet_in_middle(values, ids, target, most_work=None):
    """Check every subset of ids. Returns the topmost group, or None.

    Without negatives, sums above target are dropped on the way, so this also
    covers long lists when only a few values fit into target at a time.
    Raises TooMany if that is still too much, or more than most_work.
    """
    half = len(ids) // 2
    upper, lower = ids[:half], ids[half:]
    if all(values[i] >= 0 for i in ids):
        return _few_fit(values, upper, lower, target, most_work or FEW_FIT_WORK)

    def subset_sums(part):
        # Built from the bottom up, so a higher mask means higher values used.
        sums, masks, work = [0], [0], 0
        for bit, i in enumerate(reversed(part)):
            v, flag = values[i], 1 << bit
            sums += [s + v for s in sums]
            masks += [m | flag for m in masks]
            work += len(sums)
            if len(sums) > HALF_LIMIT or work > HALF_WORK:
                raise TooMany
        return sums, masks

    where = dict(zip(*subset_sums(lower)))
    for total, mask in zip(*map(reversed, subset_sums(upper))):
        other = where.get(target - total)
        if other is not None and (mask or other):
            return _members(upper, mask, lower, other)
    return None


def _members(upper, upper_mask, lower, lower_mask):
    return tuple(i for part, mask in ((upper, upper_mask), (lower, lower_mask))
                 for bit, i in zip(range(len(part) - 1, -1, -1), part) if mask >> bit & 1)


def _few_fit(values, upper, lower, target, most_work):
    """_meet_in_middle for values that are not negative."""
    def sums_of(part):
        # Each entry is a sum and, in its lowest bits, which values make it:
        # the bottom value of part is bit 0, so a higher entry of two with
        # the same sum uses higher values. The list stays sorted.
        width = len(part)
        entries, work = [0], 0
        # Largest first keeps the list short for longer.
        for bit in sorted(range(width), key=lambda b: -values[part[width - 1 - b]]):
            v = values[part[width - 1 - bit]]
            stop = bisect_right(entries, (target - v + 1 << width) - 1)
            add = v << width | 1 << bit
            entries = sorted(entries + [e + add for e in entries[:stop]])
            work += len(entries)
            if len(entries) > FEW_FIT_LIMIT or work > most_work:
                raise TooMany
        return entries

    width = len(lower)
    where = {e >> width: e & (1 << width) - 1 for e in sums_of(lower)}
    width = len(upper)
    best = None
    for e in sums_of(upper):
        mask = e & (1 << width) - 1
        other = where.get(target - (e >> width))
        if other is not None and (mask or other) and (best is None or mask > best[0]):
            best = mask, other
    return _members(upper, *best[:1], lower, best[1]) if best else None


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
    try:
        group = _meet_in_middle(values, sample, rest)
    except TooMany:
        return None
    return tuple(sorted((*base, *group))) if group else None


def _table_fits(values, ids, target):
    size = _bitset_size(values, ids, target) // 8
    return size * 2 * (isqrt(len(ids)) + 2) <= BITSET_BYTES


def _exact_search(values, ids, target):
    """Topmost group or None, whichever method is quick. May raise TooMany."""
    if (target and _table_fits(values, ids, target)
            and _bitset_size(values, ids, target) // 8 * len(ids) <= QUICK_TABLE_WORK):
        return _bitset_search(values, ids, target)
    return _meet_in_middle(values, ids, target, _listing_work(target, len(ids)))


def _listing_work(target, count):
    """How long listing sums may be tried: a fraction of what a table costs."""
    if target // 8 > TABLE_BYTES:
        return FEW_FIT_WORK
    return min(FEW_FIT_WORK, max(200_000, target // 8 * min(count, 64) // 100))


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
    group = None
    if len(ids) <= 600:  # the pair table grows with the square of the list
        group = next(_small_groups(values, ids, _pair_table(values, ids), target), None)
    if not group and len(ids) < SUBSET_SIZE:
        return None, False
    attempts = 0
    while not group and time.monotonic() < deadline:
        if (attempts == 3 and target and _table_fits(values, ids, target)
                and _bitset_size(values, ids, target) // 8 * len(ids) * 2
                < TABLE_SPEED * (deadline - time.monotonic())):
            return _bitset_search(values, ids, target), True
        group = _sampled_search(values, ids, target, rng)
        attempts += 1
    return group, bool(group)


# --------------------------------------------------- tables for long lists

def _add_to_table(table, v, reach):
    """Add v to every sum in a numpy table, for sums up to reach."""
    skip, shift = divmod(v, 64)
    back, shift = numpy.uint64(64 - shift), numpy.uint64(shift)
    # From the top down, so that every word is read before it is changed.
    for end in range(reach // 64 + 1, skip, -NUMPY_BLOCK):
        start = max(skip, end - NUMPY_BLOCK)
        part = table[start - skip:end - skip] << shift
        if shift:
            carry = table[max(start - skip - 1, 0):end - skip - 1] >> back
            part[len(part) - len(carry):] |= carry
        table[start:end] |= part


def _in_table(table, amount):
    return amount >= 0 and int(table[amount // 64]) >> amount % 64 & 1


def _table_reach(amounts, rest, deadline):
    """Can rest be made from the positive amounts? Stops at the first yes.

    Returns (True, False or None if the time ran out, amounts looked at).
    The table has one bit for every sum up to rest.
    """
    if numpy:
        try:
            table = numpy.zeros(rest // 64 + 1, numpy.uint64)
        except MemoryError:
            return None, 0
        table[0] = 1
        reach = 0
        for k, v in enumerate(amounts, 1):
            reach = min(reach + v, rest)
            _add_to_table(table, v, reach)
            if _in_table(table, rest):
                return True, k
            if (rest > 8_000_000 or not k % 64) and time.monotonic() > deadline:
                return None, k
        return False, len(amounts)
    window = (1 << rest + 1) - 1
    bits = 1
    for k, v in enumerate(amounts, 1):
        bits |= bits << v & window
        if bits >> rest:
            return True, k
        if (rest > 800_000 or not k % 64) and time.monotonic() > deadline:
            return None, k
    return False, len(amounts)


def _table_trace(amounts, rest):
    """Topmost positions in amounts (listed top to bottom) that make rest.

    rest must be reachable. Returns None if there is not enough memory to
    do this with numpy tables. The amounts go into the table from the
    bottom up; a decision about a value needs the table of the values below
    it, so some tables are kept and the others are worked out again.
    """
    words = rest // 64 + 1
    allowed = NUMPY_TRACE_BYTES // (words * 8)
    count = len(amounts)
    keep = next((k for k in range(min(count, allowed), 0, -1)
                 if k + (-(-count // k) - 1).bit_length() < allowed), 0)
    if not numpy or not keep:
        return None
    order = amounts[::-1]
    reach = [0]
    for v in order:
        reach.append(min(reach[-1] + v, rest))
    chosen = []

    def decide(low, high, table, goal):
        """Decide order[low:high] from the top, given the table below low."""
        if high - low > keep:
            middle = (low + high) // 2
            upper = table.copy()
            for k in range(low, middle):
                _add_to_table(upper, order[k], reach[k + 1])
            goal = decide(middle, high, upper, goal)
            del upper
            return decide(low, middle, table, goal)
        tables = [table]
        for k in range(low, high - 1):
            tables.append(tables[-1].copy())
            _add_to_table(tables[-1], order[k], reach[k + 1])
        for k in range(high - 1, low - 1, -1):
            if _in_table(tables.pop(), goal - order[k]):
                chosen.append(count - 1 - k)
                goal -= order[k]
        return goal

    try:
        table = numpy.zeros(words, numpy.uint64)
        table[0] = 1
        decide(0, count, table, rest)
    except MemoryError:
        return None
    return chosen


def _reachable(values, pool, rest, deadline, rng, listed=False):
    """Can rest be made from pool? All values are positive.

    Returns (answer, group, topmost). answer is True, False if it is proven
    that it cannot, or None if the time ran out first. group is a group that
    makes rest, if one was noted, and topmost says that it is the topmost one.
    listed says that _meet_in_middle was already tried.
    """
    pool = [i for i in pool if values[i] <= rest]
    total = sum(values[i] for i in pool)
    if rest <= 0 or rest > total:
        return False, None, False
    if rest == total:
        return True, tuple(pool), False
    everything = pool
    # Choosing what to leave out is the same question with a smaller amount.
    flipped = total - rest < rest
    if flipped:
        rest = total - rest
        pool = [i for i in pool if values[i] <= rest]
        if rest > sum(values[i] for i in pool):
            return False, None, False
    unit = gcd(*(values[i] for i in pool))
    if rest % unit:
        return False, None, False
    small = {i: values[i] // unit for i in pool}
    rest //= unit

    def answer(group):
        if group is None:
            return False, None, False
        if flipped:
            group = set(group)
            return True, tuple(i for i in everything if i not in group), False
        return True, tuple(sorted(group)), False

    size = rest // 8
    most, speed = ((NUMPY_TABLE_BYTES, NUMPY_TABLE_SPEED) if numpy
                   else (TABLE_BYTES, TABLE_SPEED))
    if size * len(pool) > QUICK_TABLE_WORK:
        # The table would take a while. One found group settles it sooner,
        # and so does a list of all sums if only a few values fit into rest.
        for _ in range(3 if len(pool) >= SUBSET_SIZE else 0):
            group = _sampled_search(small, pool, rest, rng)
            if group:
                return answer(group)
        if flipped or not listed:
            try:
                return answer(_meet_in_middle(small, pool, rest,
                                              _listing_work(rest, len(pool))))
            except TooMany:
                pass
        # No table if it is too large, or far from done in the time left.
        left = deadline - time.monotonic()
        if size > most or size * len(pool) > 2 * speed * left:
            limit = min(deadline, time.monotonic() + SAMPLE_SECONDS)
            while len(pool) >= SUBSET_SIZE and time.monotonic() < limit:
                group = _sampled_search(small, pool, rest, rng)
                if group:
                    return answer(group)
            return None, None, False

    # A table of every amount up to rest that can be made. The values go in
    # one by one, in any order, and a "yes" stops it early.
    order = pool[:]
    rng.shuffle(order)
    found, steps = _table_reach([small[i] for i in order], rest, deadline)
    if found and steps > len(pool) // 4 and not flipped:
        # Groups are rare here, so the next steps would take as long again.
        # Tracing one table back gives the topmost group now.
        places = _table_trace([small[i] for i in pool], rest)
        if places is not None:
            return True, tuple(pool[k] for k in places), True
        if _table_fits(small, pool, rest):
            return True, _bitset_search(small, pool, rest), True
    return found, None, False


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
    # chosen is the part of the answer that is settled. possible says that
    # the rest can be completed from ids. spare is any complete group found
    # on the way: the answer if the time runs out, but not proven topmost.
    chosen, certain, possible, asked, spare = [], True, False, False, None

    def give_up():
        if spare or not possible:
            return spare, False
        # A group exists but none was noted. Take a moment to find one.
        pool = _useful(values, ids, target)
        limit = time.monotonic() + 3
        while len(pool) >= SUBSET_SIZE and time.monotonic() < limit:
            group = _sampled_search(values, pool, target, rng)
            if group:
                return (*chosen, *group), False
        return None, False

    while True:
        ids = _useful(values, ids, target)
        # Take as long a run from the top as possible, then complete it. The
        # value after the run is left out and the amount that remains must
        # come from the values below it. A longer run leaves a smaller
        # amount, which is quicker to search.
        starts = [0]
        for i in ids:
            if starts[-1] + values[i] > target:
                break
            starts.append(starts[-1] + values[i])
        ruled_out = True  # no run tried so far can be part of a group
        for count in range(len(starts) - 1, -1, -1):
            rest = target - starts[count]
            if not rest:
                return (*chosen, *ids[:count]), certain
            if time.monotonic() > deadline:
                return give_up()
            pool = _useful(values, ids[count + 1:], rest)
            if possible and ruled_out and not count:
                # A group exists and none has the top value, so it is made
                # of the values below it.
                ids = pool
                break
            if not pool:
                continue
            unit = gcd(*(values[i] for i in pool))
            if rest % unit or rest > sum(values[i] for i in pool):
                continue
            small = {i: values[i] // unit for i in pool}
            try:
                group = _exact_search(small, pool, rest // unit)
            except TooMany:
                group = TooMany
            if group is None:
                continue
            if group is not TooMany:
                return (*chosen, *ids[:count], *group), certain
            if not asked:
                # The quick ways are used up. Before the slow one, see if
                # there is any group at all, which often gives a spare too.
                asked = True
                possible, group, topmost = _reachable(values, ids, target, deadline, rng)
                if possible is False:
                    return None, True
                if topmost:
                    return (*chosen, *group), certain
                if group:
                    spare = (*chosen, *group)
            found, group, topmost = _reachable(values, pool, rest, deadline, rng, True)
            if topmost:
                return (*chosen, *ids[:count], *group), certain
            if found:
                chosen += ids[:count]
                possible, asked = True, True
                if group:
                    spare = (*chosen, *group)
                ids, target = pool, rest
                break
            if found is None:
                certain = ruled_out = False
        else:
            if possible or not certain:
                return give_up()
            return None, True


# -------------------------------------------------------------- many targets

def _shared_table(values, amounts, seconds):
    """One table over all values, for amounts that no group can ever reach.

    Returns (bits, unit, most): bit k says that k * unit can be made, for
    amounts up to most. The table is kept small enough to be built in about
    the given number of seconds, so it may not cover the largest amounts.
    """
    values = [v for v in values if v]
    if not values or min(values) < 0:
        return 0, 1, -1
    unit = gcd(*values)
    work = min(SHARED_TABLE_WORK, int(max(seconds, 0.5) * TABLE_SPEED))
    size = min(TABLE_BYTES, work // len(values)) * 8 * unit
    most = max((a for a in amounts if 0 < a <= size), default=-1)
    if most < 0:
        return 0, 1, -1
    window = (1 << most // unit + 1) - 1
    bits = 1
    for v in values:
        if v <= most:
            bits |= bits << v // unit & window
    return bits, unit, most


def match_all(targets, values, deadline, progress=lambda done, text, target=None: None,
              extra=0.0):
    """Match integer targets with integer values.

    Returns (groups, statuses, unsure): groups maps target number to value
    numbers, and unsure holds matched targets whose group is correct but not
    proven to be the topmost one. progress gets the number of matches so far,
    the current step and, if there is one, the number of the current target.
    Targets that ran out of time get up to extra seconds after the deadline
    for a quick search that takes any group.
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
    most = -1  # the shared table is built when the first target stays open

    def never(target):
        """True if it is proven that no group of the values makes target."""
        return 0 < target <= most and not (target % unit == 0 and bits >> target // unit & 1)

    open_targets, late = [], []
    for k, t in enumerate(waiting):
        if never(targets[t]):
            statuses[t] = IMPOSSIBLE
            continue
        now = time.monotonic()
        if now > deadline:
            late.append(t)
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
        elif not sure:
            late.append(t)
        elif len(free) == len(values):
            statuses[t] = IMPOSSIBLE
        else:
            open_targets.append(t)
            if most < 0:
                bits, unit, most = _shared_table(
                    values, [targets[w] for w in waiting[k:]],
                    (deadline - time.monotonic()) / 20)
                most = max(most, 0)

    # The time ran out for these. Any group is better than none.
    deadline = max(deadline, time.monotonic()) + extra
    for k, t in enumerate(late):
        now = time.monotonic()
        if now < deadline:
            progress(len(groups), "Looking for any group for", t)
            free = [i for i in everything if i not in used]
            group, _ = _find_any(values, free, targets[t],
                                 now + (deadline - now) / (len(late) - k), rng)
            if group:
                groups[t] = group
                statuses[t] = MATCHED
                used.update(group)
                unsure.add(t)
                continue
        open_targets.append(t)

    # Why are these open? Ask again with every value allowed.
    signed = any(v < 0 for v in values)
    for t in open_targets:
        statuses[t] = NOT_FOUND
        if 0 < targets[t] <= most:  # the shared table has the answer
            statuses[t] = IMPOSSIBLE if never(targets[t]) else IN_USE
        elif time.monotonic() < deadline:
            progress(len(groups), "Checking why there is no match for", t)
            limit = min(deadline, time.monotonic() + 3)
            if signed or targets[t] <= 0:
                group, sure = _find_any(values, everything, targets[t], limit, rng)
                found = bool(group) or (False if sure else None)
            else:
                found = _reachable(values, [i for i in everything if values[i]],
                                   targets[t], limit, rng)[0]
            statuses[t] = IN_USE if found else NOT_FOUND if found is None else IMPOSSIBLE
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
                      time_limit=300, progress=lambda done, total, text: None):
    """Match Decimal targets with Decimal small values.

    progress gets the number of matches, the number of targets and a text that
    names the target being worked on.
    """
    started = time.monotonic()
    # The last tenth is for targets that would otherwise end without a match.
    deadline, extra = started + time_limit * 0.9, time_limit * 0.1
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

    groups, statuses, unsure = match_all(big, small, deadline, report, extra)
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
                                         max(deadline + extra, time.monotonic() + 5), report_reverse)
        reverse_rows = [Row(small_values[i], back_status[k],
                            [targets[still_open[j]] for j in back.get(k, ())])
                        for k, i in enumerate(unused)]
    return Result(rows, [small_values[i] for i in unused], reverse_rows,
                  time.monotonic() - started)
