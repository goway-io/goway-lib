"""Auth dependencies shared by every service.

Every service checks the caller's own access token (`Authorization: Bearer`); the edge passes it through and
decides nothing (ADR-010). The check enforces the two staleness rules too (role rv, per-user revocation) against
Redis, failing OPEN: Redis is never a hard auth dependency.

Access tokens are HS256 JWTs: sub, org, role, rid, rv, iat, exp, and sid, the session the token was minted for. `sid`
decides nothing here; it tells auth which session is the caller's own.
"""

import hmac
import logging
import uuid
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Request
from redis.asyncio import Redis

from goway_lib.errors import Forbidden, Unauthorized
from goway_lib.timeutils import unix_ts

logger = logging.getLogger(__name__)

ACCESS_TOKEN_TTL_SECONDS = 10 * 60


def role_version_key(role_id: uuid.UUID) -> str:
    return f"role:{role_id}:version"


def user_revocation_key(user_id: uuid.UUID) -> str:
    return f"user:{user_id}:revoked_at"


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    org_id: uuid.UUID
    role: str
    role_id: uuid.UUID | None
    rv: int
    iat: int
    sid: uuid.UUID | None = None


_jwt_secret: str = ""
_staleness_redis: Redis | None = None


def configure_auth(*, jwt_secret: str, staleness_redis: Redis | None = None) -> None:
    global _jwt_secret, _staleness_redis
    _jwt_secret = jwt_secret
    _staleness_redis = staleness_redis


def mint_access_token(
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    role: str,
    role_id: uuid.UUID,
    rv: int,
    sid: uuid.UUID | None = None,
) -> str:
    now = unix_ts()
    payload = {
        "sub": str(user_id),
        "org": str(org_id),
        "role": role,
        "rid": str(role_id),
        "rv": rv,
        "iat": now,
        "exp": now + ACCESS_TOKEN_TTL_SECONDS,
        **({"sid": str(sid)} if sid is not None else {}),
    }
    return jwt.encode(payload, _jwt_secret, algorithm="HS256")


def _invalid_token() -> Unauthorized:
    return Unauthorized("Invalid token", code="TOKEN_INVALID", key="auth.token_invalid")


def _actor_from_claims(claims: dict) -> Actor:
    """A correctly signed token with missing or malformed claims is as invalid as a forged one."""
    try:
        rid, sid = claims.get("rid"), claims.get("sid")
        return Actor(
            user_id=uuid.UUID(claims["sub"]),
            org_id=uuid.UUID(claims["org"]),
            role=claims["role"],
            role_id=uuid.UUID(rid) if rid else None,
            rv=int(claims.get("rv", 0)),
            iat=int(claims["iat"]),
            sid=uuid.UUID(sid) if sid else None,
        )
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise _invalid_token() from exc


def verify_access_token(token: str) -> Actor:
    try:
        claims = jwt.decode(token, _jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise Unauthorized("Token expired", code="TOKEN_EXPIRED", key="auth.token_expired") from exc
    except jwt.PyJWTError as exc:
        raise _invalid_token() from exc
    return _actor_from_claims(claims)


async def enforce_staleness(actor: Actor) -> None:
    if _staleness_redis is None:
        return
    try:
        if actor.role_id is not None:
            current = await _staleness_redis.get(role_version_key(actor.role_id))
            if current is not None and int(current) != actor.rv:
                raise Unauthorized("Permissions changed, re-login", code="TOKEN_STALE", key="auth.token_stale")
        revoked_at = await _staleness_redis.get(user_revocation_key(actor.user_id))
        if revoked_at is not None and actor.iat < int(revoked_at):
            raise Unauthorized("Session revoked", code="TOKEN_REVOKED", key="auth.token_revoked")
    except Unauthorized:
        raise
    except Exception as exc:
        logger.warning("staleness check failed open: %s", exc)


def actor_from_headers(headers) -> Actor:
    """Who sent the request, from their access token; staleness is the caller's to check."""
    auth = headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise Unauthorized("Missing credentials", code="TOKEN_MISSING", key="auth.token_missing")
    return verify_access_token(auth.removeprefix("Bearer "))


async def current_actor(request: Request) -> Actor:
    actor = actor_from_headers(request.headers)
    await enforce_staleness(actor)
    return actor


CurrentActor = Annotated[Actor, Depends(current_actor)]


async def optional_actor(request: Request) -> Actor | None:
    """The caller, or None for one who sent no credentials at all. Credentials that were sent but do not hold are
    still refused: an app whose session ended must learn it, not carry on as a guest."""
    if "authorization" not in request.headers:
        return None
    return await current_actor(request)


MaybeActor = Annotated[Actor | None, Depends(optional_actor)]


class Requires:
    def __init__(self, role: str | None = None, *, any_of: tuple[str, ...] = ()):
        self.allowed = any_of or ((role,) if role else ())

    async def __call__(self, actor: CurrentActor) -> Actor:
        if self.allowed and actor.role not in self.allowed:
            raise Forbidden(key="auth.forbidden")
        return actor


_service_secret: str = ""


def configure_service_auth(secret: str) -> None:
    global _service_secret
    _service_secret = secret


async def verify_service_auth(request: Request) -> None:
    provided = request.headers.get("x-service-secret", "")
    if not _service_secret or not hmac.compare_digest(provided, _service_secret):
        raise Forbidden("Invalid service credentials", code="SERVICE_AUTH_INVALID")
