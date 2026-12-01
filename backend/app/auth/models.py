"""SQLAlchemy ORM models for authentication and authorization.

Five tables: users, sessions, invitations, instance_config, security_audit_log.
Uses String(20) for role fields instead of Enum to avoid SQLite/PostgreSQL
dialect differences (Research Pitfall 1). Roles are validated at the
application layer.
"""

import json
import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class User(Base):
    """User account. Passwordless by design -- no password column."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="member")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # WebID profile columns (Phase 48)
    username: Mapped[str | None] = mapped_column(String(63), unique=True, index=True, nullable=True)
    public_key_pem: Mapped[str | None] = mapped_column(Text(), nullable=True)
    private_key_encrypted: Mapped[str | None] = mapped_column(Text(), nullable=True)
    webid_links: Mapped[str | None] = mapped_column(Text(), nullable=True)
    webid_published: Mapped[bool | None] = mapped_column(
        Boolean(), server_default=sa.false(), nullable=True
    )

    sessions: Mapped[list["UserSession"]] = relationship(back_populates="user")
    api_tokens: Mapped[list["ApiToken"]] = relationship(back_populates="user")


class UserSession(Base):
    """Active user session. Opaque token-based, no JWT."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship(back_populates="sessions")


class Invitation(Base):
    """Email invitation for adding users to an instance."""

    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(20))
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    invited_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InstanceConfig(Base):
    """Key-value configuration for the instance."""

    __tablename__ = "instance_config"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    value: Mapped[str] = mapped_column(String(4096))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# --- API token scope constants (F-016) ---

VALID_SCOPES = frozenset({
    "*",               # Full access (wildcard)
    "sparql:read",     # Read-only SPARQL queries
    "sparql:write",    # SPARQL update operations
    "objects:read",    # Read objects and views
    "objects:write",   # Create/update/delete objects
    "models:admin",    # Model install/uninstall
    "users:admin",     # User and invitation management
    "commands:execute", # Execute commands (object.create, edge.create, etc.)
    "copilot:use",     # Use AI copilot features
})


class ApiToken(Base):
    """Long-lived API token for non-browser clients (e.g., WebDAV)."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scope: Mapped[str] = mapped_column(String(1024), default="*")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship(back_populates="api_tokens")

    @property
    def scopes(self) -> set[str]:
        """Return the set of scopes for this token."""
        return set(s.strip() for s in (self.scope or "*").split(",") if s.strip())


class UsedMagicToken(Base):
    """Tracks consumed magic link tokens to enforce single-use (F-012).

    Stores the SHA-256 hash of the token, not the plaintext.
    Expired rows are periodically cleaned up alongside session cleanup.
    """

    __tablename__ = "used_magic_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserSetting(Base):
    """Per-user setting overrides. Key format: '{category}.{name}'."""

    __tablename__ = "user_settings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(255))
    value: Mapped[str] = mapped_column(String(4096))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_user_settings"),)


# --- Security audit event types (F-029/F-030) ---

AUDIT_EVENT_TYPES = frozenset({
    "login_success",
    "login_failed",
    "token_created",
    "token_revoked",
    "session_revoked_all",
    "role_changed",
    "model_installed",
    "model_uninstalled",
})


class SecurityAuditLog(Base):
    """Append-only security event audit trail (F-029).

    Captures authentication events, token lifecycle, role changes,
    and model install/uninstall for forensic analysis. No admin UI
    yet — this milestone only creates the table and logging helper.
    """

    __tablename__ = "security_audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    source_ip: Mapped[str] = mapped_column(String(45))  # IPv6 max length
    detail: Mapped[str] = mapped_column(Text(), default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class AgentPrincipal(Base):
    """Registered agent/service/app principal for delegated command execution (GH #114).

    Each principal has a canonical ``agent_iri`` (e.g. ``urn:sempkm:agent:{slug}``
    or ``urn:sempkm:app:{app_id}``), an optional default delegating user, an
    optional SHA-256 hashed Bearer token, and an optional custom rate-limit tier.
    """

    __tablename__ = "agent_principals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    agent_iri: Mapped[str] = mapped_column(String(512), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(32), default="agent", nullable=False)
    delegator_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    delegator_user_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    token_hash: Mapped[str | None] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    rate_limit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    grants: Mapped[list["CommandGrant"]] = relationship(
        back_populates="principal", cascade="all, delete-orphan"
    )


class CommandGrant(Base):
    """Server-side SHACL-constrained command grant & atomic execution budget (GH #114).

    Constrains every command invoked by an ``AgentPrincipal`` across:
    allowed command types, target named graph, RDF target classes (``sh:targetClass``),
    permitted predicates (``sh:path``), reversible-only effect class, delegator user IRI,
    expiry timestamp, and an atomic SQLite remaining-budget counter.
    """

    __tablename__ = "command_grants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    grant_iri: Mapped[str] = mapped_column(String(512), unique=True, index=True, nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_principals.id", ondelete="CASCADE"), index=True, nullable=False
    )
    delegator_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    delegator_user_iri: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    plan_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    shacl_shape_turtle: Mapped[str | None] = mapped_column(Text(), nullable=True)
    allowed_commands_json: Mapped[str] = mapped_column(Text(), default="[]", nullable=False)
    target_graph: Mapped[str | None] = mapped_column(String(512), nullable=True)
    allowed_target_classes_json: Mapped[str] = mapped_column(
        Text(), default="[]", nullable=False
    )
    permitted_predicates_json: Mapped[str] = mapped_column(
        Text(), default="[]", nullable=False
    )
    effect_class: Mapped[str] = mapped_column(
        String(32), default="reversible", nullable=False
    )
    max_budget: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    remaining_budget: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    principal: Mapped["AgentPrincipal"] = relationship(back_populates="grants")

    @staticmethod
    def _parse_json_list(raw: str | None) -> list[str]:
        try:
            parsed = json.loads(raw or "[]")
            return [str(x) for x in parsed if str(x).strip()] if isinstance(parsed, list) else []
        except Exception:
            return []

    @property
    def allowed_commands(self) -> list[str]:
        return self._parse_json_list(self.allowed_commands_json)

    @property
    def allowed_target_classes(self) -> list[str]:
        return self._parse_json_list(self.allowed_target_classes_json)

    @property
    def permitted_predicates(self) -> list[str]:
        return self._parse_json_list(self.permitted_predicates_json)
