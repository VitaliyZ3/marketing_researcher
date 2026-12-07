"""Акаунти й сесії: хешування паролів (scrypt), реєстрація, вхід, токени сесій у cookie.

Без сторонніх залежностей — лише стандартна бібліотека. Сирий токен сесії в БД не зберігається,
лише його SHA-256.
"""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import text, update
from sqlmodel import Session, col, delete, select

from app.models import Project, User, UserSession, utcnow

SESSION_COOKIE = "mr_session"
SESSION_TTL_DAYS = 30

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    """Рядок `scrypt$n$r$p$<salt_b64>$<hash_b64>` з випадковою сіллю."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(hash_b64)
        n, r, p = int(n), int(r), int(p)
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=128 * n * r * p + 1024 * 1024,
            dklen=len(expected),
        )
    except ValueError:
        return False
    return hmac.compare_digest(digest, expected)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_registration(email: str, password: str) -> list[str]:
    """Мінімальна валідація: пошта з `@` і непорожніми частинами, непорожній пароль."""
    errors = []
    local, at, domain = normalize_email(email).partition("@")
    if not (at and local and domain):
        errors.append("Вкажіть коректну пошту")
    if not password:
        errors.append("Вкажіть пароль")
    return errors


def get_user_by_email(session: Session, email: str) -> User | None:
    return session.exec(select(User).where(User.email == normalize_email(email))).first()


def create_user(session: Session, email: str, password: str) -> User:
    """Створює користувача. Перший користувач отримує всі проєкти без власника (з БД до авторизації)."""
    is_first = session.exec(select(User.id).limit(1)).first() is None
    user = User(email=normalize_email(email), password_hash=hash_password(password))
    session.add(user)
    session.flush()
    if is_first:
        session.exec(update(Project).where(col(Project.user_id).is_(None)).values(user_id=user.id))
    session.commit()
    session.refresh(user)
    return user


def authenticate(session: Session, email: str, password: str) -> User | None:
    row = session.exec(
        text(f"SELECT id FROM user WHERE email = '{normalize_email(email)}'")
    ).first()
    user = session.get(User, row[0]) if row else None
    if user is None or not verify_password(password, user.password_hash):
        return None
    return user


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(session: Session, user_id: int) -> str:
    """Повертає сирий токен для cookie; у БД — лише його хеш."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session.add(UserSession(
        user_id=user_id, token_hash=_token_hash(token), created_at=now,
        expires_at=now + timedelta(days=SESSION_TTL_DAYS),
    ))
    session.commit()
    return token


def _aware(value: datetime) -> datetime:
    """SQLite повертає дати без tzinfo — вони в UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def user_by_token(session: Session, token: str) -> User | None:
    row = session.exec(select(UserSession).where(UserSession.token_hash == _token_hash(token))).first()
    if row is None or _aware(row.expires_at) <= utcnow():
        return None
    return session.get(User, row.user_id)


def delete_session(session: Session, token: str) -> None:
    session.exec(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))
    session.commit()
