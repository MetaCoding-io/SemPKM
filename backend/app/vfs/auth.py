"""wsgidav domain controller that validates API tokens via sync SQLAlchemy.

Provides Basic auth for WebDAV clients: username is the SemPKM email,
password is a revocable API token. The token is SHA-256 hashed and checked
against the api_tokens table using a synchronous SQLAlchemy session (required
because wsgidav runs in a WSGI thread pool, not on the async event loop).
"""

import hashlib

from wsgidav.dc.base_dc import BaseDomainController

WRITE_ROLES = frozenset({"owner", "member"})
WEBDAV_WRITE_SCOPES = frozenset({"*", "objects:write", "commands:execute"})


def _extract_token_scopes(environ: dict) -> set[str]:
    """Extract API token scopes from a WSGI environ dict."""
    if "sempkm.token_scopes" in environ:
        raw = environ["sempkm.token_scopes"]
        if isinstance(raw, (set, frozenset, list, tuple)):
            return {str(s).strip() for s in raw if str(s).strip()}
    if "sempkm.token_scope" in environ:
        raw_str = str(environ["sempkm.token_scope"] or "")
        return {s.strip() for s in raw_str.split(",") if s.strip()}
    # Backward compatibility for callers/tests that set user_role without token scope
    return {"*"}


def check_webdav_write_permission(
    environ: dict,
    *,
    read_only_mount: bool = False,
    projection_reason: str | None = None,
) -> None:
    """Enforce WebDAV write authorization and read-only mount/projection guards.

    Raises DAVError(HTTP_FORBIDDEN) when:
    - The authenticated user's role is not ``owner`` or ``member`` (e.g. ``guest``).
    - The API token lacks write scope (read-only token).
    - The target mount is marked ``read_only``.
    - The target resource/collection is a read-only system projection.
    """
    from wsgidav.dav_error import DAVError, HTTP_FORBIDDEN

    user_role = str(environ.get("sempkm.user_role") or "").strip().lower()
    if user_role not in WRITE_ROLES:
        raise DAVError(
            HTTP_FORBIDDEN,
            f"WebDAV write access denied for role '{user_role or 'anonymous'}'",
        )

    token_scopes = _extract_token_scopes(environ)
    if not token_scopes.intersection(WEBDAV_WRITE_SCOPES):
        raise DAVError(
            HTTP_FORBIDDEN,
            "Read-only API token cannot perform WebDAV write operations",
        )

    if read_only_mount:
        raise DAVError(HTTP_FORBIDDEN, "Mount is marked read-only")

    if projection_reason:
        raise DAVError(HTTP_FORBIDDEN, projection_reason)


class SemPKMWsgiAuthenticator(BaseDomainController):
    """wsgidav domain controller that validates API tokens via sync SQLAlchemy."""

    def __init__(self, wsgidav_app, config: dict) -> None:
        super().__init__(wsgidav_app, config)
        # Extract db_url from wsgidav config; strip async driver prefix
        db_url = config.get("sempkm_db_url", "")
        self._sync_db_url = db_url.replace("+aiosqlite", "")

    def get_domain_realm(self, path_info: str, environ: dict) -> str:
        return "SemPKM"

    def require_authentication(self, realm: str, environ: dict) -> bool:
        return True

    def is_share_anonymous(self, path_info: str) -> bool:
        return False

    def supports_http_digest_auth(self) -> bool:
        """We only support Basic auth, not Digest."""
        return False

    def basic_auth_user(
        self, realm: str, user_name: str, password: str, environ: dict
    ) -> bool:
        """Validate username (email) + password (API token). Returns True if valid."""
        from sqlalchemy import create_engine, select
        from sqlalchemy.orm import Session

        from app.auth.models import ApiToken, User

        token_hash = hashlib.sha256(password.encode()).hexdigest()
        engine = create_engine(self._sync_db_url)
        try:
            with Session(engine) as session:
                # Load both token and user in a single join query
                user_result = session.execute(
                    select(User).where(User.email == user_name)
                )
                user = user_result.scalar_one_or_none()
                if user is None:
                    return False
                token_result = session.execute(
                    select(ApiToken).where(
                        ApiToken.user_id == user.id,
                        ApiToken.token_hash == token_hash,
                        ApiToken.revoked_at.is_(None),
                    )
                )
                token_row = token_result.scalar_one_or_none()
                if token_row:
                    # Store user info in environ for downstream use by the DAV provider.
                    # user_id and user_role are consumed by ResourceFile.end_write()
                    # to record event provenance (who made the change and in what role).
                    environ["sempkm.user_id"] = str(user.id)
                    environ["sempkm.user_email"] = user.email
                    environ["sempkm.user_role"] = user.role  # "owner", "member", or "guest"
                    environ["sempkm.token_scope"] = token_row.scope or "*"
                    environ["sempkm.token_scopes"] = token_row.scopes
                    return True
                return False
        finally:
            engine.dispose()
