"""Сброс пароля админом (15.12.2026): клиент не мог войти, SMS-код не доходил."""
import uuid
from types import SimpleNamespace

import pytest

from app.core.exceptions import ForbiddenError
from app.core.security import hash_password, verify_password
from app.models.user import UserRole
from app.services import login_throttle, user_service

ADMIN = SimpleNamespace(id=uuid.uuid4(), role=UserRole.ADMIN)


def _user(**kw):
    return SimpleNamespace(**{
        "id": uuid.uuid4(), "role": UserRole.CLIENT, "is_active": True, "is_archived": False,
        "phone": "+7 (999) 000-11-22", "email": None, "password_set": False,
        "hashed_password": hash_password("old-pass-1"), **kw})


@pytest.fixture
def env(monkeypatch):
    log = SimpleNamespace(user=None, revoked=[], unblocked=[], audit=[])

    async def get(_db, _id):
        return log.user

    async def revoke(_db, uid):
        log.revoked.append(uid)

    async def unblock(key):
        log.unblocked.append(key)

    async def audit(_db, **kw):
        log.audit.append(kw)

    monkeypatch.setattr(user_service, "get_user_by_id", get)
    monkeypatch.setattr(user_service, "_forget_all_sessions", revoke)
    monkeypatch.setattr(user_service.login_throttle, "reset", unblock)
    monkeypatch.setattr(user_service, "log_action", audit)
    return log


@pytest.mark.asyncio
async def test_admin_gets_working_password_once(env):
    env.user = _user()
    user, password = await user_service.reset_password_by_admin(None, env.user.id, actor=ADMIN)

    assert verify_password(password, user.hashed_password) and user.password_set is True
    assert not verify_password("old-pass-1", user.hashed_password)
    assert env.revoked == [user.id]
    assert env.unblocked == ["9990001122"]
    assert env.audit[0]["action"] == "user.password_reset_by_admin"
    assert password not in repr(env.audit)  # пароль не попадает в журнал


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [
    {"role": UserRole.ADMIN}, {"is_active": False}, {"is_archived": True},
    {"phone": None, "email": None},
])
async def test_refused_targets_keep_password(env, target):
    env.user = _user(**target)
    before = env.user.hashed_password
    with pytest.raises(ForbiddenError):
        await user_service.reset_password_by_admin(None, env.user.id, actor=ADMIN)
    assert env.user.hashed_password == before and not env.revoked


@pytest.mark.asyncio
@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.DRIVER, UserRole.CLIENT])
async def test_only_admin(env, role):
    env.user = _user()
    with pytest.raises(ForbiddenError):
        await user_service.reset_password_by_admin(
            None, env.user.id, actor=SimpleNamespace(id=uuid.uuid4(), role=role))


def test_temporary_password_is_readable_and_unique():
    passwords = {user_service.generate_temporary_password() for _ in range(200)}
    assert len(passwords) == 200
    for p in passwords:
        assert len(p) == 14 and not set(p) & set("01oil")


def test_login_block_key_does_not_depend_on_phone_format():
    keys = {login_throttle.key_for(x) for x in ("+79990001122", "8 (999) 000-11-22", " 9990001122 ")}
    assert keys == {"9990001122"}
    assert login_throttle.key_for(" User@Mail.RU ") == "user@mail.ru"
