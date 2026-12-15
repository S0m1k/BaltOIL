"""Сброс и смена пароля (15.12.2026): новая сессия переживает старое устройство.

Требуется живой PostgreSQL — см. tests/conftest.py.
"""
import pytest

from app.core.exceptions import AuthError
from app.core.security import hash_password
from app.models.user import User, UserRole
from app.schemas.user import CreateUserRequest
from app.services import auth_service, login_throttle, user_service

PHONE = "+79990001122"


@pytest.fixture(autouse=True)
def _no_redis_throttle(monkeypatch):
    """Троттлинг входа живёт в Redis, которого в тестах нет — заглушка."""
    async def noop(*_args, **_kwargs):
        return None

    for name in ("check_blocked", "record_failure", "reset"):
        monkeypatch.setattr(login_throttle, name, noop)


@pytest.fixture
async def admin(db):
    user = User(
        email="admin-test@example.com", hashed_password=hash_password("Admin1234!"),
        full_name="Админ", role=UserRole.ADMIN,
    )
    db.add(user)
    await db.flush()
    return user


async def test_old_device_does_not_kill_session_opened_with_temporary_password(db, admin):
    user = await user_service.create_user_by_admin(
        db,
        CreateUserRequest(
            full_name="Клиент", role=UserRole.CLIENT, phone=PHONE, password="OldPass77"
        ),
        actor_id=admin.id,
    )
    old = await auth_service.login(db, identifier=PHONE, password="OldPass77")

    _, password = await user_service.reset_password_by_admin(db, user.id, actor=admin)
    with pytest.raises(AuthError):
        await auth_service.login(db, identifier=PHONE, password="OldPass77")
    new = await auth_service.login(db, identifier=PHONE, password=password)

    with pytest.raises(AuthError):
        await auth_service.refresh_tokens(db, raw_refresh_token=old.refresh_token)
    assert (await auth_service.refresh_tokens(db, raw_refresh_token=new.refresh_token)).access_token


async def test_old_device_does_not_kill_session_after_own_password_change(db, admin):
    """Веб после смены своего пароля сразу входит заново — этот вход должен жить."""
    old = await auth_service.login(db, identifier=admin.email, password="Admin1234!")

    with pytest.raises(AuthError):
        await user_service.change_password(
            db, actor=admin, current_password="wrong", new_password="NewPass77")
    await user_service.change_password(
        db, actor=admin, current_password="Admin1234!", new_password="NewPass77")
    new = await auth_service.login(db, identifier=admin.email, password="NewPass77")

    with pytest.raises(AuthError):
        await auth_service.refresh_tokens(db, raw_refresh_token=old.refresh_token)
    assert (await auth_service.refresh_tokens(db, raw_refresh_token=new.refresh_token)).access_token
