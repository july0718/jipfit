import re
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

import account_mail
import accounts
from database import connect
from model_contract import ALL_HORIZONS
from public_forecast import PUBLIC_HORIZONS
from psycopg.types.json import Jsonb

router = APIRouter(prefix="/api/account")

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAIL_BUSY_MESSAGE = "인증 메일 요청이 많아 잠시 후 다시 시도해 주세요."
COMPARISON_LISTS_MAX = 20


def _validate_email(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) < 5 or len(normalized) > 254 or not EMAIL_PATTERN.fullmatch(normalized):
        raise ValueError("invalid email address")
    return normalized


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=10, max_length=128)


class UsernameCheck(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")


class EmailRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return _validate_email(value)


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    email: str = Field(min_length=5, max_length=254)
    code: str = Field(pattern=r"^\d{6}$")
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return _validate_email(value)


class ResetCodeRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    email: str = Field(min_length=5, max_length=254)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return _validate_email(value)


class ResetPasswordRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    email: str = Field(min_length=5, max_length=254)
    code: str = Field(pattern=r"^\d{6}$")
    new_password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return _validate_email(value)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=10, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


class Favorite(BaseModel):
    complex_id: str = Field(min_length=1, max_length=512)
    area_group: int = Field(gt=0)
    save: bool


def require_action(request: Request):
    if request.headers.get("X-Jipfit-Action") != "1":
        raise HTTPException(403, "집핏 화면에서 다시 시도해 주세요.")


def token(request):
    return request.cookies.get(accounts.COOKIE, "")


def sign_in(db, user, request, response):
    accounts.end_session(db, token(request))
    session = accounts.start_session(db, user["id"])
    response.set_cookie(accounts.COOKIE, session, max_age=accounts.LIFETIME,
                        httponly=True, secure=True, samesite="lax", path="/api/account")
    return accounts.profile(db, user)


def _revoke_failed_code(recipient: str, purpose: str, code: str) -> None:
    try:
        with connect() as db:
            accounts.revoke_email_code(db, recipient, purpose, code)
    except HTTPException:
        pass


def _deliver_code(recipient: str, code: str, purpose: str) -> None:
    try:
        account_mail.send_verification_email(recipient, code, purpose)
    except account_mail.MailConfigError:
        _revoke_failed_code(recipient, purpose, code)
        raise HTTPException(503, "이메일 발송 설정이 준비되지 않았습니다. 관리자에게 문의해 주세요.") from None
    except account_mail.MailDeliveryError:
        _revoke_failed_code(recipient, purpose, code)
        raise HTTPException(502, "인증 메일 발송에 실패했습니다. 잠시 후 다시 시도해 주세요.") from None


def _after_response(background, task, *args) -> None:
    """Send after the answer: a known address must not answer later than an unknown one (the SMTP round trip
    would tell them apart). Direct calls without FastAPI (tests) run the task at once."""
    if background is None:
        task(*args)
    else:
        background.add_task(task, *args)


def _mail_username(recipient: str, username: str) -> None:
    try:
        account_mail.send_username_email(recipient, username)
    except (account_mail.MailConfigError, account_mail.MailDeliveryError) as exc:
        print(f"find-username mail failed ({type(exc).__name__})", flush=True)


def _mail_reset_code(recipient: str, code: str) -> None:
    try:
        account_mail.send_verification_email(recipient, code, "reset_password")
    except (account_mail.MailConfigError, account_mail.MailDeliveryError) as exc:
        _revoke_failed_code(recipient, "reset_password", code)
        print(f"reset-code mail failed ({type(exc).__name__})", flush=True)


@router.get("")
def get_profile(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with connect() as db:
        return accounts.profile(db, accounts.current_user(db, token(request)))


@router.post("/check-username", dependencies=[Depends(require_action)])
def check_username(body: UsernameCheck):
    with connect() as db:
        available = not accounts.username_exists(db, body.username.lower())
    return {
        "available": available,
        "message": "사용 가능한 아이디입니다." if available else "이미 사용 중인 아이디입니다.",
    }


@router.post("/send-register-code", dependencies=[Depends(require_action)])
def send_register_code(body: EmailRequest):
    with connect() as db:
        if accounts.email_exists(db, body.email):
            raise HTTPException(409, "이미 가입된 이메일입니다.")
        code = accounts.issue_email_code(db, body.email, "register")
        if code is None:
            raise HTTPException(429, "인증번호는 1분 뒤에 다시 요청할 수 있습니다.")
        if accounts.reserve_mail(db, body.email, "register", recipient_cooldown=False) == "busy":
            raise HTTPException(429, MAIL_BUSY_MESSAGE)
    _deliver_code(body.email, code, "register")
    return {
        "sent": True,
        "expires_in": accounts.CODE_LIFETIME_SECONDS,
        "message": "인증번호를 이메일로 발송했습니다.",
    }


@router.post("/register", dependencies=[Depends(require_action)], status_code=201)
def register(body: RegisterRequest, request: Request, response: Response):
    username = body.username.lower()
    email = body.email
    invalid_code = False
    with connect() as db:
        if accounts.username_exists(db, username):
            raise HTTPException(409, "이미 사용 중인 아이디입니다.")
        if accounts.email_exists(db, email):
            raise HTTPException(409, "이미 가입된 이메일입니다.")
        if not accounts.consume_email_code(db, email, "register", body.code):
            invalid_code = True
        else:
            user, conflict = accounts.create_user(db, username, email, body.password)
            if conflict == "email":
                raise HTTPException(409, "이미 가입된 이메일입니다.")
            if conflict == "username" or not user:
                raise HTTPException(409, "이미 사용 중인 아이디입니다.")
            return sign_in(db, user, request, response)
    if invalid_code:
        raise HTTPException(400, "인증번호가 올바르지 않거나 만료되었습니다.")


@router.post("/login", dependencies=[Depends(require_action)])
def login(body: Credentials, request: Request, response: Response):
    with connect() as db:
        user = accounts.authenticate(db, body.username.lower(), body.password)
        if user:
            return sign_in(db, user, request, response)
    raise HTTPException(401, "로그인할 수 없습니다. 입력 정보를 확인하거나 잠시 후 다시 시도해 주세요.")


@router.post("/logout", dependencies=[Depends(require_action)])
def logout(request: Request, response: Response):
    with connect() as db:
        accounts.end_session(db, token(request))
    response.delete_cookie(accounts.COOKIE, path="/api/account", secure=True, httponly=True, samesite="lax")
    return {"username": None, "email": None, "favorites": []}


@router.post("/find-username", dependencies=[Depends(require_action)])
def find_username(body: EmailRequest, background: BackgroundTasks = None):
    send = False
    with connect() as db:
        username = accounts.find_username_by_email(db, body.email)
        if username:
            state = accounts.reserve_mail(db, body.email, "find_username")
            if state == "busy":
                raise HTTPException(429, MAIL_BUSY_MESSAGE)
            send = state == "ok"
    if send:
        _after_response(background, _mail_username, body.email, username)
    return {"sent": True, "message": "입력한 이메일로 가입된 계정이 있으면 아이디를 메일로 보냈습니다."}


@router.post("/send-reset-code", dependencies=[Depends(require_action)])
def send_reset_code(body: ResetCodeRequest, background: BackgroundTasks = None):
    answer = {
        "sent": True,
        "expires_in": accounts.CODE_LIFETIME_SECONDS,
        "message": "입력한 정보와 일치하는 계정이 있으면 인증번호를 메일로 보냈습니다.",
    }
    with connect() as db:
        user = accounts.find_user_by_username_and_email(db, body.username.lower(), body.email)
        if not user:
            return answer
        code = accounts.issue_email_code(db, body.email, "reset_password")
        if code is None:
            return answer
        if accounts.reserve_mail(db, body.email, "reset_password", recipient_cooldown=False) == "busy":
            raise HTTPException(429, MAIL_BUSY_MESSAGE)
    _after_response(background, _mail_reset_code, body.email, code)
    return answer


@router.post("/reset-password", dependencies=[Depends(require_action)])
def reset_password(body: ResetPasswordRequest):
    invalid_code = False
    with connect() as db:
        user = accounts.find_user_by_username_and_email(db, body.username.lower(), body.email)
        if not user:
            invalid_code = True
        elif not accounts.consume_email_code(db, body.email, "reset_password", body.code):
            invalid_code = True
        else:
            accounts.reset_password(db, user["id"], body.new_password)
            return {
                "reset": True,
                "message": "비밀번호가 재설정되었습니다. 새 비밀번호로 로그인해 주세요.",
            }
    if invalid_code:
        raise HTTPException(400, "인증번호가 올바르지 않거나 만료되었습니다.")


@router.post("/change-password", dependencies=[Depends(require_action)])
def change_password(body: ChangePasswordRequest, request: Request, response: Response):
    if body.current_password == body.new_password:
        raise HTTPException(422, "새 비밀번호는 현재 비밀번호와 달라야 합니다.")
    with connect() as db:
        user = member(db, request)
        changed = accounts.change_password(db, user["username"], body.current_password, body.new_password)
        if changed:
            return sign_in(db, changed, request, response)
    raise HTTPException(400, "현재 비밀번호가 일치하지 않습니다.")


@router.post("/favorite", dependencies=[Depends(require_action)])
def favorite(body: Favorite, request: Request):
    with connect() as db:
        user = accounts.current_user(db, token(request))
        if not user:
            raise HTTPException(401, "다시 로그인해 주세요.")
        if not accounts.set_favorite(db, user["id"], body.complex_id, body.area_group, body.save):
            raise HTTPException(404, "등록되지 않은 단지·면적군입니다.")
        return accounts.profile(db, user)


class Comparison(BaseModel):
    left_id: str = Field(min_length=1, max_length=512)
    left_area: int = Field(gt=0)
    right_id: str = Field(min_length=1, max_length=512)
    right_area: int = Field(gt=0)
    months: int
    save: bool = True
    note: str | None = Field(default=None, max_length=2000)


class Note(BaseModel):
    complex_id: str = Field(min_length=1, max_length=512)
    note: str = Field(max_length=2000)


class Seen(BaseModel):
    complex_id: str = Field(min_length=1, max_length=512)
    area_group: int = Field(gt=0)
    latest_trade_id: int = Field(ge=0)
    new_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


def member(db, request):
    user = accounts.current_user(db, token(request))
    if not user:
        raise HTTPException(401, "다시 로그인해 주세요.")
    return user


DISTRICTS = {"강남구", "강동구", "강북구", "강서구", "관악구", "광진구", "구로구", "금천구", "노원구",
             "도봉구", "동대문구", "동작구", "마포구", "서대문구", "서초구", "성동구", "성북구", "송파구",
             "양천구", "영등포구", "용산구", "은평구", "종로구", "중구", "중랑구"}


class Preferences(BaseModel):
    purpose: Literal["", "실거주", "투자 참고", "아직 미정"] = ""
    district: str = ""
    size: Literal["", "small", "medium", "large"] = ""
    price_min: float | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False)
    price_max: float | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False)

    @field_validator("district")
    @classmethod
    def district_name(cls, value):
        if value and value not in DISTRICTS:
            raise ValueError("서울 지역을 선택해 주세요.")
        return value


@router.post("/preferences", dependencies=[Depends(require_action)])
def save_preferences(body: Preferences, request: Request):
    if body.price_min is not None and body.price_max is not None and body.price_min > body.price_max:
        raise HTTPException(422, "최대 예산을 최소 예산 이상으로 입력해 주세요.")
    values = body.model_dump()
    with connect() as db:
        user = member(db, request)
        if any(value not in (None, "") for value in values.values()):
            db.execute("""INSERT INTO user_preferences(user_id,preferences) VALUES (%s,%s)
                          ON CONFLICT (user_id) DO UPDATE SET preferences=excluded.preferences""",
                       (user["id"], Jsonb(values)))
        else:
            db.execute("DELETE FROM user_preferences WHERE user_id=%s", (user["id"],))
        return accounts.profile(db, user)


class ComparisonItem(BaseModel):
    complex_id: str = Field(min_length=1, max_length=512)
    area_group: int = Field(gt=0)


class ComparisonList(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    items: list[ComparisonItem] = Field(min_length=2, max_length=4)
    months: int


class DeleteComparisonList(BaseModel):
    id: int = Field(gt=0)


@router.post("/comparison-list", dependencies=[Depends(require_action)])
def save_comparison_list(body: ComparisonList, request: Request):
    if body.months not in PUBLIC_HORIZONS or len({item.complex_id for item in body.items}) != len(body.items):
        raise HTTPException(422, "서로 다른 2~4개 단지와 전망 기간을 선택해 주세요.")
    if not body.name.strip():
        raise HTTPException(422, "비교 목록 이름을 입력해 주세요.")
    with connect() as db:
        user = member(db, request)
        db.execute("SELECT 1 FROM app_users WHERE id=%s FOR UPDATE", (user["id"],))
        for item in body.items:
            if not db.execute("SELECT 1 FROM area_groups WHERE complex_id=%s AND area_group=%s",
                              (item.complex_id, item.area_group)).fetchone():
                raise HTTPException(404, "등록되지 않은 단지·면적군입니다.")
        name = body.name.strip()
        items = Jsonb([item.model_dump() for item in body.items])
        if db.execute("""
            SELECT 1 FROM saved_comparison_lists WHERE user_id=%s AND name=%s AND items=%s AND months=%s
        """, (user["id"], name, items, body.months)).fetchone():
            return accounts.profile(db, user)
        count = db.execute("SELECT count(*) AS n FROM saved_comparison_lists WHERE user_id=%s AND months IN (3,6,12)",
                           (user["id"],)).fetchone()
        if count["n"] >= COMPARISON_LISTS_MAX:
            raise HTTPException(409, "비교 목록은 20개까지 저장할 수 있습니다. 쓰지 않는 목록을 지운 뒤 다시 저장해 주세요.")
        db.execute("INSERT INTO saved_comparison_lists(user_id,name,items,months) VALUES (%s,%s,%s,%s)",
                   (user["id"], name, items, body.months))
        return accounts.profile(db, user)


@router.post("/comparison-list/delete", dependencies=[Depends(require_action)])
def delete_comparison_list(body: DeleteComparisonList, request: Request):
    with connect() as db:
        user = member(db, request)
        db.execute("DELETE FROM saved_comparison_lists WHERE id=%s AND user_id=%s", (body.id, user["id"]))
        return accounts.profile(db, user)


@router.post("/comparison", dependencies=[Depends(require_action)])
def comparison(body: Comparison, request: Request):
    with connect() as db:
        user = member(db, request)
        if body.left_id == body.right_id or body.months not in (PUBLIC_HORIZONS if body.save else ALL_HORIZONS):
            raise HTTPException(422, "서로 다른 두 단지와 전망 기간을 선택해 주세요.")
        params = (user["id"], body.left_id, body.left_area, body.right_id, body.right_area, body.months)
        if body.save:
            valid = db.execute("""
                SELECT count(*) AS n FROM area_groups WHERE (complex_id,area_group) IN ((%s,%s),(%s,%s))
            """, params[1:5]).fetchone()
            if valid["n"] != 2:
                raise HTTPException(404, "등록되지 않은 면적군입니다.")
            db.execute("""
                INSERT INTO saved_comparisons VALUES (%s,%s,%s,%s,%s,%s,COALESCE(%s,''))
                ON CONFLICT (user_id,left_id,left_area,right_id,right_area,months)
                DO UPDATE SET note=COALESCE(%s,saved_comparisons.note)
            """, (*params, body.note, body.note))
        else:
            db.execute("""
                DELETE FROM saved_comparisons WHERE
                (user_id,left_id,left_area,right_id,right_area,months)=(%s,%s,%s,%s,%s,%s)
            """, params)
        return accounts.profile(db, user)


@router.post("/note", dependencies=[Depends(require_action)])
def save_note(body: Note, request: Request):
    with connect() as db:
        user = member(db, request)
        key = (user["id"], body.complex_id)
        if body.note.strip():
            if not db.execute("SELECT 1 FROM complexes WHERE complex_id=%s", (body.complex_id,)).fetchone():
                raise HTTPException(404, "등록되지 않은 단지입니다.")
            db.execute("""
                INSERT INTO complex_notes VALUES (%s,%s,%s) ON CONFLICT (user_id,complex_id)
                DO UPDATE SET note=excluded.note
            """, (*key, body.note.strip()))
        else:
            db.execute("DELETE FROM complex_notes WHERE user_id=%s AND complex_id=%s", key)
        return accounts.profile(db, user)


@router.post("/seen", dependencies=[Depends(require_action)])
def mark_seen(body: Seen, request: Request):
    with connect() as db:
        user = member(db, request)
        db.execute("""
            UPDATE favorites SET seen_trade=greatest(seen_trade,%s), seen_month=greatest(seen_month,%s)
            WHERE user_id=%s AND complex_id=%s AND area_group=%s
        """, (body.latest_trade_id, body.new_month or "", user["id"], body.complex_id, body.area_group))
        return accounts.profile(db, user)
