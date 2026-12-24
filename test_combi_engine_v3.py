import random
import time
import unittest
from collections import Counter
from decimal import Decimal as D
from itertools import combinations
from unittest import mock

import combi_engine_v3 as engine
from combi_engine_v3 import IMPOSSIBLE, IN_USE, MATCHED, find_combinations, parse_amount


def dec(*items):
    return [D(str(x)) for x in items]


class ParseTests(unittest.TestCase):
    def test_accepted_formats(self):
        for text, want in {"12.50": "12.50", " 1,234,567.89 ": "1234567.89", "-5": "-5",
                           "(100.25)": "-100.25", "100-": "-100", ".5": "0.5",
                           "12,34,567": "1234567", "+7": "7"}.items():
            self.assertEqual(parse_amount(text), D(want), text)

    def test_rejected_formats(self):
        # "12,50" must not silently turn into 1250.
        for text in ("abc", "12,50", "1.2.3", "", "-", ".", "1e5", "NaN", "--5"):
            with self.assertRaises(ValueError, msg=text):
                parse_amount(text)

    def test_lines(self):
        amounts, errors = engine.parse_lines("1.5\n   \nx\n2\t3\n")
        self.assertEqual(amounts, dec(1.5, 2, 3))
        self.assertEqual(errors, [(3, "x")])


class MatchTests(unittest.TestCase):
    def check(self, result, targets, small, use_negatives=False):
        """Sums are exact and no small value is used twice."""
        fix = (lambda v: v) if use_negatives else abs
        used = Counter(result.unused)
        for row, target in zip(result.rows, targets, strict=True):
            self.assertEqual(row.target, fix(target))
            self.assertEqual(row.status == MATCHED, bool(row.parts))
            if row.parts:
                self.assertEqual(sum(row.parts), row.target)
            used.update(row.parts)
        self.assertEqual(used, Counter(map(fix, small)))
        return sum(r.status == MATCHED for r in result.rows)

    def test_decimals_are_exact(self):
        result = find_combinations(dec("0.3"), dec("0.1", "0.2", "5"))
        self.assertEqual(result.rows[0].parts, dec("0.1", "0.2"))

    def test_v1_missed_match(self):
        t, s = dec(10, 7), dec(7, 3, 10)
        self.assertEqual(self.check(find_combinations(t, s), t, s), 2)

    def test_repeated_targets_each_get_a_row(self):
        t, s = dec(10, 10), dec(6, 4, 7, 3)
        self.assertEqual(self.check(find_combinations(t, s), t, s), 2)

    def test_negative_modes(self):
        t, s = dec(70), dec(100, -30)
        self.assertEqual(find_combinations(t, s).rows[0].status, IMPOSSIBLE)
        self.assertEqual(find_combinations(t, s, use_negatives=True).rows[0].parts, s)
        self.assertEqual(find_combinations(dec(-130), s).rows[0].parts, dec(100, 30))

    def test_reverse_uses_each_large_value_once(self):
        result = find_combinations(dec(6, 4), dec(10, 10))
        self.assertEqual([r.status for r in result.reverse_rows], [MATCHED, IN_USE])

    def test_progress_names_the_target(self):
        steps = []
        find_combinations(dec(5, "1500.50", 9), dec(5, 1500, "0.50", 2, 3, 4, 7),
                          progress=lambda *step: steps.append(step))
        self.assertIn((1, 3, "Processing target 2 of 3: 1,500.50"), steps)
        self.assertIn((2, 3, "Processing target 3 of 3: 9"), steps)

    def test_empty_and_zero(self):
        self.assertEqual(find_combinations([], dec(1)).rows, [])
        self.assertEqual(find_combinations(dec(1), []).rows[0].status, IMPOSSIBLE)
        self.assertEqual(find_combinations(dec(0), dec(1, 2)).rows[0].status, IMPOSSIBLE)
        self.assertEqual(find_combinations(dec(0), dec(2, -2), True).rows[0].status, MATCHED)

    def test_exact_match_then_upper_values(self):
        for targets, small, want in (
            ([10], [1, 5, 5, 9], [[1, 9]]),           # the top value is used if it can be
            ([10], [6, 4, 10], [[10]]),               # an exact match comes first
            ([10], [7, 1, 2, 8, 3], [[7, 1, 2]]),     # even if a shorter group exists
            ([10, 7], [7, 3, 10], [[10], [7]]),
            ([9, 9], [4, 5, 5, 4], [[4, 5], [5, 4]]),
        ):
            result = find_combinations(dec(*targets), dec(*small))
            self.assertEqual([r.parts for r in result.rows], [dec(*w) for w in want])

    def test_against_brute_force(self):
        """Small cases must follow the matching order exactly."""
        rng = random.Random(4)
        for case in range(600):
            signed = case % 2 == 1
            low = -15 if signed else 1
            small = [rng.randint(low, 25) for _ in range(rng.randint(1, 9))]
            targets = [rng.randint(low, 45) for _ in range(rng.randint(1, 4))]
            free = list(range(len(small)))
            want = [None] * len(targets)
            for t, target in enumerate(targets):
                hit = next((i for i in free if small[i] == target), None)
                if hit is not None:
                    want[t] = (hit,)
                    free.remove(hit)

            def groups(ids):
                negatives = any(small[i] < 0 for i in ids)
                return sorted((c for n in range(1, len(ids) + 1)
                               for c in combinations(ids, n)
                               if sum(small[i] for i in c) == target),
                              key=lambda c: (c[-1], len(c), c) if negatives else c)

            for t, target in enumerate(targets):
                if want[t] is None:
                    usable = [i for i in free if small[i]]
                    want[t] = next(iter(groups(usable)), ())
                    free = [i for i in free if i not in want[t]]
            t, s = dec(*targets), dec(*small)
            result = find_combinations(t, s, use_negatives=signed)
            self.check(result, t, s, signed)
            self.assertEqual([r.parts for r in result.rows],
                             [[s[i] for i in w] for w in want], (targets, small))
            for row, target in zip(result.rows, targets):
                possible = bool(groups(range(len(small))))
                self.assertEqual(row.status == IMPOSSIBLE, not possible)

    def test_large_amounts_keep_the_same_order(self):
        """Amounts too large for a quick table use the step by step route."""
        rng = random.Random(8)
        for case in range(12):
            values = [rng.randint(1, 30_000) for _ in range(60)]
            ids, target = list(range(60)), sum(values[20:45])
            want = engine._bitset_search(values, ids, target)
            # Each setting closes some of the quicker routes.
            settings = {"QUICK_TABLE_WORK": 0}
            if case % 2:
                settings["FEW_FIT_LIMIT"] = 0
            if case % 3 == 0:
                settings["numpy"] = None
            if case % 4 == 0:
                settings["NUMPY_TRACE_BYTES"] = settings["BITSET_BYTES"] = 0
            with mock.patch.multiple(engine, **settings):
                got = engine.solve_topmost(
                    values, ids, target, time.monotonic() + 50, random.Random(1))
            self.assertEqual(got, (want, True), settings)

    def test_tables_agree(self):
        rng = random.Random(6)
        for case in range(400):
            amounts = [rng.randint(1, rng.choice((9, 300, 5000)))
                       for _ in range(rng.randint(1, 40))]
            rest = rng.randint(1, sum(amounts))
            ids = list(range(len(amounts)))
            want = engine._bitset_search(amounts, ids, rest)
            with mock.patch.object(engine, "NUMPY_BLOCK", rng.choice((1, 3, 1 << 16))):
                found = engine._table_reach(amounts, rest, time.monotonic() + 50)[0]
                with mock.patch.object(engine, "numpy", None):
                    plain = engine._table_reach(amounts, rest, time.monotonic() + 50)[0]
                self.assertEqual((found, plain), (want is not None,) * 2)
                if want and engine.numpy:
                    # Little memory makes it work tables out again.
                    memory = (rest // 64 + 1) * 8 * rng.choice((12, 20, 100))
                    with mock.patch.object(engine, "NUMPY_TRACE_BYTES", memory):
                        self.assertEqual(tuple(engine._table_trace(amounts, rest)), want)

    def test_search_methods_agree(self):
        rng = random.Random(9)
        for case in range(300):
            low = -40 if case % 2 else 1
            values = [rng.randint(low, 60) or 1 for _ in range(rng.randint(1, 11))]
            target = rng.randint(1, 250)
            ids = list(range(len(values)))
            want = any(sum(c) == target for n in range(1, len(values) + 1)
                       for c in combinations(values, n))
            found = [method(values, ids, target)
                     for method in (engine._meet_in_middle, engine._bitset_search)]
            self.assertEqual(*found)
            for group in found:
                self.assertEqual(group is not None, want)
                if group:
                    self.assertEqual(sum(values[i] for i in group), target)
                    self.assertEqual(len(set(group)), len(group))

    def test_large_lists_are_quick(self):
        rng = random.Random(2)
        for count, targets_wanted, signed in ((100, 1, False), (150, 15, False), (150, 15, True)):
            small = [D(rng.randint(1000, 9_999_999)) / 100 for _ in range(count)]
            if signed:
                small = [-v if rng.random() < 0.2 else v for v in small]
            order = small[:]
            rng.shuffle(order)
            size = count // targets_wanted // 2
            targets = [sum(order[k * size:(k + 1) * size]) for k in range(targets_wanted)]
            started = time.monotonic()
            result = find_combinations(targets, small, use_negatives=signed)
            self.assertLess(time.monotonic() - started, 60)
            # The fixed order can leave some targets open, but not most of them.
            self.assertGreater(self.check(result, targets, small, signed), targets_wanted / 2)


if __name__ == "__main__":
    unittest.main()
