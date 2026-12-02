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

        def fake_send(recipient, code, purpose):
            sent_codes.append((recipient, code, purpose))

        with patch.object(account_api, "connect", side_effect=self.store.connection), \
                patch.object(account_mail, "send_verification_email", side_effect=fake_send):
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
            self.assertEqual(found["username"], "jipfit_user")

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
