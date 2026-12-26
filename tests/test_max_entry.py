#!/usr/bin/env python3
import unittest
from decimal import Decimal

from trading_team.max_entry import (
    entry_too_expensive,
    main,
    max_entry_long,
    min_entry_short,
)


class MaxEntryTests(unittest.TestCase):
    def test_worked_example_long(self):
        # docs/MAX_ENTRY_AND_JOURNAL.md: T=70, S=58, R=2, c=0.30% -> 61.81
        self.assertEqual(max_entry_long(70, 58, 2, Decimal("0.003")), Decimal("61.81"))

    def test_long_rounds_down_not_to_nearest(self):
        raw = (Decimal("70") + Decimal("2") * Decimal("58")) / (
            (Decimal("1") + Decimal("2")) * (Decimal("1") + Decimal("0.003"))
        )
        self.assertGreater(raw, Decimal("61.81"))
        self.assertLess(raw, Decimal("61.82"))
        self.assertEqual(max_entry_long("70", "58", "2", "0.003"), Decimal("61.81"))

    def test_short_rounds_up(self):
        raw = (Decimal("70") + Decimal("2") * Decimal("58")) / (
            (Decimal("1") + Decimal("2")) * (Decimal("1") - Decimal("0.003"))
        )
        self.assertGreater(raw, Decimal("62.18"))
        self.assertLess(raw, Decimal("62.19"))
        self.assertEqual(min_entry_short(70, 58, 2, Decimal("0.003")), Decimal("62.19"))

    def test_defaults(self):
        self.assertEqual(max_entry_long(70, 58), max_entry_long(70, 58, Decimal("2.0"), Decimal("0.0015")))

    def test_too_expensive_long(self):
        limit = max_entry_long(70, 58, 2, Decimal("0.003"))
        self.assertTrue(entry_too_expensive("long", Decimal("61.82"), limit))
        self.assertFalse(entry_too_expensive("long", Decimal("61.81"), limit))

    def test_cli_worked_example(self):
        rc = main(["--side", "long", "--target", "70", "--stop", "58", "--r", "2", "--cost", "0.003"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
