import uuid

import jwt
import pytest
from starlette.requests import Request

from goway_lib.auth import (
    Actor,
    configure_auth,
    enforce_staleness,
    mint_access_token,
    optional_actor,
    role_version_key,
    user_revocation_key,
    verify_access_token,
)
from goway_lib.errors import Unauthorized
from goway_lib.timeutils import unix_ts

SECRET = "test-secret-0123456789abcdef0123456789abcdef"


class FakeRedis:
    def __init__(self, data=None):
        self.data = data or {}

    async def get(self, key):
        return self.data.get(key)


def make_actor(role_id, rv=1, iat=None):
    return Actor(
        user_id=uuid.uuid7(),
        org_id=uuid.uuid7(),
        role="carrier",
        role_id=role_id,
        rv=rv,
        iat=iat if iat is not None else unix_ts(),
    )


def test_token_roundtrip():
    configure_auth(jwt_secret=SECRET)
    user_id, org_id, role_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    token = mint_access_token(user_id=user_id, org_id=org_id, role="driver", role_id=role_id, rv=3)
    actor = verify_access_token(token)
    assert (actor.user_id, actor.org_id, actor.role, actor.role_id, actor.rv) == (
        user_id,
        org_id,
        "driver",
        role_id,
        3,
    )


def test_a_token_names_the_session_it_was_minted_for():
    configure_auth(jwt_secret=SECRET)
    claims = {"user_id": uuid.uuid7(), "org_id": uuid.uuid7(), "role": "carrier", "role_id": uuid.uuid7(), "rv": 1}
    session_id = uuid.uuid7()
    assert verify_access_token(mint_access_token(**claims, sid=session_id)).sid == session_id
    assert verify_access_token(mint_access_token(**claims)).sid is None, "one minted before sessions were named"


def test_a_session_that_is_no_id_makes_the_token_invalid():
    configure_auth(jwt_secret=SECRET)
    now = unix_ts()
    claims = {"sub": str(uuid.uuid7()), "org": str(uuid.uuid7()), "role": "carrier", "iat": now, "exp": now + 60}
    with pytest.raises(Unauthorized):
        verify_access_token(jwt.encode({**claims, "sid": "mine"}, SECRET, algorithm="HS256"))


def test_bad_token_rejected():
    configure_auth(jwt_secret=SECRET)
    with pytest.raises(Unauthorized):
        verify_access_token("not-a-token")


async def test_stale_rv_rejected():
    role_id = uuid.uuid7()
    configure_auth(jwt_secret=SECRET, staleness_redis=FakeRedis({role_version_key(role_id): "2"}))
    with pytest.raises(Unauthorized) as exc:
        await enforce_staleness(make_actor(role_id, rv=1))
    assert exc.value.code == "TOKEN_STALE"
    await enforce_staleness(make_actor(role_id, rv=2))


async def test_revoked_token_rejected():
    actor = make_actor(uuid.uuid7(), iat=1000)
    configure_auth(jwt_secret=SECRET, staleness_redis=FakeRedis({user_revocation_key(actor.user_id): "2000"}))
    with pytest.raises(Unauthorized) as exc:
        await enforce_staleness(actor)
    assert exc.value.code == "TOKEN_REVOKED"


async def test_staleness_fails_open():
    class BrokenRedis:
        async def get(self, key):
            raise ConnectionError("down")

    configure_auth(jwt_secret=SECRET, staleness_redis=BrokenRedis())
    await enforce_staleness(make_actor(uuid.uuid7()))
    configure_auth(jwt_secret=SECRET)


def request_with(**headers):
    raw = [(key.encode(), value.encode()) for key, value in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw})


async def test_a_caller_without_credentials_is_nobody_and_a_signed_in_one_is_known():
    configure_auth(jwt_secret=SECRET)
    user_id = uuid.uuid7()
    token = mint_access_token(user_id=user_id, org_id=uuid.uuid7(), role="shipper", role_id=uuid.uuid7(), rv=1)
    assert await optional_actor(request_with()) is None
    assert (await optional_actor(request_with(authorization=f"Bearer {token}"))).user_id == user_id


@pytest.mark.parametrize("credentials", ["Bearer not-a-token", "Bearer ", "Basic abc", ""])
async def test_credentials_that_do_not_hold_never_make_a_guest(credentials):
    configure_auth(jwt_secret=SECRET)
    with pytest.raises(Unauthorized):
        await optional_actor(request_with(authorization=credentials))
