import random
import time
import unittest
from collections import Counter
from decimal import Decimal as D
from itertools import combinations

import combi_engine as engine
from combi_engine import IMPOSSIBLE, IN_USE, MATCHED, find_combinations, parse_amount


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

    def test_empty_and_zero(self):
        self.assertEqual(find_combinations([], dec(1)).rows, [])
        self.assertEqual(find_combinations(dec(1), []).rows[0].status, IMPOSSIBLE)
        self.assertEqual(find_combinations(dec(0), dec(1, 2)).rows[0].status, IMPOSSIBLE)
        self.assertEqual(find_combinations(dec(0), dec(2, -2), True).rows[0].status, MATCHED)

    def test_against_brute_force(self):
        """Small cases must match as many targets as is possible at all."""
        rng = random.Random(4)
        for case in range(400):
            signed = case % 2 == 1
            low = -15 if signed else 1
            small = [rng.randint(low, 25) for _ in range(rng.randint(1, 8))]
            targets = [rng.randint(low, 45) for _ in range(rng.randint(1, 4))]
            sums = {}
            for n in range(1, len(small) + 1):
                for c in combinations(range(len(small)), n):
                    mask = sum(1 << i for i in c)
                    sums.setdefault(sum(small[i] for i in c), []).append(mask)

            def most(k, used):
                if k == len(targets):
                    return 0
                return max([most(k + 1, used)] + [
                    1 + most(k + 1, used | m) for m in sums.get(targets[k], ()) if not m & used])

            t, s = dec(*targets), dec(*small)
            result = find_combinations(t, s, use_negatives=signed)
            self.assertEqual(self.check(result, t, s, signed), most(0, 0), (targets, small))
            for row, target in zip(result.rows, targets):
                self.assertEqual(row.status == IMPOSSIBLE, target not in sums)

    def test_search_methods_agree(self):
        rng = random.Random(9)
        for case in range(300):
            low = -40 if case % 2 else 1
            values = [rng.randint(low, 60) or 1 for _ in range(rng.randint(1, 11))]
            target = rng.randint(1, 250)
            ids = list(range(len(values)))
            want = any(sum(c) == target for n in range(1, len(values) + 1)
                       for c in combinations(values, n))
            for method in (engine._meet_in_middle, engine._bitset_search):
                group = method(values, ids, target)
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
            self.assertEqual(self.check(result, targets, small, signed), targets_wanted)


if __name__ == "__main__":
    unittest.main()
