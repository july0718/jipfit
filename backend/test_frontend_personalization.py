"""API contract checks for optional preferences and account-owned comparison sets.

Run with the backend requirements installed: python -m unittest test_accounts test_frontend_personalization
Database calls are mocked; a PostgreSQL smoke check remains a deployment check.
"""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from pydantic import ValidationError
import account_api as api


class PersonalizationTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.__enter__.return_value = self.db
        self.db.execute.return_value.fetchone.return_value = {"exists": 1}
        self.user = {"id": 7, "username": "member", "email": "member@example.test"}
        self.request = SimpleNamespace(cookies={})
        self.connect = patch.object(api, "connect", return_value=self.db)
        self.member = patch.object(api.accounts, "current_user", return_value=self.user)
        self.profile = patch.object(api.accounts, "profile", return_value={"username": "member"})
        for item in (self.connect, self.member, self.profile):
            item.start(); self.addCleanup(item.stop)

    def test_empty_preferences_delete_only_members_own_row(self):
        api.save_preferences(api.Preferences(), self.request)
        self.db.execute.assert_called_once_with("DELETE FROM user_preferences WHERE user_id=%s", (7,))

    def test_invalid_budget_district_and_non_finite_inputs(self):
        with self.assertRaises(HTTPException) as error:
            api.save_preferences(api.Preferences(price_min=20, price_max=10), self.request)
        self.assertEqual(error.exception.status_code, 422)
        self.db.execute.assert_not_called()
        for values in ({"district": "부산"}, {"price_min": -1}, {"price_max": float("nan")}):
            with self.assertRaises(ValidationError):
                api.Preferences(**values)

    def test_preferences_require_login(self):
        with patch.object(api.accounts, "current_user", return_value=None):
            with self.assertRaises(HTTPException) as error:
                api.save_preferences(api.Preferences(district="광진구"), self.request)
        self.assertEqual(error.exception.status_code, 401)
        self.db.execute.assert_not_called()

    def route(self, duplicate=False, count=0):
        """Answer the list-saving queries by their text: the same list already saved, and how many are saved."""
        def execute(sql, params=()):
            text = " ".join(sql.split())
            answer = MagicMock()
            if text.startswith("SELECT 1 FROM saved_comparison_lists"):
                answer.fetchone.return_value = {"exists": 1} if duplicate else None
            elif text.startswith("SELECT count(*) AS n FROM saved_comparison_lists"):
                answer.fetchone.return_value = {"n": count}
            else:
                answer.fetchone.return_value = {"exists": 1}
            return answer
        self.db.execute.side_effect = execute

    def inserts(self):
        return [call for call in self.db.execute.call_args_list
                if call.args[0].startswith("INSERT INTO saved_comparison_lists")]

    def comparison_list(self):
        return api.ComparisonList(name=" 내 후보 ", months=12,
                                  items=[{"complex_id": str(i), "area_group": 85} for i in range(4)])

    def test_four_homes_are_saved_with_user_and_horizon(self):
        self.route()
        api.save_comparison_list(self.comparison_list(), self.request)
        saved = self.inserts()
        self.assertEqual(len(saved), 1)
        sql, params = saved[0].args
        self.assertEqual(params[:2], (7, "내 후보"))
        self.assertEqual(len(params[2].obj), 4)
        self.assertEqual(params[3], 12)
        self.assertIn(("SELECT 1 FROM app_users WHERE id=%s FOR UPDATE", (7,)),
                      [call.args for call in self.db.execute.call_args_list])

    def test_the_twenty_first_list_is_refused_without_an_insert(self):
        self.route(count=api.COMPARISON_LISTS_MAX)
        with self.assertRaises(HTTPException) as error:
            api.save_comparison_list(self.comparison_list(), self.request)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.inserts(), [])

    def test_the_same_list_again_is_not_inserted_twice(self):
        self.route(duplicate=True, count=api.COMPARISON_LISTS_MAX)
        result = api.save_comparison_list(self.comparison_list(), self.request)
        self.assertEqual(result, {"username": "member"})
        self.assertEqual(self.inserts(), [])

    def test_duplicate_or_missing_home_is_rejected(self):
        body = api.ComparisonList(name="후보", months=12,
                                  items=[{"complex_id": "same", "area_group": i} for i in (60, 85)])
        with self.assertRaises(HTTPException) as error:
            api.save_comparison_list(body, self.request)
        self.assertEqual(error.exception.status_code, 422)
        body.items[1].complex_id = "other"
        self.db.execute.return_value.fetchone.return_value = None
        with self.assertRaises(HTTPException) as error:
            api.save_comparison_list(body, self.request)
        self.assertEqual(error.exception.status_code, 404)

    def test_delete_is_scoped_to_current_account(self):
        api.delete_comparison_list(api.DeleteComparisonList(id=123), self.request)
        self.db.execute.assert_called_once_with("DELETE FROM saved_comparison_lists WHERE id=%s AND user_id=%s", (123, 7))

    def test_compare_bounds_reject_one_or_five_homes(self):
        for count in (1, 5):
            with self.assertRaises(ValidationError):
                api.ComparisonList(name="후보", months=12,
                                   items=[{"complex_id": str(i), "area_group": 85} for i in range(count)])
