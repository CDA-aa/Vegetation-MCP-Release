import unittest
from collections import Counter

import branch_map as m


class MapTests(unittest.TestCase):
    def test_all_group_sizes(self):
        for n in range(1, 201):
            w, c = m._codes(n)
            self.assertEqual(len(set(c)), n)
            self.assertTrue(all(0 < x < 1 << w and x.bit_count() == w // 2 for x in c))
        for n in (0, 201):
            with self.assertRaises(ValueError):
                m._codes(n)

    def test_mapping(self):
        base = Counter("abcx")
        width, codes = m._codes(3)
        probes = [
            base - Counter(c for c, k in zip("abc", codes, strict=True) if k & (1 << i))
            for i in range(width)
        ]
        self.assertEqual(m._decode(base, probes, codes), {"a": 1, "b": 2, "c": 3})
        self.assertEqual(m._decode(Counter("x"), [Counter()], [1]), {"x": 1})

    def test_refuse_bad_probe(self):
        for b, p in [("aa", "a"), ("a", "b"), ("a", "")]:
            with self.assertRaises(ValueError):
                m._decode(Counter(b), [Counter(p)], [2])
