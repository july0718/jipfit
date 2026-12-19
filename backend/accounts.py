"""Account storage. Callers own the database transaction."""
import hashlib
import hmac
import secrets
import threading

import psycopg
from public_forecast import PUBLIC_HORIZONS

COOKIE = "jipfit_session"
LIFETIME = 7 * 24 * 3600
CODE_LIFETIME_SECONDS = 600
CODE_COOLDOWN_SECONDS = 60
CODE_MAX_ATTEMPTS = 5
MAIL_PER_HOUR = 30
MAIL_PER_DAY = 300
MAIL_RECIPIENT_COOLDOWN_SECONDS = 60
HASH_SLOTS = 4
HASH_WAIT_SECONDS = 10

_hash_slots = threading.BoundedSemaphore(HASH_SLOTS)


class Busy(RuntimeError):
    """Raised when every password-hash slot stays taken for HASH_WAIT_SECONDS."""


def hash_password(password, salt):
    if not _hash_slots.acquire(timeout=HASH_WAIT_SECONDS):
        raise Busy()
    try:
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    finally:
        _hash_slots.release()


def reserve_mail(db, email, purpose, *, recipient_cooldown=True):
    """Count one outgoing mail against the shared limits. Returns "ok", "cooldown" (same address and
    purpose within the cooldown) or "busy" (hourly or daily limit reached). Only the address hash is kept."""
    recipient_hash = hashlib.sha256(email.lower().encode()).digest()
    db.execute("SELECT pg_advisory_xact_lock(hashtext('jipfit_account_mail'))")
    if recipient_cooldown and db.execute("""
        SELECT 1 FROM account_mail_log
        WHERE recipient_hash=%s AND purpose=%s AND sent_at > now() - make_interval(secs => %s)
    """, (recipient_hash, purpose, MAIL_RECIPIENT_COOLDOWN_SECONDS)).fetchone():
        return "cooldown"
    counts = db.execute("""
        SELECT count(*) FILTER (WHERE sent_at > now() - interval '1 hour') AS hour, count(*) AS day
        FROM account_mail_log WHERE sent_at > now() - interval '1 day'
    """).fetchone()
    if counts["hour"] >= MAIL_PER_HOUR or counts["day"] >= MAIL_PER_DAY:
        return "busy"
    db.execute("INSERT INTO account_mail_log(recipient_hash, purpose) VALUES (%s, %s)", (recipient_hash, purpose))
    db.execute("DELETE FROM account_mail_log WHERE sent_at < now() - interval '2 days'")
    return "ok"


def username_exists(db, username):
    return db.execute("SELECT 1 FROM app_users WHERE username=%s", (username,)).fetchone() is not None


def email_exists(db, email):
    return db.execute("SELECT 1 FROM app_users WHERE lower(email)=%s", (email.lower(),)).fetchone() is not None


def find_username_by_email(db, email):
    row = db.execute("SELECT username FROM app_users WHERE lower(email)=%s", (email.lower(),)).fetchone()
    return row["username"] if row else None


def find_user_by_username_and_email(db, username, email):
    return db.execute(
        "SELECT id, username, email FROM app_users WHERE username=%s AND lower(email)=%s",
        (username, email.lower()),
    ).fetchone()


def issue_email_code(db, email, purpose):
    normalized = email.lower()
    db.execute(
        "DELETE FROM account_email_codes WHERE email=%s AND purpose=%s AND expires_at <= now()",
        (normalized, purpose),
    )
    if db.execute(
        "SELECT 1 FROM account_email_codes WHERE email=%s AND purpose=%s AND sent_at > now() - interval '60 seconds'",
        (normalized, purpose),
    ).fetchone():
        return None
    code = f"{secrets.randbelow(900_000) + 100_000:06d}"
    salt = secrets.token_bytes(16)
    digest = hash_password(code, salt)
    inserted = db.execute("""
        INSERT INTO account_email_codes(email, purpose, salt, code_hash, attempts, sent_at, expires_at)
        VALUES (%s, %s, %s, %s, 0, now(), now() + interval '10 minutes')
        ON CONFLICT (email, purpose) DO UPDATE
        SET salt=EXCLUDED.salt, code_hash=EXCLUDED.code_hash, attempts=0,
            sent_at=now(), expires_at=EXCLUDED.expires_at
        WHERE account_email_codes.sent_at <= now() - interval '60 seconds'
        RETURNING code_hash
    """, (normalized, purpose, salt, digest)).fetchone()
    return code if inserted else None


def revoke_email_code(db, email, purpose, code):
    normalized = email.lower()
    row = db.execute("""
        SELECT salt, code_hash
        FROM account_email_codes
        WHERE email=%s AND purpose=%s
        FOR UPDATE
    """, (normalized, purpose)).fetchone()
    if row and hmac.compare_digest(row["code_hash"], hash_password(code, row["salt"])):
        db.execute("DELETE FROM account_email_codes WHERE email=%s AND purpose=%s", (normalized, purpose))


def consume_email_code(db, email, purpose, code):
    normalized = email.lower()
    row = db.execute("""
        SELECT salt, code_hash, attempts, expires_at <= now() AS expired
        FROM account_email_codes
        WHERE email=%s AND purpose=%s
        FOR UPDATE
    """, (normalized, purpose)).fetchone()
    if not row:
        return False
    if row["expired"]:
        db.execute("DELETE FROM account_email_codes WHERE email=%s AND purpose=%s", (normalized, purpose))
        return False
    if row["attempts"] >= CODE_MAX_ATTEMPTS:
        return False
    if not hmac.compare_digest(row["code_hash"], hash_password(code, row["salt"])):
        db.execute(
            "UPDATE account_email_codes SET attempts = attempts + 1 WHERE email=%s AND purpose=%s",
            (normalized, purpose),
        )
        return False
    db.execute("DELETE FROM account_email_codes WHERE email=%s AND purpose=%s", (normalized, purpose))
    return True


def create_user(db, username, email, password):
    normalized_email = email.lower()
    if username_exists(db, username):
        return None, "username"
    if email_exists(db, normalized_email):
        return None, "email"
    salt = secrets.token_bytes(16)
    try:
        user = db.execute("""
            INSERT INTO app_users(username,email,salt,password_hash) VALUES (%s,%s,%s,%s)
            RETURNING id,username,email
        """, (username, normalized_email, salt, hash_password(password, salt))).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        constraint = getattr(getattr(exc, "diag", None), "constraint_name", "") or ""
        return None, ("email" if "email" in constraint else "username")
    return user, None


def reset_password(db, user_id, new_password):
    salt = secrets.token_bytes(16)
    db.execute("""
        UPDATE app_users
        SET salt=%s, password_hash=%s, failed_attempts=0, last_failure=NULL
        WHERE id=%s
    """, (salt, hash_password(new_password, salt), user_id))
    db.execute("DELETE FROM app_sessions WHERE user_id=%s", (user_id,))


def change_password(db, username, current_password, new_password):
    user = authenticate(db, username, current_password)
    if not user:
        return None
    reset_password(db, user["id"], new_password)
    return user


def authenticate(db, username, password):
    row = db.execute("""
        SELECT *, coalesce(last_failure > now()-interval '15 minutes',false) AS recent
        FROM app_users WHERE username=%s FOR UPDATE
    """, (username,)).fetchone()
    if row and row["recent"] and row["failed_attempts"] >= 8:
        return None
    digest = hash_password(password, row["salt"] if row else bytes(16))
    if not row or not hmac.compare_digest(row["password_hash"], digest):
        if row:
            db.execute("UPDATE app_users SET failed_attempts=%s,last_failure=now() WHERE id=%s",
                       ((row["failed_attempts"] if row["recent"] else 0)+1, row["id"]))
        return None
    db.execute("UPDATE app_users SET failed_attempts=0,last_failure=NULL WHERE id=%s", (row["id"],))
    return row


def token_hash(token):
    return hashlib.sha256(token.encode()).digest()


def start_session(db, user_id):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM app_sessions WHERE expires_at <= now()")
    db.execute("""INSERT INTO app_sessions VALUES (%s,%s,now()+interval '7 days')""",
               (token_hash(token), user_id))
    return token


def end_session(db, token):
    db.execute("DELETE FROM app_sessions WHERE token_hash=%s", (token_hash(token),))


def current_user(db, token):
    return db.execute("""
        SELECT u.id,u.username,u.email FROM app_sessions s JOIN app_users u ON u.id=s.user_id
        WHERE s.token_hash=%s AND s.expires_at>now()
    """, (token_hash(token),)).fetchone()


def profile(db, user):
    if not user:
        return {"username": None, "email": None, "favorites": []}
    rows = db.execute("""
        SELECT f.complex_id,f.area_group,c.name,c.address,
               (SELECT count(*) FROM trades t WHERE (t.complex_id,t.area_group)=(f.complex_id,f.area_group)
                 AND NOT t.is_cancelled AND t.trade_id>f.seen_trade
                 AND t.contract_date >= (date_trunc('month', now() AT TIME ZONE 'Asia/Seoul')::date - interval '3 months')) AS new_trades,
               (SELECT max(month) FROM model_inputs m WHERE (m.complex_id,m.area_group)=(f.complex_id,f.area_group)
                 AND m.month>f.seen_month) AS new_month,
               COALESCE((SELECT max(trade_id) FROM trades t WHERE (t.complex_id,t.area_group)=(f.complex_id,f.area_group)
                 AND NOT t.is_cancelled),0) AS latest_trade_id
        FROM favorites f
        JOIN complexes c USING(complex_id) WHERE user_id=%s ORDER BY c.name,c.address,f.area_group
    """, (user["id"],)).fetchall()
    comparisons = db.execute("""
        SELECT left_id,left_area,right_id,right_area,months,note FROM saved_comparisons
        WHERE user_id=%s AND months IN (3,6,12) ORDER BY left_id,right_id,left_area,right_area,months
    """, (user["id"],)).fetchall()
    notes = db.execute("SELECT complex_id,note FROM complex_notes WHERE user_id=%s ORDER BY complex_id",
                       (user["id"],)).fetchall()
    preference = db.execute("SELECT preferences FROM user_preferences WHERE user_id=%s", (user["id"],)).fetchone()
    lists = db.execute("SELECT id,name,items,months FROM saved_comparison_lists WHERE user_id=%s AND months IN (3,6,12) ORDER BY id DESC",
                       (user["id"],)).fetchall()
    return {
        "username": user["username"],
        "email": user.get("email"),
        "favorites": rows,
        "comparisons": [row for row in comparisons if row["months"] in PUBLIC_HORIZONS],
        "notes": notes,
        "preferences": preference["preferences"] if preference else {},
        "comparison_lists": [row for row in lists if row["months"] in PUBLIC_HORIZONS],
    }


def set_favorite(db, user_id, cid, group, save):
    if save:
        exists = db.execute("SELECT 1 FROM area_groups WHERE complex_id=%s AND area_group=%s",
                            (cid, group)).fetchone()
        if not exists:
            return False
        db.execute("""
            INSERT INTO favorites(user_id,complex_id,area_group,seen_trade,seen_month)
            SELECT %s,%s,%s,
              COALESCE((SELECT max(trade_id) FROM trades WHERE complex_id=%s AND area_group=%s AND NOT is_cancelled),0),
              COALESCE((SELECT max(month) FROM model_inputs WHERE complex_id=%s AND area_group=%s),'')
            ON CONFLICT DO NOTHING
        """, (user_id,cid,group,cid,group,cid,group))
    else:
        db.execute("DELETE FROM favorites WHERE user_id=%s AND complex_id=%s AND area_group=%s",
                   (user_id,cid,group))
    return True
