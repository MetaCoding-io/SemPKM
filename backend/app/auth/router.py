"""Auth endpoints: setup, magic-link, verify, logout, me, status.

Cookie settings:
- httponly=True (not accessible from JavaScript)
- samesite="lax" (sent with same-site and top-level navigation)
- secure=settings.cookie_secure (True by default; set COOKIE_SECURE=false for local HTTP dev)
- max_age based on settings.session_duration_days
- key name: "sempkm_session"
"""

import logging
from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.audit import log_security_event
from app.auth.cloud_sso import (
    consume_cloud_sso_jti,
    is_cloud_sso_disabled,
    parse_ed25519_public_key,
    resolve_cloud_sso_user,
    sanitize_next_url,
    set_cloud_sso_disabled,
    verify_cloud_sso_jwt,
)
from app.auth.dependencies import get_current_user, get_session_token, require_role
from app.auth.models import User
from app.auth.rate_limit import limiter
from app.auth.schemas import (
    AuthResponse,
    CloudSsoSettingsResponse,
    CloudSsoSettingsUpdateRequest,
    CreateTokenRequest,
    CreateTokenResponse,
    InviteRequest,
    InviteResponse,
    LogoutResponse,
    MagicLinkRequest,
    MagicLinkResponse,
    RevokeAllSessionsResponse,
    SetupRequest,
    SetupResponse,
    StatusResponse,
    TokenListItem,
    VerifyTokenRequest,
)
from app.auth.service import AuthService
from app.auth.tokens import create_magic_link_token, delete_setup_token, verify_magic_link_token
from app.config import settings
from app.db.session import get_db_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_MAX_AGE = settings.session_duration_days * 86400


def _set_session_cookie(response: Response, token: str) -> None:
    """Set the httpOnly session cookie on a response."""
    response.set_cookie(
        key="sempkm_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=COOKIE_MAX_AGE,
    )


def _get_auth_service(request: Request) -> AuthService:
    """Get AuthService from app state."""
    return request.app.state.auth_service


def _client_ip(request: Request) -> str:
    """Extract client IP from request."""
    return request.client.host if request.client else "unknown"


async def _audit(request: Request, event_type: str, **kwargs) -> None:
    """Fire-and-forget audit log entry. Silent no-op if session factory unavailable."""
    factory = getattr(request.app.state, "async_session_factory", None)
    if factory is None:
        return
    await log_security_event(factory, event_type, _client_ip(request), **kwargs)


@router.get("/status", response_model=StatusResponse)
async def auth_status(request: Request):
    """Public endpoint: whether setup is complete and setup_mode is active."""
    # In demo mode, always report setup as complete so the client JS
    # skips the setup wizard redirect and lets anonymous users through.
    if settings.demo_mode:
        return StatusResponse(setup_complete=True, setup_mode=False, instance_configured=True)
    auth_service = _get_auth_service(request)
    setup_complete = await auth_service.is_setup_complete()
    setup_mode = getattr(request.app.state, "setup_mode", False)

    # Check if instance deployment config exists
    from app.instance_config import DEFAULT_CONFIG_PATH
    instance_configured = DEFAULT_CONFIG_PATH.is_file()

    return StatusResponse(
        setup_complete=setup_complete,
        setup_mode=setup_mode,
        instance_configured=instance_configured,
    )


@router.post("/setup", response_model=SetupResponse)
async def setup(
    body: SetupRequest,
    request: Request,
    response: Response,
):
    """Claim the instance with the setup token.

    Creates the owner user, creates a session, sets the httpOnly cookie,
    deletes the setup token file, and disables setup mode.
    """
    # Verify setup mode is active
    if not getattr(request.app.state, "setup_mode", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Setup already completed",
        )

    # Verify setup token matches
    expected_token = getattr(request.app.state, "setup_token", None)
    if expected_token is None or body.token != expected_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid setup token",
        )

    auth_service = _get_auth_service(request)

    # Create owner user
    email = body.email or "owner@local"
    try:
        user = await auth_service.create_owner(email)
    except ValueError as e:
        logger.warning("Setup create_owner failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Setup failed — invalid request",
        ) from e

    # Create session
    session = await auth_service.create_session(user)
    _set_session_cookie(response, session.token)

    # Disable setup mode
    delete_setup_token()
    request.app.state.setup_mode = False
    request.app.state.setup_token = None

    # Materialize deferred starter seed data once setup completes (GH #69)
    if body.include_seed:
        model_service = getattr(request.app.state, "model_service", None)
        if model_service is not None:
            from app.services.models import ensure_starter_seed

            starter_path = getattr(
                request.app.state,
                "starter_model_path",
                Path("/app/models/basic-pkm"),
            )
            try:
                await ensure_starter_seed(
                    model_service,
                    starter_path,
                    user_id=user.id,
                )
            except Exception:
                logger.warning(
                    "Starter seed installation after setup failed (non-fatal)",
                    exc_info=True,
                )

    # Seed starter dashboard/workflow for the newly created owner if services are available
    dashboard_service = getattr(request.app.state, "dashboard_service", None)
    workflow_service = getattr(request.app.state, "workflow_service", None)
    if dashboard_service is not None and workflow_service is not None:
        try:
            from app.dashboard.seed import seed_sample_data

            await seed_sample_data(dashboard_service, workflow_service, user.id)
        except Exception:
            logger.warning(
                "Sample dashboard/workflow seed after setup failed (non-fatal)",
                exc_info=True,
            )

    logger.info("Instance setup complete. Owner: %s", email)
    return SetupResponse(message="Setup complete", user_id=str(user.id))


@router.post("/magic-link", response_model=MagicLinkResponse)
@limiter.limit("5/minute")
async def request_magic_link(body: MagicLinkRequest, request: Request):
    """Request a magic link login email.

    When SMTP is configured, sends the token via email and returns a
    generic message. When SMTP is not configured (local instances),
    returns the token directly in the response — but only if the email
    belongs to an existing user or has a pending invitation (F-018).
    """
    smtp_configured = bool(settings.smtp_host)

    # F-018: When SMTP is not configured, only generate tokens for known users
    # or pending invitations. Return generic message for unknowns.
    if not smtp_configured:
        auth_service = _get_auth_service(request)
        user = await auth_service.get_user_by_email(body.email)
        has_invitation = await auth_service.has_pending_invitation(body.email)
        if user is None and not has_invitation:
            # Don't reveal whether the email exists — return generic response
            logger.info("Magic link requested for unknown email (no-SMTP mode)")
            return MagicLinkResponse(
                message="If this email is registered, a login link has been sent."
            )

    token = create_magic_link_token(body.email)

    if smtp_configured:
        from app.services.email import send_magic_link_email
        # Use configured base URL or derive from request
        base_url = settings.app_base_url or str(request.base_url).rstrip("/")
        sent = await send_magic_link_email(body.email, token, base_url)
        if not sent:
            # SMTP delivery failed -- fall through to console fallback
            logger.warning("SMTP delivery failed for %s, falling back to console", body.email)
            # F-028: Log only first 8 chars of token
            logger.info("Magic link token for %s: %s...", body.email, token[:8])
        else:
            return MagicLinkResponse(
                message="If this email is registered, a login link has been sent."
            )

    # No SMTP — log truncated token and return it directly for local instances
    if not smtp_configured:
        # F-028: Log only first 8 chars of token
        logger.info("Magic link token for %s: %s...", body.email, token[:8])
    return MagicLinkResponse(
        message="No email configured. Use the token below to log in.",
        token=token,
    )


@router.post("/verify", response_model=AuthResponse)
@limiter.limit("10/minute")
async def verify_token(
    body: VerifyTokenRequest,
    request: Request,
    response: Response,
):
    """Verify a magic link token and create a session.

    Enforces single-use: a token that has already been consumed returns 401.
    If the user doesn't exist yet (first magic link login), creates them
    as a member.
    """
    email = verify_magic_link_token(body.token)
    if email is None:
        ip = _client_ip(request)
        logger.warning(
            "auth.verify_failed source_ip=%s reason=invalid_or_expired_token",
            ip,
        )
        await _audit(
            request,
            "login_failed",
            detail={"reason": "invalid_or_expired_token"},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired token",
        )

    auth_service = _get_auth_service(request)

    # F-012: Single-use enforcement — check and consume atomically
    from datetime import datetime, timedelta, timezone
    # The token has max_age=600s by default; store that as the expiry for cleanup
    expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=600)
    consumed = await auth_service.check_and_consume_magic_token(body.token, expires_at)
    if not consumed:
        ip = _client_ip(request)
        logger.warning(
            "auth.verify_failed source_ip=%s reason=token_replay email=%s",
            ip,
            email,
        )
        await _audit(
            request,
            "login_failed",
            detail={"reason": "token_replay", "email": email},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has already been used",
        )

    # Get or create user
    user = await auth_service.get_user_by_email(email)
    if user is None:
        user = await auth_service.create_user(email, "member")

    # Create session
    session = await auth_service.create_session(user)
    _set_session_cookie(response, session.token)

    await _audit(
        request,
        "login_success",
        user_id=user.id,
        detail={"email": user.email},
    )

    return AuthResponse(
        user_id=str(user.id),
        email=user.email,
        role=user.role,
        display_name=user.display_name,
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    token: str = Depends(get_session_token),
    current_user: User = Depends(get_current_user),
):
    """Logout: revoke the current session and clear the cookie."""
    auth_service = _get_auth_service(request)
    await auth_service.revoke_session(token)
    response.delete_cookie(key="sempkm_session")
    return LogoutResponse(message="Logged out successfully")


@router.post("/sessions/revoke-all", response_model=RevokeAllSessionsResponse)
async def revoke_all_sessions(
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
):
    """Revoke all sessions for the current user, then create a fresh one.

    The caller stays logged in via a new session cookie.
    """
    auth_service = _get_auth_service(request)
    revoked = await auth_service.revoke_all_sessions(current_user.id)
    logger.info(
        "Revoked %d session(s) for user %s (revoke-all)",
        revoked,
        current_user.id,
    )

    await _audit(
        request,
        "session_revoked_all",
        user_id=current_user.id,
        detail={"revoked_count": revoked},
    )

    # Create a fresh session so the caller stays logged in
    new_session = await auth_service.create_session(current_user)
    _set_session_cookie(response, new_session.token)

    return RevokeAllSessionsResponse(
        revoked_count=revoked,
        message=f"Revoked {revoked} session(s). New session created.",
    )


@router.get("/me", response_model=AuthResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    """Get the current authenticated user's info."""
    return AuthResponse(
        user_id=str(current_user.id),
        email=current_user.email,
        role=current_user.role,
        display_name=current_user.display_name,
    )


@router.post("/invite", response_model=InviteResponse)
async def invite_user(
    body: InviteRequest,
    request: Request,
    current_user: User = Depends(require_role("owner")),
):
    """Invite a user to the instance. Owner only."""
    auth_service = _get_auth_service(request)
    invitation = await auth_service.create_invitation(
        email=body.email,
        role=body.role,
        invited_by=current_user.id,
    )
    return InviteResponse(
        message=f"Invitation sent to {body.email}",
        invitation_id=str(invitation.id),
    )


@router.post(
    "/tokens",
    response_model=CreateTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("5/minute")
async def create_api_token(
    body: CreateTokenRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """Create a new API token for the current user.

    The plaintext token is returned exactly once in the response.
    Only the SHA-256 hash is stored in the database.
    Optionally accepts a comma-separated scope string (defaults to '*').
    """
    from app.auth.models import VALID_SCOPES

    # Validate and normalize scope
    scope = (body.scope or "*").strip()
    if scope != "*":
        requested = {s.strip() for s in scope.split(",") if s.strip()}
        invalid = requested - VALID_SCOPES
        if invalid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid scope(s): {', '.join(sorted(invalid))}",
            )
        scope = ",".join(sorted(requested))

    auth_service = _get_auth_service(request)
    if not hasattr(auth_service, "create_api_token"):
        logger.warning("AuthService does not support create_api_token")
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="API token creation not available",
        )
    plaintext, token_obj = await auth_service.create_api_token(
        user_id=current_user.id,
        name=body.name,
        scope=scope,
    )

    await _audit(
        request,
        "token_created",
        user_id=current_user.id,
        detail={"token_name": body.name, "scope": scope},
    )

    return CreateTokenResponse(
        token=plaintext,
        id=str(token_obj.id),
        name=token_obj.name,
        scope=token_obj.scope,
        created_at=token_obj.created_at.isoformat(),
    )


@router.get("/tokens", response_model=list[TokenListItem])
async def list_api_tokens(
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """List all API tokens for the current user (no plaintext values)."""
    auth_service = _get_auth_service(request)
    tokens = await auth_service.list_api_tokens(current_user.id)
    return [
        TokenListItem(
            id=str(t.id),
            name=t.name,
            scope=t.scope or "*",
            created_at=t.created_at.isoformat(),
        )
        for t in tokens
    ]


@router.delete(
    "/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_api_token(
    token_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """Revoke (delete) an API token. Returns 204 on success, 404 if not found."""
    auth_service = _get_auth_service(request)
    deleted = await auth_service.revoke_api_token(current_user.id, token_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Token not found",
        )

    await _audit(
        request,
        "token_revoked",
        user_id=current_user.id,
        detail={"token_id": str(token_id)},
    )


@router.get("/cloud-sso")
@limiter.limit("20/minute")
async def cloud_sso_login(
    request: Request,
    token: str = "",
    next_url: str = Query(default="/browser/", alias="next"),
    db: AsyncSession = Depends(get_db_session),
):
    """Opt-in Ed25519 Cloud SSO handoff endpoint.

    Disabled (404) on self-hosted installs where ``CLOUD_SSO_PUBLIC_KEY`` is unset.
    When enabled and not blocked by the owner Zero-Peek toggle, verifies a
    short-lived (<=60s) EdDSA JWT, enforces single-use replay protection via
    ``used_magic_tokens``, creates a session cookie, and redirects to a safe
    relative ``next`` path.
    """
    if not settings.cloud_sso_public_key.strip():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )

    if await is_cloud_sso_disabled(db):
        await _audit(request, "cloud_sso_blocked_zero_peek")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cloud SSO is disabled by instance owner",
        )

    try:
        public_key = parse_ed25519_public_key(settings.cloud_sso_public_key)
    except Exception:
        logger.error("Cloud SSO public key could not be parsed", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cloud SSO public key is misconfigured",
        )

    claims = verify_cloud_sso_jwt(token, public_key, settings.app_base_url)
    jti = claims["jti"].strip()
    exp = claims["exp"]
    sub = claims["sub"].strip()

    consumed = await consume_cloud_sso_jti(db, jti, exp)
    if not consumed:
        await _audit(
            request,
            "cloud_sso_replay_rejected",
            detail={"jti": jti},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cloud SSO token already used",
        )

    auth_service = _get_auth_service(request)
    if not await auth_service.is_setup_complete():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Instance setup incomplete",
        )

    user = await resolve_cloud_sso_user(db, sub)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Target user not found or setup incomplete",
        )

    user_session = await auth_service.create_session(user)
    await _audit(
        request,
        "cloud_sso_login",
        user_id=user.id,
        detail={"email": user.email, "jti": jti},
    )

    safe_next = sanitize_next_url(next_url)
    resp = RedirectResponse(url=safe_next, status_code=status.HTTP_302_FOUND)
    _set_session_cookie(resp, user_session.token)
    return resp


@router.get("/cloud-sso/settings", response_model=CloudSsoSettingsResponse)
async def get_cloud_sso_settings(
    current_user: User = Depends(require_role("owner")),
    db: AsyncSession = Depends(get_db_session),
):
    """Return Cloud SSO configuration and owner Zero-Peek status (owner only)."""
    return CloudSsoSettingsResponse(
        configured=bool(settings.cloud_sso_public_key.strip()),
        zero_peek_disabled=await is_cloud_sso_disabled(db),
    )


@router.post("/cloud-sso/settings", response_model=CloudSsoSettingsResponse)
async def update_cloud_sso_settings(
    body: CloudSsoSettingsUpdateRequest,
    request: Request,
    current_user: User = Depends(require_role("owner")),
    db: AsyncSession = Depends(get_db_session),
):
    """Persist owner Zero-Peek Cloud SSO disable toggle (owner only)."""
    await set_cloud_sso_disabled(db, body.zero_peek_disabled)
    await _audit(
        request,
        "cloud_sso_zero_peek_updated",
        user_id=current_user.id,
        detail={"zero_peek_disabled": body.zero_peek_disabled},
    )
    return CloudSsoSettingsResponse(
        configured=bool(settings.cloud_sso_public_key.strip()),
        zero_peek_disabled=body.zero_peek_disabled,
    )
