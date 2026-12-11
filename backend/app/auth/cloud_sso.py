"""Opt-in Ed25519 Cloud SSO verification and Zero-Peek instance config helpers.

Supports SemPKMCloud platform handoff via short-lived (<=60s) EdDSA JWTs
when ``settings.cloud_sso_public_key`` is configured, with owner-controlled
Zero-Peek override persisted in SQL ``instance_config``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import InstanceConfig, UsedMagicToken, User

logger = logging.getLogger(__name__)

CLOUD_SSO_DISABLED_KEY = "cloud_sso_disabled"
MAX_CLOUD_SSO_TTL_SECONDS = 60
MAX_IAT_CLOCK_SKEW_SECONDS = 30


def _utcnow() -> datetime:
    """Return current UTC time as a naive datetime for SQLite compatibility."""
    return datetime.now(UTC).replace(tzinfo=None)


def parse_ed25519_public_key(raw: str) -> Ed25519PublicKey:
    """Parse an Ed25519 public key from PEM, base64, base64url, or hex.

    Supports:
    - SubjectPublicKeyInfo PEM (with literal ``\\n`` or real newlines)
    - Raw 32-byte Ed25519 public key encoded as standard base64, URL-safe
      base64 (with or without ``=`` padding), or 64-char hex.
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValueError("Empty Cloud SSO public key")

    # Handle quoted env values if any outer quotes slipped in
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1].strip()

    if "-----BEGIN" in cleaned:
        pem_text = cleaned.replace("\\n", "\n")
        key = load_pem_public_key(pem_text.encode("utf-8"))
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("Configured PEM public key is not an Ed25519 key")
        return key

    # Try 64-character hex raw 32-byte key
    if len(cleaned) == 64:
        try:
            raw_bytes = bytes.fromhex(cleaned)
            if len(raw_bytes) == 32:
                return Ed25519PublicKey.from_public_bytes(raw_bytes)
        except ValueError:
            pass

    # Try standard / URL-safe base64 (with optional missing padding)
    compact = "".join(cleaned.split())
    padded = compact + ("=" * ((4 - len(compact) % 4) % 4))
    for decoder in (
        lambda s: base64.b64decode(s, validate=True),
        lambda s: base64.urlsafe_b64decode(s),
    ):
        try:
            decoded = decoder(padded)
        except (binascii.Error, ValueError):
            continue
        if len(decoded) == 32:
            return Ed25519PublicKey.from_public_bytes(decoded)
        # Also handle base64-wrapped PEM if provided
        if b"-----BEGIN" in decoded:
            key = load_pem_public_key(decoded)
            if isinstance(key, Ed25519PublicKey):
                return key

    raise ValueError("Unsupported or invalid Ed25519 public key format")


def sanitize_next_url(next_url: str | None, default: str = "/browser/") -> str:
    """Validate *next_url* as a safe relative redirect path.

    Rejects protocol-relative URLs (``//``), backslashes (``\\``), URL schemes
    or hosts, control characters, and non-root-relative paths.
    """
    if not next_url or not isinstance(next_url, str):
        return default
    if "\\" in next_url:
        return default
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in next_url):
        return default
    if not next_url.startswith("/") or next_url.startswith("//"):
        return default

    parsed = urlsplit(next_url)
    if parsed.scheme or parsed.netloc:
        return default
    return next_url


def verify_cloud_sso_jwt(
    token: str,
    public_key: Ed25519PublicKey,
    expected_audience: str,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Strictly verify a Cloud SSO Ed25519 JWT and return its validated claims.

    Enforces:
    - Algorithm pinned strictly to ``EdDSA`` (rejects ``HS256``, ``none``, etc.)
    - Required claims: ``exp``, ``iat``, ``jti``, ``aud``, ``sub``
    - Non-empty ``expected_audience`` matching ``aud`` after trailing-slash trim
    - Short-lived TTL: ``0 < (exp - iat) <= 60`` seconds and ``iat <= now + 30``
    - Non-empty string ``jti`` and ``sub``
    """
    expected_aud = (expected_audience or "").strip().rstrip("/")
    if not expected_aud:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cloud SSO audience is not configured",
        )

    if not token or not isinstance(token, str) or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Cloud SSO token",
        )

    try:
        claims = jwt.decode(
            token.strip(),
            key=public_key,
            algorithms=["EdDSA"],
            options={
                "require": ["exp", "iat", "jti", "aud", "sub"],
                "verify_aud": False,
                "verify_iat": False,
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cloud SSO token expired",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Cloud SSO token",
        ) from exc

    aud = claims.get("aud")
    if not isinstance(aud, str) or aud.strip().rstrip("/") != expected_aud:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Cloud SSO audience",
        )

    iat = claims.get("iat")
    exp = claims.get("exp")
    if (
        not isinstance(iat, (int, float))
        or isinstance(iat, bool)
        or not isinstance(exp, (int, float))
        or isinstance(exp, bool)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Cloud SSO token timestamps",
        )

    now = time.time() if now_ts is None else float(now_ts)
    if float(iat) > now + MAX_IAT_CLOCK_SKEW_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cloud SSO token issued in the future",
        )

    ttl = float(exp) - float(iat)
    if ttl <= 0 or ttl > MAX_CLOUD_SSO_TTL_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cloud SSO token lifetime exceeds maximum 60 seconds",
        )

    jti = claims.get("jti")
    sub = claims.get("sub")
    if not isinstance(jti, str) or not jti.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Cloud SSO token jti",
        )
    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Cloud SSO token subject",
        )

    return claims


async def is_cloud_sso_disabled(db: AsyncSession) -> bool:
    """Return True if the instance owner has enabled Zero-Peek (disabled Cloud SSO)."""
    result = await db.execute(
        select(InstanceConfig).where(InstanceConfig.key == CLOUD_SSO_DISABLED_KEY)
    )
    row = result.scalar_one_or_none()
    return bool(row and row.value.strip().lower() == "true")


async def set_cloud_sso_disabled(db: AsyncSession, disabled: bool) -> None:
    """Persist the Zero-Peek toggle in ``instance_config``."""
    val = "true" if disabled else "false"
    result = await db.execute(
        select(InstanceConfig).where(InstanceConfig.key == CLOUD_SSO_DISABLED_KEY)
    )
    row = result.scalar_one_or_none()
    if row is not None:
        row.value = val
    else:
        db.add(InstanceConfig(key=CLOUD_SSO_DISABLED_KEY, value=val))
    await db.commit()


async def consume_cloud_sso_jti(
    db: AsyncSession, jti: str, exp: int | float
) -> bool:
    """Atomically record a Cloud SSO ``jti`` in ``used_magic_tokens``.

    Returns True if consumed on first use, False on replay (``IntegrityError``).
    """
    token_hash = hashlib.sha256(f"cloud_sso:{jti}".encode("utf-8")).hexdigest()
    expires_at = datetime.fromtimestamp(float(exp), tz=UTC).replace(tzinfo=None)
    entry = UsedMagicToken(
        token_hash=token_hash,
        used_at=_utcnow(),
        expires_at=expires_at,
    )
    db.add(entry)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return False
    return True


async def resolve_cloud_sso_user(db: AsyncSession, sub: str) -> User | None:
    """Resolve an existing user from a validated Cloud SSO ``sub`` claim."""
    target = sub.strip()
    if target == "owner":
        result = await db.execute(
            select(User)
            .where(User.role == "owner")
            .order_by(User.created_at.asc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    result = await db.execute(select(User).where(User.email == target).limit(1))
    return result.scalar_one_or_none()
