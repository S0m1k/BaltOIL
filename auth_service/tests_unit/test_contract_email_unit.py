"""В договоре организации без владельца печаталась личная почта сотрудника, который его оформил."""
import uuid
from types import SimpleNamespace

import pytest

from app.models.user import UserRole
from app.routers import internal


def _setup(monkeypatch, role, billing_email):
    user = SimpleNamespace(id=uuid.uuid4(), role=role, email="person@example.test")
    org = SimpleNamespace(
        company_name="ООО Тест", inn="7801234567", kpp=None, ogrn=None, okpo=None,
        legal_address="СПб", delivery_address=None, bank_name=None, bik=None,
        bank_account=None, correspondent_account=None, director_name=None,
        billing_email=billing_email, no_contract=False,
    )

    async def load(*_a):
        return org

    async def execute(_stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: user)

    monkeypatch.setattr(internal, "_load_member_org", load)
    return user, SimpleNamespace(execute=execute)


@pytest.mark.asyncio
@pytest.mark.parametrize("role, billing, expected", [
    (UserRole.ADMIN, None, None),
    (UserRole.MANAGER, None, None),
    (UserRole.ADMIN, "buh@example.test", "buh@example.test"),
    (UserRole.CLIENT, None, "person@example.test"),
    (UserRole.CLIENT, "buh@example.test", "buh@example.test"),
])
async def test_contract_email_never_belongs_to_staff(monkeypatch, role, billing, expected):
    user, db = _setup(monkeypatch, role, billing)
    res = await internal.get_user_legal_profile(user.id, db, uuid.uuid4())
    assert res.email == expected
