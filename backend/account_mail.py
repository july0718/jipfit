"""SMTP verification email delivery using the Python standard library."""
from email.message import EmailMessage
import os
import smtplib
import ssl


class MailConfigError(RuntimeError):
    """Raised when SMTP environment variables are missing or invalid."""


class MailDeliveryError(RuntimeError):
    """Raised when sending a verification email via SMTP fails."""


SUBJECTS = {
    "register": "[집핏] 회원가입 이메일 인증번호 안내",
    "reset_password": "[집핏] 비밀번호 재설정 인증번호 안내",
}


def send_verification_email(recipient: str, code: str, purpose: str) -> None:
    """Send a 6-digit verification code email via SMTP."""
    subject = SUBJECTS.get(purpose)
    if subject is None:
        raise ValueError(f"unsupported email purpose: {purpose}")

    host = (os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
    raw_port = (os.environ.get("SMTP_PORT") or "587").strip()
    try:
        port = int(raw_port)
    except ValueError:
        raise MailConfigError("invalid SMTP_PORT") from None

    username = (os.environ.get("SMTP_USERNAME") or "").strip()
    password = os.environ.get("SMTP_PASSWORD") or ""
    sender = (os.environ.get("SMTP_FROM") or username).strip()
    use_tls = (os.environ.get("SMTP_USE_TLS") or "1").strip().lower() not in {"0", "false", "no", "off"}

    if not host or not username or not password or not sender:
        raise MailConfigError("SMTP credentials not configured")

    action_label = "회원가입" if purpose == "register" else "비밀번호 재설정"
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(
        f"안녕하세요, 집핏입니다.\n\n"
        f"{action_label} 인증번호는 [{code}] 입니다.\n"
        f"인증번호는 발송 시점부터 10분 동안 유효합니다.\n\n"
        f"본인이 요청하지 않은 경우 이 메일을 무시해 주세요.\n"
    )

    try:
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            if use_tls:
                smtp.starttls(context=ssl.create_default_context())
            smtp.login(username, password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        raise MailDeliveryError(f"SMTP delivery failed ({type(exc).__name__})") from None
