import unittest

from holding_audit import AS_OF, construction, schedules


PLAN = dict(project_id="A", source="합성 공표", official=True, region="광진구",
            published="2026-10-01", checked="2026-12-19", status="scheduled",
            month="2027-01", units=100)


class HoldingAuditTest(unittest.TestCase):
    def test_year(self):
        row = dict(built=2000, source="합성", as_of="2026-12-01")
        self.assertEqual(construction([row], AS_OF), "확인")
        self.assertEqual(construction([dict(row, as_of="1999-12-31")], AS_OF),
                         "연도 오류 또는 준공 전")
        for rows in ([], [row, row], [row, dict(row, built=1999)], [dict(row, built=2027)],
                     [dict(row, source=None)], [dict(row, as_of="2026-12-20")]):
            self.assertNotEqual(construction(rows, AS_OF), "확인")

    def test_revision_and_cutoff(self):
        changed = dict(PLAN, month="2027-03", changed="2026-12-10")
        future = dict(PLAN, status="cancelled", changed="2026-12-20")
        self.assertEqual(list(schedules([changed, future, PLAN], AS_OF)),
                         [("A", "예정", changed)])

    def test_cancel_duplicate_conflict(self):
        cancelled = dict(PLAN, status="cancelled", changed="2026-12-18")
        self.assertEqual(list(schedules([PLAN, cancelled], AS_OF)), [("A", "취소", None)])
        for latest in (cancelled, PLAN, dict(PLAN, units=120)):
            self.assertIsNone(list(schedules([PLAN, latest], AS_OF))[0][2])

    def test_unverified_cancellation(self):
        cancelled = dict(PLAN, status="cancelled", changed="2026-12-18")
        for change in (dict(official=False), dict(source=None), dict(region=None),
                       dict(checked="2026-12-20"), dict(checked="2026-12-17")):
            self.assertEqual(list(schedules([PLAN, dict(cancelled, **change)], AS_OF)),
                             [("A", "공식 최신 일정 미확인", None)])

    def test_unconfirmed(self):
        with self.assertRaises(ValueError):
            list(schedules([dict(PLAN, project_id="")], AS_OF))
        for change in (dict(official=False), dict(checked="2026-12-20"), dict(units=0),
                       dict(month="2027-13"), dict(region=None), dict(changed="unknown"),
                       dict(checked="2026-11-01"), dict(status="unknown")):
            newer = dict(PLAN, changed="2026-12-01")
            newer.update(change)
            self.assertIsNone(list(schedules([PLAN, newer], AS_OF))[0][2])
