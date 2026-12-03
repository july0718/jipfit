"""Tests for email-verified accounts, password reset/change, and _worker.js parity."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response

import account_api
import account_mail
import accounts

ROOT = Path(__file__).resolve().parent


class FakeCursor:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeAccountStore:
    def __init__(self):
        self.next_user_id = 1
        self.users = {}  # id -> dict
        self.email_codes = {}  # (email, purpose) -> dict
        self.sessions = {}  # token_hash -> dict
        self.mail_log = []  # dicts: recipient_hash, purpose, sent_at
        self.now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        self.active_connections = 0

    def connection(self):
        return FakeConnection(self)


class FakeConnection:
    def __init__(self, store: FakeAccountStore):
        self.store = store
        self._snapshot = None

    def __enter__(self):
        self.store.active_connections += 1
        self._snapshot = (
            self.store.next_user_id,
            deepcopy(self.store.users),
            deepcopy(self.store.email_codes),
            deepcopy(self.store.sessions),
            deepcopy(self.store.mail_log),
        )
        return self

    def __exit__(self, exc_type, exc, tb):
        self.store.active_connections -= 1
        if exc_type is not None:
            (
                self.store.next_user_id,
                self.store.users,
                self.store.email_codes,
                self.store.sessions,
                self.store.mail_log,
            ) = self._snapshot
        return False

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        st = self.store
        now = st.now

        if s.startswith("SELECT 1 FROM app_users WHERE username=%s"):
            uname = params[0]
            hit = any(u["username"] == uname for u in st.users.values())
            return FakeCursor([(1,)] if hit else [])

        if s.startswith("SELECT 1 FROM app_users WHERE lower(email)=%s"):
            email = params[0]
            hit = any(u["email"].lower() == email for u in st.users.values())
            return FakeCursor([(1,)] if hit else [])

        if s.startswith("SELECT username FROM app_users WHERE lower(email)=%s"):
            email = params[0]
            for u in st.users.values():
                if u["email"].lower() == email:
                    return FakeCursor([{"username": u["username"]}])
            return FakeCursor([])

        if s.startswith("SELECT id, username, email FROM app_users WHERE username=%s AND lower(email)=%s"):
            uname, email = params
            for u in st.users.values():
                if u["username"] == uname and u["email"].lower() == email:
                    return FakeCursor([{"id": u["id"], "username": u["username"], "email": u["email"]}])
            return FakeCursor([])

        if s.startswith("SELECT pg_advisory_xact_lock(hashtext('jipfit_account_mail'))"):
            return FakeCursor([])

        if s.startswith("SELECT 1 FROM account_mail_log WHERE recipient_hash=%s AND purpose=%s"):
            recipient_hash, purpose, seconds = params
            hit = any(r["recipient_hash"] == recipient_hash and r["purpose"] == purpose
                      and r["sent_at"] > now - timedelta(seconds=seconds) for r in st.mail_log)
            return FakeCursor([(1,)] if hit else [])

        if s.startswith("SELECT count(*) FILTER (WHERE sent_at > now() - interval '1 hour') AS hour"):
            day = [r for r in st.mail_log if r["sent_at"] > now - timedelta(days=1)]
            hour = [r for r in day if r["sent_at"] > now - timedelta(hours=1)]
            return FakeCursor([{"hour": len(hour), "day": len(day)}])

        if s.startswith("INSERT INTO account_mail_log(recipient_hash, purpose)"):
            st.mail_log.append({"recipient_hash": params[0], "purpose": params[1], "sent_at": now})
            return FakeCursor([])

        if s.startswith("DELETE FROM account_mail_log WHERE sent_at < now() - interval '2 days'"):
            st.mail_log = [r for r in st.mail_log if r["sent_at"] >= now - timedelta(days=2)]
            return FakeCursor([])

        if s.startswith("SELECT 1 FROM account_email_codes WHERE email=%s AND purpose=%s AND sent_at >"):
            row = st.email_codes.get((params[0], params[1]))
            hit = bool(row and row["sent_at"] > now - timedelta(seconds=60))
            return FakeCursor([(1,)] if hit else [])

        if s.startswith("DELETE FROM account_email_codes WHERE email=%s AND purpose=%s AND expires_at <= now()"):
            key = (params[0], params[1])
            row = st.email_codes.get(key)
            if row and row["expires_at"] <= now:
                del st.email_codes[key]
            return FakeCursor([])

        if s.startswith("INSERT INTO account_email_codes"):
            email, purpose, salt, code_hash = params
            existing = st.email_codes.get((email, purpose))
            if existing and existing["sent_at"] > now - timedelta(seconds=60):
                return FakeCursor([])
            st.email_codes[(email, purpose)] = {
                "email": email,
                "purpose": purpose,
                "salt": salt,
                "code_hash": code_hash,
                "attempts": 0,
                "sent_at": now,
                "expires_at": now + timedelta(minutes=10),
            }
            return FakeCursor([{"code_hash": code_hash}])

        if s.startswith("SELECT salt, code_hash FROM account_email_codes WHERE email=%s AND purpose=%s FOR UPDATE"):
            row = st.email_codes.get((params[0], params[1]))
            return FakeCursor([{"salt": row["salt"], "code_hash": row["code_hash"]}] if row else [])

        if s.startswith("SELECT salt, code_hash, attempts, expires_at <= now() AS expired FROM account_email_codes"):
            row = st.email_codes.get((params[0], params[1]))
            return FakeCursor([{**row, "expired": row["expires_at"] <= now}] if row else [])

        if s.startswith("DELETE FROM account_email_codes WHERE email=%s AND purpose=%s"):
            st.email_codes.pop((params[0], params[1]), None)
            return FakeCursor([])

        if s.startswith("UPDATE account_email_codes SET attempts = attempts + 1"):
            row = st.email_codes.get((params[0], params[1]))
            if row:
                row["attempts"] += 1
            return FakeCursor([])

        if s.startswith("INSERT INTO app_users(username,email,salt,password_hash)"):
            uname, email, salt, pwhash = params
            uid = st.next_user_id
            st.next_user_id += 1
            user = {
                "id": uid,
                "username": uname,
                "email": email,
                "salt": salt,
                "password_hash": pwhash,
                "failed_attempts": 0,
                "last_failure": None,
            }
            st.users[uid] = user
            return FakeCursor([{"id": uid, "username": uname, "email": email}])

        if "FROM app_users WHERE username=%s FOR UPDATE" in s:
            uname = params[0]
            for u in st.users.values():
                if u["username"] == uname:
                    recent = bool(u["last_failure"] and u["last_failure"] > now - timedelta(minutes=15))
                    return FakeCursor([{**u, "recent": recent}])
            return FakeCursor([])

        if s.startswith("UPDATE app_users SET failed_attempts=%s,last_failure=now() WHERE id=%s"):
            attempts, uid = params
            if uid in st.users:
                st.users[uid]["failed_attempts"] = attempts
                st.users[uid]["last_failure"] = now
            return FakeCursor([])

        if s.startswith("UPDATE app_users SET failed_attempts=0,last_failure=NULL WHERE id=%s"):
            uid = params[0]
            if uid in st.users:
                st.users[uid]["failed_attempts"] = 0
                st.users[uid]["last_failure"] = None
            return FakeCursor([])

        if s.startswith("UPDATE app_users SET salt=%s, password_hash=%s, failed_attempts=0, last_failure=NULL WHERE id=%s"):
            salt, pwhash, uid = params
            if uid in st.users:
                st.users[uid]["salt"] = salt
                st.users[uid]["password_hash"] = pwhash
                st.users[uid]["failed_attempts"] = 0
                st.users[uid]["last_failure"] = None
            return FakeCursor([])

        if s.startswith("DELETE FROM app_sessions WHERE user_id=%s"):
            uid = params[0]
            for k in [k for k, v in st.sessions.items() if v["user_id"] == uid]:
                del st.sessions[k]
            return FakeCursor([])

        if s.startswith("DELETE FROM app_sessions WHERE expires_at <= now()"):
            for k in [k for k, v in st.sessions.items() if v["expires_at"] <= now]:
                del st.sessions[k]
            return FakeCursor([])

        if s.startswith("INSERT INTO app_sessions VALUES"):
            thash, uid = params
            st.sessions[thash] = {"user_id": uid, "expires_at": now + timedelta(days=7)}
            return FakeCursor([])

        if s.startswith("DELETE FROM app_sessions WHERE token_hash=%s"):
            st.sessions.pop(params[0], None)
            return FakeCursor([])

        if "FROM app_sessions s JOIN app_users u ON u.id=s.user_id" in s:
            thash = params[0]
            sess = st.sessions.get(thash)
            if sess and sess["expires_at"] > now:
                u = st.users.get(sess["user_id"])
                if u:
                    return FakeCursor([{"id": u["id"], "username": u["username"], "email": u["email"]}])
            return FakeCursor([])

        if "FROM favorites f" in s or "FROM saved_comparisons" in s or "FROM complex_notes" in s or "FROM user_preferences" in s or "FROM saved_comparison_lists" in s:
            return FakeCursor([])

        raise AssertionError(f"Unhandled SQL in FakeConnection: {s}")


def _fake_request(cookie=None):
    cookies = {accounts.COOKIE: cookie} if cookie else {}
    return SimpleNamespace(cookies=cookies, headers={"X-Jipfit-Action": "1"})


def _extract_session_cookie(response: Response) -> str:
    for header in response.headers.getlist("set-cookie"):
        match = re.search(rf"{accounts.COOKIE}=([^;]+)", header)
        if match:
            return match.group(1)
    return ""


class AccountFlowTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeAccountStore()

    def test_code_cooldown_expiration_and_five_wrong_attempts_burn(self):
        with self.store.connection() as db:
            code = accounts.issue_email_code(db, "user@example.com", "register")
            self.assertIsNotNone(code)
            self.assertEqual(len(code), 6)
            self.assertIsNone(accounts.issue_email_code(db, "user@example.com", "register"))

            wrong = "000000" if code != "000000" else "999999"
            for _ in range(5):
                self.assertFalse(accounts.consume_email_code(db, "user@example.com", "register", wrong))
            self.assertFalse(accounts.consume_email_code(db, "user@example.com", "register", code))

            code2 = accounts.issue_email_code(db, "exp@example.com", "register")
            self.store.now += timedelta(minutes=11)
            self.assertFalse(accounts.consume_email_code(db, "exp@example.com", "register", code2))

    def test_smtp_failure_rolls_back_email_code_so_no_cooldown_remains(self):
        observed_active = []

        def fail_outside_db(recipient, code, purpose):
            observed_active.append(self.store.active_connections)
            raise account_mail.MailDeliveryError("fail")

        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email", side_effect=fail_outside_db):
            with self.assertRaises(HTTPException) as caught:
                account_api.send_register_code(account_api.EmailRequest(email="a@example.com"))
        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(observed_active, [0])
        self.assertEqual(self.store.email_codes, {})

    def test_register_find_username_reset_and_change_password_flow(self):
        sent_codes = []
        sent_usernames = []

        def fake_send(recipient, code, purpose):
            sent_codes.append((recipient, code, purpose))

        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email", side_effect=fake_send), \
                patch.object(account_mail, "send_username_email",
                             side_effect=lambda recipient, username: sent_usernames.append((recipient, username))):
            res = account_api.check_username(account_api.UsernameCheck(username="jipfit_user"))
            self.assertTrue(res["available"])

            res = account_api.send_register_code(account_api.EmailRequest(email="User@Example.com"))
            self.assertTrue(res["sent"])
            reg_code = sent_codes[-1][1]

            reg_resp = Response()
            profile = account_api.register(
                account_api.RegisterRequest(
                    username="jipfit_user", email="User@Example.com", code=reg_code, password="password1234"
                ),
                _fake_request(),
                reg_resp,
            )
            self.assertEqual(profile["email"], "user@example.com")
            old_cookie = _extract_session_cookie(reg_resp)
            self.assertTrue(old_cookie)

            found = account_api.find_username(account_api.EmailRequest(email="USER@example.com"))
            self.assertTrue(found["sent"])
            self.assertNotIn("username", found)
            self.assertEqual(sent_usernames, [("user@example.com", "jipfit_user")])
            unknown = account_api.find_username(account_api.EmailRequest(email="nobody@example.com"))
            self.assertEqual(unknown, found)
            self.assertEqual(len(sent_usernames), 1)

            uid = next(iter(self.store.users))
            self.store.users[uid]["failed_attempts"] = 8
            self.store.users[uid]["last_failure"] = self.store.now

            res = account_api.send_reset_code(
                account_api.ResetCodeRequest(username="jipfit_user", email="user@example.com")
            )
            self.assertTrue(res["sent"])
            reset_code = sent_codes[-1][1]

            res = account_api.reset_password(
                account_api.ResetPasswordRequest(
                    username="jipfit_user",
                    email="user@example.com",
                    code=reset_code,
                    new_password="newpassword1234",
                )
            )
            self.assertTrue(res["reset"])
            self.assertEqual(self.store.users[uid]["failed_attempts"], 0)
            self.assertEqual(self.store.sessions, {})

            guest_profile = account_api.get_profile(_fake_request(old_cookie), Response())
            self.assertIsNone(guest_profile["username"])

            login_resp = Response()
            logged_in = account_api.login(
                account_api.Credentials(username="jipfit_user", password="newpassword1234"),
                _fake_request(),
                login_resp,
            )
            self.assertEqual(logged_in["username"], "jipfit_user")
            new_cookie = _extract_session_cookie(login_resp)
            self.assertTrue(new_cookie)

            with self.assertRaises(HTTPException) as bad_pw:
                account_api.change_password(
                    account_api.ChangePasswordRequest(
                        current_password="wrongpassword", new_password="finalpassword123"
                    ),
                    _fake_request(new_cookie),
                    Response(),
                )
            self.assertEqual(bad_pw.exception.status_code, 400)

            change_resp = Response()
            changed = account_api.change_password(
                account_api.ChangePasswordRequest(
                    current_password="newpassword1234", new_password="finalpassword123"
                ),
                _fake_request(new_cookie),
                change_resp,
            )
            self.assertEqual(changed["username"], "jipfit_user")
            self.assertTrue(_extract_session_cookie(change_resp))

    def add_user(self, username="jipfit_user", email="user@example.com"):
        uid = self.store.next_user_id
        self.store.next_user_id += 1
        salt = bytes(16)
        self.store.users[uid] = {
            "id": uid, "username": username, "email": email, "salt": salt,
            "password_hash": accounts.hash_password("password1234", salt),
            "failed_attempts": 0, "last_failure": None,
        }
        return uid

    def test_find_username_answers_the_same_and_mails_only_registered_addresses(self):
        self.add_user()
        mails = []
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_username_email", side_effect=lambda *args: mails.append(args)):
            known = account_api.find_username(account_api.EmailRequest(email="user@example.com"))
            repeat = account_api.find_username(account_api.EmailRequest(email="user@example.com"))
            unknown = account_api.find_username(account_api.EmailRequest(email="other@example.com"))
        self.assertEqual(known, repeat)
        self.assertEqual(known, unknown)
        self.assertEqual(known["sent"], True)
        self.assertNotIn("username", known)
        self.assertEqual(mails, [("user@example.com", "jipfit_user")])

    def test_find_username_hides_mail_failures(self):
        self.add_user()
        for error in (account_mail.MailConfigError("x"), account_mail.MailDeliveryError("y")):
            self.store.mail_log.clear()
            with patch.object(account_api, "connect", side_effect=self.store.connection), \
                    patch.object(account_mail, "send_username_email", side_effect=error), \
                    patch("builtins.print") as printed:
                answer = account_api.find_username(account_api.EmailRequest(email="user@example.com"))
            self.assertTrue(answer["sent"])
            logged = " ".join(str(call.args) for call in printed.call_args_list)
            self.assertIn(type(error).__name__, logged)
            self.assertNotIn("user@example.com", logged)
            self.assertNotIn("jipfit_user", logged)

    def test_find_username_is_429_when_the_global_mail_limit_is_reached(self):
        self.add_user()
        self.store.mail_log.extend(
            {"recipient_hash": bytes([i]), "purpose": "register", "sent_at": self.store.now}
            for i in range(accounts.MAIL_PER_HOUR))
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_username_email") as mail:
            with self.assertRaises(HTTPException) as caught:
                account_api.find_username(account_api.EmailRequest(email="user@example.com"))
        self.assertEqual(caught.exception.status_code, 429)
        mail.assert_not_called()

    def test_fastapi_hands_both_uniform_endpoints_a_background_task_list(self):
        from fastapi.dependencies.utils import get_dependant
        for endpoint in (account_api.find_username, account_api.send_reset_code):
            self.assertEqual(get_dependant(path="/", call=endpoint).background_tasks_param_name, "background")

    def test_a_registered_address_is_mailed_only_after_the_answer(self):
        from fastapi import BackgroundTasks
        self.add_user()
        mails = []
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_username_email", side_effect=lambda *args: mails.append(args)), \
                patch.object(account_mail, "send_verification_email", side_effect=lambda *args: mails.append(args)):
            later = BackgroundTasks()
            account_api.find_username(account_api.EmailRequest(email="user@example.com"), later)
            account_api.send_reset_code(
                account_api.ResetCodeRequest(username="jipfit_user", email="user@example.com"), later)
            self.assertEqual(mails, [])
            self.assertEqual(len(later.tasks), 2)
            for task in later.tasks:
                task.func(*task.args)
        self.assertEqual([mail[0] for mail in mails], ["user@example.com", "user@example.com"])

    def test_a_failed_reset_mail_after_the_answer_revokes_the_code_and_logs_no_address(self):
        self.add_user()
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email",
                             side_effect=account_mail.MailDeliveryError("down")), \
                patch("builtins.print") as printed:
            answer = account_api.send_reset_code(
                account_api.ResetCodeRequest(username="jipfit_user", email="user@example.com"))
        self.assertTrue(answer["sent"])
        self.assertEqual(self.store.email_codes, {})
        logged = " ".join(str(call.args) for call in printed.call_args_list)
        self.assertIn("MailDeliveryError", logged)
        self.assertNotIn("user@example.com", logged)

    def test_send_reset_code_with_wrong_account_info_answers_like_success_without_a_code_or_mail(self):
        self.add_user()
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email") as mail:
            wrong = account_api.send_reset_code(
                account_api.ResetCodeRequest(username="someone_else", email="user@example.com"))
            right = account_api.send_reset_code(
                account_api.ResetCodeRequest(username="jipfit_user", email="user@example.com"))
            repeat = account_api.send_reset_code(
                account_api.ResetCodeRequest(username="jipfit_user", email="user@example.com"))
        self.assertTrue(wrong["sent"])
        self.assertEqual(wrong, right)
        self.assertEqual(wrong, repeat)
        self.assertEqual(mail.call_count, 1)
        self.assertEqual(list(self.store.email_codes), [("user@example.com", "reset_password")])

    def test_send_reset_code_with_wrong_account_info_writes_nothing(self):
        self.add_user()
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email") as mail:
            account_api.send_reset_code(account_api.ResetCodeRequest(username="nobody_here", email="x@example.com"))
        mail.assert_not_called()
        self.assertEqual(self.store.email_codes, {})
        self.assertEqual(self.store.mail_log, [])

    def test_reset_password_with_wrong_account_info_is_the_same_400_as_a_bad_code(self):
        self.add_user()
        with patch.object(account_api, "connect", side_effect=self.store.connection):
            with self.assertRaises(HTTPException) as caught:
                account_api.reset_password(account_api.ResetPasswordRequest(
                    username="someone_else", email="user@example.com", code="123456",
                    new_password="newpassword1234"))
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(caught.exception.detail, "인증번호가 올바르지 않거나 만료되었습니다.")

    def test_send_register_code_is_429_and_keeps_no_code_when_the_mail_limit_is_reached(self):
        self.store.mail_log.extend(
            {"recipient_hash": bytes([i]), "purpose": "register", "sent_at": self.store.now}
            for i in range(accounts.MAIL_PER_HOUR))
        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email") as mail:
            with self.assertRaises(HTTPException) as caught:
                account_api.send_register_code(account_api.EmailRequest(email="new@example.com"))
        self.assertEqual(caught.exception.status_code, 429)
        mail.assert_not_called()
        self.assertEqual(self.store.email_codes, {})

    def test_reserve_mail_cooldown_and_hourly_limit(self):
        with self.store.connection() as db:
            self.assertEqual(accounts.reserve_mail(db, "A@example.com", "find_username"), "ok")
            self.assertEqual(accounts.reserve_mail(db, "a@example.com", "find_username"), "cooldown")
            self.assertEqual(
                accounts.reserve_mail(db, "a@example.com", "find_username", recipient_cooldown=False), "ok")
            self.assertEqual(accounts.reserve_mail(db, "a@example.com", "register"), "ok")
            self.store.now += timedelta(seconds=accounts.MAIL_RECIPIENT_COOLDOWN_SECONDS + 1)
            self.assertEqual(accounts.reserve_mail(db, "a@example.com", "find_username"), "ok")
            stored = {row["recipient_hash"] for row in self.store.mail_log}
            self.assertEqual(len(stored), 1)
            self.assertNotIn(b"a@example.com", stored)
            for i in range(accounts.MAIL_PER_HOUR - len(self.store.mail_log)):
                self.assertEqual(accounts.reserve_mail(db, f"u{i}@example.com", "register"), "ok")
            self.assertEqual(accounts.reserve_mail(db, "another@example.com", "register"), "busy")

    def test_reserve_mail_daily_limit_and_old_rows_are_removed(self):
        with self.store.connection() as db:
            self.store.mail_log.extend(
                {"recipient_hash": bytes([i % 256, i // 256]), "purpose": "register",
                 "sent_at": self.store.now - timedelta(hours=2)} for i in range(accounts.MAIL_PER_DAY))
            self.assertEqual(accounts.reserve_mail(db, "late@example.com", "register"), "busy")
            self.store.mail_log.append(
                {"recipient_hash": b"old", "purpose": "register", "sent_at": self.store.now - timedelta(days=3)})
            self.store.now += timedelta(days=3)
            self.assertEqual(accounts.reserve_mail(db, "late@example.com", "register"), "ok")
            self.assertEqual(len(self.store.mail_log), 1)

    def test_issue_email_code_inside_the_cooldown_does_not_hash(self):
        with self.store.connection() as db:
            self.assertIsNotNone(accounts.issue_email_code(db, "user@example.com", "register"))
            with patch.object(accounts, "hash_password") as hashing:
                self.assertIsNone(accounts.issue_email_code(db, "user@example.com", "register"))
            hashing.assert_not_called()

    def test_hash_slots_raise_busy_when_every_slot_stays_taken(self):
        import threading
        slots = threading.BoundedSemaphore(1)
        slots.acquire()
        with patch.object(accounts, "_hash_slots", slots), patch.object(accounts, "HASH_WAIT_SECONDS", 0.01):
            with self.assertRaises(accounts.Busy):
                accounts.hash_password("password1234", bytes(16))
        slots.release()
        with patch.object(accounts, "_hash_slots", slots):
            self.assertEqual(len(accounts.hash_password("password1234", bytes(16))), 32)
            self.assertTrue(slots.acquire(blocking=False))

    def test_busy_hash_slots_answer_503(self):
        import asyncio
        import main
        response = asyncio.run(main.hash_busy(None, accounts.Busy()))
        self.assertEqual(response.status_code, 503)

    def test_exhausted_code_stays_on_file_so_the_resend_cooldown_holds(self):
        with self.store.connection() as db:
            code = accounts.issue_email_code(db, "user@example.com", "register")
            wrong = "000000" if code != "000000" else "999999"
            for _ in range(accounts.CODE_MAX_ATTEMPTS):
                self.assertFalse(accounts.consume_email_code(db, "user@example.com", "register", wrong))
            row = self.store.email_codes[("user@example.com", "register")]
            self.assertEqual(row["attempts"], accounts.CODE_MAX_ATTEMPTS)
            self.assertFalse(accounts.consume_email_code(db, "user@example.com", "register", code))
            self.assertEqual(self.store.email_codes[("user@example.com", "register")]["attempts"],
                             accounts.CODE_MAX_ATTEMPTS)
            self.assertIsNone(accounts.issue_email_code(db, "user@example.com", "register"))
            self.store.now += timedelta(seconds=accounts.CODE_COOLDOWN_SECONDS + 1)
            fresh = accounts.issue_email_code(db, "user@example.com", "register")
            self.assertIsNotNone(fresh)
            self.assertEqual(self.store.email_codes[("user@example.com", "register")]["attempts"], 0)

    def test_worker_js_registers_all_account_api_routes(self):
        worker_text = (ROOT.parent / "frontend" / "_worker.js").read_text(encoding="utf-8")
        match = re.search(r"const methods = \{([^}]*)\};", worker_text, re.S)
        self.assertIsNotNone(match)
        worker_methods = dict(re.findall(r'"([^"]+)"\s*:\s*"([A-Z]+)"', match.group(1)))

        for route in account_api.router.routes:
            if not hasattr(route, "methods"):
                continue
            for method in route.methods:
                if method in {"HEAD", "OPTIONS"}:
                    continue
                self.assertEqual(
                    worker_methods.get(route.path),
                    method,
                    f"Missing or mismatched route in _worker.js: {method} {route.path}",
                )


if __name__ == "__main__":
    unittest.main()
