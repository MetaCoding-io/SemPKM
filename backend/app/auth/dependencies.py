"""FastAPI auth dependencies for session-based authentication.

Provides get_current_user, require_role, optional_current_user, and
get_current_user_or_api dependencies that extract session cookie or
Bearer API token and verify against the database.
"""

import hashlib
import logging
import uuid as _uuid
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apps.tokens import get_app_secret, validate_app_token
from app.auth.models import AgentPrincipal, User, UserSession
from app.config import settings
from app.db.session import get_db_session

logger = logging.getLogger(__name__)

# Deterministic UUID for the synthetic demo user — never persisted to DB.
_DEMO_USER_UUID = _uuid.UUID("00000000-0000-0000-0000-000000000000")

# Track whether we've logged the demo-mode activation message.
_demo_mode_logged = False


def _demo_user() -> User:
    """Return a transient synthetic User for DEMO_MODE.

    The object is NOT added to any session — it exists only in memory.
    Role is "guest" so that downstream role checks restrict write access.
    """
    global _demo_mode_logged
    if not _demo_mode_logged:
        logger.info("DEMO_MODE active — returning synthetic guest user")
        _demo_mode_logged = True

    return User(
        id=_DEMO_USER_UUID,
        email="demo@sempkm.app",
        display_name="Demo Visitor",
        role="guest",
    )


def _utcnow() -> datetime:
    """Return current UTC time as a naive datetime for SQLite compatibility.

    SQLite stores datetimes without timezone info, so we use naive UTC
    datetimes for consistent comparisons.
    """
    return datetime.now(UTC).replace(tzinfo=None)


async def get_session_token(
    sempkm_session: str | None = Cookie(None),
) -> str:
    """Extract session token from the httpOnly cookie.

    Raises 401 if no cookie is present.
    """
    if sempkm_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return sempkm_session


async def get_current_user(
    sempkm_session: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Look up session in DB and return the authenticated user.

    In DEMO_MODE, returns a synthetic guest user immediately without
    any cookie or DB check.

    Implements sliding window: if session is past 50% of its lifetime,
    extend it by the full configured duration.

    Raises 401 if session is missing or expired (non-demo mode).
    """
    if settings.demo_mode:
        return _demo_user()

    # Require cookie (replaces the old get_session_token dependency)
    if sempkm_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    token = sempkm_session

    now = _utcnow()
    result = await db.execute(
        select(UserSession).where(
            UserSession.token == token,
            UserSession.expires_at > now,
        )
    )
    user_session = result.scalar_one_or_none()
    if user_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )

    # Sliding window: extend if past 50% of lifetime
    total_duration = timedelta(days=settings.session_duration_days)
    midpoint = user_session.expires_at - (total_duration / 2)
    if now > midpoint:
        user_session.expires_at = now + total_duration
        # Commit happens via the session dependency's try/commit pattern

    # Load the user
    user_result = await db.execute(
        select(User).where(User.id == user_session.user_id)
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user


def require_role(*roles: str):
    """Factory returning a dependency that checks the user's role.

    Usage:
        @router.get("/admin", dependencies=[Depends(require_role("owner"))])

    Or to get the user object:
        user: User = Depends(require_role("owner", "member"))
    """

    async def _check_role(
        current_user: User = Depends(get_current_user),
    ) -> User:
        if current_user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(roles)}",
            )
        return current_user

    return _check_role


def require_role_or_api(*roles: str):
    """Factory returning a dependency that checks the user's role.

    Like require_role, but accepts both session cookie and Bearer API
    token authentication via get_current_user_or_api.

    Usage for API endpoints that need Bearer token support:
        @router.post("/commands", dependencies=[Depends(require_role_or_api("owner", "member"))])
    """

    async def _check_role(
        current_user: User = Depends(get_current_user_or_api),
    ) -> User:
        if current_user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(roles)}",
            )
        return current_user

    return _check_role


async def optional_current_user(
    sempkm_session: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db_session),
) -> User | None:
    """Same as get_current_user but returns None instead of 401.

    In DEMO_MODE, returns a synthetic guest user (never None).

    For endpoints that behave differently for authenticated vs unauthenticated
    users (e.g., the setup status page).
    """
    if settings.demo_mode:
        return _demo_user()
    if sempkm_session is None:
        return None

    now = _utcnow()
    result = await db.execute(
        select(UserSession).where(
            UserSession.token == sempkm_session,
            UserSession.expires_at > now,
        )
    )
    user_session = result.scalar_one_or_none()
    if user_session is None:
        return None

    user_result = await db.execute(
        select(User).where(User.id == user_session.user_id)
    )
    return user_result.scalar_one_or_none()


def _extract_bearer_token(authorization: str | None) -> str | None:
    """Parse the Authorization header and return the Bearer token.

    Returns None if the header is absent, empty, or uses a non-Bearer scheme.
    """
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token if token else None


def generate_agent_token(
    agent_id: str,
    *,
    delegator: str | None = None,
    plan_iri: str | None = None,
    scopes: list[str] | None = None,
    rate_limit: str | None = None,
    ttl_seconds: int = 3600,
) -> str:
    """Generate a signed HS256 JWT for an agent principal (``sub: "agent:{agent_id}"``)."""
    now = datetime.now(UTC)
    claims: dict = {
        "sub": f"agent:{agent_id}",
        "scopes": scopes or ["commands:execute", "sparql:read"],
        "iat": now,
        "exp": now + timedelta(seconds=ttl_seconds),
    }
    if delegator:
        claims["delegator"] = delegator
    if plan_iri:
        claims["plan_iri"] = plan_iri
    if rate_limit:
        claims["rate_limit"] = rate_limit
    return jwt.encode(claims, get_app_secret(f"agent:{agent_id}"), algorithm="HS256")


def _verify_app_jwt(bearer_token: str, request: Request) -> User | None:
    """Authenticate a per-app HS256 JWT (``sub: "app:{app_id}"``).

    Returns:
        A transient ``User(role="member")`` for valid running-app tokens.
        ``None`` if *bearer_token* is not an ``app:*`` 3-part JWT so normal
        SQLite ``verify_api_token`` handling proceeds unchanged.

    Raises:
        HTTPException(401): If the token claims ``sub: "app:*"`` but fails
            signature/expiry validation, has an empty app ID, or belongs to a
            stopped/uninstalled app.
    """
    if bearer_token.count(".") != 2:
        return None

    try:
        unverified = jwt.decode(
            bearer_token,
            options={"verify_signature": False, "verify_exp": False},
        )
    except jwt.InvalidTokenError:
        return None

    sub = unverified.get("sub") if isinstance(unverified, dict) else None
    if not isinstance(sub, str) or not sub.startswith("app:"):
        return None

    app_id = sub[4:]
    if not app_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired API token",
        )

    claims = validate_app_token(bearer_token, get_app_secret(app_id))
    if claims is None or claims.get("sub") != f"app:{app_id}":
        logger.warning(
            "auth.app_jwt_failed app_id=%s source_ip=%s",
            app_id,
            request.client.host if request.client else "unknown",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired API token",
        )

    app_manager = getattr(request.app.state, "app_manager", None)
    scopes: set[str] = set()
    allowed_commands: set[str] | None = None
    if app_manager is not None and hasattr(app_manager, "get_token"):
        if app_manager.get_token(app_id) is None:
            logger.warning(
                "auth.app_jwt_stopped app_id=%s source_ip=%s",
                app_id,
                request.client.host if request.client else "unknown",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired API token",
            )
        manifest = app_manager.registry.get_manifest(app_id)
        if manifest is not None:
            if manifest.permissions.sparql.read:
                scopes.add("sparql:read")
            if manifest.permissions.commands:
                scopes.add("commands:execute")
                allowed_commands = set(manifest.permissions.commands)
    else:
        raw_perms = claims.get("permissions")
        if isinstance(raw_perms, dict) and raw_perms:
            sparql_perms = raw_perms.get("sparql")
            if isinstance(sparql_perms, dict) and sparql_perms.get("read"):
                scopes.add("sparql:read")
            if raw_perms.get("commands"):
                scopes.add("commands:execute")
                if isinstance(raw_perms.get("commands"), list):
                    allowed_commands = set(str(c) for c in raw_perms["commands"])
        else:
            scopes = {"sparql:read", "commands:execute"}

    request.state.auth_method = "bearer"
    request.state.api_token_scopes = scopes
    request.state.api_token_id = f"app:{app_id}"
    request.state.app_id = app_id
    request.state.is_service_principal = True
    request.state.principal_type = "app"
    request.state.agent_iri = f"urn:sempkm:app:{app_id}"
    request.state.app_allowed_commands = allowed_commands
    if isinstance(claims.get("delegator"), str) and claims["delegator"].strip():
        request.state.delegator_user_iri = claims["delegator"].strip()
    if isinstance(claims.get("plan_iri") or claims.get("grant_iri"), str):
        request.state.plan_iri = (claims.get("plan_iri") or claims.get("grant_iri")).strip()
    if isinstance(claims.get("rate_limit"), str) and claims["rate_limit"].strip():
        request.state.agent_rate_limit = claims["rate_limit"].strip()

    return User(
        id=_uuid.uuid5(_uuid.NAMESPACE_URL, f"urn:sempkm:app:{app_id}"),
        email=f"app:{app_id}@sempkm.local",
        display_name=f"App: {app_id}",
        role="member",
    )


async def _resolve_delegator_role(
    db: AsyncSession, principal: AgentPrincipal
) -> tuple[str, str | None]:
    """Return ``(effective_role, delegator_user_iri)`` for a DB-backed AgentPrincipal."""
    delegator_iri = principal.delegator_user_iri
    if principal.delegator_user_id is not None:
        if not delegator_iri:
            delegator_iri = f"urn:sempkm:user:{principal.delegator_user_id}"
        user_res = await db.execute(
            select(User).where(User.id == principal.delegator_user_id)
        )
        delegator_user = user_res.scalar_one_or_none()
        if isinstance(delegator_user, User) and delegator_user.role == "guest":
            return "guest", delegator_iri
    return "member", delegator_iri


async def _verify_agent_jwt(
    bearer_token: str, request: Request, db: AsyncSession
) -> User | None:
    """Authenticate an agent HS256 JWT (``sub: "agent:{agent_id}"``)."""
    if bearer_token.count(".") != 2:
        return None

    try:
        unverified = jwt.decode(
            bearer_token,
            options={"verify_signature": False, "verify_exp": False},
        )
    except jwt.InvalidTokenError:
        return None

    sub = unverified.get("sub") if isinstance(unverified, dict) else None
    if not isinstance(sub, str) or not sub.startswith("agent:"):
        return None

    agent_id = sub[6:]
    if not agent_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired API token",
        )

    claims = validate_app_token(bearer_token, get_app_secret(f"agent:{agent_id}"))
    if claims is None or claims.get("sub") != f"agent:{agent_id}":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired API token",
        )

    agent_iri = (
        agent_id
        if agent_id.startswith(("urn:", "http://", "https://"))
        else f"urn:sempkm:agent:{agent_id}"
    )

    principal_res = await db.execute(
        select(AgentPrincipal).where(AgentPrincipal.agent_iri == agent_iri)
    )
    principal = principal_res.scalar_one_or_none()
    if isinstance(principal, AgentPrincipal):
        if principal.revoked_at is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired API token",
            )
        if not principal.enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Agent principal is disabled",
            )
        effective_role, delegator_iri = await _resolve_delegator_role(db, principal)
        principal_id = str(principal.id)
        principal_type = principal.principal_type
        display_name = principal.name
        rate_limit = principal.rate_limit or claims.get("rate_limit")
        has_registered = True
    else:
        effective_role = "member"
        delegator_iri = claims.get("delegator")
        principal_id = None
        principal_type = "agent"
        display_name = f"Agent: {agent_id}"
        rate_limit = claims.get("rate_limit")
        has_registered = False

    if isinstance(claims.get("delegator"), str) and claims["delegator"].strip():
        delegator_iri = claims["delegator"].strip()

    raw_scopes = claims.get("scopes")
    if isinstance(raw_scopes, list):
        scopes = {str(s) for s in raw_scopes if str(s).strip()}
    else:
        scopes = {"commands:execute", "sparql:read"}

    request.state.auth_method = "bearer"
    request.state.api_token_scopes = scopes
    request.state.api_token_id = f"agent:{principal_id or agent_id}"
    request.state.is_service_principal = True
    request.state.has_registered_agent_principal = has_registered
    request.state.principal_type = principal_type
    request.state.agent_iri = agent_iri
    request.state.agent_principal_id = principal_id
    request.state.delegator_user_iri = delegator_iri
    if isinstance(claims.get("plan_iri") or claims.get("grant_iri"), str):
        request.state.plan_iri = (claims.get("plan_iri") or claims.get("grant_iri")).strip()
    if isinstance(rate_limit, str) and rate_limit.strip():
        request.state.agent_rate_limit = rate_limit.strip()

    return User(
        id=_uuid.uuid5(_uuid.NAMESPACE_URL, agent_iri),
        email=f"{agent_iri}@sempkm.local",
        display_name=display_name,
        role=effective_role,
    )


async def _verify_agent_opaque_token(
    bearer_token: str, request: Request, db: AsyncSession
) -> User | None:
    """Authenticate an opaque Bearer token registered on ``agent_principals``."""
    token_hash = hashlib.sha256(bearer_token.encode()).hexdigest()
    result = await db.execute(
        select(AgentPrincipal).where(AgentPrincipal.token_hash == token_hash)
    )
    principal = result.scalar_one_or_none()
    if not isinstance(principal, AgentPrincipal):
        return None

    if principal.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired API token",
        )
    if not principal.enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent principal is disabled",
        )

    effective_role, delegator_iri = await _resolve_delegator_role(db, principal)

    request.state.auth_method = "bearer"
    request.state.api_token_scopes = {"commands:execute", "sparql:read"}
    request.state.api_token_id = f"agent:{principal.id}"
    request.state.is_service_principal = True
    request.state.has_registered_agent_principal = True
    request.state.principal_type = principal.principal_type
    request.state.agent_principal_id = str(principal.id)
    request.state.agent_iri = principal.agent_iri
    request.state.delegator_user_iri = delegator_iri
    request.state.agent_rate_limit = principal.rate_limit

    return User(
        id=_uuid.uuid5(_uuid.NAMESPACE_URL, principal.agent_iri),
        email=f"{principal.agent_iri}@sempkm.local",
        display_name=principal.name,
        role=effective_role,
    )


async def get_current_user_or_api(
    request: Request,
    sempkm_session: str | None = Cookie(None),
    authorization: str | None = Header(None),
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Resolve a User from either a session cookie or a Bearer API token.

    Auth resolution order:
    1. Session cookie (``sempkm_session``) — same DB lookup as ``get_current_user``
    2. Bearer token from ``Authorization`` header — app JWT, agent JWT,
       ``AgentPrincipal`` token, or user ``ApiToken`` via ``AuthService``
    3. If neither succeeds, raises HTTP 401.

    In DEMO_MODE, returns a synthetic guest user immediately.

    This is the standard dependency for M013 API-surface endpoints that
    must accept both htmx (cookie) and external (Bearer) clients.
    """
    if settings.demo_mode:
        return _demo_user()
    # --- Path 1: session cookie ---
    if sempkm_session is not None:
        now = _utcnow()
        result = await db.execute(
            select(UserSession).where(
                UserSession.token == sempkm_session,
                UserSession.expires_at > now,
            )
        )
        user_session = result.scalar_one_or_none()
        if user_session is not None:
            # Sliding window: extend if past 50% of lifetime
            total_duration = timedelta(days=settings.session_duration_days)
            midpoint = user_session.expires_at - (total_duration / 2)
            if now > midpoint:
                user_session.expires_at = now + total_duration

            user_result = await db.execute(
                select(User).where(User.id == user_session.user_id)
            )
            user = user_result.scalar_one_or_none()
            if user is not None:
                logger.debug("dual-auth resolved via session cookie for user=%s", user.email)
                # Mark auth method as session — scope enforcement is bypassed
                request.state.auth_method = "session"
                request.state.is_service_principal = False
                return user

    # --- Path 2: Bearer API token (app JWT, agent JWT, agent token, or user API token) ---
    bearer_token = _extract_bearer_token(authorization)
    if bearer_token is not None:
        app_user = _verify_app_jwt(bearer_token, request)
        if app_user is not None:
            app_iri = request.state.agent_iri
            principal_res = await db.execute(
                select(AgentPrincipal).where(AgentPrincipal.agent_iri == app_iri)
            )
            principal = principal_res.scalar_one_or_none()
            if isinstance(principal, AgentPrincipal):
                if principal.revoked_at is not None:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid or expired API token",
                    )
                if not principal.enabled:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Agent principal is disabled",
                    )
                effective_role, delegator_iri = await _resolve_delegator_role(db, principal)
                app_user.role = effective_role
                request.state.agent_principal_id = str(principal.id)
                request.state.has_registered_agent_principal = True
                if not getattr(request.state, "delegator_user_iri", None) and delegator_iri:
                    request.state.delegator_user_iri = delegator_iri
                if principal.rate_limit:
                    request.state.agent_rate_limit = principal.rate_limit
            logger.debug(
                "dual-auth resolved via app JWT for app_id=%s",
                request.state.app_id,
            )
            return app_user

        agent_jwt_user = await _verify_agent_jwt(bearer_token, request, db)
        if agent_jwt_user is not None:
            logger.debug(
                "dual-auth resolved via agent JWT for agent_iri=%s",
                request.state.agent_iri,
            )
            return agent_jwt_user

        agent_user = await _verify_agent_opaque_token(bearer_token, request, db)
        if agent_user is not None:
            logger.debug(
                "dual-auth resolved via agent token for agent_iri=%s",
                request.state.agent_iri,
            )
            return agent_user

        auth_service = request.app.state.auth_service
        user, token_row = await auth_service.verify_api_token(bearer_token)
        if user is not None:
            logger.debug("dual-auth resolved via Bearer token for user=%s", user.email)
            # Store token metadata on request.state for scope enforcement
            request.state.api_token_scopes = token_row.scopes
            request.state.api_token_id = str(token_row.id)
            request.state.auth_method = "bearer"
            request.state.is_service_principal = False
            return user
        # Token was provided but invalid — give a specific message
        logger.warning(
            "auth.bearer_failed source_ip=%s token_prefix=%s",
            request.client.host if request.client else "unknown",
            bearer_token[:8] + "..." if len(bearer_token) > 8 else "***",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired API token",
        )

    # --- Neither method succeeded ---
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
    )


def scope_required(*required_scopes: str):
    """Factory returning a dependency that enforces API token scopes.

    For session-authenticated requests (cookie), scope check is bypassed —
    sessions inherit full permissions from the user's role.

    For Bearer-token requests, the token must have at least one of the
    required scopes (or the wildcard '*').

    Usage:
        @router.get("/sparql", dependencies=[Depends(scope_required("sparql:read"))])

    Or stacked with role check:
        user: User = Depends(require_role_or_api("owner", "member"))
        # + dependencies=[Depends(scope_required("commands:execute"))]
    """

    async def _check_scope(
        request: Request,
        user: User = Depends(get_current_user_or_api),
    ) -> User:
        # Session auth bypasses scope check
        auth_method = getattr(request.state, "auth_method", "session")
        if auth_method != "bearer":
            return user

        token_scopes: set[str] = getattr(request.state, "api_token_scopes", set())
        token_id: str = getattr(request.state, "api_token_id", "unknown")

        # Wildcard grants everything
        if "*" in token_scopes:
            return user

        # Check if any required scope is present
        if not token_scopes.intersection(required_scopes):
            logger.warning(
                "Scope enforcement denied: token=%s scopes=%s required=%s endpoint=%s",
                token_id,
                ",".join(sorted(token_scopes)),
                ",".join(sorted(required_scopes)),
                request.url.path,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Token lacks required scope: {', '.join(required_scopes)}",
            )
        return user

    return _check_scope
