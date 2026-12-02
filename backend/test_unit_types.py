import unittest

import unit_types


class FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        return list(self.rows)


class GroupPyeongTests(unittest.TestCase):
    CID = "서울특별시 광진구 구의동|1|가"

    def group(self, *supply):
        db = FakeDB([{"complex_id": self.CID, "area_group": 100, "low": min(supply), "high": max(supply)}])
        return unit_types.group_pyeongs(db, "complex_id = %s", (self.CID,))[self.CID, 100]

    def test_two_types_in_one_group_show_the_pyeong_of_the_largest_supply_area(self):
        self.assertEqual(self.group(97.48, 97.61), (30, 30))
        self.assertEqual(self.group(96.39, 101.50), (31, 31))

    def test_a_single_type_is_unchanged(self):
        self.assertEqual(self.group(84.97), (26, 26))

    def test_groups_with_an_unmapped_trade_are_left_out_by_the_query(self):
        self.assertIn("HAVING bool_and(u.complex_id IS NOT NULL)", unit_types.GROUP_SUPPLY)
        db = FakeDB([])
        self.assertEqual(unit_types.group_pyeongs(db, "complex_id = %s", (self.CID,)), {})


if __name__ == "__main__":
    unittest.main()
